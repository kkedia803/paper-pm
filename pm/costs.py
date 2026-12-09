"""Transaction cost model for Indian equity delivery trades on NSE.

All rates are configurable in config/settings.yaml (costs:). The breakdown is stored inside
each FILL event, so historical P&L never changes if rates are later updated.
"""
from __future__ import annotations


def trade_costs(side: str, qty: int, price: float, cfg: dict, dp_applicable: bool = False) -> dict:
    side = side.upper()
    turnover = qty * price
    b = cfg.get("brokerage", {})
    brokerage = turnover * b.get("pct", 0.0) / 100
    if b.get("pct", 0.0) and b.get("cap"):
        brokerage = min(brokerage, b["cap"])
    brokerage += b.get("flat", 0.0)

    stt = turnover * cfg.get("stt_pct", 0.1) / 100
    exchange = turnover * cfg.get("exchange_txn_pct", 0.00297) / 100
    sebi = turnover * cfg.get("sebi_fee_per_crore", 10) / 1e7
    stamp = turnover * cfg.get("stamp_duty_buy_pct", 0.015) / 100 if side == "BUY" else 0.0
    gst = (brokerage + exchange + sebi) * cfg.get("gst_pct", 18) / 100
    dp = cfg.get("dp_charge_per_scrip_day", 15.34) if (side == "SELL" and dp_applicable) else 0.0

    parts = {
        "brokerage": brokerage,
        "stt": stt,
        "exchange": exchange,
        "sebi": sebi,
        "stamp": stamp,
        "gst": gst,
        "dp": dp,
    }
    parts = {k: round(v, 4) for k, v in parts.items()}
    parts["total"] = round(sum(parts.values()), 4)
    parts["turnover"] = round(turnover, 4)
    return parts


def estimate_buy_cost_rate(cfg: dict) -> float:
    """Approximate costs as a fraction of turnover for a buy (for affordability checks)."""
    c = trade_costs("BUY", 1, 10000.0, cfg)
    return c["total"] / 10000.0
