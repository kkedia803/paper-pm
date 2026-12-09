"""Position sizing: the smallest of risk-based, weight-based and cash-based quantities."""
from __future__ import annotations

import math


def size_position(nav: float, cash: float, entry: float, stop: float | None, *, risk_pct: float,
                  max_pos_pct: float, min_cash_pct: float, cost_rate: float, existing_value: float = 0.0,
                  pending_buys: float = 0.0) -> dict:
    if entry <= 0 or nav <= 0:
        return {"qty": 0, "binding": "invalid input"}
    candidates = {}
    if stop is not None and stop < entry:
        per_share_risk = entry - stop
        candidates["risk"] = math.floor(nav * risk_pct / 100 / per_share_risk)
    room = nav * max_pos_pct / 100 - existing_value
    candidates["weight"] = math.floor(max(room, 0) / entry)
    spendable = cash - pending_buys - nav * min_cash_pct / 100
    candidates["cash"] = math.floor(max(spendable, 0) / (entry * (1 + cost_rate)))
    binding = min(candidates, key=candidates.get)
    qty = max(candidates[binding], 0)
    out = {
        "qty": qty,
        "binding": binding,
        "by_risk": candidates.get("risk"),
        "by_weight": candidates["weight"],
        "by_cash": candidates["cash"],
        "value": round(qty * entry, 2),
        "weight_pct": round(100 * qty * entry / nav, 2),
    }
    if stop is not None and stop < entry:
        out["risk_amount"] = round(qty * (entry - stop), 2)
        out["risk_pct_nav"] = round(100 * qty * (entry - stop) / nav, 3)
    return out
