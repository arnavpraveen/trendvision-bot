"""Market-wide history for the short-bot backtest: every US-listed stock (delisted included),
every day it opened or traded >= GAP x its previous close, with SIP 1-min bars 4am-8pm ET.
Writes only under research/. Resumable: steps whose output exists are skipped.

  research/hist_assets.csv     symbols (active + inactive) on NASDAQ/NYSE/AMEX/ARCA/BATS
  research/daily_hist.csv      symbol,day,c_raw,c_adj (+o_adj,h_adj) for candidate days and the day before
  research/hist_candidates.csv symbol,day,gap (max(open,high)/prev close, split-adjusted)
  research/bars_hist/DAY.csv   1-min bars, same columns as bars_alpaca/

Run on the host from ~/srv/tradingbot:  venv_bot/bin/python -u research/fetch_history.py [START END [TAG]]
TAG suffixes the outputs (hist_candidates{TAG}.csv, daily_hist{TAG}.csv, bars_hist{TAG}/) so another period can be
fetched without touching the first: e.g. `2026-01-30 2026-12-10 26` (START is the day before the first gap day).
"""
import os
import sys
import time
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "research"))
import env  # noqa: F401,E402  (loads .env; nothing printed)
from fetch_alpaca_bars import FIELDS, fetch_day, get  # noqa: E402
from fetch_data import session  # noqa: E402

R = ROOT / "research"
START, END, TAG = (sys.argv[1:4] + [""])[:3] if len(sys.argv) > 2 else ("2023-01-03", "2026-01-30", "")
# The free SIP feed refuses the last 15 minutes: run after 20:15 ET for a same-day END, and cap the daily request.
END_TS = min(pd.Timestamp(END, tz="America/New_York") + pd.Timedelta(days=1),
             pd.Timestamp.now(tz="America/New_York") - pd.Timedelta(minutes=16)).isoformat()
GAP = 1.30                       # loose screen; the backtest applies the real +50% trigger on minute bars
EXCHANGES = {"NASDAQ", "NYSE", "AMEX", "ARCA", "BATS"}
BARS = "https://data.alpaca.markets/v2/stocks/bars"


def assets(s):
    out = R / "hist_assets.csv"
    if not out.exists():
        a = pd.DataFrame(get(s, {"status": "all", "asset_class": "us_equity"},
                             url="https://paper-api.alpaca.markets/v2/assets"))
        a = a[a["exchange"].isin(EXCHANGES) & a["symbol"].str.fullmatch(r"[A-Z][A-Z.]{0,7}")]
        a = a[["symbol", "exchange", "status"]].drop_duplicates("symbol")   # drops CUSIP-like ids of old listings
        a.to_csv(out, index=False)
    return pd.read_csv(out, keep_default_na=False)["symbol"].tolist()   # "NA" is a ticker


def daily_chunk(s, syms, adjustment):
    rows, p = [], {"symbols": ",".join(syms), "timeframe": "1Day", "start": START, "end": END_TS,
                   "limit": 10000, "feed": "sip", "adjustment": adjustment, "sort": "asc"}
    while True:
        d = get(s, p, url=BARS)
        rows += [{"symbol": k, "day": b["t"][:10], "o": b["o"], "h": b["h"], "c": b["c"]}
                 for k, bs in (d.get("bars") or {}).items() for b in bs]
        time.sleep(0.35)  # free plan: 200 requests/min
        if not d.get("next_page_token"):
            return pd.DataFrame(rows, columns=["symbol", "day", "o", "h", "c"])
        p["page_token"] = d["next_page_token"]


def screen(s, syms):
    cand_f, daily_f = R / f"hist_candidates{TAG}.csv", R / f"daily_hist{TAG}.csv"
    if cand_f.exists():
        return pd.read_csv(cand_f, keep_default_na=False)
    cands, keep = [], []
    for i in range(0, len(syms), 100):
        chunk = syms[i:i + 100]
        adj, raw = daily_chunk(s, chunk, "split"), daily_chunk(s, chunk, "raw")
        if adj.empty:
            continue
        m = adj.merge(raw[["symbol", "day", "c"]], on=["symbol", "day"], suffixes=("_adj", "_raw"))
        m = m.sort_values(["symbol", "day"])
        prev = m.groupby("symbol")["c_adj"].shift()
        m["gap"] = m[["o", "h"]].max(axis=1) / prev
        hit = m["gap"] >= GAP
        cands.append(m.loc[hit, ["symbol", "day", "gap"]])
        keep.append(m[hit | hit.groupby(m["symbol"]).shift(-1, fill_value=False)]
                    .rename(columns={"o": "o_adj", "h": "h_adj"})[["symbol", "day", "c_raw", "c_adj", "o_adj", "h_adj"]])
        print(f"daily {i + len(chunk)}/{len(syms)} symbols, {sum(map(len, cands))} candidate days", flush=True)
    pd.concat(keep).to_csv(daily_f, index=False)
    c = pd.concat(cands)
    c.to_csv(cand_f, index=False)
    return c


def minute_bars(s, cands):
    out = R / f"bars_hist{TAG}"
    out.mkdir(exist_ok=True)
    days = cands.groupby("day")["symbol"].apply(sorted)
    for n, (day, syms) in enumerate(days.items(), 1):
        f = out / f"{day}.csv"
        if f.exists():
            continue
        pd.DataFrame(fetch_day(s, day, syms), columns=FIELDS).to_csv(f.with_suffix(".tmp"), index=False)
        f.with_suffix(".tmp").rename(f)   # only complete days count as done
        print(f"minute {n}/{len(days)} {day}: {len(syms)} symbols", flush=True)


if __name__ == "__main__":
    s = session()
    syms = assets(s)
    print(f"{len(syms)} symbols, {START}..{END}", flush=True)
    cands = screen(s, syms)
    print(f"{len(cands)} candidate ticker-days on {cands['day'].nunique()} days", flush=True)
    minute_bars(s, cands)
    print("done", flush=True)
