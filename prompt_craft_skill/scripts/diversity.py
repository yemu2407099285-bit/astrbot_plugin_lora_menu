#!/usr/bin/env python3
"""跨稿去公式化引擎（diversity.py · v11.0）：
1. 跨稿指纹冷却账本（--record / --check）：记住最近 8 张的画幅、媒介、焦段俯仰、光影时段与高频套句，连撞 3 张自动亮 WARN。
2. 整批正交多样度扫描（--batch DIR_OR_FILES...）：检查同一批 3–10 张草稿是否在画幅/媒介/影调/句型外壳上串味。
3. 舒适区单次封禁抽签（--ban [--n 2]）：每开新一批前随机封禁 1–2 条惯性舒适区，逼出全新视觉解法。

v7.1 改进：
- --ban --n <= 0 返回优雅错误提示（不抛 ValueError）。
- _classify_lens_pitch 补齐 8mm / 10mm / 12mm / 13mm 超广角与鱼眼焦段识别。
- 全面支持 --history <path> 覆写（含 ~ 路径展开），并兼容骨架库 caption_blueprint / canvas 及数组 JSON。
- save_history 采用同目录临时文件 + flush/fsync + os.replace 原子写盘。

用法：
  python3 -B scripts/diversity.py --batch tmp_quad_3d4/
  python3 -B scripts/diversity.py --check draft.json [--history ./hist.json]
  python3 -B scripts/diversity.py --record draft.json [--history ./hist.json]
  python3 -B scripts/diversity.py --ban --n 2
  python3 -B scripts/diversity.py --reset [--history ./hist.json]
"""

import argparse
import glob
import hashlib
import json
import math
import os
import random
import re
import sys
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except Exception:
        pass

DEFAULT_HISTORY = os.path.expanduser("~/.prompt_craft_history.json")
MAX_HISTORY = 8

SYNTAX_CLICHES = [
    ("stopping short of blowing out", "收尾亮度上限套句"),
    ("with authentic 35mm film grain", "35mm胶片颗粒结尾套句"),
    ("falls three stops darker", "三档衰减套句"),
    ("stay under 10 percent", "10%高光占比套句"),
]

# 高含金量「舒适区封禁」池（类似道格玛 95 限制创作）
COMFORT_BANS = [
    "本批禁用 35mm 胶片与胶片颗粒（改用干媒介、蚀刻版画、无颗粒数码直出、或半透明物理介质）",
    "本批禁止任何角色直视镜头（全部给侧目、背影、低头专注或透过镜面/玻璃的间接视线）",
    "本批至少 1 张「人物占画面面积 ≤ 15%」（让巨型建筑几何、阴影或天空吃掉 85% 画面）",
    "本批禁用暖钨丝灯与黄金时刻（改用冷荧光绿、阴雨铅灰、高调正午白日梦或纯平双色油墨）",
    "本批禁用 5:7 常规竖幅（强制切 16:9 电影宽幅、21:9 超宽、或 1:1 胶片方画幅）",
    "本批全图最多只允许 2 种有彩色相（其余全锁黑白灰或纸底，用极端色彩纪律压出高级感）",
    "本批至少 1 张必须透过「物理介质」看角色（凸面反光镜、起雾玻璃、雨刮挡风玻璃、水洼倒影或透明冰块）",
    "本批禁用中景/半身站姿（只允许 0.4m 极近特写压迫，或 6m+ 大远景孤寂定帧）",
    "本批至少 1 张做「高调过曝白日梦」（70%+ 柔和亮调与极浅冷影，彻底戒掉暗调压黑习惯）",
    "本批至少 1 张用「无字 3–4 格非对称分镜」在单张图里讲完一个 5 秒冷幽默小故事",
    "本批禁用常见室内桌椅/走廊（把人物扔进怪趣实体空间：投币洗衣机、超市冷柜、天台水塔、空泳池底或货车车厢）",
    "本批禁用平滑渐变涂色（改用蜡质油画棒干擦、粗犷飞白干刷黑墨、或实拍胶片叠彩色蜡笔涂鸦混媒）",
]


def make_draft_key(name: str = "", source_path: str | Path | None = None) -> tuple[str, str]:
    """Build a collision-resistant (key, display_name) pair from parent dir + filename.

    Returns:
      (key, display_name) where key is ``<filename>#<12-hex-sha256>`` hashed over
      ``<resolved_parent_dir>\0<filename>`` so drafts with identical filenames in
      different directories never collide or overwrite each other.
    """
    raw_ref = source_path if source_path is not None else (name or "")
    if raw_ref:
        p = Path(str(raw_ref))
        if p.is_absolute() or len(p.parts) > 1 or source_path is not None:
            resolved = p.resolve()
            parent_str = str(resolved.parent)
            fname = name or resolved.name or "unnamed"
        else:
            parent_str = str(Path.cwd().resolve())
            fname = p.name or "unnamed"
    else:
        parent_str = str(Path.cwd().resolve())
        fname = "unnamed"

    digest = hashlib.sha256(f"{parent_str}\0{fname}".encode("utf-8")).hexdigest()[:12]
    return f"{fname}#{digest}", fname


def _classify_aspect(w, h):
    if not w or not h:
        return "unknown"
    r = float(w) / float(h)
    if r >= 2.0:
        return f"ultrawide({w}x{h})"
    if r >= 1.2:
        return f"landscape({w}x{h})"
    if r <= 0.85:
        return f"portrait({w}x{h})"
    return f"square({w}x{h})"


def _aspect_bucket(aspect_str):
    return aspect_str.split("(")[0] if aspect_str else "unknown"


def _classify_medium(low):
    if any(k in low for k in ("oil-pastel", "oil pastel", "waxy pastel", "crayon")):
        return "oil_pastel"
    if any(k in low for k in ("two-ink", "two ink", "duotone", "risograph")):
        return "two_ink"
    if any(k in low for k in ("etching", "engraving", "archival poster", "swiss grid", "1px grid")):
        return "graphic_poster"
    if any(k in low for k in ("sumi-e", "dry-brush", "woodblock", "calligraphy ink")):
        return "sumi_drybrush"
    if any(k in low for k in ("impasto", "palette-knife", "oil painting")):
        return "impasto_oil"
    if any(k in low for k in ("direct-flash", "direct flash", "on-camera flash")):
        return "direct_flash"
    if any(k in low for k in ("35mm", "film grain", "film photography", "analog photo")):
        return "35mm_film"
    return "illustration_other"


_DIV_NEG_BEFORE = re.compile(r"(?:\bno|\bnot|\bwithout|\bzero|\bnever)\s+(?:\w+[\s,]+){0,2}$", re.I)


def _has_pos(low: str, pattern: str) -> bool:
    for m in re.finditer(pattern, low, re.I):
        pre = low[max(0, m.start() - 32):m.start()]
        if _DIV_NEG_BEFORE.search(pre):
            continue
        return True
    return False


def _classify_lens_pitch(low):
    lens = "std"
    if _has_pos(low, r"\b(?:8|1[023468]|20)\s*mm\b|\bfisheye\b"):
        lens = "ultrawide"
    elif _has_pos(low, r"\b(?:24|28)\s*mm\b"):
        lens = "wide"
    elif _has_pos(low, r"\b(?:85|105|135|200)\s*mm\b|\btelephoto\b"):
        lens = "tele"

    pitch = "level"
    up_pat = (
        r"\b(?:looking\s+steeply\s+upward|looking\s+upward|upward\s+pitch|"
        r"ground-up|ground-level|low-angle|low\s+angle)\b|"
        r"(?<![a-z0-9])\+(?:45|50|60|70|80)\s*(?:deg|degrees?|°)"
    )
    down_pat = (
        r"\b(?:looking\s+steeply\s+downward|looking\s+downward|downward\s+pitch|"
        r"high-angle|high\s+angle|top-down)\b|"
        r"(?<![a-z0-9])-(?:45|50|60|70|80)\s*(?:deg|degrees?|°)"
    )
    if _has_pos(low, up_pat):
        pitch = "up"
    elif _has_pos(low, down_pat):
        pitch = "down"
    return f"{lens}/{pitch}"


def _classify_lighting(low):
    if any(k in low for k in ("direct-flash", "direct flash", "on-camera flash")):
        return "direct_flash"
    if any(k in low for k in (
        "fluorescent", "midnight", "neon", "streetlamp", "vending machine", "tungsten", "late-night",
    )):
        return "night_practical"
    if any(k in low for k in ("golden hour", "sunset", "backlit", "rim-lit", "rim light")):
        return "golden_or_backlit"
    if any(k in low for k in ("midday", "noon", "harsh sun", "summer sunlight")):
        return "midday_hard"
    if any(k in low for k in ("overcast", "rainy", "cloudy", "diffused")):
        return "overcast_soft"
    if any(k in low for k in ("high-key", "high key", "overexposed")):
        return "high_key"
    if any(k in low for k in ("low-key", "low key", "silhouette")) or re.search(r"70\s*(?:%|percent)[^.]{0,30}(?:dark|shadow|black|unlit)", low):
        return "low_key"
    return "flat_or_graphic"


def _classify_typography(draft):
    items = draft.get("items") or []
    titems = [it for it in items if isinstance(it, dict) and it.get("label") == "text"]
    if not titems:
        return "none"
    blob = " ".join((it.get("caption") or "").lower() for it in titems)
    if any(k in blob for k in ("behind", "depth-interleav", "cut in front", "slice")):
        return "depth_interleaved"
    if any(k in blob for k in ("stencil", "sticker", "neon sign", "painted", "affixed", "concrete wall")):
        return "diegetic"
    if any(k in blob for k in ("masthead", "zine", "riso", "magazine")):
        return "print_masthead"
    if any(k in blob for k in ("swiss", "micro-type", "micro-typography", "hairline")):
        return "swiss_micro"
    return "overlay_other"


def _parse_dimensions(draft: dict):
    w = draft.get("width")
    h = draft.get("height")
    if (not w or not h) and isinstance(draft.get("canvas"), str):
        m = re.match(r"^\s*(\d+)\s*[x×X]\s*(\d+)\s*$", draft["canvas"])
        if m:
            w, h = int(m.group(1)), int(m.group(2))
    return w, h


def fingerprint(draft, name: str = "", source_path: str | Path | None = None):
    summary = (
        (draft.get("summary") or {}).get("caption")
        or draft.get("caption")
        or draft.get("caption_blueprint")
        or ""
    ).strip()
    low = summary.lower()
    w, h = _parse_dimensions(draft)
    cliches = [phrase for phrase, _ in SYNTAX_CLICHES if phrase in low]

    eff_source = source_path if source_path is not None else draft.get("_source_path")
    key, display_name = make_draft_key(name=name, source_path=eff_source)
    aspect = _classify_aspect(w, h)
    return {
        "key": key,
        "name": display_name,
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "aspect": aspect,
        "aspect_bucket": _aspect_bucket(aspect),
        "medium": _classify_medium(low),
        "lens_pitch": _classify_lens_pitch(low),
        "lighting": _classify_lighting(low),
        "typography": _classify_typography(draft),
        "cliches": cliches,
    }


def load_history(path=DEFAULT_HISTORY):
    resolved = os.path.expanduser(str(path))
    if not os.path.exists(resolved):
        return []
    try:
        with open(resolved, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except Exception as exc:
        print(f"[WARN · Diversity] 读取历史账本失败 ({resolved}): {exc}", file=sys.stderr)
        return []


def save_history(records, path=DEFAULT_HISTORY):
    """Atomically persist the trimmed history ledger using temp-file + os.replace."""
    trimmed = records[-MAX_HISTORY:]
    target = Path(str(path)).expanduser()
    parent = target.parent
    parent.mkdir(parents=True, exist_ok=True)

    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=str(parent),
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as tmp_file:
            tmp_path = tmp_file.name
            json.dump(trimmed, tmp_file, ensure_ascii=False, indent=2)
            tmp_file.write("\n")
            tmp_file.flush()
            os.fsync(tmp_file.fileno())
        os.replace(tmp_path, str(target))
        tmp_path = None
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def _same_draft_entry(record: dict, fp: dict) -> bool:
    rec_key = record.get("key")
    if rec_key:
        return rec_key == fp.get("key")
    return record.get("name") == fp.get("name")


def record_draft(draft, name: str = "", history_path=DEFAULT_HISTORY, source_path: str | Path | None = None):
    fp = fingerprint(draft, name=name, source_path=source_path)
    hist = load_history(history_path)
    # Deduplicate any prior entry with the exact same (parent_dir + filename) key
    hist = [r for r in hist if not _same_draft_entry(r, fp)]
    hist.append(fp)
    save_history(hist, history_path)
    return fp


def check_against_history(draft, name: str = "", history_path=DEFAULT_HISTORY, source_path: str | Path | None = None):
    """返回 list[(msg, fix)]，供 lint.py 关 9 或 CLI 使用。"""
    hist = load_history(history_path)
    if len(hist) < 2:
        return []
    fp = fingerprint(draft, name=name, source_path=source_path)
    # Exclude self only when parent_dir + filename key matches
    recent = [r for r in hist if not _same_draft_entry(r, fp)][-3:]
    if len(recent) < 2:
        return []

    warns = []
    # 1. Consecutive medium streak >= 3 (including current); exempt style-free fallback (illustration_other)
    if (
        fp.get("medium") not in ("illustration_other", None, "")
        and len(recent) >= 2
        and all(r.get("medium") == fp["medium"] for r in recent[-2:])
    ):
        warns.append((
            f"跨稿冷却预警：已连续 3 张使用同一媒介 [{fp['medium']}]，容易产生审美串味",
            "下张切换不同媒介（如干媒介油画棒 / 双色油墨 / 蚀刻海报 / 直闪 / 无颗粒极简）",
        ))
    # 2. Consecutive aspect bucket streak >= 4 (3 in recent + current)
    if (
        fp.get("aspect_bucket") not in ("unknown", "auto", None)
        and len(recent) >= 3
        and all(r.get("aspect_bucket") == fp["aspect_bucket"] for r in recent[-3:])
    ):
        warns.append((
            f"跨稿冷却预警：已连续 4 张使用同一画幅档 [{fp['aspect_bucket']}]",
            "考虑切换宽画幅（16:9 / 21:9）或方画幅（1:1）打破视觉惯性",
        ))
    # 3. Repeated syntax cliche phrase across last 2+ drafts
    for phrase in fp["cliches"]:
        hits = sum(1 for r in recent[-2:] if phrase in (r.get("cliches") or []))
        if hits >= 2:
            warns.append((
                f"句型外壳复读预警：连续 3 张复用固定英文套句 \"{phrase}\"",
                "切换物理语态外壳（摄影场记短句 / 画材笔触体 / 建筑剖面体 / 分镜动作体）",
            ))
            break
    return warns


def batch_scan(paths, *, series: bool = False, intents: set[str] | None = None):
    fps = []
    for p in paths:
        try:
            with open(p, "r", encoding="utf-8") as f:
                d = json.load(f)
            base = os.path.basename(p)
            if isinstance(d, dict):
                fps.append(fingerprint(d, name=base, source_path=p))
            elif isinstance(d, list):
                for idx, item in enumerate(d):
                    if isinstance(item, dict):
                        eid = item.get("id") or f"item{idx}"
                        fps.append(fingerprint(item, name=f"{base}:{eid}", source_path=p))
            else:
                print(f"[SKIP] {p}: unsupported JSON root type", file=sys.stderr)
        except Exception as e:
            print(f"[SKIP] {p}: {e}", file=sys.stderr)

    if not fps:
        print("未找到可扫描的草稿 JSON。")
        return 1

    print(f"=== 整批正交多样度扫描（共 {len(fps)} 张）===")
    print(f"{'文件名':32s} | {'画幅':18s} | {'媒介':15s} | {'焦段/俯仰':14s} | {'光影时段':17s} | 套句数")
    print("-" * 112)
    for fp in fps:
        print(
            f"{fp['name'][:32]:32s} | {fp['aspect']:18s} | {fp['medium']:15s} | "
            f"{fp['lens_pitch']:14s} | {fp['lighting']:17s} | {len(fp['cliches'])}"
        )

    warns = []
    n = len(fps)
    intents_set = {x.strip().lower() for x in (intents or set()) if x and x.strip()}
    exempt_series = bool(series or (intents_set & {"series", "manga", "storyboard"}))
    if n >= 3:
        thresh = max(3, math.ceil(n * 0.75))
        dims = [
            ("lighting", "光影时段"),
            ("lens_pitch", "焦段/俯仰"),
        ]
        if not exempt_series:
            dims = [("aspect_bucket", "画幅档"), ("medium", "媒介")] + dims
        for dim, label in dims:
            cnt = Counter(fp[dim] for fp in fps)
            top_val, top_n = cnt.most_common(1)[0]
            if top_n >= thresh:
                warns.append(f"[{label}偏单一] {top_n}/{n} 张集中在 `{top_val}`，建议至少拆出 1–2 张走不同方向")

        cliche_cnt = Counter(c for fp in fps for c in fp["cliches"])
        for phrase, c in cliche_cnt.items():
            if c >= thresh:
                warns.append(f"[句型外壳趋同] {c}/{n} 张都写了 `{phrase}`，建议换不同语态外壳")

    print()
    if warns:
        print("发现批次公式化风险：")
        for w in warns:
            print("  [WARN]", w)
    else:
        print("结论：整批正交度良好，无明显串味。")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--batch", nargs="+", help="扫描一批草稿文件或目录的正交多样度")
    ap.add_argument("--check", help="对比历史指纹账本检查单份草稿是否进入冷却区")
    ap.add_argument("--record", help="将单份草稿指纹写入历史冷却账本")
    ap.add_argument("--ban", action="store_true", help="随机抽取 1–2 条本批舒适区封禁规则")
    ap.add_argument("--n", type=int, default=2, help="--ban 抽取条数（正整数，默认 2）")
    ap.add_argument("--series", action="store_true", help="同系列套图模式（豁免画幅/媒介统一性预警）")
    ap.add_argument("--intent", action="append", default=[], help="逗号分隔意图声明（如 series,manga,storyboard）")
    ap.add_argument("--reset", action="store_true", help="清空跨稿指纹冷却账本")
    ap.add_argument("--history", default=DEFAULT_HISTORY, help="自定义历史账本路径")
    args = ap.parse_args()

    history_path = os.path.expanduser(str(args.history))

    if args.reset:
        if os.path.exists(history_path):
            os.remove(history_path)
        print("已清空跨稿指纹冷却账本。")
        return

    if args.ban:
        if args.n <= 0:
            print(f"错误：--n 必须为正整数（当前={args.n}）。", file=sys.stderr)
            sys.exit(1)
        picks = random.sample(COMFORT_BANS, k=min(args.n, len(COMFORT_BANS)))
        print("=== 本批「舒适区封禁」抽签 ===")
        for i, b in enumerate(picks, 1):
            print(f"  {i}. {b}")
        return

    if args.batch:
        files = []
        for item in args.batch:
            if os.path.isdir(item):
                files.extend(sorted(glob.glob(os.path.join(item, "*.json"))))
            else:
                files.append(item)
        div_intents = set()
        for raw_i in args.intent:
            div_intents.update(x.strip().lower() for x in raw_i.split(",") if x.strip())
        sys.exit(batch_scan(files, series=args.series, intents=div_intents))

    if args.record:
        with open(args.record, "r", encoding="utf-8") as f:
            d = json.load(f)
        fp = record_draft(d, name=os.path.basename(args.record), history_path=history_path, source_path=args.record)
        print(f"已记入指纹账本：{fp['key']} -> {fp['aspect']} | {fp['medium']} | {fp['lens_pitch']} | {fp['lighting']}")
        return

    if args.check:
        with open(args.check, "r", encoding="utf-8") as f:
            d = json.load(f)
        warns = check_against_history(d, name=os.path.basename(args.check), history_path=history_path, source_path=args.check)
        if not warns:
            print("跨稿冷却检查：通过（无连续撞车）。")
        else:
            for m, fix in warns:
                print(f"[WARN] {m}\n       → {fix}")
        return

    ap.print_help()


if __name__ == "__main__":
    main()
