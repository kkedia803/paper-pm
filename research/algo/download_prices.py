"""Download ~14 years of daily prices for the Nifty 500 and benchmarks (research input for backtest.py).

    python research/algo/download_prices.py --out /path/prices.pkl

Uses Yahoo Finance via yfinance (unofficial, free). Takes a few minutes; ~45 MB output (do not commit it).
"""
import argparse
import csv
import pickle
import time
from pathlib import Path

import pandas as pd
import yfinance as yf

ROOT = Path(__file__).resolve().parents[2]
ap = argparse.ArgumentParser()
ap.add_argument("--out", required=True, type=Path)
ap.add_argument("--start", default="2012-01-01")
a = ap.parse_args()

syms = [r["Symbol"].strip() for r in csv.DictReader(open(ROOT / "config/universe/nifty500.csv"))]
tick = [s + ".NS" for s in syms] + ["^NSEI", "^CRSLDX", "^INDIAVIX", "NIFTYBEES.NS", "GOLDBEES.NS", "LIQUIDBEES.NS",
                                     "JUNIORBEES.NS", "MID150BEES.NS", "BANKBEES.NS"]
adj, close, vol, missing = {}, {}, {}, []
CH = 40
for i in range(0, len(tick), CH):
    chunk = tick[i:i + CH]
    d = None
    for attempt in range(4):
        try:
            d = yf.download(chunk, start=a.start, interval="1d", auto_adjust=False, progress=False, group_by="ticker", threads=True)
            break
        except Exception as e:  # rate limits
            print("retry", i, e, flush=True)
            time.sleep(5 * (attempt + 1))
    got = 0
    if d is not None and not d.empty:
        for t in chunk:
            if t in d.columns.get_level_values(0):
                sub = d[t].dropna(how="all")
                if len(sub) > 50 and sub["Adj Close"].notna().sum() > 50:
                    adj[t], close[t], vol[t] = sub["Adj Close"], sub["Close"], sub["Volume"]
                    got += 1
                    continue
            missing.append(t)
    print(f"chunk {i // CH + 1}/{-(-len(tick) // CH)} got {got}/{len(chunk)}", flush=True)
    time.sleep(2)
out = {"adj": pd.DataFrame(adj), "close": pd.DataFrame(close), "vol": pd.DataFrame(vol), "missing": missing}
for k in ("adj", "close", "vol"):
    out[k].index = pd.to_datetime(out[k].index).tz_localize(None).normalize()
pickle.dump(out, open(a.out, "wb"))
print("DONE", out["adj"].shape, "missing", missing)
