#!/usr/bin/env python3
"""MOSS-Image dynamic pitfall ledger CLI (v11.0).

Manages `references/moss_pitfalls.json` with a hard cap of MAX_ENTRIES = 24,
regex validation, duplicate checks, atomic writes with flock, hit counting,
and age/hit-aware pruning. Pure Python 3 standard library.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    import fcntl
except ImportError:
    fcntl = None  # type: ignore[assignment]

sys.dont_write_bytecode = True

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except Exception:
        pass

SKILL_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LEDGER_PATH = SKILL_ROOT / "references" / "moss_pitfalls.json"
MAX_ENTRIES = 24
VALID_STATUSES = ("active", "archived")
ID_NUM_RE = re.compile(r"^P(\d+)$", re.IGNORECASE)

# Benign probe strings covering uppercase/lowercase, common prepositions, and punctuation
BROAD_PATTERN_PROBES = (
    "",
    "a quiet wooden table in soft morning light",
    "The sunlit room with a cup of tea on the desk.",
    "A ceramic vase sits beside the window, casting a gentle shadow.",
    "holding a red umbrella on a quiet street",
    "cool diffused sky-blue ambient twilight across neutral skin",
    "午后阳光照在安静的木质长椅上",
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _safe_int_hits(val: Any) -> int:
    """Safely coerce hits to a non-negative int, degrading invalid values to 0."""
    if isinstance(val, bool) or val is None:
        return 0
    try:
        parsed = int(val)
        return max(0, parsed)
    except (ValueError, TypeError):
        return 0


def _parse_iso_ts(val: Any) -> float:
    """Parse an ISO-8601 timestamp string to UTC epoch seconds; return 0.0 if missing/invalid."""
    if not isinstance(val, str) or not val.strip():
        return 0.0
    s = val.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except (ValueError, TypeError):
        return 0.0


def load_ledger(path: Path, *, allow_missing: bool = False) -> list[dict[str, Any]]:
    """Load and validate the pitfall ledger JSON array, preserving created_at and last_hit."""
    if not path.exists():
        if allow_missing:
            return []
        raise FileNotFoundError(f"Ledger file not found: {path}")

    raw = path.read_text(encoding="utf-8")
    data = json.loads(raw)
    if not isinstance(data, list):
        raise ValueError(f"Ledger root must be a JSON array: {path}")

    active_raw = sum(
        1 for it in data
        if isinstance(it, dict) and str(it.get("status", "active")).strip().lower() == "active"
    )
    if active_raw > MAX_ENTRIES:
        raise ValueError(f"Ledger exceeds MAX_ENTRIES ({MAX_ENTRIES}) active entries: found {active_raw}")

    entries: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(data):
        if not isinstance(item, dict):
            raise ValueError(f"Entry #{idx} must be a JSON object")
        for req_k in ("id", "pattern", "reason", "replacement"):
            if req_k not in item or item[req_k] is None:
                raise ValueError(f"Entry #{idx} missing required key {req_k!r}")
        entry = dict(item)
        entry["id"] = str(item["id"]).strip()
        if not entry["id"] or entry["id"] in seen_ids:
            raise ValueError(f"Entry #{idx} has empty or duplicate id {entry['id']!r}")
        seen_ids.add(entry["id"])
        entry["pattern"] = str(item["pattern"])
        if not entry["pattern"].strip():
            raise ValueError(f"Entry {entry['id']} has empty pattern")
        try:
            re.compile(entry["pattern"], re.IGNORECASE)
        except re.error as exc:
            raise ValueError(f"Entry {entry['id']} has invalid regex: {exc}") from exc
        entry["reason"] = str(item["reason"]).strip()
        entry["replacement"] = str(item["replacement"]).strip()
        if not entry["reason"] or not entry["replacement"]:
            raise ValueError(f"Entry {entry['id']} has empty reason or replacement")
        entry["hits"] = _safe_int_hits(item.get("hits", 0))
        entry["status"] = str(item.get("status", "active")).strip().lower()
        if "created_at" in item and item["created_at"] is not None:
            entry["created_at"] = str(item["created_at"]).strip()
        if "last_hit" in item and item["last_hit"] is not None:
            entry["last_hit"] = str(item["last_hit"]).strip()
        if "model_version" in item and item["model_version"] is not None:
            mv = str(item["model_version"]).strip()
            if mv:
                entry["model_version"] = mv
        if entry["status"] not in VALID_STATUSES:
            raise ValueError(
                f"Entry {entry['id']} has invalid status {entry['status']!r}"
            )
        entries.append(entry)
    return entries


@contextmanager
def _ledger_lock(path: Path):
    """Transaction-scoped exclusive flock without unlinking the lockfile (avoids flock race)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.parent / f".{path.name}.lock"
    lock_fh = None
    if fcntl is not None:
        try:
            lock_fh = open(lock_path, "a+", encoding="utf-8")
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
        except OSError:
            if lock_fh is not None:
                try:
                    lock_fh.close()
                except OSError:
                    pass
                lock_fh = None
    try:
        yield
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


def save_ledger_atomic(path: Path, entries: list[dict[str, Any]], *, _already_locked: bool = False) -> None:
    """Atomically write the ledger JSON array to disk with optional fcntl.flock serialization."""
    active_count = sum(1 for e in entries if str(e.get("status", "active")).strip().lower() == "active")
    if active_count > MAX_ENTRIES:
        raise ValueError(
            f"Refusing to write {active_count} active entries (exceeds MAX_ENTRIES={MAX_ENTRIES})"
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(entries, ensure_ascii=False, indent=2) + "\n"

    def _do_write() -> None:
        fd, tmp_name = tempfile.mkstemp(
            dir=str(path.parent),
            prefix=f".tmp_{path.name}.",
            suffix=".tmp",
        )
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, path)
        except Exception:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
            raise

    if _already_locked:
        _do_write()
    else:
        with _ledger_lock(path):
            _do_write()


def get_active_pitfalls(path: Path = DEFAULT_LEDGER_PATH) -> list[dict[str, Any]]:
    """Return active pitfall entries for downstream callers such as lint.py."""
    if not path.exists():
        return []
    entries = load_ledger(path, allow_missing=True)
    return [e for e in entries if e.get("status", "active") == "active"]


def _next_auto_id(entries: list[dict[str, Any]]) -> str:
    existing_ids = {e["id"].upper() for e in entries}
    max_num = 0
    for e in entries:
        m = ID_NUM_RE.match(e["id"])
        if m:
            max_num = max(max_num, int(m.group(1)))
    candidate_num = max_num + 1
    while f"P{candidate_num:02d}" in existing_ids:
        candidate_num += 1
    return f"P{candidate_num:02d}"


def _find_entry_index(entries: list[dict[str, Any]], entry_id: str) -> int:
    target = entry_id.strip().upper()
    for idx, entry in enumerate(entries):
        if entry["id"].upper() == target:
            return idx
    return -1


def cmd_list(args: argparse.Namespace) -> int:
    path = Path(args.file) if args.file else DEFAULT_LEDGER_PATH
    try:
        entries = load_ledger(path)
    except (FileNotFoundError, ValueError, TypeError, json.JSONDecodeError, KeyError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    shown = entries if args.all else [e for e in entries if e["status"] == "active"]
    if args.json:
        print(json.dumps(shown, ensure_ascii=False, indent=2))
        return 0

    active_count = sum(1 for e in entries if e["status"] == "active")
    print(f"MOSS Pitfall Ledger ({path.name}) | active: {active_count}/{MAX_ENTRIES} | total: {len(entries)}")
    if not shown:
        print("(no entries)")
        return 0

    for e in shown:
        ts_parts = []
        if e.get("model_version"):
            ts_parts.append(f"model={e['model_version']}")
        if e.get("created_at"):
            ts_parts.append(f"created={e['created_at']}")
        if e.get("last_hit"):
            ts_parts.append(f"last_hit={e['last_hit']}")
        ts_suffix = f", {', '.join(ts_parts)}" if ts_parts else ""
        print(
            f"- [{e['id']}] ({e['status']}, hits={e['hits']}{ts_suffix}) "
            f"pattern: {e['pattern']}\n"
            f"  reason: {e['reason']}\n"
            f"  replacement: {e['replacement']}"
        )
    return 0


def cmd_add(args: argparse.Namespace) -> int:
    path = Path(args.file) if args.file else DEFAULT_LEDGER_PATH
    pattern = args.pattern
    reason = args.reason.strip()
    replacement = args.replacement.strip()
    model_version = args.model_version.strip() if getattr(args, "model_version", None) else ""

    if not pattern or not pattern.strip():
        print("Error: --pattern cannot be empty.", file=sys.stderr)
        return 1
    if not reason:
        print("Error: --reason cannot be empty.", file=sys.stderr)
        return 1
    if not replacement:
        print("Error: --replacement cannot be empty.", file=sys.stderr)
        return 1

    try:
        compiled_rx = re.compile(pattern, re.IGNORECASE)
    except re.error as exc:
        print(f"Error: invalid regex pattern {pattern!r}: {exc}", file=sys.stderr)
        return 1

    if any(compiled_rx.search(probe) is not None for probe in BROAD_PATTERN_PROBES):
        print(
            f"Error: overly broad regex pattern {pattern!r} matches empty string or generic benign text; "
            f"please anchor a specific pitfall phrase.",
            file=sys.stderr,
        )
        return 1

    with _ledger_lock(path):
        try:
            entries = load_ledger(path, allow_missing=True)
        except (ValueError, TypeError, json.JSONDecodeError, KeyError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1

        # Duplicate pattern check
        for existing in entries:
            if existing["pattern"].strip() == pattern.strip():
                print(
                    f"Error: duplicate pattern already exists under {existing['id']}: {pattern!r}",
                    file=sys.stderr,
                )
                return 1

        # ID assignment and duplicate ID check
        if args.id:
            entry_id = args.id.strip()
            if not entry_id:
                print("Error: --id cannot be empty.", file=sys.stderr)
                return 1
            if _find_entry_index(entries, entry_id) != -1:
                print(f"Error: duplicate id {entry_id!r} already exists.", file=sys.stderr)
                return 1
        else:
            entry_id = _next_auto_id(entries)

        # Hard cap enforcement on active entries
        active_count = sum(1 for e in entries if e["status"] == "active")
        if active_count >= MAX_ENTRIES:
            print(
                f"Error: ledger has reached the hard cap of {MAX_ENTRIES} active entries "
                f"(active={active_count}, total={len(entries)}). "
                f"Run `pitfall_ledger.py prune --keep 18` or `pitfall_ledger.py remove <id>` "
                f"to evict low-hit entries before adding new ones.",
                file=sys.stderr,
            )
            return 1

        new_entry = {
            "id": entry_id,
            "pattern": pattern,
            "reason": reason,
            "replacement": replacement,
            "hits": 0,
            "status": "active",
            "created_at": _utc_now_iso(),
        }
        if model_version:
            new_entry["model_version"] = model_version
        entries.append(new_entry)
        save_ledger_atomic(path, entries, _already_locked=True)
    new_active = sum(1 for e in entries if e["status"] == "active")
    print(f"Added {entry_id} (active: {new_active}/{MAX_ENTRIES})")
    return 0


def cmd_hit(args: argparse.Namespace) -> int:
    path = Path(args.file) if args.file else DEFAULT_LEDGER_PATH
    with _ledger_lock(path):
        try:
            entries = load_ledger(path)
        except (FileNotFoundError, ValueError, TypeError, json.JSONDecodeError, KeyError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1

        idx = _find_entry_index(entries, args.id)
        if idx == -1:
            print(f"Error: entry id {args.id!r} not found.", file=sys.stderr)
            return 1

        entries[idx]["hits"] = _safe_int_hits(entries[idx].get("hits", 0)) + 1
        entries[idx]["last_hit"] = _utc_now_iso()
        save_ledger_atomic(path, entries, _already_locked=True)
        print(f"Hit {entries[idx]['id']} -> hits={entries[idx]['hits']}")
        return 0


def cmd_remove(args: argparse.Namespace) -> int:
    path = Path(args.file) if args.file else DEFAULT_LEDGER_PATH
    with _ledger_lock(path):
        try:
            entries = load_ledger(path)
        except (FileNotFoundError, ValueError, TypeError, json.JSONDecodeError, KeyError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1

        idx = _find_entry_index(entries, args.id)
        if idx == -1:
            print(f"Error: entry id {args.id!r} not found.", file=sys.stderr)
            return 1

        removed = entries.pop(idx)
        save_ledger_atomic(path, entries, _already_locked=True)
        print(f"Removed {removed['id']} (remaining: {len(entries)}/{MAX_ENTRIES})")
        return 0


def cmd_prune(args: argparse.Namespace) -> int:
    path = Path(args.file) if args.file else DEFAULT_LEDGER_PATH
    if args.keep < 0 or args.keep > MAX_ENTRIES:
        print(f"Error: --keep must be between 0 and {MAX_ENTRIES}.", file=sys.stderr)
        return 1

    with _ledger_lock(path):
        try:
            entries = load_ledger(path)
        except (FileNotFoundError, ValueError, TypeError, json.JSONDecodeError, KeyError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1

        # Keep highest-hit entries first; among equal hits (especially hits == 0),
        # protect newer entries (newer created_at / higher index) and evict oldest zero-hit entries first.
        ranked = sorted(
            enumerate(entries),
            key=lambda pair: (
                -_safe_int_hits(pair[1].get("hits", 0)),
                0 if pair[1].get("status", "active") == "active" else 1,
                -_parse_iso_ts(pair[1].get("created_at")),
                -pair[0],
            ),
        )
        kept = [entry for _, entry in ranked[: args.keep]]
        removed = [entry for _, entry in ranked[args.keep :]]

        save_ledger_atomic(path, kept, _already_locked=True)
    removed_ids = ", ".join(e["id"] for e in removed) if removed else "none"
    print(f"Pruned ledger: kept={len(kept)}, removed={len(removed)} ({removed_ids})")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pitfall_ledger.py",
        description="Manage MOSS-Image battle-tested pitfall ledger (max 24 active entries).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="List active (or --all) pitfall entries.")
    p_list.add_argument("--all", action="store_true", help="Include archived entries.")
    p_list.add_argument("--file", "--pitfall-ledger", dest="file", default=None, help="Path to ledger JSON file.")
    p_list.add_argument("--json", action="store_true", help="Output raw JSON array.")
    p_list.set_defaults(func=cmd_list)

    p_add = sub.add_parser("add", help="Validate and add a new pitfall entry.")
    p_add.add_argument("--pattern", required=True, help="Python regex pattern.")
    p_add.add_argument("--reason", required=True, help="Short Chinese reason.")
    p_add.add_argument("--replacement", required=True, help="Positive physical replacement.")
    p_add.add_argument("--id", default=None, help="Optional explicit ID (default auto P##).")
    p_add.add_argument("--model-version", dest="model_version", default=None, help="Optional model version tag (e.g. moss-v1.5).")
    p_add.add_argument("--file", "--pitfall-ledger", dest="file", default=None, help="Path to ledger JSON file.")
    p_add.set_defaults(func=cmd_add)

    p_hit = sub.add_parser("hit", help="Increment hit counter for an entry ID.")
    p_hit.add_argument("id", help="Entry ID (e.g. P01).")
    p_hit.add_argument("--file", "--pitfall-ledger", dest="file", default=None, help="Path to ledger JSON file.")
    p_hit.set_defaults(func=cmd_hit)

    p_remove = sub.add_parser("remove", help="Remove an entry by ID.")
    p_remove.add_argument("id", help="Entry ID (e.g. P01).")
    p_remove.add_argument("--file", "--pitfall-ledger", dest="file", default=None, help="Path to ledger JSON file.")
    p_remove.set_defaults(func=cmd_remove)

    p_prune = sub.add_parser("prune", help="Keep top N entries (evicting oldest zero-hit entries first).")
    p_prune.add_argument("--keep", type=int, default=16, help=f"Number of top entries to keep (0-{MAX_ENTRIES}, default: 16).")
    p_prune.add_argument("--file", "--pitfall-ledger", dest="file", default=None, help="Path to ledger JSON file.")
    p_prune.set_defaults(func=cmd_prune)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
