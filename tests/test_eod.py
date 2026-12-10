from datetime import date, datetime, timedelta

import pandas as pd

from pm.clock import IST
from pm.data.base import Bar, MarketData
from pm.eod import run_eod
from pm.events import EventStore
from pm.portfolio import read_nav

from conftest import T, ev, opened, order

D = date(2026, 12, 10)


class FakeData(MarketData):
    """Yahoo-like: the day's daily row exists but its Close is NaN; intraday bars are complete."""
    def __init__(self, with_intraday=True):
        self.with_intraday = with_intraday

    def intraday_bars(self, symbols, start, minutes=5):
        if not self.with_intraday:
            return {}
        t0 = datetime(2026, 12, 10, 15, 25, tzinfo=IST)
        px = {"NIFTYBEES": 294.0, "^NSEI": 25722.0}
        return {s: [Bar(t0, px[s], px[s], px[s], px[s], 1e6)] for s in symbols if s in px}

    def daily_history(self, symbols, period="2y", use_cache=True):
        idx = pd.to_datetime(["2026-12-09", "2026-12-10"])
        out = {}
        for s in symbols:
            out[s] = pd.DataFrame({"Open": [296.0, 293.7], "High": [297.0, 296.7], "Low": [295.0, 293.5],
                                   "Close": [296.0, float("nan")], "Volume": [1e6, 1e6]}, index=idx)
        return out


def _setup(ctx):
    fills = [ev("FILL", {"order_id": "O1", "symbol": "NIFTYBEES", "side": "BUY", "qty": 8, "price": 295.07,
                         "costs": {"total": 2.80}}, T(10, 9, 20), actor="engine")]
    EventStore(ctx.paths.events).append([opened(10000, T(9, 19, 0)),
                                         order("O1", "NIFTYBEES", "BUY", 8, T(10, 8, 42), validity="GTC")] + fills)


def test_eod_uses_last_intraday_bar_when_daily_close_is_nan(ctx):
    _setup(ctx)
    r = run_eod(ctx, D, provider=FakeData(), notify=False)
    assert not r.get("error")
    row = read_nav(ctx.paths.nav)[0]
    cash = 10000 - (8 * 295.07 + 2.80)
    assert row["nav"] == round(cash + 8 * 294.0, 2)     # priced at 294.0, never at cost (which gave 10000.00)
    assert row["benchmark_close"] == 25722.0


def test_eod_refuses_to_write_nav_when_a_holding_cannot_be_priced(ctx):
    _setup(ctx)
    r = run_eod(ctx, D, provider=FakeData(with_intraday=False), notify=False)
    assert "cannot price" in r["error"] or r.get("skipped")
    assert not ctx.paths.nav.exists() or not read_nav(ctx.paths.nav)
