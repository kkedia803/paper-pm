# Weekly review (Saturday ~10:15 IST)

Goal: step back, refresh the opportunity set, rebalance, and report to the investor.

0. **Setup** — `pip install -q -r requirements.txt` (fresh environment every run).
1. **Performance** — `pm perf`: week / since inception vs Nifty 50 and vs the index-shadow
   portfolio; Sharpe, drawdown, hit rate, cost drag, turnover. Be explicit about whether active
   management is adding value so far.
2. **Regime** — `pm regime`; decide the target equity exposure for next week per
   INVESTMENT_PROCESS §2.
2b. **News and events** — `pm news digest`; review the week's red flags (`pm news show SYMBOL --days 7` per holding), upcoming results dates (`pm news calendar`), and prune/extend `research/watchlist.txt`.
3. **Screen** — `pm screen --universe nifty500 --top 40 --json` → save a dated summary to
   `research/screens/<date>.md` (top names, sector clustering, breadth stats). Shortlist ≤ 5
   for deep research next week; record why others were rejected.
4. **Portfolio construction** — compare sleeves (core ETFs / satellite stocks / cash) with
   `policy.allocation` targets; rebalance if outside the band (orders placed Monday premarket,
   or now as DAY orders for Monday's session).
5. **Thesis review** — re-read every thesis; downgrade/exit anything whose original reason is
   gone ("would I buy it today at this price?").
6. **Lessons** — review the week's journal entries; consolidate recurring lessons into
   `journal/lessons.md` and, if a rule change is warranted, write a proposal (for the human) in
   `reports/weekly/<date>.md` under "Policy proposals".
7. **Report** — write `reports/weekly/<date>.md`: performance table, what happened, what we
   did and why, current positioning, risks, next week's plan, policy proposals.
8. **Commit** — `pm sync -m "weekly review <date>"`.
