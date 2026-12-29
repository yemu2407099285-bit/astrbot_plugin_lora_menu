#!/usr/bin/env python3
"""Director-First Creative Ignition & Optional Structure Drawer Roller (v11.0).

Default lane: `story` (1+1 Subtraction Budget Lock: 1 concept breach + 1 visual skin atom).
Optional low-frequency lanes:
  - `perspective`: 7 high-perception practical optical perspectives (from references/perspectives-27.md)
  - `skeleton`: optional low-frequency drawer (starter_bank.json + 5-field user_bank.json)

Usage:
    python3 scripts/ignite_roll.py --count 3 [--lane story|perspective|skeleton|matrix] [--collide]
                                   [--budget strict|duo] [--char]
                                   [--grid-file ./ignite_grid.json] [--seed 42] [--json]
"""

import argparse
import json
import random
import sys
from pathlib import Path
from typing import List, Optional

sys.dont_write_bytecode = True

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except Exception:
        pass

# ── Concept Breaches (3 core triggers; 1 per card max) ─────────────────────
BREACHES = [
    ("collision_epic_trivial", "collision", "史诗仪式 × 极其琐碎的日常瞬间在单一物理锚点零特效硬撞"),
    ("collision_invert", "collision", "PO 因果颠倒：把主客/尺度/保护与被保护关系彻底反过来，再落回真实细节"),
    ("collision_high_risk_calm", "collision", "高危/失控物理现场 × 极度松弛礼貌的日常微动作"),
    ("collision_medium_intrude", "collision", "普通日常画面 × 单层粗糙马克笔/油漆笔扁平手绘图形硬碰硬（不做光影融合）"),
    ("triz_extract", "triz", "TRIZ 抽核：强行删去主体最不可或缺的核心部件，仅留外围物理痕迹或倒影逼大脑补全"),
    ("triz_graft", "triz", "TRIZ 嫁接：把异物严丝合缝嵌进日常现成品的同一物理空腔（如倒挂雪糕筒种野花）"),
    ("triz_mutate", "triz", "TRIZ 渐进变异：让同一物体/发丝沿单一方向自然溶解为异质自然物（如蓝发融进白云）"),
    ("frame_mirror_betray", "framing", "镜面/玻璃界域背叛：实心门框硬切两界，现实空无一人而镜中越界凝视"),
    ("frame_kanada_flat", "framing", "极端贴脸广角透视 × 无影平涂色块：前景单道具贴边巨化，硬切纯色"),
    ("frame_void_suffocate", "framing", "巨物留白压迫：65%+ 纯白/纯黑/纯色虚空压住底部高密度微缩主体"),
    ("temporal_aftermath", "framing", "余波留痕：不拍动作峰值，只拍事件刚结束 3 秒后的压痕、水圈、余温或晃动余影"),
    ("forensic_misread", "framing", "日常现成品证物化：把最普通的随身小物当成考古出土或工业检定样本严肃陈列"),
    ("frame_peep_slice", "framing", "门窗/车厢狭缝单向窥视：两侧实心暗框夹出中心窄条高光日常切片"),
    ("shadow_betray", "framing", "影子独立叙事：主体保持静止日常姿态，但投在墙面/地面的影子提前一步做出截然相反的动作"),
]

CHAR_BREACHES = [
    ("char_anti_stance", "char", "人设反拧：把角色最标志性的严肃/高贵/威严人设，按进一个极其窘迫或琐碎的 0.3 秒瞬间"),
    ("struct_inverted_poster", "structure", "反重力 180° 倒立构图 + 极简双色平面底盘 + 侧边竖排粗体大字"),
    ("struct_dreamcore_graft", "structure", "不可能材质嫁接：把日常建筑地面/墙面无缝替换为异质自然层或光学表面（如干池悬水、室内雾海）"),
    ("struct_flat_cutout", "structure", "实拍照片平面挖空：真实 35mm 阴天走廊/站台实拍底片里，把角色粗暴填平为绝对扁平纯荧光黄剪影"),
    ("struct_hockney_tiles", "structure", "Hockney 多框局部相纸拼贴：用 4-5 个重叠错位局部 BBox（禁单框防变大头贴）拼出破碎重组的身体"),
    ("char_prop_mismatch", "char", "道具错位：让角色用最认真的职业姿态操作一件完全不匹配的日常廉价现成品"),
    ("char_scale_flip", "char", "尺度反杀：把角色缩小到画面底部的 10% 或贴脸切掉半张脸，只靠标志性剪影、配饰或色块锚点辨识"),
]

MEDIUMS = [
    ("halftone_newsprint", "18-25 LPI 粗报纸黑白半色调网点 + 中缝折痕泛黄纸底"),
    ("riso_misreg", "2-3 色 Riso 荧光专色套印（1-2mm 物理错位 + 粗糙再生纸纹）"),
    ("direct_flash_35mm", "35mm 机顶硬直闪（1 米外跌入死黑 + 清晰硬投影 + ISO 800 颗粒）"),
    ("vhs_minidv", "VHS / MiniDV 模拟磁带扫描线与青灰暗角（无时间戳文字）"),
    ("crt_phosphor", "微凸 CRT 显像管 RGB 磷光像素点阵 + 边缘轻微红晕"),
    ("woodcut_gouge", "零灰阶纯黑白/单色木刻麻胶版画（平行粗刻刀沟槽 + 锯齿硬边）"),
    ("archival_velvet", "90° 垂直俯拍博物学编档（黑天鹅绒布底 + 白色公制标尺）"),
    ("tactile_ceramic", "高温发泡火山黑陶 / 粗糙暗灰裸胎挂厚重亮面滴垂缩釉"),
    ("fluted_glass", "竖向棱镜长虹玻璃折射打碎主体 / 凡士林柔焦彩色噪点"),
    ("chrome_foil", "揉皱镜面液态铬箔 / 3D 液态银根须包裹日常哑光工业品"),
    ("torn_collage", "手撕白毛边彩照条横切单色半色调底图（2.5D 物理层叠）"),
    ("raw_pen_sketch", "纯色/淡紫灰纸底潦草黑笔线稿 + 唯一极小手写短词（保留抖动与未完成感）"),
]

PALETTES = [
    ("bw_vermilion", "90% 黑白线稿/灰阶底盘 + 1 处高饱和品红/朱红单点爆破"),
    ("cobalt_white_black", "70% 钴蓝晴空 + 纯白 + 极简粗黑线（全图仅 3 色）"),
    ("burnt_orange_black", "焦橙 × 柏油黑双专色极限高对比（无软阴影）"),
    ("acid_lime_pink", "酸柠檬荧光绿糙纸底 + 炭黑剪影 + 热粉/朱红点睛"),
    ("neutral_neon_pop", "中性冷灰/纯白纸底 + 1 件高纯度异色物体"),
    ("indigo_ochre_volt", "深靛/钴蓝 × 复古暖赭 + 单笔高纯度亮黄点缀"),
    ("overcast_slate_rust", "80% 阴天湿石板灰与米白 + 20% 唯一锈红/赭石锚点"),
    ("sodium_cobalt_dusk", "深钴蓝暮色环境 + 单一暖琥珀/钠灯实用光岛"),
]

SKELETONS = [
    ("swiss_1pt", "瑞士 1pt 细黑网格边框 + 四角极小等宽元数据（FIG. / WARD）"),
    ("z_masthead", "景深穿插厚重粗体无衬线/宋体平涂大字（压在人物肩背之后，面部净空）"),
    ("tactical_hud", "极细亮橙/赤红几何刻度线与取景框（无阴影）"),
    ("obi_strip", "实体出版物极简素面纸质书腰横切底 1/5（干净留白、仅留主标题）"),
    ("pure_frame", "零文字纯净画面（全靠留白、剪影与材质反差稳住画面）"),
]

CONFLICTS = {
    ("frame_kanada_flat", "direct_flash_35mm"),
    ("frame_kanada_flat", "archival_velvet"),
    ("frame_kanada_flat", "fluted_glass"),
    ("woodcut_gouge", "cobalt_white_black"),
    ("woodcut_gouge", "acid_lime_pink"),
    ("woodcut_gouge", "indigo_ochre_volt"),
    ("halftone_newsprint", "cobalt_white_black"),
    ("halftone_newsprint", "acid_lime_pink"),
}

BREACH_PERSP_CONFLICTS = {
    ("forensic_misread", "rect_3pt"),
    ("forensic_misread", "equidistant"),
    ("archival_velvet", "rect_3pt"),
    ("frame_kanada_flat", "axon_iso"),
}

PERSPECTIVES_7 = [
    (
        "rect_1pt",
        "一点透视 (1-Point)",
        "直线透视",
        "strict one-point central perspective with parallel walls, floor tiles, and ceiling beams converging cleanly to a single central vanishing point",
    ),
    (
        "rect_2pt",
        "两点透视 (2-Point)",
        "直线透视",
        "crisp two-point corner perspective with dead-vertical architectural edges and receding street or room lines meeting at dual left and right vanishing points",
    ),
    (
        "rect_3pt",
        "三点仰/俯视 (3-Point)",
        "直线透视",
        "steep three-point perspective tilting verticals sharply inward toward a dramatic vanishing point, closest foreground limb or object strongly foreshortened while the far end tapers back",
    ),
    (
        "pannini",
        "帕尼尼广角 (Pannini)",
        "广角与畸变",
        "ultra-wide architectural Pannini projection keeping all vertical pillars and doorframes upright and straight while sweeping horizontal foreground depth wide across the frame",
    ),
    (
        "equidistant",
        "8mm / 12mm 鱼眼 (Fisheye)",
        "广角与畸变",
        "extreme convex hemispherical fisheye bulge enlarging the nearest foreground hand or object toward the lens center while straight walls, railings, and skylines bow steeply inward into curved arcs",
    ),
    (
        "axon_iso",
        "等轴测 (Isometric)",
        "平行投影",
        "clean orthographic isometric projection from an elevated 35-degree corner angle with strictly parallel non-converging lines and zero perspective foreshortening",
    ),
    (
        "barrel",
        "桶形畸变 (Barrel)",
        "广角与畸变",
        "wide-angle 13mm lens with pronounced outward barrel distortion bowing straight doorframes, window mullions, and outer room edges gently outward",
    ),
]


def _load_grid(path: Optional[Path]) -> dict:
    if path and path.is_file():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"counts": {}}


def _save_grid(path: Optional[Path], grid: dict) -> None:
    if path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(grid, ensure_ascii=False, indent=2), encoding="utf-8")


def _pick_sparse(rng: random.Random, pool: list, used: set, counts: dict, prefix: str):
    avail = [x for x in pool if x[0] not in used] or list(pool)
    min_c = min(counts.get(f"{prefix}:{x[0]}", 0) for x in avail)
    least = [x for x in avail if counts.get(f"{prefix}:{x[0]}", 0) == min_c]
    return rng.choice(least)


def pick_perspectives(count: int, seed: Optional[int] = None, category: str = "all"):
    rng = random.Random(seed)
    pool = [x for x in PERSPECTIVES_7 if category == "all" or x[2] == category] or list(PERSPECTIVES_7)
    by_cat = {}
    for item in pool:
        by_cat.setdefault(item[2], []).append(item)
    cats = list(by_cat.keys())
    rng.shuffle(cats)
    for c in cats:
        rng.shuffle(by_cat[c])
    chosen = []
    while len(chosen) < count and any(by_cat.values()):
        for c in cats:
            if len(chosen) >= count:
                break
            if by_cat[c]:
                chosen.append(by_cat[c].pop(0))
    return chosen


def roll_story(count: int, budget: str, use_char: bool, grid_path: Optional[Path], seed: Optional[int]) -> List[dict]:
    rng = random.Random(seed)
    grid = _load_grid(grid_path)
    counts = grid.setdefault("counts", {})

    breach_pool = list(CHAR_BREACHES) if use_char else list(BREACHES)
    used_b, used_s, used_sk = set(), set(), set()
    story_persps = pick_perspectives(count, seed=(None if seed is None else seed + 101))
    rows = []

    for idx in range(1, count + 1):
        b = _pick_sparse(rng, breach_pool, used_b, counts, "breach")
        used_b.add(b[0])

        skin_kind = "medium" if (idx % 2 == 1) else "palette"
        skin_pool = MEDIUMS if skin_kind == "medium" else PALETTES
        skin = None
        for _ in range(12):
            cand = _pick_sparse(rng, skin_pool, used_s, counts, "skin")
            if (b[0], cand[0]) not in CONFLICTS and (cand[0], b[0]) not in CONFLICTS:
                skin = cand
                break
        if skin is None:
            skin = rng.choice(skin_pool)
        used_s.add(skin[0])

        counts[f"breach:{b[0]}"] = counts.get(f"breach:{b[0]}", 0) + 1
        counts[f"skin:{skin[0]}"] = counts.get(f"skin:{skin[0]}", 0) + 1

        card = {
            "slot": idx,
            "lane": "story",
            "budget": budget,
            "breach_id": b[0],
            "breach_type": b[1],
            "breach": b[2],
            "skin_kind": skin_kind,
            "skin_id": skin[0],
            "skin": skin[1],
            "leave_blank": "机位 / 照明补充 / 额外道具 / 画幅 -> 全部服从主破口自然生长，禁硬塞",
        }
        if budget == "duo":
            sk = _pick_sparse(rng, SKELETONS, used_sk, counts, "skel")
            used_sk.add(sk[0])
            card["skeleton_id"] = sk[0]
            card["skeleton"] = sk[1]
        persp = story_persps[idx - 1]
        if (b[0], persp[0]) in BREACH_PERSP_CONFLICTS or (skin[0], persp[0]) in BREACH_PERSP_CONFLICTS:
            alt = [p for p in PERSPECTIVES_7 if (b[0], p[0]) not in BREACH_PERSP_CONFLICTS and (skin[0], p[0]) not in BREACH_PERSP_CONFLICTS]
            if alt:
                persp = rng.choice(alt)
        card["perspective_id"] = persp[0]
        card["perspective_name"] = persp[1]
        card["perspective_cat"] = persp[2]
        card["perspective_cue"] = persp[3]
        rows.append(card)

    _save_grid(grid_path, grid)
    return rows


# ── Optional Low-Frequency Skeleton Drawer ──────────────────────────────────
REFS_DIR = Path(__file__).resolve().parent.parent / "references"
STARTER_BANK_PATH = REFS_DIR / "starter_bank.json"
USER_BANK_PATH = REFS_DIR / "user_bank.json"


def load_skeleton_bank(bank_source: str = "all") -> List[dict]:
    """Load dual-layer banks (starter_bank.json + 5-field user_bank.json)."""
    starter = json.loads(STARTER_BANK_PATH.read_text(encoding="utf-8")) if STARTER_BANK_PATH.is_file() else []
    user = json.loads(USER_BANK_PATH.read_text(encoding="utf-8")) if USER_BANK_PATH.is_file() else []
    starter_tagged = [{**x, "_bank": "starter"} for x in starter if isinstance(x, dict)]
    user_tagged = [{**x, "_bank": "user"} for x in user if isinstance(x, dict)]

    if bank_source == "starter":
        return starter_tagged
    if bank_source == "user":
        if user_tagged:
            return user_tagged
        print(
            "[提示] user_bank.json 尚未创建或为空（可用 `bank_manage.py add` 写入 5 字段骨架），自动回退至 starter_bank.json。",
            file=sys.stderr,
        )
        return starter_tagged

    seen = set()
    merged: List[dict] = []
    for item in starter_tagged + user_tagged:
        sid = item.get("id")
        if sid not in seen:
            seen.add(sid)
            merged.append(item)
    return merged


def compute_skeleton_weight(item: dict) -> float:
    """Compute positive sampling weight from optional rating (1..5) and uses count."""
    rating = item.get("rating")
    uses = item.get("uses")
    try:
        u = max(0.0, float(uses)) if uses is not None else 0.0
    except (TypeError, ValueError):
        u = 0.0
    if rating is None:
        base = 1.0
    else:
        try:
            r = max(0.5, min(5.0, float(rating)))
        except (TypeError, ValueError):
            r = 2.5
        # rating=5 -> ~6.25 (>= 3x unrated=1.0), rating=1 -> ~0.25
        base = (r / 2.0) ** 2.0
    return max(0.05, base / (1.0 + 0.15 * u))


def roll_skeleton_cards(
    count: int,
    seed: Optional[int] = None,
    pool_filter: str = "all",
    track_filter: str = "all",
    aspect_filter: str = "all",
    tag_filter: Optional[str] = None,
    exclude_tags: Optional[List[str]] = None,
    grid_file: Optional[Path] = None,
    bank_source: str = "all",
    weighted: bool = False,
) -> List[dict]:
    pool = load_skeleton_bank(bank_source=bank_source)
    if not pool:
        return []

    filtered = []
    for item in pool:
        item_lane = item.get("lane")
        item_pool = item.get("pool")
        if pool_filter != "all":
            if pool_filter != item_lane and pool_filter != item_pool:
                continue
        if track_filter != "all" and item.get("track") not in (None, track_filter):
            continue
        if aspect_filter != "all" and item.get("aspect") not in (None, aspect_filter):
            continue
        item_tags = [str(t).lower() for t in (item.get("tags") or [])]
        if tag_filter and tag_filter.lower() not in item_tags:
            continue
        if exclude_tags:
            if any(et.lower() in item_tags for et in exclude_tags):
                continue
        filtered.append(item)

    if not filtered:
        return []

    rng = random.Random(seed)
    grid = _load_grid(grid_file)
    hits = grid.get("skeleton_hits", {}) if isinstance(grid, dict) else {}
    recent = list(grid.get("skeleton_recent", [])) if isinstance(grid, dict) else []

    if weighted:
        # Weighted sampling without replacement, still penalizing recently rolled IDs
        remaining = list(filtered)
        chosen = []
        recent_set = set(recent[-12:])
        k = max(1, min(count, len(remaining)))
        for _ in range(k):
            weights = []
            for it in remaining:
                w = compute_skeleton_weight(it)
                sid = it.get("id", "")
                if sid in recent_set:
                    w *= 0.15
                w /= (1.0 + 0.25 * hits.get(sid, 0))
                weights.append(max(1e-6, w))
            total = sum(weights)
            r = rng.random() * total
            acc = 0.0
            pick_idx = len(remaining) - 1
            for idx_w, w in enumerate(weights):
                acc += w
                if r <= acc:
                    pick_idx = idx_w
                    break
            chosen.append(remaining.pop(pick_idx))
    else:
        def sort_key(item: dict):
            sid = item.get("id", "")
            return (1 if sid in recent[-12:] else 0, hits.get(sid, 0), rng.random())

        ranked = sorted(filtered, key=sort_key)
        chosen = ranked[: max(1, min(count, len(ranked)))]

    if grid_file:
        for c in chosen:
            sid = c.get("id", "")
            hits[sid] = hits.get(sid, 0) + 1
            recent.append(sid)
        grid["skeleton_hits"] = hits
        grid["skeleton_recent"] = recent[-36:]
        _save_grid(grid_file, grid)

    return [{**item, "bank_lane": item.get("lane"), "index": i + 1, "lane": "skeleton"} for i, item in enumerate(chosen)]



# ---------- Hourglass 3-Stage × 3-Plane Depth Pure-Content Matrix (--lane matrix) ----------
MATRIX_EMOTIONS = [
    ("盛夏蓬勃生命力", "day"),
    ("雨后微凉松弛感", "overcast"),
    ("黄昏将暗未暗的静谧", "dusk"),
    ("清晨微雾里的清透醒神", "day"),
    ("深夜独处时的微暖庇护感", "night"),
    ("大风天里带点失控的轻快", "overcast"),
    ("午后暴晒下的慵懒凝固", "day"),
    ("蓝调时刻的阈限悬停感", "dusk"),
]

MATRIX_SCENES_WITH_DEPTH = [
    ("山坡老院石阶转角｜后景透过敞开旧木栅门退向远山与云团", "day", "1248x832"),
    ("临海高架步道与矮护栏｜后景向右延展至空气雾化的海平线与远岛", "day", "1344x768"),
    ("挑空混凝土美术馆长廊｜后景纵深柱列退入冷灰微雾广场", "overcast", "832x1248"),
    ("老街斜坡铁道口与雨棚｜后景湿润巷道斜向远去、灯影拉长", "night", "832x1248"),
    ("顶楼天台晒衣场与水塔｜后景低矮城市屋顶退入暮色天际线", "dusk", "1248x832"),
    ("靠窗旧书店/画室长桌｜后景透过落地玻璃窗透出远街树影与光斑", "overcast", "896x1152"),
    ("退潮海岸浅滩与旧木栈桥｜后景冷蓝薄雾中的远方岬角与微弱灯塔", "dusk", "1344x768"),
    ("深夜街角便利店与自动贩卖机外沿｜后景深暗长街透出远方车尾红点", "night", "832x1248"),
]

MATRIX_FG_FRAMES = [
    "前景左下/右上垂落的深暗湿润阔叶与藤蔓，轻微失焦跨边压框（Dirty Frame）",
    "前景单侧极近的深暗柱体/门框竖向切边，虚焦遮挡中景边缘约 15%",
    "前景贴镜的栏杆横条或晾衣绳边缘，暗调柔焦引导视线落向中景",
    "前景起雾玻璃窗边角或桌面器物暗部轮廓，虚焦压住画框右下角",
]

MATRIX_VALUE_LIGHT_AXES = {
    "day": [
        "高斜烈日侧逆打下：前景压暗剪影 → 中景高光戏眼与硬明暗截止线 → 后景空气透视提亮偏冷低对比",
        "晴朗高调自然日光：70% 明亮通透基底，前景暗叶稳重心，后景远景合并为轻柔淡蓝大色块",
    ],
    "overcast": [
        "阴天巨型柔光幕：前景深暗压重 → 中景湿润反光与单一高饱和戏眼 → 后景淡灰雾化简括退焦",
        "侧窗自然漫射光：暗部沉稳不死黑，中景材质纹理最锐，后景低对比留白透气",
    ],
    "dusk": [
        "低角度黄金/蓝调侧逆光：前景冷暗剪影 → 中景暖金轮廓光把主体从背景抠出 → 后景淡琥珀/冷蓝渐变退焦",
        "蓝调冷底配单一暖实用光：冷蓝环境大盘压底，中景仅留 1 处暖光戏眼，远景雾化低对比",
    ],
    "night": [
        "单点实用光源近距衰减：前景极暗框边 → 中景冷白灯箱或暖路灯切出锋利明暗交界 → 后景深暗远街留极小点光",
        "雨夜湿地面冷暖双光：前景暗影压脚 → 中景主体轮廓光清晰 + 地面倒影呼应 → 后景虚焦低对比深夜",
    ],
}

MATRIX_LIFE_DETAILS = [
    "顺理微瞬间：半蹲拧开水管/整理鞋带/伸手接住风吹起的纸页，旁有小动物在暗部观望",
    "反直觉微瞬间：正经环境里一本正经做件带点小笨拙或轻盈荒诞的事，神态松弛不看镜头",
    "刚结束 3 秒余波：刚放下水杯/收起滴水折伞/停下脚步喘气，留 1 处物理残痕在焦点旁",
    "纯空间与静物生态（无人物或 1/6 极小剪影）：靠植物、水珠、器物使用痕迹与光影几何讲故事",
]


MATRIX_COLLISIONS = [
    ("跨题材（容器×行为）", "把目标行为塞进反常物理空间（极简混凝土/空旷菜场/老式电梯/工业通道），靠容器反差立戏"),
    ("跨光学（机位×物理）", "把常规平拍拧成隔雨玻璃/门缝脏框/镜面倒影/贴地极低广角或微缩高角度俯拍"),
    ("跨情绪光色（时段×事态）", "解耦情绪与光色时段：用烈日冷影装私密停顿、晴空白昼装孤寂压境，或惨白荧光装温热微动作"),
]


def roll_matrix(count: int = 3, seed: int | None = None, collide: bool = False) -> list[dict]:
    """Roll physically coherent, 100% style-free Hourglass × 3-Plane Depth creative matrices."""
    rng = random.Random(seed)
    emotions = list(MATRIX_EMOTIONS)
    fg_pool = list(MATRIX_FG_FRAMES)
    life_pool = list(MATRIX_LIFE_DETAILS)
    rng.shuffle(emotions)
    rng.shuffle(fg_pool)
    rng.shuffle(life_pool)
    regimes = list(MATRIX_VALUE_LIGHT_AXES.keys())
    out = []
    used_scenes = set()
    for i in range(count):
        emo_text, time_regime = emotions[i % len(emotions)]
        matching_scenes = [s for s in MATRIX_SCENES_WITH_DEPTH if s[1] == time_regime and s[0] not in used_scenes]
        if not matching_scenes:
            matching_scenes = [s for s in MATRIX_SCENES_WITH_DEPTH if s[1] == time_regime]
        scene_text, _, rec_size = rng.choice(matching_scenes)
        used_scenes.add(scene_text)
        fg_text = fg_pool[i % len(fg_pool)]
        light_regime = time_regime
        if collide:
            alt_regimes = [r for r in regimes if r != time_regime]
            if alt_regimes:
                light_regime = rng.choice(alt_regimes)
        light_text = rng.choice(MATRIX_VALUE_LIGHT_AXES[light_regime])
        life_text = life_pool[i % len(life_pool)]
        row = {
            "index": i + 1,
            "lane": "matrix",
            "time_regime": time_regime,
            "emotion": emo_text,
            "scene_and_bg_opening": scene_text,
            "foreground_frame": fg_text,
            "value_light_axis": light_text,
            "life_detail": life_text,
            "recommended_size": rec_size,
        }
        if collide:
            c_axis, c_cue = MATRIX_COLLISIONS[i % len(MATRIX_COLLISIONS)]
            row["collision_axis"] = c_axis
            row["collision_cue"] = c_cue
            row["light_regime"] = light_regime
        out.append(row)
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", "-n", "--n", dest="count", type=int, default=3, help="Number of cards to roll (1-6)")
    parser.add_argument(
        "--lane",
        choices=("story", "perspective", "skeleton", "matrix"),
        default=None,
        help="story (default), perspective (7 optical perspectives), skeleton (45-seed drawer), or matrix (Hourglass 3-plane pure-content matrix)",
    )
    parser.add_argument("--budget", choices=("strict", "duo"), default="strict",
                        help="strict (1 breach + 1 visual skin, default) or duo (+1 graphic skeleton)")
    parser.add_argument("--char", action="store_true", help="Replace breach slot with character subversion (story lane)")
    parser.add_argument("--bank", choices=("all", "starter", "user"), default="all",
                        help="Bank layer when --lane skeleton: all (default), starter, or user")
    parser.add_argument("--pool", choices=("all", "story", "film", "graphic", "concept", "spatial", "light"), default="all",
                        help="Lane/pool filter when --lane skeleton (supports spatial/light lanes and legacy pool names)")
    parser.add_argument("--track", choices=("all", "light", "spatial"), default="all",
                        help="Track filter when --lane skeleton")
    parser.add_argument("--aspect", choices=("all", "portrait", "landscape", "square", "ultrawide"), default="all",
                        help="Aspect filter when --lane skeleton")
    parser.add_argument("--tag", type=str, default=None, help="Tag filter when --lane skeleton")
    parser.add_argument("--exclude-tag", type=str, default=None, help="Comma-separated tags to exclude when --lane skeleton (e.g. explicit-medium)")
    parser.add_argument("--grid-file", type=Path, default=None, help="Persistent cooldown ledger JSON")
    parser.add_argument("--seed", type=int, default=None, help="Optional random seed")
    parser.add_argument("--weighted", action="store_true", help="Weight skeleton rolls by rating & uses")
    parser.add_argument("--collide", action="store_true", help="Decouple light regime & attach Style-Free cross-domain collision cues (--lane matrix)")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    if args.lane is None:
        if (
            args.pool != "all"
            or args.track != "all"
            or args.aspect != "all"
            or args.tag is not None
            or args.exclude_tag is not None
            or args.bank != "all"
            or args.weighted
        ):
            args.lane = "skeleton"
        else:
            args.lane = "story"

    if args.count <= 0:
        parser.error("--count must be a positive integer (>= 1)")
    count = min(args.count, 6)

    if args.lane == "matrix":
        rows = roll_matrix(count, seed=args.seed, collide=args.collide)
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=2))
            return 0
        mode_tag = "跨域对撞 · 零画风" if args.collide else "零画风/物理自洽"
        print(f"=== 沙漏三层纵深纯内容矩阵抽卡（{len(rows)} 组 · {mode_tag}）===")
        for r in rows:
            print(f"\n[Matrix #{r['index']:02d} · {r['time_regime']} · 推荐 S 档 {r['recommended_size']}]")
            print(f"  1. 宽·情绪起手: {r['emotion']}")
            print(f"  2. 宽·场景与后景透气口: {r['scene_and_bg_opening']}")
            print(f"  3. 窄·前景压边遮挡: {r['foreground_frame']}")
            print(f"  4. 窄·黑白灰与主光轴: {r['value_light_axis']}")
            print(f"  5. 再宽·生态与微瞬间: {r['life_detail']}")
            if r.get("collision_axis"):
                print(f"  6. 跨域对撞 [{r['collision_axis']}]: {r['collision_cue']}")
        return 0

    if args.lane == "story":
        rows = roll_story(count, args.budget, args.char, args.grid_file, args.seed)
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=2))
            return 0
        print(f"=== 原生导演点火 v11.0（{len(rows)} 组 · 预算锁: 1 破口 + 1 皮肤 · budget={args.budget}）===")
        for r in rows:
            print(f"\n[Spark #{r['slot']} · {r['breach_type']}]")
            print(f"  唯一破口: {r['breach']}")
            print(f"  视觉主角 [{r['skin_kind']}]: {r['skin']}")
            if "skeleton" in r:
                print(f"  平面骨架: {r['skeleton']}")
            print(f"  透视视角: [{r['perspective_cat']}] {r['perspective_name']} -> {r['perspective_cue']}")
            print(f"  主动留空: {r['leave_blank']}")
        return 0

    if args.lane == "perspective":
        picks = pick_perspectives(count, seed=args.seed)
        rows = [
            {
                "index": i + 1,
                "lane": "perspective",
                "perspective_id": x[0],
                "perspective_name": x[1],
                "perspective_cat": x[2],
                "perspective_cue": x[3],
            }
            for i, x in enumerate(picks)
        ]
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=2))
            return 0
        print(f"=== 7 种强感知实战透视随机抽取（{len(rows)} 组）===")
        for r in rows:
            print(f"\n[#{r['index']:02d}] [{r['perspective_cat']}] {r['perspective_id']} · {r['perspective_name']}")
            print(f"  光学描述词: {r['perspective_cue']}")
        return 0

    # Optional low-frequency skeleton drawer
    cards = roll_skeleton_cards(
        count=count,
        seed=args.seed,
        pool_filter=args.pool,
        track_filter=args.track,
        aspect_filter=args.aspect,
        tag_filter=args.tag,
        exclude_tags=[t.strip() for t in args.exclude_tag.split(",") if t.strip()] if args.exclude_tag else None,
        grid_file=args.grid_file,
        bank_source=args.bank,
        weighted=args.weighted,
    )
    if args.json:
        print(json.dumps(cards, ensure_ascii=False, indent=2))
        return 0
    if not cards:
        print("=== 未匹配到可用去角色骨架（请放宽筛选条件，或切回默认 --lane story）===")
        return 0
    print(f"=== 可选灵感抽屉：去角色骨架抽取（{len(cards)} 组 · bank={args.bank} · pool={args.pool}）===\n")
    for c in cards:
        title = c.get("title") or c.get("name") or c.get("id")
        lane_val = c.get("lane") or c.get("pool") or "story"
        bank_tag = f"[{c.get('_bank', 'bank')}] " if c.get("_bank") else ""
        tags = c.get("tags")
        tags_str = f" | tags={','.join(tags)}" if isinstance(tags, list) and tags else ""
        meta_parts = [f"lane={lane_val}"]
        if c.get("track"):
            meta_parts.append(str(c["track"]))
        if c.get("canvas"):
            meta_parts.append(str(c["canvas"]))
        print(f"{bank_tag}[{c['id']}] {title} | {' | '.join(meta_parts)}{tags_str}")
        if c.get("carrier"):
            print(f"  载体外壳: {c['carrier']}")
        if c.get("palette"):
            print(f"  色盘策略: {c['palette']}")
        print(f"  英文蓝图: {c.get('caption_blueprint', '')}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
