# Post-close — 2026-12-30 16:40 IST

## Day summary
NAV ₹9,782.13, **-0.57% vs Nifty -0.78%** (+0.21 pt). Since start -2.07% (TWR) vs -2.49% (+0.42 pt). Drawdown -2.24%. Regime RISK-ON (VIX 13.4).

| Driver (close to close) | ₹ |
|---|---:|
| KOTAKBANK (-1.88%) | -38.80 |
| NIFTYBEES (-0.47%) | -12.15 |
| JUNIORBEES (-0.60%) | -4.64 |
| **Total** | **-55.59** |

The outperformance is mostly the 45% cash on a down day, not selection. KOTAKBANK, the only stock, lagged the index and closed at the day's low.

## Execution review
No orders, fills, rejections or expiries today. KOTAKBANK stop (491) and target (580) are live.

## Risk maintenance
- `pm check`: no limit breaches or price alerts. One warning: the 29 Dec stop raise on INDHOTEL is rejected on replay (false-fill bug, see 2026-12-29-event.md).
- KOTAKBANK: close 506.30, stop 491 (3.1% away, not yet inside the 2% alert). +1R (~551) not reached; stop unchanged.
- Events tomorrow: no holding results that I know of. Kotak's new CEO takes over on 1 Jan (already in the thesis watch). One web search found no confirmed news explaining today's fall. Hold, and let the stop work.
- Allocation: core 34.1%, satellite 20.7% (target 70%), cash 45.1%. Equity ~55% against the RISK-ON guide of 90-95%.
- Engine: `_active_on` in pm/engine.py is unchanged, so the rule in lessons.md (2026-12-29) still applies.

## Closed trades
None closed today.

## Process gaps
- There is no pre-market journal for today and no record that the session ran.

## Questions for tomorrow / for the human
- Why did the 30 Dec pre-market session leave no record?
- Still open from 29 Dec: fix the look-ahead bug, and decide how to treat the false INDHOTEL fill.
- Cash drag is now large. INDHOTEL's sale added to it and its cooldown blocks a re-entry. Screen at the weekly (2 Jan) without lowering the grade bar.

## Dashboard
Google Sheet data tabs (Summary, Holdings, Orders, Trades, ClosedLots, NAV) updated from exports; Dashboard tab not touched.
