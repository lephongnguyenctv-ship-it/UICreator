#!/usr/bin/env python3
"""Unit tests for import_craftland_ui.py (.ui -> UICreator HTML converter)."""

from __future__ import annotations

import http.server
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest

from PIL import Image

_SCRIPTS_DIR = Path(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import export_craftland_ui as exp
import import_craftland_ui as imp


class ImportCraftlandUiTests(unittest.TestCase):
    def test_parse_craftland_ui_with_trailing_fe_comment_and_bom(self) -> None:
        raw = '\ufeff{"_tag": {"type": "UIRootEntity"}, "_entityId": "root1", "children": []}\n//"{FE:{"v":"1.19","c":{"FF":5001},"s":100}\n'
        parsed = imp.parse_craftland_ui_text(raw)
        self.assertEqual(parsed["_tag"]["type"], "UIRootEntity")
        self.assertEqual(parsed["_entityId"], "root1")

    def test_rect_transform_point_and_stretch_anchors(self) -> None:
        # Center point anchor
        styles, meta = imp.compute_rect_transform_css(
            {
                "anchorMin": {"x": 0.5, "y": 0.5},
                "anchorMax": {"x": 0.5, "y": 0.5},
                "pivot": {"x": 0.5, "y": 0.5},
                "anchoredPosition": {"x": 20, "y": -10},
                "sizeDelta": {"x": 200, "y": 48},
                "rotate": 0,
            }
        )
        self.assertEqual(styles["position"], "absolute")
        self.assertEqual(styles["left"], "calc(50% - 80px)")
        self.assertEqual(styles["bottom"], "calc(50% - 34px)")
        self.assertEqual(styles["width"], "200px")
        self.assertEqual(styles["height"], "48px")
        self.assertEqual(meta["anchorMin"], "0.5,0.5")

        # Full-bleed stretch anchor with negative sizeDelta (e.g. BossInfo HealthAmount)
        s_stretch, _ = imp.compute_rect_transform_css(
            {
                "anchorMin": {"x": 0, "y": 0},
                "anchorMax": {"x": 1, "y": 1},
                "pivot": {"x": 0.5, "y": 0.5},
                "anchoredPosition": {"x": 0, "y": 0},
                "sizeDelta": {"x": -10, "y": -6},
                "rotate": 0,
            }
        )
        self.assertEqual(s_stretch["left"], "5px")
        self.assertEqual(s_stretch["right"], "5px")
        self.assertEqual(s_stretch["bottom"], "3px")
        self.assertEqual(s_stretch["top"], "3px")
        self.assertNotIn("width", s_stretch)
        self.assertNotIn("height", s_stretch)

        # Flow layout child omits left/bottom/top/right
        s_flow, _ = imp.compute_rect_transform_css(
            {"sizeDelta": {"x": 98, "y": 80}, "rotate": 0},
            in_flow_layout=True,
        )
        self.assertEqual(s_flow["position"], "relative")
        self.assertEqual(s_flow["width"], "98px")
        self.assertEqual(s_flow["height"], "80px")
        self.assertNotIn("left", s_flow)

    def test_identity_white_gradient_suppression(self) -> None:
        white = {"r": 255, "g": 255, "b": 255, "a": 1}
        dark = {"r": 26, "g": 31, "b": 42, "a": 1}
        self.assertTrue(imp.is_identity_white_gradient(0, dark, dark))
        self.assertTrue(imp.is_identity_white_gradient(1, white, white))
        self.assertFalse(imp.is_identity_white_gradient(1, white, dark))

    def test_texture_resolution_file_id_beats_stale_path_and_lib_resolves(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            proj = root / "ExternalProj"
            png_dir = proj / "Assets" / "Sprites" / "Moved"
            png_dir.mkdir(parents=True)
            png_path = png_dir / "Frame.png"
            Image.new("RGBA", (32, 32), (255, 255, 255, 255)).save(png_path)
            (png_dir / "Frame.png.meta").write_text(
                json.dumps(
                    {
                        "fileId": "fid-moved-123",
                        "borderTop": 6,
                        "borderRight": 7,
                        "borderBottom": 8,
                        "borderLeft": 9,
                    }
                ),
                encoding="utf-8",
            )

            out_root = root / "previews"
            cat_dir = out_root / "_catalog"
            ws_root = root / "UICreatorWS"
            ws_root.mkdir(parents=True)

            resolver = imp.CraftlandTextureResolver(
                catalog_dir=cat_dir,
                workspace_root=ws_root,
                source_project_root=proj,
            )

            # Stale filePath pointing to old directory, authoritative fileId matches moved sprite
            res = resolver.resolve({"fileId": "fid-moved-123", "filePath": "Assets\\Sprites\\Old\\WrongName.png"})
            self.assertIsNotNone(res)
            assert res is not None
            self.assertEqual(res.slice_9, [6, 7, 8, 9])
            self.assertEqual(res.file_id, "fid-moved-123")
            copied = cat_dir / resolver.slices[res.slice_id]["file"]
            self.assertTrue(copied.is_file())

            # Built-in lib:// WorkshopIconLibrary
            lib_res = resolver.resolve(
                {
                    "fileId": "b063b0439839b3d97a8fd2aa6a57ef8b",
                    "filePath": "lib://fftextures/WorkshopIconLibrary/T_34_M_WS_ICON_SQUARE.png",
                }
            )
            self.assertIsNotNone(lib_res)
            assert lib_res is not None
            self.assertEqual(lib_res.slice_id, "ws_t_34_m_ws_icon_square")

    def test_compile_widgets_fill_types_inactive_and_passthrough(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            proj = root / "Proj"
            spr = proj / "Assets" / "Sprites"
            spr.mkdir(parents=True)

            # Zero-border PNG + bordered PNG
            Image.new("RGBA", (32, 32), (255, 255, 255, 255)).save(spr / "ZeroBorder.png")
            (spr / "ZeroBorder.png.meta").write_text(json.dumps({"fileId": "fid-zero"}), encoding="utf-8")

            Image.new("RGBA", (32, 32), (255, 255, 255, 255)).save(spr / "SlicedBox.png")
            (spr / "SlicedBox.png.meta").write_text(
                json.dumps({"fileId": "fid-s9", "borderTop": 4, "borderRight": 4, "borderBottom": 4, "borderLeft": 4}),
                encoding="utf-8",
            )

            resolver = imp.CraftlandTextureResolver(
                catalog_dir=root / "cat",
                workspace_root=root / "ws",
                source_project_root=proj,
            )

            ui_doc = {
                "_tag": {"type": "UIRootEntity"},
                "_entityId": "root0",
                "_entityName": "TestHUD",
                "propsData": {"transform": {"sizeDelta": {"x": 1500, "y": 750}}},
                "children": [
                    {
                        "_tag": {"type": "UIImageEntity"},
                        "_entityId": "imgZero",
                        "_entityName": "ZeroImg",
                        "propsData": {
                            "activeSelf": True,
                            "transform": {"sizeDelta": {"x": 100, "y": 40}},
                            "image": {
                                "source": {"fileId": "fid-zero", "filePath": "Assets/Sprites/ZeroBorder.png"},
                                "fillType": 1,
                                "slicedBorder": {"top": 0, "right": 0, "bottom": 0, "left": 0},
                                "gradient": 1,
                                "gradientTop": {"r": 255, "g": 255, "b": 255, "a": 1},
                                "gradientBottom": {"r": 255, "g": 255, "b": 255, "a": 1},
                            },
                        },
                        "children": [],
                    },
                    {
                        "_tag": {"type": "UIImageEntity"},
                        "_entityId": "imgGrad",
                        "_entityName": "GradPanel",
                        "propsData": {
                            "activeSelf": False,
                            "transform": {"sizeDelta": {"x": 200, "y": 80}},
                            "image": {
                                "source": {"fileId": "fid-s9", "filePath": "Assets/Sprites/SlicedBox.png"},
                                "fillType": 1,
                                "gradient": 1,
                                "gradientTop": {"r": 71, "g": 86, "b": 110, "a": 1},
                                "gradientBottom": {"r": 26, "g": 31, "b": 42, "a": 1},
                            },
                        },
                        "children": [],
                    },
                    {
                        "_tag": {"type": "UIScrollViewEntity"},
                        "_entityId": "sv1",
                        "_entityName": "ScrollView",
                        "propsData": {
                            "activeSelf": True,
                            "transform": {"sizeDelta": {"x": 400, "y": 300}},
                            "panel": {"enableBackground": True, "bgColor": {"r": 0, "g": 0, "b": 0, "a": 0.4}, "clippingType": 2},
                            "scrollView": {"direction": 1, "restrict": True, "momentumAmount": 35},
                        },
                        "children": [
                            {
                                "_tag": {"type": "UILayoutEntityV2"},
                                "_entityId": "lay1",
                                "_entityName": "Grid",
                                "propsData": {
                                    "activeSelf": True,
                                    "transform": {"sizeDelta": {"x": 380, "y": 280}},
                                    "layout": {
                                        "enable": True,
                                        "type": "grid",
                                        "offset": {"up": 4, "down": 4, "left": 6, "right": 6},
                                        "space": {"x": 8, "y": 10},
                                        "size": {"x": 90, "y": 90},
                                        "constraint": 2,
                                        "fixedColumnCount": 3,
                                    },
                                },
                                "children": [
                                    {
                                        "_tag": {"type": "UITextEntity"},
                                        "_entityId": "txt1",
                                        "_entityName": "CellLabel",
                                        "propsData": {
                                            "activeSelf": True,
                                            "transform": {"sizeDelta": {"x": 90, "y": 30}},
                                            "text": {"value": "Item 1", "fontSize": 24, "color": "#FFFFFF"},
                                        },
                                        "children": [],
                                    }
                                ],
                            }
                        ],
                    },
                ],
            }

            html_doc, cw, ch, stats = imp.compile_ui_tree_to_html(
                ui_doc,
                resolver,
                title="Test HUD",
                slug="test-hud",
                source_label="TestHUD.ui",
                catalog_rel="../_catalog/",
            )

            self.assertEqual((cw, ch), (1500, 750))
            self.assertEqual(stats.inactive_count, 1)
            self.assertEqual(len(stats.unsupported_widgets), 2)

            # Zero-border fillType 1 uses px-img-simple visually + data-fill-type="1" + suppresses white gradient
            self.assertIn('data-craftland-name="ZeroImg"', html_doc)
            self.assertIn('px-9slice px-9slice--hd px-img-simple', html_doc)
            self.assertIn('data-fill-type="1"', html_doc)

            # Inactive colored-gradient panel keeps px-cl-inactive + emits px-grad-overlay
            self.assertIn('px-cl-inactive', html_doc)
            self.assertIn('data-craftland-active="false"', html_doc)
            self.assertIn('<div class="px-grad-overlay" aria-hidden="true"></div>', html_doc)

            # Unsupported ScrollView & LayoutV2 carry passthrough attributes
            self.assertIn('data-craftland-unsupported="true"', html_doc)
            self.assertIn('data-craftland-type="UIScrollViewEntity"', html_doc)
            self.assertIn('&quot;scrollView.direction&quot;:1', html_doc)
            self.assertIn('data-craftland-type="UILayoutEntityV2"', html_doc)
            self.assertIn('grid-template-columns: repeat(3, 90px)', html_doc)

    def test_discover_local_ui_files_scans_assets_and_prunes_heavy_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td) / "GameProj"
            (proj / "Assets" / "HUDs" / "Nested").mkdir(parents=True)
            (proj / "Library" / "Cache").mkdir(parents=True)
            (proj / "node_modules" / "pkg").mkdir(parents=True)
            (proj / "Temp").mkdir(parents=True)
            (proj / "main.gproj").write_text("{}", encoding="utf-8")

            ui_a = proj / "Assets" / "HUDs" / "Backpack.ui"
            ui_b = proj / "Assets" / "HUDs" / "Nested" / "BossInfo.ui"
            ui_a.write_text("{}", encoding="utf-8")
            ui_b.write_text("{}", encoding="utf-8")
            (proj / "Library" / "Cache" / "Ignored.ui").write_text("{}", encoding="utf-8")
            (proj / "node_modules" / "pkg" / "Ignored2.ui").write_text("{}", encoding="utf-8")
            (proj / "Temp" / "Ignored3.ui").write_text("{}", encoding="utf-8")
            (proj / "Assets" / "node_modules").mkdir(parents=True)
            (proj / "Assets" / "node_modules" / "Ignored4.ui").write_text("{}", encoding="utf-8")

            found = imp.discover_local_ui_files(proj)
            self.assertEqual(found, sorted([ui_a.resolve(), ui_b.resolve()], key=lambda p: p.as_posix().lower()))

    def test_build_local_ui_items_in_workspace_and_external(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ws = root / "Workspace"
            (ws / "Assets" / "HUDs").mkdir(parents=True)
            ws_ui = ws / "Assets" / "HUDs" / "LocalHud.ui"
            ws_ui.write_text("{}", encoding="utf-8")

            ext = root / "ExternalGame"
            (ext / "Assets" / "HUDs").mkdir(parents=True)
            (ext / "main.gproj").write_text("{}", encoding="utf-8")
            ext_ui = ext / "Assets" / "HUDs" / "BossInfo.ui"
            ext_ui.write_text("{}", encoding="utf-8")

            ws_items = imp.build_local_ui_items([ws_ui], workspace_root=ws)
            self.assertEqual(len(ws_items), 1)
            self.assertEqual(ws_items[0]["path"], "Assets/HUDs/LocalHud.ui")
            self.assertEqual(ws_items[0]["displayPath"], "Assets/HUDs/LocalHud.ui")
            self.assertEqual(ws_items[0]["suggestedSlug"], "local-hud")

            ext_items = imp.build_local_ui_items([ext_ui], workspace_root=ws)
            self.assertEqual(len(ext_items), 1)
            self.assertEqual(ext_items[0]["path"], ext_ui.resolve().as_posix())
            self.assertEqual(ext_items[0]["displayPath"], "Assets/HUDs/BossInfo.ui")
            self.assertEqual(ext_items[0]["suggestedSlug"], "boss-info")

    def test_mcp_client_normalize_keepalive_and_reconnect(self) -> None:
        self.assertEqual(
            exp._normalize_mcp_url("http://localhost:9001/mcp?x=1"),
            "http://127.0.0.1:9001/mcp?x=1",
        )
        self.assertEqual(
            exp._normalize_mcp_url("http://127.0.0.1:9001/mcp"),
            "http://127.0.0.1:9001/mcp",
        )

        seen_ports: list[int] = []
        drop_next_tools_call = {"value": False}

        class MockMcpHandler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: object) -> None:
                return

            def do_POST(self) -> None:
                seen_ports.append(self.client_address[1])
                length = int(self.headers.get("Content-Length", "0") or 0)
                body = self.rfile.read(length) if length > 0 else b"{}"
                msg = json.loads(body.decode("utf-8"))
                method = msg.get("method")
                if method == "notifications/initialized":
                    self.send_response(204)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if method == "tools/call" and drop_next_tools_call["value"]:
                    drop_next_tools_call["value"] = False
                    self.close_connection = True
                    self.connection.close()
                    return
                resp_payload = {"jsonrpc": "2.0", "id": msg.get("id"), "result": {"ok": True, "method": method}}
                if method == "tools/call":
                    resp_payload["result"] = {"structuredContent": {"echo": msg["params"]["arguments"]}}
                encoded = json.dumps(resp_payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Mcp-Session-Id", "test-session")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), MockMcpHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            port = server.server_address[1]
            client = exp.CraftlandMcpClient(f"http://localhost:{port}/mcp")
            self.assertEqual(client.url, f"http://127.0.0.1:{port}/mcp")
            client.initialize()
            res1 = client.call_tool("ping", {"n": 1})
            self.assertEqual(res1, {"echo": {"n": 1}})
            # Keep-alive: initialize + notifications/initialized + ping all share 1 TCP source port
            self.assertEqual(len(set(seen_ports)), 1)

            # Simulate server closing idle keep-alive socket before next call; client should reconnect once
            drop_next_tools_call["value"] = True
            res2 = client.call_tool("ping", {"n": 2})
            self.assertEqual(res2, {"echo": {"n": 2}})
            self.assertEqual(len(set(seen_ports)), 2)
            client.close()
        finally:
            server.shutdown()
            server.server_close()

    def test_run_import_pipeline_skips_asset_list_with_preloaded_items(self) -> None:
        calls: list[str] = []
        sample_ui = json.dumps(
            {
                "_tag": {"type": "UIRootEntity"},
                "_entityId": "root1",
                "_entityName": "TestPanel",
                "propsData": {"transform": {"sizeDelta": {"x": 1500, "y": 750}}},
                "children": [],
            }
        )

        class MockImportMcpHandler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: object) -> None:
                return

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0") or 0)
                msg = json.loads((self.rfile.read(length) if length > 0 else b"{}").decode("utf-8"))
                method = msg.get("method")
                if method == "notifications/initialized":
                    self.send_response(204)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if method == "initialize":
                    payload = {"jsonrpc": "2.0", "id": msg.get("id"), "result": {"protocolVersion": "2025-03-26"}}
                elif method == "tools/call":
                    tool_name = msg["params"]["name"]
                    calls.append(tool_name)
                    if tool_name == "asset-list":
                        raise AssertionError("asset-list should not be called when preloaded_mcp_items is supplied")
                    if tool_name == "read-raw-asset":
                        payload = {
                            "jsonrpc": "2.0",
                            "id": msg.get("id"),
                            "result": {"content": [{"type": "text", "text": sample_ui}]},
                        }
                    else:
                        payload = {"jsonrpc": "2.0", "id": msg.get("id"), "result": {"structuredContent": {}}}
                else:
                    payload = {"jsonrpc": "2.0", "id": msg.get("id"), "result": {}}

                encoded = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), MockImportMcpHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            port = server.server_address[1]
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                out_root = root / "previews"
                cat_dir = out_root / "_catalog"
                res = imp.run_import_pipeline(
                    mcp_url=f"http://127.0.0.1:{port}/mcp",
                    mcp_assets=["Assets/HUDs/TestPanel.ui"],
                    preloaded_mcp_items=[
                        {
                            "id": "uid-test-1",
                            "name": "TestPanel.ui",
                            "path": "Assets/HUDs/TestPanel.ui",
                            "suggestedSlug": "test-panel",
                        }
                    ],
                    out_root=out_root,
                    catalog_dir=cat_dir,
                    workspace_root=root,
                )
                self.assertTrue(res["ok"])
                self.assertEqual(res["totalImported"], 1)
                self.assertEqual(calls, ["read-raw-asset"])
                self.assertTrue((out_root / "test-panel" / "index.html").is_file())
        finally:
            server.shutdown()
            server.server_close()

    def test_normalize_hex_and_component_alpha_fallback(self) -> None:
        self.assertEqual(imp._normalize_hex("#5a3a22ff"), "#5A3A22")
        self.assertEqual(imp._normalize_hex("#abc"), "#AABBCC")
        self.assertEqual(imp._normalize_hex({"r": 90, "g": 58, "b": 34}), "#5A3A22")

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            resolver = imp.CraftlandTextureResolver(
                catalog_dir=root / "cat",
                workspace_root=root / "ws",
            )
            ui_doc = {
                "_tag": {"type": "UIRootEntity"},
                "_entityId": "root0",
                "_entityName": "AlphaTest",
                "propsData": {"transform": {"sizeDelta": {"x": 1500, "y": 750}}},
                "children": [
                    {
                        "_tag": {"type": "UIImageEntity"},
                        "_entityId": "img1",
                        "_entityName": "CompAlphaImg",
                        "propsData": {
                            "transform": {"sizeDelta": {"x": 100, "y": 50}},
                            "image": {
                                "alpha": 50,
                                "color": "#5a3a22ff",
                            },
                        },
                        "children": [],
                    }
                ],
            }
            html_doc, _, _, _ = imp.compile_ui_tree_to_html(
                ui_doc,
                resolver,
                title="Alpha Test",
                slug="alpha-test",
                source_label="AlphaTest.ui",
                catalog_rel="../_catalog/",
            )
            self.assertIn("opacity: 0.5", html_doc)
            self.assertIn('data-tint="#5A3A22"', html_doc)

    def test_register_png_inside_catalog_and_batch_duplicate_slugs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cat_dir = root / "previews" / "_catalog"
            ws_icon = cat_dir / "imported" / "workshop" / "SampleIcon.png"
            ws_icon.parent.mkdir(parents=True)
            Image.new("RGBA", (32, 32), (255, 0, 0, 255)).save(ws_icon)

            resolver = imp.CraftlandTextureResolver(catalog_dir=cat_dir, workspace_root=root)
            resolved = resolver._register_png(
                ws_icon,
                craftland_asset_path="lib://fftextures/WorkshopIconLibrary/SampleIcon.png",
                file_id="fid-ws-1",
                meta_slice_9=None,
                is_workshop=True,
            )
            self.assertIsNotNone(resolved)
            rec = resolver.manifest["slices"][resolved.slice_id]
            self.assertEqual(rec["file"], "imported/workshop/SampleIcon.png")

            # Batch import two .ui files with identical basenames in different subdirectories
            ui_a = root / "Assets" / "Shop" / "Main.ui"
            ui_b = root / "Assets" / "Inventory" / "Main.ui"
            ui_a.parent.mkdir(parents=True)
            ui_b.parent.mkdir(parents=True)
            doc = json.dumps(
                {
                    "_tag": {"type": "UIRootEntity"},
                    "_entityId": "r1",
                    "_entityName": "Main",
                    "propsData": {"transform": {"sizeDelta": {"x": 1500, "y": 750}}},
                    "children": [],
                }
            )
            ui_a.write_text(doc, encoding="utf-8")
            ui_b.write_text(doc, encoding="utf-8")
            out_root = root / "previews"
            batch_res = imp.run_import_pipeline(
                local_ui_paths=[ui_a, ui_b],
                out_root=out_root,
                catalog_dir=cat_dir,
                workspace_root=root,
                overwrite=True,
            )
            self.assertTrue(batch_res["ok"])
            slugs = [r["slug"] for r in batch_res["imported"]]
            self.assertEqual(len(set(slugs)), 2, msg=f"Duplicate slugs collided: {slugs}")
            for s in slugs:
                self.assertTrue((out_root / s / "index.html").is_file())


if __name__ == "__main__":
    unittest.main()
