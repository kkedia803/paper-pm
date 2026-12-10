"""Upcoming results and ex-dividend dates for focus equities (Yahoo, estimates)."""
from __future__ import annotations

from datetime import date, datetime, timedelta

from ..clock import iso, parse_ts
from .store import NewsStore


def refresh_calendar(provider, symbols: list[str], store: NewsStore, now: datetime, refresh_hours: int = 20) -> dict:
    cal = store.load_calendar()
    getter = getattr(provider, "calendar", None)
    if getter is None:
        return cal
    changed = False
    for sym in symbols:
        entry = cal.get(sym)
        if entry and now - parse_ts(entry["checked"]) < timedelta(hours=refresh_hours):
            continue
        try:
            info = getter(sym) or {}
        except Exception:                                         # noqa: BLE001
            info = {}
        cal[sym] = {"earnings_date": info.get("earnings_date"), "ex_dividend": info.get("ex_dividend"),
                    "checked": iso(now)}
        changed = True
    if changed:
        store.save_calendar(cal)
    return cal


def upcoming(cal: dict, symbols: set[str], today: date, soon_days: int = 7) -> list[dict]:
    out = []
    for sym in sorted(symbols):
        e = cal.get(sym) or {}
        for key, label in (("earnings_date", "results"), ("ex_dividend", "ex-dividend")):
            v = e.get(key)
            if not v:
                continue
            try:
                d = date.fromisoformat(v)
            except ValueError:
                continue
            days = (d - today).days
            if 0 <= days <= soon_days:
                out.append({"symbol": sym, "event": label, "date": v, "days": days})
    return sorted(out, key=lambda x: (x["days"], x["symbol"]))
