# Experiments

One entry per change to the live strategy, newest first. Each entry: date deployed (ET), commit, the hypothesis, the exact change, the metric it should move, and — filled in on later days — the measured result and the decision (keep / revert / adjust). Judge on per-trade P&L net of commissions from `detailed_trades.csv` (column 13), compared with the baseline and the previous period, and say how many trades the judgment rests on. A handful of days is noise: under ~150 trades, a change is "inconclusive" unless it is clearly broken.

Rules for changes: at most one strategy change per day; every change has a test or backtest behind it; never two strategy changes measured over the same days; reverting is a change too and gets its own entry.

## Baseline (before Dec 11 2026)
- Live, Nov 23 – Dec 10 2026: 714 round trips, 32% winners, −$2,006.37 total, −$2.81 per trade (≈ $100 notional each).
- Known data gaps in this period: partly filled time exits and next-morning reconcile covers were not logged, so some rows under-count covered shares.

## 2026-12-11 — bug fixes, no strategy change (commit: see `git log`)
- Exits: a time exit that ends partly filled now logs its fill and re-arms; an unfilled time exit is cancelled and re-placed after 60 s with a wider buffer (2%, 4%, 6%…).
- EOD: never covers more than is still short (was able to double-cover and leave the account long).
- Orphan shorts (fill lost on reconnect, late entry fill, EOD cover cancelled at the close, restart) are adopted after two sightings and covered by the logged time exit, premarket included, instead of an unlogged market order at 09:30.
- Restart mid-session no longer shorts every stock already on the scan; stale exit ids are cleared for positions carried from an earlier day; the stop can't fire after a time exit.
- Expect: no `EOD sell Cancelled … reconciliation will handle` positions left unlogged, no longs from double covers, trade_log BUY qty = SELL qty per ticker per day (except adopted carry-overs, covered the next morning).
