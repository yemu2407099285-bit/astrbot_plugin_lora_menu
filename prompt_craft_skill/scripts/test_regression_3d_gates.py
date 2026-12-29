#!/usr/bin/env python3
"""Regression test suite for mandatory 3D Frustum + hard gate validation on --swap."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

import lint as lint_mod  # noqa: E402
import frustum_preview as fp_mod  # noqa: E402

DELIVER = SCRIPT_DIR / "deliver_prompt.py"
TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
    b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _write_verified_frustum(tmp: Path, width: int, height: int, char_bboxes: list[list[int]]) -> Path:
    png_path = tmp / "scene_3d.png"
    png_path.write_bytes(TINY_PNG)
    png_sha = hashlib.sha256(TINY_PNG).hexdigest()[:16]
    skel_items = [
        {"name": f"char_{i+1}", "label": "character", "bbox": bb}
        for i, bb in enumerate(char_bboxes)
    ]
    payload = {
        "generator": "frustum_preview.py",
        "width": width,
        "height": height,
        "rendered_png": str(png_path),
        "rendered_png_bytes": len(TINY_PNG),
        "camera": {"projection": "persp", "pitch_deg": 0, "roll_deg": 0, "horizon_y_ratio": 0.45},
        "moss_draft_skeleton": {"items": skel_items},
        "verification": {"schema_version": "frustum_v2", "workflow": "swap", "png_sha256": png_sha},
    }
    fj = tmp / "scene_layout.json"
    fj.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return fj


def _lotus_kisaki_draft() -> dict:
    return {
        "width": 960,
        "height": 1440,
        "bbox_coord_space": "abs",
        "bbox_format": "xyxy",
        "summary": {
            "meta": ["summer lotus pond", "soft overcast daylight"],
            "canvas": "single",
            "caption": (
                "Cool-green summer eye-level compressed telephoto framing beside a vast lotus pond under soft overcast daylight. "
                "Blurred white houses with red roofs stand in the far background behind dense emerald lotus leaves. "
                "Standing upright on the grassy dirt border just behind the concrete curb is a petite girl in strict left-facing full side profile, "
                "wearing a giant upturned lotus leaf over her head with its slender stem curving sharply upward to the upper right."
            ),
        },
        "items": [
            {
                "label": "object",
                "bbox": [432, 272, 880, 864],
                "caption": (
                    "A giant upturned emerald-green lotus leaf resting directly on top of the girl's head like a floppy hat, "
                    "its long slender pale-green stem curving sharply upward toward the upper right sky, with a silver-white dragon-crest halo floating above."
                ),
            },
            {
                "label": "character",
                "bbox": [448, 576, 768, 1392],
                "caption": (
                    "Ryuuge Kisaki rendered in petite 5-head slender proportions, standing upright in strict left-facing full side profile "
                    "with both white rubber rain boots planted squarely on the dry grassy dirt border above the concrete curb. "
                    "Her head is tilted far back beneath the drooping lotus leaf rim so her upper face is hidden while her chin and black back braid remain visible. "
                    "Her far right arm reaches up behind the leaf rim so her right hand steadies the top edge; "
                    "her near left arm hangs straight down along her hip ending in a relaxed left hand with thumb pointing forward."
                ),
            },
        ],
    }


def _run_deliver(args: list[str]) -> subprocess.CompletedProcess:
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    return subprocess.run(
        [sys.executable, "-B", str(DELIVER), *args],
        capture_output=True, text=True, env=env,
    )


class Regression3DGatesTests(unittest.TestCase):
    def test_1_swap_blocks_all_frustum_bypass_attempts(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            draft_p = tmp / "draft.json"
            draft_p.write_text(json.dumps(_lotus_kisaki_draft()), encoding="utf-8")
            out_p = tmp / "out.txt"
            prev_p = tmp / "prev.png"

            for extra in (
                ["--swap", "--mode", "auto", "--auto-preview", str(prev_p), "--output", str(out_p)],
                ["--swap", "--mode", "light", "--auto-preview", str(prev_p), "--output", str(out_p)],
                ["--swap", "--no-frustum-reason", "simple framing", "--auto-preview", str(prev_p), "--output", str(out_p)],
            ):
                proc = _run_deliver([str(draft_p), *extra])
                self.assertNotEqual(proc.returncode, 0, f"Bypass should fail for {extra}")
                self.assertFalse(out_p.exists(), f"Output should not be written for {extra}")
                self.assertIn("Frustum", proc.stderr)

    def test_2_standing_squashed_bbox_blocked(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            draft = _lotus_kisaki_draft()
            # Squashed wide standing box: w=640, h=640 -> w/h=1.0 > 0.78
            draft["items"][1]["bbox"] = [160, 640, 800, 1280]
            fj = _write_verified_frustum(tmp, 960, 1440, [[160, 640, 800, 1280]])
            res = lint_mod.lint(draft, intents=["swap"], mode="spatial", frustum_path=str(fj))
            fails = [r for r in res if r[0] == 14 and r[1] == lint_mod.FAIL and "压扁" in r[2]]
            self.assertTrue(fails, f"Expected Gate 14 squashed-bbox FAIL, got: {res}")

    def test_3_escaped_double_quote_blocked(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            draft = _lotus_kisaki_draft()
            draft["items"][1]["caption"] += ' holding a "lotus" badge'
            fj = _write_verified_frustum(tmp, 960, 1440, [[448, 576, 768, 1392]])
            res = lint_mod.lint(draft, intents=["swap"], mode="spatial", frustum_path=str(fj))
            fails = [r for r in res if r[0] == 14 and r[1] == lint_mod.FAIL and "双引号" in r[2]]
            self.assertTrue(fails, f"Expected Gate 14 double-quote FAIL, got: {res}")

    def test_4_missing_facing_hands_ground_blocked(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            fj = _write_verified_frustum(tmp, 960, 1440, [[448, 576, 768, 1392]])

            # Missing facing
            d1 = _lotus_kisaki_draft()
            d1["items"][1]["caption"] = (
                "Ryuuge Kisaki in petite 5-head proportions, white boots planted on the grassy dirt border, "
                "right hand holding the leaf rim and left arm hanging down."
            )
            r1 = lint_mod.lint(d1, intents=["swap"], mode="spatial", frustum_path=str(fj))
            self.assertTrue(any(x[0] == 14 and x[1] == lint_mod.FAIL and "朝向" in x[2] for x in r1))

            # Missing left/right hand split
            d2 = _lotus_kisaki_draft()
            d2["items"][1]["caption"] = (
                "Ryuuge Kisaki in petite 5-head proportions, strict left-facing side profile, "
                "white boots planted on the grassy dirt border, holding the lotus leaf overhead."
            )
            r2 = lint_mod.lint(d2, intents=["swap"], mode="spatial", frustum_path=str(fj))
            self.assertTrue(any(x[0] == 14 and x[1] == lint_mod.FAIL and "left/right" in x[2] for x in r2))

            # Missing ground contact
            d3 = _lotus_kisaki_draft()
            d3["items"][1]["caption"] = (
                "Ryuuge Kisaki in petite 5-head proportions, strict left-facing side profile, "
                "right hand holding the leaf rim and left arm hanging down near her hip."
            )
            r3 = lint_mod.lint(d3, intents=["swap"], mode="spatial", frustum_path=str(fj))
            self.assertTrue(any(x[0] == 14 and x[1] == lint_mod.FAIL and "接触面" in x[2] for x in r3))

    def test_5_summary_ip_and_lore_leak_blocked(self):
        draft = _lotus_kisaki_draft()
        draft["summary"]["caption"] += " Set in Kivotos from Blue Archive."
        res = lint_mod.lint(draft, intents=["swap"], mode="spatial")
        fails = [r for r in res if r[0] == 4 and r[1] == lint_mod.FAIL]
        self.assertTrue(fails, "Expected Gate 4 IP/lore leak FAIL in summary")

    def test_6_four_plus_chars_small_canvas_and_sleeping_halo_blocked(self):
        # 4 chars on 1024x1024 -> Gate 12 FAIL
        draft = {
            "width": 1024, "height": 1024, "bbox_coord_space": "abs", "bbox_format": "xyxy",
            "summary": {"caption": "Four students standing on a sunny street in natural daylight."},
            "items": [
                {"label": "character", "bbox": [64 + i * 224, 256, 256 + i * 224, 960],
                 "caption": f"Student {i} sleeping soundly with a matte blue ring halo above her head."}
                for i in range(4)
            ],
        }
        res = lint_mod.lint(draft, mode="spatial")
        self.assertTrue(any(x[0] == 12 and x[1] == lint_mod.FAIL and "1344x1344" in x[3] for x in res))
        self.assertTrue(any(x[0] == 12 and x[1] == lint_mod.FAIL and "睡姿" in x[2] for x in res))
        self.assertTrue(any(x[0] == 12 and x[1] == lint_mod.FAIL and "光环色形" in x[2] for x in res))

    def test_7_frustum_drift_blocked_and_valid_lotus_kisaki_e2e_passes(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            draft = _lotus_kisaki_draft()
            draft_p = tmp / "lotus_kisaki.json"
            draft_p.write_text(json.dumps(draft, ensure_ascii=False), encoding="utf-8")
            prev_p = tmp / "prev.png"
            out_p = tmp / "out.txt"

            # Drifted frustum bbox (completely different region) must FAIL
            bad_fj = _write_verified_frustum(tmp, 960, 1440, [[64, 128, 320, 768]])
            bad_proc = _run_deliver([
                str(draft_p), "--swap", "--frustum-json", str(bad_fj),
                "--auto-preview", str(prev_p), "--output", str(out_p),
            ])
            self.assertNotEqual(bad_proc.returncode, 0)
            self.assertIn("脱离 3D 预演骨架", bad_proc.stderr)

            # Matching frustum bbox passes end-to-end in ComfyUI format with 0 escaped quotes
            good_fj = _write_verified_frustum(tmp, 960, 1440, [[448, 576, 768, 1392]])
            proc = _run_deliver([
                str(draft_p), "--swap", "--frustum-json", str(good_fj),
                "--auto-preview", str(prev_p),
                "--format", "comfyui", "--title", "01_妃咲_荷塘荷叶",
                "--archive-dir", str(tmp / "archive"), "--no-record",
                "--output", str(out_p),
            ])
            self.assertEqual(proc.returncode, 0, proc.stderr)
            text = out_p.read_text(encoding="utf-8").strip().splitlines()
            self.assertEqual(len(text), 2)
            self.assertEqual(text[0], "### 01_妃咲_荷塘荷叶 | 960x1440")
            self.assertNotIn('\\"', text[1])
            compiled = json.loads(text[1])
            self.assertEqual(compiled["bbox_coord_space"], "abs_centralized")
            self.assertEqual(compiled["bbox_format"], "yxyx")

    def test_8_new_frustum_presets_and_facing_resolve(self):
        spec = {
            "objects": [
                {"type": "human", "name": "kisaki", "pose_preset": "holding_overhead", "facing": "left"},
                {"type": "human", "name": "lying_girl", "pose_preset": "lying_supine"},
            ]
        }
        resolved = fp_mod._apply_pose_presets(spec)
        self.assertEqual(resolved["objects"][0]["rotY"], -90)
        self.assertEqual(resolved["objects"][1]["rotX"], -90)


if __name__ == "__main__":
    unittest.main()
