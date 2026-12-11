import os
from datetime import timedelta

import pytest

from pm.alerts import evaluate
from pm.data import yahoo
from pm.state import replay

from conftest import T, opened


def _snap():
    return {"day_change_pct": 0.0, "nav": 10000.0, "benchmark": {"day_change_pct": 0.0}, "positions": []}


def _stale(ctx, now, last_bar):
    st = replay([opened(10000, T(9, 8, 0))])
    out = evaluate(_snap(), [], st, ctx.settings, now, "open", last_bar, ctx.policy)
    return [a for a in out if "stale" in a.text]


def test_no_stale_alert_just_after_the_open_when_last_bar_is_yesterdays(ctx):
    yesterday_close = T(10, 15, 30)
    assert _stale(ctx, T(11, 9, 17), yesterday_close) == []          # was a false positive (09:17 alert on 11 Dec)
    assert _stale(ctx, T(11, 9, 31), yesterday_close) == []          # 16 minutes into the session: still fine


def test_stale_alert_still_fires_when_data_stops_during_the_session(ctx):
    assert len(_stale(ctx, T(11, 11, 30), T(11, 10, 30))) == 1       # 60 minutes without a new bar
    assert len(_stale(ctx, T(11, 10, 5), T(10, 15, 30))) == 1        # still yesterday's bar 50 minutes after the open
    assert _stale(ctx, T(11, 11, 0), T(11, 10, 50)) == []            # healthy


def test_yfinance_cache_is_isolated_and_cleaned_up(monkeypatch):
    import yfinance
    seen = []
    monkeypatch.setattr(yfinance, "set_tz_cache_location", lambda d: seen.append(d))
    monkeypatch.setattr(yahoo, "_ISOLATED", False)
    yahoo.isolate_yfinance_cache()
    yahoo.isolate_yfinance_cache()                                   # second call is a no-op
    assert len(seen) == 1 and os.path.isdir(seen[0]) and "pm-yf-" in seen[0]
    assert not seen[0].startswith(os.path.expanduser("~/.cache"))


def test_retry_locked_retries_only_lock_errors(monkeypatch):
    monkeypatch.setattr(yahoo._time, "sleep", lambda s: None)
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise RuntimeError("OperationalError: database is locked")
        return "ok"
    assert yahoo.retry_locked(flaky) == "ok" and calls["n"] == 3

    def other():
        calls["n"] += 1
        raise ValueError("rate limited")
    calls["n"] = 0
    with pytest.raises(ValueError):
        yahoo.retry_locked(other)
    assert calls["n"] == 1                                           # non-lock errors are not retried here

    def always_locked():
        raise RuntimeError("database is locked")
    with pytest.raises(RuntimeError):
        yahoo.retry_locked(always_locked, tries=2)
