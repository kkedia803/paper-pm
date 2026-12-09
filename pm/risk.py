"""Pre-trade risk gate. Every order passes through `check_order` before it is accepted (CLI) and
again when an agent branch is merged (ingest). Errors block the order; warnings are reported.

The PM agent cannot bypass this: there is no override flag. Limits change only by editing
config/policy.yaml in a human-reviewed commit.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .clock import parse_ts
from .costs import estimate_buy_cost_rate
from .data.universe import Instrument
from .state import State

STOP_EXIT_TYPES = {"SLM", "SL", "TRAIL"}


@dataclass
class RiskResult:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    metrics: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.errors


def validate_shape(req: dict) -> list[str]:
    errs = []
    t, side = req.get("type"), req.get("side")
    if side not in ("BUY", "SELL"):
        errs.append(f"side must be BUY or SELL, got {side}")
    try:
        if int(req.get("qty", 0)) <= 0:
            errs.append("qty must be a positive integer")
    except (TypeError, ValueError):
        errs.append("qty must be a positive integer")
    if t not in ("MARKET", "LIMIT", "SL", "SLM", "TRAIL"):
        errs.append(f"unknown order type {t}")
    if t in ("LIMIT", "SL") and not req.get("limit"):
        errs.append(f"{t} order needs a limit price")
    if t in ("SL", "SLM") and not req.get("trigger"):
        errs.append(f"{t} order needs a trigger price")
    if t == "TRAIL":
        if side != "SELL":
            errs.append("TRAIL orders are sell-only (protective)")
        if not req.get("trail_pct") or not (0 < float(req["trail_pct"]) < 50):
            errs.append("TRAIL order needs 0 < trail_pct < 50")
    if req.get("validity", "DAY") not in ("DAY", "GTC"):
        errs.append("validity must be DAY or GTC")
    if req.get("stop_loss") and req.get("stop_trail_pct"):
        errs.append("use either stop_loss or stop_trail_pct, not both")
    return errs


def portfolio_values(state: State, prices: dict[str, float]) -> tuple[float, dict[str, float]]:
    values = {}
    for sym, p in state.positions().items():
        values[sym] = p["qty"] * (prices.get(sym) or p["avg_cost"])
    return state.cash + sum(values.values()), values


def check_order(state: State, req: dict, *, price: float | None, prices: dict[str, float],
                universe: dict[str, Instrument], settings: dict, policy: dict, now: datetime,
                peak_nav: float | None = None, adv_cr: float | None = None) -> RiskResult:
    res = RiskResult(errors=validate_shape(req))
    if res.errors:
        return res
    risk, inst_cfg = policy["risk"], policy["instruments"]
    sym, side, qty = req["symbol"].upper(), req["side"], int(req["qty"])
    nav, values = portfolio_values(state, prices)
    res.metrics["nav"] = round(nav, 2)

    # Order-rate limits (agent orders only; engine children don't count).
    pm_orders = [o for o in state.orders.values() if o.actor in ("pm", "user")]
    today = now.date()
    n_today = sum(1 for o in pm_orders if parse_ts(o.placed_at).date() == today)
    if n_today >= risk["max_orders_per_day"]:
        res.errors.append(f"max_orders_per_day {risk['max_orders_per_day']} reached")

    if side == "SELL":
        held = state.position_qty(sym)
        if inst_cfg.get("short_selling") is not True and qty > held:
            res.errors.append(f"cannot sell {qty} {sym}: only {held} held (no short selling)")
        return res

    # ------------------------------------------------------------------ BUY checks
    if settings["trading"].get("paused"):
        res.errors.append("trading paused by human kill switch (settings.trading.paused)")
    if state.paused:
        res.errors.append(f"trading paused: {state.pause_reason}")
    inst = universe.get(sym)
    if inst is None:
        res.errors.append(f"{sym} is not in the tradable universe")
    elif inst.is_etf and not inst_cfg.get("etfs", True):
        res.errors.append("ETFs are not allowed by policy")
    elif not inst.is_etf and not inst_cfg.get("stocks", True):
        res.errors.append("individual stocks are not allowed by policy")
    if sym in {s.upper() for s in inst_cfg.get("blacklist", [])}:
        res.errors.append(f"{sym} is blacklisted")
    is_etf = bool(inst and inst.is_etf)

    px = req.get("limit") if req["type"] in ("LIMIT", "SL") else price
    if req["type"] == "SLM":
        px = req.get("trigger")
    if not px:
        res.errors.append(f"no price available for {sym}; cannot risk-check")
        return res
    px = float(px)
    if price and req["type"] == "LIMIT" and float(req["limit"]) > price * 1.05:
        res.warnings.append(f"limit {req['limit']} is >5% above last price {price:.2f} (acts like a market order)")
    if px < inst_cfg.get("min_price", 0):
        res.errors.append(f"price {px:.2f} below min_price {inst_cfg['min_price']}")

    cost_rate = estimate_buy_cost_rate(settings["costs"])
    value = qty * px
    res.metrics.update(order_value=round(value, 2), order_pct=round(100 * value / nav, 2) if nav else None)
    if nav <= 0:
        res.errors.append("portfolio has no value — open the account first (pm init)")
        return res
    if 100 * value / nav > risk["max_order_value_pct"]:
        res.errors.append(f"order {100 * value / nav:.1f}% of NAV > max_order_value_pct {risk['max_order_value_pct']}")

    max_pos = risk["max_etf_position_pct"] if is_etf else risk["max_position_pct"]
    pending_same = sum(o.remaining * (o.limit or prices.get(sym) or px)
                       for o in state.open_orders(sym) if o.side == "BUY")
    new_weight = 100 * (values.get(sym, 0) + pending_same + value) / nav
    res.metrics["position_weight_after_pct"] = round(new_weight, 2)
    if new_weight > max_pos:
        res.errors.append(f"{sym} weight after order {new_weight:.1f}% > limit {max_pos}%")

    if inst and not is_etf:
        sector_val = sum(v for s, v in values.items() if universe.get(s) and universe[s].sector == inst.sector)
        sector_w = 100 * (sector_val + value) / nav
        res.metrics["sector_weight_after_pct"] = round(sector_w, 2)
        if sector_w > risk["max_sector_pct"]:
            res.errors.append(f"sector '{inst.sector}' weight after order {sector_w:.1f}% > {risk['max_sector_pct']}%")

    pending_buys = sum(o.remaining * (o.limit or o.trigger or prices.get(o.symbol) or 0)
                       for o in state.open_orders() if o.side == "BUY")
    cash_after = state.cash - pending_buys - value * (1 + cost_rate)
    res.metrics["cash_after"] = round(cash_after, 2)
    if cash_after < nav * risk["min_cash_pct"] / 100:
        res.errors.append(f"cash after order ₹{cash_after:.2f} below floor {risk['min_cash_pct']}% of NAV "
                          f"(₹{nav * risk['min_cash_pct'] / 100:.2f}); open buy orders reserve ₹{pending_buys:.2f}")

    # Protective stop requirement and per-trade risk budget.
    need_stop = risk["require_stop_loss"] and (not is_etf or risk.get("stop_required_for_etfs"))
    stop = req.get("stop_loss")
    trail = req.get("stop_trail_pct")
    if need_stop and not stop and not trail:
        res.errors.append("policy requires a protective stop: pass --stop-loss or --stop-trail-pct")
    per_share_risk = None
    if stop:
        stop = float(stop)
        if stop >= px:
            res.errors.append(f"stop_loss {stop} must be below entry {px:.2f}")
        else:
            per_share_risk = px - stop
    elif trail:
        per_share_risk = px * float(trail) / 100
    if per_share_risk:
        r_pct = 100 * per_share_risk * qty / nav
        res.metrics["risk_pct_nav"] = round(r_pct, 3)
        if r_pct > risk["max_risk_per_trade_pct"]:
            res.errors.append(f"trade risks {r_pct:.2f}% of NAV > max_risk_per_trade_pct {risk['max_risk_per_trade_pct']}")
    if req.get("target") and float(req["target"]) <= px:
        res.errors.append(f"target {req['target']} must be above entry {px:.2f}")

    held_syms = set(state.positions())
    pending_syms = {o.symbol for o in state.open_orders() if o.side == "BUY"}
    if sym not in held_syms | pending_syms and len(held_syms | pending_syms) >= risk["max_positions"]:
        res.errors.append(f"max_positions {risk['max_positions']} reached")

    week_ago = now - timedelta(days=7)
    buys_week = sum(1 for o in pm_orders if o.side == "BUY" and parse_ts(o.placed_at) >= week_ago)
    if buys_week >= risk["max_buys_per_week"]:
        res.errors.append(f"max_buys_per_week {risk['max_buys_per_week']} reached (anti-churn)")

    cd = risk.get("cooldown_days_after_stopout", 0)
    if cd:
        recent_stop = [r for r in state.realized if r.symbol == sym and r.exit_order_type in STOP_EXIT_TYPES
                       and now - parse_ts(r.sell_date) < timedelta(days=cd)]
        if recent_stop:
            res.errors.append(f"{sym} was stopped out on {recent_stop[-1].sell_date[:10]}; cooldown {cd} days")

    if peak_nav:
        dd = 100 * (1 - nav / peak_nav)
        res.metrics["drawdown_pct"] = round(-dd, 2)
        if dd >= risk["drawdown_brake_pct"]:
            res.errors.append(f"drawdown {dd:.1f}% ≥ drawdown_brake_pct {risk['drawdown_brake_pct']}: no new buys")

    min_adv = inst_cfg.get("min_avg_traded_value_cr", 0)
    if adv_cr is None:
        res.warnings.append("liquidity not checked (no daily data)")
    else:
        res.metrics["avg_traded_value_cr"] = round(adv_cr, 2)
        if adv_cr < min_adv:
            res.errors.append(f"avg traded value ₹{adv_cr:.2f} cr < min ₹{min_adv} cr (illiquid)")
    return res
