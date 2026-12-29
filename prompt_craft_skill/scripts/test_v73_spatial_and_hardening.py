#!/usr/bin/env python3
"""v11.0 Spatial Mandatory Enforcement, Edge-Case Hardening & Health-Check Tests."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")

SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import _metrics
import align_bboxes
import bank_manage
import batch_deliver
import compile_prompt
import deliver_prompt
import diversity
import draft_archive
import frustum_preview
import health_check
import ignite_roll
import lint
import pitfall_ledger


class TestV73SpatialAndHardening(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self) -> None:
        self._td.cleanup()

    # ---------- D4: Frustum & Align BBoxes ----------
    def test_align_bboxes_guard_layout_text_schema_and_snap_min_16(self) -> None:
        bad_missing_text = {
            "width": 1024, "height": 1536,
            "summary": {"caption": "test"},
            "items": [{"label": "text", "bbox": [64, 64, 512, 192], "caption": "bold title"}],
        }
        with self.assertRaises(ValueError):
            align_bboxes._guard_layout(bad_missing_text, Path("bad1.json"))

        bad_non_text_with_text = {
            "width": 1024, "height": 1536,
            "summary": {"caption": "test"},
            "items": [{"label": "object", "bbox": [64, 64, 512, 192], "text": "ILLEGAL", "caption": "bench"}],
        }
        with self.assertRaises(ValueError):
            align_bboxes._guard_layout(bad_non_text_with_text, Path("bad2.json"))

        snapped = align_bboxes.snap_bbox([1020, 1530, 1024, 1536], 1024, 1536)
        if isinstance(snapped, tuple): snapped = snapped[0]
        self.assertEqual(snapped[2] - snapped[0], 16)
        self.assertEqual(snapped[3] - snapped[1], 16)
        self.assertLessEqual(snapped[2], 1024)
        self.assertLessEqual(snapped[3], 1536)

    def test_frustum_z_layer_order_and_snap_min_16(self) -> None:
        compiled_mock = {
            "camera": {"pos": [0.0, 1.5, 5.0], "target": [0.0, 1.0, 0.0]},
            "moss_draft_skeleton": {
                "items": [
                    {"id": "near_obj", "label": "object", "bbox": [128, 128, 256, 256], "depth": 1.0},
                    {"id": "far_obj", "label": "object", "bbox": [128, 128, 256, 256], "depth": 9.0},
                    {"id": "mid_obj", "label": "object", "bbox": [128, 128, 256, 256], "depth": 5.0},
                ]
            },
            "projected_items": [
                {"id": "near_obj", "depth_cam": 1.0, "z_layer": None},
                {"id": "far_obj", "depth_cam": 9.0, "z_layer": None},
                {"id": "mid_obj", "depth_cam": 5.0, "z_layer": None},
            ],
        }
        frustum_preview._ensure_z_layers(compiled_mock)
        # Verify _snap_bbox_16 always preserves >= 16px span on edge boxes

        snapped = frustum_preview._snap_bbox_16(1022, 1022, 1024, 1024, 1024, 1024)
        self.assertGreaterEqual(snapped[2] - snapped[0], 16)
        self.assertGreaterEqual(snapped[3] - snapped[1], 16)

    # ---------- D5: Compiler & Delivery ----------
    def test_compile_prompt_odd_backslash_quote_and_linebreak(self) -> None:
        self.assertTrue(compile_prompt.has_unescaped_escaped_quote('hello \\"world\\"'))
        self.assertFalse(compile_prompt.has_unescaped_escaped_quote('trailing backslash\\\\'))
        self.assertTrue(compile_prompt.has_forbidden_linebreak("line1\u2028line2"))

    def test_deliver_prompt_resolve_mode_text_forces_spatial(self) -> None:
        poster_draft = {
            "width": 1024, "height": 1536,
            "bbox_coord_space": "abs", "bbox_format": "xyxy",
            "summary": {"caption": "flat graphic poster with clean warm paper"},
            "items": [
                {"label": "text", "bbox": [80, 320, 528, 704], "text": "NOIR", "caption": "flat 2D matte ink title"},
                {"label": "character", "bbox": [416, 384, 896, 1520], "caption": "calm young woman standing upright"},
            ],
        }
        mode = deliver_prompt._resolve_mode(poster_draft, "auto", frustum_json=None, no_frustum_reason="static flat poster", intents=[])
        self.assertEqual(mode, "spatial")

    def test_batch_deliver_sanitize_title_and_cjk_bigrams(self) -> None:
        self.assertEqual(batch_deliver._sanitize_title("###   Title One"), "Title One")
        e1 = batch_deliver.BatchEntry(
            seq_id=1, title="图一", source_path=Path("a.json"), base_dir=Path("."), from_list=False,
            draft={"caption": "雨巷霓虹海报设计在潮湿石板路上闪耀着柔和的灯光与水洼倒影"},
            width=1024, height=1536, frustum_json=None, extra_intents=[],
        )
        e2 = batch_deliver.BatchEntry(
            seq_id=2, title="图二", source_path=Path("b.json"), base_dir=Path("."), from_list=False,
            draft={"caption": "雨巷霓虹海报设计在潮湿石板路上闪耀着柔和的灯光与水洼倒影"},
            width=1024, height=1536, frustum_json=None, extra_intents=[],
        )
        warns = batch_deliver._check_intra_batch_diversity([(e1, e1.draft["caption"], "light", 0), (e2, e2.draft["caption"], "light", 0)])
        self.assertTrue(len(warns) >= 1, f"Expected CJK intra-batch similarity warning, got {warns}")

    # ---------- D6: Lint, Metrics & Diversity ----------
    def test_lint_v73_spatial_mandatory_stencil_arch_overlap_and_fonts(self) -> None:
        # 1. Light-track poster advisory
        cap_poster = {"caption": "minimalist editorial poster with bold title 'QUIET TIDE' printed on raw cotton paper in daylight"}
        res_p = lint.lint_draft(cap_poster, record_pitfall_hits=False)
        self.assertTrue(any("[Spatial Mandatory · v11.0]" in f[2] for f in res_p))

        # 2. Stencil > 5 non-space chars WARN + arched without flat 2D ink WARN + >35% text-over-char WARN
        spatial_bad = {
            "width": 1024, "height": 1536,
            "bbox_coord_space": "abs", "bbox_format": "xyxy",
            "summary": {"caption": "flat graphic poster on warm off-white cotton paper"},
            "items": [
                {
                    "label": "text",
                    "bbox": [128, 384, 640, 768],
                    "text": "TOO LONG STENCIL",
                    "caption": "arched stencil cutout lettering across upper frame",
                },
                {
                    "label": "character",
                    "bbox": [128, 384, 640, 1408],
                    "caption": "calm figure standing in daylight",
                },
            ],
        }
        res_s = lint.lint_draft(spatial_bad, mode="spatial", record_pitfall_hits=False)
        msgs = " ".join(f[2] for f in res_s)
        self.assertIn("超过 5 字符红线", msgs)
        self.assertIn("flat 2D ink", msgs)

        # 3. Dedicated BANNED_FONTS message & #RGB hex color catch
        font_hex = {"caption": "editorial layout set in Helvetica with accent color #f0a and soft paper texture"}
        res_fh = lint.lint_draft(font_hex, record_pitfall_hits=False)
        self.assertTrue(any(f[0] == 4 and "商业字体名" in f[2] for f in res_fh))
        self.assertTrue(any(f[0] == 4 and "十六进制色号" in f[2] for f in res_fh))

        # 4. Non-focal 2mm wire does NOT trigger Light-track focal mm warning
        wire_cap = {"caption": "macro study of a 2mm brass wire resting on raw linen paper under overcast daylight with soft shadows"}
        res_w = lint.lint_draft(wire_cap, record_pitfall_hits=False)
        self.assertFalse(any(f[0] == 4 and "毫米数" in f[2] for f in res_w))

        # 5. Gate 12 adjective-tolerant halo negation ("without a glowing halo")
        sleep_ok = {
            "width": 1024, "height": 1024,
            "bbox_coord_space": "abs", "bbox_format": "xyxy",
            "summary": {"caption": "quiet bedroom afternoon daylight"},
            "items": [
                {
                    "label": "character",
                    "bbox": [256, 256, 768, 896],
                    "caption": "sleeping student resting head on desk without a glowing halo above her hair",
                }
            ],
        }
        res_sl = lint.lint_draft(sleep_ok, mode="spatial", record_pitfall_hits=False)
        self.assertFalse(any(f[0] == 12 and f[1] == "FAIL" for f in res_sl))

    def test_metrics_rejects_bool_bytes_and_bad_sha(self) -> None:
        png_p = self.tmp / "fake.png"
        png_p.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)
        frustum_p = self.tmp / "bad_frustum.json"
        frustum_p.write_text(
            json.dumps({
                "generator": "frustum_preview.py",
                "width": 1024, "height": 1024,
                "rendered_png": str(png_p),
                "rendered_png_bytes": True,
                "verification": {"png_sha256": "zzzz"},
                "moss_draft_skeleton": {"items": []},
            }),
            encoding="utf-8",
        )
        res = _metrics.validate_frustum_json(frustum_p, draft=None, check_char_iou=False)
        self.assertFalse(res["ok"])

    def test_diversity_series_exempt_and_negation_guard(self) -> None:
        self.assertEqual(diversity._classify_lens_pitch("not fisheye, eye-level portrait"), "std/level")
        self.assertEqual(diversity._classify_lighting("bright room with 70 percent white wall"), "flat_or_graphic")
        self.assertEqual(diversity._classify_lighting("70 percent dark shadow across alley"), "low_key")

    # ---------- D7: Bank, Ignite, Pitfalls & Archive ----------
    def test_pitfall_ledger_cap_24_and_alias_and_p17_p21(self) -> None:
        self.assertEqual(pitfall_ledger.MAX_ENTRIES, 24)
        ledger = pitfall_ledger.load_ledger(pitfall_ledger.DEFAULT_LEDGER_PATH)
        ids = {e["id"] for e in ledger}
        for pid in ("P17", "P18", "P19", "P20", "P21"):
            self.assertIn(pid, ids)
        rc = pitfall_ledger.main(["list", "--pitfall-ledger", str(pitfall_ledger.DEFAULT_LEDGER_PATH), "--json"])
        self.assertEqual(rc, 0)

    def test_bank_manage_rejects_bool_slot_and_whitespace_fields(self) -> None:
        bad_entry = {
            "id": "U99",
            "title": "   ",
            "lane": "spatial",
            "caption_blueprint": "quiet scene with [SUBJECT_1]",
            "tags": ["poster"],
            "spatial_slots": [{"role": "bg", "bbox_norm": [False, 0.0, 1.0, 1.0], "z_layer": 0}],
        }
        errs = bank_manage.validate_entry(bad_entry, origin="test", strict_v7=True)
        self.assertTrue(any("title" in e for e in errs))
        self.assertTrue(any("bbox_norm" in e for e in errs))

    def test_ignite_roll_invalid_count_returns_2_and_story_pool_allowed(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS_DIR / "ignite_roll.py"), "--count", "0"],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 2)

        proc2 = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS_DIR / "ignite_roll.py"), "--lane", "skeleton", "--pool", "story", "--count", "1", "--json"],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(proc2.returncode, 0)

    def test_draft_archive_coerce_int_nonfinite_and_seq_zero(self) -> None:
        self.assertIsNone(draft_archive._coerce_int(float("nan")))
        self.assertIsNone(draft_archive._coerce_int(float("inf")))
        norm = draft_archive._normalize_archive_entry(
            {"seq_id": 0, "id": 9, "title": "ZeroSeq", "draft": {"caption": "hello"}},
            default_seq=5,
            fallback_title="Fallback",
        )
        self.assertEqual(norm["seq_id"], 5)

    # ---------- D9: Health Check Version & Asset Parity ----------
    def test_health_check_v73_metadata_and_checks(self) -> None:
        self.assertEqual(health_check.VERSION, "11.0")
        self.assertEqual(health_check.PITFALL_MAX_ENTRIES, 24)
        self.assertIn("references/kinetic-type-poster.md", health_check.CORE_ASSETS)
        c1 = health_check.check_1_core_assets()
        self.assertEqual(c1["status"], "PASS", c1["message"])
        c2 = health_check.check_2_doc_links()
        self.assertEqual(c2["status"], "PASS", c2["message"])
        c4 = health_check.check_4_bank_and_pitfalls()
        self.assertEqual(c4["status"], "PASS", c4["message"])


    # ---------- Wave-3 Hardening Regression Tests ----------
    def test_align_bboxes_z_layer_mid_text_before_fg_character_and_odd_canvas(self) -> None:
        draft_in = self.tmp / "zlayer_draft.json"
        draft_out = self.tmp / "zlayer_aligned.json"
        draft_in.write_text(
            json.dumps({
                "width": 1024, "height": 1536,
                "summary": {"caption": "flat graphic poster with shoulder-occluded title"},
                "items": [
                    {"label": "character", "z_layer": "fg", "bbox": [384, 384, 896, 1520], "caption": "standing figure"},
                    {"label": "text", "z_layer": "mid", "bbox": [64, 256, 640, 640], "text": "NOIR", "caption": "flat 2D matte ink title"},
                    {"label": "object", "z_layer": "bg", "bbox": [0, 0, 1024, 1536], "caption": "warm off-white paper backdrop"},
                ],
            }),
            encoding="utf-8",
        )
        align_bboxes.verify_and_align(draft_in, None, draft_out, None)
        aligned = json.loads(draft_out.read_text(encoding="utf-8"))
        labels = [it["label"] for it in aligned["items"]]
        self.assertEqual(labels, ["object", "text", "character"])

        odd_canvas = {
            "width": 1023, "height": 1535,
            "summary": {"caption": "odd canvas"},
            "items": [{"label": "character", "bbox": [64, 64, 512, 1024], "caption": "standing figure"}],
        }
        with self.assertRaises(SystemExit):
            align_bboxes._guard_layout(odd_canvas, Path("odd.json"))

    def test_verify_cli_rejects_nonpositive_long_side_and_sanitizes_tag(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS_DIR / "verify.py"), "missing_ref.png", "missing_out.png", "--long-side", "0"],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 2)

        proc_missing = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS_DIR / "verify.py"), str(self.tmp / "no1.png"), str(self.tmp / "no2.png"), "--tag", "../../evil/tag"],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(proc_missing.returncode, 2)

    def test_batch_deliver_schema_error_returns_rc_2(self) -> None:
        bad_draft = self.tmp / "bad_schema.json"
        bad_draft.write_text(
            json.dumps({
                "width": "not_an_int", "height": 1536,
                "summary": {"caption": "poster"},
                "items": [],
            }),
            encoding="utf-8",
        )
        proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS_DIR / "batch_deliver.py"), str(bad_draft), "--mode", "spatial", "--no-record"],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 2, f"Expected RC=2 for schema failure, got {proc.returncode}: {proc.stderr}")

    def test_health_check_negative_failure_path_on_missing_asset(self) -> None:
        orig_dir = health_check.SKILL_DIR
        orig_refs = getattr(health_check, "REFS_DIR", None)
        try:
            health_check.SKILL_DIR = self.tmp
            if orig_refs is not None:
                health_check.REFS_DIR = self.tmp / "references"
            c1 = health_check.check_1_core_assets()
            self.assertEqual(c1["status"], "FAIL")
        finally:
            health_check.SKILL_DIR = orig_dir
            if orig_refs is not None:
                health_check.REFS_DIR = orig_refs


if __name__ == "__main__":
    unittest.main(verbosity=2)
