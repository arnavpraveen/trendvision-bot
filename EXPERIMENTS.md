# Experiments

One entry per change to the live strategy, newest first. Each entry: date deployed (ET), commit, the hypothesis, the exact change, the metric it should move, and — filled in on later days — the measured result and the decision (keep / revert / adjust). Judge on per-trade P&L net of commissions from `detailed_trades.csv` (column 13), compared with the baseline and the previous period, and say how many trades the judgment rests on. A handful of days is noise: under ~150 trades, a change is "inconclusive" unless it is clearly broken.

Rules for changes: at most one strategy change per day; every change has a test or backtest behind it; never two strategy changes measured over the same days; reverting is a change too and gets its own entry.

**Holdouts (since Dec 10 2026):** `research/backtest_report.txt` scores every rule on train (Feb–Jul 2026), test (Jul 31–Oct 15 2026), live-era (Oct 30 on) and **history 2023-25** (every US-listed gapper, Jan 2023–Jan 2026, ~17.6k ticker-days; `research/fetch_history.py`, one-off, already fetched). Choose rules on train only. A new rule must beat the current live rule on test, live-era AND history 2023-25, and must not lose money on history 2023-25 — a 2026-only edge has already fooled us once (Experiment 1).

**Known bias in the market-wide history (found Dec 15 2026):** `research/fetch_history.py` screens on Alpaca's *daily* high, which only covers regular hours, so `bars_hist*` (and the daily forward-test data) leave out stocks that spiked ≥30% premarket and faded below +30% after 09:30: 0% of history days vs 44% of premarket +30% gappers on the IBKR scan. Effect: premarket **shorts look worse** and premarket **longs look better** there than in reality (main rule trig2 04-0930 EOD: +$10.98/trade on history vs +$19.24 on the IBKR-scan set over the same days). Regular-hours entries at triggers ≥ +30% are unaffected. Compare windows on the unscreened sets (TV alerts, IBKR scan) too.

**Long momentum (Dec 15 2026, research only, `research/momentum.py`):** 270 long rules (buy the +25–100% run, premarket or regular hours, premarket-high breakouts; holds 5 min–EOD, stops, targets, trailing stops). None makes money on either unscreened set; the best loses ~$2/trade. Not feasible with this signal; nothing deployed.

## Baseline (before Dec 11 2026)
- Live, Nov 23 – Dec 10 2026: 714 round trips, 32% winners, −$2,006.37 total, −$2.81 per trade (≈ $100 notional each).
- Known data gaps in this period: partly filled time exits and next-morning reconcile covers were not logged, so some rows under-count covered shares.

## 2026-12-15 — Experiment 3: live challenger in regular hours + forward test of all 80 rules
- **Why:** the user asked to test more strategies at once. Experiment 2 only trades premarket (~1 fill/day), so a second rule in the empty 09:30–15:45 window adds live evidence without competing for the same entries.
- **Change:** `challenger.json` adds a second strategy in its own entry window (the bot trades whichever window contains now; windows may not overlap, else the challenger is refused at startup). Each position keeps its own hold (`exit_after_min`). Challenger = **+50% trigger, entries 09:30–15:45, cover 120 min after entry** = best of the 20 regular-hours rules over the trailing 12 full months (Dec 2025–Nov 2026: +$3,396, 8/12 months +; every year 2023–26 positive: +$3.3k/+$1.7k/+$3.1k/+$2.8k). Thin edge per trade (~$1 backtest, before the ~$0.70 live gap), many trades (~12/day backtest, fewer live).
- **Attribution:** the two strategies never share a ticker on a day (once-per-day rule). Split live P&L in `detailed_trades.csv` by `entry_time` (before 09:30 ET = Experiment 2, from 09:30 = challenger); `stop_percent` also reads `TIME:120min` for challenger rows vs `EOD_ONLY`.
- **Forward test:** `research/regime.py --forward` scores all 80 rules on every day since Dec 11 (market-wide data fetched daily) → `research/forward_report.txt`. Out-of-sample for every rule; no borrow check.
- **Judge it on:** challenger live $/trade net of fees ≥ $0 after ~100 trades → keep; below −$1/trade after 100+ trades → drop it (delete challenger.json). It is not chosen monthly; the daily task drops it if next month's main rule's window would overlap it. A new challenger only after it leads the forward test for ≥ 4 weeks and beats the current challenger there.
- **Result:** (live since the 2026-12-14 20:03 PT restart; P&L net of fees, entries from 09:30 ET)
  - Dec 15: 9 trades, −$5.48 (−$0.61/trade), 2/9 wins (COOT +$82.99, SRTM +$42.20), worst HAIN −$51.18 (entered 15:05, covered at the 15:45 EOD with the 3 other late entries). Backtest model on the same day: ~18 trades; live misses many to restrictions (201) and limits not filling. Forward test (Dec 11–15, model): challenger rule 77th of 80, −$3.83/trade (n=53). Running: n=9, −$0.61/trade, 22% win, worst −$51.18. Decision: **inconclusive** (n=9 ≪ 100), keep.

## 2026-12-11 — Experiment 2: monthly re-selected rule (replaces Experiment 1 before its first trade)
- **Why:** Experiment 1 (+50%, 04:00–09:30, hold to EOD) was +$9/trade on 2026 but −$2.30/trade on 2023–25. The user asked for period-specific rules that adapt as we go.
- **Change:** the bot reads `strategy.json` at startup (trigger %, entry window, hold). `research/regime.py` scores 80 rules (trigger +35/50/75/100% × windows 04–05, 04–07, 04–09:30, 09:30–15:45, all day × hold 30/60/120/EOD) month by month on every US-listed gapper, Jan 2023–Dec 2026 (25.6k ticker-days), and `--select` picks next month's rule = **best total over the trailing 12 months (`reselect:12`)**. Re-selected on the first daily run of each month (daily task step 4b). New: `ENTRY_START_ET`. First pick (Dec 2026 and Jan 2027): **+100% trigger, 04:00–09:30, hold to EOD**.
- **Walk-forward test** (each month chosen from earlier months only; the variant chosen on 2024, judged on Jan 2025–Dec 2026, $100/trade, $1/order, slippage calibrated on live fills):

  | 2025–26 (meta-test) | total | $/trade | months + | max DD |
  |---|---|---|---|---|
  | Experiment 1 rule, fixed | −$3,126 | −$0.96 | 8/24 | $5,656 |
  | best rule on 2023–24, fixed (in-sample for 2024) | +$12,722 | +$3.33 | 19/24 | $1,298 |
  | **reselect:12 (live)** | **+$12,472** | **+$5.73** | **21/24** | **$936** |
  | reselect:3 | +$10,659 | +$4.31 | 19/24 | $610 |
  | hindsight best each month (ceiling) | +$24,061 | +$8.26 | 24/24 | $0 |

  Re-selecting every 1–3 months chases noise (more switches, no better). Staying flat when nothing worked ("gate"/"+flat") never helped. The current pick alone is positive every year: 2023 +$9.99/trade (n=287), 2024 +$8.04 (551), 2025 +$6.91 (661), 2026 +$11.51 (738); ~2.8 trades/day.
- **Caveats:** the universe isn't shortability-filtered (live can't borrow some names; on live days the unfilled ones were the better trades), the model has run ~$0.70/trade optimistic vs live, and the worst backtest trade is −$1,473 on $100 (no stop; a +100% gapper that keeps running). The backtest also fills at any later bar in the window that trades ≥0.97× the trigger; the bot gives up on an entry after ~30–90 s and never retries, so live will miss some backtest fills.
- **Judge it on:** live $/trade net of fees vs the baseline −$2.81 and an expected ~+$4–5 (backtest minus the calibration gap and borrow misses). Inconclusive before ~60 trades (~4 weeks at ~3/day). Revert to research if it's below −$2/trade after 60+ trades, or if one tail trade exposes a sizing/borrow problem. Monthly rule switches are part of this experiment, not new ones; log each month's pick here.
- **Monthly picks:** Dec 2026 → trig2 04-0930 holdEOD.
- **Result:** (live since the 2026-12-10 23:14 PT restart; P&L net of fees)
  - Dec 11: 1 trade (GNLN, short $1.19 at 08:32 ET → EOD cover $1.10), +$7.27. Running: n=1, +$7.27/trade, 1/1 wins, worst +$7.27. Other signals didn't fill: PASW, BRNX restricted (201); TRNR (two tries), NXAT no locate fill below limit. Decision: **inconclusive** (n=1 ≪ 60), keep.
  - Dec 14: 0 trades. One signal (FFAI +100% at 04:00 ET, $0.18), two DAY-limit tries at $0.1724 that didn't fill (price below limit). Running: n=1, +$7.27/trade, 1/1 wins, worst +$7.27. Health OK (scanner live all day, no errors, only ABPO/QH open). Decision: **inconclusive**, keep.
  - Dec 15: 1 trade (SPWH, short $2.77 at 04:00 ET → EOD cover $2.69), +$0.89. BZAI (5 DAY-limit tries) and CDT didn't fill below the limit; AUUD, EJH, CGTL, ZBAO, PPCB, YAAS restricted (201). Running: n=2, +$4.08/trade, 2/2 wins, worst +$0.89. Forward test (Dec 11–15, model): live rule 28th of 80, +$15.82/trade (n=8). Health OK (Gateway dropped at 17:15 PT, bot reconnected 12 s later; all shorts covered, BUY=SELL per ticker; only ABPO/QH open). Decision: **inconclusive**, keep.

## 2026-12-11 — Experiment 1: premarket +50% gappers, held to the EOD cover (superseded by Experiment 2 before trading)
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
