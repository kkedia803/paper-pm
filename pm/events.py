"""Append-only event log — the single source of truth.

Every state change (deposit, order, fill, corporate action, pause) is one JSON line in
state/events.jsonl. Portfolio state is *derived* by replaying the log (pm/state.py), so the
whole history is auditable and reproducible, and git keeps a tamper-evident record.

The file is merged with git's `union` driver (see .gitattributes), so concurrent appends from
the watcher and the PM agent never conflict; replay orders events by (ts, id).
"""
from __future__ import annotations

import itertools
import json
import secrets
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from .clock import iso, now_ist, parse_ts

EVENT_TYPES = {
    "ACCOUNT_OPENED",
    "DEPOSIT",
    "WITHDRAWAL",
    "ORDER_PLACED",
    "ORDER_MODIFIED",
    "ORDER_TRIGGERED",
    "ORDER_CANCELLED",
    "ORDER_REJECTED",
    "ORDER_EXPIRED",
    "FILL",
    "CORPORATE_ACTION",
    "TRADING_PAUSED",
    "TRADING_RESUMED",
    "NOTE",
}

# Event types the PM agent (actor "pm") may create. Fills, corporate actions etc. can only
# come from the engine; ingest rejects anything else arriving on an agent branch.
AGENT_EVENT_TYPES = {"ORDER_PLACED", "ORDER_MODIFIED", "ORDER_CANCELLED", "TRADING_PAUSED", "NOTE"}
ACTORS = {"engine", "pm", "user", "system"}


_seq = itertools.count()


def new_id(prefix: str, when: datetime | None = None) -> str:
    """Sortable unique id: timestamp, then an in-process sequence (keeps same-second events in
    emission order), then randomness (keeps ids unique across machines)."""
    when = when or now_ist()
    return f"{prefix}-{when.strftime('%Y%m%d-%H%M%S')}-{next(_seq) % 100000:05d}{secrets.token_hex(2)}"


def make_event(type_: str, actor: str, data: dict[str, Any], ts: datetime | None = None) -> dict:
    if type_ not in EVENT_TYPES:
        raise ValueError(f"unknown event type {type_}")
    if actor not in ACTORS:
        raise ValueError(f"unknown actor {actor}")
    ts = ts or now_ist()
    return {"id": new_id("E", ts), "ts": iso(ts), "type": type_, "actor": actor, "data": data}


def sort_key(ev: dict) -> tuple:
    return (parse_ts(ev["ts"]), ev["id"])


def parse_lines(lines: Iterable[str]) -> list[dict]:
    seen: set[str] = set()
    out: list[dict] = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        ev = json.loads(line)
        if ev["id"] in seen:
            continue
        seen.add(ev["id"])
        out.append(ev)
    out.sort(key=sort_key)
    return out


def dumps(ev: dict) -> str:
    return json.dumps(ev, separators=(",", ":"), sort_keys=True, ensure_ascii=False)


class EventStore:
    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self) -> list[dict]:
        if not self.path.exists():
            return []
        with self.path.open() as fh:
            return parse_lines(fh)

    def append(self, events: list[dict]) -> None:
        if not events:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a") as fh:
            for ev in events:
                fh.write(dumps(ev) + "\n")
