# Architecture

```
                        ┌───────────────────────── GitHub repo (main) ─────────────────────────┐
                        │ config/policy.yaml (human-owned)   state/events.jsonl (source of truth)│
                        │ config/settings.yaml               state/snapshot.json · nav.csv       │
                        │ pm/ (engine, risk, data, CLI)       STATUS.md · reports/ · exports/    │
                        └───────▲───────────────────────────────▲───────────────────▲───────────┘
                                │ commits (bot)                 │ merge (validated) │ PRs (human)
 ┌──────────────────────────────┴──────────────┐   ┌────────────┴───────────┐       │
 │ GitHub Actions (deterministic, no AI)        │   │ ingest workflow        │   ┌───┴────────┐
 │ watcher.yml  every 15 min 09:15–15:45 IST    │   │ path allowlist         │   │   Human    │
 │  ingest → engine → valuation → alerts        │   │ append-only check      │   │ policy,    │
 │ eod.yml      16:20 IST                       │   │ no back-dating         │   │ capital,   │
 │  bhavcopy closes, corp actions, NAV, reports │   │ risk re-check          │   │ kill switch│
 └───────┬──────────────────────────┬───────────┘   └────────────▲───────────┘   └────────────┘
         │ Telegram                 │ API trigger (high severity)  │ push claude/* branch
         ▼                          ▼                              │
   📱 human alerts     ┌────────────────────────────────────────────┴───────────────────────┐
                       │ Claude PM — Claude Code cloud scheduled tasks (judgment)           │
                       │ premarket 08:40 · postclose 16:35 · weekly Sat · monthly · event   │
                       │ research (pm regime/screen/analyze + web) → thesis → pm buy/sell   │
                       │ journal/ · reports/weekly/ · Google Sheet dashboard                │
                       └────────────────────────────────────────────────────────────────────┘
```

## Design principles
1. **Event sourcing.** All state changes are immutable events in `state/events.jsonl`; every
   view (positions, cash, P&L, tax lots) is derived by replay (`pm/state.py`). Replay validates
   every event, so a corrupted or racing log cannot produce an impossible portfolio, and git
   history makes the record tamper-evident.
2. **Separation of judgment and mechanics.** The AI decides *what* to do; deterministic code
   decides *whether it is allowed* (risk gate) and *what actually happened* (matching engine).
   The AI cannot create fills, deposits or corporate actions, back-date orders, or edit policy.
3. **Always-on without an always-on AI.** No agent can watch the market continuously (scheduled
   AI runs are at most hourly). The watcher is cheap code on a 15-minute cron that wakes the PM
   only when judgment is needed.
4. **Broker-agnostic.** `pm/broker/base.py` and `pm/data/base.py` are the seams. Paper mode uses
   the simulated exchange; live mode needs only a broker adapter (`pm/broker/live.py` describes
   the contract). Strategy, risk, journal and analytics are unchanged.
5. **Realism over flattery.** No look-ahead (fills only on bars that start after the order),
   adverse slippage, gap-through stop fills, volume participation caps, full Indian cost stack,
   FIFO tax lots with STCG/LTCG, DP charges, corporate actions, holiday handling.

## Components
| Module | Responsibility |
|---|---|
| `pm/events.py` | event schema, ids, append-only store, agent event whitelist |
| `pm/state.py` | validating replay → cash, FIFO lots, orders, realized P&L, flows |
| `pm/engine.py` | matching engine: MARKET/LIMIT/SL/SLM/TRAIL, brackets, OCO, partial fills, expiry |
| `pm/costs.py` | STT, exchange, SEBI, stamp duty, GST, DP, brokerage |
| `pm/risk.py` | pre-trade policy gate (also run at ingest) |
| `pm/broker/` | broker interface; paper broker; live adapter contract |
| `pm/data/` | data interface; Yahoo intraday/daily; NSE bhavcopy; universe lists |
| `pm/watcher.py` | 15-minute pass: engine → snapshot → alerts → escalation → commit |
| `pm/eod.py` | official closes, corporate actions, NAV history, reports, exports |
| `pm/alerts.py`, `pm/notify.py` | alert rules, Telegram, Claude API-trigger escalation |
| `pm/research.py`, `pm/indicators.py`, `pm/sizing.py` | regime, factor screen, analysis, sizing |
| `pm/analytics.py` | TWR, XIRR, Sharpe/Sortino, drawdown, beta/alpha, index shadow, trade stats |
| `pm/ops/ingest.py`, `pm/ops/gitsync.py` | agent-branch validation/merge; git plumbing |

## Order lifecycle
`pm buy` → risk gate (CLI) → `ORDER_PLACED` on a `claude/*` branch → `pm sync` pushes →
ingest re-validates and merges → next watcher pass evaluates the order against bars that started
**after** its timestamp → `FILL` (with full cost breakdown) / `ORDER_REJECTED` / `ORDER_EXPIRED` →
bracket children (stop/target, OCO) spawned → alerts → snapshot/STATUS → EOD NAV.

Latency between decision and the engine seeing the order does not affect the fill price: the
engine fills at the first bar after the decision time, exactly as a real order sent at that
moment would have been filled.

## Concurrency
All writers to `main` (watcher, EOD, ingest, universe refresh) share the `state-writer`
concurrency group. The event log uses git's `union` merge driver; derived files are regenerated
each run. The agent only writes branches.

## Data sources
| Need | Source | Notes |
|---|---|---|
| Intraday 5-min bars | Yahoo Finance (`yfinance`) | free, unofficial, near-real-time for NSE; rate-limited, so retried |
| Official closes | NSE CM bhavcopy | used for daily marking; falls back to Yahoo |
| Universe | niftyindices.com constituents | refreshed monthly by `universe.yml` |
| Fundamentals | Yahoo `info` | best-effort; the PM supplements with web research |
| Upgrade path | Kite / Upstox / Angel One APIs | implement `MarketData` for exchange-grade data |

## Going live (real money) — checklist
1. Implement `LiveBroker` (+ optional `MarketData`) for your broker; protective stops as broker-side GTT/OCO.
2. Holdings reconciliation at EOD vs the broker's holdings API; alert on mismatch.
3. Use contract-note charges as `costs` on fills.
4. Run paper and live side by side for a few weeks; compare fills.
5. Keep the same policy gate; consider lower limits for the first months.
6. Secure secrets (broker tokens) in GitHub Secrets / Claude environment credentials only.
