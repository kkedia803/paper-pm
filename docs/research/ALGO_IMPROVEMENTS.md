# Trading logic review: what the evidence says and what to change

**Status: research only.** Nothing here is implemented or merged. Branch `research/algo-improvements`
contains this report, `research/algo/backtest.py` and its raw results. The trading code is unchanged.
Every number below was produced by that script on 2012-2026 Yahoo Finance data and can be re-run.

## 1. Bottom line

1. **The backtest cannot prove the screen has an edge, and I would not claim one.** Run on today's Nifty 500
   members, the current screen returns an absurd 54% a year. That figure is mostly survivorship: the data
   contains only companies that made it into today's index. With a point-in-time universe (the 100 most
   liquid stocks at each date) the result falls to **22% a year against 13% for the Nifty 50**, with a
   t-statistic of 1.6 (not statistically significant), and some residual survivorship is still in there.
2. **There is a real but modest signal.** Momentum ranks have a small positive predictive power
   (rank correlation with next-month returns 0.02-0.05; top-minus-bottom decile spread about 1% a month,
   before costs). It beat random stock picks from the same universe in 40 of 40 simulations. The low-volatility
   term and the 3-month term in the score add nothing measurable.
3. **The bigger problem is risk, not return.** The current design (5 stocks, momentum score) had a
   **maximum drawdown of -58% to -62%** (July 2024 to March 2026), against -38% for the index and the
   investor's stated tolerance of 35%. Stops did not prevent it.
4. **What helped risk in both universes and both halves of the sample:**
   hold **8-10 names instead of 5** (top-100 drawdown -58% → -44% to -47%), and **cut equity exposure when the
   Nifty is below its 200-day average** (drawdown to -28% to -41%, at a cost of about 1-9 points of yearly return depending on the variant).
5. **What did not work:** stop-losses (every width from 6% to 25% lowered returns by 0.3-4 points and none reliably cut the
   maximum drawdown: it moved by -8 to +10 points, inconsistently), a 15% trailing stop (6-7 points of return for a 10-15 point drawdown cut: far worse
   value than the regime rule), the stock-level trend filter, the 52-week-high score, low-volatility-only, and quarterly rebalancing (no consistent gain).
6. **Costs the original plan under-weighted:** short-term capital-gains tax (positions are held a median of
   ~2 months, so ~99% of gains are taxed at 20%) costs 2.5-4 points a year; and a ₹10,000 account cannot buy
   about half of the 100 most liquid stocks today, because they cost more than ₹1,500 a share.

## 2. The logic being reviewed
`INVESTMENT_PROCESS.md` plus `pm/research.py`: regime label from the Nifty vs its 200/50-day averages and
India VIX; screen of liquid Nifty 500 stocks scored `0.45·z(12-1 momentum) + 0.30·z(6m) + 0.10·z(3m) − 0.35·z(60d volatility)`
and filtered to stocks above their 200-day average with 50 > 200; then qualitative research; 4-6 stocks sized to risk 1-2.5% of the portfolio
to an ATR-based stop (about 5-8% below entry); 25% core ETFs, 70% stocks, 5% cash.
What I tested is the *mechanical* part (screen + sizing + stops + regime). The PM's qualitative judgement is not testable historically.

## 3. Method, and what it cannot show
- Data: daily adjusted prices (splits and dividends) for the 500 current Nifty 500 members, 2012-2026, from Yahoo Finance.
  15 one-day moves beyond ±50% in the stock series were treated as data errors, and the NIFTYBEES ETF's unadjusted Dec 2019 split was removed.
- Signals at the month-end close, trades at the **next day's close**. Sticky holdings: keep a name while it passes the filters and ranks
  in the top 2N; sell the rest; split freed cash equally across new buys.
- Costs: 0.17% per side plus the fixed ₹15.34 depository charge per sale, **in rupees at a ₹10,000 account**. Cash earns 6%.
  "After tax" rows add 20% STCG / 12.5% LTCG at each financial-year end (losses not carried forward).
- Benchmark: Nifty 50 price index plus an estimated 1.25% yearly dividend ("Nifty TRI proxy"): 13.0% a year, -38.3% maximum drawdown (Jan-Mar 2020).

**Bias that matters most: survivorship.** Holding every liquid current member in equal weights returned
23.1% a year (vs 13.0% for the Nifty). Restricting to the 200 / 100 most liquid names *as they were at each date* lowers that to
19.9% / 17.1%, which is the best correction available with free data. The remaining ~4 points over the Nifty are partly real
(equal weighting and mid-cap exposure) and partly residual bias that I cannot separate.
Momentum selection is also *more* exposed to look-ahead than random selection (momentum picks are the stocks that kept rising and so ended up in today's index), so
"screen beats random" overstates the skill.

Also not modelled: whole-share lots (fractional shares are assumed), circuit limits and gaps on small caps, delisted stocks, the PM's discretion.
About 30 variants × 3 universes were tested, so some "improvements" will be noise. Treat this as hypothesis generation, not proof.

## 4. Results

### 4.1 The current design vs benchmarks (pre-tax unless stated)
| | CAGR | Volatility | Sharpe | Max drawdown | Excess vs Nifty, t-stat |
|---|---:|---:|---:|---|---:|
| Nifty 50 TRI proxy | 13.0% | 16.2% | 0.49 | -38.3% (Jan-Mar 2020) | |
| Equal-weight, same top-100 universe | 17.1% | | | -37.2% | |
| **Current screen, top 5, top-100 universe** | **22.1%** | 29.2% | 0.64 | **-58.3%** (Jul 2024-Mar 2026) | 1.62 |
| same, after tax | 19.5% | 29.4% | 0.56 | -60.0% | |
| Equal-weight, top-200 universe | 19.9% | | | -35.6% | |
| **Current screen, top 5, top-200 universe** | **33.3%** | 31.8% | 0.90 | **-61.9%** (Jul 2024-Oct 2025) | 2.55 |
| same, after tax | 29.2% | 32.1% | 0.79 | -62.9% | |
| Current screen on all current members (biased, ignore) | 53.9% | | | -44.0% | |
| Random 5-stock picks, same rules, top-100 (40 runs) | mean 10.5% (5th-95th pct 5.4-15.2) | | | | |
| Random picks, top-200 | mean 16.8% (9.0-25.0) | | | | |

The screen sits above all 40 random portfolios in both universes. The policy blend (25% index ETF, 70% screen, 5% cash) gives
19.7% / 27.5% with -45.9% / -48.5% drawdown, still beyond the 35% tolerance.

### 4.2 Does each ingredient of the score work? (monthly rank correlation with next-month return)
| Factor | Top-100 | Top-200 | All members |
|---|---|---|---|
| Composite score | 0.033 (t 1.8) | 0.045 (t 2.9) | 0.047 (t 3.2) |
| 12-1 month momentum | 0.024 (1.4) | 0.032 (2.2) | 0.039 (2.9) |
| 6-month return | 0.018 (1.1) | 0.027 (2.0) | 0.033 (2.7) |
| 3-month return | **-0.005** (-0.3) | 0.010 (0.8) | 0.016 (1.3) |
| Low volatility | 0.013 (0.7) | 0.016 (1.0) | 0.008 (0.6) |
| Near 52-week high | 0.020 (1.1) | 0.031 (1.9) | 0.032 (2.2) |

Top-minus-bottom decile spread per month: 12-1 momentum +1.0% / +1.4% / +1.8%; **low volatility −0.2% / −0.6% / −0.9%** (the low-vol decile *lagged*).
Reading: momentum is the only factor with a repeatable signal; the 3-month and low-volatility terms are noise or slightly harmful as return drivers.

### 4.3 Variants (₹10,000 account, pre-tax; each cell is top-100 | top-200)
| Variant | CAGR % | Max drawdown % | Sharpe | Verdict |
|---|---|---|---|---|
| **Current: composite, top 5, trend filter** | 22.1 \| 33.3 | -58.3 \| -61.9 | 0.64 \| 0.90 | baseline |
| Top 8 names | 24.4 \| 29.4 | -47.3 \| -54.1 | 0.76 \| 0.87 | less drawdown, similar return |
| Top 10 names | 21.5 \| 35.5 | -43.9 \| -46.4 | 0.68 \| 1.05 | less drawdown, similar return |
| Top 8 + half invested when Nifty < 200-DMA | 20.3 \| 28.4 | **-34.0 \| -41.4** | 0.69 \| 0.92 | best fit with a 35% tolerance |
| Top 8 + all cash when Nifty < 200-DMA | 21.6 \| 24.1 | **-27.7 \| -36.5** | 0.76 \| 0.83 | lowest drawdown, whipsaw cost |
| Top 5 + all cash when bear | 19.6 \| 25.7 | -40.0 \| -45.3 | 0.63 \| 0.81 | helps; weaker than top 8 + bear |
| Only stop buying when bear (keep holding) | 17.2 \| 31.1 | -56.9 \| -52.2 | 0.52 \| 0.91 | **does not help** |
| Momentum / volatility score, top 5 | 23.4 \| 36.5 | -52.4 \| -46.5 | 0.71 \| 1.05 | mild gain, unstable across halves |
| Momentum / volatility, top 8, cash when bear | 17.8 \| 23.2 | -28.6 \| -29.2 | 0.64 \| 0.85 | low drawdown, low return |
| 12-1 momentum only | 23.9 \| 36.1 | -54.2 \| -58.6 | 0.68 \| 0.96 | same as the composite |
| 0.6×12-1 + 0.4×6m (no low-vol, no 3m) | 22.5 \| 44.6 | -56.6 \| -57.3 | 0.63 \| 1.10 | same or better, simpler |
| No stock-level trend filter | 23.8 \| 35.6 | -56.5 \| -59.4 | 0.69 \| 0.95 | the filter adds nothing |
| Low volatility only | 10.5 \| 17.3 | -37.7 \| -31.4 | 0.34 \| 0.73 | not a return source |
| Near 52-week high | 2.0 \| 16.4 | -67.8 \| -50.8 | -0.05 \| 0.52 | **bad** |
| Stop 6% / 10% / 15% / 20% / 25% from entry | 19.3 / 21.8 / 21.0 / 19.9 / 20.5 \| 30.2 / 30.8 / 29.2 / 29.4 / 29.9 | -54.1 to -62.6 \| -53.5 to -68.3 | | **lower return; drawdown effect inconsistent** |
| 15% trailing stop | 15.9 \| 26.7 | -48.0 \| -46.3 | 0.49 \| 0.82 | cuts drawdown but costs 6-7 points of return |
| Quarterly rebalance | 19.3 \| 35.5 | -53.1 \| -60.7 | 0.57 \| 0.96 | worse in one universe, better in the other |
| Account ₹50,000 / ₹5,00,000 | 23.1 / 23.3 \| 33.9 / 34.0 | | | account size and the ₹15.34 charge cost ~1 point |
| Top 8, after tax | 21.9 \| 27.6 | -49.3 \| -54.1 | | |
| Top 8 + half invested when bear, after tax | 17.8 \| 26.6 | -38.4 \| -42.9 | 0.60 \| 0.86 | |

Consistency check (first half 2013-19 vs second half 2020-26 CAGR): top 8 is similar in both halves in both universes
(top-100: 23.7 / 25.1; top-200: 26.9 / 31.8). The bear-market cash rule *protects* in both halves but costs return unevenly
(top-100, top 5: 14.9% vs 24.5%), which is what whipsaw looks like. The momentum/volatility score swings between halves
(top-200: 20.6% vs 54.0%), so it is a weak candidate.

### 4.4 Holding behaviour and affordability
- Median holding period **~62 days**; 1-3% of positions held beyond a year; win rate 47-56%; median trade between -1.1% and +2.2% but mean +7% to +11%
  (a few big winners carry the result). This is a classic momentum profile and it means almost all gains are **short-term (20%) tax**: -2.6 points (top-100) to -4.1 points (top-200) of yearly return.
- 258-378 sales over 13.8 years: 1.6-2.3 a month, consistent with the "few trades a month" style.
- Affordability: of the 100 most liquid stocks, the number priced at or below ₹1,500 fell from 92 (2016) to 52 (Nov 2026); at or below ₹2,500 from 95 to 67.
  With 8 positions of about ₹1,250 each, about half of the candidates cannot be bought even as a single share, and whole-share rounding leaves more cash idle. The backtest ignores this, so it is optimistic.

## 5. Outside evidence (blog-level and academic; I did not verify the figures)
- Indian momentum: [QED Capital](https://qedcap.com/ast/uploads/2022/03/Momentum-In-India-Sep2021.pdf) reports 22.6% vs 13.6% for the Nifty 50 (Nifty200 Momentum 30),
  with smaller post-2014 drawdowns; [BacktestIndia](https://backtestindia.com/blog/momentum-investing-india-backtest) finds 14.0% vs 10.4% over 18 years but a -70.5% drawdown with a 65-month recovery;
  [Aroha Capital](https://www.arohacapital.com/nifty-50-vs-nifty-200-momentum-30-04-dec-24/) reports -67.7% vs -59.5%. So the premium exists, and so do very deep drawdowns, as in our backtest.
- Liquidity: [freefincal](https://freefincal.com/is-indian-momentum-investing-just-a-liquidity-illusion/) and a [BacktestIndia liquidity study](https://backtestindia.com/blog/momentum-factor-india-liquidity-premium-scaled-turnover) examine whether Indian momentum is partly a liquidity effect (I only read the headlines and summaries). A liquid-stock universe, as used here, is the cautious direction.
- Momentum crashes: [Daniel and Moskowitz](https://www.nber.org/papers/w20439) show crashes concentrate after market declines when volatility is high, and that scaling exposure by forecast risk roughly doubles the Sharpe ratio. That supports a regime or volatility overlay rather than stop-losses.
- Trend filter on the index: Substack backtests ([momoindia](https://momoindia.substack.com/p/backtest-reducing-momentum-drawdowns), [freefloat](https://freefloat.substack.com/p/tactical-allocation)) report large drawdown reductions from a 200-day filter; [freefincal](https://freefincal.com/?p=24910) finds the benefit depends on the period.
  This matches our result: protection yes, free lunch no.

## 6. Recommendations (not implemented), in priority order
| # | Change | Why (evidence) | Effect | Effort | Risk |
|---|---|---|---|---|---|
| R1 | **Codify a regime exposure cap in code** (`pm/risk.py`): maximum satellite exposure 100% above the Nifty 200-DMA, 50% below it, with a 2-day confirmation to limit whipsaw. The PM can go lower, never higher. | 4.3 (top 8): half exposure cuts drawdown by about 13 points for 1-4 points of return; full cash cuts 18-20 points for 3-5 points | Brings the drawdown near the 35% tolerance | Small | Whipsaw; uneven benefit across periods |
| R2 | **8-10 satellite names instead of 4-6**, or hold the satellite partly in a momentum ETF | 4.3: drawdown -58% → -44% to -47% with similar return | Smoother ride | Small (policy change) but lumpy at ₹10k | More depository charges; affordability |
| R3 | **Simplify the score:** 0.6×12-1 + 0.4×6-month momentum; drop the 3-month and volatility terms; use volatility for *sizing* and risk, not ranking. Log each name's score parts in the journal. | 4.2: 3m and low-vol have no signal; 4.3: simpler score matches or beats the composite | Fewer moving parts | Small | Little; same family of signals |
| R4 | **Stops as disaster insurance, not drawdown control:** widen to 3-4×ATR (or ~15-20%), keep the risk-per-trade budget so positions shrink as stops widen; drop trailing stops tighter than ~20% | 4.3: every tested stop lowered return (0.3-4 points) and none reliably cut the maximum drawdown; the current ~6% stops sit at the costly end (6% fixed: -2.8 / -3.1 points) | Fewer whipsaw exits | Small | Single-name gaps hurt more (position size is capped by the risk budget) |
| R5 | **Affordability filter and lot rounding:** only screen stocks whose price ≤ position budget (about ₹1,250-1,500 now); report unused cash from rounding | 4.4: about half of liquid names unaffordable at ₹10k | Makes the screen's output actually buyable | Small | Smaller universe |
| R6 | **Data sanity gate:** reject a screen row when any one-day move exceeds ±40% unless a corporate action explains it; adjust for splits/bonus | 15 artifacts in 14 years of Yahoo data; momentum screens *select* artifacts | Prevents false signals | Small | None |
| R7 | **Shadow portfolio:** run the mechanical rule (R1+R2+R3) daily with no discretion, and report the PM's actual book against it and against the Nifty | The PM must prove it adds value over a rule it could have followed for free | Honest attribution, a forward test | Medium | None |
| R8 | **Tax-aware exits:** before selling a gain within ~30 days of the 12-month mark, prefer waiting unless the stop or thesis says otherwise; track after-tax return in the monthly letter | 4.4: ~99% of gains are short-term | +1 to +3 points after tax on suitable trades | Small | Holding a loser longer; keep the stop |
| R9 | **Re-state expectations:** success = after-tax return above the Nifty with drawdown inside 35%. Doubling in 3 years needs about 26% a year; the more favourable top-200 backtest averaged 29% after tax but with a -63% drawdown, and the top-100 version 19.5%. Hitting 26% is only plausible if the bias is small, and it conflicts with the 35% drawdown limit. | 4.1 | Honest goal | None | |

## 7. How to validate before adopting anything
1. **Pre-register** the adoption test for each change (metric, threshold, window) before looking at forward data.
2. **Shadow-test forward** (R7): each candidate rule runs as a zero-capital portfolio alongside the real one. Minimum 6 months and one Nifty drawdown of at least 8-10% before a risk rule is judged.
3. Adopt a risk rule if it lowers the maximum drawdown by at least a third at a cost of no more than 3 points of return. Adopt a return rule only if it beats its alternative in two consecutive quarters and in the backtest halves.
4. Change **one rule at a time**, on a branch, with tests; the human merges.
5. **Better data would remove the largest uncertainty:** point-in-time index membership (including delisted stocks) and historical fundamentals. These are paid (CMIE, Bloomberg-type) or hand-built from NSE index factsheets; with them a proper test of a quality filter and of survivorship-free returns becomes possible.

## 8. Ideas considered and not recommended now
- **Quality/value screens:** plausible and widely documented, but no free point-in-time fundamentals exist, so they cannot be validated here. Keep them as qualitative checks in the thesis.
- **Short-term reversal, earnings-surprise or news-sentiment trading:** costs and the ₹15.34 charge eat small edges at this account size.
- **Optimising parameters further** (weights, lookbacks): with ~30 variants already tested, more tuning mostly fits noise.
- **Leverage, F&O, shorting:** outside the policy and unnecessary for this question.

## 9. Reproduce
```
python research/algo/download_prices.py --out /tmp/prices.pkl
python research/algo/backtest.py --prices /tmp/prices.pkl --out research/algo/results --random-sims 40
```
Raw output: `research/algo/results/results.json` (all variants, yearly returns, both halves, factor IC, random baselines).
