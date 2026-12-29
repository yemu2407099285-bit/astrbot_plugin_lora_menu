#!/usr/bin/env python3
"""prompt-craft v7.0 end-to-end regression test suite (zero external dependencies).

Covers v7.0 core contracts using Python standard library `unittest`:
1. compile_prompt.py: abs/xyxy -> abs_centralized/yxyx, double-quote blocking,
   non-text `text` field blocking, 16-multiple canvas validation, z_layer stripping.
2. align_bboxes.py: width/height 16-multiple & x1<x2/y1<y2 validation,
   `object` with `z_layer="bg"` background-to-foreground sorting.
3. deliver_prompt.py: cross-directory direct execution without `No module named 'lint'`,
   `--mode light` and `--mode spatial` support.
4. batch_deliver.py: compiling 2+ drafts into `ComfyUI-BatchPromptResParser` format
   and `--fix-ids` selective recompilation support.
5. lint.py: blocking `anime`/`masterpiece`, catching negative-word reverse activation
   (e.g., `zero glow`) or heavy-medium shrinkage warnings.
6. ignite_roll.py & bank_manage.py: default `story` lane and 5-field slim `user_bank`
   validation.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_ROOT = SCRIPTS_DIR.parent
REFERENCES_DIR = SKILL_ROOT / "references"
ASSETS_DIR = SKILL_ROOT / "assets"


def run_py(
    script_name: str,
    args: list[str],
    *,
    cwd: Path | str | None = None,
    timeout: int = 30,
) -> subprocess.CompletedProcess[str]:
    """Run a v7 script via `python3 -B` with UTF-8 stdio."""
    script_path = SCRIPTS_DIR / script_name
    if not script_path.is_file():
        raise AssertionError(f"Required v7 script not found: {script_path}")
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


def get_help_text(script_name: str, extra_args: list[str] | None = None) -> str:
    """Return combined `--help` stdout/stderr for CLI flag probing."""
    res = run_py(script_name, [*(extra_args or []), "--help"])
    return (res.stdout or "") + "\n" + (res.stderr or "")


def write_minimal_png(path: Path, width: int = 64, height: int = 96) -> Path:
    """Write a valid RGB PNG using only Python stdlib (zlib + struct)."""
    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    raw_row = b"\x00" + (b"\x40\x50\x60" * width)
    raw = raw_row * height
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    png_bytes = (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(raw, level=1))
        + _chunk(b"IEND", b"")
    )
    path.write_bytes(png_bytes)
    return path


def make_valid_layout_draft(
    *,
    width: int = 1024,
    height: int = 1536,
    summary_caption: str | None = None,
    items: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build a clean v7 Spatial Layout draft (abs + xyxy, zero double-quotes, zero banned brand words)."""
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
            "meta": ["film photography", "coastal dusk"],
            "canvas": "single",
            "caption": summary_caption,
        },
        "items": items,
    }


def make_valid_light_draft(caption: str | None = None) -> dict[str, Any]:
    """Build a clean v7 Light-track pure caption draft."""
    if caption is None:
        caption = (
            "Shot on 35mm matte color negative film with fine natural grain and subtle halation along "
            "specular edges. Quiet late-afternoon corner bookstore interior in muted cedar brown, "
            "off-white paper, and slate gray, with a single crimson bookmark as a small accent. "
            "A tall wooden ladder leans against warped oak shelves packed with clothbound books; "
            "warm low-angle sunlight cuts diagonally through a dusty transom window, illuminating "
            "floating paper lint and worn linoleum scuffs. Near the right third, a young woman in an "
            "olive knit cardigan reaches upward mid-motion to slide a hardcover back into place, her "
            "wrist catching the rim light while the foreground stack of tied paperbacks sits slightly "
            "out of focus."
        )
    return {"caption": caption}


class TestStaticAssetsMigrated(unittest.TestCase):
    """Sanity checks that migrated static assets exist and parse cleanly."""

    def test_static_assets_present_and_valid(self) -> None:
        required = [
            SKILL_ROOT / "LICENSE",
            REFERENCES_DIR / "starter_bank.json",
            REFERENCES_DIR / "user_bank.json",
            ASSETS_DIR / "frustum_3d_moss.html",
        ]
        for path in required:
            self.assertTrue(path.is_file(), f"Missing migrated asset: {path}")
            self.assertGreater(path.stat().st_size, 0, f"Empty migrated asset: {path}")

        starter = json.loads((REFERENCES_DIR / "starter_bank.json").read_text(encoding="utf-8"))
        self.assertIsInstance(starter, list)
        self.assertGreaterEqual(len(starter), 30)

        user_bank = json.loads((REFERENCES_DIR / "user_bank.json").read_text(encoding="utf-8"))
        self.assertIsInstance(user_bank, list)



class TestCompilePrompt(unittest.TestCase):
    """Contract tests for scripts/compile_prompt.py."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write_json(self, name: str, payload: dict[str, Any]) -> Path:
        p = self.tmp_dir / name
        p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return p

    def test_abs_xyxy_to_abs_centralized_yxyx_and_strip_z_layer(self) -> None:
        draft = make_valid_layout_draft(
            width=1024,
            height=1536,
            items=[
                {
                    "label": "object",
                    "z_layer": "bg",
                    "bbox": [128, 256, 896, 1280],
                    "caption": "Weathered stone archway framing misty hills.",
                },
                {
                    "label": "character",
                    "bbox": [320, 512, 704, 1408],
                    "caption": "Traveler in a muted wool coat walking through the arch.",
                },
                {
                    "label": "text",
                    "text": "HARBOR 07",
                    "bbox": [64, 64, 384, 160],
                    "caption": "Bold stencil lettering painted in faded white on the top-left beam.",
                },
            ],
        )
        draft_path = self._write_json("valid_layout.json", draft)
        res = run_py("compile_prompt.py", [str(draft_path)])
        self.assertEqual(res.returncode, 0, f"compile_prompt failed: {res.stderr}")

        lines = [ln for ln in res.stdout.splitlines() if ln.strip()]
        self.assertEqual(len(lines), 1, "Compiled layout must be single-line JSON")
        self.assertNotIn('\\"', lines[0], "Compiled JSON must not contain escaped double quotes")

        compiled = json.loads(lines[0])
        self.assertEqual(compiled["bbox_coord_space"], "abs_centralized")
        self.assertEqual(compiled["bbox_format"], "yxyx")
        self.assertEqual(len(compiled["items"]), 3)

        # width=1024 (half=512), height=1536 (half=768)
        # [x1=128, y1=256, x2=896, y2=1280] -> [y1-768, x1-512, y2-768, x2-512] = [-512, -384, 512, 384]
        self.assertEqual(compiled["items"][0]["bbox"], [-512, -384, 512, 384])
        self.assertNotIn("z_layer", compiled["items"][0], "Internal z_layer must be stripped")
        # [x1=320, y1=512, x2=704, y2=1408] -> [-256, -192, 640, 192]
        self.assertEqual(compiled["items"][1]["bbox"], [-256, -192, 640, 192])
        self.assertEqual(compiled["items"][2]["text"], "HARBOR 07")

    def test_rejects_double_quote_in_summary_and_item_strings(self) -> None:
        bad_summary = make_valid_layout_draft(
            summary_caption='Matte film frame showing a neon sign reading "OPEN" in the fog.'
        )
        res1 = run_py("compile_prompt.py", [str(self._write_json("bad_q_summary.json", bad_summary))])
        self.assertNotEqual(res1.returncode, 0, 'Must reject double quote (") inside summary.caption')

        bad_item = make_valid_layout_draft()
        bad_item["items"][0]["caption"] = 'Cracked wall with chalk writing "EXIT" beside the pipe.'
        res2 = run_py("compile_prompt.py", [str(self._write_json("bad_q_item.json", bad_item))])
        self.assertNotEqual(res2.returncode, 0, 'Must reject double quote (") inside items[].caption')

    def test_rejects_text_field_on_non_text_item(self) -> None:
        bad_draft = make_valid_layout_draft()
        bad_draft["items"][0]["text"] = "ILLEGAL_ON_OBJECT"
        res = run_py("compile_prompt.py", [str(self._write_json("bad_text_field.json", bad_draft))])
        self.assertNotEqual(res.returncode, 0, 'Must reject "text" field on label="object"')

        bad_char = make_valid_layout_draft()
        bad_char["items"][1]["text"] = "ILLEGAL_ON_CHAR"
        res2 = run_py("compile_prompt.py", [str(self._write_json("bad_char_text.json", bad_char))])
        self.assertNotEqual(res2.returncode, 0, 'Must reject "text" field on label="character"')

    def test_rejects_non_multiple_of_16_canvas(self) -> None:
        bad_w = make_valid_layout_draft(width=1000, height=1536)
        res_w = run_py("compile_prompt.py", [str(self._write_json("bad_w.json", bad_w))])
        self.assertNotEqual(res_w.returncode, 0, "Must reject width not divisible by 16")

        bad_h = make_valid_layout_draft(width=1024, height=1530)
        res_h = run_py("compile_prompt.py", [str(self._write_json("bad_h.json", bad_h))])
        self.assertNotEqual(res_h.returncode, 0, "Must reject height not divisible by 16")


class TestAlignBboxes(unittest.TestCase):
    """Contract tests for scripts/align_bboxes.py."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write_json(self, name: str, payload: dict[str, Any]) -> Path:
        p = self.tmp_dir / name
        p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return p

    def test_rejects_invalid_wh_and_inverted_bbox(self) -> None:
        bad_wh = make_valid_layout_draft(width=1010, height=1536)
        res_wh = run_py("align_bboxes.py", ["verify", str(self._write_json("bad_wh.json", bad_wh))])
        self.assertNotEqual(res_wh.returncode, 0, "align_bboxes must reject non-16-multiple width")

        inverted_x = make_valid_layout_draft()
        inverted_x["items"][0]["bbox"] = [600, 128, 400, 800]  # x1 > x2
        res_x = run_py("align_bboxes.py", ["verify", str(self._write_json("inv_x.json", inverted_x))])
        self.assertNotEqual(res_x.returncode, 0, "align_bboxes must reject x1 >= x2")

        inverted_y = make_valid_layout_draft()
        inverted_y["items"][0]["bbox"] = [100, 800, 400, 800]  # y1 == y2
        res_y = run_py("align_bboxes.py", ["verify", str(self._write_json("inv_y.json", inverted_y))])
        self.assertNotEqual(res_y.returncode, 0, "align_bboxes must reject y1 >= y2")

    def test_object_with_z_layer_bg_sorts_before_props_and_characters(self) -> None:
        draft = make_valid_layout_draft(
            width=1024,
            height=1536,
            items=[
                {
                    "label": "character",
                    "bbox": [322, 450, 702, 1406],
                    "caption": "Standing traveler holding a lantern.",
                },
                {
                    "label": "object",
                    "bbox": [640, 800, 768, 960],
                    "caption": "Small brass lantern prop in the foreground hand.",
                },
                {
                    "label": "object",
                    "z_layer": "bg",
                    "bbox": [160, 208, 352, 400],  # small area, must still sort first via z_layer=bg
                    "caption": "Distant lighthouse tower far in the background mist.",
                },
            ],
        )
        in_path = self._write_json("unsorted.json", draft)
        out_path = self.tmp_dir / "aligned.json"
        res = run_py("align_bboxes.py", ["verify", str(in_path), "--out-draft", str(out_path)])
        self.assertEqual(res.returncode, 0, f"align_bboxes verify failed: {res.stderr}\n{res.stdout}")
        self.assertTrue(out_path.is_file(), "Aligned draft output file was not created")

        aligned = json.loads(out_path.read_text(encoding="utf-8"))
        captions = [it["caption"] for it in aligned["items"]]
        self.assertIn("lighthouse", captions[0].lower(), "object with z_layer='bg' must sort first")
        self.assertEqual(aligned["items"][-1]["label"], "character", "character must sort after bg/prop objects")
        for it in aligned["items"]:
            self.assertNotIn("z_layer", it, "z_layer must be stripped from aligned draft")
            for coord in it["bbox"]:
                self.assertEqual(coord % 16, 0, f"Aligned bbox coord must snap to 16px: {it['bbox']}")


class TestDeliverPrompt(unittest.TestCase):
    """Contract tests for scripts/deliver_prompt.py."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_cross_directory_execution_light_and_spatial(self) -> None:
        # Execute from an unrelated temp directory to verify zero `No module named 'lint'` error.
        light_draft = self.tmp_dir / "light.json"
        light_out = self.tmp_dir / "light_out.txt"
        light_draft.write_text(
            json.dumps(make_valid_light_draft(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        res_light = run_py(
            "deliver_prompt.py",
            [str(light_draft), "--mode", "light", "--no-archive", "--no-record", "--output", str(light_out)],
            cwd=self.tmp_dir,
        )
        combined_light = (res_light.stdout or "") + "\n" + (res_light.stderr or "")
        self.assertNotIn("No module named 'lint'", combined_light)
        self.assertNotIn("ModuleNotFoundError", combined_light)
        self.assertEqual(
            res_light.returncode,
            0,
            f"deliver_prompt --mode light failed from foreign cwd:\n{combined_light}",
        )
        self.assertTrue(light_out.is_file() and light_out.read_text(encoding="utf-8").strip())

        # Verify --mode spatial from the same unrelated cwd.
        help_txt = get_help_text("deliver_prompt.py")
        spatial_draft = self.tmp_dir / "spatial.json"
        spatial_out = self.tmp_dir / "spatial_out.txt"
        preview_png = write_minimal_png(self.tmp_dir / "preview_2d.png")
        spatial_draft.write_text(
            json.dumps(make_valid_layout_draft(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        spatial_args = [str(spatial_draft), "--mode", "spatial", "--no-archive", "--no-record", "--output", str(spatial_out)]
        if "--no-frustum-reason" in help_txt:
            spatial_args.extend(["--no-frustum-reason", "unit test spatial non-swap regression"])
        if "--preview" in help_txt:
            spatial_args.extend(["--preview", str(preview_png)])

        res_spatial = run_py("deliver_prompt.py", spatial_args, cwd=self.tmp_dir)
        combined_spatial = (res_spatial.stdout or "") + "\n" + (res_spatial.stderr or "")
        self.assertNotIn("No module named 'lint'", combined_spatial)
        self.assertEqual(
            res_spatial.returncode,
            0,
            f"deliver_prompt --mode spatial failed:\n{combined_spatial}",
        )
        self.assertTrue(spatial_out.is_file())
        out_text = spatial_out.read_text(encoding="utf-8").strip()
        self.assertIn("abs_centralized", out_text)
        self.assertIn("yxyx", out_text)


class TestBatchDeliver(unittest.TestCase):
    """Contract tests for scripts/batch_deliver.py."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_batch_compile_two_drafts_comfyui_and_fix_ids(self) -> None:
        help_txt = get_help_text("batch_deliver.py")
        self.assertIn("--fix-ids", help_txt, "batch_deliver.py must expose --fix-ids")

        d1 = make_valid_light_draft(
            "Shot on 35mm matte color negative film with delicate organic grain. "
            "Muted indigo dusk and warm amber tungsten 80/20 palette inside a rain-streaked "
            "commuter train car. A young cyclist in a damp olive windbreaker rests her helmet "
            "against the scratched aluminum pole, droplets clinging to her sleeves while blurred "
            "station sodium lights streak past the misted glass window."
        )
        d2 = make_valid_light_draft(
            "Printed matte architectural risograph poster aesthetic with subtle paper fiber tooth "
            "and soft ink registration offset. Muted warm stone, sage green, and slate gray 80/20 "
            "palette across a sunlit greenhouse walkway at noon. A botanist in a faded canvas apron "
            "leans over clay pots with watering shears mid-trim, dappled glasshouse shadows falling "
            "across terracotta tiles and damp soil."
        )

        batch_list_path = self.tmp_dir / "batch_drafts.json"
        batch_list = [
            {"title": "01_RainTrain", "width": 1536, "height": 1024, "draft": d1},
            {"title": "02_Greenhouse", "width": 1024, "height": 1536, "draft": d2},
        ]
        batch_list_path.write_text(json.dumps(batch_list, ensure_ascii=False, indent=2), encoding="utf-8")

        out_all = self.tmp_dir / "batch_all.txt"
        out_fix = self.tmp_dir / "batch_fix.txt"

        common_flags = ["--mode", "light"]
        if "--no-record" in help_txt:
            common_flags.append("--no-record")

        res_all = run_py(
            "batch_deliver.py",
            [str(batch_list_path), *common_flags, "--no-archive", "--output", str(out_all)],
            cwd=self.tmp_dir,
        )
        combined_all = (res_all.stdout or "") + "\n" + (res_all.stderr or "")
        self.assertEqual(res_all.returncode, 0, f"batch_deliver full run failed:\n{combined_all}")

        batch_text = out_all.read_text(encoding="utf-8")
        headers = re.findall(r"^###\s+.+\|\s*\d+x\d+\s*$", batch_text, flags=re.MULTILINE)
        self.assertGreaterEqual(
            len(headers),
            2,
            f"Expected 2+ ComfyUI-BatchPromptResParser ASCII headers (### Title | WxH), got:\n{batch_text}",
        )
        self.assertNotIn("×", batch_text, "ComfyUI batch headers must use ASCII 'x', never full-width '×'")

        # Selective recompilation with --fix-ids 2
        res_fix = run_py(
            "batch_deliver.py",
            [str(batch_list_path), *common_flags, "--fix-ids", "2", "--no-archive", "--output", str(out_fix)],
            cwd=self.tmp_dir,
        )
        combined_fix = (res_fix.stdout or "") + "\n" + (res_fix.stderr or "")
        self.assertEqual(res_fix.returncode, 0, f"batch_deliver --fix-ids failed:\n{combined_fix}")

        fix_text = out_fix.read_text(encoding="utf-8")
        fix_headers = re.findall(r"^###\s+.+\|\s*\d+x\d+\s*$", fix_text, flags=re.MULTILINE)
        self.assertEqual(
            len(fix_headers),
            1,
            f"--fix-ids 2 should output only 1 recompiled entry, got:\n{fix_text}",
        )
        self.assertIn("02_Greenhouse", fix_headers[0])


class TestLint(unittest.TestCase):
    """Contract tests for scripts/lint.py."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run_lint_on_caption(self, name: str, caption: str) -> subprocess.CompletedProcess[str]:
        p = self.tmp_dir / name
        p.write_text(json.dumps({"caption": caption}, ensure_ascii=False, indent=2), encoding="utf-8")
        return run_py("lint.py", [str(p)])

    def test_blocks_masterpiece(self) -> None:
        res_mp = self._run_lint_on_caption(
            "bad_masterpiece.json",
            "masterpiece, best quality, 35mm film photograph of a quiet coastal pier at dusk.",
        )
        self.assertNotEqual(
            res_mp.returncode,
            0,
            f"lint.py must block 'masterpiece'. stdout={res_mp.stdout} stderr={res_mp.stderr}",
        )

    def test_blocks_anime(self) -> None:
        res_anime = self._run_lint_on_caption(
            "bad_anime.json",
            "anime illustration of a girl standing on a rooftop at sunset with warm sky.",
        )
        self.assertNotEqual(
            res_anime.returncode,
            0,
            f"lint.py must block 'anime' prefix/token. stdout={res_anime.stdout} stderr={res_anime.stderr}",
        )

    def test_catches_negative_word_reverse_activation(self) -> None:
        res_neg = self._run_lint_on_caption(
            "neg_trigger.json",
            "Shot on matte film in muted slate and warm stone tones. A quiet stone chapel "
            "at dusk with zero glow on the brass candlesticks, unlit candle wax dripping down "
            "the iron holder, and cool overcast window light across worn flagstones.",
        )
        neg_output = ((res_neg.stdout or "") + "\n" + (res_neg.stderr or "")).lower()
        self.assertTrue(
            "zero glow" in neg_output and ("反向激活" in neg_output or "否定" in neg_output),
            f"lint.py Gate 7 must explicitly flag negative-word reverse activation.\nneg_out={neg_output}",
        )

    def test_catches_heavy_medium_character_shrinkage(self) -> None:
        p = self.tmp_dir / "heavy_shrink_spatial.json"
        draft = {
            "width": 1024,
            "height": 1024,
            "bbox_coord_space": "abs",
            "bbox_format": "xyxy",
            "summary": {
                "caption": "Heavy impasto oil painting with thick palette-knife texture in a quiet sunlit cafe."
            },
            "items": [
                {
                    "label": "character",
                    "bbox": [256, 128, 768, 960],
                    "caption": "A calm student in a dark coat sitting beside a wooden table holding a ceramic mug.",
                }
            ],
        }
        p.write_text(json.dumps(draft, ensure_ascii=False, indent=2), encoding="utf-8")
        res_shrink = run_py("lint.py", [str(p), "--no-record-hits"])
        shrink_output = (res_shrink.stdout or "") + "\n" + (res_shrink.stderr or "")
        self.assertIn(
            "impasto_paint",
            shrink_output,
            f"lint.py Gate 9b must flag missing impasto_paint lock on character.\nshrink_out={shrink_output}",
        )


class TestIgniteRollAndBankManage(unittest.TestCase):
    """Contract tests for scripts/ignite_roll.py and scripts/bank_manage.py."""

    def test_ignite_roll_defaults_to_story_lane(self) -> None:
        help_txt = get_help_text("ignite_roll.py")
        res = run_py("ignite_roll.py", ["--count", "2"])
        combined = (res.stdout or "") + "\n" + (res.stderr or "")
        self.assertEqual(res.returncode, 0, f"ignite_roll.py default run failed:\n{combined}")
        self.assertTrue(
            "story" in combined.lower() or "story" in help_txt.lower(),
            f"ignite_roll.py must default to 'story' lane.\nstdout={combined}\nhelp={help_txt}",
        )

    def test_bank_manage_validates_5_field_slim_user_bank(self) -> None:
        # 1. Verify CLI `stats` runs cleanly without error.
        res_stats = run_py("bank_manage.py", ["stats"])
        self.assertEqual(
            res_stats.returncode,
            0,
            f"bank_manage.py stats failed:\n{res_stats.stdout}\n{res_stats.stderr}",
        )

        # 2. Validate the 5-field slim user_bank schema directly via bank_manage.validate_entry.
        bm_path = SCRIPTS_DIR / "bank_manage.py"
        spec = importlib.util.spec_from_file_location("v7_bank_manage", bm_path)
        self.assertIsNotNone(spec)
        assert spec is not None and spec.loader is not None
        bm = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bm)

        valid_slim_entry = {
            "id": "U901",
            "title": "Dusk Pier Silhouette",
            "lane": "story",
            "tags": ["coastal", "dusk", "film"],
            "caption_blueprint": (
                "Matte medium-format color negative film photograph on muted slate and warm ochre "
                "80/20 palette, overcast coastal pier with weathered iron railings as [SUBJECT_1] "
                "pauses mid-stride beside a damp mooring bollard."
            ),
        }
        errors_valid = bm.validate_entry(valid_slim_entry, origin="user")
        self.assertEqual(
            errors_valid,
            [],
            f"Valid 5-field slim user_bank entry should pass validation, got: {errors_valid}",
        )

        invalid_entry = {
            "id": "U902",
            "title": "Missing Lane And Placeholder",
            "tags": ["coastal"],
            "caption_blueprint": "Short text without subject placeholder.",
        }
        errors_invalid = bm.validate_entry(invalid_entry, origin="user")
        self.assertTrue(
            len(errors_invalid) > 0,
            "Invalid user_bank entry missing required 5-field schema fields/placeholder must fail validation",
        )




class TestV701Hardening(unittest.TestCase):
    """v7.0.1+ regression tests covering all 10-reviewer findings with strict business assertions."""

    def test_compile_rejects_newlines_in_light_and_spatial(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            light_bad = Path(tmp) / "light_nl.json"
            light_bad.write_text(
                json.dumps({"caption": "Line one\nLine two"}, ensure_ascii=False),
                encoding="utf-8",
            )
            res_l = run_py("compile_prompt.py", [str(light_bad)])
            err_l = (res_l.stdout or "") + "\n" + (res_l.stderr or "")
            self.assertNotEqual(res_l.returncode, 0, "Light caption with newline must be rejected")
            self.assertNotIn("unrecognized arguments", err_l.lower())
            self.assertTrue("newline" in err_l.lower() or "换行" in err_l, f"Expected newline error, got: {err_l}")

            spatial_bad = Path(tmp) / "spatial_nl.json"
            spatial_bad.write_text(
                json.dumps(
                    {
                        "width": 1024,
                        "height": 1536,
                        "bbox_coord_space": "abs",
                        "bbox_format": "xyxy",
                        "summary": {"meta": ["film"], "canvas": "single", "caption": "Line one\r\nLine two"},
                        "items": [
                            {
                                "label": "character",
                                "bbox": [128, 128, 896, 1408],
                                "caption": "Standing girl in matte raincoat",
                            }
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            res_s = run_py("compile_prompt.py", [str(spatial_bad)])
            err_s = (res_s.stdout or "") + "\n" + (res_s.stderr or "")
            self.assertNotEqual(res_s.returncode, 0, "Spatial summary with newline must be rejected")
            self.assertNotIn("unrecognized arguments", err_s.lower())
            self.assertTrue("newline" in err_s.lower() or "换行" in err_s, f"Expected newline error, got: {err_s}")

    def test_align_bboxes_rejects_bad_label_oob_and_uppercase_z_layer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cases = [
                (
                    "bad_label",
                    [{"label": "charcter", "bbox": [128, 128, 512, 768], "caption": "typo label"}],
                    ("label", "character"),
                ),
                (
                    "oob_bbox",
                    [{"label": "character", "bbox": [128, 128, 1200, 768], "caption": "out of bounds"}],
                    ("bounds", "越界", "范围", "1024"),
                ),
                (
                    "upper_z",
                    [{"label": "object", "bbox": [128, 128, 512, 512], "z_layer": "BG", "caption": "upper"}],
                    ("z_layer", "bg"),
                ),
            ]
            for name, items, expected_tokens in cases:
                fp = Path(tmp) / f"{name}.json"
                fp.write_text(
                    json.dumps(
                        {
                            "width": 1024,
                            "height": 1024,
                            "bbox_coord_space": "abs",
                            "bbox_format": "xyxy",
                            "summary": {"caption": "test"},
                            "items": items,
                        }
                    ),
                    encoding="utf-8",
                )
                res = run_py("align_bboxes.py", ["verify", str(fp)])
                combined = ((res.stdout or "") + "\n" + (res.stderr or "")).lower()
                self.assertNotEqual(res.returncode, 0, f"align_bboxes.py verify must reject {name}")
                self.assertNotIn("invalid choice", combined, f"Argparse error disguised as pass for {name}: {combined}")
                self.assertNotIn("unrecognized arguments", combined)
                self.assertTrue(
                    any(tok in combined for tok in expected_tokens),
                    f"Expected business error {expected_tokens} for {name}, got:\n{combined}",
                )

    def test_gate_7d_allows_normal_lighting_and_blocks_backfire(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ok_fp = Path(tmp) / "ok_light.json"
            ok_fp.write_text(
                json.dumps(
                    {
                        "caption": (
                            "Matte 35mm film photograph on a muted overcast street, soft diffused "
                            "sky light with no harsh lighting and no glare on wet pavement as a "
                            "young traveler adjusts a canvas shoulder bag beside a brick doorway."
                        )
                    }
                ),
                encoding="utf-8",
            )
            res_ok = run_py("lint.py", [str(ok_fp), "--mode", "light"])
            combined_ok = (res_ok.stdout or "") + "\n" + (res_ok.stderr or "")
            self.assertIn("关 7 先验与反向激活：通过", combined_ok, f"Normal lighting phrase triggered Gate 7d:\n{combined_ok}")

            bad_fp = Path(tmp) / "bad_candle.json"
            bad_fp.write_text(
                json.dumps(
                    {
                        "caption": (
                            "Quiet stone table with unlit candles and ZERO CANDLELIGHT GLOW in an "
                            "overcast morning room with muted slate plaster walls."
                        )
                    }
                ),
                encoding="utf-8",
            )
            res_bad = run_py("lint.py", [str(bad_fp), "--mode", "light"])
            combined_bad = (res_bad.stdout or "") + "\n" + (res_bad.stderr or "")
            self.assertIn(
                "反向激活",
                combined_bad,
                f"Gate 7d must catch ZERO CANDLELIGHT GLOW / unlit candles:\n{combined_bad}",
            )

    def test_gate_9b_blocks_floral_print_bypass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fp = Path(tmp) / "floral_bypass.json"
            fp.write_text(
                json.dumps(
                    {
                        "width": 1024,
                        "height": 1536,
                        "bbox_coord_space": "abs",
                        "bbox_format": "xyxy",
                        "summary": {"caption": "Heavy hand-carved woodcut print illustration with rough gouge marks and matte ink."},
                        "items": [
                            {
                                "label": "character",
                                "bbox": [160, 160, 864, 1408],
                                "caption": "Smiling girl wearing a clean smooth floral print dress holding a parasol.",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            res = run_py("lint.py", [str(fp), "--mode", "spatial", "--swap"])
            combined = (res.stdout or "") + "\n" + (res.stderr or "")
            self.assertTrue(
                ("介质" in combined or "woodcut" in combined.lower() or "缩水" in combined or "回退" in combined),
                f"Gate 9b must not be bypassed by generic 'floral print':\n{combined}",
            )

    def test_gate_12_manga_intent_exempts_multi_panel_and_same_panel_interaction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # 1) 4-panel same character with halo: 0 FAIL
            fp = Path(tmp) / "manga_4panel.json"
            fp.write_text(
                json.dumps(
                    {
                        "width": 1024,
                        "height": 1536,
                        "bbox_coord_space": "abs",
                        "bbox_format": "xyxy",
                        "summary": {"caption": "Four-panel black-and-white ink manga page with crisp white gutters."},
                        "items": [
                            {"label": "character", "bbox": [48, 48, 480, 720], "caption": "Girl with cyan ring halo reading at desk, ink lines."},
                            {"label": "character", "bbox": [544, 48, 976, 720], "caption": "Same girl with cyan ring halo looking up surprised, ink lines."},
                            {"label": "character", "bbox": [48, 800, 480, 1472], "caption": "Same girl with cyan ring halo standing by window, ink lines."},
                            {"label": "character", "bbox": [544, 800, 976, 1472], "caption": "Same girl with cyan ring halo smiling softly, ink lines."},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            res = run_py("lint.py", [str(fp), "--mode", "spatial", "--intent", "manga"])
            combined = (res.stdout or "") + "\n" + (res.stderr or "")
            self.assertEqual(res.returncode, 0, f"--intent manga must exempt 4-panel same-character Gate 12 FAIL:\n{combined}")

            # 2) Same-panel two-character interaction inside explicit panel box: no overlap WARN
            fp_same = Path(tmp) / "manga_same_panel.json"
            fp_same.write_text(
                json.dumps(
                    {
                        "width": 1024,
                        "height": 1536,
                        "bbox_coord_space": "abs",
                        "bbox_format": "xyxy",
                        "summary": {"caption": "Two-panel black-and-white ink manga page with crisp white gutters."},
                        "items": [
                            {"label": "object", "bbox": [48, 48, 976, 720], "caption": "Top comic panel frame with clean black ink border."},
                            {"label": "object", "bbox": [48, 800, 976, 1472], "caption": "Bottom comic panel frame with clean black ink border."},
                            {"label": "character", "bbox": [128, 128, 544, 688], "caption": "First student leaning in to whisper, ink lines."},
                            {"label": "character", "bbox": [448, 144, 864, 688], "caption": "Second student listening closely side by side, ink lines."},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            res_same = run_py("lint.py", [str(fp_same), "--mode", "spatial", "--intent", "manga"])
            comb_same = (res_same.stdout or "") + "\n" + (res_same.stderr or "")
            self.assertEqual(res_same.returncode, 0, f"Same-panel manga failed:\n{comb_same}")
            self.assertNotIn("发生 BBox 重叠", comb_same, f"Same-panel interaction should not warn overlap:\n{comb_same}")

            # 3) Character crossing two panels must trigger cross-panel WARN
            fp_cross = Path(tmp) / "manga_cross_panel.json"
            fp_cross.write_text(
                json.dumps(
                    {
                        "width": 1024,
                        "height": 1536,
                        "bbox_coord_space": "abs",
                        "bbox_format": "xyxy",
                        "summary": {"caption": "Two-panel black-and-white ink manga page with crisp white gutters."},
                        "items": [
                            {"label": "object", "bbox": [48, 48, 976, 720], "caption": "Top comic panel frame with clean black ink border."},
                            {"label": "object", "bbox": [48, 800, 976, 1472], "caption": "Bottom comic panel frame with clean black ink border."},
                            {"label": "character", "bbox": [256, 400, 768, 1120], "caption": "Student crossing across top and bottom panel borders."},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            res_cross = run_py("lint.py", [str(fp_cross), "--mode", "spatial", "--intent", "manga"])
            comb_cross = (res_cross.stdout or "") + "\n" + (res_cross.stderr or "")
            self.assertIn("横跨多个分镜格", comb_cross, f"Cross-panel character must warn:\n{comb_cross}")

    def test_frustum_python_fallback_reverse_stackon_beside_and_normalized_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            spec_fp = Path(tmp) / "scene.json"
            out_png = Path(tmp) / "preview.png"
            out_json = Path(tmp) / "preview_frustum.json"
            # Intentionally reverse order: spoon beside cup, cup stackOn table, table last
            spec = {
                "width": 1024,
                "height": 768,
                "camera": {"pos": [0.0, 1.5, -5.2], "target": [0.0, 0.4, 0.0], "fov": 50},
                "objects": [
                    {"name": "spoon", "type": "box", "sx": 0.1, "sy": 0.05, "sz": 0.1, "beside": "cup", "side": "right", "gap": 0.1},
                    {"name": "cup", "type": "cylinder", "sx": 0.16, "sy": 0.38, "sz": 0.16, "stackOn": "table", "offset": [0.3, 0.0, -0.2]},
                    {"name": "table", "type": "box", "x": 1.0, "z": -0.5, "sx": 1.2, "sy": 0.75, "sz": 0.8},
                ],
                "texts": [
                    {"name": "title", "text": "KIVOTOS", "bbox": [0.1, 0.08, 0.9, 0.22]},
                ],
            }
            spec_fp.write_text(json.dumps(spec), encoding="utf-8")
            res = run_py(
                "frustum_preview.py",
                [
                    "--spec", str(spec_fp),
                    "--out", str(out_png),
                    "--out-json", str(out_json),
                    "--renderer", "python",
                ],
            )
            combined = (res.stdout or "") + "\n" + (res.stderr or "")
            self.assertEqual(res.returncode, 0, f"frustum_preview.py python fallback failed:\n{combined}")
            self.assertTrue(out_png.exists(), "Expected preview.png from python fallback")
            self.assertTrue(out_json.exists(), "Expected preview_frustum.json from python fallback")

            data = json.loads(out_json.read_text(encoding="utf-8"))
            by_label = {o["label"]: o["bbox_xyxy"] for o in data["objects"]}
            table_bb = by_label["table"]
            cup_bb = by_label["cup"]
            spoon_bb = by_label["spoon"]
            # Cup must inherit table's right-side X (> 512) and sit higher than table top (y1 smaller)
            self.assertGreater(cup_bb[0], 600, f"cup did not inherit table x + offset: {cup_bb}")
            self.assertLess(cup_bb[1], table_bb[1], f"cup did not stack above table: cup={cup_bb}, table={table_bb}")
            # Spoon beside cup must sit to the right of cup (not snapped to world origin ~512)
            self.assertGreaterEqual(spoon_bb[0], cup_bb[2], f"spoon beside cup did not inherit resolved cup x: spoon={spoon_bb}, cup={cup_bb}")
            # Normalized [0.1, 0.08, 0.9, 0.22] must scale onto 1024x768 canvas (~[96, 48, 928, 176])
            text_items = [it for it in data["moss_draft_skeleton"]["items"] if it["label"] == "text"]
            self.assertEqual(len(text_items), 1)
            tbb = text_items[0]["bbox"]
            self.assertGreater(tbb[2] - tbb[0], 700, f"Normalized text bbox was not scaled to pixel width: {tbb}")
            self.assertGreater(tbb[3] - tbb[1], 80, f"Normalized text bbox was not scaled to pixel height: {tbb}")

    def test_metrics_numpy_vs_pillow_parity_and_verify_vectorized(self) -> None:
        from PIL import Image
        import _metrics as m

        im = Image.new("RGB", (64, 64))
        px = im.load()
        for y in range(64):
            for x in range(64):
                px[x, y] = ((x * 4) % 256, (y * 4) % 256, ((x + y) * 2) % 256)

        with tempfile.TemporaryDirectory() as tmp:
            img_a = Path(tmp) / "a.png"
            img_b = Path(tmp) / "b.png"
            im.save(img_a)
            im.save(img_b)
            stats_np = m.measure_image(img_a)

            # Force pure-Pillow fallback in an isolated subprocess by blocking numpy import
            probe_code = (
                "import json, sys; sys.modules['numpy'] = None; "
                f"sys.path.insert(0, {str(SCRIPTS_DIR)!r}); "
                f"import _metrics; print(json.dumps(_metrics.measure_image({str(img_a)!r})))"
            )
            r_pil = subprocess.run(
                [sys.executable, "-B", "-c", probe_code],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(r_pil.returncode, 0, f"Pillow fallback failed: {r_pil.stderr}")
            stats_pil = json.loads(r_pil.stdout.strip())
            for key in ("mean", "med", "dark", "mid", "bright", "p1", "p99", "sat", "lit", "shadow", "soft", "strong", "flat"):
                self.assertIn(key, stats_np)
                self.assertIn(key, stats_pil)
                self.assertAlmostEqual(
                    stats_np[key],
                    stats_pil[key],
                    places=2,
                    msg=f"NumPy vs Pillow mismatch on {key}: np={stats_np[key]} vs pil={stats_pil[key]}",
                )

            res = run_py("verify.py", [str(img_a), str(img_b), "--out", str(Path(tmp) / "verify_out.jpg")])
            self.assertEqual(res.returncode, 0, f"verify.py failed:\n{res.stdout}\n{res.stderr}")

    def test_batch_deliver_4_shots_allow_partial_zero_mix_diversity_and_frustum_automatch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            drafts = []
            for i in range(4):
                drafts.append(
                    {
                        "title": f"Shot_{i+1}",
                        "width": 1024,
                        "height": 1536,
                        "draft": {
                            "width": 1024,
                            "height": 1536,
                            "bbox_coord_space": "abs",
                            "bbox_format": "xyxy",
                            "summary": {"caption": f"Quiet station platform {i+1} under cool overcast dusk, eye-level medium full shot with damp concrete reflections."},
                            "items": [
                                {
                                    "label": "character",
                                    "bbox": [192, 160, 832, 1408],
                                    "caption": (
                                        f"Student {i+1} with 5.5-head slender proportions in three-quarter view facing viewer's right, "
                                        f"matte wool coat with woven fabric texture, left hand gripping leather strap and right hand holding paper ticket, "
                                        f"loafer soles planted squarely on the damp concrete platform."
                                    ),
                                }
                            ],
                        },
                    }
                )
            drafts_partial = json.loads(json.dumps(drafts))
            drafts_partial[3]["draft"]["summary"]["caption"] = "masterpiece best quality anime girl"

            batch_ok = Path(tmp) / "batch4.json"
            batch_ok.write_text(json.dumps(drafts), encoding="utf-8")
            res_ok = run_py("batch_deliver.py", [str(batch_ok), "--mode", "spatial", "--swap", "--no-record", "--no-archive"])
            self.assertEqual(res_ok.returncode, 0, f"4-shot spatial batch failed:\n{res_ok.stdout}\n{res_ok.stderr}")
            self.assertIn("### Shot_1 | 1024x1536", res_ok.stdout)
            self.assertIn("### Shot_4 | 1024x1536", res_ok.stdout)
            # 4 near-identical shots must trigger intra-batch diversity warning
            self.assertIn("Batch-Diversity-Warn:", res_ok.stderr)
            self.assertNotIn("Batch-Diversity-Warn: 0", res_ok.stderr)

            # Same 4 shots with --intent manga must exempt intra-batch diversity warning
            res_manga = run_py("batch_deliver.py", [str(batch_ok), "--mode", "spatial", "--intent", "manga", "--no-archive"])
            self.assertEqual(res_manga.returncode, 0, f"manga batch failed:\n{res_manga.stderr}")
            self.assertIn("Batch-Diversity-Warn: 0", res_manga.stderr)

            # Auto-discover sibling Shot_1_frustum.json in JSON list mode (broken frustum JSON proves discovery fired)
            bad_frustum = Path(tmp) / "Shot_1_frustum.json"
            bad_frustum.write_text(json.dumps({"width": 512, "height": 512, "objects": []}), encoding="utf-8")
            res_auto = run_py("batch_deliver.py", [str(batch_ok), "--mode", "spatial", "--fix-ids", "1", "--no-record", "--no-archive"])
            self.assertNotEqual(res_auto.returncode, 0, "Auto-matched mismatched Shot_1_frustum.json must block delivery")
            bad_frustum.unlink()

            batch_p = Path(tmp) / "batch4_partial.json"
            batch_p.write_text(json.dumps(drafts_partial), encoding="utf-8")
            res_p = run_py(
                "batch_deliver.py",
                [str(batch_p), "--mode", "spatial", "--swap", "--allow-partial", "--no-record", "--no-archive"],
            )
            self.assertEqual(res_p.returncode, 0, f"--allow-partial should emit passing shots:\n{res_p.stderr}")
            self.assertIn("### Shot_1 | 1024x1536", res_p.stdout)
            self.assertNotIn("### Shot_4 | 1024x1536", res_p.stdout)

            drafts_mix = [
                {"title": "Light 1", "width": 1024, "height": 1536, "draft": {"caption": "Matte overcast alley photograph with brick wall and damp stones."}},
                drafts[0],
            ]
            batch_mix = Path(tmp) / "batch_mix.json"
            batch_mix.write_text(json.dumps(drafts_mix), encoding="utf-8")
            res_mix = run_py("batch_deliver.py", [str(batch_mix), "--mode", "auto", "--no-record", "--no-archive"])
            self.assertNotEqual(res_mix.returncode, 0, "Zero-Mix must reject mixing Light and Spatial in same batch")
            self.assertIn("BATCH MIX FAIL", res_mix.stderr)

    def test_bank_search_list_parity_and_ignite_roll_7_perspectives(self) -> None:
        res_search = run_py("bank_manage.py", ["search", "--tag", "35mm"])
        self.assertEqual(res_search.returncode, 0, f"bank_manage search --tag 35mm failed:\n{res_search.stderr}")
        self.assertTrue(len((res_search.stdout or "").strip()) > 20, "bank_manage search --tag 35mm should return entries")

        # list --pool film and search --pool film must match the exact same count (> 0)
        res_list_film = run_py("bank_manage.py", ["list", "--pool", "film"])
        res_search_film = run_py("bank_manage.py", ["search", "--pool", "film"])
        self.assertEqual(res_list_film.returncode, 0, res_list_film.stderr)
        self.assertEqual(res_search_film.returncode, 0, res_search_film.stderr)
        m_list = re.search(r"共\s+(\d+)\s+条", res_list_film.stdout)
        m_search = re.search(r"命中\s+(\d+)\s+条", res_search_film.stdout)
        self.assertIsNotNone(m_list, res_list_film.stdout)
        self.assertIsNotNone(m_search, res_search_film.stdout)
        assert m_list is not None and m_search is not None
        self.assertGreater(int(m_list.group(1)), 0, "list --pool film must not return 0")
        self.assertEqual(int(m_list.group(1)), int(m_search.group(1)), "list --pool film must match search --pool film")

        res_pool = run_py("ignite_roll.py", ["--pool", "spatial", "--count", "2"])
        self.assertEqual(res_pool.returncode, 0, f"ignite_roll --pool spatial failed:\n{res_pool.stderr}")

        res_persp = run_py("ignite_roll.py", ["--lane", "perspective", "--count", "2"])
        self.assertEqual(res_persp.returncode, 0, f"ignite_roll --lane perspective failed:\n{res_persp.stderr}")

    def test_compile_rejects_double_quote_in_light_caption(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fp = Path(tmp) / "light_quote.json"
            fp.write_text(
                json.dumps({"caption": 'Matte 35mm street scene with sign reading "OPEN" on door.'}),
                encoding="utf-8",
            )
            res = run_py("compile_prompt.py", [str(fp)])
            combined = (res.stdout or "") + "\n" + (res.stderr or "")
            self.assertNotEqual(res.returncode, 0, "Light caption with double quote must be rejected")
            self.assertNotIn("unrecognized arguments", combined.lower())
            self.assertTrue("double quotes" in combined.lower() or "双引号" in combined, f"Expected quote error, got: {combined}")


    def test_compile_rejects_unhashable_canvas_and_label_as_value_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad_canvas = {
                "width": 1024,
                "height": 1536,
                "bbox_coord_space": "abs",
                "bbox_format": "xyxy",
                "summary": {"canvas": ["single"], "caption": "Matte 35mm coastal pier at dusk."},
                "items": [{"label": "object", "bbox": [64, 64, 512, 512], "caption": "Weathered pier wall."}],
            }
            fp1 = Path(tmp) / "bad_canvas.json"
            fp1.write_text(json.dumps(bad_canvas), encoding="utf-8")
            r1 = run_py("compile_prompt.py", [str(fp1)])
            out1 = (r1.stdout or "") + "\n" + (r1.stderr or "")
            self.assertNotEqual(r1.returncode, 0)
            self.assertNotIn("TypeError", out1)
            self.assertNotIn("Traceback", out1)
            self.assertIn("canvas", out1.lower())

            bad_label = {
                "width": 1024,
                "height": 1536,
                "bbox_coord_space": "abs",
                "bbox_format": "xyxy",
                "summary": {"canvas": "single", "caption": "Matte 35mm coastal pier at dusk."},
                "items": [{"label": ["character"], "bbox": [64, 64, 512, 512], "caption": "Weathered pier wall."}],
            }
            fp2 = Path(tmp) / "bad_label.json"
            fp2.write_text(json.dumps(bad_label), encoding="utf-8")
            r2 = run_py("compile_prompt.py", [str(fp2)])
            out2 = (r2.stdout or "") + "\n" + (r2.stderr or "")
            self.assertNotEqual(r2.returncode, 0)
            self.assertNotIn("TypeError", out2)
            self.assertNotIn("Traceback", out2)
            self.assertIn("label", out2.lower())

    def test_health_check_check2_scans_references_markdown_files(self) -> None:
        res = run_py("health_check.py", ["--quick", "--json"])
        self.assertEqual(res.returncode, 0, f"health_check --fast --json failed:\n{res.stdout}\n{res.stderr}")
        data = json.loads(res.stdout)
        checks = {c["id"]: c for c in data.get("checks", [])}
        self.assertIn("check_2", checks)
        scanned = checks["check_2"]["details"]["docs_scanned"]
        self.assertIn("SKILL.md", scanned)
        self.assertIn("README.md", scanned)
        self.assertIn("references/moss-layout.md", scanned)
        self.assertIn("references/reverse-engineer.md", scanned)
        self.assertEqual(checks["check_2"]["details"]["dead_links"], [])

    def test_v71_post_audit_metrics_verify_and_lint_sop_parity(self) -> None:
        from PIL import Image
        import _metrics as m

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            # 1. 1600x2 extreme narrow image must not crash np.gradient
            narrow = tdir / "narrow.png"
            Image.new("RGB", (1600, 2), (120, 120, 120)).save(narrow)
            prof = m.measure_image(str(narrow))
            self.assertEqual(prof["W"], 1600)
            self.assertEqual(prof["H"], 2)

            # 2. verify.py must FAIL (rc != 0) when aspect ratio + hue + local luminance completely diverge
            ref_p = tdir / "ref.png"
            out_p = tdir / "out.png"
            Image.new("RGB", (1024, 1280), (40, 80, 220)).save(ref_p)
            Image.new("RGB", (1280, 720), (40, 220, 60)).save(out_p)
            rv = run_py("verify.py", [str(ref_p), str(out_p)], cwd=tdir)
            self.assertNotEqual(rv.returncode, 0, f"verify.py must fail on aspect+hue+lum mismatch:\n{rv.stdout}")

            # 3. reverse-engineer SOP phrasing (viewer's left/right + zero watermark + nothing reaches pure white)
            sop_draft = {
                "width": 1024,
                "height": 1536,
                "bbox_coord_space": "abs",
                "bbox_format": "xyxy",
                "summary": {
                    "canvas": "single",
                    "caption": (
                        "Quiet coastal concrete pier at dusk under muted overcast light, "
                        "nothing reaches pure white, clean borderless full-bleed frame with zero platform watermark "
                        "and zero artist signature."
                    ),
                },
                "items": [
                    {
                        "label": "character",
                        "bbox": [320, 256, 704, 1408],
                        "caption": (
                            "Young woman with 5.5-head slender proportions in three-quarter view facing viewer's right, "
                            "near arm on the viewer's left raised holding a brass lantern, far arm on the viewer's right "
                            "hanging relaxed at her side, leather boots planted squarely on the wet concrete pier."
                        ),
                    }
                ],
            }
            sop_fp = tdir / "sop.json"
            sop_fp.write_text(json.dumps(sop_draft), encoding="utf-8")
            rl = run_py("deliver_prompt.py", [str(sop_fp), "--mode", "light", "--swap", "--ref", str(ref_p), "--no-archive", "--no-record"])
            out_l = (rl.stdout or "") + "\n" + (rl.stderr or "")
            self.assertEqual(rl.returncode, 0, f"SOP-compliant draft with --swap & --ref must pass:\n{out_l}")
            gate_lines = "\n".join(line for line in out_l.splitlines() if line.startswith("["))
            self.assertNotIn("pure white", gate_lines.lower())
            self.assertNotIn("watermark", gate_lines.lower())

    def test_v71_frustum_to_align_bboxes_int_z_layer_interleaved(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            spec_fp = tdir / "interleaved.json"
            out_png = tdir / "p.png"
            out_json = tdir / "p.json"
            spec = {
                "width": 1024, "height": 1536,
                "camera": {"pos": [0.0, 1.5, -5.5], "target": [0.0, 1.0, 0.0], "fov": 50},
                "objects": [
                    {"name": "char_back", "type": "human", "x": -0.3, "z": 1.5},
                    {"name": "mid_pillar", "type": "box", "x": 0.0, "z": 0.0, "sx": 0.35, "sy": 2.0, "sz": 0.35},
                    {"name": "char_front", "type": "human", "x": 0.3, "z": -1.5},
                ],
            }
            spec_fp.write_text(json.dumps(spec), encoding="utf-8")
            rf = run_py("frustum_preview.py", ["--spec", str(spec_fp), "--out", str(out_png), "--out-json", str(out_json), "--renderer", "python"])
            self.assertEqual(rf.returncode, 0, rf.stderr)
            skel = json.loads(out_json.read_text(encoding="utf-8"))["moss_draft_skeleton"]
            skel["summary"] = {"canvas": "single", "caption": "Matte 35mm documentary corridor scene."}
            for it in skel["items"]:
                it["caption"] = "Subject or pillar in matte film lighting with grounded contact."
            draft_fp = tdir / "skel_draft.json"
            draft_fp.write_text(json.dumps(skel), encoding="utf-8")
            ra = run_py("align_bboxes.py", ["verify", str(draft_fp)])
            self.assertEqual(ra.returncode, 0, f"align_bboxes must accept int z_layer from frustum_preview:\n{ra.stdout}\n{ra.stderr}")

if __name__ == "__main__":
    unittest.main(verbosity=2)
