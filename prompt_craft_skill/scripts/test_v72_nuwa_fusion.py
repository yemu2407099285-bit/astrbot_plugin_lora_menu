#!/usr/bin/env python3
"""v11.0 Nuwa Three-Specialist Fusion, Lint Hardening, Starter Bank & Delivery Edge-Case Regression Tests."""

from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")

SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import bank_manage
import batch_deliver
import compile_prompt
import deliver_prompt
import draft_archive
import lint


class TestV72NuwaFusion(unittest.TestCase):
    def test_pitfalls_p11_to_p21_exist_and_uniform_schema(self):
        import re as _re
        pit_path = SKILL_DIR / "references" / "moss_pitfalls.json"
        data = json.loads(pit_path.read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(data), 21)
        self.assertLessEqual(len(data), 24)
        by_id = {e["id"]: e for e in data}
        for pid in ("P11", "P12", "P13", "P14", "P15", "P16", "P17", "P18", "P19", "P20", "P21"):
            self.assertIn(pid, by_id)
        for e in data:
            self.assertIn("created_at", e, f"Missing created_at on {e['id']}")
        # Positive & negative regex checks for P17-P21
        samples = {
            "P17": ("poster with 3D arched chrome letters across the top", "flat 2D screenprinted matte ink lettering"),
            "P18": ("book cover with obi strip featuring a small barcode and tiny copy", "book cover with clean minimalist paper obi strip"),
            "P19": ("poster with stencil headline displaying a full sentence", "poster with bold 4-letter stencil cutout 'NOIR'"),
            "P20": ("figure barely touching the bold title edge", "character shoulder decisively overlapping 25% of the title"),
            "P21": ("portrait with raised hands in the air", "portrait with right hand gripping the canvas bag strap"),
        }
        for pid, (pos, neg) in samples.items():
            pat = _re.compile(by_id[pid]["pattern"], _re.IGNORECASE)
            self.assertIsNotNone(pat.search(pos), f"{pid} should match: {pos}")
            self.assertIsNone(pat.search(neg), f"{pid} should not match: {neg}")

    def test_gate10_japanese_film_poster_warns_and_clean_passes(self):
        bad = {"caption": "vertical japanese film poster of a rainy street with bold title 'RAIN' leaving the rest of the paper bare"}
        res = lint.lint_draft(bad, mode="light", record_pitfall_hits=False)
        self.assertTrue(any(f[0] == 10 and f[1] == "WARN" and "phantom credits" in (f[2] + " " + f[3]) for f in res))

        clean = {"caption": "minimalist literary book cover photograph of a quiet coastal bench with bold title 'QUIET TIDE' in a single horizontal line, leaving the rest of the paper bare"}
        res_clean = lint.lint_draft(clean, mode="light", record_pitfall_hits=False)
        self.assertFalse(any("phantom credits" in (f[2] + " " + f[3]) for f in res_clean))

    def test_gate3_twilight_directional_warm_skin_warns_and_exempts_practical(self):
        bad = {"caption": "evening twilight cafe window scene with directional light across warm skin tones and dark wooden shelves"}
        res = lint.lint_draft(bad, mode="light", record_pitfall_hits=False)
        self.assertTrue(any(f[0] == 3 and f[1] == "WARN" and "暮色" in (f[2] + " " + f[3]) for f in res))

        exempt = {"caption": "evening twilight cafe window scene with directional light from a tungsten streetlamp across warm skin tones"}
        res_ok = lint.lint_draft(exempt, mode="light", record_pitfall_hits=False)
        self.assertFalse(any(f[0] == 3 and "暮色" in (f[2] + " " + f[3]) for f in res_ok))

    def test_gate3_overhead_cam_negation_and_post_light_exempt(self):
        bad = {"caption": "overhead shot of a courtyard with stone benches and autumn leaves"}
        res_bad = lint.lint_draft(bad, mode="light", record_pitfall_hits=False)
        self.assertTrue(any(f[0] == 3 and f[1] == "FAIL" and "overhead" in (f[2] + " " + f[3]) for f in res_bad))

        ok1 = {"caption": "eye-level portrait not looking straight down, gentle overcast daylight"}
        ok2 = {"caption": "interior corridor lit by directly overhead fluorescent lamp casting soft shadows"}
        for d in (ok1, ok2):
            r = lint.lint_draft(d, mode="light", record_pitfall_hits=False)
            self.assertFalse(any(f[0] == 3 and "overhead" in (f[2] + " " + f[3]) for f in r))

    def test_gate4_single_mm_warn_not_duplicated(self):
        d = {"caption": "candid street photograph shot on 35mm lens in quiet afternoon daylight with crisp shadows"}
        res = lint.lint_draft(d, mode="light", record_pitfall_hits=False)
        mm_warns = [f for f in res if f[0] == 4 and "毫米数" in (f[2] + " " + f[3])]
        self.assertEqual(len(mm_warns), 1)

    def test_gate10_spiked_lettering_and_multiword_poster_title(self):
        bad = {"caption": "dark poster featuring spiked lettering reading 'PULSE' with chrome reflections"}
        res = lint.lint_draft(bad, mode="light", record_pitfall_hits=False)
        self.assertTrue(any(f[0] == 10 and "spiked lettering" in (f[2] + " " + f[3]) for f in res))

        long_title_draft = {
            "width": 1024, "height": 1536,
            "summary": {"caption": "minimalist poster on pale laid paper with quiet bench below"},
            "items": [
                {"label": "text", "bbox": [64, 96, 896, 256], "text": "THE VERY LONG POSTER TITLE HERE", "caption": "bold dark slate title across top"}
            ],
        }
        res_lt = lint.lint_draft(long_title_draft, mode="spatial", record_pitfall_hits=False)
        self.assertTrue(any(f[0] == 10 and "单框过长" in (f[2] + " " + f[3]) for f in res_lt))

    def test_delivery_control_chars_windows_names_and_nan_bbox(self):
        for ch in ("\x0b", "\x0c", "\x85", "\u2028"):
            with self.assertRaises(ValueError):
                compile_prompt.compile_prompt({"caption": f"hello{ch}world"})
            sanitized = deliver_prompt._sanitize_title(f"Title{ch}Split")
            self.assertEqual(len(sanitized.splitlines()), 1)
            sanitized_b = batch_deliver._sanitize_title(f"Title{ch}Split")
            self.assertEqual(len(sanitized_b.splitlines()), 1)

        with self.assertRaises(ValueError):
            draft_archive._sanitize_batch_id("CON")
        self.assertFalse(draft_archive._bbox_equal([float("nan"), 0, 10, 10], [float("nan"), 0, 10, 10]))

    def test_new_starter_bank_entries_pass_bank_validate_and_lint(self):
        sb_path = SKILL_DIR / "references" / "starter_bank.json"
        sb = json.loads(sb_path.read_text(encoding="utf-8"))
        by_id = {e["id"]: e for e in sb}
        for sid in ("EA01", "EA02", "NL01", "NL02", "NL03", "KT01", "KT02"):
            self.assertIn(sid, by_id)
            entry = by_id[sid]
            errs = bank_manage.validate_entry(entry, origin="starter", strict_v7=True)
            self.assertEqual(errs, [], f"{sid} failed bank_manage.validate_entry: {errs}")
            cap = (
                entry["caption_blueprint"]
                .replace("[SUBJECT_1]", "a calm local artisan")
                .replace("{{TITLE_TEXT}}", "'QUIET TIDE'")
                .replace("{{OUTFIT_SLOT}}", "charcoal wool coat")
            )
            self.assertLessEqual(len(cap.split()), 130, f"{sid} exceeds 130 words")
            res = lint.lint_draft({"caption": cap}, mode="light", record_pitfall_hits=False)
            fails = [f for f in res if f[1] == "FAIL"]
            self.assertEqual(fails, [], f"{sid} had lint FAILs: {fails}")

    def test_doc_parity_and_new_reference_cards_exist(self):
        skill_md = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
        readme_md = (SKILL_DIR / "README.md").read_text(encoding="utf-8")
        self.assertIn("v11.0", skill_md)
        self.assertIn("v11.0", readme_md)
        self.assertNotIn("四引擎", readme_md)
        self.assertIn("Anima", readme_md)
        self.assertTrue((SKILL_DIR / "references" / "east-asian-poster.md").is_file())
        self.assertTrue((SKILL_DIR / "references" / "cinematic-lighting.md").is_file())
        self.assertTrue((SKILL_DIR / "references" / "kinetic-type-poster.md").is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)
