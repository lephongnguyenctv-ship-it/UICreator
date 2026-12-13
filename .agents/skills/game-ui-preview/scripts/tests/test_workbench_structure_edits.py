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


if __name__ == "__main__":
    unittest.main()
