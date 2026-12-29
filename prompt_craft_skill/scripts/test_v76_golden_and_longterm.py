#!/usr/bin/env python3
"""v11.0 (cumulative golden suite) Production Golden Regression & Long-Term Hygiene Suite.

Covers 6 production golden regression scenarios:
  1. East-Asian live poster Spatial JSON compile + lint PASS (M-tier 960x1440, Tier A routing).
  2. 3x7 21-panel flat `character` expression sheet (928x2144, L-tier) compile + lint PASS.
  3. `--swap` with micro-anatomy (hands/socks) 100% Style-Free lint PASS + style-hijack guards.
  4. `ignite_roll.py --lane matrix --collide` determinism, schema, and Style-Free purity.
  5. `non_moss_check.py` pass/fail cases for Anima (`BREAK`, token cap) & NovelAI (`{}` bracket, MOSS JSON leak).
  6. `bank_manage.py migrate --bank all --dry-run` idempotency and read-only safety.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
REFS_DIR = ROOT / "references"
sys.path.insert(0, str(SCRIPTS_DIR))

import compile_prompt as cp  # noqa: E402
import deliver_prompt as dp  # noqa: E402
import ignite_roll  # noqa: E402
import lint as lint_mod  # noqa: E402

NON_MOSS_CHECK_PATH = SCRIPTS_DIR / "non_moss_check.py"
BANK_MANAGE_PATH = SCRIPTS_DIR / "bank_manage.py"
IGNITE_ROLL_PATH = SCRIPTS_DIR / "ignite_roll.py"


def _east_asian_live_poster_draft() -> dict:
    """Return an M1 minimalist East-Asian live poster draft (960x1440, 32px-aligned)."""
    return {
        "width": 960,
        "height": 1440,
        "bbox_coord_space": "abs",
        "bbox_format": "xyxy",
        "summary": {
            "meta": ["editorial poster", "overcast daylight"],
            "canvas": "single",
            "caption": (
                "Eye-level framing on damp coastal concrete steps under flat overcast sky, "
                "distance a few paces back with horizon sitting cleanly in the lower third and lens level, "
                "wide calm pale celadon sky occupying the upper half, "
                "leaving the rest of the paper bare."
            ),
        },
        "items": [
            {
                "label": "text",
                "bbox": [160, 32, 800, 288],
                "caption": (
                    "Oversized high-contrast bracketed editorial serif title centered in the upper open sky, "
                    "flat matte charcoal ink with crisp flat vector edges and clean separation from the figure."
                ),
                "text": "SUMMER\nTIDE",
            },
            {
                "label": "character",
                "bbox": [288, 464, 672, 1344],
                "caption": (
                    "Young traveler in a slate trench coat walking slowly down damp concrete steps in three-quarter view "
                    "facing viewer's left, right arm (viewer's left) resting along the coat pocket, "
                    "left arm (viewer's right) holding a folded dark canvas tote strap, "
                    "soft overcast shadow tucked beneath chin and collar, tight contact shadow under leather shoes."
                ),
            },
        ],
    }


def _expression_sheet_3x7_draft() -> dict:
    """Return a 3x7 21-panel flat `character` expression sheet draft (928x2144, 16px-aligned)."""
    w, h = 928, 2144
    cell_w, cell_h, gutter = 288, 288, 16
    anchors = "shoulder-length dark brown bob, olive knit turtleneck, round tortoiseshell glasses"
    expressions = [
        "calm neutral resting gaze looking straight ahead",
        "gentle closed-mouth smile with relaxed outer eye corners",
        "wide open-mouth laugh with squinted lower eyelids",
        "quiet surprise with raised arched brows and parted lips",
        "awkward sheepish grin with inner brows tilted upward",
        "dry-eyed tight horizontal smile with tense cheek folds",
        "mild confusion with one brow lifted and tilted head",
        "focused squint looking off toward viewer's left edge",
        "relieved exhale with softly lowered shoulders and half-closed eyes",
        "playful wink closing viewer's left eye with small smirk",
        "pouty lower lip pushed forward with furrowed inner brows",
        "sleepy drooping eyelids and wide rounded yawn",
        "flustered pink cheeks with averted pupils on viewer's right",
        "smug side glance with one raised lip corner",
        "deadpan blank stare with flat horizontal mouth seam",
        "curious head tilt peering slightly downward toward center",
        "stubborn clenched jaw with firm straight brow line",
        "startled gasp with small round open mouth and wide irises",
        "thoughtful gaze resting gently toward upper viewer's right",
        "shy tucked chin with small upward peeking eyes",
        "tired sigh with heavy brow shadow and relaxed parted lips",
    ]
    assert len(expressions) == 21

    items = []
    for idx, expr in enumerate(expressions):
        row, col = divmod(idx, 3)
        x1 = gutter + col * (cell_w + gutter)
        y1 = gutter + row * (cell_h + gutter)
        x2 = x1 + cell_w
        y2 = y1 + cell_h
        items.append(
            {
                "label": "character",
                "bbox": [x1, y1, x2, y2],
                "caption": (
                    f"Head-and-shoulders framing with clear top headroom, {anchors}, "
                    f"{expr}, soft side shadow across cheek and collar, dry-eyed matte lighting."
                ),
            }
        )

    return {
        "width": w,
        "height": h,
        "bbox_coord_space": "abs",
        "bbox_format": "xyxy",
        "summary": {
            "meta": ["expression reference sheet", "neutral studio light"],
            "canvas": "collage",
            "caption": (
                "Clean three-column by seven-row twenty-one-panel expression grid on pale warm-white matte background, "
                "uniform hairline spacing between square portrait cells, soft overcast side lighting with consistent shadow direction."
            ),
        },
        "items": items,
    }


def _swap_micro_anatomy_draft() -> dict:
    """Return a clean S-tier (832x1248) 100% Style-Free --swap draft with hand/sock micro-anatomy."""
    return {
        "width": 832,
        "height": 1248,
        "bbox_coord_space": "abs",
        "bbox_format": "xyxy",
        "summary": {
            "meta": ["quiet sunlit tatami room", "late afternoon side light"],
            "canvas": "collage",
            "caption": (
                "Eye-level medium full framing inside a quiet sunlit tatami room in late afternoon, "
                "lens level at a few paces back with horizon in the lower third, "
                "low warm side key light from viewer's right casting crisp diagonal shadows across woven floor mats."
            ),
        },
        "items": [
            {
                "label": "character",
                "bbox": [224, 160, 608, 1152],
                "caption": (
                    "Young woman with slender proportions kneeling upright in three-quarter view facing viewer's left, "
                    "cream knit cardigan and dark pleated skirt, right arm (viewer's left) bent at elbow with right hand "
                    "operating open craft scissors in a natural cutting grip, thumb through the upper loop and index finger "
                    "through the lower loop, left arm (viewer's right) resting on her lap, "
                    "feet tucked with medial arch profile visible and big toes on inner facing edges inside thick white "
                    "cotton crew socks showing a smooth single rounded knit sock toe box, "
                    "crisp shadow cutoff across her left cheek and collar."
                ),
            }
        ],
    }


class TestV76GoldenAndLongterm(unittest.TestCase):
    # ------------------------------------------------------------------
    # (1) East-Asian live poster Spatial JSON compile + lint PASS
    # ------------------------------------------------------------------
    def test_01_east_asian_live_poster_spatial_compile_and_lint_pass(self):
        draft = _east_asian_live_poster_draft()
        w, h = draft["width"], draft["height"]
        self.assertEqual((w, h), (960, 1440))
        self.assertEqual(w % 32, 0)
        self.assertEqual(h % 32, 0)

        self.assertTrue(dp._has_text_items(draft))
        self.assertEqual(dp._resolve_mode(draft, mode_arg="auto"), "spatial")
        self.assertFalse(dp._is_tier_b_exempt(draft))

        rows = lint_mod.lint(draft, mode="spatial", intents=set())
        fails = [r for r in rows if r[1] == lint_mod.FAIL]
        self.assertEqual(fails, [], f"East-Asian poster draft had lint FAILs: {fails}")

        compiled_str = cp.compile_prompt(draft)
        self.assertNotIn("\n", compiled_str)
        self.assertNotIn("\r", compiled_str)
        self.assertNotIn('\\"', compiled_str)

        compiled = json.loads(compiled_str)
        self.assertEqual(compiled["bbox_coord_space"], "abs_centralized")
        self.assertEqual(compiled["bbox_format"], "yxyx")
        self.assertEqual(len(compiled["items"]), 2)
        self.assertEqual(compiled["items"][0]["label"], "text")
        self.assertEqual(compiled["items"][0]["text"], "SUMMER\nTIDE")
        self.assertEqual(compiled["items"][0]["bbox"], [-688, -320, -432, 320])
        self.assertEqual(compiled["items"][1]["bbox"], [-256, -192, 624, 192])

    # ------------------------------------------------------------------
    # (2) 3x7 21-panel flat character expression sheet (928x2144) PASS
    # ------------------------------------------------------------------
    def test_02_expression_sheet_3x7_928x2144_compile_and_lint_pass(self):
        draft = _expression_sheet_3x7_draft()
        self.assertEqual((draft["width"], draft["height"]), (928, 2144))
        self.assertEqual(draft["width"] % 32, 0)
        self.assertEqual(draft["height"] % 32, 0)
        self.assertEqual(len(draft["items"]), 21)

        boxes = [it["bbox"] for it in draft["items"]]
        for i, bb in enumerate(boxes):
            self.assertTrue(all(v % 16 == 0 for v in bb), f"cell {i} not 16px-aligned: {bb}")
            self.assertGreaterEqual(bb[0], 0)
            self.assertGreaterEqual(bb[1], 0)
            self.assertLessEqual(bb[2], draft["width"])
            self.assertLessEqual(bb[3], draft["height"])
            self.assertEqual(bb[2] - bb[0], 288)
            self.assertEqual(bb[3] - bb[1], 288)
            for j in range(i + 1, len(boxes)):
                ob = boxes[j]
                ix = max(0, min(bb[2], ob[2]) - max(bb[0], ob[0]))
                iy = max(0, min(bb[3], ob[3]) - max(bb[1], ob[1]))
                self.assertEqual(ix * iy, 0, f"cells {i} and {j} overlap: {bb} vs {ob}")

        rows = lint_mod.lint(draft, mode="spatial", intents={"storyboard"})
        fails = [r for r in rows if r[1] == lint_mod.FAIL]
        self.assertEqual(fails, [], f"3x7 expression sheet had lint FAILs: {fails}")

        compiled_str = cp.compile_prompt(draft)
        self.assertNotIn("\n", compiled_str)
        self.assertNotIn("\r", compiled_str)
        self.assertNotIn('\\"', compiled_str)

        compiled = json.loads(compiled_str)
        self.assertEqual(compiled["bbox_coord_space"], "abs_centralized")
        self.assertEqual(compiled["bbox_format"], "yxyx")
        self.assertEqual(len(compiled["items"]), 21)
        self.assertTrue(all(it["label"] == "character" for it in compiled["items"]))

    # ------------------------------------------------------------------
    # (3) --swap with micro-anatomy (hands/socks) 100% Style-Free PASS
    # ------------------------------------------------------------------
    def test_03_swap_micro_anatomy_hands_socks_style_free_lint_pass(self):
        draft = _swap_micro_anatomy_draft()
        rows = lint_mod.lint(draft, mode="spatial", intents={"swap"})
        fails = [r for r in rows if r[1] == lint_mod.FAIL]
        self.assertEqual(fails, [], f"Clean --swap micro-anatomy draft had FAILs: {fails}")

        cap_low = draft["items"][0]["caption"].lower()
        self.assertIn("smooth single rounded knit sock toe box", cap_low)
        self.assertNotIn("five individual toes", cap_low)
        self.assertIn("thumb through the upper loop", cap_low)

        hijacked = _swap_micro_anatomy_draft()
        hijacked["summary"]["caption"] += " Captured as a candid 35mm film photograph."
        h_rows = lint_mod.lint(hijacked, mode="spatial", intents={"swap"})
        h_fails = [m for g, sev, m, _ in h_rows if g == 14 and sev == lint_mod.FAIL]
        self.assertTrue(any("summary.caption" in m for m in h_fails), f"Expected style-hijack FAIL, got {h_rows}")

        k_rows = lint_mod.lint(hijacked, mode="spatial", intents={"swap", "keep_style"})
        k_style_fails = [m for g, sev, m, _ in k_rows if g == 14 and sev == lint_mod.FAIL and "劫持词" in m]
        self.assertEqual(k_style_fails, [], f"keep_style must clear style-hijack FAILs, got {k_style_fails}")

    # ------------------------------------------------------------------
    # (4) ignite_roll.py --lane matrix --collide determinism & purity
    # ------------------------------------------------------------------
    def test_04_ignite_roll_matrix_collide_determinism_schema_and_style_free(self):
        r1 = ignite_roll.roll_matrix(count=4, seed=42, collide=True)
        r2 = ignite_roll.roll_matrix(count=4, seed=42, collide=True)
        self.assertEqual(r1, r2, "roll_matrix(collide=True) must be deterministic for fixed seed")
        self.assertEqual(len(r1), 4)

        required_keys = {
            "index",
            "lane",
            "time_regime",
            "emotion",
            "scene_and_bg_opening",
            "foreground_frame",
            "value_light_axis",
            "life_detail",
            "recommended_size",
            "collision_axis",
            "collision_cue",
            "light_regime",
        }
        banned_style_words = (
            "photograph",
            "cel-shaded",
            "anime",
            "film grain",
            "oil painting",
            "watercolor",
            "35mm",
            "brushstrokes",
            "masterpiece",
            "best quality",
        )
        for row in r1:
            self.assertTrue(required_keys.issubset(row.keys()), f"Missing keys in {row}")
            self.assertEqual(row["lane"], "matrix")
            self.assertNotEqual(row["light_regime"], row["time_regime"], "--collide must decouple light_regime")
            w, h = (int(x) for x in row["recommended_size"].split("x"))
            self.assertEqual(w % 32, 0)
            self.assertEqual(h % 32, 0)
            blob = " ".join(str(v) for v in row.values()).lower()
            for banned in banned_style_words:
                self.assertNotIn(banned, blob, f"Banned style word {banned!r} leaked into matrix output")

        cmd = [
            sys.executable, "-B", str(IGNITE_ROLL_PATH),
            "--lane", "matrix", "--collide", "--count", "3", "--seed", "42", "--json",
        ]
        p1 = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", check=True)
        p2 = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", check=True)
        self.assertEqual(p1.stdout, p2.stdout, "CLI --lane matrix --collide output must be deterministic")
        parsed = json.loads(p1.stdout)
        self.assertEqual(len(parsed), 3)

    # ------------------------------------------------------------------
    # (5) non_moss_check.py pass/fail for Anima & NovelAI
    # ------------------------------------------------------------------
    def test_05_non_moss_check_anima_and_novelai_pass_fail(self):
        self.assertTrue(NON_MOSS_CHECK_PATH.is_file(), "scripts/non_moss_check.py must exist")

        def _run_check(engine: str, text: str) -> subprocess.CompletedProcess[str]:
            with tempfile.NamedTemporaryFile("w", suffix=".txt", encoding="utf-8", delete=False) as tf:
                tf.write(text)
                tmp_path = Path(tf.name)
            try:
                return subprocess.run(
                    [sys.executable, "-B", str(NON_MOSS_CHECK_PATH), "--engine", engine, str(tmp_path)],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                )
            finally:
                tmp_path.unlink(missing_ok=True)

        anima_ok = (
            "masterpiece, best quality, score_7, year 2025, newest, highres, safe, "
            "1girl, solo, short black hair, oversized olive shirt, dark shorts, sneakers, "
            "convenience store, wet asphalt, night, after rain, rim light, looking away. "
            "Standing outside a quiet convenience store at night, she opens a popsicle wrapper."
        )
        self.assertEqual(_run_check("anima", anima_ok).returncode, 0)

        anima_break = anima_ok + " BREAK 1girl, red scarf, standing far behind"
        self.assertNotEqual(_run_check("anima", anima_break).returncode, 0)

        anima_over = anima_ok + " " + " ".join(["blue sky"] * 180)
        self.assertNotEqual(_run_check("anima", anima_over).returncode, 0)

        nai_ok = (
            "[Base Prompt]\n"
            "1.2::cinematic night street::, convenience store, wet asphalt, cool fluorescent light\n\n"
            "[Character 1]\n"
            "1girl, short black hair, oversized olive shirt, looking away\n\n"
            "[UC]\n"
            "lowres, bad anatomy, extra fingers, watermark\n"
        )
        self.assertEqual(_run_check("novelai", nai_ok).returncode, 0)

        nai_curly = nai_ok.replace("1.2::cinematic night street::", "{{cinematic night street}}")
        self.assertNotEqual(_run_check("novelai", nai_curly).returncode, 0)

        nai_moss_leak = nai_ok + '\n{"bbox_coord_space":"abs_centralized","bbox_format":"yxyx"}\n'
        self.assertNotEqual(_run_check("novelai", nai_moss_leak).returncode, 0)

    # ------------------------------------------------------------------
    # (6) bank_manage.py migrate --bank all --dry-run idempotency
    # ------------------------------------------------------------------
    def test_06_bank_manage_migrate_dry_run_idempotency(self):
        user_bank = REFS_DIR / "user_bank.json"
        starter_bank = REFS_DIR / "starter_bank.json"
        orig_user_sha = hashlib.sha256(user_bank.read_bytes()).hexdigest()
        orig_starter_sha = hashlib.sha256(starter_bank.read_bytes()).hexdigest()

        cmd = [
            sys.executable, "-B", str(BANK_MANAGE_PATH),
            "migrate", "--bank", "all", "--dry-run", "--tag-explicit-medium",
        ]
        run1 = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(run1.returncode, 0, f"First migrate --dry-run failed: {run1.stderr}")
        self.assertEqual(hashlib.sha256(user_bank.read_bytes()).hexdigest(), orig_user_sha)
        self.assertEqual(hashlib.sha256(starter_bank.read_bytes()).hexdigest(), orig_starter_sha)

        run2 = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(run2.returncode, 0, f"Second migrate --dry-run failed: {run2.stderr}")
        self.assertEqual(hashlib.sha256(user_bank.read_bytes()).hexdigest(), orig_user_sha)
        self.assertEqual(hashlib.sha256(starter_bank.read_bytes()).hexdigest(), orig_starter_sha)
        self.assertEqual(run1.stdout, run2.stdout, "migrate --dry-run output must be idempotent across runs")


    # ------------------------------------------------------------------
    # (7) bank_manage.py recall 4-dimension matching & --style-free
    # ------------------------------------------------------------------
    def test_07_bank_manage_recall_4d_and_style_free(self):
        cmd = [
            sys.executable, "-B", str(BANK_MANAGE_PATH),
            "recall", "--mood", "孤寂", "--lighting", "雨夜", "--style-free", "--top", "3", "--json",
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", check=True)
        items = json.loads(res.stdout)
        self.assertGreaterEqual(len(items), 1, "4D recall must return at least 1 match for 孤寂+雨夜")
        self.assertLessEqual(len(items), 3)
        for it in items:
            tags_low = [str(t).lower() for t in it.get("tags", [])]
            self.assertNotIn("explicit-medium", tags_low, f"--style-free leaked explicit-medium entry: {it['id']}")
            self.assertGreater(it["relevance_score"], 0)

    # ------------------------------------------------------------------
    # (8) ignite_roll.py --lane skeleton --exclude-tag explicit-medium
    # ------------------------------------------------------------------
    def test_08_ignite_roll_exclude_tag_explicit_medium(self):
        cmd = [
            sys.executable, "-B", str(IGNITE_ROLL_PATH),
            "--lane", "skeleton", "--bank", "starter",
            "--exclude-tag", "explicit-medium", "--count", "6", "--seed", "7", "--json",
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", check=True)
        items = json.loads(res.stdout)
        self.assertGreaterEqual(len(items), 1)
        for it in items:
            tags_low = [str(t).lower() for t in it.get("tags", [])]
            self.assertNotIn("explicit-medium", tags_low, f"--exclude-tag leaked explicit-medium entry: {it['id']}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
