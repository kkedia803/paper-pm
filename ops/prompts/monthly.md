# Monthly review (first Saturday of the month, after the weekly review)

0. **Setup** — `pip install -q -r requirements.txt` (fresh environment every run).
1. **Investor letter** — `reports/weekly/<date>-monthly-letter.md`: month and since-inception
   returns vs Nifty 50 / index shadow (TWR and XIRR), risk metrics, best/worst decisions,
   costs and taxes incurred (realized STCG/LTCG), current portfolio and outlook. Plain language:
   the investor uses this to learn. Include progress toward the stretch target (2x in ~3 years):
   where we are, the annual rate still needed, and an honest view of whether it is realistic.
   Give the investor what they need to decide on a monthly top-up (₹3,000–5,000).
2. **Process audit** — sample 5 decisions from the journal: was the documented process followed
   (thesis before entry, sizing by risk, stop set, reason recorded)? Score yourself honestly.
3. **Strategy health** — is each sleeve (core / satellite) earning its keep? Are the screen's top
   decile names outperforming? (compare last month's screen file with realised returns).
4. **Policy proposals** — any evidence-based change to limits or process, written for the human.
5. `pm sync -m "monthly review <month>"`.
