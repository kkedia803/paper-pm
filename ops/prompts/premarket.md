# Pre-market session (weekdays ~08:40 IST)

Goal: decide today's orders before the 09:15 open, from a clear view of the market and the book.

0. **Setup** — `pip install -q -r requirements.txt` (fresh environment every run).
1. **Context** — Read `CLAUDE.md`,
   `docs/INVESTMENT_PROCESS.md`, the latest `reports/daily/*.md`, yesterday's postclose journal
   and `journal/lessons.md`.
2. **Gate** — `pm status`. If `policy.profile` is unset, or trading is paused, do research only.
3. **Market context** — `pm regime`; web-search overnight global cues (US close, Asia, crude,
   USD/INR, US 10y), GIFT Nifty indication, FII/DII flows, and today's India calendar
   (results, RBI/MPC, macro data, index rebalances, F&O expiry).
4. **Book review** — for every holding: news/results since last session (web search), thesis
   still valid? (`journal/theses/<SYM>.md`), stop distance, weight vs limits (`pm check`).
   Exits: thesis broken → sell; event risk (results today) → decide hold/trim per the playbook.
5. **New ideas** (only if the process calls for capital deployment — see INVESTMENT_PROCESS §3):
   candidates come from the latest weekly screen (`research/`) or `pm screen`. For each
   finalist: `pm analyze`, web research (latest results, guidance, management commentary,
   valuation vs history/peers, red flags: pledging, governance, dilution). Write/refresh the
   thesis file with entry, stop, target, invalidation, and position size from `pm size`.
6. **Orders** — use `--dry-run` first, then place. Prefer LIMIT orders near the previous close
   for entries (DAY validity); bracket every stock buy with a stop (and target if the thesis
   has one). Never chase a gap > 3% at the open.
7. **Journal** — `pm journal premarket`, fill it in (regime, cues, book review, decisions and
   rejected ideas with reasons).
8. **Commit** — `pm sync -m "premarket YYYY-MM-DD: <n> orders"`. Verify the push succeeded.
