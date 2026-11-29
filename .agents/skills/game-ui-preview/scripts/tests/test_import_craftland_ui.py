#!/usr/bin/env python3
"""Unit tests for import_craftland_ui.py (.ui -> UICreator HTML converter)."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

from PIL import Image

_SCRIPTS_DIR = Path(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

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


if __name__ == "__main__":
    unittest.main()
