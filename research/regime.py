"""Do period-specific (re-selected) rules beat one fixed rule? Walk-forward test on one consistent universe:
every US-listed gapper, Jan 2023 - Dec 2026 (research/bars_histx*, from fetch_history.py, screened on extended-hours highs).

1. P&L of every rule in RULES for every month (research/regime_monthly.csv).
2. Walk-forward strategies that decide month m using months < m only:
     fixed:<rule>      one rule all along (the live Experiment 1 rule; the best rule on 2023-24)
     reselect:L        trade the rule with the best total P&L over the trailing L months
     reselect+flat:L   same, but stay flat when that best trailing total is <= 0
     gate:L            the Experiment 1 rule, traded only when its own trailing L-month total > 0
   Variants are compared on 2024 (meta-train: pick L there) and judged on 2025-01..2026-12 (meta-test).
3. `--select` prints strategy.json for next month: the reselect:12 pick (chosen on 2024, the meta-train year).
4. `--forward` scores all 80 rules on days from FWD_START on (after the rules were chosen): a forward test,
   research/forward_report.txt. The daily task fetches each new day first.
New days: fetch_history.py LAST_FETCHED_DAY END xYYMMDD adds research/bars_histxYYMMDD/; every bars_histx*/ is used
(the old bars_hist*/ without the x were screened on regular-hours highs and miss premarket faders: don't use).
Slippage is calibrated on live fills exactly as backtest.py does; fees $1/order, $100 per trade.

Run on the host from ~/srv/tradingbot:  venv_bot/bin/python research/regime.py [--select]
"""
import sys
import json
import multiprocessing
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backtest as bt  # noqa: E402

R = bt.R
WINDOWS = {"04-05": (240, 300), "04-07": (240, 420), "04-0930": (240, 570), "0930-1545": (570, 945), "all": (240, 945)}
PICK = "reselect:12"   # the variant the bot trades (best on 2024; EXPERIMENTS.md Experiment 2)
RULES = {f"trig{t:g} {w} hold{h or 'EOD'}": dict(trig=t, start=a, end=b, hold=h)
         for t in (1.35, 1.5, 1.75, 2.0) for w, (a, b) in WINDOWS.items() for h in (30, 60, 120, None)}
LIVE = "trig1.5 04-0930 holdEOD"   # Experiment 1's rule: the fixed baseline (the live rule is in strategy.json)
LS = (1, 2, 3, 6, 12)
FWD_START = "2026-12-11"   # first session after Experiment 2's rules were chosen
EV = None


def _monthly(name):
    t = bt.run(EV, list(EV), **RULES[name])
    g = t.groupby(t["day"].str[:7])["pnl"]
    return name, g.sum(), g.size()


def _forward(name):
    t = bt.run(EV, [k for k in EV if k[0] >= FWD_START], **RULES[name])
    return name, len(t), (t["pnl"].sum() if len(t) else 0.0), (t["pnl"].min() if len(t) else 0.0)


def forward_report():
    with multiprocessing.get_context("fork").Pool(8) as p:
        d = pd.DataFrame(p.map(_forward, RULES), columns=["rule", "n", "total$", "worst$"]).set_index("rule")
    d["$/trade"] = d["total$"] / d["n"].where(d["n"] > 0)
    live = {json.loads((R.parent / f).read_text()).get("rule"): tag for f, tag in
            (("strategy.json", "LIVE"), ("challenger.json", "CHALLENGER")) if (R.parent / f).exists()}
    d[""] = [live.get(r, "") for r in d.index]
    days = sorted({k[0] for k in EV if k[0] >= FWD_START})
    txt = (f"Forward test since {FWD_START}: {len(days)} days ({days[0] if days else '-'}..{days[-1] if days else '-'}), "
           f"all {len(RULES)} rules, same model as the backtest (no borrow check).\n"
           + d.sort_values("total$", ascending=False).round(2).to_string())
    (R / "forward_report.txt").write_text(txt + "\n")
    print(txt)


def monthly_table():
    with multiprocessing.get_context("fork").Pool(8) as p:   # workers inherit EV (macOS defaults to spawn)
        res = p.map(_monthly, RULES)
    tot = pd.DataFrame({n: s for n, s, _ in res}).T.fillna(0.0)
    cnt = pd.DataFrame({n: c for n, _, c in res}).T.fillna(0).astype(int)
    return tot, cnt


def walk_forward(tot, cnt):
    """{strategy: DataFrame(month, rule, pnl, n)} using only months before each traded month."""
    months = list(tot.columns)
    out = {}
    first = 12   # every strategy starts trading after 12 months of history (2024-01), so all are comparable
    in_sample = tot[months[:24]].sum(axis=1)   # 2023-24
    fixed = {"fixed:Exp 1 rule": LIVE, "fixed:best on 2023-24 (in-sample in 2024)": in_sample.idxmax()}
    for name, rule in fixed.items():
        out[name] = [(m, rule, tot.at[rule, m], cnt.at[rule, m]) for m in months[first:]]
    for L in LS:
        for flat in (False, True):
            rows = []
            for i in range(first, len(months)):
                trail = tot[months[i - L:i]].sum(axis=1)
                rule = trail.idxmax()
                if flat and trail[rule] <= 0:
                    rows.append((months[i], "flat", 0.0, 0))
                else:
                    rows.append((months[i], rule, tot.at[rule, months[i]], cnt.at[rule, months[i]]))
            out[f"reselect{'+flat' if flat else ''}:{L}"] = rows
        rows = []
        for i in range(first, len(months)):
            on = tot.loc[LIVE, months[i - L:i]].sum() > 0
            rows.append((months[i], LIVE if on else "flat", tot.at[LIVE, months[i]] if on else 0.0,
                         cnt.at[LIVE, months[i]] if on else 0))
        out[f"gate:{L}"] = rows
    oracle = [(m, tot[m].idxmax(), tot[m].max(), cnt.at[tot[m].idxmax(), m]) for m in months[first:]]
    out["(oracle: best rule each month, hindsight)"] = oracle
    return {k: pd.DataFrame(v, columns=["month", "rule", "pnl", "n"]) for k, v in out.items()}


def summary(wf):
    rows = {}
    for k, d in wf.items():
        r = {}
        for lab, sel in (("2024 (meta-train)", d["month"] < "2025"), ("2025-26 (meta-test)", d["month"] >= "2025")):
            x = d[sel]
            n = x["n"].sum()
            cum = x["pnl"].cumsum()
            r[f"{lab} total$"] = x["pnl"].sum()
            r[f"{lab} $/trade"] = x["pnl"].sum() / n if n else 0.0
            r[f"{lab} months+"] = f"{(x['pnl'] > 0).sum()}/{(x['n'] > 0).sum()}"
            r[f"{lab} maxDD$"] = (cum.cummax().clip(lower=0) - cum).max()
        r["switches"] = int((d["rule"] != d["rule"].shift()).sum() - 1)
        rows[k] = r
    return pd.DataFrame(rows).T


def main():
    global EV
    _ev = bt.load_events()                      # the standard set, only to calibrate slippage on live fills
    calib_txt, _ = bt.calibrate(_ev)
    del _ev
    files = [(p, "hist") for p in sorted(R.glob("bars_histx*/20*.csv"))]
    EV = bt.load_events(cache=R / "events_mktx.pkl", files=files)
    if "--forward" in sys.argv:
        return forward_report()
    tot, cnt = monthly_table()
    tot.round(2).to_csv(R / "regime_monthly.csv")
    wf = walk_forward(tot, cnt)
    if "--select" in sys.argv:   # what to trade next month, by each strategy, from all months so far
        nxt = pd.Timestamp.now(tz="America/New_York").to_period("M")   # the month to trade: only full months before it
        tot, cnt = tot.loc[:, tot.columns < str(nxt)].copy(), cnt.loc[:, cnt.columns < str(nxt)].copy()
        tot[str(nxt)], cnt[str(nxt)] = 0.0, 0
        name = walk_forward(tot, cnt)[PICK].iloc[-1]["rule"]
        r, hhmm = RULES[name], lambda m: f"{m // 60:02d}:{m % 60:02d}"
        print(json.dumps(dict(rule=name, trig_pct=round(100 * (r["trig"] - 1)), entry_start=hhmm(r["start"]),
                              entry_end=hhmm(r["end"]), hold_min=r["hold"], month=str(nxt))))
        return
    pd.set_option("display.width", 250)
    L = [calib_txt, "", f"Universe: every US-listed gapper (warrants/units/rights dropped), {tot.columns[0]}..{tot.columns[-1]}, "
         f"{len(EV)} ticker-days that touched +25%. {len(RULES)} rules (trigger x entry window x hold). "
         "Strategies trade from 2024-01; each month uses only earlier months.",
         "\n== Walk-forward (choose the variant on 2024, judge it on 2025-26) ==\n" + summary(wf).round(2).to_string()]
    per_year = tot.T.groupby(lambda m: m[:4]).sum().T
    best = per_year.sort_values("2025", ascending=False).head(12)
    L.append("\n== Rules by year, total $ (top 12 by 2025; the live rule below) ==\n"
             + pd.concat([best, per_year.loc[[LIVE]]]).round(0).to_string())
    for k in ("reselect:3", "reselect+flat:3", "gate:3"):
        L.append(f"\n== {k} month by month ==\n" + wf[k].round(2).to_string(index=False))
    (R / "regime_report.txt").write_text("\n".join(L) + "\n")
    print("\n".join(L))


if __name__ == "__main__":
    main()
