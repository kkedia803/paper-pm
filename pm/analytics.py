"""Performance analytics: time-weighted & money-weighted returns, risk-adjusted metrics, benchmark
comparison (incl. a 'just buy the index' shadow portfolio) and trade statistics."""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import date, datetime

import numpy as np

from .clock import parse_ts
from .state import State

TRADING_DAYS = 252


def xirr(flows: list[tuple[date, float]]) -> float | None:
    """Money-weighted annual return. flows: (date, amount) with investments negative."""
    if len(flows) < 2 or not any(a > 0 for _, a in flows) or not any(a < 0 for _, a in flows):
        return None
    t0 = min(d for d, _ in flows)

    def npv(r):
        return sum(a / (1 + r) ** ((d - t0).days / 365.0) for d, a in flows)

    lo, hi = -0.99, 10.0
    f_lo, f_hi = npv(lo), npv(hi)
    if f_lo * f_hi > 0:
        return None
    for _ in range(200):
        mid = (lo + hi) / 2
        f_mid = npv(mid)
        if abs(f_mid) < 1e-7:
            break
        if f_lo * f_mid < 0:
            hi, f_hi = mid, f_mid
        else:
            lo, f_lo = mid, f_mid
    return mid


def performance(nav_rows: list[dict], state: State, current_nav: float | None = None,
                as_of: date | None = None, risk_free_pct: float = 6.5) -> dict:
    out: dict = {"days": len(nav_rows)}
    flows_by_day: dict[str, float] = defaultdict(float)
    for ts, amt in state.capital_flows:
        flows_by_day[parse_ts(ts).date().isoformat()] += amt

    if len(nav_rows) >= 2:
        navs = np.array([r["nav"] for r in nav_rows], dtype=float)
        rets = []
        for i in range(1, len(nav_rows)):
            flow = flows_by_day.get(nav_rows[i]["date"], 0.0)
            prev = navs[i - 1]
            rets.append((navs[i] - flow) / prev - 1 if prev else 0.0)
        rets = np.array(rets)
        bench = np.array([r.get("benchmark_close") or np.nan for r in nav_rows], dtype=float)
        brets = bench[1:] / bench[:-1] - 1
        twr = float(np.prod(1 + rets) - 1)
        out["twr_pct"] = round(100 * twr, 2)
        valid_b = ~np.isnan(brets)
        if valid_b.any():
            out["benchmark_return_pct"] = round(100 * float(np.prod(1 + brets[valid_b]) - 1), 2)
            out["excess_return_pct"] = round(out["twr_pct"] - out["benchmark_return_pct"], 2)
        n = len(rets)
        vol = float(rets.std(ddof=1) * math.sqrt(TRADING_DAYS)) if n > 2 else None
        out["ann_vol_pct"] = round(100 * vol, 2) if vol else None
        if n >= 60:
            ann = (1 + twr) ** (TRADING_DAYS / n) - 1
            out["ann_return_pct"] = round(100 * ann, 2)
        rf_d = risk_free_pct / 100 / TRADING_DAYS
        ex = rets - rf_d
        if n > 2 and rets.std(ddof=1) > 0:
            out["sharpe"] = round(float(ex.mean() / rets.std(ddof=1) * math.sqrt(TRADING_DAYS)), 2)
            downside = rets[rets < 0]
            if len(downside) > 1 and downside.std(ddof=1) > 0:
                out["sortino"] = round(float(ex.mean() / downside.std(ddof=1) * math.sqrt(TRADING_DAYS)), 2)
        curve = np.cumprod(1 + rets)
        peak = np.maximum.accumulate(np.concatenate([[1.0], curve]))[1:]
        out["max_drawdown_pct"] = round(100 * float((curve / peak - 1).min()), 2)
        out["current_drawdown_pct"] = round(100 * float(curve[-1] / peak[-1] - 1), 2)
        if valid_b.sum() > 20:
            r, b = rets[valid_b], brets[valid_b]
            cov = np.cov(r, b)
            beta = cov[0, 1] / cov[1, 1] if cov[1, 1] else None
            if beta is not None:
                out["beta"] = round(float(beta), 2)
                alpha_d = (r - rf_d).mean() - beta * (b - rf_d).mean()
                out["alpha_ann_pct"] = round(100 * float(alpha_d * TRADING_DAYS), 2)
                te = (r - b).std(ddof=1) * math.sqrt(TRADING_DAYS)
                out["tracking_error_pct"] = round(100 * float(te), 2)
                if te:
                    out["information_ratio"] = round(float((r - b).mean() * TRADING_DAYS / te), 2)
        out["best_day_pct"] = round(100 * float(rets.max()), 2)
        out["worst_day_pct"] = round(100 * float(rets.min()), 2)
        out["positive_days_pct"] = round(100 * float((rets > 0).mean()), 1)

        # Shadow portfolio: every rupee deposited goes into the benchmark on the day it arrives.
        if not np.isnan(bench).all():
            shadow_units = 0.0
            for i, r in enumerate(nav_rows):
                f = flows_by_day.get(r["date"], 0.0)
                bc = bench[i] if not np.isnan(bench[i]) else None
                if f and bc:
                    shadow_units += f / bc
            last_b = next((x for x in bench[::-1] if not np.isnan(x)), None)
            if last_b and shadow_units:
                out["index_shadow_nav"] = round(shadow_units * last_b, 2)
                out["vs_index_shadow"] = round(navs[-1] - shadow_units * last_b, 2)

    nav_now = current_nav if current_nav is not None else (nav_rows[-1]["nav"] if nav_rows else state.cash)
    flows = [(parse_ts(ts).date(), -amt) for ts, amt in state.capital_flows]
    if flows:
        flows.append((as_of or date.today(), nav_now))
        x = xirr(flows)
        if x is not None and (flows[-1][0] - flows[0][0]).days >= 30:
            out["xirr_pct"] = round(100 * x, 2)

    # --- trade statistics (closed lots aggregated per exit fill)
    closed = defaultdict(lambda: {"gain": 0.0, "cost": 0.0, "days": 0, "qty": 0, "symbol": ""})
    for r in state.realized:
        k = (r.symbol, r.sell_date)
        c = closed[k]
        c["symbol"] = r.symbol
        c["gain"] += r.gain
        c["cost"] += r.cost * r.qty
        c["days"] = max(c["days"], r.holding_days)
        c["qty"] += r.qty
    trades = list(closed.values())
    out["closed_trades"] = len(trades)
    if trades:
        wins = [t for t in trades if t["gain"] > 0]
        losses = [t for t in trades if t["gain"] <= 0]
        out["win_rate_pct"] = round(100 * len(wins) / len(trades), 1)
        out["avg_win_pct"] = round(100 * np.mean([t["gain"] / t["cost"] for t in wins]), 2) if wins else None
        out["avg_loss_pct"] = round(100 * np.mean([t["gain"] / t["cost"] for t in losses]), 2) if losses else None
        gl = sum(-t["gain"] for t in losses)
        out["profit_factor"] = round(sum(t["gain"] for t in wins) / gl, 2) if gl > 0 else None
        out["expectancy_inr"] = round(float(np.mean([t["gain"] for t in trades])), 2)
        out["avg_holding_days"] = round(float(np.mean([t["days"] for t in trades])), 1)
    buys = sum(f["qty"] * f["price"] for f in state.fills if f["side"] == "BUY")
    avg_nav = np.mean([r["nav"] for r in nav_rows]) if nav_rows else nav_now
    out["turnover_x"] = round(buys / avg_nav, 2) if avg_nav else None
    out["costs_paid"] = round(state.costs_paid, 2)
    out["cost_drag_pct"] = round(100 * state.costs_paid / state.deposits, 3) if state.deposits else None
    return out
