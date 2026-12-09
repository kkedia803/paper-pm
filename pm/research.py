"""Quantitative research toolkit used by the PM before every decision.

* analyze(symbol) — trend, momentum, volatility, liquidity, ATR-based stop levels, fundamentals
* screen(universe) — cross-sectional momentum / trend / low-volatility factor ranking
* regime()        — market regime from Nifty trend, breadth and India VIX

These produce evidence, not decisions: the PM combines them with qualitative research (results,
news, management, valuation) and writes the reasoning to the journal.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from . import indicators as ind
from .data.base import MarketData
from .data.universe import Instrument, load_universe


def _r(x, n=2):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else round(float(x), n)


def metrics_for(df: pd.DataFrame, bench: pd.Series | None = None) -> dict:
    df = df.dropna(subset=["Close"])
    c = df["Close"]
    if len(c) < 30:
        return {"insufficient_history": True, "bars": len(c)}
    last = float(c.iloc[-1])
    yr = df.tail(252)
    out = {
        "last": _r(last),
        "date": str(df.index[-1].date()),
        "chg_1d_pct": _r(100 * (c.iloc[-1] / c.iloc[-2] - 1)),
        "ret_1m_pct": _r(100 * (ind.total_return(c, 21) or float("nan"))),
        "ret_3m_pct": _r(100 * (ind.total_return(c, 63) or float("nan"))),
        "ret_6m_pct": _r(100 * (ind.total_return(c, 126) or float("nan"))),
        "ret_12m_pct": _r(100 * (ind.total_return(c, 252) or float("nan"))),
        "mom_12_1_pct": _r(100 * (ind.total_return(c, 252, 21) or float("nan"))),
        "high_52w": _r(yr["High"].max()),
        "low_52w": _r(yr["Low"].min()),
        "sma20": _r(ind.sma(c, 20).iloc[-1]),
        "sma50": _r(ind.sma(c, 50).iloc[-1]),
        "sma200": _r(ind.sma(c, 200).iloc[-1]),
        "rsi14": _r(ind.rsi(c).iloc[-1], 1),
        "atr14": _r(ind.atr(df).iloc[-1]),
        "vol_60d_pct": _r(100 * (ind.ann_vol(c, 60) or float("nan"))),
        "max_dd_1y_pct": _r(100 * ind.max_drawdown(yr["Close"])),
        "avg_traded_value_cr": _r(ind.avg_traded_value_cr(df)),
        "swing_low_20d": _r(df["Low"].tail(20).min()),
    }
    out["dist_52w_high_pct"] = _r(100 * (last / out["high_52w"] - 1)) if out["high_52w"] else None
    out["atr_pct"] = _r(100 * out["atr14"] / last) if out["atr14"] else None
    out["above_sma200"] = bool(out["sma200"] and last > out["sma200"])
    out["golden_trend"] = bool(out["sma50"] and out["sma200"] and out["sma50"] > out["sma200"])
    if bench is not None:
        out["beta_1y"] = _r(ind.beta(c, bench))
        b6 = ind.total_return(bench.dropna(), 126)
        if b6 is not None and out["ret_6m_pct"] is not None:
            out["rel_strength_6m_pct"] = _r(out["ret_6m_pct"] - 100 * b6)
    if out["atr14"]:
        out["stop_levels"] = {f"{m}xATR": _r(last - m * out["atr14"]) for m in (2, 2.5, 3)}
        out["stop_levels"]["swing_low_20d"] = out["swing_low_20d"]
    return out


def analyze(provider: MarketData, symbol: str, universe: dict[str, Instrument], benchmark: str = "^NSEI",
            with_fundamentals: bool = True) -> dict:
    hist = provider.daily_history([symbol, benchmark], period="2y")
    df = hist.get(symbol)
    if df is None or df.empty:
        return {"symbol": symbol, "error": "no data"}
    bench = hist.get(benchmark)
    out = {"symbol": symbol}
    inst = universe.get(symbol)
    if inst:
        out.update(name=inst.name, sector=inst.sector, is_etf=inst.is_etf, in_universe=True)
    else:
        out["in_universe"] = False
    out.update(metrics_for(df, bench["Close"] if bench is not None else None))
    if with_fundamentals and not (inst and inst.is_etf):
        out["fundamentals"] = provider.fundamentals(symbol)
    return out


def screen(provider: MarketData, universe: dict[str, Instrument], symbols: list[str], policy: dict,
           benchmark: str = "^NSEI", top: int = 25) -> tuple[pd.DataFrame, dict]:
    hist = provider.daily_history(sorted(set(symbols) | {benchmark}), period="2y")
    bench = hist.get(benchmark)
    rows = []
    for s in symbols:
        df = hist.get(s)
        if df is None or len(df.dropna(subset=["Close"])) < 260:
            continue
        m = metrics_for(df, bench["Close"] if bench is not None else None)
        if m.get("insufficient_history"):
            continue
        inst = universe.get(s)
        rows.append({"symbol": s, "sector": inst.sector if inst else "", **{k: v for k, v in m.items()
                                                                            if not isinstance(v, dict)}})
    df = pd.DataFrame(rows)
    stats = {"universe": len(symbols), "with_data": len(df)}
    if df.empty:
        return df, stats
    stats["breadth_above_200dma_pct"] = round(100 * df["above_sma200"].mean(), 1)
    stats["breadth_golden_trend_pct"] = round(100 * df["golden_trend"].mean(), 1)
    inst_cfg = policy["instruments"]
    f = df[(df["avg_traded_value_cr"] >= inst_cfg.get("min_avg_traded_value_cr", 0)) &
           (df["last"] >= inst_cfg.get("min_price", 0))].copy()
    stats["after_liquidity_filter"] = len(f)
    for col in ("mom_12_1_pct", "ret_6m_pct", "ret_3m_pct", "vol_60d_pct"):
        f[col] = pd.to_numeric(f[col], errors="coerce")
    f = f.dropna(subset=["mom_12_1_pct", "ret_6m_pct", "vol_60d_pct"])
    f["score"] = (0.45 * ind.zscore(f["mom_12_1_pct"]) + 0.30 * ind.zscore(f["ret_6m_pct"])
                  + 0.10 * ind.zscore(f["ret_3m_pct"].fillna(0)) - 0.35 * ind.zscore(f["vol_60d_pct"]))
    f["trend_ok"] = f["above_sma200"] & f["golden_trend"]
    f = f.sort_values(["trend_ok", "score"], ascending=[False, False])
    cols = ["symbol", "sector", "last", "score", "trend_ok", "mom_12_1_pct", "ret_6m_pct", "ret_3m_pct",
            "vol_60d_pct", "dist_52w_high_pct", "rsi14", "atr_pct", "beta_1y", "avg_traded_value_cr"]
    out = f[[c for c in cols if c in f.columns]].head(top).reset_index(drop=True)
    out["score"] = out["score"].round(2)
    return out, stats


def regime(provider: MarketData, settings: dict) -> dict:
    d = settings["data"]
    syms = [d["benchmark"], d["benchmark_broad"], d["volatility_index"]]
    hist = provider.daily_history(syms, period="2y")
    out = {}
    for s in syms[:2]:
        df = hist.get(s)
        if df is not None and not df.empty:
            m = metrics_for(df)
            out[s] = {k: m.get(k) for k in ("last", "chg_1d_pct", "ret_1m_pct", "ret_3m_pct", "ret_12m_pct",
                                            "sma50", "sma200", "above_sma200", "golden_trend",
                                            "dist_52w_high_pct", "vol_60d_pct", "max_dd_1y_pct")}
    vix = hist.get(d["volatility_index"])
    if vix is not None and not vix.empty:
        v = vix["Close"].dropna()
        last = float(v.iloc[-1])
        out["india_vix"] = {"last": _r(last), "pct_rank_1y": _r(100 * (v.tail(252) <= last).mean(), 0),
                            "avg_1y": _r(v.tail(252).mean())}
    n = out.get(d["benchmark"], {})
    vix_rank = out.get("india_vix", {}).get("pct_rank_1y")
    if n.get("above_sma200") and n.get("golden_trend") and (vix_rank is None or vix_rank < 80):
        label = "RISK-ON (uptrend, calm-to-normal volatility)"
    elif not n.get("above_sma200") and not n.get("golden_trend"):
        label = "RISK-OFF (downtrend) — favour cash/defensives, smaller sizes"
    else:
        label = "CAUTION (mixed trend or elevated volatility) — be selective, tighter risk"
    out["regime"] = label
    return out


def universe_symbols(universe: dict[str, Instrument], which: str, universe_dir=None) -> list[str]:
    """Symbols of a named list (nifty50, nifty500, etfs...) restricted to the tradable universe."""
    if which == "all":
        return sorted(universe)
    if which == "etfs":
        return sorted(s for s, i in universe.items() if i.is_etf)
    if universe_dir is not None and (universe_dir / f"{which}.csv").exists():
        listed = load_universe(universe_dir, [f"{which}.csv"])
        return sorted(s for s in listed if s in universe)
    return sorted(s for s, i in universe.items() if i.source == f"{which}.csv")
