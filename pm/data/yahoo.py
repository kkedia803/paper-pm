"""Yahoo Finance provider (free, no login). NSE symbols map to '<SYMBOL>.NS'; indices keep their
'^' code (e.g. ^NSEI = Nifty 50). Intraday 5-minute bars are available for the last ~60 days."""
from __future__ import annotations

import atexit
import logging
import pickle
import shutil
import tempfile
import time as _time
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

from ..clock import IST
from .base import Bar, MarketData

log = logging.getLogger(__name__)


_ISOLATED = False


def isolate_yfinance_cache() -> None:
    """Give this process a private yfinance cache directory.

    yfinance keeps its timezone/cookie cache in SQLite under ~/.cache. Concurrent runs (a scheduled PM session
    next to the watcher, or parallel threads) intermittently hit "database is locked". A per-process directory
    removes the cross-process contention; it is deleted at exit.
    """
    global _ISOLATED
    if _ISOLATED:
        return
    import yfinance as yf
    d = tempfile.mkdtemp(prefix="pm-yf-")
    atexit.register(shutil.rmtree, d, ignore_errors=True)
    yf.set_tz_cache_location(d)
    _ISOLATED = True


def retry_locked(fn, tries: int = 4, base_delay: float = 1.0):
    """Run fn(); retry on SQLite 'database is locked' style errors with growing backoff."""
    for attempt in range(tries):
        try:
            return fn()
        except Exception as exc:                                   # noqa: BLE001
            if "locked" not in str(exc).lower() or attempt == tries - 1:
                raise
            _time.sleep(base_delay * (attempt + 1))


def ysym(symbol: str) -> str:
    return symbol if symbol.startswith("^") or "." in symbol else f"{symbol}.NS"


def _split_download(df: pd.DataFrame, tickers: list[str]) -> dict[str, pd.DataFrame]:
    out: dict[str, pd.DataFrame] = {}
    if df is None or df.empty:
        return out
    if isinstance(df.columns, pd.MultiIndex):
        lvl0 = set(df.columns.get_level_values(0))
        for t in tickers:
            if t in lvl0:
                sub = df[t].dropna(how="all")
                if not sub.empty:
                    out[t] = sub
    elif len(tickers) == 1:
        out[tickers[0]] = df.dropna(how="all")
    return out


class YahooData(MarketData):
    def __init__(self, cache_dir: Path | None = None, retries: int = 3):
        import yfinance  # noqa: F401  (fail early with a clear error if missing)
        isolate_yfinance_cache()
        self.cache_dir = cache_dir
        self.retries = retries

    def _download(self, tickers: list[str], **kw) -> pd.DataFrame:
        import yfinance as yf
        last_exc = None
        for attempt in range(self.retries):
            try:
                # Parallel threads share one SQLite cache; only use them for big batches.
                return retry_locked(lambda: yf.download(tickers, group_by="ticker", auto_adjust=False, progress=False,
                                                        threads=len(tickers) > 25, **kw))
            except Exception as exc:  # rate limits / transient network
                last_exc = exc
                _time.sleep(2 ** attempt * 2)
        raise RuntimeError(f"yahoo download failed: {last_exc}")

    def intraday_bars(self, symbols: list[str], start: date, minutes: int = 5) -> dict[str, list[Bar]]:
        if not symbols:
            return {}
        tick = [ysym(s) for s in symbols]
        start = max(start, date.today() - timedelta(days=55))
        df = self._download(tick, start=start.isoformat(),
                            end=(date.today() + timedelta(days=1)).isoformat(), interval=f"{minutes}m")
        frames = _split_download(df, tick)
        out: dict[str, list[Bar]] = {}
        for sym, t in zip(symbols, tick):
            f = frames.get(t)
            if f is None:
                continue
            bars = []
            for ts, r in f.iterrows():
                if pd.isna(r.get("Open")) or pd.isna(r.get("Close")):
                    continue
                ts = ts.to_pydatetime()
                ts = ts.replace(tzinfo=IST) if ts.tzinfo is None else ts.astimezone(IST)
                bars.append(Bar(ts, float(r["Open"]), float(r["High"]), float(r["Low"]), float(r["Close"]),
                                float(r.get("Volume", 0) or 0)))
            out[sym] = bars
        return out

    def daily_history(self, symbols: list[str], period: str = "2y", use_cache: bool = True) -> dict[str, pd.DataFrame]:
        if not symbols:
            return {}
        out: dict[str, pd.DataFrame] = {}
        todo = list(symbols)
        key = date.today().isoformat()
        cache = bool(self.cache_dir) and use_cache
        if cache:
            cdir = self.cache_dir / "daily" / key / period
            cdir.mkdir(parents=True, exist_ok=True)
            for s in list(todo):
                f = cdir / f"{s.replace('^', '_')}.pkl"
                if f.exists():
                    out[s] = pickle.loads(f.read_bytes())
                    todo.remove(s)
        for i in range(0, len(todo), 100):
            chunk = todo[i:i + 100]
            tick = [ysym(s) for s in chunk]
            df = self._download(tick, period=period, interval="1d", actions=True)
            frames = _split_download(df, tick)
            for s, t in zip(chunk, tick):
                f = frames.get(t)
                if f is None:
                    continue
                f = f.copy()
                f.index = pd.to_datetime(f.index).tz_localize(None).normalize()
                out[s] = f
                if cache:
                    (cdir / f"{s.replace('^', '_')}.pkl").write_bytes(pickle.dumps(f))
        return out

    def fundamentals(self, symbol: str) -> dict:
        import yfinance as yf
        try:
            info = retry_locked(lambda: yf.Ticker(ysym(symbol)).info) or {}
        except Exception as exc:
            log.warning("fundamentals failed for %s: %s", symbol, exc)
            return {}
        keys = ["longName", "sector", "industry", "marketCap", "trailingPE", "forwardPE", "priceToBook",
                "returnOnEquity", "returnOnAssets", "debtToEquity", "profitMargins", "operatingMargins",
                "revenueGrowth", "earningsGrowth", "dividendYield", "beta", "fiftyTwoWeekHigh",
                "fiftyTwoWeekLow", "heldPercentInsiders", "heldPercentInstitutions", "bookValue",
                "trailingEps", "freeCashflow", "totalDebt", "totalCash"]
        return {k: info.get(k) for k in keys if info.get(k) is not None}

    def official_closes(self, d: date) -> dict[str, float]:
        from .nse import bhavcopy_closes
        return bhavcopy_closes(d)
