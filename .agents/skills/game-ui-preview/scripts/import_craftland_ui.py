#!/usr/bin/env python3
"""Convert Craftland Studio .ui files (local or via MCP) into UICreator HTML previews.

Pipeline:
1. Parse Craftland .ui JSON entity trees (handling trailing //"{FE:... metadata lines).
2. Resolve every texture reference (by authoritative fileId, filePath, WorkshopIconLibrary
   lib:// mapping, or live Craftland MCP asset-get) and read sibling .png.meta 9-slice borders.
3. Sync referenced sprites into the shared UICreator catalog (in-place Assets/ in Craftland
   submodule mode, or copied under _catalog/imported/<project>/ in standalone/external mode).
4. Compile the entity hierarchy into responsive CSS RectTransform HTML inside a full UICreator
   Workbench page (Interactive / Edit UI / Wireframe, 4 Craftland resolutions, Behavior Spec,
   and lossless Passthrough Preservation for unsupported widget types).
5. Rebuild the Preview Hub gallery (previews/index.html + previews-data.js) and optionally run
   Playwright verification (--verify) and/or MCP ui-snapshot capture (--snapshot-compare).
"""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass, field
import html
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any
from urllib.parse import urlparse
import urllib.request

from PIL import Image

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from build_gallery import build_gallery, detect_craftland_project_root
from export_craftland_ui import (
    CraftlandMcpClient,
    _find_node_exe,
    discover_mcp_info,
    save_mcp_url_to_project,
)
from slice_sprites import (
    audit_slice_record,
    camel_to_snake_slug,
    classify_slice,
    is_white_mask,
    read_craftland_png_meta,
    slugify,
)


BASIC_WIDGET_TYPES = frozenset(
    {
        "UIRootEntity",
        "UIEmptyEntity",
        "UIImageEntity",
        "UIButtonEntity",
        "UITextEntity",
    }
)

UNSUPPORTED_BADGE_LABELS: dict[str, str] = {
    "UIScrollViewEntity": "ScrollView",
    "UIEasyListEntity": "EasyList",
    "UIEasyCellEntity": "EasyCell",
    "UILayoutEntityV2": "LayoutV2",
    "UIInputEntity": "Input",
    "UIToggleButtonEntity": "Toggle",
    "UIProfileEntity": "Profile",
    "UI3DContainerEntity": "3DContainer",
    "UIJoystickEntity": "Joystick",
    "UITouchPadEntity": "TouchPad",
    "UITextureEntity": "Texture",
    "UIPlatformFeatureEntity": "SocialBtn",
}


def parse_craftland_ui_text(raw: str) -> dict[str, Any]:
    """Parse a Craftland .ui file string, ignoring trailing //"{FE:... metadata comments."""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("Empty .ui file content")
    cleaned = raw.lstrip("\ufeff \t\r\n")
    decoder = json.JSONDecoder()
    data, _ = decoder.raw_decode(cleaned)
    if not isinstance(data, dict):
        raise ValueError(f"Expected JSON object at root of .ui file, got {type(data).__name__}")
    return data


def slugify_ui_name(name: str) -> str:
    """Convert a .ui filename or stem (e.g. 'BossInfo.ui') to a lowercase kebab-case slug."""
    stem = Path(str(name or "ui-preview")).stem
    s1 = re.sub(r"([a-z0-9])([A-Z])", r"\1-\2", stem)
    s2 = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1-\2", s1)
    s3 = re.sub(r"[^a-zA-Z0-9]+", "-", s2).strip("-").lower()
    return s3 or "imported-ui"


def humanize_ui_title(name: str) -> str:
    """Convert a .ui filename or stem into a readable display title."""
    stem = Path(str(name or "Imported UI")).stem
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", stem)
    spaced = re.sub(r"[_-]+", " ", spaced).strip()
    return spaced or "Imported UI"


def _fmt_num(val: Any, digits: int = 2) -> str:
    """Format a float/int cleanly without trailing .00 noise."""
    try:
        num = float(val)
    except (TypeError, ValueError):
        return "0"
    if not math.isfinite(num):
        return "0"
    rounded = round(num, digits)
    if abs(rounded) < 1e-6:
        return "0"
    if abs(rounded - round(rounded)) < 1e-6:
        return str(int(round(rounded)))
    return f"{rounded:.{digits}f}".rstrip("0").rstrip(".")


def _normalize_hex(raw: Any, fallback: str = "#FFFFFF") -> str:
    if isinstance(raw, dict):
        try:
            r = max(0, min(255, int(round(float(raw.get("r", 255) or 0)))))
            g = max(0, min(255, int(round(float(raw.get("g", 255) or 0)))))
            b = max(0, min(255, int(round(float(raw.get("b", 255) or 0)))))
            return f"#{r:02X}{g:02X}{b:02X}"
        except (TypeError, ValueError):
            return fallback
    s = str(raw or "").strip()
    if re.fullmatch(r"#[0-9a-fA-F]{6}", s):
        return s.upper()
    if re.fullmatch(r"#[0-9a-fA-F]{8}", s):
        return s[:7].upper()
    if re.fullmatch(r"#[0-9a-fA-F]{3}", s):
        return f"#{s[1]*2}{s[2]*2}{s[3]*2}".upper()
    return fallback


def _rgba_dict_to_css(obj: Any, default_alpha: float = 1.0) -> tuple[str, tuple[int, int, int, float]]:
    if not isinstance(obj, dict):
        return f"rgba(255, 255, 255, {_fmt_num(default_alpha, 3)})", (255, 255, 255, default_alpha)
    r = max(0, min(255, int(round(float(obj.get("r", 255) or 0)))))
    g = max(0, min(255, int(round(float(obj.get("g", 255) or 0)))))
    b = max(0, min(255, int(round(float(obj.get("b", 255) or 0)))))
    a_raw = obj.get("a", default_alpha)
    a = max(0.0, min(1.0, float(default_alpha if a_raw is None else a_raw)))
    return f"rgba({r}, {g}, {b}, {_fmt_num(a, 3)})", (r, g, b, a)


def _hex_to_rgba_css(hex_str: str, alpha: float = 1.0) -> str:
    hx = _normalize_hex(hex_str, "#000000")
    r = int(hx[1:3], 16)
    g = int(hx[3:5], 16)
    b = int(hx[5:7], 16)
    a = max(0.0, min(1.0, float(alpha)))
    return f"rgba({r}, {g}, {b}, {_fmt_num(a, 3)})"


def is_identity_white_gradient(grad_mode: Any, top_obj: Any, bot_obj: Any) -> bool:
    """Return True when Craftland gradient is disabled or a no-op white->white multiply."""
    try:
        mode = int(grad_mode or 0)
    except (TypeError, ValueError):
        return True
    if mode <= 0:
        return True
    _, (tr, tg, tb, ta) = _rgba_dict_to_css(top_obj, 1.0)
    _, (br, bg, bb, ba) = _rgba_dict_to_css(bot_obj, 1.0)
    return tr >= 254 and tg >= 254 and tb >= 254 and ta >= 0.999 and br >= 254 and bg >= 254 and bb >= 254 and ba >= 0.999


def _calc_axis_edge(pct: float, px_offset: float) -> str:
    pct_val = round(pct * 100.0, 4)
    off_val = round(px_offset, 2)
    pct_str = f"{_fmt_num(pct_val, 4)}%"
    if abs(off_val) < 0.01:
        return pct_str if abs(pct_val) > 1e-4 else "0px"
    if abs(pct_val) < 1e-4:
        return f"{_fmt_num(off_val, 2)}px"
    sign = "+" if off_val >= 0 else "-"
    return f"calc({pct_str} {sign} {_fmt_num(abs(off_val), 2)}px)"


def compute_rect_transform_css(
    tf: dict[str, Any] | None,
    *,
    in_flow_layout: bool = False,
) -> tuple[dict[str, str], dict[str, Any]]:
    """Translate Craftland Y-up RectTransform into responsive CSS properties and metadata."""
    tf = tf if isinstance(tf, dict) else {}
    a_min = tf.get("anchorMin") if isinstance(tf.get("anchorMin"), dict) else {}
    a_max = tf.get("anchorMax") if isinstance(tf.get("anchorMax"), dict) else {}
    pivot = tf.get("pivot") if isinstance(tf.get("pivot"), dict) else {}
    pos = tf.get("anchoredPosition") if isinstance(tf.get("anchoredPosition"), dict) else {}
    sd = tf.get("sizeDelta") if isinstance(tf.get("sizeDelta"), dict) else {}

    ax0 = float(a_min.get("x", 0.5) if a_min.get("x") is not None else 0.5)
    ay0 = float(a_min.get("y", 0.5) if a_min.get("y") is not None else 0.5)
    ax1 = float(a_max.get("x", ax0) if a_max.get("x") is not None else ax0)
    ay1 = float(a_max.get("y", ay0) if a_max.get("y") is not None else ay0)
    px = float(pivot.get("x", 0.5) if pivot.get("x") is not None else 0.5)
    py = float(pivot.get("y", 0.5) if pivot.get("y") is not None else 0.5)
    pos_x = float(pos.get("x", 0.0) if pos.get("x") is not None else 0.0)
    pos_y = float(pos.get("y", 0.0) if pos.get("y") is not None else 0.0)
    sd_x = float(sd.get("x", 100.0) if sd.get("x") is not None else 100.0)
    sd_y = float(sd.get("y", 100.0) if sd.get("y") is not None else 100.0)
    rotate = float(tf.get("rotate", 0.0) or 0.0)

    styles: dict[str, str] = {}
    if in_flow_layout:
        styles["position"] = "relative"
        styles["width"] = f"{_fmt_num(max(1.0, sd_x), 2)}px"
        styles["height"] = f"{_fmt_num(max(1.0, sd_y), 2)}px"
    else:
        styles["position"] = "absolute"
        # X axis
        if abs(ax1 - ax0) < 1e-5:
            off_x = pos_x - px * sd_x
            styles["left"] = _calc_axis_edge(ax0, off_x)
            styles["width"] = f"{_fmt_num(max(0.0, sd_x), 2)}px"
        else:
            off_l = pos_x - px * sd_x
            off_r = -pos_x - (1.0 - px) * sd_x
            styles["left"] = _calc_axis_edge(ax0, off_l)
            styles["right"] = _calc_axis_edge(1.0 - ax1, off_r)

        # Y axis (Craftland Y-up -> CSS bottom is Y-up, CSS top is Y-down)
        if abs(ay1 - ay0) < 1e-5:
            off_y = pos_y - py * sd_y
            styles["bottom"] = _calc_axis_edge(ay0, off_y)
            styles["height"] = f"{_fmt_num(max(0.0, sd_y), 2)}px"
        else:
            off_b = pos_y - py * sd_y
            off_t = -pos_y - (1.0 - py) * sd_y
            styles["bottom"] = _calc_axis_edge(ay0, off_b)
            styles["top"] = _calc_axis_edge(1.0 - ay1, off_t)

    if abs(rotate) > 1e-4:
        styles["transform-origin"] = f"{_fmt_num(px * 100.0, 2)}% {_fmt_num((1.0 - py) * 100.0, 2)}%"
        # Unity/Craftland Z rotation is counter-clockwise; CSS rotate is clockwise.
        styles["rotate"] = f"{_fmt_num(-rotate, 2)}deg"

    meta = {
        "anchorMin": f"{_fmt_num(ax0, 3)},{_fmt_num(ay0, 3)}",
        "anchorMax": f"{_fmt_num(ax1, 3)},{_fmt_num(ay1, 3)}",
        "pivot": f"{_fmt_num(px, 3)},{_fmt_num(py, 3)}",
        "rotate": rotate,
    }
    return styles, meta


def compute_filled_mask_css(fill_dir: int, fill_amount: float, invert_fill: bool) -> tuple[str, str]:
    """Mirror pixel-ui-kit.js computeFilledMaskStyles for static HTML hydration."""
    amt = max(0.0, min(1.0, float(fill_amount)))
    pct = _fmt_num((1.0 - amt) * 100.0, 2)
    if fill_dir == 0:
        clip = f"inset(0 0 0 {pct}%)" if invert_fill else f"inset(0 {pct}% 0 0)"
        return clip, "none"
    if fill_dir == 1:
        clip = f"inset(0 0 {pct}% 0)" if invert_fill else f"inset({pct}% 0 0 0)"
        return clip, "none"
    if fill_dir == 2:
        deg = _fmt_num(amt * 90.0, 2)
        rem = _fmt_num(90.0 - amt * 90.0, 2)
        mask = (
            f"conic-gradient(from 0deg at 0% 100%, transparent 0deg {rem}deg, #000 {rem}deg 90deg, transparent 90deg)"
            if invert_fill
            else f"conic-gradient(from 0deg at 0% 100%, #000 0deg {deg}deg, transparent {deg}deg)"
        )
        return "none", mask
    if fill_dir == 3:
        deg = _fmt_num(amt * 180.0, 2)
        rem = _fmt_num(180.0 - amt * 180.0, 2)
        mask = (
            f"conic-gradient(from -90deg at 50% 100%, transparent 0deg {rem}deg, #000 {rem}deg 180deg, transparent 180deg)"
            if invert_fill
            else f"conic-gradient(from -90deg at 50% 100%, #000 0deg {deg}deg, transparent {deg}deg)"
        )
        return "none", mask
    deg = _fmt_num(amt * 360.0, 2)
    rem = _fmt_num(360.0 - amt * 360.0, 2)
    mask = (
        f"conic-gradient(from 0deg at 50% 50%, transparent 0deg {rem}deg, #000 {rem}deg 360deg)"
        if invert_fill
        else f"conic-gradient(from 0deg at 50% 50%, #000 0deg {deg}deg, transparent {deg}deg)"
    )
    return "none", mask


def _extract_source_ref(src_obj: Any) -> tuple[str | None, str | None]:
    if not isinstance(src_obj, dict):
        return None, None
    fid = str(src_obj.get("fileId") or "").strip() or None
    fpath = str(src_obj.get("filePath") or "").replace("\\", "/").strip() or None
    return fid, fpath


def _pick_dict_keys(src: Any, keys: tuple[str, ...]) -> dict[str, Any]:
    if not isinstance(src, dict):
        return {}
    return {k: src[k] for k in keys if k in src and src[k] is not None}


def extract_passthrough_props(entity_type: str, props_data: dict[str, Any]) -> dict[str, Any]:
    """Extract Craftland MCP-compatible dotted properties for unsupported widget passthrough."""
    out: dict[str, Any] = {}
    if entity_type in ("UIScrollViewEntity", "UIEasyListEntity"):
        sv = props_data.get("scrollView")
        if isinstance(sv, dict):
            for k in (
                "direction",
                "restrict",
                "smoothStart",
                "cancelIFFits",
                "disableCollider",
                "scrollWheelFactor",
                "momentumAmount",
                "dragEffect",
            ):
                if k in sv and sv[k] is not None:
                    out[f"scrollView.{k}"] = sv[k]
    if entity_type == "UIEasyListEntity":
        el = props_data.get("easyList")
        if isinstance(el, dict):
            for k in (
                "fillDirection",
                "cellSize",
                "space",
                "constraint",
                "constraintCount",
                "extraCacheLineCount",
                "allowMultipleSelections",
            ):
                if k in el and el[k] is not None:
                    out[f"easyList.{k}"] = el[k]
    elif entity_type == "UIEasyCellEntity":
        ec = props_data.get("easyCell")
        if isinstance(ec, dict) and ec.get("triggerButton") is not None:
            out["easyCell.triggerButton"] = ec["triggerButton"]
    elif entity_type == "UILayoutEntityV2":
        lay = props_data.get("layout")
        if isinstance(lay, dict):
            for k in ("type", "constraint", "sortType"):
                if k in lay and lay[k] is not None:
                    out[f"layout.{k}"] = lay[k]
    elif entity_type == "UIInputEntity":
        txt = props_data.get("text")
        if isinstance(txt, dict):
            for k in ("font", "fontSize", "color", "placeholder", "maxLength", "wordWrap"):
                if k in txt and txt[k] is not None:
                    out[f"text.{k}"] = txt[k]
    elif entity_type == "UIToggleButtonEntity":
        tg = props_data.get("toggle")
        if isinstance(tg, dict):
            for k in ("unSelectedColor", "selectedColor", "disableCollider"):
                if k in tg and tg[k] is not None:
                    out[f"toggle.{k}"] = tg[k]
            for sk in ("unSelectedSprite", "selectedSprite"):
                fid, _ = _extract_source_ref(tg.get(sk))
                if fid:
                    out[f"toggle.{sk}"] = fid
    elif entity_type == "UIProfileEntity":
        prof = props_data.get("profile")
        if isinstance(prof, dict):
            for k in ("showType", "scale", "showPin", "showName", "showRank", "rankType"):
                if k in prof and prof[k] is not None:
                    out[f"profile.{k}"] = prof[k]
    elif entity_type == "UI3DContainerEntity":
        cont = props_data.get("container")
        if isinstance(cont, dict):
            for k in ("rotation", "scale"):
                if k in cont and cont[k] is not None:
                    out[f"container.{k}"] = cont[k]
            fid, _ = _extract_source_ref(cont.get("resource"))
            if fid:
                out["container.resource"] = fid
    elif entity_type == "UIJoystickEntity":
        js = props_data.get("joystick")
        if isinstance(js, dict):
            for k in (
                "backGroundRadius",
                "joystickCapRadius",
                "joystickCapDragRadius",
                "arrowOffset",
                "activatedAlpha",
                "inactivatedAlpha",
                "disableCollider",
            ):
                if k in js and js[k] is not None:
                    out[f"joystick.{k}"] = js[k]
    elif entity_type == "UITouchPadEntity":
        tp = props_data.get("touchPad")
        if isinstance(tp, dict):
            for k in ("allowPressedOutside", "disableCollider"):
                if k in tp and tp[k] is not None:
                    out[f"touchPad.{k}"] = tp[k]
    elif entity_type == "UITextureEntity":
        tx = props_data.get("texture")
        if isinstance(tx, dict):
            for k in ("fillType", "colorTint"):
                if k in tx and tx[k] is not None:
                    out[f"texture.{k}"] = tx[k]
            rev = tx.get("reverse")
            if isinstance(rev, dict):
                if rev.get("x") is not None:
                    out["texture.reverse.x"] = bool(rev["x"])
                if rev.get("y") is not None:
                    out["texture.reverse.y"] = bool(rev["y"])
            fid, _ = _extract_source_ref(tx.get("resource"))
            if fid:
                out["texture.resource"] = fid
    elif entity_type == "UIPlatformFeatureEntity":
        soc = props_data.get("social")
        if isinstance(soc, dict):
            for k in ("type", "style"):
                if k in soc and soc[k] is not None:
                    out[f"social.{k}"] = soc[k]
    return out


@dataclass
class ResolvedTexture:
    slice_id: str
    slice_9: list[int] | None
    width: int
    height: int
    file_id: str | None = None
    asset_path: str | None = None


class CraftlandTextureResolver:
    """Resolve .ui texture references to UICreator catalog slice IDs and sync manifest.json/catalog-data.js."""

    def __init__(
        self,
        catalog_dir: Path,
        workspace_root: Path,
        source_project_root: Path | None = None,
        mcp_client: CraftlandMcpClient | None = None,
        project_slug: str | None = None,
    ) -> None:
        self.catalog_dir = catalog_dir.resolve()
        self.workspace_root = workspace_root.resolve()
        self.source_project_root = source_project_root.resolve() if source_project_root else None
        self.mcp_client = mcp_client
        self.uicreator_root = _SCRIPTS_DIR.parents[3].resolve()
        self.project_slug = slugify(
            project_slug or (self.source_project_root.name if self.source_project_root else "craftland")
        )

        self.manifest: dict[str, Any] = self._load_manifest()
        self.slices: dict[str, dict[str, Any]] = self.manifest.setdefault("slices", {})
        self.by_file_id: dict[str, str] = {}
        self.by_asset_path: dict[str, str] = {}
        self._rebuild_catalog_lookup()

        self.ws_ids: dict[str, str] = self._load_workshop_ids()
        self.ws_id_to_path: dict[str, str] = {v: k for k, v in self.ws_ids.items()}
        self.ws_dir = self.uicreator_root / "assets" / "WorkshopIconLibrary"

        self.local_by_file_id: dict[str, tuple[Path, str, list[int] | None]] = {}
        self.local_by_rel_path: dict[str, tuple[Path, str, list[int] | None]] = {}
        self.local_by_name: dict[str, list[tuple[Path, str, list[int] | None]]] = {}
        self._indexed_roots: set[Path] = set()
        self._mcp_cache: dict[str, dict[str, Any] | None] = {}
        self.dirty = False

        if self.source_project_root:
            self._index_source_project(self.source_project_root)

    def _load_manifest(self) -> dict[str, Any]:
        manifest_path = self.catalog_dir / "manifest.json"
        if manifest_path.is_file():
            try:
                loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict) and isinstance(loaded.get("slices"), dict):
                    return loaded
            except (OSError, json.JSONDecodeError):
                pass
        proj_root_rel = Path(os.path.relpath(self.workspace_root, start=self.catalog_dir)).as_posix().rstrip("/") + "/"
        return {
            "input_dir": "Assets/Sprites",
            "project_root_rel": proj_root_rel,
            "craftland_project": True,
            "total_sources": 0,
            "total_slices": 0,
            "contact_sheets": [],
            "sources": [],
            "slices": {},
        }

    def _rebuild_catalog_lookup(self) -> None:
        self.by_file_id.clear()
        self.by_asset_path.clear()
        for sid, rec in self.slices.items():
            if not isinstance(rec, dict):
                continue
            fid = str(rec.get("craftland_file_id") or "").strip()
            if fid:
                self.by_file_id[fid] = sid
            for key in ("craftland_asset_path", "source_file"):
                ap = str(rec.get(key) or "").replace("\\", "/").strip().lower()
                if ap and ap not in self.by_asset_path:
                    self.by_asset_path[ap] = sid

    def _load_workshop_ids(self) -> dict[str, str]:
        ws_file = _SCRIPTS_DIR / "workshop_icon_library_ids.json"
        if ws_file.is_file():
            try:
                data = json.loads(ws_file.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return {str(k): str(v) for k, v in data.items()}
            except (OSError, json.JSONDecodeError):
                pass
        return {}

    def _index_source_project(self, proj_root: Path) -> None:
        resolved = proj_root.resolve()
        if resolved in self._indexed_roots:
            return
        self._indexed_roots.add(resolved)
        if self.source_project_root is None:
            self.source_project_root = resolved
            self.project_slug = slugify(resolved.name)

        assets_dir = resolved / "Assets"
        if not assets_dir.is_dir():
            return
        for png_path in sorted(assets_dir.rglob("*.png"), key=lambda p: p.as_posix().lower()):
            if not png_path.is_file():
                continue
            try:
                rel_posix = png_path.resolve().relative_to(resolved).as_posix()
            except ValueError:
                rel_posix = png_path.name
            file_id, meta_s9 = read_craftland_png_meta(png_path)
            entry = (png_path.resolve(), rel_posix, meta_s9)
            if file_id:
                self.local_by_file_id[file_id] = entry
            self.local_by_rel_path[rel_posix.lower()] = entry
            self.local_by_name.setdefault(png_path.name.lower(), []).append(entry)

    def _unique_slice_id(self, base_id: str) -> str:
        sid = base_id
        n = 2
        while sid in self.slices:
            sid = f"{base_id}_{n}"
            n += 1
        return sid

    def _is_submodule_in_place(self, png_path: Path) -> bool:
        try:
            png_path.resolve().relative_to(self.workspace_root)
            return True
        except ValueError:
            return False

    def _register_png(
        self,
        png_path: Path,
        *,
        craftland_asset_path: str,
        file_id: str | None,
        meta_slice_9: list[int] | None,
        preferred_id: str | None = None,
        group: str = "Imported",
        is_workshop: bool = False,
    ) -> ResolvedTexture | None:
        if not png_path.is_file():
            return None

        resolved_png = png_path.resolve()
        resolved_cat = self.catalog_dir.resolve()
        try:
            rel_inside_cat = resolved_png.relative_to(resolved_cat).as_posix()
        except ValueError:
            rel_inside_cat = None

        if rel_inside_cat is not None:
            file_field = rel_inside_cat
            source_field = rel_inside_cat if is_workshop else (craftland_asset_path or rel_inside_cat)
        elif is_workshop:
            try:
                rel_from_ws = resolved_png.relative_to(self.workspace_root).as_posix()
                file_field = rel_from_ws
                source_field = rel_from_ws
            except ValueError:
                # Copy Workshop icon into catalog imported/workshop when catalog lives outside UICreator workspace
                dest = (self.catalog_dir / "imported" / "workshop" / png_path.name).resolve()
                dest.parent.mkdir(parents=True, exist_ok=True)
                if not dest.exists():
                    shutil.copy2(png_path, dest)
                file_field = f"imported/workshop/{png_path.name}"
                source_field = file_field
        elif self._is_submodule_in_place(png_path):
            rel_ws = resolved_png.relative_to(self.workspace_root).as_posix()
            file_field = rel_ws
            source_field = rel_ws
        else:
            rel_clean = re.sub(r"^[a-zA-Z]:/", "", craftland_asset_path.replace("\\", "/").lstrip("/"))
            dest = (self.catalog_dir / "imported" / self.project_slug / rel_clean).resolve()
            dest.parent.mkdir(parents=True, exist_ok=True)
            if not dest.exists() or dest.stat().st_size != png_path.stat().st_size:
                shutil.copy2(png_path, dest)
            rel_cat = dest.relative_to(self.catalog_dir).as_posix()
            file_field = rel_cat
            source_field = craftland_asset_path

        with Image.open(png_path) as raw_im:
            im = raw_im.convert("RGBA")
            w, h = im.size
            white_mask = is_white_mask(im)

        cat = classify_slice(Path(craftland_asset_path), w, h)
        if meta_slice_9 is not None and cat == "icon" and w >= 16 and h >= 16:
            cat = "panel"

        base_id = preferred_id or camel_to_snake_slug(png_path.stem)
        slice_id = self._unique_slice_id(base_id)
        try:
            fsize = png_path.stat().st_size
        except OSError:
            fsize = None

        audit_warns = audit_slice_record(
            slice_id=slice_id,
            rel_posix=craftland_asset_path,
            width=w,
            height=h,
            category=cat,
            slice_9=meta_slice_9,
            file_size_bytes=fsize,
        )

        record: dict[str, Any] = {
            "id": slice_id,
            "file": file_field,
            "source_file": source_field,
            "group": group,
            "bbox": [0, 0, w, h],
            "width": w,
            "height": h,
            "category": cat,
            "slice_9": meta_slice_9,
            "is_white_mask_candidate": white_mask,
        }
        if file_id:
            record["craftland_file_id"] = file_id
        if craftland_asset_path:
            record["craftland_asset_path"] = craftland_asset_path
        if fsize is not None:
            record["file_size_bytes"] = fsize
        if audit_warns:
            record["audit_warnings"] = audit_warns

        self.slices[slice_id] = record
        if file_id:
            self.by_file_id[file_id] = slice_id
        self.by_asset_path[craftland_asset_path.replace("\\", "/").strip().lower()] = slice_id
        self.dirty = True

        return ResolvedTexture(
            slice_id=slice_id,
            slice_9=meta_slice_9,
            width=w,
            height=h,
            file_id=file_id,
            asset_path=craftland_asset_path,
        )

    def _resolve_via_mcp(self, file_id: str | None, file_path: str | None) -> tuple[Path, str, str | None, list[int] | None] | None:
        if self.mcp_client is None:
            return None
        for query in (file_id, file_path):
            if not query:
                continue
            if query in self._mcp_cache:
                res = self._mcp_cache[query]
            else:
                try:
                    res = self.mcp_client.call_tool("asset-get", {"assetId": query, "withEntities": "false"})
                except Exception:
                    res = None
                self._mcp_cache[query] = res if isinstance(res, dict) else None
            if not isinstance(res, dict):
                continue
            preview_raw = str(res.get("preview") or "").strip()
            if preview_raw:
                asset_path = str(res.get("assetPath") or file_path or "").replace("\\", "/")
                real_fid_fallback = str(res.get("id") or file_id or "").strip() or None
                if preview_raw.startswith("http://") or preview_raw.startswith("https://"):
                    fname = Path(asset_path or urlparse(preview_raw).path).name or f"{real_fid_fallback or 'texture'}.png"
                    dest = (self.catalog_dir / "imported" / "workshop" / fname).resolve()
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    if not dest.is_file():
                        try:
                            with urllib.request.urlopen(preview_raw, timeout=15) as resp:
                                dest.write_bytes(resp.read())
                        except Exception:
                            dest = Path("")
                    if dest.is_file():
                        return dest, (asset_path or f"lib://fftextures/WorkshopIconLibrary/{fname}"), real_fid_fallback, None

                preview_clean = preview_raw.split("?", 1)[0]
                if preview_clean.lower().startswith("file://"):
                    preview_clean = urllib.request.url2pathname(urlparse(preview_clean).path)
                p = Path(preview_clean)
                if not p.is_file() and ("OneDrive\\Documents\\" in preview_clean or "OneDrive/Documents/" in preview_clean):
                    alt = preview_clean.replace("OneDrive\\Documents\\", "Documents\\").replace("OneDrive/Documents/", "Documents/")
                    if Path(alt).is_file():
                        p = Path(alt)
                if p.is_file():
                    detected = detect_craftland_project_root(p)
                    if detected:
                        self._index_source_project(detected)
                    real_fid, meta_s9 = read_craftland_png_meta(p)
                    return p, (asset_path or p.name), real_fid or real_fid_fallback, meta_s9
        return None

    def resolve(self, src_obj: Any) -> ResolvedTexture | None:
        file_id, file_path = _extract_source_ref(src_obj)
        if not file_id and not file_path:
            return None

        # 1. Existing catalog match by authoritative fileId first, then assetPath
        if file_id and file_id in self.by_file_id:
            sid = self.by_file_id[file_id]
            rec = self.slices[sid]
            return ResolvedTexture(
                slice_id=sid,
                slice_9=rec.get("slice_9"),
                width=int(rec.get("width") or 0),
                height=int(rec.get("height") or 0),
                file_id=file_id,
                asset_path=rec.get("craftland_asset_path") or rec.get("source_file"),
            )

        # 2. Built-in WorkshopIconLibrary (lib://fftextures/WorkshopIconLibrary/...)
        lib_path = file_path
        if not lib_path and file_id and file_id in self.ws_id_to_path:
            lib_path = self.ws_id_to_path[file_id]
        if lib_path and (lib_path.startswith("lib://") or "workshopiconlibrary/" in lib_path.lower()):
            fname = Path(lib_path).name
            norm_lib = f"lib://fftextures/WorkshopIconLibrary/{fname}"
            if norm_lib.lower() in self.by_asset_path:
                sid = self.by_asset_path[norm_lib.lower()]
                rec = self.slices[sid]
                return ResolvedTexture(
                    slice_id=sid,
                    slice_9=rec.get("slice_9"),
                    width=int(rec.get("width") or 0),
                    height=int(rec.get("height") or 0),
                    file_id=rec.get("craftland_file_id") or file_id,
                    asset_path=norm_lib,
                )
            ws_png = self.ws_dir / fname
            if ws_png.is_file():
                resolved_fid = file_id or self.ws_ids.get(norm_lib)
                return self._register_png(
                    ws_png,
                    craftland_asset_path=norm_lib,
                    file_id=resolved_fid,
                    meta_slice_9=None,
                    preferred_id=f"ws_{slugify(ws_png.stem)}",
                    group="WorkshopIconLibrary",
                    is_workshop=True,
                )

        # 3. Existing catalog match by normalized assetPath
        if file_path and file_path.lower() in self.by_asset_path:
            sid = self.by_asset_path[file_path.lower()]
            rec = self.slices[sid]
            return ResolvedTexture(
                slice_id=sid,
                slice_9=rec.get("slice_9"),
                width=int(rec.get("width") or 0),
                height=int(rec.get("height") or 0),
                file_id=rec.get("craftland_file_id") or file_id,
                asset_path=rec.get("craftland_asset_path") or file_path,
            )

        # 4. Local source Craftland project Assets/ (fileId beats stale filePath)
        hit = None
        if file_id and file_id in self.local_by_file_id:
            hit = self.local_by_file_id[file_id]
        elif file_path and file_path.lower() in self.local_by_rel_path:
            hit = self.local_by_rel_path[file_path.lower()]
        elif file_path:
            fname = Path(file_path).name.lower()
            candidates = self.local_by_name.get(fname) or []
            if len(candidates) == 1:
                hit = candidates[0]

        if hit is not None:
            png_path, rel_posix, meta_s9 = hit
            return self._register_png(
                png_path,
                craftland_asset_path=rel_posix,
                file_id=file_id,
                meta_slice_9=meta_s9,
                group=Path(rel_posix).parts[1] if len(Path(rel_posix).parts) > 2 else "Assets",
            )

        # 5. Live MCP asset-get fallback (handles moved assets, external project root, and lib:// CDN fallback)
        mcp_hit = self._resolve_via_mcp(file_id, file_path)
        if mcp_hit is not None:
            png_path, asset_path, real_fid, meta_s9 = mcp_hit
            is_ws = asset_path.startswith("lib://") or "workshopiconlibrary/" in asset_path.lower()
            return self._register_png(
                png_path,
                craftland_asset_path=asset_path,
                file_id=real_fid,
                meta_slice_9=meta_s9,
                preferred_id=f"ws_{slugify(png_path.stem)}" if is_ws else None,
                group="WorkshopIconLibrary" if is_ws else (Path(asset_path).parts[1] if len(Path(asset_path).parts) > 2 else "Assets"),
                is_workshop=is_ws,
            )

        return None

    def flush(self) -> None:
        """Persist updated manifest.json and catalog-data.js additively."""
        if not self.dirty and (self.catalog_dir / "manifest.json").is_file() and (self.catalog_dir / "catalog-data.js").is_file():
            return
        self.catalog_dir.mkdir(parents=True, exist_ok=True)
        self.manifest["total_slices"] = len(self.slices)
        proj_root_rel = Path(os.path.relpath(self.workspace_root, start=self.catalog_dir)).as_posix().rstrip("/") + "/"
        self.manifest["project_root_rel"] = proj_root_rel

        manifest_path = self.catalog_dir / "manifest.json"
        manifest_path.write_text(json.dumps(self.manifest, indent=2), encoding="utf-8")

        catalog_js_path = self.catalog_dir / "catalog-data.js"
        catalog_js_path.write_text(
            "// Auto-generated by import_craftland_ui.py / slice_sprites.py for file:// preview compatibility\n"
            f"window.SPRITE_CATALOG = {json.dumps(self.manifest, separators=(',', ':'))};\n",
            encoding="utf-8",
        )
        self.dirty = False


def _style_dict_to_str(styles: dict[str, str]) -> str:
    return "; ".join(f"{k}: {v}" for k, v in styles.items() if v != "")


def _format_slice9_attr(sliced_border: Any) -> list[int] | None:
    if not isinstance(sliced_border, dict):
        return None
    t = max(0, int(round(float(sliced_border.get("top", 0) or 0))))
    r = max(0, int(round(float(sliced_border.get("right", 0) or 0))))
    b = max(0, int(round(float(sliced_border.get("bottom", 0) or 0))))
    l = max(0, int(round(float(sliced_border.get("left", 0) or 0))))
    return [t, r, b, l] if (t or r or b or l) else None


def _build_text_shadow_css(text_obj: dict[str, Any]) -> str:
    shadows: list[str] = []
    if text_obj.get("outline"):
        oc = _hex_to_rgba_css(
            str(text_obj.get("outlineColor") or "#000000"),
            float(text_obj.get("outlineAlpha", 1.0) if text_obj.get("outlineAlpha") is not None else 1.0),
        )
        ow = max(1.0, float(text_obj.get("outlineOffset", 1.0) or 1.0))
        ow_s = _fmt_num(ow, 1)
        for dx, dy in (
            (-1, -1),
            (0, -1),
            (1, -1),
            (-1, 0),
            (1, 0),
            (-1, 1),
            (0, 1),
            (1, 1),
        ):
            sx = "0" if dx == 0 else (f"-{ow_s}px" if dx < 0 else f"{ow_s}px")
            sy = "0" if dy == 0 else (f"-{ow_s}px" if dy < 0 else f"{ow_s}px")
            shadows.append(f"{sx} {sy} 0 {oc}")
    if text_obj.get("shadow"):
        sc = _hex_to_rgba_css(
            str(text_obj.get("shadowColor") or "#000000"),
            float(text_obj.get("shadowAlpha", 1.0) if text_obj.get("shadowAlpha") is not None else 1.0),
        )
        so = text_obj.get("shadowOffset") if isinstance(text_obj.get("shadowOffset"), dict) else {}
        ox = float(so.get("x", 1.0) if so.get("x") is not None else 1.0)
        oy = float(so.get("y", 1.0) if so.get("y") is not None else 1.0)
        shadows.append(f"{_fmt_num(ox, 1)}px {_fmt_num(oy, 1)}px 0 {sc}")
    return ", ".join(shadows)


@dataclass
class CompileStats:
    total_entities: int = 0
    entity_counts: Counter[str] = field(default_factory=Counter)
    inactive_count: int = 0
    button_names: list[str] = field(default_factory=list)
    unsupported_widgets: list[dict[str, str]] = field(default_factory=list)
    warnings: list[dict[str, Any]] = field(default_factory=list)
    slice_ids_used: set[str] = field(default_factory=set)


def compile_ui_tree_to_html(
    ui_doc: dict[str, Any],
    resolver: CraftlandTextureResolver,
    *,
    title: str,
    slug: str,
    source_label: str,
    catalog_rel: str,
) -> tuple[str, int, int, CompileStats]:
    """Compile a Craftland .ui JSON tree into a complete UICreator HTML preview document."""
    stats = CompileStats()

    root_pd = ui_doc.get("propsData") if isinstance(ui_doc.get("propsData"), dict) else {}
    root_tf = root_pd.get("transform") if isinstance(root_pd.get("transform"), dict) else {}
    root_sd = root_tf.get("sizeDelta") if isinstance(root_tf.get("sizeDelta"), dict) else {}
    canvas_w = max(320, int(round(float(root_sd.get("x", 1500) or 1500))))
    canvas_h = max(240, int(round(float(root_sd.get("y", 750) or 750))))

    def render_visual_media(
        comp: dict[str, Any],
        *,
        is_button: bool,
        entity_name: str,
        classes: list[str],
        styles: dict[str, str],
        attrs: dict[str, str],
    ) -> list[str]:
        """Populate classes/styles/attrs for UIImageEntity or UIButtonEntity and return prefix children."""
        prefix_children: list[str] = []
        src_key = "spriteName" if is_button else "source"
        tex = resolver.resolve(comp.get(src_key))
        raw_fid, raw_fpath = _extract_source_ref(comp.get(src_key))

        try:
            raw_ft = int(comp.get("fillType", 1 if is_button else 0) or 0)
        except (TypeError, ValueError):
            raw_ft = 0
        # Normalize Craftland fillType 4 and 5 both to Fit (5 in pixel-ui-kit.js)
        norm_ft = 5 if raw_ft in (4, 5) else (raw_ft if raw_ft in (0, 1, 2, 3) else 0)
        attrs["data-fill-type"] = str(norm_ft)

        if tex is not None:
            attrs["data-slice-id"] = tex.slice_id
            stats.slice_ids_used.add(tex.slice_id)
            widget_s9 = _format_slice9_attr(comp.get("slicedBorder"))
            eff_s9 = widget_s9 or tex.slice_9

            if norm_ft == 1:
                if eff_s9 and any(eff_s9):
                    classes.extend(["px-9slice", "px-9slice--hd"])
                    if widget_s9:
                        attrs["data-slice-9"] = ",".join(str(v) for v in widget_s9)
                    if comp.get("centerInvisible"):
                        classes.append("px-9slice-no-center")
                else:
                    # Zero-border fillType 1: render simple without bogus 12px fallback, preserve data-fill-type="1"
                    classes.extend(["px-9slice", "px-9slice--hd", "px-img-simple"])
            elif norm_ft == 0:
                classes.append("px-img-simple")
            elif norm_ft == 2:
                classes.append("px-img-tiled")
            elif norm_ft == 3:
                classes.append("px-img-filled")
                try:
                    f_dir = int(comp.get("fillDir", 0) or 0)
                except (TypeError, ValueError):
                    f_dir = 0
                f_amt = float(comp.get("fillAmount", 1.0) if comp.get("fillAmount") is not None else 1.0)
                f_inv = bool(comp.get("invertFill", False))
                clip_css, mask_css = compute_filled_mask_css(f_dir, f_amt, f_inv)
                styles["--px-fill-clip"] = clip_css
                styles["--px-fill-mask"] = mask_css
            elif norm_ft == 5:
                classes.append("px-img-fit")
        elif raw_fid or raw_fpath:
            stats.warnings.append(
                {
                    "type": "unresolved-texture",
                    "entity": entity_name,
                    "fileId": raw_fid,
                    "filePath": raw_fpath,
                    "message": f'Unresolved texture on "{entity_name}" (fileId={raw_fid!r}, filePath={raw_fpath!r}).',
                }
            )

        color_key = "normal" if is_button else "color"
        tint_hex = _normalize_hex(comp.get(color_key), "#FFFFFF")
        if tint_hex != "#FFFFFF":
            attrs["data-tint"] = tint_hex

        if is_button:
            if comp.get("disableCollider"):
                classes.append("px-btn-passthrough")
            pressed_hex = _normalize_hex(comp.get("pressed"), "#C5C5C5")
            if pressed_hex != "#C5C5C5":
                styles["--cl-btn-pressed"] = pressed_hex

        rev = comp.get("reverse")
        if isinstance(rev, dict) and (rev.get("x") or rev.get("y")):
            classes.append("px-flip-active")
            styles["--px-flip-x"] = "-1" if rev.get("x") else "1"
            styles["--px-flip-y"] = "-1" if rev.get("y") else "1"

        grad_mode = comp.get("gradient")
        grad_top = comp.get("gradientTop")
        grad_bot = comp.get("gradientBottom")
        if not is_identity_white_gradient(grad_mode, grad_top, grad_bot):
            dir_deg = "90deg" if int(grad_mode or 1) == 2 else "180deg"
            top_css, _ = _rgba_dict_to_css(grad_top, 1.0)
            bot_css, _ = _rgba_dict_to_css(grad_bot, 1.0)
            classes.append("px-has-grad")
            styles["--px-grad-bg"] = f"linear-gradient({dir_deg}, {top_css} 0%, {bot_css} 100%)"
            prefix_children.append('<div class="px-grad-overlay" aria-hidden="true"></div>')

        return prefix_children

    def render_children(children: list[Any], indent: str, *, in_flow_layout: bool = False) -> list[str]:
        if not children:
            return []
        # Sort stably by Craftland priority so higher priority renders on top
        indexed = list(enumerate(c for c in children if isinstance(c, dict)))
        indexed.sort(key=lambda pair: (float((pair[1].get("propsData") or {}).get("priority", 0) or 0), pair[0]))
        out_lines: list[str] = []
        for idx, child in indexed:
            out_lines.extend(render_node(child, indent, order_idx=idx, in_flow_layout=in_flow_layout))
        return out_lines

    def render_node(
        node: dict[str, Any],
        indent: str,
        *,
        order_idx: int = 0,
        in_flow_layout: bool = False,
    ) -> list[str]:
        et = str((node.get("_tag") or {}).get("type") or "UIEmptyEntity")
        eid = str(node.get("_entityId") or f"node_{stats.total_entities}")
        ename = str(node.get("_entityName") or et.replace("Entity", "") or "Widget").strip()
        pd = node.get("propsData") if isinstance(node.get("propsData"), dict) else {}

        stats.total_entities += 1
        stats.entity_counts[et] += 1

        active_self = pd.get("activeSelf")
        active_val = (node.get("activeValue") or {}).get("selfValue")
        is_active = (active_self is not False) and (active_val is not False)
        if not is_active:
            stats.inactive_count += 1

        tf_styles, tf_meta = compute_rect_transform_css(pd.get("transform"), in_flow_layout=in_flow_layout)

        classes: list[str] = ["px-cl-node"]
        if not is_active:
            classes.append("px-cl-inactive")
        styles: dict[str, str] = dict(tf_styles)
        attrs: dict[str, str] = {
            "data-craftland-name": ename,
            "data-craftland-id": eid,
            "data-craftland-type": et,
            "data-anchor-min": tf_meta["anchorMin"],
            "data-anchor-max": tf_meta["anchorMax"],
            "data-pivot": tf_meta["pivot"],
        }
        if not is_active:
            attrs["data-craftland-active"] = "false"

        raw_alpha = pd.get("alpha")
        if raw_alpha is None:
            for comp_key in ("image", "button", "text"):
                comp_obj = pd.get(comp_key)
                if isinstance(comp_obj, dict) and comp_obj.get("alpha") is not None:
                    raw_alpha = comp_obj.get("alpha")
                    break
        alpha = float(100 if raw_alpha is None else raw_alpha)
        if alpha < 99.9:
            styles["opacity"] = _fmt_num(max(0.0, min(100.0, alpha)) / 100.0, 3)

        prio = int(round(float(pd.get("priority", 0) or 0)))
        if prio != 0:
            styles["z-index"] = str(max(1, prio + 1) if prio > 0 else prio)

        tag = "div"
        inner_parts: list[str] = []
        child_flow_layout = False
        children = node.get("children") if isinstance(node.get("children"), list) else []

        if et == "UIEmptyEntity":
            classes.append("px-cl-empty")
        elif et == "UIImageEntity":
            classes.append("px-cl-image")
            img_obj = pd.get("image") if isinstance(pd.get("image"), dict) else {}
            inner_parts.extend(
                render_visual_media(
                    img_obj,
                    is_button=False,
                    entity_name=ename,
                    classes=classes,
                    styles=styles,
                    attrs=attrs,
                )
            )
        elif et == "UIButtonEntity":
            tag = "button"
            attrs["type"] = "button"
            classes.extend(["px-btn", "px-cl-button"])
            stats.button_names.append(ename)
            btn_obj = pd.get("button") if isinstance(pd.get("button"), dict) else {}
            inner_parts.extend(
                render_visual_media(
                    btn_obj,
                    is_button=True,
                    entity_name=ename,
                    classes=classes,
                    styles=styles,
                    attrs=attrs,
                )
            )
        elif et == "UITextEntity":
            classes.append("px-cl-text")
            txt = pd.get("text") if isinstance(pd.get("text"), dict) else {}
            font_size = max(1.0, float(txt.get("fontSize", 24) or 24))
            styles["font-size"] = f"{_fmt_num(font_size, 1)}px"
            styles["color"] = _normalize_hex(txt.get("color"), "#FFFFFF")

            fs = txt.get("fontStyle") if isinstance(txt.get("fontStyle"), dict) else {}
            if fs.get("bold"):
                styles["font-weight"] = "700"
            if fs.get("italic"):
                styles["font-style"] = "italic"
            if fs.get("underline"):
                styles["text-decoration"] = "underline"

            align = txt.get("alignment") if isinstance(txt.get("alignment"), dict) else {}
            ah = str(align.get("h") or "center").lower()
            av = str(align.get("v") or "middle").lower()
            h_justify = {"left": "flex-start", "center": "center", "right": "flex-end", "fillh": "stretch"}.get(ah, "center")
            h_align = {"left": "left", "center": "center", "right": "right", "fillh": "justify"}.get(ah, "center")
            v_align = {"top": "flex-start", "middle": "center", "bottom": "flex-end", "fillv": "stretch"}.get(av, "center")
            styles["justify-content"] = h_justify
            styles["align-items"] = v_align
            styles["text-align"] = h_align

            ls = float(txt.get("lineSpacing", 0) or 0)
            if abs(ls) > 0.01:
                styles["line-height"] = f"{_fmt_num(max(8.0, font_size * 1.15 + ls), 1)}px"

            ov = int(txt.get("overflow", 0) or 0)
            ov_class = {0: "px-cl-ov-overflow", 1: "px-cl-ov-ellipsis", 2: "px-cl-ov-clip", 3: "px-cl-ov-scroll"}.get(
                ov, "px-cl-ov-overflow"
            )
            classes.append(ov_class)

            if txt.get("background"):
                bg_css, _ = _rgba_dict_to_css(txt.get("backgroundRGBA"), 0.0)
                styles["background-color"] = bg_css

            ts_css = _build_text_shadow_css(txt)
            if ts_css:
                styles["text-shadow"] = ts_css

            if not is_identity_white_gradient(txt.get("gradient"), txt.get("gradientTop"), txt.get("gradientBottom")):
                dir_deg = "90deg" if int(txt.get("gradient") or 1) == 2 else "180deg"
                top_css, _ = _rgba_dict_to_css(txt.get("gradientTop"), 1.0)
                bot_css, _ = _rgba_dict_to_css(txt.get("gradientBottom"), 1.0)
                classes.append("px-label-gradient")
                styles["--px-label-grad-bg"] = f"linear-gradient({dir_deg}, {top_css} 0%, {bot_css} 100%)"

            raw_val = txt.get("value")
            text_str = "" if raw_val is None else str(raw_val)
            inner_parts.append(f'<span class="px-cl-text-inner">{html.escape(text_str)}</span>')
        else:
            # Unsupported widget: degrade cleanly to a plain RectTransform div + preserve Passthrough props
            classes.append("px-cl-unsupported")
            badge = UNSUPPORTED_BADGE_LABELS.get(et, et.replace("Entity", ""))
            attrs["data-craftland-unsupported"] = "true"
            attrs["data-craftland-badge"] = badge
            passthrough = extract_passthrough_props(et, pd)
            if passthrough:
                attrs["data-craftland-props"] = json.dumps(passthrough, separators=(",", ":"))

            stats.unsupported_widgets.append({"name": ename, "type": et})

            # Minimal container layout preservation so child basic widgets stay properly arranged
            if et in ("UIScrollViewEntity", "UIEasyListEntity"):
                panel = pd.get("panel") if isinstance(pd.get("panel"), dict) else {}
                if int(panel.get("clippingType", 2) or 0) != 0:
                    styles["overflow"] = "hidden"
                if panel.get("enableBackground"):
                    bg_css, (_, _, _, bg_a) = _rgba_dict_to_css(panel.get("bgColor"), 0.0)
                    if bg_a > 0.005:
                        styles["background-color"] = bg_css
            elif et == "UILayoutEntityV2":
                lay = pd.get("layout") if isinstance(pd.get("layout"), dict) else {}
                if lay.get("enable", True):
                    child_flow_layout = True
                    ltype = str(lay.get("type") or "grid").lower()
                    off = lay.get("offset") if isinstance(lay.get("offset"), dict) else {}
                    sp = lay.get("space") if isinstance(lay.get("space"), dict) else {}
                    sz = lay.get("size") if isinstance(lay.get("size"), dict) else {}
                    styles["padding"] = (
                        f"{_fmt_num(off.get('up', 0), 1)}px "
                        f"{_fmt_num(off.get('right', 0), 1)}px "
                        f"{_fmt_num(off.get('down', 0), 1)}px "
                        f"{_fmt_num(off.get('left', 0), 1)}px"
                    )
                    styles["column-gap"] = f"{_fmt_num(sp.get('x', 0), 1)}px"
                    styles["row-gap"] = f"{_fmt_num(sp.get('y', 0), 1)}px"
                    if ltype == "grid":
                        classes.append("px-cl-layout-grid")
                        styles["display"] = "grid"
                        styles["align-content"] = "start"
                        cell_w = max(1.0, float(sz.get("x", 100) or 100))
                        cell_h = max(1.0, float(sz.get("y", 100) or 100))
                        constraint = int(lay.get("constraint", 0) or 0)
                        direction = int(lay.get("direction", 0) or 0)
                        if constraint == 2:
                            cols = max(1, int(lay.get("fixedColumnCount", 2) or 2))
                            styles["grid-template-columns"] = f"repeat({cols}, {_fmt_num(cell_w, 1)}px)"
                        elif constraint == 1 or direction == 1:
                            rows = max(1, int(lay.get("fixedRowCount", 2) or 2))
                            styles["grid-auto-flow"] = "column"
                            styles["grid-template-rows"] = f"repeat({rows}, {_fmt_num(cell_h, 1)}px)"
                            styles["grid-auto-columns"] = f"{_fmt_num(cell_w, 1)}px"
                        else:
                            styles["grid-template-columns"] = f"repeat(auto-fill, {_fmt_num(cell_w, 1)}px)"
                            styles["grid-auto-rows"] = f"{_fmt_num(cell_h, 1)}px"
                    else:
                        classes.append("px-cl-layout-fill")
                        styles["display"] = "flex"
                        direction = int(lay.get("direction", 0) or 0)
                        styles["flex-direction"] = "column" if direction == 1 else "row"
                        styles["flex-wrap"] = "wrap"
                        styles["align-content"] = "flex-start"

        attr_str = " ".join(
            f'{k}="{html.escape(v, quote=True)}"' for k, v in attrs.items()
        )
        style_str = _style_dict_to_str(styles)
        open_tag = f'{indent}<{tag} class="{" ".join(classes)}" {attr_str} style="{html.escape(style_str, quote=True)}">'

        child_lines = render_children(children, indent + "  ", in_flow_layout=child_flow_layout)
        if not child_lines and len(inner_parts) <= 1:
            inline_body = "".join(inner_parts)
            return [f"{open_tag}{inline_body}</{tag}>"]

        lines = [open_tag]
        for part in inner_parts:
            lines.append(f"{indent}  {part}")
        lines.extend(child_lines)
        lines.append(f"{indent}</{tag}>")
        return lines

    root_name = str(ui_doc.get("_entityName") or "Root").strip() or "Root"
    root_id = str(ui_doc.get("_entityId") or "root")
    root_children = ui_doc.get("children") if isinstance(ui_doc.get("children"), list) else []
    body_lines = render_children(root_children, "        ", in_flow_layout=False)
    body_html = "\n".join(body_lines)

    # Grouped Behavior Spec rows
    behavior_rows: list[str] = []
    basic_summary = ", ".join(
        f"{k.replace('Entity', '')} ×{v}"
        for k, v in sorted(stats.entity_counts.items())
        if k in BASIC_WIDGET_TYPES and k != "UIRootEntity"
    )
    behavior_rows.append(
        "          <tr>\n"
        f"            <td><strong>Imported Hierarchy</strong> <span class=\"behavior-group-tag\">Group</span></td>\n"
        f"            <td><span class=\"behavior-view-badge\">main</span></td>\n"
        f"            <td>{stats.total_entities}</td>\n"
        f"            <td>Converted from Craftland <code>{html.escape(source_label)}</code> ({html.escape(basic_summary or 'empty')}; {stats.inactive_count} hidden inactive node(s)).</td>\n"
        "          </tr>"
    )
    if stats.button_names:
        sample_btns = ", ".join(stats.button_names[:6])
        if len(stats.button_names) > 6:
            sample_btns += f", +{len(stats.button_names) - 6} more"
        behavior_rows.append(
            "          <tr>\n"
            "            <td><strong>Buttons</strong> <span class=\"behavior-group-tag\">Interactive</span></td>\n"
            "            <td><span class=\"behavior-view-badge\">main</span></td>\n"
            f"            <td>{len(stats.button_names)}</td>\n"
            f"            <td>Interactive button targets ({html.escape(sample_btns)}). Game ECA/UGC click handlers remain in Craftland Studio.</td>\n"
            "          </tr>"
        )
    if stats.unsupported_widgets:
        unsup_counts = Counter(item["type"] for item in stats.unsupported_widgets)
        unsup_summary = ", ".join(f"{t} ×{c}" for t, c in sorted(unsup_counts.items()))
        behavior_rows.append(
            "          <tr>\n"
            "            <td><strong>Unsupported Widgets (Passthrough)</strong> <span class=\"behavior-group-tag\">Fallback</span></td>\n"
            "            <td><span class=\"behavior-view-badge\">main</span></td>\n"
            f"            <td>{len(stats.unsupported_widgets)}</td>\n"
            f"            <td>Degraded to plain RectTransform containers with lossless round-trip attributes preserved: {html.escape(unsup_summary)}.</td>\n"
            "          </tr>"
        )

    if stats.unsupported_widgets:
        unsup_types = Counter(item["type"] for item in stats.unsupported_widgets)
        stats.warnings.append(
            {
                "type": "unsupported-widgets-degraded",
                "message": (
                    f"{len(stats.unsupported_widgets)} unsupported widget(s) degraded to plain RectTransform containers "
                    f"(preserved for round-trip export): "
                    + ", ".join(f"{t}×{c}" for t, c in sorted(unsup_types.items()))
                ),
            }
        )

    html_doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{html.escape(title)} — Game UI Preview</title>
  <link rel="stylesheet" href="./pixel-ui-kit.css">
</head>
<body data-catalog-base="{html.escape(catalog_rel, quote=True)}" data-default-mode="final" data-ui-profile="craftland" data-default-res="{canvas_w}x{canvas_h}" data-imported-ui="{html.escape(source_label, quote=True)}">
  <header class="workbench-bar">
    <div class="workbench-title" data-ui-title="{html.escape(title, quote=True)}"></div>
    <div class="workbench-controls">
      <div class="wb-group">
        <label class="wb-label" for="wb-mode-select">Mode</label>
        <select id="wb-mode-select" class="wb-select wb-mode-select" data-wb-mode-select aria-label="Render Mode">
          <option value="wireframe">Wireframe</option>
          <option value="edit">Edit UI</option>
          <option value="final" selected>Interactive</option>
        </select>
      </div>
      <div class="wb-group">
        <label class="wb-label" for="wb-view-select">View</label>
        <select id="wb-view-select" class="wb-select wb-view-select" data-wb-view-select aria-label="Switch UI View">
          <option value="main" selected>Main</option>
        </select>
      </div>
    </div>
  </header>

  <main class="workbench-stage">
    <div id="game-canvas" class="px-canvas scene-cozy-meadow" style="width: {canvas_w}px; height: {canvas_h}px;">
      <div class="px-hud-layer px-cl-root" data-ui-view="main" data-craftland-name="{html.escape(root_name, quote=True)}" data-craftland-id="{html.escape(root_id, quote=True)}" data-craftland-type="UIRootEntity">
{body_html}
      </div>
    </div>

    <section id="wb-behavior-drawer" class="workbench-drawer" aria-label="Element Behavior Specification">
      <h3>Element Behavior Specification (Imported from {html.escape(source_label)})</h3>
      <table class="behavior-table">
        <thead>
          <tr>
            <th>Element / Group</th>
            <th>View</th>
            <th>Count</th>
            <th>Behavior Description</th>
          </tr>
        </thead>
        <tbody id="wb-behavior-body">
{chr(10).join(behavior_rows)}
        </tbody>
      </table>
    </section>

    <section id="wb-manifest-drawer" class="workbench-drawer" aria-label="Sprite Asset Manifest">
      <h3>Sprite Asset Manifest (Auto-scanned from #game-canvas)</h3>
      <table class="manifest-table">
        <thead>
          <tr>
            <th>Preview</th>
            <th>Slice ID</th>
            <th>Role</th>
            <th>Source PNG</th>
            <th>Native Size</th>
            <th>9-Slice</th>
          </tr>
        </thead>
        <tbody id="wb-manifest-body"></tbody>
      </table>
    </section>
  </main>

  <script src="{html.escape(catalog_rel, quote=True)}catalog-data.js"></script>
  <script src="{html.escape(catalog_rel, quote=True)}previews-data.js"></script>
  <script src="./ui-edits.js"></script>
  <script src="./pixel-ui-kit.js"></script>
</body>
</html>
"""
    return html_doc, canvas_w, canvas_h, stats


_IGNORED_SCAN_DIRS = frozenset(
    {
        ".git",
        "node_modules",
        "__pycache__",
        ".venv",
        "venv",
        "library",
        "temp",
        "logs",
        "obj",
        "build",
    }
)


def discover_local_ui_files(target: Path) -> list[Path]:
    """Return sorted .ui file(s) from a single .ui path or directory (pruning heavy non-asset dirs)."""
    resolved = target.resolve()
    if resolved.is_file():
        if resolved.suffix.lower() != ".ui":
            raise ValueError(f"Expected a .ui file, got: {resolved}")
        return [resolved]
    if resolved.is_dir():
        scan_root = resolved
        if (resolved / "Assets").is_dir() and (
            (resolved / "main.gproj").is_file() or (resolved / "ProjectSettings").is_dir()
        ):
            scan_root = resolved / "Assets"

        files: list[Path] = []
        for root_dir, dirnames, filenames in os.walk(scan_root):
            dirnames[:] = [
                d for d in dirnames if d.lower() not in _IGNORED_SCAN_DIRS
            ]
            for fname in filenames:
                if fname.lower().endswith(".ui"):
                    files.append((Path(root_dir) / fname).resolve())
        files.sort(key=lambda p: p.as_posix().lower())
        if not files:
            raise FileNotFoundError(f"No .ui files found under {resolved}")
        return files
    raise FileNotFoundError(f"Path not found: {resolved}")


def build_local_ui_items(
    ui_files: list[Path],
    workspace_root: Path,
    base_root: Path | None = None,
) -> list[dict[str, Any]]:
    """Build UI picker item dicts with resolvable paths and clean display paths."""
    resolved_ws = workspace_root.resolve()
    resolved_base = base_root.resolve() if base_root is not None else None
    items: list[dict[str, Any]] = []
    for p in ui_files:
        rp = p.resolve()
        try:
            value_path = rp.relative_to(resolved_ws).as_posix()
            in_workspace = True
        except ValueError:
            value_path = rp.as_posix()
            in_workspace = False

        if in_workspace:
            display_path = value_path
        else:
            proj_root = detect_craftland_project_root(rp) or resolved_base
            if proj_root is not None:
                try:
                    display_path = rp.relative_to(proj_root.resolve()).as_posix()
                except ValueError:
                    display_path = rp.as_posix()
            else:
                display_path = rp.as_posix()

        items.append(
            {
                "id": value_path,
                "name": rp.name,
                "path": value_path,
                "displayPath": display_path,
                "entityCount": None,
                "suggestedSlug": slugify_ui_name(rp.name),
            }
        )
    return items


def list_mcp_ui_assets(mcp_url: str, client: CraftlandMcpClient | None = None) -> list[dict[str, Any]]:
    """List all .ui assets in the connected Craftland Studio project."""
    if client is None:
        client = CraftlandMcpClient(mcp_url)
        client.initialize()

    items: list[dict[str, Any]] = []
    page = 1
    total_pages = 1
    while page <= total_pages:
        res = client.call_tool("asset-list", {"assetType": "ui", "page": page, "pageSize": 200})
        if not isinstance(res, dict):
            break
        total_pages = max(1, int(res.get("totalPages") or 1))
        headers = res.get("headers") or []
        contents = res.get("contents") or []
        if isinstance(headers, list) and isinstance(contents, list):
            idx_map = {str(h): i for i, h in enumerate(headers)}
            for row in contents:
                if not isinstance(row, list):
                    continue
                aid = str(row[idx_map["id"]]) if "id" in idx_map and idx_map["id"] < len(row) else ""
                name = str(row[idx_map["name"]]) if "name" in idx_map and idx_map["name"] < len(row) else ""
                apath = str(row[idx_map["path"]]) if "path" in idx_map and idx_map["path"] < len(row) else ""
                desc = str(row[idx_map["description"]]) if "description" in idx_map and idx_map["description"] < len(row) else ""
                m = re.search(r"Entities:\s*(\d+)", desc)
                ent_count = int(m.group(1)) if m else None
                items.append(
                    {
                        "id": aid,
                        "name": name or Path(apath).name,
                        "path": apath.replace("\\", "/"),
                        "description": desc,
                        "entityCount": ent_count,
                        "suggestedSlug": slugify_ui_name(name or apath),
                    }
                )
        page += 1
    return items


def _copy_kit_templates(target_dir: Path) -> None:
    templates_dir = _SCRIPTS_DIR.parent / "templates"
    for fname in ("pixel-ui-kit.css", "pixel-ui-kit.js", "gff-latin.css"):
        src = templates_dir / fname
        if src.is_file():
            shutil.copy2(src, target_dir / fname)
    edits_js = target_dir / "ui-edits.js"
    if not edits_js.exists():
        edits_js.write_text(
            "// Auto-generated by Studio UI Editor for zero-CORS file:// preview loading\n"
            "window.PIXELUI_EDITS = window.PIXELUI_EDITS || {};\n",
            encoding="utf-8",
        )


def _run_verify_for_preview(index_path: Path, profile: str = "craftland") -> dict[str, Any]:
    verify_script = _SCRIPTS_DIR / "verify_ui.mjs"
    if not verify_script.is_file():
        return {"status": "SKIPPED", "error": f"Missing {verify_script}"}
    out_dir = index_path.parent / "verification"
    cmd = [
        _find_node_exe(),
        str(verify_script),
        "--page",
        str(index_path),
        "--out",
        str(out_dir),
        "--mode",
        "final",
        "--profile",
        profile,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    report_path = out_dir / "report.json"
    if report_path.is_file():
        try:
            rep = json.loads(report_path.read_text(encoding="utf-8"))
            return {
                "status": rep.get("status", "UNKNOWN"),
                "exitCode": proc.returncode,
                "summary": rep.get("summary"),
                "reportPath": report_path.as_posix(),
            }
        except (OSError, json.JSONDecodeError):
            pass
    return {
        "status": "PASSED" if proc.returncode == 0 else "FAILED",
        "exitCode": proc.returncode,
        "stderr": (proc.stderr or proc.stdout or "")[-400:],
    }


def _capture_mcp_snapshot(
    client: CraftlandMcpClient,
    asset_ref: str,
    preview_dir: Path,
    width: int,
    height: int,
) -> str | None:
    import base64
    import time

    try:
        client.call_tool("asset-open", {"assetId": asset_ref})
        time.sleep(0.8)
        raw_snap = client.rpc("tools/call", {"name": "ui-snapshot", "arguments": {"width": width, "height": height}})
        if isinstance(raw_snap, dict):
            for item in raw_snap.get("content", []):
                if isinstance(item, dict) and item.get("type") == "image" and item.get("data"):
                    shot_dir = preview_dir / "verification" / "screenshots"
                    shot_dir.mkdir(parents=True, exist_ok=True)
                    out_png = shot_dir / "craftland-studio-snapshot.png"
                    out_png.write_bytes(base64.b64decode(item["data"]))
                    return out_png.as_posix()
    except Exception:
        return None
    return None


def run_import_pipeline(
    *,
    local_ui_paths: list[Path] | None = None,
    mcp_url: str | None = None,
    mcp_assets: list[str] | None = None,
    preloaded_mcp_items: list[dict[str, Any]] | None = None,
    import_all_mcp: bool = False,
    out_root: Path | None = None,
    catalog_dir: Path | None = None,
    workspace_root: Path | None = None,
    source_project_root: Path | None = None,
    slug_override: str | None = None,
    overwrite: bool = True,
    run_verify: bool = False,
    snapshot_compare: bool = False,
    save_mcp_config: bool = False,
) -> dict[str, Any]:
    """Convert one or more local or MCP Craftland .ui assets into UICreator HTML previews."""
    resolved_ws = (
        workspace_root.resolve()
        if workspace_root
        else (detect_craftland_project_root(Path.cwd()) or Path.cwd().resolve())
    )
    resolved_out = (out_root or (resolved_ws / "previews")).resolve()
    resolved_cat = (catalog_dir or (resolved_out / "_catalog")).resolve()
    resolved_out.mkdir(parents=True, exist_ok=True)

    client: CraftlandMcpClient | None = None
    saved_mcp_path: str | None = None
    resolved_mcp_url = mcp_url.strip() if isinstance(mcp_url, str) and mcp_url.strip() else None

    if (mcp_assets or import_all_mcp) and not resolved_mcp_url:
        detected, _ = discover_mcp_info(resolved_ws)
        resolved_mcp_url = detected
    if (mcp_assets or import_all_mcp) and not resolved_mcp_url:
        raise RuntimeError("No Craftland Studio MCP URL provided or detected.")

    if resolved_mcp_url:
        client = CraftlandMcpClient(resolved_mcp_url)
        client.initialize()
        if save_mcp_config:
            try:
                saved = save_mcp_url_to_project(resolved_ws, resolved_mcp_url)
                saved_mcp_path = saved.relative_to(resolved_ws).as_posix()
            except Exception:
                saved_mcp_path = None

    # Build list of (source_kind, label, asset_ref_for_mcp, raw_text, detected_proj_root)
    jobs: list[tuple[str, str, str | None, str, Path | None]] = []

    for ui_path in local_ui_paths or []:
        p = ui_path.resolve()
        raw_text = p.read_text(encoding="utf-8")
        proj = source_project_root or detect_craftland_project_root(p)
        label = p.name
        if proj is not None:
            try:
                label = p.relative_to(proj.resolve()).as_posix()
            except ValueError:
                label = p.name
        jobs.append(("local", label, None, raw_text, proj))

    if client is not None and (mcp_assets or import_all_mcp):
        catalog_items = (
            list(preloaded_mcp_items)
            if preloaded_mcp_items is not None
            else list_mcp_ui_assets(resolved_mcp_url or "", client=client)
        )
        by_key: dict[str, dict[str, Any]] = {}
        for item in catalog_items:
            by_key[item["id"].lower()] = item
            by_key[item["path"].lower()] = item
            by_key[item["name"].lower()] = item
            by_key[Path(item["name"]).stem.lower()] = item

        selected_items: list[dict[str, Any]] = []
        if import_all_mcp:
            selected_items = catalog_items
        else:
            for ref in mcp_assets or []:
                norm = str(ref).replace("\\", "/").strip()
                hit = by_key.get(norm.lower())
                if hit:
                    selected_items.append(hit)
                else:
                    # Direct path or fileId fallback
                    selected_items.append(
                        {
                            "id": norm,
                            "name": Path(norm).name,
                            "path": norm,
                            "suggestedSlug": slugify_ui_name(norm),
                        }
                    )

        for item in selected_items:
            raw_text: str | None = None
            item_rel = str(item.get("path") or item["name"]).replace("\\", "/").lstrip("/")
            try:
                raw_res = client.call_tool("read-raw-asset", {"assetId": item["id"]})
                raw_text = raw_res if isinstance(raw_res, str) else json.dumps(raw_res)
            except Exception as exc:
                if source_project_root is not None:
                    cand = (source_project_root / item_rel).resolve()
                    if cand.is_file():
                        raw_text = cand.read_text(encoding="utf-8")
                if raw_text is None:
                    m_path = re.search(r"([a-zA-Z]:\\[^\r\n']+?\.ui)", str(exc))
                    if m_path:
                        alt = Path(m_path.group(1).replace("OneDrive\\Documents\\", "Documents\\"))
                        if alt.is_file():
                            raw_text = alt.read_text(encoding="utf-8")
                if raw_text is None:
                    raise
            jobs.append(("mcp", item.get("path") or item["name"], item["id"], raw_text, source_project_root))

    if not jobs:
        raise RuntimeError("No .ui inputs specified (pass --ui, --ui-dir, --ui-asset, or --all).")

    if slug_override and len(jobs) > 1:
        raise ValueError("--slug can only be used when importing a single .ui file.")

    # Auto-detect source project root from first job if available
    first_proj = next((j[4] for j in jobs if j[4] is not None), None)
    resolver = CraftlandTextureResolver(
        catalog_dir=resolved_cat,
        workspace_root=resolved_ws,
        source_project_root=first_proj,
        mcp_client=client,
    )

    imported_results: list[dict[str, Any]] = []
    used_slugs: set[str] = set()
    for source_kind, label, mcp_asset_id, raw_text, proj_hint in jobs:
        if proj_hint is not None:
            resolver._index_source_project(proj_hint)

        ui_doc = parse_craftland_ui_text(raw_text)
        base_slug = slugify_ui_name(slug_override) if slug_override else slugify_ui_name(label)
        slug = base_slug
        if slug in used_slugs:
            parent_part = slugify_ui_name(Path(label).parent.name) if Path(label).parent.name else ""
            candidate = f"{parent_part}-{base_slug}" if parent_part and parent_part != "ui" else ""
            if candidate and candidate not in used_slugs:
                slug = candidate
            else:
                suffix_n = 2
                while f"{base_slug}-{suffix_n}" in used_slugs:
                    suffix_n += 1
                slug = f"{base_slug}-{suffix_n}"
        used_slugs.add(slug)
        title = humanize_ui_title(label)
        target_dir = resolved_out / slug
        index_path = target_dir / "index.html"

        if index_path.exists() and not overwrite:
            imported_results.append(
                {
                    "slug": slug,
                    "title": title,
                    "source": label,
                    "skipped": True,
                    "path": index_path.as_posix(),
                    "warnings": [{"type": "skipped-existing", "message": f"{slug}/index.html already exists (--overwrite not set)."}],
                }
            )
            continue

        target_dir.mkdir(parents=True, exist_ok=True)
        _copy_kit_templates(target_dir)
        catalog_rel = Path(os.path.relpath(resolved_cat, start=target_dir)).as_posix().rstrip("/") + "/"

        html_doc, cw, ch, stats = compile_ui_tree_to_html(
            ui_doc,
            resolver,
            title=title,
            slug=slug,
            source_label=label,
            catalog_rel=catalog_rel,
        )
        index_path.write_text(html_doc, encoding="utf-8")

        res_entry: dict[str, Any] = {
            "slug": slug,
            "title": title,
            "source": label,
            "sourceKind": source_kind,
            "path": index_path.as_posix(),
            "relPath": f"{slug}/index.html",
            "canvas": {"width": cw, "height": ch},
            "entityCount": stats.total_entities,
            "inactiveCount": stats.inactive_count,
            "spriteCount": len(stats.slice_ids_used),
            "unsupportedCount": len(stats.unsupported_widgets),
            "warnings": stats.warnings,
        }
        imported_results.append(res_entry)

        if snapshot_compare and client is not None and mcp_asset_id:
            snap_path = _capture_mcp_snapshot(client, mcp_asset_id, target_dir, cw, ch)
            if snap_path:
                res_entry["studioSnapshotPath"] = snap_path

    # Flush shared sprite catalog before running Playwright verify so catalog-data.js is up to date
    resolver.flush()

    if run_verify:
        for res_entry in imported_results:
            if res_entry.get("skipped"):
                continue
            res_entry["verification"] = _run_verify_for_preview(Path(res_entry["path"]), profile="craftland")

    build_gallery(previews_root=resolved_out, catalog_dir=resolved_cat, project_root=resolved_ws)

    return {
        "ok": True,
        "workspaceRoot": resolved_ws.as_posix(),
        "outRoot": resolved_out.as_posix(),
        "catalogDir": resolved_cat.as_posix(),
        "savedMcpPath": saved_mcp_path,
        "totalImported": sum(1 for r in imported_results if not r.get("skipped")),
        "imported": imported_results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Convert Craftland Studio .ui files (local or via MCP) into UICreator HTML previews."
    )
    parser.add_argument("--ui", nargs="+", default=[], help="Local .ui file path(s) to convert.")
    parser.add_argument("--ui-dir", default=None, help="Local directory containing .ui files to convert recursively.")
    parser.add_argument("--mcp-url", default=None, help="Craftland Studio MCP URL (auto-detected if omitted).")
    parser.add_argument("--save-mcp", action="store_true", help="Save --mcp-url into .mcp.json.")
    parser.add_argument("--list", action="store_true", help="List available .ui assets from Craftland MCP and exit.")
    parser.add_argument("--ui-asset", nargs="+", default=[], help="Craftland MCP .ui asset path(s), name(s), or fileId(s).")
    parser.add_argument("--all", action="store_true", help="Import all .ui assets from Craftland MCP.")
    parser.add_argument("--slug", default=None, help="Override preview folder slug (single .ui import only).")
    parser.add_argument("--source-project-root", default=None, help="Optional Craftland project root containing Assets/.")
    parser.add_argument("--out-root", default=None, help="Target previews root directory (default: previews/).")
    parser.add_argument("--catalog", default=None, help="Target sprite catalog directory (default: <out-root>/_catalog).")
    parser.add_argument("--project-root", default=None, help="Target UICreator workspace root (auto-detected if omitted).")
    parser.add_argument("--no-overwrite", action="store_true", help="Skip previews whose index.html already exists.")
    parser.add_argument("--verify", action="store_true", help="Run Playwright verify_ui.mjs after importing.")
    parser.add_argument("--snapshot-compare", action="store_true", help="Capture Craftland MCP ui-snapshot alongside preview.")
    args = parser.parse_args()

    ws_root = (
        Path(args.project_root).resolve()
        if args.project_root
        else (detect_craftland_project_root(Path.cwd()) or Path.cwd().resolve())
    )

    if args.list:
        mcp_url = args.mcp_url
        if not mcp_url:
            mcp_url, _ = discover_mcp_info(ws_root)
        if not mcp_url:
            print("[ERROR] No Craftland Studio MCP URL detected. Pass --mcp-url.", file=sys.stderr)
            return 2
        items = list_mcp_ui_assets(mcp_url)
        print(f"Found {len(items)} .ui asset(s) via Craftland MCP:")
        for it in items:
            cnt = f" ({it['entityCount']} entities)" if it.get("entityCount") is not None else ""
            print(f"  - {it['path']}  [id={it['id']}, slug={it['suggestedSlug']}]{cnt}")
        return 0

    local_paths: list[Path] = []
    for raw_u in args.ui:
        local_paths.extend(discover_local_ui_files(Path(raw_u)))
    if args.ui_dir:
        local_paths.extend(discover_local_ui_files(Path(args.ui_dir)))

    res = run_import_pipeline(
        local_ui_paths=local_paths,
        mcp_url=args.mcp_url,
        mcp_assets=args.ui_asset,
        import_all_mcp=bool(args.all),
        out_root=Path(args.out_root) if args.out_root else None,
        catalog_dir=Path(args.catalog) if args.catalog else None,
        workspace_root=ws_root,
        source_project_root=Path(args.source_project_root) if args.source_project_root else None,
        slug_override=args.slug,
        overwrite=not args.no_overwrite,
        run_verify=bool(args.verify),
        snapshot_compare=bool(args.snapshot_compare),
        save_mcp_config=bool(args.save_mcp),
    )

    print(f"[IMPORT OK] Converted {res['totalImported']} .ui file(s) -> {res['outRoot']}")
    for item in res["imported"]:
        if item.get("skipped"):
            print(f"  - {item['slug']}: SKIPPED (already exists)")
            continue
        ver_str = ""
        if "verification" in item:
            ver_str = f" | verify={item['verification'].get('status')}"
        print(
            f"  - {item['slug']} ({item['source']}): {item['entityCount']} entities "
            f"({item['inactiveCount']} hidden), {item['spriteCount']} sprite(s), "
            f"{item['unsupportedCount']} passthrough{ver_str}"
        )
        for w in item.get("warnings") or []:
            print(f"      [WARN] {w.get('message', w)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
