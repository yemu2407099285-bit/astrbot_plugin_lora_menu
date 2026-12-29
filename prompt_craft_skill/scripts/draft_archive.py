#!/usr/bin/env python3
"""Draft archive & surgical lock-diff utility for prompt-craft v11.0.

Provides:
  - save:      Archive a single draft or a batch entries list into <archive_dir>/<batch_id>.json
  - list:      List recent archived batches in reverse chronological order
  - find:      Locate the most recent archived draft by exact title, sequence ID (#2 / 2 / Shot_2),
               or title substring across batches
  - lock-diff: Surgical edit lock-zone checker (width/height, items[i].bbox, items[i].label,
               summary.caption Jaccard drift < 0.60, --allow-items caption guard, and
               caption_rewrite_drift guard)
  - prune:     Keep the N most recent valid archive batches and remove older ones plus corrupt JSON files

Also exposes ``save_batch_archive(...)`` and ``lock_diff(...)`` for direct import by
``batch_deliver.py`` and ``deliver_prompt.py``.
"""

from __future__ import annotations

import argparse
import math
import json
import os
import re
import sys
import tempfile
import uuid
from datetime import datetime, timezone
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
SKILL_ROOT = SCRIPT_DIR.parent
DEFAULT_ARCHIVE_DIR = SKILL_ROOT / ".craft_state" / "archive"

_TOKEN_RE = re.compile(r"[a-z0-9]+|[\u4e00-\u9fff]", re.I)
_SEQ_QUERY_RE = re.compile(r"^(?:#|shot[_ -]?)?(\d+)$", re.I)
_SAFE_ID_RE = re.compile(r"[^\w._-]+", re.UNICODE)
SUMMARY_DRIFT_THRESHOLD = 0.60
ITEM_REWRITE_JACCARD_THRESHOLD = 0.55
ITEM_REPLACE_JACCARD_THRESHOLD = 0.35
ITEM_REPLACE_LEN_CHANGE_THRESHOLD = 0.50


def _resolve_archive_dir(archive_dir: str | Path | None) -> Path:
    if archive_dir is None or str(archive_dir).strip() == "":
        return DEFAULT_ARCHIVE_DIR
    return Path(archive_dir).expanduser().resolve()


def _sanitize_batch_id(raw_id: str | None) -> str:
    if raw_id is None or not str(raw_id).strip():
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        return f"{stamp}_{uuid.uuid4().hex[:6]}"
    raw_str = str(raw_id).strip()
    if "/" in raw_str or "\\" in raw_str or ".." in raw_str:
        raise ValueError(f"Invalid batch_id {raw_id!r}: path traversal characters not allowed")
    cleaned = _SAFE_ID_RE.sub("_", raw_str).strip("._")
    if not cleaned or cleaned in (".", ".."):
        raise ValueError(f"Invalid batch_id {raw_id!r}")
    if re.match(r"^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", cleaned, re.I):
        raise ValueError(f"Invalid batch_id {raw_id!r}: Windows reserved device name")
    return cleaned


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="microseconds")


def _atomic_write_text(target: Path, content: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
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


def _atomic_write_json(target: Path, data: Any) -> None:
    content = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    _atomic_write_text(target, content)


def _load_json_file(path: Path) -> Any:
    if not path.is_file():
        raise FileNotFoundError(f"File not found: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def _coerce_int(val: Any) -> int | None:
    if isinstance(val, bool):
        return None
    if isinstance(val, (int, float)) and math.isfinite(float(val)) and val > 0:
        return int(val)
    return None


def _is_valid_archive_entry(entry: Any) -> bool:
    return isinstance(entry, dict) and isinstance(entry.get("draft"), dict)


def _normalize_archive_entry(
    raw: Any,
    default_seq: int,
    fallback_title: str,
    override_title: str | None = None,
) -> dict[str, Any]:
    """Normalize a BatchEntry-like object, wrapper dict, or bare draft dict."""
    if not isinstance(raw, dict) and hasattr(raw, "draft"):
        seq_id = _coerce_int(getattr(raw, "seq_id", None)) or default_seq
        raw_title = override_title or getattr(raw, "title", None) or fallback_title
        draft_obj = getattr(raw, "draft")
        if not isinstance(draft_obj, dict):
            raise ValueError(f"Entry #{seq_id}: draft must be a JSON object")
        w = _coerce_int(getattr(raw, "width", None)) or _coerce_int(draft_obj.get("width"))
        h = _coerce_int(getattr(raw, "height", None)) or _coerce_int(draft_obj.get("height"))
        return {
            "seq_id": seq_id,
            "title": str(raw_title).strip() or fallback_title,
            "width": w,
            "height": h,
            "draft": dict(draft_obj),
        }

    if not isinstance(raw, dict):
        raise ValueError(f"Entry #{default_seq}: expected dict, got {type(raw).__name__}")

    if "draft" in raw and isinstance(raw["draft"], dict):
        draft_obj = dict(raw["draft"])
        raw_seq = raw.get("seq_id")
        if raw_seq is None:
            raw_seq = raw.get("id")
        if raw_seq is None:
            raw_seq = raw.get("_id")
        seq_id = _coerce_int(raw_seq) if raw_seq is not None else None
        if seq_id is None:
            seq_id = default_seq
        raw_title = (
            override_title
            or raw.get("title")
            or raw.get("_title")
            or draft_obj.get("title")
            or draft_obj.get("_title")
            or fallback_title
        )
        w = _coerce_int(raw.get("width") or raw.get("_width") or draft_obj.get("width"))
        h = _coerce_int(raw.get("height") or raw.get("_height") or draft_obj.get("height"))
    else:
        draft_obj = dict(raw)
        raw_seq = draft_obj.get("_id")
        if raw_seq is None:
            raw_seq = draft_obj.get("seq_id")
        seq_id = _coerce_int(raw_seq) if raw_seq is not None else None
        if seq_id is None:
            seq_id = default_seq
        raw_title = (
            override_title
            or draft_obj.get("_title")
            or draft_obj.get("title")
            or fallback_title
        )
        w = _coerce_int(draft_obj.get("width") or draft_obj.get("_width"))
        h = _coerce_int(draft_obj.get("height") or draft_obj.get("_height"))

    return {
        "seq_id": seq_id,
        "title": str(raw_title).strip() or fallback_title,
        "width": w,
        "height": h,
        "draft": draft_obj,
    }


def _normalize_entries_payload(
    entries_data: Any,
    *,
    title: str | None = None,
    fallback_stem: str = "Draft",
) -> list[dict[str, Any]]:
    if isinstance(entries_data, list):
        if not entries_data:
            raise ValueError("Cannot archive an empty entries list")
        result: list[dict[str, Any]] = []
        for idx, item in enumerate(entries_data, 1):
            fb = f"{title}_{idx:02d}" if title else f"{fallback_stem}_{idx:02d}"
            ov = title if (title and len(entries_data) == 1) else None
            result.append(_normalize_archive_entry(item, idx, fallback_title=fb, override_title=ov))
        return result

    if isinstance(entries_data, dict):
        if not ("summary" in entries_data or "caption" in entries_data or "items" in entries_data):
            container = entries_data.get("entries") or entries_data.get("drafts") or entries_data.get("batch")
            if isinstance(container, list):
                return _normalize_entries_payload(container, title=title, fallback_stem=fallback_stem)
        return [
            _normalize_archive_entry(
                entries_data,
                1,
                fallback_title=title or fallback_stem,
                override_title=title,
            )
        ]

    if hasattr(entries_data, "draft"):
        return [
            _normalize_archive_entry(
                entries_data,
                1,
                fallback_title=title or fallback_stem,
                override_title=title,
            )
        ]

    raise ValueError(f"Unsupported entries_data type: {type(entries_data).__name__}")


def save_batch_archive(
    entries_data: Any,
    archive_dir: str | Path | None = None,
    batch_id: str | None = None,
    *,
    title: str | None = None,
    fallback_stem: str = "Draft",
    context: dict[str, Any] | None = None,
) -> str:
    """Save a single draft or a batch entries list to <archive_dir>/<batch_id>.json.

    Returns the archived ``batch_id`` string.
    """
    target_dir = _resolve_archive_dir(archive_dir)
    bid = _sanitize_batch_id(batch_id)
    normalized_entries = _normalize_entries_payload(
        entries_data,
        title=title,
        fallback_stem=fallback_stem,
    )
    record: dict[str, Any] = {
        "batch_id": bid,
        "created_at": _now_iso(),
        "entries": normalized_entries,
    }
    if context:
        record["context"] = context
    target_path = target_dir / f"{bid}.json"
    if target_path.exists():
        print(
            f"[WARN · Archive] 批次 {bid!r} 已存在，将覆盖已有归档文件: {target_path.name}",
            file=sys.stderr,
        )
    _atomic_write_json(target_path, record)
    return bid


def _parse_iso_ts(raw: Any, fallback_mtime: float) -> float:
    if isinstance(raw, str) and raw.strip():
        try:
            dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
            return dt.timestamp()
        except ValueError:
            pass
    return fallback_mtime


def _scan_archives(archive_dir: Path) -> tuple[list[tuple[float, str, Path, dict[str, Any]]], list[Path]]:
    """Return (valid_records_newest_first, corrupt_json_paths)."""
    if not archive_dir.is_dir():
        return [], []
    records: list[tuple[float, float, str, Path, dict[str, Any]]] = []
    corrupt_paths: list[Path] = []
    for p in archive_dir.glob("*.json"):
        if not p.is_file() or p.name.startswith("."):
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception as exc:
            print(f"[WARN · Archive] 跳过损坏归档文件 {p.name}: {exc}", file=sys.stderr)
            corrupt_paths.append(p)
            continue
        if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
            corrupt_paths.append(p)
            continue
        mtime = p.stat().st_mtime
        ts = _parse_iso_ts(data.get("created_at"), mtime)
        bid = str(data.get("batch_id") or p.stem)
        records.append((ts, mtime, bid, p, data))
    records.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
    return [(ts, bid, p, data) for ts, _, bid, p, data in records], corrupt_paths


def _load_all_archives(archive_dir: Path) -> list[tuple[float, str, Path, dict[str, Any]]]:
    """Return archive records sorted newest-first as (ts, batch_id, path, data)."""
    records, _ = _scan_archives(archive_dir)
    return records


def _match_entry_exact_title(entries: list[dict[str, Any]], q_low: str) -> dict[str, Any] | None:
    for entry in entries:
        if _is_valid_archive_entry(entry) and str(entry.get("title") or "").strip().lower() == q_low:
            return entry
    return None


def _match_entry_seq(entries: list[dict[str, Any]], target_seq: int) -> dict[str, Any] | None:
    for entry in entries:
        if _is_valid_archive_entry(entry) and _coerce_int(entry.get("seq_id")) == target_seq:
            return entry
    return None


def _match_entry_substring(entries: list[dict[str, Any]], q_low: str) -> dict[str, Any] | None:
    for entry in entries:
        if _is_valid_archive_entry(entry) and q_low in str(entry.get("title") or "").lower():
            return entry
    return None


def _match_entry_in_batch(entries: list[dict[str, Any]], query: str) -> dict[str, Any] | None:
    q = query.strip()
    if not q:
        return None
    q_low = q.lower()

    hit = _match_entry_exact_title(entries, q_low)
    if hit is not None:
        return hit

    m = _SEQ_QUERY_RE.fullmatch(q)
    if m:
        hit = _match_entry_seq(entries, int(m.group(1)))
        if hit is not None:
            return hit

    return _match_entry_substring(entries, q_low)


def _find_across_batches(
    records: list[tuple[float, str, Path, dict[str, Any]]],
    query: str,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Cross-batch priority search (newest to oldest):
    1. Exact title match across all batches
    2. Sequence ID match (#2 / 2 / Shot_2 / shot_2) across all batches
    3. Substring title match across all batches
    """
    q = query.strip()
    if not q:
        return None, None
    q_low = q.lower()
    seq_match = _SEQ_QUERY_RE.fullmatch(q)
    target_seq = int(seq_match.group(1)) if seq_match else None

    # Pass 1a: exact title match across all batches (newest -> oldest)
    for _, _, _, data in records:
        hit = _match_entry_exact_title(data.get("entries") or [], q_low)
        if hit is not None:
            return data, hit

    # Pass 1b: sequence ID match across all batches (newest -> oldest)
    if target_seq is not None:
        for _, _, _, data in records:
            hit = _match_entry_seq(data.get("entries") or [], target_seq)
            if hit is not None:
                return data, hit

    # Pass 2: fallback substring match across all batches (newest -> oldest)
    for _, _, _, data in records:
        hit = _match_entry_substring(data.get("entries") or [], q_low)
        if hit is not None:
            return data, hit

    return None, None


def _tokenize(text: str) -> set[str]:
    return set(_TOKEN_RE.findall((text or "").lower()))


def _jaccard_similarity(text_a: str, text_b: str) -> float:
    toks_a = _tokenize(text_a)
    toks_b = _tokenize(text_b)
    union = toks_a | toks_b
    if not union:
        return 1.0 if text_a == text_b else 0.0
    return len(toks_a & toks_b) / len(union)


def _extract_summary_caption(draft: dict[str, Any]) -> str:
    summary = draft.get("summary")
    if isinstance(summary, dict) and summary.get("caption") is not None:
        return str(summary.get("caption") or "")
    return str(draft.get("caption") or "")


def _bbox_equal(a: Any, b: Any) -> bool:
    if a is None and b is None:
        return True
    if not (isinstance(a, list) and isinstance(b, list)) or len(a) != len(b):
        return False
    for va, vb in zip(a, b):
        if isinstance(va, bool) or isinstance(vb, bool):
            if type(va) is not type(vb) or va != vb:
                return False
        elif isinstance(va, (int, float)) and isinstance(vb, (int, float)):
            import math
            fa, fb = float(va), float(vb)
            if not (math.isfinite(fa) and math.isfinite(fb)) or abs(fa - fb) > 1e-6:
                return False
        elif va != vb:
            return False
    return True


def parse_allow_items(raw: str | None) -> set[int] | None:
    """Parse --allow-items (e.g. '0' or '0,2') into a set of 0-based item indices."""
    if raw is None:
        return None
    allowed: set[int] = set()
    for part in raw.split(","):
        tok = part.strip()
        if not tok:
            continue
        if not tok.isdigit():
            raise ValueError(f"Invalid --allow-items index {tok!r}: expected non-negative integer(s) like '0' or '0,2'")
        allowed.add(int(tok))
    if not allowed:
        raise ValueError(f"Invalid --allow-items {raw!r}: parsed to an empty index set")
    return allowed


def compute_lock_diff(
    old_draft: dict[str, Any],
    new_draft: dict[str, Any],
    *,
    allow_items: set[int] | list[int] | tuple[int, ...] | None = None,
) -> dict[str, Any]:
    """Compare old and new drafts for surgical edit lock-zone integrity."""
    allow_set: set[int] | None = set(allow_items) if allow_items is not None else None

    old_w, old_h = old_draft.get("width"), old_draft.get("height")
    new_w, new_h = new_draft.get("width"), new_draft.get("height")
    canvas_changed = (
        type(old_w) is not type(new_w)
        or type(old_h) is not type(new_h)
        or (old_w != new_w)
        or (old_h != new_h)
    )

    old_items = old_draft.get("items") if isinstance(old_draft.get("items"), list) else []
    new_items = new_draft.get("items") if isinstance(new_draft.get("items"), list) else []
    item_count_changed = len(old_items) != len(new_items)

    bbox_changed = False
    label_changed = False
    other_item_caption_changed = False
    caption_rewrite_drift = False
    changed_indices: list[int] = []
    caption_changed_indices: list[int] = []
    other_item_caption_changed_indices: list[int] = []
    rewritten_item_indices: list[int] = []
    replaced_item_indices: list[int] = []
    details: list[dict[str, Any]] = []
    warnings: list[str] = []

    if canvas_changed:
        warnings.append(f"画布尺寸变更: {old_w}x{old_h} -> {new_w}x{new_h}")

    if item_count_changed:
        warnings.append(f"items 数量变更: {len(old_items)} -> {len(new_items)}")

    max_len = max(len(old_items), len(new_items))
    for i in range(max_len):
        old_it = old_items[i] if i < len(old_items) and isinstance(old_items[i], dict) else None
        new_it = new_items[i] if i < len(new_items) and isinstance(new_items[i], dict) else None

        if old_it is None or new_it is None:
            bbox_changed = True
            label_changed = True
            changed_indices.append(i)
            status = "added" if old_it is None else "removed"
            details.append({"index": i, "status": status})
            warnings.append(f"items[{i}] 被{'新增' if old_it is None else '删除'}")
            continue

        item_bbox_diff = not _bbox_equal(old_it.get("bbox"), new_it.get("bbox"))
        item_label_diff = old_it.get("label") != new_it.get("label")
        old_cap = str(old_it.get("caption") or "")
        new_cap = str(new_it.get("caption") or "")
        item_caption_diff = old_cap != new_cap

        if item_bbox_diff:
            bbox_changed = True
            warnings.append(f"items[{i}].bbox 变更: {old_it.get('bbox')} -> {new_it.get('bbox')}")
        if item_label_diff:
            label_changed = True
            warnings.append(f"items[{i}].label 变更: {old_it.get('label')!r} -> {new_it.get('label')!r}")
        if item_bbox_diff or item_label_diff:
            changed_indices.append(i)
            details.append(
                {
                    "index": i,
                    "bbox_changed": item_bbox_diff,
                    "old_bbox": old_it.get("bbox"),
                    "new_bbox": new_it.get("bbox"),
                    "label_changed": item_label_diff,
                    "old_label": old_it.get("label"),
                    "new_label": new_it.get("label"),
                }
            )
        if item_caption_diff:
            caption_changed_indices.append(i)
            if allow_set is not None:
                if i not in allow_set:
                    other_item_caption_changed = True
                    other_item_caption_changed_indices.append(i)
                    warnings.append(
                        f"items[{i}].caption 发生改动，但不在 --allow-items 白名单 {sorted(allow_set)} 内 "
                        f"(other_item_caption_changed)"
                    )
            else:
                cap_jacc = _jaccard_similarity(old_cap, new_cap)
                old_len = len(old_cap.strip())
                new_len = len(new_cap.strip())
                len_change = abs(new_len - old_len) / max(1, old_len) if old_len > 0 else (1.0 if new_len > 0 else 0.0)
                if cap_jacc < ITEM_REWRITE_JACCARD_THRESHOLD:
                    rewritten_item_indices.append(i)
                if cap_jacc < ITEM_REPLACE_JACCARD_THRESHOLD and len_change > ITEM_REPLACE_LEN_CHANGE_THRESHOLD:
                    replaced_item_indices.append(i)

    if allow_set is None:
        if len(rewritten_item_indices) > 1:
            caption_rewrite_drift = True
            warnings.append(
                f"多于 1 个 item 的 caption 被整段重写（Jaccard < {ITEM_REWRITE_JACCARD_THRESHOLD:.2f}）: "
                f"items {rewritten_item_indices} (caption_rewrite_drift)"
            )
        if replaced_item_indices:
            caption_rewrite_drift = True
            warnings.append(
                f"检测到 item caption 被整段替换（Jaccard < {ITEM_REPLACE_JACCARD_THRESHOLD:.2f} 且长度变化 > 50%）: "
                f"items {replaced_item_indices} (caption_rewrite_drift)"
            )

    old_sum = _extract_summary_caption(old_draft)
    new_sum = _extract_summary_caption(new_draft)
    jaccard = _jaccard_similarity(old_sum, new_sum)
    summary_drift = jaccard < SUMMARY_DRIFT_THRESHOLD
    if summary_drift:
        warnings.append(
            f"summary.caption 词集 Jaccard 相似度 {jaccard:.2f} < {SUMMARY_DRIFT_THRESHOLD:.2f}（疑似画风/场景大幅漂移）"
        )

    passed_strict = not (
        canvas_changed
        or bbox_changed
        or label_changed
        or summary_drift
        or other_item_caption_changed
        or caption_rewrite_drift
    )
    return {
        "canvas_changed": canvas_changed,
        "old_canvas": [old_w, old_h],
        "new_canvas": [new_w, new_h],
        "item_count_changed": item_count_changed,
        "bbox_changed": bbox_changed,
        "label_changed": label_changed,
        "summary_jaccard": round(jaccard, 4),
        "summary_drift": summary_drift,
        "allow_items": sorted(allow_set) if allow_set is not None else None,
        "other_item_caption_changed": other_item_caption_changed,
        "other_item_caption_changed_indices": other_item_caption_changed_indices,
        "caption_rewrite_drift": caption_rewrite_drift,
        "rewritten_item_indices": rewritten_item_indices,
        "replaced_item_indices": replaced_item_indices,
        "changed_indices": changed_indices,
        "caption_changed_indices": caption_changed_indices,
        "details": details,
        "warnings": warnings,
        "passed_strict": passed_strict,
    }


def lock_diff(
    old_draft: dict[str, Any],
    new_draft: dict[str, Any],
    *,
    strict: bool = True,
    allow_items: set[int] | list[int] | tuple[int, ...] | None = None,
) -> dict[str, Any]:
    """Programmatic entry point for lock-zone verification (used by deliver_prompt.py)."""
    report = compute_lock_diff(old_draft, new_draft, allow_items=allow_items)
    report["strict"] = bool(strict)
    report["passed"] = bool(report["passed_strict"]) if strict else True
    return report


def _cmd_save(args: argparse.Namespace) -> int:
    src = Path(args.json_or_batch)
    try:
        raw = _load_json_file(src)
        bid = save_batch_archive(
            raw,
            archive_dir=args.archive_dir,
            batch_id=args.batch_id,
            title=args.title,
            fallback_stem=src.stem,
        )
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.json:
        target_path = _resolve_archive_dir(args.archive_dir) / f"{bid}.json"
        saved = json.loads(target_path.read_text(encoding="utf-8"))
        out = {
            "batch_id": bid,
            "created_at": saved.get("created_at"),
            "archive_path": str(target_path),
            "count": len(saved.get("entries") or []),
            "titles": [e.get("title") for e in (saved.get("entries") or [])],
        }
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print(bid)
    return 0


def _cmd_list(args: argparse.Namespace) -> int:
    archive_dir = _resolve_archive_dir(args.archive_dir)
    records = _load_all_archives(archive_dir)
    limit = max(0, int(args.limit))
    sliced = records[:limit] if limit > 0 else []

    if args.json:
        payload = []
        for _, bid, _, data in sliced:
            entries = data.get("entries") or []
            payload.append(
                {
                    "batch_id": bid,
                    "created_at": data.get("created_at"),
                    "count": len(entries),
                    "context": data.get("context") or {},
                    "titles": [e.get("title") for e in entries if isinstance(e, dict)],
                    "entries": [
                        {
                            "seq_id": e.get("seq_id"),
                            "title": e.get("title"),
                            "width": e.get("width"),
                            "height": e.get("height"),
                        }
                        for e in entries
                        if isinstance(e, dict)
                    ],
                }
            )
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    if not sliced:
        print(f"(No archived batches found in {archive_dir})")
        return 0

    for _, bid, _, data in sliced:
        entries = data.get("entries") or []
        created = data.get("created_at") or "unknown"
        titles = [f"#{e.get('seq_id', '?')} {e.get('title', 'Untitled')}" for e in entries if isinstance(e, dict)]
        ctx = data.get("context") or {}
        ctx_parts = []
        if ctx.get("mode"):
            ctx_parts.append(f"mode={ctx['mode']}")
        if ctx.get("intents"):
            ctx_parts.append(f"intent={','.join(ctx['intents'])}")
        if ctx.get("lab"):
            ctx_parts.append("lab")
        ctx_seg = f"  <{' '.join(ctx_parts)}>" if ctx_parts else ""
        print(f"{bid}  [{created}]{ctx_seg}  ({len(entries)} entries): {', '.join(titles)}")
    return 0


def _cmd_find(args: argparse.Namespace) -> int:
    archive_dir = _resolve_archive_dir(args.archive_dir)
    records = _load_all_archives(archive_dir)

    if args.batch_id:
        try:
            sanitized_bid = _sanitize_batch_id(args.batch_id)
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2
        records = [r for r in records if r[1] == sanitized_bid]
        if not records:
            print(f"Error: archive batch not found: {args.batch_id}", file=sys.stderr)
            return 1

    matched_batch, matched_entry = _find_across_batches(records, args.query)

    if matched_batch is None or matched_entry is None:
        scope = f"batch {args.batch_id}" if args.batch_id else str(archive_dir)
        print(f"Error: no archived draft matching {args.query!r} in {scope}", file=sys.stderr)
        return 1

    draft = matched_entry.get("draft")
    out_path_str: str | None = None
    if args.out:
        out_path = Path(args.out)
        _atomic_write_json(out_path, draft)
        out_path_str = str(out_path)

    if args.json:
        report = {
            "batch_id": matched_batch.get("batch_id"),
            "created_at": matched_batch.get("created_at"),
            "seq_id": matched_entry.get("seq_id"),
            "title": matched_entry.get("title"),
            "width": matched_entry.get("width"),
            "height": matched_entry.get("height"),
            "out": out_path_str,
            "draft": draft,
        }
        print(json.dumps(report, ensure_ascii=False, indent=2))
    elif out_path_str:
        print(
            f"[ARCHIVE FOUND] batch={matched_batch.get('batch_id')} | "
            f"#{matched_entry.get('seq_id')} {matched_entry.get('title')} -> {out_path_str}"
        )
    else:
        print(json.dumps(draft, ensure_ascii=False, indent=2))
    return 0


def _cmd_lock_diff(args: argparse.Namespace) -> int:
    try:
        allow_items = parse_allow_items(args.allow_items)
        old_draft = _load_json_file(Path(args.old_draft))
        new_draft = _load_json_file(Path(args.new_draft))
        if not isinstance(old_draft, dict) or not isinstance(new_draft, dict):
            raise ValueError("Both old_draft and new_draft must be JSON objects")
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    report = compute_lock_diff(old_draft, new_draft, allow_items=allow_items)

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        if report["passed_strict"]:
            print(
                f"[LOCK OK] summary_jaccard={report['summary_jaccard']:.2f} | "
                f"changed_indices={report['changed_indices']} | "
                f"caption_changed_indices={report['caption_changed_indices']}"
            )
            print("  锁区完整：画布、BBox、Label 均未改动，summary.caption 与条目词集保持稳定。")
        else:
            flags: list[str] = []
            if report["canvas_changed"]:
                flags.append("canvas_changed=True")
            if report["bbox_changed"]:
                flags.append("bbox_changed=True")
            if report["label_changed"]:
                flags.append("label_changed=True")
            if report["summary_drift"]:
                flags.append("summary_drift=True")
            if report["other_item_caption_changed"]:
                flags.append("other_item_caption_changed=True")
            if report["caption_rewrite_drift"]:
                flags.append("caption_rewrite_drift=True")
            print(
                f"[LOCK DRIFT WARN] {', '.join(flags)} | "
                f"summary_jaccard={report['summary_jaccard']:.2f} | "
                f"changed_indices={report['changed_indices']} | "
                f"caption_changed_indices={report['caption_changed_indices']}"
            )
            for w in report["warnings"]:
                print(f"  [WARN] {w}")

    if args.strict and not report["passed_strict"]:
        return 1
    return 0


def _cmd_prune(args: argparse.Namespace) -> int:
    keep = int(args.keep)
    if keep < 0:
        print("Error: --keep must be >= 0", file=sys.stderr)
        return 2
    archive_dir = _resolve_archive_dir(args.archive_dir)
    records, corrupt_paths = _scan_archives(archive_dir)
    to_remove = records[keep:]
    removed_ids: list[str] = []
    for _, bid, path, _ in to_remove:
        try:
            path.unlink()
            removed_ids.append(bid)
        except OSError as exc:
            print(f"[WARN · Archive] 清理归档 {path.name} 失败: {exc}", file=sys.stderr)

    removed_corrupt: list[str] = []
    for cpath in corrupt_paths:
        try:
            cpath.unlink()
            removed_corrupt.append(cpath.name)
        except OSError as exc:
            print(f"[WARN · Archive] 清理损坏归档 {cpath.name} 失败: {exc}", file=sys.stderr)

    kept_count = len(records) - len(removed_ids)
    if args.json:
        print(
            json.dumps(
                {
                    "archive_dir": str(archive_dir),
                    "kept": kept_count,
                    "removed": len(removed_ids),
                    "removed_batch_ids": removed_ids,
                    "removed_corrupt": len(removed_corrupt),
                    "removed_corrupt_files": removed_corrupt,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        corrupt_seg = f" | Corrupt cleaned: {len(removed_corrupt)}" if removed_corrupt else ""
        print(f"[ARCHIVE PRUNE] Kept: {kept_count} | Removed: {len(removed_ids)}{corrupt_seg}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_save = sub.add_parser("save", help="Save a single draft or batch entries list to the archive")
    p_save.add_argument("json_or_batch", help="Path to draft JSON or batch JSON file")
    p_save.add_argument("--batch-id", default=None, help="Explicit batch ID (default: timestamp + random hex)")
    p_save.add_argument("--title", default=None, help="Optional title override for single draft")
    p_save.add_argument("--archive-dir", default=None, help="Custom archive directory")
    p_save.add_argument("--json", action="store_true", help="Output structured JSON")
    p_save.set_defaults(func=_cmd_save)

    p_list = sub.add_parser("list", help="List recent archived batches (newest first)")
    p_list.add_argument("--limit", type=int, default=20, help="Max batches to show (default: 20)")
    p_list.add_argument("--archive-dir", default=None, help="Custom archive directory")
    p_list.add_argument("--json", action="store_true", help="Output structured JSON")
    p_list.set_defaults(func=_cmd_list)

    p_find = sub.add_parser("find", help="Find the most recent archived draft by title or sequence ID")
    p_find.add_argument("query", help="Title or sequence ID (e.g. '#2', '2', 'Shot_2')")
    p_find.add_argument("--batch-id", default=None, help="Restrict search to a specific batch ID")
    p_find.add_argument("--archive-dir", default=None, help="Custom archive directory")
    p_find.add_argument("--out", default=None, help="Atomically write the matched draft JSON to this path")
    p_find.add_argument("--json", action="store_true", help="Output structured JSON")
    p_find.set_defaults(func=_cmd_find)

    p_diff = sub.add_parser("lock-diff", help="Check surgical edit lock-zone integrity between old and new drafts")
    p_diff.add_argument("old_draft", help="Path to original draft JSON")
    p_diff.add_argument("new_draft", help="Path to edited draft JSON")
    p_diff.add_argument(
        "--allow-items",
        default=None,
        help="Comma-separated 0-based item indices allowed to edit caption (e.g. '0' or '0,2')",
    )
    p_diff.add_argument(
        "--strict",
        action="store_true",
        help="Return exit code 1 if bbox/label/canvas/summary/caption-guard drift occurs",
    )
    p_diff.add_argument("--json", action="store_true", help="Output structured JSON")
    p_diff.set_defaults(func=_cmd_lock_diff)

    p_prune = sub.add_parser("prune", help="Keep the N most recent archive batches and remove older/corrupt ones")
    p_prune.add_argument("--keep", type=int, default=30, help="Number of recent batches to keep (default: 30)")
    p_prune.add_argument("--archive-dir", default=None, help="Custom archive directory")
    p_prune.add_argument("--json", action="store_true", help="Output structured JSON")
    p_prune.set_defaults(func=_cmd_prune)

    args = parser.parse_args()
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
