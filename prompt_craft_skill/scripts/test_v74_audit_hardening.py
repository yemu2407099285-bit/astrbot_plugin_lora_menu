#!/usr/bin/env python3
"""Unit tests for v11.0 10-subagent audit hardening (one-shot reverse-engineering & pipeline guards)."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import batch_deliver as bd
import deliver_prompt as dp
import frustum_preview as fp
import ignite_roll as ir
import lint as lint_mod


def _base_swap_draft(**overrides):
    draft = {
        "width": 960,
        "height": 1440,
        "bbox_coord_space": "abs",
        "bbox_format": "xyxy",
        "summary": {
            "meta": ["sunlit garden close-up", "dappled hat light"],
            "canvas": "collage",
            "caption": "Close-up sunlit garden frame with crisp shadow cutoff across brow and cheek.",
        },
        "items": [
            {
                "label": "character",
                "bbox": [240, 240, 720, 1280],
                "caption": (
                    "Slender teenage proportions, three-quarter view facing viewer's right, "
                    "right arm (viewer's left) resting on the wooden rail; left arm (viewer's right) holding a straw hat, "
                    "boots planted firmly on dry stone paving, crisp shadow edge across cheek and sleeve."
                ),
            }
        ],
    }
    draft.update(overrides)
    return draft


class TestAuditHardening(unittest.TestCase):
    def test_lint_multi_char_in_one_bbox_warns(self):
        d = _base_swap_draft()
        d["items"][0]["caption"] = (
            "Group of three distinct girls with slender teenage proportions, facing viewer's right, "
            "right arm (viewer's left) raised, left arm (viewer's right) resting on bench, boots on dry stone paving."
        )
        rows = lint_mod.lint(d, mode="spatial", intents={"swap"})
        msgs = [m for g, sev, m, _ in rows if g == 14 and sev == lint_mod.WARN]
        self.assertTrue(any("≥3 名不同角色" in m for m in msgs), f"Expected multi-char WARN, got {msgs}")

    def test_lint_style_hijack_on_swap_warns(self):
        d = _base_swap_draft()
        d["summary"]["caption"] = "2D cel-shaded Japanese game key visual close-up with crisp shadow cutoff."
        rows = lint_mod.lint(d, mode="spatial", intents={"swap"})
        msgs = [m for g, sev, m, _ in rows if g == 14 and sev == lint_mod.FAIL]
        self.assertTrue(any("劫持词" in m for m in msgs), f"Expected style-hijack FAIL, got {msgs}")
        rows_keep = lint_mod.lint(d, mode="spatial", intents={"swap", "keep_style"})
        msgs_keep = [m for g, sev, m, _ in rows_keep if g == 14 and sev == lint_mod.FAIL and "劫持词" in m]
        self.assertEqual(msgs_keep, [], f"Expected keep_style to exempt style-hijack FAIL, got {msgs_keep}")

    def test_lint_weak_halo_under_backlight_warns(self):
        d = _base_swap_draft()
        d["summary"]["caption"] = "Strong backlight overexposed sky behind the courtyard with crisp rim light."
        d["items"][0]["caption"] += " A faint halo floats above her head."
        rows = lint_mod.lint(d, mode="spatial", intents={"swap"})
        msgs = [m for g, sev, m, _ in rows if g == 14 and sev == lint_mod.WARN]
        self.assertTrue(any("subtle/faint" in m for m in msgs), f"Expected weak-halo WARN, got {msgs}")

    def test_lint_missing_light_cutoff_warns_on_closeup_swap(self):
        d = _base_swap_draft()
        d["summary"]["canvas"] = "single"
        d["summary"]["caption"] = "Close-up garden scene in bright afternoon daylight."
        d["items"][0]["caption"] = (
            "Slender teenage proportions, three-quarter view facing viewer's right, "
            "right arm (viewer's left) resting on the wooden rail; left arm (viewer's right) holding a straw hat, "
            "boots planted firmly on dry stone paving."
        )
        rows = lint_mod.lint(d, mode="spatial", intents={"swap"})
        msgs = [m for g, sev, m, _ in rows if g == 14 and sev == lint_mod.WARN]
        self.assertTrue(any("明暗截止线" in m for m in msgs), f"Expected light-cutoff WARN, got {msgs}")

    def test_lint_missing_fg_hand_direction_warns(self):
        d = _base_swap_draft()
        d["summary"]["caption"] = "Close-up POV shot with foreground hands gripping a collar and crisp shadow edge."
        rows = lint_mod.lint(d, mode="spatial", intents={"swap"})
        msgs = [m for g, sev, m, _ in rows if g == 14 and sev == lint_mod.WARN]
        self.assertTrue(any("前景手部缺少画边切入方向" in m for m in msgs), f"Expected fg-hand WARN, got {msgs}")

    def test_deliver_prompt_rejects_bool_png_bytes(self):
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            img = td_p / "3d.png"
            img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 64)
            fj = td_p / "layout.json"
            fj.write_text(
                json.dumps(
                    {
                        "generator": "frustum_preview.py",
                        "rendered_png": str(img),
                        "rendered_png_bytes": True,
                        "moss_draft_skeleton": {"items": []},
                    }
                ),
                encoding="utf-8",
            )
            errs, *_ = dp._check_frustum(fj, None, _base_swap_draft(), {}, "spatial", is_swap=True, require_3d=True)
            self.assertTrue(any("校验字节数" in e or "缺少" in e for e in errs), errs)

    def test_batch_deliver_parse_size_enforces_16px(self):
        self.assertEqual(bd._parse_size("1024x1536"), (1024, 1536))
        with self.assertRaises(ValueError):
            bd._parse_size("1000x1500")

    def test_batch_deliver_cjk_near_duplicate_detected(self):
        toks1 = bd._tokenize_for_diversity("雨夜便利店门口短发女孩撕开冰棍包装准备转身离开")
        toks2 = bd._tokenize_for_diversity("雨夜便利店门口短发女孩撕开冰棍包装正准备转身")
        self.assertTrue(len(toks1) > 5 and len(toks2) > 5)
        jaccard = len(toks1 & toks2) / len(toks1 | toks2)
        self.assertGreater(jaccard, 0.70)

    def test_frustum_python_emits_depth_m_and_rejects_non16(self):
        spec = {
            "width": 960,
            "height": 1440,
            "camera": {"pos": [0, 1.5, 4.0], "target": [0, 1.0, 0], "fov": 50},
            "objects": [{"name": "hero", "type": "human", "pos": [0, 0, 0], "size": [0.5, 1.6, 0.35]}],
        }
        compiled, _imgs = fp._render_spec_python(spec, 960, 1440, ["standard"], True, True)
        skel_items = compiled["moss_draft_skeleton"]["items"]
        self.assertEqual(len(skel_items), 1)
        self.assertIn("depth_m", skel_items[0])
        self.assertEqual(skel_items[0]["depth_m"], skel_items[0]["depth"])

        with tempfile.TemporaryDirectory() as td:
            sp = Path(td) / "bad.json"
            sp.write_text(json.dumps({**spec, "width": 1000, "height": 1500}), encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, "-B", str(SCRIPTS_DIR / "frustum_preview.py"), "--spec", str(sp), "--out", str(Path(td) / "o.png"), "--renderer", "python"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 2)

    def test_ignite_roll_cleaned_atoms(self):
        skel_map = dict(ir.SKELETONS)
        self.assertNotIn("条形码", skel_map["obi_strip"])
        self.assertIn("tactical_hud", skel_map)
        breach_ids = {b[0] for b in ir.BREACHES}
        self.assertTrue({"temporal_aftermath", "forensic_misread", "shadow_betray"}.issubset(breach_ids))
        cards = ir.roll_story(count=5, budget="duo", use_char=False, grid_path=None, seed=42)
        for c in cards:
            self.assertNotIn((c["breach_id"], c["perspective_id"]), ir.BREACH_PERSP_CONFLICTS)


if __name__ == "__main__":
    unittest.main()
