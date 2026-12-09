"""Gathers the market facts the risk gate and research tools need (last price, liquidity)."""
from __future__ import annotations

from datetime import timedelta

from .clock import now_ist
from .data.base import MarketData
from .indicators import avg_traded_value_cr


def last_prices(provider: MarketData, symbols: list[str], minutes: int = 5) -> dict[str, float]:
    """Latest traded price: most recent intraday bar close (falls back to daily close)."""
    out: dict[str, float] = {}
    if not symbols:
        return out
    try:
        bars = provider.intraday_bars(symbols, (now_ist() - timedelta(days=4)).date(), minutes)
        for s, bl in bars.items():
            if bl:
                out[s] = bl[-1].close
    except Exception:
        pass
    missing = [s for s in symbols if s not in out]
    if missing:
        hist = provider.daily_history(missing, period="1mo")
        for s, df in hist.items():
            if not df.empty:
                out[s] = float(df["Close"].dropna().iloc[-1])
    return out


def liquidity(provider: MarketData, symbol: str) -> float | None:
    hist = provider.daily_history([symbol], period="2y").get(symbol)
    if hist is None or hist.empty:
        return None
    return avg_traded_value_cr(hist)
