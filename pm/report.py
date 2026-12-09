"""Human-readable outputs: STATUS.md (live), daily reports, and CSV exports for the Google Sheet."""
from __future__ import annotations

import csv
import json
from datetime import date

from .analytics import performance
from .config import Ctx
from .portfolio import read_nav
from .state import State


def _m(x) -> str:
    return "—" if x is None else f"₹{x:,.2f}"


def _p(x) -> str:
    return "—" if x is None else f"{x:+.2f}%"


def positions_table(snap: dict) -> str:
    if not snap["positions"]:
        return "_No positions._\n"
    lines = ["| Symbol | Qty | Avg cost | Last | Value | Wt % | P&L | P&L % | Today | Stop | Stop dist |",
             "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for p in snap["positions"]:
        lines.append(f"| {p['symbol']} | {p['qty']} | {p['avg_cost']:,.2f} | {p['last']:,.2f} | {p['value']:,.2f} | "
                     f"{p['weight_pct']:.1f} | {p['unrealized']:+,.2f} | {p['unrealized_pct']:+.2f}% | "
                     f"{_p(p['day_change_pct'])} | {p['stop'] or '—'} | "
                     f"{'—' if p['stop_distance_pct'] is None else str(p['stop_distance_pct']) + '%'} |")
    return "\n".join(lines) + "\n"


def orders_table(snap: dict) -> str:
    if not snap["open_orders"]:
        return "_No open orders._\n"
    lines = ["| Order | Symbol | Side | Type | Qty (filled) | Limit | Trigger | Validity | Reason |",
             "|---|---|---|---|---:|---:|---:|---|---|"]
    for o in snap["open_orders"]:
        lines.append(f"| `{o['id']}` | {o['symbol']} | {o['side']} | {o['type']}"
                     f"{' ' + str(o['trail_pct']) + '%' if o['trail_pct'] else ''} | {o['qty']} ({o['filled']}) | "
                     f"{o['limit'] or '—'} | {o['trigger'] or '—'} | {o['validity']} | {o['reason'][:60]} |")
    return "\n".join(lines) + "\n"


def write_status(ctx: Ctx, snap: dict, state: State) -> None:
    perf = performance(read_nav(ctx.paths.nav), state, current_nav=snap["nav"])
    b = snap["benchmark"]
    paused = f"\n> ⏸ **TRADING PAUSED** — {snap['pause_reason']}\n" if snap["paused"] else ""
    sectors = ", ".join(f"{k} {v:.1f}%" for k, v in snap["sector_weights_pct"].items()) or "—"
    recent = state.fills[-8:][::-1]
    fills = "\n".join(f"- {f['ts'][:16].replace('T', ' ')} {f['side']} {f['qty']} {f['symbol']} @ ₹{f['price']:,.2f}"
                      f" ({f['order_type']})" for f in recent) or "_None yet._"
    text = f"""# paper-pm — live status

_As of {snap['as_of']} · mode **{snap['mode'].upper()}** · auto-generated, do not edit._
{paused}
| NAV | Today | Total return | vs Nifty 50 (period) | Cash | Drawdown |
|---:|---:|---:|---:|---:|---:|
| **{_m(snap['nav'])}** | {_p(snap['day_change_pct'])} | {_p(snap['total_return_pct'])} ({_m(snap['total_pnl'])}) | {_p(perf.get('excess_return_pct'))} | {_m(snap['cash'])} ({snap['cash_pct']:.1f}%) | {snap['drawdown_pct']:.2f}% |

Nifty 50: {b['last'] or '—'} ({_p(b['day_change_pct'])} today) · Realized P&L {_m(snap['realized_pnl'])} · Costs paid {_m(snap['costs_paid'])} · Dividends {_m(snap['dividends'])}

## Positions
{positions_table(snap)}
Sector weights: {sectors}

## Open orders
{orders_table(snap)}
## Recent fills
{fills}

See `reports/` for daily and weekly reports and `journal/` for the PM's reasoning.
"""
    ctx.paths.status_md.write_text(text)


def daily_report(ctx: Ctx, snap: dict, state: State, d: date, alerts_today: list[dict]) -> str:
    nav_rows = read_nav(ctx.paths.nav)
    perf = performance(nav_rows, state, current_nav=snap["nav"], as_of=d)
    fills = [f for f in state.fills if f["ts"][:10] == d.isoformat()]
    ftxt = "\n".join(f"- {f['ts'][11:16]} {f['side']} {f['qty']} {f['symbol']} @ ₹{f['price']:,.2f} "
                     f"({f['order_type']}, costs ₹{f['costs']:.2f}) — {f['reason'][:80]}" for f in fills) or "_No fills._"
    atxt = "\n".join(f"- [{a['severity']}] {a['text']}" for a in alerts_today) or "_No alerts._"
    ptxt = "\n".join(f"| {k} | {v} |" for k, v in perf.items())
    text = f"""# Daily report — {d.isoformat()}

**NAV {_m(snap['nav'])}** ({_p(snap['day_change_pct'])} today) · Nifty 50 {_p(snap['benchmark']['day_change_pct'])} ·
Cash {_m(snap['cash'])} ({snap['cash_pct']:.1f}%) · Drawdown {snap['drawdown_pct']:.2f}%

## Fills today
{ftxt}

## Positions at close
{positions_table(snap)}
## Open orders
{orders_table(snap)}
## Alerts today
{atxt}

## Performance to date
| Metric | Value |
|---|---|
{ptxt}
"""
    path = ctx.paths.reports / "daily" / f"{d.isoformat()}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return text


def write_exports(ctx: Ctx, snap: dict, state: State) -> None:
    ex = ctx.paths.exports
    ex.mkdir(exist_ok=True)

    def dump(name, rows, fields):
        with (ex / name).open("w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
            w.writeheader()
            w.writerows(rows)

    dump("holdings.csv", snap["positions"], ["symbol", "name", "sector", "qty", "avg_cost", "last", "value",
                                             "weight_pct", "unrealized", "unrealized_pct", "day_change_pct",
                                             "stop", "stop_distance_pct", "target", "held_since"])
    dump("orders.csv", snap["open_orders"], ["id", "symbol", "side", "type", "qty", "filled", "limit",
                                             "trigger", "trail_pct", "validity", "placed_at", "reason"])
    dump("trades.csv", state.fills, ["ts", "symbol", "side", "qty", "price", "costs", "order_type",
                                     "order_id", "tag", "reason"])
    dump("closed_lots.csv", [r.__dict__ for r in state.realized],
         ["symbol", "qty", "buy_date", "sell_date", "cost", "proceeds", "gain", "holding_days", "term",
          "exit_order_type"])
    nav_rows = read_nav(ctx.paths.nav)
    if nav_rows:
        base_nav = nav_rows[0]["nav"]
        base_b = next((r["benchmark_close"] for r in nav_rows if r.get("benchmark_close")), None)
        rows = []
        for r in nav_rows:
            rows.append({**r, "nav_index": round(100 * r["nav"] / base_nav, 2) if base_nav else None,
                         "benchmark_index": round(100 * r["benchmark_close"] / base_b, 2)
                         if base_b and r.get("benchmark_close") else None})
        dump("nav.csv", rows, list(rows[0].keys()))
    perf = performance(nav_rows, state, current_nav=snap["nav"])
    summary = {k: snap[k] for k in ("as_of", "nav", "cash", "cash_pct", "deposits", "total_pnl",
                                     "total_return_pct", "day_change_pct", "drawdown_pct", "realized_pnl",
                                     "costs_paid", "dividends")}
    summary.update(perf)
    dump("summary.csv", [{"metric": k, "value": v} for k, v in summary.items()], ["metric", "value"])
    (ex / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
