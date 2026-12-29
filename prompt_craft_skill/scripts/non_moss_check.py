#!/usr/bin/env python3
"""Lightweight static validator strictly for non-MOSS prompts (stdlib only, -B UTF-8 safe)."""
import argparse, json, re, sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.dont_write_bytecode = True
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except Exception:
        pass

MOSS_LEAK_RE = re.compile(r"\b(?:abs_centralized|bbox_coord_space|bbox_format)\b", re.I)
NAI_HDR_RE = re.compile(r"(?im)^\s*\[(?:base\s*prompt|character\s*\d+[^\]]*|uc|undesired\s*content)\]\s*$")
NAI_UC_RE = re.compile(r"(?im)^\s*(?:\[(?:uc|undesired\s*content)\]|(?:uc|undesired\s*content)\s*:)")
ANIMA_NEG_RE = re.compile(r"(?im)^\s*\[negative[^\]]*\]\s*$")
ANIMA_POS_HDR_RE = re.compile(r"(?im)^\s*\[positive[^\]]*\]\s*$")
ANIMA_BREAK_RE = re.compile(r"\bBREAK\b")
SCORE_RE = re.compile(r"\bscore_[1-9]\b", re.I)
TOK_RE = re.compile(r"[A-Za-z0-9_@']+|[.,:;!?()\\/\-]|[\u4e00-\u9fff]")
CHAR_SKIP = {
    "masterpiece", "best quality", "highres", "absurdres", "newest", "recent", "safe", "sensitive",
    "nsfw", "explicit", "general", "solo", "multiple girls", "multiple boys", "1girl", "2girls",
    "3girls", "1boy", "2boys", "no humans", "very aesthetic", "aesthetic", "score_7", "score_8",
    "score_9", "year 2024", "year 2025", "year 2026",
}


def _add(issues: List[Dict[str, str]], level: str, code: str, msg: str) -> None:
    issues.append({"level": level, "code": code, "message": msg})


def _extract_anima(text: str) -> Tuple[str, str]:
    m = ANIMA_NEG_RE.search(text)
    pos, neg = (text[: m.start()], text[m.end() :]) if m else (text, "")
    return ANIMA_POS_HDR_RE.sub("", pos).strip(), neg.strip()


def _check_anima_char_repeat(pos: str, issues: List[Dict[str, str]]) -> None:
    parts = re.split(r"\.\s+(?=[A-Z\u4e00-\u9fff])", pos.strip(), maxsplit=1)
    if len(parts) < 2:
        return
    tags = [t.strip() for t in parts[0].split(",") if t.strip()]
    cands: List[str] = []
    for i, tag in enumerate(tags):
        low = tag.lower()
        if low.startswith("@") or low in CHAR_SKIP or SCORE_RE.fullmatch(low) or re.fullmatch(r"year\s+\d{4}", low):
            continue
        if r"\(" in tag:
            base = re.sub(r"\s*\\?\(.*?\\?\)\s*", "", tag).strip()
            if len(base) >= 3:
                cands.append(base)
        elif i >= 1 and re.fullmatch(r"(?:\d+\+?)(?:girl|boy)s?|solo", tags[i - 1].lower()):
            if len(tag) >= 3 and re.fullmatch(r"[a-z0-9' -]+", low):
                cands.append(tag)
    hits = sorted({c for c in cands if re.search(rf"\b{re.escape(c)}\b", parts[1], re.I)})
    if hits:
        _add(issues, "WARN", "ANIMA_CHAR_REPEAT_TAIL", f"尾句重复出现角色名: {', '.join(hits)}")


def check_prompt(text: str, engine: str, anima_variant: str = "base") -> Dict[str, Any]:
    issues: List[Dict[str, str]] = []
    metrics: Dict[str, Any] = {}
    leaks = sorted({m.group(0) for m in MOSS_LEAK_RE.finditer(text)})
    if leaks:
        _add(issues, "FAIL", "MOSS_SPATIAL_LEAK", f"检测到泄漏的 MOSS 16px Spatial JSON 字段: {', '.join(leaks)}")

    if engine == "anima":
        pos, neg = _extract_anima(text)
        est = len(TOK_RE.findall(pos))
        metrics["estimated_tokens"] = est
        if est > 300:
            _add(issues, "FAIL", "ANIMA_TOKEN_LIMIT", f"估算 token 超硬上限: {est} > 300")
        elif est > 200:
            _add(issues, "WARN", "ANIMA_TOKEN_SOFT", f"估算 token 超建议上限: {est} > 200")
        if ANIMA_BREAK_RE.search(text):
            _add(issues, "FAIL", "ANIMA_FORBIDDEN_BREAK", "Anima 禁止使用 BREAK（易导致多人克隆/串特征）")
        _check_anima_char_repeat(pos, issues)
        all_scores = SCORE_RE.findall(text)
        if anima_variant in ("aesthetic", "turbo"):
            if all_scores:
                _add(issues, "FAIL", "ANIMA_SCORE_FORBIDDEN", f"Anima {anima_variant} 应删净 score_*: {', '.join(sorted(set(all_scores)))}")
        else:
            if not re.search(r"\bscore_7\b", pos, re.I):
                _add(issues, "WARN", "ANIMA_BASE_SCORE_POS", "Anima base 正向建议保留 score_7")
            if neg and not re.search(r"\bscore_[1-3]\b", neg, re.I):
                _add(issues, "WARN", "ANIMA_BASE_SCORE_NEG", "Anima base 负向建议包含 score_1..3")
    elif engine == "novelai":
        body = NAI_HDR_RE.sub("", text)
        bad_br = sorted(set(re.findall(r"[{}[\]]", body)))
        if bad_br:
            _add(issues, "FAIL", "NAI_FORBIDDEN_BRACKETS", f"NovelAI v4.5/v5 禁权重括号 {{}}/[]，发现: {''.join(bad_br)}")
        colons = body.count("::")
        metrics["double_colon_count"] = colons
        if colons % 2 != 0:
            _add(issues, "FAIL", "NAI_UNBALANCED_WEIGHT", f"权重分隔符 :: 不配对（共 {colons} 个）")
        if not NAI_UC_RE.search(text):
            _add(issues, "WARN", "NAI_MISSING_UC", "未检测到 UC / Undesired Content 分段")

    ok = not any(i["level"] == "FAIL" for i in issues)
    return {"ok": ok, "engine": engine, "anima_variant": anima_variant if engine == "anima" else None, "metrics": metrics, "issues": issues}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="non_moss_check.py", description="非 MOSS 提示词轻量静态校验（与 MOSS lint.py 完全解耦）")
    ap.add_argument("input", nargs="?", default="-", help="提示词文件路径，省略或 '-' 时从 stdin 读取")
    ap.add_argument("--engine", required=True, choices=("anima", "novelai", "gemini", "flux", "mj"), help="目标引擎")
    ap.add_argument("--anima-variant", default="base", choices=("base", "aesthetic", "turbo"), help="Anima 版本（默认 base）")
    ap.add_argument("--json", action="store_true", help="输出 JSON 报告")
    args = ap.parse_args(argv)
    text = sys.stdin.read() if args.input == "-" else Path(args.input).read_text(encoding="utf-8")
    res = check_prompt(text, args.engine, args.anima_variant)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        extra = f" | {res['metrics']}" if res["metrics"] else ""
        print(f"[{'PASS' if res['ok'] else 'FAIL'}] engine={res['engine']}{extra}")
        for it in res["issues"]:
            print(f"  [{it['level']}] {it['code']}: {it['message']}")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
