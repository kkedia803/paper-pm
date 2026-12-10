# Algorithm research (not part of the trading system)

Nothing in `pm/` imports this folder. It exists to test ideas offline before they go near the PM.
Findings and recommendations: [`docs/research/ALGO_IMPROVEMENTS.md`](../../docs/research/ALGO_IMPROVEMENTS.md).

```
python research/algo/download_prices.py --out /tmp/prices.pkl           # ~3 min, ~45 MB, not committed
python research/algo/backtest.py --prices /tmp/prices.pkl --out research/algo/results --random-sims 40   # ~5 min
```
`results/results.json` holds the numbers quoted in the report (run on 2026-12-11 data).
