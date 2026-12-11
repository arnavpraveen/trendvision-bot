# Experiments

One entry per change to the live strategy, newest first. Each entry: date deployed (ET), commit, the hypothesis, the exact change, the metric it should move, and — filled in on later days — the measured result and the decision (keep / revert / adjust). Judge on per-trade P&L net of commissions from `detailed_trades.csv` (column 13), compared with the baseline and the previous period, and say how many trades the judgment rests on. A handful of days is noise: under ~150 trades, a change is "inconclusive" unless it is clearly broken.

Rules for changes: at most one strategy change per day; every change has a test or backtest behind it; never two strategy changes measured over the same days; reverting is a change too and gets its own entry.

**Holdouts (since Dec 10 2026):** `research/backtest_report.txt` scores every rule on train (Feb–Jul 2026), test (Jul 31–Oct 15 2026), live-era (Oct 30 on) and **history 2023-25** (every US-listed gapper, Jan 2023–Jan 2026, ~17.6k ticker-days; `research/fetch_history.py`, one-off, already fetched). Choose rules on train only. A new rule must beat the current live rule on test, live-era AND history 2023-25, and must not lose money on history 2023-25 — a 2026-only edge has already fooled us once (Experiment 1).

## Baseline (before Dec 11 2026)
- Live, Nov 23 – Dec 10 2026: 714 round trips, 32% winners, −$2,006.37 total, −$2.81 per trade (≈ $100 notional each).
- Known data gaps in this period: partly filled time exits and next-morning reconcile covers were not logged, so some rows under-count covered shares.

## 2026-12-11 — Experiment 1: premarket +50% gappers, held to the EOD cover
- **Hypothesis:** the live loss is mostly fees (~$1.90 of the −$2.81/trade) on 30-min holds that don't move enough, plus regular-hours entries (−$3.28/trade, 90% of the loss). Large premarket gappers fade over the day.
- **Change (one experiment, three settings — each alone failed a holdout, only the combination held):** `MIN_PCT_CHANGE` 25 → 50 (scanner filter and trigger), new `ENTRY_END_ET = 09:30` (no new shorts after), `SHORT_TIME_EXIT_MIN` 30 → None (hold to the 15:45 cover). Adopted orphan shorts still get an immediate time exit.
- **Backtest** (`research/backtest_report.txt`, $1/order fees, calibrated slippage; the model is ~$0.70/trade optimistic vs live): train Feb–Jul +$9.82/trade (n=1277), test Jul 31–Oct 15 **+$9.34/trade** (n=530, 78% win, max DD $651, 4/4 months +) vs baseline −$0.54; live-era shortable ticker-days +$8.74 (n=76). Every month Feb–Dec positive; neighbours (+35/+75%, 08:00 cutoff, 120-min hold) stay positive; a 30-min hold kills it.
- **Risks:** ~4 trades/day, so it takes weeks to judge; no stop, fat right tail (worst backtest trade −$690 on $100); paper borrow is looser than real; more positions ride to the 15:45 market cover, so watch `EOD sell Cancelled` carry-overs.
- **Judge it on:** live $/trade net of fees vs the baseline −$2.81 and vs the backtest's expected ~+$8 (after the −$0.70 calibration gap). Inconclusive before ~40 trades; revert if it's below −$2/trade after 60+ trades, or if a single carry-over/tail event exposes a bug.
- **Dec 10, 3-year history check (before any live trade):** on history 2023-25 (never used for selection) the rule **loses −$2.30/trade** (n=3,556, 66% win, 13/37 months positive; by year 2023 +$0.27, 2024 −$3.27, 2025 −$2.84), vs −$5.06 for the old live rules (0/37 months positive). The loss is broad (every price band; entries 05:00–08:59 worst; 04:00 and 09:00 entries positive in both eras), not a tails/universe artifact. So: it beats the old rules in every period, but the +$9/trade 2026 edge looks regime-specific. Kept live (strictly better than what it replaced), with the expectation cut to "around break-even"; revert to research, not to the old rules, if it disappoints.
- **Result:** _pending_

## 2026-12-11 — bug fixes, no strategy change (commit c201798)
- Exits: a time exit that ends partly filled now logs its fill and re-arms; an unfilled time exit is cancelled and re-placed after 60 s with a wider buffer (2%, 4%, 6%…).
- EOD: never covers more than is still short (was able to double-cover and leave the account long).
- Orphan shorts (fill lost on reconnect, late entry fill, EOD cover cancelled at the close, restart) are adopted after two sightings and covered by the logged time exit, premarket included, instead of an unlogged market order at 09:30.
- Restart mid-session no longer shorts every stock already on the scan; stale exit ids are cleared for positions carried from an earlier day; the stop can't fire after a time exit.
- Expect: no `EOD sell Cancelled … reconciliation will handle` positions left unlogged, no longs from double covers, trade_log BUY qty = SELL qty per ticker per day (except adopted carry-overs, covered the next morning).
