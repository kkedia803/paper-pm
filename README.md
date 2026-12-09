# paper-pm

An autonomous, policy-guarded **portfolio manager for Indian equities (NSE)**. Claude is the
PM; deterministic code is the exchange, the risk desk and the back office. It runs on paper money
today, built so that the only change needed for real money is a broker adapter.

**Live status → [STATUS.md](STATUS.md)** · Architecture → [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) ·
Process → [docs/INVESTMENT_PROCESS.md](docs/INVESTMENT_PROCESS.md) · Setup → [docs/SETUP.md](docs/SETUP.md) ·
PM manual → [CLAUDE.md](CLAUDE.md)

## What it does
- **Watches the market every 15 minutes** (GitHub Actions, no AI): fills orders against live NSE
  prices, runs stop-losses / trailing stops / targets, values the book, alerts you on Telegram,
  and **wakes the Claude PM** when something needs judgment.
- **Thinks on a schedule** (Claude Code scheduled tasks): pre-market plan, post-close review,
  weekly review and monthly investor letter — with research, written theses and a journal.
- **Enforces an investment policy in code**: position, sector and risk-per-trade limits,
  mandatory stops, cash floor, anti-churn, drawdown brake, liquidity and universe filters.
  The AI cannot bypass it, back-date orders, forge fills or edit the policy.
- **Simulates realistically**: no look-ahead, slippage, gap-through stops, volume caps, the full
  Indian cost stack (STT, stamp duty, exchange/SEBI fees, GST, DP charges), FIFO tax lots
  (STCG/LTCG), corporate actions, holidays.
- **Measures honestly**: TWR, XIRR, Sharpe/Sortino, drawdown, beta/alpha vs Nifty 50, and an
  "index shadow" showing what simply buying the Nifty would have returned.

## Quick start
```bash
pip install -r requirements.txt
python -m pm init --capital 10000          # open the paper account (human)
python -m pm regime                        # market regime
python -m pm screen --universe nifty500    # factor screen
python -m pm analyze INFY                  # deep dive
python -m pm size INFY --stop 1450         # risk-based size
python -m pm buy INFY 1 --limit 1520 --stop-loss 1450 --target 1700 --reason "..." --dry-run
python -m pm status                        # live portfolio
python -m pm perf                          # analytics
python -m pytest -q                        # tests
```

## How the pieces fit
```
Claude PM (scheduled)  ──orders + journal──▶  claude/* branch ──ingest (validate)──▶ main
                                                                                    │
GitHub Actions watcher (15 min) ◀───────────── state/events.jsonl ◀─────────────────┘
   └─ fills · stops · valuation · alerts ──▶ Telegram  ──high severity──▶ wakes Claude PM
GitHub Actions EOD (16:20 IST) ──▶ NAV history · daily report · dashboard exports
```

## Repository layout
```
pm/            engine, risk gate, data, watcher, EOD, analytics, research, CLI
config/        settings.yaml (mechanics) · policy.yaml (investment policy) · universe/
state/         events.jsonl (source of truth) · snapshot.json · nav.csv · alerts.jsonl
journal/       PM reasoning: daily notes, theses/, lessons.md, templates/
research/      saved screens and deep dives
reports/       daily/ (generated) · weekly/ (PM-written)
exports/       CSVs mirrored to the Google Sheet dashboard
ops/prompts/   scheduled-session playbooks
docs/          architecture · setup · investment process
.github/       watcher · eod · ingest · ci · universe workflows
```

_Paper trading for learning and research. Not investment advice._
