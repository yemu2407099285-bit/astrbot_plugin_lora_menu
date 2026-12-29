#!/usr/bin/env python3
"""Dual-track delivery compiler for MOSS-Image Layout & Caption drafts (v11.0).

Supports two tracks via --mode {auto,light,spatial}:
  - light (1-2 items, minimalist/flat/doodle/graphic/caption):
      14-gate mechanical hard floor (JSON/16px/text/contradiction/banned/fluff/topology),
      no Frustum 3D or 2D preview required, emits [GATE PASS · LIGHT].
  - spatial (3+ items multi-depth/occlusion/3D scenes):
      14-gate mechanical hard floor + Frustum 3D anti-forgery check + 2D preview,
      non-blocking advisories printed to stderr, emits [GATE PASS].
"""

import argparse
import json
import re
import subprocess
import hashlib
import os
import sys
sys.dont_write_bytecode = True
os.environ['PYTHONDONTWRITEBYTECODE'] = '1'
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except Exception:
        pass

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

import compile_prompt as cp  # noqa: E402
import lint as lint_mod  # noqa: E402

# v11.0: only hard FAILs block; WARNs are non-blocking advisories.
MAX_WAIVERS = 2


def _parse_waivers(raw_waivers: list[str]) -> dict[str, str]:
    waivers: dict[str, str] = {}
    for entry in raw_waivers or []:
        if ":" not in entry:
            raise ValueError(
                f"Invalid --waive format {entry!r}: expected KEY:REASON "
                f"(e.g. frustum:对称构图)"
            )
        key, reason = entry.split(":", 1)
        key = key.strip().lower()
        reason = reason.strip()
        if not key or len(reason) < 3:
            raise ValueError(
                f"Invalid --waive {entry!r}: key must be non-empty and reason >= 3 chars"
            )
        waivers[key] = reason
    if len(waivers) > MAX_WAIVERS:
        raise ValueError(
            f"Too many waivers ({len(waivers)} > {MAX_WAIVERS}): 严禁批量豁免规避硬门禁，请回稿修复问题。"
        )
    return waivers


def _is_valid_png(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            return f.read(8) == b"\x89PNG\r\n\x1a\n"
    except OSError:
        return False


def _has_text_items(draft: dict) -> bool:
    items = draft.get("items") if isinstance(draft, dict) else None
    if not isinstance(items, list):
        return False
    return any(isinstance(it, dict) and it.get("label") == "text" for it in items)


def _is_2d_collage_exempt(draft: dict) -> bool:
    if not isinstance(draft, dict):
        return False
    summary = draft.get("summary")
    canvas = summary.get("canvas") if isinstance(summary, dict) else None
    if canvas not in ("collage", "multi_panel"):
        return False
    items = draft.get("items")
    chars = [it for it in (items or []) if isinstance(it, dict) and it.get("label") == "character"]
    return len(chars) < 3


def _resolve_mode(
    draft: dict,
    args: argparse.Namespace | None = None,
    intents: list[str] | None = None,
    *,
    mode_arg: str | None = None,
    frustum_json: Path | None = None,
    no_frustum_reason: str | None = None,
    require_3d: bool = False,
) -> str:
    intents = list(intents or [])
    m_arg = mode_arg if mode_arg is not None else (getattr(args, "mode", "auto") if args is not None else "auto")
    f_json = frustum_json if frustum_json is not None else (getattr(args, "frustum_json", None) if args is not None else None)
    nf_reason = no_frustum_reason if no_frustum_reason is not None else (getattr(args, "no_frustum_reason", None) if args is not None else None)
    if "swap" in intents or require_3d or _has_text_items(draft):
        return "spatial"
    if m_arg in ("light", "spatial"):
        return m_arg
    if f_json is not None:
        return "spatial"
    if nf_reason:
        return "light"
    return lint_mod.infer_mode(draft, intents)



_EXTREME_PERSP_RE = re.compile(
    r"\b(?:fisheye|ultra[- ]wide|worm'?s[- ]eye|(?:8|10|12|14|16)\s*mm|extreme\s+(?:low|high)[- ]angle)\b",
    re.I,
)


def _is_tier_b_exempt(draft: dict, *, batch_tiered: bool = False) -> bool:
    """Tier-B exemption: 2D collage/multi_panel (<3 chars) OR simple single-subject textless shot."""
    if _is_2d_collage_exempt(draft):
        return True
    if _has_text_items(draft):
        return False
    items = draft.get("items") or []
    char_items = [it for it in items if isinstance(it, dict) and it.get("label") == "character"]
    if len(char_items) > 1:
        return False
    if not batch_tiered and len(items) > 1:
        return False
    blob = " ".join(
        [str((draft.get("summary") or {}).get("caption") or ""), str(draft.get("caption") or "")]
        + [str(it.get("caption") or "") for it in items if isinstance(it, dict)]
    )
    return not bool(_EXTREME_PERSP_RE.search(blob))


def _check_frustum(
    frustum_json: Path | None,
    no_frustum_reason: str | None,
    draft: dict,
    waivers: dict[str, str],
    mode: str,
    is_swap: bool = False,
    require_3d: bool = False,
    batch_tiered: bool = False,
) -> tuple[list[str], str, bool, list[str], bool]:
    """Return (errors, status_text, used_exemption, advisories, frustum_mandatory)."""
    errors: list[str] = []
    advisories: list[str] = []
    tier_b_exempt = _is_tier_b_exempt(draft, batch_tiered=batch_tiered) and not require_3d
    collage_exempt = _is_2d_collage_exempt(draft) and not require_3d
    frustum_mandatory = bool(require_3d or (is_swap and not tier_b_exempt))

    if frustum_json is not None:
        if not frustum_json.is_file():
            errors.append(f"[GATE 1 · Frustum] 指定的 Frustum JSON 不存在: {frustum_json}")
            return errors, "MISSING", False, advisories, frustum_mandatory
        try:
            data = json.loads(frustum_json.read_text(encoding="utf-8"))
        except Exception as exc:
            errors.append(f"[GATE 1 · Frustum] Frustum JSON 解析失败: {exc}")
            return errors, "INVALID", False, advisories, frustum_mandatory

        if data.get("generator") != "frustum_preview.py" or "moss_draft_skeleton" not in data:
            errors.append(
                "[GATE 1 · Frustum] Frustum JSON 缺少 frustum_preview.py 真实渲染签名"
                "（严禁手写伪造 frustum.json，请实际运行 scripts/frustum_preview.py）。"
            )
        png_raw = data.get("rendered_png")
        png_bytes_expected = data.get("rendered_png_bytes")
        if not png_raw or type(png_bytes_expected) is not int or png_bytes_expected <= 0:
            errors.append("[GATE 1 · Frustum] Frustum JSON 缺少对应的 3D 渲染 PNG 路径与校验字节数。")
        else:
            png_path = Path(png_raw)
            if not png_path.is_file():
                png_path = frustum_json.parent / png_path.name
            if not png_path.is_file() or not _is_valid_png(png_path):
                errors.append(f"[GATE 1 · Frustum] 3D 渲染 PNG 不存在或无效: {png_path}")
            elif png_path.stat().st_size != png_bytes_expected:
                errors.append(
                    f"[GATE 1 · Frustum] 3D 渲染 PNG 字节数不匹配（记录 {png_bytes_expected} vs 实际 {png_path.stat().st_size}）。"
                )
            else:
                ver_sha = (data.get("verification") or {}).get("png_sha256")
                if ver_sha:
                    actual_sha = hashlib.sha256(png_path.read_bytes()).hexdigest()[:16]
                    if actual_sha != ver_sha:
                        errors.append(
                            f"[GATE 1 · Frustum] 3D 渲染 PNG SHA256 不匹配（记录 {ver_sha} vs 实际 {actual_sha}）。"
                        )

        fw, fh = data.get("width"), data.get("height")
        dw, dh = draft.get("width"), draft.get("height")
        if fw != dw or fh != dh:
            errors.append(
                f"[GATE 1 · Frustum] 3D 预演画布尺寸 ({fw}x{fh}) 与草稿 ({dw}x{dh}) 不一致，请按当前画幅重新渲染。"
            )

        for w in data.get("topology_warnings") or []:
            advisories.append(f"[Frustum] {w}")

        cam = data.get("camera") or {}
        pitch = cam.get("pitch_deg", "?")
        roll = cam.get("roll_deg", "?")
        horizon = cam.get("horizon_y_ratio", "?")
        proj = cam.get("projection", "persp")
        status = f"OK ({proj}, pitch={pitch}°, roll={roll}°, horizon={horizon})"
        return errors, status, False, advisories, frustum_mandatory

    if mode == "light":
        if no_frustum_reason and len(no_frustum_reason.strip()) >= 4:
            return errors, f"SKIPPED ({no_frustum_reason.strip()})", False, advisories, False
        return errors, "SKIPPED (light)", False, advisories, False

    if no_frustum_reason:
        if is_swap:
            errors.append(
                "[GATE 1 · Frustum] --swap 反推模式强制要求 3D 视锥预演，禁止使用 --no-frustum-reason 豁免。"
            )
            return errors, "BLOCKED (swap)", False, advisories, True
        reason = no_frustum_reason.strip()
        if len(reason) < 4:
            errors.append("[GATE 1 · Frustum] --no-frustum-reason 理由过短（至少 4 字符）")
            return errors, "INVALID", True, advisories, frustum_mandatory
        return errors, f"WAIVED ({reason})", True, advisories, False

    if collage_exempt:
        return errors, "EXEMPT (2D collage/multi_panel)", True, advisories, False
    if tier_b_exempt:
        return errors, "EXEMPT (Tier B single-char/textless)", True, advisories, False
    errors.append(
        "[GATE 1 · Frustum] 空间重轨缺少 3D 视锥预演证据：请传 --frustum-json <layout.json>，"
        "若属极简/纯 2D 平面/涂鸦图请改用 --mode light 或 --no-frustum-reason <理由>。"
    )
    return errors, "MISSING", False, advisories, frustum_mandatory


def _render_inline_preview(draft_path: Path, out_path: Path) -> tuple[bool, str]:
    try:
        from PIL import Image, ImageDraw
        d = json.loads(draft_path.read_text(encoding="utf-8"))
        w = int(d.get("width", 1024))
        h = int(d.get("height", 1024))
        im = Image.new("RGB", (w, h), (245, 245, 245))
        dr = ImageDraw.Draw(im)
        colors = {"character": "#e63946", "object": "#2a9d8f", "text": "#e9c46a"}
        for idx, it in enumerate(d.get("items") or []):
            bb = it.get("bbox")
            if isinstance(bb, list) and len(bb) == 4:
                col = colors.get(it.get("label", ""), "#457b9d")
                dr.rectangle(bb, outline=col, width=4)
                dr.text((bb[0] + 6, bb[1] + 6), f"{idx}:{it.get('label', '')}", fill=col)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        im.save(out_path, format="PNG")
        return True, ""
    except Exception as exc:
        return False, str(exc)


def _check_preview(
    draft_path: Path,
    preview_path: Path | None,
    auto_preview_path: Path | None,
    mode: str,
    draft: dict | None = None,
) -> tuple[list[str], str]:
    errors: list[str] = []
    if auto_preview_path is not None:
        ok, err_msg = _render_inline_preview(draft_path, auto_preview_path)
        if not ok or not _is_valid_png(auto_preview_path):
            errors.append(f"[GATE 4 · Preview] 2D 预演图自动生成失败: {err_msg}")
            return errors, "FAIL"
        return errors, f"OK ({auto_preview_path.name})"

    if preview_path is not None:
        if not preview_path.is_file() or not _is_valid_png(preview_path):
            errors.append(f"[GATE 4 · Preview] 指定的 2D 框位预演图不存在或非有效 PNG: {preview_path}")
            return errors, "MISSING"
        return errors, f"OK ({preview_path.name})"

    if mode == "light":
        return errors, "SKIPPED (light)"

    if draft is not None and (_is_2d_collage_exempt(draft) or _is_tier_b_exempt(draft)):
        return errors, "EXEMPT (Tier B)"

    errors.append(
        "[GATE 4 · Preview] 空间重轨缺少 2D 框位预演图：请传 --preview <png> 或 --auto-preview <png>（轻轨自动跳过）。"
    )
    return errors, "MISSING"



def _sanitize_title(title: str) -> str:
    cleaned = re.sub(r"[\r\n\x0b\x0c\x85\u2028\u2029|]+", " ", str(title or "")).strip()
    cleaned = re.sub(r"^#+\s*", "", cleaned).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned or "Untitled"


def _run_lint(
    draft: dict,
    ref=None,
    intents: tuple | list = (),
    mode: str = "auto",
    frustum_json: Path | str | None = None,
    require_3d: bool = False,
    lab: bool = False,
) -> list:
    """Unified lint wrapper shared by deliver_prompt.py and batch_deliver.py."""
    del require_3d  # frustum enforcement is handled by _check_frustum + Gate 14
    eff_lab = bool(lab or ("lab" in intents))
    return lint_mod.lint(
        draft,
        ref,
        intents,
        mode=mode,
        frustum_path=str(frustum_json) if frustum_json else None,
        lab=eff_lab,
    )


def _is_gate14_missing_frustum(gate, msg: str) -> bool:
    """Identify missing-frustum gate error (Gate 14) for Tier-B graded bypass."""
    if gate != 14:
        return False
    low = (msg or "").lower()
    has_frustum = ("frustum" in low) or ("3d" in low) or ("视锥" in low)
    has_missing = any(k in low for k in ("缺少", "未提供", "未传", "missing", "必需", "必须", "required", "未找到"))
    return has_frustum and has_missing


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("draft", type=Path, help="UTF-8 Layout or Caption JSON draft")
    parser.add_argument("--output", type=Path, help="Write compiled prompt to file")
    parser.add_argument("--mode", choices=("auto", "light", "spatial"), default="auto",
                        help="Track mode: auto (default), light (1-2 box/minimal/2D), spatial (3D multi-layer)")
    parser.add_argument("--frustum-json", type=Path, default=None,
                        help="Frustum 3D layout JSON produced by frustum_preview.py --out-json")
    parser.add_argument("--no-frustum-reason", default=None,
                        help="Explicit reason when 3D Frustum is skipped in spatial mode")
    parser.add_argument("--preview", type=Path, default=None,
                        help="Existing 2D/3D preview PNG produced by frustum_preview.py or layout visualizer")
    parser.add_argument("--auto-preview", type=Path, default=None,
                        help="Automatically render a 2D BBox preview PNG to this path")
    parser.add_argument("--ref", type=Path, default=None, help="Optional reference image for lint.py --ref")
    parser.add_argument("--swap", action="store_true", help="Pass --swap to lint.py")
    parser.add_argument("--fix", action="store_true", help="Pass --fix to lint.py (exempts Gate 9 cooldown)")
    parser.add_argument("--intent", default=None,
                        help="Comma-separated lint intents (e.g. pin, blown, soft, calm, keep_style)")
    parser.add_argument("--waive", action="append", default=[],
                        help="Optional waiver KEY:REASON (max 2; never waives FAIL)")
    parser.add_argument("--format", choices=("raw", "comfyui"), default="raw",
                        help="Output format: raw (single-line JSON) or comfyui (### Title | WxH + JSON)")
    parser.add_argument("--title", default=None,
                        help="Prompt title used when --format comfyui is set")
    parser.add_argument("--lab", action="store_true", help="Pass --lab experimental mode to lint.py")
    parser.add_argument("--strict-warn-gates", default=None,
                        help="Comma-separated lint gate numbers whose WARN escalates to FAIL (ignored under --lab)")
    parser.add_argument("--archive-dir", type=Path, default=None, help="Optional archive directory")
    parser.add_argument("--no-archive", action="store_true", help="Skip draft archiving")
    parser.add_argument("--no-record", action="store_true", help="Skip state recording")
    args = parser.parse_args()

    try:
        waivers = _parse_waivers(args.waive)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    if not args.draft.is_file():
        print(f"Error: draft not found: {args.draft}", file=sys.stderr)
        return 2
    if args.output and args.output.resolve() == args.draft.resolve():
        print("Error: --output must be separate from the editable draft", file=sys.stderr)
        return 2

    try:
        draft = json.loads(
            args.draft.read_text(encoding="utf-8"),
            object_pairs_hook=cp.unique_object,
            parse_constant=cp.reject_constant,
        )
    except Exception as exc:
        print(f"Error: failed to parse draft JSON: {exc}", file=sys.stderr)
        return 2

    intents: list[str] = []
    if args.intent:
        intents.extend(x.strip().lower() for x in args.intent.split(",") if x.strip())
    if args.swap:
        intents.append("swap")
    if args.fix:
        intents.append("fix")
    if args.lab:
        intents.append("lab")

    mode = _resolve_mode(draft, args, intents)
    errors: list[str] = []
    advisories: list[str] = []

    # 1. Frustum 3D check (required in spatial mode and strictly mandatory for Tier-A --swap)
    frustum_errs, frustum_status, frustum_exempted, frustum_adv, frustum_mandatory = _check_frustum(
        args.frustum_json, args.no_frustum_reason, draft, waivers, mode, is_swap=args.swap
    )
    if args.swap and args.mode == "light" and frustum_mandatory:
        errors.append("[GATE 1 · Frustum] Tier-A --swap 反推模式强制锁定空间重轨（spatial）与 3D 预演，禁止指定 --mode light。")
    errors.extend(frustum_errs)
    advisories.extend(frustum_adv)

    # 2. Hard-floor lint check (passing frustum_path for Gate 14 on --swap)
    ref = lint_mod.ref_profile(str(args.ref)) if args.ref else None
    try:
        lint_rows = _run_lint(
            draft, ref=ref, intents=intents, mode=mode,
            frustum_json=args.frustum_json, lab=args.lab,
        )
    except (ValueError, TypeError) as exc:
        print(f"Error: lint failed on malformed draft: {exc}", file=sys.stderr)
        return 2

    fails = [r for r in lint_rows if r[1] == lint_mod.FAIL]
    warns = [r for r in lint_rows if r[1] == lint_mod.WARN]
    for g, _, msg, fix in fails:
        if args.swap and not frustum_mandatory and args.frustum_json is None and _is_gate14_missing_frustum(g, msg):
            advisories.append(f"[Lint 关 {g} · 分级放行] {msg}")
            continue
        errors.append(f"[GATE 2 · Lint 关 {g} FAIL] {msg}" + (f" → {fix}" if fix else ""))
    strict_warn_gates: set[int] = set()
    if args.strict_warn_gates and not args.lab:
        for tok in str(args.strict_warn_gates).split(","):
            tok = tok.strip()
            if tok.isdigit():
                strict_warn_gates.add(int(tok))
    for g, _, msg, fix in warns:
        if g in strict_warn_gates:
            errors.append(f"[GATE 2 · Lint 关 {g} STRICT-WARN] {msg}" + (f" → {fix}" if fix else ""))
        else:
            advisories.append(f"[Lint 关 {g}] {msg}" + (f" → {fix}" if fix else ""))

    w_chk, h_chk = draft.get("width"), draft.get("height")
    if type(w_chk) is int and type(h_chk) is int and (w_chk % 32 != 0 or h_chk % 32 != 0):
        advisories.append(
            f"[Canvas 32px] 画布 {w_chk}x{h_chk} 满足 16px 硬底线，但未对齐 32px 网格（推荐最近: {round(w_chk/32)*32}x{round(h_chk/32)*32}）。"
        )

    # 3. 2D preview check (optional in light mode)
    items = draft.get("items") or []
    preview_errs, preview_status = _check_preview(args.draft, args.preview, args.auto_preview, mode, draft=draft)
    errors.extend(preview_errs)

    if errors:
        print(f"=== HARD GATE BLOCKED: {args.draft.name} ({len(errors)} 项未通过) ===", file=sys.stderr)
        for idx, err in enumerate(errors, 1):
            print(f"  {idx}. {err}", file=sys.stderr)
        print("拒绝编译：未通过底线硬门禁前禁止输出 MOSS 单行 JSON。", file=sys.stderr)
        return 1

    # 4. Compile via vendored compile_prompt.py (unchanged contract)
    try:
        compiled = cp.compile_prompt(draft)
    except (ValueError, OverflowError) as exc:
        print(f"Error: compile_prompt failed: {exc}", file=sys.stderr)
        return 2

    if "\n" in compiled or "\r" in compiled:
        print("Error: 编译产物含非法硬换行，禁止输出以防 ComfyUI 单行解析失败。", file=sys.stderr)
        return 1
    if (args.swap or args.format == "comfyui") and '\\"' in compiled:
        print("Error: 编译产物含转义双引号 \\\"，禁止输出以防 ComfyUI-BatchPromptResParser 截断。", file=sys.stderr)
        return 1

    final_text = compiled
    if args.format == "comfyui":
        w_out, h_out = draft.get("width"), draft.get("height")
        title_str = _sanitize_title(args.title or args.draft.stem)
        if w_out and h_out:
            final_text = f"### {title_str} | {w_out}x{h_out}\n{compiled}"
        else:
            final_text = f"### {title_str}\n{compiled}"

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(final_text + "\n", encoding="utf-8")
    else:
        print(final_text)

    if not args.fix and not args.no_record:
        try:
            import diversity as _div
            _div.record_draft(draft, name=args.draft.name)
        except Exception:
            pass

    w, h = draft.get("width"), draft.get("height")
    archive_id = None
    if not args.no_archive:
        try:
            import draft_archive as _da
            shot_title = _sanitize_title(args.title or args.draft.stem)
            entry_rec = {"title": shot_title, "draft": draft}
            if w and h:
                entry_rec["width"] = w
                entry_rec["height"] = h
            archive_id = _da.save_batch_archive(
                [entry_rec],
                archive_dir=args.archive_dir,
                title=shot_title,
                fallback_stem=args.draft.stem,
                context={
                    "single": True,
                    "mode": mode,
                    "intents": list(intents),
                    "swap": bool(args.swap),
                    "lab": bool(args.lab),
                },
            )
        except Exception as exc:
            print(f"[WARN · Archive] 归档失败（不影响交付）: {exc}", file=sys.stderr)
            archive_id = None

    canvas_str = f"{w}x{h}" if (w and h) else "auto"
    labels = "/".join(str(it.get("label", "?")) for it in items) if items else "caption"
    waiver_str = ", ".join(f"{k}:{v}" for k, v in waivers.items()) if waivers else "none"
    has_any_exemption = bool(waivers) or frustum_exempted
    if has_any_exemption:
        tag = "[GATE PASS · WITH WAIVERS]"
    elif mode == "light":
        tag = "[GATE PASS · LIGHT]"
    else:
        tag = "[GATE PASS]"

    intent_seg = f" | Intent: {','.join(intents)}" if intents else ""
    archive_seg = f" | Archive: {archive_id}" if archive_id else ""
    receipt = (
        f"{tag} Mode: {mode} | Canvas: {canvas_str}{intent_seg} | Frustum: {frustum_status} | "
        f"Preview: {preview_status} | Lint: 0 FAIL, {len(warns)} WARN | "
        f"Layers: {len(items)} items ({labels}) | Waivers: {waiver_str}{archive_seg}"
    )
    print(receipt, file=sys.stderr)
    for adv in advisories[:5]:
        print(f"[ADVISORY] {adv}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
