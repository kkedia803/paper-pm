from datetime import date, timedelta

import pytest

from pm.analytics import performance, xirr
from pm.costs import trade_costs
from pm.data.universe import load_universe
from pm.events import make_event
from pm.ops.ingest import validate_new_events
from pm.risk import check_order
from pm.state import replay

from conftest import T, ev, opened, order


def fill(oid, sym, side, qty, price, ts, costs=0.0, dp=0.0):
    return ev("FILL", {"order_id": oid, "symbol": sym, "side": side, "qty": qty, "price": price,
                       "costs": {"total": costs, "dp": dp}}, ts, actor="engine")


def test_costs_delivery_buy_and_sell():
    cfg = {"brokerage": {"pct": 0, "flat": 0, "cap": 20}, "stt_pct": 0.1, "exchange_txn_pct": 0.00297,
           "sebi_fee_per_crore": 10, "stamp_duty_buy_pct": 0.015, "gst_pct": 18, "dp_charge_per_scrip_day": 15.34}
    b = trade_costs("BUY", 10, 1000, cfg)
    assert b["stt"] == 10 and b["stamp"] == 1.5 and b["dp"] == 0
    s = trade_costs("SELL", 10, 1000, cfg, dp_applicable=True)
    assert s["stamp"] == 0 and s["dp"] == 15.34
    assert abs(s["total"] - (10 + 0.297 + 0.01 + 0.297 * 0.18 + 0.01 * 0.18 + 15.34)) < 1e-3


def test_fifo_lots_and_tax_terms():
    evs = [opened(100000, T(1, 9, 0, month=1, year=2025)),
           order("A", "X", "BUY", 10, T(1, 10, 0, month=1, year=2025)),
           fill("A", "X", "BUY", 10, 100, T(1, 10, 5, month=1, year=2025)),
           order("B", "X", "BUY", 10, T(1, 10, 0, month=12, year=2026)),
           fill("B", "X", "BUY", 10, 200, T(1, 10, 5, month=12, year=2026)),
           order("C", "X", "SELL", 15, T(9, 10, 0)),
           fill("C", "X", "SELL", 15, 300, T(9, 10, 5))]
    st = replay(evs)
    assert st.position_qty("X") == 5
    terms = [(r.qty, r.term) for r in st.realized]
    assert terms == [(10, "LTCG"), (5, "STCG")]
    assert sum(r.gain for r in st.realized) == pytest.approx(10 * 200 + 5 * 100)


def test_replay_rejects_impossible_events():
    evs = [opened(1000), order("A", "X", "BUY", 100, T(9, 10, 0)), fill("A", "X", "BUY", 100, 100, T(9, 10, 5)),
           order("S", "Y", "SELL", 5, T(9, 10, 0)), fill("S", "Y", "SELL", 5, 10, T(9, 10, 6))]
    st = replay(evs)
    assert st.cash == 1000 and st.position_qty("X") == 0 and len(st.warnings) == 2


def test_split_adjusts_lots():
    evs = [opened(), order("A", "X", "BUY", 3, T(9, 10, 0)), fill("A", "X", "BUY", 3, 1000, T(9, 10, 5)),
           ev("CORPORATE_ACTION", {"symbol": "X", "kind": "SPLIT", "ratio": 5}, T(10, 9, 15), actor="engine")]
    st = replay(evs)
    p = st.positions()["X"]
    assert p["qty"] == 15 and p["avg_cost"] == pytest.approx(200)


def _check(ctx, st, req, price, now=None, adv=50.0, peak=None):
    uni = load_universe(ctx.paths.universe, ctx.policy["instruments"]["universe_files"])
    prices = {req["symbol"]: price}
    return check_order(st, req, price=price, prices=prices, universe=uni, settings=ctx.settings,
                       policy=ctx.policy, now=now or T(9, 11, 0), peak_nav=peak, adv_cr=adv)


def test_risk_requires_stop_and_caps_position(ctx):
    st = replay([opened(10000)])
    base = {"symbol": "INFY", "side": "BUY", "qty": 2, "type": "MARKET"}
    r = _check(ctx, st, base, 1300)
    assert any("protective stop" in e for e in r.errors)
    r = _check(ctx, st, {**base, "qty": 1, "stop_loss": 1200}, 1300)   # 13% of NAV, risks 1%
    assert r.ok, r.errors


def test_risk_position_limit_and_risk_budget(ctx):
    st = replay([opened(10000)])
    r = _check(ctx, st, {"symbol": "INFY", "side": "BUY", "qty": 2, "type": "MARKET", "stop_loss": 1250}, 1300)
    assert any("weight after order" in e for e in r.errors)
    r = _check(ctx, st, {"symbol": "ITC", "side": "BUY", "qty": 5, "type": "MARKET", "stop_loss": 300}, 400)
    assert any("risks" in e for e in r.errors)          # 5×100 = ₹500 = 5% of NAV > 2%
    r = _check(ctx, st, {"symbol": "ITC", "side": "BUY", "qty": 5, "type": "MARKET", "stop_loss": 370}, 400)
    assert r.ok, r.errors


def test_risk_universe_liquidity_drawdown_pause(ctx):
    st = replay([opened(10000)])
    ok = {"symbol": "NIFTYBEES", "side": "BUY", "qty": 5, "type": "MARKET"}
    assert _check(ctx, st, ok, 290).ok                  # ETF: no stop required by default policy
    assert not _check(ctx, st, {**ok, "symbol": "NOTREAL"}, 290).ok
    assert not _check(ctx, st, ok, 290, adv=0.5).ok      # illiquid
    assert not _check(ctx, st, ok, 290, peak=15000).ok   # 33% drawdown > brake
    st2 = replay([opened(10000), ev("TRADING_PAUSED", {"reason": "test"}, T(9, 9, 0))])
    assert not _check(ctx, st2, ok, 290).ok
    sell = {"symbol": "NIFTYBEES", "side": "SELL", "qty": 1, "type": "MARKET"}
    assert not _check(ctx, st, sell, 290).ok             # no short selling


def test_ingest_guards():
    now = T(9, 11, 0)
    base = [make_event("ACCOUNT_OPENED", "user", {"capital": 1}, ts=T(1, 9, 0))]
    import json
    from pm.events import dumps
    base_lines = [dumps(e) for e in base]
    good = make_event("ORDER_PLACED", "pm", {"order_id": "O1"}, ts=T(9, 10, 50))
    backdated = make_event("ORDER_PLACED", "pm", {"order_id": "O2"}, ts=T(8, 10, 0))
    forged_fill = make_event("FILL", "engine", {"order_id": "O1"}, ts=T(9, 10, 55))
    new, errs = validate_new_events(base_lines, base_lines + [dumps(good)], now)
    assert len(new) == 1 and not errs
    _, errs = validate_new_events(base_lines, base_lines + [dumps(backdated)], now)
    assert errs and "back-dating" in errs[0]
    _, errs = validate_new_events(base_lines, base_lines + [dumps(forged_fill)], now)
    assert errs
    _, errs = validate_new_events(base_lines, [dumps(good)], now)   # removed history
    assert any("append-only" in e for e in errs)


def test_xirr_and_performance():
    x = xirr([(date(2025, 1, 1), -10000), (date(2026, 1, 1), 11000)])
    assert x == pytest.approx(0.10, abs=1e-3)
    st = replay([opened(10000, T(1, 9, 0))])
    rows = []
    nav, bench = 10000.0, 100.0
    for i in range(80):
        d = (date(2026, 1, 1) + timedelta(days=i)).isoformat()
        nav *= 1.002 if i % 2 else 0.999
        bench *= 1.003 if i % 3 else 0.998
        rows.append({"date": d, "nav": nav, "benchmark_close": bench})
    p = performance(rows, st)
    assert p["twr_pct"] > 0 and "sharpe" in p and "max_drawdown_pct" in p and "beta" in p


def test_ingest_rejection_always_replays_after_placement(ctx):
    from pm.ops.ingest import _vet_against_policy
    for _ in range(20):   # ids carry a per-process sequence; ordering must not depend on it
        base = [opened(10000, T(9, 9, 0))]
        bad = make_event("ORDER_PLACED", "pm", {"order_id": "OX", "symbol": "ITC", "side": "BUY", "qty": 20,
                                                "type": "MARKET", "validity": "DAY", "ref_price": 300.0},
                         ts=T(9, 11, 0))
        vetted, notes = _vet_against_policy(ctx, base, [bad], T(9, 11, 1))
        st = replay(sorted(base + vetted, key=lambda e: (e["ts"], e["id"])))
        assert st.orders["OX"].status == "REJECTED" and notes
