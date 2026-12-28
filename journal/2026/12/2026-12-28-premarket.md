# Pre-market — 2026-12-28 08:43 IST

## Regime & cues
- Regime (pm regime): **RISK-ON**. Nifty 25,280 (close 24 Dec, -0.96%), above 50-DMA 24,746 and 200-DMA 24,017, 4.1% off the 52w high. VIX 12.66 (31st pct). Breadth is weaker than the label: 41.5% of Nifty 500 above the 200-DMA (49% on 12 Dec).
- Global cues (DSIJ, 28 Dec 07:40): US up (S&P +0.7%, Nasdaq +0.6%), Asia mixed, Brent $87.5, US 10y 5.00%, USD/INR ~92.93. GIFT Nifty ~25,429 (+0.6%). Business Standard headline: Asia lower on new US chip-export curbs (page not readable, headline only).
- Flows (24 Dec): FII -1,855 cr, DII +2,211 cr.
- India calendar: November IIP today, monthly F&O expiry tomorrow (29 Dec), thin year-end week.

## Book review
| Symbol | News / results | Thesis intact? | Stop dist | Action |
|---|---|---|---|---|
| INDHOTEL | Hotel openings/signings only; nothing adverse found. Trading window closed from 25 Dec, so Q3 results are probably mid-January (the thesis said ~Feb). | Yes | 872 / 0.8% | Hold. Let the stop work; never widen. |
| KOTAKBANK | 13-14 Dec digital-services outage after suspicious cloud activity, restored in a day, no data loss reported. **I missed this in the 14 and 18 Dec reviews.** CEO handover 1 Jan. | Yes | 491 / 3.8% | Hold. Below +1R. |
| NIFTYBEES | core | n/a | - | Hold |
| JUNIORBEES | core | n/a | - | Hold |

`pm check`: one alert (INDHOTEL near stop), no breach reported. Cash 27.2%.

**Data caveat (INDHOTEL, 24 Dec):** Yahoo's daily bar shows a low of 819, but its 5-min bars bottom at 874.45 and the stop did not fill. Treated as a bad print (not confirmed with NSE). It distorts the 20-day swing low (819) and probably ATR and the ATR stop levels in `pm analyze`.

## New ideas considered
Weekly buy cap is free and satellite is ~39% against a 70% target, so I looked (`pm screen`, data to 24 Dec).

| Symbol | Grade | Entry | Stop | Size (pm size) | Decision & why |
|---|---|---|---|---|---|
| HONASA | not yet graded | ~545-560 on a pullback | - | - | Watchlist. Q2 FY27 revenue +36%, PAT +87%, ROE 21%, low debt. But PE 66, ~5% above the 20-DMA, free cash flow looks well below profit, and operating cash flow and promoter pledge are unchecked. No thesis, no order. |
| SONACOMS | C | - | - | - | ROE 12% (< 15%), PE 81. |
| LENSKART | C | - | - | - | ROE 10%, PE 158. |
| ETERNAL | C | - | - | - | ROE 2%, PE 768. |

## Orders placed
- None. Existing stops and targets unchanged.

## Rejected ideas (and why)
- Core top-up: core is 34.3%, at the top of its 15-35% band.
- HONASA today: research incomplete and the price is extended. Cost of waiting is continued cash drag.

## Process gap (for the human)
- The last PM journal here is 18 Dec post-close. Nothing for 21-25 Dec, and no weekly for 19 or 26 Dec. EOD reports continued. I don't know why (sessions not firing, or their branches not merging).
- STATUS.md (25 Dec, holiday) shows NAV 10,000 and zero P&L with every position valued at cost; `pm status` says 9,846. Looks like a no-data fallback bug; needs a code fix in an interactive session.
