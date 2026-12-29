#!/usr/bin/env python3
"""v11.0 (cumulative tier & generalization suite) Generalization, Style-Free --swap, and S/M/L Resolution Tier regression tests."""

from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import align_bboxes  # noqa: E402
import health_check  # noqa: E402
import lint as lint_mod  # noqa: E402


def _clean_style_free_swap_draft() -> dict:
    """Return a clean S-tier (832x1248) 100% Style-Free --swap Spatial draft."""
    return {
        "width": 832,
        "height": 1248,
        "bbox_coord_space": "abs",
        "bbox_format": "xyxy",
        "summary": {
            "meta": ["quiet sunlit courtyard", "warm late afternoon daylight"],
            "canvas": "single",
            "caption": (
                "Eye-level medium full framing inside a quiet sunlit courtyard in late afternoon, "
                "low warm side key light from viewer's right casting crisp diagonal shadows across weathered stone paving, "
                "weathered brick wall softly out of focus in the far background."
            ),
        },
        "items": [
            {
                "label": "character",
                "bbox": [224, 192, 608, 1184],
                "caption": (
                    "Young woman with slender proportions standing slightly right of center in three-quarter view facing viewer's left, "
                    "dark pleated skirt and cream knit cardigan, right arm (viewer's left) resting along her side, "
                    "left arm (viewer's right) holding a canvas tote, crisp shadow cutoff across her left cheek and collar, "
                    "leather loafers planted squarely on dry stone paving."
                ),
            }
        ],
    }


class TestV75GeneralizationAndTiers(unittest.TestCase):
    def test_01_sml_canonical_resolutions_32px_aligned_and_align_bboxes_s_tier(self):
        canonical = [
            # S-tier (~1.0M px)
            (1024, 1024), (832, 1248), (896, 1152), (896, 1120), (1248, 832), (1344, 768), (768, 1344),
            # M-tier (~1.3M-1.5M px)
            (960, 1440), (1024, 1280), (1280, 960), (1440, 960),
            # L-tier (~1.6M-2.0M px)
            (1024, 1536), (1088, 1440), (1152, 1536), (1344, 1344), (832, 1664),
        ]
        for w, h in canonical:
            self.assertEqual(w % 32, 0, f"Width {w} not 32px-aligned")
            self.assertEqual(h % 32, 0, f"Height {h} not 32px-aligned")
            self.assertEqual((w // 2) % 16, 0, f"Half-width {w//2} not 16px-aligned")
            self.assertEqual((h // 2) % 16, 0, f"Half-height {h//2} not 16px-aligned")
        self.assertEqual((align_bboxes.DEFAULT_BASE_W, align_bboxes.DEFAULT_BASE_H), (1248, 832))
        self.assertEqual(align_bboxes.DEFAULT_AREA, 1248 * 832)

    def test_02_starter_bank_simple_seeds_downtiered_to_s_tier(self):
        simple_ids = {
            "F42", "F62", "F69", "F72", "F73", "F75", "F76", "F77", "F81",
            "G16", "G54", "C38", "C51", "C58", "C62", "C63", "C66", "C67", "C69", "C72",
            "NL01", "NL03",
        }
        sb = json.loads((ROOT / "references" / "starter_bank.json").read_text(encoding="utf-8"))
        entries = sb.get("entries", sb) if isinstance(sb, dict) else sb
        found = 0
        for e in entries:
            if e.get("id") in simple_ids:
                found += 1
                w, h = (int(x) for x in e["size"].lower().split("x"))
                self.assertEqual(w % 32, 0, f"{e['id']} width {w} not %32")
                self.assertEqual(h % 32, 0, f"{e['id']} height {h} not %32")
                self.assertLessEqual(w * h, 1_100_000, f"{e['id']} area {w*h} exceeds S-tier ceiling")
        self.assertEqual(found, 22)

    def test_03_gate1_pin_vertical_hint_uses_32px_tiers_not_1088x1456(self):
        d = _clean_style_free_swap_draft()
        d["width"], d["height"] = 1248, 832
        d["items"][0]["bbox"] = [256, 128, 768, 768]
        rows = lint_mod.lint(d, mode="spatial", intents={"pin"})
        pin_hints = [h for g, sev, m, h in rows if g == 1 and "Pinterest" in m]
        self.assertTrue(pin_hints, f"Expected Gate 1 Pinterest horizontal WARN, got {rows}")
        self.assertNotIn("1456", pin_hints[0])
        self.assertIn("832×1248", pin_hints[0])

    def test_04_swap_blocks_style_words_in_summary_caption(self):
        d = _clean_style_free_swap_draft()
        d["summary"]["caption"] = "Candid 35mm analog film photograph in a sunlit courtyard with crisp shadows."
        rows = lint_mod.lint(d, mode="spatial", intents={"swap"})
        fails = [m for g, sev, m, _ in rows if g == 14 and sev == lint_mod.FAIL]
        self.assertTrue(any("summary.caption" in m for m in fails), f"Expected summary.caption FAIL, got {rows}")

    def test_05_swap_blocks_style_words_in_summary_meta(self):
        d = _clean_style_free_swap_draft()
        d["summary"]["meta"] = ["watercolor illustration", "late afternoon"]
        rows = lint_mod.lint(d, mode="spatial", intents={"swap"})
        fails = [m for g, sev, m, _ in rows if g == 14 and sev == lint_mod.FAIL]
        self.assertTrue(any("summary.meta" in m for m in fails), f"Expected summary.meta FAIL, got {rows}")

    def test_06_swap_blocks_style_words_in_items_caption(self):
        d = _clean_style_free_swap_draft()
        d["items"][0]["caption"] += " Rendered with visible brushstrokes and crisp cel-shaded shadows."
        rows = lint_mod.lint(d, mode="spatial", intents={"swap"})
        fails = [m for g, sev, m, _ in rows if g == 14 and sev == lint_mod.FAIL]
        self.assertTrue(any("items[0].caption" in m for m in fails), f"Expected items[0].caption FAIL, got {rows}")

    def test_07_swap_keep_style_intent_opts_in_across_all_fields(self):
        d = _clean_style_free_swap_draft()
        d["summary"]["meta"] = ["editorial photography", "analog film"]
        d["summary"]["caption"] = "Candid 35mm film photograph in a sunlit courtyard with fine film grain and crisp shadows."
        d["items"][0]["caption"] += " Visible brushstrokes along the wool texture."
        rows = lint_mod.lint(d, mode="spatial", intents={"swap", "keep_style"})
        style_fails = [m for g, sev, m, _ in rows if g == 14 and sev == lint_mod.FAIL and "劫持词" in m]
        self.assertEqual(style_fails, [], f"keep_style must clear style-hijack FAILs, got {style_fails}")

    def test_08_swap_exempts_physical_props_like_framed_photo_or_camera(self):
        d = _clean_style_free_swap_draft()
        d["summary"]["caption"] += " A framed photograph hanging on the brick wall and a vintage film camera resting on a stone bench."
        d["items"][0]["caption"] += " Carrying a manga volume and an oil painting hanging behind her shoulder."
        rows = lint_mod.lint(d, mode="spatial", intents={"swap"})
        style_fails = [m for g, sev, m, _ in rows if g == 14 and sev == lint_mod.FAIL and "劫持词" in m]
        self.assertEqual(style_fails, [], f"Physical props should not trigger style-hijack FAIL: {style_fails}")

    def test_09_clean_style_free_swap_passes_zero_fail(self):
        d = _clean_style_free_swap_draft()
        d["summary"]["canvas"] = "collage"
        d["summary"]["caption"] = d["summary"]["caption"].replace("medium full framing", "medium close-up framing")
        d["items"][0]["bbox"] = [224, 192, 608, 1088]
        d["items"][0]["caption"] = (
            "Young woman with slender proportions cropped at thighs in three-quarter view facing viewer's left, "
            "cream knit cardigan, right arm (viewer's left) resting along her side, "
            "left arm (viewer's right) holding a canvas tote, crisp shadow cutoff across her left cheek and collar."
        )
        rows = lint_mod.lint(d, mode="spatial", intents={"swap"})
        fails = [r for r in rows if r[1] == lint_mod.FAIL]
        self.assertEqual(fails, [], f"Clean Style-Free --swap draft should have 0 FAIL: {fails}")

    def test_10_gate12_generalized_name_and_tall_headgear_headroom(self):
        self.assertEqual(lint_mod.GATE_NAMES[12], "多主体区分与顶部净空")
        d = _clean_style_free_swap_draft()
        d["items"][0]["bbox"] = [224, 0, 608, 1184]
        d["items"][0]["caption"] = (
            "Young woman wearing a tall witch hat standing in three-quarter view facing viewer's left, "
            "right arm (viewer's left) lowered, left arm (viewer's right) holding a lantern, boots on stone."
        )
        rows = lint_mod.lint(d, mode="spatial", intents=set())
        warns = [m for g, sev, m, _ in rows if g == 12 and sev == lint_mod.WARN]
        self.assertTrue(any("顶部延展配饰" in m for m in warns), f"Expected Gate 12 tall-headgear headroom WARN, got {rows}")

    def test_11_anime_ip_pack_registered_and_complete(self):
        self.assertIn("references/anime-ip-pack.md", health_check.CORE_ASSETS)
        pack = (ROOT / "references" / "anime-ip-pack.md").read_text(encoding="utf-8")
        self.assertIn("user:danbooru-db", pack)
        self.assertIn("floating cleanly above the crown with clear air gap", pack)
        self.assertIn("睡姿", pack)

    def test_12_skill_budget_and_cross_genre_halo_hygiene(self):
        skill_lines = (ROOT / "SKILL.md").read_text(encoding="utf-8").splitlines()
        self.assertLessEqual(len(skill_lines), 80, f"SKILL.md exceeded 80 lines: {len(skill_lines)}")
        core_docs = [
            "SKILL.md",
            "references/director-core.md",
            "references/directing-tensions.md",
            "references/aesthetic-craft.md",
            "references/cinematic-lighting.md",
            "references/moss-layout.md",
            "references/reverse-engineer.md",
            "references/critique-and-rules.md",
        ]
        halo_hits = 0
        for rel in core_docs:
            txt = (ROOT / rel).read_text(encoding="utf-8")
            halo_hits += len(re.findall(r"(?i)光环|\bhalo\b", txt))
        self.assertLessEqual(halo_hits, 3, f"Universal core docs have too many halo/光环 hits ({halo_hits} > 3)")
        pf = json.loads((ROOT / "references" / "moss_pitfalls.json").read_text(encoding="utf-8"))
        self.assertLessEqual(len(pf), 24, f"moss_pitfalls.json exceeded 24 entries: {len(pf)}")


    def test_13_ignite_roll_matrix_lane_coherent_and_style_free(self):
        import ignite_roll
        rows = ignite_roll.roll_matrix(count=4, seed=42)
        self.assertEqual(len(rows), 4)
        for r in rows:
            self.assertEqual(r["lane"], "matrix")
            self.assertIn(r["time_regime"], ("day", "overcast", "dusk", "night"))
            w, h = (int(x) for x in r["recommended_size"].split("x"))
            self.assertEqual(w % 32, 0)
            self.assertEqual(h % 32, 0)
            blob = " ".join(str(v) for v in r.values()).lower()
            for banned in ("photograph", "cel-shaded", "anime", "film grain", "oil painting"):
                self.assertNotIn(banned, blob)

    def test_14_starter_bank_45_cross_genre_seeds_32px_aligned(self):
        sb = json.loads((ROOT / "references" / "starter_bank.json").read_text(encoding="utf-8"))
        entries = sb.get("entries", sb) if isinstance(sb, dict) else sb
        self.assertEqual(len(entries), 45)
        new_ids = {"ARCH01", "ARCH02", "STILL01", "STILL02", "LAND01", "LAND02", "POST01", "POST02"}
        found = {e["id"]: e for e in entries if e.get("id") in new_ids}
        self.assertEqual(set(found.keys()), new_ids)
        for sid, e in found.items():
            w, h = (int(x) for x in e["size"].lower().split("x"))
            self.assertEqual(w % 32, 0, f"{sid} width {w} not %32")
            self.assertEqual(h % 32, 0, f"{sid} height {h} not %32")

    def test_15_director_core_hourglass_and_three_plane_depth(self):
        dc = (ROOT / "references" / "director-core.md").read_text(encoding="utf-8")
        self.assertIn("沙漏三步创作流", dc)
        self.assertIn("Dirty Frame", dc)
        self.assertIn("纵深透气口", dc)
        self.assertIn("空气透视", dc)


if __name__ == "__main__":
    unittest.main(verbosity=2)
