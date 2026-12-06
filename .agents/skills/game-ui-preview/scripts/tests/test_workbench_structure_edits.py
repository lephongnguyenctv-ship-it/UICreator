#!/usr/bin/env python3
"""Unit tests for Workbench structureOps & nameEdits persistence in slice_sprites.py."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

_SCRIPTS_DIR = Path(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import slice_sprites as ss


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


if __name__ == "__main__":
    unittest.main()
