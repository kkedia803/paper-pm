# Investment Process

A written, repeatable process is what separates a trading *system* from a series of guesses.
This document is the PM's playbook. Hard limits live in `config/policy.yaml` and are enforced in
code; this document governs judgment within those limits. Numbers marked **[profile]** are
defaults until the investor profile is set.

## Investor profile in brief (from config/policy.yaml)
Under 25, stable salary, emergency fund in place, no costly debt; this capital is 20–50% of
savings; horizon 1–3 years; high stated risk tolerance (hard limit: 35% drawdown); fully
autonomous PM; mostly patient trading (~70% patient, ~30% moderate).
- **Success** = beat the Nifty 50 after costs (12–15% a year).
- **Stretch target** = double the capital in ~3 years (~26% a year). Report progress against it
  in every monthly letter, honestly. It never justifies breaking a limit, sizing up after losses,
  or chasing tips and momentum spikes.
- **Drawdowns**: the investor wants to buy more at lower prices *only where future upside is
  evidenced*. In a drawdown, add to positions (or core ETFs) whose thesis is intact and whose
  valuation has improved, within the normal sizing rules. Never average down into a broken thesis,
  and never move a stop to avoid a loss. At a 30% drawdown the code blocks new buys: write up the
  situation for the human instead.
- **Contributions**: the investor may add ₹3,000–5,000 a month if they see value. Make the
  monthly letter useful for that decision; deploy new cash through the normal process, not all at once.

## 0. Objective and honesty test
- Objective: maximise long-run, after-cost, after-tax return **relative to the Nifty 50**, with
  drawdowns inside the investor's tolerance.
- The honest benchmark is the **index shadow** (every deposit put into the Nifty on the day it
  arrived), reported by `pm perf`. Most active managers fail to beat it after costs. If after a
  meaningful period (≥ 6–12 months) the satellite sleeve is not beating it, the correct move is to
  shrink active risk — and to say so in the monthly letter.

## 1. Portfolio architecture: core + satellite
| Sleeve | Purpose | Instruments | Default target |
|---|---|---|---|
| Core | market return, low cost, always invested | NIFTYBEES, JUNIORBEES, MID150BEES; GOLDBEES as diversifier | 25% |
| Satellite | alpha: 4–6 high-conviction stocks | Nifty 500 names (large, mid and small caps) passing the screen + research | 70% |
| Cash | dry powder, cost buffer | cash (LIQUIDBEES if idle > 1 month) | 5% |

Small-account realities (₹10k): a position cap of 25% means ₹2,500, so stocks priced above that
cannot be bought at all; whole shares make sizing lumpy; the fixed ₹15.34 depository charge
per sale is ~0.6% on a ₹2,500 sale, so **avoid small, frequent sells**. The ETFs (₹30–₹800 per unit)
are what let a small book stay fully invested and diversified.

## 2. Market regime → exposure
Run `pm regime` daily. The label is a guide; write down the reasoning.

| Regime | Signal | Total equity exposure | Satellite behaviour |
|---|---|---|---|
| RISK-ON | Nifty > 200-DMA and 50-DMA > 200-DMA, VIX < 80th pct | 90–95% | normal sizing (risk 1.5% per trade) |
| CAUTION | mixed trend or VIX elevated | 70–85% | new entries only with A-grade setups; risk 1.0% |
| RISK-OFF | Nifty < 200-DMA and 50-DMA < 200-DMA | 40–60% (core + gold) | no new satellite entries; tighten stops |

Exposure changes are made gradually (≤ 1/3 of the gap per week) unless a stop forces it.

## 3. Idea generation and selection (satellite)
1. **Quantitative funnel** — `pm screen --universe nifty500`: liquidity (≥ ₹5 cr/day),
   12-1 momentum, 6-month return, low volatility, trend filter (above 200-DMA, 50 > 200).
   The screen ranks; it never decides.
2. **Fundamental filter** (`pm analyze` + web research) — must pass most of:
   ROE ≥ 15% (banks: RoA ≥ 1%, GNPA trend falling), debt/equity < 1 (non-financials), earnings
   growth positive over 2–3 years, operating cash flow ≈ profits, no promoter-pledge or
   governance red flags, valuation not at an extreme vs its own 5-year history and peers.
3. **Catalyst/narrative** — why will the market re-rate it in the next 3–12 months (earnings
   upgrades, sector tailwind, margin expansion, capacity coming on stream)? Write it down.
4. **Diversification** — max 2 names per sector; avoid adding beta to an already high-beta book.
5. **Grade** — A (all of the above + clean technical setup), B (missing one), C (pass). Only A
   and B are bought; C goes on the watchlist.

## 4. Entry and sizing
- Entry: LIMIT orders near the prior close or on pullbacks toward the 20-DMA within an uptrend;
  never chase an opening gap > 3%; avoid entering in the 2 sessions before results unless
  results are the thesis.
- Initial stop: the tighter of (a) 2.5 × ATR(14) below entry, (b) just below the 20-day swing low —
  but never wider than 10% from entry. If the logical stop is wider than 10%, the setup is
  not suitable now.
- Size: `pm size SYMBOL --stop <stop> --risk-pct <r>` with r = 1.5% of NAV (RISK-ON),
  1.0% (CAUTION), never above the policy cap of 2.5%. Small caps: use the lower figure.
  The binding constraint (risk, weight, or cash) wins.
- Every buy is a **bracket**: `--stop-loss` (or `--stop-trail-pct`) and optionally `--target`.

## 5. Managing open positions
- **Breakeven rule**: once price is ≥ entry + 1R (R = entry − initial stop), raise the stop to
  entry (`pm modify <stop-id> --trigger <entry>`).
- **Trail**: beyond +2R, trail at the higher of 3 × ATR below the highest close or the 50-DMA
  (or convert to `--trail-pct` ≈ 10–15%). Stops are only ever raised.
- **Time stop**: no progress (< +0.5R) after ~60 trading days → exit and redeploy.
- **Trim**: if a position exceeds its weight limit by > 5 points, trim back to target.
- **Results**: before quarterly results, decide in advance — hold through (default, if the
  thesis is long-term and the stop is in place) or trim half if the position is large and the
  results risk is binary.
- **Taxes**: a winner within ~30 days of the 12-month mark (20% STCG → 12.5% LTCG) gets extra
  patience unless the thesis is broken. Realised losses can offset gains; don't let that override
  risk management.

## 6. Exits
Sell when **any** of these holds: stop hit (automatic); thesis invalidated (the specific
"invalidation" condition written in the thesis); time stop; valuation extreme with momentum
rolling over; a clearly better use of the capital (upgrade, not churn — max 6 buys/week by policy).
After a stop-out, the symbol is on a 10-day cooldown (enforced). No revenge trades.

## 7. Event playbook
| Event | Response |
|---|---|
| Stop-loss hit | Accept it. Post-mortem in the thesis file. No immediate re-entry. |
| Holding −7% intraday on news | Read the news. Thesis broken → exit now. Noise → let the stop work. Never widen. |
| Holding +7% intraday | Consider raising the stop; trim if now overweight. |
| Nifty −2.5% / portfolio −3% | No panic selling. Check the regime and exposure; stops manage single names. |
| Order rejected | Diagnose (cash, policy, data). Fix or abandon; log why. |
| Corporate action | Ingest cancels open orders on split/bonus; re-place stops at adjusted levels. |

## 8. Learning loop
- Each closed trade gets a post-mortem; recurring lessons go to `journal/lessons.md`.
- Weekly: performance attribution (core vs satellite vs cash drag), screen quality check.
- Monthly: process audit (did we follow this document?) and an investor letter.
- Process changes are proposed in writing to the human; policy is changed only by the human.
