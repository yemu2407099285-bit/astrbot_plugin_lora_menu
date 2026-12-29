#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""_metrics.py — prompt-craft v11.0 公共图像指标与 Frustum 校验内核。

统一 lint.py、verify.py 及下游交付脚本的图像统计口径与 3D 视锥校验逻辑，
消除阈值分裂与重复实现。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True

# ---------------------------------------------------------------- 统一阈值常量
# 亮度统一使用 ITU-R BT.709 (0.2126 R + 0.7152 G + 0.0722 B)
# 暗调 / 中调 / 亮调 / 近白 与 亮部饱和(lit) / 暗部饱和(shadow) 全部统一口径：
DARK_U8 = 64          # lum_u8 < 64   (~0.251) 为暗调
BRIGHT_U8 = 192       # lum_u8 >= 192 (~0.753) 为亮调；[64, 192) 为中调
NEAR_WHITE_U8 = 240   # lum_u8 >= 240 (~0.941) 为近白
LIT_SAT_U8 = 204      # lum_u8 > 204  (~0.800) 统计亮部饱和度 lit
SHADOW_SAT_U8 = 51    # lum_u8 < 51   (~0.200) 统计暗部饱和度 shadow

DARK_THRESH = DARK_U8 / 255.0
BRIGHT_THRESH = BRIGHT_U8 / 255.0
NEAR_WHITE_THRESH = NEAR_WHITE_U8 / 255.0
LIT_SAT_THRESH = LIT_SAT_U8 / 255.0
SHADOW_SAT_THRESH = SHADOW_SAT_U8 / 255.0

STRONG_EDGE_THRESH = 0.08
FLAT_GRAD_THRESH = 0.02
DEFAULT_LONG_SIDE = 760
DEFAULT_FRUSTUM_MIN_IOU = 0.55

_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def load_rgb(path: str | os.PathLike[str], long_side: int | None = DEFAULT_LONG_SIDE):
    """读取 RGB 图像并按长边等比缩放（long_side=None 时保留原尺寸）。"""
    try:
        from PIL import Image
    except ImportError as exc:
        raise RuntimeError("Image metrics require Pillow: pip install pillow") from exc

    with Image.open(path) as opened:
        im = opened.convert("RGB")
    return _resize_if_needed(im, long_side)


def _resize_if_needed(im, long_side: int | None):
    if long_side is None or long_side <= 0:
        return im
    from PIL import Image
    w, h = im.size
    if max(w, h) > long_side:
        k = long_side / float(max(w, h))
        return im.resize((max(1, int(w * k)), max(1, int(h * k))), Image.LANCZOS)
    return im


def _percentile_sorted(sorted_vals: list[int], q: float) -> float:
    """Linear-interpolated percentile matching numpy.percentile default method."""
    n = len(sorted_vals)
    if n == 0:
        return 0.0
    if n == 1:
        return float(sorted_vals[0])
    pos = (n - 1) * (q / 100.0)
    lo = int(pos)
    hi = min(n - 1, lo + 1)
    frac = pos - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


def measure_image(
    im_or_path: Any,
    long_side: int | None = DEFAULT_LONG_SIDE,
    include_images: bool = False,
) -> dict[str, Any]:
    """计算统一口径的图像明度、饱和度、边缘软硬、主色相与 6x6 网格指标。

    兼容 NumPy 向量化快路径与纯 Pillow 降级路径；两种路径共享完全一致的
    BT.709 亮度系数、中心差分梯度幅值口径与阈值常量。
    """
    try:
        from PIL import Image, ImageStat
    except ImportError as exc:
        raise RuntimeError("Image metrics require Pillow: pip install pillow") from exc

    try:
        import numpy as np
    except ImportError:
        np = None

    if isinstance(im_or_path, (str, os.PathLike)):
        with Image.open(im_or_path) as opened:
            raw_im = opened.convert("RGB")
        orig_w, orig_h = raw_im.size
        im = _resize_if_needed(raw_im, long_side)
    else:
        raw_im = im_or_path.convert("RGB")
        orig_w, orig_h = raw_im.size
        im = _resize_if_needed(raw_im, long_side)

    W, H = im.size

    if np is not None:
        arr = np.asarray(im, dtype=np.float32) / 255.0
        lum = 0.2126 * arr[..., 0] + 0.7152 * arr[..., 1] + 0.0722 * arr[..., 2]
        lum_u8 = np.clip(lum * 255.0 + 0.5, 0.0, 255.0).astype(np.uint8)

        mean = float(lum.mean())
        med = float(np.median(lum_u8)) / 255.0
        dark = float((lum_u8 < DARK_U8).mean())
        mid = float(((lum_u8 >= DARK_U8) & (lum_u8 < BRIGHT_U8)).mean())
        bright = float((lum_u8 >= BRIGHT_U8).mean())
        near_white = float((lum_u8 >= NEAR_WHITE_U8).mean())
        p1 = float(np.percentile(lum_u8, 1)) / 255.0
        p99 = float(np.percentile(lum_u8, 99)) / 255.0

        # 6x6 明度矩阵
        grid: list[list[float]] = []
        best_val = -1.0
        best_rc = (0, 0)
        for gy in range(6):
            by0, by1 = int(H * gy / 6), max(int(H * gy / 6) + 1, int(H * (gy + 1) / 6))
            row: list[float] = []
            for gx in range(6):
                bx0, bx1 = int(W * gx / 6), max(int(W * gx / 6) + 1, int(W * (gx + 1) / 6))
                cell_mean = float(lum[by0:by1, bx0:bx1].mean())
                row.append(cell_mean)
                if cell_mean > best_val:
                    best_val = cell_mean
                    best_rc = (gy, gx)
            grid.append(row)

        # RGB 均值与 HSV 饱和度
        rgb = [float(arr[..., c].mean()) for c in range(3)]
        mx = arr.max(axis=2)
        mn = arr.min(axis=2)
        diff = mx - mn
        sat_arr = np.where(mx > 0.0, diff / np.maximum(mx, 1e-6), 0.0)
        sat = float(sat_arr.mean())

        lit_mask = lum_u8 > LIT_SAT_U8
        shad_mask = lum_u8 < SHADOW_SAT_U8
        lit = float(sat_arr[lit_mask].mean()) if bool(lit_mask.any()) else 0.0
        shadow = float(sat_arr[shad_mask].mean()) if bool(shad_mask.any()) else 0.0

        # 局部梯度幅值（float 亮度直接求梯度，避免 uint8 量化抬高 flat；兼容 1px 极窄图）
        gy_arr = np.gradient(lum, axis=0) if H > 1 else np.zeros_like(lum)
        gx_arr = np.gradient(lum, axis=1) if W > 1 else np.zeros_like(lum)
        g_mag = np.hypot(gx_arr, gy_arr)
        strong = float((g_mag > STRONG_EDGE_THRESH).mean())
        flat = float((g_mag < FLAT_GRAD_THRESH).mean())
        soft = 1.0 - strong

        # 主色相（30 度分桶，跳过低饱和与极黑/极白）
        hsv_arr = np.asarray(im.convert("HSV"), dtype=np.uint8)
        h_ch = hsv_arr[..., 0]
        s_ch = hsv_arr[..., 1]
        valid = (s_ch > 40) & (lum_u8 > 26) & (lum_u8 < 230)
        if bool(valid.any()):
            bins = np.minimum(11, (h_ch[valid].astype(np.int32) * 12) // 256)
            counts = np.bincount(bins, minlength=12)
            hue = int(np.argmax(counts)) * 30
        else:
            hue = -1

        L_im = Image.fromarray(lum_u8, mode="L") if include_images else None
    else:
        # 纯 Pillow 降级路径：严格对齐 BT.709 亮度系数与中心差分梯度幅值口径
        rgb_data = list(im.getdata())
        n = len(rgb_data) or 1
        inv255 = 1.0 / 255.0

        lum_f: list[float] = [0.0] * n
        lum_u8_list: list[int] = [0] * n
        hist = [0] * 256
        sat_sum = 0.0
        lit_sat_sum = 0.0
        lit_cnt = 0
        shad_sat_sum = 0.0
        shad_cnt = 0

        for i, (r, g, b) in enumerate(rgb_data):
            lf = (0.2126 * r + 0.7152 * g + 0.0722 * b) * inv255
            lum_f[i] = lf
            lu = int(lf * 255.0 + 0.5)
            if lu < 0:
                lu = 0
            elif lu > 255:
                lu = 255
            lum_u8_list[i] = lu
            hist[lu] += 1

            mx = r if (r >= g and r >= b) else (g if g >= b else b)
            mn = r if (r <= g and r <= b) else (g if g <= b else b)
            sv = ((mx - mn) / float(mx)) if mx > 0 else 0.0
            sat_sum += sv
            if lu > LIT_SAT_U8:
                lit_sat_sum += sv
                lit_cnt += 1
            if lu < SHADOW_SAT_U8:
                shad_sat_sum += sv
                shad_cnt += 1

        mean = sum(lum_f) / n
        spx = sorted(lum_u8_list)
        med = _percentile_sorted(spx, 50.0) / 255.0
        dark = sum(hist[:DARK_U8]) / n
        mid = sum(hist[DARK_U8:BRIGHT_U8]) / n
        bright = sum(hist[BRIGHT_U8:]) / n
        near_white = sum(hist[NEAR_WHITE_U8:]) / n
        p1 = _percentile_sorted(spx, 1.0) / 255.0
        p99 = _percentile_sorted(spx, 99.0) / 255.0

        # 6x6 明度矩阵（与 NumPy 路径完全一致的 float BT.709 切片）
        grid = []
        best_val = -1.0
        best_rc = (0, 0)
        for gy in range(6):
            by0, by1 = int(H * gy / 6), max(int(H * gy / 6) + 1, int(H * (gy + 1) / 6))
            row = []
            for gx in range(6):
                bx0, bx1 = int(W * gx / 6), max(int(W * gx / 6) + 1, int(W * (gx + 1) / 6))
                cell_sum = 0.0
                cell_cnt = (by1 - by0) * (bx1 - bx0)
                for y in range(by0, by1):
                    off = y * W
                    cell_sum += sum(lum_f[off + bx0 : off + bx1])
                cell_mean = (cell_sum / cell_cnt) if cell_cnt else 0.0
                row.append(cell_mean)
                if cell_mean > best_val:
                    best_val = cell_mean
                    best_rc = (gy, gx)
            grid.append(row)

        rgb = [c / 255.0 for c in ImageStat.Stat(im).mean]
        sat = sat_sum / n
        lit = (lit_sat_sum / lit_cnt) if lit_cnt else 0.0
        shadow = (shad_sat_sum / shad_cnt) if shad_cnt else 0.0

        # 局部梯度幅值（与 np.gradient(lum) + np.hypot(gx, gy) 严格对齐）
        strong_cnt = 0
        flat_cnt = 0
        strong_sq = STRONG_EDGE_THRESH * STRONG_EDGE_THRESH
        flat_sq = FLAT_GRAD_THRESH * FLAT_GRAD_THRESH
        for y in range(H):
            row_off = y * W
            up_off = (y - 1) * W if y > 0 else row_off
            dn_off = (y + 1) * W if y + 1 < H else row_off
            dy_scale = 0.5 if (0 < y < H - 1) else 1.0
            for x in range(W):
                if W > 1:
                    if x == 0:
                        gx_v = lum_f[row_off + 1] - lum_f[row_off]
                    elif x == W - 1:
                        gx_v = lum_f[row_off + x] - lum_f[row_off + x - 1]
                    else:
                        gx_v = (lum_f[row_off + x + 1] - lum_f[row_off + x - 1]) * 0.5
                else:
                    gx_v = 0.0
                if H > 1:
                    gy_v = (lum_f[dn_off + x] - lum_f[up_off + x]) * dy_scale
                else:
                    gy_v = 0.0
                g_sq = gx_v * gx_v + gy_v * gy_v
                if g_sq > strong_sq:
                    strong_cnt += 1
                if g_sq < flat_sq:
                    flat_cnt += 1
        strong = strong_cnt / n
        flat = flat_cnt / n
        soft = 1.0 - strong

        hsv = im.convert("HSV")
        Hc, S_ch, _ = hsv.split()
        buckets = [0] * 12
        for hv, sv_u8, lv in zip(Hc.getdata(), S_ch.getdata(), lum_u8_list):
            if sv_u8 > 40 and 26 < lv < 230:
                buckets[min(11, hv * 12 // 256)] += 1
        hue = buckets.index(max(buckets)) * 30 if sum(buckets) else -1

        if include_images:
            L_im = Image.new("L", (W, H))
            L_im.putdata(lum_u8_list)
        else:
            L_im = None

    result: dict[str, Any] = {
        "W": orig_w,
        "H": orig_h,
        "size": (W, H),
        "mean": mean,
        "med": med,
        "dark": dark,
        "mid": mid,
        "bright": bright,
        "nw": near_white,
        "p1": p1,
        "p99": p99,
        "sat": sat,
        "lit": lit,
        "shadow": shadow,
        "soft": soft,
        "strong": strong,
        "flat": flat,
        "hue": hue,
        "r": rgb[0],
        "g": rgb[1],
        "b": rgb[2],
        "grid": grid,
        "brightest": best_rc,
    }
    if include_images:
        result["im"] = im
        result["L"] = L_im
    return result


# ---------------------------------------------------------------- BBox & Frustum 公共校验
def bbox_iou(a: list[float] | tuple[float, ...], b: list[float] | tuple[float, ...]) -> float:
    """计算两个 abs xyxy BBox 的 IoU。"""
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    if inter <= 0.0:
        return 0.0
    area_a = max(1.0, (a[2] - a[0]) * (a[3] - a[1]))
    area_b = max(1.0, (b[2] - b[0]) * (b[3] - b[1]))
    return inter / (area_a + area_b - inter)


def bbox_overlap(a: list[float] | None, b: list[float] | None) -> bool:
    """判断两个 abs xyxy BBox 是否存在正面积重叠。"""
    if not a or not b or len(a) != 4 or len(b) != 4:
        return False
    return (min(a[2], b[2]) - max(a[0], b[0])) > 0 and (min(a[3], b[3]) - max(a[1], b[1])) > 0


def is_valid_png(path: str | os.PathLike[str]) -> bool:
    """检查文件是否存在且以标准 PNG 文件头开头。"""
    try:
        with open(path, "rb") as f:
            return f.read(8) == _PNG_MAGIC
    except OSError:
        return False


def resolve_frustum_path(
    draft: dict[str, Any] | None = None,
    frustum_path: str | os.PathLike[str] | None = None,
) -> Path | None:
    """解析显式传入的 Frustum JSON 路径，或从草稿同目录回退探测 *_frustum.json / *_layout.json。"""
    if frustum_path:
        return Path(frustum_path)
    if draft and draft.get("_source_path"):
        stem = os.path.splitext(str(draft["_source_path"]))[0]
        for suffix in ("_frustum.json", "_layout.json"):
            cand = Path(stem + suffix)
            if cand.is_file():
                return cand
    return None


def validate_frustum_json(
    frustum_path: str | os.PathLike[str] | None,
    draft: dict[str, Any] | None = None,
    *,
    check_char_iou: bool = True,
    min_iou: float = DEFAULT_FRUSTUM_MIN_IOU,
    verify_png_integrity: bool = True,
) -> dict[str, Any]:
    """统一校验 frustum_preview.py 产出的 3D 视锥预演 JSON 与渲染 PNG 绑定关系。

    返回字典:
        {
            "ok": bool,
            "status": str,                  # "OK (...)" / "MISSING" / "INVALID" / "FAIL"
            "errors": list[tuple[str, str]],# [(msg, fix_hint), ...]
            "advisories": list[str],
            "data": dict | None,
            "png_path": str | None,
        }
    """
    errors: list[tuple[str, str]] = []
    advisories: list[str] = []

    resolved = resolve_frustum_path(draft, frustum_path)
    if resolved is None or not resolved.is_file():
        errors.append((
            "--swap/空间重轨缺少 3D 视锥预演证明（未传 --frustum 且未找到同目录 *_frustum.json / *_layout.json）",
            "先运行 frustum_preview.py --spec ... --out ... --out-json <layout.json>，再传入 --frustum-json",
        ))
        return {
            "ok": False,
            "status": "MISSING",
            "errors": errors,
            "advisories": advisories,
            "data": None,
            "png_path": None,
        }

    try:
        fdata = json.loads(resolved.read_text(encoding="utf-8"))
    except Exception as exc:
        errors.append((
            f"--frustum JSON 无法解析：{exc}",
            "重新由 frustum_preview.py 导出 --out-json",
        ))
        return {
            "ok": False,
            "status": "INVALID",
            "errors": errors,
            "advisories": advisories,
            "data": None,
            "png_path": None,
        }

    if not isinstance(fdata, dict):
        errors.append((
            "--frustum JSON 顶层结构必须是对象（dict）",
            "重新由 frustum_preview.py 导出 --out-json",
        ))
        return {
            "ok": False,
            "status": "INVALID",
            "errors": errors,
            "advisories": advisories,
            "data": None,
            "png_path": None,
        }

    # 1. 来源指纹校验
    if fdata.get("generator") != "frustum_preview.py" or "moss_draft_skeleton" not in fdata:
        errors.append((
            f"--frustum 来源指纹校验失败（generator={fdata.get('generator')!r}，期望 'frustum_preview.py' 且含 moss_draft_skeleton）",
            "禁止手写伪造，必须由 frustum_preview.py --out-json 生成",
        ))

    # 2. 渲染 PNG 真实性与完整性校验
    png_raw = fdata.get("rendered_png") or ""
    png_bytes_expected = fdata.get("rendered_png_bytes")
    png_path: Path | None = None
    if not png_raw or type(png_bytes_expected) is not int or png_bytes_expected <= 0:
        errors.append((
            "--frustum 未关联真实有效的 3D 预演渲染图（rendered_png 或 rendered_png_bytes 缺失）",
            "确保 frustum_preview.py 完成渲染并保留输出 PNG",
        ))
    else:
        cand_png = Path(png_raw)
        if not cand_png.is_file():
            alt_png = resolved.parent / cand_png.name
            if alt_png.is_file():
                cand_png = alt_png
        if not cand_png.is_file() or (verify_png_integrity and not is_valid_png(cand_png)):
            errors.append((
                f"--frustum 关联的 3D 渲染 PNG 不存在或非有效 PNG：{cand_png}",
                "确保 frustum_preview.py 完成渲染并保留输出 PNG",
            ))
        else:
            png_path = cand_png
            if verify_png_integrity:
                actual_size = cand_png.stat().st_size
                if actual_size != png_bytes_expected:
                    errors.append((
                        f"--frustum 3D 渲染 PNG 字节数不匹配（记录 {png_bytes_expected} vs 实际 {actual_size}）",
                        "重新运行 frustum_preview.py 同步渲染图与 layout JSON",
                    ))
                ver_obj = fdata.get("verification")
                ver_sha = ver_obj.get("png_sha256") if isinstance(ver_obj, dict) else None
                if not isinstance(ver_sha, str) or not ver_sha.strip():
                    errors.append((
                        "--frustum 缺少 verification.png_sha256 防伪摘要（禁止删键绕过完整性校验）",
                        "重新由 frustum_preview.py --out-json 生成包含 verification.png_sha256 的 layout JSON",
                    ))
                else:
                    ver_sha_norm = ver_sha.strip().lower()
                    if len(ver_sha_norm) not in (16, 64) or not re.fullmatch(r"[0-9a-f]+", ver_sha_norm):
                        errors.append((
                            f"--frustum verification.png_sha256 格式非法（{ver_sha!r}，须为 16 或 64 位十六进制）",
                            "重新由 frustum_preview.py --out-json 生成合法的 verification.png_sha256",
                        ))
                    else:
                        full_sha = hashlib.sha256(cand_png.read_bytes()).hexdigest()
                        expected_sha = full_sha if len(ver_sha_norm) == 64 else full_sha[:16]
                        if expected_sha != ver_sha_norm:
                            errors.append((
                                f"--frustum 3D 渲染 PNG SHA256 不匹配（记录 {ver_sha} vs 实际 {expected_sha}）",
                                "重新运行 frustum_preview.py 同步渲染图与 layout JSON",
                            ))

    # 3. 画布尺寸一致性校验
    if draft is not None:
        fw, fh = fdata.get("width"), fdata.get("height")
        dw, dh = draft.get("width"), draft.get("height")
        if fw != dw or fh != dh:
            errors.append((
                f"--frustum 画布尺寸（{fw}x{fh}）与草稿（{dw}x{dh}）不一致",
                "草稿 width/height 必须与 3D 预演完全一致",
            ))

    # 4. 骨架人物 BBox IoU 绑定校验
    if check_char_iou and draft is not None:
        skel_chars = [
            it.get("bbox")
            for it in (fdata.get("moss_draft_skeleton") or {}).get("items", [])
            if it.get("label") == "character" and len(it.get("bbox") or []) == 4
        ]
        char_items = [
            (idx, it)
            for idx, it in enumerate(draft.get("items") or [])
            if it.get("label") == "character"
        ]
        if not skel_chars:
            errors.append((
                "--frustum 骨架中不包含 character BBox",
                "在 3D spec 中放入人物模型并重新跑 frustum_preview.py",
            ))
        else:
            if len(char_items) != len(skel_chars):
                errors.append((
                    f"--frustum 骨架角色数（{len(skel_chars)}）与草稿 character 项数（{len(char_items)}）不一致",
                    "确保草稿 character 数量与 3D 预演骨架人物数量完全一一对应",
                ))
            valid_chars = [
                (idx, it.get("bbox"))
                for idx, it in char_items
                if isinstance(it.get("bbox"), list) and len(it.get("bbox")) == 4
            ]
            pairs: list[tuple[float, int, int]] = []
            for ci_pos, (_, bb) in enumerate(valid_chars):
                for skel_pos, sb in enumerate(skel_chars):
                    pairs.append((bbox_iou(bb, sb), ci_pos, skel_pos))
            pairs.sort(key=lambda x: x[0], reverse=True)
            matched_char: dict[int, tuple[int, float]] = {}
            used_skel: set[int] = set()
            for iou_val, ci_pos, skel_pos in pairs:
                if ci_pos not in matched_char and skel_pos not in used_skel:
                    matched_char[ci_pos] = (skel_pos, iou_val)
                    used_skel.add(skel_pos)
            for ci_pos, (idx, bb) in enumerate(valid_chars):
                if ci_pos not in matched_char:
                    errors.append((
                        f"items[{idx}] 人物 BBox {bb} 无法一对一匹配到独立 3D 预演骨架框（骨架框已被其他角色占用）",
                        "确保每个角色框唯一对应一个 3D 预演骨架 BBox，禁止多个角色复用同一骨架框",
                    ))
                else:
                    _, best_iou = matched_char[ci_pos]
                    if best_iou < min_iou:
                        errors.append((
                            f"items[{idx}] 人物 BBox {bb} 脱离 3D 预演骨架（一对一匹配 IoU={best_iou:.2f} < {min_iou:.2f}）",
                            "直接采用 frustum_preview.py 导出的 abs/xyxy BBox，勿手改回压扁框",
                        ))

    for w in fdata.get("topology_warnings") or []:
        advisories.append(f"[Frustum] {w}")

    cam = fdata.get("camera") or {}
    status = (
        f"OK ({cam.get('projection', 'persp')}, pitch={cam.get('pitch_deg', '?')}°, "
        f"roll={cam.get('roll_deg', '?')}°, horizon={cam.get('horizon_y_ratio', '?')})"
        if not errors
        else "FAIL"
    )
    return {
        "ok": len(errors) == 0,
        "status": status,
        "errors": errors,
        "advisories": advisories,
        "data": fdata,
        "png_path": str(png_path) if png_path else None,
    }
