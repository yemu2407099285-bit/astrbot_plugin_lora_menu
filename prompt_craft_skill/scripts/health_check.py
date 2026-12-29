#!/usr/bin/env python3
"""One-Click Engineering Health Check for prompt-craft v11.0.

Zero external dependencies (Python 3 stdlib only, Windows -B UTF-8 safe).

Usage:
    python3 -B scripts/health_check.py
    python3 -B scripts/health_check.py --quick
    python3 -B scripts/health_check.py --json
    python3 -B scripts/health_check.py --quick --json
"""

import argparse
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.dont_write_bytecode = True

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except Exception:
        pass

SKILL_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = SKILL_DIR / "scripts"
REFS_DIR = SKILL_DIR / "references"

VERSION = "11.0"

CORE_ASSETS: Tuple[str, ...] = (
    "SKILL.md",
    "README.md",
    "LICENSE",
    "assets/frustum_3d_moss.html",
    "references/starter_bank.json",
    "references/user_bank.json",
    "references/moss_pitfalls.json",
    "references/aesthetic-craft.md",
    "references/anime-ip-pack.md",
    "references/cinematic-lighting.md",
    "references/critique-and-rules.md",
    "references/directing-tensions.md",
    "references/director-core.md",
    "references/east-asian-poster.md",
    "references/genre-playbooks.md",
    "references/kinetic-type-poster.md",
    "references/manga-and-storyboard.md",
    "references/micro-anatomy.md",
    "references/moss-layout.md",
    "references/multi-engine-guide.md",
    "references/onboarding-aesthetic.md",
    "references/perspectives-27.md",
    "references/reverse-engineer.md",
    "references/structure-bank.md",
)

CORE_SCRIPTS: Tuple[str, ...] = (
    "scripts/bank_manage.py",
    "scripts/compile_prompt.py",
    "scripts/deliver_prompt.py",
    "scripts/batch_deliver.py",
    "scripts/draft_archive.py",
    "scripts/pitfall_ledger.py",
    "scripts/frustum_preview.py",
    "scripts/ignite_roll.py",
    "scripts/lint.py",
    "scripts/verify.py",
    "scripts/align_bboxes.py",
    "scripts/diversity.py",
    "scripts/non_moss_check.py",
    "scripts/_metrics.py",
)

CLI_SMOKE_SKIP = {
    "__init__.py",
    "health_check.py",
    "_metrics.py",
}

DOC_LINK_PATTERN = re.compile(
    r"(?:references/[A-Za-z0-9_.-]+\.(?:md|json)|scripts/[A-Za-z0-9_.-]+\.py|assets/[A-Za-z0-9_.-]+\.(?:html|js|css|json|png|svg))"
)

FORBIDDEN_LEGACY_PATTERNS: Tuple[Tuple[str, re.Pattern], ...] = (
    ("preview.py", re.compile(r"(?<![A-Za-z0-9_])preview\.py\b")),
    ("prop_bank.json", re.compile(r"(?<![A-Za-z0-9_])prop_bank\.json\b")),
)

FORBIDDEN_LEGACY_SCRIPT_PATTERNS: Tuple[Tuple[str, re.Pattern], ...] = (
    ("formerly Gate 14", re.compile(r"\bformerly\s+Gate\s+14\b", re.IGNORECASE)),
    ("Gate 18", re.compile(r"\bGate\s+18\b", re.IGNORECASE)),
)

SKILL_MAX_LINES = 80
CONSECUTIVE_DUP_WORD_RE = re.compile(r"\b([A-Za-z]+)\s+\1\b", re.IGNORECASE)

PITFALL_MAX_ENTRIES = 24
PITFALL_WARN_THRESHOLD = 22
PITFALL_LIST_KEYS = ("pitfalls", "entries", "items", "records", "rules")

_SEC_TOKEN = r"(?:[零一二三四五六七八九十]+|\d+)(?:\.\d+|\([a-zA-Z]\))?"
_SEC_DOC_PREFIX = r"(?:`?((?:references/)?[A-Za-z0-9_.-]+\.md)`?\s+)?"
SECTION_REF_RE = re.compile(
    _SEC_DOC_PREFIX + r"§(" + _SEC_TOKEN + r")(?:\s*[–—\-~]\s*§?(" + _SEC_TOKEN + r"))?"
)
_H2_SECTION_RE = re.compile(r"^##\s+([零一二三四五六七八九十]+|\d+)[、.\s]")
_H3_SUB_RE = re.compile(r"^###\s+(?:(\d+)\.|(\([a-zA-Z]\)))\s")
_LIST_ITEM_NUM_RE = re.compile(r"^\s{0,4}(\d+)\.\s+")


def _split_section_token(token: str) -> Tuple[str, Optional[str]]:
    m = re.match(r"^([零一二三四五六七八九十]+|\d+)(?:\.(\d+)|(\([a-zA-Z]\)))?$", token)
    if not m:
        return token, None
    return m.group(1), (m.group(2) or m.group(3))


def _index_doc_sections(text: str) -> Dict[str, Dict[str, List[str]]]:
    sections: Dict[str, Dict[str, List[str]]] = {}
    current: Optional[str] = None
    in_fence = False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m_h2 = _H2_SECTION_RE.match(line)
        if m_h2:
            current = m_h2.group(1)
            sections.setdefault(current, {"h3": [], "list": []})
            continue
        if line.startswith("## "):
            current = None
            continue
        if current is None:
            continue
        m_h3 = _H3_SUB_RE.match(line)
        if m_h3:
            sections[current]["h3"].append(m_h3.group(1) or m_h3.group(2))
            continue
        m_li = _LIST_ITEM_NUM_RE.match(line)
        if m_li:
            sections[current]["list"].append(m_li.group(1))
    return sections


def _resolve_section_doc(raw_doc: Optional[str], source_doc: str) -> str:
    if not raw_doc:
        return source_doc
    if raw_doc.startswith("references/"):
        return raw_doc
    if (SKILL_DIR / raw_doc).is_file():
        return raw_doc
    ref_candidate = f"references/{raw_doc}"
    if (SKILL_DIR / ref_candidate).is_file():
        return ref_candidate
    return raw_doc


def _section_anchor_exists(sections: Dict[str, Dict[str, List[str]]], token: str) -> bool:
    top, sub = _split_section_token(token)
    if top not in sections:
        return False
    if sub is None:
        return True
    info = sections[top]
    if sub in info["h3"]:
        return True
    if not sub.startswith("(") and sub in info["list"]:
        return True
    return False



def _utf8_env() -> Dict[str, str]:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _run_py(
    args: List[str],
    cwd: Path = SKILL_DIR,
    timeout: int = 120,
) -> Tuple[int, str, str]:
    cmd = [sys.executable, "-B"] + args
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            env=_utf8_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout if isinstance(exc.stdout, str) else ""
        err = exc.stderr if isinstance(exc.stderr, str) else ""
        return 124, out, f"{err}\n[TIMEOUT] 命令超过 {timeout}s 未返回".strip()
    except OSError as exc:
        return 127, "", f"[OSERROR] {exc}"


def check_1_core_assets() -> Dict[str, Any]:
    """Check 1: 核心资产与脚本存在性（存在且非空）."""
    targets = list(CORE_ASSETS) + list(CORE_SCRIPTS)
    missing: List[str] = []
    empty: List[str] = []
    present: List[str] = []

    for rel in targets:
        p = SKILL_DIR / rel
        if not p.is_file():
            missing.append(rel)
        elif p.stat().st_size <= 0:
            empty.append(rel)
        else:
            present.append(rel)

    ok = not missing and not empty
    parts: List[str] = []
    if ok:
        msg = f"{len(present)}/{len(targets)} 项核心资产与脚本均存在且非空"
    else:
        if missing:
            parts.append(f"缺失 {len(missing)} 项: {', '.join(missing)}")
        if empty:
            parts.append(f"空文件 {len(empty)} 项: {', '.join(empty)}")
        msg = "；".join(parts)

    return {
        "id": "check_1",
        "name": "核心资产与脚本存在性",
        "status": "PASS" if ok else "FAIL",
        "message": msg,
        "details": {
            "checked": len(targets),
            "present": len(present),
            "missing": missing,
            "empty": empty,
        },
    }


def check_2_doc_links() -> Dict[str, Any]:
    """Check 2: 文档防死链检查（SKILL.md、README.md 与 references/*.md）."""
    ref_docs = sorted(
        f"references/{p.name}"
        for p in (SKILL_DIR / "references").glob("*.md")
        if p.is_file()
    ) if (SKILL_DIR / "references").is_dir() else []
    doc_files = ["SKILL.md", "README.md"] + ref_docs
    dead_links: List[Dict[str, str]] = []
    forbidden_hits: List[Dict[str, str]] = []
    missing_docs: List[str] = []
    total_refs = 0

    for doc_name in doc_files:
        doc_path = SKILL_DIR / doc_name
        if not doc_path.is_file():
            missing_docs.append(doc_name)
            continue

        text = doc_path.read_text(encoding="utf-8", errors="replace")
        refs = sorted(set(DOC_LINK_PATTERN.findall(text)))
        total_refs += len(refs)

        for ref in refs:
            if not (SKILL_DIR / ref).is_file():
                dead_links.append({"doc": doc_name, "ref": ref})

        for label, pat in FORBIDDEN_LEGACY_PATTERNS:
            if pat.search(text):
                forbidden_hits.append({"doc": doc_name, "legacy_ref": label})

    version_mismatches: List[str] = []
    versioned_docs = (
        "SKILL.md",
        "README.md",
        "references/director-core.md",
        "references/micro-anatomy.md",
        "references/moss-layout.md",
        "references/reverse-engineer.md",
        "references/east-asian-poster.md",
        "references/kinetic-type-poster.md",
    )
    for vdoc in versioned_docs:
        vp = SKILL_DIR / vdoc
        if vp.is_file():
            vtxt = vp.read_text(encoding="utf-8", errors="replace")
            if f"v{VERSION}" not in vtxt and VERSION not in vtxt:
                version_mismatches.append(f"{vdoc} 未包含 v{VERSION}")

    # Enforce SKILL.md <= 80 lines budget
    skill_md_path = SKILL_DIR / "SKILL.md"
    if skill_md_path.is_file():
        skill_lines = skill_md_path.read_text(encoding="utf-8", errors="replace").splitlines()
        if len(skill_lines) > SKILL_MAX_LINES:
            version_mismatches.append(f"SKILL.md 行数超限: {len(skill_lines)} > {SKILL_MAX_LINES}")

    # Scan non-test scripts/*.py for legacy deprecated references & stale gate labels
    if SCRIPTS_DIR.is_dir():
        for sp in sorted(SCRIPTS_DIR.glob("*.py")):
            if sp.name == "health_check.py" or sp.name.startswith("test_"):
                continue
            stxt = sp.read_text(encoding="utf-8", errors="replace")
            for label, pat in FORBIDDEN_LEGACY_PATTERNS + FORBIDDEN_LEGACY_SCRIPT_PATTERNS:
                if pat.search(stxt):
                    forbidden_hits.append({"doc": f"scripts/{sp.name}", "legacy_ref": label})

    # Validate moss-layout.md example JSON compiles cleanly through compile_prompt.py with 0 stderr bytes
    ml_path = SKILL_DIR / "references" / "moss-layout.md"
    if ml_path.is_file():
        ml_txt = ml_path.read_text(encoding="utf-8", errors="replace")
        m_json = re.search(r"```json\s*(\{.*?\})\s*```", ml_txt, re.S)
        if not m_json:
            version_mismatches.append("moss-layout.md 未找到 ```json 示例块")
        else:
            try:
                ex = json.loads(m_json.group(1))
                if str(SCRIPTS_DIR) not in sys.path:
                    sys.path.insert(0, str(SCRIPTS_DIR))
                import compile_prompt as _cp
                err_buf = io.StringIO()
                with contextlib.redirect_stderr(err_buf):
                    _cp.compile_prompt(ex)
                err_bytes = err_buf.getvalue().encode("utf-8")
                if len(err_bytes) != 0:
                    version_mismatches.append(
                        f"moss-layout.md 示例 JSON 编译产生 {len(err_bytes)} 字节 stderr: "
                        f"{err_buf.getvalue().strip()[:120]}"
                    )
            except Exception as exc:
                version_mismatches.append(f"moss-layout.md 示例 JSON 编译校验失败: {exc}")

    doc_texts: Dict[str, str] = {}
    doc_indices: Dict[str, Dict[str, Dict[str, List[str]]]] = {}
    for doc_name in doc_files:
        doc_path = SKILL_DIR / doc_name
        if doc_path.is_file():
            txt = doc_path.read_text(encoding="utf-8", errors="replace")
            doc_texts[doc_name] = txt
            doc_indices[doc_name] = _index_doc_sections(txt)

    dead_anchors: List[Dict[str, str]] = []
    total_anchors = 0
    for doc_name, txt in doc_texts.items():
        in_fence = False
        for lineno, line in enumerate(txt.splitlines(), 1):
            if line.strip().startswith("```"):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            for m in SECTION_REF_RE.finditer(line):
                raw_doc, tok_start, tok_end = m.group(1), m.group(2), m.group(3)
                target_doc = _resolve_section_doc(raw_doc, doc_name)
                tokens = [tok_start] + ([tok_end] if tok_end else [])
                raw_span = m.group(0).strip()
                total_anchors += 1
                if target_doc not in doc_indices:
                    dead_anchors.append(
                        {"doc": f"{doc_name}:L{lineno}", "ref": raw_span, "reason": f"target doc missing: {target_doc}"}
                    )
                    continue
                for tok in tokens:
                    if not _section_anchor_exists(doc_indices[target_doc], tok):
                        dead_anchors.append(
                            {
                                "doc": f"{doc_name}:L{lineno}",
                                "ref": raw_span,
                                "reason": f"anchor §{tok} missing in {target_doc}",
                            }
                        )

    ok = not missing_docs and not dead_links and not dead_anchors and not forbidden_hits and not version_mismatches
    if ok:
        msg = (
            f"已扫描 {len(doc_files)} 份文档、{total_refs} 处路径引用、{total_anchors} 处 § 章节锚点，"
            f"0 死链、0 失效锚点、0 废弃旧名残留、版本一致 (v{VERSION})"
        )
    else:
        issues: List[str] = []
        if missing_docs:
            issues.append(f"缺少文档: {', '.join(missing_docs)}")
        if dead_links:
            formatted = [f"{item['doc']} -> {item['ref']}" for item in dead_links]
            issues.append(f"死链 {len(dead_links)} 处: {'; '.join(formatted)}")
        if dead_anchors:
            formatted = [f"{item['doc']} -> {item['ref']} ({item['reason']})" for item in dead_anchors]
            issues.append(f"失效 § 锚点 {len(dead_anchors)} 处: {'; '.join(formatted)}")
        if forbidden_hits:
            formatted = [f"{item['doc']} -> {item['legacy_ref']}" for item in forbidden_hits]
            issues.append(f"禁用旧名残留 {len(forbidden_hits)} 处: {'; '.join(formatted)}")
        if version_mismatches:
            issues.append(f"版本不一致: {'; '.join(version_mismatches)}")
        msg = "；".join(issues)

    return {
        "id": "check_2",
        "name": "文档防死链检查",
        "status": "PASS" if ok else "FAIL",
        "message": msg,
        "details": {
            "docs_scanned": [d for d in doc_files if d not in missing_docs],
            "missing_docs": missing_docs,
            "total_refs_checked": total_refs,
            "dead_links": dead_links,
            "total_anchors_checked": total_anchors,
            "dead_anchors": dead_anchors,
            "forbidden_hits": forbidden_hits,
        },
    }


def check_3_cli_help_smoke() -> Dict[str, Any]:
    """Check 3: 全脚本 CLI --help 烟测."""
    if not SCRIPTS_DIR.is_dir():
        return {
            "id": "check_3",
            "name": "全脚本 CLI --help 烟测",
            "status": "FAIL",
            "message": "scripts/ 目录不存在",
            "details": {"scripts_tested": 0, "failures": []},
        }

    candidates = [
        p
        for p in sorted(SCRIPTS_DIR.glob("*.py"))
        if p.name not in CLI_SMOKE_SKIP and not p.name.startswith("test_")
    ]

    failures: List[Dict[str, Any]] = []
    passed_scripts: List[str] = []

    for script_path in candidates:
        rc, out, err = _run_py([str(script_path), "--help"], timeout=30)
        combined = f"{out}\n{err}"
        has_import_or_syntax = bool(
            re.search(r"\b(ImportError|ModuleNotFoundError|SyntaxError)\b", combined)
        )
        if rc == 0 and not has_import_or_syntax:
            passed_scripts.append(script_path.name)
        else:
            snippet = (err.strip() or out.strip()).splitlines()
            tail = " | ".join(snippet[-3:]) if snippet else "(无输出)"
            failures.append(
                {
                    "script": script_path.name,
                    "returncode": rc,
                    "import_or_syntax_error": has_import_or_syntax,
                    "error": tail,
                }
            )

    ok = len(candidates) > 0 and not failures
    if not candidates:
        msg = "未发现可执行 CLI 脚本"
    elif ok:
        msg = f"{len(passed_scripts)}/{len(candidates)} 个 CLI 脚本 --help 烟测通过（返回码 0，无 ImportError/SyntaxError）"
    else:
        failed_names = ", ".join(f["script"] for f in failures)
        msg = f"{len(failures)}/{len(candidates)} 个脚本失败: {failed_names}"

    return {
        "id": "check_3",
        "name": "全脚本 CLI --help 烟测",
        "status": "PASS" if ok else "FAIL",
        "message": msg,
        "details": {
            "scripts_tested": len(candidates),
            "passed": passed_scripts,
            "failures": failures,
        },
    }


def _extract_pitfall_entries(data: Any) -> Tuple[Optional[List[Any]], Optional[str]]:
    if isinstance(data, list):
        return data, None
    if isinstance(data, dict):
        for key in PITFALL_LIST_KEYS:
            val = data.get(key)
            if isinstance(val, list):
                return val, None
        list_values = [v for v in data.values() if isinstance(v, list)]
        if len(list_values) == 1:
            return list_values[0], None
        return None, "JSON 对象中未找到避坑条目列表（期望 list 或含 pitfalls/entries/items/records/rules 数组字段）"
    return None, f"顶层 JSON 类型非法（期望 list 或 object，实际为 {type(data).__name__}）"


def check_4_bank_and_pitfalls() -> Dict[str, Any]:
    """Check 4: 骨架库与避坑账本健康度."""
    errors: List[str] = []

    # 4A: bank_manage.py validate
    bank_script = SCRIPTS_DIR / "bank_manage.py"
    bank_ok = False
    bank_summary = ""
    if not bank_script.is_file():
        errors.append("scripts/bank_manage.py 不存在")
    else:
        rc, out, err = _run_py([str(bank_script), "validate"], timeout=60)
        first_line = (out.strip() or err.strip()).splitlines()
        bank_summary = first_line[0] if first_line else ""
        if rc == 0:
            bank_ok = True
        else:
            errors.append(f"bank_manage.py validate 失败 (rc={rc}): {bank_summary or '(无输出)'}")

    # 4B: references/moss_pitfalls.json
    pitfalls_path = REFS_DIR / "moss_pitfalls.json"
    pitfalls_ok = False
    pitfalls_count: Optional[int] = None
    active_pitfalls_count: Optional[int] = None
    zero_hit_candidates: List[str] = []
    warnings: List[str] = []
    pitfalls_error: Optional[str] = None

    if not pitfalls_path.is_file():
        pitfalls_error = "references/moss_pitfalls.json 不存在"
        errors.append(pitfalls_error)
    else:
        try:
            raw_text = pitfalls_path.read_text(encoding="utf-8")
            data = json.loads(raw_text)
        except Exception as exc:
            pitfalls_error = f"references/moss_pitfalls.json 解析失败: {exc}"
            errors.append(pitfalls_error)
        else:
            entries, schema_err = _extract_pitfall_entries(data)
            if schema_err is not None or entries is None:
                pitfalls_error = f"references/moss_pitfalls.json 结构非法: {schema_err}"
                errors.append(pitfalls_error)
            else:
                pitfalls_count = len(entries)
                pit_item_errs: List[str] = []
                seen_pids: set = set()
                active_cnt = 0
                for idx_p, ent in enumerate(entries):
                    if not isinstance(ent, dict):
                        pit_item_errs.append(f"条目 #{idx_p} 非 JSON 对象")
                        continue
                    for rk in ("id", "pattern", "reason", "replacement"):
                        if not isinstance(ent.get(rk), str) or not ent.get(rk).strip():
                            pit_item_errs.append(f"条目 #{idx_p} 缺少或为空: {rk}")
                    pid = str(ent.get("id") or "").strip()
                    if pid:
                        if pid in seen_pids:
                            pit_item_errs.append(f"重复 id: {pid}")
                        seen_pids.add(pid)
                    pat_s = ent.get("pattern")
                    if isinstance(pat_s, str) and pat_s.strip():
                        try:
                            re.compile(pat_s, re.IGNORECASE)
                        except re.error as exc:
                            pit_item_errs.append(f"{pid or idx_p} 正则非法: {exc}")
                    if str(ent.get("status", "active")).strip().lower() == "active":
                        active_cnt += 1
                        raw_hits = ent.get("hits", 0)
                        try:
                            hit_val = 0 if (isinstance(raw_hits, bool) or raw_hits is None) else int(raw_hits)
                        except (ValueError, TypeError):
                            hit_val = 0
                        if hit_val == 0 and pid:
                            zero_hit_candidates.append(pid)
                active_pitfalls_count = active_cnt
                if active_cnt > PITFALL_MAX_ENTRIES:
                    pit_item_errs.append(f"活跃条目数超限: {active_cnt} > {PITFALL_MAX_ENTRIES}")
                if not pit_item_errs:
                    pitfalls_ok = True
                    if active_cnt >= PITFALL_WARN_THRESHOLD:
                        if zero_hit_candidates:
                            warnings.append(
                                f"预警：活跃避坑条目已达 {active_cnt}/{PITFALL_MAX_ENTRIES}"
                                f"（≥{PITFALL_WARN_THRESHOLD}），hits=0 可淘汰候选: {', '.join(zero_hit_candidates)}"
                            )
                        else:
                            warnings.append(
                                f"预警：活跃避坑条目已达 {active_cnt}/{PITFALL_MAX_ENTRIES}"
                                f"（≥{PITFALL_WARN_THRESHOLD}），当前无 hits=0 候选"
                            )
                else:
                    pitfalls_error = "; ".join(pit_item_errs[:5])
                    errors.append(f"references/moss_pitfalls.json 校验失败: {pitfalls_error}")

    # 4C: references/starter_bank.json 连续重复英文词检查
    starter_bank_path = REFS_DIR / "starter_bank.json"
    dup_word_hits: List[str] = []
    if starter_bank_path.is_file():
        try:
            sb_data = json.loads(starter_bank_path.read_text(encoding="utf-8"))
        except Exception as exc:
            errors.append(f"references/starter_bank.json 解析失败: {exc}")
        else:
            sb_entries = sb_data.get("entries", sb_data) if isinstance(sb_data, dict) else sb_data
            if isinstance(sb_entries, list):
                def _scan_dup(val: Any, loc: str) -> None:
                    if isinstance(val, str):
                        for m in CONSECUTIVE_DUP_WORD_RE.finditer(val):
                            dup_word_hits.append(f"{loc}: {m.group(0)!r}")
                    elif isinstance(val, dict):
                        for k, v in val.items():
                            _scan_dup(v, f"{loc}.{k}")
                    elif isinstance(val, list):
                        for i_v, v in enumerate(val):
                            _scan_dup(v, f"{loc}[{i_v}]")
                for idx_e, ent in enumerate(sb_entries):
                    eid = ent.get("id", f"#{idx_e}") if isinstance(ent, dict) else f"#{idx_e}"
                    _scan_dup(ent, str(eid))
            if dup_word_hits:
                errors.append(
                    f"starter_bank.json 含连续重复词 ({len(dup_word_hits)} 处): " + "; ".join(dup_word_hits[:5])
                )

    ok = bank_ok and pitfalls_ok and not dup_word_hits
    if ok:
        msg = f"bank_manage validate 0 错误；moss_pitfalls.json 合法（{pitfalls_count}/{PITFALL_MAX_ENTRIES} 条）"
        if warnings:
            msg = f"{msg}；{'；'.join(warnings)}"
    else:
        msg = "；".join(errors)

    warn_candidates = (
        zero_hit_candidates
        if active_pitfalls_count is not None and active_pitfalls_count >= PITFALL_WARN_THRESHOLD
        else []
    )
    return {
        "id": "check_4",
        "name": "骨架库与避坑账本健康度",
        "status": "PASS" if ok else "FAIL",
        "message": msg,
        "details": {
            "bank_validate_ok": bank_ok,
            "bank_validate_summary": bank_summary,
            "pitfalls_ok": pitfalls_ok,
            "pitfalls_count": pitfalls_count,
            "active_pitfalls_count": active_pitfalls_count,
            "pitfalls_limit": PITFALL_MAX_ENTRIES,
            "pitfalls_warn_threshold": PITFALL_WARN_THRESHOLD,
            "pitfalls_warning": bool(warnings),
            "zero_hit_candidates": warn_candidates,
            "warnings": warnings,
            "pitfalls_error": pitfalls_error,
        },
    }


def check_5_regression_tests(quick: bool) -> Dict[str, Any]:
    """Check 5: 全量回归测试（自动发现 scripts/test_*.py）."""
    if quick:
        return {
            "id": "check_5",
            "name": "全量回归测试 (scripts/test_*.py)",
            "status": "SKIP",
            "message": "已启用 --quick 模式，跳过 unittest 回归测试",
            "details": {"skipped": True, "suites": []},
        }

    test_files = sorted(SCRIPTS_DIR.glob("test_*.py")) if SCRIPTS_DIR.is_dir() else []
    if not test_files:
        return {
            "id": "check_5",
            "name": "全量回归测试 (scripts/test_*.py)",
            "status": "FAIL",
            "message": "未发现任何 scripts/test_*.py 回归测试套件",
            "details": {"skipped": False, "suites": []},
        }

    suite_results: List[Dict[str, Any]] = []
    all_ok = True

    for tf in test_files:
        t0 = time.monotonic()
        rc, out, err = _run_py(
            ["-m", "unittest", "discover", "-s", str(SCRIPTS_DIR), "-p", tf.name, "-v"],
            cwd=SKILL_DIR,
            timeout=300,
        )
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        combined = f"{out}\n{err}"

        ran_match = re.search(r"Ran\s+(\d+)\s+tests?", combined)
        tests_ran = int(ran_match.group(1)) if ran_match else None
        passed = rc == 0 and tests_ran is not None and tests_ran > 0
        if not passed:
            all_ok = False

        tail_lines = [line for line in combined.strip().splitlines() if line.strip()][-5:]
        suite_results.append(
            {
                "suite": tf.name,
                "passed": passed,
                "returncode": rc,
                "tests_ran": tests_ran,
                "elapsed_ms": elapsed_ms,
                "tail": tail_lines if not passed else [],
            }
        )

    passed_count = sum(1 for s in suite_results if s["passed"])
    total_tests = sum(s["tests_ran"] or 0 for s in suite_results)

    if all_ok:
        msg = f"{passed_count}/{len(suite_results)} 个测试套件全部通过（共 {total_tests} 个用例）"
    else:
        failed_suites = ", ".join(s["suite"] for s in suite_results if not s["passed"])
        msg = f"{len(suite_results) - passed_count}/{len(suite_results)} 个测试套件失败: {failed_suites}"

    return {
        "id": "check_5",
        "name": "全量回归测试 (scripts/test_*.py)",
        "status": "PASS" if all_ok else "FAIL",
        "message": msg,
        "details": {
            "skipped": False,
            "suites_total": len(suite_results),
            "suites_passed": passed_count,
            "tests_total": total_tests,
            "suites": suite_results,
        },
    }


def run_health_check(quick: bool = False) -> Dict[str, Any]:
    t0 = time.monotonic()
    checks = [
        check_1_core_assets(),
        check_2_doc_links(),
        check_3_cli_help_smoke(),
        check_4_bank_and_pitfalls(),
        check_5_regression_tests(quick=quick),
    ]
    elapsed_ms = int((time.monotonic() - t0) * 1000)

    passed = sum(1 for c in checks if c["status"] == "PASS")
    failed = sum(1 for c in checks if c["status"] == "FAIL")
    skipped = sum(1 for c in checks if c["status"] == "SKIP")
    ok = failed == 0

    return {
        "ok": ok,
        "exit_code": 0 if ok else 1,
        "mode": "quick" if quick else "full",
        "root": str(SKILL_DIR),
        "elapsed_ms": elapsed_ms,
        "summary": {
            "passed": passed,
            "failed": failed,
            "skipped": skipped,
            "total": len(checks),
        },
        "checks": checks,
    }


def _print_human_report(report: Dict[str, Any]) -> None:
    mode_label = "快速模式 (--quick)" if report["mode"] == "quick" else "完整模式"
    print(f"=== prompt-craft v{VERSION} 一键工程体检（{mode_label}）===")
    for idx, chk in enumerate(report["checks"], start=1):
        tag = f"[{chk['status']}]"
        print(f"{tag} Check {idx}（{chk['name']}）: {chk['message']}")
        if chk["status"] == "FAIL":
            details = chk.get("details", {})
            if chk["id"] == "check_3":
                for item in details.get("failures", []):
                    print(f"       - {item['script']} (rc={item['returncode']}): {item['error']}")
            elif chk["id"] == "check_5":
                for suite in details.get("suites", []):
                    if not suite.get("passed"):
                        print(f"       - {suite['suite']} (rc={suite['returncode']})")
                        for line in suite.get("tail", []):
                            print(f"         {line}")

    s = report["summary"]
    overall = "PASS" if report["ok"] else "FAIL"
    print(
        f"--- 体检汇总 [{overall}]: "
        f"PASS={s['passed']} | FAIL={s['failed']} | SKIP={s['skipped']} "
        f"({report['elapsed_ms']} ms) ---"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="health_check.py",
        description=f"prompt-craft v{VERSION} 一键工程体检脚本（纯 Python 3 标准库，零外部依赖）",
    )
    parser.add_argument(
        "--quick",
        action="store_true",
        help="快速模式：仅运行静态资产、文档防死链、CLI 烟测与骨架/账本校验，跳过 unittest 回归测试",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="以结构化 JSON 格式输出完整体检报告",
    )
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    report = run_health_check(quick=args.quick)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        _print_human_report(report)
    return report["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
