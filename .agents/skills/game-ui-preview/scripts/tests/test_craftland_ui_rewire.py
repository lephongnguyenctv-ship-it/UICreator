#!/usr/bin/env python3
"""Unit & mock-MCP integration tests for Craftland UI Replace, Backup & Rewire."""

from __future__ import annotations

import copy
import http.server
import json
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.request

_SCRIPTS_DIR = Path(__file__).resolve().parents[1]
_REPO_ROOT = _SCRIPTS_DIR.parents[3]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import craftland_ui_rewire as rewire
import export_craftland_ui as exp
import slice_sprites as ss


SAMPLE_UI_SUFFIX = '\n//"{FE:{"v":"1.19","c":{"FF":5001},"s":100}\n'


def _make_sample_old_ui_doc() -> dict:
    return {
        "_entityName": "DemoHud",
        "_tag": {"type": "UIRootEntity"},
        "_entityId": "rootOld1",
        "propsData": {
            "activeSelf": True,
            "transform": {
                "anchorMin": {"x": 0, "y": 0},
                "anchorMax": {"x": 0, "y": 0},
                "pivot": {"x": 0.5, "y": 0.5},
                "anchoredPosition": {"x": 750, "y": 375},
                "sizeDelta": {"x": 1500, "y": 750},
                "rotate": 0,
            },
        },
        "ecaScripts": [
            {
                "fileId": "scr-root-1",
                "filePath": "Assets\\Scripts\\Utils\\CustomUIUtils.fcg",
                "_tag": {"type": "GFileRefer"},
                "fileType": "ugcscript",
            }
        ],
        "ecaProps": {"CustomHud": {}, "Entity": {}},
        "componentList": [],
        "children": [
            {
                "_entityName": "SlotCard",
                "_tag": {"type": "UIEmptyEntity"},
                "_entityId": "slotOld1",
                "propsData": {"activeSelf": True, "transform": {}},
                "ecaScripts": [],
                "componentList": ["CustomComponent25679150"],
                "ecaProps": {
                    "CustomComponent25679150": {
                        "PROP_ICON": {
                            "entityId": "iconOld1",
                            "fileId": "old-ui-asset-id",
                            "_tag": {"type": "EntityRefer"},
                        },
                        "PROP_DANGLING": {
                            "entityId": "missingOld",
                            "fileId": "old-ui-asset-id",
                            "_tag": {"type": "EntityRefer"},
                        },
                    }
                },
                "children": [
                    {
                        "_entityName": "ItemSprite",
                        "_tag": {"type": "UIImageEntity"},
                        "_entityId": "iconOld1",
                        "propsData": {"activeSelf": False, "transform": {}},
                        "ecaScripts": [],
                        "componentList": [],
                        "ecaProps": {},
                        "children": [],
                    },
                    {
                        "_entityName": "ActionBtn",
                        "_tag": {"type": "UIButtonEntity"},
                        "_entityId": "btnOld01",
                        "propsData": {
                            "activeSelf": True,
                            "transform": {},
                            "button": {
                                "clickHandlers": [
                                    {
                                        "type": "ugcscript",
                                        "fileID": "scr-root-1",
                                        "funcKey": "OnActionClick",
                                        "eventName": "OnClick",
                                    }
                                ]
                            },
                        },
                        "ecaScripts": [],
                        "componentList": [],
                        "ecaProps": {
                            "HudButtonWidget": {
                                "PROP_45691568": {"type": "CustomEnum90516480", "value": "E84920815"}
                            }
                        },
                        "children": [],
                    },
                ],
            }
        ],
    }


def _make_matching_plan(*, rename_btn: str | None = None, drop_btn: bool = False, extra_id_dup: bool = False) -> dict:
    entities = [
        {
            "id": "p_root",
            "parentId": None,
            "entityType": "UIRootEntity",
            "name": "DemoHud",
            "sourceEntityId": "rootOld1",
            "activeSelf": True,
            "priority": 0,
            "alpha": 100,
            "transform": {
                "rotate": 0,
                "anchorMin": {"x": 0, "y": 0},
                "anchorMax": {"x": 0, "y": 0},
                "pivot": {"x": 0.5, "y": 0.5},
                "anchoredPosition": {"x": 750, "y": 375},
                "sizeDelta": {"x": 1500, "y": 750},
            },
        },
        {
            "id": "p_slot",
            "parentId": "p_root",
            "entityType": "UIEmptyEntity",
            "name": "SlotCard",
            "sourceEntityId": "slotOld1",
            "activeSelf": True,
            "priority": 10,
            "alpha": 100,
            "transform": {
                "rotate": 0,
                "anchorMin": {"x": 0.5, "y": 0.5},
                "anchorMax": {"x": 0.5, "y": 0.5},
                "pivot": {"x": 0.5, "y": 0.5},
                "anchoredPosition": {"x": 0, "y": 0},
                "sizeDelta": {"x": 120, "y": 120},
            },
        },
        {
            "id": "p_icon",
            "parentId": "p_slot",
            "entityType": "UIImageEntity",
            "name": "ItemSprite",
            "sourceEntityId": "iconOld1",
            "activeSelf": False,
            "priority": 20,
            "alpha": 100,
            "transform": {
                "rotate": 0,
                "anchorMin": {"x": 0.5, "y": 0.5},
                "anchorMax": {"x": 0.5, "y": 0.5},
                "pivot": {"x": 0.5, "y": 0.5},
                "anchoredPosition": {"x": 0, "y": 0},
                "sizeDelta": {"x": 75, "y": 75},
            },
            "image": {
                "sliceId": "ws_t_34_m_ws_icon_square",
                "fileId": "b063b0439839b3d97a8fd2aa6a57ef8b",
                "assetPath": "lib://fftextures/WorkshopIconLibrary/T_34_M_WS_ICON_SQUARE.png",
                "color": "#FFFFFF",
                "fillType": 0,
            },
        },
    ]
    if not drop_btn:
        entities.append(
            {
                "id": "p_btn",
                "parentId": "p_slot",
                "entityType": "UIButtonEntity",
                "name": rename_btn or "ActionBtn",
                "sourceEntityId": None if rename_btn else "btnOld01",
                "activeSelf": True,
                "priority": 30,
                "alpha": 0,
                "transform": {
                    "rotate": 0,
                    "anchorMin": {"x": 0, "y": 0},
                    "anchorMax": {"x": 1, "y": 1},
                    "pivot": {"x": 0.5, "y": 0.5},
                    "anchoredPosition": {"x": 0, "y": 0},
                    "sizeDelta": {"x": 0, "y": 0},
                },
                "button": {
                    "sliceId": "ws_t_34_m_ws_icon_square",
                    "fileId": "b063b0439839b3d97a8fd2aa6a57ef8b",
                    "assetPath": "lib://fftextures/WorkshopIconLibrary/T_34_M_WS_ICON_SQUARE.png",
                    "normal": "#FFFFFF",
                    "highlight": "#FFFFFF",
                    "pressed": "#C5C5C5",
                    "disabled": "#808080",
                    "fillType": 1,
                    "disableCollider": False,
                },
            }
        )
    if extra_id_dup:
        entities.append(
            {
                "id": "p_dup",
                "parentId": "p_slot",
                "entityType": "UIImageEntity",
                "name": "ItemSpriteCopy",
                "sourceEntityId": "iconOld1",
                "sourceEntityIdAmbiguous": True,
                "activeSelf": True,
                "priority": 40,
                "alpha": 100,
                "transform": entities[2]["transform"],
                "image": entities[2]["image"],
            }
        )
        entities[2]["sourceEntityIdAmbiguous"] = True
    return {
        "format": "craftland-ui-entity-plan/v2",
        "slug": "demo-hud",
        "view": "main",
        "canvas": {"width": 1500, "height": 750},
        "entities": entities,
        "warnings": [],
    }


class MockCraftlandMcpServer:
    """In-memory + local-disk Craftland MCP simulator for end-to-end replace/rewire/rollback tests."""

    def __init__(self, project_root: Path | None = None, *, editor_session_active: bool = False) -> None:
        self.project_root = project_root
        self.editor_session_active = editor_session_active
        self.assets: dict[str, dict] = {}  # assetId -> {id, path, doc, suffix}
        self.path_to_id: dict[str, str] = {}
        self.registrations: list[dict] = []
        self.counter = 0
        self.refresh_calls: list[list[str]] = []
        self.server: http.server.ThreadingHTTPServer | None = None
        self.thread: threading.Thread | None = None
        self.url: str = ""

    def seed_ui(self, asset_id: str, rel_path: str, doc: dict, suffix: str = SAMPLE_UI_SUFFIX, *, write_disk: bool = True) -> None:
        norm = rel_path.replace("\\", "/")
        self.assets[asset_id] = {
            "id": asset_id,
            "path": norm,
            "doc": copy.deepcopy(doc),
            "suffix": suffix,
        }
        self.path_to_id[norm.lower()] = asset_id
        if write_disk and self.project_root is not None:
            p = (self.project_root / norm).resolve()
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(rewire.serialize_craftland_ui_with_suffix(doc, suffix), encoding="utf-8")
            Path(str(p) + ".meta").write_text(json.dumps({"fileId": asset_id}, indent=2) + "\n", encoding="utf-8")

    def seed_registration(self, key: str, asset_id: str, asset_path: str, children: list[dict]) -> None:
        self.registrations.append(
            {
                "registrationType": "ui",
                "mode": "nested",
                "key": key,
                "assetId": asset_id,
                "assetPath": asset_path.replace("/", "\\"),
                "assetType": "ui",
                "assetExists": True,
                "generatedFcType": "CustomHudAssetID",
                "generatedKeyEnum": "EResKeyUI",
                "generatedStaticEnum": "EResUI",
                "stale": False,
                "children": copy.deepcopy(children),
            }
        )

    def _next_id(self, prefix: str = "id") -> str:
        self.counter += 1
        return f"{prefix}_{self.counter:04d}"

    def _find_asset(self, asset_ref: str) -> dict | None:
        if asset_ref in self.assets:
            return self.assets[asset_ref]
        aid = self.path_to_id.get(asset_ref.replace("\\", "/").lstrip("/").lower())
        return self.assets.get(aid) if aid else None

    def _flatten_entities(self, node: dict, parent_id: str | None = None) -> list[dict]:
        eid = node.get("_entityId")
        pd = node.get("propsData") or {}
        btn = pd.get("button") if isinstance(pd.get("button"), dict) else {}
        item = {
            "id": eid,
            "parentId": parent_id,
            "name": node.get("_entityName"),
            "entityType": (node.get("_tag") or {}).get("type"),
            "activeSelf": pd.get("activeSelf", True),
            "scripts": [s.get("fileId") for s in (node.get("ecaScripts") or []) if isinstance(s, dict) and s.get("fileId")],
            "componentList": list(node.get("componentList") or []),
            "ecaProps": copy.deepcopy(node.get("ecaProps") or {}),
            "button.clickHandlers": copy.deepcopy(btn.get("clickHandlers") or []),
        }
        out = [item]
        for ch in node.get("children") or []:
            if isinstance(ch, dict):
                out.extend(self._flatten_entities(ch, eid))
        return out

    def _find_node(self, node: dict, entity_id: str) -> dict | None:
        if node.get("_entityId") == entity_id:
            return node
        for ch in node.get("children") or []:
            if isinstance(ch, dict):
                hit = self._find_node(ch, entity_id)
                if hit is not None:
                    return hit
        return None

    def _refresh_disk(self) -> None:
        if self.project_root is None:
            return
        # Sync disk .ui files back into mock asset store (simulates Craftland asset-refresh)
        new_assets: dict[str, dict] = {}
        new_path_to_id: dict[str, str] = {}
        assets_dir = self.project_root / "Assets"
        if assets_dir.is_dir():
            for ui_file in assets_dir.rglob("*.ui"):
                rel = ui_file.resolve().relative_to(self.project_root.resolve()).as_posix()
                if "/_Backup/" in f"/{rel}/":
                    # Backed-up files keep separate asset IDs if any
                    continue
                meta_p = Path(str(ui_file) + ".meta")
                fid = None
                if meta_p.is_file():
                    fid = json.loads(meta_p.read_text(encoding="utf-8")).get("fileId")
                if not fid:
                    fid = self.path_to_id.get(rel.lower()) or self._next_id("reimport")
                doc, suffix = rewire.parse_craftland_ui_with_suffix(ui_file.read_text(encoding="utf-8"))
                new_assets[fid] = {"id": fid, "path": rel, "doc": doc, "suffix": suffix}
                new_path_to_id[rel.lower()] = fid
        # Keep non-disk remote-only assets if any
        for aid, obj in self.assets.items():
            if aid not in new_assets and not (self.project_root / obj["path"]).is_file():
                # Only retain if it wasn't moved to _Backup
                if self.path_to_id.get(obj["path"].lower()) == aid:
                    pass
        if new_assets:
            self.assets = new_assets
            self.path_to_id = new_path_to_id

    def handle_tool(self, name: str, args: dict) -> dict | str:
        if name == "asset-get":
            asset = self._find_asset(str(args.get("assetId") or ""))
            if not asset:
                raise RuntimeError(f"Asset not found: {args.get('assetId')}")
            res = {"id": asset["id"], "path": asset["path"], "name": Path(asset["path"]).name}
            if str(args.get("withEntities", "false")).lower() == "true":
                res["entities"] = self._flatten_entities(asset["doc"])
            return res

        if name == "read-raw-asset":
            asset = self._find_asset(str(args.get("assetId") or ""))
            if not asset:
                raise RuntimeError(f"Asset not found: {args.get('assetId')}")
            return rewire.serialize_craftland_ui_with_suffix(asset["doc"], asset["suffix"])

        if name == "asset-list":
            if args.get("assetType") == "ui":
                rows = [[a["id"], Path(a["path"]).name, a["path"], "", False] for a in self.assets.values()]
                return {"totalPages": 1, "headers": ["id", "name", "path", "description", "readonly"], "contents": rows}
            return {"totalPages": 1, "headers": ["id", "name", "path", "description", "readonly"], "contents": []}

        if name == "ui-create":
            dir_p = str(args.get("directoryPath") or "Assets/HUDs").strip("/")
            uname = str(args.get("name") or "NewUI")
            rel = f"{dir_p}/{uname}.ui"
            aid = self._next_id("new-ui-asset")
            root_id = self._next_id("root")
            doc = {
                "_entityName": uname,
                "_tag": {"type": "UIRootEntity"},
                "_entityId": root_id,
                "propsData": {"activeSelf": True, "transform": {}},
                "ecaScripts": [],
                "ecaProps": {"CustomHud": {}, "Entity": {}},
                "componentList": [],
                "children": [],
            }
            self.seed_ui(aid, rel, doc, suffix=SAMPLE_UI_SUFFIX, write_disk=self.project_root is not None)
            return {"id": aid, "path": rel}

        if name == "asset-entity-create":
            asset = self._find_asset(str(args["assetId"]))
            parent = self._find_node(asset["doc"], str(args["parentId"]))
            eid = self._next_id("ent")
            node = {
                "_entityName": args["name"],
                "_tag": {"type": args["type"]},
                "_entityId": eid,
                "propsData": {"activeSelf": True, "transform": {}},
                "ecaScripts": [],
                "ecaProps": {},
                "componentList": [],
                "children": [],
            }
            parent.setdefault("children", []).append(node)
            return {"id": eid}

        if name == "asset-entity-search":
            asset = self._find_asset(str(args["assetId"]))
            parent_id = str(args.get("parentId") or "")
            target_name = str(args.get("name") or "")
            hits = [
                e
                for e in self._flatten_entities(asset["doc"])
                if e["parentId"] == parent_id and e["name"] == target_name
            ]
            return {"results": [{"id": h["id"]} for h in hits]}

        if name == "asset-entity-update":
            asset = self._find_asset(str(args["assetId"]))
            eids = args["entityIds"] if isinstance(args["entityIds"], list) else [args["entityIds"]]
            props = args["properties"] or {}
            # Simulate Craftland MCP rejecting dynamic ecaProps.* keys (forcing local fallback test!)
            for k in props:
                if k.startswith("ecaProps."):
                    raise RuntimeError(f"Unsupported dynamic property path: {k}")
            for eid in eids:
                node = self._find_node(asset["doc"], str(eid))
                if not node:
                    continue
                for k, v in props.items():
                    if k == "name":
                        node["_entityName"] = v
                    elif k == "activeSelf":
                        node.setdefault("propsData", {})["activeSelf"] = bool(v)
                    elif k == "button.clickHandlers":
                        node.setdefault("propsData", {}).setdefault("button", {})["clickHandlers"] = copy.deepcopy(v)
                    else:
                        node.setdefault("propsData", {})[k] = v
            return {"success": True}

        if name == "entity-eca-script-update":
            asset = self._find_asset(str(args["assetId"]))
            node = self._find_node(asset["doc"], str(args["entityId"]))
            node["ecaScripts"] = [{"fileId": fid, "fileType": "ugcscript"} for fid in args["scriptFileIds"]]
            return {"success": True}

        if name == "asset-entity-update-components":
            asset = self._find_asset(str(args["assetId"]))
            node = self._find_node(asset["doc"], str(args["entityId"]))
            node["componentList"] = list(args["components"])
            return {"success": True}

        if name == "asset-save":
            asset = self._find_asset(str(args["assetId"]))
            if self.project_root is not None:
                p = (self.project_root / asset["path"]).resolve()
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(rewire.serialize_craftland_ui_with_suffix(asset["doc"], asset["suffix"]), encoding="utf-8")
            return {"success": True}

        if name == "asset-refresh":
            self.refresh_calls.append(list(args.get("targets") or []))
            self._refresh_disk()
            return {"success": True}

        if name == "definition-get":
            if args.get("key") == "CustomComponent25679150":
                return {
                    "key": "CustomComponent25679150",
                    "label": "ItemBackpackComponent",
                    "isPartial": False,
                    "properties": [
                        {"name": "PROP_ICON", "label": "ItemSprite", "type": "HudImageWidget"},
                        {"name": "PROP_DANGLING", "label": "MissingOldSlot", "type": "HudImageWidget"},
                    ],
                }
            raise RuntimeError("Not found")

        if name == "fc-asset-registration-list":
            # Compute live childExists / stale against self.assets
            out_regs = []
            for reg in self.registrations:
                r = copy.deepcopy(reg)
                asset = self.assets.get(r["assetId"])
                r["assetExists"] = asset is not None
                r["stale"] = asset is None
                valid_ids = {e["id"] for e in self._flatten_entities(asset["doc"])} if asset else set()
                for ch in r.get("children") or []:
                    ch["childExists"] = ch.get("childId") in valid_ids
                out_regs.append(r)
            return {"editorSessionActive": self.editor_session_active, "registrations": out_regs}

        if name == "fc-asset-registration-remove":
            if self.editor_session_active:
                raise RuntimeError("Resource Registration editor is open")
            key = args.get("key")
            aid = args.get("assetId")
            ckey = args.get("childKey")
            for idx, reg in enumerate(self.registrations):
                if reg["key"] == key and (not aid or reg["assetId"] == aid):
                    if ckey:
                        reg["children"] = [c for c in reg["children"] if c["key"] != ckey]
                        return {"success": True}
                    if reg["children"]:
                        raise RuntimeError("Cannot remove UI parent registration while children exist")
                    self.registrations.pop(idx)
                    return {"success": True}
            raise RuntimeError(f"Registration not found: {key}.{ckey}")

        if name == "fc-asset-registration-upsert":
            if self.editor_session_active:
                raise RuntimeError("Resource Registration editor is open")
            key = args.get("key") or "DemoHud"
            aid = args.get("assetId")
            cid = args.get("childId")
            ckey = args.get("childKey")
            asset = self._find_asset(str(aid))
            parent = next((r for r in self.registrations if r["key"] == key), None)
            if cid:
                if not parent:
                    raise RuntimeError(f"Parent registration {key} missing")
                parent["children"] = [c for c in parent["children"] if c["key"] != ckey]
                parent["children"].append(
                    {
                        "key": ckey,
                        "childId": cid,
                        "childExists": True,
                        "childName": ckey,
                        "generatedStaticEnum": f"EResUI{key}",
                        "generatedKeyEnum": f"EResKey{key}",
                    }
                )
            else:
                if parent:
                    parent["assetId"] = asset["id"]
                    parent["assetPath"] = asset["path"].replace("/", "\\")
                else:
                    self.seed_registration(key, asset["id"], asset["path"], [])
            return {"success": True}

        if name == "asset-entity-get":
            asset = self._find_asset(str(args["assetId"]))
            ents = self._flatten_entities(asset["doc"])
            hit = next((e for e in ents if e["id"] == args["entityId"]), None)
            if not hit:
                raise RuntimeError("Entity not found")
            return hit

        raise RuntimeError(f"Unsupported mock MCP tool: {name}")

    def start(self) -> str:
        parent_sim = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: object) -> None:
                return

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0") or 0)
                req = json.loads(self.rfile.read(length).decode("utf-8"))
                method = req.get("method")
                rid = req.get("id")
                if method == "initialize":
                    resp = {"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": "2025-03-26"}}
                elif method == "notifications/initialized":
                    self.send_response(202)
                    self.end_headers()
                    return
                elif method == "tools/call":
                    params = req.get("params") or {}
                    tname = params.get("name")
                    targs = params.get("arguments") or {}
                    try:
                        out = parent_sim.handle_tool(tname, targs)
                        text = out if isinstance(out, str) else json.dumps(out)
                        resp = {"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": text}]}}
                    except Exception as exc:
                        resp = {"jsonrpc": "2.0", "id": rid, "result": {"isError": True, "content": [{"type": "text", "text": str(exc)}]}}
                else:
                    resp = {"jsonrpc": "2.0", "id": rid, "result": {}}

                body = json.dumps(resp).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/mcp"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return self.url

    def stop(self) -> None:
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()


class CraftlandUiRewireTests(unittest.TestCase):
    def test_extractor_preserves_backpack_ids_inactive_and_opacity_zero_buttons(self) -> None:
        backpack_html = _REPO_ROOT / "previews" / "backpack" / "index.html"
        if not backpack_html.is_file():
            self.skipTest("previews/backpack/index.html not present")
        with tempfile.TemporaryDirectory() as td:
            # Copy pristine Backpack HTML without mutable user ui-edits.js/json so test stays deterministic
            iso_dir = Path(td) / "backpack"
            iso_dir.mkdir(parents=True)
            shutil.copy2(backpack_html, iso_dir / "index.html")
            for asset_name in ("pixel-ui-kit.css", "pixel-ui-kit.js", "gff-latin.css"):
                src_asset = backpack_html.parent / asset_name
                if src_asset.is_file():
                    shutil.copy2(src_asset, iso_dir / asset_name)
            src_cat_js = backpack_html.parent.parent / "_catalog" / "catalog-data.js"
            if src_cat_js.is_file():
                iso_cat = Path(td) / "_catalog"
                iso_cat.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_cat_js, iso_cat / "catalog-data.js")
            out_plan = Path(td) / "plan.json"
            plan = exp.extract_plan_with_playwright(
                page_path=iso_dir / "index.html",
                view_id="main",
                width=1500,
                height=750,
                out_plan_path=out_plan,
            )
        self.assertEqual(plan.get("importedUi"), "Assets/HUDs/Backpack.ui")
        self.assertEqual(plan.get("entityCount"), 82)
        by_sid = {e.get("sourceEntityId"): e for e in plan["entities"] if e.get("sourceEntityId")}
        self.assertEqual(len(by_sid), 82)
        self.assertFalse(by_sid["gmUHS7vT"]["activeSelf"])
        self.assertFalse(by_sid["vlcYTrB4"]["activeSelf"])
        self.assertEqual(by_sid["wdbiSI36"]["entityType"], "UIButtonEntity")
        self.assertEqual(by_sid["wdbiSI36"]["alpha"], 0)
        self.assertEqual(by_sid["TpcFL61e"]["entityType"], "UIImageEntity")

    def test_extractor_flags_duplicate_craftland_ids(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pdir = Path(td) / "dup-ui"
            pdir.mkdir(parents=True)
            (pdir / "pixel-ui-kit.css").write_text(".px-cl-root{position:relative;width:100%;height:100%;}.px-cl-node{position:absolute;}", encoding="utf-8")
            (pdir / "pixel-ui-kit.js").write_text("", encoding="utf-8")
            html_doc = """<!DOCTYPE html><html><body data-imported-ui="Assets/HUDs/Dup.ui">
            <div id="game-canvas" style="position:relative;width:1500px;height:750px;">
              <div class="px-hud-layer px-cl-root" data-ui-view="main" data-craftland-name="Dup" data-craftland-id="root1">
                <button class="px-cl-node px-btn" data-craftland-name="BtnA" data-craftland-id="dupBtn1" data-craftland-type="UIButtonEntity" style="position:absolute;left:20px;top:20px;width:80px;height:60px;"></button>
                <button class="px-cl-node px-btn" data-craftland-name="BtnB" data-craftland-id="dupBtn1" data-craftland-type="UIButtonEntity" style="position:absolute;left:120px;top:20px;width:80px;height:60px;"></button>
              </div>
            </div></body></html>"""
            page = pdir / "index.html"
            page.write_text(html_doc, encoding="utf-8")
            plan = exp.extract_plan_with_playwright(page, "main", 1500, 750, pdir / "plan.json")
        dups = [e for e in plan["entities"] if e.get("sourceEntityId") == "dupBtn1"]
        self.assertEqual(len(dups), 2)
        self.assertTrue(all(e.get("sourceEntityIdAmbiguous") for e in dups))
        self.assertTrue(any(w.get("type") == "duplicate-craftland-id" for w in plan.get("warnings", [])))

    def test_tiered_matcher_id_name_ambiguous_mismatch_and_mapping_override(self) -> None:
        inv = {
            "rootEntityId": "rootOld1",
            "entitiesById": {
                "rootOld1": {"entityId": "rootOld1", "name": "Demo", "entityType": "UIRootEntity"},
                "idMatch": {"entityId": "idMatch", "name": "RenamedOk", "entityType": "UIButtonEntity"},
                "nameMatch": {"entityId": "nameMatch", "name": "UniqueLabel", "entityType": "UITextEntity"},
                "dupName": {"entityId": "dupName", "name": "Icon", "entityType": "UIImageEntity"},
                "typeBad": {"entityId": "typeBad", "name": "Title", "entityType": "UIImageEntity"},
                "deleted": {"entityId": "deleted", "name": "OldGoneBtn", "entityType": "UIButtonEntity"},
            },
            "registrations": [
                {
                    "key": "Demo",
                    "children": [
                        {"key": "Btn", "childId": "idMatch", "childExists": True},
                        {"key": "Lbl", "childId": "nameMatch", "childExists": True},
                        {"key": "Dup", "childId": "dupName", "childExists": True},
                        {"key": "Tit", "childId": "typeBad", "childExists": True},
                        {"key": "Gone", "childId": "deleted", "childExists": True},
                    ],
                }
            ],
            "scriptAttachments": [],
            "componentAttachments": [],
            "clickHandlers": [],
            "customProps": [],
            "entityRefs": [],
            "affectedScripts": [],
            "componentLabels": {},
        }
        plan = {
            "entities": [
                {"id": "p0", "entityType": "UIRootEntity", "name": "Demo", "sourceEntityId": "rootOld1"},
                {"id": "p1", "entityType": "UIButtonEntity", "name": "NewBtnName", "sourceEntityId": "idMatch"},
                {"id": "p2", "entityType": "UITextEntity", "name": "UniqueLabel", "sourceEntityId": None},
                {"id": "p3", "entityType": "UIImageEntity", "name": "Icon", "sourceEntityId": None},
                {"id": "p4", "entityType": "UIImageEntity", "name": "Icon", "sourceEntityId": None},
                {"id": "p5", "entityType": "UITextEntity", "name": "Title", "sourceEntityId": "typeBad"},
            ]
        }
        m1 = rewire.match_bindings_to_plan(inv, plan)
        self.assertEqual(m1["entityMatches"]["idMatch"]["matchMethod"], "craftland-id")
        self.assertEqual(m1["entityMatches"]["nameMatch"]["matchMethod"], "name-exact")
        reasons = {u["childKey"]: u["reason"] for u in m1["unresolvedItems"]}
        self.assertEqual(reasons["Dup"], "ambiguous-duplicate-name")
        self.assertEqual(reasons["Tit"], "type-mismatch")
        self.assertEqual(reasons["Gone"], "deleted-or-renamed")

        # Explicit mapping override resolves Dup and removes Gone
        m2 = rewire.match_bindings_to_plan(
            inv,
            plan,
            mapping_overrides={
                "byEntityId": {
                    "dupName": {"targetPlanId": "p3"},
                    "typeBad": {"targetPlanId": "p5"},
                    "deleted": {"action": "remove"},
                }
            },
        )
        self.assertTrue(m2["stats"]["isClean"])
        self.assertEqual(m2["entityMatches"]["dupName"]["planId"], "p3")

    def test_replace_rewire_and_rollback_local_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            (proj / "main.gproj").write_text("{}", encoding="utf-8")
            (proj / "Assets" / "Scripts" / "HUDs").mkdir(parents=True)
            (proj / "Assets" / "Scripts" / "HUDs" / "HUDDemo.fcg").write_text(
                "var ui = EResUI.DemoHud\nvar b = EResUIDemoHud.ActionBtn\nvar c = thisEntity<ItemBackpackComponent>.ItemSprite\n",
                encoding="utf-8",
            )
            preview_dir = proj / "previews" / "demo-hud"
            preview_dir.mkdir(parents=True)

            mock = MockCraftlandMcpServer(proj)
            mock.seed_ui("old-ui-asset-id", "Assets/HUDs/DemoHud.ui", _make_sample_old_ui_doc())
            mock.seed_registration(
                "DemoHud",
                "old-ui-asset-id",
                "Assets/HUDs/DemoHud.ui",
                [
                    {"key": "SlotCard", "childId": "slotOld1", "childName": "SlotCard", "childEntityType": "UIEmptyEntity", "generatedStaticEnum": "EResUIDemoHud", "generatedKeyEnum": "EResKeyDemoHud"},
                    {"key": "ActionBtn", "childId": "btnOld01", "childName": "ActionBtn", "childEntityType": "UIButtonEntity", "generatedStaticEnum": "EResUIDemoHud", "generatedKeyEnum": "EResKeyDemoHud"},
                ],
            )
            url = mock.start()
            client = exp.CraftlandMcpClient(url)
            client.initialize()
            try:
                # 1. Clean 100% replace & rewire
                res = rewire.replace_and_rewire_ui(
                    plan=_make_matching_plan(),
                    client=client,
                    ui_directory="Assets/HUDs",
                    ui_name="DemoHud",
                    project_root=proj,
                    preview_dir=preview_dir,
                    apply_partial=True,
                )
                self.assertEqual(res["status"], "CLEAN")
                self.assertTrue((proj / res["backupPath"]).is_file())
                self.assertTrue((proj / res["backupPath"] + ".meta" if False else (proj / (res["backupPath"] + ".meta"))).is_file())
                self.assertTrue((proj / "Assets" / "HUDs" / "DemoHud.ui").is_file())
                self.assertEqual(res["rewireReport"]["audit"]["staleRegistrationCount"], 0)
                self.assertEqual(res["rewireReport"]["audit"]["brokenEntityRefCount"], 0)
                self.assertEqual(res["rewireReport"]["rewiredCounts"]["parentRegistrations"], 1)
                self.assertEqual(res["rewireReport"]["rewiredCounts"]["childRegistrations"], 2)
                self.assertEqual(res["rewireReport"]["rewiredCounts"]["ecaScriptsEntities"], 1)
                self.assertEqual(res["rewireReport"]["rewiredCounts"]["componentEntities"], 1)
                self.assertEqual(res["rewireReport"]["rewiredCounts"]["clickHandlerButtons"], 1)
                self.assertEqual(res["rewireReport"]["rewiredCounts"]["entityRefsRemapped"], 1)

                # Verify trailing //"{FE:... suffix and remapped ecaProps survived on disk
                new_raw = (proj / "Assets" / "HUDs" / "DemoHud.ui").read_text(encoding="utf-8")
                self.assertIn('//"{FE:', new_raw)
                new_doc, _ = rewire.parse_craftland_ui_with_suffix(new_raw)
                slot_node = new_doc["children"][0]
                icon_node = slot_node["children"][0]
                btn_node = slot_node["children"][1]
                self.assertEqual(
                    slot_node["ecaProps"]["CustomComponent25679150"]["PROP_ICON"]["entityId"],
                    icon_node["_entityId"],
                )
                self.assertEqual(
                    slot_node["ecaProps"]["CustomComponent25679150"]["PROP_ICON"]["fileId"],
                    res["uiId"],
                )
                self.assertEqual(btn_node["ecaProps"]["HudButtonWidget"]["PROP_45691568"]["value"], "E84920815")
                self.assertEqual(btn_node["propsData"]["button"]["clickHandlers"][0]["funcKey"], "OnActionClick")

                # 2. One-command rollback restores original assetId & registrations
                rb = rewire.rollback_ui_replacement(proj / res["rollbackManifestPath"], client, project_root=proj)
                self.assertEqual(rb["restoredAssetId"], "old-ui-asset-id")
                self.assertEqual(rb["restoredChildRegistrations"], 2)
                reg_after = client.call_tool("fc-asset-registration-list", {})
                self.assertEqual(reg_after["registrations"][0]["assetId"], "old-ui-asset-id")
                self.assertFalse(reg_after["registrations"][0]["stale"])
                self.assertTrue(all(c["childExists"] for c in reg_after["registrations"][0]["children"]))
            finally:
                client.close()
                mock.stop()

    def test_partial_replace_and_editor_session_lock_and_remote_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            (proj / "main.gproj").write_text("{}", encoding="utf-8")
            (proj / "Assets" / "Scripts").mkdir(parents=True)
            (proj / "Assets" / "Scripts" / "HUDDemo.fcg").write_text(
                "var b = EResUIDemoHud.ActionBtn\n",
                encoding="utf-8",
            )
            preview_dir = proj / "previews" / "demo-hud"
            preview_dir.mkdir(parents=True)

            # A. editorSessionActive=True must fail fast BEFORE moving any files
            mock_locked = MockCraftlandMcpServer(proj, editor_session_active=True)
            mock_locked.seed_ui("old-ui-asset-id", "Assets/HUDs/DemoHud.ui", _make_sample_old_ui_doc())
            mock_locked.seed_registration(
                "DemoHud",
                "old-ui-asset-id",
                "Assets/HUDs/DemoHud.ui",
                [{"key": "ActionBtn", "childId": "btnOld01", "childName": "ActionBtn", "childEntityType": "UIButtonEntity"}],
            )
            url_locked = mock_locked.start()
            client_locked = exp.CraftlandMcpClient(url_locked)
            client_locked.initialize()
            try:
                with self.assertRaises(RuntimeError) as ctx:
                    rewire.replace_and_rewire_ui(
                        plan=_make_matching_plan(),
                        client=client_locked,
                        ui_directory="Assets/HUDs",
                        ui_name="DemoHud",
                        project_root=proj,
                        preview_dir=preview_dir,
                    )
                self.assertIn("Resource Registration editor", str(ctx.exception))
                self.assertTrue((proj / "Assets" / "HUDs" / "DemoHud.ui").is_file())
            finally:
                client_locked.close()
                mock_locked.stop()

            # B. Partial replace (deleted ActionBtn -> emits rewire-todo.json + Agent Handoff Prompt)
            mock_partial = MockCraftlandMcpServer(proj, editor_session_active=False)
            mock_partial.seed_ui("old-ui-asset-id", "Assets/HUDs/DemoHud.ui", _make_sample_old_ui_doc())
            mock_partial.seed_registration(
                "DemoHud",
                "old-ui-asset-id",
                "Assets/HUDs/DemoHud.ui",
                [
                    {"key": "SlotCard", "childId": "slotOld1", "childName": "SlotCard", "childEntityType": "UIEmptyEntity", "generatedStaticEnum": "EResUIDemoHud"},
                    {"key": "ActionBtn", "childId": "btnOld01", "childName": "ActionBtn", "childEntityType": "UIButtonEntity", "generatedStaticEnum": "EResUIDemoHud"},
                ],
            )
            url_p = mock_partial.start()
            client_p = exp.CraftlandMcpClient(url_p)
            client_p.initialize()
            try:
                res = rewire.replace_and_rewire_ui(
                    plan=_make_matching_plan(drop_btn=True),
                    client=client_p,
                    ui_directory="Assets/HUDs",
                    ui_name="DemoHud",
                    project_root=proj,
                    preview_dir=preview_dir,
                    apply_partial=True,
                )
                self.assertEqual(res["status"], "NEEDS_AGENT_REWIRE")
                self.assertIn("craftland-ui-rewire", res["agentHandoffPrompt"])
                todo_data = json.loads((proj / res["rewireTodoPath"]).read_text(encoding="utf-8"))
                cats = {u["category"] for u in todo_data["unresolvedItems"]}
                self.assertIn("fc-widget-registration", cats)
                self.assertIn("button-click-handlers", cats)
                self.assertTrue(any("HUDDemo.fcg" in s["filePath"] for s in todo_data["affectedScripts"]))
            finally:
                client_p.close()
                mock_partial.stop()

            # C. Remote-only fallback (no local .ui on disk -> creates DemoHud_New_<ts>.ui)
            remote_proj = Path(td) / "RemoteClient"
            (remote_proj / "previews" / "demo-hud").mkdir(parents=True)
            mock_remote = MockCraftlandMcpServer(None)
            mock_remote.seed_ui("old-remote-id", "Assets/HUDs/RemoteHud.ui", _make_sample_old_ui_doc(), write_disk=False)
            mock_remote.seed_registration("RemoteHud", "old-remote-id", "Assets/HUDs/RemoteHud.ui", [])
            url_r = mock_remote.start()
            client_r = exp.CraftlandMcpClient(url_r)
            client_r.initialize()
            try:
                res_r = rewire.replace_and_rewire_ui(
                    plan=_make_matching_plan(),
                    client=client_r,
                    ui_directory="Assets/HUDs",
                    ui_name="RemoteHud",
                    project_root=remote_proj,
                    preview_dir=remote_proj / "previews" / "demo-hud",
                    apply_partial=True,
                )
                self.assertIn("Assets/HUDs/RemoteHud_New_", res_r["uiPath"])
                self.assertIsNotNone(res_r["remoteManualBackupNote"])
                self.assertEqual(res_r["status"], "NEEDS_AGENT_REWIRE")
            finally:
                client_r.close()
                mock_remote.stop()

    def test_studio_server_check_diff_and_replace_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            (proj / "main.gproj").write_text("{}", encoding="utf-8")
            pdir = proj / "previews" / "demo-hud"
            cat_dir = proj / "previews" / "_catalog"
            pdir.mkdir(parents=True)
            cat_dir.mkdir(parents=True)
            (cat_dir / "manifest.json").write_text(json.dumps({"slices": {}}), encoding="utf-8")
            (cat_dir / "catalog-data.js").write_text("window.SPRITE_CATALOG={slices:{}};", encoding="utf-8")
            (proj / "previews" / "index.html").write_text("<html></html>", encoding="utf-8")
            (pdir / "pixel-ui-kit.css").write_text(".px-cl-root{position:relative;width:100%;height:100%;}.px-cl-node{position:absolute;}", encoding="utf-8")
            (pdir / "pixel-ui-kit.js").write_text("", encoding="utf-8")
            (pdir / "index.html").write_text(
                """<!DOCTYPE html><html><body data-imported-ui="Assets/HUDs/DemoHud.ui">
                <div id="game-canvas" style="position:relative;width:1500px;height:750px;">
                  <div class="px-hud-layer px-cl-root" data-ui-view="main" data-craftland-name="DemoHud" data-craftland-id="rootOld1">
                    <div class="px-cl-node" data-craftland-name="SlotCard" data-craftland-id="slotOld1" data-craftland-type="UIEmptyEntity" style="position:absolute;left:10px;top:10px;width:120px;height:120px;">
                      <div class="px-cl-node px-cl-inactive" data-craftland-name="ItemSprite" data-craftland-id="iconOld1" data-craftland-type="UIImageEntity" data-craftland-active="false" style="position:absolute;left:10px;top:10px;width:75px;height:75px;background-color:#ffffff;"></div>
                      <button class="px-cl-node px-btn" data-craftland-name="ActionBtn" data-craftland-id="btnOld01" data-craftland-type="UIButtonEntity" style="position:absolute;left:0;top:0;width:120px;height:120px;opacity:0;"></button>
                    </div>
                  </div>
                </div></body></html>""",
                encoding="utf-8",
            )

            mock = MockCraftlandMcpServer(proj)
            mock.seed_ui("old-ui-asset-id", "Assets/HUDs/DemoHud.ui", _make_sample_old_ui_doc())
            mock.seed_registration(
                "DemoHud",
                "old-ui-asset-id",
                "Assets/HUDs/DemoHud.ui",
                [{"key": "ActionBtn", "childId": "btnOld01", "childName": "ActionBtn", "childEntityType": "UIButtonEntity"}],
            )
            mcp_url = mock.start()
            (proj / ".mcp.json").write_text(
                json.dumps({"mcpServers": {"craftland_studio": {"type": "http", "url": mcp_url}}}),
                encoding="utf-8",
            )

            # Start Studio server in-process on ephemeral port
            srv, _ = ss.create_studio_server(proj, cat_dir, port=0)
            srv_thread = threading.Thread(target=srv.serve_forever, daemon=True)
            srv_thread.start()
            base_url = f"http://127.0.0.1:{srv.server_address[1]}"

            def _post(path: str, payload: dict) -> dict:
                req = urllib.request.Request(
                    base_url + path,
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=30) as resp:
                    return json.loads(resp.read().decode("utf-8"))

            try:
                chk = _post("/api/check-export-target", {"uiDirectory": "Assets/HUDs", "uiName": "DemoHud"})
                self.assertTrue(chk["ok"])
                self.assertTrue(chk["exists"])
                self.assertEqual(chk["bindingSummary"]["childRegistrationCount"], 1)

                diff = _post(
                    "/api/preview-rewire-diff",
                    {"slug": "demo-hud", "view": "main", "uiDirectory": "Assets/HUDs", "uiName": "DemoHud"},
                )
                self.assertTrue(diff["ok"])
                self.assertTrue(diff["matchStats"]["isClean"])

                exp_res = _post(
                    "/api/export-craftland-ui",
                    {
                        "slug": "demo-hud",
                        "view": "main",
                        "uiDirectory": "Assets/HUDs",
                        "uiName": "DemoHud",
                        "replaceExisting": True,
                        "applyPartial": True,
                    },
                )
                self.assertTrue(exp_res["ok"])
                self.assertTrue(exp_res["replaced"])
                self.assertEqual(exp_res["status"], "CLEAN")
                self.assertTrue((proj / exp_res["backupPath"]).is_file())
            finally:
                srv.shutdown()
                srv.server_close()
                mock.stop()

    def test_rewire_compat_reg_override_custom_props_and_file_url_textures(self) -> None:
        # 1. Multi-type ECA compatibility (HudPanel allows UIPanelEntityV3 -> UIScrollViewEntity)
        self.assertTrue(rewire.is_entity_type_compatible("UIPanelEntityV3", "UIScrollViewEntity", "HudPanel"))
        self.assertFalse(rewire.is_entity_type_compatible("UIPanelEntityV3", "UITextEntity", "HudPanel"))
        self.assertTrue(rewire.is_entity_type_compatible("UIImageEntity", "UIButtonEntity", "HudWidget"))

        # 2. byRegistrationKey targetPlanId & unmatched customProps
        inventory = {
            "assetId": "ui_old",
            "assetPath": "Assets/HUDs/Test.ui",
            "rootEntityId": "root_old",
            "entitiesById": {
                "root_old": {"id": "root_old", "name": "Root", "entityType": "UIRootEntity"},
                "btn_old": {"id": "btn_old", "name": "OldBuy", "entityType": "UIButtonEntity"},
                "scalar_old": {"id": "scalar_old", "name": "ScalarWidget", "entityType": "UIImageEntity"},
            },
            "registrations": [
                {
                    "key": "TestHud",
                    "assetId": "ui_old",
                    "children": [
                        {
                            "key": "BtnBuy",
                            "childId": "btn_old",
                            "childExists": True,
                            "childName": "OldBuy",
                            "childEntityType": "UIButtonEntity",
                            "generatedStaticEnum": "TestHudWidget",
                        }
                    ],
                }
            ],
            "scriptAttachments": [],
            "componentAttachments": [],
            "clickHandlers": [],
            "entityRefs": [],
            "customProps": [
                {
                    "ownerEntityId": "scalar_old",
                    "ownerName": "ScalarWidget",
                    "componentKey": "comp_1",
                    "componentLabel": "MyComp",
                    "propKey": "prop_1",
                    "propLabel": "Speed",
                }
            ],
            "componentLabels": {"comp_1": "MyComp"},
            "affectedScripts": [],
        }
        plan = {
            "entities": [
                {"id": "p_root", "name": "Root", "entityType": "UIRootEntity", "sourceEntityId": "root_old"},
                {"id": "p_buy", "name": "NewBuy", "entityType": "UIButtonEntity"},
            ]
        }
        res = rewire.match_bindings_to_plan(
            inventory,
            plan,
            mapping_overrides={"byRegistrationKey": {"BtnBuy": {"targetPlanId": "p_buy"}}},
        )
        cats = [item["category"] for item in res["unresolvedItems"]]
        self.assertNotIn("fc-widget-registration", cats)
        self.assertIn("custom-ecaprops", cats)

        # 3. resolve_plan_textures_on_disk resolves file:/// and percent-encoded CSS URLs
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td)
            img_dir = proj / "Assets" / "Sprites"
            img_dir.mkdir(parents=True)
            img_file = img_dir / "My Icon.png"
            img_file.write_bytes(b"\x89PNG\r\n\x1a\n")
            (img_dir / "My Icon.png.meta").write_text(json.dumps({"fileId": "fid-my-icon-123"}), encoding="utf-8")

            tex_plan = {
                "entities": [
                    {
                        "id": "e1",
                        "name": "IconNode",
                        "entityType": "UIImageEntity",
                        "image": {
                            "assetPath": img_file.resolve().as_uri(),
                            "sliceId": "",
                            "fileId": None,
                        },
                    }
                ],
                "warnings": [],
            }
            warns = exp.resolve_plan_textures_on_disk(tex_plan, proj)
            self.assertEqual(tex_plan["entities"][0]["image"]["fileId"], "fid-my-icon-123")
            self.assertEqual(tex_plan["entities"][0]["image"]["assetPath"], "Assets/Sprites/My Icon.png")
            self.assertEqual([w for w in warns if w.get("type") == "unresolved-texture"], [])

    def test_rollback_supports_nested_assets_default_root_and_absolute_backup_path(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td) / "Proj"
            proj.mkdir(parents=True)
            (proj / "main.gproj").write_text("{}", encoding="utf-8")
            nested_ui_dir = proj / "Assets" / "HUDs" / "Shop"
            backup_dir = nested_ui_dir / "_Backup"
            ext_backup = Path(td) / "ExternalBackup"
            nested_ui_dir.mkdir(parents=True)
            backup_dir.mkdir(parents=True)
            ext_backup.mkdir(parents=True)

            orig_ui = nested_ui_dir / "Shop.ui"
            orig_ui.write_text('{"replaced":true}\n', encoding="utf-8")
            bkp_ui = ext_backup / "Shop_backup.ui"
            bkp_ui.write_text('{"original":true}\n', encoding="utf-8")

            manifest_path = backup_dir / "Shop_rollback.json"
            manifest_path.write_text(
                json.dumps(
                    {
                        "originalUiPath": "Assets/HUDs/Shop/Shop.ui",
                        "originalAssetId": "aid_shop",
                        "backupUiPath": bkp_ui.resolve().as_posix(),
                        "backupMetaPath": None,
                        "isLocalMode": True,
                        "registrations": [],
                    }
                ),
                encoding="utf-8",
            )

            class _DummyClient:
                def call_tool(self, name: str, args: dict) -> dict:
                    if name == "fc-asset-registration-list":
                        return {"registrations": []}
                    return {}

            # Call without project_root to verify ancestor detection finds Proj/ (not Assets/)
            res = rewire.rollback_ui_replacement(manifest_path, _DummyClient())
            self.assertTrue(res["ok"])
            self.assertEqual(json.loads(orig_ui.read_text(encoding="utf-8")), {"original": True})

    def test_export_text_styles_gradients_and_local_vs_remote_widget_gradients(self) -> None:
        grad_plan = {
            "format": "craftland-ui-entity-plan/v2",
            "entities": [
                {
                    "id": "plan_root",
                    "parentId": None,
                    "entityType": "UIRootEntity",
                    "name": "Root",
                    "activeSelf": True,
                    "priority": 0,
                    "alpha": 100,
                    "transform": {},
                },
                {
                    "id": "plan_title",
                    "parentId": "plan_root",
                    "entityType": "UITextEntity",
                    "name": "TitleTxt",
                    "activeSelf": True,
                    "priority": 10,
                    "alpha": 100,
                    "transform": {
                        "rotate": 0,
                        "anchorMin": {"x": 0.5, "y": 0.5},
                        "anchorMax": {"x": 0.5, "y": 0.5},
                        "pivot": {"x": 0.5, "y": 0.5},
                        "anchoredPosition": {"x": 0, "y": 100},
                        "sizeDelta": {"x": 400, "y": 80},
                    },
                    "text": {
                        "value": "CHECKPOINT 5!",
                        "font": "Default",
                        "fontSize": 70,
                        "color": "#FFFFFF",
                        "alignment": {"h": "center", "v": "middle"},
                        "lineSpacing": 4,
                        "bold": True,
                        "italic": True,
                        "underline": True,
                        "outline": True,
                        "outlineColor": "#B37100",
                        "outlineAlpha": 0.85,
                        "outlineWidth": 2,
                        "shadow": False,
                        "shadowColor": "#000000",
                        "overflow": 1,
                        "gradient": 1,
                        "gradientTop": {"r": 254, "g": 240, "b": 138, "a": 1},
                        "gradientBottom": {"r": 255, "g": 162, "b": 0, "a": 1},
                    },
                },
                {
                    "id": "plan_card",
                    "parentId": "plan_root",
                    "entityType": "UIImageEntity",
                    "name": "CardBg",
                    "activeSelf": True,
                    "priority": 20,
                    "alpha": 100,
                    "transform": {
                        "rotate": 0,
                        "anchorMin": {"x": 0.5, "y": 0.5},
                        "anchorMax": {"x": 0.5, "y": 0.5},
                        "pivot": {"x": 0.5, "y": 0.5},
                        "anchoredPosition": {"x": 0, "y": 0},
                        "sizeDelta": {"x": 244, "y": 314},
                    },
                    "image": {
                        "fileId": "b063b0439839b3d97a8fd2aa6a57ef8b",
                        "assetPath": "lib://fftextures/WorkshopIconLibrary/T_34_M_WS_ICON_SQUARE.png",
                        "color": "#FFFFFF",
                        "fillType": 1,
                        "reverse": {"x": False, "y": False},
                        "gradient": 1,
                        "gradientTop": {"r": 64, "g": 228, "b": 255, "a": 1},
                        "gradientBottom": {"r": 0, "g": 110, "b": 230, "a": 1},
                    },
                },
                {
                    "id": "plan_btn",
                    "parentId": "plan_root",
                    "entityType": "UIButtonEntity",
                    "name": "KeepRunningBtn",
                    "activeSelf": True,
                    "priority": 30,
                    "alpha": 100,
                    "transform": {
                        "rotate": 0,
                        "anchorMin": {"x": 0.5, "y": 0.5},
                        "anchorMax": {"x": 0.5, "y": 0.5},
                        "pivot": {"x": 0.5, "y": 0.5},
                        "anchoredPosition": {"x": 0, "y": -120},
                        "sizeDelta": {"x": 344, "y": 86},
                    },
                    "button": {
                        "fileId": "b063b0439839b3d97a8fd2aa6a57ef8b",
                        "assetPath": "lib://fftextures/WorkshopIconLibrary/T_34_M_WS_ICON_SQUARE.png",
                        "normal": "#FFFFFF",
                        "highlight": "#FFFFFF",
                        "pressed": "#C5C5C5",
                        "disabled": "#808080",
                        "fillType": 1,
                        "disableCollider": False,
                        "gradient": 1,
                        "gradientTop": {"r": 255, "g": 235, "b": 77, "a": 1},
                        "gradientBottom": {"r": 255, "g": 146, "b": 0, "a": 1},
                    },
                },
            ],
        }

        with tempfile.TemporaryDirectory() as td:
            # 1. Local disk project -> patches image/button gradients into .ui and refreshes MCP
            proj = Path(td) / "LocalProj"
            proj.mkdir(parents=True)
            mock_local = MockCraftlandMcpServer(proj)
            mock_local.assets["b063b0439839b3d97a8fd2aa6a57ef8b"] = {
                "id": "b063b0439839b3d97a8fd2aa6a57ef8b",
                "path": "lib://fftextures/WorkshopIconLibrary/T_34_M_WS_ICON_SQUARE.png",
                "doc": {},
                "suffix": "",
            }
            mock_local.path_to_id["lib://fftextures/workshopiconlibrary/t_34_m_ws_icon_square.png"] = (
                "b063b0439839b3d97a8fd2aa6a57ef8b"
            )
            url_l = mock_local.start()
            client_l = exp.CraftlandMcpClient(url_l)
            client_l.initialize()
            try:
                res_l = exp.apply_plan_to_craftland_mcp(
                    plan=grad_plan,
                    client=client_l,
                    ui_directory="Assets/HUDs/_Draft",
                    ui_name="GradDraft",
                    project_root=proj,
                )
                ui_file = proj / "Assets" / "HUDs" / "_Draft" / "GradDraft.ui"
                self.assertTrue(ui_file.is_file())
                raw_text = ui_file.read_text(encoding="utf-8")
                self.assertIn('//"{FE:', raw_text)
                doc, _ = rewire.parse_craftland_ui_with_suffix(raw_text)
                by_name = {c["_entityName"]: c["propsData"] for c in doc["children"]}

                title_pd = by_name["TitleTxt"]
                self.assertTrue(title_pd["text.fontStyle.bold"])
                self.assertTrue(title_pd["text.fontStyle.italic"])
                self.assertTrue(title_pd["text.fontStyle.underline"])
                self.assertTrue(title_pd["text.outline"])
                self.assertEqual(title_pd["text.outlineColor"], "#B37100")
                self.assertEqual(title_pd["text.outlineAlpha"], 0.85)
                self.assertEqual(title_pd["text.outlineOffset"], 2)
                self.assertEqual(title_pd["text.lineSpacing"], 4)
                self.assertEqual(title_pd["text.gradient"], 1)
                self.assertEqual(title_pd["text.gradientTop"], {"r": 254, "g": 240, "b": 138, "a": 1})
                self.assertEqual(title_pd["text.gradientBottom"], {"r": 255, "g": 162, "b": 0, "a": 1})

                card_img = by_name["CardBg"]["image"]
                self.assertEqual(card_img["gradient"], 1)
                self.assertEqual(card_img["gradientTop"], {"r": 64, "g": 228, "b": 255, "a": 1})
                self.assertEqual(card_img["gradientBottom"], {"r": 0, "g": 110, "b": 230, "a": 1})

                btn_comp = by_name["KeepRunningBtn"]["button"]
                self.assertEqual(btn_comp["gradient"], 1)
                self.assertEqual(btn_comp["gradientTop"], {"r": 255, "g": 235, "b": 77, "a": 1})
                self.assertEqual(btn_comp["gradientBottom"], {"r": 255, "g": 146, "b": 0, "a": 1})

                self.assertIn(["Assets/HUDs/_Draft/GradDraft.ui"], mock_local.refresh_calls)
                self.assertEqual(res_l["mcpWarnings"], [])
            finally:
                client_l.close()
                mock_local.stop()

            # 2. Remote-only MCP fallback -> falls back to midpoint tint + warning
            mock_remote = MockCraftlandMcpServer(None)
            mock_remote.assets["b063b0439839b3d97a8fd2aa6a57ef8b"] = {
                "id": "b063b0439839b3d97a8fd2aa6a57ef8b",
                "path": "lib://fftextures/WorkshopIconLibrary/T_34_M_WS_ICON_SQUARE.png",
                "doc": {},
                "suffix": "",
            }
            mock_remote.path_to_id["lib://fftextures/workshopiconlibrary/t_34_m_ws_icon_square.png"] = (
                "b063b0439839b3d97a8fd2aa6a57ef8b"
            )
            url_r = mock_remote.start()
            client_r = exp.CraftlandMcpClient(url_r)
            client_r.initialize()
            try:
                res_r = exp.apply_plan_to_craftland_mcp(
                    plan=grad_plan,
                    client=client_r,
                    ui_directory="Assets/HUDs/_Draft",
                    ui_name="RemoteGrad",
                    project_root=Path(td) / "NoLocalDir",
                )
                asset = mock_remote.assets[res_r["uiId"]]
                by_name_r = {c["_entityName"]: c["propsData"] for c in asset["doc"]["children"]}
                self.assertEqual(by_name_r["CardBg"]["image.color"], "#20A9F2")
                self.assertEqual(by_name_r["KeepRunningBtn"]["button.normal"], "#FFBE26")
                self.assertEqual(len(res_r["mcpWarnings"]), 2)
                self.assertTrue(all("remote-only MCP mode" in w for w in res_r["mcpWarnings"]))
            finally:
                client_r.close()
                mock_remote.stop()


if __name__ == "__main__":
    unittest.main()
