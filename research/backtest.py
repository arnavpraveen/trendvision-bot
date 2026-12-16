"""Backtest of the +25% scanner short on SIP 1-min bars, calibrated against live fills, plus a small
pre-registered set of rule changes tuned on the older 70% of days and scored on the newer 30%.

Data: bars_alpaca/ (TrendVision-alerted tickers, Feb-Oct 2026), research/bars_histx/ (every US-listed +30% gapper, extended-hours screen
2023-01..2026-01, from research/fetch_history.py; a holdout never used for selection) and research/bars_live/ (IBKR-scan tickers,
Oct 30 on; from research/fetch_data.py). Previous close is split-correct: adjusted close of the prior day
rescaled by today's raw/adjusted ratio (research/daily_*.csv).

Model of the live bot (per ticker-day, once):
  signal  = first 1-min bar 04:00-15:44 ET whose high >= 1.25 x prev close (stock appears on the scan)
  entry   = first bar from the signal on whose close >= limit (1.25 x 0.97 x prev close); sell at that close
            x (1 + ENTRY_SLIP). Shares = floor($100 / entry price).
  exit    = open of the first bar >= entry minute + hold, x (1 + EXIT_SLIP); 15:45 market close otherwise.
  fees    = $1 per order. Slippage constants are fitted on live trades (see calibrate()).
P&L is per round trip in dollars.

Run from ~/srv/tradingbot:  venv_bot/bin/python research/backtest.py
Writes research/backtest_report.txt, research/bt_trades_<rule>.csv for the baseline and chosen rules.
"""
import pickle
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
R = ROOT / "research"
ET = "America/New_York"
FEE = 1.0            # $ per order
SIZE = 100.0         # $ notional
LIMIT_FRAC = 0.97    # DAY limit = trigger x 0.97
EOD = 945            # 15:45 ET in minutes
HALF_DAYS = {d: 765 for d in ("2023-07-03", "2023-11-24", "2024-07-03", "2024-11-29", "2024-12-24",
                              "2025-07-03", "2025-11-28", "2025-12-24", "2026-11-27", "2026-12-24")}  # 12:45 cover
FIRST, LAST_ENTRY = 240, 945
ENTRY_SLIP, EXIT_SLIP, STOP_SLIP = 0.0, 0.0, 0.01  # overwritten by calibrate()


# ---------------------------------------------------------------- data
def prev_close_table():
    d = pd.concat([pd.read_csv(R / f, keep_default_na=False, na_values={"c_raw": [""], "c_adj": [""]}) for f in ("daily_tv.csv", "daily_live.csv", *sorted(p.name for p in R.glob("daily_hist*.csv")))
                   if (R / f).exists()], ignore_index=True)
    d = d.drop_duplicates(["symbol", "day"], keep="last").sort_values(["symbol", "day"])
    d["prev_adj"] = d.groupby("symbol")["c_adj"].shift()
    d["pc"] = d["prev_adj"] * d["c_raw"] / d["c_adj"]  # yesterday's close on today's share basis
    return d.dropna(subset=["pc"]).set_index(["symbol", "day"])["pc"]


def load_events(cache=R / "events.pkl", files=None):
    """{(day, sym): dict(m, o, h, l, c, pc, src)} for ticker-days whose high reached +25% before 15:45."""
    files = files or [(p, "tv") for p in sorted((ROOT / "bars_alpaca").glob("2026-*.csv"))] + \
            [(p, "live") for p in sorted((R / "bars_live").glob("2026-*.csv"))] + \
            [(p, "hist") for p in sorted((R / "bars_histx").glob("20*.csv")) if p.stem < "2026-01-31"]   # fetch_history.py; later days overlap tv/live
    # ponytail: pickle is safe here, it's our own cache written below; delete events.pkl to rebuild
    ev = pickle.loads(cache.read_bytes()) if cache.exists() else {}
    done = {k[0] for k in ev} | set(ev.get("_days", []))
    todo = [(p, s) for p, s in files if p.stem not in done]
    if not todo:
        ev.pop("_days", None)
        return ev
    pcs = prev_close_table()
    days = set(ev.pop("_days", []))
    for p, src in todo:
        day = p.stem
        b = pd.read_csv(p, usecols=lambda k: k in {"symbol", "t", "o", "h", "l", "c", "v"}, keep_default_na=False)
        if src == "hist":  # the IBKR gainers scan never lists warrants/units/rights (5th letter W/U/R) or dotted classes
            b = b[~(b["symbol"].str.fullmatch(r"[A-Z]{4}[WUR]") | b["symbol"].str.contains(".", regex=False))]
        t = pd.to_datetime(b["t"], utc=True).dt.tz_convert(ET)
        b["m"] = t.dt.hour * 60 + t.dt.minute
        for sym, x in b.groupby("symbol"):
            pc = pcs.get((sym, day))
            if pc is None or not np.isfinite(pc) or pc <= 0:
                continue
            x = x.sort_values("m")
            win = (x["m"] >= FIRST) & (x["m"] < LAST_ENTRY)
            if not (x["h"][win] >= 1.25 * pc).any():
                continue
            ev[(day, sym)] = {k: x[k].to_numpy() for k in "mohlcv" if k in x} | {"pc": pc, "src": src}
        days.add(day)
    ev["_days"] = sorted(days)
    cache.write_bytes(pickle.dumps(ev))
    ev.pop("_days")
    return ev


# ---------------------------------------------------------------- simulator
BASE = dict(trig=1.25, start=FIRST, end=LAST_ENTRY, min_px=0.0, max_px=1e9, max_gain=1e9,
            pullback=None, lower_high=False, hold=30, tp=None, sl=None,
            side="short", trail=None, pmh=False, hod=None, vwap=False, min_dvol=None)   # side="long": buy the run instead (research/momentum.py)


def simulate(day, sym, e, **rule):
    r = BASE | rule
    m, o, h, l, c, pc = e["m"], e["o"], e["h"], e["l"], e["c"], e["pc"]
    eod = HALF_DAYS.get(day, EOD)
    T = r["trig"] * pc
    if r["pmh"]:  # trigger = break of the premarket high (use with start >= 570)
        pre = h[m < 570]
        T = max(T, pre.max()) if len(pre) else T
    lim = LIMIT_FRAC * T
    ok = (m >= r["start"]) & (m < min(r["end"], eod))
    sig = np.nonzero(ok & (h >= T))[0]
    if not len(sig):
        return None
    s = sig[0]
    if o[0] > 4 * pc:  # ponytail: a >300% gap on the first print is almost always a split/prev-close mismatch
        return None
    if r["pullback"] or r["lower_high"]:
        # wait (up to 60 min) for the run-up to stall; enter at the close of the confirming bar
        hi, hi_i, i = h[s], s, None
        for k in range(s, len(m)):
            if m[k] >= min(m[s] + 60, r["end"], eod):
                break
            if h[k] >= hi:
                hi, hi_i = h[k], k
                continue
            if r["pullback"] and c[k] <= hi * (1 - r["pullback"]):
                i = k
                break
            if r["lower_high"] and c[k] < l[hi_i]:  # closes below the low of the high-of-day bar
                i = k
                break
        if i is None:
            return None
    elif r["hod"]:  # flag breakout: no new high for `hod` minutes after the trigger, then a new high of day
        # ponytail: fills at the breakout bar's close; a real buy-stop fills near the old high (worse when the bar
        # closes back below it), so this flatters longs. Use max(c[k], hi) if a flag rule ever looks good.
        hi, last_new, i = h[s], m[s], None
        for k in range(s + 1, len(m)):
            if m[k] >= min(r["end"], eod):
                break
            if h[k] > hi:
                if m[k] - last_new >= r["hod"]:
                    i = k
                    break
                hi, last_new = h[k], m[k]
        if i is None:
            return None
    elif r["vwap"]:  # after the trigger: a close below VWAP (from 04:00), enter on the first close back above
        v = e.get("v")
        if v is None:
            return None
        cv = np.cumsum(v)
        vwap = np.cumsum((h + l + c) / 3 * v) / np.where(cv > 0, cv, 1)
        below, i = False, None
        for k in range(s, len(m)):
            if m[k] >= min(r["end"], eod):
                break
            if c[k] < vwap[k]:
                below = True
            elif below and c[k] > vwap[k]:
                i = k
                break
        if i is None:
            return None
    else:
        fill = np.nonzero(ok & (c >= lim) & (np.arange(len(m)) >= s))[0]
        if not len(fill):
            return None
        i = fill[0]
    if r["min_dvol"] and (e.get("v") is None or (c[:i + 1] * e["v"][:i + 1]).sum() < r["min_dvol"]):
        return None   # liquidity: $ traded up to the entry bar
    L = r["side"] == "long"
    adv = (lambda p, x: p * (1 + x)) if not L else (lambda p, x: p * (1 - x))  # slippage always against us
    entry = adv(c[i], ENTRY_SLIP)
    gain = entry / pc - 1
    if not (r["min_px"] <= entry <= r["max_px"]) or gain > r["max_gain"]:
        return None
    shares = max(1, int(SIZE / entry))  # $100 notional (the bot sizes on the trigger; same within ~3% for most fills)
    t_exit = min(m[i] + r["hold"], eod) if r["hold"] else eod
    why, px, j, ext = "time" if t_exit < eod else "eod", None, None, entry
    for k in range(i + 1, len(m)):   # stop/trail before target when both hit in one bar (conservative)
        if m[k] >= t_exit:
            px, j = (o[k] * (1 + EXIT_SLIP) if not L else o[k] * (1 - EXIT_SLIP)), k
            break
        if not L:
            if r["sl"] and h[k] >= entry * (1 + r["sl"]):
                px, j, why = max(o[k], entry * (1 + r["sl"])) * (1 + STOP_SLIP), k, "stop"
                break
            if r["trail"] and h[k] >= ext * (1 + r["trail"]):
                px, j, why = max(o[k], ext * (1 + r["trail"])) * (1 + STOP_SLIP), k, "trail"
                break
            if r["tp"] and l[k] < entry * (1 - r["tp"]):
                px, j, why = min(o[k], entry * (1 - r["tp"])), k, "target"
                break
            ext = min(ext, l[k])
        else:
            if r["sl"] and l[k] <= entry * (1 - r["sl"]):
                px, j, why = min(o[k], entry * (1 - r["sl"])) * (1 - STOP_SLIP), k, "stop"
                break
            if r["trail"] and l[k] <= ext * (1 - r["trail"]):
                px, j, why = min(o[k], ext * (1 - r["trail"])) * (1 - STOP_SLIP), k, "trail"
                break
            if r["tp"] and h[k] > entry * (1 + r["tp"]):
                px, j, why = max(o[k], entry * (1 + r["tp"])), k, "target"
                break
            ext = max(ext, h[k])
    if px is None:  # no bar at/after the exit time: last trade before it
        j = np.searchsorted(m, t_exit) - 1
        px = c[j] * (1 + EXIT_SLIP) if not L else c[j] * (1 - EXIT_SLIP)
    pnl = shares * ((entry - px) if not L else (px - entry)) - 2 * FEE
    return dict(day=day, sym=sym, src=e["src"], entry_min=int(m[i]), exit_min=int(m[j]), pc=pc, entry=entry,
                exit=px, shares=shares, gain=100 * gain, ret=100 * ((entry / px - 1) if not L else (px / entry - 1)), why=why, pnl=pnl)


def run(ev, keys, **rule):
    out = [simulate(d, s, ev[(d, s)], **rule) for d, s in keys]
    return pd.DataFrame([x for x in out if x])


def stats(t):
    if t.empty:
        return pd.Series({"n": 0})
    t = t.sort_values(["day", "entry_min"])
    cum = t["pnl"].cumsum()
    mon = t.groupby(t["day"].str[:7])["pnl"].mean()
    return pd.Series({"n": len(t), "per_trade$": t["pnl"].mean(),
                      "ex_top1%$": t["pnl"][t["pnl"] < t["pnl"].quantile(.99)].mean(), "total$": t["pnl"].sum(),
                      "win%": 100 * (t["pnl"] > 0).mean(), "maxDD$": (cum.cummax().clip(lower=0) - cum).max(),
                      "months+": f"{(mon > 0).sum()}/{len(mon)}", "trades/day": len(t) / t["day"].nunique()})


# ---------------------------------------------------------------- calibration against live
def live_trades():
    d = pd.read_csv(ROOT / "detailed_trades.csv")
    d = d[d["action"] != "OPEN"].copy()
    d["day"] = d["entry_time"].str[:10]
    et = pd.to_datetime(d["entry_time"])
    d["entry_min"] = et.dt.hour * 60 + et.dt.minute
    return d


def calibrate(ev, start="2026-11-23"):
    """Fit slippage on live fills, then compare the replica with live on the same ticker-days."""
    global ENTRY_SLIP, EXIT_SLIP
    lv = live_trades()
    lv = lv[lv["day"] >= start]
    # 1) slippage: live entry vs close of the bar before the entry minute (last print when the order went in);
    #    live time-exit price vs open of the exit-minute bar.
    se, sx = [], []
    for _, r in lv.iterrows():
        e = ev.get((r["day"], r["ticker"]))
        if e is None:
            continue
        m = e["m"]
        k = np.searchsorted(m, r["entry_min"]) - 1
        if k >= 0:
            se.append(np.log(r["entry_price"] / e["c"][k]))
        xt = pd.Timestamp(r["exit_time"])
        xk = np.searchsorted(m, xt.hour * 60 + xt.minute)
        if r["action"] == "BRACKET_SL" and xk < len(m) and m[xk] == xt.hour * 60 + xt.minute:
            sx.append(np.log(r["exit_price"] / e["o"][xk]))
    EXIT_SLIP = float(np.expm1(np.median(sx)))
    # entry slip: live fill vs the model's entry bar close on the same ticker-days (bid below last, ~1 min later)
    ENTRY_SLIP = 0.0
    m0 = run(ev, sorted(set(zip(lv["day"], lv["ticker"])) & set(ev))).merge(
        lv.rename(columns={"ticker": "sym"})[["day", "sym", "entry_price"]], on=["day", "sym"])
    ENTRY_SLIP = float(np.expm1(np.median(np.log(m0["entry_price"] / m0["entry"]))))
    # 2) replica on the live days vs what live actually did
    keys = [k for k in ev if k[0] >= start and k[0] <= lv["day"].max() and ev[k]["src"] == "live"]
    rep = run(ev, keys)
    live_k = set(zip(lv["day"], lv["ticker"]))
    rep["live_filled"] = [(d, s) in live_k for d, s in zip(rep["day"], rep["sym"])]
    both = rep[rep["live_filled"]].merge(lv.rename(columns={"ticker": "sym"}), on=["day", "sym"], suffixes=("", "_live"))
    lag = both["entry_min_live"] - both["entry_min"]
    # 3) model exits on the live entries themselves (live entry time and price -> model exit)
    same = []
    for _, r in lv.iterrows():
        e = ev.get((r["day"], r["ticker"]))
        if e is None:
            continue
        m, o, c = e["m"], e["o"], e["c"]
        eod = HALF_DAYS.get(r["day"], EOD)
        t_exit = min(r["entry_min"] + 30, eod)
        k = np.searchsorted(m, t_exit)
        px = (o[k] if k < len(m) else c[-1]) * (1 + EXIT_SLIP)
        same.append((r["pnl"], r["shares"] * (r["entry_price"] - px) - 2 * FEE))
    same = np.array(same)
    lines = [
        "== Calibration vs live (since %s) ==" % start,
        f"Fitted slippage: entry {100 * ENTRY_SLIP:+.2f}% vs model entry-bar close (n={len(m0)}; {100 * np.expm1(np.median(se)):+.2f}% vs "
        f"last print before the live fill), "
        f"time-exit {100 * EXIT_SLIP:+.2f}% vs bar open (n={len(sx)}). Stop fills get +{100 * STOP_SLIP:.0f}% extra.",
        f"Exit model on live entries: n={len(same)}, live ${same[:, 0].mean():.2f}/trade vs model ${same[:, 1].mean():.2f}/trade, "
        f"corr {np.corrcoef(same[:, 0], same[:, 1])[0, 1]:.2f}, median |diff| ${np.median(np.abs(same[:, 0] - same[:, 1])):.2f}",
        f"Replica on live days: {len(rep)} trades, ${rep['pnl'].mean():.2f}/trade, win {100 * (rep['pnl'] > 0).mean():.0f}%; "
        f"live: {len(lv)} trades, ${lv['pnl'].mean():.2f}/trade, win {100 * (lv['pnl'] > 0).mean():.0f}%",
        f"Overlap: {rep['live_filled'].sum()} replica trades were also live fills ({100 * rep['live_filled'].mean():.0f}% of "
        f"replica, {100 * len(both) / len(lv):.0f}% of live). Entry minute live minus model: median {lag.median():.0f}, "
        f"within 1 min {100 * (lag.abs() <= 1).mean():.0f}%. Entry price live/model median "
        f"{100 * (both['entry_price'] / both['entry']).median() - 100:+.2f}%",
        f"Same ticker-days: replica ${both['pnl'].mean():.2f}/trade vs live ${both['pnl_live'].mean():.2f}/trade "
        f"(corr {np.corrcoef(both['pnl'], both['pnl_live'])[0, 1]:.2f})",
        f"Replica trades live did NOT fill (restricted / no locate / missed): n={(~rep['live_filled']).sum()}, "
        f"${rep.loc[~rep['live_filled'], 'pnl'].mean():.2f}/trade vs filled ${rep.loc[rep['live_filled'], 'pnl'].mean():.2f}/trade",
    ]
    return "\n".join(lines), rep


# ---------------------------------------------------------------- rule search (pre-registered grid)
GRID = {
    "baseline (live rules)": {},
    # entry window
    "window 04:00-09:30 only": dict(end=570),
    "window 04:00-08:00 only": dict(end=480),
    "window 09:30-15:45 only": dict(start=570),
    "no entries after 15:00": dict(end=900),
    # price
    "price >= $0.50": dict(min_px=0.5),
    "price >= $1": dict(min_px=1.0),
    "price >= $2": dict(min_px=2.0),
    "price <= $5": dict(max_px=5.0),
    # gain at entry / trigger level
    "max gain 50%": dict(max_gain=0.5),
    "max gain 100%": dict(max_gain=1.0),
    "trigger +35%": dict(trig=1.35),
    "trigger +50%": dict(trig=1.50),
    "trigger +75%": dict(trig=1.75),
    # wait for a stall
    "pullback 5% from high": dict(pullback=0.05),
    "pullback 10% from high": dict(pullback=0.10),
    "lower high (close < peak-bar low)": dict(lower_high=True),
    # exits
    "hold 5 min": dict(hold=5),
    "hold 15 min": dict(hold=15),
    "hold 60 min": dict(hold=60),
    "hold 120 min": dict(hold=120),
    "hold to 15:45": dict(hold=None),
    "target 10%": dict(tp=0.10),
    "target 20%": dict(tp=0.20),
    "stop 20%": dict(sl=0.20),
    "stop 50%": dict(sl=0.50),
}


def main():
    ev = load_events()
    calib_txt, rep = calibrate(ev)
    tv_days = sorted({d for d, _ in ev if ev[(d, _)]["src"] == "tv"})
    cut = tv_days[int(0.7 * len(tv_days))]
    split = {"train": [k for k in ev if ev[k]["src"] == "tv" and k[0] < cut],
             "test": [k for k in ev if ev[k]["src"] == "tv" and k[0] >= cut],
             "live-era": [k for k in ev if ev[k]["src"] == "live"],
             "history 2023-25": [k for k in ev if ev[k]["src"] == "hist"]}   # never used for selection
    lv = live_trades()
    filled = set(zip(lv["day"], lv["ticker"]))
    # what the bot could actually short: live-era ticker-days where a live short filled (shortable that day)
    split["live-era shortable"] = [k for k in split["live-era"] if k in filled]
    pd.set_option("display.width", 250)
    L = [calib_txt, "",
         f"Split: train {tv_days[0]}..{tv_days[tv_days.index(cut) - 1]}, test {cut}..{tv_days[-1]} "
         f"(TrendVision-alerted tickers); live-era = IBKR-scan tickers {min(k[0] for k in split['live-era'])}.."
         f"{max(k[0] for k in split['live-era'])} (extra holdout).",
         "Ticker-days that touched +25%: " + ", ".join(f"{k} {len(v)}" for k, v in split.items())]
    train = pd.DataFrame({name: stats(run(ev, split["train"], **rule)) for name, rule in GRID.items()}).T
    L.append("\n== Single changes, TRAIN only (selection is made from this table) ==\n" + train.round(2).to_string())

    # Selection rule fixed in advance: within each family keep the best train per-trade P&L if it beats the
    # baseline by >= $1/trade and is positive in >= 2/3 of train months; then stack the family winners.
    fams = {"window": ["window"], "price": ["price"], "gain": ["max gain", "trigger"], "stall": ["pullback", "lower high"],
            "hold": ["hold"], "target": ["target"], "stop": ["stop"]}
    base = train.loc["baseline (live rules)", "per_trade$"]
    picks = []
    for fam, pre in fams.items():
        cand = train[[any(n.startswith(p) for p in pre) for n in train.index]]
        cand = cand[[int(x.split("/")[0]) >= 2 / 3 * int(x.split("/")[1]) for x in cand["months+"]]]
        cand = cand[cand["per_trade$"] >= base + 1]
        if len(cand):
            picks.append(cand["per_trade$"].astype(float).idxmax())
    # greedy stack in order of train gain; keep a pick only if it still adds >= $0.50/trade on train
    picks.sort(key=lambda n: -float(train.loc[n, "per_trade$"]))
    combo, combo_rule, best = [], {}, base
    for n in picks:
        trial = combo_rule | GRID[n]
        v = stats(run(ev, split["train"], **trial))["per_trade$"]
        if v >= best + 0.5:
            combo, combo_rule, best = combo + [n], trial, v
    L.append(f"\nFamily winners on train: {picks}\nStacked (greedy, each adds >= $0.50/trade on train): {combo}")

    final = {"baseline (live rules)": {}} | {n: GRID[n] for n in combo}
    if len(combo) > 1:
        final[" + ".join(combo)] = combo_rule
    for name, part in split.items():
        tab = pd.DataFrame({n: stats(run(ev, part, **rule)) for n, rule in final.items()}).T
        L.append(f"\n== {name.upper()} ==\n" + tab.round(2).to_string())
    # post-selection robustness (NOT used to choose): neighbours of the stacked rule, $/trade per split
    if combo:
        nb = {}
        for tweak in [{}, dict(trig=1.35), dict(trig=1.75), dict(end=480), dict(hold=120), dict(hold=30),
                      dict(sl=0.5), dict(sl=1.0)]:
            nb[str(tweak or "as chosen")] = {k: stats(run(ev, v, **(combo_rule | tweak))).get("per_trade$")
                                              for k, v in split.items()}
        L.append("\n== Neighbours of the stacked rule ($/trade; robustness check only) ==\n"
                 + pd.DataFrame(nb).T.astype(float).round(2).to_string())
    # month-by-month for the baseline and the full stack on all days
    allk = split["train"] + split["test"] + split["live-era"] + split["history 2023-25"]  # noqa
    for n, rule in list(final.items())[:: max(1, len(final) - 1)]:
        t = run(ev, allk, **rule)
        t.to_csv(R / f"bt_trades_{'baseline' if not rule else 'combo'}.csv", index=False)
        g = t.groupby(t["day"].str[:7])["pnl"]
        L.append(f"\n{n} by month ($/trade, n):\n" + pd.DataFrame({"per_trade$": g.mean(), "n": g.size()}).round(2).T.to_string())
        y = t.groupby(t["day"].str[:4])["pnl"]
        L.append(f"\n{n} by year ($/trade, n, total$):\n"
                 + pd.DataFrame({"per_trade$": y.mean(), "n": y.size(), "total$": y.sum()}).round(2).T.to_string())
    text = "\n".join(L)
    (R / "backtest_report.txt").write_text(text)
    print(text)


if __name__ == "__main__":
    main()
