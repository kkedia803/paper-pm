"""Order-matching engine (the paper broker's exchange simulator).

Fills are decided bar-by-bar on completed intraday bars, strictly AFTER the order was placed
(no look-ahead). Realism rules:

* MARKET      fills at the next bar's open ± slippage.
* LIMIT       fills only if price trades through the limit (configurable), at the better of
              open/limit — so a gap in your favour gives price improvement, like a real book.
* SLM         stop-market: triggers when the bar touches the trigger; fills at the WORSE of
              open/trigger minus slippage, so gap-downs through a stop are filled at the gap.
* SL          stop-limit: triggers, then behaves as a limit order.
* TRAIL       trailing stop (sell): the trigger ratchets up to high × (1 − trail%).
* Volume      one order may take at most `participation_rate` of a bar's volume → partial fills.
* Cash        a buy that can't be paid for in full is rejected, as a broker would.
* Holdings    no short selling: sells are clamped to the position; a stop with no position is cancelled.
* Validity    DAY orders live for one session (after-hours orders roll to the next session);
              GTC orders behave like GTT and expire after `gtc_days`.
* Brackets    a BUY with stop_loss / stop_trail_pct / target spawns protective child orders
              (OCO group) as soon as it fills.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta

from .clock import iso, order_session_date, parse_ts, session_close
from .costs import trade_costs
from .data.base import Bar
from .events import make_event, new_id
from .state import Order, State


def _round_adverse(px: float, side: str, tick: float) -> float:
    if tick <= 0:
        return round(px, 2)
    n = px / tick
    n = math.ceil(n - 1e-9) if side == "BUY" else math.floor(n + 1e-9)
    return round(n * tick, 2)


class Engine:
    def __init__(self, state: State, settings: dict, now: datetime):
        self.st = state
        self.settings = settings
        self.now = now
        self.ex = settings["execution"]
        self.costs_cfg = settings["costs"]
        self.holidays = settings["market"].get("holidays", [])
        self.interval = timedelta(minutes=settings["data"]["bar_minutes"])
        self.events: list[dict] = []
        self._trail_updates: dict[str, float] = {}
        self._clock: datetime = now   # timestamp given to events: end of the bar being processed

    # ---------------------------------------------------------------- helpers
    def emit(self, type_: str, data: dict, ts: datetime | None = None) -> dict:
        ev = make_event(type_, "engine", data, ts=min(ts or self._clock, self.now))
        if self.st.apply(ev):
            self.events.append(ev)
        return ev

    def _slip(self) -> float:
        return self.ex.get("slippage_bps", 5) / 1e4

    # ---------------------------------------------------------------- main
    def run(self, bars: dict[str, list[Bar]], benchmark: str | None = None) -> list[dict]:
        complete = {s: [b for b in bl if b.ts + self.interval <= self.now] for s, bl in bars.items()}
        by_ts: dict[datetime, dict[str, Bar]] = {}
        for sym, bl in complete.items():
            for b in bl:
                by_ts.setdefault(b.ts, {})[sym] = b
        bench_dates = sorted({b.ts.date() for b in complete.get(benchmark, [])}) if benchmark else []
        self._roll_holidays(bench_dates)
        for ts in sorted(by_ts):
            self._clock = ts + self.interval
            for order in self.st.open_orders():
                bar = by_ts[ts].get(order.symbol)
                if bar is None:
                    continue
                self._evaluate(order, bar)
        self._clock = self.now
        self._flush_trails()
        self._expire(bench_dates)
        return self.events

    def _roll_holidays(self, bench_dates: list) -> None:
        """A DAY order whose session turned out to be a market holiday rolls to the next session
        that actually traded (evidence: benchmark bars exist after it but not on it)."""
        if not bench_dates:
            return
        for o in self.st.open_orders():
            if o.validity != "DAY" or not o.session_date:
                continue
            d = datetime.fromisoformat(o.session_date).date()
            later = [x for x in bench_dates if x > d]
            if d not in bench_dates and later:
                self.emit("ORDER_MODIFIED", {"order_id": o.id, "changes": {"session_date": later[0].isoformat()},
                                             "reason": f"{o.session_date} was not a trading session"},
                          ts=self.now)

    def _active_on(self, order: Order, bar: Bar) -> bool:
        if bar.ts < parse_ts(order.placed_at):
            return False
        if order.last_bar_ts and bar.ts <= parse_ts(order.last_bar_ts):
            return False
        if order.validity == "DAY" and order.session_date and bar.ts.date().isoformat() != order.session_date:
            return False
        return True

    def _evaluate(self, o: Order, bar: Bar) -> None:
        if not self._active_on(o, bar):
            return
        s = self._slip()
        buy = o.side == "BUY"
        px = None
        strict = self.ex.get("limit_requires_trade_through", True)

        def limit_px(limit: float):
            if buy:
                hit = bar.low < limit if strict else bar.low <= limit
                return min(bar.open, limit) if hit else None
            hit = bar.high > limit if strict else bar.high >= limit
            return max(bar.open, limit) if hit else None

        if o.type == "MARKET":
            px = bar.open * (1 + s) if buy else bar.open * (1 - s)
        elif o.type == "LIMIT":
            px = limit_px(o.limit)
        elif o.type == "SLM":
            if buy and bar.high >= o.trigger:
                px = max(bar.open, o.trigger) * (1 + s)
            elif not buy and bar.low <= o.trigger:
                px = min(bar.open, o.trigger) * (1 - s)
        elif o.type == "SL":
            if not o.triggered:
                hit = bar.high >= o.trigger if buy else bar.low <= o.trigger
                if hit:
                    self.emit("ORDER_TRIGGERED", {"order_id": o.id, "bar_ts": iso(bar.ts)}, ts=bar.ts)
            if o.triggered:
                px = limit_px(o.limit)
        elif o.type == "TRAIL":
            stop = self._trail_updates.get(o.id, o.trigger)
            if bar.low <= stop:
                px = min(bar.open, stop) * (1 - s)
            else:
                new_stop = round(bar.high * (1 - o.trail_pct / 100), 2)
                if new_stop > stop:
                    self._trail_updates[o.id] = new_stop
        if px is None:
            return
        if o.type in ("MARKET", "SLM", "TRAIL"):
            px = _round_adverse(px, o.side, self.ex.get("tick_size", 0.05))
        else:
            px = round(px, 2)
        self._fill(o, bar, px)

    def _fill(self, o: Order, bar: Bar, px: float) -> None:
        qty = o.remaining
        cap = math.floor(bar.volume * self.ex.get("participation_rate", 0.1))
        if cap <= 0:
            return
        qty = min(qty, cap)
        if o.side == "SELL":
            held = self.st.position_qty(o.symbol)
            if held <= 0:
                self.emit("ORDER_CANCELLED", {"order_id": o.id, "reason": "no position to sell"})
                return
            qty = min(qty, held)
        date_key = (o.symbol, bar.ts.date().isoformat())
        costs = trade_costs(o.side, qty, px, self.costs_cfg,
                            dp_applicable=o.side == "SELL" and date_key not in self.st.dp_days)
        if o.side == "BUY" and qty * px + costs["total"] > self.st.cash + 0.01:
            self.emit("ORDER_REJECTED", {"order_id": o.id, "reason":
                      f"insufficient funds: need {qty * px + costs['total']:.2f}, cash {self.st.cash:.2f}"})
            return
        fill_ts = bar.ts + self.interval
        self.emit("FILL", {"order_id": o.id, "symbol": o.symbol, "side": o.side, "qty": qty,
                           "price": px, "bar_ts": iso(bar.ts), "costs": costs}, ts=min(fill_ts, self.now))
        if o.id in self._trail_updates:
            self._trail_updates.pop(o.id)
        self._after_fill(o, fill_ts)

    def _after_fill(self, o: Order, fill_ts: datetime) -> None:
        # Bracket: spawn protective children once the parent is complete.
        if o.side == "BUY" and o.status == "FILLED":
            self._spawn_children(o, fill_ts)
        # OCO: keep sibling quantities in step / cancel when done.
        if o.oco_group:
            for sib in self.st.open_orders(o.symbol):
                if sib.id == o.id or sib.oco_group != o.oco_group:
                    continue
                if o.status == "FILLED":
                    self.emit("ORDER_CANCELLED", {"order_id": sib.id, "reason": f"OCO: {o.id} filled"})
                else:
                    new_qty = sib.filled_qty + o.remaining
                    if new_qty != sib.qty:
                        self.emit("ORDER_MODIFIED", {"order_id": sib.id, "changes": {"qty": new_qty},
                                                     "reason": f"OCO resize after partial fill of {o.id}"})

    def _spawn_children(self, parent: Order, ts: datetime) -> None:
        if parent.children_placed or parent.filled_qty <= 0:
            return
        if not (parent.stop_loss or parent.stop_trail_pct or parent.target):
            return
        qty = parent.filled_qty
        base = {"symbol": parent.symbol, "side": "SELL", "qty": qty, "validity": "GTC",
                "parent_id": parent.id, "oco_group": parent.id, "tag": parent.tag}
        ts = min(ts, self.now)
        if parent.stop_trail_pct:
            ref = parent.avg_fill_price
            self.emit("ORDER_PLACED", {**base, "order_id": new_id("O", ts), "type": "TRAIL",
                                       "trail_pct": parent.stop_trail_pct, "hwm": ref,
                                       "trigger": round(ref * (1 - parent.stop_trail_pct / 100), 2),
                                       "reason": f"trailing stop {parent.stop_trail_pct}% for {parent.id}"}, ts=ts)
        elif parent.stop_loss:
            self.emit("ORDER_PLACED", {**base, "order_id": new_id("O", ts), "type": "SLM",
                                       "trigger": parent.stop_loss,
                                       "reason": f"stop-loss for {parent.id}"}, ts=ts)
        if parent.target:
            self.emit("ORDER_PLACED", {**base, "order_id": new_id("O", ts), "type": "LIMIT",
                                       "limit": parent.target, "reason": f"target for {parent.id}"}, ts=ts)

    def _flush_trails(self) -> None:
        for oid, stop in self._trail_updates.items():
            o = self.st.orders.get(oid)
            if o and o.is_open and stop > (o.trigger or 0):
                hwm = round(stop / (1 - o.trail_pct / 100), 2)
                self.emit("ORDER_MODIFIED", {"order_id": oid, "changes": {"trigger": stop, "hwm": hwm},
                                             "reason": "trailing stop ratchet"})
        self._trail_updates.clear()

    def _expire(self, bench_dates: list) -> None:
        gtc_days = self.ex.get("gtc_days", 365)
        for o in self.st.open_orders():
            if o.validity == "GTC":
                if self.now - parse_ts(o.placed_at) > timedelta(days=gtc_days):
                    self.emit("ORDER_EXPIRED", {"order_id": o.id, "reason": f"GTC older than {gtc_days}d"})
                continue
            sd = o.session_date or order_session_date(parse_ts(o.placed_at), self.holidays).isoformat()
            d = datetime.fromisoformat(sd).date()
            if self.now < session_close(d):
                continue
            if bench_dates and d not in bench_dates and not any(x > d for x in bench_dates):
                continue  # no market data for that session yet — don't expire blind
            self.emit("ORDER_EXPIRED", {"order_id": o.id, "reason": "DAY order expired at close"})
            if o.side == "BUY" and o.filled_qty > 0:
                self._spawn_children(o, self.now)


def run_engine(state: State, bars: dict[str, list[Bar]], now: datetime, settings: dict,
               benchmark: str | None = None) -> list[dict]:
    return Engine(state, settings, now).run(bars, benchmark)
