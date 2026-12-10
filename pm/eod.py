"""End-of-day job (~16:20 IST): final engine pass, corporate actions, official mark-to-market,
NAV history, daily report, dashboard exports, Telegram summary."""
from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta

from .clock import iso, last_completed_session, now_ist, session_close, session_open
from .config import Ctx
from .data import get_provider
from .data.base import MarketData
from .data.universe import load_universe
from .events import EventStore, make_event
from .notify import send_telegram
from .portfolio import build_snapshot, read_nav, write_nav
from .report import daily_report, write_exports, write_status
from .state import replay
from .watcher import run_watch

log = logging.getLogger(__name__)


def detect_corporate_actions(ctx: Ctx, provider: MarketData, now: datetime, lookback_days: int = 10) -> list[dict]:
    store = EventStore(ctx.paths.events)
    events = store.load()
    state = replay(events)
    held = sorted(state.positions())
    if not held:
        return []
    seen = {e["data"].get("key") for e in events if e["type"] == "CORPORATE_ACTION"}
    hist = provider.daily_history(held, period="1mo", use_cache=False)
    new: list[dict] = []
    cutoff = (now - timedelta(days=lookback_days)).date()
    for sym, df in hist.items():
        for ts, row in df.iterrows():
            d = ts.date()
            if d < cutoff or d > now.date():
                continue
            pos_state = replay(events, until=session_open(d))
            qty = pos_state.position_qty(sym)
            if qty <= 0:
                continue
            split = float(row.get("Stock Splits", 0) or 0)
            div = float(row.get("Dividends", 0) or 0)
            ts_ev = session_open(d)
            if split and split != 1.0:
                key = f"{sym}:{d}:SPLIT"
                if key not in seen:
                    for o in replay(events).open_orders(sym):
                        new.append(make_event("ORDER_CANCELLED", "engine", {
                            "order_id": o.id, "reason": f"corporate action (split/bonus x{split}) — re-place"}, ts=now))
                    new.append(make_event("CORPORATE_ACTION", "engine", {
                        "key": key, "symbol": sym, "kind": "SPLIT", "ratio": split, "ex_date": d.isoformat(),
                        "qty_before": qty}, ts=ts_ev))
            if div > 0:
                key = f"{sym}:{d}:DIVIDEND"
                if key not in seen:
                    new.append(make_event("CORPORATE_ACTION", "engine", {
                        "key": key, "symbol": sym, "kind": "DIVIDEND", "per_share": div, "qty": qty,
                        "amount": round(div * qty, 2), "ex_date": d.isoformat()}, ts=ts_ev))
    store.append(new)
    return new


def run_eod(ctx: Ctx, d: date | None = None, provider: MarketData | None = None, notify: bool = True,
            commit: bool = False) -> dict:
    now = now_ist()
    # GitHub's scheduler can run this hours late (even after midnight): always close the books
    # for the last session that has actually finished, never a day that hasn't traded yet.
    d = d or last_completed_session(now, ctx.settings["market"].get("holidays", []))
    s = ctx.settings
    provider = provider or get_provider(ctx)
    # 1. final engine pass for the session (fills on the last bars, DAY-order expiry)
    w = run_watch(ctx, now=now, provider=provider, notify=notify, commit=False, force=True)
    if w.get("snapshot") is None:
        return {"skipped": "account not opened or market closed"}
    # 2. corporate actions
    ca = detect_corporate_actions(ctx, provider, now)
    state = replay(EventStore(ctx.paths.events).load(), ltcg_days=s["tax"]["ltcg_holding_days"])

    # 3. official closes
    bench = s["data"]["benchmark"]
    held = sorted(state.positions())
    closes: dict[str, float] = {}
    if s["data"].get("eod_source") == "nse_bhavcopy":
        official = provider.official_closes(d)
        closes = {sym: official[sym] for sym in held if sym in official}
    hist = provider.daily_history(sorted(set(held) | {bench}), period="1mo", use_cache=False)
    prev_close = {}
    for sym, df in hist.items():
        df = df.dropna(subset=["Close"])
        on_day = df[df.index.date == d]
        before = df[df.index.date < d]
        if sym not in closes and not on_day.empty:
            closes[sym] = float(on_day["Close"].iloc[-1])
        if not before.empty:
            prev_close[sym] = float(before["Close"].iloc[-1])
    # Yahoo often lists the day's row before the close is final (Close = NaN), and the NSE archive
    # can time out. Fall back to the last intraday bar of the session instead of ever valuing a
    # holding at its purchase cost.
    wanted = sorted(set(held) | {bench})
    need = [x for x in wanted if x not in closes]
    if need:
        for sym, bl in provider.intraday_bars(need, d, s["data"]["bar_minutes"]).items():
            day = [b for b in bl if b.ts.date() == d]
            if day:
                closes[sym] = day[-1].close
                log.warning("%s: no official/daily close for %s, using last intraday bar %s",
                            sym, d, day[-1].ts.strftime("%H:%M"))
    # A session counts as traded if the benchmark has any row for the day (even one whose close is
    # not final yet); a real holiday has no row at all. Missing prices on a traded day are an error,
    # never a silent skip.
    traded_today = bench in closes or (bench in hist and bool((hist[bench].index.date == d).any()))
    if not traded_today:
        log.info("no benchmark data for %s — market holiday? NAV row skipped", d)
    unpriced = [x for x in wanted if x not in closes]
    if traded_today and unpriced:
        msg = f"EOD {d}: cannot price {', '.join(unpriced)}; NAV row NOT written. Re-run the eod workflow later."
        log.error(msg)
        if notify:
            send_telegram(f"[paper-pm] {msg}")
        return {"error": msg, "snapshot": w["snapshot"]}

    universe = load_universe(ctx.paths.universe, ctx.policy["instruments"]["universe_files"])
    nav_rows = read_nav(ctx.paths.nav)
    eod_time = session_close(d)
    snap = build_snapshot(state, closes, prev_close, universe, nav_rows, eod_time, bench, s)

    if traded_today:
        row = {
            "date": d.isoformat(), "nav": snap["nav"], "cash": snap["cash"],
            "holdings_value": snap["holdings_value"], "deposits": snap["deposits"], "benchmark": bench,
            "benchmark_close": closes.get(bench), "day_return_pct": snap["day_change_pct"],
            "benchmark_return_pct": snap["benchmark"]["day_change_pct"], "positions": len(snap["positions"]),
            "costs_paid": snap["costs_paid"], "realized_pnl": snap["realized_pnl"], "dividends": snap["dividends"],
        }
        rows = [r for r in nav_rows if r["date"] != d.isoformat()] + [row]
        rows.sort(key=lambda r: r["date"])
        peak = float(rows[0].get("deposits") or 0.0)   # drawdown is measured from capital invested
        for r in rows:
            peak = max(peak, r["nav"])
            r["drawdown_pct"] = round(100 * (r["nav"] / peak - 1), 2) if peak else 0.0
        write_nav(ctx.paths.nav, rows)
        snap = build_snapshot(state, closes, prev_close, universe, read_nav(ctx.paths.nav), eod_time, bench, s)

    alerts_today = []
    if ctx.paths.alerts_log.exists():
        for line in ctx.paths.alerts_log.read_text().splitlines():
            if line.strip():
                a = json.loads(line)
                if a["ts"][:10] == d.isoformat():
                    alerts_today.append(a)
    ctx.paths.snapshot.write_text(json.dumps(snap, indent=2) + "\n")
    write_status(ctx, snap, state)
    if traded_today:
        daily_report(ctx, snap, state, d, alerts_today)
    write_exports(ctx, snap, state)

    if notify and traded_today:
        fills = [f for f in state.fills if f["ts"][:10] == d.isoformat()]
        msg = [f"[paper-pm EOD {d.strftime('%d %b')}] NAV ₹{snap['nav']:,.2f} "
               f"({(snap['day_change_pct'] or 0):+.2f}% vs Nifty {(snap['benchmark']['day_change_pct'] or 0):+.2f}%)",
               f"Total {snap['total_return_pct']:+.2f}% · cash {snap['cash_pct']:.1f}% · DD {snap['drawdown_pct']:.2f}%",
               f"Fills today: {len(fills)} · open orders: {len(snap['open_orders'])}"]
        if ca:
            msg.append(f"Corporate actions recorded: {len(ca)}")
        send_telegram("\n".join(msg))
    if commit:
        from .ops.gitsync import commit_state
        commit_state(ctx, f"eod {d.isoformat()}: NAV {snap['nav']:.2f}" if traded_today
                     else f"eod {d.isoformat()}: no trading data (holiday?), NAV row skipped")
    return {"snapshot": snap, "corporate_actions": ca, "traded_today": bool(traded_today)}
