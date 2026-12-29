#!/usr/bin/env python3
"""Regression tests for MOSS-Image official spec parity & collage/zine poster bugfixes (v7.3.1)."""

import json
import subprocess
import sys
import tempfile
import unittest
import lint
from pathlib import Path

sys.dont_write_bytecode = True

SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))

import compile_prompt as cp  # noqa: E402
import lint as lt  # noqa: E402


def _make_collage_draft(**overrides):
    draft = {
        "width": 1024,
        "height": 1536,
        "bbox_coord_space": "abs",
        "bbox_format": "xyxy",
        "summary": {
            "meta": ["editorial poster", "zine collage"],
            "canvas": "collage",
            "caption": "High-energy mixed-media zine collage poster on matte off-white paper with bold acid-lime and vermilion ink accents and cutout photography.",
        },
        "items": [
            {
                "label": "character",
                "caption": "A young woman leaning toward a wide-angle overhead camera with outstretched hand, crisp cutout photo silhouette, warm skin tone.",
                "bbox": [192, 320, 832, 1344],
            },
            {
                "label": "text",
                "caption": "Chunky yellow display lettering over green halftone paper blocks arched across the top.",
                "text": "HELLO\nTOKYO",
                "bbox": [48, 48, 976, 336],
            },
            {
                "label": "text",
                "caption": "Small rectangular red and green masking tape sticker label pasted across the center of the outstretched palm.",
                "text": "LET'S\nGO!",
                "bbox": [432, 768, 608, 880],
            },
        ],
    }
    draft.update(overrides)
    return draft


class TestMossOfficialParity(unittest.TestCase):
    def test_text_newline_allowed_and_compiled_single_line(self) -> None:
        draft = _make_collage_draft()
        compiled = cp.compile_prompt(draft)
        self.assertNotIn("\n", compiled, "Compiled JSON must remain one physical line")
        self.assertIn("HELLO\\nTOKYO", compiled)
        parsed = json.loads(compiled)
        self.assertEqual(parsed["items"][1]["text"], "HELLO\nTOKYO")
        res = lt.lint(draft, mode="spatial")
        fails = [r for r in res if r[1] == lt.FAIL]
        self.assertEqual(fails, [], f"Valid collage with \\n text should have 0 FAIL: {fails}")

    def test_summary_caption_newline_still_blocked(self) -> None:
        draft = _make_collage_draft()
        draft["summary"]["caption"] = "Line one\nLine two"
        with self.assertRaises(ValueError):
            cp.compile_prompt(draft)
        res = lt.lint(draft, mode="spatial")
        self.assertTrue(any(r[1] == lt.FAIL and r[0] == 1 for r in res))

    def test_unicode_line_separator_blocked_in_lint(self) -> None:
        draft = _make_collage_draft()
        draft["summary"]["caption"] = "Hello\u2028World"
        res = lt.lint(draft, mode="spatial")
        self.assertTrue(any(r[1] == lt.FAIL and r[0] == 1 for r in res))

    def test_summary_meta_snake_case_jargon_blocked(self) -> None:
        draft = _make_collage_draft()
        draft["summary"]["meta"] = ["east_asian_editorial_poster", "z_depth_shoulder_occlusion", "texture_sync"]
        res = lt.lint(draft, mode="spatial")
        self.assertTrue(
            any(r[1] == lt.FAIL and r[0] == 4 and "summary.meta" in r[2] for r in res),
            f"Expected Gate 4 FAIL on snake_case jargon in summary.meta, got: {res}",
        )

    def test_summary_canvas_and_tags_schema_validation(self) -> None:
        draft = _make_collage_draft()
        draft["summary"]["canvas"] = "invalid_mode"
        res = lt.lint(draft, mode="spatial")
        self.assertTrue(any(r[1] == lt.FAIL and r[0] == 1 and "canvas" in r[2] for r in res))

        draft2 = _make_collage_draft()
        draft2["items"][0]["tags"] = ["masterpiece", "best quality"]
        res2 = lt.lint(draft2, mode="spatial")
        self.assertTrue(any(r[1] == lt.FAIL and r[0] == 4 and "tags" in r[2] for r in res2))

    def test_collage_diegetic_palm_label_no_false_overlap_warning(self) -> None:
        draft = _make_collage_draft()
        res = lt.lint(draft, mode="spatial")
        overlap_warns = [r for r in res if r[0] == 10 and "重叠占比" in r[2]]
        self.assertEqual(overlap_warns, [], f"Diegetic palm tape label should not warn on overlap: {overlap_warns}")

    def test_collage_deliver_prompt_exempts_3d_frustum_and_preview(self) -> None:
        draft = _make_collage_draft()
        with tempfile.TemporaryDirectory() as td:
            dp = Path(td) / "collage.json"
            out = Path(td) / "out.txt"
            dp.write_text(json.dumps(draft, ensure_ascii=False), encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, "-B", str(SCRIPTS_DIR / "deliver_prompt.py"), str(dp), "--mode", "spatial", "--archive-dir", str(Path(td) / "archive"), "--no-record", "--output", str(out)],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(proc.returncode, 0, f"2D collage should deliver without 3D frustum/preview:\n{proc.stdout}\n{proc.stderr}")
            self.assertIn("HELLO\\nTOKYO", out.read_text(encoding="utf-8"))

    def test_light_mode_allows_35mm_film_blocks_8mm_lens(self) -> None:
        res_ok = lt.lint({"caption": "Candid dusk portrait on 35mm film grain at a quiet Tokyo crosswalk."}, mode="light")
        mm_warns_ok = [r for r in res_ok if r[0] == 4 and "焦段" in r[2]]
        self.assertEqual(mm_warns_ok, [], f"35mm film grain should not trigger focal-length warn: {mm_warns_ok}")

        res_bad = lt.lint({"caption": "Wide shot with 8mm lens at a quiet Tokyo crosswalk."}, mode="light")
        mm_warns_bad = [r for r in res_bad if r[0] == 4 and "焦段" in r[2]]
        self.assertTrue(len(mm_warns_bad) >= 1, "8mm lens should trigger focal-length warn")




class TestPerspectiveAndLintBugfixes(unittest.TestCase):
    def _base_swap_draft(self, summary_cap, char_cap, canvas="collage", extra_items=None):
        items = [
            {
                "label": "character",
                "bbox": [256, 192, 768, 1280],
                "caption": char_cap,
            }
        ]
        if extra_items:
            items.extend(extra_items)
        return {
            "width": 1024,
            "height": 1408,
            "bbox_coord_space": "abs",
            "bbox_format": "xyxy",
            "summary": {
                "meta": ["daytime street scene", "natural daylight"],
                "canvas": canvas,
                "caption": summary_cap,
            },
            "items": items,
        }

    def test_halo_hovering_no_bloom_false_positive(self):
        d = self._base_swap_draft(
            "Crisp daytime street scene with hard edge shadows and weathered asphalt texture.",
            "Slender teenage figure facing forward, thin matte cyan ring halo hovering behind her crown, right arm (viewer's left) lowered, left arm (viewer's right) holding a bag, boots planted squarely on the pavement, crisp shadows.",
        )
        res = lint.lint_draft(d, mode="spatial", intents=("swap",), record_pitfall_hits=False)
        self.assertFalse(any("同时写硬边与 bloom/雾" in f[2] for f in res), f"Unexpected bloom WARN: {res}")

    def test_true_halation_around_still_warns_with_hard_edge(self):
        d = {"caption": "Crisp hard edge shadows with strong reddish halation around the bright streetlamp."}
        res = lint.lint_draft(d, mode="light", record_pitfall_hits=False)
        self.assertTrue(any("同时写硬边与 bloom/雾" in f[2] for f in res))

    def test_grounded_low_angle_foreshortening_not_blocked(self):
        d = self._base_swap_draft(
            "Steep low angle wide-angle daytime street scene with converging building verticals and dramatic foreshortening.",
            "Slender foreshortened teenage figure standing on the stone curb with red shoes planted squarely on the pavement, facing forward, right arm (viewer's left) holding a basket, left arm (viewer's right) resting on a boulder.",
        )
        res = lint.lint_draft(d, mode="spatial", intents=("swap",), record_pitfall_hits=False)
        self.assertFalse(any(f[1] == "FAIL" for f in res), f"Unexpected FAIL: {res}")
        self.assertFalse(any("脚底板" in f[2] for f in res), f"Unexpected Gate 8 WARN: {res}")

    def test_airborne_low_angle_foreshortening_still_warns(self):
        d = {"caption": "Dynamic mid-air leaping figure shot from below with extreme foreshortening against the sky."}
        res = lint.lint_draft(d, mode="light", record_pitfall_hits=False)
        self.assertTrue(any(f[0] == 8 and f[1] == "WARN" and "脚底板" in f[2] for f in res))

    def test_diegetic_arched_signboard_exempt_from_flat_2d_ink_warn(self):
        sign_item = {
            "label": "text",
            "text": "百鬼夜行",
            "bbox": [384, 256, 640, 384],
            "caption": "Sculpted crimson and gold traditional Japanese signboard mounted across the top curve of the arched shopping street entrance gate in natural daylight.",
        }
        d = self._base_swap_draft(
            "Sunny daytime shopping street photograph with crisp daylight shadows.",
            "Slender teenage figure facing viewer's right, right arm (viewer's left) on hip, left arm (viewer's right) holding basket, shoes planted squarely on stone pavement.",
            extra_items=[sign_item],
        )
        res = lint.lint_draft(d, mode="spatial", intents=("swap",), record_pitfall_hits=False)
        self.assertFalse(any("拱形/变形大字" in f[2] for f in res), f"Unexpected arched-type WARN: {res}")

    def test_gate14e_warns_fixed_n_head_under_strong_perspective(self):
        d = self._base_swap_draft(
            "12mm ultra-wide fisheye street photograph with curved barrel distortion bowing the walls inward.",
            "12mm fisheye portrait with 6-head slender teenage proportions, facing viewer's right, right arm (viewer's left) on obi, left arm (viewer's right) holding basket, cropped at thighs.",
        )
        res = lint.lint_draft(d, mode="spatial", intents=("swap",), record_pitfall_hits=False)
        self.assertTrue(any(f[0] == 14 and f[1] == "WARN" and "固定 N-head" in f[2] for f in res), f"Missing 14e-1 WARN: {res}")

    def test_gate14e_warns_bare_wide_focal_without_visible_geometry(self):
        d = self._base_swap_draft(
            "Dramatic 14mm wide-angle daytime candid street photograph along a narrow lane.",
            "Slender teenage figure facing forward, right arm (viewer's left) holding basket, left arm (viewer's right) on boulder, shoes planted squarely on curb.",
        )
        res = lint.lint_draft(d, mode="spatial", intents=("swap",), record_pitfall_hits=False)
        self.assertTrue(any(f[0] == 14 and f[1] == "WARN" and "缺少可见几何形变" in f[2] for f in res), f"Missing 14e-2 WARN: {res}")

    def test_gate14e_passes_cleanly_with_foreshortened_and_visible_geometry(self):
        d = self._base_swap_draft(
            "Extreme close-up overhead wide-angle street snapshot with violent downward perspective convergence where the oversized head looms huge while legs shrink sharply downward.",
            "Slender foreshortened teenage figure seated on a suitcase, facing viewer's right, right arm (viewer's left) gripping suitcase, left arm (viewer's right) resting at side, boots planted squarely on concrete steps.",
        )
        res = lint.lint_draft(d, mode="spatial", intents=("swap",), record_pitfall_hits=False)
        self.assertFalse(any(f[0] == 14 and f[1] in ("FAIL", "WARN") for f in res), f"Unexpected Gate 14 alert: {res}")


if __name__ == "__main__":
    unittest.main()
