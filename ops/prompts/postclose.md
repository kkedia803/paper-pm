# Post-close session (weekdays ~16:35 IST, after the EOD job)

Goal: review the day, maintain risk, learn, and update the dashboard.

0. **Setup** — `pip install -q -r requirements.txt` (fresh environment every run).
1. **Context** — read `CLAUDE.md`; read today's `reports/daily/<date>.md` (generated at 16:20)
   and today's premarket journal. If the daily report is missing, run `pm status` and note it.
1b. **News digest** — `pm news digest`: anything new on holdings since this morning (filings and results often come after 15:30). Plan responses before tomorrow's session.
2. **Execution review** — `pm orders --all` (today), `pm trades`: did fills match intent?
   Slippage vs plan? Any rejections or expiries — why? Re-place only if the reason still holds.
3. **Risk maintenance** — `pm check`. For each holding:
   - raise stops per the trailing rules in INVESTMENT_PROCESS §5 (never lower them);
   - flag positions near stops or overweight;
   - results/events tomorrow? plan the response now.
4. **Closed trades** — for every position closed today, append a post-mortem to its thesis file
   (entry vs exit, what worked, what didn't, was the process followed?) and one line to
   `journal/lessons.md` if there is a generalisable lesson.
5. **Journal** — `pm journal postclose`: P&L attribution (which positions drove the day vs
   Nifty), decisions taken, open questions for tomorrow.
6. **Dashboard** — update the Google Sheet from `exports/*.csv` (CLAUDE.md §6).
7. **Commit** — `pm sync -m "postclose YYYY-MM-DD"`.
