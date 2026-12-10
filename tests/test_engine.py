from pm.engine import run_engine
from pm.state import replay

from conftest import T, bars, opened, order


def run(ctx, events, bar_map, now):
    st = replay(events)
    new = run_engine(st, bar_map, now, ctx.settings, benchmark="^NSEI")
    # replaying the full log must reproduce the engine's in-memory state exactly
    st2 = replay(events + new)
    assert round(st2.cash, 6) == round(st.cash, 6)
    assert st2.positions() == st.positions()
    assert not st2.warnings, st2.warnings
    return st, new


def test_market_order_fills_next_bar_open_no_lookahead(ctx):
    evs = [opened(), order("O1", "INFY", "BUY", 2, T(9, 10, 2))]
    b = bars(T(9, 10, 0), [(100, 101, 99, 100, 1e6), (105, 106, 104, 105, 1e6), (110, 111, 109, 110, 1e6)])
    st, new = run(ctx, evs, {"INFY": b, "^NSEI": b}, T(9, 10, 20))
    fills = [e for e in new if e["type"] == "FILL"]
    assert len(fills) == 1
    # the 10:00 bar started before the order (10:02) → must use the 10:05 bar open (105) + 5bps, rounded up to tick
    assert fills[0]["data"]["price"] == 105.10
    assert st.position_qty("INFY") == 2


def test_incomplete_bar_is_ignored(ctx):
    evs = [opened(), order("O1", "INFY", "BUY", 1, T(9, 10, 0))]
    b = bars(T(9, 10, 0), [(100, 101, 99, 100, 1e6)])
    st, new = run(ctx, evs, {"INFY": b}, T(9, 10, 3))   # bar ends 10:05, now 10:03
    assert not [e for e in new if e["type"] == "FILL"]


def test_limit_requires_trade_through_and_gets_price_improvement(ctx):
    evs = [opened(), order("O1", "TCS", "BUY", 1, T(9, 10, 0), type_="LIMIT", limit=100.0)]
    b = bars(T(9, 10, 0), [(102, 103, 100, 101, 1e6),   # touches 100 only → no fill (strict)
                           (99, 99.5, 98, 99, 1e6)])    # opens below limit → fills at open 99
    st, new = run(ctx, evs, {"TCS": b}, T(9, 11, 0))
    f = [e for e in new if e["type"] == "FILL"]
    assert len(f) == 1 and f[0]["data"]["price"] == 99.0


def test_stop_gap_down_fills_at_gap_not_trigger(ctx):
    evs = [opened(), order("B", "SBIN", "BUY", 10, T(8, 9, 30)),
           order("S", "SBIN", "SELL", 10, T(8, 9, 50), type_="SLM", trigger=95.0, validity="GTC")]
    b = bars(T(8, 9, 30), [(100, 100, 100, 100, 1e6)] * 2)
    b2 = bars(T(9, 9, 15), [(90, 91, 89, 90, 1e6)])  # next day gaps to 90
    st, new = run(ctx, evs, {"SBIN": b + b2, "^NSEI": b + b2}, T(9, 9, 30))
    stop_fill = [e for e in new if e["type"] == "FILL" and e["data"]["side"] == "SELL"][0]
    assert stop_fill["data"]["price"] <= 90.0 * (1 - 0.0005) + 1e-9
    assert st.position_qty("SBIN") == 0
    assert st.realized and st.realized[0].gain < 0


def test_participation_cap_partial_fills(ctx):
    evs = [opened(100000), order("O1", "X", "BUY", 30, T(9, 10, 0), validity="GTC")]
    b = bars(T(9, 10, 0), [(100, 100, 100, 100, 100), (100, 100, 100, 100, 100), (100, 100, 100, 100, 150)])
    st, new = run(ctx, evs, {"X": b}, T(9, 11, 0))
    qtys = [e["data"]["qty"] for e in new if e["type"] == "FILL"]
    assert qtys == [10, 10, 10]                       # 10% of bar volume each time
    assert st.orders["O1"].status == "FILLED"


def test_insufficient_cash_rejects(ctx):
    evs = [opened(1000), order("O1", "X", "BUY", 20, T(9, 10, 0))]
    b = bars(T(9, 10, 0), [(100, 100, 100, 100, 1e6)])
    st, new = run(ctx, evs, {"X": b}, T(9, 11, 0))
    assert st.orders["O1"].status == "REJECTED"
    assert st.cash == 1000


def test_bracket_spawns_oco_children_and_target_cancels_stop(ctx):
    evs = [opened(), order("P", "ITC", "BUY", 10, T(9, 10, 0), stop_loss=95.0, target=110.0)]
    b = bars(T(9, 10, 0), [(100, 100, 100, 100, 1e6), (100, 100, 100, 100, 1e6), (108, 111, 107, 110, 1e6)])
    st, new = run(ctx, evs, {"ITC": b}, T(9, 11, 0))
    kids = [o for o in st.orders.values() if o.parent_id == "P"]
    assert {k.type for k in kids} == {"SLM", "LIMIT"}
    tgt = next(k for k in kids if k.type == "LIMIT")
    stp = next(k for k in kids if k.type == "SLM")
    assert tgt.status == "FILLED" and stp.status == "CANCELLED"
    assert st.position_qty("ITC") == 0
    assert st.realized[0].gain > 0


def test_day_order_expires_and_rolls_over_holiday(ctx):
    # placed Friday evening → valid Monday 14 Dec; Monday is a "holiday" (no bars), Tuesday trades.
    evs = [opened(), order("O1", "X", "BUY", 1, T(11, 18, 0), type_="LIMIT", limit=50.0)]
    nifty = bars(T(15, 9, 15), [(100, 100, 100, 100, 0)] * 3)
    xb = bars(T(15, 9, 15), [(100, 100, 99, 100, 1e6)] * 3)
    st, new = run(ctx, evs, {"X": xb, "^NSEI": nifty}, T(15, 16, 0))
    types = [e["type"] for e in new]
    assert "ORDER_MODIFIED" in types and st.orders["O1"].status == "EXPIRED"
    assert st.orders["O1"].session_date == "2026-12-15"


def test_trailing_stop_ratchets_then_fires(ctx):
    evs = [opened(), order("B", "Y", "BUY", 10, T(9, 9, 15)),
           order("TS", "Y", "SELL", 10, T(9, 9, 20), type_="TRAIL", trail_pct=10.0, trigger=90.0, hwm=100.0,
                 validity="GTC")]
    b = bars(T(9, 9, 15), [(100, 100, 100, 100, 1e6), (100, 120, 100, 120, 1e6), (119, 119, 107, 107, 1e6)])
    st, new = run(ctx, evs, {"Y": b}, T(9, 10, 0))
    sell = [e for e in new if e["type"] == "FILL" and e["data"]["side"] == "SELL"]
    assert sell, "trailing stop should fire after ratcheting to 108"
    assert 107 <= sell[0]["data"]["price"] <= 108


def test_last_completed_session_handles_late_runs():
    from pm.clock import last_completed_session
    assert str(last_completed_session(T(10, 6, 39))) == "2026-12-09"   # Thu 06:39 → Wed's session
    assert str(last_completed_session(T(10, 16, 20))) == "2026-12-10"  # Thu after close → Thu
    assert str(last_completed_session(T(14, 1, 0))) == "2026-12-11"    # Mon 01:00 → Fri


def test_overlapping_watchers_cannot_double_fill(ctx):
    evs = [opened(100000), order("O1", "X", "BUY", 30, T(9, 10, 0), validity="GTC")]
    b = bars(T(9, 10, 0), [(100, 100, 100, 100, 100), (100, 100, 100, 100, 1000)])
    st_a = replay(evs); new_a = run_engine(st_a, {"X": b}, T(9, 11, 0), ctx.settings)
    st_b = replay(evs); new_b = run_engine(st_b, {"X": b}, T(9, 11, 0), ctx.settings)  # second runner, same input
    merged = replay(evs + new_a + new_b)
    assert merged.position_qty("X") == st_a.position_qty("X") == 30
