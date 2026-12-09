import shutil
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from pm.clock import IST
from pm.config import get_ctx
from pm.data.base import Bar
from pm.events import make_event

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    shutil.copytree(ROOT / "config", tmp_path / "config")
    (tmp_path / "state").mkdir()
    monkeypatch.setenv("PM_HOME", str(tmp_path))
    return get_ctx(tmp_path)


def T(day: int, hh: int, mm: int, month: int = 12, year: int = 2026) -> datetime:
    return datetime(year, month, day, hh, mm, tzinfo=IST)


def bars(start: datetime, rows, minutes=5):
    """rows: list of (o, h, l, c, v)."""
    return [Bar(start + timedelta(minutes=minutes * i), *map(float, r)) for i, r in enumerate(rows)]


def ev(type_, data, ts, actor="pm"):
    return make_event(type_, actor, data, ts=ts)


def opened(capital=10000, ts=None):
    return ev("ACCOUNT_OPENED", {"capital": capital}, ts or T(7, 9, 0), actor="user")


def order(oid, symbol, side, qty, ts, type_="MARKET", **kw):
    d = {"order_id": oid, "symbol": symbol, "side": side, "qty": qty, "type": type_, "validity": kw.pop("validity", "DAY")}
    d.update(kw)
    if d["validity"] == "DAY" and "session_date" not in d:
        from pm.clock import order_session_date
        d["session_date"] = order_session_date(ts).isoformat()
    return ev("ORDER_PLACED", d, ts)
