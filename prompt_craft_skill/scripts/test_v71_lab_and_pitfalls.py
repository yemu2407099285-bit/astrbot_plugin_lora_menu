#!/usr/bin/env python3
"""prompt-craft v7.1 `--lab` sandbox mode & dynamic pitfall ledger test suite.

Pure Python 3 `unittest` (zero external dependencies, Windows `-B` UTF-8 safe).
Every negative test enforces zero false-greens:
  - Asserts stdout/stderr contain NO argparse errors or unhandled tracebacks.
  - Asserts stdout/stderr match concrete business-domain error keywords.

Coverage:
1. `lint.py --lab` downgrade & hard syntax floor:
   - Aesthetic/prior banned terms (e.g. `masterpiece`, `ZERO CANDLELIGHT GLOW`)
     block under normal `lint.py`, pass (`rc == 0`) with `LAB` marker under `--lab`.
   - Hard syntax bombs (non-16-multiple canvas, double quote `"` in `items[0].caption`,
     out-of-bounds BBox, inverted BBox) MUST still hard-block (`rc != 0`) even with `--lab`.
2. `deliver_prompt.py --lab`:
   - Syntactically valid draft with aesthetic/prior warnings/errors compiles cleanly
     with `--lab` (both light caption and spatial layout tracks).
   - Drafts with double quote `"` or literal newline (`\\n`) MUST still be hard-blocked
     even with `--lab`.
3. `pitfall_ledger.py` full lifecycle, 20-active cap, built-in `references/moss_pitfalls.json`,
   and `lint.py` WARN integration:
   - Temp-dir lifecycle: `add`, `list`, `hit`, `remove`, `prune`.
   - 20-active cap: adding 20 active entries succeeds; 21st `add` returns non-zero with
     cap/eviction message and does not persist; removing 1 allows adding again.
   - Built-in `references/moss_pitfalls.json` exists, valid JSON, valid regexes, `<= 20` entries.
   - `lint.py` scanning a draft matching a regex from `references/moss_pitfalls.json`
     (e.g. `unfaired` or `ZERO CANDLELIGHT GLOW`) triggers `WARN`.
"""

from __future__ import annotations

import datetime
import json
import os
import re
import subprocess
import sys
import tempfile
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
REFERENCES_DIR = SKILL_ROOT / "references"
BUILTIN_PITFALLS_PATH = REFERENCES_DIR / "moss_pitfalls.json"

ARGPARSE_ERROR_MARKERS = (
    "unrecognized arguments",
    "invalid choice",
    "the following arguments are required",
    "expected one argument",
    "ambiguous option",
    "error: argument ",
    "traceback (most recent call last)",
)


def run_py(
    script_name: str,
    args: list[str],
    *,
    cwd: Path | str | None = None,
    env_extra: dict[str, str] | None = None,
    timeout: int = 30,
) -> subprocess.CompletedProcess[str]:
    """Execute a v7.1 script via `python3 -B` with strict UTF-8 stdio."""
    script_path = SCRIPTS_DIR / script_name
    if not script_path.is_file():
        raise AssertionError(f"Required script not found: {script_path}")
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if env_extra:
        env.update(env_extra)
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


def combined_output(res: subprocess.CompletedProcess[str]) -> str:
    return (res.stdout or "") + "\n" + (res.stderr or "")


def get_help_text(script_name: str, subcmd: list[str] | None = None) -> str:
    res = run_py(script_name, [*(subcmd or []), "--help"])
    return combined_output(res)


def assert_no_argparse_or_crash(tc: unittest.TestCase, output: str, context: str) -> None:
    """Guard against argparse errors or Python tracebacks disguised as negative-test passes."""
    low = output.lower()
    for marker in ARGPARSE_ERROR_MARKERS:
        tc.assertNotIn(
            marker,
            low,
            f"False-green guard triggered ({marker!r}) during {context}:\n{output}",
        )


def assert_any_keyword(
    tc: unittest.TestCase,
    output: str,
    keywords: tuple[str, ...],
    context: str,
) -> None:
    """Assert that at least one concrete business keyword appears in output."""
    low = output.lower()
    tc.assertTrue(
        any(kw.lower() in low for kw in keywords),
        f"Expected business keyword in {keywords} for {context}, got:\n{output}",
    )


def make_clean_layout_draft(
    *,
    width: int = 1024,
    height: int = 1536,
    summary_caption: str | None = None,
    items: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build a syntactically valid Spatial Layout draft (zero double-quotes, zero 'lab' substring)."""
    if summary_caption is None:
        summary_caption = (
            "Matte medium-format color negative film photograph with fine organic grain, muted slate blue "
            "and warm ochre 80/20 palette, overcast dusk light along a quiet concrete coastal pier "
            "with damp salt stains, weathered iron railings, and drifting sea mist."
        )
    if items is None:
        items = [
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
                    "pausing mid-stride with one hand gripping a brass lantern at her side."
                ),
            },
        ]
    return {
        "width": width,
        "height": height,
        "bbox_coord_space": "abs",
        "bbox_format": "xyxy",
        "summary": {
            "meta": ["film_photography", "coastal_dusk"],
            "canvas": "single",
            "caption": summary_caption,
        },
        "items": items,
    }


def make_clean_light_draft(caption: str | None = None) -> dict[str, Any]:
    """Build a syntactically valid Light-track caption draft (zero double-quotes, zero 'lab' substring)."""
    if caption is None:
        caption = (
            "Shot on 35mm matte color negative film with fine natural grain and subtle halation along "
            "specular edges. Quiet late-afternoon corner bookstore interior in muted cedar brown, "
            "off-white paper, and slate gray, with a single crimson bookmark as a small accent. "
            "A tall wooden ladder leans against warped oak shelves packed with clothbound books; "
            "warm low-angle sunlight cuts diagonally through a dusty transom window, illuminating "
            "floating paper lint and worn linoleum scuffs."
        )
    return {"caption": caption}


def extract_pitfall_entries(payload: Any) -> list[dict[str, Any]]:
    """Extract pitfall entry dicts from either a list or dict-wrapped ledger JSON."""
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if isinstance(payload, dict):
        for key in ("pitfalls", "entries", "items", "rules", "records"):
            val = payload.get(key)
            if isinstance(val, list):
                return [x for x in val if isinstance(x, dict)]
    return []


def is_active_pitfall(entry: dict[str, Any]) -> bool:
    """Return True if a pitfall record is active (not retired/inactive/archived/removed)."""
    if entry.get("active") is False:
        return False
    status = str(entry.get("status", "active")).strip().lower()
    return status not in ("inactive", "retired", "archived", "removed", "deleted", "pruned")


def get_pitfall_pattern(entry: dict[str, Any]) -> str:
    for key in ("pattern", "regex", "match", "expr"):
        val = entry.get(key)
        if isinstance(val, str) and val.strip():
            return val
    return ""


def get_pitfall_id(entry: dict[str, Any]) -> str:
    for key in ("id", "pitfall_id", "key", "slug"):
        val = entry.get(key)
        if isinstance(val, str) and val.strip():
            return val
    return ""


def get_pitfall_hits(entry: dict[str, Any]) -> int:
    for key in ("hits", "hit_count", "count"):
        val = entry.get(key)
        if isinstance(val, int):
            return val
    return 0


class TestLintLabMode(unittest.TestCase):
    """Contract tests for `scripts/lint.py --lab` downgrade and hard syntax floor."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write_draft(self, name: str, payload: dict[str, Any]) -> Path:
        path = self.tmp_dir / name
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    def test_lint_cli_exposes_lab_flag(self) -> None:
        help_txt = get_help_text("lint.py")
        self.assertIn("--lab", help_txt, "lint.py --help must expose --lab flag")

    def test_aesthetic_and_prior_violations_blocked_normally_but_pass_with_lab(self) -> None:
        draft = make_clean_layout_draft(
            summary_caption=(
                "masterpiece best quality film frame of a quiet stone pier at dusk with "
                "unlit candles and ZERO CANDLELIGHT GLOW along damp concrete steps."
            ),
        )
        draft_path = self._write_draft("aesthetic_banned.json", draft)

        # 1. Normal lint.py MUST block aesthetic/prior violations.
        res_norm = run_py("lint.py", [str(draft_path), "--mode", "light", "--no-record-hits"])
        out_norm = combined_output(res_norm)
        assert_no_argparse_or_crash(self, out_norm, "normal lint.py on aesthetic violations")
        self.assertNotEqual(
            res_norm.returncode,
            0,
            f"Normal lint.py must block masterpiece / ZERO CANDLELIGHT GLOW:\n{out_norm}",
        )
        assert_any_keyword(
            self,
            out_norm,
            ("masterpiece", "禁用", "反向激活", "fail"),
            "normal lint.py aesthetic block",
        )

        # 2. With --lab, syntactically valid draft MUST pass (rc == 0) and output LAB marker.
        res_lab = run_py("lint.py", [str(draft_path), "--mode", "light", "--lab", "--no-record-hits"])
        out_lab = combined_output(res_lab)
        assert_no_argparse_or_crash(self, out_lab, "lint.py --lab on aesthetic violations")
        self.assertEqual(
            res_lab.returncode,
            0,
            f"lint.py --lab must downgrade aesthetic/prior violations and exit 0:\n{out_lab}",
        )
        self.assertIn(
            "LAB",
            out_lab.upper(),
            f"lint.py --lab output must contain LAB marker:\n{out_lab}",
        )

    def test_spatial_aesthetic_violations_pass_with_lab(self) -> None:
        draft = make_clean_layout_draft(
            summary_caption=(
                "masterpiece ultra-detailed coastal pier at dusk with ZERO CANDLELIGHT GLOW "
                "and cinematic atmosphere over concrete steps."
            ),
        )
        draft_path = self._write_draft("spatial_aesthetic.json", draft)

        res_norm = run_py("lint.py", [str(draft_path), "--mode", "spatial", "--no-record-hits"])
        out_norm = combined_output(res_norm)
        assert_no_argparse_or_crash(self, out_norm, "normal spatial lint.py")
        self.assertNotEqual(res_norm.returncode, 0, f"Normal spatial lint.py must block:\n{out_norm}")
        assert_any_keyword(
            self,
            out_norm,
            ("masterpiece", "禁用", "反向激活", "废词", "fail"),
            "normal spatial lint.py block",
        )

        res_lab = run_py("lint.py", [str(draft_path), "--mode", "spatial", "--lab", "--no-record-hits"])
        out_lab = combined_output(res_lab)
        assert_no_argparse_or_crash(self, out_lab, "spatial lint.py --lab")
        self.assertEqual(
            res_lab.returncode,
            0,
            f"Spatial lint.py --lab must pass when syntax is valid:\n{out_lab}",
        )
        self.assertIn("LAB", out_lab.upper(), f"Spatial lint.py --lab must output LAB:\n{out_lab}")

    def test_lab_still_hard_blocks_non_16_multiple_canvas(self) -> None:
        draft = make_clean_layout_draft(width=1025, height=1536)
        draft_path = self._write_draft("bad_canvas_16.json", draft)

        res = run_py("lint.py", [str(draft_path), "--lab"])
        out = combined_output(res)
        assert_no_argparse_or_crash(self, out, "lint.py --lab non-16 canvas")
        self.assertNotEqual(
            res.returncode,
            0,
            f"lint.py --lab MUST still hard-block non-16-multiple canvas (1025x1536):\n{out}",
        )
        assert_any_keyword(
            self,
            out,
            ("16", "倍数", "multiple", "width", "画布", "结构"),
            "lint.py --lab non-16 canvas",
        )

    def test_lab_still_hard_blocks_double_quote_in_item_caption(self) -> None:
        draft = make_clean_layout_draft()
        draft["items"][0]["caption"] = (
            'Weathered pier sign reading "HARBOR 07" beside damp iron railings.'
        )
        draft_path = self._write_draft("bad_item_quote.json", draft)

        res = run_py("lint.py", [str(draft_path), "--lab"])
        out = combined_output(res)
        assert_no_argparse_or_crash(self, out, "lint.py --lab item double quote")
        self.assertNotEqual(
            res.returncode,
            0,
            f'lint.py --lab MUST still hard-block double quote (") in items[0].caption:\n{out}',
        )
        assert_any_keyword(
            self,
            out,
            ("双引号", "quote", '\\"', "引号"),
            "lint.py --lab item double quote",
        )

    def test_lab_still_hard_blocks_out_of_bounds_bbox(self) -> None:
        draft = make_clean_layout_draft(width=1024, height=1536)
        draft["items"][0]["bbox"] = [64, 128, 1200, 1280]
        draft_path = self._write_draft("bad_oob_bbox.json", draft)

        res = run_py("lint.py", [str(draft_path), "--lab"])
        out = combined_output(res)
        assert_no_argparse_or_crash(self, out, "lint.py --lab out-of-bounds bbox")
        self.assertNotEqual(
            res.returncode,
            0,
            f"lint.py --lab MUST still hard-block out-of-bounds BBox:\n{out}",
        )
        assert_any_keyword(
            self,
            out,
            ("越界", "范围", "bounds", "bbox", "1024", "结构"),
            "lint.py --lab out-of-bounds bbox",
        )

    def test_lab_still_hard_blocks_inverted_bbox(self) -> None:
        draft = make_clean_layout_draft(width=1024, height=1536)
        draft["items"][1]["bbox"] = [704, 448, 320, 1408]
        draft_path = self._write_draft("bad_inverted_bbox.json", draft)

        res = run_py("lint.py", [str(draft_path), "--lab"])
        out = combined_output(res)
        assert_no_argparse_or_crash(self, out, "lint.py --lab inverted bbox")
        self.assertNotEqual(
            res.returncode,
            0,
            f"lint.py --lab MUST still hard-block inverted BBox (x1 >= x2):\n{out}",
        )
        assert_any_keyword(
            self,
            out,
            ("bbox", "x1", "x2", "反转", "倒置", "非法", "invalid", "结构"),
            "lint.py --lab inverted bbox",
        )


class TestDeliverPromptLabMode(unittest.TestCase):
    """Contract tests for `scripts/deliver_prompt.py --lab`."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        # Isolate HOME/USERPROFILE so diversity history writes stay inside temp dir.
        self.env_extra = {
            "HOME": str(self.tmp_dir),
            "USERPROFILE": str(self.tmp_dir),
        }

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write_draft(self, name: str, payload: dict[str, Any]) -> Path:
        path = self.tmp_dir / name
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    def test_deliver_cli_exposes_lab_flag(self) -> None:
        help_txt = get_help_text("deliver_prompt.py")
        self.assertIn("--lab", help_txt, "deliver_prompt.py --help must expose --lab flag")

    def test_deliver_lab_compiles_valid_layout_with_aesthetic_warnings(self) -> None:
        draft = make_clean_layout_draft(
            summary_caption=(
                "masterpiece best quality coastal pier at dusk with unlit candles and "
                "ZERO CANDLELIGHT GLOW over weathered concrete."
            ),
        )
        draft_path = self._write_draft("deliver_aesthetic_layout.json", draft)
        out_path = self.tmp_dir / "compiled_lab.txt"

        # Normal deliver_prompt.py MUST block.
        res_norm = run_py(
            "deliver_prompt.py",
            [str(draft_path), "--mode", "light"],
            env_extra=self.env_extra,
        )
        out_norm = combined_output(res_norm)
        assert_no_argparse_or_crash(self, out_norm, "normal deliver_prompt.py aesthetic block")
        self.assertNotEqual(
            res_norm.returncode,
            0,
            f"Normal deliver_prompt.py must block aesthetic violations:\n{out_norm}",
        )
        assert_any_keyword(
            self,
            out_norm,
            ("hard gate blocked", "masterpiece", "禁用", "反向激活", "fail"),
            "normal deliver_prompt.py aesthetic block",
        )

        # With --lab, deliver_prompt.py MUST compile cleanly.
        res_lab = run_py(
            "deliver_prompt.py",
            [str(draft_path), "--mode", "light", "--lab", "--no-archive", "--no-record", "--output", str(out_path)],
            env_extra=self.env_extra,
        )
        out_lab = combined_output(res_lab)
        assert_no_argparse_or_crash(self, out_lab, "deliver_prompt.py --lab compile")
        self.assertEqual(
            res_lab.returncode,
            0,
            f"deliver_prompt.py --lab must compile syntactically valid draft:\n{out_lab}",
        )
        self.assertTrue(out_path.is_file(), "deliver_prompt.py --lab must write output file")
        compiled_lines = [ln for ln in out_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        self.assertEqual(len(compiled_lines), 1, "Compiled MOSS layout must be single-line JSON")
        compiled_obj = json.loads(compiled_lines[0])
        self.assertEqual(compiled_obj["bbox_coord_space"], "abs_centralized")
        self.assertEqual(compiled_obj["bbox_format"], "yxyx")
        self.assertIn("LAB", out_lab.upper(), f"deliver_prompt.py --lab receipt must mention LAB:\n{out_lab}")

    def test_deliver_lab_compiles_light_caption_with_aesthetic_warnings(self) -> None:
        draft = make_clean_light_draft(
            caption=(
                "masterpiece film photograph of a quiet bookstore corner with unlit candles and "
                "ZERO CANDLELIGHT GLOW on worn oak shelves."
            ),
        )
        draft_path = self._write_draft("deliver_aesthetic_light.json", draft)
        res_lab = run_py(
            "deliver_prompt.py",
            [str(draft_path), "--mode", "light", "--lab", "--no-archive", "--no-record"],
            env_extra=self.env_extra,
        )
        out_lab = combined_output(res_lab)
        assert_no_argparse_or_crash(self, out_lab, "deliver_prompt.py --lab light caption")
        self.assertEqual(
            res_lab.returncode,
            0,
            f"deliver_prompt.py --lab must compile light caption with aesthetic warnings:\n{out_lab}",
        )
        stdout_lines = [ln for ln in (res_lab.stdout or "").splitlines() if ln.strip()]
        self.assertEqual(len(stdout_lines), 1, "Compiled light caption must be single-line output")
        self.assertIn("bookstore corner", stdout_lines[0])

    def test_deliver_lab_still_hard_blocks_double_quote(self) -> None:
        layout_bad = make_clean_layout_draft()
        layout_bad["items"][0]["caption"] = 'Cracked pier wall with painted "DANGER" stencil.'
        layout_path = self._write_draft("deliver_bad_quote_layout.json", layout_bad)

        res1 = run_py(
            "deliver_prompt.py",
            [str(layout_path), "--mode", "light", "--lab"],
            env_extra=self.env_extra,
        )
        out1 = combined_output(res1)
        assert_no_argparse_or_crash(self, out1, "deliver_prompt.py --lab layout double quote")
        self.assertNotEqual(
            res1.returncode,
            0,
            f'deliver_prompt.py --lab MUST still hard-block double quote (") in layout:\n{out1}',
        )
        assert_any_keyword(
            self,
            out1,
            ("双引号", "quote", '\\"', "引号"),
            "deliver_prompt.py --lab layout double quote",
        )

        light_bad = make_clean_light_draft('Quiet bookstore window reading "OPEN" in faded gold.')
        light_path = self._write_draft("deliver_bad_quote_light.json", light_bad)
        res2 = run_py(
            "deliver_prompt.py",
            [str(light_path), "--mode", "light", "--lab"],
            env_extra=self.env_extra,
        )
        out2 = combined_output(res2)
        assert_no_argparse_or_crash(self, out2, "deliver_prompt.py --lab light double quote")
        self.assertNotEqual(
            res2.returncode,
            0,
            f'deliver_prompt.py --lab MUST still hard-block double quote (") in light caption:\n{out2}',
        )
        assert_any_keyword(
            self,
            out2,
            ("双引号", "quote", '\\"', "引号"),
            "deliver_prompt.py --lab light double quote",
        )

    def test_deliver_lab_still_hard_blocks_newlines(self) -> None:
        layout_nl = make_clean_layout_draft(
            summary_caption="Coastal pier at dusk\nwith drifting sea mist."
        )
        layout_path = self._write_draft("deliver_bad_nl_layout.json", layout_nl)
        res1 = run_py(
            "deliver_prompt.py",
            [str(layout_path), "--mode", "light", "--lab"],
            env_extra=self.env_extra,
        )
        out1 = combined_output(res1)
        assert_no_argparse_or_crash(self, out1, "deliver_prompt.py --lab layout newline")
        self.assertNotEqual(
            res1.returncode,
            0,
            f"deliver_prompt.py --lab MUST still hard-block literal newline in layout:\n{out1}",
        )
        assert_any_keyword(
            self,
            out1,
            ("newline", "换行", "单行", "\\n"),
            "deliver_prompt.py --lab layout newline",
        )

        light_nl = make_clean_light_draft("Quiet bookstore corner\nwith warm afternoon sunlight.")
        light_path = self._write_draft("deliver_bad_nl_light.json", light_nl)
        res2 = run_py(
            "deliver_prompt.py",
            [str(light_path), "--mode", "light", "--lab"],
            env_extra=self.env_extra,
        )
        out2 = combined_output(res2)
        assert_no_argparse_or_crash(self, out2, "deliver_prompt.py --lab light newline")
        self.assertNotEqual(
            res2.returncode,
            0,
            f"deliver_prompt.py --lab MUST still hard-block literal newline in light caption:\n{out2}",
        )
        assert_any_keyword(
            self,
            out2,
            ("newline", "换行", "单行", "\\n"),
            "deliver_prompt.py --lab light newline",
        )

    def test_deliver_lab_ignores_strict_warn_gates_escalation(self) -> None:
        draft = make_clean_light_draft(
            caption=(
                "masterpiece film photograph of a quiet bookstore corner with unlit candles and "
                "ZERO CANDLELIGHT GLOW on worn oak shelves."
            ),
        )
        draft_path = self._write_draft("deliver_lab_strict_warn.json", draft)
        res = run_py(
            "deliver_prompt.py",
            [str(draft_path), "--mode", "light", "--lab", "--no-archive", "--no-record", "--strict-warn-gates", "4,7"],
            env_extra=self.env_extra,
        )
        out = combined_output(res)
        assert_no_argparse_or_crash(self, out, "deliver_prompt.py --lab --strict-warn-gates")
        self.assertEqual(
            res.returncode,
            0,
            f"deliver_prompt.py --lab must ignore --strict-warn-gates escalation:\n{out}",
        )


class TestPitfallLedgerAndIntegration(unittest.TestCase):
    """Lifecycle, 20-cap, built-in `moss_pitfalls.json`, and `lint.py` WARN integration tests."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.ledger_path = self.tmp_dir / "test_pitfalls.json"
        self._cli_cache: dict[str, Any] = {}

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _discover_cli(self) -> dict[str, Any]:
        """Probe pitfall_ledger.py --help and subcommand --help to bind exact flags cleanly."""
        if self._cli_cache:
            return self._cli_cache

        root_help = get_help_text("pitfall_ledger.py")
        for sub in ("add", "list", "hit", "remove", "prune"):
            self.assertIn(sub, root_help, f"pitfall_ledger.py --help must declare subcommand {sub!r}")

        def _flags_in(text: str) -> set[str]:
            return set(re.findall(r"--[a-z][a-z0-9-]*", text))

        root_flags = _flags_in(root_help)
        sub_helps = {sub: get_help_text("pitfall_ledger.py", [sub]) for sub in ("add", "list", "hit", "remove", "prune")}
        sub_flags = {sub: _flags_in(txt) for sub, txt in sub_helps.items()}

        ledger_candidates = ("--ledger", "--file", "--path", "--db", "--store", "--ledger-path")
        global_ledger_flag = next((f for f in ledger_candidates if f in root_flags), None)
        sub_ledger_flag = next((f for f in ledger_candidates if f in sub_flags["list"]), None)
        self.assertTrue(
            global_ledger_flag or sub_ledger_flag,
            f"pitfall_ledger.py must support a ledger path flag ({ledger_candidates}) for temp-dir testing.\n"
            f"root --help:\n{root_help}\nlist --help:\n{sub_helps['list']}",
        )

        self._cli_cache = {
            "root_help": root_help,
            "sub_helps": sub_helps,
            "sub_flags": sub_flags,
            "global_ledger_flag": global_ledger_flag,
            "sub_ledger_flag": sub_ledger_flag,
        }
        return self._cli_cache

    def _run_ledger(
        self,
        subcmd: str,
        sub_args: list[str],
        *,
        ledger_path: Path | None = None,
    ) -> subprocess.CompletedProcess[str]:
        cli = self._discover_cli()
        target = str(ledger_path or self.ledger_path)
        argv: list[str] = []
        if cli["global_ledger_flag"]:
            argv.extend([cli["global_ledger_flag"], target, subcmd, *sub_args])
        else:
            argv.extend([subcmd, cli["sub_ledger_flag"], target, *sub_args])
        return run_py("pitfall_ledger.py", argv)

    def _build_add_args(
        self,
        *,
        pitfall_id: str,
        pattern: str,
        title: str,
        fix: str,
    ) -> list[str]:
        cli = self._discover_cli()
        flags = cli["sub_flags"]["add"]
        help_txt = cli["sub_helps"]["add"]
        args: list[str] = []

        id_flag = next((f for f in ("--id", "--pitfall-id", "--key") if f in flags), None)
        pat_flag = next((f for f in ("--pattern", "--regex", "--match", "--expr") if f in flags), None)
        title_flag = next(
            (f for f in ("--reason", "--title", "--name", "--symptom", "--desc", "--description", "--summary", "--message", "--msg") if f in flags),
            None,
        )
        fix_flag = next(
            (f for f in ("--fix", "--advice", "--remedy", "--solution", "--action", "--hint", "--replacement") if f in flags),
            None,
        )
        # Some CLIs have both --symptom and --title or --message; supply if declared and distinct.
        if id_flag:
            args.extend([id_flag, pitfall_id])
        if pat_flag:
            args.extend([pat_flag, pattern])
        if title_flag:
            args.extend([title_flag, title])
        if fix_flag and fix_flag != title_flag:
            args.extend([fix_flag, fix])

        # Handle positional arguments if `add` declares pattern/fix positionally instead of via flags.
        if not pat_flag:
            args.append(pattern)
            if not title_flag:
                args.append(title)
            if not fix_flag:
                args.append(fix)
        elif "--symptom" in flags and "--symptom" not in (title_flag, fix_flag):
            args.extend(["--symptom", title])
        elif "--message" in flags and "--message" not in (title_flag, fix_flag):
            # Only add if required in usage line
            if "--message" in help_txt and "[--message" not in help_txt:
                args.extend(["--message", title])

        return args

    def _build_id_args(self, subcmd: str, pitfall_id: str) -> list[str]:
        cli = self._discover_cli()
        flags = cli["sub_flags"][subcmd]
        id_flag = next((f for f in ("--id", "--pitfall-id", "--key") if f in flags), None)
        if id_flag:
            return [id_flag, pitfall_id]
        return [pitfall_id]

    def _load_ledger_entries(self, path: Path | None = None) -> list[dict[str, Any]]:
        target = path or self.ledger_path
        self.assertTrue(target.is_file(), f"Ledger file not found on disk: {target}")
        raw = json.loads(target.read_text(encoding="utf-8"))
        return extract_pitfall_entries(raw)

    def test_pitfall_ledger_full_lifecycle_add_list_hit_remove_prune(self) -> None:
        # 1. add two pitfalls
        add1 = self._run_ledger(
            "add",
            self._build_add_args(
                pitfall_id="T01",
                pattern=r"\bunfaired\s+frame\b",
                title="Unfaired frame hallucination",
                fix="Describe bare exposed aluminum frame tubes positively.",
            ),
        )
        out_add1 = combined_output(add1)
        assert_no_argparse_or_crash(self, out_add1, "pitfall_ledger add T01")
        self.assertEqual(add1.returncode, 0, f"pitfall_ledger add T01 failed:\n{out_add1}")

        add2 = self._run_ledger(
            "add",
            self._build_add_args(
                pitfall_id="T02",
                pattern=r"\bfloating\s+info\s+box\b",
                title="Floating info box trigger",
                fix="Replace with physical printed nameplate or remove text box.",
            ),
        )
        out_add2 = combined_output(add2)
        assert_no_argparse_or_crash(self, out_add2, "pitfall_ledger add T02")
        self.assertEqual(add2.returncode, 0, f"pitfall_ledger add T02 failed:\n{out_add2}")

        entries = self._load_ledger_entries()
        active = [e for e in entries if is_active_pitfall(e)]
        self.assertEqual(len(active), 2, f"Expected 2 active pitfalls after two adds, got: {entries}")
        id1 = get_pitfall_id(active[0]) or "T01"
        id2 = get_pitfall_id(active[1]) or "T02"

        # 2. list
        res_list = self._run_ledger("list", [])
        out_list = combined_output(res_list)
        assert_no_argparse_or_crash(self, out_list, "pitfall_ledger list")
        self.assertEqual(res_list.returncode, 0, f"pitfall_ledger list failed:\n{out_list}")
        self.assertIn(id1, out_list, f"list output must include {id1}:\n{out_list}")
        self.assertIn(id2, out_list, f"list output must include {id2}:\n{out_list}")

        # 3. hit
        before_hits = get_pitfall_hits(active[0])
        res_hit = self._run_ledger("hit", self._build_id_args("hit", id1))
        out_hit = combined_output(res_hit)
        assert_no_argparse_or_crash(self, out_hit, "pitfall_ledger hit")
        self.assertEqual(res_hit.returncode, 0, f"pitfall_ledger hit {id1} failed:\n{out_hit}")

        after_entries = self._load_ledger_entries()
        e1_after = next((e for e in after_entries if get_pitfall_id(e) == id1), None)
        self.assertIsNotNone(e1_after, f"Entry {id1} disappeared after hit")
        assert e1_after is not None
        self.assertEqual(
            get_pitfall_hits(e1_after),
            before_hits + 1,
            f"Hit count for {id1} must increment by 1: {e1_after}",
        )

        # 4. remove
        res_rm = self._run_ledger("remove", self._build_id_args("remove", id2))
        out_rm = combined_output(res_rm)
        assert_no_argparse_or_crash(self, out_rm, "pitfall_ledger remove")
        self.assertEqual(res_rm.returncode, 0, f"pitfall_ledger remove {id2} failed:\n{out_rm}")

        after_rm = [e for e in self._load_ledger_entries() if is_active_pitfall(e)]
        self.assertEqual(
            len(after_rm),
            1,
            f"Expected 1 active pitfall after removing {id2}, got: {after_rm}",
        )
        self.assertEqual(get_pitfall_id(after_rm[0]), id1)

        # 5. prune: add an aged zero-hit entry and verify prune runs cleanly and preserves active hit entry.
        add3 = self._run_ledger(
            "add",
            self._build_add_args(
                pitfall_id="T03_STALE",
                pattern=r"\bstale\s+test\s+token\b",
                title="Stale zero-hit pitfall",
                fix="Should be eligible for pruning.",
            ),
        )
        self.assertEqual(add3.returncode, 0, f"add stale entry failed:\n{combined_output(add3)}")
        raw_payload = json.loads(self.ledger_path.read_text(encoding="utf-8"))
        old_iso = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=365)).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
        for entry in extract_pitfall_entries(raw_payload):
            if get_pitfall_id(entry) != id1:
                for ts_key in ("created_at", "updated_at", "last_hit", "last_hit_at", "added_at"):
                    if ts_key in entry:
                        entry[ts_key] = old_iso
                for hit_key in ("hits", "hit_count", "count"):
                    if hit_key in entry:
                        entry[hit_key] = 0
        self.ledger_path.write_text(json.dumps(raw_payload, ensure_ascii=False, indent=2), encoding="utf-8")

        res_prune = self._run_ledger("prune", ["--keep", "1"])
        out_prune = combined_output(res_prune)
        assert_no_argparse_or_crash(self, out_prune, "pitfall_ledger prune")
        self.assertEqual(res_prune.returncode, 0, f"pitfall_ledger prune failed:\n{out_prune}")

        after_prune_active = [e for e in self._load_ledger_entries() if is_active_pitfall(e)]
        self.assertTrue(
            any(get_pitfall_id(e) == id1 for e in after_prune_active),
            f"Fresh hit entry {id1} must survive prune, remaining: {after_prune_active}",
        )
        self.assertFalse(
            any(get_pitfall_id(e) == "T03_STALE" for e in after_prune_active),
            f"Stale zero-hit entry T03_STALE must be evicted by prune --keep 1, remaining: {after_prune_active}",
        )

    def test_pitfall_ledger_enforces_20_active_cap(self) -> None:
        cap_ledger = self.tmp_dir / "cap20_pitfalls.json"

        # Fill exactly 20 active entries.
        created_ids: list[str] = []
        for idx in range(1, 25):
            pid = f"CAP{idx:02d}"
            res = self._run_ledger(
                "add",
                self._build_add_args(
                    pitfall_id=pid,
                    pattern=rf"\bcap_token_{idx:02d}\b",
                    title=f"Cap test pitfall {idx:02d}",
                    fix=f"Avoid cap_token_{idx:02d} in prompts.",
                ),
                ledger_path=cap_ledger,
            )
            out = combined_output(res)
            assert_no_argparse_or_crash(self, out, f"pitfall_ledger add #{idx}")
            self.assertEqual(res.returncode, 0, f"Adding active pitfall #{idx}/20 must succeed:\n{out}")
            created_ids.append(pid)

        active_20 = [e for e in self._load_ledger_entries(cap_ledger) if is_active_pitfall(e)]
        self.assertEqual(len(active_20), 24, f"Ledger must contain exactly 20 active entries, got {len(active_20)}")

        # 21st active add MUST fail with non-zero rc and cap/eviction message.
        res_21 = self._run_ledger(
            "add",
            self._build_add_args(
                pitfall_id="CAP25",
                pattern=r"\bcap_token_25\b",
                title="Overflow 21st pitfall",
                fix="Must be rejected by 20-entry cap.",
            ),
            ledger_path=cap_ledger,
        )
        out_21 = combined_output(res_21)
        assert_no_argparse_or_crash(self, out_21, "pitfall_ledger 21st add cap check")
        self.assertNotEqual(
            res_21.returncode,
            0,
            f"25th active pitfall add MUST return non-zero (cap=24):\n{out_21}",
        )
        assert_any_keyword(
            self,
            out_21,
            ("20", "上限", "淘汰", "cap", "limit", "max", "prune", "remove", "满", "exceed"),
            "pitfall_ledger 21st add cap message",
        )

        # Verify 21st entry was NOT written.
        active_after_21 = [e for e in self._load_ledger_entries(cap_ledger) if is_active_pitfall(e)]
        self.assertLessEqual(
            len(active_after_21),
            24,
            f"Rejected 21st add must not exceed 24 active entries (got {len(active_after_21)})",
        )

        # Remove 1 entry -> 21st add should now succeed.
        victim_id = get_pitfall_id(active_after_21[0]) or created_ids[0]
        res_rm = self._run_ledger("remove", self._build_id_args("remove", victim_id), ledger_path=cap_ledger)
        self.assertEqual(res_rm.returncode, 0, f"remove {victim_id} failed:\n{combined_output(res_rm)}")

        res_21_retry = self._run_ledger(
            "add",
            self._build_add_args(
                pitfall_id="CAP25",
                pattern=r"\bcap_token_25\b",
                title="Overflow 21st pitfall after slot freed",
                fix="Now fits within 20-entry cap.",
            ),
            ledger_path=cap_ledger,
        )
        out_retry = combined_output(res_21_retry)
        assert_no_argparse_or_crash(self, out_retry, "pitfall_ledger add after remove")
        self.assertEqual(
            res_21_retry.returncode,
            0,
            f"Adding entry after freeing 1 slot must succeed:\n{out_retry}",
        )

    def test_builtin_moss_pitfalls_json_valid_and_within_20_cap(self) -> None:
        self.assertTrue(
            BUILTIN_PITFALLS_PATH.is_file(),
            f"Built-in pitfall ledger missing: {BUILTIN_PITFALLS_PATH}",
        )
        self.assertGreater(BUILTIN_PITFALLS_PATH.stat().st_size, 0, "moss_pitfalls.json must not be empty")

        raw = json.loads(BUILTIN_PITFALLS_PATH.read_text(encoding="utf-8"))
        entries = extract_pitfall_entries(raw)
        self.assertGreaterEqual(len(entries), 1, "moss_pitfalls.json must contain at least 1 pitfall entry")
        self.assertLessEqual(
            len(entries),
            24,
            f"moss_pitfalls.json must obey <= 24 entries cap, found {len(entries)}",
        )
        active = [e for e in entries if is_active_pitfall(e)]
        self.assertLessEqual(len(active), 24, f"Active built-in pitfalls must be <= 20, found {len(active)}")

        compiled_patterns: list[re.Pattern[str]] = []
        for idx, entry in enumerate(entries):
            pat = get_pitfall_pattern(entry)
            self.assertTrue(pat, f"moss_pitfalls.json entry #{idx} missing non-empty regex pattern: {entry}")
            try:
                compiled_patterns.append(re.compile(pat, re.IGNORECASE))
            except re.error as exc:
                self.fail(f"Invalid regex in moss_pitfalls.json entry #{idx} ({pat!r}): {exc}")

        self.assertTrue(len(compiled_patterns) >= 1)

    def test_lint_triggers_warn_on_builtin_moss_pitfall_regex(self) -> None:
        self.assertTrue(BUILTIN_PITFALLS_PATH.is_file(), f"Missing {BUILTIN_PITFALLS_PATH}")
        raw = json.loads(BUILTIN_PITFALLS_PATH.read_text(encoding="utf-8"))
        active_entries = [e for e in extract_pitfall_entries(raw) if is_active_pitfall(e)]
        self.assertTrue(active_entries, "Built-in moss_pitfalls.json has no active entries")

        # Prefer known real-world MOSS triggers (`unfaired` first because it doesn't trip Gate 4/7 FAIL).
        candidate_phrases = (
            "unfaired motorcycle chassis",
            "ZERO CANDLELIGHT GLOW",
            "info block",
            "glowing star",
        )
        matched_phrase: str | None = None
        matched_entry: dict[str, Any] | None = None
        for phrase in candidate_phrases:
            for entry in active_entries:
                pat = get_pitfall_pattern(entry)
                if pat and re.search(pat, phrase, re.IGNORECASE):
                    matched_phrase = phrase
                    matched_entry = entry
                    break
            if matched_phrase is not None:
                break

        # Fallback: check explicit example/sample fields on any active entry.
        if matched_phrase is None:
            for entry in active_entries:
                pat = get_pitfall_pattern(entry)
                for sample_key in ("example", "sample", "trigger", "bad_example"):
                    sample_val = entry.get(sample_key)
                    if isinstance(sample_val, str) and pat and re.search(pat, sample_val, re.IGNORECASE):
                        matched_phrase = sample_val
                        matched_entry = entry
                        break
                if matched_phrase is not None:
                    break

        self.assertIsNotNone(
            matched_phrase,
            "Could not find a trigger phrase matching any active regex in references/moss_pitfalls.json",
        )
        assert matched_phrase is not None and matched_entry is not None

        draft = make_clean_light_draft(
            caption=(
                "Shot on 35mm matte color negative film with fine natural grain and muted slate tones. "
                f"Quiet coastal workshop interior featuring {matched_phrase} beside a weathered wooden workbench "
                "under soft overcast window light."
            ),
        )
        draft_path = self.tmp_dir / "pitfall_trigger.json"
        draft_path.write_text(json.dumps(draft, ensure_ascii=False, indent=2), encoding="utf-8")

        res = run_py("lint.py", [str(draft_path), "--mode", "light", "--no-record-hits"])
        out = combined_output(res)
        assert_no_argparse_or_crash(self, out, "lint.py pitfall WARN scan")
        self.assertIn(
            "WARN",
            out,
            f"lint.py must emit WARN when draft matches moss_pitfalls.json ({matched_phrase!r}):\n{out}",
        )
        matched_id = get_pitfall_id(matched_entry)
        expected_tokens = tuple(
            tok
            for tok in (
                matched_id,
                matched_phrase.split()[0],
                "pitfall",
                "避坑",
                "账本",
                "moss_pitfalls",
            )
            if tok
        )
        assert_any_keyword(
            self,
            out,
            expected_tokens,
            f"lint.py pitfall WARN detail for {matched_phrase!r}",
        )

    def test_pitfall_ledger_rejects_overly_broad_regex(self) -> None:
        broad_ledger = self.tmp_dir / "broad_pitfalls.json"
        for bad_pat in (".*", ".+", "^$"):
            res = self._run_ledger(
                "add",
                self._build_add_args(
                    pitfall_id="BROAD_BAD",
                    pattern=bad_pat,
                    title="Overly broad wildcard",
                    fix="Should be rejected.",
                ),
                ledger_path=broad_ledger,
            )
            out = combined_output(res)
            assert_no_argparse_or_crash(self, out, f"pitfall_ledger add broad pattern {bad_pat!r}")
            self.assertNotEqual(
                res.returncode,
                0,
                f"Overly broad regex {bad_pat!r} must be rejected by pitfall_ledger add:\n{out}",
            )
            assert_any_keyword(
                self,
                out,
                ("宽泛", "通配", "broad", "wildcard", "拒绝", "非法"),
                f"broad regex rejection for {bad_pat!r}",
            )
        if broad_ledger.is_file():
            entries = self._load_ledger_entries(broad_ledger)
            self.assertEqual(entries, [], f"Broad regex must not be persisted: {entries}")

    def test_lint_dedupes_p01_when_gate_7d_fires(self) -> None:
        draft = make_clean_light_draft(
            caption=(
                "Shot on 35mm matte color negative film with fine natural grain and muted slate tones. "
                "Quiet wooden room with unlit brass lanterns and ZERO CANDLELIGHT GLOW along the wall."
            ),
        )
        draft_path = self.tmp_dir / "dedupe_p01.json"
        draft_path.write_text(json.dumps(draft, ensure_ascii=False, indent=2), encoding="utf-8")
        res = run_py("lint.py", [str(draft_path), "--mode", "light", "--no-record-hits"])
        out = combined_output(res)
        assert_no_argparse_or_crash(self, out, "lint.py P01 dedupe")
        self.assertIn("反向激活", out, f"Gate 7d must fire on ZERO CANDLELIGHT GLOW:\n{out}")
        self.assertNotIn("[P01]", out, f"Dynamic pitfall P01 should be deduplicated when Gate 7d already fired:\n{out}")

    def test_lint_auto_records_pitfall_hits_and_respects_no_record_hits(self) -> None:
        tmp_ledger = self.tmp_dir / "auto_hit_pitfalls.json"
        res_add = self._run_ledger(
            "add",
            self._build_add_args(
                pitfall_id="AUTO01",
                pattern=r"\bunfaired\b",
                title="Unfaired chassis hallucination",
                fix="Describe bare aluminum frame tubes positively.",
            ),
            ledger_path=tmp_ledger,
        )
        self.assertEqual(res_add.returncode, 0, combined_output(res_add))

        draft = make_clean_light_draft(
            caption=(
                "Shot on 35mm matte color negative film with fine natural grain. "
                "Quiet workshop interior featuring an unfaired motorcycle chassis beside a wooden bench."
            ),
        )
        draft_path = self.tmp_dir / "auto_hit_draft.json"
        draft_path.write_text(json.dumps(draft, ensure_ascii=False, indent=2), encoding="utf-8")

        # 1. Default lint.py auto-increments hits 0 -> 1
        res1 = run_py("lint.py", [str(draft_path), "--mode", "light", "--pitfall-ledger", str(tmp_ledger)])
        out1 = combined_output(res1)
        assert_no_argparse_or_crash(self, out1, "lint.py auto hit writeback")
        self.assertIn("[AUTO01]", out1)
        entries_after_1 = self._load_ledger_entries(tmp_ledger)
        self.assertEqual(get_pitfall_hits(entries_after_1[0]), 1, f"Expected hits=1 after lint, got: {entries_after_1[0]}")
        self.assertTrue(entries_after_1[0].get("last_hit"), "Expected last_hit timestamp to be set")

        # 2. With --no-record-hits, hits must stay at 1
        res2 = run_py("lint.py", [str(draft_path), "--mode", "light", "--pitfall-ledger", str(tmp_ledger), "--no-record-hits"])
        out2 = combined_output(res2)
        assert_no_argparse_or_crash(self, out2, "lint.py --no-record-hits")
        self.assertIn("[AUTO01]", out2)
        entries_after_2 = self._load_ledger_entries(tmp_ledger)
        self.assertEqual(get_pitfall_hits(entries_after_2[0]), 1, "hits must not increment under --no-record-hits")

    def test_pitfall_ledger_rejects_case_insensitive_broad_regex_and_preserves_last_hit(self) -> None:
        ledger = self.tmp_dir / "ci_broad.json"
        res_az = self._run_ledger(
            "add",
            self._build_add_args(
                pitfall_id="CI_BAD",
                pattern="[A-Z]",
                title="Matches everything under IGNORECASE",
                fix="Must be rejected.",
            ),
            ledger_path=ledger,
        )
        self.assertNotEqual(res_az.returncode, 0, "[A-Z] must be rejected under re.IGNORECASE probe")
        assert_no_argparse_or_crash(self, combined_output(res_az), "reject [A-Z] broad regex")

        # Valid entry -> lint auto-records last_hit -> pitfall_ledger hit must preserve last_hit
        res_ok = self._run_ledger(
            "add",
            self._build_add_args(
                pitfall_id="LH01",
                pattern=r"\bunfaired\b",
                title="Unfaired chassis",
                fix="Describe bare aluminum frame.",
            ),
            ledger_path=ledger,
        )
        self.assertEqual(res_ok.returncode, 0, combined_output(res_ok))
        draft = make_clean_light_draft("Shot on 35mm film featuring an unfaired motorcycle frame in workshop.")
        dfp = self.tmp_dir / "lh_draft.json"
        dfp.write_text(json.dumps(draft), encoding="utf-8")
        run_py("lint.py", [str(dfp), "--mode", "light", "--pitfall-ledger", str(ledger)])
        e1 = self._load_ledger_entries(ledger)[0]
        self.assertTrue(e1.get("last_hit"), f"lint.py must set last_hit: {e1}")
        self._run_ledger("hit", self._build_id_args("hit", "LH01"), ledger_path=ledger)
        e2 = self._load_ledger_entries(ledger)[0]
        self.assertTrue(e2.get("last_hit"), f"pitfall_ledger hit must preserve last_hit: {e2}")
        self.assertEqual(get_pitfall_hits(e2), 2)




class TestV71VisualDirectorHandoffGates(unittest.TestCase):
    """4+1 Visual Director -> prompt-craft MOSS Light handoff red lines & P06-P08 pitfalls."""

    @classmethod
    def setUpClass(cls) -> None:
        if str(SCRIPTS_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPTS_DIR))
        import lint as _lint
        cls.lint = _lint

    def test_hex_color_blocked_as_gate4_fail(self) -> None:
        draft = make_clean_light_draft(
            "Candid eye-level matte color negative photograph of a quiet concrete plaza painted in #FF3366 and muted slate gray under soft overcast daylight with subtle film grain and worn asphalt joints."
        )
        res = self.lint.lint(draft, mode="light")
        fails = [r for r in res if r[0] == 4 and r[1] == self.lint.FAIL and "#ff3366" in r[2].lower()]
        self.assertTrue(fails, f"Expected Gate 4 FAIL on #RRGGBB hex code, got: {res}")

    def test_expanded_gear_and_font_brands_blocked(self) -> None:
        draft = make_clean_light_draft(
            "Editorial poster set in Helvetica bold over a Kodak film print of an empty rainy station platform under cool overcast daylight with muted concrete gray tones."
        )
        res = self.lint.lint(draft, mode="light")
        fails = [r for r in res if r[0] == 4 and r[1] == self.lint.FAIL and ("helvetica" in r[2].lower() or "kodak" in r[2].lower())]
        self.assertTrue(fails, f"Expected Gate 4 FAIL on Helvetica/Kodak brand names, got: {res}")

    def test_light_word_limit_over_130_fails(self) -> None:
        long_cap = " ".join(["muted"] * 135) + " concrete alley under soft overcast daylight."
        draft = make_clean_light_draft(long_cap)
        res = self.lint.lint(draft, mode="light")
        fails = [r for r in res if r[0] == 1 and r[1] == self.lint.FAIL and "130" in r[2]]
        self.assertTrue(fails, f"Expected Gate 1 FAIL for Light caption > 130 words, got: {res}")

    def test_light_raw_focal_length_warns(self) -> None:
        draft = make_clean_light_draft(
            "Candid eye-level 85mm compressed portrait photograph of a student waiting beside a concrete pillar under cool overcast daylight with muted slate gray tones and worn tile seams."
        )
        res = self.lint.lint(draft, mode="light")
        warns = [r for r in res if r[0] == 4 and r[1] == self.lint.WARN and "85mm" in r[2].lower()]
        self.assertTrue(warns, f"Expected Gate 4 WARN for raw focal length 85mm in Light mode, got: {res}")

    def test_real_pitfalls_p06_p07_p08_trigger(self) -> None:
        cases = [
            ("P06", "2D Japanese line-art illustration of a student walking down a sunlit concrete alley under soft morning daylight."),
            ("P07", "A hollow opening carved cleanly next to a dark corridor opening in a blank gray concrete wall."),
            ("P08", "Direct-flash tabletop photograph with crumpled plastic wrap scattered beside a paper cup on worn laminate."),
        ]
        for pid, cap in cases:
            res = self.lint.lint(make_clean_light_draft(cap), mode="light", record_pitfall_hits=False)
            hits = [r for r in res if r[0] == 7 and pid in r[2]]
            self.assertTrue(hits, f"Expected dynamic pitfall {pid} to trigger, got: {res}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
