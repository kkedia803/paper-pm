"""Alert rules evaluated by the watcher on every run.

Severity:
  info    → logged + Telegram (fills, expiries)
  medium  → Telegram
  high    → Telegram + wakes the Claude PM (escalation), subject to rate limits
Each alert has a dedupe key so it fires once per day per condition.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta

from .clock import session_open
from .state import State


@dataclass
class Alert:
    key: str
    severity: str
    text: str
    escalate: bool = False

    def to_dict(self):
        return asdict(self)


def _fmt_money(x: float) -> str:
    return f"₹{x:,.2f}"


def evaluate(snapshot: dict, new_events: list[dict], state: State, settings: dict, now: datetime,
             phase: str, last_bar_time: datetime | None, policy: dict) -> list[Alert]:
    cfg = settings["alerts"]
    day = now.date().isoformat()
    out: list[Alert] = []

    # --- order lifecycle events produced this run
    for ev in new_events:
        d, t = ev["data"], ev["type"]
        o = state.orders.get(d.get("order_id", ""))
        if t == "FILL" and o:
            is_stop = o.side == "SELL" and o.type in ("SLM", "SL", "TRAIL")
            is_target = o.side == "SELL" and o.type == "LIMIT" and o.parent_id
            label = "STOP-LOSS HIT" if is_stop else ("TARGET HIT" if is_target else "FILLED")
            out.append(Alert(f"fill:{ev['id']}", "high" if is_stop else "info",
                             f"{label}: {o.side} {d['qty']} {o.symbol} @ ₹{d['price']:.2f} "
                             f"(costs ₹{d['costs']['total']:.2f}) [{o.type} {o.id}]",
                             escalate=is_stop))
        elif t == "ORDER_REJECTED" and o:
            out.append(Alert(f"rej:{o.id}", "high", f"ORDER REJECTED {o.side} {o.qty} {o.symbol}: {d.get('reason')}",
                             escalate=True))
        elif t == "ORDER_EXPIRED" and o:
            out.append(Alert(f"exp:{o.id}", "info",
                             f"Order expired unfilled: {o.side} {o.remaining}/{o.qty} {o.symbol} {o.type} ({o.id})"))
        elif t == "ORDER_CANCELLED" and o and ev["actor"] == "engine":
            out.append(Alert(f"cxl:{o.id}", "info", f"Order cancelled by engine: {o.id} {o.symbol} — {d.get('reason')}"))
        elif t == "CORPORATE_ACTION":
            out.append(Alert(f"ca:{ev['id']}", "medium",
                             f"Corporate action {d['kind']} on {d['symbol']}: {d} — open orders were cancelled, review stops",
                             escalate=True))

    if phase == "open":
        # --- portfolio & benchmark moves
        dcp = snapshot.get("day_change_pct")
        if dcp is not None and dcp <= -cfg["portfolio_drop_pct"]:
            out.append(Alert(f"{day}:portdrop:{int(-dcp)}", "high",
                             f"Portfolio down {dcp:.2f}% today (NAV {_fmt_money(snapshot['nav'])})", escalate=True))
        b = snapshot.get("benchmark", {}).get("day_change_pct")
        if b is not None and b <= -cfg["index_drop_pct"]:
            out.append(Alert(f"{day}:idxdrop:{int(-b)}", "high", f"Nifty 50 down {b:.2f}% today", escalate=True))
        # --- per holding
        for p in snapshot["positions"]:
            ch = p.get("day_change_pct")
            if ch is not None and abs(ch) >= cfg["holding_move_pct"]:
                bucket = int(abs(ch) // cfg["holding_move_pct"])
                esc = abs(ch) >= cfg["escalate_move_pct"]
                out.append(Alert(f"{day}:move:{p['symbol']}:{'up' if ch > 0 else 'dn'}{bucket}",
                                 "high" if esc else "medium",
                                 f"{p['symbol']} {ch:+.2f}% today at ₹{p['last']:.2f} (weight {p['weight_pct']}%)",
                                 escalate=esc))
            sd = p.get("stop_distance_pct")
            if sd is not None and 0 <= sd <= cfg["near_stop_pct"]:
                out.append(Alert(f"{day}:nearstop:{p['symbol']}", "medium",
                                 f"{p['symbol']} ₹{p['last']:.2f} is {sd:.2f}% above its stop ₹{p['stop']:.2f}"))
            needs_stop = policy["risk"]["require_stop_loss"] and (not p["is_etf"] or policy["risk"].get("stop_required_for_etfs"))
            if needs_stop and p.get("stop") is None:
                out.append(Alert(f"{day}:nostop:{p['symbol']}", "high",
                                 f"{p['symbol']} has NO protective stop (policy breach)", escalate=True))
            limit = policy["risk"]["max_etf_position_pct"] if p["is_etf"] else policy["risk"]["max_position_pct"]
            if p["weight_pct"] > limit + 5:
                out.append(Alert(f"{day}:overweight:{p['symbol']}", "medium",
                                 f"{p['symbol']} has drifted to {p['weight_pct']}% (limit {limit}%) — trim at next review"))
        # --- data health
        # At the open the latest complete bar is still yesterday's: measure staleness from today's open, not from it.
        ref = max(last_bar_time, session_open(now.date())) if last_bar_time is not None else None
        if ref is not None and now - ref > timedelta(minutes=cfg["stale_data_minutes"]):
            out.append(Alert(f"{day}:stale:{now.hour}", "medium",
                             f"Market data stale: last bar {last_bar_time.strftime('%H:%M')} IST"))

    if state.warnings:
        out.append(Alert(f"warn:{len(state.warnings)}", "medium",
                         f"Event-log warnings ({len(state.warnings)}): {state.warnings[-1]}"))
    return out
