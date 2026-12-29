#!/usr/bin/env python3
"""Batch delivery CLI for ComfyUI-BatchPromptResParser (prompt-craft v11.0).

Accepts either:
  1. A JSON list file (e.g. ``batch.json``) containing 4-10 draft objects,
     wrapper objects ``{"title": "...", "width": 832, "height": 1248, "draft": {...}, "frustum": "..."}``,
     or draft file paths; OR
  2. A directory containing multiple draft ``*.json`` files (naturally sorted,
     automatically skipping ``*_frustum.json`` / ``*_layout.json`` / ``*_spec.json``); OR
  3. Multiple explicit draft ``.json`` file paths.

Runs ``lint`` + ``compile_prompt`` across the entire batch in one shot, enforcing:
  - Zero hard lint FAILs (or skip failing entries with ``--allow-partial``)
  - Spatial / 3D Frustum verification when ``--mode spatial`` with ``*_frustum.json`` or ``--require-3d``
  - Zero escaped double quotes (``\\"``)
  - Zero multi-line breaks inside compiled payloads
  - Zero plain-text / JSON mixing within the same batch
  - Intra-batch diversity deduplication warnings (stderr WARN)
  - Optional ``--fix-ids 1,4`` (or ranges like ``1,3-5``) to re-emit only targeted indices

Outputs a single paste-ready text block formatted for ``ComfyUI-BatchPromptResParser``:
  ### Title 1 | 832x1248
  <single-line prompt>

  ### Title 2 | 1248x832
  <single-line prompt>
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except Exception:
        pass

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

try:
    from . import compile_prompt as cp
    from . import deliver_prompt as dp
    from . import lint as lint_mod
except ImportError:
    import compile_prompt as cp  # type: ignore[no-redef]
    import deliver_prompt as dp  # type: ignore[no-redef]
    import lint as lint_mod  # type: ignore[no-redef]

try:
    from . import diversity as diversity_mod
except ImportError:
    try:
        import diversity as diversity_mod  # type: ignore[no-redef]
    except ImportError:
        diversity_mod = None  # type: ignore[assignment]

_SKIP_SUFFIXES = ("_frustum.json", "_layout.json", "_spec.json", "_meta.json")
_META_KEYS = {
    "_id", "_title", "_width", "_height", "_source_path",
    "_frustum_json", "_frustum", "_intents", "frustum_json", "frustum",
}
_TOKEN_RE = re.compile(r"[a-z0-9]{3,}", re.I)
_CJK_CHUNK_RE = re.compile(r"[\u4e00-\u9fff]{2,}")


def _tokenize_for_diversity(text: str) -> set[str]:
    toks = set(_TOKEN_RE.findall(text.lower()))
    for chunk in _CJK_CHUNK_RE.findall(text):
        for i in range(len(chunk) - 1):
            toks.add(chunk[i : i + 2])
    return toks


@dataclass
class BatchEntry:
    seq_id: int
    title: str
    draft: dict[str, Any]
    source_path: Path | None
    base_dir: Path
    from_list: bool
    width: int | None
    height: int | None
    frustum_json: Path | None
    extra_intents: list[str]


def _natural_sort_key(path: Path) -> list[Any]:
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r"(\d+)", path.name)]


def _parse_size(raw: str | None) -> tuple[int | None, int | None]:
    if not raw:
        return None, None
    m = re.fullmatch(r"\s*(\d+)\s*[xX×]\s*(\d+)\s*", raw)
    if not m:
        raise ValueError(f"Invalid --default-size {raw!r}: expected WxH (e.g. 832x1248)")
    w, h = int(m.group(1)), int(m.group(2))
    if w <= 0 or h <= 0 or w % 16 != 0 or h % 16 != 0:
        raise ValueError(f"Invalid --default-size {raw!r}: width and height must be positive multiples of 16")
    return w, h


def _parse_fix_ids(raw: str | None) -> set[int]:
    """Parse --fix-ids such as '1,4' or '1,3-5' into a set of 1-based integers."""
    if not raw:
        return set()
    ids: set[int] = set()
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            lo_s, hi_s = part.split("-", 1)
            if not (lo_s.strip().isdigit() and hi_s.strip().isdigit()):
                raise ValueError(f"Invalid --fix-ids range {part!r}: expected positive integers")
            lo, hi = int(lo_s.strip()), int(hi_s.strip())
            if lo <= 0 or hi < lo:
                raise ValueError(f"Invalid --fix-ids range {part!r}: must satisfy 1 <= start <= end")
            ids.update(range(lo, hi + 1))
        else:
            if not part.isdigit() or int(part) <= 0:
                raise ValueError(f"Invalid --fix-ids value {part!r}: expected positive integer")
            ids.add(int(part))
    return ids


def _load_json_strict(path: Path) -> Any:
    return json.loads(
        path.read_text(encoding="utf-8"),
        object_pairs_hook=cp.unique_object,
        parse_constant=cp.reject_constant,
    )


def _normalize_entry(
    raw: Any,
    seq_id: int,
    base_dir: Path,
    fallback_title: str,
    source_path: Path | None = None,
    from_list: bool = False,
) -> BatchEntry:
    """Normalize a raw list element (dict wrapper, raw draft dict, or path string)."""
    if isinstance(raw, str):
        p = Path(raw)
        if not p.is_absolute():
            p = (base_dir / p).resolve()
        if not p.is_file():
            raise ValueError(f"Batch item #{seq_id}: referenced draft file not found: {p}")
        data = _load_json_strict(p)
        return _normalize_entry(
            data, seq_id, p.parent, fallback_title=p.stem, source_path=p, from_list=False
        )

    if not isinstance(raw, dict):
        raise ValueError(f"Batch item #{seq_id}: expected JSON object or file path, got {type(raw).__name__}")

    # Wrapper format: {"title": "...", "width": ..., "height": ..., "draft": {...}, "frustum": "...", ...}
    if "draft" in raw and isinstance(raw["draft"], (dict, str)):
        inner = raw["draft"]
        if isinstance(inner, str):
            p = Path(inner)
            if not p.is_absolute():
                p = (base_dir / p).resolve()
            if not p.is_file():
                raise ValueError(f"Batch item #{seq_id}: draft file not found: {p}")
            draft_obj = _load_json_strict(p)
            eff_source = p
            eff_base_dir = p.parent
            eff_from_list = False
        else:
            draft_obj = dict(inner)
            eff_source = source_path
            eff_base_dir = base_dir
            eff_from_list = from_list
        title = str(raw.get("title") or raw.get("_title") or fallback_title)
        w = raw.get("width") or raw.get("_width") or draft_obj.get("width")
        h = raw.get("height") or raw.get("_height") or draft_obj.get("height")
        fj_raw = (
            raw.get("frustum_json")
            or raw.get("frustum")
            or raw.get("_frustum_json")
            or raw.get("_frustum")
            or draft_obj.get("frustum_json")
            or draft_obj.get("frustum")
            or draft_obj.get("_frustum_json")
        )
        extra_intents = [
            str(x).strip().lower()
            for x in (raw.get("intents") or raw.get("_intents") or [])
            if str(x).strip()
        ]
        explicit_id = raw.get("id") or raw.get("_id")
    else:
        draft_obj = dict(raw)
        eff_source = source_path
        eff_base_dir = base_dir
        eff_from_list = from_list
        title = str(draft_obj.pop("_title", None) or draft_obj.get("title") or fallback_title)
        w = draft_obj.get("width") or draft_obj.pop("_width", None)
        h = draft_obj.get("height") or draft_obj.pop("_height", None)
        fj_raw = (
            draft_obj.pop("_frustum_json", None)
            or draft_obj.pop("_frustum", None)
            or draft_obj.pop("frustum_json", None)
            or draft_obj.pop("frustum", None)
        )
        extra_intents = [
            str(x).strip().lower()
            for x in (draft_obj.pop("_intents", None) or [])
            if str(x).strip()
        ]
        explicit_id = draft_obj.pop("_id", None)
        # For pure-caption drafts stored in a batch list, hoist optional header-only keys
        # so compile_prompt receives the strict {"caption": "..."} schema.
        if "caption" in draft_obj and "items" not in draft_obj and "summary" not in draft_obj:
            w = draft_obj.pop("width", w)
            h = draft_obj.pop("height", h)
            draft_obj.pop("title", None)
            draft_obj.pop("id", None)

    # Strip any remaining internal metadata keys from draft_obj
    for k in list(_META_KEYS):
        draft_obj.pop(k, None)

    frustum_path: Path | None = None
    if fj_raw:
        fp = Path(str(fj_raw))
        if not fp.is_absolute():
            fp = (eff_base_dir / fp).resolve()
        frustum_path = fp

    final_id = int(explicit_id) if (type(explicit_id) is int) and explicit_id > 0 else seq_id
    return BatchEntry(
        seq_id=final_id,
        title=title,
        draft=draft_obj,
        source_path=eff_source,
        base_dir=eff_base_dir,
        from_list=eff_from_list,
        width=int(w) if (type(w) in (int, float)) and w > 0 else None,
        height=int(h) if (type(h) in (int, float)) and h > 0 else None,
        frustum_json=frustum_path,
        extra_intents=extra_intents,
    )


def _auto_discover_frustum(entry: BatchEntry) -> Path | None:
    """Auto-discover sibling *_frustum.json / *_layout.json by title or source stem."""
    if entry.frustum_json is not None:
        return entry.frustum_json

    candidates: list[Path] = []
    # 1. Match by entry title in base_dir (supports JSON list mode & matching filename stems)
    safe_title = re.sub(r"[\r\n/\\]+", "_", entry.title).strip()
    if safe_title:
        for suffix in ("_frustum.json", "_layout.json"):
            candidates.append(entry.base_dir / f"{safe_title}{suffix}")

    # 2. For standalone draft files (not a shared JSON list container), also match by source stem
    if not entry.from_list and entry.source_path and entry.source_path.is_file():
        stem = entry.source_path.with_suffix("")
        for suffix in ("_frustum.json", "_layout.json"):
            candidates.append(Path(str(stem) + suffix))

    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def load_batch_entries(inputs: list[Path]) -> list[BatchEntry]:
    """Load batch entries from a directory, a JSON list file, or explicit draft files."""
    entries: list[BatchEntry] = []
    next_seq = 1

    for inp in inputs:
        if inp.is_dir():
            files = [
                p for p in sorted(inp.glob("*.json"), key=_natural_sort_key)
                if not any(p.name.endswith(sfx) for sfx in _SKIP_SUFFIXES)
            ]
            if not files:
                raise ValueError(f"Directory contains no draft *.json files: {inp}")
            for p in files:
                data = _load_json_strict(p)
                entries.append(
                    _normalize_entry(
                        data, next_seq, p.parent, fallback_title=p.stem, source_path=p, from_list=False
                    )
                )
                next_seq += 1
        elif inp.is_file():
            data = _load_json_strict(inp)
            if isinstance(data, list):
                for idx, item in enumerate(data, 1):
                    entries.append(
                        _normalize_entry(
                            item,
                            next_seq,
                            inp.parent,
                            fallback_title=f"{inp.stem}_{idx:02d}",
                            source_path=inp,
                            from_list=True,
                        )
                    )
                    next_seq += 1
            elif isinstance(data, dict) and not ("summary" in data or "caption" in data):
                raw_list = data.get("drafts") or data.get("batch") or data.get("entries")
                if not isinstance(raw_list, list):
                    raise ValueError(
                        f"Unsupported JSON container in {inp}: expected a list or object with 'drafts'/'batch'/'entries'"
                    )
                for idx, item in enumerate(raw_list, 1):
                    entries.append(
                        _normalize_entry(
                            item,
                            next_seq,
                            inp.parent,
                            fallback_title=f"{inp.stem}_{idx:02d}",
                            source_path=inp,
                            from_list=True,
                        )
                    )
                    next_seq += 1
            else:
                entries.append(
                    _normalize_entry(
                        data, next_seq, inp.parent, fallback_title=inp.stem, source_path=inp, from_list=False
                    )
                )
                next_seq += 1
        else:
            raise ValueError(f"Input path not found: {inp}")

    # Verify unique sequence IDs
    seen_ids: set[int] = set()
    for e in entries:
        if e.seq_id in seen_ids:
            raise ValueError(f"Duplicate batch sequence ID #{e.seq_id} ({e.title})")
        seen_ids.add(e.seq_id)
    return entries


def _classify_payload_kind(compiled: str) -> str:
    stripped = compiled.strip()
    if stripped.startswith("{") and stripped.endswith("}"):
        try:
            obj = json.loads(stripped)
            if isinstance(obj, dict):
                return "json"
        except Exception:
            pass
    return "text"


def _sanitize_title(title: str) -> str:
    cleaned = re.sub(r"[\r\n\x0b\x0c\x85\u2028\u2029|]+", " ", str(title or "")).strip()
    cleaned = re.sub(r"^#+\s*", "", cleaned).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned or "Untitled"


def _draft_primary_text(draft: dict[str, Any]) -> str:
    parts = [
        str((draft.get("summary") or {}).get("caption") or ""),
        str(draft.get("caption") or ""),
    ]
    for it in draft.get("items") or []:
        if isinstance(it, dict):
            parts.append(str(it.get("caption") or ""))
    return " ".join(p for p in parts if p).strip().lower()


def _check_intra_batch_diversity(
    compiled_blocks: list[tuple[BatchEntry, str, str, int]],
) -> list[str]:
    """Detect high similarity / duplicate drafts and dimension clustering within a batch."""
    n = len(compiled_blocks)
    if n < 2:
        return []

    warns: list[str] = []
    texts = [_draft_primary_text(entry.draft) for entry, _, _, _ in compiled_blocks]
    token_sets = [_tokenize_for_diversity(t) for t in texts]

    fps: list[dict[str, Any]] | None = None
    if diversity_mod is not None and callable(getattr(diversity_mod, "fingerprint", None)):
        fps = []
        for entry, _, _, _ in compiled_blocks:
            d_fp = dict(entry.draft)
            if entry.width and not d_fp.get("width"):
                d_fp["width"] = entry.width
            if entry.height and not d_fp.get("height"):
                d_fp["height"] = entry.height
            fps.append(
                diversity_mod.fingerprint(
                    d_fp,
                    name=entry.title,
                    source_path=entry.source_path,
                )
            )

    # 1. Pairwise text / fingerprint collision check (works for N >= 2)
    for i in range(n):
        ei = compiled_blocks[i][0]
        ti = token_sets[i]
        for j in range(i + 1, n):
            ej = compiled_blocks[j][0]
            tj = token_sets[j]
            union_len = len(ti | tj)
            jaccard = (len(ti & tj) / union_len) if union_len else (1.0 if texts[i] == texts[j] else 0.0)
            if texts[i] and texts[i] == texts[j]:
                warns.append(
                    f"[文本完全重复] #{ei.seq_id} ({ei.title}) 与 #{ej.seq_id} ({ej.title}) 提示词内容完全一致"
                )
            elif jaccard >= 0.65:
                warns.append(
                    f"[文本高度撞车] #{ei.seq_id} ({ei.title}) 与 #{ej.seq_id} ({ej.title}) "
                    f"词集相似度 {jaccard:.0%}，建议拉开场景、动作或构图差异"
                )
            elif fps is not None and jaccard >= 0.35:
                fi, fj = fps[i], fps[j]
                same_axes = (
                    fi.get("aspect_bucket") == fj.get("aspect_bucket")
                    and fi.get("medium") == fj.get("medium")
                    and fi.get("lens_pitch") == fj.get("lens_pitch")
                    and fi.get("lighting") == fj.get("lighting")
                )
                if same_axes:
                    warns.append(
                        f"[维度+文本撞车] #{ei.seq_id} ({ei.title}) 与 #{ej.seq_id} ({ej.title}) "
                        f"在画幅/媒介/焦段/光影完全一致且相似度 {jaccard:.0%}"
                    )

    # 2. Batch-wide dimension concentration check (N >= 3)
    if fps is not None and n >= 3:
        threshold = max(3, int(n * 0.75))
        for dim, label in (
            ("aspect_bucket", "画幅档"),
            ("medium", "媒介"),
            ("lighting", "光影时段"),
            ("lens_pitch", "焦段/俯仰"),
        ):
            vals = [fp.get(dim) for fp in fps if fp.get(dim) not in (None, "", "unknown", "auto")]
            if not vals:
                continue
            top_val, top_n = Counter(vals).most_common(1)[0]
            if top_n >= threshold:
                warns.append(
                    f"[{label}高度趋同] 同批 {top_n}/{n} 张集中在 `{top_val}`，建议至少拆出 1–2 张换不同方向"
                )

        cliche_cnt = Counter(c for fp in fps for c in (fp.get("cliches") or []))
        for phrase, c in cliche_cnt.items():
            if c >= threshold:
                warns.append(
                    f"[句型外壳趋同] 同批 {c}/{n} 张复用了套句 `{phrase}`，建议换不同语态外壳"
                )

    return warns


def _atomic_write_text(target: Path, content: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=str(target.parent),
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as f:
            tmp_path = f.name
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, str(target))
        tmp_path = None
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "inputs",
        nargs="+",
        type=Path,
        help="Batch JSON list file, directory of draft *.json files, or explicit draft files",
    )
    parser.add_argument("--output", type=Path, default=None, help="Write ComfyUI batch text to file")
    parser.add_argument(
        "--mode", choices=("auto", "light", "spatial"), default="auto",
        help="Track mode applied to drafts (default: auto)",
    )
    parser.add_argument("--swap", action="store_true", help="Enable tiered --swap lint/Frustum checks")
    parser.add_argument("--require-3d", action="store_true", help="Force mandatory 3D Frustum check for all entries")
    parser.add_argument("--intent", default=None, help="Comma-separated lint intents (e.g. pin, soft, blown, manga, keep_style)")
    parser.add_argument(
        "--fix-ids", default=None,
        help="Comma-separated 1-based IDs or ranges to re-emit only targeted entries (e.g. 1,4 or 2-4)",
    )
    parser.add_argument(
        "--default-size", default=None,
        help="Fallback WxH header size for pure-caption drafts lacking width/height (e.g. 832x1248)",
    )
    parser.add_argument(
        "--allow-partial", action="store_true",
        help="Skip and report failing entries instead of blocking passing entries in the batch",
    )
    parser.add_argument(
        "--no-record", action="store_true",
        help="Skip recording compiled drafts to the diversity cooldown ledger",
    )
    parser.add_argument(
        "--lab", action="store_true",
        help="Pass --lab experimental mode to lint.py",
    )
    parser.add_argument(
        "--archive-dir", type=Path, default=None,
        help="Optional archive directory for draft_archive",
    )
    parser.add_argument(
        "--no-archive", action="store_true",
        help="Skip automatic batch draft archiving",
    )
    args = parser.parse_args()

    try:
        fix_ids = _parse_fix_ids(args.fix_ids)
        default_w, default_h = _parse_size(args.default_size)
        all_entries = load_batch_entries(args.inputs)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    if not all_entries:
        print("Error: batch is empty.", file=sys.stderr)
        return 2

    # Validate --fix-ids against available IDs
    available_ids = {e.seq_id for e in all_entries}
    if fix_ids:
        missing_ids = sorted(fix_ids - available_ids)
        if missing_ids:
            print(
                f"Error: --fix-ids contains unknown IDs {missing_ids} "
                f"(available: {sorted(available_ids)})",
                file=sys.stderr,
            )
            return 2
        target_entries = [e for e in all_entries if e.seq_id in fix_ids]
    else:
        target_entries = all_entries

    base_intents: list[str] = []
    if args.intent:
        base_intents.extend(x.strip().lower() for x in args.intent.split(",") if x.strip())
    if args.swap:
        base_intents.append("swap")
    if args.lab:
        base_intents.append("lab")
    if fix_ids:
        base_intents.append("fix")

    all_errors: list[str] = []
    skipped_entries: list[tuple[str, list[str]]] = []
    all_advisories: list[str] = []
    compiled_blocks: list[tuple[BatchEntry, str, str, int]] = []  # (entry, compiled, kind, warn_count)

    for entry in target_entries:
        tag = f"#{entry.seq_id} ({entry.title})"
        intents = list(dict.fromkeys(base_intents + entry.extra_intents))
        entry_errors: list[str] = []

        # Auto-discover sibling *_frustum.json / *_layout.json (including JSON list mode by title)
        frustum_json = entry.frustum_json
        if frustum_json is None and (args.mode != "light" or args.swap or args.require_3d):
            frustum_json = _auto_discover_frustum(entry)

        eff_mode = dp._resolve_mode(
            entry.draft,
            mode_arg=args.mode,
            frustum_json=frustum_json,
            no_frustum_reason=None,
            intents=intents,
            require_3d=args.require_3d,
        )

        # Frustum check: runs on --swap, --require-3d, explicit/auto-matched frustum_json,
        # or --mode spatial when frustum_json / --require-3d is present
        frustum_mandatory = False
        should_check_frustum = (
            args.swap
            or args.require_3d
            or frustum_json is not None
            or (args.mode == "spatial" and (frustum_json is not None or args.require_3d))
        )
        if should_check_frustum:
            f_errs, _, _, f_advs, frustum_mandatory = dp._check_frustum(
                frustum_json=frustum_json,
                no_frustum_reason=None,
                draft=entry.draft,
                waivers={},
                mode=eff_mode,
                is_swap=args.swap,
                require_3d=args.require_3d,
                batch_tiered=True,
            )
            for fe in f_errs:
                entry_errors.append(f"[{tag}] {fe}")
            for fa in f_advs:
                all_advisories.append(f"[{tag}] {fa}")

        # Schema sanity guard before lint (returns RC=2 on malformed numeric fields)
        for dim_k in ("width", "height"):
            if dim_k in entry.draft and entry.draft[dim_k] is not None:
                if isinstance(entry.draft[dim_k], bool) or not isinstance(entry.draft[dim_k], (int, float)):
                    print(f"Error: [{tag}] invalid {dim_k}: {entry.draft[dim_k]!r}", file=sys.stderr)
                    return 2

        # Run lint
        draft_for_lint = dict(entry.draft)
        if entry.source_path:
            draft_for_lint["_source_path"] = str(entry.source_path.resolve())
        try:
            lint_rows = dp._run_lint(
                draft_for_lint,
                ref=None,
                intents=intents,
                mode=eff_mode,
                frustum_json=frustum_json,
                require_3d=frustum_mandatory,
                lab=args.lab,
            )
        except (ValueError, TypeError) as exc:
            print(f"Error: [{tag}] schema error during lint: {exc}", file=sys.stderr)
            return 2

        entry_warns = 0
        for g, lvl, msg, fix in lint_rows:
            if lvl == lint_mod.FAIL:
                if args.swap and not frustum_mandatory and frustum_json is None and dp._is_gate14_missing_frustum(g, msg):
                    all_advisories.append(f"[{tag}] [Lint 关 {g} · 分级放行] {msg}")
                    continue
                entry_errors.append(
                    f"[{tag}] [Lint 关 {g} FAIL] {msg}" + (f" → {fix}" if fix else "")
                )
            elif lvl == lint_mod.WARN:
                entry_warns += 1
                all_advisories.append(f"[{tag}] [Lint 关 {g}] {msg}" + (f" → {fix}" if fix else ""))

        if entry_errors:
            all_errors.extend(entry_errors)
            skipped_entries.append((tag, entry_errors))
            continue

        # Compile prompt
        try:
            compiled = cp.compile_prompt(entry.draft)
        except (ValueError, OverflowError) as exc:
            err_msg = f"[{tag}] [COMPILE FAIL] {exc}"
            all_errors.append(err_msg)
            skipped_entries.append((tag, [err_msg]))
            continue

        # Strict zero-\" check
        if '\\"' in compiled:
            err_msg = (
                f'[{tag}] [FORMAT FAIL] 编译产物含转义双引号 \\"，禁止输出以防 ComfyUI-BatchPromptResParser 截断。'
            )
            all_errors.append(err_msg)
            skipped_entries.append((tag, [err_msg]))
            continue

        # Strict single-line payload check
        if "\n" in compiled or "\r" in compiled:
            err_msg = f"[{tag}] [FORMAT FAIL] 编译产物包含换行符，ComfyUI 批量解析器要求单行提示词。"
            all_errors.append(err_msg)
            skipped_entries.append((tag, [err_msg]))
            continue

        kind = _classify_payload_kind(compiled)
        compiled_blocks.append((entry, compiled, kind, entry_warns))

    # Hard batch homogeneity check: zero plain-text / JSON mixing
    batch_level_errors: list[str] = []
    kinds_present = {kind for _, _, kind, _ in compiled_blocks}
    if len(kinds_present) > 1:
        json_ids = [f"#{e.seq_id}" for e, _, k, _ in compiled_blocks if k == "json"]
        text_ids = [f"#{e.seq_id}" for e, _, k, _ in compiled_blocks if k == "text"]
        mix_err = (
            f"[BATCH MIX FAIL] 同批严禁混排纯文本与 MOSS Layout JSON！"
            f"JSON 项: {', '.join(json_ids)} | 纯文本项: {', '.join(text_ids)}。"
            f"请统一整批格式后再交付。"
        )
        batch_level_errors.append(mix_err)
        all_errors.append(mix_err)

    if batch_level_errors or (all_errors and not args.allow_partial) or not compiled_blocks:
        print(
            f"=== BATCH GATE BLOCKED ({len(all_errors)} 项未通过，共检查 {len(target_entries)} 张) ===",
            file=sys.stderr,
        )
        for idx, err in enumerate(all_errors, 1):
            print(f"  {idx}. {err}", file=sys.stderr)
        print("拒绝输出批量交付文件：请修复以上阻断项后重试（可用 --fix-ids 仅重吐指定序号，或 --allow-partial 跳过失败项）。", file=sys.stderr)
        return 1

    # Report skipped entries clearly when --allow-partial is active
    if skipped_entries:
        print(
            f"=== BATCH PARTIAL SKIPPED ({len(skipped_entries)} 张未通过，已跳过) ===",
            file=sys.stderr,
        )
        for sk_tag, sk_errs in skipped_entries:
            print(f"  [SKIP] {sk_tag}:", file=sys.stderr)
            for se in sk_errs:
                print(f"    - {se}", file=sys.stderr)

    # Intra-batch diversity deduplication warning (non-blocking WARN, always surfaced)
    diversity_warns = [] if "manga" in base_intents else _check_intra_batch_diversity(compiled_blocks)

    # Assemble paste-ready ComfyUI-BatchPromptResParser output
    formatted_chunks: list[str] = []
    total_warns = 0
    for entry, compiled, _, w_cnt in compiled_blocks:
        total_warns += w_cnt
        title = _sanitize_title(entry.title)
        w = entry.width or default_w
        h = entry.height or default_h
        header = f"### {title} | {w}x{h}" if (w and h) else f"### {title}"
        formatted_chunks.append(f"{header}\n{compiled}")

    output_text = "\n\n".join(formatted_chunks) + "\n"

    if args.output:
        _atomic_write_text(args.output, output_text)
    else:
        sys.stdout.write(output_text)

    # Record to diversity ledger (non-fatal warnings on stderr)
    if not args.no_record and not fix_ids:
        if diversity_mod is None:
            print("[WARN · Diversity] 未加载 diversity 模块，已跳过批量指纹记录。", file=sys.stderr)
        else:
            for entry, _, _, _ in compiled_blocks:
                try:
                    src = (
                        f"{entry.source_path.resolve()}#{entry.seq_id}"
                        if entry.source_path and entry.source_path.is_file()
                        else None
                    )
                    diversity_mod.record_draft(
                        entry.draft,
                        name=f"{entry.seq_id:02d}_{entry.title}",
                        source_path=src,
                    )
                except Exception as exc:
                    print(
                        f"[WARN · Diversity] 记录 #{entry.seq_id} ({entry.title}) 失败（不影响交付）: {exc}",
                        file=sys.stderr,
                    )

    archive_id = None
    if not args.no_archive:
        try:
            import draft_archive as _da
            arch_entries = []
            for entry, _, _, _ in compiled_blocks:
                rec = {"title": _sanitize_title(entry.title), "draft": entry.draft}
                ew = entry.width or default_w
                eh = entry.height or default_h
                if ew and eh:
                    rec["width"] = ew
                    rec["height"] = eh
                arch_entries.append(rec)
            archive_id = _da.save_batch_archive(
                arch_entries,
                archive_dir=args.archive_dir,
                context={
                    "mode": args.mode,
                    "intents": list(base_intents),
                    "swap": bool(args.swap),
                    "lab": bool(args.lab),
                },
            )
        except Exception:
            archive_id = None

    payload_kind = next(iter(kinds_present)).upper() if kinds_present else "EMPTY"
    mode_tag = f"FIX-IDS({','.join(str(i) for i in sorted(fix_ids))})" if fix_ids else "FULL"
    if skipped_entries:
        mode_tag = f"PARTIAL/{mode_tag}"
    skip_seg = f" (skipped {len(skipped_entries)})" if skipped_entries else ""
    archive_seg = f" | Archive: {archive_id}" if archive_id else ""
    print(
        f"[BATCH GATE PASS · {mode_tag}] Count: {len(compiled_blocks)}/{len(all_entries)}{skip_seg} | "
        f"Format: {payload_kind} | Zero-Escaped-Quote: OK | Zero-Mix: OK | "
        f"Lint: 0 FAIL, {total_warns} WARN | Batch-Diversity-Warn: {len(diversity_warns)}{archive_seg}",
        file=sys.stderr,
    )
    for dw in diversity_warns:
        print(f"[WARN · Batch Diversity] {dw}", file=sys.stderr)
    for adv in all_advisories[:8]:
        print(f"[ADVISORY] {adv}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
