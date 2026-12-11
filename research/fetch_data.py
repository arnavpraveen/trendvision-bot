"""Fetch market data for the short-bot research. Read-only on the bot; writes only under research/.

1) research/bars_live/YYYY-MM-DD.csv: SIP 1-min bars (4am-8pm ET) for every symbol the IBKR +25% scan
   listed that day (logs/ibkr_scans.csv) plus every ticker the bot traded / tried. Skips days already saved.
2) research/daily_tv.csv (once) and research/daily_live.csv (every run): daily closes, raw and split-adjusted,
   used to get a split-correct previous close (see backtest.prev_close).

Run from ~/srv/tradingbot:  venv_bot/bin/python research/fetch_data.py
"""
import os
import sys
from pathlib import Path

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parent.parent
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))
import env  # noqa: F401,E402  (loads .env; nothing printed)
from fetch_alpaca_bars import FIELDS, get  # noqa: E402

OUT = ROOT / "research"
LIVE = OUT / "bars_live"
ET = "America/New_York"
URL = "https://data.alpaca.markets/v2/stocks/bars"


def session():
    s = requests.Session()
    s.headers.update({"APCA-API-KEY-ID": os.environ["ALPACA_API_KEY"],
                      "APCA-API-SECRET-KEY": os.environ["ALPACA_SECRET_KEY"]})
    return s


def fetch(s, syms, tf, start, end, adjustment="raw"):
    rows = []
    for i in range(0, len(syms), 100):
        p = {"symbols": ",".join(syms[i:i + 100]), "timeframe": tf, "start": start, "end": end,
             "limit": 10000, "feed": "sip", "adjustment": adjustment, "sort": "asc"}
        while True:
            d = get(s, p)
            rows += [{"symbol": k, **b} for k, bs in (d.get("bars") or {}).items() for b in bs]
            if not d.get("next_page_token"):
                break
            p["page_token"] = d["next_page_token"]
    return pd.DataFrame(rows)


def daily(s, syms, start, end):
    raw = fetch(s, syms, "1Day", start, end, "raw")
    adj = fetch(s, syms, "1Day", start, end, "split")
    m = raw[["symbol", "t", "c"]].merge(adj[["symbol", "t", "c"]], on=["symbol", "t"], suffixes=("_raw", "_adj"))
    m["day"] = m["t"].str[:10]
    return m[["symbol", "day", "c_raw", "c_adj"]]


def live_universe():
    sc = pd.read_csv("logs/ibkr_scans.csv", usecols=["ts_utc", "scan", "symbol"])
    sc = sc[sc["scan"] == "TOP_PERC_GAIN"]
    sc["day"] = pd.to_datetime(sc["ts_utc"], utc=True).dt.tz_convert(ET).dt.strftime("%Y-%m-%d")
    u = [sc[["day", "symbol"]]]
    for f, col in [("detailed_trades.csv", "ticker"), ("failed_trades.csv", "ticker"), ("signals.csv", "ticker")]:
        x = pd.read_csv(f, usecols=["timestamp", col])
        u.append(pd.DataFrame({"day": x["timestamp"].str[:10], "symbol": x[col]}))
    u = pd.concat(u).dropna().drop_duplicates()
    u = u[~u["symbol"].str.contains(" ") & (u["day"] >= "2026-10-30")]
    return u


def main():
    s = session()
    LIVE.mkdir(parents=True, exist_ok=True)
    today = pd.Timestamp.now(tz=ET).strftime("%Y-%m-%d")
    u = live_universe()
    for day, g in u.groupby("day"):
        path = LIVE / f"{day}.csv"
        if day >= today or path.exists():  # ponytail: today is skipped; free plan needs bars >15 min old
            continue
        d0 = pd.Timestamp(day, tz=ET)
        b = fetch(s, sorted(g["symbol"].unique()), "1Min", (d0 + pd.Timedelta(hours=4)).isoformat(),
                  (d0 + pd.Timedelta(hours=20)).isoformat())
        if b.empty:  # weekend / holiday scan rows
            continue
        b[FIELDS].to_csv(path.with_suffix(".tmp"), index=False)
        path.with_suffix(".tmp").rename(path)
        print(f"{day}: {g['symbol'].nunique()} symbols, {len(b)} bars", flush=True)

    end = (pd.Timestamp.now(tz="UTC") - pd.Timedelta(minutes=20)).isoformat()
    tv = OUT / "daily_tv.csv"
    if not tv.exists():
        syms = sorted(pd.read_csv("channel_export_1467323184905850921.csv", usecols=["ticker"])["ticker"].dropna().unique())
        daily(s, [x for x in syms if " " not in x], "2026-01-20", "2026-10-20").to_csv(tv, index=False)
        print("daily_tv.csv written")
    daily(s, sorted(u["symbol"].unique()), "2026-10-15", end).to_csv(OUT / "daily_live.csv", index=False)
    print("daily_live.csv written")


if __name__ == "__main__":
    main()
