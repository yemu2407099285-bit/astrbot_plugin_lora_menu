#!/usr/bin/env python3
"""MOSS Layout 框对齐（v11.0）：16px 吸附 + 背景到前景排序 + 主色采样 + 叠框核验。

做法参考 liangci-ai/MOSS-YXBOX 的几条经验（GRID=16、MIN_BOX=16、
背景到前景排列、palette 锚定）。GRID=16 是 MOSS latent 的硬约束；
MIN_BOX=16 与层级顺序是经验值，换个模型要重新标定。

用法:
  # 1. 按参考图比例算 16 倍数分辨率（默认基准面积 1248×832 = 1,038,336 ≈ 1.04M）
  python3 -B scripts/align_bboxes.py dims <ref_image> [--area 1038336]

  # 2. 参考图叠 10% 坐标网格，照格读框，不靠目测
  python3 -B scripts/align_bboxes.py grid <ref_image> -o grid_preview.png

  # 3. 吸附到 16px、按背景到前景重排、采样主色、画叠框
  python3 -B scripts/align_bboxes.py verify <draft.json> --ref <ref_image> \
      --out-draft <aligned_draft.json> --out-overlay <overlay.png> \
      [--extract-palette] [--bg-text "KIVOTOS,山海經"]

只处理 Layout（有 bbox 的框）。Caption 草稿没有框可对齐，会直接报错退出。
`z_layer` 是本工具的工作标记（支持严格小写 "bg"/"mid"/"fg" 或来自 3D 视锥预演的非负整型索引 0, 1, 2...），对齐时会被剥掉；直接编译原稿时
compile_prompt.py 也会剥离它但不会应用排序。
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except Exception:
        pass

GRID = 16
MIN_BOX = 16
# 统一默认基准面积（S 档 ~1.04M px，32px 对齐，兼顾本地算力与 3:2 画质；复杂场景按 M/L 档显式指定）。
DEFAULT_BASE_W = 1248
DEFAULT_BASE_H = 832
DEFAULT_AREA = DEFAULT_BASE_W * DEFAULT_BASE_H
# 宽高保护边界：下限按等比缩放保护，长边上限优先防止超出 MOSS 经验上限。
MIN_SIDE = 512
MAX_SIDE = 1664

VALID_LABELS: frozenset[str] = frozenset({"character", "object", "text"})
VALID_Z_LAYERS: frozenset[str] = frozenset({"bg", "mid", "fg"})

COLORS = {
    "character": (255, 64, 96),
    "object": (48, 180, 255),
    "text": (255, 200, 32),
}

# 优先探测真实支持 CJK 的字体，再回退到纯 ASCII 等宽字体
CJK_FONT_CANDIDATES = (
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/msyhbd.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "C:/Windows/Fonts/simsun.ttc",
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/truetype/arphic/uming.ttc",
)

ASCII_FONT_CANDIDATES = (
    "C:/Windows/Fonts/consola.ttf",
    "/System/Library/Fonts/Menlo.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
)


def _font_supports_cjk(font: ImageFont.FreeTypeFont) -> bool:
    """用实际字形光栅探测字体是否真正包含 CJK 字形（避免误把 DejaVuSansMono 等纯拉丁字体当中文）。"""
    try:
        m_zh = bytes(font.getmask("中"))
        m_wen = bytes(font.getmask("文"))
        m_notdef = bytes(font.getmask("\uFFFF"))
        if not m_zh or not m_wen:
            return False
        # 缺字时 FreeType 会对所有未覆盖 CJK 码点渲染相同的 .notdef 豆腐块
        return m_zh != m_wen and m_zh != m_notdef and m_wen != m_notdef
    except Exception:
        return False


def _font(size: int) -> tuple[ImageFont.FreeTypeFont | ImageFont.ImageFont, bool]:
    """返回 (font, 能否真实渲染中文)。优先加载通过 CJK 字形探测的字体，否则显式回退为 ASCII。"""
    for cand in CJK_FONT_CANDIDATES:
        try:
            f = ImageFont.truetype(cand, size)
            if _font_supports_cjk(f):
                return f, True
        except Exception:
            continue
    for cand in ASCII_FONT_CANDIDATES:
        try:
            f = ImageFont.truetype(cand, size)
            return f, _font_supports_cjk(f)
        except Exception:
            continue
    return ImageFont.load_default(), False


def dims_for_ratio(
    ratio: float,
    target_area: int = DEFAULT_AREA,
    max_side: int = MAX_SIDE,
    min_side: int = MIN_SIDE,
) -> tuple[tuple[int, int], bool]:
    """按宽高比算最贴近的 16 倍数尺寸：先等比下限保护，再等比长边上限压回，不强行拉歪宽高比。"""
    if not (math.isfinite(ratio) and ratio > 0):
        raise ValueError(f"ratio must be a positive finite number, got {ratio!r}")
    if target_area <= 0:
        raise ValueError(f"target_area must be positive, got {target_area!r}")
    if max_side < GRID or min_side < GRID:
        raise ValueError(f"max_side ({max_side}) and min_side ({min_side}) must be >= {GRID}")

    fw = math.sqrt(target_area * ratio)
    fh = math.sqrt(target_area / ratio)

    # 1. 等比下限保护：短边低于 min_side 时整体等比放大，保持原始宽高比
    short_side = min(fw, fh)
    if short_side < min_side:
        up_scale = min_side / short_side
        fw *= up_scale
        fh *= up_scale

    # 2. 等比长边上限压回：长边超过 max_side 时整体等比缩小（不强行把短边顶回 min_side 以免拉歪比例）
    clamped = False
    long_side = max(fw, fh)
    if long_side > max_side:
        clamped = True
        down_scale = max_side / long_side
        fw *= down_scale
        fh *= down_scale

    # 3. 吸附到 16 倍数，保证每边至少为 GRID 且不超过 max_side
    max_grid = (max_side // GRID) * GRID
    tw = max(GRID, min(max_grid, int(round(fw / GRID)) * GRID))
    th = max(GRID, min(max_grid, int(round(fh / GRID)) * GRID))
    return (tw, th), clamped


def compute_dims(
    ref_path: str | Path,
    target_area: int = DEFAULT_AREA,
    max_side: int = MAX_SIDE,
    min_side: int = MIN_SIDE,
) -> tuple[tuple[int, int], tuple[int, int], bool]:
    with Image.open(ref_path) as im:
        w, h = im.size
    (tw, th), clamped = dims_for_ratio(w / float(h), target_area, max_side, min_side)
    return (w, h), (tw, th), clamped


def snap16(val: float, lo: int, hi: int) -> int:
    snapped = int(round(val / GRID)) * GRID
    return max(lo, min(hi, snapped))


def snap_bbox(box: list[float] | list[int], w: int, h: int) -> tuple[list[int], float]:
    if w < MIN_BOX or h < MIN_BOX:
        raise ValueError(f'画布尺寸必须 >= {MIN_BOX}px，实际为 {w}x{h}')
    x1, y1, x2, y2 = box
    sx1 = snap16(x1, 0, w - MIN_BOX)
    sy1 = snap16(y1, 0, h - MIN_BOX)
    sx2 = snap16(x2, sx1 + MIN_BOX, w)
    sy2 = snap16(y2, sy1 + MIN_BOX, h)
    return [sx1, sy1, sx2, sy2], max(abs(sx1 - x1), abs(sy1 - y1), abs(sx2 - x2), abs(sy2 - y2))


def extract_hex_palette(
    im: Image.Image,
    box: list[int],
    w: int,
    h: int,
    k: int = 3,
    merge: int = 28,
) -> list[str]:
    """框内采样 k 个 #RRGGBB。

    按簇的像素数从多到少排（quantize 的输出顺序不按面积，直接取前几个
    会把 10% 的小色放到第一位），并合并 ΔRGB < merge 的近重复色——
    否则一个灰面会占掉三个槽位。
    """
    iw, ih = im.size
    rx1 = max(0, min(iw - 1, int(round(box[0] / w * iw))))
    ry1 = max(0, min(ih - 1, int(round(box[1] / h * ih))))
    rx2 = max(rx1 + 1, min(iw, int(round(box[2] / w * iw))))
    ry2 = max(ry1 + 1, min(ih, int(round(box[3] / h * ih))))
    crop = im.crop((rx1, ry1, rx2, ry2)).convert("RGB")
    crop.thumbnail((96, 96))
    if crop.width < 1 or crop.height < 1:
        return []
    pal_im = crop.quantize(colors=max(k * 2, 6), method=Image.Quantize.MEDIANCUT)
    counts = pal_im.getcolors(maxcolors=1 << 16) or []
    pal = pal_im.getpalette() or []
    entries = []
    for count, idx in counts:
        r, g, b = pal[idx * 3 : idx * 3 + 3]
        entries.append((count, (r, g, b)))
    entries.sort(key=lambda e: -e[0])
    total = float(sum(c for c, _ in entries)) or 1.0
    out: list[str] = []
    kept: list[tuple[int, int, int]] = []
    for count, rgb in entries:
        if count / total < 0.015:
            continue  # 抗锯齿过渡色，不是主色
        if all(sum((rgb[i] - s[i]) ** 2 for i in range(3)) > merge**2 for s in kept):
            kept.append(rgb)
            out.append("#%02X%02X%02X" % rgb)
        if len(out) >= k:
            break
    return out


def draw_grid(ref_path: str | Path, out_path: str | Path) -> None:
    im = Image.open(ref_path).convert("RGB")
    w, h = im.size
    draw = ImageDraw.Draw(im)
    font, _cjk = _font(max(12, min(w, h) // 40))
    for pct in range(10, 100, 10):
        x = int(round(w * pct / 100.0))
        y = int(round(h * pct / 100.0))
        col = (255, 255, 0) if pct == 50 else (0, 255, 255)
        draw.line([(x, 0), (x, h)], fill=col, width=2 if pct == 50 else 1)
        draw.line([(0, y), (w, y)], fill=col, width=2 if pct == 50 else 1)
        draw.text((x + 3, 4), ".%d" % (pct // 10), fill=(255, 255, 0), font=font)
        draw.text((4, y + 3), ".%d" % (pct // 10), fill=(255, 255, 0), font=font)
    im.save(out_path)
    (ow, oh), (tw, th), clamped = compute_dims(ref_path)
    print(
        "Saved grid preview: %s (orig=%dx%d -> target=%dx%d%s)"
        % (out_path, ow, oh, tw, th, " [clamped to %d]" % MAX_SIDE if clamped else "")
    )


def _guard_layout(draft: Any, path: str | Path) -> None:
    """校验 Layout 基本结构、画布 16 倍数约束、label 枚举、z_layer 严格小写及 bbox 画布边界。"""
    if not (isinstance(draft, dict) and "items" in draft and "width" in draft and "height" in draft):
        keys = ", ".join(sorted(draft.keys())) if isinstance(draft, dict) else type(draft).__name__
        raise SystemExit(
            "错误：%s 不是 Layout 草稿（现有顶层键：%s）。\n"
            "align_bboxes 只对齐有 bbox 的框，Caption 草稿没有框可对。两条路：\n"
            "  1) 反推默认出 Layout：按 references/reverse-engineer.md §三 分层出框，再回来对齐；\n"
            "  2) 这一张就用 Caption：跳过本步，直接 lint.py 检查文本。\n"
            '示例：{"width": 1536, "height": 1024, "bbox_coord_space": "abs", '
            '"bbox_format": "xyxy", "summary": {"caption": "..."}, '
            '"items": [{"label": "character", "caption": "...", "bbox": [0, 0, 512, 1024]}]}'
            % (Path(path).name, keys)
        )

    for dim_name in ("width", "height"):
        val = draft[dim_name]
        if type(val) is int and val > 0 and val % GRID == 0:
            continue
        hint = "常见取值 1536 / 1344 / 1024 / 768（都必须是 16 的倍数）"
        if type(val) in (int, float) and math.isfinite(val) and val > 0:
            lo = int(val) // GRID * GRID
            hint = f"最近的合法值是 {max(GRID, lo)} 或 {max(GRID, lo) + GRID}"
        raise SystemExit(
            f"错误：{Path(path).name} 的 {dim_name}={val!r} 不是 16 的正整数倍（{hint}）。"
        )

    w, h = draft["width"], draft["height"]
    items = draft["items"]
    if not isinstance(items, list) or not items:
        raise SystemExit(f"错误：{Path(path).name} 的 items 必须是非空数组。")

    for idx, it in enumerate(items):
        if not isinstance(it, dict) or "bbox" not in it or "label" not in it:
            raise SystemExit(
                "错误：items[%d] 缺 label 或 bbox（现有键：%s）。"
                "每个 item 至少要 label / caption / bbox。"
                % (idx, ", ".join(sorted(it.keys())) if isinstance(it, dict) else type(it).__name__)
            )

        # (a) label 枚举校验：严禁拼错或未知 label 静默当 object 排序
        label = it["label"]
        if not isinstance(label, str) or label not in VALID_LABELS:
            raise ValueError(
                f"items[{idx}].label={label!r} 无效，仅允许 {sorted(VALID_LABELS)}（严禁未知或拼错的 label 静默落入 object 排序）。"
            )

        # (b2) text 字段强校验：label=="text" 必带非空字符串 text，非 text 项严禁挂载 text
        lbl = it.get("label")
        if lbl == "text":
            tval = it.get("text")
            if not isinstance(tval, str) or not tval.strip():
                raise ValueError(f"items[{idx}] label=\"text\" 必须包含非空字符串字段 \"text\"。")
        elif "text" in it:
            raise ValueError(f"items[{idx}] label={lbl!r} 严禁挂载 \"text\" 字段（仅 label=\"text\" 允许）。")

        # (c) z_layer 校验：兼容严格小写 {"bg", "mid", "fg"} 与 3D 视锥预演导出的非负整型索引（排除 bool）
        if "z_layer" in it:
            z_val = it["z_layer"]
            is_valid_str = isinstance(z_val, str) and z_val in VALID_Z_LAYERS
            is_valid_int = isinstance(z_val, int) and not isinstance(z_val, bool) and z_val >= 0
            if not (is_valid_str or is_valid_int):
                raise ValueError(
                    f"items[{idx}].z_layer={z_val!r} 无效，仅允许严格小写 {sorted(VALID_Z_LAYERS)} 或非负整数（0, 1, 2...，不含 bool）。"
                )

        box = it["bbox"]
        if not (
            isinstance(box, list)
            and len(box) == 4
            and all(type(v) in (int, float) and math.isfinite(v) for v in box)
        ):
            raise SystemExit(
                f"错误：items[{idx}].bbox={box!r} 必须是 4 个有限数字 [x1, y1, x2, y2]。"
            )
        x1, y1, x2, y2 = box
        # (b) 坐标顺序与画布越界校验：严禁越界坐标被 snap_bbox 静默夹成 16px 边条
        if not (x1 < x2 and y1 < y2):
            raise ValueError(
                f"items[{idx}].bbox={box!r} 无效，必须满足 x1 < x2 且 y1 < y2。"
            )
        if not (0 <= x1 < x2 <= w and 0 <= y1 < y2 <= h):
            raise ValueError(
                f"items[{idx}].bbox={box!r} 超出画布范围 {w}x{h}，必须满足 0 <= x1 < x2 <= {w} 且 0 <= y1 < y2 <= {h}。"
            )


def verify_and_align(
    draft_path: str | Path,
    ref_path: str | Path | None,
    out_draft: str | Path | None,
    out_overlay: str | Path | None,
    do_palette: bool = False,
    bg_text_keys: list[str] | None = None,
) -> None:
    import compile_prompt as cp
    draft = json.loads(Path(draft_path).read_text(encoding="utf-8"), object_pairs_hook=cp.unique_object, parse_constant=cp.reject_constant)
    _guard_layout(draft, draft_path)
    w, h = int(draft["width"]), int(draft["height"])
    items = draft["items"]
    bg_keys = [k.strip().lower() for k in (bg_text_keys or []) if k.strip()]

    im = Image.open(ref_path).convert("RGB") if ref_path else None
    warnings: list[str] = []
    z_hints: dict[int, str | int] = {}
    max_shift = 0.0

    # 1. 吸附到 16px、记下 z_layer 工作标记、抓兜底大框
    for idx, it in enumerate(items):
        if "z_layer" in it:
            z_hints[id(it)] = it.pop("z_layer")
        new_b, shift = snap_bbox([float(v) for v in it["bbox"]], w, h)
        it["bbox"] = new_b
        max_shift = max(max_shift, shift)
        area_ratio = ((new_b[2] - new_b[0]) * (new_b[3] - new_b[1])) / float(w * h)
        if it["label"] == "object" and area_ratio >= 0.85:
            warnings.append(
                "item[%d] (object) 覆盖画布 %.0f%% —— 别在角色后面塞兜底大框；"
                "拆成局部 object，或确认它排在最前。" % (idx, area_ratio * 100)
            )
        if do_palette and im is not None and "palette" not in it and it["label"] != "text":
            pal = extract_hex_palette(im, new_b, w, h, k=3)
            if pal:
                it["palette"] = pal

    if max_shift > 8:
        warnings.append(
            "有框被挪动了 %.1f px（16px 吸附上限是 8px），回去看一下原始坐标是不是读错了。" % max_shift
        )

    # 2. 背景到前景排序：
    #    - 若 item 带整型 z_layer（来自 3D 视锥预演，0=最远 → N=最近），优先严格按整型 z_layer 从小到大排序，
    #      保留 3D 交错景深（绝不强行把中景 object 沉到后景 character 之后）。
    #    - 字符串 z_layer ("bg"/"mid"/"fg") 或无 z_layer 沿用传统分层：
    #      bg_text → bg对象 → mid对象 → 角色 → fg前景对象 → 前景文字。
    int_z_values = [v for v in z_hints.values() if isinstance(v, int) and not isinstance(v, bool)]
    has_int_z = bool(int_z_values)
    max_int_z = float(max(int_z_values)) if int_z_values else 0.0

    def is_bg_text(it: dict[str, Any], hint: str | int | None) -> bool:
        if it["label"] != "text":
            return False
        if hint == "bg":
            return True
        if hint == "fg":
            return False
        layer_str = str(it.get("layer") or "").strip().lower()
        if layer_str in ("behind_character", "behind", "depth_behind"):
            return True
        t = (it.get("text") or "").lower()
        c = (it.get("caption") or "").lower()
        return any(k in t or k in c for k in bg_keys)

    def z_rank(it: dict[str, Any]) -> tuple[int, float, float]:
        b = it["bbox"]
        area_ratio = ((b[2] - b[0]) * (b[3] - b[1])) / float(w * h)
        hint = z_hints.get(id(it))
        lbl = it["label"]

        # 1) 3D 整型 z_layer 优先：0=最远 → N=最近，跨 character/object/text 保持真实交错景深
        if isinstance(hint, int) and not isinstance(hint, bool):
            return (1, float(hint), -area_ratio)

        if has_int_z:
            # 混合场景：非整型 z_layer 的字符串标记与 3D 整型层协同排布
            if hint == "bg" or (lbl == "text" and is_bg_text(it, hint)):
                sub = 0.0 if lbl == "text" else (1.0 if lbl == "object" else 2.0)
                return (0, sub, -area_ratio)
            if hint == "fg" or (lbl == "text" and hint != "mid"):
                sub = 3.0 if lbl == "text" else (2.0 if lbl == "character" else 1.0)
                return (2, sub, area_ratio if lbl != "text" else -area_ratio)
            base_off = max_int_z + 1.0
            if lbl == "text":
                return (1, base_off + 2.5, -area_ratio)
            if lbl == "character":
                return (1, base_off + 2.0, area_ratio)
            if hint == "mid":
                return (1, base_off + 1.0, -area_ratio)
            return (1, base_off + (0.0 if area_ratio >= 0.35 else 1.0), -area_ratio)

        # 2) 纯字符串 z_layer ("bg" < "mid" < "fg") 作为第一主序，同层内按 object < character < text 排布
        if hint == "bg":
            tier = 0
        elif hint == "mid":
            tier = 1
        elif hint == "fg":
            tier = 2
        elif lbl == "text":
            tier = 0 if is_bg_text(it, hint) else 2
        elif lbl == "object":
            tier = 0 if area_ratio >= 0.35 else 1
        else:
            tier = 1  # character 默认位于 mid

        if lbl == "text":
            sub = 0.0 if tier == 0 else (2.5 if tier == 1 else 3.0)
            return (tier, sub, -area_ratio)
        if lbl == "character":
            return (tier, 2.0, area_ratio)
        return (tier, 1.0, area_ratio if tier == 2 else -area_ratio)

    sorted_items = sorted(items, key=z_rank)
    if [id(x) for x in sorted_items] != [id(x) for x in items]:
        warnings.append("已按 z_layer / 由远及近顺序重排图层（bg → mid → fg）。")
        draft["items"] = sorted_items

    if out_draft:
        Path(out_draft).write_text(json.dumps(draft, ensure_ascii=False, indent=2), encoding="utf-8")
        print("Wrote 16px-aligned draft: %s" % out_draft)
        if z_hints:
            print("[ALIGN] z_layer 已剥离并落入对齐稿顺序；直接编译原稿不会应用排序，应编译对齐稿。")

    if out_overlay and im is not None:
        vis = im.resize((w, h), Image.Resampling.LANCZOS)
        draw = ImageDraw.Draw(vis)
        fsize = max(12, min(w, h) // 48)
        font, cjk = _font(fsize)
        band = fsize + 6
        cjk_fallback_used = False
        for idx, it in enumerate(draft["items"]):
            x1, y1, x2, y2 = it["bbox"]
            col = COLORS.get(it["label"], (200, 200, 200))
            draw.rectangle([x1, y1, x2, y2], outline=col, width=4)
            tag = "#%d %s" % (idx, it["label"])
            if it.get("text"):
                tag += ": " + it["text"][:12]
            if not cjk and not tag.isascii():
                # 没中文字体时别画豆腐块，退成 ASCII 占位并记录显式提示
                tag = tag.encode("ascii", "replace").decode("ascii")
                cjk_fallback_used = True
            ty0 = max(0, y1 - band)
            try:
                tw = draw.textlength(tag, font=font)
            except Exception:
                tw = len(tag) * fsize * 0.6
            draw.rectangle([x1, ty0, min(w, x1 + tw + 8), y1], fill=col)
            draw.text((x1 + 4, ty0 + 2), tag, fill=(0, 0, 0), font=font)
        vis.save(out_overlay)
        print("Saved alignment overlay: %s" % out_overlay)
        if cjk_fallback_used:
            warnings.append(
                "未检测到可用 CJK 中文字体，叠框标签中的非 ASCII 字符已显式回退为 ASCII 占位（?）；"
                "如需中文标签请安装 Noto Sans CJK / 微软雅黑 / 思源黑体。"
            )

    for msg in warnings:
        print("[ALIGN] %s" % msg)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    dm = sub.add_parser("dims", help="按参考图比例算 16 倍数分辨率")
    dm.add_argument("ref")
    dm.add_argument(
        "--area",
        type=int,
        default=DEFAULT_AREA,
        help="基准面积，默认 %d（%d×%d）" % (DEFAULT_AREA, DEFAULT_BASE_W, DEFAULT_BASE_H),
    )
    dm.add_argument(
        "--max-side",
        type=int,
        default=MAX_SIDE,
        help="长边上限，默认 %d；宽银幕比例会按比例压回来" % MAX_SIDE,
    )

    g = sub.add_parser("grid", help="参考图叠 10%% 坐标网格")
    g.add_argument("ref")
    g.add_argument("-o", "--output", required=True)

    v = sub.add_parser("verify", help="16px 吸附 + 背景到前景排序 + 主色采样 + 叠框")
    v.add_argument("draft")
    v.add_argument("--ref", default=None)
    v.add_argument("--out-draft", default=None)
    v.add_argument("--out-overlay", default=None)
    v.add_argument("--extract-palette", action="store_true")
    v.add_argument(
        "--bg-text",
        default="",
        help="逗号分隔的关键词：正文里命中这些子串的 text 排到 character 之前",
    )

    args = p.parse_args()
    try:
        if args.cmd == "dims":
            (ow, oh), (tw, th), clamped = compute_dims(args.ref, args.area, args.max_side)
            print(
                "orig=%dx%d (ratio=%.3f) -> target=%dx%d (16mult=%s, area=%.2fM%s)"
                % (
                    ow,
                    oh,
                    ow / oh,
                    tw,
                    th,
                    tw % 16 == 0 and th % 16 == 0,
                    tw * th / 1e6,
                    ", 长边已压到 %d" % args.max_side if clamped else "",
                )
            )
            print(
                "常用档（同一口径现算）："
                + "  ".join(
                    "%s %dx%d"
                    % (
                        name,
                        dims_for_ratio(r, args.area, args.max_side)[0][0],
                        dims_for_ratio(r, args.area, args.max_side)[0][1],
                    )
                    for name, r in (
                        ("2:3", 2 / 3.0),
                        ("3:2", 3 / 2.0),
                        ("16:9", 16 / 9.0),
                        ("21:9", 21 / 9.0),
                        ("9:16", 9 / 16.0),
                    )
                )
            )
            if ow / oh >= 2.8:
                print(
                    "[NOTE] 长卷（≥3:1）：G103 实测的 MOSS 甜区是 2560x640（总像素 1.64M，abs(x)<=1280），"
                    "本工具的 --max-side 夹取会把它压小；要出 4:1 群像就按 G103 手写 2560x640。"
                )
        elif args.cmd == "grid":
            draw_grid(args.ref, args.output)
        else:
            bg_keys = [x for x in args.bg_text.split(",") if x.strip()]
            verify_and_align(
                args.draft,
                args.ref,
                args.out_draft,
                args.out_overlay,
                args.extract_palette,
                bg_keys,
            )
    except ValueError as err:
        p.exit(2, f"Error: {err}\n")


if __name__ == "__main__":
    main()
