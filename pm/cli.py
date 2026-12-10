"""`pm` — command-line interface for the portfolio manager (human or Claude).

Run `python -m pm --help` for the full list. Order commands are risk-checked before they are
accepted; nothing is filled here — the watcher's matching engine fills orders against live data.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import date, datetime

from .clock import iso, now_ist, parse_ts
from .config import get_ctx


def _print_table(rows: list[dict], cols: list[str] | None = None) -> None:
    if not rows:
        print("(none)")
        return
    cols = cols or list(rows[0].keys())
    print("| " + " | ".join(cols) + " |")
    print("|" + "|".join("---" for _ in cols) + "|")
    for r in rows:
        print("| " + " | ".join("" if r.get(c) is None else str(r.get(c)) for c in cols) + " |")


def _risk_report(res) -> None:
    for e in res.errors:
        print(f"  ✗ {e}")
    for w in res.warnings:
        print(f"  ! {w}")
    if res.metrics:
        print("  metrics: " + ", ".join(f"{k}={v}" for k, v in res.metrics.items()))


def _provider(ctx):
    from .data import get_provider
    return get_provider(ctx)


def _state(ctx):
    from .events import EventStore
    from .state import replay
    return replay(EventStore(ctx.paths.events).load(), ltcg_days=ctx.settings["tax"]["ltcg_holding_days"])


def _universe(ctx):
    from .data.universe import load_universe
    return load_universe(ctx.paths.universe, ctx.policy["instruments"]["universe_files"])


def _live_snapshot(ctx, offline: bool = False) -> dict:
    from .marketctx import last_prices
    from .portfolio import build_snapshot, read_nav
    st = _state(ctx)
    bench = ctx.settings["data"]["benchmark"]
    prices, prev = {}, {}
    if not offline:
        p = _provider(ctx)
        syms = sorted(set(st.positions()) | {bench})
        hist = p.daily_history(syms, period="1mo")
        prices = last_prices(p, syms, ctx.settings["data"]["bar_minutes"])
        today = now_ist().date()
        for s, df in hist.items():
            before = df[df.index.date < today]["Close"].dropna()
            if not before.empty:
                prev[s] = float(before.iloc[-1])
    elif ctx.paths.snapshot.exists():
        old = json.loads(ctx.paths.snapshot.read_text())
        prices = {x["symbol"]: x["last"] for x in old.get("positions", [])}
    return build_snapshot(st, prices, prev, _universe(ctx), read_nav(ctx.paths.nav), now_ist(), bench,
                          ctx.settings)


# ---------------------------------------------------------------------------- commands
def cmd_init(ctx, a):
    from .events import EventStore, make_event
    st = _state(ctx)
    if st.opened_at and not a.force:
        print(f"account already opened at {st.opened_at}")
        return 1
    cap = a.capital or ctx.settings["account"]["starting_capital"]
    EventStore(ctx.paths.events).append([make_event("ACCOUNT_OPENED", "user", {
        "capital": float(cap), "currency": "INR", "mode": ctx.settings["mode"]})])
    print(f"Account opened with ₹{cap:,.2f} (paper). Commit this to main to activate.")


def cmd_capital(ctx, a, kind):
    from .events import EventStore, make_event
    EventStore(ctx.paths.events).append([make_event(kind, "user", {"amount": float(a.amount), "note": a.note or ""})])
    print(f"{kind} ₹{a.amount:,.2f} recorded (human action; agent branches cannot do this).")


def cmd_status(ctx, a):
    snap = _live_snapshot(ctx, offline=a.offline)
    if a.json:
        print(json.dumps(snap, indent=2))
        return
    from .report import orders_table, positions_table
    print(f"NAV ₹{snap['nav']:,.2f} | cash ₹{snap['cash']:,.2f} ({snap['cash_pct']}%) | total {snap['total_return_pct']:+.2f}% "
          f"| today {snap['day_change_pct'] if snap['day_change_pct'] is not None else '—'}% | DD {snap['drawdown_pct']}%"
          f"{' | PAUSED: ' + snap['pause_reason'] if snap['paused'] else ''}")
    print(f"Nifty 50 {snap['benchmark']['last']} ({snap['benchmark']['day_change_pct']}% today)")
    print("\nPositions\n" + positions_table(snap))
    print("Sector weights: " + (", ".join(f"{k} {v}%" for k, v in snap["sector_weights_pct"].items()) or "—"))
    print("\nOpen orders\n" + orders_table(snap))
    if snap["warnings"]:
        print("Event-log warnings:\n  " + "\n  ".join(snap["warnings"]))


def cmd_quote(ctx, a):
    from .marketctx import last_prices
    px = last_prices(_provider(ctx), [s.upper() for s in a.symbols], ctx.settings["data"]["bar_minutes"])
    for s in a.symbols:
        print(f"{s.upper():12s} {px.get(s.upper(), 'n/a')}")


def cmd_analyze(ctx, a):
    from .research import analyze
    out = analyze(_provider(ctx), a.symbol.upper(), _universe(ctx), ctx.settings["data"]["benchmark"],
                  with_fundamentals=not a.no_fundamentals)
    print(json.dumps(out, indent=2, default=str))


def cmd_screen(ctx, a):
    from .research import screen, universe_symbols
    uni = _universe(ctx)
    syms = universe_symbols(uni, a.universe, ctx.paths.universe)
    if not syms:
        print(f"universe '{a.universe}' is empty — check config/universe/ and policy.instruments.universe_files")
        return 1
    df, stats = screen(_provider(ctx), uni, syms, ctx.policy, ctx.settings["data"]["benchmark"], a.top)
    print("stats: " + json.dumps(stats))
    if a.json:
        print(df.to_json(orient="records"))
    else:
        _print_table(df.to_dict("records"))


def cmd_regime(ctx, a):
    from .research import regime
    print(json.dumps(regime(_provider(ctx), ctx.settings), indent=2))


def cmd_size(ctx, a):
    from .costs import estimate_buy_cost_rate
    from .marketctx import last_prices
    from .sizing import size_position
    st = _state(ctx)
    sym = a.symbol.upper()
    snap = _live_snapshot(ctx)
    entry = a.entry or last_prices(_provider(ctx), [sym]).get(sym)
    entry = round(entry, 2) if entry else entry
    if not entry:
        print("no price; pass --entry")
        return 1
    uni = _universe(ctx)
    is_etf = bool(uni.get(sym) and uni[sym].is_etf)
    r = ctx.policy["risk"]
    existing = next((p["value"] for p in snap["positions"] if p["symbol"] == sym), 0.0)
    pending = sum(o.remaining * (o.limit or o.trigger or entry) for o in st.open_orders() if o.side == "BUY")
    out = size_position(snap["nav"], st.cash, entry, a.stop, risk_pct=a.risk_pct or r["max_risk_per_trade_pct"],
                        max_pos_pct=r["max_etf_position_pct"] if is_etf else r["max_position_pct"],
                        min_cash_pct=r["min_cash_pct"], cost_rate=estimate_buy_cost_rate(ctx.settings["costs"]),
                        existing_value=existing, pending_buys=pending)
    print(json.dumps({"symbol": sym, "entry": entry, "stop": a.stop, "nav": snap["nav"], **out}, indent=2))


def _order_req(a, side):
    t = (a.type or ("LIMIT" if a.limit else "MARKET")).upper()
    return {"symbol": a.symbol, "side": side, "qty": a.qty, "type": t, "limit": a.limit, "trigger": a.trigger,
            "trail_pct": getattr(a, "trail_pct", None), "validity": a.validity,
            "stop_loss": getattr(a, "stop_loss", None), "stop_trail_pct": getattr(a, "stop_trail_pct", None),
            "target": getattr(a, "target", None), "reason": a.reason, "tag": a.tag or ""}


def cmd_order(ctx, a, side):
    from .broker import get_broker
    if not a.reason or len(a.reason.strip()) < 10:
        print("✗ --reason is required (≥10 chars): every order must state its rationale")
        return 2
    broker = get_broker(ctx, provider=_provider(ctx))
    oid, res = broker.place(_order_req(a, side), actor="user" if a.human else "pm", dry_run=a.dry_run)
    if res.ok and a.dry_run:
        print("✓ DRY RUN passed risk checks (nothing placed)")
    elif res.ok:
        print(f"✓ order {oid} accepted: {side} {a.qty} {a.symbol.upper()} — run `pm sync` to submit")
    else:
        print(f"✗ order BLOCKED by risk policy: {side} {a.qty} {a.symbol.upper()}")
    _risk_report(res)
    return 0 if res.ok else 1


def cmd_stop(ctx, a):
    """Attach a protective GTC stop to an existing position."""
    from .broker import get_broker
    st = _state(ctx)
    sym = a.symbol.upper()
    qty = a.qty or st.position_qty(sym)
    if qty <= 0:
        print(f"no position in {sym}")
        return 1
    if bool(a.trigger) == bool(a.trail_pct):
        print("pass exactly one of --trigger or --trail-pct")
        return 2
    req = {"symbol": sym, "side": "SELL", "qty": qty, "type": "TRAIL" if a.trail_pct else "SLM",
           "trigger": a.trigger, "trail_pct": a.trail_pct, "validity": "GTC", "reason": a.reason, "tag": "stop"}
    oid, res = get_broker(ctx, provider=_provider(ctx)).place(req)
    print(f"✓ protective stop {oid} placed" if res.ok else "✗ stop blocked")
    _risk_report(res)
    return 0 if res.ok else 1


def cmd_modify(ctx, a):
    from .broker import get_broker
    res = get_broker(ctx, provider=_provider(ctx)).modify(
        a.order_id, {"qty": a.qty, "limit": a.limit, "trigger": a.trigger, "trail_pct": a.trail_pct,
                     "validity": a.validity}, a.reason)
    print("✓ modified" if res.ok else "✗ modification blocked")
    _risk_report(res)
    return 0 if res.ok else 1


def cmd_cancel(ctx, a):
    from .broker import get_broker
    res = get_broker(ctx).cancel(a.order_id, a.reason)
    print("✓ cancelled" if res.ok else "✗ cancel blocked")
    _risk_report(res)
    return 0 if res.ok else 1


def cmd_orders(ctx, a):
    st = _state(ctx)
    orders = sorted(st.orders.values(), key=lambda o: o.placed_at) if a.all else st.open_orders()
    _print_table([{"id": o.id, "placed": o.placed_at[:16], "symbol": o.symbol, "side": o.side, "type": o.type,
                   "qty": o.qty, "filled": o.filled_qty, "avg": round(o.avg_fill_price, 2) or None,
                   "limit": o.limit, "trigger": o.trigger, "validity": o.validity, "status": o.status,
                   "why": (o.status_reason or o.reason)[:50]} for o in orders])


def cmd_trades(ctx, a):
    st = _state(ctx)
    if a.closed:
        _print_table([{"symbol": r.symbol, "qty": r.qty, "bought": r.buy_date[:10], "sold": r.sell_date[:10],
                       "cost": round(r.cost, 2), "net_exit": round(r.proceeds, 2), "gain": round(r.gain, 2),
                       "gain_pct": round(100 * (r.proceeds / r.cost - 1), 2), "days": r.holding_days,
                       "term": r.term, "exit": r.exit_order_type} for r in st.realized])
    else:
        _print_table([{k: (round(v, 2) if isinstance(v, float) else v) for k, v in f.items()
                       if k not in ("id", "order_id")} for f in st.fills])


def cmd_perf(ctx, a):
    from .analytics import performance
    from .portfolio import read_nav
    snap = _live_snapshot(ctx, offline=a.offline)
    out = performance(read_nav(ctx.paths.nav), _state(ctx), current_nav=snap["nav"])
    print(json.dumps(out, indent=2))


def cmd_check(ctx, a):
    from .alerts import evaluate
    snap = _live_snapshot(ctx)
    alerts = evaluate(snap, [], _state(ctx), ctx.settings, now_ist(), "open", None, ctx.policy)
    if not alerts:
        print("✓ portfolio compliant; no alert conditions")
    for al in alerts:
        print(f"[{al.severity}] {al.text}")


def cmd_pause(ctx, a, resume=False):
    from .events import EventStore, make_event
    kind = "TRADING_RESUMED" if resume else "TRADING_PAUSED"
    EventStore(ctx.paths.events).append([make_event(kind, "user" if (resume or a.human) else "pm",
                                                    {"reason": a.reason})])
    print(f"{kind}: {a.reason}" + (" (resume only takes effect when committed to main by a human)" if resume else ""))


def cmd_watch(ctx, a):
    from .watcher import run_watch
    r = run_watch(ctx, notify=not a.no_notify, commit=a.commit, force=a.force, dry_run=a.dry_run)
    print(f"phase={r['phase']} events={len(r['events'])} alerts={len(r['alerts'])}")
    for ev in r["events"]:
        print(f"  {ev['type']} {json.dumps(ev['data'], default=str)[:160]}")
    for al in r["alerts"]:
        print(f"  [{al.severity}] {al.text}")


def cmd_eod(ctx, a):
    from .eod import run_eod
    d = date.fromisoformat(a.date) if a.date else None
    r = run_eod(ctx, d, notify=not a.no_notify, commit=a.commit)
    if r.get("error"):
        print("✗ " + r["error"])
        return 1          # non-zero exit turns the GitHub workflow red
    snap = r.get("snapshot")
    print(json.dumps({"traded_today": r.get("traded_today"), "nav": snap and snap["nav"],
                      "corporate_actions": len(r.get("corporate_actions", []))}, indent=2))


def cmd_ingest(ctx, a):
    from .ops.ingest import ingest_all
    for r in ingest_all(ctx, dry_run=a.dry_run, push=not a.no_push, notify=not a.no_notify):
        print(f"{r['ref']}: merged={r['merged']} {r['notes']}")


def cmd_sync(ctx, a):
    from .ops.gitsync import agent_sync
    br = agent_sync(ctx, a.message)
    print(f"✓ pushed {br}. The ingest workflow validates and merges it into main "
          f"(orders are live once merged; check STATUS.md / Telegram).")


def cmd_universe(ctx, a):
    from .data.nse import refresh_index_file
    for name in ("nifty50", "nifty500"):
        p = refresh_index_file(name, ctx.paths.universe)
        print(f"refreshed {p} ({sum(1 for _ in p.open()) - 1} symbols)")


def cmd_journal(ctx, a):
    now = now_ist()
    kinds = {"premarket", "postclose", "weekly", "event", "monthly", "trade"}
    if a.kind not in kinds:
        print(f"kind must be one of {sorted(kinds)}")
        return 2
    if a.kind == "trade":
        if not a.symbol:
            print("trade journal needs --symbol")
            return 2
        path = ctx.paths.journal / "theses" / f"{a.symbol.upper()}.md"
    else:
        path = ctx.paths.journal / now.strftime("%Y") / now.strftime("%m") / f"{now.strftime('%Y-%m-%d')}-{a.kind}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        tpl = ctx.root / "journal" / "templates" / f"{a.kind}.md"
        text = tpl.read_text() if tpl.exists() else f"# {a.kind}\n"
        path.write_text(text.replace("{{DATE}}", now.strftime("%Y-%m-%d %H:%M IST"))
                        .replace("{{SYMBOL}}", (a.symbol or "").upper()))
    print(path)


def cmd_news(ctx, a):
    from .news.job import load_news_cfg, read_watchlist, run_news
    from .news.store import NewsStore
    store = NewsStore(ctx.paths.state / "news")
    if a.action == "fetch":
        prov = None
        try:
            prov = _provider(ctx)
        except Exception:
            pass
        r = run_news(ctx, provider=prov, notify=not a.no_notify, commit=a.commit, dry_run=a.dry_run)
        print(f"sources {r['sources_ok']}/{r['sources_total']} · new items {r['new_items']} · alerts {len(r['alerts'])}"
              f"{' · digest ' + str(r.get('digest_chars')) + ' chars' if r.get('digest_chars') else ''}")
        for t in r["alerts"]:
            print("  ! " + t)
        if r["error"]:
            print("✗ " + r["error"])
            return 1
        return 0
    if a.action == "digest":
        p = store.dir / "digest.md"
        print(p.read_text() if p.exists() else "(no digest yet: run `pm news fetch`)")
        return 0
    if a.action == "show":
        if not a.symbol:
            print("pm news show SYMBOL")
            return 2
        sym = a.symbol.upper()
        items = [i for i in store.load_recent(now_ist(), days=a.days) if sym in i["symbols"]]
        items.sort(key=lambda i: i.get("published_at") or i["fetched_at"], reverse=True)
        _print_table([{"when": (i.get("published_at") or i["fetched_at"])[:16], "sev": i["severity"],
                       "cats": ",".join(i["categories"]), "title": i["title"][:90], "src": i.get("publisher") or i["source"],
                       "id": i["id"]} for i in items])
        return 0
    if a.action == "sources":
        h = store.load_health()
        _print_table([{"source": k, "fails": v["fails"], "last_ok": v["ok_last"], "items": v["items"],
                       "error": (v.get("err_last") or "")[:60]} for k, v in sorted(h.items())])
        return 0
    if a.action == "calendar":
        from .news.calendar import upcoming
        cfg = load_news_cfg(ctx)
        cal = store.load_calendar()
        ev = upcoming(cal, set(cal), now_ist().date(), 30)
        _print_table(ev)
        return 0
    return 2


def cmd_report(ctx, a):
    from .report import daily_report, write_exports, write_status
    snap = _live_snapshot(ctx, offline=a.offline)
    st = _state(ctx)
    d = date.fromisoformat(a.date) if a.date else now_ist().date()
    print(daily_report(ctx, snap, st, d, []))


# ---------------------------------------------------------------------------- parser
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="pm", description="paper-pm portfolio manager")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("init", help="open the account (human)"); s.add_argument("--capital", type=float); s.add_argument("--force", action="store_true")
    for k in ("deposit", "withdraw"):
        s = sub.add_parser(k, help=f"{k} capital (human)"); s.add_argument("amount", type=float); s.add_argument("--note")
    s = sub.add_parser("status", help="portfolio snapshot at live prices"); s.add_argument("--json", action="store_true"); s.add_argument("--offline", action="store_true")
    s = sub.add_parser("quote"); s.add_argument("symbols", nargs="+")
    s = sub.add_parser("analyze", help="technical + fundamental profile of a symbol"); s.add_argument("symbol"); s.add_argument("--no-fundamentals", action="store_true")
    s = sub.add_parser("screen", help="factor screen of a universe"); s.add_argument("--universe", default="nifty500", help="nifty500 | nifty50 | etfs | all"); s.add_argument("--top", type=int, default=25); s.add_argument("--json", action="store_true")
    sub.add_parser("regime", help="market regime (trend, VIX)")
    s = sub.add_parser("size", help="position size from entry/stop and policy"); s.add_argument("symbol"); s.add_argument("--stop", type=float); s.add_argument("--entry", type=float); s.add_argument("--risk-pct", type=float)

    for side in ("buy", "sell"):
        s = sub.add_parser(side, help=f"place a {side} order (risk-checked)")
        s.add_argument("symbol"); s.add_argument("qty", type=int)
        s.add_argument("--type", choices=["market", "limit", "sl", "slm", "MARKET", "LIMIT", "SL", "SLM"])
        s.add_argument("--limit", type=float); s.add_argument("--trigger", type=float)
        s.add_argument("--validity", default="DAY", choices=["DAY", "GTC", "day", "gtc"])
        s.add_argument("--reason", required=True); s.add_argument("--tag")
        s.add_argument("--dry-run", action="store_true"); s.add_argument("--human", action="store_true", help=argparse.SUPPRESS)
        if side == "buy":
            s.add_argument("--stop-loss", type=float, help="attach protective stop-market (GTC) on fill")
            s.add_argument("--stop-trail-pct", type=float, help="attach trailing stop on fill")
            s.add_argument("--target", type=float, help="attach take-profit limit (OCO with the stop)")
    s = sub.add_parser("stop", help="attach a protective stop to an existing position")
    s.add_argument("symbol"); s.add_argument("--qty", type=int); s.add_argument("--trigger", type=float); s.add_argument("--trail-pct", type=float); s.add_argument("--reason", required=True)
    s = sub.add_parser("modify"); s.add_argument("order_id"); s.add_argument("--qty", type=int); s.add_argument("--limit", type=float); s.add_argument("--trigger", type=float); s.add_argument("--trail-pct", type=float); s.add_argument("--validity"); s.add_argument("--reason", required=True)
    s = sub.add_parser("cancel"); s.add_argument("order_id"); s.add_argument("--reason", required=True)
    s = sub.add_parser("orders"); s.add_argument("--all", action="store_true")
    s = sub.add_parser("trades"); s.add_argument("--closed", action="store_true")
    s = sub.add_parser("perf", help="performance analytics"); s.add_argument("--offline", action="store_true")
    sub.add_parser("check", help="policy compliance / alert conditions now")
    s = sub.add_parser("pause", help="pause new buys"); s.add_argument("--reason", required=True); s.add_argument("--human", action="store_true", help=argparse.SUPPRESS)
    s = sub.add_parser("resume", help="resume trading (human)"); s.add_argument("--reason", required=True)

    s = sub.add_parser("watch", help="one watcher pass (Actions runs this)"); s.add_argument("--commit", action="store_true"); s.add_argument("--force", action="store_true"); s.add_argument("--dry-run", action="store_true"); s.add_argument("--no-notify", action="store_true")
    s = sub.add_parser("eod", help="end-of-day job"); s.add_argument("--date"); s.add_argument("--commit", action="store_true"); s.add_argument("--no-notify", action="store_true")
    s = sub.add_parser("ingest", help="validate + merge agent branches"); s.add_argument("--dry-run", action="store_true"); s.add_argument("--no-push", action="store_true"); s.add_argument("--no-notify", action="store_true")
    s = sub.add_parser("sync", help="commit agent work to a claude/ branch and push"); s.add_argument("-m", "--message", required=True)
    s = sub.add_parser("universe", help="refresh index constituent lists"); s.add_argument("action", choices=["refresh"])
    s = sub.add_parser("journal", help="create/open today's journal file"); s.add_argument("kind"); s.add_argument("--symbol")
    s = sub.add_parser("news", help="news layer: fetch | digest | show SYMBOL | sources | calendar")
    s.add_argument("action", choices=["fetch", "digest", "show", "sources", "calendar"])
    s.add_argument("symbol", nargs="?"); s.add_argument("--days", type=int, default=3)
    s.add_argument("--commit", action="store_true"); s.add_argument("--dry-run", action="store_true"); s.add_argument("--no-notify", action="store_true")
    s = sub.add_parser("report", help="print a daily report"); s.add_argument("--date"); s.add_argument("--offline", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO if a.verbose else logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    ctx = get_ctx()
    c = a.cmd
    if c in ("buy", "sell"):
        return cmd_order(ctx, a, c.upper()) or 0
    if c == "deposit":
        return cmd_capital(ctx, a, "DEPOSIT") or 0
    if c == "withdraw":
        return cmd_capital(ctx, a, "WITHDRAWAL") or 0
    if c == "resume":
        return cmd_pause(ctx, a, resume=True) or 0
    return globals()[f"cmd_{c}"](ctx, a) or 0


if __name__ == "__main__":
    sys.exit(main())
