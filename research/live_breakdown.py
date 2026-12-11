"""Where does the live short bot lose money? Breaks down closed round trips since START by entry time,
price, % gain at entry, dollar volume before entry, hold time and exit type.

Round trips come from detailed_trades.csv (pnl already includes ~$1/order commission). Fills that never got a
closing row (partial time-exit covers, next-morning reconcile covers) are found by netting trade_log.csv per
ticker-day and listed separately, not guessed into the totals.

Run from ~/srv/tradingbot:  venv_bot/bin/python research/live_breakdown.py [START]
Writes research/live_trades.csv and research/live_breakdown.txt.
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
START = sys.argv[1] if len(sys.argv) > 1 else "2026-11-23"
OUT = ROOT / "research"


def load_trades():
    d = pd.read_csv(ROOT / "detailed_trades.csv")
    d = d[(d["action"] != "OPEN") & (d["entry_time"] >= START)].copy()
    d["day"] = d["entry_time"].str[:10]
    et = pd.to_datetime(d["entry_time"])
    d["entry_min"] = et.dt.hour * 60 + et.dt.minute
    d["prev_close"] = d["alert_price"] / 1.25  # bot's alert price = prev close x 1.25
    d["gain_at_entry"] = 100 * (d["entry_price"] / d["prev_close"] - 1)
    d["notional"] = d["shares"] * d["entry_price"]
    d["gross"] = d["shares"] * (d["entry_price"] - d["exit_price"])
    d["fees"] = d["gross"] - d["pnl"]
    d["ret_pct"] = 100 * (d["entry_price"] / d["exit_price"] - 1)  # short return before fees
    return d


def dollar_vol_before_entry(d):
    """$ volume traded in the stock from 4am ET to the entry minute (SIP bars), NaN if no bars."""
    out = pd.Series(np.nan, index=d.index)
    for day, g in d.groupby("day"):
        f = OUT / "bars_live" / f"{day}.csv"
        if not f.exists():
            continue
        b = pd.read_csv(f, usecols=["symbol", "t", "v", "vw"])
        t = pd.to_datetime(b["t"], utc=True).dt.tz_convert("America/New_York")
        b["m"] = t.dt.hour * 60 + t.dt.minute
        b["dv"] = b["v"] * b["vw"]
        for i, r in g.iterrows():
            x = b[(b["symbol"] == r["ticker"]) & (b["m"] < r["entry_min"])]
            out[i] = x["dv"].sum() if (b["symbol"] == r["ticker"]).any() else np.nan
    return out


def unclosed():
    """Ticker-days whose SELL and BUY share counts don't net to zero in trade_log.csv."""
    t = pd.read_csv(ROOT / "trade_log.csv")
    t = t[t["timestamp"] >= START]
    t["day"] = t["timestamp"].str[:10]
    t["signed"] = t["shares"] * t["action"].map({"SELL": -1, "BUY": 1})
    g = t.groupby(["day", "ticker"])["signed"].sum()
    return g[g != 0]


def table(d, key):
    g = d.groupby(key, observed=True)
    return pd.DataFrame({"n": g.size(), "pnl$": g["pnl"].sum(), "per_trade$": g["pnl"].mean(),
                         "gross/trade$": g["gross"].mean(), "win%": 100 * g["win"].mean(),
                         "median_ret%": g["ret_pct"].median()}).round(2)


def main():
    d = load_trades()
    d["dvol_before"] = dollar_vol_before_entry(d)
    d["win"] = d["pnl"] > 0
    d["session"] = np.select([d["entry_min"] < 420, d["entry_min"] < 570], ["04-07 pre", "07-09:30 pre"], "09:30-15:45 RTH")
    d["hour"] = (d["entry_min"] // 60).astype(int)
    d["price_b"] = pd.cut(d["entry_price"], [0, 0.5, 1, 2, 5, 1e9], labels=["<$0.5", "$0.5-1", "$1-2", "$2-5", ">$5"])
    d["gain_b"] = pd.cut(d["gain_at_entry"], [-1e9, 25, 35, 50, 100, 1e9], labels=["<25%", "25-35%", "35-50%", "50-100%", ">100%"])
    d["dvol_b"] = pd.cut(d["dvol_before"], [-1, 50e3, 250e3, 1e6, 5e6, 1e12],
                         labels=["<$50K", "$50-250K", "$250K-1M", "$1-5M", ">$5M"]).cat.add_categories("no bars").fillna("no bars")
    d["hold_b"] = pd.cut(d["hold_time_min"], [-1, 29, 31, 60, 1e9], labels=["<29m", "30m", "31-60m", ">60m"])
    d["exit"] = d["action"].map({"BRACKET_SL": "time exit", "EOD_CLOSE": "EOD 15:45"}).fillna(d["action"])
    d["notional_b"] = pd.cut(d["notional"], [0, 80, 95, 1e9], labels=["<$80 (partial)", "$80-95", ">=$95"])
    d.to_csv(OUT / "live_trades.csv", index=False)

    pd.set_option("display.width", 200)
    L = [f"Live round trips {START} .. {d['day'].max()}: n={len(d)}, P&L ${d['pnl'].sum():.0f}, "
         f"${d['pnl'].mean():.2f}/trade, win {100 * d['pnl'].gt(0).mean():.0f}%",
         f"Gross before fees ${d['gross'].sum():.0f} (${d['gross'].mean():.2f}/trade); fees ${d['fees'].sum():.0f} "
         f"(${d['fees'].mean():.2f}/trade). Median short return {d['ret_pct'].median():.2f}%, mean {d['ret_pct'].mean():.2f}%",
         f"Mean notional ${d['notional'].mean():.0f}, so $2 fees = {200 / d['notional'].mean():.1f}% per round trip.",
         f"Tails: worst 10 trades ${d['pnl'].nsmallest(10).sum():.0f}, best 10 ${d['pnl'].nlargest(10).sum():.0f}; "
         f"P&L without worst 5%: ${d[d['pnl'] > d['pnl'].quantile(.05)]['pnl'].sum():.0f}"]
    for key in ["session", "hour", "price_b", "gain_b", "dvol_b", "notional_b", "hold_b", "exit"]:
        L.append(f"\n== by {key} ==\n{table(d, key).to_string()}")
    L.append(f"\n== by day ==\n{table(d, 'day').to_string()}")
    u = unclosed()
    L.append(f"\nData gaps: {len(u)} ticker-days with unmatched fills in trade_log.csv (net shares; - = still short "
             f"in the log, + = cover logged without its entry):\n{u.to_string()}")
    L.append("Their missing cover P&L is not in the totals above. Float, market cap and borrow tags are not recorded "
             "for scanner-era trades (they came from TrendVision), so they can't be broken down.")
    text = "\n".join(L)
    (OUT / "live_breakdown.txt").write_text(text)
    print(text)


if __name__ == "__main__":
    main()
