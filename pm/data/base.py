"""Market-data provider interface. Any data source (Yahoo, Kite, Upstox, Angel One...) only has
to implement these methods to plug into the watcher, EOD job and research tools."""
from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date, datetime
from typing import NamedTuple

import pandas as pd


class Bar(NamedTuple):
    ts: datetime      # bar START time, tz-aware IST
    open: float
    high: float
    low: float
    close: float
    volume: float


class MarketData(ABC):
    @abstractmethod
    def intraday_bars(self, symbols: list[str], start: date, minutes: int = 5) -> dict[str, list[Bar]]:
        """Intraday OHLCV bars from `start` (inclusive) until now, oldest first."""

    @abstractmethod
    def daily_history(self, symbols: list[str], period: str = "2y", use_cache: bool = True) -> dict[str, pd.DataFrame]:
        """Daily OHLCV (unadjusted) with 'Dividends' and 'Stock Splits' columns, indexed by date."""

    def official_closes(self, d: date) -> dict[str, float]:
        """Exchange closing prices for date `d` (empty if unavailable)."""
        return {}

    def fundamentals(self, symbol: str) -> dict:
        return {}

    def calendar(self, symbol: str) -> dict:
        """Upcoming events: {'earnings_date': 'YYYY-MM-DD'|None, 'ex_dividend': 'YYYY-MM-DD'|None}."""
        return {}
