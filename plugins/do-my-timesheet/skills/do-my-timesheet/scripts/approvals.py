#!/usr/bin/env python3
"""Record the week the person approved, so the hook asks once instead of once per write.

Usage:
  approvals.py record < approved.json

approved.json: {"harvest": [log_time arguments], "chronos": [chronos add entries]}
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import sys
import time
from collections import defaultdict

import config

TTL_SECONDS = 3 * 3600
STORE_NAME = "approved-writes.json"


def store_path() -> str:
    return os.path.join(config.home(), STORE_NAME)


def harvest_key(entry: dict) -> list | None:
    try:
        return [str(entry["spent_at"]), int(entry["project_id"]), int(entry["task_id"]),
                round(float(entry["hours"]), 2), str(entry.get("notes") or "")]
    except (KeyError, TypeError, ValueError):
        return None


def chronos_key(entry: dict) -> list | None:
    try:
        return [str(entry["date"]), str(entry["projectId"]), str(entry["taskId"]),
                round(float(entry["hours"]), 2), str(entry.get("notes") or ""),
                str(entry.get("workLocation") or "")]
    except (KeyError, TypeError, ValueError):
        return None


KEYS = {"harvest": harvest_key, "chronos": chronos_key}
DATE_FIELD = {"harvest": "spent_at", "chronos": "date"}


def parse(batch: object) -> dict:
    if not isinstance(batch, dict) or not set(batch) <= set(KEYS):
        raise ValueError('expected {"harvest": [...], "chronos": [...]}')
    parsed = {}
    for system, key in KEYS.items():
        entries = batch.get(system) or []
        if not isinstance(entries, list):
            raise ValueError(f"{system} must be a list")
        for i, entry in enumerate(entries):
            if not isinstance(entry, dict) or key(entry) is None:
                raise ValueError(f"{system}[{i}] is missing a field or has a bad value")
        parsed[system] = entries
    if not any(parsed.values()):
        raise ValueError("no entries to approve")
    return parsed


def summary(batch: dict) -> str:
    parts = []
    for system, entries in batch.items():
        if not entries:
            continue
        days: dict[str, float] = defaultdict(float)
        for entry in entries:
            days[str(entry[DATE_FIELD[system]])] += float(entry["hours"])
        per_day = ", ".join(f"{day} {hours:.2f}h" for day, hours in sorted(days.items()))
        total = sum(days.values())
        parts.append(f"{system.capitalize()} {len(entries)} entries, {total:.2f}h ({per_day})")
    return "; ".join(parts)


@contextlib.contextmanager
def locked_store():
    path = store_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield path


def save(path: str, store: dict) -> None:
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(store, fh)
    os.replace(tmp, path)


def record(batch: dict, now: float | None = None) -> None:
    now = time.time() if now is None else now
    store: dict[str, object] = {"expires": now + TTL_SECONDS}
    for system, key in KEYS.items():
        store[system] = [{"key": key(entry), "used": False} for entry in batch.get(system, [])]
    with locked_store() as path:
        save(path, store)


def consume(system: str, entries: list, now: float | None = None) -> bool:
    """Mark the entries as used when every one matches an unused approved entry."""
    now = time.time() if now is None else now
    keys = [KEYS[system](entry) if isinstance(entry, dict) else None for entry in entries]
    if not keys or None in keys:
        return False
    with locked_store() as path:
        try:
            with open(path, encoding="utf-8") as fh:
                store = json.load(fh)
        except (OSError, ValueError):
            return False
        if not isinstance(store, dict) or store.get("expires", 0) < now:
            return False
        approved = store.get(system) or []
        picked = []
        for key in keys:
            match = next((i for i, item in enumerate(approved)
                          if not item.get("used") and i not in picked and item.get("key") == key), None)
            if match is None:
                return False
            picked.append(match)
        for i in picked:
            approved[i]["used"] = True
        save(path, store)
    return True


def main() -> int:
    if sys.argv[1:] != ["record"]:
        print((__doc__ or "").strip(), file=sys.stderr)
        return 2
    try:
        batch = parse(json.load(sys.stdin))
    except ValueError as exc:
        print(f"approvals: {exc}", file=sys.stderr)
        return 1
    record(batch)
    print(json.dumps({"recorded": summary(batch), "valid_for_hours": TTL_SECONDS // 3600}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
