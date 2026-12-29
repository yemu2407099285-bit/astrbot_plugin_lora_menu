#!/usr/bin/env python3
"""prompt-craft v7.1 draft archive & surgical lock-diff regression test suite.

Pure Python 3 stdlib `unittest` (zero external dependencies, Windows `-B` UTF-8 safe).
All test artifacts are strictly isolated inside `tempfile.TemporaryDirectory`.

Covers:
1. `draft_archive.py` standalone CLI contracts:
   - `save` 2-draft batch -> returns valid `batch_id`; `list` lists that batch.
   - `find "Shot_2" --out <tmp>` -> accurately recovers draft #2 matching the original;
     searching a non-existent title returns non-zero.
   - `lock-diff --strict`:
     - 1-word surgical tweak in `items[0].caption` (BBox & `summary.caption` intact) -> exit 0.
     - Unexpected `items[0].bbox` change -> non-zero & reports `bbox_changed`.
     - Major rewrite of `summary.caption` -> non-zero & reports `summary_drift`.
   - `prune --keep 1` -> removes older batches and retains only the latest 1 batch.
2. `batch_deliver.py` v7.1 integration contracts:
   - `--archive-dir <tmp_arch>` -> stderr includes `Archive:`, batch file written,
     and `draft_archive.py find` immediately recovers the archived draft.
   - `--no-archive --archive-dir <tmp_arch>` -> archive directory stays empty.
   - `--lab --no-archive --no-record` -> relaxes aesthetic lint FAILs, while still
     hard-blocking intra-batch plain-text/JSON mixing (Zero-Mix) and double quotes.
"""

from __future__ import annotations

import copy
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except Exception:
        pass

SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_ROOT = SCRIPTS_DIR.parent


def run_py(
    script_name: str,
    args: list[str],
    *,
    cwd: Path | str | None = None,
    timeout: int = 30,
) -> subprocess.CompletedProcess[str]:
    """Execute a v7.1 script via `python3 -B` with strict UTF-8 stdio."""
    script_path = SCRIPTS_DIR / script_name
    if not script_path.is_file():
        raise AssertionError(f"Required v7.1 script not found: {script_path}")
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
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


def assert_not_argparse_error(
    tc: unittest.TestCase,
    res: subprocess.CompletedProcess[str],
    context: str,
) -> None:
    """Prevent CLI/argparse usage failures from masquerading as expected non-zero exits."""
    combined = ((res.stdout or "") + "\n" + (res.stderr or "")).lower()
    for bad_marker in (
        "unrecognized arguments",
        "invalid choice",
        "the following arguments are required",
        "expected one argument",
    ):
        tc.assertNotIn(
            bad_marker,
            combined,
            f"[{context}] Unexpected argparse failure (false-green guard):\n"
            f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}",
        )


def extract_batch_id(
    stdout: str,
    stderr: str,
    archive_dir: Path,
    known_ids: set[str] | None = None,
) -> str:
    """Extract and validate a newly created batch_id from CLI output and archive_dir."""
    known = known_ids or set()
    combined = (stdout or "") + "\n" + (stderr or "")

    # 1. Try structured JSON output if present
    stripped = (stdout or "").strip()
    if stripped.startswith("{"):
        try:
            payload = json.loads(stripped)
            if isinstance(payload, dict):
                cand = payload.get("batch_id") or payload.get("id")
                if isinstance(cand, str) and cand.strip():
                    return cand.strip()
        except json.JSONDecodeError:
            pass

    # 2. Match explicit labeled patterns in stdout/stderr
    for pattern in (
        r"batch_id\s*[:=]\s*([A-Za-z0-9_.-]+)",
        r"Archive\s*:\s*([A-Za-z0-9_.-]+)",
        r"saved\s+batch\s+([A-Za-z0-9_.-]+)",
        r"\b(\d{8}_\d{6}_[A-Za-z0-9]+)\b",
    ):
        m = re.search(pattern, combined, re.IGNORECASE)
        if m:
            return m.group(1).strip()

    # 3. Single-token stdout fallback
    lines = [ln.strip() for ln in (stdout or "").splitlines() if ln.strip()]
    if len(lines) == 1 and re.fullmatch(r"[A-Za-z0-9_.-]+", lines[0]):
        return lines[0]

    # 4. Cross-check against newly created file stems in archive_dir
    if archive_dir.is_dir():
        new_stems = sorted(
            p.stem for p in archive_dir.glob("*.json") if p.stem not in known
        )
        for stem in new_stems:
            if stem in combined:
                return stem

    raise AssertionError(
        f"Failed to extract valid batch_id from CLI output.\n"
        f"STDOUT:\n{stdout}\nSTDERR:\n{stderr}\n"
        f"ARCHIVE FILES: {[p.name for p in archive_dir.glob('*')] if archive_dir.is_dir() else []}"
    )


def make_spatial_draft_1() -> dict[str, Any]:
    """Return clean Spatial Layout draft #1 (1024x1536, abs/xyxy, zero lint FAILs)."""
    return {
        "width": 1024,
        "height": 1536,
        "bbox_coord_space": "abs",
        "bbox_format": "xyxy",
        "summary": {
            "meta": ["film photography", "coastal dusk"],
            "canvas": "single",
            "caption": (
                "Matte medium-format color negative film photograph with fine organic grain, "
                "muted slate blue and warm ochre 80/20 palette, overcast dusk light along a quiet "
                "concrete coastal pier with damp salt stains, weathered iron railings, and drifting sea mist."
            ),
        },
        "items": [
            {
                "label": "object",
                "bbox": [64, 128, 960, 1280],
                "caption": (
                    "Weathered concrete pier wall with peeling marine paint, rusted mooring bollard, "
                    "and faint wet tire streaks receding into cool coastal mist."
                ),
            },
            {
                "label": "character",
                "bbox": [320, 448, 704, 1408],
                "caption": (
                    "Young woman in a damp charcoal trench coat with windblown short dark hair, "
                    "right arm bent at the elbow holding a brass lantern by her hip, left arm hanging "
                    "relaxed at her side as she pauses mid-stride."
                ),
            },
        ],
    }


def make_spatial_draft_2() -> dict[str, Any]:
    """Return clean Spatial Layout draft #2 (1536x1024, distinct scene & BBox from draft #1)."""
    return {
        "width": 1536,
        "height": 1024,
        "bbox_coord_space": "abs",
        "bbox_format": "xyxy",
        "summary": {
            "meta": ["film photography", "mountain station"],
            "canvas": "single",
            "caption": (
                "Matte 35mm color negative film photograph with subtle grain, muted pine green and warm "
                "sandstone 80/20 palette, diffused morning haze over a rural timber railway platform "
                "with damp gravel tracks, weathered bench slats, and distant cedar slopes."
            ),
        },
        "items": [
            {
                "label": "object",
                "bbox": [96, 160, 1440, 896],
                "caption": (
                    "Weathered timber station canopy with chipped cedar fascia boards, enameled route board, "
                    "and damp concrete platform edge lining rusted steel rails."
                ),
            },
            {
                "label": "character",
                "bbox": [576, 320, 960, 960],
                "caption": (
                    "Traveler in an olive canvas field jacket with a scuffed leather satchel slung across "
                    "the right shoulder, right hand gripping the leather strap and left hand lifting a "
                    "brass pocket watch to eye level."
                ),
            },
        ],
    }


def make_light_draft(caption: str | None = None) -> dict[str, Any]:
    """Return a clean Light-track pure caption draft."""
    if caption is None:
        caption = (
            "Shot on 35mm matte color negative film with fine natural grain and subtle halation along "
            "specular edges. Quiet late-afternoon corner bookstore interior in muted cedar brown, "
            "off-white paper, and slate gray, with a single crimson bookmark as a small accent. "
            "A tall wooden ladder leans against warped oak shelves packed with clothbound books; "
            "warm low-angle sunlight cuts diagonally through a dusty transom window, illuminating "
            "floating paper lint and worn linoleum scuffs. Near the right third, a young woman in an "
            "olive knit cardigan reaches upward with her right hand to slide a hardcover back into "
            "place while her left hand steadies the ladder rail."
        )
    return {"caption": caption}


def write_batch_file(
    path: Path,
    entries: list[tuple[str, dict[str, Any], int | None, int | None]],
) -> Path:
    """Write a batch_deliver / draft_archive compatible JSON list file."""
    payload: list[dict[str, Any]] = []
    for title, draft, width, height in entries:
        wrapper: dict[str, Any] = {"title": title, "draft": draft}
        if width is not None:
            wrapper["width"] = width
        if height is not None:
            wrapper["height"] = height
        payload.append(wrapper)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


class TestDraftArchiveCLI(unittest.TestCase):
    """Standalone CLI contract tests for scripts/draft_archive.py."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.archive_dir = self.tmp_dir / "archive"
        self.archive_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _save_two_shot_batch(
        self,
        filename: str = "batch.json",
        title_1: str = "Shot_1",
        title_2: str = "Shot_2",
        known_ids: set[str] | None = None,
    ) -> tuple[str, dict[str, Any], dict[str, Any]]:
        draft_1 = make_spatial_draft_1()
        draft_2 = make_spatial_draft_2()
        batch_fp = write_batch_file(
            self.tmp_dir / filename,
            [
                (title_1, draft_1, 1024, 1536),
                (title_2, draft_2, 1536, 1024),
            ],
        )
        res = run_py(
            "draft_archive.py",
            ["save", str(batch_fp), "--archive-dir", str(self.archive_dir)],
        )
        self.assertEqual(
            res.returncode,
            0,
            f"draft_archive.py save failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}",
        )
        batch_id = extract_batch_id(res.stdout, res.stderr, self.archive_dir, known_ids=known_ids)
        self.assertTrue(batch_id, "Returned batch_id must be non-empty")
        return batch_id, draft_1, draft_2

    def test_save_two_drafts_and_list_shows_batch_id(self) -> None:
        batch_id, _, _ = self._save_two_shot_batch()

        # Verify archive file materialized inside isolated archive_dir
        archived_files = list(self.archive_dir.glob("*.json"))
        self.assertTrue(
            any(batch_id in p.name for p in archived_files),
            f"Expected archive file for batch_id={batch_id!r}, found: {[p.name for p in archived_files]}",
        )

        # Verify `list` includes the saved batch_id
        res_list = run_py(
            "draft_archive.py",
            ["list", "--archive-dir", str(self.archive_dir)],
        )
        self.assertEqual(
            res_list.returncode,
            0,
            f"draft_archive.py list failed:\nSTDOUT:\n{res_list.stdout}\nSTDERR:\n{res_list.stderr}",
        )
        self.assertIn(
            batch_id,
            res_list.stdout,
            f"`list` output must contain saved batch_id {batch_id!r}:\n{res_list.stdout}",
        )

    def test_find_shot2_matches_original_and_missing_returns_nonzero(self) -> None:
        _, draft_1, draft_2 = self._save_two_shot_batch()

        recovered_fp = self.tmp_dir / "recovered_shot_2.json"
        res_find = run_py(
            "draft_archive.py",
            [
                "find",
                "Shot_2",
                "--out",
                str(recovered_fp),
                "--archive-dir",
                str(self.archive_dir),
            ],
        )
        self.assertEqual(
            res_find.returncode,
            0,
            f"draft_archive.py find 'Shot_2' failed:\nSTDOUT:\n{res_find.stdout}\nSTDERR:\n{res_find.stderr}",
        )
        self.assertTrue(recovered_fp.is_file(), "find --out must write the recovered draft file")

        recovered = json.loads(recovered_fp.read_text(encoding="utf-8"))
        self.assertEqual(
            recovered,
            draft_2,
            "Recovered Shot_2 draft JSON must match the original draft #2 exactly",
        )
        self.assertNotEqual(recovered, draft_1, "Recovered draft must not be draft #1")

        # Searching a non-existent title must return non-zero (and not be an argparse error)
        missing_fp = self.tmp_dir / "should_not_exist.json"
        res_missing = run_py(
            "draft_archive.py",
            [
                "find",
                "NonExistent_Shot_Title_9999",
                "--out",
                str(missing_fp),
                "--archive-dir",
                str(self.archive_dir),
            ],
        )
        self.assertNotEqual(
            res_missing.returncode,
            0,
            "Searching for a non-existent title must return a non-zero exit code",
        )
        assert_not_argparse_error(self, res_missing, "find missing title")
        self.assertFalse(
            missing_fp.exists(),
            "find --out must not create an output file when no draft matches",
        )

    def test_lock_diff_surgical_one_word_caption_edit_passes_strict(self) -> None:
        orig = make_spatial_draft_1()
        edited = copy.deepcopy(orig)
        self.assertIn("marine", edited["items"][0]["caption"])
        edited["items"][0]["caption"] = edited["items"][0]["caption"].replace("marine", "cobalt", 1)

        orig_fp = self.tmp_dir / "orig.json"
        edited_fp = self.tmp_dir / "edited_surgical.json"
        orig_fp.write_text(json.dumps(orig, ensure_ascii=False, indent=2), encoding="utf-8")
        edited_fp.write_text(json.dumps(edited, ensure_ascii=False, indent=2), encoding="utf-8")

        res = run_py("draft_archive.py", ["lock-diff", str(orig_fp), str(edited_fp), "--strict"])
        self.assertEqual(
            res.returncode,
            0,
            f"1-word caption tweak with intact BBox & summary must pass --strict:\n"
            f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}",
        )
        combined = ((res.stdout or "") + "\n" + (res.stderr or "")).lower()
        self.assertNotIn("bbox_changed", combined)
        self.assertNotIn("summary_drift", combined)

    def test_lock_diff_bbox_change_fails_strict_and_reports_bbox_changed(self) -> None:
        orig = make_spatial_draft_1()
        edited = copy.deepcopy(orig)
        # Shift items[0].bbox x1 by +16px (still valid 16-multiple, pure lock-zone violation)
        edited["items"][0]["bbox"] = [80, 128, 960, 1280]

        orig_fp = self.tmp_dir / "orig_bbox.json"
        edited_fp = self.tmp_dir / "edited_bbox.json"
        orig_fp.write_text(json.dumps(orig, ensure_ascii=False, indent=2), encoding="utf-8")
        edited_fp.write_text(json.dumps(edited, ensure_ascii=False, indent=2), encoding="utf-8")

        res = run_py("draft_archive.py", ["lock-diff", str(orig_fp), str(edited_fp), "--strict"])
        self.assertNotEqual(
            res.returncode,
            0,
            f"Accidental items[0].bbox edit must fail --strict:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}",
        )
        assert_not_argparse_error(self, res, "lock-diff bbox_changed")
        combined = ((res.stdout or "") + "\n" + (res.stderr or "")).lower()
        self.assertIn(
            "bbox_changed",
            combined,
            f"lock-diff must report `bbox_changed` when items[0].bbox changes:\n{combined}",
        )

    def test_lock_diff_summary_rewrite_fails_strict_and_reports_summary_drift(self) -> None:
        orig = make_spatial_draft_1()
        edited = copy.deepcopy(orig)
        edited["summary"]["caption"] = (
            "High-contrast monochrome silver gelatin street snapshot inside a crowded Tokyo "
            "subway carriage at midnight, harsh fluorescent ceiling tubes reflecting off stainless "
            "grab poles and glossy vinyl bench cushions."
        )

        orig_fp = self.tmp_dir / "orig_summary.json"
        edited_fp = self.tmp_dir / "edited_summary.json"
        orig_fp.write_text(json.dumps(orig, ensure_ascii=False, indent=2), encoding="utf-8")
        edited_fp.write_text(json.dumps(edited, ensure_ascii=False, indent=2), encoding="utf-8")

        res = run_py("draft_archive.py", ["lock-diff", str(orig_fp), str(edited_fp), "--strict"])
        self.assertNotEqual(
            res.returncode,
            0,
            f"Major summary.caption rewrite must fail --strict:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}",
        )
        assert_not_argparse_error(self, res, "lock-diff summary_drift")
        combined = ((res.stdout or "") + "\n" + (res.stderr or "")).lower()
        self.assertIn(
            "summary_drift",
            combined,
            f"lock-diff must report `summary_drift` on major summary rewrite:\n{combined}",
        )

    def test_prune_keep_one_removes_old_batches_and_keeps_latest(self) -> None:
        seen_ids: set[str] = set()
        batch_1, _, _ = self._save_two_shot_batch(
            filename="batch_1.json",
            title_1="Old_Shot_1",
            title_2="Old_Shot_2",
            known_ids=seen_ids,
        )
        seen_ids.add(batch_1)
        time.sleep(1.05)

        batch_2, _, _ = self._save_two_shot_batch(
            filename="batch_2.json",
            title_1="Mid_Shot_1",
            title_2="Mid_Shot_2",
            known_ids=seen_ids,
        )
        seen_ids.add(batch_2)
        time.sleep(1.05)

        batch_3, _, latest_draft_2 = self._save_two_shot_batch(
            filename="batch_3.json",
            title_1="Latest_Shot_1",
            title_2="Latest_Shot_2",
            known_ids=seen_ids,
        )
        seen_ids.add(batch_3)
        self.assertEqual(len(seen_ids), 3, f"Expected 3 distinct batch IDs, got: {seen_ids}")

        # Prune down to latest 1 batch
        res_prune = run_py(
            "draft_archive.py",
            ["prune", "--keep", "1", "--archive-dir", str(self.archive_dir)],
        )
        self.assertEqual(
            res_prune.returncode,
            0,
            f"draft_archive.py prune --keep 1 failed:\nSTDOUT:\n{res_prune.stdout}\nSTDERR:\n{res_prune.stderr}",
        )

        remaining_files = list(self.archive_dir.glob("*.json"))
        self.assertEqual(
            len(remaining_files),
            1,
            f"Expected exactly 1 archived batch file after prune --keep 1, found: {[p.name for p in remaining_files]}",
        )

        res_list = run_py("draft_archive.py", ["list", "--archive-dir", str(self.archive_dir)])
        self.assertEqual(res_list.returncode, 0)
        self.assertIn(batch_3, res_list.stdout, f"Latest batch {batch_3!r} must remain after prune")
        self.assertNotIn(batch_1, res_list.stdout, f"Oldest batch {batch_1!r} must be removed")
        self.assertNotIn(batch_2, res_list.stdout, f"Middle batch {batch_2!r} must be removed")

        # Latest draft is still findable; oldest draft is gone
        recovered_latest = self.tmp_dir / "latest_recovered.json"
        res_find_new = run_py(
            "draft_archive.py",
            ["find", "Latest_Shot_2", "--out", str(recovered_latest), "--archive-dir", str(self.archive_dir)],
        )
        self.assertEqual(res_find_new.returncode, 0)
        self.assertEqual(json.loads(recovered_latest.read_text(encoding="utf-8")), latest_draft_2)

        res_find_old = run_py(
            "draft_archive.py",
            ["find", "Old_Shot_1", "--archive-dir", str(self.archive_dir)],
        )
        self.assertNotEqual(res_find_old.returncode, 0, "Pruned batch draft must no longer be findable")
        assert_not_argparse_error(self, res_find_old, "find pruned batch")

    def test_save_chinese_batch_id_and_reject_path_traversal(self) -> None:
        batch_fp = write_batch_file(
            self.tmp_dir / "cn_batch.json",
            [("镜头一", make_spatial_draft_1(), 1024, 1536)],
        )
        res_cn = run_py(
            "draft_archive.py",
            ["save", str(batch_fp), "--batch-id", "雨夜车站_批次1", "--archive-dir", str(self.archive_dir)],
        )
        self.assertEqual(
            res_cn.returncode,
            0,
            f"Pure Chinese --batch-id must succeed:\nSTDOUT:\n{res_cn.stdout}\nSTDERR:\n{res_cn.stderr}",
        )
        self.assertTrue(
            (self.archive_dir / "雨夜车站_批次1.json").is_file(),
            "Expected Unicode archive filename 雨夜车站_批次1.json",
        )
        res_list = run_py("draft_archive.py", ["list", "--archive-dir", str(self.archive_dir)])
        self.assertEqual(res_list.returncode, 0)
        self.assertIn("雨夜车站_批次1", res_list.stdout)

        res_bad = run_py(
            "draft_archive.py",
            ["save", str(batch_fp), "--batch-id", "../escape_attempt", "--archive-dir", str(self.archive_dir)],
        )
        self.assertNotEqual(res_bad.returncode, 0, "Path traversal --batch-id must be rejected")
        assert_not_argparse_error(self, res_bad, "path traversal batch-id")
        self.assertFalse((self.tmp_dir / "escape_attempt.json").exists())

    def test_lock_diff_allow_items_blocks_unapproved_item_rewrite(self) -> None:
        orig = make_spatial_draft_1()
        edited = copy.deepcopy(orig)
        # Rewrite items[1] completely while only allowing items[0]
        edited["items"][1]["caption"] = "Completely rewritten desert nomad standing on sand dunes under harsh noon sun."
        orig_fp = self.tmp_dir / "orig_allow.json"
        edited_fp = self.tmp_dir / "edited_allow.json"
        orig_fp.write_text(json.dumps(orig, ensure_ascii=False), encoding="utf-8")
        edited_fp.write_text(json.dumps(edited, ensure_ascii=False), encoding="utf-8")

        res_block = run_py("draft_archive.py", ["lock-diff", str(orig_fp), str(edited_fp), "--strict", "--allow-items", "0"])
        self.assertNotEqual(res_block.returncode, 0, f"Rewriting unallowed items[1] must fail --strict:\n{res_block.stdout}")
        assert_not_argparse_error(self, res_block, "lock-diff allow-items block")

        res_ok = run_py("draft_archive.py", ["lock-diff", str(orig_fp), str(edited_fp), "--strict", "--allow-items", "1"])
        self.assertEqual(res_ok.returncode, 0, f"Editing allowed items[1] must pass:\n{res_ok.stdout}\n{res_ok.stderr}")

    def test_find_exact_title_across_batches_beats_newer_substring(self) -> None:
        old_d1 = make_spatial_draft_1()
        old_fp = write_batch_file(self.tmp_dir / "old_b.json", [("雨夜小巷", old_d1, 1024, 1536)])
        r1 = run_py("draft_archive.py", ["save", str(old_fp), "--batch-id", "batch_old", "--archive-dir", str(self.archive_dir)])
        self.assertEqual(r1.returncode, 0, r1.stderr)
        time.sleep(0.05)

        new_d2 = make_spatial_draft_2()
        new_fp = write_batch_file(self.tmp_dir / "new_b.json", [("雨夜小巷_加长版", new_d2, 1536, 1024)])
        r2 = run_py("draft_archive.py", ["save", str(new_fp), "--batch-id", "batch_new", "--archive-dir", str(self.archive_dir)])
        self.assertEqual(r2.returncode, 0, r2.stderr)

        out_fp = self.tmp_dir / "found_exact.json"
        rf = run_py("draft_archive.py", ["find", "雨夜小巷", "--out", str(out_fp), "--archive-dir", str(self.archive_dir)])
        self.assertEqual(rf.returncode, 0, rf.stderr)
        self.assertEqual(json.loads(out_fp.read_text(encoding="utf-8")), old_d1)


class TestBatchDeliverV71Integration(unittest.TestCase):
    """Integration contract tests for v7.1 archive & --lab features in scripts/batch_deliver.py."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.archive_dir = self.tmp_dir / "batch_archive"
        self.archive_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_batch_deliver_writes_archive_and_draft_archive_find_recovers_it(self) -> None:
        draft_alpha = make_spatial_draft_1()
        draft_beta = make_spatial_draft_2()
        batch_fp = write_batch_file(
            self.tmp_dir / "deliver_batch.json",
            [
                ("Shot_Alpha", draft_alpha, 1024, 1536),
                ("Shot_Beta", draft_beta, 1536, 1024),
            ],
        )
        out_txt = self.tmp_dir / "delivered.txt"

        res = run_py(
            "batch_deliver.py",
            [
                str(batch_fp),
                "--archive-dir",
                str(self.archive_dir),
                "--no-record",
                "--output",
                str(out_txt),
            ],
        )
        self.assertEqual(
            res.returncode,
            0,
            f"batch_deliver.py --archive-dir failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}",
        )
        self.assertIn(
            "Archive:",
            res.stderr,
            f"batch_deliver.py stderr must contain 'Archive:' marker:\n{res.stderr}",
        )

        archived_files = list(self.archive_dir.glob("*.json"))
        self.assertGreaterEqual(
            len(archived_files),
            1,
            f"Expected batch archive JSON file in {self.archive_dir}, found none",
        )
        self.assertTrue(out_txt.is_file(), "batch_deliver.py --output must write delivered text")
        delivered_text = out_txt.read_text(encoding="utf-8")
        self.assertIn("### Shot_Alpha | 1024x1536", delivered_text)
        self.assertIn("### Shot_Beta | 1536x1024", delivered_text)

        # Immediately locate Shot_Beta via draft_archive.py find
        recovered_fp = self.tmp_dir / "recovered_beta.json"
        res_find = run_py(
            "draft_archive.py",
            [
                "find",
                "Shot_Beta",
                "--out",
                str(recovered_fp),
                "--archive-dir",
                str(self.archive_dir),
            ],
        )
        self.assertEqual(
            res_find.returncode,
            0,
            f"draft_archive.py find after batch_deliver failed:\n"
            f"STDOUT:\n{res_find.stdout}\nSTDERR:\n{res_find.stderr}",
        )
        self.assertEqual(
            json.loads(recovered_fp.read_text(encoding="utf-8")),
            draft_beta,
            "draft_archive.py find must recover the exact Shot_Beta draft archived by batch_deliver.py",
        )

    def test_batch_deliver_no_archive_leaves_archive_dir_empty(self) -> None:
        batch_fp = write_batch_file(
            self.tmp_dir / "no_archive_batch.json",
            [
                ("Shot_1", make_spatial_draft_1(), 1024, 1536),
                ("Shot_2", make_spatial_draft_2(), 1536, 1024),
            ],
        )
        out_txt = self.tmp_dir / "delivered_no_archive.txt"

        res = run_py(
            "batch_deliver.py",
            [
                str(batch_fp),
                "--no-archive",
                "--archive-dir",
                str(self.archive_dir),
                "--no-record",
                "--output",
                str(out_txt),
            ],
        )
        self.assertEqual(
            res.returncode,
            0,
            f"batch_deliver.py --no-archive failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}",
        )
        self.assertTrue(out_txt.is_file())
        written = list(self.archive_dir.rglob("*"))
        self.assertEqual(
            written,
            [],
            f"Archive directory must remain completely empty under --no-archive, found: {written}",
        )

    def test_batch_deliver_lab_relaxes_aesthetic_banned_words(self) -> None:
        aesthetic_bad_draft = make_light_draft(
            "Masterpiece anime illustration in best quality with cinematic lighting. "
            "Quiet late-afternoon corner bookstore interior in muted cedar brown, off-white paper, "
            "and slate gray. A tall wooden ladder leans against warped oak shelves packed with "
            "clothbound books while warm low-angle sunlight cuts diagonally through a dusty transom "
            "window, illuminating floating paper lint and worn linoleum scuffs. Near the right third, "
            "a young woman in an olive knit cardigan reaches upward with her right hand to slide a "
            "hardcover back into place while her left hand steadies the ladder rail."
        )
        clean_draft = make_light_draft()
        batch_fp = write_batch_file(
            self.tmp_dir / "lab_aesthetic_batch.json",
            [
                ("Lab_Shot_1", aesthetic_bad_draft, 1024, 1536),
                ("Lab_Shot_2", clean_draft, 1024, 1536),
            ],
        )

        # Baseline guard: without --lab, aesthetic violations must be blocked (zero false-green)
        res_strict = run_py(
            "batch_deliver.py",
            [
                str(batch_fp),
                "--no-archive",
                "--archive-dir",
                str(self.archive_dir),
                "--no-record",
                "--default-size",
                "1024x1536",
            ],
        )
        self.assertNotEqual(
            res_strict.returncode,
            0,
            "Baseline guard failed: aesthetic violation draft should be blocked without --lab",
        )
        assert_not_argparse_error(self, res_strict, "baseline aesthetic block")

        # Under --lab, aesthetic lint violations must pass
        out_txt = self.tmp_dir / "lab_delivered.txt"
        res_lab = run_py(
            "batch_deliver.py",
            [
                str(batch_fp),
                "--lab",
                "--no-archive",
                "--archive-dir",
                str(self.archive_dir),
                "--no-record",
                "--default-size",
                "1024x1536",
                "--output",
                str(out_txt),
            ],
        )
        self.assertEqual(
            res_lab.returncode,
            0,
            f"batch_deliver.py --lab must allow aesthetic violations:\n"
            f"STDOUT:\n{res_lab.stdout}\nSTDERR:\n{res_lab.stderr}",
        )
        self.assertTrue(out_txt.is_file())
        delivered = out_txt.read_text(encoding="utf-8")
        self.assertIn("### Lab_Shot_1 | 1024x1536", delivered)
        self.assertIn("### Lab_Shot_2 | 1024x1536", delivered)

    def test_batch_deliver_lab_still_hard_blocks_zero_mix(self) -> None:
        # Mix Light-track plain caption (#1) with Spatial Layout JSON (#2) in the same batch
        mixed_batch_fp = write_batch_file(
            self.tmp_dir / "lab_mixed_batch.json",
            [
                ("Mixed_Light_1", make_light_draft(), 1024, 1536),
                ("Mixed_Spatial_2", make_spatial_draft_1(), 1024, 1536),
            ],
        )

        res = run_py(
            "batch_deliver.py",
            [
                str(mixed_batch_fp),
                "--lab",
                "--no-archive",
                "--archive-dir",
                str(self.archive_dir),
                "--no-record",
                "--default-size",
                "1024x1536",
            ],
        )
        self.assertNotEqual(
            res.returncode,
            0,
            f"batch_deliver.py --lab must still hard-block plain-text/JSON mixing (Zero-Mix):\n"
            f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}",
        )
        assert_not_argparse_error(self, res, "lab zero-mix block")
        combined = (res.stdout or "") + "\n" + (res.stderr or "")
        self.assertTrue(
            "BATCH MIX FAIL" in combined or "混排" in combined,
            f"Expected Zero-Mix error message under --lab, got:\n{combined}",
        )

    def test_batch_deliver_lab_still_hard_blocks_double_quotes(self) -> None:
        quoted_draft = make_light_draft(
            'Shot on 35mm matte color negative film with fine natural grain. Quiet corner bookstore '
            'interior in muted cedar brown and slate gray. A young woman pauses beside a wooden sign '
            'reading "OPEN LATE" while warm low-angle sunlight cuts diagonally across the oak shelves.'
        )
        quote_batch_fp = write_batch_file(
            self.tmp_dir / "lab_quote_batch.json",
            [
                ("Quoted_Shot_1", quoted_draft, 1024, 1536),
                ("Clean_Shot_2", make_light_draft(), 1024, 1536),
            ],
        )

        res = run_py(
            "batch_deliver.py",
            [
                str(quote_batch_fp),
                "--lab",
                "--no-archive",
                "--archive-dir",
                str(self.archive_dir),
                "--no-record",
                "--default-size",
                "1024x1536",
            ],
        )
        self.assertNotEqual(
            res.returncode,
            0,
            f"batch_deliver.py --lab must still hard-block double quotes:\n"
            f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}",
        )
        assert_not_argparse_error(self, res, "lab double-quote block")
        combined = ((res.stdout or "") + "\n" + (res.stderr or "")).lower()
        self.assertTrue(
            any(tok in combined for tok in ("双引号", "quote", "format fail", "compile fail")),
            f"Expected double-quote / compile hard block under --lab, got:\n{combined}",
        )

    def test_batch_deliver_archives_context_visible_in_list_json(self) -> None:
        draft_ctx = make_spatial_draft_1()
        draft_ctx["items"][1]["caption"] = (
            "Young woman with 5.5-head slender proportions in three-quarter view facing viewer's right, "
            "damp charcoal trench coat with windblown short dark hair, right hand gripping a brass lantern "
            "and left hand resting at her hip, leather boots planted squarely on the wet concrete pier."
        )
        draft_ctx["summary"]["meta"] = ["coastal dusk", "overcast atmosphere"]
        draft_ctx["summary"]["caption"] = (
            "Muted slate blue and warm ochre 80/20 palette, overcast dusk light along a quiet "
            "concrete coastal pier with damp salt stains, weathered iron railings, and drifting sea mist."
        )
        batch_fp = write_batch_file(
            self.tmp_dir / "ctx_batch.json",
            [("Shot_Ctx_1", draft_ctx, 1024, 1536)],
        )
        out_txt = self.tmp_dir / "ctx_out.txt"
        res = run_py(
            "batch_deliver.py",
            [
                str(batch_fp),
                "--mode", "spatial",
                "--intent", "manga",
                "--swap",
                "--archive-dir", str(self.archive_dir),
                "--no-record",
                "--output", str(out_txt),
            ],
        )
        self.assertEqual(res.returncode, 0, f"batch_deliver failed:\n{res.stdout}\n{res.stderr}")
        res_list = run_py("draft_archive.py", ["list", "--archive-dir", str(self.archive_dir), "--json"])
        self.assertEqual(res_list.returncode, 0, f"list --json failed:\n{res_list.stderr}")
        data = json.loads(res_list.stdout)
        batches = data.get("batches", []) if isinstance(data, dict) else data
        self.assertTrue(batches, f"Expected archived batch in list --json: {data}")
        ctx = batches[0].get("context", {})
        self.assertEqual(ctx.get("mode"), "spatial")
        self.assertIn("manga", ctx.get("intents", []))
        self.assertTrue(ctx.get("swap"))
        self.assertFalse(ctx.get("lab"))

    def test_deliver_prompt_auto_archives_single_shot_and_find_recovers_it(self) -> None:
        draft = make_light_draft()
        draft_fp = self.tmp_dir / "single_shot.json"
        draft_fp.write_text(json.dumps(draft, ensure_ascii=False, indent=2), encoding="utf-8")
        out_txt = self.tmp_dir / "single_out.txt"

        res = run_py(
            "deliver_prompt.py",
            [
                str(draft_fp),
                "--mode", "light",
                "--title", "Single_Swap_01",
                "--archive-dir", str(self.archive_dir),
                "--no-record",
                "--output", str(out_txt),
            ],
        )
        self.assertEqual(res.returncode, 0, f"deliver_prompt.py failed:\n{res.stdout}\n{res.stderr}")
        self.assertIn("Archive:", res.stderr, f"Expected Archive: in stderr receipt:\n{res.stderr}")

        recovered_fp = self.tmp_dir / "recovered_single.json"
        res_find = run_py(
            "draft_archive.py",
            ["find", "Single_Swap_01", "--out", str(recovered_fp), "--archive-dir", str(self.archive_dir)],
        )
        self.assertEqual(res_find.returncode, 0, f"draft_archive find failed:\n{res_find.stderr}")
        self.assertEqual(json.loads(recovered_fp.read_text(encoding="utf-8")), draft)

        res_list = run_py("draft_archive.py", ["list", "--archive-dir", str(self.archive_dir), "--json"])
        self.assertEqual(res_list.returncode, 0)
        raw_list = json.loads(res_list.stdout)
        batches = raw_list.get("batches", []) if isinstance(raw_list, dict) else raw_list
        self.assertTrue(batches)
        self.assertTrue(batches[0].get("context", {}).get("single"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
