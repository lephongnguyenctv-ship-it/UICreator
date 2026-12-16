#!/usr/bin/env python3
"""Craftland Studio UI Replace, Backup, 5-Layer Binding Inventory, Rewire & Rollback Engine.

Stdlib-only module (no PIL dependency) supporting:
1. 5-layer binding inventory extraction (FC registrations, ecaScripts, componentList,
   button.clickHandlers, ecaProps EntityRefer & custom properties, plus .fcg script references).
2. Tiered auto-matching of bound widgets from an existing .ui to a compiled HTML entity plan
   (explicit mapping override -> exact data-craftland-id -> unique exact name+type -> unresolved).
3. Safe backup/swap (moves old .ui + .meta to _Backup/<Name>_<ts>.ui on local disk with
   asset-refresh, or creates <Name>_New_<ts>.ui in remote-only MCP mode).
4. Automated 5-layer rewiring + fast post-replace audit + rewire-todo.json & Agent Handoff Prompt.
5. One-command rollback from <Name>_<ts>.bindings-backup.json.
"""

from __future__ import annotations

import copy
import difflib
import json
import os
from pathlib import Path
import re
import shutil
import time
from typing import Any


# Craftland ECA widget archetype -> compatible .ui entityType(s)
ECA_WIDGET_TYPE_COMPAT: dict[str, frozenset[str] | None] = {
    "Entity": None,  # Any entity type
    "HudWidget": None,  # Any UI widget
    "CustomHud": frozenset({"UIRootEntity"}),
    "HudEmptyWidget": frozenset({"UIEmptyEntity"}),
    "HudImageWidget": frozenset({"UIImageEntity"}),
    "HudButtonWidget": frozenset({"UIButtonEntity"}),
    "HudLabelWidget": frozenset({"UITextEntity"}),
    "HudInputWidget": frozenset({"UIInputEntity"}),
    "HudPanel": frozenset({"UIPanelEntityV3", "UIScrollViewEntity", "UIEasyListEntity"}),
    "HudScrollView": frozenset({"UIScrollViewEntity"}),
    "HudEasyList": frozenset({"UIEasyListEntity"}),
    "HudEasyCell": frozenset({"UIEasyCellEntity"}),
    "HudLayout": frozenset({"UILayoutEntityV2"}),
    "HudToggleButtonWidget": frozenset({"UIToggleButtonEntity"}),
    "HudProfileWidget": frozenset({"UIProfileEntity"}),
    "Hud3DContainerWidget": frozenset({"UI3DContainerEntity"}),
    "HudJoystickWidget": frozenset({"UIJoystickEntity"}),
    "HudTouchPadWidget": frozenset({"UITouchPadEntity"}),
    "HudTextureWidget": frozenset({"UITextureEntity"}),
    "HudPlatformFeatureWidget": frozenset({"UIPlatformFeatureEntity"}),
}


def parse_craftland_ui_with_suffix(raw: str) -> tuple[dict[str, Any], str]:
    """Parse a Craftland .ui file string and preserve any trailing //"{FE:... metadata suffix."""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("Empty .ui file content")
    stripped_len = len(raw) - len(raw.lstrip("\ufeff \t\r\n"))
    cleaned = raw[stripped_len:]
    decoder = json.JSONDecoder()
    doc, end_idx = decoder.raw_decode(cleaned)
    if not isinstance(doc, dict):
        raise ValueError(f"Expected JSON object at root of .ui file, got {type(doc).__name__}")
    suffix = cleaned[end_idx:]
    return doc, suffix


def serialize_craftland_ui_with_suffix(doc: dict[str, Any], suffix: str = "") -> str:
    """Serialize a Craftland .ui JSON object and re-attach any trailing metadata suffix."""
    body = json.dumps(doc, indent=2, ensure_ascii=False)
    if suffix:
        if not suffix.startswith(("\r", "\n")):
            return body + "\n" + suffix
        return body + suffix
    return body + "\n"


def is_entity_type_compatible(
    old_type: str | None,
    new_type: str | None,
    expected_eca_type: str | None = None,
) -> bool:
    """Return True if new_type is compatible with old_type and any EntityRefer expected_eca_type."""
    if not new_type:
        return False
    if expected_eca_type and expected_eca_type in ECA_WIDGET_TYPE_COMPAT:
        allowed = ECA_WIDGET_TYPE_COMPAT[expected_eca_type]
        if allowed is None:
            return True
        return new_type in allowed
    if old_type and old_type != new_type:
        return False
    return True


def _is_entity_refer(val: Any) -> bool:
    return (
        isinstance(val, dict)
        and isinstance(val.get("_tag"), dict)
        and val["_tag"].get("type") == "EntityRefer"
    )


def _normalize_rel_path(p: str) -> str:
    return str(p or "").replace("\\", "/").strip().lstrip("/")


def _load_custom_component_defs(
    client: Any,
    comp_keys: set[str],
) -> dict[str, dict[str, Any]]:
    """Fetch definition-get metadata for custom components, swallowing errors on built-ins."""
    defs: dict[str, dict[str, Any]] = {}
    for key in sorted(comp_keys):
        if not key:
            continue
        try:
            res = client.call_tool(
                "definition-get",
                {"definitionType": "custom_component", "key": key},
            )
            if isinstance(res, dict) and (res.get("label") or res.get("properties") or res.get("name")):
                defs[key] = res
        except Exception:
            continue
    return defs


def _scan_fcg_scripts_for_symbols(
    client: Any | None,
    project_root: Path | None,
    symbols: list[dict[str, str]],
    ui_stem: str,
) -> list[dict[str, Any]]:
    """Scan .fcg scripts for references to UI registrations and component names."""
    if not symbols:
        return []

    patterns: list[tuple[dict[str, str], re.Pattern[str]]] = []
    for sym in symbols:
        token = sym["symbol"]
        if not token:
            continue
        patterns.append((sym, re.compile(r"(?<![A-Za-z0-9_])" + re.escape(token) + r"(?![A-Za-z0-9_])")))

    if not patterns:
        return []

    hits: list[dict[str, Any]] = []
    seen_hits: set[tuple[str, int, str]] = set()

    def _scan_text(rel_path: str, text: str) -> None:
        for line_no, line in enumerate(text.splitlines(), start=1):
            stripped = line.strip()
            if not stripped:
                continue
            for sym, pat in patterns:
                if pat.search(line):
                    key = (rel_path, line_no, sym["symbol"])
                    if key in seen_hits:
                        continue
                    seen_hits.add(key)
                    hits.append(
                        {
                            "filePath": rel_path,
                            "line": line_no,
                            "symbol": sym["symbol"],
                            "kind": sym.get("kind", "registration"),
                            "relatedKey": sym.get("relatedKey", ""),
                            "snippet": stripped[:200],
                        }
                    )

    assets_dir = (project_root / "Assets") if project_root else None
    is_craftland_proj = bool(
        project_root
        and (
            (project_root / "main.gproj").is_file()
            or (project_root / "ProjectSettings").is_dir()
            or (assets_dir and assets_dir.is_dir() and any(assets_dir.rglob("*.fcg")))
        )
    )
    if is_craftland_proj and assets_dir and assets_dir.is_dir():
        for fcg_path in sorted(assets_dir.rglob("*.fcg"), key=lambda p: p.as_posix().lower()):
            if not fcg_path.is_file():
                continue
            try:
                rel = fcg_path.resolve().relative_to(project_root.resolve()).as_posix()
                text = fcg_path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            _scan_text(rel, text)
        return hits

    if client is None:
        return hits

    # Remote-only MCP fallback: query fcg list and scan candidate UI/component scripts
    stem_low = ui_stem.lower()
    candidates: list[tuple[str, str]] = []
    try:
        page = 1
        while page <= 5:
            res = client.call_tool("asset-list", {"assetType": "fcg", "page": page, "pageSize": 100})
            if not isinstance(res, dict):
                break
            headers = res.get("headers") or []
            contents = res.get("contents") or []
            if "id" in headers and "path" in headers:
                id_i, path_i = headers.index("id"), headers.index("path")
                for row in contents:
                    if not isinstance(row, list) or len(row) <= max(id_i, path_i):
                        continue
                    fid, fpath = str(row[id_i]), _normalize_rel_path(str(row[path_i]))
                    flow = fpath.lower()
                    if stem_low in flow or "/huds/" in flow or "/component/" in flow or "/ui" in flow:
                        candidates.append((fid, fpath))
            if page >= int(res.get("totalPages") or 1):
                break
            page += 1
    except Exception:
        return hits

    for fid, fpath in sorted(
        candidates,
        key=lambda item: (0 if stem_low and stem_low in item[1].lower() else 1, item[1].lower()),
    )[:40]:
        try:
            raw = client.call_tool("read-raw-asset", {"assetId": fid})
            if isinstance(raw, str):
                _scan_text(fpath, raw)
        except Exception:
            continue

    return hits


def extract_ui_binding_inventory(
    client: Any,
    target_ui_path: str,
    target_asset_id: str | None = None,
    project_root: Path | None = None,
    include_script_scan: bool = True,
) -> dict[str, Any]:
    """Extract the full 5-layer binding inventory for an existing Craftland .ui asset."""
    norm_target = _normalize_rel_path(target_ui_path)
    lookup_ref = target_asset_id or norm_target

    asset_meta = client.call_tool("asset-get", {"assetId": lookup_ref, "withEntities": "false"})
    if not isinstance(asset_meta, dict) or not asset_meta.get("id"):
        raise RuntimeError(f"Target UI asset not found via MCP: {lookup_ref}")

    resolved_asset_id = str(asset_meta["id"])
    resolved_asset_path = _normalize_rel_path(str(asset_meta.get("path") or norm_target))

    # Layer 1: FC Asset & Nested Widget Registrations
    reg_list_resp = client.call_tool("fc-asset-registration-list", {})
    editor_session_active = bool(
        isinstance(reg_list_resp, dict) and reg_list_resp.get("editorSessionActive", False)
    )
    all_regs = (reg_list_resp.get("registrations") or []) if isinstance(reg_list_resp, dict) else []
    ui_regs: list[dict[str, Any]] = []
    for reg in all_regs:
        if not isinstance(reg, dict) or reg.get("registrationType") != "ui":
            continue
        r_id = str(reg.get("assetId") or "").strip()
        r_path = _normalize_rel_path(str(reg.get("assetPath") or ""))
        if r_id == resolved_asset_id or (r_path and r_path.lower() == resolved_asset_path.lower()):
            ui_regs.append(reg)

    # Read raw .ui entity tree (preferred for exact ecaProps/componentList/ecaScripts)
    raw_doc: dict[str, Any] | None = None
    raw_suffix = ""
    raw_text: str | None = None
    try:
        raw_res = client.call_tool("read-raw-asset", {"assetId": resolved_asset_id})
        if isinstance(raw_res, str) and raw_res.strip():
            raw_text = raw_res
    except Exception:
        raw_text = None

    if raw_text is None and project_root is not None:
        local_candidate = (project_root / resolved_asset_path).resolve()
        if local_candidate.is_file():
            try:
                raw_text = local_candidate.read_text(encoding="utf-8")
            except OSError:
                raw_text = None

    if raw_text is not None:
        raw_doc, raw_suffix = parse_craftland_ui_with_suffix(raw_text)

    entities_by_id: dict[str, dict[str, Any]] = {}
    root_id: str | None = None
    comp_keys_seen: set[str] = set()
    raw_entity_refs: list[dict[str, Any]] = []
    raw_custom_props: list[dict[str, Any]] = []
    raw_click_handlers: list[dict[str, Any]] = []
    raw_script_attachments: list[dict[str, Any]] = []
    raw_component_attachments: list[dict[str, Any]] = []

    if raw_doc is not None:
        def _walk_raw(node: dict[str, Any], parent_id: str | None, path_parts: list[str]) -> None:
            nonlocal root_id
            eid = str(node.get("_entityId") or "").strip()
            ename = str(node.get("_entityName") or "").strip() or "Widget"
            etype = str((node.get("_tag") or {}).get("type") or "UIEmptyEntity")
            if etype == "UIRootEntity" and root_id is None:
                root_id = eid

            pd = node.get("propsData") if isinstance(node.get("propsData"), dict) else {}
            active_self = pd.get("activeSelf") is not False and (
                (node.get("activeValue") or {}).get("selfValue") is not False
            )
            cur_path = path_parts + [ename]

            scripts = []
            for s in node.get("ecaScripts") or []:
                if isinstance(s, dict) and s.get("fileId"):
                    scripts.append(
                        {
                            "fileId": str(s["fileId"]),
                            "filePath": _normalize_rel_path(str(s.get("filePath") or "")),
                            "fileType": str(s.get("fileType") or "ugcscript"),
                        }
                    )

            comp_list = [str(c) for c in (node.get("componentList") or []) if isinstance(c, str) and c.strip()]
            for c in comp_list:
                comp_keys_seen.add(c)

            eca_props = node.get("ecaProps") if isinstance(node.get("ecaProps"), dict) else {}
            non_empty_eca_props: dict[str, dict[str, Any]] = {}
            for comp_k, prop_map in eca_props.items():
                if not isinstance(prop_map, dict) or not prop_map:
                    continue
                comp_keys_seen.add(comp_k)
                non_empty_eca_props[comp_k] = copy.deepcopy(prop_map)
                for prop_k, prop_v in prop_map.items():
                    if _is_entity_refer(prop_v) and prop_v.get("entityId"):
                        raw_entity_refs.append(
                            {
                                "ownerEntityId": eid,
                                "ownerName": ename,
                                "ownerEntityType": etype,
                                "componentKey": comp_k,
                                "propKey": prop_k,
                                "targetEntityId": str(prop_v["entityId"]),
                                "targetFileId": str(prop_v.get("fileId") or ""),
                            }
                        )
                    elif prop_v is not None:
                        raw_custom_props.append(
                            {
                                "ownerEntityId": eid,
                                "ownerName": ename,
                                "ownerEntityType": etype,
                                "componentKey": comp_k,
                                "propKey": prop_k,
                                "value": copy.deepcopy(prop_v),
                            }
                        )

            btn_pd = pd.get("button") if isinstance(pd.get("button"), dict) else {}
            click_handlers = btn_pd.get("clickHandlers")
            if not isinstance(click_handlers, list):
                click_handlers = []

            if eid:
                entities_by_id[eid] = {
                    "entityId": eid,
                    "name": ename,
                    "entityType": etype,
                    "parentId": parent_id,
                    "hierarchyPath": "/".join(cur_path),
                    "activeSelf": active_self,
                    "ecaScripts": scripts,
                    "componentList": comp_list,
                    "ecaProps": non_empty_eca_props,
                    "clickHandlers": copy.deepcopy(click_handlers),
                }
                if scripts:
                    raw_script_attachments.append(
                        {
                            "entityId": eid,
                            "name": ename,
                            "entityType": etype,
                            "isRoot": etype == "UIRootEntity",
                            "scripts": scripts,
                        }
                    )
                if comp_list:
                    raw_component_attachments.append(
                        {
                            "entityId": eid,
                            "name": ename,
                            "entityType": etype,
                            "components": comp_list,
                        }
                    )
                if click_handlers:
                    raw_click_handlers.append(
                        {
                            "entityId": eid,
                            "name": ename,
                            "entityType": etype,
                            "clickHandlers": copy.deepcopy(click_handlers),
                        }
                    )

            for ch in node.get("children") or []:
                if isinstance(ch, dict):
                    _walk_raw(ch, eid or parent_id, cur_path)

        _walk_raw(raw_doc, None, [])
    else:
        # Facade fallback via asset-get(withEntities="true")
        full = client.call_tool("asset-get", {"assetId": resolved_asset_id, "withEntities": "true"})
        for ent in (full.get("entities") or []) if isinstance(full, dict) else []:
            if not isinstance(ent, dict) or not ent.get("id"):
                continue
            eid = str(ent["id"])
            ename = str(ent.get("name") or "Widget")
            etype = str(ent.get("entityType") or "UIEmptyEntity")
            if etype == "UIRootEntity" and root_id is None:
                root_id = eid
            scripts = [
                {"fileId": str(sf), "filePath": "", "fileType": "ugcscript"}
                for sf in (ent.get("scripts") or [])
                if isinstance(sf, str) and sf.strip()
            ]
            comp_list = [str(c) for c in (ent.get("componentList") or []) if isinstance(c, str)]
            for c in comp_list:
                comp_keys_seen.add(c)
            click_handlers = ent.get("button.clickHandlers") or []
            if not isinstance(click_handlers, list):
                click_handlers = []
            entities_by_id[eid] = {
                "entityId": eid,
                "name": ename,
                "entityType": etype,
                "parentId": ent.get("parentId"),
                "hierarchyPath": ename,
                "activeSelf": ent.get("activeSelf", True) is not False,
                "ecaScripts": scripts,
                "componentList": comp_list,
                "ecaProps": {},
                "clickHandlers": click_handlers,
            }
            if scripts:
                raw_script_attachments.append(
                    {
                        "entityId": eid,
                        "name": ename,
                        "entityType": etype,
                        "isRoot": etype == "UIRootEntity",
                        "scripts": scripts,
                    }
                )
            if comp_list:
                raw_component_attachments.append(
                    {
                        "entityId": eid,
                        "name": ename,
                        "entityType": etype,
                        "components": comp_list,
                    }
                )
            if click_handlers:
                raw_click_handlers.append(
                    {
                        "entityId": eid,
                        "name": ename,
                        "entityType": etype,
                        "clickHandlers": click_handlers,
                    }
                )

    # Enrich custom component labels & expected property types
    comp_defs = _load_custom_component_defs(client, comp_keys_seen)
    prop_meta_lookup: dict[tuple[str, str], dict[str, str]] = {}
    comp_label_lookup: dict[str, str] = {}
    for ckey, cdef in comp_defs.items():
        if cdef.get("isPartial"):
            continue
        clabel = str(cdef.get("label") or cdef.get("name") or ckey)
        comp_label_lookup[ckey] = clabel
        for p in cdef.get("properties") or []:
            if isinstance(p, dict) and p.get("name"):
                prop_meta_lookup[(ckey, str(p["name"]))] = {
                    "label": str(p.get("label") or p["name"]),
                    "type": str(p.get("type") or ""),
                }

    for ref in raw_entity_refs:
        ckey, pkey = ref["componentKey"], ref["propKey"]
        pmeta = prop_meta_lookup.get((ckey, pkey), {})
        ref["componentLabel"] = comp_label_lookup.get(ckey, ckey)
        ref["propLabel"] = pmeta.get("label", pkey)
        ref["expectedEcaType"] = pmeta.get("type", "")
        target_ent = entities_by_id.get(ref["targetEntityId"])
        ref["targetExistsInUi"] = target_ent is not None
        ref["targetName"] = target_ent["name"] if target_ent else None
        ref["targetEntityType"] = target_ent["entityType"] if target_ent else None

    for cp in raw_custom_props:
        ckey, pkey = cp["componentKey"], cp["propKey"]
        pmeta = prop_meta_lookup.get((ckey, pkey), {})
        cp["componentLabel"] = comp_label_lookup.get(ckey, ckey)
        cp["propLabel"] = pmeta.get("label", pkey)
        cp["expectedEcaType"] = pmeta.get("type", "")

    # Layer 5: Scan .fcg scripts for references
    search_symbols: list[dict[str, str]] = []
    for reg in ui_regs:
        pkey = str(reg.get("key") or "")
        if pkey:
            search_symbols.append({"symbol": f"EResUI.{pkey}", "kind": "ui-asset", "relatedKey": pkey})
            search_symbols.append({"symbol": f"EResKeyUI.{pkey}", "kind": "ui-asset", "relatedKey": pkey})
        for ch in reg.get("children") or []:
            if not isinstance(ch, dict):
                continue
            ckey = str(ch.get("key") or "")
            senum = str(ch.get("generatedStaticEnum") or "")
            kenum = str(ch.get("generatedKeyEnum") or "")
            if ckey and senum:
                search_symbols.append({"symbol": f"{senum}.{ckey}", "kind": "ui-widget", "relatedKey": ckey})
            if ckey and kenum:
                search_symbols.append({"symbol": f"{kenum}.{ckey}", "kind": "ui-widget", "relatedKey": ckey})
    for ckey, clabel in comp_label_lookup.items():
        if clabel:
            search_symbols.append({"symbol": clabel, "kind": "custom-component", "relatedKey": clabel})

    affected_scripts: list[dict[str, Any]] = []
    if include_script_scan and search_symbols:
        affected_scripts = _scan_fcg_scripts_for_symbols(
            client=client,
            project_root=project_root,
            symbols=search_symbols,
            ui_stem=Path(resolved_asset_path).stem,
        )

    child_reg_count = sum(len(r.get("children") or []) for r in ui_regs)
    affected_files = sorted({h["filePath"] for h in affected_scripts})

    return {
        "assetId": resolved_asset_id,
        "assetPath": resolved_asset_path,
        "rootEntityId": root_id,
        "editorSessionActive": editor_session_active,
        "rawText": raw_text,
        "rawSuffix": raw_suffix,
        "entitiesById": entities_by_id,
        "registrations": ui_regs,
        "scriptAttachments": raw_script_attachments,
        "componentAttachments": raw_component_attachments,
        "clickHandlers": raw_click_handlers,
        "entityRefs": raw_entity_refs,
        "customProps": raw_custom_props,
        "componentDefs": comp_defs,
        "componentLabels": comp_label_lookup,
        "affectedScripts": affected_scripts,
        "affectedScriptFiles": affected_files,
        "summary": {
            "totalEntities": len(entities_by_id),
            "parentRegistrationCount": len(ui_regs),
            "childRegistrationCount": child_reg_count,
            "scriptAttachmentCount": len(raw_script_attachments),
            "componentAttachmentCount": len(raw_component_attachments),
            "clickHandlerCount": len(raw_click_handlers),
            "entityRefCount": len(raw_entity_refs),
            "customPropCount": len(raw_custom_props),
            "affectedScriptFileCount": len(affected_files),
        },
    }


def _rank_plan_candidates(
    old_name: str,
    old_type: str | None,
    plan_entities: list[dict[str, Any]],
    expected_eca_type: str | None = None,
    limit: int = 3,
) -> list[dict[str, Any]]:
    """Return top candidate widgets from the new plan for human/agent disambiguation."""
    scored: list[tuple[float, dict[str, Any]]] = []
    low_old = (old_name or "").lower()
    for ent in plan_entities:
        if ent.get("entityType") == "UIRootEntity":
            continue
        ename = str(ent.get("name") or "")
        etype = str(ent.get("entityType") or "")
        ratio = difflib.SequenceMatcher(None, low_old, ename.lower()).ratio() if low_old else 0.0
        compat = is_entity_type_compatible(old_type, etype, expected_eca_type)
        score = ratio + (0.35 if compat else 0.0)
        if old_type and etype == old_type:
            score += 0.15
        scored.append(
            (
                score,
                {
                    "planId": ent.get("id"),
                    "name": ename,
                    "entityType": etype,
                    "sourceEntityId": ent.get("sourceEntityId"),
                    "typeCompatible": compat,
                    "score": round(score, 3),
                },
            )
        )
    scored.sort(key=lambda item: item[0], reverse=True)
    return [item[1] for item in scored[:limit]]


def match_bindings_to_plan(
    inventory: dict[str, Any],
    plan: dict[str, Any],
    mapping_overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Match all bound old entities in inventory to entities in the extracted HTML plan."""
    plan_entities = [e for e in (plan.get("entities") or []) if isinstance(e, dict)]
    by_plan_id: dict[str, dict[str, Any]] = {}
    by_source_id: dict[str, dict[str, Any]] = {}
    ambiguous_source_ids: set[str] = set()
    by_name: dict[str, list[dict[str, Any]]] = {}

    for ent in plan_entities:
        pid = str(ent.get("id") or "")
        if pid:
            by_plan_id[pid] = ent
        sid = str(ent.get("sourceEntityId") or "").strip()
        if sid:
            if ent.get("sourceEntityIdAmbiguous") or sid in ambiguous_source_ids:
                ambiguous_source_ids.add(sid)
                by_source_id.pop(sid, None)
            elif sid in by_source_id:
                ambiguous_source_ids.add(sid)
                by_source_id.pop(sid, None)
            else:
                by_source_id[sid] = ent
        ename = str(ent.get("name") or "")
        if ename:
            by_name.setdefault(ename, []).append(ent)

    overrides = mapping_overrides if isinstance(mapping_overrides, dict) else {}
    by_eid_override = overrides.get("byEntityId") if isinstance(overrides.get("byEntityId"), dict) else {}
    by_reg_override = overrides.get("byRegistrationKey") if isinstance(overrides.get("byRegistrationKey"), dict) else {}

    entities_by_id: dict[str, dict[str, Any]] = inventory.get("entitiesById") or {}
    affected_scripts: list[dict[str, Any]] = inventory.get("affectedScripts") or []

    def _scripts_for_symbol(sym_keys: list[str]) -> list[dict[str, Any]]:
        if not sym_keys:
            return []
        key_set = set(sym_keys)
        return [h for h in affected_scripts if h.get("relatedKey") in key_set]

    # Collect required expected ECA types per old entity ID (from EntityRefer constraints)
    expected_types_by_old_id: dict[str, list[str]] = {}
    for ref in inventory.get("entityRefs") or []:
        tid = str(ref.get("targetEntityId") or "")
        et = str(ref.get("expectedEcaType") or "")
        if tid and et:
            expected_types_by_old_id.setdefault(tid, []).append(et)

    # Collect all bound old entity IDs that exist in old .ui
    bound_old_ids: set[str] = set()
    if inventory.get("rootEntityId"):
        bound_old_ids.add(str(inventory["rootEntityId"]))
    for reg in inventory.get("registrations") or []:
        for ch in reg.get("children") or []:
            if isinstance(ch, dict) and ch.get("childId"):
                bound_old_ids.add(str(ch["childId"]))
    for sa in inventory.get("scriptAttachments") or []:
        bound_old_ids.add(str(sa["entityId"]))
    for ca in inventory.get("componentAttachments") or []:
        bound_old_ids.add(str(ca["entityId"]))
    for ch in inventory.get("clickHandlers") or []:
        bound_old_ids.add(str(ch["entityId"]))
    for cp in inventory.get("customProps") or []:
        bound_old_ids.add(str(cp["ownerEntityId"]))
    for ref in inventory.get("entityRefs") or []:
        bound_old_ids.add(str(ref["ownerEntityId"]))
        if ref.get("targetExistsInUi"):
            bound_old_ids.add(str(ref["targetEntityId"]))

    entity_matches: dict[str, dict[str, Any]] = {}
    unresolved_entities: dict[str, dict[str, Any]] = {}
    removed_by_mapping: set[str] = set()

    def _check_all_expected_types(old_type: str | None, new_type: str | None, old_eid: str) -> tuple[bool, str | None]:
        exp_list = expected_types_by_old_id.get(old_eid) or []
        if not exp_list:
            ok = is_entity_type_compatible(old_type, new_type, None)
            return ok, None if ok else old_type
        for exp in exp_list:
            if not is_entity_type_compatible(old_type, new_type, exp):
                return False, exp
        return True, None

    for old_eid in sorted(bound_old_ids):
        old_ent = entities_by_id.get(old_eid)
        if old_ent is None:
            continue
        old_name = old_ent["name"]
        old_type = old_ent["entityType"]

        # Priority 0: Explicit mapping override
        ov = by_eid_override.get(old_eid)
        if isinstance(ov, dict):
            if ov.get("action") == "remove":
                removed_by_mapping.add(old_eid)
                continue
            target_ent = None
            if ov.get("targetPlanId") and str(ov["targetPlanId"]) in by_plan_id:
                target_ent = by_plan_id[str(ov["targetPlanId"])]
            elif ov.get("targetName"):
                named = by_name.get(str(ov["targetName"])) or []
                if len(named) == 1:
                    target_ent = named[0]
            if target_ent is not None:
                entity_matches[old_eid] = {
                    "oldEntityId": old_eid,
                    "oldName": old_name,
                    "oldEntityType": old_type,
                    "planId": target_ent["id"],
                    "newName": target_ent.get("name"),
                    "newEntityType": target_ent.get("entityType"),
                    "matchMethod": "mapping-override",
                }
                continue

        # Priority 1: Exact data-craftland-id (non-ambiguous)
        if old_eid in ambiguous_source_ids:
            unresolved_entities[old_eid] = {
                "oldEntityId": old_eid,
                "oldName": old_name,
                "oldEntityType": old_type,
                "reason": "ambiguous-duplicate-id",
                "candidates": _rank_plan_candidates(old_name, old_type, plan_entities),
            }
            continue

        if old_eid in by_source_id:
            cand = by_source_id[old_eid]
            ok, bad_exp = _check_all_expected_types(old_type, cand.get("entityType"), old_eid)
            if ok:
                entity_matches[old_eid] = {
                    "oldEntityId": old_eid,
                    "oldName": old_name,
                    "oldEntityType": old_type,
                    "planId": cand["id"],
                    "newName": cand.get("name"),
                    "newEntityType": cand.get("entityType"),
                    "matchMethod": "craftland-id",
                }
            else:
                unresolved_entities[old_eid] = {
                    "oldEntityId": old_eid,
                    "oldName": old_name,
                    "oldEntityType": old_type,
                    "reason": "type-mismatch",
                    "expectedType": bad_exp or old_type,
                    "actualType": cand.get("entityType"),
                    "candidates": [
                        {
                            "planId": cand.get("id"),
                            "name": cand.get("name"),
                            "entityType": cand.get("entityType"),
                            "sourceEntityId": cand.get("sourceEntityId"),
                            "typeCompatible": False,
                        }
                    ],
                }
            continue

        # Priority 2: Unique exact name + compatible type
        named_all = by_name.get(old_name, [])
        named_compat = [
            c for c in named_all if _check_all_expected_types(old_type, c.get("entityType"), old_eid)[0]
        ]
        if len(named_compat) == 1 and len(named_all) == 1:
            cand = named_compat[0]
            entity_matches[old_eid] = {
                "oldEntityId": old_eid,
                "oldName": old_name,
                "oldEntityType": old_type,
                "planId": cand["id"],
                "newName": cand.get("name"),
                "newEntityType": cand.get("entityType"),
                "matchMethod": "name-exact",
            }
            continue
        if len(named_all) > 1:
            unresolved_entities[old_eid] = {
                "oldEntityId": old_eid,
                "oldName": old_name,
                "oldEntityType": old_type,
                "reason": "ambiguous-duplicate-name",
                "candidates": _rank_plan_candidates(old_name, old_type, named_all),
            }
            continue
        if len(named_all) == 1:
            cand = named_all[0]
            _, bad_exp = _check_all_expected_types(old_type, cand.get("entityType"), old_eid)
            unresolved_entities[old_eid] = {
                "oldEntityId": old_eid,
                "oldName": old_name,
                "oldEntityType": old_type,
                "reason": "type-mismatch",
                "expectedType": bad_exp or old_type,
                "actualType": cand.get("entityType"),
                "candidates": _rank_plan_candidates(old_name, old_type, plan_entities),
            }
            continue

        # Fallback: deleted or renamed
        exp_primary = (expected_types_by_old_id.get(old_eid) or [None])[0]
        unresolved_entities[old_eid] = {
            "oldEntityId": old_eid,
            "oldName": old_name,
            "oldEntityType": old_type,
            "reason": "deleted-or-renamed",
            "expectedType": exp_primary or old_type,
            "candidates": _rank_plan_candidates(old_name, old_type, plan_entities, exp_primary),
        }

    # Build structured unresolvedItems across all 5 layers
    unresolved_items: list[dict[str, Any]] = []
    preexisting_dangling: list[dict[str, Any]] = []

    # 1. Registrations
    for reg in inventory.get("registrations") or []:
        parent_key = str(reg.get("key") or "")
        for ch in reg.get("children") or []:
            if not isinstance(ch, dict):
                continue
            cid = str(ch.get("childId") or "")
            ckey = str(ch.get("key") or "")
            ov_reg = by_reg_override.get(ckey)
            if isinstance(ov_reg, dict):
                if ov_reg.get("action") == "remove":
                    continue
                ov_target = None
                if ov_reg.get("targetPlanId") and str(ov_reg["targetPlanId"]) in by_plan_id:
                    ov_target = by_plan_id[str(ov_reg["targetPlanId"])]
                elif ov_reg.get("targetName"):
                    named = by_name.get(str(ov_reg["targetName"])) or []
                    if len(named) == 1:
                        ov_target = named[0]
                if ov_target is not None:
                    continue
            if cid in removed_by_mapping:
                continue
            if not ch.get("childExists", True) and cid not in entities_by_id:
                preexisting_dangling.append(
                    {
                        "category": "fc-widget-registration",
                        "parentKey": parent_key,
                        "childKey": ckey,
                        "oldEntityId": cid,
                        "message": f'Pre-existing dangling child registration "{parent_key}.{ckey}" -> "{cid}" (did not exist in source .ui).',
                    }
                )
                continue
            if cid not in entity_matches:
                info = unresolved_entities.get(cid, {})
                unresolved_items.append(
                    {
                        "category": "fc-widget-registration",
                        "parentKey": parent_key,
                        "childKey": ckey,
                        "generatedEnumRef": f"{ch.get('generatedStaticEnum', '')}.{ckey}".strip("."),
                        "oldEntityId": cid,
                        "oldName": ch.get("childName") or info.get("oldName"),
                        "oldEntityType": ch.get("childEntityType") or info.get("oldEntityType"),
                        "reason": info.get("reason", "deleted-or-renamed"),
                        "expectedType": info.get("expectedType"),
                        "actualType": info.get("actualType"),
                        "candidates": info.get("candidates", []),
                        "affectedScripts": _scripts_for_symbol([ckey, parent_key]),
                    }
                )

    # 2. Attached ecaScripts
    for sa in inventory.get("scriptAttachments") or []:
        eid = str(sa["entityId"])
        if eid in removed_by_mapping or eid in entity_matches:
            continue
        info = unresolved_entities.get(eid, {})
        unresolved_items.append(
            {
                "category": "attached-scripts",
                "oldEntityId": eid,
                "oldName": sa["name"],
                "oldEntityType": sa["entityType"],
                "scripts": sa["scripts"],
                "reason": info.get("reason", "deleted-or-renamed"),
                "candidates": info.get("candidates", []),
                "affectedScripts": [],
            }
        )

    # 3. Custom components
    for ca in inventory.get("componentAttachments") or []:
        eid = str(ca["entityId"])
        if eid in removed_by_mapping or eid in entity_matches:
            continue
        info = unresolved_entities.get(eid, {})
        comp_labels = [inventory.get("componentLabels", {}).get(c, c) for c in ca["components"]]
        unresolved_items.append(
            {
                "category": "custom-components",
                "oldEntityId": eid,
                "oldName": ca["name"],
                "oldEntityType": ca["entityType"],
                "components": ca["components"],
                "componentLabels": comp_labels,
                "reason": info.get("reason", "deleted-or-renamed"),
                "candidates": info.get("candidates", []),
                "affectedScripts": _scripts_for_symbol(comp_labels),
            }
        )

    # 4. Button click handlers
    for bh in inventory.get("clickHandlers") or []:
        eid = str(bh["entityId"])
        if eid in removed_by_mapping or eid in entity_matches:
            continue
        info = unresolved_entities.get(eid, {})
        unresolved_items.append(
            {
                "category": "button-click-handlers",
                "oldEntityId": eid,
                "oldName": bh["name"],
                "oldEntityType": bh["entityType"],
                "clickHandlers": bh["clickHandlers"],
                "reason": info.get("reason", "deleted-or-renamed"),
                "candidates": info.get("candidates", []),
                "affectedScripts": [],
            }
        )

    # 5. EntityRefer links
    for ref in inventory.get("entityRefs") or []:
        owner_id = str(ref["ownerEntityId"])
        target_id = str(ref["targetEntityId"])
        if not ref.get("targetExistsInUi"):
            preexisting_dangling.append(
                {
                    "category": "entity-refer",
                    "ownerEntityId": owner_id,
                    "ownerName": ref["ownerName"],
                    "componentLabel": ref["componentLabel"],
                    "propLabel": ref["propLabel"],
                    "targetEntityId": target_id,
                    "message": f'Pre-existing dangling EntityRefer {ref["componentLabel"]}.{ref["propLabel"]} on "{ref["ownerName"]}" -> missing target "{target_id}".',
                }
            )
            continue
        if owner_id in removed_by_mapping or target_id in removed_by_mapping:
            continue
        owner_matched = owner_id in entity_matches
        target_matched = target_id in entity_matches
        if not owner_matched or not target_matched:
            missing_side = "owner" if not owner_matched else "target"
            missing_id = owner_id if not owner_matched else target_id
            info = unresolved_entities.get(missing_id, {})
            unresolved_items.append(
                {
                    "category": "entity-refer",
                    "missingSide": missing_side,
                    "ownerEntityId": owner_id,
                    "ownerName": ref["ownerName"],
                    "targetEntityId": target_id,
                    "targetName": ref.get("targetName"),
                    "componentKey": ref["componentKey"],
                    "componentLabel": ref["componentLabel"],
                    "propKey": ref["propKey"],
                    "propLabel": ref["propLabel"],
                    "expectedEcaType": ref.get("expectedEcaType"),
                    "reason": info.get("reason", "deleted-or-renamed"),
                    "candidates": info.get("candidates", []),
                    "affectedScripts": _scripts_for_symbol([ref["componentLabel"]]),
                }
            )

    # 6. Custom scalar/enum ecaProps on entities
    for cp in inventory.get("customProps") or []:
        eid = str(cp["ownerEntityId"])
        if eid in removed_by_mapping or eid in entity_matches:
            continue
        info = unresolved_entities.get(eid, {})
        unresolved_items.append(
            {
                "category": "custom-ecaprops",
                "oldEntityId": eid,
                "oldName": cp["ownerName"],
                "oldEntityType": (entities_by_id.get(eid) or {}).get("entityType"),
                "componentKey": cp["componentKey"],
                "componentLabel": cp["componentLabel"],
                "propKey": cp["propKey"],
                "propLabel": cp["propLabel"],
                "reason": info.get("reason", "deleted-or-renamed"),
                "candidates": info.get("candidates", []),
                "affectedScripts": _scripts_for_symbol([cp["componentLabel"]]),
            }
        )

    matched_by_id = sum(1 for m in entity_matches.values() if m["matchMethod"] == "craftland-id")
    matched_by_name = sum(1 for m in entity_matches.values() if m["matchMethod"] == "name-exact")
    matched_by_mapping = sum(1 for m in entity_matches.values() if m["matchMethod"] == "mapping-override")

    return {
        "entityMatches": entity_matches,
        "unresolvedEntities": unresolved_entities,
        "removedByMapping": sorted(removed_by_mapping),
        "unresolvedItems": unresolved_items,
        "preexistingDangling": preexisting_dangling,
        "affectedScripts": affected_scripts,
        "stats": {
            "totalBoundEntities": len(bound_old_ids),
            "matchedCount": len(entity_matches),
            "matchedById": matched_by_id,
            "matchedByName": matched_by_name,
            "matchedByMapping": matched_by_mapping,
            "unresolvedCount": len(unresolved_items),
            "preexistingDanglingCount": len(preexisting_dangling),
            "isClean": len(unresolved_items) == 0,
        },
    }


def _patch_local_ui_ecaprops(
    local_ui_path: Path,
    ecaprops_by_new_id: dict[str, dict[str, dict[str, Any]]],
    refresh_client: Any | None = None,
    ui_rel_path: str | None = None,
) -> int:
    """Merge remapped ecaProps directly into a local .ui JSON file and refresh via MCP."""
    if not ecaprops_by_new_id or not local_ui_path.is_file():
        return 0
    raw = local_ui_path.read_text(encoding="utf-8")
    doc, suffix = parse_craftland_ui_with_suffix(raw)
    patched = 0

    def _walk_patch(node: dict[str, Any]) -> None:
        nonlocal patched
        eid = str(node.get("_entityId") or "").strip()
        if eid in ecaprops_by_new_id:
            existing_props = node.get("ecaProps")
            if not isinstance(existing_props, dict):
                existing_props = {}
                node["ecaProps"] = existing_props
            for comp_k, prop_map in ecaprops_by_new_id[eid].items():
                target_comp = existing_props.get(comp_k)
                if not isinstance(target_comp, dict):
                    target_comp = {}
                    existing_props[comp_k] = target_comp
                for pk, pv in prop_map.items():
                    target_comp[pk] = copy.deepcopy(pv)
                patched += 1
        for ch in node.get("children") or []:
            if isinstance(ch, dict):
                _walk_patch(ch)

    _walk_patch(doc)
    if patched > 0:
        local_ui_path.write_text(serialize_craftland_ui_with_suffix(doc, suffix), encoding="utf-8")
        if refresh_client is not None and ui_rel_path:
            try:
                refresh_client.call_tool("asset-refresh", {"targets": [ui_rel_path], "saveBefore": False})
            except Exception:
                pass
    return patched


def build_agent_handoff_prompt(todo_path: Path, todo_data: dict[str, Any]) -> str:
    """Build a concise copy-pasteable prompt for a Tier-2 AI agent to finish rewiring."""
    new_ui = todo_data.get("newUi") or {}
    unresolved = todo_data.get("unresolvedItems") or []
    affected = todo_data.get("affectedScripts") or []
    affected_files = sorted({str(a.get("filePath") or "") for a in affected if a.get("filePath")})
    backup_info = todo_data.get("backupInfo") or {}
    lines = [
        f"Use the `craftland-ui-rewire` skill to finish rewiring the replaced Craftland UI `{new_ui.get('uiPath')}` (assetId `{new_ui.get('uiId')}`).",
        f"Read the full handoff report at: `{todo_path.as_posix()}`",
        f"- Unresolved items: {len(unresolved)}",
        f"- Potentially affected .fcg scripts: {len(affected_files)}" + (f" ({', '.join(affected_files[:5])})" if affected_files else ""),
        f"- Backup manifest (for rollback if needed): `{backup_info.get('rollbackManifestPath', '')}`",
        "Resolve each item in `unresolvedItems`, update any broken references in `affectedScripts`, call `asset-refresh`, and verify zero stale entries via `fc-asset-registration-list` (and `eca-check-export` / `game-build` if scripts changed).",
    ]
    return "\n".join(lines)


def audit_replaced_ui(
    client: Any,
    new_ui_id: str,
    expected_reg_keys: list[str],
    expected_entity_ref_targets: list[tuple[str, str]],
) -> dict[str, Any]:
    """Run fast post-replace readback checks via asset-get and fc-asset-registration-list."""
    asset_info = client.call_tool("asset-get", {"assetId": new_ui_id, "withEntities": "true"})
    entities = (asset_info.get("entities") or []) if isinstance(asset_info, dict) else []
    entity_ids = {str(e.get("id")) for e in entities if isinstance(e, dict) and e.get("id")}

    reg_resp = client.call_tool("fc-asset-registration-list", {})
    all_regs = (reg_resp.get("registrations") or []) if isinstance(reg_resp, dict) else []

    stale_regs: list[dict[str, Any]] = []
    verified_parent_keys: list[str] = []
    for reg in all_regs:
        if not isinstance(reg, dict) or reg.get("registrationType") != "ui":
            continue
        pkey = str(reg.get("key") or "")
        if pkey in expected_reg_keys or reg.get("assetId") == new_ui_id:
            verified_parent_keys.append(pkey)
            if reg.get("stale") or not reg.get("assetExists", True) or reg.get("assetId") != new_ui_id:
                stale_regs.append({"key": pkey, "assetId": reg.get("assetId"), "stale": reg.get("stale")})
            for ch in reg.get("children") or []:
                if isinstance(ch, dict) and not ch.get("childExists", True):
                    stale_regs.append({"key": f"{pkey}.{ch.get('key')}", "childId": ch.get("childId"), "stale": True})

    broken_entity_refs = [
        {"ownerEntityId": owner_id, "targetEntityId": target_id}
        for owner_id, target_id in expected_entity_ref_targets
        if target_id not in entity_ids
    ]

    return {
        "verifiedEntityCount": len(entities),
        "verifiedParentKeys": verified_parent_keys,
        "staleRegistrationCount": len(stale_regs),
        "staleRegistrations": stale_regs,
        "brokenEntityRefCount": len(broken_entity_refs),
        "brokenEntityRefs": broken_entity_refs,
        "auditPassed": len(stale_regs) == 0 and len(broken_entity_refs) == 0,
    }


def replace_and_rewire_ui(
    *,
    plan: dict[str, Any],
    client: Any,
    ui_directory: str,
    ui_name: str,
    project_root: Path,
    preview_dir: Path,
    apply_partial: bool = True,
    mapping_overrides: dict[str, Any] | None = None,
    take_snapshot: bool = False,
    backup_dir_override: Path | None = None,
    target_asset_id: str | None = None,
) -> dict[str, Any]:
    """Safely back up an existing .ui, create the replacement .ui, and rewire all 5 binding layers."""
    from export_craftland_ui import _patch_local_ui_gradients, apply_plan_to_craftland_mcp

    clean_dir = _normalize_rel_path(ui_directory).rstrip("/")
    target_ui_path = f"{clean_dir}/{ui_name}.ui" if clean_dir else f"{ui_name}.ui"

    # Pre-flight: extract 5-layer inventory and fail fast if Resource Registration editor is open
    inventory = extract_ui_binding_inventory(
        client=client,
        target_ui_path=target_ui_path,
        target_asset_id=target_asset_id,
        project_root=project_root,
        include_script_scan=True,
    )
    if inventory["editorSessionActive"] and inventory["registrations"]:
        raise RuntimeError(
            "Craftland Studio's Resource Registration editor is currently open (editorSessionActive=true). "
            "Please close the Resource Registration editor before replacing this UI so registrations can be rewired safely."
        )

    match_res = match_bindings_to_plan(inventory, plan, mapping_overrides=mapping_overrides)

    verif_dir = (preview_dir / "verification").resolve()
    verif_dir.mkdir(parents=True, exist_ok=True)
    todo_path = verif_dir / f"{ui_name}.rewire-todo.json"

    if not apply_partial and match_res["unresolvedItems"]:
        blocked_payload = {
            "status": "BLOCKED_UNRESOLVED",
            "oldUi": {"assetId": inventory["assetId"], "uiPath": inventory["assetPath"]},
            "matchStats": match_res["stats"],
            "unresolvedItems": match_res["unresolvedItems"],
            "preexistingDangling": match_res["preexistingDangling"],
            "affectedScripts": match_res["affectedScripts"],
        }
        todo_path.write_text(json.dumps(blocked_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return {
            "replaced": False,
            "blocked": True,
            "status": "BLOCKED_UNRESOLVED",
            "rewireTodoPath": todo_path.as_posix(),
            "matchStats": match_res["stats"],
            "unresolvedItems": match_res["unresolvedItems"],
        }

    # Step 1: Backup old .ui + .meta (local disk move + asset-refresh, or remote-only fallback)
    ts = time.strftime("%Y%m%d_%H%M%S")
    resolved_proj = project_root.resolve()
    local_ui_path = (resolved_proj / inventory["assetPath"]).resolve()
    local_meta_path = Path(str(local_ui_path) + ".meta")
    is_local_mode = local_ui_path.is_file()

    backup_ui_rel: str | None = None
    backup_meta_rel: str | None = None
    remote_manual_note: str | None = None

    if is_local_mode:
        backup_dir = (backup_dir_override.resolve() if backup_dir_override else (local_ui_path.parent / "_Backup").resolve())
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup_ui_path = backup_dir / f"{ui_name}_{ts}.ui"
        backup_meta_path = backup_dir / f"{ui_name}_{ts}.ui.meta"
        rollback_manifest_path = backup_dir / f"{ui_name}_{ts}.bindings-backup.json"
    else:
        backup_ui_path = verif_dir / f"{ui_name}_{ts}.ui.backup"
        backup_meta_path = None
        rollback_manifest_path = verif_dir / f"{ui_name}_{ts}.bindings-backup.json"

    try:
        rollback_manifest_rel = rollback_manifest_path.relative_to(resolved_proj).as_posix()
    except ValueError:
        rollback_manifest_rel = rollback_manifest_path.as_posix()

    if is_local_mode:
        try:
            backup_ui_rel = backup_ui_path.relative_to(resolved_proj).as_posix()
        except ValueError:
            backup_ui_rel = backup_ui_path.as_posix()
        if local_meta_path.is_file():
            try:
                backup_meta_rel = backup_meta_path.relative_to(resolved_proj).as_posix()
            except ValueError:
                backup_meta_rel = backup_meta_path.as_posix()
    elif inventory.get("rawText"):
        backup_ui_path.write_text(inventory["rawText"], encoding="utf-8")
        try:
            backup_ui_rel = backup_ui_path.relative_to(resolved_proj).as_posix()
        except ValueError:
            backup_ui_rel = backup_ui_path.as_posix()

    rollback_manifest = {
        "schemaVersion": 1,
        "timestamp": ts,
        "isLocalMode": is_local_mode,
        "originalUiPath": inventory["assetPath"],
        "originalAssetId": inventory["assetId"],
        "backupUiPath": backup_ui_rel,
        "backupMetaPath": backup_meta_rel,
        "registrations": copy.deepcopy(inventory["registrations"]),
        "inventorySummary": inventory["summary"],
    }
    rollback_manifest_path.write_text(
        json.dumps(rollback_manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    if is_local_mode:
        shutil.move(str(local_ui_path), str(backup_ui_path))
        if local_meta_path.is_file():
            shutil.move(str(local_meta_path), str(backup_meta_path))
        try:
            backup_dir_rel = backup_ui_path.parent.relative_to(resolved_proj).as_posix()
        except ValueError:
            backup_dir_rel = backup_ui_path.parent.as_posix()
        try:
            client.call_tool("asset-refresh", {"targets": [clean_dir, backup_dir_rel], "saveBefore": False})
        except Exception:
            pass
        target_create_name = ui_name
    else:
        target_create_name = f"{ui_name}_New_{ts}"
        remote_manual_note = (
            f"Remote-only MCP mode: original '{inventory['assetPath']}' could not be moved on remote disk. "
            f"New UI was created at '{clean_dir}/{target_create_name}.ui' with bindings rewired to it; "
            f"please move '{inventory['assetPath']}' to '_Backup/' in Craftland Studio."
        )

    # Step 2: Create and populate the new .ui asset via MCP
    mcp_res = apply_plan_to_craftland_mcp(
        plan=plan,
        client=client,
        ui_directory=clean_dir,
        ui_name=target_create_name,
        take_snapshot=False,
        force_create_new=True,
        project_root=resolved_proj,
    )
    new_ui_id = str(mcp_res["uiId"])
    new_ui_path = str(mcp_res["uiPath"])
    new_root_id = str(mcp_res["rootId"])
    plan_to_new_id: dict[str, str] = dict(mcp_res["entityIdMap"])

    old_to_new_id: dict[str, str] = {}
    if inventory.get("rootEntityId") and new_root_id:
        old_to_new_id[str(inventory["rootEntityId"])] = new_root_id
    for old_eid, match_info in match_res["entityMatches"].items():
        pid = str(match_info["planId"])
        if pid in plan_to_new_id:
            old_to_new_id[old_eid] = plan_to_new_id[pid]

    # Step 3: Rewire all 5 layers
    rewire_warnings: list[dict[str, Any]] = []
    unresolved_items: list[dict[str, Any]] = list(match_res["unresolvedItems"])
    rewired_counts = {
        "ecaScriptsEntities": 0,
        "componentEntities": 0,
        "clickHandlerButtons": 0,
        "ecaPropsEntities": 0,
        "entityRefsRemapped": 0,
        "parentRegistrations": 0,
        "childRegistrations": 0,
    }

    # 3a. ecaScripts
    for sa in inventory["scriptAttachments"]:
        old_eid = str(sa["entityId"])
        new_eid = old_to_new_id.get(old_eid)
        if not new_eid:
            continue
        script_ids = [s["fileId"] for s in sa["scripts"] if s.get("fileId")]
        if not script_ids:
            continue
        try:
            client.call_tool(
                "entity-eca-script-update",
                {"assetId": new_ui_id, "entityId": new_eid, "scriptFileIds": script_ids, "mode": "replace"},
            )
            rewired_counts["ecaScriptsEntities"] += 1
        except Exception as exc:
            rewire_warnings.append(
                {
                    "type": "script-rewire-failed",
                    "entity": sa["name"],
                    "message": f'Failed to attach scripts on "{sa["name"]}": {exc}',
                }
            )
            unresolved_items.append(
                {
                    "category": "attached-scripts",
                    "oldEntityId": old_eid,
                    "newEntityId": new_eid,
                    "oldName": sa["name"],
                    "oldEntityType": sa.get("entityType"),
                    "scripts": sa["scripts"],
                    "reason": "mcp-rewire-failed",
                    "message": str(exc),
                }
            )

    # 3b. componentList
    for ca in inventory["componentAttachments"]:
        old_eid = str(ca["entityId"])
        new_eid = old_to_new_id.get(old_eid)
        if not new_eid or not ca["components"]:
            continue
        try:
            client.call_tool(
                "asset-entity-update-components",
                {"assetId": new_ui_id, "entityId": new_eid, "components": ca["components"], "mode": "replace"},
            )
            rewired_counts["componentEntities"] += 1
        except Exception as exc:
            rewire_warnings.append(
                {
                    "type": "component-rewire-failed",
                    "entity": ca["name"],
                    "message": f'Failed to attach components {ca["components"]} on "{ca["name"]}": {exc}',
                }
            )
            unresolved_items.append(
                {
                    "category": "custom-components",
                    "oldEntityId": old_eid,
                    "newEntityId": new_eid,
                    "oldName": ca["name"],
                    "oldEntityType": ca.get("entityType"),
                    "components": ca["components"],
                    "reason": "mcp-rewire-failed",
                    "message": str(exc),
                }
            )

    # 3c. button.clickHandlers
    for bh in inventory["clickHandlers"]:
        old_eid = str(bh["entityId"])
        new_eid = old_to_new_id.get(old_eid)
        if not new_eid or not bh["clickHandlers"]:
            continue
        try:
            client.call_tool(
                "asset-entity-update",
                {"assetId": new_ui_id, "entityIds": new_eid, "properties": {"button.clickHandlers": bh["clickHandlers"]}},
            )
            rewired_counts["clickHandlerButtons"] += 1
        except Exception as exc:
            rewire_warnings.append(
                {
                    "type": "click-handler-rewire-failed",
                    "entity": bh["name"],
                    "message": f'Failed to rewire clickHandlers on "{bh["name"]}": {exc}',
                }
            )
            unresolved_items.append(
                {
                    "category": "button-click-handlers",
                    "oldEntityId": old_eid,
                    "newEntityId": new_eid,
                    "oldName": bh["name"],
                    "oldEntityType": bh.get("entityType"),
                    "clickHandlers": bh["clickHandlers"],
                    "reason": "mcp-rewire-failed",
                    "message": str(exc),
                }
            )

    # 3d. ecaProps (EntityRefer remapping + custom scalar/enum props)
    desired_ecaprops_by_new_id: dict[str, dict[str, dict[str, Any]]] = {}
    remapped_entity_ref_targets: list[tuple[str, str]] = []
    entity_ref_counts_by_new_id: dict[str, int] = {}
    for old_eid, old_ent in inventory["entitiesById"].items():
        new_eid = old_to_new_id.get(old_eid)
        if not new_eid or not old_ent.get("ecaProps"):
            continue
        ent_patch: dict[str, dict[str, Any]] = {}
        ref_cnt = 0
        for comp_k, prop_map in old_ent["ecaProps"].items():
            comp_patch: dict[str, Any] = {}
            for pk, pv in prop_map.items():
                if _is_entity_refer(pv):
                    old_target = str(pv.get("entityId") or "")
                    if old_target and old_target in old_to_new_id:
                        new_target = old_to_new_id[old_target]
                        comp_patch[pk] = {
                            "entityId": new_target,
                            "fileId": new_ui_id,
                            "_tag": {"type": "EntityRefer"},
                        }
                        remapped_entity_ref_targets.append((new_eid, new_target))
                        ref_cnt += 1
                elif pv is not None:
                    comp_patch[pk] = copy.deepcopy(pv)
            if comp_patch:
                ent_patch[comp_k] = comp_patch
        if ent_patch:
            desired_ecaprops_by_new_id[new_eid] = ent_patch
            entity_ref_counts_by_new_id[new_eid] = ref_cnt

    fallback_ecaprops_by_new_id: dict[str, dict[str, dict[str, Any]]] = {}
    for new_eid, comp_dict in desired_ecaprops_by_new_id.items():
        flat_props: dict[str, Any] = {}
        for comp_k, prop_map in comp_dict.items():
            for pk, pv in prop_map.items():
                flat_props[f"ecaProps.{comp_k}.{pk}"] = pv
        if not flat_props:
            continue
        try:
            client.call_tool(
                "asset-entity-update",
                {"assetId": new_ui_id, "entityIds": new_eid, "properties": flat_props},
            )
            rewired_counts["ecaPropsEntities"] += 1
            rewired_counts["entityRefsRemapped"] += entity_ref_counts_by_new_id.get(new_eid, 0)
        except Exception:
            fallback_ecaprops_by_new_id[new_eid] = comp_dict

    client.call_tool("asset-save", {"assetId": new_ui_id})

    disk_grad_patches = mcp_res.get("diskGradientPatches") or {}
    if disk_grad_patches:
        local_new_ui_path = (resolved_proj / new_ui_path).resolve()
        if local_new_ui_path.is_file():
            _patch_local_ui_gradients(
                local_new_ui_path,
                disk_grad_patches,
                refresh_client=client,
                ui_rel_path=new_ui_path,
            )

    if fallback_ecaprops_by_new_id:
        local_new_ui_path = (resolved_proj / new_ui_path).resolve()
        if local_new_ui_path.is_file():
            patched_cnt = _patch_local_ui_ecaprops(
                local_new_ui_path,
                fallback_ecaprops_by_new_id,
                refresh_client=client,
                ui_rel_path=new_ui_path,
            )
            if patched_cnt > 0:
                rewired_counts["ecaPropsEntities"] += len(fallback_ecaprops_by_new_id)
                for fb_eid in fallback_ecaprops_by_new_id:
                    rewired_counts["entityRefsRemapped"] += entity_ref_counts_by_new_id.get(fb_eid, 0)
        else:
            # Remote-only fallback: surface unpatched ecaProps in unresolvedItems
            failed_eids = set(fallback_ecaprops_by_new_id.keys())
            remapped_entity_ref_targets = [
                pair for pair in remapped_entity_ref_targets if pair[0] not in failed_eids
            ]
            for new_eid, comp_dict in fallback_ecaprops_by_new_id.items():
                for comp_k, prop_map in comp_dict.items():
                    clabel = inventory.get("componentLabels", {}).get(comp_k, comp_k)
                    unresolved_items.append(
                        {
                            "category": "remote-ecaprops-manual",
                            "newEntityId": new_eid,
                            "componentKey": comp_k,
                            "componentLabel": clabel,
                            "properties": prop_map,
                            "reason": "mcp-facade-no-dynamic-ecaprops-and-remote-disk",
                        }
                    )

    # 3f. FC Asset & Nested Widget Registrations
    by_reg_override = (mapping_overrides or {}).get("byRegistrationKey") if isinstance(mapping_overrides, dict) else {}
    migrated_parent_keys: list[str] = []
    for reg in inventory["registrations"]:
        pkey = str(reg.get("key") or "")
        old_aid = str(reg.get("assetId") or inventory["assetId"])
        if not pkey:
            continue
        # Remove old children first (Craftland blocks parent removal while children exist)
        for ch in reg.get("children") or []:
            if not isinstance(ch, dict):
                continue
            ckey = str(ch.get("key") or "")
            if not ckey:
                continue
            try:
                client.call_tool(
                    "fc-asset-registration-remove",
                    {
                        "registrationType": "ui",
                        "key": pkey,
                        "assetId": old_aid,
                        "childKey": ckey,
                        "dryRun": False,
                    },
                )
            except Exception as exc:
                rewire_warnings.append(
                    {"type": "reg-remove-child-warn", "message": f"Could not remove old child reg {pkey}.{ckey}: {exc}"}
                )

        try:
            client.call_tool(
                "fc-asset-registration-remove",
                {"registrationType": "ui", "key": pkey, "assetId": old_aid, "dryRun": False},
            )
        except Exception as exc:
            rewire_warnings.append(
                {"type": "reg-remove-parent-warn", "message": f"Could not remove old parent reg {pkey}: {exc}"}
            )

        client.call_tool(
            "fc-asset-registration-upsert",
            {"registrationType": "ui", "assetId": new_ui_id, "key": pkey, "dryRun": False},
        )
        migrated_parent_keys.append(pkey)
        rewired_counts["parentRegistrations"] += 1

        plan_ids_by_name: dict[str, list[str]] = {}
        for pent in plan.get("entities") or []:
            pname = str(pent.get("name") or "")
            pid = str(pent.get("id") or "")
            if pname and pid:
                plan_ids_by_name.setdefault(pname, []).append(pid)

        for ch in reg.get("children") or []:
            if not isinstance(ch, dict):
                continue
            ckey = str(ch.get("key") or "")
            old_cid = str(ch.get("childId") or "")
            ov_reg = by_reg_override.get(ckey) if isinstance(by_reg_override, dict) else None
            if isinstance(ov_reg, dict) and ov_reg.get("action") == "remove":
                continue
            new_cid = None
            if isinstance(ov_reg, dict):
                if ov_reg.get("targetPlanId"):
                    new_cid = plan_to_new_id.get(str(ov_reg["targetPlanId"]))
                elif ov_reg.get("targetName"):
                    named_pids = plan_ids_by_name.get(str(ov_reg["targetName"])) or []
                    if len(named_pids) == 1:
                        new_cid = plan_to_new_id.get(named_pids[0])
            if not new_cid:
                new_cid = old_to_new_id.get(old_cid)
            if not new_cid:
                continue
            client.call_tool(
                "fc-asset-registration-upsert",
                {
                    "registrationType": "ui",
                    "assetId": new_ui_id,
                    "key": pkey,
                    "childId": new_cid,
                    "childKey": ckey,
                    "dryRun": False,
                },
            )
            rewired_counts["childRegistrations"] += 1

    # Step 4: Fast post-replace audit
    audit = audit_replaced_ui(
        client=client,
        new_ui_id=new_ui_id,
        expected_reg_keys=migrated_parent_keys,
        expected_entity_ref_targets=remapped_entity_ref_targets,
    )

    # Optional snapshot
    snapshot_bytes: bytes | None = None
    if take_snapshot:
        try:
            import base64
            client.call_tool("asset-open", {"assetId": new_ui_path})
            time.sleep(1.0)
            raw_snap = client.rpc("tools/call", {"name": "ui-snapshot", "arguments": {}})
            if isinstance(raw_snap, dict):
                for item in raw_snap.get("content", []):
                    if isinstance(item, dict) and item.get("type") == "image" and item.get("data"):
                        snapshot_bytes = base64.b64decode(item["data"])
                        break
        except Exception as exc:
            rewire_warnings.append({"type": "snapshot-warn", "message": f"ui-snapshot skipped/failed: {exc}"})

    status = "CLEAN" if (len(unresolved_items) == 0 and audit["auditPassed"] and not remote_manual_note) else "NEEDS_AGENT_REWIRE"
    rollback_cmd = (
        f'uv run --with pillow python .agents/skills/game-ui-preview/scripts/export_craftland_ui.py --rollback "{rollback_manifest_rel}"'
    )

    todo_payload = {
        "schemaVersion": 1,
        "status": status,
        "timestamp": ts,
        "oldUi": {"assetId": inventory["assetId"], "uiPath": inventory["assetPath"]},
        "newUi": {"uiId": new_ui_id, "uiPath": new_ui_path, "rootId": new_root_id},
        "backupInfo": {
            "isLocalMode": is_local_mode,
            "backupUiPath": backup_ui_rel,
            "backupMetaPath": backup_meta_rel,
            "rollbackManifestPath": rollback_manifest_rel,
            "rollbackCommand": rollback_cmd,
            "remoteManualBackupNote": remote_manual_note,
        },
        "matchStats": match_res["stats"],
        "rewiredCounts": rewired_counts,
        "audit": audit,
        "unresolvedItems": unresolved_items,
        "preexistingDangling": match_res["preexistingDangling"],
        "affectedScripts": match_res["affectedScripts"],
        "entityIdMap": old_to_new_id,
        "warnings": rewire_warnings,
    }
    handoff_prompt = build_agent_handoff_prompt(todo_path, todo_payload)
    todo_payload["agentHandoffPrompt"] = handoff_prompt
    todo_path.write_text(json.dumps(todo_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    try:
        todo_rel = todo_path.relative_to(resolved_proj).as_posix()
    except ValueError:
        todo_rel = todo_path.as_posix()

    return {
        "replaced": True,
        "status": status,
        "uiId": new_ui_id,
        "uiPath": new_ui_path,
        "rootId": new_root_id,
        "verifiedEntityCount": mcp_res["verifiedEntityCount"],
        "backupPath": backup_ui_rel,
        "rollbackManifestPath": rollback_manifest_rel,
        "rollbackCommand": rollback_cmd,
        "remoteManualBackupNote": remote_manual_note,
        "rewireTodoPath": todo_rel,
        "agentHandoffPrompt": handoff_prompt,
        "rewireReport": {
            "status": status,
            "matchStats": match_res["stats"],
            "rewiredCounts": rewired_counts,
            "audit": audit,
            "unresolvedItems": unresolved_items,
            "preexistingDangling": match_res["preexistingDangling"],
            "affectedScripts": match_res["affectedScripts"],
        },
        "mcpWarnings": list(mcp_res.get("mcpWarnings") or []) + [w["message"] for w in rewire_warnings],
        "snapshotBytes": snapshot_bytes,
    }


def rollback_ui_replacement(
    manifest_path: Path,
    client: Any,
    project_root: Path | None = None,
) -> dict[str, Any]:
    """Restore a backed-up .ui file and its FC asset + child registrations."""
    resolved_manifest = manifest_path.resolve()
    if not resolved_manifest.is_file():
        raise FileNotFoundError(f"Rollback manifest not found: {resolved_manifest}")
    manifest = json.loads(resolved_manifest.read_text(encoding="utf-8"))

    if project_root is not None:
        resolved_proj = project_root.resolve()
    else:
        detected_proj: Path | None = None
        for anc in resolved_manifest.parents:
            if (anc / "main.gproj").is_file() or (anc / "Assets").is_dir():
                detected_proj = anc
                break
        resolved_proj = (detected_proj or resolved_manifest.parents[2]).resolve()

    def _resolve_backup_path(raw_p: str) -> Path:
        p_obj = Path(raw_p)
        if p_obj.is_absolute():
            return p_obj.resolve()
        return (resolved_proj / _normalize_rel_path(raw_p)).resolve()

    orig_rel = _normalize_rel_path(str(manifest["originalUiPath"]))
    orig_asset_id = str(manifest["originalAssetId"])
    backup_ui_rel = manifest.get("backupUiPath")
    backup_meta_rel = manifest.get("backupMetaPath")
    is_local = bool(manifest.get("isLocalMode", True))

    if is_local and backup_ui_rel:
        orig_ui_abs = (resolved_proj / orig_rel).resolve()
        backup_ui_abs = _resolve_backup_path(str(backup_ui_rel))
        if not backup_ui_abs.is_file():
            raise FileNotFoundError(f"Backup .ui file missing: {backup_ui_abs}")

        ts_rev = time.strftime("%Y%m%d_%H%M%S")
        backup_dir = backup_ui_abs.parent
        backup_dir.mkdir(parents=True, exist_ok=True)
        if orig_ui_abs.is_file():
            shutil.move(str(orig_ui_abs), str(backup_dir / f"{orig_ui_abs.stem}_reverted_{ts_rev}.ui"))
        orig_meta_abs = Path(str(orig_ui_abs) + ".meta")
        if orig_meta_abs.is_file():
            shutil.move(str(orig_meta_abs), str(backup_dir / f"{orig_ui_abs.stem}_reverted_{ts_rev}.ui.meta"))

        shutil.move(str(backup_ui_abs), str(orig_ui_abs))
        if backup_meta_rel:
            backup_meta_abs = _resolve_backup_path(str(backup_meta_rel))
            if backup_meta_abs.is_file():
                shutil.move(str(backup_meta_abs), str(orig_meta_abs))

        try:
            orig_dir_rel = orig_ui_abs.parent.relative_to(resolved_proj).as_posix()
            bkp_dir_rel = backup_dir.relative_to(resolved_proj).as_posix()
        except ValueError:
            orig_dir_rel = orig_ui_abs.parent.as_posix()
            bkp_dir_rel = backup_dir.as_posix()
        try:
            client.call_tool("asset-refresh", {"targets": [orig_dir_rel, bkp_dir_rel], "saveBefore": False})
        except Exception:
            pass

    # Restore exact FC registrations
    reg_list = client.call_tool("fc-asset-registration-list", {})
    current_regs = (reg_list.get("registrations") or []) if isinstance(reg_list, dict) else []
    saved_regs = manifest.get("registrations") or []
    saved_keys = {str(r.get("key") or "") for r in saved_regs if isinstance(r, dict) and r.get("key")}

    for cur in current_regs:
        if not isinstance(cur, dict) or cur.get("registrationType") != "ui":
            continue
        pkey = str(cur.get("key") or "")
        if pkey not in saved_keys:
            continue
        cur_aid = str(cur.get("assetId") or "")
        for ch in cur.get("children") or []:
            if isinstance(ch, dict) and ch.get("key"):
                try:
                    client.call_tool(
                        "fc-asset-registration-remove",
                        {"registrationType": "ui", "key": pkey, "assetId": cur_aid, "childKey": ch["key"], "dryRun": False},
                    )
                except Exception:
                    pass
        try:
            client.call_tool(
                "fc-asset-registration-remove",
                {"registrationType": "ui", "key": pkey, "assetId": cur_aid, "dryRun": False},
            )
        except Exception:
            pass

    restored_children = 0
    for sreg in saved_regs:
        if not isinstance(sreg, dict) or not sreg.get("key"):
            continue
        pkey = str(sreg["key"])
        client.call_tool(
            "fc-asset-registration-upsert",
            {"registrationType": "ui", "assetId": orig_asset_id, "key": pkey, "dryRun": False},
        )
        for ch in sreg.get("children") or []:
            if not isinstance(ch, dict) or not ch.get("key") or not ch.get("childId"):
                continue
            client.call_tool(
                "fc-asset-registration-upsert",
                {
                    "registrationType": "ui",
                    "assetId": orig_asset_id,
                    "key": pkey,
                    "childId": ch["childId"],
                    "childKey": ch["key"],
                    "dryRun": False,
                },
            )
            restored_children += 1

    return {
        "ok": True,
        "restoredUiPath": orig_rel,
        "restoredAssetId": orig_asset_id,
        "restoredParentRegistrations": len(saved_regs),
        "restoredChildRegistrations": restored_children,
    }
