#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""verify.py — 参考图 vs 出图 的逐项数值对比与色差热图（v11.0）。

用法：
    python scripts/verify.py 参考图.png 出图.png --out-dir . --tag 名字
    python scripts/verify.py 参考图.png 出图.png --no-map     # 不出热图，只打表

输出四块：
    1. 逐项对照表（参考 / 出图 / 差值）
    2. 6x6 明度矩阵三张并排（参考 | 出图 | 差值）
    3. 诊断清单，按 [严重]/[明显]/[轻微]/[定位] 排序，每条带「该改哪句话」
    4. 三联对比图 _verify_<tag>.jpg（参考 | 出图 | 色差热图）
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import warnings

sys.dont_write_bytecode = True

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

warnings.filterwarnings("ignore", category=DeprecationWarning)

from PIL import Image, ImageChops, ImageDraw

try:
    import numpy as _np
except ImportError:
    _np = None

try:
    from . import _metrics
except ImportError:
    _SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
    if _SCRIPT_DIR not in sys.path:
        sys.path.insert(0, _SCRIPT_DIR)
    import _metrics  # type: ignore[no-redef]


# ---------------------------------------------------------------- 基础度量（委托 _metrics.py 统一口径）
def load_rgb(path, long_side=_metrics.DEFAULT_LONG_SIDE):
    return _metrics.load_rgb(path, long_side=long_side)


def measure(im):
    """返回统一口径的整套图像指标（与 lint.py 完全一致）。"""
    return _metrics.measure_image(im, long_side=None, include_images=True)


# ---------------------------------------------------------------- 色差热图（向量化 / LUT 加速）
_LUT_V = [min(1.0, i / 160.0) ** 0.7 for i in range(256)]
_LUT_R = [int(255.0 * v) for v in _LUT_V]
_LUT_G = [int(90.0 * v * (1.0 - v)) for v in _LUT_V]
_LUT_B = [int(40.0 * (1.0 - v)) for v in _LUT_V]


def diff_map(a, b):
    """把两张图拉到同尺寸，返回绝对色差热图（越红差越多，越黑越像）。

    使用固定标尺（160 以上算「差透」并做 0.7 次幂温和提亮），
    通过 NumPy 向量化或 Pillow ImageChops + 256-entry LUT 实现零 Python 像素循环。
    """
    if a.size != b.size:
        b = b.resize(a.size, Image.LANCZOS)
    d = ImageChops.difference(a, b).convert("L")
    if _np is not None:
        arr = _np.asarray(d, dtype=_np.float32)
        v = _np.power(_np.minimum(1.0, arr / 160.0), 0.7)
        rgb = _np.empty(arr.shape + (3,), dtype=_np.uint8)
        rgb[..., 0] = (255.0 * v).astype(_np.uint8)
        rgb[..., 1] = (90.0 * v * (1.0 - v)).astype(_np.uint8)
        rgb[..., 2] = (40.0 * (1.0 - v)).astype(_np.uint8)
        return Image.fromarray(rgb, mode="RGB")
    return Image.merge("RGB", (d.point(_LUT_R), d.point(_LUT_G), d.point(_LUT_B)))


def triptych(ref_im, out_im, heat):
    h = min(ref_im.size[1], out_im.size[1], heat.size[1], 700)

    def fit(im):
        k = h / im.size[1]
        return im.resize((max(1, int(im.size[0] * k)), h), Image.LANCZOS)

    a, b, c = fit(ref_im), fit(out_im), fit(heat)
    gap = 8
    canvas = Image.new("RGB", (a.size[0] + b.size[0] + c.size[0] + gap * 2, h + 24), (16, 16, 16))
    canvas.paste(a, (0, 24))
    canvas.paste(b, (a.size[0] + gap, 24))
    canvas.paste(c, (a.size[0] + b.size[0] + gap * 2, 24))
    d = ImageDraw.Draw(canvas)
    d.text((4, 6), "REF", fill=(200, 200, 200))
    d.text((a.size[0] + gap + 4, 6), "OUT", fill=(200, 200, 200))
    d.text((a.size[0] + b.size[0] + gap * 2 + 4, 6), "DIFF (redder = worse)", fill=(200, 200, 200))
    return canvas


# ---------------------------------------------------------------- 诊断
def _hue_diff_signed(ref_hue: int, out_hue: int) -> int:
    """360° 最短角环绕色相差，范围 [-180, 180)。"""
    return ((out_hue - ref_hue + 180) % 360) - 180


def diagnose(ref, out):
    """返回 [(级别, 文案, 该改哪句话)]，级别用 0 最严重。"""
    rows = []
    rw = ref.get("W") or ref["size"][0]
    rh = ref.get("H") or ref["size"][1]
    ow = out.get("W") or out["size"][0]
    oh = out.get("H") or out["size"][1]
    r_ar = rw / float(max(1, rh))
    o_ar = ow / float(max(1, oh))
    ar_diff = abs(o_ar - r_ar) / r_ar
    if ar_diff > 0.10:
        rows.append((
            0,
            "画幅/宽高比严重偏离：参考 %.2f（%dx%d），出图 %.2f（%dx%d），相差 %.1f%%"
            % (r_ar, rw, rh, o_ar, ow, oh, ar_diff * 100.0),
            "核对草稿 width/height 画布尺寸与参考图比例，确保目标画幅一致",
        ))
    band = lambda m: max(
        [("dark", m["dark"]), ("mid", m["mid"]), ("bright", m["bright"])],
        key=lambda x: x[1],
    )
    rb, ob = band(ref), band(out)
    if rb[0] != ob[0]:
        rows.append((
            0,
            "主导明度档不同：参考 %s %.0f%%，出图 %s %.0f%%" % (rb[0], rb[1] * 100, ob[0], ob[1] * 100),
            "先改第一句的明度定调（Low key / middle values / high key），再按 G4 给黑锚点或给最亮载体",
        ))
    if (ref["lit"] - ref["shadow"]) * (out["lit"] - out["shadow"]) < 0:
        rows.append((
            0,
            "lit/shadow 方向反转：参考 lit %.3f vs shadow %.3f，出图 lit %.3f vs shadow %.3f"
            % (ref["lit"], ref["shadow"], out["lit"], out["shadow"]),
            "G9：颜色必须落在被照亮的大面积上；把色词从暗部道具挪到被照亮的墙面/地面",
        ))
    if abs(ref["mean"] - out["mean"]) > 0.05:
        rows.append((
            1,
            "整体明度偏了 |Δmean| = %.3f（参考 %.3f，出图 %.3f）" % (abs(ref["mean"] - out["mean"]), ref["mean"], out["mean"]),
            "改明度三档的面积分配，不要改形容词",
        ))
    if abs(ref["soft"] - out["soft"]) > 0.10:
        rows.append((
            1,
            "软硬不对 |Δsoft| = %.3f（参考 %.3f，出图 %.3f）" % (abs(ref["soft"] - out["soft"]), ref["soft"], out["soft"]),
            "G6：硬光要写边缘硬度，软光要写衰减半径；两边只有一句能改",
        ))
    if ref["nw"] < 0.01 and out["nw"] > 0.03:
        rows.append((
            1,
            "出图过曝出纯白 %.1f%%（参考只有 %.1f%%）" % (out["nw"] * 100, ref["nw"] * 100),
            "给最亮载体加一句 stopping a step short of blowing out",
        ))
    if ref["p1"] > 0.13 and out["p1"] < 0.08:
        rows.append((
            1,
            "出图出现真黑 p1 = %.3f（参考 %.3f）" % (out["p1"], ref["p1"]),
            "G4 反向：把「没有任何地方是纯黑」明确写出来，或把暗部抬到有结构的深灰",
        ))

    def brightest(grid):
        best, pos = -1.0, (0, 0)
        for y in range(6):
            for x in range(6):
                if grid[y][x] > best:
                    best, pos = grid[y][x], (x, y)
        return pos, best

    max_grid_diff = 0.0
    max_grid_rc = (0, 0)
    for gy in range(6):
        for gx in range(6):
            gd = abs(out["grid"][gy][gx] - ref["grid"][gy][gx])
            if gd > max_grid_diff:
                max_grid_diff = gd
                max_grid_rc = (gy, gx)
    if max_grid_diff >= 0.50:
        rows.append((
            0,
            "局部明度结构崩坏：6x6 矩阵第%d行第%d列绝对差 %.2f >= 0.50（参考 %.2f，出图 %.2f）"
            % (
                max_grid_rc[0] + 1,
                max_grid_rc[1] + 1,
                max_grid_diff,
                ref["grid"][max_grid_rc[0]][max_grid_rc[1]],
                out["grid"][max_grid_rc[0]][max_grid_rc[1]],
            ),
            "局部构图或光影分布与参考图严重偏离，检查主光源方位与 BBox 空间布局",
        ))

    rb_pos, _ = brightest(ref["grid"])
    ob_pos, _ = brightest(out["grid"])
    if abs(rb_pos[0] - ob_pos[0]) + abs(rb_pos[1] - ob_pos[1]) >= 2:
        rows.append((
            2,
            "最亮格位置偏了：参考第%d行第%d列，出图第%d行第%d列"
            % (rb_pos[1] + 1, rb_pos[0] + 1, ob_pos[1] + 1, ob_pos[0] + 1),
            "光落的方位写错了：改光源方向那一句（from the left / behind / overhead）",
        ))
    if ref["hue"] >= 0 and out["hue"] >= 0:
        dhue = abs(_hue_diff_signed(ref["hue"], out["hue"]))
        has_notable_diff = (
            max_grid_diff >= 0.25
            or abs(ref["mean"] - out["mean"]) > 0.05
            or abs(ref["sat"] - out["sat"]) > 0.06
            or max(ref["sat"], out["sat"]) >= 0.15
        )
        if dhue >= 60 and has_notable_diff:
            rows.append((
                0,
                "主色相严重偏离 %d°（参考 %d°，出图 %d°）" % (dhue, ref["hue"], out["hue"]),
                "主色系或光源色温严重跑偏：核对主色词、底色与色温描写（G5）",
            ))
        elif dhue > 30:
            rows.append((
                2,
                "主色相偏了 %d°（参考 %d°，出图 %d°）" % (dhue, ref["hue"], out["hue"]),
                "换一个同族但更基础的颜色名，或后退到单色系（G5）",
            ))
    if abs(ref["sat"] - out["sat"]) > 0.06:
        rows.append((
            2,
            "饱和度差 %.3f（参考 %.3f，出图 %.3f）" % (abs(ref["sat"] - out["sat"]), ref["sat"], out["sat"]),
            "色相词数量与落点：至少三个有色相的东西，写在大面积上",
        ))
    return sorted(rows, key=lambda r: r[0])


LEVEL = {0: "[严重]", 1: "[明显]", 2: "[轻微]", 3: "[定位]"}


def fmt_table(ref, out):
    lines = ["%-8s %8s %8s %8s" % ("指标", "参考", "出图", "差值")]
    for k in (
        "mean", "med", "dark", "mid", "bright", "nw", "p1", "p99",
        "sat", "lit", "shadow", "soft", "strong", "flat",
    ):
        lines.append("%-8s %8.3f %8.3f %+8.3f" % (k, ref[k], out[k], out[k] - ref[k]))
    if ref["hue"] < 0 or out["hue"] < 0:
        r_hs = "%8s" % ("N/A" if ref["hue"] < 0 else str(ref["hue"]))
        o_hs = "%8s" % ("N/A" if out["hue"] < 0 else str(out["hue"]))
        lines.append("%-8s %s %s %8s" % ("hue", r_hs, o_hs, "N/A"))
    else:
        dh = _hue_diff_signed(ref["hue"], out["hue"])
        lines.append("%-8s %8d %8d %+8d" % ("hue", ref["hue"], out["hue"], dh))
    for k in ("r", "g", "b"):
        lines.append("%-8s %8.3f %8.3f %+8.3f" % (k, ref[k], out[k], out[k] - ref[k]))
    return "\n".join(lines)


def fmt_grid(ref, out):
    out_lines = []
    for gy in range(6):
        a = " ".join("%.2f" % v for v in ref["grid"][gy])
        b = " ".join("%.2f" % v for v in out["grid"][gy])
        d = " ".join("%+.2f" % (out["grid"][gy][gx] - ref["grid"][gy][gx]) for gx in range(6))
        out_lines.append("  R %s   |   O %s   |   D %s" % (a, b, d))
    return "\n".join(out_lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="参考图 / 出图 逐项对比（prompt-craft v11.0）")
    ap.add_argument("ref", help="参考图")
    ap.add_argument("out", help="出图")
    ap.add_argument("--out-dir", default=".", help="三联对比图输出目录")
    ap.add_argument("--tag", default="check", help="三联图文件名后缀")
    ap.add_argument("--long-side", type=int, default=_metrics.DEFAULT_LONG_SIDE, help="长边缩放基准（默认 760）")
    ap.add_argument("--no-map", action="store_true", help="不出色差热图")
    a = ap.parse_args(argv)

    if a.long_side <= 0:
        print(f"错误：--long-side 必须为正整数（当前为 {a.long_side}）。", file=sys.stderr)
        return 2

    safe_tag = re.sub(r"[^A-Za-z0-9._-]+", "_", str(a.tag or "")).strip("._") or "verify"

    try:
        ref = _metrics.measure_image(a.ref, long_side=a.long_side, include_images=True)
        out = _metrics.measure_image(a.out, long_side=a.long_side, include_images=True)
    except (OSError, ValueError) as exc:
        print(f"错误：无法读取或测量图像：{exc}", file=sys.stderr)
        return 2

    print("%s  vs  %s" % (a.ref, a.out))
    print("尺寸：参考 %dx%d，出图 %dx%d" % (ref["W"], ref["H"], out["W"], out["H"]))
    print()
    print("== 逐项对照 ==")
    print(fmt_table(ref, out))
    print()
    print("== 6x6 明度矩阵（R 参考 / O 出图 / D 差值）==")
    print(fmt_grid(ref, out))
    print()
    print("== 诊断清单 ==")
    rows = diagnose(ref, out)
    if not rows:
        print("  [通过] 六类判据全部落在容差内")
    for lv, msg, fix in rows:
        print("  %s %s" % (LEVEL[lv], msg))
        print("        → %s" % fix)

    if not a.no_map:
        try:
            with Image.open(a.ref) as im_r:
                raw_ref = im_r.convert("RGB")
            with Image.open(a.out) as im_o:
                raw_out = im_o.convert("RGB")
            heat = diff_map(raw_ref, raw_out)
            trip = triptych(raw_ref, raw_out, heat)
            os.makedirs(a.out_dir, exist_ok=True)
            p = os.path.join(a.out_dir, "_verify_%s.jpg" % safe_tag)
            trip.save(p, quality=88)
        except (OSError, ValueError) as exc:
            print(f"错误：无法生成三联对比图：{exc}", file=sys.stderr)
            return 2
        print()
        print("三联对比图：%s" % p)

    severe = [r for r in rows if r[0] == 0]
    print()
    print("结论：%s" % ("不通过（%d 项严重）" % len(severe) if severe else "通过"))
    return 1 if severe else 0


if __name__ == "__main__":
    sys.exit(main())
