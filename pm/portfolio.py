"""Portfolio valuation: turns derived state + prices into a snapshot (state/snapshot.json)."""
from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path

from .clock import iso
from .data.universe import Instrument
from .state import State

NAV_FIELDS = ["date", "nav", "cash", "holdings_value", "deposits", "benchmark", "benchmark_close",
              "day_return_pct", "benchmark_return_pct", "drawdown_pct", "positions", "costs_paid",
              "realized_pnl", "dividends"]


def read_nav(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open() as fh:
        rows = list(csv.DictReader(fh))
    for r in rows:
        for k in NAV_FIELDS:
            if k not in ("date", "benchmark") and r.get(k) not in (None, ""):
                r[k] = float(r[k])
    return rows


def write_nav(path: Path, rows: list[dict]) -> None:
    rows = sorted(rows, key=lambda r: r["date"])
    with path.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=NAV_FIELDS, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: (round(v, 4) if isinstance(v, float) else v) for k, v in r.items()})


def build_snapshot(state: State, prices: dict[str, float], prev_close: dict[str, float],
                   universe: dict[str, Instrument], nav_rows: list[dict], now: datetime,
                   benchmark: str, settings: dict) -> dict:
    positions = []
    holdings_value = 0.0
    priced = {}
    for sym, p in state.positions().items():
        last = prices.get(sym) or p["avg_cost"]
        priced[sym] = last
        holdings_value += p["qty"] * last
    nav = state.cash + holdings_value
    sectors: dict[str, float] = {}
    for sym, p in sorted(state.positions().items()):
        last = priced[sym]
        value = p["qty"] * last
        inst = universe.get(sym)
        stops = state.protective_stops(sym)
        stop = max((o.trigger for o in stops if o.trigger), default=None)
        targets = [o.limit for o in state.open_orders(sym) if o.side == "SELL" and o.type == "LIMIT"]
        pc = prev_close.get(sym)
        sector = inst.sector if inst else "Unknown"
        sectors[sector] = sectors.get(sector, 0.0) + value
        positions.append({
            "symbol": sym,
            "name": inst.name if inst else sym,
            "sector": sector,
            "is_etf": bool(inst and inst.is_etf),
            "qty": p["qty"],
            "avg_cost": round(p["avg_cost"], 2),
            "last": round(last, 2),
            "value": round(value, 2),
            "weight_pct": round(100 * value / nav, 2) if nav else 0.0,
            "unrealized": round(value - p["cost_value"], 2),
            "unrealized_pct": round(100 * (last / p["avg_cost"] - 1), 2),
            "day_change_pct": round(100 * (last / pc - 1), 2) if pc else None,
            "stop": stop,
            "stop_distance_pct": round(100 * (last / stop - 1), 2) if stop else None,
            "target": min(targets) if targets else None,
            "held_since": p["first_buy"],
            "price_is_stale": sym not in prices,
        })
    prev_nav = None
    today = now.date().isoformat()
    past = [r for r in nav_rows if r["date"] < today]
    if past:
        prev_nav = past[-1]["nav"]
    peak = max([r["nav"] for r in nav_rows] + [nav, state.deposits or nav])
    realized = sum(r.gain for r in state.realized)
    bench_last, bench_prev = prices.get(benchmark), prev_close.get(benchmark)
    return {
        "as_of": iso(now),
        "mode": settings.get("mode", "paper"),
        "paused": bool(state.paused or settings["trading"].get("paused")),
        "pause_reason": state.pause_reason or ("settings.trading.paused" if settings["trading"].get("paused") else ""),
        "nav": round(nav, 2),
        "cash": round(state.cash, 2),
        "cash_pct": round(100 * state.cash / nav, 2) if nav else 0.0,
        "holdings_value": round(holdings_value, 2),
        "deposits": round(state.deposits, 2),
        "total_pnl": round(nav - state.deposits, 2),
        "total_return_pct": round(100 * (nav / state.deposits - 1), 2) if state.deposits else 0.0,
        "day_change": round(nav - prev_nav, 2) if prev_nav else None,
        "day_change_pct": round(100 * (nav / prev_nav - 1), 2) if prev_nav else None,
        "peak_nav": round(peak, 2),
        "drawdown_pct": round(100 * (nav / peak - 1), 2) if peak else 0.0,
        "realized_pnl": round(realized, 2),
        "realized_stcg": round(sum(r.gain for r in state.realized if r.term == "STCG"), 2),
        "realized_ltcg": round(sum(r.gain for r in state.realized if r.term == "LTCG"), 2),
        "costs_paid": round(state.costs_paid, 2),
        "dividends": round(state.dividends, 2),
        "positions": positions,
        "sector_weights_pct": {k: round(100 * v / nav, 2) for k, v in sorted(sectors.items(), key=lambda x: -x[1])} if nav else {},
        "open_orders": [{
            "id": o.id, "symbol": o.symbol, "side": o.side, "type": o.type, "qty": o.qty,
            "filled": o.filled_qty, "limit": o.limit, "trigger": o.trigger, "trail_pct": o.trail_pct,
            "validity": o.validity, "placed_at": o.placed_at, "parent_id": o.parent_id, "reason": o.reason,
        } for o in state.open_orders()],
        "benchmark": {
            "symbol": benchmark,
            "last": round(bench_last, 2) if bench_last else None,
            "day_change_pct": round(100 * (bench_last / bench_prev - 1), 2) if bench_last and bench_prev else None,
        },
        "warnings": state.warnings[-20:],
    }
