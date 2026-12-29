#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MOSS 提示词交付前自检（lint v11.0）：把草稿 JSON 和参考图实测值做对照，抓自相矛盾与漏项。

用法:
    python scripts/lint.py <草稿.json> [--ref 参考图] [--frustum layout.json]
                           [--mode auto|light|spatial] [--intent blown,leak,tilt,soft,pin,manga,storyboard]
                           [--swap] [--fix] [--lab] [--strict] [--json]

十四道关（连续编号 1–14，零跳号）:
    关 1  结构       width/height 16 倍数、bbox 在画布内、label 合法、text item 带 text
    关 2  数值       提示词里声明的明度/比例/软硬 与 参考图实测 是否一致（复用 _metrics.py 统一口径）
    关 3  矛盾       明度词冲突、饱和方向冲突、机位词互斥、强触发 tag 组合、G5 统一与唯一冲突
    关 4  禁用       质量词、器材/引擎名、版权大词、负面词混入、中文标点
    关 5  机位       俯仰 / 距离 / 倾斜 / 视平线 四要素是否写全（light 模式跳过）
    关 6  曝光       漂白措辞与保色约束（light 模式跳过）
    关 7  先验与反向激活  强先验污染切断（翅膀去光环、饮品去手拿、白裙去头纱）+ 否定词反向激活发光/火焰风险
    关 8  动作与解剖 动作双手解剖闭环、透视安全笼、羽翼气动、双人对峙四手全清点、持物抓握锁
    关 9  美学与介质锁定  烂大街场景模板、跨稿冷却（--fix 豁免）、重度介质破坏角色质感锁词防偷懒缩水
    关 10 平面排版   items 数量甜点区、英文单词塞窄竖框、廉价投影标题、one hand/the other 未绑左右肩、公式化海报
    关 11 反散文废词 summary 禁用散文气氛形容词（硬底线 FAIL）
    关 12 多主体区分与顶部净空 多主体身高体型差、4+人画布像素下限、顶部延展配饰净空、状态互斥与标志特征防串色
    关 13 排毒与拓扑 首轮否定词投毒、跨物比喻污染、隐形桌沿、隔玻璃具象入侵、单框双道具焊死、元话语注释、栏杆穿模、双翼可见、倒影自现
    关 14 --swap 3D  --swap 3D 视锥预演证明（复用 _metrics.validate_frustum_json）、零转义双引号、头身比、BBox 宽高比、朝向/左右手/接触面

退出码 0 = 全过；1 = 有 FAIL（或 --strict 模式下有 WARN）。
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys

sys.dont_write_bytecode = True

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except Exception:
        pass

try:
    from . import _metrics
except ImportError:
    _SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
    if _SCRIPT_DIR not in sys.path:
        sys.path.insert(0, _SCRIPT_DIR)
    import _metrics  # type: ignore[no-redef]


FAIL, WARN, OK = "FAIL", "WARN", "ok"

VALID_LABELS = ("object", "character", "text")
VALID_Z_LAYERS = ("bg", "mid", "fg")
_DEFAULT_PITFALLS_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "references",
    "moss_pitfalls.json",
)

GATE_NAMES = {
    1: "结构",
    2: "数值",
    3: "矛盾",
    4: "禁用",
    5: "机位",
    6: "曝光",
    7: "先验与反向激活",
    8: "动作与解剖",
    9: "美学与介质锁定",
    10: "平面排版",
    11: "反散文废词",
    12: "多主体区分与顶部净空",
    13: "排毒与拓扑",
    14: "--swap 3D 门禁",
}

# 质量词（MOSS 专属硬禁令；NAI/SD/Flux 按需放宽）
QUALITY = [
    "anime", "masterpiece", "best quality", "very aesthetic", "ultra-detailed",
    "highly detailed", "absurdres", "award winning", "top quality", "amazing quality",
]
GEAR = [
    "contax", "portra", "pro 400h", "polaroid", "leica", "canon eos", "nikon",
    "sony a7", "kodak", "fujifilm", "cinestill", "ilford", "hasselblad", "zeiss",
    "unreal engine", "octane", "blender cycles", "redshift", "archdaily", "v-ray",
    "enscape", "lumion", "twinmotion", "tilt-shift",
    "subsurface scattering",
]
META_JARGON_DENY = (
    "z_depth", "texture_sync", "reference_swap", "inset_frame", "east_asian_editorial",
    "occlusion", "frustum", "bbox", "prompt_craft", "swap_", "layer_", "tier_a", "tier_b",
)
VALID_CANVAS = {"single", "multi_panel", "collage"}
FORBIDDEN_LINEBREAKS = ("\n", "\r", "\x0b", "\x0c", "\x85", "\u2028", "\u2029")
TEXT_FORBIDDEN_LINEBREAKS = ("\r", "\x0b", "\x0c", "\x85", "\u2028", "\u2029")
BANNED_FONTS = [
    "helvetica", "garamond", "futura", "didot", "bodoni", "times new roman", "noto serif",
]
COPYRIGHT = [
    "blue archive", "genshin impact", "pokemon", "nintendo", "naruto",
    "kivotos", "schale", "abydos", "gehenna", "trinity general",
    "millennium science", "hyakkiyako", "shanhaijing", "arius",
    "honkai", "arknights", "fate/grand order",
]
NEGATIVE = [
    "censored", "mosaic censoring", "bar censor", "watermark",
    "artist signature", "worst quality", "bad anatomy", "lowres",
]
BLUR_NEGATIVE = ["blurry"]
COSPLAY = ["cosplay", "cosplayer", "コスプレ"]

DARK_KEY_WORDS = ["low key", "low-key", "mostly dark", "dark throughout"]
LIGHT_KEY_WORDS = ["high key", "high-key", "mostly bright", "sunlit throughout", "bright throughout"]
DARK_WORDS = DARK_KEY_WORDS + ["deep shadow", "pitch-black", "pitch black", "unlit", "almost black"]
LIGHT_WORDS = LIGHT_KEY_WORDS + ["washed out", "blown out", "overexposed"]
MID_WORDS = [
    "middle value", "mid-tone", "midtone", "mid value", "middle of the tonal",
    "lower middle", "nothing is dark", "no true darks", "no real darks",
    "sits in the middle", "held in the middle",
]

SAT_SHADOW = [
    "saturated in the shadow", "stronger in the shadow", "richer in the shadow",
    "deeper and more saturated", "shadows keep", "shadows carry",
    "shadowed side keeps", "shadowed side carries", "dark side carries",
    "most saturated colour", "most saturated color",
    "colours live in the shadow", "colors live in the shadow",
]
SAT_LIGHT = [
    "saturated in the light", "vivid in the light", "richest in the highlight",
    "lights carry the colour", "lights carry the color",
    "brighter and more saturated", "the sun makes the colours hotter",
    "the sun makes the colors hotter",
]
PALE_LIGHT = [
    "wash out", "washes out", "washed out", "bleach", "chalky", "pale in the light",
    "sun-bleached", "pale gold", "chalky cream",
]

# 否定前缀：保留降误报逻辑（not blown out / no ceiling / without haze / zero ... 等不当作正向声明）
NEG_BEFORE = re.compile(
    r"(?:\bnot|\bno|\bzero|\bnever|\bwithout|\bnothing|\bnone\s+of|\bnor)\s+"
    r"(?:\w+[\s,]+){0,3}$",
    re.I,
)

# Gate 4 去水印声明豁免前缀（zero platform watermark / zero artist signature / no watermarks 等）
RE_NEG_WATERMARK_EXEMPT = re.compile(
    r"\b(?:zero|no|without|never|free\s+of|devoid\s+of)\s+"
    r"(?:[a-z0-9'-]+[\s,]+){0,3}$",
    re.I,
)

# 反推一次一遍过结构校验正则（v11.0+，仅作用于 lint 结构化门禁，不占 moss_pitfalls.json 额度）
RE_MULTI_CHAR_IN_ONE_BBOX = re.compile(
    r"(?i)\b(?:trio|group|crowd|three|four|five|3|4|5)\s+(?:distinct\s+)?(?:girls|boys|students|characters|people|figures|women|men|maids)\b"
    r"|\b(?:and|&|,)\s+(?:a|an|the)\s+(?:second|third|fourth)\s+(?:girl|boy|character|woman|man|student)\b"
)
RE_STYLE_HIJACK_EXEMPT_SPAN = re.compile(
    r"(?i)\b(?:"
    r"(?:printed|framed|pinned|taped|hanging|mounted|glossy|faded|polaroid|vintage|old|small|torn)\s+(?:photograph|photo|picture|portrait|oil\s+painting|watercolor\s+painting|painting|poster|print|comic|manga)"
    r"|(?:oil\s+painting|watercolor\s+painting|framed\s+photo(?:graph)?|photograph|photo)\s+(?:hanging|pinned|taped|resting|lying|placed|leaning|mounted|on\s+the\s+(?:wall|desk|table|shelf|floor))"
    r"|(?:vintage|retro|35\s*mm|analog|disposable|instant)\s+film\s+camera"
    r"|film\s+(?:canister|roll|strip|reel|camera)"
    r"|(?:manga|comic)\s+(?:volume|book|magazine|page|panel|shelf)"
    r"|(?:watercolor|sketch|drawing)\s+(?:pad|book|sketchbook|notebook|paper|set|palette|box)"
    r"|paint\s*(?:brush|tin|can|tube|bucket|splatter)"
    r")\b"
)
RE_STYLE_HIJACK_SWAP = re.compile(
    r"(?i)\b(?:"
    r"35\s*mm\s+(?:analog|vintage|retro|documentary|street|color)?\s*(?:film|photo\w*)"
    r"|analog\s+(?:color\s+)?(?:film|photo\w*)"
    r"|(?:street|documentary|telephoto|editorial|candid|analog|film|fashion|portrait|architectural|studio)\s+photo(?:graphy|graph)"
    r"|photo(?:graphy|graph|graphic|realistic|real)\b"
    r"|hyper[- ]?realistic|live[- ]?action|dslr|kodak\s+portra|fujifilm|film\s+grain|cinema\s+film|film\s+still"
    r"|candid\s+portrait"
    r"|(?:2d|flat|clean|crisp|japanese)?\s*cel[- ]?shad(?:ed|ing)"
    r"|anime\s+(?:style|illustration|art|key\s+visual|screenshot|screencap|rendering)"
    r"|(?:digital|hand[- ]?drawn|vector|watercolor|oil|gouache|acrylic|ink|charcoal|pencil|pastel)\s+(?:illustration|painting|art|drawing|rendering|sketch)"
    r"|thick\s+impasto|visible\s+brushstrokes?|painterly\s+(?:style|rendering|brushwork|strokes?)"
    r"|ink\s+linework|clean\s+lineart|\bline\s*art\b|comic\s+book\s+style|manga\s+style"
    r"|ukiyo[- ]?e|woodblock\s+print|woodcut\s+print|risograph|screen\s*print"
    r"|3d\s+render(?:ing)?|unreal\s+engine|octane\s+render|blender\s+render"
    r")\b"
)
RE_WEAK_HALO_MOD = re.compile(
    r"(?i)\b(?:subtle|faint|barely\s+visible|discreetly|dim|soft\s+faint)\b[^.,;\n]{0,45}\b(?:halo|ring\s+of\s+light|luminous\s+ring|floating\s+ring)\b"
    r"|\b(?:halo|ring\s+of\s+light|luminous\s+ring)\b[^.,;\n]{0,45}\b(?:subtle|faint|barely\s+visible|discreetly|dim)\b"
)
RE_BACKLIGHT_WORDS = re.compile(
    r"(?i)\b(?:strong\s+backlight|harsh\s+backlight|overexposed\s+sky|blown[- ]?out\s+sky|bright\s+sky\s+behind|high[- ]?key\s+backlight|blinding\s+backlight|contra[- ]?jour|silhouette\s+lighting)\b"
)
RE_LIGHT_CUTOFF = re.compile(
    r"(?i)\b(?:shadow\s+(?:line|edge|cutoff|boundary|falloff|terminator)|hard\s+shadow|crisp\s+shadow|sharp\s+shadow"
    r"|rim\s+light(?:ing)?|lit\s+side|shadow\s+side|in\s+deep\s+shadow|cast\s+shadow|half[- ]?lit|chiaroscuro"
    r"|key\s+light\s+from|backlight\s+from|sunlight\s+hits?|cross[- ]?lit|side[- ]?lit|top[- ]?lit|under[- ]?lit|veiling\s+glare)\b"
)
RE_FG_HAND_DIR = re.compile(
    r"(?i)\b(?:from\s+(?:the\s+)?(?:bottom|lower|left|right|top|upper)(?:[- ](?:left|right))?\s+(?:edge|corner|frame)"
    r"|extending\s+(?:in|up|out)\s+from|reaching\s+(?:in|toward|out)\s+from|entering\s+from\s+(?:the\s+)?(?:bottom|left|right|lower|top|upper)"
    r"|descending\s+(?:straight\s+)?down\s+from)\b"
)

# Gate 10 无文案占位微字禁词（极易生成乱码假字）
RE_PLACEHOLDER_MICROTEXT = re.compile(
    r"\b(?:tiny\s+subtext|minimalist\s+print\s+credits?|hairline\s+serif\s+captions?|colophon|fine\s+print)\b",
    re.I,
)

# 站姿/坐姿/躺姿/宽道具豁免正则（Gate 12 spatial 轨与 Gate 14 --swap 共用）
_RE_LYING = re.compile(r"\b(lying|reclining|sprawled|crawling|supine|prone)\b", re.I)
_RE_SEATED_OR_CROP = re.compile(
    r"\b(seated|sitting|crouching|kneeling|squatting|waist-?up|chest-?up|bust\s+shot|"
    r"head-?and-?shoulders|upper\s+body|close-?up|portrait\s+crop|selfie|"
    r"cropped\s+at\s+(?:the\s+)?(?:waist|hips?|thighs?|chest|bust|shoulders?))\b",
    re.I,
)
_RE_WIDE_EXEMPT = re.compile(
    r"\b(wings?|wide\s+skirt|ballgown|umbrella|parasol|cape|cloak|outstretched\s+arms?|arms?\s+spread|flowing\s+(?:dress|skirt|coat))\b",
    re.I,
)

# 实战门禁：否定词后紧跟真实反向激活词（排除常规控光词如 no harsh lighting / no glare，不含 watermark）
RE_NEG_LUMINOUS_BACKFIRE = re.compile(
    r"\b(?:"
    r"(?:zero|no|without|never|free\s+of|devoid\s+of)\s+"
    r"(?:[a-z0-9-]+\s+){0,3}"
    r"(?:glow(?:ing|s)?|flames?|fire|blazing|sparks?|candlelight|luminous|luminescence|"
    r"radiance|radiant|neon|halation|bloom|beams?|aura|shimmer(?:ing)?)"
    r"|unlit\s+(?:[a-z0-9-]+\s+){0,2}(?:candles?|wicks?|torches?|lanterns?|matches|fireplace|hearth)"
    r")\b",
    re.I,
)

# 实战门禁：rather than / instead of 反向比较短语易触发扩散模型反向激活被排除对象（纯语法安全 WARN）
RE_RATHER_THAN_BACKFIRE = re.compile(
    r"\b(?:rather\s+than|instead\s+of)\s+(?:[a-z0-9'-]+\s+){0,3}"
    r"(?:the\s+)?(?:viewer|camera|lens|looking|facing|smiling|staring|glancing|"
    r"standing|centered|symmetrical|bright|glow(?:ing)?|light|text|logo)\b",
    re.I,
)

# 实战门禁：按介质分桶的重度介质破坏词（summary）与角色 item 对应质感锁词（剔除 print/matte 等衣物通用词）
HEAVY_MEDIUM_BUCKETS = {
    "film_grain": (
        ("film grain", "heavy grain", "coarse grain", "heavy film", "35mm grain", "35mm film",
         "analog film", "analogue film", "film photo", "film photograph", "grainy", "heavy halation",
         "16mm", "super 8", "gritty film"),
        ("film grain", "heavy grain", "coarse grain", "fine grain", "organic grain", "heavy film",
         "grainy", "grain", "16mm", "super 8", "halation", "scratched", "emulsion", "analog", "analogue",
         "lo-fi", "noisy", "gritty", "motion blur"),
    ),
    "woodcut_print": (
        ("woodcut", "linocut", "woodblock", "engraving", "etching", "halftone", "risograph", "stippling", "screentone", "screentones"),
        ("woodcut", "linocut", "woodblock", "carved", "crosshatch", "cross-hatch", "hatching",
         "inked", "ink line", "ink lines", "engraved", "engraving", "etching", "halftone",
         "risograph", "screenprint", "screentone", "screentones", "stippled", "stippling", "speckled", "ink registration",
         "block print", "relief print"),
    ),
    "crt_video": (
        ("crt", "scanline", "scanlines", "vhs", "camcorder", "240p", "480i", "interlaced", "phosphor"),
        ("crt", "scanline", "scanlines", "vhs", "camcorder", "240p", "480i", "interlaced",
         "phosphor", "chromatic aberration", "degraded", "lo-fi", "low-res", "low resolution",
         "tracking noise", "video noise", "tape noise", "motion blur", "grainy"),
    ),
    "xerox_newsprint": (
        ("xerox", "photocopy", "newsprint"),
        ("xerox", "photocopy", "newsprint", "halftone", "toner", "paper grain", "paper fiber",
         "ink bleed", "speckled", "scratched", "lo-fi", "grainy"),
    ),
    "pixel_dither": (
        ("pixel art", "dithered", "dithering"),
        ("pixel", "pixelated", "dither", "dithered", "dithering", "aliased", "low-res", "low resolution"),
    ),
    "impasto_paint": (
        ("heavy impasto", "impasto", "palette-knife", "palette knife"),
        ("impasto", "brushstroke", "brushstrokes", "palette-knife", "palette knife",
         "thick paint", "oil paint", "smeared paint", "dry-brush", "dry brush", "scratched"),
    ),
}


def has(txt, words):
    """词边界匹配，同时跳过被 NEG_BEFORE 否定的出现（not blown out / no ceiling）。"""
    for w in words:
        for m in re.finditer(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", txt):
            pre = txt[max(0, m.start() - 48):m.start()]
            if NEG_BEFORE.search(pre):
                continue
            return True
    return False


HARD = ["hard edge", "crisp", "razor", "sharp shadow", "hard-edged", "knife"]
SOFTW = ["bloom", "haze", "humid", "diffused", "soft edge", "glow", "fog"]

BAD_COMBO = [
    (
        ["full body"],
        ["from below", "from above", "overhead", "dutch angle", "fisheye", "wide angle"],
        "full body 会吞掉机位词，复杂机位图里要删掉",
    ),
]

OVERHEAD_CAM = [
    "directly overhead", "looking straight down",
    "shot from directly above", "camera directly above",
    "overhead shot", "overhead view",
]
OVERHEAD_LIGHT_CTX = re.compile(
    r"\b(sun|sunlight|light|noon|midday|lamp|bulb|neon|sky)\b", re.I
)

FLAT_LIGHT_CUES = (
    "flat plane", "flat graphic", "poster", "collage", "doodle", "scribble",
    "line art", "rough sketch", "sketch", "ink drawing", "minimalist",
    "white background", "plain background", "pastel background", "solid background",
    "pure negative space", "two-tone", "two-ink", "risograph", "screenprint",
    "woodblock", "linocut", "white pen", "marker drawing", "hand-drawn",
    "negative space", "pure white void", "blank paper",
)


def load_draft(p):
    with open(p, "r", encoding="utf-8") as f:
        return json.load(f)


def all_text(d):
    parts = [(d.get("summary") or {}).get("caption", ""), d.get("caption", "")]
    for it in d.get("items") or []:
        parts.append(it.get("caption", ""))
        if it.get("text"):
            parts.append(it["text"])
    return "\n".join(parts)


def ref_profile(path):
    """复用 _metrics.measure_image，与 verify.py 保持完全一致的指标口径。"""
    return _metrics.measure_image(path, long_side=_metrics.DEFAULT_LONG_SIDE, include_images=False)


def infer_mode(draft, intents=()):
    if "swap" in (intents or ()):
        return "spatial"
    items = draft.get("items")
    if not items:
        return "light"
    if any(isinstance(it, dict) and it.get("label") == "text" for it in items):
        return "spatial"
    if len(items) <= 2:
        return "light"
    if "pin" in (intents or ()):
        return "light"
    txt = all_text(draft).lower()
    if any(c in txt for c in FLAT_LIGHT_CUES):
        return "light"
    return "spatial"


# ---------- 关 7 先验解绑与否定反向激活 ----------
def gate7_priors_and_backfire(txt, draft, add, pitfalls_path=None, record_pitfall_hits=False):
    """关 7：切断高频先验污染 + 检测否定词后紧跟发光/火焰视觉词的反向激活风险。"""
    low = txt.lower()

    # 7a. 翅膀 + 天使先验 -> 必出光环；同时禁止欲盖弥彰写 no halo / nothing hovering
    has_wings = bool(re.search(r"\b(wings?|feathered wings?)\b", low))
    has_angel = bool(re.search(r"\b(angel|angelic|seraph|archangel)\b", low))
    has_defensive_halo = bool(re.search(
        r"\b(no halo|without halo|no floating ring|nothing hovering or glowing|nothing hovering)\b",
        low,
    ))
    if has_wings and has_angel:
        add(7, WARN, "画面包含羽翼并使用了 angelic/angel 统称，模型强先验极易自动长出光环（halo）",
            "删掉 angelic/angel，直接自然描写 a young woman with feathered wings，不要提光环")
    if has_defensive_halo:
        add(7, WARN, "出现了防光环的否定套话（no halo / nothing hovering），欲盖弥彰反而容易激活光环先验",
            "删掉防光环否定句，正常自然描写角色头发与发饰即可")

    # 7b. 饮品放胸前/双手放开 -> 自动抓杯
    has_cup = bool(re.search(r"\b(cup|drink|boba|tea|mug|can|bottle)\b", low))
    cup_on_chest = bool(re.search(
        r"(resting on|balanced on|wedged on|supported on|atop|against)\s+(?:her\s+)?(?:upper\s+)?(chest|bust|breasts?)",
        low,
    ))
    hands_free = bool(re.search(r"\b(hands-free|hands off|without hands|without touching)\b", low))
    hands_action = bool(re.search(
        r"\b(arms swing|hands at sides|hands clench|hands pushed|arms folded|hands steady|hands hold|holding)\b",
        low,
    ))
    if has_cup and (cup_on_chest or hands_free) and not hands_action:
        add(7, WARN, "饮品置于胸前但未为双手指定明确动作，模型会默认画成双手抓杯",
            "显式指派双手动作（如 arms swing naturally at her sides 或 hands steady the cup）")

    # 7c. 白裙 -> 婚纱头纱
    has_white_dress = bool(re.search(r"\b(white dress|white gown)\b", low))
    has_veil_leak = bool(re.search(r"\b(bridal|veil|wedding)\b", low))
    has_no_veil = bool(re.search(r"\b(no veil|without veil|bare hair|uncovered hair)\b", low))
    if has_white_dress and has_veil_leak and not has_no_veil:
        add(7, WARN, "白裙可能被模型误认为新娘婚纱并自动生成头纱",
            "若非婚礼题材，显式声明 no veil，发型写 bare uncovered hair")

    # 7d. 实战门禁：否定词反向激活发光/火焰风险（zero ... glow / no ... flame / without ... light 等）
    backfire_hits = sorted(set(m.group(0).strip() for m in RE_NEG_LUMINOUS_BACKFIRE.finditer(low)))
    if backfire_hits:
        add(
            7,
            WARN,
            "否定短语后紧跟发光/火焰视觉词（%s），扩散模型易忽略否定词并反向激活发光或火光"
            % " / ".join(backfire_hits[:4]),
            "删掉否定/反向激活词写法，改用正向暗态/哑光材质描写（如 cold wax / extinguished dark iron / overcast shadow）",
        )

    # 7d2. 实战门禁：rather than / instead of 反向比较短语触发扩散模型反向激活（纯语法安全 WARN）
    rt_hits = sorted(set(m.group(0).strip() for m in RE_RATHER_THAN_BACKFIRE.finditer(low)))
    if rt_hits:
        add(
            7,
            WARN,
            "反向比较短语（%s）易让扩散模型忽略排除意图并反向画出被排除对象"
            % " / ".join(rt_hits[:4]),
            "删掉 rather than / instead of 后半句，只用正向描写当前实际发生的视线、姿态或光影",
        )

    # 7e. 动态避坑账本（references/moss_pitfalls.json，可选加载、容错不崩溃）
    _scan_dynamic_pitfalls(
        all_text(draft),
        add,
        pitfalls_path=pitfalls_path,
        backfire_hits=set(backfire_hits),
        record_hits=record_pitfall_hits,
    )


def _safe_int_hits(val) -> int:
    try:
        return int(val or 0)
    except (ValueError, TypeError):
        return 0


def _scan_dynamic_pitfalls(raw_txt, add, pitfalls_path=None, skip_ids=None, backfire_hits=None, record_hits=False):
    """可选加载 references/moss_pitfalls.json；遍历 status=='active' 且含 pattern 的条目扫描全文，并可带文件锁回写命中次数。"""
    path = str(pitfalls_path) if pitfalls_path else _DEFAULT_PITFALLS_PATH
    if not os.path.isfile(path):
        return
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as exc:
        add(
            7,
            WARN,
            "动态避坑账本 %s 解析失败（已跳过）：%s" % (os.path.basename(path), str(exc)[:120]),
            "检查 references/moss_pitfalls.json 是否为合法 UTF-8 JSON 列表",
        )
        return
    if not isinstance(data, list):
        add(
            7,
            WARN,
            "动态避坑账本 %s 顶层结构非 JSON 列表（已跳过）" % os.path.basename(path),
            "将 references/moss_pitfalls.json 顶层改为 [...] 列表格式",
        )
        return

    is_default_ledger = os.path.abspath(path) == os.path.abspath(_DEFAULT_PITFALLS_PATH)
    bf_norm = {str(h).strip().lower() for h in (backfire_hits or ()) if str(h).strip()}
    hit_targets: list[tuple[int, str, str]] = []
    now_iso = None
    for idx, entry in enumerate(data):
        if not isinstance(entry, dict):
            continue
        raw_status = entry.get("status")
        if not isinstance(raw_status, str) or raw_status.strip().lower() != "active":
            continue
        pat = entry.get("pattern")
        if not isinstance(pat, str) or not pat.strip():
            continue
        try:
            rx = re.compile(pat, re.IGNORECASE)
        except re.error as exc:
            add(
                7,
                WARN,
                "动态避坑账本第 %d 条正则非法（已跳过）：%s" % (idx, str(exc)[:80]),
                "修正该条目的 pattern 正则表达式",
            )
            continue
        m = rx.search(raw_txt)
        if m:
            pid = str(entry.get("id") or entry.get("name") or "").strip()
            if skip_ids and pid in skip_ids:
                continue
            matched = m.group(0).strip()
            if is_default_ledger and bf_norm and matched.lower() in bf_norm:
                continue
            reason = str(entry.get("reason") or entry.get("note") or entry.get("description") or "").strip()
            replacement = str(entry.get("replacement") or "").strip()
            tag = "[%s] " % pid if pid else ""
            msg = "动态避坑账本命中 %s“%s”%s" % (tag, matched, ("：" + reason) if reason else "")
            fix = ("建议替换为：%s" % replacement) if replacement else "请按避坑账本调整该措辞"
            add(7, WARN, msg, fix)
            if record_hits:
                if now_iso is None:
                    import datetime as _dt
                    now_iso = _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                hit_targets.append((idx, pid, pat))
    if hit_targets and record_hits:
        try:
            import tempfile as _tf
            try:
                import fcntl as _fcntl
            except ImportError:
                _fcntl = None
            parent = os.path.dirname(os.path.abspath(path)) or "."
            lock_path = os.path.join(parent, "." + os.path.basename(path) + ".lock")
            lock_f = open(lock_path, "a+", encoding="utf-8")
            try:
                if _fcntl is not None:
                    _fcntl.flock(lock_f.fileno(), _fcntl.LOCK_EX)
                # 持锁后重读最新文件，避免并发写覆盖丢失计数
                try:
                    with open(path, "r", encoding="utf-8") as rf:
                        latest = json.load(rf)
                    if not isinstance(latest, list):
                        latest = data
                except Exception:
                    latest = data
                for idx, pid, pat in hit_targets:
                    target_entry = None
                    if 0 <= idx < len(latest) and isinstance(latest[idx], dict):
                        cand = latest[idx]
                        cand_pid = str(cand.get("id") or cand.get("name") or "").strip()
                        if cand.get("pattern") == pat or (pid and cand_pid == pid):
                            target_entry = cand
                    if target_entry is None:
                        for cand in latest:
                            if not isinstance(cand, dict):
                                continue
                            cand_pid = str(cand.get("id") or cand.get("name") or "").strip()
                            if (pid and cand_pid == pid) or cand.get("pattern") == pat:
                                target_entry = cand
                                break
                    if target_entry is not None:
                        target_entry["hits"] = _safe_int_hits(target_entry.get("hits")) + 1
                        target_entry["last_hit"] = now_iso
                fd, tmp_name = _tf.mkstemp(prefix=".pitfalls_", suffix=".tmp", dir=parent)
                try:
                    with os.fdopen(fd, "w", encoding="utf-8") as wf:
                        json.dump(latest, wf, ensure_ascii=False, indent=2)
                        wf.write("\n")
                    os.replace(tmp_name, path)
                except Exception:
                    if os.path.exists(tmp_name):
                        try:
                            os.unlink(tmp_name)
                        except OSError:
                            pass
                    raise
            finally:
                try:
                    if _fcntl is not None:
                        _fcntl.flock(lock_f.fileno(), _fcntl.LOCK_UN)
                finally:
                    lock_f.close()
        except Exception:
            pass


# ---------- 关 8 动作解剖闭环与透视安全 ----------
def gate8_action_anatomy(txt, draft, add, is_manga=False):
    """关 8：持械双手解剖闭环、透视安全笼、羽翼气动、双人对峙四手全清点、持物抓握锁。"""
    low = txt.lower()

    has_weapon_action = bool(re.search(
        r"\b(thrust|thrusts|thrusting|slash|slashes|slashing|swing|swings|swinging|pierce|pierces|draws|drawing)\b[^\n\.]*\b(blade|sword|rapier|weapon|saber)\b|"
        r"\bholding\b[^\n\.]*\b(blade|sword|rapier|weapon)\b",
        low,
    ))
    has_free_hand = bool(re.search(
        r"\b(left hand|right hand|other hand|free hand|counterbalance|counter-balance|guard|defensive|fist|open-palm|palm|pinned back|drawn back|at her hip|at her waist|resting on scabbard|at her side)\b",
        low,
    ))
    if has_weapon_action and not has_free_hand:
        add(8, WARN, "画面包含单手持械/攻击动作，但未显式定义非持械手位置",
            "双手必须同时解剖闭环（如 left hand drawn back near hip in a counterbalance fist），封死多臂与幽灵断剑")

    has_extreme_persp = bool(re.search(r"\b(foreshortening|extreme perspective|dramatic perspective|wide[- ]angle distortion)\b", low))
    has_low_angle = bool(re.search(r"\b(from below|low[- ]angle|knee[- ]level|ground[- ]level|floor[- ]level|worm'?s[- ]eye)\b", low))
    has_face_protect = bool(re.search(r"\b(facial proportions?|proportion|intact|no ballooning|head proportions?)\b", low))
    has_grounded_stance = bool(re.search(
        r"\b((?:feet|foot|boots?|shoes?|sneakers?|soles?)\s+(?:planted|resting|standing|flat|firmly|on)|"
        r"(?:standing|seated|sitting|kneeling)\s+(?:on|atop|beside|slightly|squarely|in))\b",
        low,
    ))
    if has_extreme_persp and has_low_angle and not has_face_protect and not has_grounded_stance:
        add(8, WARN, "悬空/动态低机位 + 透视词极易触发脚底板巨化遮挡面部、五官拉扯变形",
            "加入机位引导与面部保护约束（如 keeping facial proportions strictly intact），或明确双脚落地站姿")

    has_high_motion = bool(re.search(r"\b(dive|diving|bursts forward|thrust|spin|slash|leap|leaping|aerial)\b", low))
    has_wings = bool(re.search(r"\b(wings?|feathered wings?)\b", low))
    has_wing_aero = bool(re.search(
        r"\b(swept|folded|flared|braking|air-brake|banked|slipstream|updraft|flattened|asymmetric|trailing)\b",
        low,
    ))
    if has_high_motion and has_wings and not has_wing_aero:
        add(8, WARN, "高动态/俯冲动作中包含羽翼，但未描述羽翼气动受力（折叠/刹车/侧倾）",
            "将羽翼升格为气动控制面（如 wings swept tightly back along spine like a falcon），避免模型画成僵硬背景贴纸")

    has_dual_character = bool(re.search(
        r"\b(two combatants|two girls|two figures|two women|rival|opponent|adversary|facing each other|facing her|facing him)\b",
        low,
    ))
    if has_dual_character:
        has_rival_hand = bool(re.search(
            r"\b(rival|opponent|adversary|other girl|other swordsman|companion)(?!'s\b)[^\n]{0,240}\b(hand|hands|grip|grips|holding|arm|arms)\b",
            low,
        ))
        if not has_rival_hand:
            add(8, WARN, "双人对峙/交锋场景中未明确指定对手/客体的双手位置",
                "严格执行四手全清点（Quad-Lock），双方 4 只手必须全部给出明确解剖安置，防止多臂与连体畸变")

        has_no_wings_rival = bool(re.search(r"\b(without wings|no wings|wingless|possesses no wings)\b", low))
        if has_wings and not has_no_wings_rival:
            add(8, WARN, "主体具备羽翼但对手描写未显式包含排他性否定（without wings）",
                "对手需显式声明 without wings，切断主体的羽翼先验向对手串色渗透")

    # 8c: 持物必锁具体抓握部位
    grip_props = ("umbrella", "parasol", "sword", "katana", "broom", "lantern", "suitcase", "shopping bag", "handbag")
    grip_parts = ("handle", "grip", "hilt", "shaft", "strap", "pole", "rod", "stem", "loops", "loop")
    for idx, it in enumerate(draft.get("items") or []):
        if it.get("label") != "character":
            continue
        cl = (it.get("caption") or "").lower()
        for pr in grip_props:
            if pr in cl and any(v in cl for v in ("hold", "tilt", "carr", "grip", "swing", "brandish", "lift")):
                if not any(gp in cl for gp in grip_parts):
                    add(
                        8,
                        WARN,
                        'item %d 人物持有 "%s" 但未写明具体抓握部件（handle/grip/strap/hilt），极易画出“手按伞布、伞柄悬空”穿模'
                        % (idx, pr),
                        "显式写死手抓在哪个实体部位（如 gripping the curved umbrella handle / fingers looped through the bag strap）",
                    )
                    break

    # 8d: 多人同框慎用笼统 both hands（多格漫画跨格同角色豁免）
    char_its = [(i, it) for i, it in enumerate(draft.get("items") or []) if it.get("label") == "character"]
    if len(char_its) >= 2 and not is_manga:
        for idx, it in char_its:
            cl = (it.get("caption") or "").lower()
            if "both hands" in cl and not (("left hand" in cl or "left arm" in cl) and ("right hand" in cl or "right arm" in cl)):
                if any(w in cl for w in ("tug", "yank", "pull", "grab", "controller", "rope", "shared", "sleeve", "oversized")):
                    add(
                        8,
                        WARN,
                        'item %d 多人互动/宽袖角色笼统写了 "both hands" 却未分别指定左右手落点，极易缺手或双袖吞手' % idx,
                        "分别写清 right hand 与 left hand 的不同空间位置（如一只手抓道具、另一只手向后平衡或撑膝）",
                    )


# ---------- 关 9 美学质感、跨稿冷却与重度介质锁词 ----------
def gate9_aesthetics_and_medium(txt, draft, intents, is_pin, add):
    """关 9：烂大街模板检查、跨稿冷却，以及重度介质破坏时角色 items 质感锁词防偷懒缩水。"""
    cliche_scenes = (
        "stained glass window", "cherry blossom petals falling", "sakura petals falling",
        "glowing red lanterns in rain", "leaning on seaside railing",
        "train passing by the sea", "sunbeams through cathedral",
    )
    hit_cliche = [c for c in cliche_scenes if c in txt]
    if hit_cliche:
        add(9, WARN, "命中高频 AI 烂大街风景模板词（%s）" % ", ".join(hit_cliche),
            "改用真实生活钩子或强几何结构")

    # 9b. 实战门禁：summary 含重度介质破坏时，按介质分桶检查角色 items 对应质感锁词（防衣物 print/matte 绕过；混合介质拼贴豁免）
    sum_obj_9b = draft.get("summary") or {}
    sum_low = (sum_obj_9b.get("caption") or "").lower()
    is_mixed_collage = (
        sum_obj_9b.get("canvas") == "collage"
        or any(k in sum_low for k in ("mixed media", "mixed-media", "zine collage", "photo collage", "cutout collage"))
    )
    active_buckets = []
    for bucket_name, (sum_cues, char_locks) in HEAVY_MEDIUM_BUCKETS.items():
        hits = [
            cue for cue in sum_cues
            if re.search(r"(?<![a-z0-9])" + re.escape(cue) + r"(?![a-z0-9])", sum_low)
        ]
        if hits:
            active_buckets.append((bucket_name, hits, char_locks))

    if active_buckets and not is_mixed_collage:
        for idx, it in enumerate(draft.get("items") or []):
            if it.get("label") != "character":
                continue
            cap_low = (it.get("caption") or "").lower()
            for bucket_name, hits, char_locks in active_buckets:
                if not any(
                    re.search(r"(?<![a-z0-9])" + re.escape(lock) + r"(?![a-z0-9])", cap_low)
                    for lock in char_locks
                ):
                    add(
                        9,
                        WARN,
                        "summary 含重度介质破坏 [%s]（%s），但 items[%d] 角色描写漏写同桶真实质感锁词，人物极易退化为光滑现代赛璐璐"
                        % (bucket_name, ", ".join(hits[:3]), idx),
                        "在 items[%d].caption 中显式补写匹配 [%s] 的介质破坏锚点词（示例：%s）"
                        % (idx, bucket_name, " / ".join(char_locks[:4])),
                    )

    # 9c. 跨稿冷却（--fix / --intent manga|storyboard 豁免；异常显式 WARN，绝不静默吞错）
    is_manga = bool(set(intents) & {"manga", "storyboard"})
    if "fix" not in intents and not is_manga:
        try:
            try:
                from . import diversity as _div
            except ImportError:
                _script_dir = os.path.dirname(os.path.abspath(__file__))
                if _script_dir not in sys.path:
                    sys.path.insert(0, _script_dir)
                import diversity as _div  # type: ignore[no-redef]
            for wmsg, wfix in _div.check_against_history(
                draft, name=os.path.basename(draft.get("_source_path", ""))
            ):
                if is_pin and any(k in wmsg for k in ("竖图", "竖构图", "竖幅", "portrait")):
                    continue
                add(9, WARN, wmsg, wfix)
        except Exception as exc:
            add(
                9,
                WARN,
                "跨稿冷却检查异常跳过（%s: %s）" % (type(exc).__name__, str(exc)[:120]),
                "检查 scripts/diversity.py 与历史账本 ~/.prompt_craft_history.json 是否可读",
            )


# ---------- 关 10 平面排版 ----------
def gate10_layout_typography(draft, add):
    """关 10：平面排版与解剖硬拦截（窄竖框断词 / 模糊双臂防三手 / 拼贴过拆 / 公式化居中海报）。"""
    items = draft.get("items") or []
    try:
        W = float(draft.get("width") or 1024)
        H = float(draft.get("height") or 1024)
    except (TypeError, ValueError):
        W, H = 1024.0, 1024.0
    n_items = len(items)
    if n_items > 110:
        add(10, WARN, "items 总数 %d，已过 110 的硬上限（甜点区 80–95）" % n_items,
            "同一视觉原子（人物+翅膀、单支完整箭头、完整弹窗）合回单框，先降到 95 框以内再看还缺什么")
    elif n_items > 95:
        add(10, WARN, "items 总数 %d，出了 80–95 的甜点区（110 是硬上限，过了必然拆坏原子图形）" % n_items,
            "同一视觉原子（人物+翅膀、单支完整箭头、完整弹窗）合回单框，降到 95 框以内")

    text_items = [it for it in items if it.get("label") == "text"]
    char_items = [it for it in items if it.get("label") == "character"]
    has_top_bar = False
    has_bot_bar = False

    full_txt_g10 = all_text(draft)
    micro_hits = sorted(set(m.group(0).strip().lower() for m in RE_PLACEHOLDER_MICROTEXT.finditer(full_txt_g10)))
    if micro_hits:
        add(
            10,
            FAIL,
            "检测到无文案占位微字禁词（%s），扩散模型极易生成乱码假字" % " / ".join(micro_hits[:4]),
            '删掉无文案占位微字描写；需要渲染的文字必须用独立 label="text" 框并给出明确 text 字面内容',
        )
    if re.search(r"\bjapanese\s+(?:film|movie|cinema)\s+poster\b", full_txt_g10, re.I):
        has_explicit_credits = any(
            re.search(r"\b(?:credits?|billing|cast|staff|director|starring)\b", (it.get("caption") or "").lower())
            for it in text_items
        )
        if not has_explicit_credits:
            add(
                10,
                WARN,
                '命中 "japanese film/movie poster" 强先验，易在顶部/底部自动生成乱码假演职员表（phantom credits）',
                "改为具体实拍场景 + 顶部素净纸面/天空容器，并用单引号显式写主标加 leaving the rest of the paper bare",
            )
    garble_hits = sorted(set(
        m.group(0).strip().lower()
        for m in re.finditer(r"\b(?:spiked\s+lettering|photocopied\s+stub|photocopied\s+scrap)\b", full_txt_g10, re.I)
    ))
    if garble_hits:
        add(
            10,
            WARN,
            "出现高乱码风险字体/纸媒词（%s），易导致笔画粘连、尖刺化或糊字" % " / ".join(garble_hits),
            "改用边缘干净的平面字体锚点（如 bold flat geometric sans-serif ink / blank torn matte paper strip）",
        )
    if text_items and re.search(r"(?<![a-z])newsprint(?![a-z])", full_txt_g10, re.I):
        add(
            10,
            WARN,
            "含文字框的草稿使用了 newsprint 介质，低对比纸纹与网点易吞噬小字边缘",
            "改用 raw grey fibrous kraft board 或对主标声明 crisp high-contrast ink",
        )

    for idx, it in enumerate(items):
        lbl = it.get("label")
        cap = it.get("caption") or ""
        low = cap.lower()
        bb = it.get("bbox") or []
        raw_t = it.get("text") if isinstance(it.get("text"), str) else ""
        # 弯双引号已由关 1 硬语法防炸线统一 FAIL 拦截，此处不再重复报 WARN
        if lbl == "text" and len(bb) == 4:
            bw = max(1.0, abs(bb[2] - bb[0]))
            bh = max(1.0, abs(bb[3] - bb[1]))
            tstr = raw_t.strip()
            if not tstr:
                add(10, FAIL, 'item %d 标记为 label="text" 但缺少 "text" 字段，极易漏字或产出乱码' % idx,
                    '在 item 中补上准确的 "text": "..." 字段（只填需要被渲染出来的字面内容）', hard=True)
            if sum(c.isascii() and c.isalpha() for c in tstr) >= 4 and (bh / bw > 1.6):
                if not any(k in low for k in ("rotated 90", "sideways", "vertical", "running along")):
                    add(10, WARN, 'item %d 英文词/短语 "%s" 塞入窄竖框（高宽比 %.1f），极易断词吞字母（如 AUT/MN）' % (idx, tstr, bh / bw),
                        "英文主标改用横向框或明确写 rotated 90-degree vertical；窄竖框留给短词或中文大字")
            is_poster_ctx = "poster" in ((draft.get("summary") or {}).get("caption") or "").lower()
            if is_poster_ctx and len(tstr.split()) >= 4 and len(tstr) >= 20:
                if not any(k in low for k in ("two lines", "two-line", "three lines", "stacked", "split into")):
                    add(10, WARN, 'item %d 海报标题框包含 %d 个词（"%s"），单框过长易掉字或拼错' % (idx, len(tstr.split()), tstr[:40]),
                        "将多词长标题拆为 2 个独立 text 框（主标+副标），或显式声明 stacked on two lines")
            cy = (bb[1] + bb[3]) / 2.0 / H
            if cy < 0.22 and bw / W > 0.45:
                has_top_bar = True
            if cy > 0.80 and bw / W > 0.45:
                has_bot_bar = True
            has_cheesy_shadow = any(k in low for k in ("drop shadow", "offset shadow", "colored shadow", "neon glow outline"))
            has_block_sans = any(k in low for k in ("bold condensed", "bold sans-serif", "blocky", "impact", "comic-editorial"))
            is_diegetic_sign = any(k in low for k in (
                "neon sign", "sticker", "tape", "label", "stencil", "painted on", "handwritten on",
                "storefront", "plaque", "billboard", "patch", "badge", "decal", "stamp",
                "signboard", "wooden sign", "shop sign", "entrance gate", "archway",
                "sculpted", "carved", "hanging banner", "noren",
            ))
            if has_cheesy_shadow and has_block_sans and not is_diegetic_sign:
                add(10, WARN, "item %d 文字使用了「粗无衬线 + 彩色硬投影」浮空标题，极易出成廉价封面字" % idx,
                    "改用无阴影的粗体几何无衬线/版画体大字、场景原生材质字（Diegetic），或直接去字")
            # v11.0 实战红线：镂空/切窗大字 <= 5 非空字符
            is_stencil_cutout = bool(re.search(r"\b(?:stencil|cut-?out|peephole|hollow\s+letter|window\s+letter)\b", low))
            non_space_chars = len(re.sub(r"\s+", "", tstr))
            if is_stencil_cutout and non_space_chars > 5:
                add(
                    10,
                    WARN,
                    'item %d 镂空/切窗大字（"%s"）含 %d 个非空字符（超过 5 字符红线），易发生漏字或笔画塌陷'
                    % (idx, tstr[:24], non_space_chars),
                    "镂空大字严格控制在 ≤5 个非空字符（如 LINE 4 / NOIR / 04），或改为纯实心油墨印刷大字",
                )
            # v11.0 实战红线：拱形/弯曲/波浪大字必须锁定平涂二维油墨材质，防漂移为 3D 金属立体字
            is_warped_type = bool(re.search(r"\b(?:arch(?:ed|ing)?|curved|warped|bent\s+text|wave\s+text|arc(?:ed)?)\b", low))
            has_flat_ink_lock = bool(re.search(
                r"\b(?:flat\s+2d|flat\s+ink|flat\s+vector|flat\s+matte\s+ink|screen-?print(?:ed)?|risograph|"
                r"printed\s+ink|unlit\s+ink|2d\s+ink|matte\s+flat|silkscreen)\b",
                low,
            ))
            is_physical_3d_sign = any(k in low for k in (
                "neon sign", "storefront", "plaque", "billboard", "signboard",
                "wooden sign", "shop sign", "entrance gate", "archway",
                "sculpted", "carved", "hanging banner", "noren",
            ))
            if is_warped_type and not has_flat_ink_lock and not is_physical_3d_sign:
                add(
                    10,
                    WARN,
                    "item %d 拱形/变形大字未锁定平涂二维油墨材质（flat 2D ink），易漂移为 3D 金属/霓虹立体字" % idx,
                    "在 caption 中显式补写正向平面油墨锁词（如 flat 2D screenprinted matte ink, crisp flat vector edges）",
                )
            # v11.0 实战红线：text 框与 character 框重叠 > 35%（非镂空/背后分层/场景内贴纸胶带小标）易遮挡或触发排斥偏移
            if not is_stencil_cutout and not is_diegetic_sign and not re.search(r"\b(?:behind|depth-interleav|underneath|obscured\s+by|cut\s+behind)\b", low):
                t_area = max(1.0, bw * bh)
                for c_idx, cit in enumerate(items):
                    if cit.get("label") != "character":
                        continue
                    cbb = cit.get("bbox") or []
                    if len(cbb) != 4:
                        continue
                    c_area = max(1.0, abs(cbb[2] - cbb[0]) * abs(cbb[3] - cbb[1]))
                    if t_area / c_area <= 0.12:
                        continue
                    ix = max(0.0, min(bb[2], cbb[2]) - max(bb[0], cbb[0]))
                    iy = max(0.0, min(bb[3], cbb[3]) - max(bb[1], cbb[1]))
                    ov_ratio = (ix * iy) / t_area
                    if ov_ratio > 0.35:
                        add(
                            10,
                            WARN,
                            "item %d 文字框与人物 item %d 重叠占比达 %.0f%%（>35%%），易遮挡主体或触发自动排斥偏移"
                            % (idx, c_idx, ov_ratio * 100.0),
                            "将文字×人物重叠压回 18%%–30%% 区间（且面部重叠 0.00%%），或显式声明文字位于人物背后（strictly behind）",
                        )
                        break
        if lbl == "character":
            has_one = bool(re.search(r"\b(?:one\s+hand|the\s+other\s+hand|other\s+arm|the\s+other\s+arm)\b", low))
            bound = (
                (("left arm" in low or "left hand" in low or "her left" in low)
                 and ("right arm" in low or "right hand" in low or "her right" in low))
                or ("viewer's left" in low and "viewer's right" in low)
            )
            if has_one and not bound:
                add(10, WARN, "item %d 人物双臂只写了 one hand / the other，未绑定左右肩路径，极易在胸口多长第三只手" % idx,
                    "显式写死 right arm (viewer's left) 与 left arm (viewer's right) 各自的屈肘与手部落点")

    is_collage_canvas = (draft.get("summary") or {}).get("canvas") == "collage"
    if not is_collage_canvas and len(text_items) >= 3 and len(char_items) == 1 and has_top_bar and has_bot_bar:
        bb = char_items[0].get("bbox") or []
        if len(bb) == 4:
            cx = (bb[0] + bb[2]) / 2.0 / W
            if 0.44 <= cx <= 0.56:
                add(10, WARN, "海报骨架疑似公式化（人物中心 X=%.2f 正居中 + 顶横标 + 底横标）" % cx,
                    "如非刻意居中，可切换「反公式化五骨」：三分之一偏置大字柱 / 边缘大裁切 / 35°对角线 / 小主体×巨排版 / 左下移位标题")


# ---------- 关 13 排毒与空间拓扑 ----------
def gate13_detox_topology(txt, draft, intents, add):
    """关 13：首轮否定词投毒、跨物比喻污染、隐形桌沿、玻璃入侵、双道具焊死、元话语注释、栏杆穿模、双翼、倒影。"""
    is_fix = "fix" in intents
    low = txt.lower()

    if not is_fix:
        neg_hits = re.findall(
            r"\b(?:zero|no|without)\s+(?:[a-z0-9-]+\s+){0,2}"
            r"(?:desk|table|tabletop|table\s+edges?|machine|scanner|cel-?shading|airbrush(?:ed|ing)?|peach\s+skin|filmstrips?|perforations?|sprocket\s+holes?|halo)\b",
            low,
        )
        if neg_hits:
            uniq = sorted(set(h.strip() for h in neg_hits))[:4]
            add(13, FAIL,
                "首轮起草出现否定词投毒（%s），扩散模型读到实体词会反向画出来" % " / ".join(uniq),
                "删掉整句否定词，改用正向材质/空间描写；仅在返修轮确认已长出幻觉时加 --fix 放行")

    meta_hits = re.findall(
        r"\b(?:curls?|twists?|peels?|flows?|shaped|floating|drifting)\s+(?:[a-z]+\s+){0,3}like\s+"
        r"(?:giant\s+|fluttering\s+|cinema\s+|twisting\s+){0,3}(?:filmstrips?|movie\s+film|celluloid|ribbons?\s+of\s+film)\b",
        low,
    )
    if meta_hits:
        add(13, FAIL,
            '出现跨物比喻词污染（"%s"），模型会直接画出比喻物而非本体' % meta_hits[0].strip(),
            "删掉 like + 异物比喻，直接描写本体自身的几何形变与现实锚点")

    is_manga = bool(set(intents) & {"manga", "storyboard"})
    W = float(draft.get("width") or 0)
    H = float(draft.get("height") or 0)
    if W > 0 and H > 0 and not is_manga:
        surface_ok = (
            "table", "desk", "counter", "road", "street", "crosswalk", "floor",
            "ground", "bench", "bridge", "railing", "sidewalk", "water", "sea", "ocean", "shelf",
        )
        for idx, it in enumerate(draft.get("items") or []):
            if it.get("label") != "object":
                continue
            bb = it.get("bbox") or []
            if len(bb) != 4:
                continue
            w_ratio = (bb[2] - bb[0]) / W
            y1_ratio = bb[1] / H
            cap_low = (it.get("caption") or "").lower()
            if w_ratio > 0.65 and 0.36 <= y1_ratio <= 0.76 and not any(s in cap_low for s in surface_ok):
                add(13, WARN,
                    "item %d object 框横跨画宽 %d%% 且顶边位于 %d%% 处，未声明桌面/地面时 MOSS 极易硬画水平桌沿"
                    % (idx, int(w_ratio * 100), int(y1_ratio * 100)),
                    "若本意为悬浮/贴镜头无桌面构图，将 object 框改为侧置竖框或贴角框，避免横切下半屏")

    if re.search(r"\b(?:glass|window|storefront|pane)\b", low):
        glass_intrusion = re.findall(
            r"\b(?:taillights?|headlights?|streetcars?|passing\s+cars?|car\s+reflections?|pedestrian\s+reflections?)\b",
            low,
        )
        if glass_intrusion:
            uniq = sorted(set(glass_intrusion))[:4]
            add(13, FAIL,
                "隔玻璃/反光场景出现具象车辆或行人词（%s），模型极易把反光物直接画进室内背景" % " / ".join(uniq),
                "删掉具体车辆/尾灯/行人词，玻璃反光只写抽象光斑与雨痕（soft bokeh glints / raindrop streaks）")

    prop_pat = r"(?:coil|basin|washbasin|bowl|cup|mug|plate|spoon|skewer|bucket|bottle|teapot|kettle)"
    for idx, it in enumerate(draft.get("items") or []):
        if it.get("label") != "object":
            continue
        cap_low = (it.get("caption") or "").lower()
        if re.search(rf"\b{prop_pat}\b[^.]*\b(?:beside|next\s+to)\s+(?:a|an|the)\b[^.]*\b{prop_pat}\b", cap_low):
            add(13, FAIL,
                "item %d 单 object 框混写了两件独立小道具（易被模型上下叠焊成怪胎）" % idx,
                "严格遵守一框一物原则：拆分独立 object 框，或只保留最核心的一件前景道具")

    meta_comment_hits = re.findall(
        r"\b(?:evoking\s+a\s+sense\s+of|creating\s+(?:a\s+mood|an\s+atmosphere|a\s+sense)\s+of|"
        r"conveying\s+(?:a\s+feeling|a\s+sense)\s+of|which\s+makes\s+the\s+(?:picture|image|scene)\s+feel|"
        r"this\s+is\s+(?:the\s+)?evidence\s+that|telling\s+the\s+story\s+of|symbolizing\s+(?:her|his|their|the)|"
        r"reminding\s+the\s+viewer|to\s+emphasize\s+the)\b",
        low,
    )
    if meta_comment_hits:
        uniq = sorted(set(h.strip() for h in meta_comment_hits))[:3]
        add(13, WARN,
            '提示词混入解释性元话语注释（"%s"），模型读不懂抽象解释，只会白占权重' % " / ".join(uniq),
            "删掉解释句，直接改写成可验证的几何/物理事实（如空间占比、光路衰减、未完成动作或残留痕迹）")

    char_items = [(i, it) for i, it in enumerate(draft.get("items") or []) if it.get("label") == "character"]
    obj_items = [(i, it) for i, it in enumerate(draft.get("items") or []) if it.get("label") == "object"]
    bar_cues = ("railing", "guardrail", "barrier", "handrail", "fence", "crossbar", "barricade")
    clearance_cues = (
        "behind her", "behind his", "in front of", "raised upright", "raised vertical",
        "leans over", "leaning over", "resting on", "clear of", "below her waist",
        "at her knees", "standing behind", "standing in front", "behind the railing",
        "in front of the railing", "parallel behind", "strictly behind",
    )
    for ci, cit in char_items:
        cbb = cit.get("bbox") or []
        ccap = (cit.get("caption") or "").lower()
        for oi, oit in obj_items:
            obb = oit.get("bbox") or []
            if W > 0 and H > 0 and len(obb) == 4 and (obb[2] - obb[0]) >= W * 0.92 and (obb[3] - obb[1]) >= H * 0.92:
                continue
            ocap = (oit.get("caption") or "").lower()
            if any(b in ocap for b in bar_cues) and _metrics.bbox_overlap(cbb, obb):
                combo = ccap + " " + ocap
                if not any(cl in combo for cl in clearance_cues):
                    add(13, WARN,
                        "item %d（栏杆/护栏）与人物 item %d BBox 重叠但未声明前后遮挡关系，极易横穿躯干穿模" % (oi, ci),
                        "明确写死栏杆在人物背后（strictly behind her）、抬起避让（raised upright）或手部搭靠的前后景深层级")

    for ci, cit in char_items:
        ccap = (cit.get("caption") or "").lower()
        if re.search(r"\b(feathered\s+wings?|angel\s+wings?|black\s+wings?|white\s+wings?|demon\s+wings?)\b", ccap):
            has_bilateral = any(k in ccap for k in (
                "both left and right", "both her left", "both his left", "both wings",
                "pair of", "twin wings", "left wing and right wing", "tucked behind", "partially hidden",
            ))
            if not has_bilateral:
                add(13, WARN,
                    "item %d 人物含羽翼但未锁定双翼同时入画，模型极易漏画一侧翅膀" % ci,
                    "显式写明 both left and right wings fully visible（或交代一侧被何物遮挡）")

    refl_cues = ("mirror", "puddle reflection", "reflective puddle", "water reflection")
    self_refl_cues = (
        "reflected", "reflection of her", "reflection of his", "her back", "ponytail",
        "silhouette", "halo", "boots", "shoes", "red reflection", "inverted", "mirroring her",
    )
    if char_items:
        for oi, oit in obj_items:
            ocap = (oit.get("caption") or "").lower()
            if any(r in ocap for r in refl_cues) and not any(sr in ocap for sr in self_refl_cues):
                add(13, WARN,
                    "item %d 包含镜面/水洼倒影但未描写角色本人的倒影内容，模型极易画成空镜/无倒影" % oi,
                    "在倒影框中显式写出角色被反射的背影、发型、光环或鞋底倒影")


# ---------- 关 14 --swap 3D 反推硬门禁 ----------
def gate14_swap(draft, frustum_path, add, intents=()):
    """关 14：--swap 3D 反推硬门禁（全部 FAIL，不可绕过）。"""
    items = draft.get("items")
    if not isinstance(items, list) or len(items) == 0:
        add(14, FAIL, "--swap 模式禁止纯 caption 或空 items 草稿",
            "必须使用带非空 items 的官方 MOSS Layout JSON（含 character/object 绝对 xyxy 框）")
        return
    char_items = [(i, it) for i, it in enumerate(items) if it.get("label") == "character"]
    if not char_items:
        add(14, FAIL, "--swap 模式 items 中缺少 character 框",
            '至少声明 1 个 label="character" 的人物项并绑定 3D 骨架 BBox')

    # 14d: 零转义双引号检查
    def _check_no_dquote(val, loc):
        if isinstance(val, str) and ('"' in val or '\\"' in val):
            add(14, FAIL, '%s 包含内嵌双引号（编译后将产生转义符 \\" 导致 ComfyUI 解析截断）' % loc,
                "改用单引号 ' 或去掉内嵌双引号，确保零转义双引号")
        elif isinstance(val, list):
            for k, v in enumerate(val):
                _check_no_dquote(v, "%s[%d]" % (loc, k))

    _check_no_dquote((draft.get("summary") or {}).get("caption", ""), "summary.caption")
    _check_no_dquote((draft.get("summary") or {}).get("meta", []), "summary.meta")
    for idx, it in enumerate(items):
        _check_no_dquote(it.get("caption", ""), "items[%d].caption" % idx)
        _check_no_dquote(it.get("text", ""), "items[%d].text" % idx)
        _check_no_dquote(it.get("tags", []), "items[%d].tags" % idx)

    # 14a: 3D 视锥预演证明 + 骨架 BBox IoU 绑定（2D 拼贴/多格且 <3 人未传 frustum 时豁免，避免凑假火柴人）
    _is_2d_swap_exempt = (
        frustum_path is None
        and ((draft.get("summary") or {}).get("canvas") in ("collage", "multi_panel"))
        and len(char_items) < 3
    )
    if not _is_2d_swap_exempt:
        fres = _metrics.validate_frustum_json(frustum_path, draft, check_char_iou=True)
        for msg, fix in fres["errors"]:
            add(14, FAIL, msg, fix)

    # 14b & 14c: 比例锚点 + BBox 宽高比 + 朝向/左右手/支撑面三锚点
    H = float(draft.get("height") or 1)
    re_prop = re.compile(
        r"\b(\d+(?:\.\d+)?\s*[-–]?\s*heads?\b|chibi|petite|slender|slim|tall|lanky|foreshortened|"
        r"average\s+proportions?|natural\s+proportions?|well-?proportioned|curvy|athletic)\b",
        re.I,
    )
    re_lying = _RE_LYING
    re_seated_or_crop = _RE_SEATED_OR_CROP
    re_wide_exempt = _RE_WIDE_EXEMPT
    re_orient = re.compile(
        r"\b(facing\s+(?:viewer'?s\s+)?(?:left|right|forward|camera|away|front|back|the\s+left|the\s+right)|"
        r"(?:left|right|side|strict|left-facing|right-facing)\s+profile|in\s+profile|"
        r"three-?quarter\s+(?:view|turn|angle|front|back)|3/4\s+(?:view|turn)|"
        r"(?:back|rear)\s+view|seen\s+from\s+behind|upside-?down|"
        r"turned\s+(?:to\s+the\s+)?(?:left|right|away|toward)|"
        r"looking\s+(?:to\s+the\s+)?(?:left|right|straight\s+ahead|toward\s+the\s+camera|over\s+(?:her|his)\s+shoulder|upward|downward))\b",
        re.I,
    )
    re_arms_cropped = re.compile(
        r"\b(head-?and-?shoulders\s+only|cropped\s+at\s+(?:the\s+)?shoulders?|arms?\s+(?:out\s+of\s+frame|hidden|occluded)|legs\s+sticking\s+up)\b",
        re.I,
    )
    _limb_noun = r"(?:hand|arm|wrist|fingers?|palm|forearm|elbow|shoulder)"
    _limb_mod = r"(?:(?:near|far|front|back|rear|extended|raised|lowered|bent|trailing|leading|upper|lower|free|supporting)\s+)?"
    re_left_limb = re.compile(
        rf"\b(?:"
        rf"left\s+{_limb_noun}"
        rf"|(?:her|his)\s+left\s+side"
        rf"|viewer'?s\s+left(?:\s+side)?(?:[^.;\n]{{0,40}}\b{_limb_mod}{_limb_noun})"
        rf"|{_limb_mod}{_limb_noun}(?:[^.;\n]{{0,40}}\bviewer'?s\s+left)"
        rf")\b",
        re.I,
    )
    re_right_limb = re.compile(
        rf"\b(?:"
        rf"right\s+{_limb_noun}"
        rf"|(?:her|his)\s+right\s+side"
        rf"|viewer'?s\s+right(?:\s+side)?(?:[^.;\n]{{0,40}}\b{_limb_mod}{_limb_noun})"
        rf"|{_limb_mod}{_limb_noun}(?:[^.;\n]{{0,40}}\bviewer'?s\s+right)"
        rf")\b",
        re.I,
    )
    re_ground = re.compile(
        r"\b((?:feet|foot|boots?|shoes?|sandals?|sneakers?|heels?|soles?|toes?)\s+(?:planted|resting|standing|flat|firmly|on|against|stepping)|"
        r"(?:standing|seated|sitting|kneeling|crouching|squatting|lying|perched|balanced)\s+(?:on|atop|against|in|upright\s+in|upright\s+on)|"
        r"leaning\s+(?:against|on)|stepping\s+(?:on|onto)|supported\s+by|"
        r"dry\s+(?:ground|stone|bank|boardwalk|walkway|floor|pavement|deck|pier|bridge|grassy))\b",
        re.I,
    )
    re_crop_or_air = re.compile(
        r"\b(cropped\s+at\s+(?:the\s+)?(?:waist|hips?|thighs?|knees?|chest|bust|shoulders?)|"
        r"waist-?up|chest-?up|bust\s+shot|head-?and-?shoulders|upper\s+body\s+only|"
        r"mid-?air|airborne|leaping\s+off|jumping\s+off|selfie)\b",
        re.I,
    )

    for idx, it in char_items:
        cap = (it.get("caption") or "").strip()
        bb = it.get("bbox") or []
        if not re_prop.search(cap):
            add(14, FAIL, "items[%d] 缺少显式头身比/体型比例锚点（易被压扁成大头娃）" % idx,
                "补写比例声明（常规平视用 slender teenage proportions / petite 5-head proportions；强广角/鱼眼/极端俯仰改用 slender foreshortened teenage figure，禁写死 N-head）")
        if len(bb) == 4 and bb[2] > bb[0] and bb[3] > bb[1]:
            bw, bh = float(bb[2] - bb[0]), float(bb[3] - bb[1])
            ar = bw / bh
            is_chibi = bool(re.search(r"\bchibi\b", cap, re.I))
            if is_chibi and ar < 0.35:
                add(14, FAIL, "items[%d] 写为 chibi 但 BBox 过细长（w/h=%.2f < 0.35）" % (idx, ar),
                    "核对 3D 骨架比例或移除 chibi")
            elif not is_chibi and not re_lying.search(cap):
                if re_seated_or_crop.search(cap):
                    if ar > 1.40:
                        add(14, FAIL, "items[%d] 坐姿/蹲姿/半身人物 BBox 过宽（w/h=%.2f > 1.40），易横向压扁" % (idx, ar),
                            "收窄人物框宽并由 3D 骨架重新投影")
                elif (bh / H) >= 0.40:
                    max_ar = 1.10 if re_wide_exempt.search(cap) else 0.78
                    if ar > max_ar:
                        add(14, FAIL,
                            "items[%d] 站姿全身人物 BBox 宽高比异常偏胖（w/h=%.2f > %.2f），极易把人物压扁" % (idx, ar, max_ar),
                            "对照 3D 预演收窄人物 BBox 宽度，并将荷叶/雨伞等大道具拆为独立 object 框")
        if not re_orient.search(cap):
            add(14, FAIL, "items[%d] 缺少显式朝向锚点（易左右反转或误画低头）" % idx,
                "补写明确朝向（如 strict left-facing side profile / three-quarter view facing right / back view）")
        if not re_arms_cropped.search(cap):
            if not (re_left_limb.search(cap) and re_right_limb.search(cap)):
                add(14, FAIL, "items[%d] 未同时明确 left/right 双手或双臂归属（易画成怪爪或拧手）" % idx,
                    "分别写清 left hand/arm 与 right hand/arm 的具体姿态与依托物，禁含糊带过")
        if not (re_ground.search(cap) or re_crop_or_air.search(cap)):
            add(14, FAIL, "items[%d] 缺少脚底/身体物理接触面锚点（易脚踩进水里或悬空）" % idx,
                "写明落地/承托介质（如 boots planted squarely on the grassy dirt border），半身则写明 cropped at waist/thighs")

    # 14e: 强透视反推防写平双警报（固定 N-head 反杀畸变 + 裸广角/鱼眼焦段缺可见几何形变）
    full_swap_txt = " ".join(
        [(draft.get("summary") or {}).get("caption", "")]
        + [(it.get("caption") or "") for it in items]
    )
    has_strong_persp = bool(re.search(
        r"\b(?:fisheye|worm'?s[- ]eye|extreme\s+(?:close-?up\s+)?(?:overhead|high[- ]angle|low[- ]angle)|"
        r"steep\s+(?:high|low)[- ]angle|upward[- ]tilted|looking\s+steeply\s+(?:down|up)|"
        r"(?:8|10|12|14)\s*mm)\b",
        full_swap_txt,
        re.I,
    ))
    if has_strong_persp:
        for idx, it in char_items:
            cap = (it.get("caption") or "").strip()
            if re.search(r"\b\d+(?:\.\d+)?\s*[-–]?\s*heads?\b", cap, re.I):
                add(
                    14,
                    WARN,
                    "items[%d] 在强广角/鱼眼/极端俯仰透视下写死了固定 N-head 头身比，极易把近大远小矫正回平视立绘" % idx,
                    "将 N-head 替换为 slender foreshortened teenage figure，保留镜头近大远小张力",
                )
    has_wide_lens_cue = bool(re.search(
        r"\b(?:fisheye|ultra[- ]wide|worm'?s[- ]eye|(?:8|10|12|14|16|18|20|24)\s*mm)\b",
        full_swap_txt,
        re.I,
    ))
    has_visible_geom = bool(re.search(
        r"\b(?:barrel\s+(?:distortion|curv\w*)|curv(?:ing|ed)\s+(?:wall|building|arc|line|paving|tactile|sky|facade|storefront|inward)|"
        r"inward[- ]?curv\w*|bow(?:ing|ed)|converg(?:ing|ence|e)|foreshorten(?:ing|ed)|"
        r"shrink(?:ing|s)?\s+(?:sharply|downward|toward|smaller)|taper(?:ing|s)?\s+(?:sharply|smaller|downward)|"
        r"loom(?:ing|s)?\s+(?:huge|large|close|prominently)|leaning\s+(?:sharply\s+|violently\s+)?inward|"
        r"tilting\s+(?:sharply\s+)?inward|plung(?:ing|es?)|stretching\s+upward|top[- ]heavy|bottom[- ]heavy|inward\s+arcs?)\b",
        full_swap_txt,
        re.I,
    ))
    if has_wide_lens_cue and not has_visible_geom:
        add(
            14,
            WARN,
            "草稿仅写了广角/鱼眼焦段或镜头标签，缺少可见几何形变描写，MOSS 极易退回平视 35mm 构图",
            "补写画面里看得见的几何形变（如建筑竖线向天心斜倒汇聚、桶形弧弯、前景大头/巨手逼近镜头、远端腿脚急剧收缩）",
        )


    # 14f: 反推一次一遍过 4 项结构质检（多人合框 / --swap 画风劫持 / 逆光弱光环 / 明暗截止线与前景手切入方向）
    for idx, it in char_items:
        cap = (it.get("caption") or "").strip()
        if RE_MULTI_CHAR_IN_ONE_BBOX.search(cap):
            add(
                14,
                WARN,
                "items[%d] 疑似将 ≥3 名不同角色塞进单个 character BBox，极易触发多人克隆复制" % idx,
                "为每位角色建立独立 character BBox（或将远景路人拆为独立 object 背景框）",
            )
    sum_obj = draft.get("summary") or {}
    sum_cap = (sum_obj.get("caption") or "")
    keep_style = "keep_style" in set(intents or ())
    if not keep_style:
        style_hits = []
        cleaned_sum = RE_STYLE_HIJACK_EXEMPT_SPAN.sub(" ", sum_cap)
        m_sum = RE_STYLE_HIJACK_SWAP.search(cleaned_sum)
        if m_sum:
            style_hits.append(("summary.caption", m_sum.group(0)))
        meta_val = sum_obj.get("meta")
        if isinstance(meta_val, list):
            meta_txt = " ; ".join(str(x) for x in meta_val if x is not None)
        elif isinstance(meta_val, str):
            meta_txt = meta_val
        else:
            meta_txt = ""
        if meta_txt:
            cleaned_meta = RE_STYLE_HIJACK_EXEMPT_SPAN.sub(" ", meta_txt)
            m_meta = RE_STYLE_HIJACK_SWAP.search(cleaned_meta)
            if m_meta:
                style_hits.append(("summary.meta", m_meta.group(0)))
        for idx, it in enumerate(draft.get("items") or []):
            ic = (it.get("caption") or "")
            if not ic:
                continue
            cleaned_ic = RE_STYLE_HIJACK_EXEMPT_SPAN.sub(" ", ic)
            m_ic = RE_STYLE_HIJACK_SWAP.search(cleaned_ic)
            if m_ic:
                style_hits.append(("items[%d].caption" % idx, m_ic.group(0)))
        if style_hits:
            loc_str = ", ".join("%s=%r" % (loc, tok) for loc, tok in style_hits[:4])
            add(
                14,
                FAIL,
                "--swap 默认 100%% 零画风污染（Style-Free），但检测到画风/媒介/摄影/插画劫持词：%s" % loc_str,
                "删除全部画风、摄影、胶片颗粒、插画、赛璐璐、笔触与线稿词，将画风完全交由本地底模与 LoRA 决定；若确需复刻原图风格请显式传 --intent keep_style",
            )
    if RE_BACKLIGHT_WORDS.search(full_swap_txt) and RE_WEAK_HALO_MOD.search(full_swap_txt):
        add(
            14,
            WARN,
            "强逆光/过曝天空下对光环使用了 subtle/faint 等弱词，发光边缘极易被逆光直接洗没",
            "将 subtle/faint 替换为显性高对比发光边缘或清晰空气间隙描述（floating cleanly above the crown with clear air gap）",
        )
    canvas_val = ((draft.get("summary") or {}).get("canvas") or "").strip().lower()
    is_collage_canvas = canvas_val in ("collage", "multi_panel")
    has_dir_light = bool(re.search(r"(?i)\b(?:dramatic\s+lighting|strong\s+backlight|harsh\s+sunlight|dappled\s+shadows?)\b", sum_cap))
    has_macro_cue = bool(re.search(r"(?i)\b(?:close-?up|macro)\b", sum_cap))
    if has_dir_light or (has_macro_cue and not is_collage_canvas):
        if not RE_LIGHT_CUTOFF.search(full_swap_txt):
            add(
                14,
                WARN,
                "--swap 近景/强光草稿缺少明确的明暗截止线或冲光透洗锚点，脸部易被自动补成均匀正面光贴纸",
                "在 character/object 框内直写明暗分界落点（如 shadow cutoff across brow, cheek, and jaw / crisp rim light）",
            )
    if re.search(r"(?i)\b(?:foreground|close-?up|pov)\b[^.\n]{0,60}\b(?:hand|hands|wrist|fingers)\b", full_swap_txt):
        if not RE_FG_HAND_DIR.search(full_swap_txt):
            add(
                14,
                WARN,
                "近景/POV 前景手部缺少画边切入方向与截断边界（如 entering from the bottom-center edge），易多长手臂或悬浮",
                "补写手腕/指尖切入边缘与截断边界（entering from the bottom/top edge, wrists cropped flush at frame border）",
            )


def _check_hard_string_syntax(val, loc, add, *, allow_lf: bool = False):
    """硬语法防炸线：递归检查字符串内不得含双引号 \" 或非法换行符/行段分隔符；items[].text 按 MOSS 官方规范放行 \\n（JSON 序列化为 \\\\n）。"""
    if isinstance(val, str):
        bad_lb = any(ch in val for ch in (TEXT_FORBIDDEN_LINEBREAKS if allow_lf else FORBIDDEN_LINEBREAKS))
        if bad_lb:
            add(
                1,
                FAIL,
                "%s 包含非法换行符或行段分隔符（%s），会破坏 ComfyUI 单行解析"
                % (loc, "\\r/\\u2028/\\u2029" if allow_lf else "\\n/\\r/\\u2028/\\u2029"),
                "移除非法换行符或行段分隔符（仅 items[].text 允许用 JSON \\n 表达预期换行）",
                hard=True,
            )
        if '"' in val or "\u201c" in val or "\u201d" in val:
            add(
                1,
                FAIL,
                '%s 包含双引号或弯双引号（" / “ / ”），易导致解析截断或乱码' % loc,
                "改用英文单引号 ' 或删除内嵌双引号/弯双引号",
                hard=True,
            )
    elif isinstance(val, dict):
        for k, v in val.items():
            if k == "_source_path":
                continue
            _check_hard_string_syntax(v, "%s.%s" % (loc, k), add, allow_lf=(allow_lf or k == "text"))
    elif isinstance(val, list):
        for idx, v in enumerate(val):
            _check_hard_string_syntax(v, "%s[%d]" % (loc, idx), add, allow_lf=allow_lf)


def lint(draft, ref=None, intents=(), mode="auto", frustum_path=None, lab: bool = False, pitfalls_path=None, record_pitfall_hits: bool = False):
    intents = set(intents or ())
    is_pin = "pin" in intents
    is_manga = bool(intents & {"manga", "storyboard"})
    res = []

    def add(gate, lvl, msg, fix="", *, hard=False):
        if lab and lvl == FAIL and not hard:
            res.append((gate, WARN, "[LAB 降级] %s" % msg, fix))
        else:
            res.append((gate, lvl, msg, fix))

    if not isinstance(draft, dict):
        add(1, FAIL, "草稿顶层必须为 JSON 对象", '最外层写成 {"caption": "..."} 或 Layout JSON', hard=True)
        return res

    eff_mode = infer_mode(draft, intents) if mode == "auto" else mode
    txt = all_text(draft).lower()
    W, H = draft.get("width"), draft.get("height")
    cap_only = ("caption" in draft) and ("items" not in draft) and ("width" not in draft) and ("height" not in draft)

    # ---------- 关 1 结构（硬语法防炸线，--lab 下绝不降级） ----------
    if cap_only:
        cap_keys = {"caption", "_source_path"}
        for k in sorted(set(draft) - cap_keys):
            add(1, FAIL, "caption 草稿里有编译器不认识的字段 %r" % k,
                '纯 caption 草稿只留 {"caption": "..."}；宽高/items/summary/title/tags 全部删掉', hard=True)
        cap_val = draft.get("caption")
        if not isinstance(cap_val, str) or not cap_val.strip():
            add(1, FAIL, "caption 为空或非字符串", "caption 必须为非空文本", hard=True)
        else:
            _check_hard_string_syntax(cap_val, "caption", add)
            wcount = len(cap_val.split())
            if wcount > 130:
                add(1, FAIL, "Light 轨纯 caption 超过 130 词上限（当前 %d 词），违反 4+1 交界红线" % wcount,
                    "精简为单行 ≤130 words 的紧凑英文自然句，去掉冗余修饰词")
            elif wcount < 35:
                add(1, WARN, "caption 只有 %d 词" % wcount,
                    "纯 caption 过短（<35 词），建议补齐主体动作、光源方向与材质载体")
            if re.search(
                r"\b(?:poster|book\s+cover|album\s+cover|magazine\s+cover|editorial\s+layout|"
                r"typograph(?:y|ic)|obi\s+strip|lettering|headline|masthead|billboard|neon\s+sign|title\s+reads?)\b|"
                r"(?<![A-Za-z])'[^']{2,40}'(?![A-Za-z])",
                cap_val,
                re.I,
            ):
                add(
                    10,
                    WARN,
                    "[Spatial Mandatory · v11.0] Light 轨纯 caption 涉及文字/海报/版式设计，建议升级为 MOSS Spatial Layout JSON",
                    '改用带 width/height（16 倍数）、summary 与独立 label="text"（含 16px 对齐 bbox）的 Spatial Layout JSON',
                )
    else:
        valid_canvas = True
        if W is None or H is None or not W or not H:
            add(1, FAIL, "缺 width/height", "草稿必须带 width/height（16 的倍数），编译器要用来换算坐标", hard=True)
            valid_canvas = False
        elif type(W) is not int or type(H) is not int or W <= 0 or H <= 0 or W % 16 or H % 16:
            add(1, FAIL, "width/height 不是正整数 16 的倍数（%r×%r）" % (W, H), "取最近的 16 倍数", hard=True)
            valid_canvas = False
        else:
            if is_pin and W > H:
                add(1, WARN,
                    "Pinterest 爆款产线（--intent pin）要求竖屏构图（1,875 样本实测 97%%-98%% 为竖幅），当前为横图 %d×%d" % (W, H),
                    "切换 32px 对齐竖屏画幅（S档 832×1248 / 896×1152，M档 960×1440，L档 1024×1536 / 1088×1440 / 832×1664）")
        if draft.get("bbox_coord_space") != "abs" or draft.get("bbox_format") != "xyxy":
            add(1, FAIL, "bbox_coord_space / bbox_format 不是 abs / xyxy",
                "草稿固定用 abs + xyxy（左上原点），编译器负责转 centralized + yxyx", hard=True)
        for k in ("children", "parent", "id", "elements"):
            if k in draft:
                add(1, FAIL, "草稿里出现编译器不接受的字段 %r" % k, "删掉它", hard=True)
        summary_obj = draft.get("summary")
        if not isinstance(summary_obj, dict) or not isinstance(summary_obj.get("caption"), str) or not summary_obj.get("caption").strip():
            add(1, FAIL, "summary.caption 为空或缺失", "summary.caption 是整体场景与风格，必须写", hard=True)
        else:
            _check_hard_string_syntax(summary_obj, "summary", add)
            if "canvas" in summary_obj:
                cv = summary_obj.get("canvas")
                if not isinstance(cv, str) or cv not in VALID_CANVAS:
                    add(1, FAIL, "summary.canvas=%r 非法" % (cv,), "只能是 single / multi_panel / collage", hard=True)
            for skey in ("meta", "palette"):
                if skey in summary_obj:
                    sval = summary_obj.get(skey)
                    if not isinstance(sval, list) or not all(isinstance(x, str) and x.strip() for x in sval):
                        add(1, FAIL, "summary.%s 必须是非空字符串数组" % skey, "改为 ['...'] 形式，或省略该可选字段", hard=True)
        raw_items = draft.get("items")
        if not isinstance(raw_items, list) or len(raw_items) == 0:
            add(1, FAIL, "items 为空或缺失", "Layout 草稿必须包含至少 1 个 item", hard=True)
        else:
            _check_hard_string_syntax(raw_items, "items", add)
            z_rank = {"bg": 0, "mid": 1, "fg": 2}
            max_z_seen = -1
            max_z_info = None
            for i, it in enumerate(raw_items):
                if not isinstance(it, dict):
                    add(1, FAIL, "item %d 不是 JSON 对象" % i, "每个 item 必须是 {...}", hard=True)
                    continue
                lbl = it.get("label")
                if lbl not in VALID_LABELS:
                    add(1, FAIL, "item %d 的 label=%r 非法" % (i, lbl), "只能是 object / character / text", hard=True)
                for ikey in ("tags", "palette"):
                    if ikey in it:
                        ival = it.get(ikey)
                        if not isinstance(ival, list) or not all(isinstance(x, str) and x.strip() for x in ival):
                            add(1, FAIL, "items[%d].%s 必须是非空字符串数组" % (i, ikey), "改为 ['...'] 形式，或省略该可选字段", hard=True)
                if "z_layer" in it:
                    zl = it.get("z_layer")
                    if not isinstance(zl, str) or zl not in VALID_Z_LAYERS:
                        add(1, FAIL, "item %d 的 z_layer=%r 非法" % (i, zl), "只能是 bg / mid / fg", hard=True)
                    else:
                        r = z_rank[zl]
                        if r < max_z_seen and max_z_info is not None:
                            add(
                                1,
                                WARN,
                                "items[%d] 的 z_layer=%r 排在 items[%d]（z_layer=%r）之后，出现景深层级逆序"
                                % (i, zl, max_z_info[0], max_z_info[1]),
                                "按由远及近顺序排列 items：bg → mid → fg",
                            )
                        elif r > max_z_seen:
                            max_z_seen = r
                            max_z_info = (i, zl)
                bb = it.get("bbox")
                if not isinstance(bb, list) or len(bb) != 4:
                    add(1, FAIL, "item %d 的 bbox 不是四个数" % i, "写成 [x_min, y_min, x_max, y_max]", hard=True)
                elif not all(type(v) in (int, float) and math.isfinite(v) for v in bb):
                    add(1, FAIL, "item %d 的 bbox 含非有限数值 %r" % (i, bb), "bbox 必须为四个有限数字", hard=True)
                else:
                    x0, y0, x1, y1 = bb
                    if not (x0 < x1 and y0 < y1):
                        add(1, FAIL, "item %d 的 bbox 宽或高为负/零（倒置）" % i, "左上 < 右下", hard=True)
                    if valid_canvas and (x0 < 0 or y0 < 0 or x1 > W or y1 > H):
                        add(1, FAIL, "item %d 的 bbox 越界 %s（画布 %d×%d）" % (i, bb, W, H),
                            "要贴边就正好贴到 0 或 W/H，不要超出", hard=True)
                    if eff_mode == "spatial" and any((v != int(v)) or (int(v) % 16 != 0) for v in bb):
                        add(
                            1,
                            FAIL,
                            "item %d 的 bbox 坐标 %s 未按 16px 对齐（spatial 轨要求 16 的倍数）" % (i, bb),
                            "将 bbox 四个坐标分别对齐到最近的 16 的倍数",
                        )
                if lbl == "text":
                    tval = it.get("text")
                    if not isinstance(tval, str) or not tval.strip():
                        add(1, FAIL, "item %d 是 text 但没写 text 字段" % i, "补上非空字符串", hard=True)
                elif lbl in VALID_LABELS and "text" in it:
                    add(1, FAIL, 'item %d 为非 text 项（label=%r）却挂了 "text" 字段' % (i, lbl),
                        '只有 label="text" 的项才允许携带 text 字段，请删除该字段或改用 label="text"', hard=True)
                if not isinstance(it.get("caption"), str) or not it.get("caption").strip():
                    add(1, FAIL, "item %d 没有 caption" % i, "每个 item 都要有非空 caption", hard=True)

        name_start = re.compile(r"^\s*([A-Z][\w'\-]+(\s+\([\w ]*\))?)\s*,", re.I)
        for i, it in enumerate(draft.get("items") or []):
            if it.get("label") != "character":
                continue
            cap = (it.get("caption") or "").strip()
            low = cap.lower()
            if "original character" in low or "oc character" in low:
                continue
            if name_start.match(cap):
                if "swap" not in intents:
                    add(1, WARN,
                        "item %d 的 character caption 以角色名开头" % i,
                        "带名字的 character 实测被放大 1.8–3.6 倍且易拽入整套角色先验；除非点名要固定角色，否则删掉名字直接写外貌与服装")
                else:
                    b = it.get("bbox")
                    if (
                        valid_canvas
                        and isinstance(b, list)
                        and len(b) == 4
                        and all(type(v) in (int, float) and math.isfinite(v) for v in b)
                    ):
                        frac = (b[2] - b[0]) * (b[3] - b[1]) / float(W * H)
                        swap_msg = "item %d 写了角色名（--swap 已按换人模式放行），bbox 占画布 %.0f%%" % (i, frac * 100)
                    else:
                        swap_msg = "item %d 写了角色名（--swap 已按换人模式放行）" % i
                    add(1, WARN, swap_msg,
                        "换人时把 bbox 收到 3D 骨架实测占比，并在 caption 里明写发色/瞳色/服装")

    # ---------- 关 2 数值 ----------
    if ref:
        band = max(
            [("dark", ref["dark"]), ("mid", ref["mid"]), ("bright", ref["bright"])],
            key=lambda x: x[1],
        )
        name_cn = {"dark": "暗调", "mid": "中调", "bright": "亮调"}[band[0]]
        hit = {"dark": DARK_WORDS, "mid": MID_WORDS, "bright": LIGHT_WORDS}[band[0]]
        if not has(txt, hit):
            add(2, WARN,
                "参考图是「%s」主导（%.0f%%），但提示词里没有明确声明这一档" % (name_cn, band[1] * 100),
                "加一句「the picture sits in the middle values with nothing truly dark」"
                if band[0] == "mid"
                else "加一句「%s takes up more than half the frame」" % name_cn)

        opp = {"dark": LIGHT_WORDS, "bright": DARK_WORDS, "mid": DARK_WORDS + LIGHT_WORDS}[band[0]]
        if opp and has(txt, opp) and not has(txt, hit):
            add(2, WARN,
                "提示词声明了与参考相反的明度档（参考是%s %.0f%%）" % (name_cn, band[1] * 100),
                "删掉相反的形容词")

        if not (ref["lit"] == 0.0 and ref["shadow"] == 0.0) and ref["lit"] != ref["shadow"]:
            ref_lit_more = ref["lit"] > ref["shadow"]
            says_shadow = has(txt, SAT_SHADOW) or has(txt, PALE_LIGHT)
            says_light = has(txt, SAT_LIGHT)
            if ref_lit_more and says_shadow and not says_light:
                add(2, WARN,
                    "参考是亮部更饱和（%.3f vs %.3f），提示词却写暗部更饱和/亮部被冲淡" % (ref["lit"], ref["shadow"]),
                    "改成「the sun keeps the colour hot in the lights and the shadows go grey-blue」")
            if (not ref_lit_more) and says_light and not says_shadow:
                add(2, WARN,
                    "参考是暗部更饱和（%.3f vs %.3f），提示词却写亮部更饱和" % (ref["shadow"], ref["lit"]),
                    "改成「the lights wash out pale and the shadows carry the deepest colour」")

        if ref["nw"] < 0.01 and has(txt, ["pure white", "blown out", "to white"]):
            add(2, WARN, "参考近白只有 %.1f%%，提示词却提到纯白" % (ref["nw"] * 100),
                "改成「nothing reaches pure white, the highest value is a pale cream」")
        if ref["p1"] > 0.13 and has(txt, ["pure black", "pitch black", "black void"]):
            add(2, WARN, "参考 p1=%.3f（全图无真黑），提示词却提到纯黑" % ref["p1"],
                "改成「the deepest shadow stays a warm brown / cold blue」")

        bi, bj = ref["brightest"]
        row = ["upper", "upper", "upper middle", "lower middle", "lower", "lower"][bi]
        col = ["left", "left", "left of centre", "right of centre", "right", "right"][bj]
        row_pat = [
            r"\b(?:upper|top)\b",
            r"\b(?:upper|top)\b",
            r"\b(?:upper[\s-]+middle|middle|cent(?:er|re))\b",
            r"\b(?:lower[\s-]+middle|middle|cent(?:er|re))\b",
            r"\b(?:lower|bottom)\b",
            r"\b(?:lower|bottom)\b",
        ][bi]
        col_pat = [
            r"\bleft\b",
            r"\bleft\b",
            r"\b(?:left\s+of\s+cent(?:er|re)|cent(?:er|re)[\s-]+left|left|cent(?:er|re))\b",
            r"\b(?:right\s+of\s+cent(?:er|re)|cent(?:er|re)[\s-]+right|right|cent(?:er|re))\b",
            r"\bright\b",
            r"\bright\b",
        ][bj]
        bright_matched = False
        for sent in re.split(r"[.!?;\n]+", txt):
            if (
                re.search(r"\b(?:brightest|highlight|sun|light)\b", sent)
                and re.search(row_pat, sent)
                and re.search(col_pat, sent)
            ):
                bright_matched = True
                break
        if not bright_matched:
            add(2, WARN,
                "参考最亮格在第 %d 行第 %d 列（%s %s），提示词没把亮场位置写成坐标事实" % (bi + 1, bj + 1, row, col),
                "加「the brightest patch sits in the %s %s」" % (row, col))

        flat_style_cues = (
            "cel", "cel-shaded", "cel shaded", "cel shading", "cel-shading",
            "flat color", "flat colour", "flat shading", "flat-shaded", "flat graphic",
            "anime illustration", "minimalist", "vector", "poster", "line art",
            "two-tone", "two-ink", "risograph", "screenprint", "woodcut", "linocut",
            "solid background", "plain background", "white background",
        )
        is_flat_style = any(
            re.search(r"(?<![a-z])" + re.escape(c) + r"(?![a-z])", txt)
            for c in flat_style_cues
        )
        if ref["flat"] > 0.55 and not has(txt, SOFTW) and not is_flat_style:
            add(2, WARN, "参考平缓占比 flat %.2f（大范围 bloom/雾），提示词没写柔化" % ref["flat"],
                "加 bloom / haze / humid 类描述")
        if ref["flat"] < 0.35 and has(txt, ["bloom", "haze", "fog"]):
            add(2, WARN, "参考平缓占比 flat 只有 %.2f（硬光硬边），提示词却写了 bloom/haze" % ref["flat"],
                "删掉柔化词，改成 hard edge / crisp")

    # ---------- 关 3 矛盾 ----------
    if has(txt, DARK_KEY_WORDS) and has(txt, LIGHT_KEY_WORDS) and not (intents & {"blown", "soft", "leak"}):
        add(3, FAIL, "同时出现暗调词与亮调词，模型会取平均", "只保留一个，另一个删掉")
    if has(txt, SAT_SHADOW) and has(txt, SAT_LIGHT):
        add(3, FAIL, "同时声明「暗部更饱和」与「亮部更饱和」", "二选一")

    bloom_light = re.search(
        r"\b(?:(?:soft|wide|faint|gentle|slight)\s+)?bloom(?:s|ing)?\s+(?:bleed|around|out|into|over|the\s+edge)\b|"
        r"\b(?:bleeds?|glows?|halation|light\s+halo|lens\s+halo|halo\s+of\s+light)\b[^.]{0,40}\b(?:around|over|into)\b",
        txt,
    ) is not None
    if has(txt, HARD) and (bloom_light or has(txt, ["haze"])):
        add(3, WARN, "同时写硬边与 bloom/雾", "除非是「硬光 + 只在高光处 bloom」，否则会互相抵消")

    if (
        has(txt, ["twilight", "dusk", "blue hour"])
        and has(txt, ["directional light", "directional sunlight", "directional key light"])
        and has(txt, ["warm skin", "warm peach skin", "warm-toned skin", "golden skin"])
        and not has(txt, ["sunset", "low sun", "golden hour", "streetlamp", "street lamp", "tungsten", "neon", "lantern", "headlight", "desk lamp", "candle"])
    ):
        add(3, WARN, "暮色/蓝调窗景同时叠加 directional light 与 warm skin，易诱发违背暮色物理的硬暖斜阳或肤色撕裂",
            "改写为 soft overcast twilight glow，并将暖色严格收束在远景室内实用灯或显式声明暖色实景光源")

    for need, forbid, why in BAD_COMBO:
        if has(txt, need) and (not forbid or has(txt, forbid)):
            add(3, FAIL, "强触发 tag 组合风险：%s" % why,
                "用画面几何事实代替互斥机位形容词")

    if has(txt, ["dutch angle"]) and not has(txt, ["level edge", "plumb line", "rolled", "rotated", "degrees"]):
        add(3, FAIL, "dutch angle 单独出现会被摆正",
            "写「rolled about twenty degrees」+ 点名三条长线 + 连竖直物一起歪")

    for m in re.finditer(r"(?<![a-z])(?:" + "|".join(re.escape(k) for k in OVERHEAD_CAM) + r")(?![a-z])", txt, re.I):
        pre = txt[max(0, m.start() - 60):m.start()]
        post = txt[m.end():min(len(txt), m.end() + 40)]
        if NEG_BEFORE.search(pre) or OVERHEAD_LIGHT_CTX.search(pre) or OVERHEAD_LIGHT_CTX.search(post):
            continue
        add(3, FAIL, "机位写成 overhead 会退化成正常立姿",
            "改写成「前上方约 60 度」+ 四条只有这个角度才看得见的事实")
        break

    uniform = has(txt, [
        "every surface in the frame", "everything in the frame",
        "every white in the frame", "the whole frame bleaches", "all of it bleaches",
    ])
    exclusive = has(txt, [
        "only cool", "only saturated", "the only colour",
        "the only color", "only colour in", "only color in",
    ])
    exception = has(txt, [
        "apart from", "except for", "other than", "save for", "with the one exception",
    ])
    if uniform and exclusive and not exception:
        add(3, FAIL, "同时声明「全图统一成一支色」与「某物是唯一冷/饱和色」，后者会被一起漂掉",
            "把例外显式排除——apart from X, every surface bleaches to ...")

    # ---------- 关 4 禁用（硬底线 FAIL） ----------
    neg_words = NEGATIVE + ([] if "soft" in intents else BLUR_NEGATIVE)
    watermark_exempt_words = {"watermark", "artist signature"}
    for grp, words in (("质量词", QUALITY), ("器材/引擎名", GEAR), ("负面词", neg_words), ("cosplay", COSPLAY)):
        hit = []
        for w in words:
            pat = r"(?<![a-z])" + re.escape(w) + r"(?![a-z])"
            if w in watermark_exempt_words:
                for m in re.finditer(pat, txt):
                    pre = txt[max(0, m.start() - 48):m.start()]
                    if RE_NEG_WATERMARK_EXEMPT.search(pre):
                        continue
                    hit.append(w)
                    break
            elif re.search(pat, txt):
                hit.append(w)
        if hit:
            add(4, FAIL, "出现%s：%s" % (grp, ", ".join(hit)), "删掉，MOSS 对这些无效或有害")
    font_hits = [w for w in BANNED_FONTS if re.search(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", txt)]
    if font_hits:
        add(4, FAIL, "出现商业字体名：%s" % ", ".join(font_hits),
            "改用视觉字形特征描述（如 tall condensed geometric sans / editorial high-contrast serif），不要写商业字体名")
    # 4b. 4+1 交界红线：禁止 #RGB / #RRGGBB / #RRGGBBAA 十六进制色号
    hex_hits = re.findall(r"(?<![a-z0-9])#(?:[0-9a-f]{3}|[0-9a-f]{6}|[0-9a-f]{8})\b", txt)
    if hex_hits:
        add(4, FAIL, "出现十六进制色号：%s" % ", ".join(sorted(set(hex_hits))),
            "删掉十六进制色号，改用自然语言色彩与材质描述")
    # 4c. 4+1 Light 轨交界提醒：避免原始镜头焦段毫米数（放行 2mm 线径与 35mm film / 16mm grain 胶片画幅词）
    if cap_only:
        mm_hits = re.findall(
            r"\b(?:8|14|16|18|20|24|28|35|40|50|55|70|85|90|105|135|200|300)\s*mm\b(?!\s+(?:film|grain|stock|negative|movie|cinema))|"
            r"\b\d{1,3}\s*mm\s+(?:lens|focal|anamorphic|prime|zoom)\b",
            txt,
        )
        if mm_hits:
            add(4, WARN, "Light 轨出现原始焦段毫米数：%s" % ", ".join(sorted(set(mm_hits))),
                "4+1 交界规范建议删掉原始镜头 mm 数字，改用物理视角/光学体感词（如 wide-angle / compressed telephoto）")
    # 4d. MOSS 官方 summary.meta 净化门禁：严禁蛇形工程黑话投毒头部高权重 token
    raw_meta = (draft.get("summary") or {}).get("meta")
    if isinstance(raw_meta, list):
        bad_meta = []
        for mval in raw_meta:
            if not isinstance(mval, str):
                continue
            ml = mval.strip().lower()
            if any(j in ml for j in META_JARGON_DENY) or bool(re.search(r"[a-z0-9]_[a-z0-9]", ml)):
                bad_meta.append(mval)
        if bad_meta:
            add(4, FAIL, "summary.meta 含蛇形工程黑话或内部管线词：%s（会直灌 MOSS 头部最高权重 token 污染全局风格先验）" % ", ".join(bad_meta),
                "改用 MOSS 官方自然语言媒介/体裁短语（如 ['poster']、['editorial poster', 'zine collage']、['studio photography']），或直接省略 meta")
    # 4e. 同步扫描 items[].tags 中的禁用质量词/器材名（保留 character.tags 作品名豁免）
    all_tags_txt = " ".join(
        " ".join(x for x in (it.get("tags") or []) if isinstance(x, str))
        for it in (draft.get("items") or [])
        if isinstance(it, dict)
    ).lower()
    if all_tags_txt.strip():
        for grp, words in (("质量词(tags)", QUALITY), ("器材/引擎名(tags)", GEAR), ("负面词(tags)", NEGATIVE)):
            thit = [w for w in words if re.search(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", all_tags_txt)]
            if thit:
                add(4, FAIL, "items[].tags 出现%s：%s" % (grp, ", ".join(thit)), "删掉禁用词，tags 仅保留纯净视觉/角色锚点")
    non_char = [
        (draft.get("summary") or {}).get("caption", ""),
        str((draft.get("summary") or {}).get("meta", "") or ""),
        draft.get("caption", ""),
    ] + [
        (it.get("caption", "") + " " + " ".join(it.get("tags") or []))
        for it in (draft.get("items") or [])
        if isinstance(it, dict) and it.get("label") != "character"
    ]
    nc_txt = " ".join(non_char)
    hit_ip = [w for w in COPYRIGHT if re.search(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", nc_txt, re.I)]
    if hit_ip:
        add(4, FAIL, "场景/风格里出现版权大词：%s" % ", ".join(hit_ip),
            "作品名只留在人物块的 tag 里，summary/object/text 不写，否则会出真人假发感")
    char_caps = " ".join(
        it.get("caption", "") for it in (draft.get("items") or [])
        if isinstance(it, dict) and it.get("label") == "character"
    )
    char_cap_ip = [w for w in COPYRIGHT if re.search(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", char_caps, re.I)]
    if char_cap_ip:
        add(4, WARN, "character.caption 中出现作品/学园版权大词（%s）" % ", ".join(char_cap_ip),
            "保留具体角色名与准确外观物理锚点，作品名建议只留在 character.tags 中")
    all_cap_txt = " ".join(
        [(draft.get("summary") or {}).get("caption", ""), draft.get("caption", "")]
        + [it.get("caption", "") for it in (draft.get("items") or []) if isinstance(it, dict)]
    )
    if re.search(r"[\u3000-\u303f\uff00-\uffef\u201c\u201d]", all_cap_txt):
        add(4, WARN, "正文里出现中文标点或弯双引号", "caption（含 character）统一用英文直标点，中文只留在 text 字段里")

    # ---------- 关 5 机位（轻量 Advisory；light 模式跳过） ----------
    sum_canvas = (draft.get("summary") or {}).get("canvas")
    flat_intent = (sum_canvas in ("collage", "multi_panel")) or has(txt, [
        "flat plane", "poster", "no perspective", "zero perspective",
        "printed rectangle", "no camera", "no depth",
        "flat graphic", "collage", "printed panel",
        "risograph", "screenprint", "two-ink", "two-tone",
        "woodblock", "linocut", "minimalist", "editorial illustration",
        "solid background", "plain background", "white background", "cream background",
    ])
    if eff_mode != "light" and not is_manga:
        has_pitch = re.search(
            r"(from below|from above|overhead|eye height|eye level|eye line|"
            r"looks? (slightly )?(up|down)|looking (slightly )?(up|down)|"
            r"height of|chest height|floor level|steep angle|tipped (down|up)|"
            r"above the height|below the level|low near|low to the)",
            txt,
        ) is not None
        has_dist = re.search(
            r"(close|closer|nearest|near the|distant|arm|step|metre|meter|far|"
            r"a few paces|right up against|at arm)",
            txt,
        ) is not None
        has_tilt = re.search(
            r"(lens level|level with|square to|tilted|rolled|rotated|degrees|"
            r"parallel to the sides|no tilt|zero tilt|camera level|"
            r"dead level|stays vertical|stays plumb|runs level|runs dead level|"
            r"does not lean|no lean|holds level|"
            r"nothing in the picture is level|nothing is level|no level line|"
            r"not one level edge|leans? in towards|leans? inward)",
            txt,
        ) is not None
        has_horizon = re.search(
            r"(horizon|bottom third|top third|lower third|upper third|"
            r"centre of the frame|center of the frame|middle of the frame|"
            r"eye line|eye level|takes the bottom|takes the top|"
            r"sits (just )?(above|below) the)",
            txt,
        ) is not None
        missing = [
            n for n, v in (("俯仰", has_pitch), ("距离", has_dist), ("倾斜", has_tilt), ("视平线", has_horizon))
            if not v
        ]
        if len(missing) >= 2 and not flat_intent:
            add(5, WARN, "机位要素缺 %s（空间重轨建议补全）" % "/".join(missing),
                "补一句可验证的俯仰/距离画面事实")

    # ---------- 关 6 曝光（轻量 Advisory；light/manga 模式跳过） ----------
    if eff_mode != "light" and not is_manga:
        bleach_words = [
            "overexposed", "blown out", "blown to", "pure white",
            "white out", "burns out to white", "within a hair of white",
            "flat sheet of white", "bleached",
        ]
        keep_colour = [
            "keeps its colour", "keeps its color", "still holds its colour",
            "still holds its color", "one step lighter",
            "lighter but not paler", "the colour survives",
            "the color survives", "holds its hue",
            "saturated in the light", "the lit side keeps",
            "keeps every bit of its colour", "keeps every bit of its color",
        ]

        def _bleach_hits(t, words):
            out = []
            for w in words:
                for m in re.finditer(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", t, re.I):
                    pre = t[max(0, m.start() - 70):m.start()]
                    if re.search(
                        r"\b(not|no|never|without|nothing|none|nor|rather than|instead of|far from)\b",
                        pre,
                        re.I,
                    ):
                        continue
                    out.append(w)
                    break
            return out

        hit_bleach = _bleach_hits(txt, bleach_words)
        blown_ok = bool(intents & {"blown", "leak"})
        if hit_bleach and not flat_intent and not blown_ok and not has(txt, keep_colour):
            add(6, WARN, "亮部存在漂白措辞（%s），非刻意过曝时易丢亮面饱和度" % " / ".join(hit_bleach),
                "如非刻意过曝，删掉 pure white / overexposed 或补保色句")

    # ---------- 关 7–10 ----------
    gate7_priors_and_backfire(txt, draft, add, pitfalls_path=pitfalls_path, record_pitfall_hits=record_pitfall_hits)
    gate8_action_anatomy(txt, draft, add, is_manga=is_manga)
    gate9_aesthetics_and_medium(txt, draft, intents, is_pin, add)
    gate10_layout_typography(draft, add)

    # ---------- 关 11 反散文废词（硬底线 FAIL） ----------
    sum_cap = ((draft.get("summary") or {}).get("caption") or "").strip()
    sum_low = sum_cap.lower()
    prose_fluff = [
        "poetic", "dreamy", "enchanting", "breathtaking", "ethereal",
        "stunning", "serene", "magical", "whimsical", "picturesque",
        "mesmerizing", "captivating", "cinematic masterpiece", "beautifully",
    ]
    found_fluff = [w for w in prose_fluff if re.search(r"\b" + re.escape(w) + r"\b", sum_low)]
    first_word = sum_low.split()[0].strip('.,:;!?"\'') if sum_low.split() else ""
    if first_word in prose_fluff:
        add(11, FAIL, 'summary 开头用了散文气氛词 "%s"' % first_word,
            "删掉情绪/气氛形容词，直接写具体画面与媒介事实")
    elif len(found_fluff) >= 2:
        add(11, FAIL, "summary 堆砌了 %d 个散文气氛废词：%s" % (len(found_fluff), ", ".join(found_fluff)),
            "删掉气氛废词，只写可见物理事实")

    # ---------- 关 12 多主体区分与顶部净空 ----------
    vis_chars = [
        (idx, it)
        for idx, it in enumerate(draft.get("items") or [])
        if it.get("label") == "character" and len(it.get("bbox") or []) == 4
    ]
    if len(vis_chars) >= 2 and not is_manga:
        height_build_cues = (
            "taller", "tallest", "shorter", "shortest", "petite", "curvier",
            "slender", "smaller", "higher than", "lower than", "seated lower",
            "standing tall", "full head lower", "half a head", "medium-height",
            "medium build", "same height",
        )
        all_char_text = " ".join((it.get("caption") or "").lower() for _, it in vis_chars)
        if not any(c in all_char_text for c in height_build_cues):
            add(12, WARN,
                "多人同框（%d 人）未写相对身高或体型差锚点，易全员均码化" % len(vis_chars),
                "补一句相对身高/体型参照并拉开 bbox 顶边差")

    if vis_chars and W and H:
        if (not is_manga) and len(vis_chars) >= 4 and (int(W) * int(H) < 1344 * 1344 or min(int(W), int(H)) < 1152):
            add(12, FAIL,
                "多人全身同框（%d 人）画布过小（%dx%d），极易糊脸" % (len(vis_chars), int(W), int(H)),
                "4 人及以上同框请升级画布至至少 1344x1344（或等效 >=1.8M 像素）并拉近机位")
        sleep_re = re.compile(r"\b(sleeping|asleep|napping|dozing|fast asleep|sound asleep|slumbering)\b", re.I)
        halo_pos_re = re.compile(r"\bhalo\b", re.I)
        halo_neg_pre = re.compile(
            r"\b(?:no|without|zero|never|missing|absent|lacking|devoid\s+of)\s+(?:[a-z0-9'-]+\s+){0,3}$",
            re.I,
        )
        halo_colors = (
            "pink", "rose", "crimson", "red", "orange", "amber", "gold", "golden", "yellow",
            "mint", "pale green", "green", "cyan", "turquoise", "sky blue", "blue", "cobalt",
            "indigo", "purple", "violet", "white", "silver", "black",
        )
        halo_shapes = (
            "double ring", "broken ring", "crosshair", "ring", "circle", "cross", "target",
            "star", "square", "diamond", "hexagon", "triangle", "flower", "gear", "thorn",
            "crescent", "wing", "dragon",
        )
        seen_halos = {}
        for c_idx, c_it in vis_chars:
            c_cap = (c_it.get("caption") or "").lower()
            c_bb = c_it.get("bbox") or []
            pos_halo_match = None
            for _hm in halo_pos_re.finditer(c_cap):
                _pre = c_cap[max(0, _hm.start() - 48):_hm.start()]
                if halo_neg_pre.search(_pre):
                    continue
                pos_halo_match = _hm
                break
            has_pos_halo = pos_halo_match is not None
            if sleep_re.search(c_cap) and has_pos_halo:
                add(12, FAIL,
                    "items[%d] 睡姿角色误写了光环（官设睡着无光环）" % c_idx,
                    "删掉该睡姿角色的光环描写，改写头顶上方自然阴影或环境留白")
            if eff_mode == "spatial" and "swap" not in intents and len(c_bb) == 4:
                has_tall_headgear = bool(re.search(
                    r"\b(?:tall\s+hat|witch\s+hat|top\s+hat|wizard\s+hat|tall\s+crown|tiara|antlers|feathered\s+wings|angel\s+wings|demon\s+wings|tall\s+headdress)\b",
                    c_cap,
                ))
                if (has_pos_halo or has_tall_headgear) and c_bb[1] < 16:
                    add(
                        12,
                        WARN,
                        "items[%d] 主体含顶部延展配饰（光环/高帽/冠冕/羽翼等）但 BBox 顶边 y1=%s < 16（无顶部净空），极易被画布顶边裁切"
                        % (c_idx, c_bb[1]),
                        "将主体 BBox 顶边下移，至少保留 16px 以上顶部净空以完整容纳顶部延展配饰",
                    )
                if c_bb[2] > c_bb[0] and c_bb[3] > c_bb[1]:
                    c_bw, c_bh = float(c_bb[2] - c_bb[0]), float(c_bb[3] - c_bb[1])
                    c_ar = c_bw / c_bh
                    is_chibi = bool(re.search(r"\bchibi\b", c_cap))
                    if (
                        not is_chibi
                        and not _RE_LYING.search(c_cap)
                        and not _RE_SEATED_OR_CROP.search(c_cap)
                        and not _RE_WIDE_EXEMPT.search(c_cap)
                        and (c_bh / float(H)) >= 0.40
                        and c_ar > 0.78
                    ):
                        add(
                            12,
                            WARN,
                            "items[%d] 站姿人物 BBox 宽高比明显偏胖（w/h=%.2f > 0.78），极易把人物横向压扁"
                            % (c_idx, c_ar),
                            "收窄站姿人物 BBox 宽度（通常 w/h <= 0.78），并将大道具拆为独立 object 框",
                        )
            if (not is_manga) and has_pos_halo and len(vis_chars) >= 2 and pos_halo_match is not None:
                m = pos_halo_match
                win = c_cap[max(0, m.start() - 36):min(len(c_cap), m.end() + 36)]
                cols = frozenset(c for c in halo_colors if re.search(r"\b" + re.escape(c) + r"\b", win))
                shps = frozenset(s for s in halo_shapes if re.search(r"\b" + re.escape(s) + r"\b", win))
                if cols and shps:
                    sig = (cols, shps)
                    if sig in seen_halos:
                        add(12, FAIL,
                            "items[%d] 与 items[%d] 光环色形完全撞车（%s / %s），极易跨角色串形"
                            % (seen_halos[sig], c_idx, ",".join(sorted(cols)), ",".join(sorted(shps))),
                            "核准各自官设光环颜色与几何形状，确保同框光环互斥")
                    else:
                        seen_halos[sig] = c_idx

    # 分镜模式（--intent manga / storyboard）：区分同格双人互动与跨格 BBox 重叠
    if is_manga:
        panel_re = re.compile(r"\b(panel|comic\s+cell|storyboard\s+frame|manga\s+frame)\b", re.I)
        panel_objs = [
            (idx, it)
            for idx, it in enumerate(draft.get("items") or [])
            if it.get("label") == "object"
            and len(it.get("bbox") or []) == 4
            and panel_re.search(it.get("caption") or "")
        ]

        def _inter_area(a, b):
            ix1, iy1 = max(a[0], b[0]), max(a[1], b[1])
            ix2, iy2 = min(a[2], b[2]), min(a[3], b[3])
            return max(0, ix2 - ix1) * max(0, iy2 - iy1)

        def _owner_panel(bb):
            if not panel_objs or len(bb) != 4:
                return None
            cx = (bb[0] + bb[2]) * 0.5
            cy = (bb[1] + bb[3]) * 0.5
            for p_idx, pit in panel_objs:
                pb = pit["bbox"]
                if pb[0] <= cx <= pb[2] and pb[1] <= cy <= pb[3]:
                    return p_idx
            best_idx, best_area = None, 0
            for p_idx, pit in panel_objs:
                ar = _inter_area(bb, pit["bbox"])
                if ar > best_area:
                    best_area = ar
                    best_idx = p_idx
            return best_idx

        for i in range(len(panel_objs)):
            oi, oit = panel_objs[i]
            bb_i = oit.get("bbox") or []
            for j in range(i + 1, len(panel_objs)):
                oj, ojt = panel_objs[j]
                bb_j = ojt.get("bbox") or []
                if _metrics.bbox_overlap(bb_i, bb_j):
                    iou = _metrics.bbox_iou(bb_i, bb_j)
                    area_i = max(1.0, (bb_i[2] - bb_i[0]) * (bb_i[3] - bb_i[1]))
                    area_j = max(1.0, (bb_j[2] - bb_j[0]) * (bb_j[3] - bb_j[1]))
                    min_ov_ratio = _inter_area(bb_i, bb_j) / min(area_i, area_j)
                    lvl = FAIL if (iou >= 0.05 or min_ov_ratio >= 0.10) else WARN
                    add(
                        12,
                        lvl,
                        "分镜模式（manga/storyboard）检测到分镜框 items[%d] 与 items[%d] 发生格间 BBox 重叠（IoU=%.2f）"
                        % (oi, oj, iou),
                        "调整各分镜格 BBox 坐标，确保格间互不重叠并留出 24–32px gutter 间隙",
                    )
                else:
                    y_ov = min(bb_i[3], bb_j[3]) - max(bb_i[1], bb_j[1])
                    x_ov = min(bb_i[2], bb_j[2]) - max(bb_i[0], bb_j[0])
                    x_gap = max(bb_i[0] - bb_j[2], bb_j[0] - bb_i[2])
                    y_gap = max(bb_i[1] - bb_j[3], bb_j[1] - bb_i[3])
                    if (y_ov > 0 and 0 <= x_gap < 16) or (x_ov > 0 and 0 <= y_gap < 16):
                        gap_val = x_gap if (y_ov > 0 and 0 <= x_gap < 16) else y_gap
                        add(
                            12,
                            WARN,
                            "分镜模式（manga/storyboard）检测到相邻分镜框 items[%d] 与 items[%d] 贴边无足够白边（gutter=%dpx < 16px）"
                            % (oi, oj, int(gap_val)),
                            "在相邻分镜框之间留出 24–32px 白边间隙（gutter），避免 0px 贴边导致跨格串图",
                        )

        char_owners = {ci: _owner_panel(cit.get("bbox") or []) for ci, cit in vis_chars}
        for i in range(len(vis_chars)):
            ci, cit = vis_chars[i]
            bb_i = cit.get("bbox") or []
            if panel_objs and len(bb_i) == 4:
                c_area = max(1, (bb_i[2] - bb_i[0]) * (bb_i[3] - bb_i[1]))
                hit_panels = [
                    p_idx for p_idx, pit in panel_objs
                    if _inter_area(bb_i, pit["bbox"]) / c_area > 0.15
                ]
                if len(hit_panels) >= 2:
                    add(
                        12,
                        WARN,
                        "分镜模式（manga/storyboard）检测到角色框 items[%d] 横跨多个分镜格（panels %s）"
                        % (ci, hit_panels),
                        "将角色框收敛回所属分镜格内，避免跨格串图",
                    )
            for j in range(i + 1, len(vis_chars)):
                cj, cjt = vis_chars[j]
                bb_j = cjt.get("bbox") or []
                if _metrics.bbox_overlap(bb_i, bb_j):
                    owner_i, owner_j = char_owners.get(ci), char_owners.get(cj)
                    # 同属同一显式分镜格的双人互动，放行不报格间重叠
                    if panel_objs and owner_i is not None and owner_i == owner_j:
                        continue
                    iou = _metrics.bbox_iou(bb_i, bb_j)
                    hint = (
                        "拉开不同分镜格的 BBox 边界并保留分镜白边（gutter），避免跨格串图"
                        if panel_objs
                        else "若属不同分镜格请拉开白边（gutter）；若为同格双人互动建议显式标注 panel 框或忽略"
                    )
                    add(
                        12,
                        WARN,
                        "分镜模式（manga/storyboard）检测到角色框 items[%d] 与 items[%d] 发生 BBox 重叠（IoU=%.2f）"
                        % (ci, cj, iou),
                        hint,
                    )

    # ---------- 关 13–14 ----------
    gate13_detox_topology(txt, draft, intents, add)
    if "swap" in intents:
        gate14_swap(draft, frustum_path, add, intents=intents)

    return res


def lint_draft(draft, ref=None, intents=(), mode="auto", frustum_path=None, lab: bool = False, pitfalls_path=None, record_pitfall_hits: bool = False):
    """lint() 显式别名，支持 lab 沙盒模式与动态避坑账本命中回写参数。"""
    return lint(
        draft,
        ref=ref,
        intents=intents,
        mode=mode,
        frustum_path=frustum_path,
        lab=lab,
        pitfalls_path=pitfalls_path,
        record_pitfall_hits=record_pitfall_hits,
    )


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="MOSS 提示词交付前 14 道关自检（prompt-craft v11.0）"
    )
    ap.add_argument("draft", help="草稿 JSON 文件路径")
    ap.add_argument("--ref", dest="ref_path", default=None, help="参考图路径（开启关 2 数值对照）")
    ap.add_argument(
        "--frustum", "--frustum-json", dest="frustum_path", default=None,
        help="frustum_preview.py 导出的 3D 视锥预演 layout JSON 路径",
    )
    ap.add_argument(
        "--mode", choices=("auto", "light", "spatial"), default="auto",
        help="检查轨道：auto（默认）/ light / spatial",
    )
    ap.add_argument(
        "--intent", action="append", default=[],
        help="逗号分隔的意图声明（如 blown,leak,tilt,soft,pin,manga,storyboard），可重复传入",
    )
    ap.add_argument("--swap", action="store_true", help="启用 --swap 3D 反推硬门禁（关 14）")
    ap.add_argument("--fix", action="store_true", help="返修轮模式（豁免首轮否定词投毒与跨稿冷却）")
    ap.add_argument("--lab", action="store_true", help="探索沙盒模式：仅保留硬语法防炸线 FAIL，经验/审美类 FAIL 降级为 WARN")
    ap.add_argument("--strict", action="store_true", help="严格模式：存在 WARN 也返回退出码 1")
    ap.add_argument("--pitfall-ledger", dest="pitfall_ledger", default=None, help="自定义动态避坑账本路径（默认 references/moss_pitfalls.json）")
    ap.add_argument("--no-record-hits", dest="no_record_hits", action="store_true", help="命中动态避坑账本时不自动回写 hits 计数")
    ap.add_argument("--json", dest="as_json", action="store_true", help="输出机器可读 JSON")
    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    intents = []
    for raw in args.intent:
        intents.extend(x.strip().lower() for x in raw.split(",") if x.strip())
    if args.swap:
        intents.append("swap")
    if args.fix:
        intents.append("fix")

    draft = load_draft(args.draft)
    draft["_source_path"] = os.path.abspath(args.draft)
    eff_mode = infer_mode(draft, intents) if args.mode == "auto" else args.mode
    ref = ref_profile(args.ref_path) if args.ref_path else None
    res = lint_draft(draft, ref, intents, mode=args.mode, frustum_path=args.frustum_path, lab=args.lab, pitfalls_path=args.pitfall_ledger, record_pitfall_hits=(not args.no_record_hits) and (not args.lab))

    nfail = sum(1 for r in res if r[1] == FAIL)
    nwarn = sum(1 for r in res if r[1] == WARN)
    passed = (nfail == 0) and (not args.strict or nwarn == 0)

    if args.as_json:
        payload = {
            "file": os.path.basename(args.draft),
            "mode": eff_mode,
            "lab": bool(args.lab),
            "passed": passed,
            "fail_count": nfail,
            "warn_count": nwarn,
            "ref_profile": (
                {k: ref[k] for k in ("W", "H", "dark", "mid", "bright", "nw", "p1", "sat", "lit", "shadow", "soft", "strong", "flat", "brightest")}
                if ref else None
            ),
            "findings": [
                {
                    "gate": g,
                    "gate_name": GATE_NAMES.get(g, ""),
                    "level": lvl,
                    "message": msg,
                    "fix": fix,
                }
                for g, lvl, msg, fix in res
            ],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if passed else 1

    if args.lab:
        print("[LAB MODE · 仅硬语法拦截]")
    print("检查 %s（模式：%s）" % (os.path.basename(args.draft), eff_mode))
    if ref:
        print(
            "参考图 %s  明度 暗%.1f%%/中%.1f%%/亮%.1f%%  饱和 亮%.3f/暗%.3f  soft %.3f  flat %.3f  最亮格 %d行%d列"
            % (
                os.path.basename(args.ref_path),
                ref["dark"] * 100, ref["mid"] * 100, ref["bright"] * 100,
                ref["lit"], ref["shadow"], ref["soft"], ref["flat"],
                ref["brightest"][0] + 1, ref["brightest"][1] + 1,
            )
        )
    print()

    for g in range(1, len(GATE_NAMES) + 1):
        rows = [r for r in res if r[0] == g]
        if not rows:
            print("关 %d %s：通过" % (g, GATE_NAMES[g]))
            continue
        print("关 %d %s：" % (g, GATE_NAMES[g]))
        for _, lvl, msg, fix in rows:
            print("  [%s] %s" % (lvl, msg))
            if fix:
                print("         → %s" % fix)
    print()
    print("结论：%s（%d 项 FAIL，%d 项 WARN）" % ("通过" if passed else "不通过", nfail, nwarn))
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
