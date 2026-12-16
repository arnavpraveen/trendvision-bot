"""Research only (nothing trades this): do LONG momentum rules on the same gappers make money?

Same universe, data, fees ($1/order), $100/trade and live-calibrated slippage (always against us) as regime.py,
with backtest.simulate(side="long"). Grid: trigger x entry window (incl. breakout of the premarket high after
09:30) x exit (time holds, stop+target, trailing stop) = 270 rules. Choose on 2023-24, judge on 2025-26, plus the
same monthly walk-forward test as regime.py (reselect:12 = best trailing-12-month rule).

Result (Dec 15 2026): no long rule makes money on the two unscreened sets (TrendVision alerts Feb-Oct 2026, IBKR
scan Oct 30 on); the best loses ~$2/trade. The +25% premarket longs that look good on bars_hist* are an artifact: that
screen (Alpaca daily high = regular hours only) drops the stocks that spiked premarket and faded (44% of premarket
+30% gappers on the IBKR scan, 0% in bars_hist*).

Run on the host from ~/srv/tradingbot:  venv_bot/bin/python research/momentum.py  -> research/momentum_report.txt
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backtest as bt  # noqa: E402
import regime  # noqa: E402

R = bt.R
WINDOWS = {"04-0930": (240, 570, False), "0930-1100": (570, 660, False), "0930-1545": (570, 945, False),
           "all": (240, 945, False), "0930-1100 pmh": (570, 660, True), "0930-1545 pmh": (570, 945, True)}
EXITS = {"hold5": dict(hold=5), "hold15": dict(hold=15), "hold30": dict(hold=30), "hold60": dict(hold=60),
         "EOD": dict(hold=None), "sl10 tp20": dict(hold=None, sl=.10, tp=.20),
         "sl5 tp10 60m": dict(hold=60, sl=.05, tp=.10), "trail10": dict(hold=None, trail=.10),
         "trail5 60m": dict(hold=60, trail=.05)}
LONG = {f"L trig{t:g} {w} {x}": dict(side="long", trig=t, start=a, end=b, pmh=p, **ex)
        for t in (1.25, 1.35, 1.5, 1.75, 2.0) for w, (a, b, p) in WINDOWS.items() for x, ex in EXITS.items()}
META = {f"L trig{t:g} {w} {x}": (w, x) for t in (1.25, 1.35, 1.5, 1.75, 2.0) for w in WINDOWS for x in EXITS}


def self_check():
    """Long side mirrors the short side: a run-up pays the long, a drop stops it out."""
    m = np.arange(240, 300)
    up = np.linspace(1.3, 2.0, len(m))
    e = dict(m=m, o=up, h=up * 1.01, l=up * 0.99, c=up, pc=1.0, src="x")
    lo = bt.simulate("2024-01-02", "X", e, side="long", trig=1.25, hold=None)
    sh = bt.simulate("2024-01-02", "X", e, trig=1.25, hold=None)
    assert lo["pnl"] > 0 > sh["pnl"], (lo, sh)
    dn = up[::-1].copy()
    e2 = dict(m=m, o=dn, h=dn * 1.01, l=dn * 0.99, c=dn, pc=1.0, src="x")
    st = bt.simulate("2024-01-02", "X", e2, side="long", trig=1.25, hold=None, sl=0.10)
    assert st["why"] == "stop" and st["pnl"] < 0, st
    pm = dict(m=np.array([500, 560, 575, 580]), o=np.array([1.5, 1.9, 1.6, 2.0]), h=np.array([1.5, 2.0, 1.7, 2.1]),
              l=np.array([1.5, 1.8, 1.6, 1.95]), c=np.array([1.5, 1.9, 1.6, 2.05]), pc=1.0, src="x")
    b = bt.simulate("2024-01-02", "X", pm, side="long", trig=1.25, start=570, pmh=True, hold=None)
    assert b["entry_min"] == 580, b   # waits for the break of the 2.00 premarket high


def main():
    self_check()
    _ev = bt.load_events()                     # only to calibrate slippage on live fills, as regime.py does
    calib_txt, _ = bt.calibrate(_ev)
    del _ev
    files = [(p, "hist") for p in sorted(R.glob("bars_hist*/20*.csv"))]
    regime.EV = bt.load_events(cache=R / "events_mkt.pkl", files=files)
    # ponytail: short side checked unchanged vs the pre-edit simulator (same trades and P&L, Dec 15)
    regime.RULES = LONG
    tot, cnt = regime.monthly_table()
    tot, cnt = tot.loc[:, tot.columns < "2026-12"], cnt.loc[:, cnt.columns < "2026-12"]   # full months only

    yr = lambda df, a, b: df.loc[:, (df.columns >= a) & (df.columns < b)].sum(axis=1)
    t = pd.DataFrame({"23-24 total$": yr(tot, "2023", "2025"), "23-24 n": yr(cnt, "2023", "2025"),
                      "25-26 total$": yr(tot, "2025", "2027"), "25-26 n": yr(cnt, "2025", "2027")})
    t["23-24 $/tr"] = t["23-24 total$"] / t["23-24 n"].where(t["23-24 n"] > 0)
    t["25-26 $/tr"] = t["25-26 total$"] / t["25-26 n"].where(t["25-26 n"] > 0)
    t["25-26 months+"] = (tot.loc[:, tot.columns >= "2025"] > 0).sum(axis=1).astype(str) + "/23"
    for y in ("2023", "2024", "2025", "2026"):
        t[y] = yr(tot, y, str(int(y) + 1))
    t["tr/day"] = (t["23-24 n"] + t["25-26 n"]) / len(sorted({k[0] for k in regime.EV if k[0] < "2026-12"}))
    pick = t.sort_values("23-24 total$", ascending=False)

    regime.LIVE = pick.index[0]                 # "fixed" baseline in the walk-forward = best long rule on 2023-24
    wf = regime.walk_forward(tot, cnt)
    pd.set_option("display.width", 250)
    pos = (t["25-26 total$"] > 0).mean()
    L = [calib_txt, "",
         f"LONG momentum, {len(LONG)} rules, every US-listed gapper 2023-01..2026-11 ({len(regime.EV)} ticker-days). "
         f"Chosen on 2023-24, judged on 2025-26. {100 * pos:.0f}% of rules made money in 2025-26.",
         "\n== Top 15 long rules by 2023-24 total (the selection), with their 2025-26 holdout ==\n"
         + pick.head(15).round(2).to_string(),
         "\n== Top 15 long rules by 2025-26 total (hindsight: for spotting families, not for picking) ==\n"
         + t.sort_values("25-26 total$", ascending=False).head(15).round(2).to_string(),
         "\n== By exit, median over rules: 2025-26 $/trade ==\n"
         + t.groupby(lambda r: META[r][1])["25-26 $/tr"].median().round(2).sort_values().to_string(),
         "\n== By entry window, median over rules: 2025-26 $/trade ==\n"
         + t.groupby(lambda r: META[r][0])["25-26 $/tr"].median().round(2).sort_values().to_string(),
         "\n== Walk-forward over the long rules (variant chosen on 2024, judged on 2025-26) ==\n"
         + regime.summary(wf).round(2).to_string()]
    (R / "momentum_report.txt").write_text("\n".join(L) + "\n")
    print("\n".join(L))


if __name__ == "__main__":
    main()
