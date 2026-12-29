#!/usr/bin/env python3
"""Dual-Layer Structure Bank Manager for prompt-craft v11.0 (Starter Seed + Slim 5-Field User Bank).

Zero external dependencies (Python 3 stdlib only).

User Bank Schema (5 required fields for all new `add` entries):
    - id: unique identifier (auto-generated U01, U02... if omitted on `add`)
    - title: concise human-readable title
    - lane: story | film | graphic | concept | spatial | light
    - caption_blueprint: de-characterized English blueprint containing [SUBJECT_1] or [SUBJECT_GROUP]
    - tags: non-empty list of short string tags

Optional Extension Fields:
    - rating: float in [1, 5] (user quality rating for weighted rolling)
    - uses: non-negative int (usage count for weighted rolling)
    - provenance: optional metadata dict

Commands:
    python3 scripts/bank_manage.py stats
    python3 scripts/bank_manage.py list [--source all|starter|user] [--lane all|story|film|graphic|concept|spatial|light]
    python3 scripts/bank_manage.py search [--source all|starter|user] [--lane ...] [--tag <tag>] [--query <text>] [--json]
    python3 scripts/bank_manage.py validate
    python3 scripts/bank_manage.py add <json_file>
    python3 scripts/bank_manage.py remove <id> [<id2> ...]
    python3 scripts/bank_manage.py desensitize <json_file> [--out <out_json>] [--apply] [--json]
    python3 scripts/bank_manage.py rate <id> --score <1-5> [--bank user|<path>]
    python3 scripts/bank_manage.py bump <id> [--bank user|<path>]
    python3 scripts/bank_manage.py export-public <out_dir>
"""

import argparse
import copy
import json
import math
import os
import re
import shutil
import sys
import tempfile
try:
    import fcntl
except ImportError:
    fcntl = None
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.dont_write_bytecode = True

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except Exception:
        pass

SKILL_DIR = Path(__file__).resolve().parent.parent
REFS_DIR = SKILL_DIR / "references"
STARTER_PATH = REFS_DIR / "starter_bank.json"
USER_PATH = REFS_DIR / "user_bank.json"

# Slim 5-field schema for user_bank.json
USER_REQUIRED_FIELDS = ("id", "title", "lane", "caption_blueprint", "tags")
DESENSITIZED_OPTIONAL_FIELDS = ("rating", "uses", "provenance")
VALID_LANES = {"story", "film", "graphic", "concept", "spatial", "light"}

# Generic placeholders proving the blueprint is de-characterized
SUBJECT_PLACEHOLDERS = ("[SUBJECT_1]", "[SUBJECT_GROUP]", "[SUBJECT]", "{{SUBJECT}}")

# Generic prompt-hygiene checks (replaces hardcoded anime character blacklists)
GENERIC_BANNED_RE = re.compile(
    r"\b(best quality|masterpiece|newest|absurdres|highres|anime|1girl|1boy|2girls)\b",
    re.IGNORECASE,
)

# Release-safety hygiene filter (reversed fragments avoid self-triggering scanners)
_ZIP_BAD_REV = (
    "kcajih", "tneloiv", "raelcun", "edicius",
    "bmob", "tsirorret", "tiolpxe", "erawlam",
)
ZIP_BAD_RE = re.compile(
    r"\b(" + "|".join(w[::-1] for w in _ZIP_BAD_REV) + r")\b",
    re.IGNORECASE,
)

DESENSITIZE_TIP = (
    "脱敏自检提示：请确认已将原图中的具体角色名、IP/作品名、画师/品牌名及特定发色/光环词"
    "替换为通用占位符（[SUBJECT_1] / [SUBJECT_GROUP] / {{PROP_SLOT}} / {{TITLE_TEXT}}）。"
)

# ── Structured Desensitization Patterns (v7.1) ──────────────────────────────
_REMOVED_MARK = "\x00RM\x00"

_COLOR_CORE = (
    r"(?:silver|white|pink|cyan|blue|azure|cobalt|cerulean|navy|indigo|red|crimson|"
    r"scarlet|burgundy|maroon|ruby|blonde|blond|golden|gold|yellow|amber|purple|"
    r"violet|lavender|lilac|plum|magenta|fuchsia|green|emerald|teal|turquoise|mint|"
    r"jade|olive|orange|ginger|auburn|copper|brown|chestnut|brunette|black|ebony|"
    r"obsidian|gray|grey|ash|charcoal|platinum|peach|coral|rose|aqua|ivory|cream|"
    r"pastel|rainbow|multicolored|two-tone|dual-tone|bicolor|split-color|gradient|ombre)"
)

_COLOR_PHRASE = rf"(?:{_COLOR_CORE}(?:[\s-]{_COLOR_CORE})?)"

_MULTI_COLOR_PREFIX = r"(?:two-tone|dual-tone|bicolor|split-color|gradient|ombre|multicolored)"

_HAIR_MOD = (
    r"(?:very\s+long|long|short|medium|shoulder-length|waist-length|floor-length|"
    r"flowing|wavy|curly|straight|messy|tousled|spiky|fluffy|silky|sleek|braided|"
    r"twin-?tail(?:ed)?|twintails?|twin[\s-]tails?|ponytail|high-?ponytail|"
    r"side-?ponytail|pigtails?|bob(?:-cut)?|pixie|layered|cropped|tied-up|loose|"
    r"voluminous|parted|side-swept|swept|pale|bright|dark|light|deep|soft|vibrant|"
    r"neon|snow|jet|midnight|ice|sky|cherry|strawberry|honey|dirty)"
)

_HAIR_NOUN = r"(?:hair|locks|tresses|twintails|twin-tails|pigtails|ponytail|braids|bangs|ahoge)"

HAIR_TRAIT_RE = re.compile(
    rf"\b(?:"
    rf"(?:{_HAIR_MOD}[\s-]+)*{_MULTI_COLOR_PREFIX}(?:[\s-]+(?:{_COLOR_PHRASE}|and|to|with|/))*[\s-]+(?:{_HAIR_MOD}[\s-]+)*{_HAIR_NOUN}"
    rf"|(?:{_HAIR_MOD}[\s-]+)*{_COLOR_PHRASE}(?:[\s-]+{_HAIR_MOD})*[\s-]+{_HAIR_NOUN}"
    rf"|(?:{_HAIR_MOD}[\s-]+)*{_COLOR_PHRASE}[\s-]+haired"
    rf"|(?:twin-?tail(?:ed)?|twintails?|pigtails?|ahoge)(?:[\s-]+(?:{_HAIR_MOD}|{_COLOR_PHRASE}))*[\s-]+hair"
    rf"|(?:twin-?tails|twintails|ahoge)"
    rf")\b",
    re.IGNORECASE,
)

_EYE_MOD = (
    r"(?:bright|glowing|luminous|piercing|soft|pale|deep|dark|light|sharp|large|"
    r"sparkling|wide|narrow|vivid|striking)"
)

EYE_TRAIT_RE = re.compile(
    rf"\b(?:"
    rf"(?:{_EYE_MOD}[\s-]+)*(?:heterochromatic|bicolor|two-tone|dual-tone|odd-colored|gradient|mismatched)"
    rf"(?:[\s-]+(?:{_COLOR_PHRASE}|and|to|with|/))*[\s-]+(?:eyes|irises|pupils)"
    rf"|(?:{_EYE_MOD}[\s-]+)*{_COLOR_PHRASE}[\s-]+(?:eyes|irises|pupils)"
    rf"|(?:{_EYE_MOD}[\s-]+)*(?:{_COLOR_PHRASE}|heterochromatic|bicolor|odd|mismatched)[\s-]+eyed"
    rf")\b",
    re.IGNORECASE,
)

# Combined alias for downstream callers/tests
HAIR_EYE_RE = re.compile(f"(?:{HAIR_TRAIT_RE.pattern})|(?:{EYE_TRAIT_RE.pattern})", re.IGNORECASE)

# Note: `neon` is intentionally excluded from _HALO_MOD to protect optical `neon halo`
_HALO_MOD = (
    rf"(?:floating|glowing|luminous|holographic|geometric|broken|cracked|"
    rf"spinning|hovering|bright|pale|dark|delicate|thin|ring-shaped|{_COLOR_CORE})"
)

FANTASY_TRAIT_RE = re.compile(
    rf"\b(?:"
    rf"(?<!lens\s)(?<!light\s)(?<!sun\s)(?<!bokeh\s)(?<!backlit\s)(?<!optical\s)(?<!atmospheric\s)(?<!neon\s)(?<!warm\s)"
    rf"(?:{_HALO_MOD}[\s-]+)*halos?(?!\s+(?:of\s+(?:light|sunlight|mist|fog|glare|glow|dust)|around\b))"
    rf"|(?:(?:fluffy|pointed|long|twitching|small|large|curved|black|red|dark|{_COLOR_CORE})[\s-]+)*"
    rf"(?:fox|cat|wolf|dog|bunny|rabbit|kemonomimi|neko|kitsune|animal|elf|elven|demon|demonic|devil|devilish|imp|succubus|dragon|bear|deer|sheep|ram|goat|horse|mouse|bat|oni)[\s-]+(?:ears|tails?|horns)"
    rf"|(?:(?:large|small|feathered|glowing|translucent|dark|mechanical|cybernetic|{_COLOR_CORE})[\s-]+)*"
    rf"(?:angel(?:ic)?|demon(?:ic)?|devil|dragon|bat|fairy|butterfly|feathered|mechanical|cybernetic)[\s-]+wings"
    rf")\b",
    re.IGNORECASE,
)

# Unconditional booru / quality tag-soup terms
TAG_SOUP_RE = re.compile(
    r"\b(?:"
    r"masterpiece|best\s+quality|high\s+quality|ultra[- ]?detailed|extremely\s+detailed|"
    r"absurdres|highres|newest|anime(?:[- ]style)?|1girl|1boy|2girls|2boys|"
    r"official\s+art|pixiv|danbooru|score_\d+(?:_up)?|source_anime|"
    r"trending\s+on\s+artstation|8k\s+uhd|4k\s+uhd"
    r")\b",
    re.IGNORECASE,
)

# Context-sensitive tag-soup terms (`solo` / `latest`) that must not corrupt natural still-life prose
CONTEXT_TAG_SOUP_SOLO_RE = re.compile(
    r"(?:^|(?<=,\s)|(?<=,)|(?<=;\s)|(?<=;))\s*solo\b(?=\s*(?:[,;]|$))",
    re.IGNORECASE,
)
CONTEXT_TAG_SOUP_LATEST_RE = re.compile(
    r"(?:^|(?<=,\s)|(?<=,)|(?<=;\s)|(?<=;))\s*latest\b(?=\s*(?:[,;]|$))",
    re.IGNORECASE,
)

IP_PROPER_RE = re.compile(
    r"\b(?:"
    r"(?:from|in|of)\s+(?:"
    r"Blue\s+Archive|Genshin\s+Impact|Honkai(?:\s*:\s*|\s+)Star\s+Rail|Honkai\s+Impact(?:\s*3rd)?|"
    r"Arknights|Fate(?:/Grand\s+Order|/Stay\s+Night|/Zero)?|Azur\s+Lane|Girls'?\s*Frontline|"
    r"Nikke|Zenless\s+Zone\s+Zero|Wuthering\s+Waves|Touhou(?:\s+Project)?|Vocaloid|Hololive|"
    r"Nijisanji|Neon\s+Genesis\s+Evangelion|Evangelion|Chainsaw\s+Man|Jujutsu\s+Kaisen|"
    r"Demon\s+Slayer|Attack\s+on\s+Titan|Spy\s*x\s*Family|Bocchi\s+the\s+Rock|Frieren|"
    r"Oshi\s+no\s+Ko|Uma\s+Musume|Love\s+Live|Idolmaster|Persona\s*[345]|Final\s+Fantasy|"
    r"NieR(?::?\s*Automata)?|Project\s+Sekai|Lycoris\s+Recoil|Cyberpunk\s+Edgerunners"
    r")"
    r"|Blue\s+Archive|Genshin\s+Impact|Honkai(?:\s*:\s*|\s+)Star\s+Rail|Honkai\s+Impact(?:\s*3rd)?|"
    r"Arknights|Fate/Grand\s+Order|Azur\s+Lane|Girls'?\s*Frontline|Zenless\s+Zone\s+Zero|"
    r"Wuthering\s+Waves|Touhou(?:\s+Project)?|Vocaloid|Hololive|Nijisanji|Evangelion|"
    r"Kivotos|Schale|Millennium\s+Science\s+School|Trinity\s+General\s+School|Gehenna\s+Academy|"
    r"Abydos(?:\s+High\s+School)?|Hyakkiyako|Shanhaijing|Valkyrie\s+Police|Arius\s+Squad|"
    r"SRT\s+Special\s+Academy|Rhodes\s+Island|Chaldea|Mondstadt|Liyue|Inazuma|Sumeru|Fontaine|Penacony|Belobog|"
    r"U\.?A\.?\s+High(?:\s+School)?|Hogwarts"
    r")\b",
    re.IGNORECASE,
)

UNIFORM_RE = re.compile(
    r"\b(?:"
    r"(?:(?:navy|white|black|dark|plaid|pleated|sailor|japanese|anime|classic|traditional|summer|winter)[\s-]+)*"
    r"(?:sailor\s+school\s+uniform|school\s+uniform|academy\s+uniform|blazer\s+uniform|jk\s+uniform|serafuku|sailor\s+uniform)"
    r"|(?:(?:navy|white|black|dark|blue|red|classic|crisp)[\s-]+)*sailor[\s-]+collar(?:ed)?(?:\s+(?:blouse|shirt|top|dress))?"
    r"|(?:(?:short|mini|navy|white|black|dark|red|blue|green|grey|gray|brown|crimson|classic)[\s-]+)*"
    r"(?:pleated[\s-]+plaid|plaid[\s-]+pleated|pleated[\s-]+tartan|tartan[\s-]+pleated|pleated[\s-]+checkered|checkered[\s-]+pleated|pleated[\s-]+school|school[\s-]+pleated)[\s-]+skirt"
    r")\b",
    re.IGNORECASE,
)
OUTFIT_RE = UNIFORM_RE

CHAR_CUE_RE = re.compile(
    r"\b(?:cosplay(?:ing)?\s+as|character\s+named|dressed\s+as)\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2}\b"
    r"|(?:by\s+(?:artist\s+)?@[A-Za-z0-9_.-]+)"
)

SUBJECT_GROUP_RE = re.compile(
    r"\b(?:"
    r"a\s+group\s+of\s+(?:young\s+)?(?:people|students|friends|girls|boys|women|men|characters|figures)"
    r"|(?:two|three|four|several|multiple)\s+(?:young\s+)?(?:women|men|girls|boys|students|friends|figures|people|characters)"
    r"|the\s+(?:students|friends|group|crowd)"
    r")\b",
    re.IGNORECASE,
)

SUBJECT_SINGLE_RE = re.compile(
    r"\b(?:(?:a|an|the)\s+)?"
    r"(?:(?:young|petite|tall|slender|lone|solitary|teenage|high-?school|school|cute|pretty|handsome|mysterious|stylish|cheerful|quiet)\s+)*"
    r"(?:woman|man|girl|boy|student|schoolgirl|schoolboy|maiden|lady|figure|person|character|protagonist|warrior|knight|mage|witch|idol|nurse|maid|detective|office\s+worker)\b(?!-)",
    re.IGNORECASE,
)

_CLAUSE_VERB_LOOKAHEAD = (
    r"(?:is|are|was|were|has|have|had|"
    r"stands?|standing|sits?|sitting|leans?|leaning|holds?|holding|"
    r"looks?|looking|gazes?|gazing|stares?|staring|smiles?|smiling|"
    r"walks?|walking|runs?|running|carries?|carrying|points?|pointing|"
    r"raises?|raising|reaches?|reaching|turns?|turning|poses?|posing|"
    r"kneels?|kneeling|crouches?|crouching|lies?|lying|floats?|floating|"
    r"flies?|flying|leaps?|leaping|jumps?|jumping|wears?|wearing)\b"
)


def _load_list(path: Path) -> List[dict]:
    if not path.is_file():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"{path.name} must contain a JSON array")
    return data


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    lock_fh = None
    if fcntl is not None:
        try:
            lock_fh = open(path.parent / f".{path.name}.lock", "a+", encoding="utf-8")
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
        except OSError:
            if lock_fh is not None:
                try:
                    lock_fh.close()
                except OSError:
                    pass
                lock_fh = None
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp_bank_", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.remove(tmp_name)
        raise
    finally:
        if lock_fh is not None:
            try:
                if fcntl is not None:
                    fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                lock_fh.close()
            except OSError:
                pass


def _validate_spatial_slots(slots, tag: str) -> List[str]:
    errs: List[str] = []
    if not isinstance(slots, list):
        return [f"{tag}: spatial_slots must be a list"]
    for idx, sl in enumerate(slots):
        if not isinstance(sl, dict):
            errs.append(f"{tag}: slot[{idx}] must be an object")
            continue
        role = sl.get("role")
        if role is not None and (not isinstance(role, str) or not role.strip()):
            errs.append(f"{tag}: slot[{idx}] invalid role {role!r}")
        zl = sl.get("z_layer")
        if zl is not None and (isinstance(zl, bool) or not isinstance(zl, int) or zl < 0):
            errs.append(f"{tag}: slot[{idx}] invalid z_layer {zl!r}")
        bb = sl.get("bbox_norm")
        if not (
            isinstance(bb, list)
            and len(bb) == 4
            and all(type(v) in (int, float) and math.isfinite(float(v)) for v in bb)
        ):
            errs.append(f"{tag}: slot[{idx}] invalid bbox_norm {bb}")
        else:
            x1, y1, x2, y2 = bb
            if not (0.0 <= x1 < x2 <= 1.0 and 0.0 <= y1 < y2 <= 1.0):
                errs.append(f"{tag}: slot[{idx}] bbox_norm out of [0,1] bounds: {bb}")
    return errs


def validate_entry(entry: dict, origin: str = "user", strict_v7: bool = False) -> List[str]:
    errs: List[str] = []
    if not isinstance(entry, dict):
        return [f"{origin}: entry must be a JSON object"]
    eid = entry.get("id", "<missing-id>")
    tag = f"{origin}:{eid}" if origin else str(eid)

    is_legacy = (not strict_v7) and ("name" in entry and "pool" in entry and "title" not in entry)
    if is_legacy:
        for k in ("id", "name", "pool", "caption_blueprint"):
            if not entry.get(k):
                errs.append(f"{tag}: missing required legacy field '{k}'")
        if entry.get("pool") not in VALID_LANES:
            errs.append(f"{tag}: invalid legacy pool '{entry.get('pool')}'")
    else:
        for k in USER_REQUIRED_FIELDS:
            val = entry.get(k)
            if k == "tags":
                if not isinstance(val, list):
                    errs.append(f"{tag}: missing or invalid required field 'tags'")
            elif not isinstance(val, str) or not val.strip():
                errs.append(f"{tag}: missing or invalid required field '{k}'")
        lane = entry.get("lane")
        if not isinstance(lane, str) or lane not in VALID_LANES:
            errs.append(f"{tag}: invalid lane '{lane}' (expected one of {sorted(VALID_LANES)})")
        tags = entry.get("tags")
        if isinstance(tags, list):
            if not tags or not all(isinstance(t, str) and t.strip() for t in tags):
                errs.append(f"{tag}: tags must be a non-empty list of non-empty strings")

    # Optional canvas check if present
    if entry.get("canvas") is not None:
        canvas = str(entry.get("canvas", ""))
        if not re.match(r"^\d+x\d+$", canvas):
            errs.append(f"{tag}: canvas '{canvas}' must match WxH with ASCII 'x'")

    # Optional spatial_slots check if present
    if entry.get("spatial_slots") is not None:
        errs.extend(_validate_spatial_slots(entry["spatial_slots"], tag))

    # Optional extension fields: rating (1-5 float/int) and uses (non-negative int)
    if entry.get("rating") is not None:
        r = entry["rating"]
        if isinstance(r, bool) or not isinstance(r, (int, float)) or not math.isfinite(float(r)) or not (1.0 <= float(r) <= 5.0):
            errs.append(f"{tag}: rating must be a number in [1, 5] (got {r!r})")

    if entry.get("uses") is not None:
        u = entry["uses"]
        if isinstance(u, bool) or not isinstance(u, int) or u < 0:
            errs.append(f"{tag}: uses must be a non-negative integer (got {u!r})")

    # Generic placeholder check
    bp = str(entry.get("caption_blueprint", ""))
    if not any(tok in bp for tok in SUBJECT_PLACEHOLDERS):
        errs.append(
            f"{tag}: caption_blueprint must include a de-characterized subject placeholder "
            f"({', '.join(SUBJECT_PLACEHOLDERS)})"
        )

    # Generic keyword hygiene check (excluding provenance)
    body_blob = json.dumps({k: v for k, v in entry.items() if k != "provenance"}, ensure_ascii=False)
    banned_hits = sorted(set(m.lower() for m in GENERIC_BANNED_RE.findall(body_blob)))
    if banned_hits:
        errs.append(f"{tag}: disallowed generic quality/tag-soup keywords {banned_hits}")

    # Release-safety & container-path check across entire entry
    full_blob = json.dumps(entry, ensure_ascii=False)
    zip_hits = sorted(set(m.lower() for m in ZIP_BAD_RE.findall(full_blob)))
    if zip_hits:
        errs.append(f"{tag}: forbidden release safety terms {zip_hits}")
    if re.search(r"/working_[a-z]+/", full_blob):
        errs.append(f"{tag}: raw container path found")

    return errs


# ── Desensitization Engine (v7.1) ───────────────────────────────────────────
def _cleanup_desensitized_text(text: str) -> str:
    m = re.escape(_REMOVED_MARK)
    det = r"(?:a|an|the|her|his|their)"
    prep = r"(with|wearing|sporting|featuring|having)"

    # 1. Strip dangling spatial suffixes tied to removed halos/wings/ears first (e.g. "<RM> above her head")
    text = re.sub(
        rf"{m}\s+(?:above|behind|over|on|at|around)\s+(?:her|his|their|the)\s+(?:head|back|shoulders|ears|temples)",
        _REMOVED_MARK,
        text,
        flags=re.IGNORECASE,
    )

    # 2. Collapse consecutive removed markers separated by commas / connectors
    text = re.sub(
        rf"{m}(?:\s*(?:,|and|&)\s*(?:{det}\s+)?{m})+",
        _REMOVED_MARK,
        text,
        flags=re.IGNORECASE,
    )

    # 3a. Preserve preposition when a valid remaining noun phrase follows `<prep> <RM> and/<comma> <kept_NP>`
    #     e.g. "with <RM> and a warm smile" -> "with a warm smile"
    #     e.g. "wearing <RM> and white sneakers" -> "wearing white sneakers"
    text = re.sub(
        rf"\b{prep}\s+(?:{det}\s+)?{m}\s*(?:,?\s*(?:and|&)|,)\s+(?!{_CLAUSE_VERB_LOOKAHEAD})(?=[A-Za-z\[])",
        r"\1 ",
        text,
        flags=re.IGNORECASE,
    )

    # 3b. When `<prep> <RM> and <verb/participle>` remains (e.g. "wearing <RM> and holding a book"),
    #     drop `<prep> <RM> and` so the remaining clause flows cleanly ("holding a book")
    text = re.sub(
        rf"\b{prep}\s+(?:{det}\s+)?{m}\s*,?\s*(?:and|&)\s+(?={_CLAUSE_VERB_LOOKAHEAD})",
        "",
        text,
        flags=re.IGNORECASE,
    )

    # 3c. Remove prepositional phrases whose entire object was removed (e.g. "with <RM>" before verb/punct/end)
    text = re.sub(
        rf"\b{prep}\s+(?:{det}\s+)?{m}(?=\s*(?:[,.;:!?]|$|{_CLAUSE_VERB_LOOKAHEAD}|in\b|on\b|at\b|by\b|under\b|over\b|near\b|from\b|to\b|against\b|beside\b|behind\b|inside\b|outside\b))",
        "",
        text,
        flags=re.IGNORECASE,
    )

    # 4. Remove trailing `and <RM>` / `, and <RM>` after a kept noun phrase
    #    e.g. "with a warm smile and <RM>" -> "with a warm smile"
    text = re.sub(
        rf"(?:\s*,\s*|\s+)(?:and|&)\s+(?:{det}\s+)?{m}",
        "",
        text,
        flags=re.IGNORECASE,
    )

    # 5. Remove leading `<RM> and` / `<RM>,` when followed by remaining text
    text = re.sub(
        rf"(?:^|(?<=[.!?]\s)|(?<=,\s))(?:{det}\s+)?{m}\s*(?:,|and|&)\s+",
        "",
        text,
        flags=re.IGNORECASE,
    )

    # 6. Remove determiner + <RM> only when <RM> is not modifying a following word (keeps "A <RM> girl" -> "A girl")
    text = re.sub(
        rf"\b{det}\s+{m}(?=\s*(?:[,.;:!?]|$))",
        "",
        text,
        flags=re.IGNORECASE,
    )

    # 7. Strip any remaining <RM> markers (and commas solely separating removed pre-nominal modifiers)
    text = re.sub(rf"{m}\s*,\s*", " ", text)
    text = text.replace(_REMOVED_MARK, "")

    # 8. Clean dangling connectors & repeated punctuation
    text = re.sub(r"\s*,\s*(?:and|&)\s*(?=[,.;!?]|$)", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\b(?:and|&)\s*(?=[,.;!?]|$)", "", text, flags=re.IGNORECASE)
    text = re.sub(r"(?:^|(?<=[.!?]))\s*(?:,|and|&)\s+", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"\(\s*\)", "", text)
    text = re.sub(r"\s+([,.;:!?])", r"\1", text)
    text = re.sub(r"(?:,\s*){2,}", ", ", text)
    text = re.sub(r"\s{2,}", " ", text)
    text = text.strip(" ,;")
    return text


def desensitize_text(text: str) -> Tuple[str, List[Dict[str, str]], List[str]]:
    """Run structured desensitization on an English caption/blueprint string."""
    replacements: List[Dict[str, str]] = []
    warnings: List[str] = []
    work = text

    def _strip_pattern(pattern: re.Pattern, category: str) -> int:
        nonlocal work
        count = 0

        def _repl(match: re.Match) -> str:
            nonlocal count
            orig = match.group(0).strip()
            if orig:
                count += 1
                replacements.append({
                    "category": category,
                    "original": orig,
                    "replacement": "",
                })
            return _REMOVED_MARK

        work = pattern.sub(_repl, work)
        return count

    unambiguous_tag_soup_hits = _strip_pattern(TAG_SOUP_RE, "tag_soup")
    has_person_subject = bool(SUBJECT_GROUP_RE.search(work) or SUBJECT_SINGLE_RE.search(work))
    if unambiguous_tag_soup_hits > 0:
        _strip_pattern(CONTEXT_TAG_SOUP_LATEST_RE, "tag_soup")
        _strip_pattern(CONTEXT_TAG_SOUP_SOLO_RE, "tag_soup")
    elif has_person_subject:
        _strip_pattern(CONTEXT_TAG_SOUP_SOLO_RE, "tag_soup")

    _strip_pattern(IP_PROPER_RE, "ip_or_character")
    _strip_pattern(CHAR_CUE_RE, "ip_or_character")
    _strip_pattern(FANTASY_TRAIT_RE, "fantasy_trait")
    _strip_pattern(HAIR_TRAIT_RE, "hair_trait")
    _strip_pattern(EYE_TRAIT_RE, "eye_trait")
    _strip_pattern(UNIFORM_RE, "uniform_trait")

    cleaned = _cleanup_desensitized_text(work)

    # Ensure at least one subject placeholder exists (only inject from tag-soup when genuine tag-soup/person context)
    if cleaned and not any(tok in cleaned for tok in SUBJECT_PLACEHOLDERS):
        m_grp = SUBJECT_GROUP_RE.search(cleaned)
        m_sgl = SUBJECT_SINGLE_RE.search(cleaned)
        chosen_m = None
        chosen_tok = "[SUBJECT_1]"
        if m_grp and (not m_sgl or m_grp.start() <= m_sgl.start()):
            chosen_m = m_grp
            chosen_tok = "[SUBJECT_GROUP]"
        elif m_sgl:
            chosen_m = m_sgl
            chosen_tok = "[SUBJECT_1]"

        if chosen_m:
            orig = chosen_m.group(0)
            cleaned = cleaned[: chosen_m.start()] + chosen_tok + cleaned[chosen_m.end() :]
            replacements.append({
                "category": "subject_placeholder",
                "original": orig,
                "replacement": chosen_tok,
            })
        else:
            removed_tags = {r["original"].lower() for r in replacements if r["category"] == "tag_soup"}
            if removed_tags & {"2girls", "2boys"}:
                cleaned = f"[SUBJECT_GROUP], {cleaned}"
                replacements.append({
                    "category": "subject_placeholder",
                    "original": "<inferred_from_tag_soup>",
                    "replacement": "[SUBJECT_GROUP]",
                })
            elif (removed_tags & {"1girl", "1boy"}) or ("solo" in removed_tags and unambiguous_tag_soup_hits > 0):
                cleaned = f"[SUBJECT_1], {cleaned}"
                replacements.append({
                    "category": "subject_placeholder",
                    "original": "<inferred_from_tag_soup>",
                    "replacement": "[SUBJECT_1]",
                })
            else:
                warnings.append(
                    "脱敏后仍缺少主体占位符（[SUBJECT_1] / [SUBJECT_GROUP]），且未自动识别到人物主语，请人工补入占位符。"
                )

    # Check if any banned terms still remain
    leftover_banned = sorted(set(m.lower() for m in GENERIC_BANNED_RE.findall(cleaned)))
    if leftover_banned:
        warnings.append(f"仍检测到残余质量/标签词：{leftover_banned}")

    return cleaned, replacements, warnings


def _build_slim_desensitized_entry(entry: dict, after_text: str) -> dict:
    """Project a desensitized card to the slim 5+2 schema, stripping raw caption/summary fields."""
    slim: Dict[str, Any] = {}
    raw_id = entry.get("id")
    if isinstance(raw_id, str) and raw_id.strip():
        slim["id"] = raw_id.strip()

    raw_title = entry.get("title") or entry.get("name")
    if isinstance(raw_title, str) and raw_title.strip():
        slim["title"] = raw_title.strip()
    elif slim.get("id"):
        slim["title"] = slim["id"]
    else:
        slim["title"] = "Untitled Blueprint"

    raw_lane = entry.get("lane") or entry.get("pool")
    slim["lane"] = raw_lane if raw_lane in VALID_LANES else "story"
    slim["caption_blueprint"] = after_text

    if isinstance(entry.get("tags"), list):
        clean_tags = [
            t.strip() for t in entry["tags"]
            if isinstance(t, str) and t.strip() and not GENERIC_BANNED_RE.search(t) and not TAG_SOUP_RE.search(t)
        ]
        slim["tags"] = clean_tags or ["scene"]
    else:
        slim["tags"] = ["scene"]

    for opt_key in DESENSITIZED_OPTIONAL_FIELDS:
        if entry.get(opt_key) is not None:
            slim[opt_key] = copy.deepcopy(entry[opt_key])

    return slim


def desensitize_entry(entry: dict, idx: int = 0) -> Dict[str, Any]:
    """Desensitize a single draft/card dict into a clean 5+2 skeleton entry ready for `add`."""
    eid = str(entry.get("id") or f"item[{idx}]")
    warnings: List[str] = []

    source_field: Optional[str] = None
    before_text = ""
    if isinstance(entry.get("caption_blueprint"), str) and entry["caption_blueprint"].strip():
        source_field = "caption_blueprint"
        before_text = entry["caption_blueprint"]
    elif isinstance(entry.get("summary"), dict) and isinstance(entry["summary"].get("caption"), str) and entry["summary"]["caption"].strip():
        source_field = "summary.caption"
        before_text = entry["summary"]["caption"]
    elif isinstance(entry.get("caption"), str) and entry["caption"].strip():
        source_field = "caption"
        before_text = entry["caption"]

    if not source_field:
        warnings.append("未找到可脱敏的 caption_blueprint / caption / summary.caption 字段。")
        return {
            "id": eid,
            "source_field": None,
            "before": "",
            "after": "",
            "changed": False,
            "replacements": [],
            "warnings": warnings,
            "entry": _build_slim_desensitized_entry(entry, ""),
        }

    after_text, replacements, text_warnings = desensitize_text(before_text)
    warnings.extend(text_warnings)
    slim_out = _build_slim_desensitized_entry(entry, after_text)

    if source_field != "caption_blueprint":
        warnings.append(f"已从 '{source_field}' 自动提取并写入 'caption_blueprint'，已剥离原始未脱敏字段。")

    text_changed = before_text != after_text
    schema_extracted = (source_field != "caption_blueprint") or ("caption" in entry) or ("summary" in entry)
    return {
        "id": eid,
        "source_field": source_field,
        "before": before_text,
        "after": after_text,
        "text_changed": text_changed,
        "schema_extracted": schema_extracted,
        "changed": text_changed or schema_extracted,
        "replacements": replacements,
        "warnings": warnings,
        "entry": slim_out,
    }


def _resolve_mutable_bank_path(bank_arg: str, target_id: str, action_label: str) -> Tuple[Optional[Path], Optional[str]]:
    """Resolve target bank path for `rate`/`bump`, strictly protecting starter_bank.json."""
    if bank_arg == "starter":
        return None, f"[{action_label} BLOCKED] 内置种子库 starter_bank.json 受保护，禁止修改：{target_id}"
    if bank_arg == "user":
        return USER_PATH, None
    custom_path = Path(bank_arg).resolve()
    if custom_path == STARTER_PATH.resolve():
        return None, f"[{action_label} BLOCKED] 内置种子库 starter_bank.json 受保护，禁止修改：{target_id}"
    return custom_path, None


def cmd_desensitize(args: argparse.Namespace) -> int:
    src_path = Path(args.json_file)
    if not src_path.is_file():
        print(f"[DESENSITIZE FAIL] 文件不存在: {src_path}", file=sys.stderr)
        return 1
    try:
        raw = json.loads(src_path.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"[DESENSITIZE FAIL] JSON 解析失败: {exc}", file=sys.stderr)
        return 1

    is_single = isinstance(raw, dict)
    if is_single:
        items = [raw]
    elif isinstance(raw, list):
        items = raw
    else:
        print("[DESENSITIZE FAIL] 输入 JSON 必须是对象或对象数组", file=sys.stderr)
        return 1

    results: List[Dict[str, Any]] = []
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            print(f"[DESENSITIZE FAIL] item[{idx}] 不是 JSON 对象", file=sys.stderr)
            return 1
        results.append(desensitize_entry(item, idx=idx))

    out_payload: Any = results[0]["entry"] if is_single else [r["entry"] for r in results]

    if args.out:
        _atomic_write_json(Path(args.out), out_payload)
    if args.apply:
        _atomic_write_json(src_path, out_payload)

    if args.json:
        json_out = results[0] if is_single else results
        print(json.dumps(json_out, ensure_ascii=False, indent=2))
        return 0

    print(f"=== 结构化脱敏报告（共 {len(results)} 条）===")
    for r in results:
        status = "已脱敏" if r["changed"] else "无变更"
        print(f"\n[{r['id']}] source={r['source_field'] or '-'} | {status} | 替换={len(r['replacements'])} | 警告={len(r['warnings'])}")
        for rep in r["replacements"]:
            target_disp = rep["replacement"] if rep["replacement"] else "<REMOVED>"
            print(f"  - [{rep['category']}] {rep['original']!r} -> {target_disp}")
        if r["changed"]:
            print(f"  Before: {r['before']}")
            print(f"  After : {r['after']}")
        for w in r["warnings"]:
            print(f"  ! 警告: {w}")

    if args.out:
        print(f"\n[WRITE] 已原子写出至: {args.out}")
    if args.apply:
        print(f"\n[APPLY] 已原地覆写: {src_path}")
    return 0


def cmd_rate(args: argparse.Namespace) -> int:
    score = args.score
    if not math.isfinite(score) or not (1.0 <= score <= 5.0):
        print(f"[RATE FAIL] --score 必须在 1 到 5 之间（当前={score}）", file=sys.stderr)
        return 1

    bank_path, block_err = _resolve_mutable_bank_path(args.bank, args.id, "RATE")
    if block_err or bank_path is None:
        print(block_err, file=sys.stderr)
        return 1

    entries = _load_list(bank_path)
    target_idx = next((i for i, e in enumerate(entries) if e.get("id") == args.id), None)
    if target_idx is None:
        if args.bank == "user":
            starter_ids = {e.get("id") for e in _load_list(STARTER_PATH)}
            if args.id in starter_ids:
                print(f"[RATE BLOCKED] 内置种子库 starter_bank.json 受保护，禁止修改：{args.id}", file=sys.stderr)
                return 1
        print(f"[RATE FAIL] {bank_path.name} 中未找到指定 ID：{args.id}", file=sys.stderr)
        return 1

    entry = dict(entries[target_idx])
    old_rating = entry.get("rating")
    new_rating = round(float(score), 2)
    entry["rating"] = new_rating

    errs = validate_entry(entry, origin=bank_path.stem, strict_v7=False)
    if errs:
        print(f"[RATE BLOCKED] 更新后校验未通过：{errs}", file=sys.stderr)
        return 1

    entries[target_idx] = entry
    _atomic_write_json(bank_path, entries)
    title = entry.get("title") or entry.get("name") or args.id
    print(f"[RATE PASS] {args.id} ({title}) rating: {old_rating} -> {new_rating} ({bank_path.name})")
    return 0


def cmd_bump(args: argparse.Namespace) -> int:
    if args.delta < 1:
        print(f"[BUMP FAIL] --delta 必须为正整数（当前={args.delta}）", file=sys.stderr)
        return 1

    bank_path, block_err = _resolve_mutable_bank_path(args.bank, args.id, "BUMP")
    if block_err or bank_path is None:
        print(block_err, file=sys.stderr)
        return 1

    entries = _load_list(bank_path)
    target_idx = next((i for i, e in enumerate(entries) if e.get("id") == args.id), None)
    if target_idx is None:
        if args.bank == "user":
            starter_ids = {e.get("id") for e in _load_list(STARTER_PATH)}
            if args.id in starter_ids:
                print(f"[BUMP BLOCKED] 内置种子库 starter_bank.json 受保护，禁止修改：{args.id}", file=sys.stderr)
                return 1
        print(f"[BUMP FAIL] {bank_path.name} 中未找到指定 ID：{args.id}", file=sys.stderr)
        return 1

    entry = dict(entries[target_idx])
    old_uses = entry.get("uses")
    base_uses = int(old_uses) if isinstance(old_uses, int) and not isinstance(old_uses, bool) and old_uses >= 0 else 0
    new_uses = base_uses + args.delta
    entry["uses"] = new_uses

    errs = validate_entry(entry, origin=bank_path.stem, strict_v7=False)
    if errs:
        print(f"[BUMP BLOCKED] 更新后校验未通过：{errs}", file=sys.stderr)
        return 1

    entries[target_idx] = entry
    _atomic_write_json(bank_path, entries)
    title = entry.get("title") or entry.get("name") or args.id
    print(f"[BUMP PASS] {args.id} ({title}) uses: {old_uses} -> {new_uses} ({bank_path.name})")
    return 0


def cmd_stats(args: argparse.Namespace) -> int:
    starter = _load_list(STARTER_PATH)
    user = _load_list(USER_PATH)
    combined = starter + user

    def _fmt(name: str, items: List[dict], path: Path) -> str:
        kb = path.stat().st_size / 1024 if path.is_file() else 0.0
        lanes = dict(Counter(e.get("lane") or e.get("pool") for e in items))
        return f"  {name:<10}: {len(items):>3} 条 ({kb:>5.1f} KB) | lanes={lanes}"

    print("=== prompt-craft v11.0 双层骨架库统计 ===")
    print(_fmt("starter", starter, STARTER_PATH))
    print(_fmt("user", user, USER_PATH))
    total_kb = (
        (STARTER_PATH.stat().st_size if STARTER_PATH.is_file() else 0)
        + (USER_PATH.stat().st_size if USER_PATH.is_file() else 0)
    ) / 1024
    print(f"  {'TOTAL':<10}: {len(combined):>3} 条 ({total_kb:>5.1f} KB)")
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    rows: List[Tuple[str, dict]] = []
    if args.source in ("all", "starter"):
        rows.extend(("starter", e) for e in _load_list(STARTER_PATH))
    if args.source in ("all", "user"):
        rows.extend(("user", e) for e in _load_list(USER_PATH))

    shown = 0
    for src, e in rows:
        item_lane = e.get("lane")
        item_pool = e.get("pool")
        lane_val = item_lane or item_pool or "-"
        if args.lane != "all" and args.lane not in (item_lane, item_pool):
            continue
        title = e.get("title") or e.get("name") or "<untitled>"
        tags = e.get("tags")
        tag_str = f" | tags={','.join(tags)}" if isinstance(tags, list) and tags else ""
        print(f"[{src:<7}] {str(e.get('id')):<6} | {lane_val:<8} | {title}{tag_str}")
        shown += 1
    print(f"--- 共 {shown} 条 ---")
    return 0


def cmd_search(args: argparse.Namespace) -> int:
    rows: List[Tuple[str, dict]] = []
    if args.source in ("all", "starter"):
        rows.extend(("starter", e) for e in _load_list(STARTER_PATH))
    if args.source in ("all", "user"):
        rows.extend(("user", e) for e in _load_list(USER_PATH))

    tag_q = args.tag.strip().lower() if args.tag else None
    text_q = args.query.strip().lower() if args.query else None

    matched: List[Tuple[str, dict]] = []
    for src_name, e in rows:
        item_lane = e.get("lane")
        item_pool = e.get("pool")
        if args.lane != "all" and args.lane not in (item_lane, item_pool):
            continue
        if tag_q:
            tags = [str(t).lower() for t in (e.get("tags") or [])]
            if tag_q not in tags:
                continue
        if text_q:
            blob = " ".join([
                str(e.get("id", "")),
                str(e.get("title") or e.get("name") or ""),
                str(e.get("caption_blueprint", "")),
                " ".join(str(t) for t in (e.get("tags") or [])),
            ]).lower()
            if text_q not in blob:
                continue
        matched.append((src_name, e))

    if args.json:
        print(json.dumps([{"_bank": s, **e} for s, e in matched], ensure_ascii=False, indent=2))
        return 0

    for src_name, e in matched:
        lane_val = e.get("lane") or e.get("pool") or "-"
        title = e.get("title") or e.get("name") or "<untitled>"
        tags = e.get("tags")
        tag_str = f" | tags={','.join(tags)}" if isinstance(tags, list) and tags else ""
        print(f"[{src_name:<7}] {str(e.get('id')):<6} | {lane_val:<8} | {title}{tag_str}")
    print(f"--- 命中 {len(matched)} 条 ---")
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    starter = _load_list(STARTER_PATH)
    user = _load_list(USER_PATH)
    errs: List[str] = []

    seen_ids = set()
    seen_refs = set()
    for src, items in (("starter", starter), ("user", user)):
        for e in items:
            errs.extend(validate_entry(e, origin=src, strict_v7=False))
            eid = e.get("id")
            if eid in seen_ids:
                errs.append(f"{src}:{eid}: duplicate id across banks")
            seen_ids.add(eid)
            prov = e.get("provenance") or {}
            ref = prov.get("ref_url") or prov.get("ref_img") or ""
            if isinstance(ref, str) and ref.startswith("http"):
                if ref in seen_refs:
                    errs.append(f"{src}:{eid}: duplicate ref URL {ref}")
                seen_refs.add(ref)

    if errs:
        print(f"[VALIDATE FAIL] 发现 {len(errs)} 项问题：", file=sys.stderr)
        for err in errs:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print(
        f"[VALIDATE PASS] starter={len(starter)} + user={len(user)} "
        f"(合计 {len(starter) + len(user)} 条) · 0 错误"
    )
    print(f"  {DESENSITIZE_TIP}")
    return 0


def _next_user_id(existing_ids: set) -> str:
    n = 1
    while f"U{n:02d}" in existing_ids:
        n += 1
    return f"U{n:02d}"


def cmd_add(args: argparse.Namespace) -> int:
    src_path = Path(args.json_file)
    if not src_path.is_file():
        print(f"[ADD FAIL] 文件不存在: {src_path}", file=sys.stderr)
        return 1
    try:
        raw = json.loads(src_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[ADD FAIL] JSON 读取/解析失败: {exc}", file=sys.stderr)
        return 1
    incoming = raw if isinstance(raw, list) else [raw]

    starter = _load_list(STARTER_PATH)
    user = _load_list(USER_PATH)
    existing_ids = {e.get("id") for e in starter + user}
    existing_refs = {
        (e.get("provenance") or {}).get("ref_url") or (e.get("provenance") or {}).get("ref_img")
        for e in starter + user
    }
    existing_refs.discard("")
    existing_refs.discard(None)

    added_ids: List[str] = []
    all_errs: List[str] = []
    to_append: List[dict] = []

    for idx, item in enumerate(incoming):
        if not isinstance(item, dict):
            all_errs.append(f"item[{idx}]: must be a JSON object")
            continue
        ec = dict(item)
        if isinstance(ec.get("canvas"), str):
            ec["canvas"] = ec["canvas"].replace("×", "x")
        orig_id = ec.get("id")
        if not orig_id or orig_id in existing_ids:
            new_id = _next_user_id(existing_ids)
            if orig_id and orig_id in existing_ids:
                print(f"[WARN · ADD] ID {orig_id!r} 已存在，自动重分配为 {new_id}", file=sys.stderr)
            ec["id"] = new_id
        errs = validate_entry(ec, origin=f"incoming[{idx}]", strict_v7=True)
        if errs:
            all_errs.extend(errs)
            continue
        prov = ec.get("provenance") or {}
        ref = prov.get("ref_url") or prov.get("ref_img") or ""
        if isinstance(ref, str) and ref.strip() and ref.strip() in existing_refs:
            all_errs.append(f"incoming[{idx}]: duplicate reference already in bank: {ref}")
            continue
        existing_ids.add(ec["id"])
        if ref:
            existing_refs.add(ref)
        to_append.append(ec)
        added_ids.append(ec["id"])

    if all_errs:
        print(f"[ADD BLOCKED] 校验未通过（{len(all_errs)} 项）：", file=sys.stderr)
        for err in all_errs:
            print(f"  - {err}", file=sys.stderr)
        return 1

    user.extend(to_append)
    _atomic_write_json(USER_PATH, user)
    print(f"[ADD PASS] 已写入 user_bank.json：{added_ids}（当前 user={len(user)}，总计={len(starter) + len(user)}）")
    print(f"  {DESENSITIZE_TIP}")
    return 0


def cmd_remove(args: argparse.Namespace) -> int:
    starter = _load_list(STARTER_PATH)
    user = _load_list(USER_PATH)
    starter_ids = {e.get("id") for e in starter}
    targets = set(args.ids)

    blocked = sorted(targets & starter_ids)
    if blocked:
        print(f"[REMOVE BLOCKED] 内置种子库受保护，禁止删除：{blocked}", file=sys.stderr)
        return 1

    kept = [e for e in user if e.get("id") not in targets]
    removed_ids = [e.get("id") for e in user if e.get("id") in targets]
    missing = sorted(targets - set(removed_ids))
    if not removed_ids:
        print(f"[REMOVE FAIL] user_bank.json 中未找到指定 ID：{missing}", file=sys.stderr)
        return 1

    _atomic_write_json(USER_PATH, kept)
    msg = f"[REMOVE PASS] 已从 user_bank.json 淘汰 {removed_ids}（剩余 user={len(kept)}）"
    if missing:
        msg += f"；未找到：{missing}"
    print(msg)
    return 0


def cmd_export_public(args: argparse.Namespace) -> int:
    out_dir = Path(args.out_dir).resolve()
    if out_dir == SKILL_DIR.resolve():
        print("[EXPORT FAIL] 输出目录不能与技能源目录相同", file=sys.stderr)
        return 1

    starter = _load_list(STARTER_PATH)
    starter_errs = []
    for e in starter:
        starter_errs.extend(validate_entry(e, origin="starter", strict_v7=False))
    if starter_errs:
        print("[EXPORT BLOCKED] starter_bank.json 未通过校验：", file=sys.stderr)
        for err in starter_errs:
            print(f"  - {err}", file=sys.stderr)
        return 1

    force_overwrite = bool(getattr(args, "force", False))
    if out_dir.exists():
        if out_dir.is_file():
            print(f"[EXPORT FAIL] 目标路径是已存在的文件：{out_dir}", file=sys.stderr)
            return 1
        if any(out_dir.iterdir()) and not force_overwrite:
            print(f"[EXPORT BLOCKED] 目标目录非空：{out_dir}（如需覆写请加 --force）", file=sys.stderr)
            return 1

    def _ignore(dirpath: str, names: List[str]):
        ignored = [
            n for n in names
            if n in ("__pycache__", ".craft_state", ".DS_Store")
            or n.endswith(".pyc")
            or n.endswith(".lock")
            or n.startswith(".tmp_")
        ]
        if Path(dirpath).resolve() == REFS_DIR.resolve():
            for fname in ("user_bank.json", "skeleton_bank.json"):
                if fname in names:
                    ignored.append(fname)
        return ignored

    out_dir.parent.mkdir(parents=True, exist_ok=True)
    stage_dir = Path(tempfile.mkdtemp(prefix=".stage_export_", dir=str(out_dir.parent)))
    staged_root = stage_dir / "payload"
    try:
        shutil.copytree(SKILL_DIR, staged_root, ignore=_ignore)
        public_refs = staged_root / "references"
        public_refs.mkdir(parents=True, exist_ok=True)
        legacy_path = public_refs / "skeleton_bank.json"
        if legacy_path.exists():
            legacy_path.unlink()
        _atomic_write_json(public_refs / "user_bank.json", [])

        # Full-directory hygiene scan in staging BEFORE touching out_dir
        bad_hits = []
        total_bytes = 0
        file_count = 0
        for root_dir, _, files in os.walk(staged_root):
            for fn in files:
                p = Path(root_dir) / fn
                total_bytes += p.stat().st_size
                file_count += 1
                try:
                    txt = p.read_text(encoding="utf-8")
                except Exception:
                    continue
                m = ZIP_BAD_RE.findall(txt)
                if m:
                    bad_hits.append((str(p.relative_to(staged_root)), sorted(set(x.lower() for x in m))))
                if re.search(r"/working_[a-z]+/", txt):
                    bad_hits.append((str(p.relative_to(staged_root)), ["raw_container_path"]))

        if bad_hits:
            print(f"[EXPORT BLOCKED] 导出目录存在敏感词或绝对路径：{bad_hits}", file=sys.stderr)
            return 1

        if out_dir.exists():
            shutil.rmtree(out_dir)
        shutil.move(str(staged_root), str(out_dir))
    finally:
        if stage_dir.exists():
            shutil.rmtree(stage_dir, ignore_errors=True)

    print(
        f"[EXPORT PASS] 公开发行版已导出至 {out_dir}\n"
        f"  文件数={file_count} · 总体积={total_bytes / 1024:.1f} KB · "
        f"starter={len(starter)} 条 · user_bank.json 已重置为空数组 [] · 0 缓存"
    )
    print(f"  {DESENSITIZE_TIP}")
    return 0


# ── Idempotent Migration Engine ─────────────────────────────────────────────
TRAILING_WATERMARK_RE = re.compile(r"\s*No\s+watermarks\.?\s*$", re.IGNORECASE)

_ASPECT_FALLBACK_SIZE = {
    "portrait": "832x1248",
    "landscape": "1248x832",
    "square": "1024x1024",
    "ultrawide": "1344x768",
}

_ORIENTATION_HINTS = (
    ("ultrawide", re.compile(r"\b(?:ultrawide|21\s*:\s*9)\b", re.IGNORECASE)),
    ("square", re.compile(r"\b(?:square|1\s*:\s*1)\b", re.IGNORECASE)),
    ("landscape", re.compile(r"\b(?:landscape|horizontal)\b", re.IGNORECASE)),
    ("portrait", re.compile(r"\b(?:portrait|vertical)\b", re.IGNORECASE)),
)

EXPLICIT_MEDIUM_RE = re.compile(
    r"\b(?:photograph|photography|photo|35mm|analog\s+film|film\s+grain|film\s+still|"
    r"medium[- ]format|kodak|fuji|portra|cinestill|monochrome|black[- ]and[- ]white|"
    r"cel[- ]shaded|cel\s+shading|illustration|watercolor|gouache|oil\s+painting|"
    r"ink[- ]wash|linework|ink\s+comic|crosshatch|risograph|riso|silkscreen|"
    r"screenprint|intaglio|etching|halftone|lithograph|woodcut|collage|xerox|"
    r"photocopy|polaroid|instant[- ]film|snapshot|camcorder|vhs|gopro|digital\s+noise|"
    r"brushstrokes|painterly|anime|manga|vector|flat\s+2d\s+ink|matte\s+ink|"
    r"cotton\s+paper|laid\s+paper|cyanotype|stamp\s+print|printmaking|editorial\s+print)\b",
    re.IGNORECASE,
)


def _snap_to_32(val: int) -> int:
    """Snap a positive dimension to the nearest multiple of 32 (half-up)."""
    return max(32, ((int(val) + 16) // 32) * 32)


def _parse_wxh(value: Any) -> Optional[Tuple[int, int]]:
    if not isinstance(value, str):
        return None
    m = re.match(r"^(\d+)x(\d+)$", value.strip())
    if not m:
        return None
    return int(m.group(1)), int(m.group(2))


def _infer_ba_swap_core_fields(entry: dict) -> Dict[str, str]:
    bp = str(entry.get("caption_blueprint", ""))
    inferred_aspect = "portrait"
    for asp, pat in _ORIENTATION_HINTS:
        if pat.search(bp):
            inferred_aspect = asp
            break
    lane = entry.get("lane")
    track = lane if lane in ("light", "spatial") else ("spatial" if entry.get("spatial_slots") else "light")
    return {
        "pool": "film",
        "track": track,
        "aspect": inferred_aspect,
        "canvas": _ASPECT_FALLBACK_SIZE[inferred_aspect],
    }


def _compute_32px_size_fallback(entry: dict) -> Optional[str]:
    parsed = _parse_wxh(entry.get("size"))
    if parsed is not None:
        w, h = parsed
        if w % 32 == 0 and h % 32 == 0:
            return None
        return f"{_snap_to_32(w)}x{_snap_to_32(h)}"
    canvas_parsed = _parse_wxh(entry.get("canvas"))
    if canvas_parsed is not None:
        w, h = canvas_parsed
        return f"{_snap_to_32(w)}x{_snap_to_32(h)}"
    aspect = str(entry.get("aspect", "")).strip().lower()
    if aspect in _ASPECT_FALLBACK_SIZE:
        return _ASPECT_FALLBACK_SIZE[aspect]
    return "832x1248"


def migrate_user_entries(entries: List[dict]) -> Tuple[List[dict], Dict[str, Any]]:
    updated: List[dict] = []
    wm_stripped: List[str] = []
    ba_backfilled: List[str] = []
    for raw in entries:
        e = copy.deepcopy(raw)
        eid = str(e.get("id", "<missing-id>"))

        bp = e.get("caption_blueprint")
        if isinstance(bp, str):
            new_bp = TRAILING_WATERMARK_RE.sub("", bp).rstrip()
            if new_bp != bp:
                e["caption_blueprint"] = new_bp
                wm_stripped.append(eid)

        if eid.startswith("BA_SWAP_"):
            defaults = _infer_ba_swap_core_fields(e)
            changed_fields = False
            for k, v in defaults.items():
                if not e.get(k):
                    e[k] = v
                    changed_fields = True
            if changed_fields:
                ba_backfilled.append(eid)

        updated.append(e)

    stats = {
        "changed": len(wm_stripped) + len(ba_backfilled) > 0,
        "watermarks_stripped": wm_stripped,
        "ba_swap_backfilled": ba_backfilled,
    }
    return updated, stats


def migrate_starter_entries(
    entries: List[dict],
    tag_explicit_medium: bool = False,
) -> Tuple[List[dict], Dict[str, Any]]:
    updated: List[dict] = []
    size_fixed: List[Tuple[str, Any, str]] = []
    medium_tagged: List[str] = []
    for raw in entries:
        e = copy.deepcopy(raw)
        eid = str(e.get("id", "<missing-id>"))

        new_size = _compute_32px_size_fallback(e)
        if new_size is not None and new_size != e.get("size"):
            old_size = e.get("size")
            e["size"] = new_size
            size_fixed.append((eid, old_size, new_size))

        if tag_explicit_medium:
            bp = str(e.get("caption_blueprint", ""))
            if EXPLICIT_MEDIUM_RE.search(bp):
                tags = e.get("tags")
                if not isinstance(tags, list):
                    tags = []
                if "explicit-medium" not in tags:
                    e["tags"] = [*tags, "explicit-medium"]
                    medium_tagged.append(eid)

        updated.append(e)

    stats = {
        "changed": bool(size_fixed or medium_tagged),
        "size_fixed": size_fixed,
        "medium_tagged": medium_tagged,
    }
    return updated, stats


# ── 4-Dimension Intelligent Skeleton Recall (Mood / Composition / Angle / Lighting) ──
_RECALL_SYNONYMS: Dict[str, Tuple[str, ...]] = {
    # Mood / Atmosphere
    "孤寂": ("lonely", "solitude", "quiet", "empty", "still", "melancholy", "isolated", "alone", "calm"),
    "静谧": ("quiet", "calm", "serene", "still", "peaceful", "silent", "tranquil", "minimal"),
    "松弛": ("candid", "relaxed", "casual", "everyday", "slice", "natural", "unposed", "lazy", "daily"),
    "日常": ("daily", "everyday", "candid", "street", "convenience", "classroom", "cafe", "commute", "room"),
    "悬疑": ("eerie", "tense", "suspense", "liminal", "shadow", "dark", "ominous", "corridor", "mystery"),
    "压迫": ("oppressive", "monolithic", "looming", "claustrophobic", "towering", "massive", "dramatic"),
    "荒诞": ("absurd", "surreal", "deadpan", "ironic", "bizarre", "paradox", "offbeat"),
    "热烈": ("dynamic", "energetic", "kinetic", "rush", "motion", "burst", "vivid", "action"),
    "怀旧": ("nostalgic", "warm", "afternoon", "dusk", "sunset", "memory", "faded", "retro"),
    # Composition / Framing
    "留白": ("negative space", "minimal", "minimalist", "bare", "open sky", "clean", "empty", "poster"),
    "极简": ("minimal", "minimalist", "negative space", "clean", "sparse", "bare", "east-asian"),
    "框中框": ("frame within", "doorway", "window", "corridor", "peeking", "arch", "dirty frame", "foreground"),
    "前景遮挡": ("foreground", "dirty frame", "occluded", "blur", "silhouette", "peeking"),
    "居中": ("centered", "central", "symmetrical", "symmetry", "one-point"),
    "海报": ("poster", "editorial", "typography", "title", "graphic", "cover", "kinetic"),
    "拼贴": ("collage", "zine", "grid", "panel", "multi-panel", "diptych"),
    # Camera Angle / Shot Scale
    "平视": ("eye-level", "eye level", "level", "straight"),
    "俯拍": ("high-angle", "high angle", "overhead", "top-down", "looking down", "bird"),
    "仰拍": ("low-angle", "low angle", "looking up", "upward", "worm", "towering"),
    "低角度": ("low-angle", "low angle", "ground-level", "ground level", "crouching"),
    "鱼眼": ("fisheye", "hemispherical", "convex", "wide-angle", "foreshortened"),
    "广角": ("wide-angle", "wide angle", "ultra-wide", "expansive", "pannini"),
    "背影": ("back view", "from behind", "turned away", "over-the-shoulder", "rear"),
    "特写": ("close-up", "closeup", "tight", "portrait", "head-and-shoulders", "macro"),
    "远景": ("wide shot", "distant", "small figure", "establishing", "landscape", "far"),
    # Lighting / Time of Day
    "阴天": ("overcast", "diffused", "flat light", "cloudy", "soft shadow", "pale sky"),
    "雨夜": ("rain", "rainy", "wet", "night", "neon", "puddle", "reflection", "fluorescent", "umbrella"),
    "夜景": ("night", "midnight", "neon", "streetlamp", "sodium", "fluorescent", "dark"),
    "黄昏": ("dusk", "sunset", "golden hour", "twilight", "blue hour", "late afternoon", "amber"),
    "逆光": ("backlit", "backlight", "rim light", "silhouette", "contre-jour", "glow"),
    "烈日": ("harsh sun", "midday", "sunlight", "hard shadow", "bright", "summer", "crisp shadow"),
    "硬闪": ("flash", "direct flash", "on-camera flash", "harsh shadow"),
    "荧光": ("fluorescent", "convenience store", "cool light", "vending", "neon"),
}


def _expand_recall_terms(raw_text: Optional[str]) -> List[str]:
    if not raw_text:
        return []
    text = raw_text.strip().lower()
    if not text:
        return []
    tokens: List[str] = []
    for part in re.split(r"[\s,，、;/|+]+", text):
        part = part.strip()
        if not part:
            continue
        tokens.append(part)
        for zh_key, en_vals in _RECALL_SYNONYMS.items():
            if zh_key in part or part in zh_key:
                tokens.extend(en_vals)
    # Also scan full text for embedded CJK synonym keys (for natural-language --query)
    for zh_key, en_vals in _RECALL_SYNONYMS.items():
        if zh_key in text:
            tokens.append(zh_key)
            tokens.extend(en_vals)
    # Deduplicate preserving order
    seen: set = set()
    out: List[str] = []
    for t in tokens:
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out


def recall_skeletons(
    rows: List[Tuple[str, dict]],
    *,
    mood: Optional[str] = None,
    composition: Optional[str] = None,
    angle: Optional[str] = None,
    lighting: Optional[str] = None,
    query: Optional[str] = None,
    aspect: str = "all",
    track: str = "all",
    style_free: bool = False,
    exclude_tags: Optional[List[str]] = None,
    top: int = 3,
) -> List[Dict[str, Any]]:
    dim_terms = {
        "mood": _expand_recall_terms(mood),
        "composition": _expand_recall_terms(composition),
        "angle": _expand_recall_terms(angle),
        "lighting": _expand_recall_terms(lighting),
        "query": _expand_recall_terms(query),
    }
    excl = {t.strip().lower() for t in (exclude_tags or []) if t.strip()}
    if style_free:
        excl.add("explicit-medium")

    scored: List[Tuple[Tuple[int, int, float, int, str], Dict[str, Any]]] = []
    for src_name, e in rows:
        if aspect != "all" and e.get("aspect") not in (None, aspect):
            continue
        if track != "all" and e.get("track") not in (None, track):
            continue
        tags = [str(t).lower() for t in (e.get("tags") or [])]
        if excl and any(t in excl for t in tags):
            continue

        title_s = str(e.get("title") or e.get("name") or "").lower()
        tags_s = " ".join(tags)
        bp_s = str(e.get("caption_blueprint") or "").lower()
        pool_s = f"{e.get('pool', '')} {e.get('lane', '')}".lower()
        blob = f"{title_s} {tags_s} {bp_s} {pool_s}"

        dims_hit: List[str] = []
        matched_terms: List[str] = []
        total_score = 0
        for dim_name, terms in dim_terms.items():
            if not terms:
                continue
            dim_hits = [t for t in terms if t in blob]
            if dim_hits:
                dims_hit.append(dim_name)
                # Bonus for tag/title matches, cap per dimension so one verbose dim doesn't drown others
                dim_pts = 0
                for t in dim_hits:
                    dim_pts += 3 if (t in tags_s or t in title_s) else 1
                total_score += min(dim_pts, 8)
                matched_terms.extend(dim_hits[:3])

        has_any_query = any(dim_terms.values())
        if has_any_query and total_score == 0:
            continue

        rating_val = float(e.get("rating") or 0.0)
        uses_val = int(e.get("uses") or 0)
        # Prioritize: (1) number of 4D dimensions matched, (2) total relevance score, (3) gentle rating tie-breaker, (4) lower uses
        sort_key = (len(dims_hit), total_score, round(rating_val, 2), -uses_val, str(e.get("id", "")))
        scored.append(
            (
                sort_key,
                {
                    "_bank": src_name,
                    "id": e.get("id"),
                    "title": e.get("title") or e.get("name") or "",
                    "aspect": e.get("aspect"),
                    "track": e.get("track") or e.get("lane"),
                    "size": e.get("size") or e.get("canvas"),
                    "rating": e.get("rating"),
                    "tags": e.get("tags") or [],
                    "matched_dims": dims_hit,
                    "matched_terms": sorted(set(matched_terms))[:6],
                    "relevance_score": total_score,
                    "caption_blueprint": e.get("caption_blueprint") or "",
                },
            )
        )

    scored.sort(key=lambda x: x[0], reverse=True)
    return [item for _, item in scored[: max(1, top)]]


def cmd_recall(args: argparse.Namespace) -> int:
    rows: List[Tuple[str, dict]] = []
    if args.source in ("all", "user"):
        rows.extend(("user", e) for e in _load_list(USER_PATH))
    if args.source in ("all", "starter"):
        rows.extend(("starter", e) for e in _load_list(STARTER_PATH))

    excl = [t.strip() for t in args.exclude_tag.split(",") if t.strip()] if args.exclude_tag else []
    results = recall_skeletons(
        rows,
        mood=args.mood,
        composition=args.composition,
        angle=args.angle,
        lighting=args.lighting,
        query=args.query,
        aspect=args.aspect,
        track=args.track,
        style_free=bool(args.style_free),
        exclude_tags=excl,
        top=args.top,
    )
    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
        return 0

    if not results:
        print("=== 四维骨架召回：未找到匹配条目（可放宽筛选条件或去掉 --aspect/--track 限制）===")
        return 0

    print(f"=== 四维骨架召回（Top {len(results)} · 优先按 情绪/构图/角度/光照 匹配）===")
    for idx, r in enumerate(results, 1):
        dims = ",".join(r["matched_dims"]) if r["matched_dims"] else "default"
        terms = ",".join(r["matched_terms"]) if r["matched_terms"] else "-"
        print(
            f"\n[{idx}] [{r['_bank']}:{r['id']}] {r['title']} | "
            f"aspect={r['aspect'] or '-'} | track={r['track'] or '-'} | size={r['size'] or '-'} | "
            f"dims={dims} (score={r['relevance_score']})"
        )
        print(f"    命中词: {terms}")
        bp = r["caption_blueprint"]
        print(f"    骨架摘要: {bp[:180]}{'...' if len(bp) > 180 else ''}")
    return 0


def cmd_migrate(args: argparse.Namespace) -> int:
    targets = ("user", "starter") if args.bank == "all" else (args.bank,)
    dry_run = bool(args.dry_run)
    tag_medium = bool(args.tag_explicit_medium)

    planned: List[Tuple[str, Path, List[dict], Dict[str, Any]]] = []
    all_errs: List[str] = []

    if "user" in targets:
        user_entries = _load_list(USER_PATH)
        new_user, u_stats = migrate_user_entries(user_entries)
        for e in new_user:
            all_errs.extend(validate_entry(e, origin="user", strict_v7=False))
        planned.append(("user", USER_PATH, new_user, u_stats))

    if "starter" in targets:
        starter_entries = _load_list(STARTER_PATH)
        new_starter, s_stats = migrate_starter_entries(
            starter_entries,
            tag_explicit_medium=tag_medium,
        )
        for e in new_starter:
            all_errs.extend(validate_entry(e, origin="starter", strict_v7=False))
        planned.append(("starter", STARTER_PATH, new_starter, s_stats))

    if all_errs:
        print(f"[MIGRATE BLOCKED] 迁移后校验失败（{len(all_errs)} 项）：", file=sys.stderr)
        for err in all_errs:
            print(f"  - {err}", file=sys.stderr)
        return 1

    mode_label = "DRY-RUN" if dry_run else "APPLY"
    print(f"=== bank_manage migrate [{mode_label}] (bank={args.bank}) ===")
    for name, path, new_data, st in planned:
        if name == "user":
            print(
                f"  [user] watermarks_stripped={len(st['watermarks_stripped'])} | "
                f"ba_swap_backfilled={len(st['ba_swap_backfilled'])} | "
                f"changed={st['changed']}"
            )
            if st["ba_swap_backfilled"]:
                print(f"    BA_SWAP ids: {st['ba_swap_backfilled']}")
        else:
            print(
                f"  [starter] size_fixed={len(st['size_fixed'])} | "
                f"medium_tagged={len(st['medium_tagged'])} | "
                f"changed={st['changed']}"
            )
            for eid, old_sz, new_sz in st["size_fixed"]:
                print(f"    size {eid}: {old_sz!r} -> {new_sz!r}")
            if st["medium_tagged"]:
                print(f"    explicit-medium ids ({len(st['medium_tagged'])}): {st['medium_tagged']}")

        if not dry_run and st["changed"]:
            _atomic_write_json(path, new_data)
            print(f"    [WRITE] 已原子更新 {path.name}")
        elif not dry_run and not st["changed"]:
            print(f"    [SKIP] {path.name} 已处于目标状态（幂等无变更）")

    print(f"[MIGRATE PASS] mode={mode_label} · 0 校验错误")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("stats", help="统计双层骨架库分布与体积")

    p_list = sub.add_parser("list", help="列出骨架清单")
    p_list.add_argument("--source", choices=("all", "starter", "user"), default="all")
    p_list.add_argument(
        "--lane", "--pool", dest="lane",
        choices=("all", "story", "film", "graphic", "concept", "spatial", "light"),
        default="all",
    )

    p_search = sub.add_parser("search", help="按标签/轨道/关键词检索骨架")
    p_search.add_argument("--source", choices=("all", "starter", "user"), default="all")
    p_search.add_argument(
        "--lane", "--pool", dest="lane",
        choices=("all", "story", "film", "graphic", "concept", "spatial", "light"),
        default="all",
    )
    p_search.add_argument("--tag", type=str, default=None, help="按标签精确过滤（忽略大小写）")
    p_search.add_argument("--query", "-q", type=str, default=None, help="按标题/蓝图/标签关键词过滤")
    p_search.add_argument("--json", action="store_true", help="输出 JSON")

    sub.add_parser("validate", help="校验双层库 5 字段 Schema、可选扩展字段、占位符与安全规范")

    p_add = sub.add_parser("add", help="校验并追加 5 字段新骨架到 user_bank.json")
    p_add.add_argument("json_file", help="单条对象或对象数组 JSON 文件路径")

    p_rm = sub.add_parser("remove", help="从 user_bank.json 淘汰指定 ID（保护 starter）")
    p_rm.add_argument("ids", nargs="+", help="要移除的骨架 ID")

    p_des = sub.add_parser("desensitize", help="对草稿/骨架 JSON 执行结构化去角色脱敏并输出 diff 摘要")
    p_des.add_argument("json_file", help="单条对象或对象数组 JSON 文件路径")
    p_des.add_argument("--out", type=str, default=None, help="原子写出脱敏后 JSON 的目标路径")
    p_des.add_argument("--apply", action="store_true", help="原地原子覆写输入 JSON 文件")
    p_des.add_argument("--json", action="store_true", help="以 JSON 格式输出脱敏摘要与结果")

    p_rate = sub.add_parser("rate", help="为 user_bank.json 中指定骨架评分（1-5 浮点数，保护 starter）")
    p_rate.add_argument("id", help="目标骨架 ID")
    p_rate.add_argument("--score", type=float, required=True, help="评分（1.0-5.0）")
    p_rate.add_argument("--bank", type=str, default="user", help="目标库（默认 user，或指定自定义 JSON 路径；starter 受保护）")

    p_bump = sub.add_parser("bump", help="累加 user_bank.json 中指定骨架的 uses 次数（保护 starter）")
    p_bump.add_argument("id", help="目标骨架 ID")
    p_bump.add_argument("--delta", type=int, default=1, help="累加步长（默认 1）")
    p_bump.add_argument("--bank", type=str, default="user", help="目标库（默认 user，或指定自定义 JSON 路径；starter 受保护）")

    p_exp = sub.add_parser("export-public", help="导出轻量公开发行版（保留 starter_bank.json + 重置空 user_bank.json []）")
    p_exp.add_argument("out_dir", help="导出目标目录")
    p_exp.add_argument("--force", action="store_true", help="允许覆写非空目标目录")

    p_rec = sub.add_parser(
        "recall",
        help="按四维（情绪/构图/镜头角度/光照）自动召回最匹配的骨架参考（不唯打分论）",
    )
    p_rec.add_argument("--mood", type=str, default=None, help="情绪氛围（如 孤寂/日常/悬疑/松弛/怀旧）")
    p_rec.add_argument("--composition", type=str, default=None, help="构图特征（如 留白/极简/框中框/海报/居中）")
    p_rec.add_argument("--angle", type=str, default=None, help="镜头角度（如 平视/俯拍/仰拍/鱼眼/背影/特写）")
    p_rec.add_argument("--lighting", type=str, default=None, help="光照时段（如 阴天/雨夜/黄昏/逆光/烈日/荧光）")
    p_rec.add_argument("--query", "-q", type=str, default=None, help="自然语言短语（自动拆词匹配四维）")
    p_rec.add_argument("--aspect", choices=("all", "portrait", "landscape", "square", "ultrawide"), default="all", help="画幅过滤")
    p_rec.add_argument("--track", choices=("all", "light", "spatial"), default="all", help="轨道过滤")
    p_rec.add_argument("--source", choices=("all", "user", "starter"), default="all", help="来源库（默认 all）")
    p_rec.add_argument("--style-free", action="store_true", help="去画风过滤（自动排除 explicit-medium 标签）")
    p_rec.add_argument("--exclude-tag", type=str, default=None, help="逗号分隔的额外排除标签")
    p_rec.add_argument("--top", type=int, default=3, help="返回条数（默认 3）")
    p_rec.add_argument("--json", action="store_true", help="输出 JSON")

    p_mig = sub.add_parser(
        "migrate",
        help="幂等迁移双层骨架库（去水印尾句 / 补全 BA_SWAP 核心字段 / 32px size 回退 / 可选 explicit-medium 标签）",
    )
    p_mig.add_argument("--bank", choices=("user", "starter", "all"), default="all", help="目标库（默认 all）")
    p_mig.add_argument("--dry-run", action="store_true", help="仅预览变更统计，不写入磁盘")
    p_mig.add_argument(
        "--tag-explicit-medium",
        action="store_true",
        help="为 starter_bank.json 含显式媒介词的旧条目追加 explicit-medium 标签",
    )

    args = parser.parse_args()
    dispatch = {
        "stats": cmd_stats,
        "list": cmd_list,
        "search": cmd_search,
        "validate": cmd_validate,
        "add": cmd_add,
        "remove": cmd_remove,
        "desensitize": cmd_desensitize,
        "rate": cmd_rate,
        "bump": cmd_bump,
        "export-public": cmd_export_public,
        "recall": cmd_recall,
        "migrate": cmd_migrate,
    }
    return dispatch[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
