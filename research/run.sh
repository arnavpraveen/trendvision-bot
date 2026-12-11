#!/bin/sh
# Daily re-run of the short-bot research: fetch new bars, live P&L breakdown, backtest + calibration.
# Usage (on the host): cd ~/srv/tradingbot && sh research/run.sh   -> research/*.txt
set -e
cd "$(dirname "$0")/.."
PY=venv_bot/bin/python
$PY research/fetch_data.py >> research/fetch.log 2>&1
$PY research/live_breakdown.py > /dev/null 2>&1
$PY research/backtest.py > /dev/null 2>&1
echo "done: research/live_breakdown.txt research/backtest_report.txt"
