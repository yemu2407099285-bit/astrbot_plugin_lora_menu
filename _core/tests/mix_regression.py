"""Run with python _core/tests/mix_regression.py. No external catalog or model needed."""
from pathlib import Path
import random
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import prompt_craft_hub as hub


class MixTests(unittest.TestCase):
    def test_scene_consistency(self):
        guard = hub._mx_scene_consistency_guard
        self.assertEqual(guard(["sunlight", "blue sky", "lamp"], "bedroom, night"), ["lamp"])
        self.assertEqual(guard(["outdoors", "day", "office", "night"]), ["outdoors", "day"])

    def test_camera_and_omissions(self):
        res = dict(slots={"comp": {"text": "from above, fisheye, rim light"}},
                   omitted=[], match={"details": {}})
        fixed = {"pose": {"text": "from_below"}}
        hub._mx_enhance_comp_slot(res, ["comp"], fixed, random.Random(1), set(), rating="safe")
        text = res["slots"]["comp"]["text"]
        self.assertIn("rim light", text)
        self.assertNotIn("from above", text)
        self.assertNotIn("fisheye", text)
        self.assertEqual(text, res["match"]["details"]["comp"]["text"])
        res = dict(slots={}, omitted=["comp"], notes=["按防崩坏规则留空：构图"])
        hub._mx_enhance_comp_slot(res, ["comp"], fixed, random.Random(1), set(), rating="safe")
        self.assertIn("comp", res["slots"])
        self.assertFalse(res["omitted"])
        self.assertFalse(res["notes"])
        self.assertFalse(hub._mx_enhance_comp_slot(res, ["comp"], res["slots"], random.Random(2), set()))

    def test_history_and_public_fields(self):
        slots = {
            "comp": dict(source="anima_stable", id="local", rating="safe"),
            "pose": dict(source="qtc", id="demo/a", rating="safe", topic="demo", _fp="fp", _cycle=1),
        }
        result = hub._mx_release(dict(slots=slots, _keep_priv_orig=True))
        self.assertNotIn("_keep_priv_orig", result)
        self.assertNotIn("_fp", result["slots"]["pose"])
        with tempfile.TemporaryDirectory() as tmp, patch.object(hub, "_PLUGIN_DATA_DIR", Path(tmp)):
            hub._mx_commit_selected(slots)
            with hub._mix_db() as db:
                self.assertEqual(db.execute("SELECT slot, uid FROM hits").fetchall(), [("pose", "demo/a")])

    def test_grade_boundaries(self):
        for score in (24, 54, 79):
            with patch.object(hub, "_grade_evidence", side_effect=[score, 5]):
                self.assertEqual(hub._grade_raw("text", "title"), score)


if __name__ == "__main__":
    unittest.main()
