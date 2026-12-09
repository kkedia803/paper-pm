"""Paper broker: orders go into the event log; the watcher's matching engine fills them against
real market data."""
from __future__ import annotations

import copy
from datetime import datetime

from ..clock import iso, now_ist, order_session_date
from ..config import Ctx
from ..data.base import MarketData
from ..data.universe import load_universe
from ..events import EventStore, make_event, new_id
from ..marketctx import last_prices, liquidity
from ..portfolio import read_nav
from ..risk import RiskResult, check_order, validate_shape
from ..state import replay
from .base import Broker

ORDER_FIELDS = ("symbol", "side", "qty", "type", "limit", "trigger", "trail_pct", "validity",
                "stop_loss", "stop_trail_pct", "target", "reason", "tag")


class PaperBroker(Broker):
    def __init__(self, ctx: Ctx, provider: MarketData | None = None, now: datetime | None = None):
        self.ctx = ctx
        self.provider = provider
        self.now = now
        self.store = EventStore(ctx.paths.events)

    # ------------------------------------------------------------- helpers
    def _now(self) -> datetime:
        return self.now or now_ist()

    def _state(self):
        return replay(self.store.load(), ltcg_days=self.ctx.settings["tax"]["ltcg_holding_days"])

    def _universe(self):
        return load_universe(self.ctx.paths.universe, self.ctx.policy["instruments"]["universe_files"])

    def _peak(self, state) -> float | None:
        rows = read_nav(self.ctx.paths.nav)
        vals = [r["nav"] for r in rows] + ([state.deposits] if state.deposits else [])
        return max(vals) if vals else None

    def _prices(self, state, extra: list[str]) -> dict[str, float]:
        if self.provider is None:
            return {}
        syms = sorted(set(state.positions()) | {o.symbol for o in state.open_orders()} | set(extra))
        return last_prices(self.provider, syms, self.ctx.settings["data"]["bar_minutes"])

    def _check(self, state, req, prices) -> RiskResult:
        sym = req["symbol"]
        adv = None
        if self.provider is not None and req["side"] == "BUY":
            try:
                adv = liquidity(self.provider, sym)
            except Exception:
                adv = None
        return check_order(state, req, price=prices.get(sym), prices=prices, universe=self._universe(),
                           settings=self.ctx.settings, policy=self.ctx.policy, now=self._now(),
                           peak_nav=self._peak(state), adv_cr=adv)

    # ------------------------------------------------------------- API
    def place(self, req: dict, *, actor: str = "pm", dry_run: bool = False):
        req = {k: v for k, v in req.items() if k in ORDER_FIELDS and v is not None}
        req["symbol"] = req["symbol"].upper()
        req["side"] = req["side"].upper()
        req["type"] = req.get("type", "MARKET").upper()
        req["validity"] = req.get("validity", "DAY").upper()
        state = self._state()
        prices = self._prices(state, [req["symbol"]])
        res = self._check(state, req, prices)
        if not res.ok or dry_run:
            return None, res
        now = self._now()
        oid = new_id("O", now)
        data = {"order_id": oid, **req, "qty": int(req["qty"])}
        if req["type"] == "TRAIL":
            ref = prices.get(req["symbol"])
            if not ref:
                res.errors.append("no price to anchor trailing stop")
                return None, res
            data["hwm"] = ref
            data["trigger"] = round(ref * (1 - float(req["trail_pct"]) / 100), 2)
        if req["validity"] == "DAY":
            data["session_date"] = order_session_date(now, self.ctx.settings["market"]["holidays"]).isoformat()
        data["ref_price"] = prices.get(req["symbol"])
        self.store.append([make_event("ORDER_PLACED", actor, data, ts=now)])
        return oid, res

    def modify(self, order_id: str, changes: dict, reason: str, *, actor: str = "pm") -> RiskResult:
        state = self._state()
        res = RiskResult()
        o = state.orders.get(order_id)
        if o is None or not o.is_open:
            res.errors.append(f"order {order_id} not found or not open")
            return res
        changes = {k: v for k, v in changes.items() if v is not None}
        allowed = {"qty", "limit", "trigger", "trail_pct", "validity"}
        if set(changes) - allowed:
            res.errors.append(f"can only modify {sorted(allowed)}")
            return res
        risk = self.ctx.policy["risk"]
        if o.side == "SELL" and o.type in ("SLM", "SL", "TRAIL") and not risk.get("allow_stop_widening", False):
            if "trigger" in changes and float(changes["trigger"]) < (o.trigger or 0):
                res.errors.append(f"policy forbids widening a stop ({o.trigger} → {changes['trigger']}); stops only move up")
            if "trail_pct" in changes and float(changes["trail_pct"]) > (o.trail_pct or 0):
                res.errors.append("policy forbids widening a trailing stop")
            if "qty" in changes and int(changes["qty"]) < o.qty and o.symbol in state.positions():
                res.warnings.append("stop now covers less than the order's previous quantity")
        if o.side == "BUY":
            req = {f: getattr(o, f) for f in ("symbol", "side", "qty", "type", "limit", "trigger", "trail_pct",
                                              "validity", "stop_loss", "stop_trail_pct", "target")}
            req.update(changes)
            if "qty" in changes:
                req["qty"] = int(changes["qty"]) - o.filled_qty
            errs = validate_shape(req)
            if errs:
                res.errors.extend(errs)
            else:
                trial = copy.deepcopy(state)
                trial.orders[order_id].status = "CANCELLED"
                trial.orders[order_id].actor = "engine"  # don't count it against order-rate limits
                prices = self._prices(trial, [o.symbol])
                r2 = self._check(trial, req, prices)
                res.errors.extend(e for e in r2.errors if not e.startswith("max_orders_per_day")
                                  and not e.startswith("max_buys_per_week"))
                res.warnings.extend(r2.warnings)
        if res.errors:
            return res
        if "qty" in changes:
            changes["qty"] = int(changes["qty"])
        for k in ("limit", "trigger", "trail_pct"):
            if k in changes:
                changes[k] = float(changes[k])
        if "validity" in changes:
            changes["validity"] = changes["validity"].upper()
        self.store.append([make_event("ORDER_MODIFIED", actor, {"order_id": order_id, "changes": changes,
                                                                "reason": reason}, ts=self._now())])
        return res

    def cancel(self, order_id: str, reason: str, *, actor: str = "pm") -> RiskResult:
        state = self._state()
        res = RiskResult()
        o = state.orders.get(order_id)
        if o is None or not o.is_open:
            res.errors.append(f"order {order_id} not found or not open")
            return res
        risk = self.ctx.policy["risk"]
        uni = self._universe()
        is_etf = bool(uni.get(o.symbol) and uni[o.symbol].is_etf)
        need_stop = risk["require_stop_loss"] and (not is_etf or risk.get("stop_required_for_etfs"))
        if need_stop and o.side == "SELL" and o.type in ("SLM", "SL", "TRAIL"):
            held = state.position_qty(o.symbol)
            other_cover = sum(x.remaining for x in state.protective_stops(o.symbol) if x.id != o.id)
            exiting = sum(x.remaining for x in state.open_orders(o.symbol)
                          if x.side == "SELL" and x.type in ("MARKET", "LIMIT") and not x.oco_group)
            if held > 0 and other_cover + exiting < held:
                res.errors.append(f"cancelling {order_id} would leave {o.symbol} without a protective stop; "
                                  "place a replacement stop or an exit order first (or modify this one)")
                return res
        self.store.append([make_event("ORDER_CANCELLED", actor, {"order_id": order_id, "reason": reason},
                                      ts=self._now())])
        return res

    def sync(self, now: datetime) -> list[dict]:
        from ..watcher import run_watch
        return run_watch(self.ctx, now=now, provider=self.provider, notify=False, commit=False)["events"]
