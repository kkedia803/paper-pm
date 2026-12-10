"""Research backtests of the paper-pm screen. NOT part of the trading system; nothing imports this.

Question: does the quantitative funnel (momentum + trend + low-volatility, liquid Nifty 500 names)
add value over simply holding the index, after Indian transaction costs, at a ₹10,000 account size?

Method
  * Daily adjusted closes (splits and dividends) for the CURRENT Nifty 500 members, 2012-2026.
  * Signal at the month-end close, execution at the NEXT trading day's close (no look-ahead).
  * Sticky portfolio like a patient PM: keep a holding while it still passes the filters and ranks
    in the top `keep_rank`; only sell what fails; new buys split the freed cash equally.
  * Costs: 0.17% per side proportional (STT, stamp, exchange/SEBI/GST, 5 bps slippage) plus the fixed
    Rs 15.34 depository charge per sale, in rupees, so account size matters.
  * Cash earns 6% a year.

Data cleaning: one-day moves beyond +-50% are treated as data artifacts (unadjusted splits, scheme
adjustments) and set to zero; the ETF series have such artifacts (NIFTYBEES/BANKBEES/GOLDBEES, Dec 2019).

Known biases (read before trusting any number)
  * SURVIVORSHIP: only companies that are in today's Nifty 500 exist in the data. Failed and
    delisted names are missing, which inflates every stock-picking result. The random-pick
    baseline below shares this bias, so "screen vs random" is the fairer comparison.
  * Dividends are in the adjusted prices; the Nifty 50 price index (^NSEI) excludes them, so the
    investable benchmark here is NIFTYBEES (adjusted).
  * Daily closes only: stops are checked on closes and executed the next day's close.
"""
from __future__ import annotations

import argparse
import json
import math
import pickle
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np
import pandas as pd

ETFS = {"NIFTYBEES", "GOLDBEES", "LIQUIDBEES", "JUNIORBEES", "MID150BEES", "BANKBEES"}
RF = 0.06
SIDE_COST = 0.0017
DP = 15.34
TD = 252


# --------------------------------------------------------------------------- data and features
def clean_prices(df: pd.DataFrame, limit: float = 0.5) -> tuple[pd.DataFrame, int]:
    """Zero out one-day moves beyond +-limit (data artifacts) and rebuild the price series."""
    r = df.pct_change(fill_method=None)
    bad = r.abs() > limit
    r = r.mask(bad, 0.0)
    first = df.apply(lambda c: c.dropna().iloc[0] if c.notna().any() else np.nan)
    out = (1 + r.fillna(0.0)).cumprod() * first
    return out.where(df.notna()), int(bad.sum().sum())


def load(path: Path) -> dict:
    P = pickle.load(open(path, "rb"))
    cols = [c for c in P["adj"].columns if c.endswith(".NS") and c[:-3] not in ETFS]
    raw, n_bad = clean_prices(P["adj"][cols])
    adj = raw.ffill(limit=5)
    bees, _ = clean_prices(P["adj"][["NIFTYBEES.NS"]])
    nifty = P["adj"]["^NSEI"].dropna()
    # Total-return proxy for the Nifty 50: price index plus an estimated 1.25% a year of dividends.
    tri = (1 + nifty.pct_change().fillna(0) + 0.0125 / TD).cumprod()
    cov = raw.notna().sum(axis=1)                      # raw, not forward-filled: a gap day must look like a gap
    _VALID[len(adj.index)] = (cov >= 0.6 * cov.cummax()).values
    return {
        "adj": adj, "adj_sim": raw.ffill(), "raw_adj": raw, "close": P["close"][cols], "vol": P["vol"][cols],
        "bees": bees["NIFTYBEES.NS"].dropna(), "nifty": nifty, "tri": tri, "stocks": cols, "glitch_days_zeroed": n_bad,
    }


def features(D: dict) -> dict:
    A, close, vol = D["adj"], D["close"], D["vol"]
    ret = A.pct_change(fill_method=None)
    F = {
        "mom121": A.shift(21) / A.shift(252) - 1,
        "r6": A / A.shift(126) - 1,
        "r3": A / A.shift(63) - 1,
        "vol60": ret.rolling(60, min_periods=40).std() * math.sqrt(TD),
        "prox": A / A.rolling(252, min_periods=200).max() - 1,
    }
    sma50, sma200 = A.rolling(50).mean(), A.rolling(200).mean()
    F["trend"] = ((A > sma200) & (sma50 > sma200))
    F["adtv"] = (close * D["vol"]).rolling(20, min_periods=15).mean() / 1e7
    F["hist"] = D["raw_adj"].notna().cumsum() >= 260
    F["px"] = close
    n = D["nifty"]
    F["bear"] = (n < n.rolling(200).mean()).reindex(A.index).ffill().fillna(False)
    return F


_VALID: dict[int, np.ndarray] = {}


def month_ends(index: pd.DatetimeIndex, start: str, step: int = 1) -> list[int]:
    """Last well-populated trading day of each month (special sessions such as the Saturday budget day
    have almost no price data and would give an empty cross-section)."""
    s = pd.Series(np.arange(len(index)), index=index)
    valid = _VALID.get(len(index))
    if valid is not None:
        s = s[valid]
    last = s.groupby([s.index.year, s.index.month]).last()
    out = [int(i) for i in last.values if index[int(i)] >= pd.Timestamp(start)]
    return out[::step]


def zs(x: pd.Series) -> pd.Series:
    sd = x.std()
    return (x - x.mean()) / sd if sd and not math.isnan(sd) else x * 0


@dataclass
class Params:
    name: str
    kind: str = "composite"          # composite | mom121 | lowvol | momvol | prox | random
    n: int = 5
    keep_rank: int = 10
    trend: bool = True
    regime: str = "none"             # none | entry | half | full
    stop: float | None = None        # fixed stop from entry, e.g. 0.10
    trail: float | None = None       # trailing stop from peak, e.g. 0.15
    step: int = 1                    # rebalance every `step` months
    account: float = 10_000.0
    dp: bool = True
    tax: bool = False                # apply Indian equity capital-gains tax at each financial-year end
    liq_top: int | None = None       # point-in-time universe: top-N by 20-day traded value at each signal date
    seed: int = 0


def rank(F: dict, i: int, p: Params, rng=None) -> list[str]:
    m = (F["hist"].iloc[i] & (F["adtv"].iloc[i] >= 5) & (F["px"].iloc[i] >= 20)
         & F["mom121"].iloc[i].notna() & F["vol60"].iloc[i].notna())
    if p.liq_top:
        base_m = F["hist"].iloc[i] & (F["px"].iloc[i] >= 20)
        top = F["adtv"].iloc[i].where(base_m).nlargest(p.liq_top).index
        m &= m.index.isin(top)
    if p.trend:
        m &= F["trend"].iloc[i]
    cand = m[m].index
    if len(cand) == 0:
        return []
    mom, r6, r3, vol = (F[k].iloc[i][cand] for k in ("mom121", "r6", "r3", "vol60"))
    if p.kind == "composite":
        score = 0.45 * zs(mom) + 0.30 * zs(r6) + 0.10 * zs(r3.fillna(0)) - 0.35 * zs(vol)
    elif p.kind == "mom_r6":
        score = 0.6 * zs(mom) + 0.4 * zs(r6)
    elif p.kind == "mom121":
        score = mom
    elif p.kind == "lowvol":
        score = -vol
    elif p.kind == "momvol":
        score = mom / vol
    elif p.kind == "prox":
        score = F["prox"].iloc[i][cand]
    elif p.kind == "random":
        score = pd.Series(rng.random(len(cand)), index=cand)
    else:
        raise ValueError(p.kind)
    return list(score.sort_values(ascending=False).index)


# --------------------------------------------------------------------------- simulation
def simulate(D: dict, F: dict, p: Params, start: str = "2013-02-01", log: list | None = None) -> pd.Series:
    A = D["adj_sim"]
    idx = A.index
    px_all = A.values
    col = {c: j for j, c in enumerate(A.columns)}
    sigs = set(month_ends(idx, start, p.step))
    rng = np.random.default_rng(p.seed)
    cash, pos = p.account, {}
    pending_exit: set[str] = set()
    pending_rebal: int | None = None
    nav, dates = [], []
    fy_now, stcg, ltcg = None, 0.0, 0.0
    for i, d in enumerate(idx):
        if i < min(sigs):
            continue
        cash *= 1 + RF / TD
        px = px_all[i]
        fy = d.year if d.month >= 4 else d.year - 1
        if p.tax and fy_now is not None and fy != fy_now:
            st, lt = stcg, ltcg
            if st < 0:
                lt, st = lt + st, 0.0
            due = 0.20 * max(st, 0.0) + 0.125 * max(lt - 125_000, 0.0)   # losses beyond the year are not carried forward (slightly conservative)
            cash -= due
            stcg = ltcg = 0.0
        fy_now = fy

        def sell(s: str):
            nonlocal cash, stcg, ltcg
            h = pos.pop(s)
            proceeds = h["u"] * px[col[s]] * (1 - SIDE_COST)
            cash += proceeds - (DP if p.dp else 0.0)
            gain = proceeds - h["cost"]
            if (d - h["d"]).days > 365:
                ltcg += gain
            else:
                stcg += gain
            if log is not None:
                log.append({"symbol": s, "in": str(h["d"].date()), "out": str(d.date()), "ret_pct": round(100 * (px[col[s]] / h["entry"] - 1), 1)})

        for s in list(pending_exit):
            if s in pos:
                sell(s)
        pending_exit.clear()

        if pending_rebal is not None:
            j = pending_rebal
            pending_rebal = None
            bear = bool(F["bear"].iloc[j])
            ranked = rank(F, j, p, rng)
            if p.regime == "full" and bear:
                keep, new = [], []
            elif p.regime == "half" and bear:
                keep, new = [x for x in pos if x in ranked[: p.keep_rank]][: max(p.n // 2, 1)], []
            else:
                keep = [s for s in pos if s in ranked[: p.keep_rank]]
                slots = p.n - len(keep)
                new = [] if (p.regime == "entry" and bear) else [s for s in ranked if s not in keep][: max(slots, 0)]
            for s in [s for s in pos if s not in keep]:
                sell(s)
            new = [s for s in new if not np.isnan(px[col[s]])]
            if new:
                budget = cash / len(new)
                for s in new:
                    price = px[col[s]]
                    pos[s] = {"u": budget * (1 - SIDE_COST) / price, "entry": price, "peak": price, "d": d, "cost": budget}
                    cash -= budget
        value = cash + sum(h["u"] * px[col[s]] for s, h in pos.items())
        nav.append(value)
        dates.append(d)
        for s, h in pos.items():
            price = px[col[s]]
            h["peak"] = max(h["peak"], price)
            if (p.stop and price <= h["entry"] * (1 - p.stop)) or (p.trail and price <= h["peak"] * (1 - p.trail)):
                pending_exit.add(s)
        if i in sigs:
            pending_rebal = i
    return pd.Series(nav, index=pd.DatetimeIndex(dates), name=p.name)


def equal_weight_universe(D: dict, F: dict, start: str = "2013-02-01", liq_top: int | None = None) -> pd.Series:
    """Diagnostic: every eligible stock, equal weight, monthly, zero cost. Isolates universe survivorship."""
    A = D["adj"]
    sigs = [x for x in month_ends(A.index, start) if x + 1 < len(A)]
    nav, dates, v = [], [], 1.0
    for a, b in zip(sigs[:-1], sigs[1:]):
        m = F["hist"].iloc[a] & (F["adtv"].iloc[a] >= 5) & (F["px"].iloc[a] >= 20)
        if liq_top:
            m &= m.index.isin(F["adtv"].iloc[a].where(m).nlargest(liq_top).index)
        cols = m[m].index
        r = (A[cols].iloc[b + 1] / A[cols].iloc[a + 1] - 1).dropna()
        nav.append(v := v * (1 + r.mean()))
        dates.append(A.index[b + 1])
    return pd.Series(nav, index=dates, name="equal-weight universe (0 cost)")


# --------------------------------------------------------------------------- analytics
def stats(nav: pd.Series) -> dict:
    nav = nav.dropna()
    r = nav.pct_change().dropna()
    years = (nav.index[-1] - nav.index[0]).days / 365.25
    cagr = (nav.iloc[-1] / nav.iloc[0]) ** (1 / years) - 1
    vol = r.std() * math.sqrt(TD)
    dd = nav / nav.cummax() - 1
    mdd = dd.min()
    trough = dd.idxmin()
    peak = nav[:trough].idxmax()
    return {"cagr_pct": round(100 * cagr, 2), "vol_pct": round(100 * vol, 2),
            "dd_peak": str(peak.date()), "dd_trough": str(trough.date()),
            "sharpe": round((r.mean() * TD - RF) / vol, 2) if vol else None, "max_dd_pct": round(100 * mdd, 2),
            "calmar": round(cagr / abs(mdd), 2) if mdd else None, "end_x": round(nav.iloc[-1] / nav.iloc[0], 2)}


def rebase(s: pd.Series, a: str, b: str | None = None) -> pd.Series:
    s = s[a:b] if b else s[a:]
    return s / s.iloc[0]


def yearly(nav: pd.Series) -> dict:
    y = nav.groupby(nav.index.year).last()
    first = nav.iloc[0]
    prev = pd.concat([pd.Series([first]), y.iloc[:-1]]).values
    return {int(k): round(100 * (v / p - 1), 1) for k, v, p in zip(y.index, y.values, prev)}


def monthly_active_t(nav: pd.Series, bench: pd.Series) -> dict:
    m = pd.concat([nav, bench], axis=1, join="inner").resample("ME").last().pct_change().dropna()
    ex = m.iloc[:, 0] - m.iloc[:, 1]
    t = ex.mean() / (ex.std() / math.sqrt(len(ex))) if len(ex) > 2 and ex.std() else float("nan")
    return {"months": len(ex), "mean_excess_pct_per_month": round(100 * ex.mean(), 2), "t_stat": round(t, 2),
            "hit_rate_pct": round(100 * (ex > 0).mean(), 1)}


def information_coefficients(D: dict, F: dict, start: str = "2013-02-01", liq_top: int | None = None) -> pd.DataFrame:
    """Monthly rank IC (Spearman) between each factor and the next month's return, plus top-minus-bottom decile spread."""
    A = D["adj"]
    sigs = [x for x in month_ends(A.index, start) if x + 1 < len(A)]
    rows = {k: [] for k in ["mom121", "r6", "r3", "lowvol", "prox", "trend", "composite"]}
    spreads = {k: [] for k in rows}
    for a, b in zip(sigs[:-1], sigs[1:]):
        m = F["hist"].iloc[a] & (F["adtv"].iloc[a] >= 5) & (F["px"].iloc[a] >= 20) & F["mom121"].iloc[a].notna() & F["vol60"].iloc[a].notna()
        if liq_top:
            m &= m.index.isin(F["adtv"].iloc[a].where(m).nlargest(liq_top).index)
        cols = m[m].index
        if len(cols) < 50:
            continue
        fwd = (A[cols].iloc[b + 1] / A[cols].iloc[a + 1] - 1)
        fac = {"mom121": F["mom121"].iloc[a][cols], "r6": F["r6"].iloc[a][cols], "r3": F["r3"].iloc[a][cols],
               "lowvol": -F["vol60"].iloc[a][cols], "prox": F["prox"].iloc[a][cols], "trend": F["trend"].iloc[a][cols].astype(float)}
        fac["composite"] = 0.45 * zs(fac["mom121"]) + 0.30 * zs(fac["r6"]) + 0.10 * zs(fac["r3"].fillna(0)) + 0.35 * zs(fac["lowvol"])
        for k, f in fac.items():
            df = pd.concat([f, fwd], axis=1).dropna()
            if len(df) < 50 or df.iloc[:, 0].nunique() < 3:
                continue
            rows[k].append(df.iloc[:, 0].rank().corr(df.iloc[:, 1].rank()))
            q = df.iloc[:, 0].rank(pct=True)
            spreads[k].append(df.loc[q > 0.9].iloc[:, 1].mean() - df.loc[q <= 0.1].iloc[:, 1].mean())
    out = []
    for k, v in rows.items():
        v = np.array(v)
        sp = np.array(spreads[k])
        out.append({"factor": k, "months": len(v), "mean_IC": round(v.mean(), 3), "t_stat": round(v.mean() / (v.std() / math.sqrt(len(v))), 2),
                    "pct_months_IC_positive": round(100 * (v > 0).mean(), 1), "top_minus_bottom_decile_pct_per_month": round(100 * np.nanmean(sp), 2)})
    return pd.DataFrame(out)


# --------------------------------------------------------------------------- the experiment grid
def grid(base: Params) -> list[Params]:
    return [
        base,
        replace(base, name=base.name + " | Rs 50,000", account=50_000),
        replace(base, name=base.name + " | Rs 5,00,000", account=500_000),
        replace(base, name=base.name + " | no depository charge", dp=False),
        replace(base, name=base.name + " | top 8", n=8, keep_rank=16),
        replace(base, name=base.name + " | no trend filter", trend=False),
        replace(base, name=base.name + " | all cash when Nifty<200DMA", regime="full"),
        replace(base, name=base.name + " | no new buys when Nifty<200DMA", regime="entry"),
        replace(base, name=base.name + " | 12-1 momentum only", kind="mom121"),
        replace(base, name=base.name + " | low-vol only", kind="lowvol"),
        replace(base, name=base.name + " | momentum/vol", kind="momvol"),
        replace(base, name=base.name + " | 52-week-high nearness", kind="prox"),
        replace(base, name=base.name + " | 10% fixed stop", stop=0.10),
        replace(base, name=base.name + " | 15% trailing stop", trail=0.15),
        replace(base, name=base.name + " | quarterly", step=3),
        replace(base, name=base.name + " | top 10", n=10, keep_rank=20),
        replace(base, name=base.name + " | 6% fixed stop", stop=0.06),
        replace(base, name=base.name + " | 15% fixed stop", stop=0.15),
        replace(base, name=base.name + " | 20% fixed stop", stop=0.20),
        replace(base, name=base.name + " | 25% fixed stop", stop=0.25),
        replace(base, name=base.name + " | AFTER TAX", tax=True),
        replace(base, name=base.name + " | top 8, AFTER TAX", n=8, keep_rank=16, tax=True),
        replace(base, name=base.name + " | top 8, half invested when Nifty<200DMA", n=8, keep_rank=16, regime="half"),
        replace(base, name=base.name + " | top 8, half invested when Nifty<200DMA, AFTER TAX", n=8, keep_rank=16, regime="half", tax=True),
        replace(base, name=base.name + " | top 8, cash when Nifty<200DMA, AFTER TAX", n=8, keep_rank=16, regime="full", tax=True),
        replace(base, name=base.name + " | momentum (0.6x12-1 + 0.4x6m), no low-vol, no 3m", kind="mom_r6"),
        replace(base, name=base.name + " | CANDIDATE: momentum/vol, top 8", kind="momvol", n=8, keep_rank=16),
        replace(base, name=base.name + " | CANDIDATE: momentum/vol, top 8, cash when Nifty<200DMA", kind="momvol", n=8, keep_rank=16, regime="full"),
        replace(base, name=base.name + " | CANDIDATE: composite, top 8, cash when Nifty<200DMA", n=8, keep_rank=16, regime="full"),
        replace(base, name=base.name + " | CANDIDATE: momentum/vol, top 10, cash when Nifty<200DMA", kind="momvol", n=10, keep_rank=20, regime="full"),
    ]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--prices", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--random-sims", type=int, default=40)
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    D = load(a.prices)
    F = features(D)
    start = "2013-02-01"
    ref = simulate(D, F, Params("ref"), start)
    first = str(ref.index[0].date())
    last = str(ref.index[-1].date())
    tri, bees = rebase(D["tri"], first), rebase(D["bees"], first)
    out = {"window": [first, last], "glitch_days_zeroed": D["glitch_days_zeroed"], "benchmarks": {
        "Nifty 50 TRI proxy (price + 1.25% dividends)": {**stats(tri), "yearly_pct": yearly(tri)},
        "NIFTYBEES (cleaned)": {**stats(bees), "yearly_pct": yearly(bees)},
        "Nifty 50 price index": {**stats(rebase(D["nifty"], first)), "yearly_pct": yearly(rebase(D["nifty"], first))}},
        "universes": {}}
    universes = {"all current Nifty 500 members (survivorship-biased)": None, "point-in-time top 200 by liquidity": 200,
                 "point-in-time top 100 by liquidity": 100}
    for label, top in universes.items():
        base = Params("policy", liq_top=top)
        navs = {p.name: simulate(D, F, p, start) for p in grid(base)}
        rows = {}
        for k, nv in navs.items():
            rows[k] = {**stats(nv), "yearly_pct": yearly(nv), **{f"vs_tri_{kk}": vv for kk, vv in monthly_active_t(nv, tri).items()},
                       "cagr_2013_19": stats(rebase(nv, "2013-02-01", "2019-12-31"))["cagr_pct"],
                       "cagr_2020_26": stats(rebase(nv, "2020-01-01"))["cagr_pct"],
                       "maxdd_2013_19": stats(rebase(nv, "2013-02-01", "2019-12-31"))["max_dd_pct"],
                       "maxdd_2020_26": stats(rebase(nv, "2020-01-01"))["max_dd_pct"]}
        eq = equal_weight_universe(D, F, start, top)
        sub = {}
        for sl, (x, y) in {"2013-02..2019-12": ("2013-02-01", "2019-12-31"), "2020-01..2026-12": ("2020-01-01", None)}.items():
            sub[sl] = {"policy": stats(rebase(navs["policy"], x, y)),
                       "policy + all cash when Nifty<200DMA": stats(rebase(navs["policy | all cash when Nifty<200DMA"], x, y)),
                       "Nifty TRI proxy": stats(rebase(D["tri"], x, y)), "equal-weight universe": stats(rebase(eq, x, y))}
        sat = navs["policy"].pct_change().fillna(0)
        b = D["bees"].reindex(sat.index).ffill().pct_change().fillna(0)
        blend = (1 + 0.25 * b + 0.70 * sat + 0.05 * RF / TD).cumprod()
        eqs = {k: v for k, v in stats(eq).items() if k in ("cagr_pct", "max_dd_pct", "end_x", "dd_peak", "dd_trough")}
        res = {"strategies": rows, "equal_weight_universe": {**eqs, "yearly_pct": yearly(eq)},
               "subperiods": sub, "policy_blend_25etf_70stocks_5cash_daily_rebalanced": stats(blend)}
        for tag, trend in (("random_picks_with_trend_filter", True), ("random_picks_no_trend_filter", False)):
            cg = np.array([stats(simulate(D, F, replace(base, kind="random", trend=trend, seed=sd, keep_rank=10**9), start))["cagr_pct"]
                           for sd in range(a.random_sims)])
            pol = rows["policy"]["cagr_pct"] if trend else rows["policy | no trend filter"]["cagr_pct"]
            res[tag] = {"sims": len(cg), "mean": round(cg.mean(), 2), "p5": round(np.percentile(cg, 5), 2), "p95": round(np.percentile(cg, 95), 2),
                        "screen_cagr_pct": pol, "screen_percentile_vs_random": round(100 * (cg < pol).mean(), 1)}
        res["factor_ic"] = information_coefficients(D, F, start, top).to_dict("records")
        out["universes"][label] = res
        r = pd.DataFrame(rows).T[["cagr_pct", "vol_pct", "sharpe", "max_dd_pct", "calmar", "cagr_2013_19", "cagr_2020_26", "vs_tri_t_stat"]]
        print(f"\n=== {label}\n  equal-weight universe: {eqs}")
        print(r.to_string())
        print("  random:", res["random_picks_with_trend_filter"], "\n  blend:", res["policy_blend_25etf_70stocks_5cash_daily_rebalanced"])
        print(pd.DataFrame(res["factor_ic"]).to_string(index=False))
    print("\nBenchmarks:", json.dumps({k: {kk: vv for kk, vv in v.items() if kk != "yearly_pct"} for k, v in out["benchmarks"].items()}, indent=1))
    print("glitch days zeroed:", D["glitch_days_zeroed"], "| window", first, last)
    (a.out / "results.json").write_text(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
