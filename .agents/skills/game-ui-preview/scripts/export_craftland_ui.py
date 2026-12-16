#!/usr/bin/env python3
"""Compile a UICreator HTML preview view into a Craftland Studio .ui draft asset via MCP.

Pipeline:
1. Run extract_craftland_plan.mjs (Playwright headless Chromium at 1500x750) to produce a
   deterministic craftland-ui-entity-plan/v2 JSON.
2. Resolve and validate all texture fileIds against <project_root>/Assets/**/*.png.meta
   and built-in lib://fftextures/WorkshopIconLibrary/... references.
3. In live mode (without --dry-run), connect to Craftland Studio's Streamable HTTP MCP
   server, create or update Assets/HUDs/_Draft/<Name>Draft.ui one entity at a time
   (preserving names, parent hierarchy, Y-up RectTransforms, fillType, tint, and text styles),
   save the asset, and audit the created entities via asset-get.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import tomllib
from typing import Any
import urllib.parse

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from build_gallery import detect_craftland_project_root


def slug_to_pascal_draft(slug: str) -> str:
    parts = [p for p in re.split(r"[-_\s]+", slug.strip()) if p]
    base = "".join(p[:1].upper() + p[1:] for p in parts) or "Preview"
    return base if base.endswith("Draft") else f"{base}Draft"


def _normalize_mcp_url(url: str) -> str:
    """Rewrite localhost to 127.0.0.1 to avoid Windows IPv6 (::1) resolution delays."""
    raw = str(url or "").strip()
    if not raw:
        return raw
    parts = urllib.parse.urlsplit(raw)
    if (parts.hostname or "").lower() == "localhost":
        auth = ""
        if parts.username:
            auth = parts.username
            if parts.password:
                auth += f":{parts.password}"
            auth += "@"
        port_part = f":{parts.port}" if parts.port else ""
        parts = parts._replace(netloc=f"{auth}127.0.0.1{port_part}")
        return urllib.parse.urlunsplit(parts)
    return raw


class CraftlandMcpClient:
    """Minimal stdlib Streamable HTTP MCP client for Craftland Studio with keep-alive."""

    def __init__(self, url: str) -> None:
        self.url = _normalize_mcp_url(url)
        parsed = urllib.parse.urlsplit(self.url)
        self._scheme = (parsed.scheme or "http").lower()
        self._host = parsed.hostname or "127.0.0.1"
        self._port = parsed.port or (443 if self._scheme == "https" else 80)
        path = parsed.path or "/"
        self._target = f"{path}?{parsed.query}" if parsed.query else path
        self.session_id: str | None = None
        self._req_id = 0
        self._conn: http.client.HTTPConnection | None = None

    def _get_connection(self) -> http.client.HTTPConnection:
        if self._conn is None:
            if self._scheme == "https":
                self._conn = http.client.HTTPSConnection(self._host, self._port, timeout=60)
            else:
                self._conn = http.client.HTTPConnection(self._host, self._port, timeout=60)
        return self._conn

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None

    def _post(self, payload: dict[str, Any]) -> dict[str, Any] | None:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": "2025-03-26",
            "Connection": "keep-alive",
        }
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        encoded = json.dumps(payload).encode("utf-8")

        resp_status = 0
        resp_reason = ""
        ctype = ""
        body = ""
        last_exc: Exception | None = None
        for attempt in range(2):
            try:
                conn = self._get_connection()
                conn.request("POST", self._target, body=encoded, headers=headers)
                resp = conn.getresponse()
                raw_bytes = resp.read()
                resp_status = resp.status
                resp_reason = resp.reason or ""
                self.session_id = resp.getheader("Mcp-Session-Id") or self.session_id
                ctype = resp.getheader("Content-Type") or ""
                body = raw_bytes.decode("utf-8")
                if (resp.getheader("Connection") or "").lower() == "close":
                    self.close()
                last_exc = None
                break
            except (
                http.client.RemoteDisconnected,
                http.client.BadStatusLine,
                ConnectionResetError,
                BrokenPipeError,
            ) as exc:
                self.close()
                last_exc = exc
                if attempt == 0:
                    continue
            except (OSError, http.client.HTTPException) as exc:
                self.close()
                raise RuntimeError(
                    f"Cannot reach Craftland Studio MCP at {self.url} ({exc}). "
                    "Please open Craftland Studio on the project first."
                ) from exc

        if last_exc is not None:
            raise RuntimeError(
                f"Cannot reach Craftland Studio MCP at {self.url} ({last_exc}). "
                "Please open Craftland Studio on the project first."
            ) from last_exc

        if resp_status >= 400:
            detail = body.strip() or f"HTTP {resp_status} {resp_reason}".strip()
            raise RuntimeError(
                f"Cannot reach Craftland Studio MCP at {self.url} (HTTP {resp_status}: {detail}). "
                "Please open Craftland Studio on the project first."
            )

        if not body.strip():
            return None
        if "text/event-stream" in ctype or body.lstrip().startswith("event:") or body.lstrip().startswith("data:"):
            data_lines = [
                line[5:].strip()
                for line in body.splitlines()
                if line.startswith("data:") and line[5:].strip()
            ]
            return json.loads(data_lines[-1]) if data_lines else None
        return json.loads(body)

    def rpc(self, method: str, params: dict[str, Any]) -> Any:
        self._req_id += 1
        msg = self._post({"jsonrpc": "2.0", "id": self._req_id, "method": method, "params": params})
        if msg is None:
            raise RuntimeError(f"Empty MCP response for {method}")
        if "error" in msg:
            err = msg["error"]
            err_msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
            raise RuntimeError(f"MCP {method} error: {err_msg}")
        return msg.get("result")

    def initialize(self) -> None:
        self.rpc(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "uicreator-craftland-exporter", "version": "2.0"},
            },
        )
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})

    def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        result = self.rpc("tools/call", {"name": name, "arguments": arguments})
        if not isinstance(result, dict):
            raise RuntimeError(f"Unexpected MCP response from {name}: {result}")
        if result.get("isError"):
            text = "".join(c.get("text", "") for c in result.get("content", []) if isinstance(c, dict))
            raise RuntimeError(f"Craftland MCP tool {name} failed: {text or result}")
        if result.get("structuredContent") is not None:
            return result["structuredContent"]
        values: list[Any] = []
        for item in result.get("content", []):
            if not isinstance(item, dict) or item.get("type") != "text":
                continue
            raw_text = item.get("text", "")
            try:
                values.append(json.loads(raw_text))
            except json.JSONDecodeError:
                values.append(raw_text)
        return values[0] if len(values) == 1 else values


class McpNotDetectedError(RuntimeError):
    """Raised when no Craftland Studio MCP server URL can be auto-detected."""


def _extract_url_from_mcp_mapping(servers: Any) -> str | None:
    """Extract a Craftland/Studio HTTP MCP URL from a dict of MCP server entries."""
    if not isinstance(servers, dict):
        return None

    def _entry_url(srv: Any) -> str | None:
        if not isinstance(srv, dict):
            return None
        for field in ("url", "serverUrl", "httpUrl"):
            val = srv.get(field)
            if isinstance(val, str) and val.strip():
                return val.strip()
        return None

    # Prefer Craftland / Studio / SpeedyRace named servers first
    priority_terms = ("craftland", "speedyrace", "studio")
    for key, srv in servers.items():
        if any(term in str(key).lower() for term in priority_terms):
            found = _entry_url(srv)
            if found:
                return found

    for srv in servers.values():
        found = _entry_url(srv)
        if found:
            return found
    return None


def discover_mcp_info(project_root: Path, override: str | None = None) -> tuple[str | None, str | None]:
    """Resolve (mcp_url, source_label) from override, env, .mcp.json, .codex, .cursor, .vscode, .craftland, or ~/.claude.json."""
    if override and override.strip():
        return override.strip(), "override"

    for env_key in ("CRAFTLAND_MCP_URL", "SPEEDYRACE_MCP_URL"):
        env_val = os.environ.get(env_key, "").strip()
        if env_val:
            return env_val, f"env:{env_key}"

    json_candidates = [
        (project_root / ".mcp.json", ".mcp.json"),
        (project_root / ".cursor" / "mcp.json", ".cursor/mcp.json"),
        (project_root / ".vscode" / "mcp.json", ".vscode/mcp.json"),
        (project_root / ".craftland" / "mcp.json", ".craftland/mcp.json"),
    ]
    for cfg_path, label in json_candidates:
        if not cfg_path.is_file():
            continue
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        for top_key in ("mcpServers", "servers"):
            found = _extract_url_from_mcp_mapping(data.get(top_key))
            if found:
                return found, label
        direct_url = data.get("url") or data.get("serverUrl")
        if isinstance(direct_url, str) and direct_url.strip():
            return direct_url.strip(), label

    codex_cfg = project_root / ".codex" / "config.toml"
    if codex_cfg.is_file():
        try:
            with codex_cfg.open("rb") as f:
                data = tomllib.load(f)
            found = _extract_url_from_mcp_mapping(data.get("mcp_servers"))
            if found:
                return found, ".codex/config.toml"
        except (OSError, tomllib.TOMLDecodeError):
            pass

    claude_cfg = Path.home() / ".claude.json"
    if claude_cfg.is_file():
        try:
            data = json.loads(claude_cfg.read_text(encoding="utf-8"))
            norm_root = project_root.resolve().as_posix().lower()
            for proj_path, proj_obj in (data.get("projects") or {}).items():
                if str(proj_path).replace("\\", "/").rstrip("/").lower() == norm_root and isinstance(proj_obj, dict):
                    found = _extract_url_from_mcp_mapping(proj_obj.get("mcpServers"))
                    if found:
                        return found, "~/.claude.json"
        except (OSError, json.JSONDecodeError):
            pass

    return None, None


def discover_mcp_url(project_root: Path, override: str | None = None) -> str:
    """Resolve Craftland Studio MCP URL or raise McpNotDetectedError."""
    url, _ = discover_mcp_info(project_root, override=override)
    if url:
        return url
    raise McpNotDetectedError(
        f"No Craftland Studio MCP server detected for project {project_root.as_posix()}. "
        "Please provide a Craftland MCP URL (--mcp-url or CRAFTLAND_MCP_URL) and target output directory (--ui-directory)."
    )


def discover_ui_directories(project_root: Path) -> list[str]:
    """Find existing Craftland UI asset folders under Assets/ to suggest as output directories."""
    suggestions: list[str] = []
    seen: set[str] = set()

    def _add(rel_dir: str) -> None:
        norm = rel_dir.replace("\\", "/").strip("/")
        if norm and norm.lower() not in seen:
            seen.add(norm.lower())
            suggestions.append(norm)

    assets_dir = project_root / "Assets"
    if assets_dir.is_dir():
        for ui_path in sorted(assets_dir.rglob("*.ui")):
            if ui_path.is_file():
                try:
                    rel = ui_path.parent.resolve().relative_to(project_root.resolve()).as_posix()
                    _add(rel)
                except ValueError:
                    pass
        for common in ("Assets/HUDs/_Draft", "Assets/HUDs", "Assets/UI/_Draft", "Assets/UI"):
            if (project_root / common).is_dir():
                _add(common)

    _add("Assets/HUDs/_Draft")
    return suggestions


def save_mcp_url_to_project(project_root: Path, mcp_url: str, server_name: str = "craftland_studio") -> Path:
    """Save or update the Craftland MCP URL inside <project_root>/.mcp.json without clobbering other servers."""
    cfg_path = project_root / ".mcp.json"
    data: dict[str, Any] = {}
    if cfg_path.is_file():
        try:
            loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except (OSError, json.JSONDecodeError):
            data = {}

    servers = data.get("mcpServers")
    if not isinstance(servers, dict):
        servers = {}
        data["mcpServers"] = servers

    existing_entry = servers.get(server_name)
    if isinstance(existing_entry, dict):
        existing_entry["url"] = mcp_url.strip()
        existing_entry.setdefault("type", "http")
    else:
        servers[server_name] = {"type": "http", "url": mcp_url.strip()}

    cfg_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return cfg_path


def build_project_texture_index(project_root: Path) -> dict[str, Any]:
    """Index all Assets/**/*.png.meta fileIds and lib:// fileIds from existing .ui files."""
    by_rel_path: dict[str, dict[str, Any]] = {}
    by_filename: dict[str, list[dict[str, Any]]] = {}
    by_snake_stem: dict[str, list[dict[str, Any]]] = {}
    lib_file_ids: dict[str, str] = {}

    ws_id_file = _SCRIPTS_DIR / "workshop_icon_library_ids.json"
    if ws_id_file.is_file():
        try:
            loaded_ws = json.loads(ws_id_file.read_text(encoding="utf-8"))
            if isinstance(loaded_ws, dict):
                for k, v in loaded_ws.items():
                    if isinstance(k, str) and isinstance(v, str):
                        lib_file_ids[k] = v
        except (OSError, json.JSONDecodeError):
            pass

    assets_dir = project_root / "Assets"
    if assets_dir.is_dir():
        for meta_path in sorted(assets_dir.rglob("*.meta")):
            if not meta_path.is_file():
                continue
            png_path = Path(str(meta_path)[:-5])
            if not png_path.is_file() or png_path.suffix.lower() != ".png":
                continue
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(meta, dict):
                continue
            file_id = str(meta.get("fileId") or "").strip()
            if not file_id:
                continue
            rel_posix = png_path.resolve().relative_to(project_root.resolve()).as_posix()
            b_top = max(0, int(meta.get("borderTop", 0) or 0))
            b_right = max(0, int(meta.get("borderRight", 0) or 0))
            b_bottom = max(0, int(meta.get("borderBottom", 0) or 0))
            b_left = max(0, int(meta.get("borderLeft", 0) or 0))
            slice_9 = [b_top, b_right, b_bottom, b_left] if (b_top or b_right or b_bottom or b_left) else None

            entry = {
                "fileId": file_id,
                "assetPath": rel_posix,
                "slice9": slice_9,
            }
            by_rel_path[rel_posix.lower()] = entry
            by_filename.setdefault(png_path.name.lower(), []).append(entry)

            s1 = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", png_path.stem)
            s2 = re.sub(r"([a-zA-Z])([0-9]+)", r"\1_\2", s1)
            snake = re.sub(r"[^a-zA-Z0-9]+", "_", s2.lower()).strip("_")
            by_snake_stem.setdefault(snake, []).append(entry)

        # Also harvest known lib://fftextures/... fileIds from existing .ui files
        for ui_path in sorted(assets_dir.rglob("*.ui")):
            if not ui_path.is_file():
                continue
            try:
                raw_ui = ui_path.read_text(encoding="utf-8")
            except OSError:
                continue
            for m in re.finditer(
                r'"fileId"\s*:\s*"([^"]+)"\s*,\s*"filePath"\s*:\s*"(lib://[^"]+)"',
                raw_ui,
            ):
                lib_file_ids[m.group(2)] = m.group(1)

    return {
        "by_rel_path": by_rel_path,
        "by_filename": by_filename,
        "by_snake_stem": by_snake_stem,
        "lib_file_ids": lib_file_ids,
    }


def resolve_plan_textures_on_disk(plan: dict[str, Any], project_root: Path) -> list[dict[str, Any]]:
    """Resolve and validate every image/button texture reference in plan against project_root."""
    tex_index = build_project_texture_index(project_root)
    by_rel_path = tex_index["by_rel_path"]
    by_filename = tex_index["by_filename"]
    by_snake_stem = tex_index["by_snake_stem"]
    lib_file_ids = tex_index["lib_file_ids"]

    warnings: list[dict[str, Any]] = list(plan.get("warnings") or [])

    resolved_proj = project_root.resolve()

    def _normalize_extracted_asset_path(raw: str) -> str:
        val = str(raw or "").replace("\\", "/").strip()
        if not val:
            return ""
        if val.lower().startswith("lib://"):
            return urllib.parse.unquote(val)
        if val.lower().startswith(("file://", "http://", "https://")):
            parsed = urllib.parse.urlsplit(val)
            decoded = urllib.parse.unquote(parsed.path or "")
            if val.lower().startswith("file://"):
                if re.match(r"^/[A-Za-z]:/", decoded):
                    decoded = decoded[1:]
                try:
                    rel = Path(decoded).resolve().relative_to(resolved_proj).as_posix()
                    return rel
                except (ValueError, OSError):
                    pass
                m_assets = re.search(r"(?:^|/)(assets/.+)$", decoded, flags=re.IGNORECASE)
                if m_assets:
                    return m_assets.group(1)
                return decoded.lstrip("/")
            return decoded.lstrip("/")
        decoded_rel = urllib.parse.unquote(val)
        return re.sub(r"^(\.\./)+", "", decoded_rel).lstrip("/")

    def resolve_ref(comp: dict[str, Any], entity_name: str) -> None:
        raw_path = _normalize_extracted_asset_path(str(comp.get("assetPath") or ""))
        raw_slice_id = str(comp.get("sliceId") or "").strip()
        raw_file_id = str(comp.get("fileId") or "").strip()

        # 1. Built-in WorkshopIconLibrary (lib://fftextures/WorkshopIconLibrary/...)
        if raw_path.startswith("lib://") or "workshopiconlibrary/" in raw_path.lower():
            if not raw_path.startswith("lib://"):
                fname = Path(raw_path).name
                raw_path = f"lib://fftextures/WorkshopIconLibrary/{fname}"
            comp["assetPath"] = raw_path
            known_id = lib_file_ids.get(raw_path)
            if known_id:
                comp["fileId"] = known_id
            else:
                comp["fileId"] = None
                warnings.append(
                    {
                        "type": "unverified-workshop-texture",
                        "entity": entity_name,
                        "sliceId": raw_slice_id,
                        "assetPath": raw_path,
                        "message": f'Texture "{raw_path}" on entity "{entity_name}" is not in the built-in OB51 lib://fftextures/WorkshopIconLibrary catalog; prefer a real project Assets/Sprites/ texture.',
                    }
                )
            return

        # 2. Exact relative path match under Assets/
        norm_rel = raw_path
        if norm_rel.lower() in by_rel_path:
            hit = by_rel_path[norm_rel.lower()]
            comp["fileId"] = hit["fileId"]
            comp["assetPath"] = hit["assetPath"]
            return

        # 3. Match by filename
        if norm_rel:
            fname = Path(norm_rel).name.lower()
            if fname in by_filename and by_filename[fname]:
                hit = by_filename[fname][0]
                comp["fileId"] = hit["fileId"]
                comp["assetPath"] = hit["assetPath"]
                return

        # 4. Match by sliceId (stripping optional sr_ prefix)
        candidate_stems = []
        if raw_slice_id:
            candidate_stems.append(raw_slice_id.lower())
            if raw_slice_id.lower().startswith("sr_"):
                candidate_stems.append(raw_slice_id[3:].lower())
        if norm_rel:
            stem_raw = Path(norm_rel).stem
            if stem_raw.lower().startswith("sr_"):
                stem_raw = stem_raw[3:]
            candidate_stems.append(stem_raw.lower())

        for stem_key in candidate_stems:
            if stem_key in by_snake_stem and by_snake_stem[stem_key]:
                hit = by_snake_stem[stem_key][0]
                comp["fileId"] = hit["fileId"]
                comp["assetPath"] = hit["assetPath"]
                return

        if not comp.get("fileId"):
            warnings.append(
                {
                    "type": "unresolved-texture",
                    "entity": entity_name,
                    "sliceId": raw_slice_id,
                    "assetPath": raw_path,
                    "message": f'Could not resolve Craftland fileId for entity "{entity_name}" (sliceId={raw_slice_id!r}, path={raw_path!r}).',
                }
            )

    for ent in plan.get("entities") or []:
        if not isinstance(ent, dict):
            continue
        ename = str(ent.get("name") or ent.get("id") or "Widget")
        if isinstance(ent.get("image"), dict):
            resolve_ref(ent["image"], ename)
        if isinstance(ent.get("button"), dict):
            resolve_ref(ent["button"], ename)

    plan["warnings"] = warnings
    return warnings


def _read_png_meta_slice9(meta_path: Path) -> list[int] | None:
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    b_top = max(0, int(data.get("borderTop", 0) or 0))
    b_right = max(0, int(data.get("borderRight", 0) or 0))
    b_bottom = max(0, int(data.get("borderBottom", 0) or 0))
    b_left = max(0, int(data.get("borderLeft", 0) or 0))
    return [b_top, b_right, b_bottom, b_left] if (b_top or b_right or b_bottom or b_left) else None


def _write_png_meta_slice9(meta_path: Path, slice_9: list[int]) -> bool:
    """Write [top, right, bottom, left] 9-slice borders to a Craftland <sprite>.png.meta JSON file."""
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    if not isinstance(data, dict):
        return False

    t, r, b, l = (max(0, int(v)) for v in slice_9[:4])
    border_keys = ("borderLeft", "borderRight", "borderBottom", "borderTop")
    old_vals = {k: data.get(k) for k in border_keys}
    if t == 0 and r == 0 and b == 0 and l == 0:
        for k in border_keys:
            data.pop(k, None)
    else:
        data["borderLeft"] = l
        data["borderRight"] = r
        data["borderBottom"] = b
        data["borderTop"] = t

    if {k: data.get(k) for k in border_keys} == old_vals:
        return False
    meta_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return True


def sync_plan_slice9_to_craftland_meta(
    plan: dict[str, Any],
    project_root: Path,
    dry_run: bool = False,
) -> list[dict[str, Any]]:
    """Copy web 9-slice borders from sliced plan entities back to Craftland <sprite>.png.meta files.

    Craftland Studio stores texture 9-slice insets in sibling .png.meta files (borderTop/Right/Bottom/Left)
    rather than per-widget slicedBorder fields in .ui files. Prefers sprite-level catalogSlice9
    (from the Workbench 9-Slice Editor / overrides.json) over per-element data-slice-9 overrides.
    """
    desired_by_asset: dict[str, dict[str, Any]] = {}
    warned_conflicts: set[tuple[str, tuple[int, int, int, int]]] = set()
    warnings: list[dict[str, Any]] = list(plan.get("warnings") or [])

    for ent in plan.get("entities") or []:
        if not isinstance(ent, dict):
            continue
        ename = str(ent.get("name") or ent.get("id") or "Widget")
        for comp_key in ("image", "button"):
            comp = ent.get(comp_key)
            if not isinstance(comp, dict):
                continue
            if int(comp.get("fillType", 0)) != 1:
                continue

            cat_s9 = comp.get("catalogSlice9")
            s9: list[int] | None = None
            from_catalog = False
            if isinstance(cat_s9, list) and len(cat_s9) == 4:
                vals = [max(0, int(round(float(v or 0)))) for v in cat_s9]
                if any(vals):
                    s9 = vals
                    from_catalog = True

            if s9 is None:
                sb = comp.get("slicedBorder")
                if isinstance(sb, dict):
                    vals = [
                        max(0, int(round(float(sb.get("top", 0) or 0)))),
                        max(0, int(round(float(sb.get("right", 0) or 0)))),
                        max(0, int(round(float(sb.get("bottom", 0) or 0)))),
                        max(0, int(round(float(sb.get("left", 0) or 0)))),
                    ]
                    if any(vals):
                        s9 = vals

            if s9 is None:
                continue

            asset_path = str(comp.get("assetPath") or "").replace("\\", "/").strip()
            if not asset_path or asset_path.startswith("lib://"):
                continue

            key = asset_path.lower()
            if key not in desired_by_asset:
                desired_by_asset[key] = {
                    "assetPath": asset_path,
                    "slice9": s9,
                    "fromCatalog": from_catalog,
                    "entity": ename,
                }
            elif from_catalog and not desired_by_asset[key]["fromCatalog"]:
                desired_by_asset[key]["slice9"] = s9
                desired_by_asset[key]["fromCatalog"] = True
            elif desired_by_asset[key]["slice9"] != s9:
                conflict_key = (key, tuple(s9))
                if conflict_key not in warned_conflicts:
                    warned_conflicts.add(conflict_key)
                    warnings.append(
                        {
                            "type": "conflicting-9slice-override",
                            "entity": ename,
                            "assetPath": asset_path,
                            "message": (
                                f'Multiple widgets use "{asset_path}" with different web 9-slice borders '
                                f'({desired_by_asset[key]["slice9"]} vs {s9}); Craftland stores one 9-slice per PNG .meta '
                                f'so {desired_by_asset[key]["slice9"]} will be synced.'
                            ),
                        }
                    )

    synced: list[dict[str, Any]] = []
    resolved_root = project_root.resolve()
    for info in desired_by_asset.values():
        asset_path = info["assetPath"]
        s9 = info["slice9"]
        png_path = (resolved_root / asset_path).resolve()
        meta_path = Path(str(png_path) + ".meta")
        if not meta_path.is_file():
            continue

        prev = _read_png_meta_slice9(meta_path)
        if prev == s9:
            continue

        try:
            meta_rel = meta_path.relative_to(resolved_root).as_posix()
        except ValueError:
            meta_rel = meta_path.as_posix()

        applied = False
        if not dry_run:
            applied = _write_png_meta_slice9(meta_path, s9)

        synced.append(
            {
                "assetPath": asset_path,
                "metaPath": meta_rel,
                "previous": prev,
                "slice9": s9,
                "applied": applied,
            }
        )

    plan["warnings"] = warnings
    return synced


def _find_node_exe() -> str:
    """Resolve node executable from PATH or standard Windows install locations."""
    import shutil

    found = shutil.which("node")
    if found:
        return found
    for cand in (
        Path(r"C:\Program Files\nodejs\node.exe"),
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "nodejs" / "node.exe",
    ):
        if cand.is_file():
            return str(cand)
    return "node"


def extract_plan_with_playwright(
    page_path: Path,
    view_id: str | None,
    width: int,
    height: int,
    out_plan_path: Path,
) -> dict[str, Any]:
    """Invoke extract_craftland_plan.mjs to extract the rendered DOM into out_plan_path."""
    extractor_script = _SCRIPTS_DIR / "extract_craftland_plan.mjs"
    if not extractor_script.is_file():
        raise FileNotFoundError(f"Extractor script not found: {extractor_script}")

    cmd = [
        _find_node_exe(),
        str(extractor_script),
        "--page",
        str(page_path),
        "--width",
        str(width),
        "--height",
        str(height),
        "--out",
        str(out_plan_path),
    ]
    if view_id:
        cmd.extend(["--view", view_id])

    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(
            f"extract_craftland_plan.mjs failed (exit {proc.returncode}):\n{proc.stderr or proc.stdout}"
        )
    return json.loads(out_plan_path.read_text(encoding="utf-8"))


def _extract_result_id(value: Any) -> str:
    if isinstance(value, dict):
        for key in ("id", "entityId", "assetId", "fileId"):
            if isinstance(value.get(key), str) and value[key].strip():
                return value[key].strip()
        for child in value.values():
            try:
                return _extract_result_id(child)
            except LookupError:
                pass
    if isinstance(value, list):
        for child in value:
            try:
                return _extract_result_id(child)
            except LookupError:
                pass
    raise LookupError(f"No id found in Craftland MCP response: {value!r}")


def _find_created_entity_id(
    client: CraftlandMcpClient,
    ui_id: str,
    parent_id: str,
    temp_name: str,
    create_resp: Any,
) -> str:
    """Resolve the entityId of a newly created widget via asset-entity-search (matching UIDemo/studio-build-notes.md)."""
    try:
        found = client.call_tool(
            "asset-entity-search",
            {
                "assetId": ui_id,
                "parentId": parent_id,
                "name": temp_name,
                "fields": "brief",
                "pageSize": 5,
            },
        )
        if isinstance(found, dict):
            results = found.get("results")
            if isinstance(results, list) and results:
                first = results[0]
                if isinstance(first, dict) and isinstance(first.get("id"), str):
                    return first["id"]
            headers = found.get("headers")
            contents = found.get("contents")
            if isinstance(headers, list) and isinstance(contents, list) and contents and "id" in headers:
                idx = headers.index("id")
                row = contents[0]
                if isinstance(row, list) and idx < len(row) and isinstance(row[idx], str):
                    return row[idx]
    except Exception:
        pass
    return _extract_result_id(create_resp)


def _resolve_mcp_texture_source(
    client: CraftlandMcpClient,
    comp: dict[str, Any],
    cache: dict[str, Any],
) -> Any:
    """Resolve texture fileId for image.source / button.spriteName via Craftland MCP asset-get."""
    asset_path = str(comp.get("assetPath") or "").strip()
    file_id = str(comp.get("fileId") or "").strip()
    cache_key = asset_path or file_id
    if cache_key and cache_key in cache:
        return cache[cache_key]

    if asset_path:
        try:
            res = client.call_tool("asset-get", {"assetId": asset_path, "withEntities": "false"})
            resolved_id = _extract_result_id(res)
            if resolved_id:
                cache[cache_key] = resolved_id
                return resolved_id
        except Exception:
            pass

    if file_id:
        try:
            res = client.call_tool("asset-get", {"assetId": file_id, "withEntities": "false"})
            resolved_id = _extract_result_id(res)
            if resolved_id:
                cache[cache_key] = resolved_id
                return resolved_id
        except Exception:
            pass

    return None


def _normalize_rgba_dict(val: Any, default_hex: str = "#FFFFFF") -> dict[str, Any]:
    """Normalize a Craftland {r, g, b, a} dict or #RRGGBB string into {r:0..255, g:0..255, b:0..255, a:0..1}."""
    if isinstance(val, dict):
        r = max(0, min(255, int(round(float(val.get("r", 255) if val.get("r") is not None else 255)))))
        g = max(0, min(255, int(round(float(val.get("g", 255) if val.get("g") is not None else 255)))))
        b = max(0, min(255, int(round(float(val.get("b", 255) if val.get("b") is not None else 255)))))
        raw_a = val.get("a", 1.0)
        a = max(0.0, min(1.0, float(raw_a if raw_a is not None else 1.0)))
        return {"r": r, "g": g, "b": b, "a": round(a, 3)}
    s = str(val or default_hex).strip().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    if len(s) in (6, 8):
        try:
            r = int(s[0:2], 16)
            g = int(s[2:4], 16)
            b = int(s[4:6], 16)
            a = int(s[6:8], 16) / 255.0 if len(s) == 8 else 1.0
            return {"r": r, "g": g, "b": b, "a": round(a, 3)}
        except ValueError:
            pass
    return {"r": 255, "g": 255, "b": 255, "a": 1.0}


def _is_active_gradient(comp: dict[str, Any]) -> bool:
    """Return True if gradient mode > 0 and top/bottom are not both identity white."""
    mode = int(comp.get("gradient", 0) or 0)
    if mode <= 0:
        return False
    top = _normalize_rgba_dict(comp.get("gradientTop"))
    bot = _normalize_rgba_dict(comp.get("gradientBottom"))
    white = {"r": 255, "g": 255, "b": 255, "a": 1.0}
    return not (top == white and bot == white)


def _midpoint_gradient_hex(top: dict[str, Any], bot: dict[str, Any]) -> str:
    """Compute #RRGGBB midpoint color for remote-only fallback when disk gradient patching is unavailable."""
    r = max(0, min(255, int(round((float(top.get("r", 255)) + float(bot.get("r", 255))) / 2.0))))
    g = max(0, min(255, int(round((float(top.get("g", 255)) + float(bot.get("g", 255))) / 2.0))))
    b = max(0, min(255, int(round((float(top.get("b", 255)) + float(bot.get("b", 255))) / 2.0))))
    return f"#{r:02X}{g:02X}{b:02X}"


def _patch_local_ui_gradients(
    local_ui_path: Path,
    patches: dict[str, tuple[str, dict[str, Any]]],
    refresh_client: Any | None = None,
    ui_rel_path: str | None = None,
) -> int:
    """Patch propsData.image/button gradient fields into a local .ui file (preserving trailing FE suffix)."""
    if not patches or not local_ui_path.is_file():
        return 0
    from craftland_ui_rewire import parse_craftland_ui_with_suffix, serialize_craftland_ui_with_suffix

    raw = local_ui_path.read_text(encoding="utf-8")
    doc, suffix = parse_craftland_ui_with_suffix(raw)
    patched = 0

    def _walk(node: dict[str, Any]) -> None:
        nonlocal patched
        eid = str(node.get("_entityId") or "").strip()
        if eid in patches:
            comp_key, grad_data = patches[eid]
            pd = node.get("propsData")
            if not isinstance(pd, dict):
                pd = {}
                node["propsData"] = pd
            comp = pd.get(comp_key)
            if not isinstance(comp, dict):
                comp = {}
                pd[comp_key] = comp
            comp["gradient"] = int(grad_data["gradient"])
            comp["gradientTop"] = dict(grad_data["gradientTop"])
            comp["gradientBottom"] = dict(grad_data["gradientBottom"])
            patched += 1
        for ch in node.get("children") or []:
            if isinstance(ch, dict):
                _walk(ch)

    _walk(doc)
    if patched > 0:
        local_ui_path.write_text(serialize_craftland_ui_with_suffix(doc, suffix), encoding="utf-8")
        if refresh_client is not None and ui_rel_path:
            try:
                refresh_client.call_tool("asset-refresh", {"targets": [ui_rel_path], "saveBefore": False})
            except Exception:
                pass
    return patched


def apply_plan_to_craftland_mcp(
    plan: dict[str, Any],
    client: CraftlandMcpClient,
    ui_directory: str,
    ui_name: str,
    take_snapshot: bool = False,
    force_create_new: bool = False,
    project_root: Path | None = None,
) -> dict[str, Any]:
    """Create or update <ui_directory>/<ui_name>.ui in Craftland Studio via MCP."""
    ui_rel_path = f"{ui_directory.rstrip('/')}/{ui_name}.ui"
    ui_id: str | None = None
    root_id: str | None = None

    # Check if the target Draft .ui asset already exists in Craftland Studio (unless force_create_new)
    if not force_create_new:
        try:
            existing = client.call_tool("asset-get", {"assetId": ui_rel_path, "withEntities": "true"})
            if isinstance(existing, dict):
                ui_id = _extract_result_id(existing)
                entities_list = existing.get("entities") or []
                for ent in entities_list:
                    if isinstance(ent, dict) and ent.get("entityType") == "UIRootEntity":
                        root_id = ent.get("id")
                        break
                # Clear existing direct children of UIRootEntity so re-exporting is clean & idempotent
                if ui_id and root_id:
                    direct_child_ids = [
                        ent["id"]
                        for ent in entities_list
                        if isinstance(ent, dict)
                        and ent.get("parentId") == root_id
                        and isinstance(ent.get("id"), str)
                    ]
                    for cid in direct_child_ids:
                        client.call_tool(
                            "asset-entity-remove",
                            {"assetId": ui_id, "entityId": cid},
                        )
        except Exception:
            ui_id = None
            root_id = None

    if not ui_id or not root_id:
        created = client.call_tool("ui-create", {"directoryPath": ui_directory, "name": ui_name})
        ui_id = _extract_result_id(created)
        asset_info = client.call_tool("asset-get", {"assetId": ui_id, "withEntities": "true"})
        if not isinstance(asset_info, dict) or not isinstance(asset_info.get("entities"), list):
            raise RuntimeError(f"Could not read entities of newly created UI asset {ui_id}: {asset_info}")
        root_id = next(
            (e["id"] for e in asset_info["entities"] if isinstance(e, dict) and e.get("entityType") == "UIRootEntity"),
            None,
        )
        if not root_id:
            raise RuntimeError(f"No UIRootEntity found in newly created UI asset {ui_id}")

    plan_entities = plan.get("entities") or []
    plan_root = next((e for e in plan_entities if isinstance(e, dict) and e.get("entityType") == "UIRootEntity"), None)
    if not plan_root:
        raise RuntimeError("Plan JSON is missing UIRootEntity")

    id_map: dict[str, str] = {str(plan_root["id"]): root_id}
    tex_cache: dict[str, Any] = {}
    created_count = 0
    mcp_warnings: list[str] = []
    disk_gradient_patches: dict[str, tuple[str, dict[str, Any]]] = {}
    remote_grad_fallbacks: list[tuple[str, str, str, str, dict[str, Any], dict[str, Any]]] = []

    for ent in plan_entities:
        if not isinstance(ent, dict) or ent.get("entityType") == "UIRootEntity":
            continue

        plan_ent_id = str(ent["id"])
        plan_parent_id = str(ent.get("parentId") or plan_root["id"])
        parent_id = id_map.get(plan_parent_id, root_id)
        entity_type = str(ent.get("entityType") or "UIEmptyEntity")
        final_name = str(ent.get("name") or "Widget")
        temp_name = f"uic_{plan_ent_id}"

        create_resp = client.call_tool(
            "asset-entity-create",
            {
                "assetId": ui_id,
                "parentId": parent_id,
                "type": entity_type,
                "name": temp_name,
            },
        )
        created_id = _find_created_entity_id(client, ui_id, parent_id, temp_name, create_resp)
        id_map[plan_ent_id] = created_id
        created_count += 1

        tf = ent.get("transform") or {}
        props: dict[str, Any] = {
            "name": final_name,
            "activeSelf": bool(ent.get("activeSelf", True)),
            "transform.anchorMin": tf.get("anchorMin", {"x": 0, "y": 0}),
            "transform.anchorMax": tf.get("anchorMax", {"x": 0, "y": 0}),
            "transform.pivot": tf.get("pivot", {"x": 0, "y": 0}),
            "transform.sizeDelta": tf.get("sizeDelta", {"x": 100, "y": 100}),
            "transform.anchoredPosition": tf.get("anchoredPosition", {"x": 0, "y": 0}),
            "transform.rotate": tf.get("rotate", 0),
            "alpha": int(round(float(ent.get("alpha", 100)))),
            "priority": int(ent.get("priority", 0)),
        }

        if entity_type == "UITextEntity" and isinstance(ent.get("text"), dict):
            t = ent["text"]
            align = t.get("alignment") or {}
            has_shadow = bool(t.get("shadow", False))
            has_outline = bool(t.get("outline", False))
            shadow_col = str(t.get("shadowColor") or "#000000")
            grad_mode = max(0, min(3, int(t.get("gradient", 0) or 0)))
            props.update(
                {
                    "text.value": str(t.get("value") or " "),
                    "text.font": "Default",
                    "text.fontSize": int(round(float(t.get("fontSize", 24)))),
                    "text.color": str(t.get("color") or "#FFFFFF"),
                    "text.alignment.h": str(align.get("h") or "center"),
                    "text.alignment.v": str(align.get("v") or "middle"),
                    "text.lineSpacing": round(float(t.get("lineSpacing", 0) or 0), 2),
                    "text.fontStyle.bold": bool(t.get("bold", False)),
                    "text.fontStyle.italic": bool(t.get("italic", False)),
                    "text.fontStyle.underline": bool(t.get("underline", False)),
                    "text.shadow": has_shadow,
                    "text.shadowColor": shadow_col,
                    "text.outline": has_outline,
                    "text.overflow": int(t.get("overflow", 0)),
                    "text.gradient": grad_mode,
                }
            )
            if has_outline:
                raw_oa = t.get("outlineAlpha", 1.0)
                out_alpha = max(0.0, min(1.0, float(raw_oa if raw_oa is not None else 1.0)))
                raw_ow = t.get("outlineWidth", t.get("outlineOffset", 1))
                out_offset = max(0.0, min(5.0, float(raw_ow if raw_ow is not None else 1.0)))
                props.update(
                    {
                        "text.outlineColor": str(t.get("outlineColor") or "#000000"),
                        "text.outlineAlpha": round(out_alpha, 3),
                        "text.outlineOffset": round(out_offset, 2),
                    }
                )
            if grad_mode > 0 and _is_active_gradient(t):
                props["text.gradientTop"] = _normalize_rgba_dict(t.get("gradientTop"))
                props["text.gradientBottom"] = _normalize_rgba_dict(t.get("gradientBottom"))
            else:
                props["text.gradient"] = 0

        elif entity_type == "UIImageEntity" and isinstance(ent.get("image"), dict):
            img = ent["image"]
            base_col = str(img.get("color") or "#FFFFFF")
            props["image.color"] = base_col
            props["image.fillType"] = int(img.get("fillType", 0))
            rev = img.get("reverse")
            if isinstance(rev, dict):
                if rev.get("x"):
                    props["image.reverse.x"] = True
                if rev.get("y"):
                    props["image.reverse.y"] = True

            if _is_active_gradient(img):
                g_top = _normalize_rgba_dict(img.get("gradientTop"))
                g_bot = _normalize_rgba_dict(img.get("gradientBottom"))
                g_mode = max(1, min(2, int(img.get("gradient", 1) or 1)))
                disk_gradient_patches[created_id] = (
                    "image",
                    {"gradient": g_mode, "gradientTop": g_top, "gradientBottom": g_bot},
                )
                remote_grad_fallbacks.append((created_id, final_name, "image", base_col, g_top, g_bot))

            src_val = _resolve_mcp_texture_source(client, img, tex_cache)
            if src_val:
                props["image.source"] = src_val
            else:
                mcp_warnings.append(
                    f'Widget "{final_name}" texture could not be resolved in Craftland Studio (path={img.get("assetPath")!r}).'
                )

        elif entity_type == "UIButtonEntity" and isinstance(ent.get("button"), dict):
            btn = ent["button"]
            base_col = str(btn.get("normal") or "#FFFFFF")
            props["button.normal"] = base_col
            props["button.highlight"] = str(btn.get("highlight") or base_col)
            props["button.pressed"] = str(btn.get("pressed") or "#C5C5C5")
            props["button.disabled"] = str(btn.get("disabled") or "#808080")
            props["button.fillType"] = int(btn.get("fillType", 1))
            props["button.disableCollider"] = bool(btn.get("disableCollider", False))

            if _is_active_gradient(btn):
                g_top = _normalize_rgba_dict(btn.get("gradientTop"))
                g_bot = _normalize_rgba_dict(btn.get("gradientBottom"))
                g_mode = max(1, min(2, int(btn.get("gradient", 1) or 1)))
                disk_gradient_patches[created_id] = (
                    "button",
                    {"gradient": g_mode, "gradientTop": g_top, "gradientBottom": g_bot},
                )
                remote_grad_fallbacks.append((created_id, final_name, "button", base_col, g_top, g_bot))

            src_val = _resolve_mcp_texture_source(client, btn, tex_cache)
            if src_val:
                props["button.spriteName"] = src_val

        passthrough_props = ent.get("passthroughProps")
        has_passthrough = isinstance(passthrough_props, dict) and len(passthrough_props) > 0
        base_props = dict(props)
        if has_passthrough:
            for pk, pv in passthrough_props.items():
                if pk not in base_props:
                    props[pk] = pv

        try:
            client.call_tool(
                "asset-entity-update",
                {"assetId": ui_id, "entityIds": created_id, "properties": props},
            )
        except Exception as exc:
            # If passthroughProps or image.source / button.spriteName failed, retry with safe base properties and warn
            if has_passthrough:
                try:
                    client.call_tool(
                        "asset-entity-update",
                        {"assetId": ui_id, "entityIds": created_id, "properties": base_props},
                    )
                    mcp_warnings.append(
                        f'Widget "{final_name}" ({entity_type}) recreated, but some passthrough properties failed via MCP ({exc}).'
                    )
                    continue
                except Exception:
                    pass
            if "image.source" in props or "button.spriteName" in props:
                fallback_props = {
                    k: v for k, v in base_props.items() if k not in ("image.source", "button.spriteName")
                }
                client.call_tool(
                    "asset-entity-update",
                    {"assetId": ui_id, "entityIds": created_id, "properties": fallback_props},
                )
                mcp_warnings.append(
                    f'Widget "{final_name}" created, but texture assignment failed via MCP ({exc}).'
                )
            else:
                raise

    client.call_tool("asset-save", {"assetId": ui_id})

    if disk_gradient_patches:
        local_ui_path = (project_root.resolve() / ui_rel_path) if project_root is not None else None
        if local_ui_path is not None and local_ui_path.is_file():
            _patch_local_ui_gradients(
                local_ui_path,
                disk_gradient_patches,
                refresh_client=client,
                ui_rel_path=ui_rel_path,
            )
        else:
            applied_fallback = False
            for eid, wname, comp_key, base_col, g_top, g_bot in remote_grad_fallbacks:
                if base_col.upper() == "#FFFFFF":
                    mid_hex = _midpoint_gradient_hex(g_top, g_bot)
                    fb_props = (
                        {"image.color": mid_hex}
                        if comp_key == "image"
                        else {"button.normal": mid_hex, "button.highlight": mid_hex}
                    )
                    try:
                        client.call_tool(
                            "asset-entity-update",
                            {"assetId": ui_id, "entityIds": eid, "properties": fb_props},
                        )
                        applied_fallback = True
                    except Exception:
                        pass
                mcp_warnings.append(
                    f'Widget "{wname}" ({comp_key}) gradient could not be patched in remote-only MCP mode '
                    "(Craftland MCP schema omits image/button gradient); fell back to midpoint tint."
                )
            if applied_fallback:
                client.call_tool("asset-save", {"assetId": ui_id})

    # Readback audit via asset-get
    audit_info = client.call_tool("asset-get", {"assetId": ui_id, "withEntities": "true"})
    verified_entities = len(audit_info.get("entities") or []) if isinstance(audit_info, dict) else (created_count + 1)

    snapshot_bytes: bytes | None = None
    if take_snapshot:
        try:
            client.call_tool("asset-open", {"assetId": ui_rel_path})
            time.sleep(1.0)
            client.call_tool("asset-get", {"assetId": ui_id, "withEntities": "true"})
            raw_snap = client.rpc("tools/call", {"name": "ui-snapshot", "arguments": {}})
            if isinstance(raw_snap, dict):
                for item in raw_snap.get("content", []):
                    if isinstance(item, dict) and item.get("type") == "image" and item.get("data"):
                        snapshot_bytes = base64.b64decode(item["data"])
                        break
        except Exception as exc:
            mcp_warnings.append(f"ui-snapshot skipped/failed: {exc}")

    return {
        "uiId": ui_id,
        "uiPath": ui_rel_path,
        "rootId": root_id,
        "entityIdMap": id_map,
        "createdWidgets": created_count,
        "verifiedEntityCount": verified_entities,
        "mcpWarnings": mcp_warnings,
        "snapshotBytes": snapshot_bytes,
        "diskGradientPatches": disk_gradient_patches,
    }


def inspect_export_target(
    project_root: Path,
    ui_directory: str,
    ui_name: str,
    mcp_url_override: str | None = None,
) -> dict[str, Any]:
    """Check whether <ui_directory>/<ui_name>.ui already exists and return its binding summary."""
    clean_dir = str(ui_directory or "").replace("\\", "/").strip().strip("/") or "Assets/HUDs/_Draft"
    clean_name = str(ui_name or "").strip()
    if clean_name.lower().endswith(".ui"):
        clean_name = clean_name[:-3]
    ui_rel_path = f"{clean_dir}/{clean_name}.ui" if clean_name else ""

    resolved_proj = project_root.resolve()
    local_exists = bool(ui_rel_path and (resolved_proj / ui_rel_path).is_file())

    mcp_url, _ = discover_mcp_info(resolved_proj, override=mcp_url_override)
    mcp_exists = False
    mcp_connected = False
    asset_id: str | None = None
    editor_session_active = False
    binding_summary: dict[str, Any] | None = None

    if mcp_url and ui_rel_path:
        client = CraftlandMcpClient(mcp_url)
        try:
            client.initialize()
            mcp_connected = True
            from craftland_ui_rewire import extract_ui_binding_inventory

            inv = extract_ui_binding_inventory(
                client=client,
                target_ui_path=ui_rel_path,
                project_root=resolved_proj,
                include_script_scan=False,
            )
            mcp_exists = True
            asset_id = inv["assetId"]
            editor_session_active = inv["editorSessionActive"]
            binding_summary = inv["summary"]
        except Exception:
            try:
                reg_resp = client.call_tool("fc-asset-registration-list", {})
                if isinstance(reg_resp, dict):
                    editor_session_active = bool(reg_resp.get("editorSessionActive", False))
            except Exception:
                pass
        finally:
            client.close()

    return {
        "exists": bool(local_exists or mcp_exists),
        "localExists": local_exists,
        "mcpExists": mcp_exists,
        "mcpConnected": mcp_connected,
        "uiDirectory": clean_dir,
        "uiName": clean_name,
        "uiPath": ui_rel_path,
        "assetId": asset_id,
        "editorSessionActive": editor_session_active,
        "bindingSummary": binding_summary,
    }


def run_export_pipeline(
    page_path: Path,
    project_root: Path | None = None,
    view_id: str | None = None,
    ui_name: str | None = None,
    ui_directory: str = "Assets/HUDs/_Draft",
    mcp_url_override: str | None = None,
    width: int = 1500,
    height: int = 750,
    plan_out_path: Path | None = None,
    existing_plan_path: Path | None = None,
    dry_run: bool = False,
    take_snapshot: bool = False,
    save_mcp_config: bool = False,
    sync_slice9_meta: bool = True,
    replace_existing: bool = False,
    apply_partial: bool = False,
    diff_only: bool = False,
    mapping_path: Path | None = None,
) -> dict[str, Any]:
    """End-to-end orchestration for CLI and Studio server POST /api/export-craftland-ui."""
    resolved_page = page_path.resolve()
    resolved_proj = (
        project_root.resolve()
        if project_root
        else (detect_craftland_project_root(resolved_page) or Path.cwd().resolve())
    )
    slug = resolved_page.parent.name
    target_ui_name = (ui_name or "").strip() or slug_to_pascal_draft(slug)
    if target_ui_name.lower().endswith(".ui"):
        target_ui_name = target_ui_name[:-3]

    clean_ui_directory = str(ui_directory or "").replace("\\", "/").strip().strip("/")
    if not clean_ui_directory:
        clean_ui_directory = "Assets/HUDs/_Draft"

    # Fail fast before Playwright extraction in live / diff-only mode if no Craftland MCP is configured
    mcp_url: str | None = None
    if not dry_run or diff_only:
        mcp_url = discover_mcp_url(resolved_proj, override=mcp_url_override)

    mapping_overrides: dict[str, Any] | None = None
    if mapping_path is not None:
        mp = mapping_path.resolve()
        if not mp.is_file():
            raise FileNotFoundError(f"Mapping file not found: {mp}")
        mapping_overrides = json.loads(mp.read_text(encoding="utf-8"))

    if existing_plan_path and existing_plan_path.is_file():
        plan = json.loads(existing_plan_path.read_text(encoding="utf-8"))
        out_plan = existing_plan_path.resolve()
    else:
        view_tag = (view_id or "active").strip() or "active"
        out_plan = (
            plan_out_path.resolve()
            if plan_out_path
            else (resolved_page.parent / "verification" / f"{view_tag}.craftland-plan.json").resolve()
        )
        plan = extract_plan_with_playwright(
            page_path=resolved_page,
            view_id=view_id,
            width=width,
            height=height,
            out_plan_path=out_plan,
        )

    warnings = resolve_plan_textures_on_disk(plan, resolved_proj)
    synced_meta_slice9 = (
        sync_plan_slice9_to_craftland_meta(plan, resolved_proj, dry_run=(dry_run or diff_only))
        if sync_slice9_meta
        else []
    )
    warnings = list(plan.get("warnings") or warnings)
    out_plan.parent.mkdir(parents=True, exist_ok=True)
    out_plan.write_text(json.dumps(plan, indent=2) + "\n", encoding="utf-8")

    try:
        plan_rel = out_plan.relative_to(resolved_proj).as_posix()
    except ValueError:
        plan_rel = out_plan.as_posix()

    ui_rel_path = f"{clean_ui_directory}/{target_ui_name}.ui"
    entity_count = len(plan.get("entities") or [])

    if dry_run and not diff_only:
        return {
            "dryRun": True,
            "uiId": None,
            "uiName": target_ui_name,
            "uiPath": ui_rel_path,
            "view": plan.get("view"),
            "entityCount": entity_count,
            "planPath": plan_rel,
            "warnings": warnings,
            "syncedMetaSlice9": synced_meta_slice9,
        }

    assert mcp_url is not None
    client = CraftlandMcpClient(mcp_url)
    client.initialize()
    try:
        saved_mcp_path: str | None = None
        if save_mcp_config and mcp_url_override and mcp_url_override.strip():
            try:
                saved_path = save_mcp_url_to_project(resolved_proj, mcp_url)
                saved_mcp_path = saved_path.relative_to(resolved_proj).as_posix()
            except Exception:
                saved_mcp_path = None

        if diff_only:
            from craftland_ui_rewire import extract_ui_binding_inventory, match_bindings_to_plan

            inv = extract_ui_binding_inventory(
                client=client,
                target_ui_path=ui_rel_path,
                project_root=resolved_proj,
                include_script_scan=True,
            )
            match_res = match_bindings_to_plan(inv, plan, mapping_overrides=mapping_overrides)
            diff_out = out_plan.parent / f"{target_ui_name}.rewire-diff.json"
            diff_payload = {
                "uiPath": inv["assetPath"],
                "assetId": inv["assetId"],
                "editorSessionActive": inv["editorSessionActive"],
                "bindingSummary": inv["summary"],
                "matchStats": match_res["stats"],
                "entityMatches": match_res["entityMatches"],
                "unresolvedItems": match_res["unresolvedItems"],
                "preexistingDangling": match_res["preexistingDangling"],
                "affectedScripts": match_res["affectedScripts"],
            }
            diff_out.write_text(json.dumps(diff_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            try:
                diff_rel = diff_out.relative_to(resolved_proj).as_posix()
            except ValueError:
                diff_rel = diff_out.as_posix()
            return {
                "diffOnly": True,
                "mcpUrl": mcp_url,
                "uiName": target_ui_name,
                "planPath": plan_rel,
                "diffPath": diff_rel,
                "warnings": warnings,
                **diff_payload,
            }

        target_exists = False
        if replace_existing:
            try:
                probe = client.call_tool("asset-get", {"assetId": ui_rel_path, "withEntities": "false"})
                if isinstance(probe, dict) and probe.get("id"):
                    target_exists = True
            except Exception:
                target_exists = False

        if replace_existing and target_exists:
            from craftland_ui_rewire import replace_and_rewire_ui

            rep_res = replace_and_rewire_ui(
                plan=plan,
                client=client,
                ui_directory=clean_ui_directory,
                ui_name=target_ui_name,
                project_root=resolved_proj,
                preview_dir=resolved_page.parent,
                apply_partial=apply_partial,
                mapping_overrides=mapping_overrides,
                take_snapshot=take_snapshot,
            )
            if rep_res.get("blocked"):
                return {
                    "dryRun": False,
                    "replaced": False,
                    "blocked": True,
                    "status": rep_res["status"],
                    "mcpUrl": mcp_url,
                    "uiName": target_ui_name,
                    "uiPath": ui_rel_path,
                    "planPath": plan_rel,
                    "rewireTodoPath": rep_res["rewireTodoPath"],
                    "matchStats": rep_res["matchStats"],
                    "unresolvedItems": rep_res["unresolvedItems"],
                    "warnings": warnings,
                }
            all_warnings = list(warnings) + [
                {"type": "mcp-warning", "message": w} for w in rep_res.get("mcpWarnings", [])
            ]
            snapshot_rel: str | None = None
            snap_bytes = rep_res.get("snapshotBytes")
            if isinstance(snap_bytes, (bytes, bytearray)) and snap_bytes:
                snap_out = out_plan.parent / f"{plan.get('view') or 'active'}.craftland-snapshot.png"
                snap_out.write_bytes(snap_bytes)
                try:
                    snapshot_rel = snap_out.relative_to(resolved_proj).as_posix()
                except ValueError:
                    snapshot_rel = snap_out.as_posix()
            return {
                "dryRun": False,
                "replaced": True,
                "status": rep_res["status"],
                "mcpUrl": mcp_url,
                "savedMcpPath": saved_mcp_path,
                "uiId": rep_res["uiId"],
                "uiName": target_ui_name,
                "uiPath": rep_res["uiPath"],
                "view": plan.get("view"),
                "entityCount": rep_res["verifiedEntityCount"],
                "planPath": plan_rel,
                "warnings": all_warnings,
                "snapshotPath": snapshot_rel,
                "syncedMetaSlice9": synced_meta_slice9,
                "backupPath": rep_res.get("backupPath"),
                "rollbackManifestPath": rep_res.get("rollbackManifestPath"),
                "rollbackCommand": rep_res.get("rollbackCommand"),
                "remoteManualBackupNote": rep_res.get("remoteManualBackupNote"),
                "rewireTodoPath": rep_res.get("rewireTodoPath"),
                "agentHandoffPrompt": rep_res.get("agentHandoffPrompt"),
                "rewireReport": rep_res.get("rewireReport"),
            }

        mcp_res = apply_plan_to_craftland_mcp(
            plan=plan,
            client=client,
            ui_directory=clean_ui_directory,
            ui_name=target_ui_name,
            take_snapshot=take_snapshot,
            project_root=resolved_proj,
        )
        all_warnings = list(warnings) + [{"type": "mcp-warning", "message": w} for w in mcp_res.get("mcpWarnings", [])]

        snapshot_rel = None
        snap_bytes = mcp_res.get("snapshotBytes")
        if isinstance(snap_bytes, (bytes, bytearray)) and snap_bytes:
            snap_out = out_plan.parent / f"{plan.get('view') or 'active'}.craftland-snapshot.png"
            snap_out.write_bytes(snap_bytes)
            try:
                snapshot_rel = snap_out.relative_to(resolved_proj).as_posix()
            except ValueError:
                snapshot_rel = snap_out.as_posix()

        return {
            "dryRun": False,
            "replaced": False,
            "mcpUrl": mcp_url,
            "savedMcpPath": saved_mcp_path,
            "uiId": mcp_res["uiId"],
            "uiName": target_ui_name,
            "uiPath": mcp_res["uiPath"],
            "view": plan.get("view"),
            "entityCount": mcp_res["verifiedEntityCount"],
            "planPath": plan_rel,
            "warnings": all_warnings,
            "snapshotPath": snapshot_rel,
            "syncedMetaSlice9": synced_meta_slice9,
        }
    finally:
        client.close()


def _prompt_for_mcp_and_output_dir(
    project_root: Path,
    current_ui_directory: str | None,
) -> tuple[str, str, bool]:
    """Interactively prompt the user for a Craftland MCP URL and target output directory."""
    print(
        f"\n[!] No Craftland Studio MCP configuration was detected in {project_root.as_posix()}.",
        file=sys.stderr,
    )
    print(
        "    Looked in: .mcp.json, .codex/config.toml, .cursor/mcp.json, .vscode/mcp.json, .craftland/mcp.json, ~/.claude.json",
        file=sys.stderr,
    )

    try:
        mcp_url = input("Enter Craftland Studio MCP URL (e.g. http://127.0.0.1:xxxx/mcp): ").strip()
    except EOFError:
        mcp_url = ""
    if not mcp_url:
        raise McpNotDetectedError("Export cancelled: no Craftland Studio MCP URL was provided.")

    if current_ui_directory and current_ui_directory.strip():
        chosen_dir = current_ui_directory.strip()
    else:
        suggested = discover_ui_directories(project_root)
        default_dir = suggested[0] if suggested else "Assets/HUDs/_Draft"
        if len(suggested) > 1:
            print(f"    Detected UI folders: {', '.join(suggested[:6])}", file=sys.stderr)
        try:
            raw_dir = input(f"Enter target output directory [{default_dir}]: ").strip()
        except EOFError:
            raw_dir = ""
        chosen_dir = raw_dir or default_dir

    save_cfg = False
    try:
        ans = input("Save this MCP URL to .mcp.json for future exports? [y/N]: ").strip().lower()
        save_cfg = ans in ("y", "yes")
    except EOFError:
        save_cfg = False

    return mcp_url, chosen_dir, save_cfg


def main() -> int:
    parser = argparse.ArgumentParser(description="Export a UICreator HTML preview view to a Craftland Studio .ui draft via MCP.")
    parser.add_argument("--page", default=None, help="Path to preview index.html (e.g. Tools/ui-previews/checkpoint-reward/index.html).")
    parser.add_argument("--view", default=None, help="Target [data-ui-view] ID to export (defaults to active view).")
    parser.add_argument("--ui-name", default=None, help="Target Craftland UI asset name (defaults to <PascalSlug>Draft).")
    parser.add_argument(
        "--ui-directory",
        default=None,
        help="Target Craftland output directory (prompted if no MCP is detected; default: Assets/HUDs/_Draft).",
    )
    parser.add_argument("--project-root", default=None, help="Explicit Craftland project root (auto-detected when omitted).")
    parser.add_argument("--mcp-url", default=None, help="Override Craftland Studio MCP URL.")
    parser.add_argument("--save-mcp", action="store_true", help="Save --mcp-url into <project_root>/.mcp.json after connecting.")
    parser.add_argument("--non-interactive", action="store_true", help="Fail without prompting if no MCP URL is detected.")
    parser.add_argument("--width", type=int, default=1500, help="Canvas width in Craftland units (default: 1500).")
    parser.add_argument("--height", type=int, default=750, help="Canvas height in Craftland units (default: 750).")
    parser.add_argument("--plan", default=None, help="Optional output path for the extracted craftland-ui-entity-plan/v2 JSON.")
    parser.add_argument("--use-plan", default=None, help="Skip Playwright extraction and use an existing plan JSON file.")
    parser.add_argument("--dry-run", action="store_true", help="Extract plan and verify texture fileIds offline without connecting to Craftland MCP.")
    parser.add_argument("--snapshot", action="store_true", help="Open the created .ui asset and capture a ui-snapshot via MCP.")
    parser.add_argument(
        "--no-sync-slice9-meta",
        action="store_true",
        help="Skip syncing web 9-slice borders back to Craftland <sprite>.png.meta files during export.",
    )
    parser.add_argument("--replace", action="store_true", help="Replace an existing .ui asset (moves old to _Backup/ and rewires 5 binding layers).")
    parser.add_argument("--apply-partial", action="store_true", help="With --replace, proceed with swap even when unresolved bindings remain and emit rewire-todo.json.")
    parser.add_argument("--diff-only", action="store_true", help="Read-only pre-flight binding diff against target .ui without modifying any files.")
    parser.add_argument("--mapping", default=None, help="Optional JSON mapping overrides file for --replace or --diff-only.")
    parser.add_argument("--rollback", default=None, help="Restore an old .ui and its FC registrations from a <Name>_<ts>.bindings-backup.json manifest.")
    args = parser.parse_args()

    if args.rollback:
        manifest_path = Path(args.rollback).resolve()
        resolved_proj = (
            Path(args.project_root).resolve()
            if args.project_root
            else (detect_craftland_project_root(manifest_path) or Path.cwd().resolve())
        )
        mcp_url = discover_mcp_url(resolved_proj, override=args.mcp_url)
        client = CraftlandMcpClient(mcp_url)
        client.initialize()
        try:
            from craftland_ui_rewire import rollback_ui_replacement

            rb_res = rollback_ui_replacement(manifest_path, client, project_root=resolved_proj)
        finally:
            client.close()
        print(
            f"[ROLLBACK OK] Restored {rb_res['restoredUiPath']} (assetId: {rb_res['restoredAssetId']}, "
            f"parents: {rb_res['restoredParentRegistrations']}, children: {rb_res['restoredChildRegistrations']})"
        )
        return 0

    if not args.page:
        parser.error("--page is required unless --rollback is specified.")

    resolved_page = Path(args.page).resolve()
    resolved_proj = (
        Path(args.project_root).resolve()
        if args.project_root
        else (detect_craftland_project_root(resolved_page) or Path.cwd().resolve())
    )
    mcp_url_override = args.mcp_url
    ui_directory = args.ui_directory
    save_mcp = bool(args.save_mcp)

    if not args.dry_run or args.diff_only:
        detected_url, _ = discover_mcp_info(resolved_proj, override=mcp_url_override)
        if not detected_url:
            if sys.stdin.isatty() and not args.non_interactive:
                try:
                    mcp_url_override, ui_directory, prompt_save = _prompt_for_mcp_and_output_dir(
                        resolved_proj, ui_directory
                    )
                    save_mcp = save_mcp or prompt_save
                except McpNotDetectedError as exc:
                    print(f"[ERROR] {exc}", file=sys.stderr)
                    return 2
            else:
                print(
                    f"[ERROR] No Craftland Studio MCP server detected for project {resolved_proj.as_posix()}.\n"
                    "Please ask the user for:\n"
                    "  1. Craftland Studio MCP URL (--mcp-url \"http://127.0.0.1:<port>/mcp\")\n"
                    "  2. Target output directory (--ui-directory \"Assets/HUDs/_Draft\")",
                    file=sys.stderr,
                )
                return 2

    res = run_export_pipeline(
        page_path=resolved_page,
        project_root=resolved_proj,
        view_id=args.view,
        ui_name=args.ui_name,
        ui_directory=ui_directory or "Assets/HUDs/_Draft",
        mcp_url_override=mcp_url_override,
        width=args.width,
        height=args.height,
        plan_out_path=Path(args.plan) if args.plan else None,
        existing_plan_path=Path(args.use_plan) if args.use_plan else None,
        dry_run=args.dry_run,
        take_snapshot=args.snapshot,
        save_mcp_config=save_mcp,
        sync_slice9_meta=not args.no_sync_slice9_meta,
        replace_existing=bool(args.replace),
        apply_partial=bool(args.apply_partial),
        diff_only=bool(args.diff_only),
        mapping_path=Path(args.mapping) if args.mapping else None,
    )

    synced_meta = res.get("syncedMetaSlice9") or []
    if res.get("diffOnly"):
        ms = res["matchStats"]
        bs = res["bindingSummary"]
        print(
            f"[DIFF OK] Target {res['uiPath']} (assetId: {res['assetId']}) | "
            f"Registrations: {bs['parentRegistrationCount']} parent / {bs['childRegistrationCount']} child | "
            f"Scripts: {bs['scriptAttachmentCount']} | Comps: {bs['componentAttachmentCount']} | "
            f"EntityRefs: {bs['entityRefCount']} | Affected .fcg: {bs['affectedScriptFileCount']}"
        )
        print(
            f"  Bound entities: {ms['totalBoundEntities']} | Matched: {ms['matchedCount']} "
            f"(by ID: {ms['matchedById']}, by name: {ms['matchedByName']}, override: {ms['matchedByMapping']}) | "
            f"Unresolved: {ms['unresolvedCount']} | Diff JSON: {res['diffPath']}"
        )
        if res["unresolvedItems"]:
            print("  Unresolved items:")
            for item in res["unresolvedItems"][:10]:
                print(f"    - [{item['category']}] {item.get('oldName') or item.get('childKey') or item.get('propLabel')} ({item['reason']})")
        return 0

    if res.get("blocked"):
        ms = res["matchStats"]
        print(
            f"[REPLACE BLOCKED] {ms['unresolvedCount']} unresolved binding(s) found for {res['uiPath']}. "
            f"Live .ui was NOT modified. Review {res['rewireTodoPath']} and re-run with --mapping or --apply-partial."
        )
        return 3

    if res.get("dryRun"):
        print(
            f"[DRY-RUN OK] View '{res['view']}' -> {res['entityCount']} Craftland entities "
            f"(target: {res['uiPath']}, plan: {res['planPath']})"
        )
        if synced_meta:
            print(f"[9-SLICE META] {len(synced_meta)} texture .png.meta file(s) will be synced on live export:")
            for item in synced_meta:
                print(f"  - {item['metaPath']}: {item['previous']} -> {item['slice9']}")
    elif res.get("replaced"):
        rr = res["rewireReport"]
        rc = rr["rewiredCounts"]
        print(
            f"[REPLACE OK] Replaced {res['uiPath']} (assetId: {res['uiId']}, status: {res['status']}, "
            f"entities: {res['entityCount']}, backup: {res.get('backupPath')})"
        )
        print(
            f"  Rewired -> parentRegs={rc['parentRegistrations']}, childRegs={rc['childRegistrations']}, "
            f"scripts={rc['ecaScriptsEntities']}, comps={rc['componentEntities']}, "
            f"clickHandlers={rc['clickHandlerButtons']}, entityRefs={rc['entityRefsRemapped']} | "
            f"Audit staleRegs={rr['audit']['staleRegistrationCount']}, brokenRefs={rr['audit']['brokenEntityRefCount']}"
        )
        print(f"  Rewire report: {res['rewireTodoPath']}")
        if res.get("rollbackManifestPath"):
            print(f"  Rollback manifest: {res['rollbackManifestPath']}")
    else:
        print(
            f"[EXPORT OK] Created & saved {res['uiPath']} (assetId: {res['uiId']}, "
            f"entities: {res['entityCount']}, plan: {res['planPath']})"
        )
        if res.get("savedMcpPath"):
            print(f"[INFO] Saved MCP URL to {res['savedMcpPath']}")
        if synced_meta:
            print(f"[9-SLICE META] Synced {len(synced_meta)} texture .png.meta file(s):")
            for item in synced_meta:
                print(f"  - {item['metaPath']}: {item['previous']} -> {item['slice9']}")

    if res.get("warnings"):
        print(f"Warnings ({len(res['warnings'])}):")
        for w in res["warnings"]:
            msg = w.get("message") if isinstance(w, dict) else str(w)
            print(f"  - {msg}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
