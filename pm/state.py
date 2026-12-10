"""Derived portfolio state, rebuilt by replaying the event log.

Replay is deterministic and validating: an event that is impossible given the state at that
moment (fill on a cancelled order, selling more than held, buying without cash) is ignored and
recorded in `warnings`, so a corrupted or racing log can never produce an impossible portfolio.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

from .clock import parse_ts

OPEN = "OPEN"
TERMINAL = {"FILLED", "CANCELLED", "REJECTED", "EXPIRED"}
ORDER_TYPES = {"MARKET", "LIMIT", "SL", "SLM", "TRAIL"}
MODIFIABLE = {"qty", "limit", "trigger", "trail_pct", "validity", "session_date", "hwm", "stop_loss", "target"}


@dataclass
class Lot:
    qty: int
    cost: float          # per-share cost basis INCLUDING buy-side charges
    price: float         # raw execution price
    date: str            # ISO timestamp of acquisition
    fill_id: str


@dataclass
class Order:
    id: str
    symbol: str
    side: str
    qty: int
    type: str
    placed_at: str
    validity: str = "DAY"
    limit: Optional[float] = None
    trigger: Optional[float] = None
    trail_pct: Optional[float] = None
    hwm: Optional[float] = None
    session_date: Optional[str] = None
    stop_loss: Optional[float] = None
    stop_trail_pct: Optional[float] = None
    target: Optional[float] = None
    parent_id: Optional[str] = None
    oco_group: Optional[str] = None
    reason: str = ""
    tag: str = ""
    actor: str = "pm"
    status: str = OPEN
    filled_qty: int = 0
    avg_fill_price: float = 0.0
    last_bar_ts: Optional[str] = None
    triggered: bool = False
    children_placed: bool = False
    status_reason: str = ""
    closed_at: Optional[str] = None

    @property
    def remaining(self) -> int:
        return self.qty - self.filled_qty

    @property
    def is_open(self) -> bool:
        return self.status == OPEN


@dataclass
class Realized:
    symbol: str
    qty: int
    buy_date: str
    sell_date: str
    cost: float          # per share incl. buy charges
    proceeds: float      # per share net of sell charges
    gain: float
    holding_days: int
    term: str            # STCG | LTCG
    exit_order_type: str = ""


@dataclass
class State:
    cash: float = 0.0
    deposits: float = 0.0
    opened_at: Optional[str] = None
    lots: dict[str, list[Lot]] = field(default_factory=dict)
    orders: dict[str, Order] = field(default_factory=dict)
    fills: list[dict] = field(default_factory=list)
    realized: list[Realized] = field(default_factory=list)
    capital_flows: list[tuple[str, float]] = field(default_factory=list)
    dividends: float = 0.0
    costs_paid: float = 0.0
    dp_days: set = field(default_factory=set)
    paused: bool = False
    pause_reason: str = ""
    warnings: list[str] = field(default_factory=list)
    last_ts: Optional[str] = None
    ltcg_days: int = 365

    # ------------------------------------------------------------------ queries
    def position_qty(self, symbol: str) -> int:
        return sum(l.qty for l in self.lots.get(symbol, []))

    def positions(self) -> dict[str, dict]:
        out = {}
        for sym, lots in self.lots.items():
            q = sum(l.qty for l in lots)
            if q <= 0:
                continue
            cost = sum(l.qty * l.cost for l in lots)
            out[sym] = {"qty": q, "avg_cost": cost / q, "cost_value": cost,
                        "first_buy": min(l.date for l in lots)}
        return out

    def open_orders(self, symbol: str | None = None) -> list[Order]:
        os_ = [o for o in self.orders.values() if o.is_open and (symbol is None or o.symbol == symbol)]
        return sorted(os_, key=lambda o: (parse_ts(o.placed_at), o.id))

    def protective_stops(self, symbol: str) -> list[Order]:
        return [o for o in self.open_orders(symbol)
                if o.side == "SELL" and o.type in ("SLM", "SL", "TRAIL")]

    # ------------------------------------------------------------------ apply
    def _warn(self, ev: dict, msg: str) -> None:
        self.warnings.append(f"{ev['ts']} {ev['type']} {ev['id']}: {msg}")

    def apply(self, ev: dict) -> bool:
        """Apply one event. Returns False (and records a warning) if it was invalid."""
        handler = getattr(self, "_on_" + ev["type"].lower(), None)
        if handler is None:
            self._warn(ev, "unknown event type")
            return False
        ok = handler(ev, ev.get("data", {}))
        if ok is not False:
            self.last_ts = ev["ts"]
            return True
        return False

    def _on_account_opened(self, ev, d):
        if self.opened_at:
            self._warn(ev, "account already opened")
            return False
        amt = float(d["capital"])
        self.opened_at = ev["ts"]
        self.cash += amt
        self.deposits += amt
        self.capital_flows.append((ev["ts"], amt))

    def _on_deposit(self, ev, d):
        amt = float(d["amount"])
        self.cash += amt
        self.deposits += amt
        self.capital_flows.append((ev["ts"], amt))

    def _on_withdrawal(self, ev, d):
        amt = float(d["amount"])
        if amt > self.cash + 1e-6:
            self._warn(ev, "withdrawal exceeds cash")
            return False
        self.cash -= amt
        self.deposits -= amt
        self.capital_flows.append((ev["ts"], -amt))

    def _on_order_placed(self, ev, d):
        oid = d["order_id"]
        if oid in self.orders:
            self._warn(ev, f"duplicate order id {oid}")
            return False
        if d.get("type") not in ORDER_TYPES or d.get("side") not in ("BUY", "SELL") or int(d.get("qty", 0)) <= 0:
            self._warn(ev, "malformed order")
            return False
        fields = {k: d.get(k) for k in (
            "limit", "trigger", "trail_pct", "hwm", "session_date", "stop_loss", "stop_trail_pct",
            "target", "parent_id", "oco_group")}
        o = Order(id=oid, symbol=d["symbol"], side=d["side"], qty=int(d["qty"]), type=d["type"],
                  placed_at=ev["ts"], validity=d.get("validity", "DAY"), reason=d.get("reason", ""),
                  tag=d.get("tag", ""), actor=ev["actor"], **fields)
        self.orders[oid] = o
        if o.parent_id and o.parent_id in self.orders:
            self.orders[o.parent_id].children_placed = True

    def _get_open(self, ev, d) -> Order | None:
        o = self.orders.get(d.get("order_id"))
        if o is None:
            self._warn(ev, "unknown order")
            return None
        if not o.is_open:
            self._warn(ev, f"order {o.id} is {o.status}")
            return None
        return o

    def _on_order_modified(self, ev, d):
        o = self._get_open(ev, d)
        if o is None:
            return False
        changes = d.get("changes", {})
        bad = set(changes) - MODIFIABLE
        if bad:
            self._warn(ev, f"cannot modify {bad}")
            return False
        if "qty" in changes and int(changes["qty"]) < o.filled_qty:
            self._warn(ev, "qty below filled qty")
            return False
        for k, v in changes.items():
            setattr(o, k, int(v) if k == "qty" else v)
        if o.remaining == 0:
            o.status, o.closed_at = "FILLED", ev["ts"]

    def _on_order_triggered(self, ev, d):
        o = self._get_open(ev, d)
        if o is None:
            return False
        o.triggered = True

    def _close(self, ev, d, status):
        o = self._get_open(ev, d)
        if o is None:
            return False
        o.status, o.status_reason, o.closed_at = status, d.get("reason", ""), ev["ts"]

    def _on_order_cancelled(self, ev, d):
        return self._close(ev, d, "CANCELLED")

    def _on_order_rejected(self, ev, d):
        return self._close(ev, d, "REJECTED")

    def _on_order_expired(self, ev, d):
        return self._close(ev, d, "EXPIRED")

    def _on_fill(self, ev, d):
        o = self._get_open(ev, d)
        if o is None:
            return False
        qty, price = int(d["qty"]), float(d["price"])
        costs = d.get("costs", {})
        total_cost = float(costs.get("total", 0.0))
        if qty <= 0 or qty > o.remaining:
            self._warn(ev, f"fill qty {qty} invalid (remaining {o.remaining})")
            return False
        bar_ts = d.get("bar_ts")
        if bar_ts and o.last_bar_ts and parse_ts(bar_ts) <= parse_ts(o.last_bar_ts):
            # two watcher runs overlapped and both filled the same bar: keep only the first
            self._warn(ev, f"duplicate fill for bar {bar_ts} ignored")
            return False
        sym = o.symbol
        if o.side == "BUY":
            need = qty * price + total_cost
            if need > self.cash + 0.01:
                self._warn(ev, f"insufficient cash {self.cash:.2f} < {need:.2f}")
                return False
            self.cash -= need
            self.lots.setdefault(sym, []).append(
                Lot(qty=qty, cost=need / qty, price=price, date=ev["ts"], fill_id=ev["id"]))
        else:
            held = self.position_qty(sym)
            if qty > held:
                self._warn(ev, f"sell {qty} > held {held}")
                return False
            proceeds_total = qty * price - total_cost
            self.cash += proceeds_total
            net_per_share = proceeds_total / qty
            remaining = qty
            lots = self.lots[sym]
            sell_dt = parse_ts(ev["ts"])
            while remaining > 0:
                lot = lots[0]
                take = min(lot.qty, remaining)
                days = (sell_dt.date() - parse_ts(lot.date).date()).days
                self.realized.append(Realized(
                    symbol=sym, qty=take, buy_date=lot.date, sell_date=ev["ts"], cost=lot.cost,
                    proceeds=net_per_share, gain=(net_per_share - lot.cost) * take, holding_days=days,
                    term="LTCG" if days > self.ltcg_days else "STCG", exit_order_type=o.type))
                lot.qty -= take
                remaining -= take
                if lot.qty == 0:
                    lots.pop(0)
            if costs.get("dp", 0):
                self.dp_days.add((sym, sell_dt.date().isoformat()))
        self.costs_paid += total_cost
        prev = o.filled_qty
        o.filled_qty += qty
        o.avg_fill_price = (o.avg_fill_price * prev + price * qty) / o.filled_qty
        o.last_bar_ts = d.get("bar_ts", ev["ts"])
        if o.remaining == 0:
            o.status, o.closed_at = "FILLED", ev["ts"]
        self.fills.append({"id": ev["id"], "ts": ev["ts"], "order_id": o.id, "symbol": sym,
                           "side": o.side, "qty": qty, "price": price, "costs": total_cost,
                           "order_type": o.type, "tag": o.tag, "reason": o.reason})

    def _on_corporate_action(self, ev, d):
        sym, kind = d["symbol"], d["kind"]
        if kind in ("SPLIT", "BONUS"):
            ratio = float(d["ratio"])  # new shares per old share, e.g. 5 for a 1→5 split, 2 for 1:1 bonus
            if ratio <= 0:
                return False
            for lot in self.lots.get(sym, []):
                new_qty = math.floor(lot.qty * ratio + 1e-9)
                lot.cost = lot.cost * lot.qty / new_qty if new_qty else lot.cost
                lot.price = lot.price / ratio
                lot.qty = new_qty
        elif kind == "DIVIDEND":
            amt = float(d["amount"])  # total cash credited, computed by the engine at ex-date
            self.cash += amt
            self.dividends += amt
        else:
            self._warn(ev, f"unknown corporate action {kind}")
            return False

    def _on_trading_paused(self, ev, d):
        self.paused, self.pause_reason = True, d.get("reason", "")

    def _on_trading_resumed(self, ev, d):
        self.paused, self.pause_reason = False, ""

    def _on_note(self, ev, d):
        return True


def replay(events: list[dict], until: datetime | None = None, ltcg_days: int = 365) -> State:
    st = State(ltcg_days=ltcg_days)
    for ev in events:
        if until is not None and parse_ts(ev["ts"]) >= until:
            break
        st.apply(ev)
    return st
