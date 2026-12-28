#!/usr/bin/env python3
"""Unit tests for Workbench structureOps & nameEdits persistence in slice_sprites.py."""

from __future__ import annotations

import concurrent.futures
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

_SCRIPTS_DIR = Path(__file__).resolve().parents[1]
_REPO_ROOT = _SCRIPTS_DIR.parents[3]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import build_gallery as bg
import export_craftland_ui as exp
import preprocess_sprites as prep
import scaffold_preview as scaff
import slice_sprites as ss
from PIL import Image


class WorkbenchStructureEditsTests(unittest.TestCase):
    def test_apply_ui_edits_persists_valid_structure_ops_and_name_edits(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            previews_root = Path(tmp) / "previews"
            slug_dir = previews_root / "demo-ui"
            slug_dir.mkdir(parents=True)
            (slug_dir / "index.html").write_text("<html><body></body></html>", encoding="utf-8")

            payload = {
                "textEdits": {"wb_n3.0": "Hello"},
                "spriteEdits": {},
                "nameEdits": {"0.0": "  MainPanel  ", "": "ignored", "0.1": "   "},
                "structureOps": [
                    {
                        "op": "create",
                        "id": "wb_n1",
                        "parentKey": "0.0",
                        "entityType": "UIImageEntity",
                        "name": "HeroIcon",
                        "sliceId": "dragon_sprite",
                    },
                    {
                        "op": "create",
                        "id": "wb_n2",
                        "parentKey": "0.0",
                        "entityType": "UITextEntity",
                        "name": "TitleTxt",
                        "text": "New Text",
                        "index": 0,
                    },
                    {
                        "op": "wrap",
                        "id": "wb_n3",
                        "targetKey": "0.0.1",
                        "entityType": "UIEmptyEntity",
                        "name": "Wrapper",
                    },
                    {
                        "op": "move",
                        "targetKey": "wb_n1",
                        "parentKey": "wb_n3",
                        "position": "before",
                        "refKey": "0.0.1",
                    },
                    {"op": "delete", "targetKey": "0.0.2"},
                ],
            }

            normalized = ss.apply_ui_edits_in_place(previews_root, "demo-ui", payload)
            self.assertEqual(normalized["nameEdits"], {"0.0": "MainPanel"})
            self.assertEqual(len(normalized["structureOps"]), 5)

            saved_json = json.loads((slug_dir / "ui-edits.json").read_text(encoding="utf-8"))
            self.assertEqual(saved_json["nameEdits"], {"0.0": "MainPanel"})
            self.assertEqual(saved_json["structureOps"][0]["sliceId"], "dragon_sprite")
            self.assertEqual(saved_json["structureOps"][1]["index"], 0)
            self.assertEqual(saved_json["structureOps"][2]["op"], "wrap")
            self.assertEqual(saved_json["structureOps"][3]["refKey"], "0.0.1")
            self.assertEqual(saved_json["structureOps"][4], {"op": "delete", "targetKey": "0.0.2"})

            saved_js = (slug_dir / "ui-edits.js").read_text(encoding="utf-8")
            self.assertIn("window.PIXELUI_EDITS", saved_js)
            self.assertIn('"structureOps"', saved_js)
            self.assertIn('"nameEdits"', saved_js)

    def test_apply_ui_edits_rejects_invalid_structure_ops(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            previews_root = Path(tmp) / "previews"
            slug_dir = previews_root / "demo-ui"
            slug_dir.mkdir(parents=True)
            (slug_dir / "index.html").write_text("<html><body></body></html>", encoding="utf-8")

            payload = {
                "textEdits": {},
                "spriteEdits": {},
                "structureOps": [
                    {"op": "unknown", "id": "wb_n1"},
                    {"op": "create", "id": "", "parentKey": "0.0", "entityType": "UIEmptyEntity"},
                    {"op": "create", "id": "wb_n1", "parentKey": "0.0", "entityType": "UIRootEntity"},
                    {"op": "wrap", "id": "wb_n2", "targetKey": "0.0", "entityType": "UITextEntity"},
                    {"op": "move", "targetKey": "0.0", "parentKey": "0.1", "position": "diagonal"},
                    {"op": "move", "targetKey": "0.0", "parentKey": "0.1", "position": "before", "refKey": ""},
                    {"op": "delete", "targetKey": ""},
                    {"op": "move", "targetKey": "0.0", "parentKey": "0.1", "position": "inside"},
                ],
            }

            normalized = ss.apply_ui_edits_in_place(previews_root, "demo-ui", payload)
            self.assertEqual(
                normalized["structureOps"],
                [
                    {
                        "op": "move",
                        "targetKey": "0.0",
                        "parentKey": "0.1",
                        "position": "inside",
                        "refKey": None,
                    }
                ],
            )

    def test_apply_ui_edits_persists_clone_op_and_handles_concurrent_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            previews_root = Path(tmp) / "previews"
            slug_dir = previews_root / "demo-ui"
            slug_dir.mkdir(parents=True)
            (slug_dir / "index.html").write_text("<html><body></body></html>", encoding="utf-8")

            def _worker(idx: int) -> dict:
                return ss.apply_ui_edits_in_place(
                    previews_root,
                    "demo-ui",
                    {
                        "textEdits": {"0.0": f"Tick {idx}"},
                        "spriteEdits": {},
                        "structureOps": [
                            {
                                "op": "clone",
                                "id": f"clone_{idx}",
                                "sourcePath": "0.0",
                                "parentPath": "0",
                                "insertAfterPath": "0.0",
                            },
                            {"op": "clone", "id": "", "sourcePath": "0.0", "parentPath": "0"},
                        ],
                    },
                )

            with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
                results = list(pool.map(_worker, range(1, 13)))
            self.assertEqual(len(results), 12)
            # Final files on disk must be valid JSON and valid JS with no torn writes
            saved_json = json.loads((slug_dir / "ui-edits.json").read_text(encoding="utf-8"))
            self.assertEqual(len(saved_json["structureOps"]), 1)
            self.assertEqual(saved_json["structureOps"][0]["op"], "clone")
            saved_js = (slug_dir / "ui-edits.js").read_text(encoding="utf-8")
            self.assertIn("window.PIXELUI_EDITS", saved_js)

    def test_create_studio_server_reuses_existing_same_workspace_without_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cat_dir = root / "previews" / "_catalog"
            cat_dir.mkdir(parents=True)
            server, hub_url = ss.create_studio_server(root, cat_dir, port=0)
            self.assertIsNotNone(server)
            assert server is not None
            port = server.server_address[1]
            import threading

            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()
            try:
                dup_server, dup_url = ss.create_studio_server(root, cat_dir, port=port)
                self.assertIsNone(dup_server)
                self.assertEqual(dup_url, hub_url)
            finally:
                server.shutdown()
                server.server_close()

    def _start_mock_ping_server(
        self,
        ping_payload: dict[str, object],
        support_shutdown: bool = True,
    ) -> tuple[object, int, object]:
        import http.server
        import threading

        class MockHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                if self.path.split("?", 1)[0] == "/api/ping":
                    body = json.dumps(ping_payload).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(404)
                self.end_headers()

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0") or 0)
                if length > 0:
                    self.rfile.read(length)
                req_path = self.path.split("?", 1)[0]
                if support_shutdown and req_path == "/api/shutdown":
                    body = json.dumps({"ok": True}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    threading.Thread(target=self.server.shutdown, daemon=True).start()
                    return
                body = json.dumps({"ok": False, "error": f"Unknown endpoint: {req_path}"}).encode("utf-8")
                self.send_response(404)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:
                pass

        class _ReuseServer(http.server.ThreadingHTTPServer):
            allow_reuse_address = True
            daemon_threads = True

        mock_srv = _ReuseServer(("127.0.0.1", 0), MockHandler)
        mock_port = mock_srv.server_address[1]

        def _serve_and_close() -> None:
            try:
                mock_srv.serve_forever()
            finally:
                mock_srv.server_close()

        thread = threading.Thread(target=_serve_and_close, daemon=True)
        thread.start()
        return mock_srv, mock_port, thread

    def test_studio_server_ping_exposes_endpoints_and_delete_ui_previews(self) -> None:
        import threading
        import urllib.request

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cat_dir = root / "previews" / "_catalog"
            preview_dir = root / "previews" / "demo-hud"
            cat_dir.mkdir(parents=True)
            preview_dir.mkdir(parents=True)
            (preview_dir / "index.html").write_text("<html><title>Demo HUD</title></html>", encoding="utf-8")

            server, _ = ss.create_studio_server(root, cat_dir, port=0)
            self.assertIsNotNone(server)
            assert server is not None
            port = server.server_address[1]
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=2) as resp:
                    ping = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(ping["ok"])
                self.assertIsInstance(ping.get("codeHash"), str)
                self.assertEqual(len(ping["codeHash"]), 16)
                self.assertIn("/api/delete-ui-previews", ping.get("endpoints", []))

                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/delete-ui-previews",
                    data=json.dumps({"slugs": ["demo-hud"]}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=2) as resp:
                    del_res = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(del_res["ok"])
                self.assertEqual(del_res["deleted"], ["demo-hud"])
                self.assertFalse(preview_dir.exists())
            finally:
                server.shutdown()
                server.server_close()

    def test_create_studio_server_replaces_stale_same_workspace_server(self) -> None:
        import threading
        import urllib.request

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cat_dir = root / "previews" / "_catalog"
            preview_dir = root / "previews" / "stale-hud"
            cat_dir.mkdir(parents=True)
            preview_dir.mkdir(parents=True)
            (preview_dir / "index.html").write_text("<html><title>Stale HUD</title></html>", encoding="utf-8")

            stale_srv, stale_port, stale_thread = self._start_mock_ping_server(
                {"ok": True, "root": root.resolve().as_posix(), "catalog": cat_dir.as_posix()},
                support_shutdown=True,
            )
            new_srv = None
            new_thread = None
            try:
                new_srv, hub_url = ss.create_studio_server(root, cat_dir, port=stale_port)
                self.assertIsNotNone(new_srv)
                assert new_srv is not None
                self.assertEqual(new_srv.server_address[1], stale_port)
                self.assertIn(f":{stale_port}/", hub_url)
                stale_thread.join(timeout=2)

                new_thread = threading.Thread(target=new_srv.serve_forever, daemon=True)
                new_thread.start()
                req = urllib.request.Request(
                    f"http://127.0.0.1:{stale_port}/api/delete-ui-previews",
                    data=json.dumps({"slugs": ["stale-hud"]}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=2) as resp:
                    del_res = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(del_res["ok"])
                self.assertEqual(del_res["deleted"], ["stale-hud"])
            finally:
                if new_srv is not None:
                    if new_thread is not None:
                        new_srv.shutdown()
                    new_srv.server_close()
                stale_srv.shutdown()
                stale_srv.server_close()

    def test_create_studio_server_falls_back_when_stale_server_lacks_shutdown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cat_dir = root / "previews" / "_catalog"
            cat_dir.mkdir(parents=True)

            stale_srv, stale_port, _ = self._start_mock_ping_server(
                {"ok": True, "root": root.resolve().as_posix(), "catalog": cat_dir.as_posix()},
                support_shutdown=False,
            )
            new_srv = None
            try:
                new_srv, hub_url = ss.create_studio_server(root, cat_dir, port=stale_port)
                self.assertIsNotNone(new_srv)
                assert new_srv is not None
                self.assertNotEqual(new_srv.server_address[1], stale_port)
                self.assertIn(f":{new_srv.server_address[1]}/", hub_url)
            finally:
                if new_srv is not None:
                    new_srv.server_close()
                stale_srv.shutdown()
                stale_srv.server_close()

    def test_stop_stale_studio_server_only_stops_outdated_same_workspace(self) -> None:
        import threading

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            other_root = Path(tmp) / "other"
            cat_dir = root / "previews" / "_catalog"
            cat_dir.mkdir(parents=True)
            other_root.mkdir(parents=True)

            # 1. Stale server for same workspace -> stopped
            stale_srv, stale_port, stale_thread = self._start_mock_ping_server(
                {"ok": True, "root": root.resolve().as_posix()},
                support_shutdown=True,
            )
            try:
                self.assertEqual(ss.stop_stale_studio_server(root, port=stale_port), "stopped")
                stale_thread.join(timeout=2)
                self.assertIsNone(ss._probe_studio_server(stale_port, timeout=0.3))
            finally:
                stale_srv.shutdown()
                stale_srv.server_close()

            # 2. Current server for same workspace -> left running
            cur_srv, _ = ss.create_studio_server(root, cat_dir, port=0)
            self.assertIsNotNone(cur_srv)
            assert cur_srv is not None
            cur_port = cur_srv.server_address[1]
            t = threading.Thread(target=cur_srv.serve_forever, daemon=True)
            t.start()
            try:
                self.assertEqual(ss.stop_stale_studio_server(root, port=cur_port), "current")
                self.assertIsNotNone(ss._probe_studio_server(cur_port, timeout=0.3))
            finally:
                cur_srv.shutdown()
                cur_srv.server_close()

            # 3. Stale server for a different workspace -> left running
            other_srv, other_port, _ = self._start_mock_ping_server(
                {"ok": True, "root": other_root.resolve().as_posix()},
                support_shutdown=True,
            )
            try:
                self.assertEqual(ss.stop_stale_studio_server(root, port=other_port), "other_workspace")
                self.assertIsNotNone(ss._probe_studio_server(other_port, timeout=0.3))
            finally:
                other_srv.shutdown()
                other_srv.server_close()

    def test_build_gallery_detect_craftland_root_and_scaffold_escape(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            plain_root = Path(tmp) / "plain"
            plain_root.mkdir()
            self.assertIsNone(bg.detect_craftland_project_root(plain_root, explicit_root=plain_root))

            cl_root = Path(tmp) / "craftland"
            cl_root.mkdir()
            (cl_root / "main.gproj").write_text("{}", encoding="utf-8")
            self.assertEqual(bg.detect_craftland_project_root(cl_root, explicit_root=cl_root), cl_root.resolve())

            previews_root = plain_root / "previews"
            cat_dir = previews_root / "_catalog"
            cat_dir.mkdir(parents=True)
            idx = scaff.scaffold_preview(
                slug="escape-test",
                title="HP < 50% & Shield > 0",
                out_root=previews_root,
                catalog_dir=cat_dir,
                force=True,
            )
            html_text = idx.read_text(encoding="utf-8")
            self.assertIn("HP &lt; 50% &amp; Shield &gt; 0", html_text)
            self.assertNotIn("<title>HP < 50%", html_text)
            # Standalone build_gallery should not emit broken previews/launch_ui_hub.bat
            self.assertFalse((previews_root / "launch_ui_hub.bat").exists())

    def test_preprocess_sprites_protects_packed_sheet_and_skips_same_size_resave(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp)
            sheet_dir = proj / "Sprite sheets"
            cat_dir = proj / "previews" / "_catalog"
            slices_dir = cat_dir / "slices"
            sheet_dir.mkdir(parents=True)
            slices_dir.mkdir(parents=True)

            # Packed 256x128 sheet containing a single 64x64 slice
            sheet_path = sheet_dir / "packed.png"
            Image.new("RGBA", (256, 128), (10, 20, 30, 255)).save(sheet_path)
            slice_path = slices_dir / "icon_a.png"
            Image.new("RGBA", (64, 64), (200, 100, 50, 255)).save(slice_path)

            manifest = {
                "slices": {
                    "icon_a": {
                        "id": "icon_a",
                        "file": "slices/icon_a.png",
                        "source_file": "Sprite sheets/packed.png",
                        "width": 64,
                        "height": 64,
                        "audit_warnings": [{"type": "oversized-icon", "suggested_size": [32, 32]}],
                    }
                }
            }
            (cat_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            plan = prep.build_preprocess_plan(
                manifest,
                proj,
                selected_ids={"icon_a"},
                spec_overrides={},
                catalog_dir=cat_dir,
            )
            self.assertEqual(len(plan), 1)
            self.assertEqual(plan[0]["png_path"].resolve(), slice_path.resolve())
            self.assertNotEqual(plan[0]["png_path"].resolve(), sheet_path.resolve())

    def test_workbench_editor_playwright_end_to_end_and_label_extraction(self) -> None:
        node_modules = _REPO_ROOT / "node_modules" / "playwright"
        if not node_modules.exists():
            self.skipTest("playwright not installed")

        templates_dir = _SCRIPTS_DIR.parent / "templates"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cat_dir = root / "previews" / "_catalog"
            slices_dir = cat_dir / "slices"
            slices_dir.mkdir(parents=True)
            # Create a real 32x32 PNG for sprite hydration
            Image.new("RGBA", (32, 32), (240, 180, 60, 255)).save(slices_dir / "btn.png")
            (cat_dir / "catalog-data.js").write_text(
                'window.SPRITE_CATALOG = {"slices":{"btn_slice":{"id":"btn_slice","file":"slices/btn.png","width":32,"height":32,"category":"button","slice_9":[6,6,6,6]}}};\n',
                encoding="utf-8",
            )
            (cat_dir / "previews-data.js").write_text('window.UI_PREVIEWS_CATALOG = {"previews":[]};\n', encoding="utf-8")

            # Use a folder name with a space to verify URL-decoded slug extraction too
            pdir = root / "previews" / "My Demo UI"
            pdir.mkdir(parents=True)
            shutil.copy2(templates_dir / "pixel-ui-kit.css", pdir / "pixel-ui-kit.css")
            shutil.copy2(templates_dir / "pixel-ui-kit.js", pdir / "pixel-ui-kit.js")
            (pdir / "ui-edits.js").write_text(
                'window.PIXELUI_EDITS = window.PIXELUI_EDITS || {};\n',
                encoding="utf-8",
            )
            html_doc = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <link rel="stylesheet" href="./pixel-ui-kit.css">
</head>
<body data-catalog-base="../_catalog/" data-default-mode="edit" data-ui-profile="craftland" data-default-res="1500x750">
  <header class="workbench-bar">
    <div class="workbench-controls">
      <button class="wb-btn is-active" data-wb-mode="edit">Edit UI</button>
    </div>
  </header>
  <main class="workbench-stage">
    <div id="game-canvas" style="position:relative;width:1500px;height:750px;">
      <div class="px-hud-layer px-cl-root is-active" data-ui-view="main" data-craftland-name="Root" data-craftland-id="root1">
        <div id="box-a" class="px-cl-node px-cl-image px-9slice px-img-simple" data-craftland-name="BoxA" data-craftland-type="UIImageEntity" data-slice-id="btn_slice" style="position:absolute;left:40px;top:40px;width:120px;height:80px;opacity:0;"></div>
        <div id="empty-box" class="px-cl-node px-cl-empty" data-craftland-name="EmptyBox" data-craftland-type="UIEmptyEntity" style="position:absolute;left:220px;top:40px;width:140px;height:140px;"></div>
        <div id="title-txt" class="px-cl-node px-cl-text" data-craftland-name="TitleTxt" data-craftland-type="UITextEntity" style="position:absolute;left:40px;top:160px;width:200px;height:40px;font-size:20px;color:#FFFFFF;"><span class="px-cl-text-inner">Hello</span></div>
        <div id="flow-parent" class="px-cl-node px-cl-empty" data-craftland-name="FlowParent" data-craftland-type="UIEmptyEntity" style="position:absolute;left:400px;top:40px;width:200px;height:200px;">
          <div id="flow-1" class="px-cl-node px-cl-empty" data-craftland-name="Flow1" style="position:relative;width:60px;height:30px;"></div>
          <div id="flow-2" class="px-cl-node px-cl-empty" data-craftland-name="Flow2" style="position:relative;width:60px;height:30px;"></div>
        </div>
      </div>
    </div>
  </main>
  <script src="../_catalog/catalog-data.js"></script>
  <script src="../_catalog/previews-data.js"></script>
  <script src="./ui-edits.js"></script>
  <script src="./pixel-ui-kit.js"></script>
</body>
</html>"""
            page_path = pdir / "index.html"
            page_path.write_text(html_doc, encoding="utf-8")

            test_runner = root / "run_pw_editor_checks.mjs"
            pw_cjs_path = str((_REPO_ROOT / "node_modules" / "playwright").resolve())
            runner_src = """import { createRequire } from 'node:module';
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
const require = createRequire(import.meta.url);
const { chromium } = require(__PW_PATH__);

function resolveExe() {
  try {
    const p = chromium.executablePath();
    if (p && fs.existsSync(p)) return p;
  } catch {}
  const localAppData = process.env.LOCALAPPDATA || path.join(process.env.USERPROFILE || '', 'AppData', 'Local');
  const pwRoot = process.env.PLAYWRIGHT_BROWSERS_PATH || path.join(localAppData, 'ms-playwright');
  if (fs.existsSync(pwRoot)) {
    for (const d of fs.readdirSync(pwRoot).filter(x => x.startsWith('chromium-') || x.startsWith('chromium_headless_shell-')).sort().reverse()) {
      for (const rel of [path.join('chrome-win64', 'chrome.exe'), path.join('chrome-win', 'chrome.exe'), path.join('chrome-headless-shell-win64', 'chrome-headless-shell.exe'), path.join('chrome-linux', 'chrome')]) {
        const full = path.join(pwRoot, d, rel);
        if (fs.existsSync(full)) return full;
      }
    }
  }
  for (const sys of ['C:\\\\Program Files\\\\Google\\\\Chrome\\\\Application\\\\chrome.exe', 'C:\\\\Program Files (x86)\\\\Microsoft\\\\Edge\\\\Application\\\\msedge.exe']) {
    if (fs.existsSync(sys)) return sys;
  }
  return undefined;
}

const pageUrl = pathToFileURL(process.argv[2]).href;
const exePath = resolveExe();
const browser = await chromium.launch({ headless: true, ...(exePath ? { executablePath: exePath } : {}) });
const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
const errors = [];
page.on('pageerror', e => errors.push(String(e)));

await page.goto(pageUrl, { waitUntil: 'load' });
await page.waitForTimeout(150);

const res = await page.evaluate(async () => {
  const out = {};
  const root = document.querySelector('[data-ui-view="main"]');
  const boxA = document.getElementById('box-a');
  const emptyBox = document.getElementById('empty-box');
  const titleTxt = document.getElementById('title-txt');
  const flow1 = document.getElementById('flow-1');
  const flow2 = document.getElementById('flow-2');

  // 1. Undo of deleting a created wb_n* node restores it
  const created = await window.PixelUI.createChildEntity(root, 'UIImageEntity', { name: 'TempImg', sliceId: 'btn_slice' });
  const createdId = created.id;
  await window.PixelUI.deleteEntity(created.el);
  out.deletedWbGone = !document.querySelector(`[data-wb-path="${createdId}"]`);
  window.PixelUI.undo();
  out.undoRestoredWb = Boolean(document.querySelector(`[data-wb-path="${createdId}"]`));
  window.PixelUI.undo(); // back to baseline
  out.backToBaselineWb = !document.querySelector(`[data-wb-path="${createdId}"]`);

  // 2. Undo after Create Parent (wrap) + rename preserves original element
  const wrapped = await window.PixelUI.createParentEntity(boxA, 'UIEmptyEntity');
  await window.PixelUI.renameEntity(wrapped.el, 'RenamedWrap');
  window.PixelUI.undo();
  window.PixelUI.undo();
  out.boxAStillInRootAfterWrapUndo = boxA.parentElement === root && document.getElementById('game-canvas').contains(boxA);

  // 3. Undo after moving original into initially-empty container + rename returns it to original parent
  await window.PixelUI.moveEntityInHierarchy(boxA, emptyBox, 'inside');
  await window.PixelUI.renameEntity(emptyBox, 'RenamedEmpty');
  window.PixelUI.undo();
  window.PixelUI.undo();
  out.boxAStillInRootAfterEmptyMoveUndo = boxA.parentElement === root;

  // 4. Undo after transforming opacity:0 + px-img-simple preserves opacity and class
  window.PixelUI.selectElement(boxA);
  const tf = window.PixelUI.getWidgetTransform(boxA);
  tf.posX += 25;
  tf.dirty = true;
  window.PixelUI.applyWidgetTransform(boxA, tf, { applyCss: true });
  // Trigger save + undo via inspector change or rename to commit history
  const posXInput = document.querySelector('[data-tf-input="posX"]');
  if (posXInput) {
    posXInput.value = String(tf.posX);
    posXInput.dispatchEvent(new Event('change', { bubbles: true }));
  }
  window.PixelUI.undo();
  out.opacityPreservedAfterUndo = boxA.style.opacity === '0';
  out.simpleClassPreservedAfterUndo = boxA.classList.contains('px-img-simple');

  // 5. Same-parent sibling reorder keeps position: relative across Undo/Redo
  await window.PixelUI.moveEntityInHierarchy(flow2, document.getElementById('flow-parent'), 'before', flow1);
  window.PixelUI.undo();
  window.PixelUI.redo();
  out.flow2StillRelativeAfterRedo = flow2.style.position === 'relative';
  window.PixelUI.undo();

  // 6. selectElement(null) deselects cleanly
  window.PixelUI.selectElement(boxA);
  window.PixelUI.selectElement(null);
  out.deselectedCleanly = !boxA.classList.contains('px-selected-element');

  // 7. Manual zoom/pan survives window resize
  window.PixelUI.setCanvasZoom(1.5, undefined, undefined, { center: true });
  const zoomBeforeResize = window.PixelUI.getCanvasCamera().zoom;
  window.dispatchEvent(new Event('resize'));
  const zoomAfterResize = window.PixelUI.getCanvasCamera().zoom;
  out.zoomPreservedOnResize = Math.abs(zoomBeforeResize - zoomAfterResize) < 0.001 && zoomAfterResize > 1.4;

  // 8. Inspector Rendered size is zoom-invariant (120x80 at 1.5x zoom)
  window.PixelUI.selectElement(boxA);
  const sizeText = document.getElementById('wb-insp-size')?.textContent || '';
  out.inspectorSizeZoomInvariant = sizeText.includes('120') && sizeText.includes('80');

  // 9. Resource inspector mode blocks Delete key from deleting selected widget
  window.PixelUI.selectResourceSprite('btn_slice');
  document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Delete', bubbles: true }));
  out.resourceModeBlocksDelete = document.getElementById('game-canvas').contains(boxA) && boxA.getAttribute('data-ui-deleted') !== '1';

  // 10. Create wb_n* -> clone it -> delete wb_n* -> clone survives in DOM and edits!
  const wbNode = await window.PixelUI.createChildEntity(root, 'UIImageEntity', { name: 'CloneSrc', sliceId: 'btn_slice' });
  window.PixelUI.selectElement(wbNode.el);
  window.PixelUI.copySelectedWidget();
  const clonedEl = window.PixelUI.pasteClipboardWidget();
  const clonePath = clonedEl?.getAttribute('data-wb-path') || '';
  await window.PixelUI.deleteEntity(wbNode.el);
  out.clonePathCreated = clonePath.startsWith('clone:');
  out.cloneSurvivedSourceDeleteLive = Boolean(clonedEl && document.getElementById('game-canvas').contains(clonedEl));

  // 11. Clone a second widget and delete it via deleteEntity (context menu path) -> must NOT resurrect on reload
  window.PixelUI.selectElement(boxA);
  window.PixelUI.copySelectedWidget();
  const tempClone = window.PixelUI.pasteClipboardWidget();
  const tempCloneId = tempClone?.getAttribute('data-ui-clone-id') || '';
  await window.PixelUI.deleteEntity(tempClone);
  out.tempCloneId = tempCloneId;

  // 12. Edit UITextEntity label color/fontSize via inspector so labelEdits targets inner span
  window.PixelUI.selectElement(titleTxt);
  const lblHex = document.querySelector('[data-lbl-hex="color"]');
  if (lblHex) {
    lblHex.value = '#FF5500';
    lblHex.dispatchEvent(new Event('change', { bubbles: true }));
  }
  const lblSize = document.querySelector('[data-lbl-field="fontSize"]');
  if (lblSize) {
    lblSize.value = '36';
    lblSize.dispatchEvent(new Event('change', { bubbles: true }));
  }

  out.savedEdits = window.PIXELUI_EDITS['My Demo UI'] || null;
  return out;
});

// Reload page to verify persistence & replay of chronological clone/delete/labelEdits
await page.reload({ waitUntil: 'load' });
await page.waitForTimeout(150);

const afterReload = await page.evaluate(tempCloneId => {
  const clones = Array.from(document.querySelectorAll('#game-canvas [data-ui-clone-id]'));
  return {
    survivingCloneCount: clones.length,
    deletedCloneResurrected: clones.some(c => c.getAttribute('data-ui-clone-id') === tempCloneId),
  };
}, res.tempCloneId);

await browser.close();
console.log(JSON.stringify({ errors, res, afterReload }));
""".replace("__PW_PATH__", json.dumps(pw_cjs_path))
            test_runner.write_text(runner_src, encoding="utf-8")

            env = dict(os.environ)
            env["NODE_PATH"] = str(_REPO_ROOT / "node_modules")
            proc = subprocess.run(
                ["node", str(test_runner), str(page_path)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=env,
                timeout=60,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=f"Playwright runner failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}")
            data = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertEqual(data["errors"], [], msg=f"Page errors: {data['errors']}")

            r = data["res"]
            self.assertTrue(r["deletedWbGone"])
            self.assertTrue(r["undoRestoredWb"])
            self.assertTrue(r["backToBaselineWb"])
            self.assertTrue(r["boxAStillInRootAfterWrapUndo"])
            self.assertTrue(r["boxAStillInRootAfterEmptyMoveUndo"])
            self.assertTrue(r["opacityPreservedAfterUndo"])
            self.assertTrue(r["simpleClassPreservedAfterUndo"])
            self.assertTrue(r["flow2StillRelativeAfterRedo"])
            self.assertTrue(r["deselectedCleanly"])
            self.assertTrue(r["zoomPreservedOnResize"])
            self.assertTrue(r["inspectorSizeZoomInvariant"])
            self.assertTrue(r["resourceModeBlocksDelete"])
            self.assertTrue(r["clonePathCreated"])
            self.assertTrue(r["cloneSurvivedSourceDeleteLive"])

            ar = data["afterReload"]
            self.assertEqual(ar["survivingCloneCount"], 1)
            self.assertFalse(ar["deletedCloneResurrected"])

            # Persist the saved edits to disk and verify extract_craftland_plan.mjs extracts
            # the UITextEntity inner-span labelEdits AND the URL-decoded slug ("My Demo UI")!
            self.assertIsNotNone(r["savedEdits"])
            ss.apply_ui_edits_in_place(root / "previews", "My Demo UI", r["savedEdits"])
            plan = exp.extract_plan_with_playwright(
                page_path=page_path,
                view_id="main",
                width=1500,
                height=750,
                out_plan_path=root / "plan.json",
            )
            self.assertEqual(plan.get("slug"), "My Demo UI")
            title_ents = [e for e in plan["entities"] if e.get("name") == "TitleTxt"]
            self.assertEqual(len(title_ents), 1)
            self.assertEqual(title_ents[0]["text"]["color"], "#FF5500")
            self.assertEqual(title_ents[0]["text"]["fontSize"], 36)
            # Surviving clone from deleted wb_n* must be exported, and deleted clone must NOT be exported
            clone_src_ents = [e for e in plan["entities"] if e.get("name") == "CloneSrc"]
            self.assertEqual(len(clone_src_ents), 1)
            box_a_ents = [e for e in plan["entities"] if e.get("name") == "BoxA"]
            self.assertEqual(len(box_a_ents), 1)

    def test_apply_ui_edits_persists_stretch_transform_offsets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            previews_root = Path(tmp) / "previews"
            slug_dir = previews_root / "stretch-ui"
            slug_dir.mkdir(parents=True)
            (slug_dir / "index.html").write_text("<html><body></body></html>", encoding="utf-8")

            payload = {
                "transformEdits": {
                    "0.0.1": {
                        "posX": 0,
                        "posY": 0,
                        "width": 360,
                        "height": 180,
                        "left": -12.5,
                        "right": 20,
                        "top": 0,
                        "bottom": 15.25,
                        "anchorMin": [0, 0],
                        "anchorMax": [1, 1],
                        "pivot": [0.5, 0.5],
                        "rotate": 0,
                        "lockAspect": False,
                        "aspectRatio": 2.0,
                    }
                }
            }
            normalized = ss.apply_ui_edits_in_place(previews_root, "stretch-ui", payload)
            tf = normalized["transformEdits"]["0.0.1"]
            self.assertEqual(tf["left"], -12.5)
            self.assertEqual(tf["right"], 20)
            self.assertEqual(tf["top"], 0)
            self.assertEqual(tf["bottom"], 15.25)

    def test_stretch_transform_modes_unity_craftland_playwright(self) -> None:
        pw_cjs_path = str(_REPO_ROOT / "node_modules" / "playwright")
        if not Path(pw_cjs_path).exists():
            self.skipTest("playwright node_modules not installed")

        templates_dir = _SCRIPTS_DIR.parent / "templates"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            slug_dir = root / "previews" / "stretch-demo"
            slug_dir.mkdir(parents=True)
            shutil.copy2(templates_dir / "pixel-ui-kit.css", slug_dir / "pixel-ui-kit.css")
            shutil.copy2(templates_dir / "pixel-ui-kit.js", slug_dir / "pixel-ui-kit.js")

            (slug_dir / "ui-edits.js").write_text(
                'window.PIXELUI_EDITS = window.PIXELUI_EDITS || {};\nwindow.PIXELUI_EDITS["stretch-demo"] = {};\n',
                encoding="utf-8",
            )
            page_path = slug_dir / "index.html"
            page_path.write_text(
                """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <link rel="stylesheet" href="./pixel-ui-kit.css">
  <style>
    #game-canvas { position: relative; width: 1280px; height: 720px; }
    .root-view { position: absolute; left: 0; top: 0; width: 1280px; height: 720px; }
    #parent-box { position: absolute; left: 100px; top: 100px; width: 400px; height: 200px; background: #223; }
    #child-box { position: absolute; left: 152px; top: 52px; width: 96px; height: 96px; background: #48f; }
  </style>
</head>
<body data-default-mode="edit" data-ui-profile="craftland" data-default-res="1280x720">
  <header class="workbench-bar">
    <div class="workbench-controls">
      <button class="wb-btn is-active" data-wb-mode="edit">Edit UI</button>
    </div>
  </header>
  <main class="workbench-stage">
    <div id="game-canvas" style="position:relative;width:1280px;height:720px;">
      <div class="root-view px-hud-layer px-cl-root is-active" data-ui-view="main" data-craftland-type="UIEmptyEntity" data-craftland-name="MainView">
        <div id="parent-box" class="px-cl-node px-cl-empty" data-craftland-type="UIEmptyEntity" data-craftland-name="ParentBox" data-anchor-min="0.5,0.5" data-anchor-max="0.5,0.5" data-pivot="0.5,0.5">
          <div id="child-box" class="px-cl-node px-cl-empty" data-craftland-type="UIEmptyEntity" data-craftland-name="ChildBox" data-anchor-min="0.5,0.5" data-anchor-max="0.5,0.5" data-pivot="0.5,0.5"></div>
        </div>
      </div>
    </div>
  </main>
  <script src="./ui-edits.js"></script>
  <script src="./pixel-ui-kit.js"></script>
</body>
</html>
""",
                encoding="utf-8",
            )

            runner = root / "run_stretch_tests.mjs"
            runner_src = r"""
import fs from 'fs';
import path from 'path';
import { createRequire } from 'module';
import { pathToFileURL } from 'url';
const require = createRequire(import.meta.url);
const { chromium } = require(__PW_PATH__);

function resolveExe() {
  const localAppData = process.env.LOCALAPPDATA || path.join(process.env.USERPROFILE || '', 'AppData', 'Local');
  const pwRoot = process.env.PLAYWRIGHT_BROWSERS_PATH || path.join(localAppData, 'ms-playwright');
  if (fs.existsSync(pwRoot)) {
    for (const d of fs.readdirSync(pwRoot).filter(x => x.startsWith('chromium-') || x.startsWith('chromium_headless_shell-')).sort().reverse()) {
      for (const rel of [path.join('chrome-win64', 'chrome.exe'), path.join('chrome-win', 'chrome.exe'), path.join('chrome-headless-shell-win64', 'chrome-headless-shell.exe'), path.join('chrome-linux', 'chrome')]) {
        const full = path.join(pwRoot, d, rel);
        if (fs.existsSync(full)) return full;
      }
    }
  }
  for (const sys of ['C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe', 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe']) {
    if (fs.existsSync(sys)) return sys;
  }
  return undefined;
}

const pagePath = process.argv[2];
const exePath = resolveExe();
const browser = await chromium.launch({ headless: true, ...(exePath ? { executablePath: exePath } : {}) });
const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } });
const errors = [];
page.on('pageerror', err => errors.push(String(err)));
await page.goto(pathToFileURL(pagePath).href, { waitUntil: 'load' });
await page.waitForTimeout(150);

const res = await page.evaluate(() => {
  const out = {};
  const parent = document.getElementById('parent-box');
  const child = document.getElementById('child-box');
  const readSlots = () => {
    const slots = {};
    ['x1', 'y1', 'x2', 'y2'].forEach(s => {
      const cell = document.querySelector(`[data-tf-slot="${s}"]`);
      const lbl = cell?.querySelector('label')?.textContent?.trim() || '';
      const inp = cell?.querySelector('input[data-tf-input]');
      slots[s] = {
        label: lbl,
        field: inp?.getAttribute('data-tf-input') || '',
        val: Number(inp?.value),
      };
    });
    const lockDisabled = Boolean(document.querySelector('[data-tf-lock-aspect]')?.disabled);
    return { slots, lockDisabled };
  };
  const setField = (field, val) => {
    const inp = document.querySelector(`[data-tf-input="${field}"]`);
    if (!inp) throw new Error(`Missing field ${field}`);
    inp.value = String(val);
    inp.dispatchEvent(new Event('change', { bubbles: true }));
  };
  const clickPreset = (id, opts = {}) => {
    const btn = document.querySelector(`[data-tf-preset-pick="${id}"]`);
    if (!btn) throw new Error(`Missing preset ${id}`);
    btn.dispatchEvent(new MouseEvent('click', { bubbles: true, shiftKey: Boolean(opts.shiftKey), altKey: Boolean(opts.altKey) }));
  };
  const boxRel = (el, p) => {
    const er = el.getBoundingClientRect();
    const pr = p.getBoundingClientRect();
    const z = (document.getElementById('game-canvas').getBoundingClientRect().width / 1280) || 1;
    return {
      left: Math.round((er.left - pr.left) / z),
      top: Math.round((er.top - pr.top) / z),
      width: Math.round(er.width / z),
      height: Math.round(er.height / z),
    };
  };

  window.PixelUI.selectElement(child);
  // 1. Initial fixed center anchor -> PosX/PosY/Width/Height
  out.fixed = readSlots();

  // 2. Plain click Stretch-Both -> switches to Left/Top/Right/Bottom preserving 96x96 box (152, 52, 96, 96)
  clickPreset('stretch-both');
  out.stretchPlain = readSlots();
  out.stretchPlainBox = boxRel(child, parent);

  // 3. Alt+Click Stretch-Both -> Left=0, Top=0, Right=0, Bottom=0 and fills 400x200 parent
  clickPreset('stretch-both', { altKey: true });
  out.stretchAlt = readSlots();
  out.stretchAltBox = boxRel(child, parent);

  // 4. Edit Left/Right/Top/Bottom including negative Left (-10)
  setField('left', -10);
  setField('right', 30);
  setField('top', 20);
  setField('bottom', 40);
  out.stretchEditedBox = boxRel(child, parent);

  // 5. Resize parent from 400x200 -> 500x300 -> child must dynamically stretch to 480x240!
  window.PixelUI.selectElement(parent);
  setField('width', 500);
  setField('height', 300);
  out.childAfterParentGrow = boxRel(child, parent);
  window.PixelUI.selectElement(child);
  out.childSlotsAfterParentGrow = readSlots();

  // 6. Horizontal stretch (Top-Stretch): Left / PosY / Right / Height
  clickPreset('top-stretch', { altKey: true });
  setField('left', 15);
  setField('right', 25);
  setField('height', 60);
  setField('posY', -30);
  out.topStretch = readSlots();
  out.topStretchBoxBefore = boxRel(child, parent);
  window.PixelUI.selectElement(parent);
  setField('width', 600);
  setField('height', 400);
  out.topStretchBoxAfter = boxRel(child, parent);

  // 7. Vertical stretch (Stretch-Right): PosX / Top / Width / Bottom
  window.PixelUI.selectElement(child);
  clickPreset('stretch-right', { altKey: true });
  setField('width', 120);
  setField('posX', -60);
  setField('top', 10);
  setField('bottom', 30);
  out.stretchRight = readSlots();
  out.stretchRightBoxBefore = boxRel(child, parent);
  window.PixelUI.selectElement(parent);
  setField('width', 700);
  setField('height', 500);
  out.stretchRightBoxAfter = boxRel(child, parent);

  // 8. Custom split anchors (0.2..0.8, 0.25..0.75) -> Left/Top/Right/Bottom
  window.PixelUI.selectElement(child);
  setField('anchorMinX', 0.2);
  setField('anchorMaxX', 0.8);
  setField('anchorMinY', 0.25);
  setField('anchorMaxY', 0.75);
  out.customSplit = readSlots();
  setField('left', 0);
  setField('right', 0);
  setField('top', 0);
  setField('bottom', 0);
  out.customSplitBox = boxRel(child, parent);

  // 9. Shift+Click preset (Top-Left) -> sets anchor [0,1] + pivot [0,1] while keeping box intact!
  const beforeShift = boxRel(child, parent);
  clickPreset('top-left', { shiftKey: true });
  const afterShift = boxRel(child, parent);
  const tfAfterShift = window.PixelUI.getWidgetTransform(child);
  out.shiftClickPreservedBox =
    beforeShift.left === afterShift.left &&
    beforeShift.top === afterShift.top &&
    beforeShift.width === afterShift.width &&
    beforeShift.height === afterShift.height;
  out.shiftClickPivot = tfAfterShift.pivot;
  out.backToFixed = readSlots();

  // 10. Leave child as Full Stretch with margins (12, 18, 8, 22) for reload test
  clickPreset('stretch-both', { altKey: true });
  setField('left', 12);
  setField('right', 18);
  setField('top', 8);
  setField('bottom', 22);
  out.beforeReloadBox = boxRel(child, parent);
  return out;
});

await page.reload({ waitUntil: 'load' });
await page.waitForTimeout(150);

const afterReload = await page.evaluate(() => {
  const parent = document.getElementById('parent-box');
  const child = document.getElementById('child-box');
  window.PixelUI.selectElement(child);
  const er = child.getBoundingClientRect();
  const pr = parent.getBoundingClientRect();
  const z = (document.getElementById('game-canvas').getBoundingClientRect().width / 1280) || 1;
  return {
    leftVal: Number(document.querySelector('[data-tf-input="left"]')?.value),
    rightVal: Number(document.querySelector('[data-tf-input="right"]')?.value),
    topVal: Number(document.querySelector('[data-tf-input="top"]')?.value),
    bottomVal: Number(document.querySelector('[data-tf-input="bottom"]')?.value),
    box: {
      left: Math.round((er.left - pr.left) / z),
      top: Math.round((er.top - pr.top) / z),
      width: Math.round(er.width / z),
      height: Math.round(er.height / z),
    },
  };
});

await browser.close();
console.log(JSON.stringify({ errors, res, afterReload }));
""".replace("__PW_PATH__", json.dumps(pw_cjs_path))
            runner.write_text(runner_src, encoding="utf-8")

            env = dict(os.environ)
            env["NODE_PATH"] = str(_REPO_ROOT / "node_modules")
            proc = subprocess.run(
                ["node", str(runner), str(page_path)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=env,
                timeout=60,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=f"Playwright runner failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}")
            data = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertEqual(data["errors"], [], msg=f"Page errors: {data['errors']}")

            r = data["res"]
            # 1. Fixed anchor slots
            self.assertEqual([r["fixed"]["slots"][k]["label"] for k in ("x1", "y1", "x2", "y2")], ["PosX", "PosY", "Width", "Height"])
            self.assertFalse(r["fixed"]["lockDisabled"])

            # 2. Plain click stretch-both: switches labels & keeps 96x96 box (152, 52, 96, 96 -> L=152, R=152, T=52, B=52)
            self.assertEqual([r["stretchPlain"]["slots"][k]["label"] for k in ("x1", "y1", "x2", "y2")], ["Left", "Top", "Right", "Bottom"])
            self.assertTrue(r["stretchPlain"]["lockDisabled"])
            self.assertEqual(r["stretchPlain"]["slots"]["x1"]["val"], 152)
            self.assertEqual(r["stretchPlain"]["slots"]["x2"]["val"], 152)
            self.assertEqual(r["stretchPlain"]["slots"]["y1"]["val"], 52)
            self.assertEqual(r["stretchPlain"]["slots"]["y2"]["val"], 52)
            self.assertEqual(r["stretchPlainBox"], {"left": 152, "top": 52, "width": 96, "height": 96})

            # 3. Alt+Click stretch-both: fills 400x200 with 0 margins
            self.assertEqual([r["stretchAlt"]["slots"][k]["val"] for k in ("x1", "y1", "x2", "y2")], [0, 0, 0, 0])
            self.assertEqual(r["stretchAltBox"], {"left": 0, "top": 0, "width": 400, "height": 200})

            # 4. Edited margins (-10, 30, 20, 40) on 400x200 -> left=-10, top=20, width=380, height=140
            self.assertEqual(r["stretchEditedBox"], {"left": -10, "top": 20, "width": 380, "height": 140})

            # 5. Parent grows 400x200 -> 500x300 -> child stretches to 480x240, margins stay (-10, 20, 30, 40)
            self.assertEqual(r["childAfterParentGrow"], {"left": -10, "top": 20, "width": 480, "height": 240})
            self.assertEqual([r["childSlotsAfterParentGrow"]["slots"][k]["val"] for k in ("x1", "y1", "x2", "y2")], [-10, 20, 30, 40])

            # 6. Top-Stretch: Left / PosY / Right / Height; parent 500x300 -> 600x400 stretches width 460 -> 560, height stays 60 pinned top
            self.assertEqual([r["topStretch"]["slots"][k]["label"] for k in ("x1", "y1", "x2", "y2")], ["Left", "PosY", "Right", "Height"])
            self.assertTrue(r["topStretch"]["lockDisabled"])
            self.assertEqual(r["topStretchBoxBefore"], {"left": 15, "top": 0, "width": 460, "height": 60})
            self.assertEqual(r["topStretchBoxAfter"], {"left": 15, "top": 0, "width": 560, "height": 60})

            # 7. Stretch-Right: PosX / Top / Width / Bottom; parent 600x400 -> 700x500 stretches height 360 -> 460, pinned right (left 480 -> 580)
            self.assertEqual([r["stretchRight"]["slots"][k]["label"] for k in ("x1", "y1", "x2", "y2")], ["PosX", "Top", "Width", "Bottom"])
            self.assertTrue(r["stretchRight"]["lockDisabled"])
            self.assertEqual(r["stretchRightBoxBefore"], {"left": 480, "top": 10, "width": 120, "height": 360})
            self.assertEqual(r["stretchRightBoxAfter"], {"left": 580, "top": 10, "width": 120, "height": 460})

            # 8. Custom split anchors [0.2..0.8] x [0.25..0.75] on 700x500 with 0 insets -> left=140, top=125, width=420, height=250
            self.assertEqual([r["customSplit"]["slots"][k]["label"] for k in ("x1", "y1", "x2", "y2")], ["Left", "Top", "Right", "Bottom"])
            self.assertEqual(r["customSplitBox"], {"left": 140, "top": 125, "width": 420, "height": 250})

            # 9. Shift+Click Top-Left sets pivot [0,1] and preserves box, switching back to PosX/PosY/Width/Height
            self.assertTrue(r["shiftClickPreservedBox"])
            self.assertEqual(r["shiftClickPivot"], [0, 1])
            self.assertEqual([r["backToFixed"]["slots"][k]["label"] for k in ("x1", "y1", "x2", "y2")], ["PosX", "PosY", "Width", "Height"])
            self.assertFalse(r["backToFixed"]["lockDisabled"])

            # 10. Reload persistence (parent 700x500, child L=12, R=18, T=8, B=22 -> 670x470)
            ar = data["afterReload"]
            self.assertEqual([ar["leftVal"], ar["rightVal"], ar["topVal"], ar["bottomVal"]], [12, 18, 8, 22])
            self.assertEqual(ar["box"], r["beforeReloadBox"])
            self.assertEqual(ar["box"], {"left": 12, "top": 8, "width": 670, "height": 470})

    def test_css_transform_rotation_and_flip_extraction_and_workbench(self) -> None:
        templates_dir = _SCRIPTS_DIR.parent / "templates"
        extractor_script = _SCRIPTS_DIR / "extract_craftland_plan.mjs"
        pw_dir = _REPO_ROOT / "node_modules" / "playwright"
        if not pw_dir.is_dir():
            self.skipTest("node_modules/playwright not installed")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            catalog_dir = root / "previews" / "_catalog"
            catalog_dir.mkdir(parents=True)
            img_path = catalog_dir / "sprite.png"
            Image.new("RGBA", (32, 32), (255, 255, 255, 255)).save(img_path)
            (catalog_dir / "catalog-data.js").write_text(
                "window.SPRITE_CATALOG = "
                + json.dumps(
                    {
                        "slices": {
                            "test_sprite": {
                                "id": "test_sprite",
                                "file": "sprite.png",
                                "width": 32,
                                "height": 32,
                                "slice_9": [4, 4, 4, 4],
                            }
                        }
                    }
                )
                + ";\n",
                encoding="utf-8",
            )
            (catalog_dir / "previews-data.js").write_text("window.PIXEL_PREVIEWS = [];\n", encoding="utf-8")

            slug_dir = root / "previews" / "transform-demo"
            slug_dir.mkdir(parents=True)
            shutil.copy2(templates_dir / "pixel-ui-kit.css", slug_dir / "pixel-ui-kit.css")
            shutil.copy2(templates_dir / "pixel-ui-kit.js", slug_dir / "pixel-ui-kit.js")
            (slug_dir / "ui-edits.js").write_text(
                'window.PIXELUI_EDITS = window.PIXELUI_EDITS || {};\nwindow.PIXELUI_EDITS["transform-demo"] = {};\n',
                encoding="utf-8",
            )
            page_path = slug_dir / "index.html"
            page_path.write_text(
                """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <link rel="stylesheet" href="./pixel-ui-kit.css">
  <style>
    #game-canvas { position: relative; width: 1500px; height: 750px; }
    .root-view { position: absolute; left: 0; top: 0; width: 1500px; height: 750px; }
    .card-box { position: absolute; left: 489px; top: 222px; width: 244px; height: 314px; }
    .root-view .px-img-simple { position: absolute; }
    .corner-br {
      right: -2px; bottom: -2px; width: 56px; height: 60px;
      transform: rotate(180deg);
    }
    .rot-cw22 {
      left: 100px; top: 100px; width: 80px; height: 40px;
      transform: rotate(22deg);
    }
    .trans-rot45 {
      left: 50%; top: 50%; width: 120px; height: 60px;
      transform: translate(-50%, -48%) rotate(45deg);
    }
    .imported-ccw30 {
      left: 260px; top: 100px; width: 90px; height: 50px;
      rotate: -30deg;
    }
    .flip-x-css {
      left: 100px; top: 220px; width: 64px; height: 64px;
      transform: scaleX(-1);
    }
    .flip-y-css {
      left: 180px; top: 220px; width: 64px; height: 64px;
      transform: scaleY(-1);
    }
    .flip-xy-css {
      left: 260px; top: 220px; width: 64px; height: 64px;
      transform: scale(-1, -1);
    }
    .flip-scale-prop {
      left: 340px; top: 220px; width: 64px; height: 64px;
      scale: -1 1;
    }
    .flip-parent-nonhd {
      position: absolute; left: 100px; top: 320px; width: 120px; height: 60px;
    }
    .flip-child-img {
      position: absolute; left: 10px; top: 10px; width: 32px; height: 32px;
    }
  </style>
</head>
<body data-catalog-base="../_catalog/" data-default-mode="edit" data-ui-profile="craftland" data-default-res="1500x750">
  <header class="workbench-bar">
    <div class="workbench-controls">
      <button class="wb-btn is-active" data-wb-mode="edit">Edit UI</button>
    </div>
  </header>
  <main class="workbench-stage">
    <div id="game-canvas" style="position:relative;width:1500px;height:750px;">
      <div class="root-view" data-ui-view="main" data-craftland-name="MainView">
        <div class="card-box" data-craftland-name="CardBox">
          <div id="corner-br" class="px-img-simple corner-br" data-slice-id="test_sprite" data-craftland-name="CornerBR"></div>
        </div>
        <div id="rot-cw22" class="px-img-simple rot-cw22" data-slice-id="test_sprite" data-craftland-name="RotCW22"></div>
        <div id="trans-rot45" class="px-img-simple trans-rot45" data-slice-id="test_sprite" data-craftland-name="TransRot45"></div>
        <div id="imported-ccw30" class="px-img-simple imported-ccw30" data-slice-id="test_sprite" data-craftland-name="ImportedCCW30"></div>
        <div id="flip-x-css" class="px-img-simple flip-x-css" data-slice-id="test_sprite" data-craftland-name="FlipXCss"></div>
        <div id="flip-y-css" class="px-img-simple flip-y-css" data-slice-id="test_sprite" data-craftland-name="FlipYCss"></div>
        <div id="flip-xy-css" class="px-img-simple flip-xy-css" data-slice-id="test_sprite" data-craftland-name="FlipXYCss"></div>
        <div id="flip-scale-prop" class="px-img-simple flip-scale-prop" data-slice-id="test_sprite" data-craftland-name="FlipScaleProp"></div>
        <div id="flip-parent-nonhd" class="px-9slice px-flip-active flip-parent-nonhd" data-slice-id="test_sprite" style="--px-flip-x: -1; --px-flip-y: 1;" data-craftland-name="FlipParentNonHd">
          <img id="flip-child-img" class="px-icon flip-child-img" data-slice-id="test_sprite" data-craftland-name="FlipChildImg" alt="">
        </div>
      </div>
    </div>
  </main>
  <script src="../_catalog/catalog-data.js"></script>
  <script src="../_catalog/previews-data.js"></script>
  <script src="./ui-edits.js"></script>
  <script src="./pixel-ui-kit.js"></script>
</body>
</html>
""",
                encoding="utf-8",
            )

            plan_path = root / "plan.json"
            env = os.environ.copy()
            env["NODE_PATH"] = str(_REPO_ROOT / "node_modules")
            ext_proc = subprocess.run(
                [
                    "node",
                    str(extractor_script),
                    "--page",
                    str(page_path),
                    "--view",
                    "main",
                    "--width",
                    "1500",
                    "--height",
                    "750",
                    "--out",
                    str(plan_path),
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=env,
                timeout=60,
                check=False,
            )
            self.assertEqual(
                ext_proc.returncode,
                0,
                msg=f"extract_craftland_plan.mjs failed:\nSTDOUT:{ext_proc.stdout}\nSTDERR:{ext_proc.stderr}",
            )
            plan = json.loads(plan_path.read_text(encoding="utf-8"))
            by_name = {ent["name"]: ent for ent in plan["entities"]}

            corner = by_name["CornerBR"]
            self.assertEqual(corner["transform"]["rotate"], 180)
            self.assertEqual(corner["image"]["reverse"], {"x": False, "y": False})
            self.assertEqual(corner["transform"]["sizeDelta"], {"x": 56, "y": 60})
            self.assertEqual(corner["transform"]["anchoredPosition"], {"x": -26, "y": 28})

            rot22 = by_name["RotCW22"]
            self.assertEqual(rot22["transform"]["rotate"], -22)
            self.assertEqual(rot22["transform"]["sizeDelta"], {"x": 80, "y": 40})

            t45 = by_name["TransRot45"]
            self.assertEqual(t45["transform"]["rotate"], -45)
            self.assertEqual(t45["transform"]["sizeDelta"], {"x": 120, "y": 60})
            self.assertAlmostEqual(t45["transform"]["anchoredPosition"]["x"], 0, delta=0.5)
            self.assertAlmostEqual(t45["transform"]["anchoredPosition"]["y"], -1.2, delta=0.5)

            imp30 = by_name["ImportedCCW30"]
            self.assertEqual(imp30["transform"]["rotate"], 30)
            self.assertEqual(imp30["transform"]["sizeDelta"], {"x": 90, "y": 50})

            fx = by_name["FlipXCss"]
            self.assertEqual(fx["transform"]["rotate"], 0)
            self.assertEqual(fx["image"]["reverse"], {"x": True, "y": False})

            fy = by_name["FlipYCss"]
            self.assertEqual(fy["transform"]["rotate"], 0)
            self.assertEqual(fy["image"]["reverse"], {"x": False, "y": True})

            fxy = by_name["FlipXYCss"]
            self.assertEqual(fxy["transform"]["rotate"], 180)
            self.assertEqual(fxy["image"]["reverse"], {"x": False, "y": False})

            fsp = by_name["FlipScaleProp"]
            self.assertEqual(fsp["transform"]["rotate"], 0)
            self.assertEqual(fsp["image"]["reverse"], {"x": True, "y": False})

            fp = by_name["FlipParentNonHd"]
            self.assertEqual(fp["image"]["reverse"], {"x": True, "y": False})
            fc = by_name["FlipChildImg"]
            self.assertEqual(fc["image"]["reverse"], {"x": False, "y": False})

            # Verify Workbench Edit UI inspector & transform edit behavior on CornerBR & FlipXCss
            runner = root / "run_wb_transform_check.mjs"
            runner_src = r"""
import fs from 'fs';
import path from 'path';
import { createRequire } from 'module';
import { pathToFileURL } from 'url';
const require = createRequire(import.meta.url);
const { chromium } = require(__PW_PATH__);

function resolveExe() {
  const localAppData = process.env.LOCALAPPDATA || path.join(process.env.USERPROFILE || '', 'AppData', 'Local');
  const pwRoot = process.env.PLAYWRIGHT_BROWSERS_PATH || path.join(localAppData, 'ms-playwright');
  if (fs.existsSync(pwRoot)) {
    for (const d of fs.readdirSync(pwRoot).filter(x => x.startsWith('chromium-') || x.startsWith('chromium_headless_shell-')).sort().reverse()) {
      for (const rel of [path.join('chrome-win64', 'chrome.exe'), path.join('chrome-win', 'chrome.exe'), path.join('chrome-headless-shell-win64', 'chrome-headless-shell.exe'), path.join('chrome-linux', 'chrome')]) {
        const full = path.join(pwRoot, d, rel);
        if (fs.existsSync(full)) return full;
      }
    }
  }
  return undefined;
}

const pagePath = process.argv[2];
const exe = resolveExe();
const browser = await chromium.launch({ headless: true, ...(exe ? { executablePath: exe } : {}) });
const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } });
const errors = [];
page.on('pageerror', e => errors.push(String(e)));
await page.goto(pathToFileURL(pagePath).href, { waitUntil: 'load' });
await page.waitForTimeout(150);

const res = await page.evaluate(() => {
  const corner = document.getElementById('corner-br');
  window.PixelUI.selectElement(corner);
  const tfBefore = window.PixelUI.getWidgetTransform(corner);
  const rotInputBefore = Number(document.querySelector('[data-tf-input="rotate"]')?.value);

  // Move CornerBR by 10px without changing rotation: must stay 180deg visually (not double-rotate to 0deg)
  const posXInput = document.querySelector('[data-tf-input="posX"]');
  posXInput.value = String((Number(posXInput.value) || 0) - 10);
  posXInput.dispatchEvent(new Event('change', { bubbles: true }));
  const csAfter = getComputedStyle(corner);

  // Check FlipXCss initial flip state and toggle off
  const flipCss = document.getElementById('flip-x-css');
  window.PixelUI.selectElement(flipCss);
  const flipBtnBefore = document.querySelector('[data-img-flip="x"]')?.classList.contains('is-active');
  document.querySelector('[data-img-flip="x"]')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
  const flipCsAfter = getComputedStyle(flipCss);

  return {
    tfRotate: tfBefore.rotate,
    tfWidth: tfBefore.width,
    tfHeight: tfBefore.height,
    rotInputBefore,
    cornerInlineTransform: corner.style.transform,
    cornerInlineRotate: corner.style.rotate,
    cornerComputedTransform: csAfter.transform,
    cornerComputedRotate: csAfter.rotate,
    flipBtnBefore,
    flipComputedTransformAfterOff: flipCsAfter.transform,
  };
});

await browser.close();
console.log(JSON.stringify({ errors, res }));
"""
            runner.write_text(runner_src.replace("__PW_PATH__", json.dumps(str(pw_dir))), encoding="utf-8")
            wb_proc = subprocess.run(
                ["node", str(runner), str(page_path)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=env,
                timeout=60,
                check=False,
            )
            self.assertEqual(wb_proc.returncode, 0, msg=f"Playwright runner failed:\nSTDOUT:{wb_proc.stdout}\nSTDERR:{wb_proc.stderr}")
            wb_data = json.loads(wb_proc.stdout.strip().splitlines()[-1])
            self.assertEqual(wb_data["errors"], [])
            wr = wb_data["res"]
            self.assertEqual(wr["tfRotate"], 180)
            self.assertEqual(wr["tfWidth"], 56)
            self.assertEqual(wr["tfHeight"], 60)
            self.assertEqual(wr["rotInputBefore"], 180)
            self.assertEqual(wr["cornerInlineTransform"], "none")
            self.assertEqual(wr["cornerInlineRotate"], "180deg")
            self.assertEqual(wr["cornerComputedTransform"], "none")
            self.assertEqual(wr["cornerComputedRotate"], "180deg")
            self.assertTrue(wr["flipBtnBefore"])
            self.assertEqual(wr["flipComputedTransformAfterOff"], "none")

    def test_text_styles_gradients_rich_text_and_widget_gradients_extraction(self) -> None:
        templates_dir = _SCRIPTS_DIR.parent / "templates"
        extractor_script = _SCRIPTS_DIR / "extract_craftland_plan.mjs"
        pw_dir = _REPO_ROOT / "node_modules" / "playwright"
        if not pw_dir.is_dir():
            self.skipTest("node_modules/playwright not installed")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            catalog_dir = root / "previews" / "_catalog"
            catalog_dir.mkdir(parents=True)
            Image.new("RGBA", (32, 32), (255, 255, 255, 255)).save(catalog_dir / "sprite.png")
            (catalog_dir / "catalog-data.js").write_text(
                "window.SPRITE_CATALOG = "
                + json.dumps(
                    {
                        "slices": {
                            "test_sprite": {
                                "id": "test_sprite",
                                "file": "sprite.png",
                                "width": 32,
                                "height": 32,
                                "slice_9": [6, 6, 6, 6],
                            }
                        }
                    }
                )
                + ";\n",
                encoding="utf-8",
            )
            (catalog_dir / "previews-data.js").write_text("window.PIXEL_PREVIEWS = [];\n", encoding="utf-8")

            slug_dir = root / "previews" / "grad-demo"
            slug_dir.mkdir(parents=True)
            shutil.copy2(templates_dir / "pixel-ui-kit.css", slug_dir / "pixel-ui-kit.css")
            shutil.copy2(templates_dir / "pixel-ui-kit.js", slug_dir / "pixel-ui-kit.js")
            edits_payload = {
                "labelEdits": {
                    "0.0": {
                        "color": "#FFFFFF",
                        "alpha": 100,
                        "fontSize": 64,
                        "alignH": "center",
                        "bold": True,
                        "italic": True,
                        "underline": True,
                        "shadow": False,
                        "outline": True,
                        "outlineColor": "#B37100",
                        "outlineAlpha": 0.85,
                        "outlineWidth": 2,
                        "lineSpacing": 4,
                        "overflow": 1,
                        "gradient": 1,
                        "gradientTop": "#FEF08A",
                        "gradientTopAlpha": 100,
                        "gradientBottom": "#FFA200",
                        "gradientBottomAlpha": 100,
                    }
                },
                "imageEdits": {
                    "0.4": {
                        "color": "#FFFFFF",
                        "tintMode": "multiply",
                        "alpha": 100,
                        "fillType": 1,
                        "gradient": 1,
                        "gradientTop": "#40E4FF",
                        "gradientTopAlpha": 100,
                        "gradientBottom": "#006EE6",
                        "gradientBottomAlpha": 100,
                    },
                    "0.5": {
                        "color": "#FFFFFF",
                        "tintMode": "multiply",
                        "alpha": 100,
                        "fillType": 1,
                        "gradient": 1,
                        "gradientTop": "#FFEB4D",
                        "gradientTopAlpha": 100,
                        "gradientBottom": "#FF9200",
                        "gradientBottomAlpha": 100,
                    },
                },
            }
            (slug_dir / "ui-edits.js").write_text(
                f'window.PIXELUI_EDITS = window.PIXELUI_EDITS || {{}};\nwindow.PIXELUI_EDITS["grad-demo"] = {json.dumps(edits_payload)};\n',
                encoding="utf-8",
            )
            page_path = slug_dir / "index.html"
            page_path.write_text(
                """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <link rel="stylesheet" href="./pixel-ui-kit.css">
  <style>
    #game-canvas { position: relative; width: 1500px; height: 750px; }
    .root-view { position: absolute; left: 0; top: 0; width: 1500px; height: 750px; }
    .wb-title { position: absolute; left: 400px; top: 40px; width: 600px; height: 80px; }
    .css-grad-title {
      position: absolute; left: 400px; top: 130px; width: 600px; height: 80px;
      font-size: 56px; font-weight: 800; font-style: italic; text-transform: uppercase;
      color: #fef08a;
      background: linear-gradient(180deg, #fffbe2 0%, #e88a00 100%);
      -webkit-background-clip: text;
      background-clip: text;
      -webkit-text-fill-color: transparent;
      -webkit-text-stroke: 1.5px #4a2400;
    }
    .speed-txt {
      position: absolute; left: 400px; top: 230px; width: 650px; height: 32px;
      font-size: 25px; font-weight: 700; text-transform: uppercase; color: #f8fafc;
    }
    .speed-hl { color: #34ff82; }
    .next-txt {
      position: absolute; left: 400px; top: 280px; width: 680px; height: 32px;
      font-size: 24px; font-weight: 700; text-transform: uppercase; color: #f1f5f9; text-align: center;
    }
    .next-gems { color: #30ceff; }
    .next-sep { color: #cbd5e1; margin: 0 6px; }
    .next-speed { color: #ffbe1a; }
    .card-bg { position: absolute !important; left: 400px; top: 340px; width: 244px; height: 314px; }
    .cta-btn { position: absolute !important; left: 700px; top: 380px; width: 344px; height: 86px; }
  </style>
</head>
<body data-catalog-base="../_catalog/" data-default-mode="final" data-ui-profile="craftland" data-default-res="1500x750">
  <main class="workbench-stage">
    <div id="game-canvas" style="position:relative;width:1500px;height:750px;">
      <div class="root-view" data-ui-view="main" data-craftland-name="MainView">
        <div class="wb-title" data-craftland-name="EditedTitleTxt">CHECKPOINT 5!</div>
        <div class="css-grad-title" data-craftland-name="CssGradTitleTxt">CHECKPOINT 5!</div>
        <div class="speed-txt" data-craftland-name="SpeedUpgradeTxt">
          BASE SPEED PERMANENTLY UP: <span class="speed-hl">24 → 36 Speed/s (+12)</span>
        </div>
        <div class="next-txt" data-craftland-name="NextCheckpointTxt">
          NEXT CHECKPOINT (STAGE <span>6</span>): <span class="next-gems">+100 GEMS</span><span class="next-sep">•</span><span class="next-speed">+15 SPEED/s</span>
        </div>
        <div class="px-9slice px-9slice--hd card-bg" data-slice-id="test_sprite" data-slice-9="6,6,6,6" data-craftland-name="CardBg"></div>
        <button type="button" class="px-9slice px-9slice--hd px-btn cta-btn" data-slice-id="test_sprite" data-slice-9="6,6,6,6" data-craftland-name="KeepRunningBtn"></button>
      </div>
    </div>
  </main>
  <script src="../_catalog/catalog-data.js"></script>
  <script src="../_catalog/previews-data.js"></script>
  <script src="./ui-edits.js"></script>
  <script src="./pixel-ui-kit.js"></script>
</body>
</html>
""",
                encoding="utf-8",
            )

            plan_path = root / "plan.json"
            env = os.environ.copy()
            env["NODE_PATH"] = str(_REPO_ROOT / "node_modules")
            proc = subprocess.run(
                [
                    "node",
                    str(extractor_script),
                    "--page",
                    str(page_path),
                    "--view",
                    "main",
                    "--width",
                    "1500",
                    "--height",
                    "750",
                    "--out",
                    str(plan_path),
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=env,
                timeout=60,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=f"extract_craftland_plan.mjs failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}")
            plan = json.loads(plan_path.read_text(encoding="utf-8"))
            by_name = {ent["name"]: ent for ent in plan["entities"]}

            ed_title = by_name["EditedTitleTxt"]["text"]
            self.assertTrue(ed_title["bold"])
            self.assertTrue(ed_title["italic"])
            self.assertTrue(ed_title["underline"])
            self.assertTrue(ed_title["outline"])
            self.assertEqual(ed_title["outlineColor"], "#B37100")
            self.assertAlmostEqual(ed_title["outlineAlpha"], 0.85, places=2)
            self.assertEqual(ed_title["outlineWidth"], 2)
            self.assertEqual(ed_title["lineSpacing"], 4)
            self.assertEqual(ed_title["gradient"], 1)
            self.assertEqual(ed_title["gradientTop"], {"r": 254, "g": 240, "b": 138, "a": 1})
            self.assertEqual(ed_title["gradientBottom"], {"r": 255, "g": 162, "b": 0, "a": 1})

            css_title = by_name["CssGradTitleTxt"]["text"]
            self.assertEqual(css_title["color"], "#FFFFFF")
            self.assertTrue(css_title["bold"])
            self.assertTrue(css_title["italic"])
            self.assertTrue(css_title["outline"])
            self.assertEqual(css_title["outlineColor"], "#4A2400")
            self.assertEqual(css_title["gradient"], 1)
            self.assertEqual(css_title["gradientTop"], {"r": 255, "g": 251, "b": 226, "a": 1})
            self.assertEqual(css_title["gradientBottom"], {"r": 232, "g": 138, "b": 0, "a": 1})
            self.assertFalse(
                any(w.get("type") == "unsupported-css-gradient" and w.get("selector") == "CssGradTitleTxt" for w in plan.get("warnings") or [])
            )

            spd = by_name["SpeedUpgradeTxt"]["text"]
            self.assertEqual(spd["color"], "#F8FAFC")
            self.assertEqual(spd["value"], "BASE SPEED PERMANENTLY UP: [34FF82]24 → 36 SPEED/S (+12)[-]")

            nxt = by_name["NextCheckpointTxt"]["text"]
            self.assertEqual(nxt["color"], "#F1F5F9")
            self.assertEqual(nxt["alignment"]["h"], "center")
            self.assertEqual(
                nxt["value"],
                "NEXT CHECKPOINT (STAGE 6): [30CEFF]+100 GEMS[-] [CBD5E1]•[-] [FFBE1A]+15 SPEED/S[-]",
            )

            card = by_name["CardBg"]["image"]
            self.assertEqual(card["gradient"], 1)
            self.assertEqual(card["gradientTop"], {"r": 64, "g": 228, "b": 255, "a": 1})
            self.assertEqual(card["gradientBottom"], {"r": 0, "g": 110, "b": 230, "a": 1})

            btn = by_name["KeepRunningBtn"]["button"]
            self.assertEqual(btn["gradient"], 1)
            self.assertEqual(btn["gradientTop"], {"r": 255, "g": 235, "b": 77, "a": 1})
            self.assertEqual(btn["gradientBottom"], {"r": 255, "g": 146, "b": 0, "a": 1})

    def test_button_child_sprite_auto_hoist_and_fallback_warning(self) -> None:
        templates_dir = _SCRIPTS_DIR.parent / "templates"
        extractor_script = _SCRIPTS_DIR / "extract_craftland_plan.mjs"
        pw_dir = _REPO_ROOT / "node_modules" / "playwright"
        if not pw_dir.is_dir():
            self.skipTest("node_modules/playwright not installed")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            catalog_dir = root / "previews" / "_catalog"
            catalog_dir.mkdir(parents=True)
            Image.new("RGBA", (32, 32), (255, 255, 255, 255)).save(catalog_dir / "btn_bg.png")
            Image.new("RGBA", (32, 32), (255, 255, 255, 255)).save(catalog_dir / "icon_sprite.png")
            (catalog_dir / "catalog-data.js").write_text(
                "window.SPRITE_CATALOG = "
                + json.dumps(
                    {
                        "slices": {
                            "btn_bg": {
                                "id": "btn_bg",
                                "file": "btn_bg.png",
                                "width": 32,
                                "height": 32,
                                "slice_9": [6, 6, 6, 6],
                            },
                            "icon_sprite": {
                                "id": "icon_sprite",
                                "file": "icon_sprite.png",
                                "width": 32,
                                "height": 32,
                                "slice_9": None,
                            },
                        }
                    }
                )
                + ";\n",
                encoding="utf-8",
            )
            (catalog_dir / "previews-data.js").write_text("window.PIXEL_PREVIEWS = [];\n", encoding="utf-8")

            slug_dir = root / "previews" / "btn-hoist-demo"
            slug_dir.mkdir(parents=True)
            shutil.copy2(templates_dir / "pixel-ui-kit.css", slug_dir / "pixel-ui-kit.css")
            shutil.copy2(templates_dir / "pixel-ui-kit.js", slug_dir / "pixel-ui-kit.js")
            (slug_dir / "ui-edits.js").write_text(
                'window.PIXELUI_EDITS = window.PIXELUI_EDITS || {};\n',
                encoding="utf-8",
            )

            page_path = slug_dir / "index.html"
            page_path.write_text(
                """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <link rel="stylesheet" href="./pixel-ui-kit.css">
  <style>
    #game-canvas { position: relative; width: 1500px; height: 750px; }
    .root-view { position: absolute; left: 0; top: 0; width: 1500px; height: 750px; }
    .b-img { position: absolute; left: 40px; top: 40px; width: 64px; height: 64px; }
    .b-img > img { width: 100%; height: 100%; display: block; }
    .b-bg-lbl { position: absolute; left: 160px; top: 40px; width: 180px; height: 64px; }
    .b-bg-lbl > .bg-layer { position: absolute; inset: 0; width: 100%; height: 100%; }
    .b-bg-lbl > .lbl-layer { position: relative; z-index: 2; font-size: 24px; color: #FFFFFF; }
    .b-comp { position: absolute; left: 400px; top: 40px; width: 180px; height: 64px; }
    .b-comp > img { width: 28px; height: 28px; }
    .b-hit { position: absolute; left: 640px; top: 40px; width: 80px; height: 80px; display: flex; align-items: center; justify-content: center; }
    .b-hit > img { width: 34px; height: 34px; }
    .b-imp { position: absolute; left: 780px; top: 40px; width: 64px; height: 64px; }
    .b-imp > img { width: 100%; height: 100%; display: block; }
  </style>
</head>
<body data-catalog-base="../_catalog/" data-default-mode="final" data-ui-profile="craftland" data-default-res="1500x750">
  <main class="workbench-stage">
    <div id="game-canvas" style="position:relative;width:1500px;height:750px;">
      <div class="root-view" data-ui-view="main" data-craftland-name="MainView">
        <button type="button" class="px-btn b-img" data-craftland-name="HoistImgBtn">
          <img class="px-icon px-img-fit" data-slice-id="icon_sprite" data-craftland-name="HoistImgChild" alt="">
        </button>

        <button type="button" class="px-btn b-bg-lbl" data-craftland-name="HoistBgLabelBtn">
          <div class="px-sprite-box bg-layer" data-slice-id="btn_bg" data-craftland-name="BgChild"></div>
          <span class="lbl-layer" data-craftland-name="BtnLabelTxt">PLAY</span>
        </button>

        <button type="button" class="px-btn px-9slice px-9slice--hd b-comp" data-slice-id="btn_bg" data-slice-9="6,6,6,6" data-craftland-name="CompositeBtn">
          <img class="px-icon" data-slice-id="icon_sprite" data-craftland-name="CompositeIcon" alt="">
        </button>

        <button type="button" class="px-btn b-hit" data-craftland-name="HitAreaBtn">
          <img class="px-icon" data-slice-id="icon_sprite" data-craftland-name="SmallIcon" alt="">
        </button>

        <button type="button" class="px-btn b-imp" data-craftland-id="btn1" data-craftland-type="UIButtonEntity" data-craftland-name="ImportedBtn">
          <img class="px-icon" data-slice-id="icon_sprite" data-craftland-id="img1" data-craftland-type="UIImageEntity" data-craftland-name="ImportedChildImg" alt="">
        </button>
      </div>
    </div>
  </main>
  <script src="../_catalog/catalog-data.js"></script>
  <script src="../_catalog/previews-data.js"></script>
  <script src="./ui-edits.js"></script>
  <script src="./pixel-ui-kit.js"></script>
</body>
</html>
""",
                encoding="utf-8",
            )

            plan_path = root / "plan.json"
            env = os.environ.copy()
            env["NODE_PATH"] = str(_REPO_ROOT / "node_modules")
            proc = subprocess.run(
                [
                    "node",
                    str(extractor_script),
                    "--page",
                    str(page_path),
                    "--view",
                    "main",
                    "--width",
                    "1500",
                    "--height",
                    "750",
                    "--out",
                    str(plan_path),
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=env,
                timeout=60,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=f"extract_craftland_plan.mjs failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}")
            plan = json.loads(plan_path.read_text(encoding="utf-8"))
            entities = plan["entities"]
            by_name = {ent["name"]: ent for ent in entities}
            warnings = plan.get("warnings") or []

            def children_of(name: str) -> list[dict]:
                pid = by_name[name]["id"]
                return [e for e in entities if e.get("parentId") == pid]

            # 1. Full-bleed child <img> auto-hoisted onto UIButtonEntity
            self.assertEqual(by_name["HoistImgBtn"]["button"]["sliceId"], "icon_sprite")
            self.assertEqual(by_name["HoistImgBtn"]["button"]["fillType"], 5)
            self.assertEqual(children_of("HoistImgBtn"), [])
            self.assertNotIn("HoistImgChild", by_name)

            # 2. Full-bleed background <div> + sibling <span> auto-hoists bg and keeps label
            self.assertEqual(by_name["HoistBgLabelBtn"]["button"]["sliceId"], "btn_bg")
            bg_lbl_kids = children_of("HoistBgLabelBtn")
            self.assertEqual(len(bg_lbl_kids), 1)
            self.assertEqual(bg_lbl_kids[0]["entityType"], "UITextEntity")
            self.assertEqual(bg_lbl_kids[0]["name"], "BtnLabelTxt")
            self.assertNotIn("BgChild", by_name)

            # 3. Composite button preserves both button sprite and child image without warning
            self.assertEqual(by_name["CompositeBtn"]["button"]["sliceId"], "btn_bg")
            comp_kids = children_of("CompositeBtn")
            self.assertEqual(len(comp_kids), 1)
            self.assertEqual(comp_kids[0]["entityType"], "UIImageEntity")
            self.assertEqual(comp_kids[0]["image"]["sliceId"], "icon_sprite")

            # 4. Smaller centered icon inside larger sprite-less button is NOT hoisted and emits warning
            self.assertEqual(by_name["HitAreaBtn"]["button"]["sliceId"], "ws_t_34_m_ws_icon_square")
            hit_kids = children_of("HitAreaBtn")
            self.assertEqual(len(hit_kids), 1)
            self.assertEqual(hit_kids[0]["entityType"], "UIImageEntity")
            self.assertEqual(hit_kids[0]["image"]["sliceId"], "icon_sprite")

            # 5. Imported button with imported child is NOT hoisted
            self.assertEqual(by_name["ImportedBtn"]["button"]["sliceId"], "ws_t_34_m_ws_icon_square")
            imp_kids = children_of("ImportedBtn")
            self.assertEqual(len(imp_kids), 1)
            self.assertEqual(imp_kids[0]["sourceEntityId"], "img1")

            fallback_warn_selectors = [
                w.get("selector") for w in warnings if w.get("type") == "button-fallback-with-child-image"
            ]
            self.assertEqual(fallback_warn_selectors, ["HitAreaBtn"])

    def test_fill_type_change_preserves_absolute_position_playwright(self) -> None:
        pw_cjs_path = str(_REPO_ROOT / "node_modules" / "playwright")
        if not Path(pw_cjs_path).exists():
            self.skipTest("playwright node_modules not installed")

        templates_dir = _SCRIPTS_DIR.parent / "templates"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            slug_dir = root / "previews" / "filltype-pos-demo"
            slug_dir.mkdir(parents=True)
            shutil.copy2(templates_dir / "pixel-ui-kit.css", slug_dir / "pixel-ui-kit.css")
            shutil.copy2(templates_dir / "pixel-ui-kit.js", slug_dir / "pixel-ui-kit.js")

            (slug_dir / "ui-edits.js").write_text(
                'window.PIXELUI_EDITS = window.PIXELUI_EDITS || {};\nwindow.PIXELUI_EDITS["filltype-pos-demo"] = {};\n',
                encoding="utf-8",
            )
            page_path = slug_dir / "index.html"
            page_path.write_text(
                """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <link rel="stylesheet" href="./pixel-ui-kit.css">
  <style>
    #game-canvas { position: relative; width: 1280px; height: 720px; }
    .root-view { position: absolute; left: 0; top: 0; width: 1280px; height: 720px; }
    .dialog-panel { position: absolute; left: 120px; top: 80px; width: 640px; height: 280px; }
    .join-btn { position: absolute; right: 16px; bottom: 14px; width: 234px; height: 70px; }
    .static-badge { display: inline-block; width: 80px; height: 30px; }
  </style>
</head>
<body data-default-mode="edit" data-ui-profile="craftland" data-default-res="1280x720">
  <header class="workbench-bar">
    <div class="workbench-controls">
      <button class="wb-btn is-active" data-wb-mode="edit">Edit UI</button>
    </div>
  </header>
  <main class="workbench-stage">
    <div id="game-canvas" style="position:relative;width:1280px;height:720px;">
      <div class="root-view px-hud-layer px-cl-root is-active" data-ui-view="main" data-craftland-type="UIEmptyEntity" data-craftland-name="MainView">
        <div id="dialog-panel" class="px-9slice px-9slice--hd dialog-panel" data-slice-id="panel_bg" data-craftland-name="DialogPanel">
          <div id="static-badge" class="px-9slice px-9slice--hd static-badge" data-slice-id="panel_bg" data-craftland-name="StaticBadge">BADGE</div>
          <button type="button" id="join-btn" class="px-btn px-9slice px-9slice--hd join-btn" data-slice-id="btn_bg" data-slice-9="12,12,12,12" data-anchor-min="1,0" data-anchor-max="1,0" data-pivot="0.5,0.5" data-craftland-name="JoinBtn">JOIN</button>
        </div>
      </div>
    </div>
  </main>
  <script src="./ui-edits.js"></script>
  <script src="./pixel-ui-kit.js"></script>
</body>
</html>
""",
                encoding="utf-8",
            )

            runner = root / "run_filltype_pos.mjs"
            runner_src = r"""
import fs from 'fs';
import path from 'path';
import { createRequire } from 'module';
import { pathToFileURL } from 'url';
const require = createRequire(import.meta.url);
const { chromium } = require(__PW_PATH__);

function resolveExe() {
  const localAppData = process.env.LOCALAPPDATA || path.join(process.env.USERPROFILE || '', 'AppData', 'Local');
  const pwRoot = process.env.PLAYWRIGHT_BROWSERS_PATH || path.join(localAppData, 'ms-playwright');
  if (fs.existsSync(pwRoot)) {
    for (const d of fs.readdirSync(pwRoot).filter(x => x.startsWith('chromium-') || x.startsWith('chromium_headless_shell-')).sort().reverse()) {
      for (const rel of [path.join('chrome-win64', 'chrome.exe'), path.join('chrome-win', 'chrome.exe'), path.join('chrome-headless-shell-win64', 'chrome-headless-shell.exe'), path.join('chrome-linux', 'chrome')]) {
        const full = path.join(pwRoot, d, rel);
        if (fs.existsSync(full)) return full;
      }
    }
  }
  for (const sys of ['C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe', 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe']) {
    if (fs.existsSync(sys)) return sys;
  }
  return undefined;
}

const pagePath = process.argv[2];
const exePath = resolveExe();
const browser = await chromium.launch({ headless: true, ...(exePath ? { executablePath: exePath } : {}) });
const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } });
const errors = [];
page.on('pageerror', err => errors.push(String(err)));
await page.goto(pathToFileURL(pagePath).href, { waitUntil: 'load' });
await page.waitForTimeout(150);

await page.locator('#join-btn').click();
await page.waitForTimeout(100);

const res = await page.evaluate(() => {
  const dialog = document.getElementById('dialog-panel');
  const joinBtn = document.getElementById('join-btn');
  const staticBadge = document.getElementById('static-badge');
  const snap = (el) => {
    const r = el.getBoundingClientRect();
    return {
      position: getComputedStyle(el).position,
      left: r.left,
      top: r.top,
      width: r.width,
      height: r.height,
    };
  };

  const initial = snap(joinBtn);
  const select = document.querySelector('[data-img-field="fillType"]');
  if (!select) throw new Error('Missing [data-img-field="fillType"] control');

  const fillTypeSnapshots = {};
  for (const val of ['0', '2', '3', '5', '1']) {
    select.value = val;
    select.dispatchEvent(new Event('change', { bubbles: true }));
    fillTypeSnapshots[val] = snap(joinBtn);
  }

  dialog.classList.add('px-has-grad', 'px-tint-multiply');
  const withParentEffects = snap(joinBtn);

  const staticBadge9Grid = getComputedStyle(staticBadge).position;
  staticBadge.classList.add('px-img-simple');
  const staticBadgeSimple = getComputedStyle(staticBadge).position;

  return {
    initial,
    fillTypeSnapshots,
    withParentEffects,
    staticBadge9Grid,
    staticBadgeSimple,
  };
});

await browser.close();
console.log(JSON.stringify({ errors, res }));
""".replace("__PW_PATH__", json.dumps(pw_cjs_path))
            runner.write_text(runner_src, encoding="utf-8")

            env = dict(os.environ)
            env["NODE_PATH"] = str(_REPO_ROOT / "node_modules")
            proc = subprocess.run(
                ["node", str(runner), str(page_path)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=env,
                timeout=60,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=f"Playwright runner failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}")
            data = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertEqual(data["errors"], [], msg=f"Page errors: {data['errors']}")

            r = data["res"]
            initial = r["initial"]
            self.assertEqual(initial["position"], "absolute")

            for ft, snap in r["fillTypeSnapshots"].items():
                self.assertEqual(snap["position"], "absolute", msg=f"fillType={ft} changed position")
                for key in ("left", "top", "width", "height"):
                    self.assertAlmostEqual(snap[key], initial[key], delta=0.5, msg=f"fillType={ft} shifted {key}")

            with_effects = r["withParentEffects"]
            self.assertEqual(with_effects["position"], "absolute")
            for key in ("left", "top", "width", "height"):
                self.assertAlmostEqual(with_effects[key], initial[key], delta=0.5, msg=f"parent grad/tint shifted {key}")

            self.assertEqual(r["staticBadge9Grid"], "relative")
            self.assertEqual(r["staticBadgeSimple"], "relative")

    def test_hierarchy_tree_lists_every_canvas_widget_and_follows_dom(self) -> None:
        pw_cjs_path = str(_REPO_ROOT / "node_modules" / "playwright")
        if not Path(pw_cjs_path).exists():
            self.skipTest("playwright node_modules not installed")

        templates_dir = _SCRIPTS_DIR.parent / "templates"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("pixel-ui-kit.css", "pixel-ui-kit.js"):
                shutil.copy2(templates_dir / name, root / name)
            page_path = root / "index.html"
            page_path.write_text(
                """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <link rel="stylesheet" href="./pixel-ui-kit.css">
  <style>.namebar { background: rgba(5, 11, 20, 0.88); } .dot { display: inline-block; width: 8px; height: 8px; background: red; }</style>
</head>
<body data-default-mode="edit" data-ui-profile="craftland">
  <header class="workbench-bar"><div class="workbench-controls"></div></header>
  <main class="workbench-stage">
    <div id="game-canvas">
      <div class="is-active" data-ui-view="main">
        <div class="namebar"><span>Title</span></div>
        <i class="dot"></i>
        <div class="layout-only"><span>Layout child</span></div>
      </div>
    </div>
  </main>
  <script src="./pixel-ui-kit.js"></script>
</body>
</html>
""",
                encoding="utf-8",
            )
            runner = root / "run_tree.cjs"
            runner.write_text(
                r"""
const fs = require('fs');
const { pathToFileURL } = require('url');
const { chromium } = require(process.argv[2]);
(async () => {
  const sys = [
    'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
    'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
  ].find(p => fs.existsSync(p));
  const browser = await chromium.launch({ headless: true, ...(sys ? { executablePath: sys } : {}) });
  const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } });
  await page.goto(pathToFileURL(process.argv[3]).href, { waitUntil: 'load' });
  await page.waitForSelector('#wb-hierarchy-tree .wb-tree-node', { state: 'attached' });
  const readRows = () => page.$$eval('#wb-hierarchy-tree .wb-tree-node', els =>
    els.map(e => [e.querySelector('.wb-tree-label').textContent, parseInt(e.style.paddingLeft, 10)])
  );
  const initial = await readRows();
  await page.evaluate(() => {
    document.querySelector('.layout-only').innerHTML = '<span>Swapped A</span><span>Swapped B</span>';
  });
  await page.waitForTimeout(300);
  const swapped = await readRows();
  await browser.close();
  console.log(JSON.stringify({ initial, swapped }));
})().catch(err => { console.error(err); process.exit(1); });
""",
                encoding="utf-8",
            )
            proc = subprocess.run(
                ["node", str(runner), pw_cjs_path, str(page_path)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=60,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            res = json.loads(proc.stdout)
            head = [["View: main", 6], [".namebar", 18], ["Title", 30], [".dot", 18], [".layout-only", 18]]
            self.assertEqual(res["initial"], head + [["Layout child", 30]])
            self.assertEqual(res["swapped"], head + [["Swapped A", 30], ["Swapped B", 30]])


if __name__ == "__main__":
    unittest.main()
