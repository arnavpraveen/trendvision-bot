"""Research only (nothing trades this): can LONG momentum on the scanner's gappers make money?

v2 (Dec 16 2026), wider than v1: 600 intraday long rules = entry type (trigger cross, premarket-high breakout,
flag breakout = new high of day after 15/30 min without one, 5%/10% dip buy, VWAP reclaim) x entry window x trigger
(+25/50/100%) x filter (none / price >= $1 and >= $1M traded before entry) x exit (15/60 min, EOD, stop 10% +
target 20%, 10% trailing stop), plus 18 day-2 continuation rules (strong close -> hold overnight / buy the next open).

Judged on three sets that don't share the regular-hours screen bias:
  hist   every US-listed gapper 2023-01..2026-12, screened on extended-hours highs (bars_histx, fetch_history.py x);
         choose on 2023-24, judge on 2025-26 (+ the regime.py monthly walk-forward)
  TV     TrendVision-alerted tickers, Feb-Oct 2026 (bars_alpaca)
  IBKR   the live IBKR scan's tickers, Oct 30 2026 on (research/bars_live)
Same fees ($1/order), $100/trade and live-calibrated slippage (always against us) as the short research.
v1 finding (Dec 15): the +25% premarket longs that looked good on the old bars_hist were a screen artifact.

Run on the host from ~/srv/tradingbot:
  venv_bot/bin/python research/momentum.py            all three sets -> research/momentum_report.txt
  venv_bot/bin/python research/momentum.py --honest   TV + IBKR only (no bars_histx needed)
"""
import multiprocessing
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backtest as bt  # noqa: E402
import regime  # noqa: E402

R = bt.R
ENTRIES = {"cross": {}, "pmh": dict(pmh=True), "flag15": dict(hod=15), "flag30": dict(hod=30),
           "dip5": dict(pullback=.05), "dip10": dict(pullback=.10), "vwap": dict(vwap=True)}
WINDOWS = {"04-0930": (240, 570), "0930-1100": (570, 660), "0930-1545": (570, 945)}
FILTERS = {"any": {}, "liquid": dict(min_px=1.0, min_dvol=1e6)}
EXITS = {"hold15": dict(hold=15), "hold60": dict(hold=60), "EOD": dict(hold=None),
         "sl10 tp20": dict(hold=None, sl=.10, tp=.20), "trail10": dict(hold=None, trail=.10)}
LONG, META = {}, {}
for en, ea in ENTRIES.items():
    for w, (a, b) in WINDOWS.items():
        if en == "pmh" and a < 570:
            continue   # a premarket-high breakout only exists after 09:30
        for t in (1.25, 1.5, 2.0):
            for f, fa in FILTERS.items():
                for x, xa in EXITS.items():
                    name = f"L {en} trig{t:g} {w} {f} {x}"
                    LONG[name] = dict(side="long", trig=t, start=a, end=b, **ea, **fa, **xa)
                    META[name] = dict(entry=en, window=w, trig=t, filter=f, exit=x)
SETS = {}   # name -> (events, keys); filled in main(), read by forked workers


def self_check():
    """Long side mirrors the short side; the new entry types wait for their setup."""
    m = np.arange(240, 300)
    up = np.linspace(1.3, 2.0, len(m))
    e = dict(m=m, o=up, h=up * 1.01, l=up * 0.99, c=up, v=np.full(len(m), 1e5), pc=1.0, src="x")
    lo = bt.simulate("2024-01-02", "X", e, side="long", trig=1.25, hold=None)
    assert lo["pnl"] > 0 > bt.simulate("2024-01-02", "X", e, trig=1.25, hold=None)["pnl"]
    dn = up[::-1].copy()
    e2 = dict(m=m, o=dn, h=dn * 1.01, l=dn * 0.99, c=dn, pc=1.0, src="x")
    assert bt.simulate("2024-01-02", "X", e2, side="long", trig=1.25, hold=None, sl=0.10)["why"] == "stop"
    # flag: high 2.0 at 241, no new high until 271 -> enters at 271
    h = np.r_[1.9, 2.0, np.full(29, 1.95), 2.1, np.full(28, 2.05)]
    fl = dict(m=m, o=h - .02, h=h, l=h - .05, c=h - .01, v=np.full(len(m), 1e5), pc=1.0, src="x")
    assert bt.simulate("2024-01-02", "X", fl, side="long", trig=1.25, hod=15, hold=None)["entry_min"] == 271
    assert bt.simulate("2024-01-02", "X", fl, side="long", trig=1.25, hold=None, min_dvol=1e9) is None


def _score(name):
    """Per set: monthly P&L sums/counts (hist) or totals (TV, IBKR) for one rule."""
    out = {}
    for s, (ev, keys) in SETS.items():
        t = bt.run(ev, keys, **LONG[name])
        if s == "hist":
            g = t.groupby(t["day"].str[:7])["pnl"] if len(t) else None
            out["hist"] = (g.sum(), g.size()) if g is not None else (pd.Series(dtype=float), pd.Series(dtype=int))
        else:
            out[s] = (t["pnl"].sum() if len(t) else 0.0, len(t))
    return name, out


def day2(sets, daily):
    """Day-2 continuation: day-1 close (last bar before 16:00) >= trig x prev close and >= near x the regular-hours
    high -> buy the close, sell the next open (overnight) / buy the next open, sell its close (day2) / close to
    close (both). Returns {rule: {set: (total$, n)}}; hist is split 2023-24 / 2025-26."""
    nxt = daily.sort_values(["symbol", "day"]).assign(
        o2=lambda d: d.groupby("symbol")["o"].shift(-1), c2=lambda d: d.groupby("symbol")["c"].shift(-1)
    ).set_index(["day", "symbol"])[["o2", "c2"]]
    res = {}
    for s, (ev, keys) in sets.items():
        rows = []
        for d, sym in keys:
            e = ev[(d, sym)]
            rth = (e["m"] >= 570) & (e["m"] < 960)
            if not rth.any() or (d, sym) not in nxt.index:
                continue
            c1, h1 = e["c"][rth][-1], e["h"][rth].max()
            o2, c2 = nxt.loc[(d, sym)]
            # ponytail: catches 1:3+ splits only; a 1:2 reverse split books a fake +100% (favours longs, so the
            # 'not feasible' verdict stands). Use split-adjusted daily bars here if a day-2 rule ever looks good.
            if not (np.isfinite(o2) and np.isfinite(c2)) or not 0.33 < o2 / c1 < 3:
                continue
            rows.append((d, c1 / e["pc"], c1 / h1, c1, o2, c2))
        x = pd.DataFrame(rows, columns=["day", "gain", "near", "c1", "o2", "c2"])
        es, xs = 1 - bt.ENTRY_SLIP, 1 - bt.EXIT_SLIP   # long: pay up on entry, give up on exit
        for t in (1.25, 1.5, 2.0):
            for near in (0.8, 0.9):
                q = x[(x["gain"] >= t) & (x["near"] >= near)]
                for leg, (buy, sell) in {"overnight": ("c1", "o2"), "day2": ("o2", "c2"), "both": ("c1", "c2")}.items():
                    entry = q[buy] * es
                    pnl = np.maximum(1, np.floor(bt.SIZE / entry)) * (q[sell] * xs - entry) - 2 * bt.FEE
                    r = res.setdefault(f"D2 {leg} trig{t:g} close>={near:g}xHOD", {})
                    if s == "hist":
                        old = q["day"] < "2025"
                        r["hist 23-24"], r["hist 25-26"] = (pnl[old].sum(), int(old.sum())), (pnl[~old].sum(), int((~old).sum()))
                    else:
                        r[s] = (pnl.sum(), len(q))
    return res


def daily_raw(symbols):
    """Raw daily bars (open/close) for the day-2 legs; cached in research/daily_raw_day2.csv."""
    f = R / "daily_raw_day2.csv"
    if f.exists():
        return pd.read_csv(f, keep_default_na=False, na_values={"o": [""], "c": [""]})
    import fetch_history as fh   # loads .env; prints nothing
    from fetch_data import session
    fh.START, fh.END_TS = "2023-01-01", (pd.Timestamp.now(tz="America/New_York") - pd.Timedelta(minutes=16)).isoformat()
    s, syms = session(), sorted(symbols)
    d = pd.concat([fh.daily_chunk(s, syms[i:i + 100], "raw") for i in range(0, len(syms), 100)])[["symbol", "day", "o", "c"]]
    d.to_csv(f, index=False)
    return d


def main():
    global SETS
    self_check()
    std = bt.load_events()
    calib_txt, _ = bt.calibrate(std)
    SETS = {"TV": (std, [k for k in std if std[k]["src"] == "tv"]),
            "IBKR": (std, [k for k in std if std[k]["src"] == "live"])}
    honest = "--honest" in sys.argv
    if not honest:
        mk = bt.load_events(cache=R / "events_mktx.pkl", files=[(p, "hist") for p in sorted(R.glob("bars_histx*/20*.csv"))])
        SETS["hist"] = (mk, [k for k in mk if k[0] < "2026-12"])   # full months only
    with multiprocessing.get_context("fork").Pool(8) as p:
        res = dict(p.map(_score, LONG))

    t = pd.DataFrame(META).T
    for s in ("TV", "IBKR"):
        t[f"{s} n"] = [res[r][s][1] for r in t.index]
        t[f"{s} $/tr"] = [res[r][s][0] / res[r][s][1] if res[r][s][1] else np.nan for r in t.index]
    if not honest:
        tot = pd.DataFrame({r: res[r]["hist"][0] for r in LONG}).T.fillna(0.0)
        cnt = pd.DataFrame({r: res[r]["hist"][1] for r in LONG}).T.fillna(0).astype(int)
        for lab, lo, hi in (("23-24", "2023", "2025"), ("25-26", "2025", "2027")):
            sel = (tot.columns >= lo) & (tot.columns < hi)
            n = cnt.loc[:, sel].sum(axis=1)
            t[f"hist {lab} n"], t[f"hist {lab} $/tr"] = n, tot.loc[:, sel].sum(axis=1) / n.where(n > 0)
        t["hist 25-26 months+"] = (tot.loc[:, tot.columns >= "2025"] > 0).sum(axis=1)
    sets = ["TV", "IBKR"] + ([] if honest else ["hist 25-26"])
    ok = np.logical_and.reduce([(t[f"{s} $/tr"] > 0) & (t[f"{s} n"] >= 30) for s in sets])
    num = [c for c in t.columns if c not in ("entry", "window", "trig", "filter", "exit")]
    pd.set_option("display.width", 250)
    L = [calib_txt, "", f"LONG momentum v2: {len(LONG)} intraday rules + 18 day-2 rules. Sets: "
         + ", ".join(f"{s} ({len(SETS[s][1])} ticker-days)" for s in SETS)
         + f". Feasible = positive on {' AND '.join(sets)} with >= 30 trades each.",
         f"\n== Intraday rules positive on every set: {int(ok.sum())} of {len(t)} ==\n"
         + (t[ok][num].sort_values(f"{sets[-1]} $/tr", ascending=False).round(2).to_string() if ok.any() else "(none)")]
    key = "TV $/tr" if honest else "hist 23-24 $/tr"
    L.append(f"\n== Top 15 by {key} (n >= 100) ==\n"
             + t[t[key.replace("$/tr", "n")] >= 100].sort_values(key, ascending=False).head(15)[num].round(2).to_string())
    for dim in ("entry", "exit", "filter", "window", "trig"):
        L.append(f"\n== Median $/trade over rules, by {dim} ==\n"
                 + t.groupby(dim)[[f"{s} $/tr" for s in sets]].median().round(2).to_string())
    d2 = day2(SETS, daily_raw({k[1] for _, keys in SETS.values() for k in keys}))
    d2t = pd.DataFrame({r: {f"{s} $/tr": (v[0] / v[1] if v[1] else np.nan) for s, v in x.items()}
                        | {f"{s} n": v[1] for s, v in x.items()} for r, x in d2.items()}).T
    L.append("\n== Day-2 continuation (strong close -> overnight / next day) ==\n" + d2t.round(2).to_string())
    if not honest:
        regime.RULES, regime.LIVE = LONG, t["hist 23-24 $/tr"].where(t["hist 23-24 n"] >= 100).idxmax()
        L.append("\n== Walk-forward over the intraday long rules (variant chosen on 2024, judged on 2025-26) ==\n"
                 + regime.summary(regime.walk_forward(tot, cnt)).round(2).to_string())
    out = R / ("momentum_honest.txt" if honest else "momentum_report.txt")
    out.write_text("\n".join(L) + "\n")
    print("\n".join(L))


if __name__ == "__main__":
    main()
