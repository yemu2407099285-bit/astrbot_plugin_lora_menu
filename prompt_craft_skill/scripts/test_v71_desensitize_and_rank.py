#!/usr/bin/env python3
"""v7.1 targeted test suite: smart desensitize, weight schema compatibility, and weighted rolling.

Pure Python 3 stdlib `unittest` (zero external dependencies, Windows `-B` UTF-8 safe).

Contracts covered:
1. `bank_manage.py desensitize <in.json> --out <out.json>` (isolated in temp dir, never mutating real banks):
   - strips banned quality/tag-soup words and explicit character traits;
   - injects a valid de-characterized subject placeholder (`[SUBJECT_1]` or `[SUBJECT_GROUP]`);
   - preserves scene/photographic skeleton context and produces schema-valid output;
   - fails cleanly on missing input file.
2. `bank_manage.validate_entry` weight extension fields (`rating`, `uses`) and 326-entry bank compatibility:
   - accepts valid 5-field entry with `rating: 4.5, uses: 3` (and boundary values);
   - rejects out-of-range or invalid-type `rating` (e.g., `9.9`, `-0.5`, `"high"`) and `uses` (e.g., `-1`, `1.5`, `"three"`);
   - preserves backward compatibility for legacy 5-field entries omitting `rating`/`uses`;
   - verifies `bank_manage.py validate` passes with 0 errors on the full 326-entry real bank.
3. `ignite_roll.py --weighted`:
   - `ignite_roll.py --lane skeleton --weighted --count 3` exits 0 and emits valid cards (text and JSON);
   - supports `--grid-file` cooldown ledger in temp dir;
   - does not regress default unweighted `--lane skeleton` or default `--lane story` modes.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except Exception:
        pass

SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_ROOT = SCRIPTS_DIR.parent
REFERENCES_DIR = SKILL_ROOT / "references"
STARTER_BANK_PATH = REFERENCES_DIR / "starter_bank.json"
USER_BANK_PATH = REFERENCES_DIR / "user_bank.json"

VALID_SUBJECT_PLACEHOLDERS = ("[SUBJECT_1]", "[SUBJECT_GROUP]")


def run_py(
    script_name: str,
    args: list[str],
    *,
    cwd: Path | str | None = None,
    timeout: int = 30,
) -> subprocess.CompletedProcess[str]:
    """Run a skill script via `python3 -B` with UTF-8 stdio."""
    script_path = SCRIPTS_DIR / script_name
    if not script_path.is_file():
        raise AssertionError(f"Required script not found: {script_path}")
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return subprocess.run(
        [sys.executable, "-B", str(script_path), *args],
        cwd=str(cwd) if cwd is not None else str(SKILL_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=timeout,
    )


def load_bank_manage_module():
    """Import scripts/bank_manage.py directly without relying on working directory."""
    mod_path = SCRIPTS_DIR / "bank_manage.py"
    spec = importlib.util.spec_from_file_location("bank_manage_v71_test", mod_path)
    if spec is None or spec.loader is None:
        raise AssertionError(f"Failed to load spec for {mod_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def sha256_file(path: Path) -> str:
    if not path.is_file():
        return "<missing>"
    return hashlib.sha256(path.read_bytes()).hexdigest()


def extract_single_entry(payload: Any) -> dict[str, Any]:
    """Extract a single entry dict from either a dict or a 1-element list."""
    if isinstance(payload, dict):
        return payload
    if isinstance(payload, list) and len(payload) == 1 and isinstance(payload[0], dict):
        return payload[0]
    raise AssertionError(f"Expected a JSON object (or 1-item list of object), got: {type(payload).__name__}")


def make_base_5field_entry(**overrides: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "id": "U999",
        "title": "Rainy Concrete Platform Study",
        "lane": "film",
        "caption_blueprint": (
            "Matte 35mm film still of [SUBJECT_1] standing on a wet concrete railway platform "
            "under cool overcast rain, subtle sodium station lamp reflections."
        ),
        "tags": ["35mm", "rain", "platform"],
    }
    entry.update(overrides)
    return entry


class TestV71Desensitize(unittest.TestCase):
    """Contract 1: `bank_manage.py desensitize` in isolated temp directory."""

    def setUp(self) -> None:
        self._user_bank_hash_before = sha256_file(USER_BANK_PATH)
        self._starter_bank_hash_before = sha256_file(STARTER_BANK_PATH)

    def tearDown(self) -> None:
        self.assertEqual(
            sha256_file(USER_BANK_PATH),
            self._user_bank_hash_before,
            "Real references/user_bank.json must NEVER be modified by desensitize tests",
        )
        self.assertEqual(
            sha256_file(STARTER_BANK_PATH),
            self._starter_bank_hash_before,
            "Real references/starter_bank.json must NEVER be modified by desensitize tests",
        )

    def test_desensitize_strips_character_traits_and_banned_words(self) -> None:
        dirty_draft = {
            "id": "U_DIRTY_01",
            "title": "Rainy Platform Dirty Draft",
            "lane": "film",
            "caption_blueprint": (
                "masterpiece, anime girl with silver-white hair, crimson eyes, "
                "floating cyan halo, wearing sailor school uniform on a rainy 35mm platform"
            ),
            "tags": ["35mm", "rain", "platform"],
        }

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            in_path = tmp_dir / "dirty_in.json"
            out_path = tmp_dir / "clean_out.json"
            in_path.write_text(json.dumps(dirty_draft, ensure_ascii=False, indent=2), encoding="utf-8")

            res = run_py(
                "bank_manage.py",
                ["desensitize", str(in_path), "--out", str(out_path)],
                cwd=tmp_dir,
            )
            combined = (res.stdout or "") + "\n" + (res.stderr or "")
            self.assertEqual(res.returncode, 0, f"bank_manage.py desensitize failed:\n{combined}")
            self.assertTrue(out_path.is_file(), f"Expected output file not created: {out_path}")

            out_payload = json.loads(out_path.read_text(encoding="utf-8"))
            entry = extract_single_entry(out_payload)
            bp = str(entry.get("caption_blueprint", ""))
            bp_lower = bp.lower()

            self.assertTrue(bp.strip(), "Desensitized caption_blueprint must not be empty")

            forbidden_fragments = (
                "masterpiece",
                "anime",
                "silver-white hair",
                "crimson eyes",
                "floating cyan halo",
                "sailor school uniform",
            )
            for frag in forbidden_fragments:
                self.assertNotIn(
                    frag,
                    bp_lower,
                    f"Forbidden term/trait '{frag}' leaked into desensitized caption_blueprint: {bp!r}",
                )

            self.assertTrue(
                any(tok in bp for tok in VALID_SUBJECT_PLACEHOLDERS),
                f"Desensitized caption_blueprint must contain [SUBJECT_1] or [SUBJECT_GROUP], got: {bp!r}",
            )

            # Anti-false-green: ensure scene/camera context was preserved rather than wiped blank
            self.assertTrue(
                ("platform" in bp_lower) or ("35mm" in bp_lower) or ("rainy" in bp_lower),
                f"Desensitized caption_blueprint unexpectedly lost scene context: {bp!r}",
            )

            # Desensitized entry must pass strict v7 schema validation
            bm = load_bank_manage_module()
            errs = bm.validate_entry(entry, origin="desensitized", strict_v7=True)
            self.assertEqual(errs, [], f"Desensitized entry failed strict validate_entry: {errs}")

    def test_desensitize_preserves_metadata_and_cleans_additional_tag_soup(self) -> None:
        dirty_draft = {
            "id": "U_DIRTY_02",
            "title": "Dusk Alleyway Draft",
            "lane": "light",
            "caption_blueprint": (
                "best quality, highres, 1girl with long pink hair and golden eyes "
                "walking down a wet brick alleyway under warm sodium streetlights"
            ),
            "tags": ["alley", "dusk", "sodium"],
        }

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            in_path = tmp_dir / "dirty_in2.json"
            out_path = tmp_dir / "clean_out2.json"
            in_path.write_text(json.dumps(dirty_draft, ensure_ascii=False, indent=2), encoding="utf-8")

            res = run_py(
                "bank_manage.py",
                ["desensitize", str(in_path), "--out", str(out_path)],
                cwd=tmp_dir,
            )
            combined = (res.stdout or "") + "\n" + (res.stderr or "")
            self.assertEqual(res.returncode, 0, f"bank_manage.py desensitize failed:\n{combined}")
            self.assertTrue(out_path.is_file(), f"Expected output file not created: {out_path}")

            entry = extract_single_entry(json.loads(out_path.read_text(encoding="utf-8")))
            bp = str(entry.get("caption_blueprint", ""))
            bp_lower = bp.lower()

            for frag in ("best quality", "highres", "1girl"):
                self.assertNotIn(frag, bp_lower, f"Tag-soup term '{frag}' leaked into output: {bp!r}")

            self.assertTrue(
                any(tok in bp for tok in VALID_SUBJECT_PLACEHOLDERS),
                f"Expected [SUBJECT_1] or [SUBJECT_GROUP] in desensitized blueprint, got: {bp!r}",
            )
            self.assertEqual(entry.get("lane"), "light")
            self.assertEqual(entry.get("tags"), ["alley", "dusk", "sodium"])

            bm = load_bank_manage_module()
            errs = bm.validate_entry(entry, origin="desensitized2", strict_v7=True)
            self.assertEqual(errs, [], f"Desensitized entry failed strict validate_entry: {errs}")

    def test_desensitize_missing_input_file_fails_nonzero(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            missing_in = tmp_dir / "does_not_exist.json"
            out_path = tmp_dir / "should_not_exist.json"

            res = run_py(
                "bank_manage.py",
                ["desensitize", str(missing_in), "--out", str(out_path)],
                cwd=tmp_dir,
            )
            self.assertNotEqual(res.returncode, 0, "desensitize must return non-zero on missing input file")
            self.assertFalse(out_path.exists(), "desensitize must not create output file when input is missing")



    def test_desensitize_preserves_man_made_compound_and_cleans_tags(self) -> None:
        draft = {
            "id": "U_COMPOUND_01",
            "title": "Harbor Pier Scene",
            "lane": "film",
            "caption_blueprint": "A lone girl standing on a man-made concrete pier at dusk.",
            "tags": ["anime", "1girl", "35mm", "harbor"],
        }
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            in_path = tmp_dir / "in.json"
            out_path = tmp_dir / "out.json"
            in_path.write_text(json.dumps(draft, ensure_ascii=False), encoding="utf-8")
            res = run_py("bank_manage.py", ["desensitize", str(in_path), "--out", str(out_path)], cwd=tmp_dir)
            self.assertEqual(res.returncode, 0, res.stderr)
            out_obj = extract_single_entry(json.loads(out_path.read_text(encoding="utf-8")))
            bp = out_obj["caption_blueprint"].lower()
            self.assertIn("man-made", bp)
            self.assertIn("[subject_1]", bp)
            self.assertNotIn("anime", [t.lower() for t in out_obj["tags"]])
            self.assertNotIn("1girl", [t.lower() for t in out_obj["tags"]])
            self.assertIn("35mm", out_obj["tags"])

    def test_rate_bump_and_weighted_bias(self) -> None:
        bm = load_bank_manage_module()
        high = make_base_5field_entry(id="U_HIGH", title="High Rated", rating=5.0, uses=0)
        low = make_base_5field_entry(id="U_LOW", title="Low Rated", rating=1.0, uses=10)
        self.assertEqual(bm.validate_entry(high), [])
        self.assertEqual(bm.validate_entry(low), [])
        ir_spec = importlib.util.spec_from_file_location("ignite_roll_v71_test", SCRIPTS_DIR / "ignite_roll.py")
        ir = importlib.util.module_from_spec(ir_spec)
        ir_spec.loader.exec_module(ir)
        w_high = ir.compute_skeleton_weight(high)
        w_low = ir.compute_skeleton_weight(low)
        unrated = make_base_5field_entry(id="U_UNRATED", title="Unrated")
        w_unrated = ir.compute_skeleton_weight(unrated)
        self.assertGreater(w_high, w_low)
        self.assertGreaterEqual(w_high, w_unrated * 3.0)

    def test_desensitize_preserves_optical_halo_while_stripping_character_halo(self) -> None:
        draft = {
            "id": "U_HALO_01",
            "title": "Backlit Optical Halo Study",
            "lane": "film",
            "caption_blueprint": (
                "An anime girl with a floating cyan halo standing in a golden halo of sunlight "
                "with a soft lens halo across damp 35mm film grain."
            ),
            "tags": ["35mm", "backlight"],
        }
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            in_path = tmp_dir / "halo_in.json"
            out_path = tmp_dir / "halo_out.json"
            in_path.write_text(json.dumps(draft, ensure_ascii=False), encoding="utf-8")
            res = run_py("bank_manage.py", ["desensitize", str(in_path), "--out", str(out_path)], cwd=tmp_dir)
            self.assertEqual(res.returncode, 0, res.stderr)
            out_obj = extract_single_entry(json.loads(out_path.read_text(encoding="utf-8")))
            bp = out_obj["caption_blueprint"].lower()
            self.assertNotIn("floating cyan halo", bp)
            self.assertIn("halo of sunlight", bp)
            self.assertIn("lens halo", bp)

    def test_desensitize_strips_source_caption_and_avoids_still_life_false_subject(self) -> None:
        raw_card = {
            "id": "U_PIPE_01",
            "title": "Rainy Bookstore Draft",
            "lane": "light",
            "caption": "masterpiece, 1girl with silver-haired twin tails wearing sailor collar on rainy street",
            "tags": ["35mm", "rain"],
        }
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            in_fp = tdir / "raw.json"
            out_fp = tdir / "clean.json"
            in_fp.write_text(json.dumps(raw_card, ensure_ascii=False), encoding="utf-8")
            res = run_py("bank_manage.py", ["desensitize", str(in_fp), "--out", str(out_fp)], cwd=tdir)
            self.assertEqual(res.returncode, 0, res.stderr)
            clean = extract_single_entry(json.loads(out_fp.read_text(encoding="utf-8")))
            self.assertNotIn("caption", clean, "desensitize must strip un-desensitized source caption")
            self.assertNotIn("silver-haired", clean["caption_blueprint"].lower())
            self.assertNotIn("sailor collar", clean["caption_blueprint"].lower())
            bm = load_bank_manage_module()
            self.assertEqual(bm.validate_entry(clean, origin="clean", strict_v7=True), [])


class TestV71WeightSchemaAndBankCompat(unittest.TestCase):
    """Contract 2: weight extension fields (`rating`, `uses`) and 326-entry real bank compatibility."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.bm = load_bank_manage_module()

    def test_validate_entry_accepts_valid_rating_and_uses(self) -> None:
        entry = make_base_5field_entry(rating=4.5, uses=3)
        errs_strict = self.bm.validate_entry(entry, origin="user", strict_v7=True)
        errs_compat = self.bm.validate_entry(entry, origin="user", strict_v7=False)
        self.assertEqual(errs_strict, [], f"Valid rating=4.5, uses=3 rejected in strict_v7: {errs_strict}")
        self.assertEqual(errs_compat, [], f"Valid rating=4.5, uses=3 rejected in compat mode: {errs_compat}")

        # Boundary valid values
        for rating_val, uses_val in ((1.0, 0), (5.0, 12), (3, 1)):
            e = make_base_5field_entry(rating=rating_val, uses=uses_val)
            errs = self.bm.validate_entry(e, origin="user", strict_v7=True)
            self.assertEqual(
                errs,
                [],
                f"Boundary valid rating={rating_val}, uses={uses_val} unexpectedly failed: {errs}",
            )

    def test_validate_entry_rejects_invalid_rating(self) -> None:
        for bad_rating in (9.9, -0.5, "high"):
            entry = make_base_5field_entry(rating=bad_rating, uses=2)
            errs_strict = self.bm.validate_entry(entry, origin="user", strict_v7=True)
            errs_compat = self.bm.validate_entry(entry, origin="user", strict_v7=False)
            self.assertTrue(
                len(errs_strict) > 0,
                f"Invalid rating={bad_rating!r} must be rejected in strict_v7=True",
            )
            self.assertTrue(
                len(errs_compat) > 0,
                f"Invalid rating={bad_rating!r} must be rejected in strict_v7=False",
            )
            self.assertTrue(
                any("rating" in e.lower() for e in errs_strict),
                f"Error message for rating={bad_rating!r} should reference 'rating', got: {errs_strict}",
            )

    def test_validate_entry_rejects_invalid_uses(self) -> None:
        for bad_uses in (-1, 1.5, "three"):
            entry = make_base_5field_entry(rating=4.0, uses=bad_uses)
            errs_strict = self.bm.validate_entry(entry, origin="user", strict_v7=True)
            errs_compat = self.bm.validate_entry(entry, origin="user", strict_v7=False)
            self.assertTrue(
                len(errs_strict) > 0,
                f"Invalid uses={bad_uses!r} must be rejected in strict_v7=True",
            )
            self.assertTrue(
                len(errs_compat) > 0,
                f"Invalid uses={bad_uses!r} must be rejected in strict_v7=False",
            )
            self.assertTrue(
                any("uses" in e.lower() for e in errs_strict),
                f"Error message for uses={bad_uses!r} should reference 'uses', got: {errs_strict}",
            )

    def test_validate_entry_backward_compat_without_rating_or_uses(self) -> None:
        entry = make_base_5field_entry()
        self.assertNotIn("rating", entry)
        self.assertNotIn("uses", entry)
        errs_strict = self.bm.validate_entry(entry, origin="user", strict_v7=True)
        errs_compat = self.bm.validate_entry(entry, origin="user", strict_v7=False)
        self.assertEqual(errs_strict, [], f"Legacy 5-field entry without rating/uses rejected (strict): {errs_strict}")
        self.assertEqual(errs_compat, [], f"Legacy 5-field entry without rating/uses rejected (compat): {errs_compat}")

    def test_validate_full_326_real_bank_zero_errors(self) -> None:
        starter = json.loads(STARTER_BANK_PATH.read_text(encoding="utf-8"))
        user = json.loads(USER_BANK_PATH.read_text(encoding="utf-8"))
        total = len(starter) + len(user)
        # 公开版（public-lite）不带私人库：user_bank 为空时只有骨架库 starter，
        # 「完整真库 ≥326 条」这条档位不适用，仍校验 validate 能过、计数对得上。
        if not user:
            self.assertGreaterEqual(total, 1, f"starter bank is empty: {STARTER_BANK_PATH}")
        else:
            self.assertGreaterEqual(
                total,
                326,
                f"Expected >= 326 total entries in real bank (starter={len(starter)}, user={len(user)}), got {total}",
            )

        res = run_py("bank_manage.py", ["validate"])
        combined = (res.stdout or "") + "\n" + (res.stderr or "")
        self.assertEqual(res.returncode, 0, f"bank_manage.py validate failed on {total}-entry bank:\n{combined}")
        self.assertIn("[VALIDATE PASS]", res.stdout, f"Missing [VALIDATE PASS] banner:\n{combined}")
        self.assertIn(str(total), res.stdout, f"Expected total count {total} in validate output:\n{combined}")
        self.assertIn("0 错误", res.stdout, f"Expected '0 错误' in validate output:\n{combined}")


class TestV71IgniteRollWeighted(unittest.TestCase):
    """Contract 3: `ignite_roll.py --weighted` and default unweighted regression checks."""

    def test_ignite_roll_weighted_cli_text_output(self) -> None:
        res = run_py("ignite_roll.py", ["--lane", "skeleton", "--weighted", "--count", "3"])
        combined = (res.stdout or "") + "\n" + (res.stderr or "")
        self.assertEqual(res.returncode, 0, f"ignite_roll.py --weighted failed:\n{combined}")
        self.assertNotIn("unrecognized arguments", combined.lower())
        self.assertNotIn("未匹配到可用去角色骨架", res.stdout)
        self.assertGreaterEqual(
            res.stdout.count("英文蓝图:"),
            3,
            f"Expected 3 rolled skeleton cards in text output, got:\n{res.stdout}",
        )

    def test_ignite_roll_weighted_cli_json_and_cooldown_grid(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            grid_path = Path(tmp) / "weighted_grid.json"
            res = run_py(
                "ignite_roll.py",
                [
                    "--lane",
                    "skeleton",
                    "--weighted",
                    "--count",
                    "3",
                    "--seed",
                    "42",
                    "--grid-file",
                    str(grid_path),
                    "--json",
                ],
            )
            combined = (res.stdout or "") + "\n" + (res.stderr or "")
            self.assertEqual(res.returncode, 0, f"ignite_roll.py --weighted --json failed:\n{combined}")

            cards = json.loads(res.stdout)
            self.assertIsInstance(cards, list)
            self.assertEqual(len(cards), 3, f"Expected exactly 3 cards, got {len(cards)}")

            ids = [c.get("id") for c in cards]
            self.assertEqual(len(set(ids)), 3, f"Expected 3 distinct card IDs, got: {ids}")
            for idx, card in enumerate(cards, start=1):
                self.assertEqual(card.get("lane"), "skeleton")
                self.assertEqual(card.get("index"), idx)
                self.assertTrue(str(card.get("id", "")).strip(), f"Card #{idx} missing id")
                self.assertTrue(
                    str(card.get("caption_blueprint", "")).strip(),
                    f"Card #{idx} missing caption_blueprint",
                )

            self.assertTrue(grid_path.is_file(), "Expected --grid-file ledger to be written")
            grid_data = json.loads(grid_path.read_text(encoding="utf-8"))
            self.assertIsInstance(grid_data, dict)

    def test_ignite_roll_default_unweighted_modes_not_regressed(self) -> None:
        # 1. Default unweighted skeleton lane
        res_skel = run_py("ignite_roll.py", ["--lane", "skeleton", "--count", "3", "--seed", "42", "--json"])
        self.assertEqual(
            res_skel.returncode,
            0,
            f"Unweighted --lane skeleton regressed:\n{res_skel.stdout}\n{res_skel.stderr}",
        )
        skel_cards = json.loads(res_skel.stdout)
        self.assertIsInstance(skel_cards, list)
        self.assertEqual(len(skel_cards), 3)
        self.assertEqual(len({c.get("id") for c in skel_cards}), 3)
        for card in skel_cards:
            self.assertEqual(card.get("lane"), "skeleton")
            self.assertTrue(str(card.get("caption_blueprint", "")).strip())

        # 2. Default story lane (no --lane, no --weighted)
        res_story = run_py("ignite_roll.py", ["--count", "3", "--seed", "42", "--json"])
        self.assertEqual(
            res_story.returncode,
            0,
            f"Default story lane regressed:\n{res_story.stdout}\n{res_story.stderr}",
        )
        story_cards = json.loads(res_story.stdout)
        self.assertIsInstance(story_cards, list)
        self.assertEqual(len(story_cards), 3)
        for card in story_cards:
            self.assertEqual(card.get("lane"), "story")
            self.assertTrue(str(card.get("breach", "")).strip())
            self.assertTrue(str(card.get("skin", "")).strip())


if __name__ == "__main__":
    unittest.main(verbosity=2)
