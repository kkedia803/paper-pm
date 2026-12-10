"""Append-only daily news files: state/news/YYYY-MM-DD.jsonl (fetch date, IST).

Every record carries `fetched_at`: the moment the system first saw the item. Anything that asks
"what did the PM know at time T" must filter on fetched_at, never on the feed's published_at.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path

from ..clock import iso


class NewsStore:
    def __init__(self, directory: Path):
        self.dir = Path(directory)

    def _file(self, d: date) -> Path:
        return self.dir / f"{d.isoformat()}.jsonl"

    def load_recent(self, now: datetime, days: int = 3) -> list[dict]:
        out: list[dict] = []
        for i in range(days + 1):
            f = self._file((now - timedelta(days=i)).date())
            if f.exists():
                for line in f.read_text().splitlines():
                    if line.strip():
                        try:
                            out.append(json.loads(line))
                        except json.JSONDecodeError:
                            continue
        return out

    def append(self, items: list[dict], now: datetime) -> None:
        if not items:
            return
        self.dir.mkdir(parents=True, exist_ok=True)
        with self._file(now.date()).open("a") as fh:
            for it in items:
                fh.write(json.dumps(it, separators=(",", ":"), sort_keys=True, ensure_ascii=False) + "\n")

    def prune(self, now: datetime, retention_days: int) -> int:
        removed = 0
        cutoff = (now - timedelta(days=retention_days)).date()
        for f in self.dir.glob("????-??-??.jsonl"):
            try:
                if date.fromisoformat(f.stem) < cutoff:
                    f.unlink()
                    removed += 1
            except ValueError:
                continue
        return removed

    # ---- source health
    def load_health(self) -> dict:
        p = self.dir / "health.json"
        return json.loads(p.read_text()) if p.exists() else {}

    def save_health(self, health: dict) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / "health.json").write_text(json.dumps(health, indent=2, sort_keys=True) + "\n")

    def load_calendar(self) -> dict:
        p = self.dir / "calendar.json"
        return json.loads(p.read_text()) if p.exists() else {}

    def save_calendar(self, cal: dict) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / "calendar.json").write_text(json.dumps(cal, indent=2, sort_keys=True) + "\n")
