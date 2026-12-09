"""Technical / statistical indicators on daily price series (pandas)."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

TRADING_DAYS = 252


def sma(s: pd.Series, n: int) -> pd.Series:
    return s.rolling(n, min_periods=n).mean()


def ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False, min_periods=n).mean()


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    rs = up / dn.replace(0, np.nan)
    return 100 - 100 / (1 + rs)


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    h, l, c = df["High"], df["Low"], df["Close"]
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def total_return(close: pd.Series, days: int, skip: int = 0) -> float | None:
    """Return over `days` trading days, optionally skipping the most recent `skip` days
    (12-1 momentum = total_return(close, 252, 21))."""
    c = close.dropna()
    if len(c) < days + 1:
        return None
    end = c.iloc[-1 - skip]
    start = c.iloc[-1 - days]
    return float(end / start - 1)


def ann_vol(close: pd.Series, days: int = 60) -> float | None:
    r = close.dropna().pct_change().dropna().tail(days)
    if len(r) < max(10, days // 2):
        return None
    return float(r.std() * math.sqrt(TRADING_DAYS))


def max_drawdown(series: pd.Series) -> float:
    s = series.dropna()
    if s.empty:
        return 0.0
    peak = s.cummax()
    return float((s / peak - 1).min())


def beta(asset: pd.Series, bench: pd.Series, days: int = 252) -> float | None:
    df = pd.concat([asset.pct_change(), bench.pct_change()], axis=1, join="inner").dropna().tail(days)
    if len(df) < 60:
        return None
    cov = np.cov(df.iloc[:, 0], df.iloc[:, 1])
    return float(cov[0, 1] / cov[1, 1]) if cov[1, 1] else None


def avg_traded_value_cr(df: pd.DataFrame, days: int = 20) -> float | None:
    t = (df["Close"] * df["Volume"]).dropna().tail(days)
    if t.empty:
        return None
    return float(t.mean() / 1e7)


def zscore(s: pd.Series) -> pd.Series:
    sd = s.std()
    return (s - s.mean()) / sd if sd and not math.isnan(sd) else s * 0
