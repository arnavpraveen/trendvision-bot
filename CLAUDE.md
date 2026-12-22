# trendvision-bot

IBKR **paper** short-selling bot (account DUP840887). The IBKR scanner flags US stocks up ≥`MIN_PCT_CHANGE`% from the previous close; the bot shorts each once per day with a DAY limit (entries 04:00–`ENTRY_END_ET`), and market-covers 15 min before the close (15:45 ET, 12:45 on half days); `SHORT_TIME_EXIT_MIN` adds an earlier time exit when set. At startup `strategy.json` overrides the trigger %, the entry window (`ENTRY_START_ET`–`ENTRY_END_ET`) and the hold; it is re-chosen monthly by `research/regime.py --select` (walk-forward). Optional `challenger.json` (same format) adds a second strategy in a disjoint entry window (Experiment 3); each position keeps its own hold (`exit_after_min`). `research/regime.py --forward` = forward test of all rules since Dec 11. Current values and why: `EXPERIMENTS.md`. Everything else is in `discord_ibkr_bot.py`; backtests in `research/` (scripts in git, data on the host only).

## Where things run
- Runs on the always-on host `arnavs-macbook-pro` in `~/srv/tradingbot` (git clone of this repo), launchd job `com.srv.tradingbot.bot` (KeepAlive). IB Gateway via IBC (`com.srv.tradingbot.ibgateway`) + `com.srv.tradingbot.gatewaywatchdog`, port 4002, bot clientId 1. Use another clientId (e.g. 97) for read-only scripts.
- Nothing long-running on the laptop. Data, backtests and research run on the host.
- Python on host: `~/srv/tradingbot/venv_bot/bin/python` (3.9, ib_insync, pandas).

## Commands (from this repo on the laptop)
- Tests (on host, they import the bot): `scp -q discord_ibkr_bot.py test_fixes.py arnavs-macbook-pro:srv/tradingbot/ && ssh arnavs-macbook-pro 'cd ~/srv/tradingbot && venv_bot/bin/python test_fixes.py'`. Every group prints `... ok`. Tests must stub `log_trade`/`log_detailed_trade`/`log_strategy_trade`/`save_positions_state` — otherwise they write into the live CSVs.
- Deploy: commit + `git push`, then `ssh arnavs-macbook-pro 'cd ~/srv/tradingbot && git checkout -- discord_ibkr_bot.py test_fixes.py && ~/srv/bin/deploy tradingbot'` (pulls, restarts only the bot). Verify with fresh log lines (line numbers after the restart), not `tail`: `API connection ready` and `Market closes HH:MM ET today`.
- Status: `ssh arnavs-macbook-pro 'cd ~/srv/tradingbot && pgrep -f discord_ibkr_bot.py; ~/srv/bin/status tradingbot | head -5'`.

## Data (host only, gitignored — never commit)
- `trade_log.csv` one row per fill; `detailed_trades.csv` one row per (partial) round trip, `pnl` is column 13; `failed_trades.csv` no-fills with reason; `signals.csv` every scanner signal + outcome; `logs/ibkr_scans.csv` scan snapshots; `bars_alpaca/` minute bars; `research/` analysis scripts and outputs.
- Timestamps: CSVs are ET, `logs/bot.log*` is PT (rotates daily to `logs/bot.log.YYYY-MM-DD`).
- `EXPERIMENTS.md` (this repo) is the log of strategy changes and their measured results.

## Gotchas
- No market-data subscription: quotes are 15-min delayed, the bid is always N/A, `marketPrice` lags.
- IBKR 322 "Only 10 simultaneous API scanner subscriptions" = leaked scanner subscriptions (shared with `scan_logger.py`, clientId 98). The bot's `scan_once` always cancels; if 322 returns, look for another client holding subscriptions.
- IBKR codes: 201 restricted; 202 with an empty reason is our own cancel (only a stated reason is a price cap); 404 locating borrow; 2161 price cap notice. ib_insync doesn't put warnings in `trade.log` — read them via `ib.errorEvent`.
- The Gateway re-login fails nightly ~21:15 PT; the watchdog relaunches it and the bot reconnects. Normal.
- Gateway version: `TWS_MAJOR_VRSN` in `~/ibc/gatewaystartmacos.sh` (10.50 stable since Dec 11 2026; IBC 3.24.2). To upgrade when IBKR warns: download `https://download2.interactivebrokers.com/installers/ibgateway/stable-standalone/ibgateway-stable-standalone-macosx-x64.dmg` on the host, `hdiutil attach`, run `"IB Gateway X Installer.app/Contents/MacOS/JavaApplicationStub" -q -dir "$HOME/Applications/IB Gateway X"`, bump `TWS_MAJOR_VRSN`, `launchctl kickstart -k gui/$(id -u)/com.srv.tradingbot.ibgateway` after the close. Keep the old folder for rollback.
- ABPO and QH are old longs; leave them (ABPO is in `RECONCILE_IGNORE`; SHORT mode ignores longs).
- Never print `.env`, `~/ibc/config.ini` or any key/token. Logs append (`>>`).
