"""The watcher: one deterministic pass, run every ~15 minutes during market hours by GitHub
Actions (no AI involved). Each pass:

  1. fetches intraday bars for holdings, open orders, benchmark and watchlist
  2. runs the matching engine (fills, stops, trailing stops, OCO, expiries)
  3. values the portfolio → state/snapshot.json + STATUS.md
  4. evaluates alert rules → Telegram; high-severity → wakes the Claude PM (rate-limited)
  5. commits the new state
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta

from .alerts import Alert, evaluate
from .clock import iso, market_phase, now_ist, parse_ts
from .config import Ctx
from .data import get_provider
from .data.base import Bar, MarketData
from .data.universe import load_universe
from .engine import run_engine
from .events import EventStore, dumps
from .notify import escalate, send_telegram
from .portfolio import build_snapshot, read_nav
from .state import replay

log = logging.getLogger(__name__)


def load_ws(ctx: Ctx) -> dict:
    p = ctx.paths.watcher_state
    if p.exists():
        return json.loads(p.read_text())
    return {"last_bar_ts": None, "alert_keys": {}, "escalations": [], "last_run": None}


def save_ws(ctx: Ctx, ws: dict) -> None:
    ctx.paths.watcher_state.write_text(json.dumps(ws, indent=2, sort_keys=True) + "\n")


def prices_from_bars(bars: dict[str, list[Bar]], today) -> tuple[dict[str, float], dict[str, float]]:
    last, prev = {}, {}
    for sym, bl in bars.items():
        if not bl:
            continue
        last[sym] = bl[-1].close
        before = [b for b in bl if b.ts.date() < today]
        if before:
            # previous close = last bar of the most recent prior session
            prev[sym] = before[-1].close
    return last, prev


def _escalation_allowed(ws: dict, now: datetime, cfg: dict) -> bool:
    today = now.date().isoformat()
    recent = [parse_ts(t) for t in ws.get("escalations", [])]
    if sum(1 for t in recent if t.date().isoformat() == today) >= cfg["max_per_day"]:
        return False
    if recent and now - max(recent) < timedelta(minutes=cfg["min_gap_minutes"]):
        return False
    return True


def run_watch(ctx: Ctx, now: datetime | None = None, provider: MarketData | None = None,
              notify: bool = True, commit: bool = False, force: bool = False, dry_run: bool = False) -> dict:
    now = now or now_ist()
    s = ctx.settings
    holidays = s["market"].get("holidays", [])
    phase = market_phase(now, holidays)
    ws = load_ws(ctx)
    store = EventStore(ctx.paths.events)
    state = replay(store.load(), ltcg_days=s["tax"]["ltcg_holding_days"])
    result = {"events": [], "alerts": [], "snapshot": None, "phase": phase}
    if phase == "closed" and not force:
        log.info("market closed (%s); nothing to do", now.date())
        return result
    if state.opened_at is None:
        log.warning("account not opened yet — run `pm init`")
        return result

    provider = provider or get_provider(ctx)
    bench = s["data"]["benchmark"]
    symbols = sorted(set(state.positions()) | {o.symbol for o in state.open_orders()} |
                     {bench} | set(s["data"].get("watchlist", [])))
    start = (now - timedelta(days=4)).date()
    if ws.get("last_bar_ts"):
        start = min(start, parse_ts(ws["last_bar_ts"]).date())
    bars = provider.intraday_bars(symbols, start, s["data"]["bar_minutes"])

    new_events = run_engine(state, bars, now, s, benchmark=bench)
    if not dry_run:
        store.append(new_events)

    last, prev = prices_from_bars(bars, now.date())
    # fall back to the previous snapshot's price for any holding with no data this run
    if ctx.paths.snapshot.exists():
        old = json.loads(ctx.paths.snapshot.read_text())
        for p in old.get("positions", []):
            last.setdefault(p["symbol"], p["last"])
    universe = load_universe(ctx.paths.universe, ctx.policy["instruments"]["universe_files"])
    nav_rows = read_nav(ctx.paths.nav)
    snap = build_snapshot(state, last, prev, universe, nav_rows, now, bench, s)

    interval = timedelta(minutes=s["data"]["bar_minutes"])
    bench_bars = [b for b in bars.get(bench, []) if b.ts + interval <= now]
    last_bar_time = bench_bars[-1].ts + interval if bench_bars else None
    alerts = evaluate(snap, new_events, state, s, now, phase, last_bar_time, ctx.policy)
    fresh: list[Alert] = [a for a in alerts if a.key not in ws["alert_keys"]]

    if notify and fresh and s["alerts"].get("telegram", True):
        lines = [f"[paper-pm {now.strftime('%d %b %H:%M')}] NAV ₹{snap['nav']:,.2f}"
                 + (f" ({snap['day_change_pct']:+.2f}% today)" if snap.get("day_change_pct") is not None else "")]
        lines += [("🔴 " if a.severity == "high" else "🟡 " if a.severity == "medium" else "• ") + a.text for a in fresh]
        send_telegram("\n".join(lines))
    escalated = None
    to_escalate = [a for a in fresh if a.escalate]
    if notify and to_escalate and s["escalation"].get("enabled") and _escalation_allowed(ws, now, s["escalation"]):
        payload = {
            "reason": "watcher escalation",
            "as_of": iso(now),
            "alerts": [a.text for a in to_escalate],
            "nav": snap["nav"], "cash": snap["cash"], "day_change_pct": snap.get("day_change_pct"),
            "positions": [{k: p[k] for k in ("symbol", "qty", "last", "weight_pct", "day_change_pct", "stop")}
                          for p in snap["positions"]],
        }
        escalated = escalate(json.dumps(payload), s["escalation"]["beta_header"])
        if escalated is not None:
            ws.setdefault("escalations", []).append(iso(now))

    if not dry_run:
        for a in fresh:
            ws["alert_keys"][a.key] = now.date().isoformat()
        cutoff = (now - timedelta(days=5)).date().isoformat()
        ws["alert_keys"] = {k: v for k, v in ws["alert_keys"].items() if v >= cutoff}
        ws["escalations"] = [t for t in ws.get("escalations", []) if t[:10] >= cutoff]
        if bench_bars:
            ws["last_bar_ts"] = iso(bench_bars[-1].ts)
        ws["last_run"] = iso(now)
        save_ws(ctx, ws)
        ctx.paths.snapshot.write_text(json.dumps(snap, indent=2) + "\n")
        if fresh:
            with ctx.paths.alerts_log.open("a") as fh:
                for a in fresh:
                    fh.write(dumps({"ts": iso(now), **a.to_dict()}) + "\n")
        from .report import write_exports, write_status
        write_status(ctx, snap, state)
        write_exports(ctx, snap, state)   # keeps the dashboard CSVs current between EOD runs
        if commit:
            from .ops.gitsync import commit_state
            n_f = sum(1 for e in new_events if e["type"] == "FILL")
            commit_state(ctx, f"watcher {now.strftime('%Y-%m-%d %H:%M')} IST: {len(new_events)} events, "
                              f"{n_f} fills, {len(fresh)} alerts")
    result.update(events=new_events, alerts=fresh, snapshot=snap, escalated=escalated)
    return result
