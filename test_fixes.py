"""Run: python test_fixes.py  (tick rounding, commission cap, SEC parsing, scanner signals)."""
from discord_ibkr_bot import round_tick, calc_commission

# Sub-$1: keep the buffer (old round(x, 2) returned 0.17, i.e. no buffer).
assert round_tick(0.17 * 1.02, up=True) == 0.1734
assert round_tick(0.4567 * 0.995, up=False) == 0.4544
# $1+: cents, rounded toward the aggressive side.
assert round_tick(2.501, up=True) == 2.51
assert round_tick(2.509, up=False) == 2.50
assert round_tick(3.10, up=True) == 3.10  # exact prices stay put
# Commission: $1 min, capped at 1% of trade value.
assert calc_commission(500, 0.20) == 1.00   # 1% of $100
assert calc_commission(100, 0.50) == 0.50   # cap beats the $1 min
assert calc_commission(1000, 5.00) == 5.00  # $0.005/share
print("ok")

# SEC filings arrive as markdown links; the old regex expected lines starting with "FORM".
from export_discord_channel import parse
alert = ("ABC :flag_us: - Alert #1 | ↑ 30.00%\nPrice\n$0.50\n"
         "Today's SEC Filing\n[FORM 8-K](https://www.sec.gov/a.htm)\n[FORM SCH 13G](https://www.sec.gov/b.xml)\n"
         "Recent IPO\nListed Today")
assert parse(alert)["sec_filing"] == "FORM 8-K, FORM SCH 13G"
assert parse("ABC - Alert #1\nToday's SEC Filing\nFORM 6-K\n")["sec_filing"] == "FORM 6-K"  # plain text still works
print("sec ok")

# Scanner signals: short at the bid, but never below +25% x 0.97 of yesterday's close.
import discord_ibkr_bot as bot
import logging as _lg  # keep test output out of the live logs/bot.log
for _l in (_lg.getLogger(), bot.logger):
    for _h in list(_l.handlers):
        if isinstance(_h, _lg.FileHandler): _l.removeHandler(_h)
_mpc, bot.MIN_PCT_CHANGE = bot.MIN_PCT_CHANGE, 25.0  # arithmetic checks below assume +25%
assert bot.trigger_price(2.00) == 2.50
assert bot.round_tick(bot.trigger_price(2.00) * (1 - bot.IOC_LIMIT_PCT / 100), up=False) == 2.42  # place_order's no-quote limit
assert bot.round_tick(bot.trigger_price(0.40) * (1 - bot.IOC_LIMIT_PCT / 100), up=False) == 0.485
bot.MIN_PCT_CHANGE = _mpc
# Yesterday's close = last Alpaca daily bar dated before today (ET); today's partial bar is ignored.
bars = {"ABC": [{"t": "2026-11-02T05:00:00Z", "c": 1.0}, {"t": "2026-11-03T05:00:00Z", "c": 2.0},
                {"t": "2026-11-04T05:00:00Z", "c": 3.0}],
        "NEW": [{"t": "2026-11-04T05:00:00Z", "c": 9.0}]}  # IPO today: no prior close
assert bot.last_close_before(bars, "2026-11-04") == {"ABC": 2.0}
# Once per stock per day: a short (SELL) in today's trade log blocks it; covers and other days don't.
import os, tempfile
f = os.path.join(tempfile.mkdtemp(), "trade_log.csv")
assert bot.traded_today("2026-11-04", f) == set()  # no log yet
open(f, "w").write("timestamp,ticker,action,shares,price,total_value\n"
                   "2026-11-03 10:00:00,OLD,SELL,10,1.0,10\n"
                   "2026-11-04 09:31:02,ABC,SELL,40,2.5,100\n"
                   "2026-11-04 10:01:05,ABC,BUY,40,2.3,92\n"
                   "2026-11-04 10:05:00,XYZ,BUY,5,1.0,5\n")
assert bot.traded_today("2026-11-04", f) == {"ABC"}
# A stock IBKR wouldn't let us short today isn't retried; price-cap no-fills and other days are.
g = os.path.join(os.path.dirname(f), "failed_trades.csv")
assert bot.restricted_today("2026-11-04", g) == set()
open(g, "w").write("timestamp,ticker,failure_reason,details\n"
                   "2026-11-03 10:00:00,OLD,TRADE_RESTRICTED,x\n"
                   "2026-11-04 09:40:00,ANPA,TRADE_RESTRICTED,\"Compliance restriction, shortable nan\"\n"
                   "2026-11-04 09:41:00,AZI,PRICE_CAP_NO_FILL,x\n")
assert bot.restricted_today("2026-11-04", g) == {"ANPA"}
print("scanner ok")

# Alpaca fetch groups alerts by US/Eastern date: 00:30 UTC belongs to the previous ET day.
from fetch_alpaca_bars import ticker_days
days = ticker_days([{"timestamp": "2026-04-09 20:30:00 UTC", "ticker": "ABC"},
                    {"timestamp": "2026-04-10 00:30:00 UTC", "ticker": "XYZ"},
                    {"timestamp": "2026-02-02 09:00:16 UTC", "ticker": "ABC"}])
assert days == {"2026-04-09": {"ABC", "XYZ"}, "2026-02-02": {"ABC"}}, days
print("alpaca ok")

# Event study: entry is the open of the bar after the alert's minute; returns are short returns.
import numpy as np
from event_study import forward, num
t = np.arange(100, 200)                    # bars at minutes 100..199
o = c = h = l = np.full(100, 10.0)
c = c.copy(); c[30] = 8.0                  # bar 130 closes at 8 -> 30-min horizon from entry 101
h = h.copy(); h[5] = 12.0                  # spike to 12 inside the window
r = forward(t, o, h, l, c, alert_min=100, end_min=1000, close_min=1000)
assert r["entry_lag"] == 1 and r["entry"] == 10.0
assert abs(r["r30"] - (10 / 8 - 1)) < 1e-9 and abs(r["mae30"] - 0.2) < 1e-9
assert np.isnan(forward(t, o, h, l, c, 100, end_min=120, close_min=1000)["r30"])  # past 8pm
assert forward(t, o, h, l, c, alert_min=300, end_min=1000, close_min=1000) is None  # no bar after alert
assert num("$137.50K") == 137500 and num("4.3M") == 4.3e6 and num("-15.88%") == -15.88 and np.isnan(num("N/A"))
print("event study ok")

# After a failed reconnect, the monitor keeps asking for retries (it used to give up).
import time as _time
import discord_ibkr_bot as bot
_real_sleep, _ticks = _time.sleep, [0]
def _fake_sleep(s):
    _ticks[0] += 1
    if _ticks[0] > 1:
        raise StopIteration
_time.sleep = _fake_sleep
bot.ibkr_connected = False
bot._ibkr_connected_flag.clear()
bot.reconnect_event.clear()
try:
    bot.monitor_connection()
except StopIteration:
    pass
finally:
    _time.sleep = _real_sleep
assert bot.reconnect_event.is_set()
print("reconnect retry ok")

# IBKR's empty-reason 202 just confirms our own cancel; only a stated reason is a price cap. 404 = locating borrow.
bot._order_rejections.clear(); bot._locate_held.clear()
bot._on_ib_error(1, 202, "Order Canceled - reason:", None)
bot._on_ib_error(2, 202, "Order Canceled - reason:We cannot accept an order at a limit price at or more aggressive than 1.2.", None)
bot._on_ib_error(3, 201, "Order rejected - reason:The contract is not available for short sale.", None)
bot._on_ib_error(4, 404, "Order held while securities are located.", None)
assert set(bot._order_rejections) == {2, 3} and bot._locate_held == {4}
print("order errors ok")

# place_order yields while its order works; step_orders advances each one per loop pass.
import inspect
assert inspect.isgeneratorfunction(bot.place_order)
def _fake(n, log):
    for i in range(n):
        log.append(n); yield
def _boom():
    yield; raise ValueError
steps = []; working = [_fake(1, steps), _fake(3, steps), _boom()]
for _ in range(4):
    bot.step_orders(working)
assert steps == [1, 3, 3, 3] and working == []
print("parallel orders ok")

# EOD close follows IBKR's real market close (half days close at 13:00 ET), 15 min early.
from datetime import date, datetime as _dt
hrs = ("20261223:0930-20261223:1600;20261224:0930-20261224:1300;20261225:CLOSED;"
       "20261215:2100-20261216:2000;20261216:0930-20261216:1600")
assert bot.market_close_from_hours(hrs, date(2026, 12, 24)) == (13, 0)
assert bot.market_close_from_hours(hrs, date(2026, 12, 16)) == (16, 0)   # skips the overnight session
assert bot.market_close_from_hours(hrs, date(2026, 12, 25)) == (16, 0)  # CLOSED: found, cutoff unused
assert bot.market_close_from_hours(hrs, date(2026, 12, 26)) is None      # not listed: don't cache, retry
assert bot.market_close_from_hours("20261224:0930-1300", date(2026, 12, 24)) is None  # unknown format
bot._market_close = None
class _FakeIB:
    def reqContractDetails(self, c):
        class D: liquidHours = "20200102:0930-20200102:1600"
        return [D()]
_real_ib, bot.ib = bot.ib, _FakeIB()
bot._refresh_market_close()   # today isn't in the fake hours → must not be cached
bot.ib = _real_ib
assert bot._market_close is None
bot._market_close = (date(2026, 12, 24), (13, 0))
assert bot.eod_cutoff(_dt(2026, 12, 24, 12, 0, tzinfo=bot.ET)).strftime("%H:%M") == "12:45"
assert bot.eod_cutoff(_dt(2026, 12, 23, 12, 0, tzinfo=bot.ET)).strftime("%H:%M") == "15:45"  # stale cache → normal day
print("half day ok")

# ── Exit settlement, EOD double cover, orphan adoption (fake IB; CSV writers stubbed) ──
import types, time as _time, datetime as _dtm
closes = []
_saved = {n: getattr(bot, n) for n in ('ib', 'log_trade', 'log_detailed_trade', 'log_strategy_trade',
                                        'save_positions_state', '_ibkr_time_cache')}
bot.log_trade = bot.log_detailed_trade = bot.log_strategy_trade = lambda *a, **k: None
bot.save_positions_state = lambda: None
_real_close = bot._log_position_close
def _rec_close(t, p, price, qty, action='EOD_CLOSE'):
    closes.append((t, qty, action))
bot._log_position_close = _rec_close
SN = types.SimpleNamespace
def _trade(oid, sym, action, qty, status='Submitted', filled=0, avg=0.0):
    return SN(order=SN(orderId=oid, action=action, totalQuantity=qty), contract=SN(symbol=sym),
              orderStatus=SN(status=status, filled=filled, avgFillPrice=avg))
class FakeIB:
    def __init__(s, trades=(), portfolio=()):
        s.t, s.p, s.placed, s.cancelled, s.on_sleep = list(trades), list(portfolio), [], [], None
    def isConnected(s): return True
    def trades(s): return s.t
    def openTrades(s): return [t for t in s.t if t.orderStatus.status in ('Submitted', 'PreSubmitted', 'PendingSubmit')]
    def portfolio(s): return s.p
    def positions(s): return s.p
    def cancelOrder(s, o): s.cancelled.append(o.orderId)
    def placeOrder(s, c, o):
        s.placed.append((o.action, o.totalQuantity)); t = _trade(900 + len(s.placed), c.symbol, o.action, o.totalQuantity)
        s.t.append(t); return t
    def sleep(s, x=0):
        if s.on_sleep: s.on_sleep()
    def qualifyContracts(s, *c): return list(c)
def _pos(shares=340, **kw):
    p = {'shares': shares, 'entry_price': 0.29, 'alert_price': 0.29, 'direction': 'SHORT', 'contract': SN(symbol='MGRX'),
         'entry_time': bot.get_et() - _dtm.timedelta(minutes=40), 'strategies': []}
    p.update(kw); return p
def _at_et(h, m):  # pin the bot clock to a weekday at h:m ET
    et = _dtm.datetime(2026, 12, 9, h, m, tzinfo=bot.ET)
    bot._ibkr_time_cache = (et.astimezone(_dtm.timezone.utc), _time.monotonic())

# 1. A time exit that ends partly filled logs its fill and frees the rest for a re-priced exit.
_at_et(14, 0)
bot.ib = FakeIB([_trade(50, 'MGRX', 'BUY', 340, 'Cancelled', 300, 0.2893)], [SN(contract=SN(symbol='MGRX'), position=-40)])
bot.active_positions.clear(); bot.active_positions['MGRX'] = _pos(sl_order_id=50, time_exit_fired=True)
bot.check_bracket_fills()
p = bot.active_positions['MGRX']
assert closes == [('MGRX', 300, 'BRACKET_SL')] and p['shares'] == 40, (closes, p['shares'])
assert p['sl_order_id'] is None and not p['time_exit_fired'] and p['exit_tries'] == 1

# 2. A working time exit older than TIME_EXIT_REPRICE_SEC is cancelled so it can be re-priced.
bot.ib = FakeIB([_trade(51, 'MGRX', 'BUY', 40)])
p.update(sl_order_id=51, time_exit_fired=True, sl_placed_mono=_time.monotonic() - bot.TIME_EXIT_REPRICE_SEC - 1)
bot.check_bracket_fills()
assert bot.ib.cancelled == [51]

# 3. EOD never double-covers: the time exit fills while EOD cancels it → no market BUY.
closes.clear(); _at_et(15, 46); bot._eod_closed_today = None
te = _trade(52, 'MGRX', 'BUY', 340)
bot.ib = FakeIB([te], [SN(contract=SN(symbol='MGRX'), position=-340)])
def _fill(): te.orderStatus.status, te.orderStatus.filled, te.orderStatus.avgFillPrice = 'Filled', 340, 0.28
bot.ib.on_sleep = _fill
bot.active_positions.clear(); bot.active_positions['MGRX'] = _pos(sl_order_id=52, time_exit_fired=True)
bot.check_eod_close()
assert bot.ib.placed == [], bot.ib.placed

# 4. Reconcile adopts an untracked short after seeing it twice (portfolio lag guard); no blind market order.
_at_et(5, 0); bot.active_positions.clear(); bot.pending_tickers.clear(); bot._orphan_seen.clear()
bot.ib = FakeIB([], [SN(contract=SN(symbol='WTF', localSymbol='WTF'), position=-85, averageCost=1.14, marketPrice=1.12)])
bot._last_reconcile = None; bot.reconcile_portfolio()
assert 'WTF' not in bot.active_positions
bot._last_reconcile = None; bot.reconcile_portfolio()
a = bot.active_positions['WTF']
assert a['shares'] == 85 and a['entry_price'] == 1.14 and bot.ib.placed == []
assert a['exit_after_min'] == 0  # its own time exit covers it next pass, even with hold-to-EOD

# 5. A rejected exit re-arms at most TIME_EXIT_MAX_TRIES times, then waits for EOD (no 1/s order loop).
_at_et(14, 0); closes.clear()
bot.ib = FakeIB([_trade(60, 'MGRX', 'BUY', 40, 'Cancelled', 0)])
bot.active_positions.clear(); bot.active_positions['MGRX'] = p = _pos(40, sl_order_id=60, time_exit_fired=True,
                                                                         exit_tries=bot.TIME_EXIT_MAX_TRIES)
bot.check_bracket_fills()
assert p['time_exit_fired'] and p['sl_order_id'] is None and closes == []

# 6. Inactive is not final: cancel it and keep tracking it, don't re-arm a second BUY.
bot.ib = FakeIB([_trade(61, 'MGRX', 'BUY', 40, 'Inactive', 0)])
p.update(sl_order_id=61, exit_tries=0)
bot.check_bracket_fills()
assert bot.ib.cancelled == [61] and p['sl_order_id'] == 61 and p['shares'] == 40

# 7. No adoption while a BUY for that ticker is still working (e.g. an EOD cover IBKR hasn't filled).
_at_et(5, 0); bot.active_positions.clear(); bot._orphan_seen.clear()
bot.ib = FakeIB([_trade(70, 'WTF', 'BUY', 85)],
                [SN(contract=SN(symbol='WTF', localSymbol='WTF'), position=-85, averageCost=1.14, marketPrice=1.12)])
for _ in range(2):
    bot._last_reconcile = None; bot.reconcile_portfolio()
assert 'WTF' not in bot.active_positions

for n, v in _saved.items(): setattr(bot, n, v)
bot._log_position_close = _real_close; bot.active_positions.clear()
print("exit settlement ok")

# Strategy Dec 11: hold to the EOD cover (no 30-min exit) — except adopted carry-overs, which
# still get an immediate time exit; and no new shorts after ENTRY_END_ET (09:30 ET).
_saved = {n: getattr(bot, n) for n in ('ib', 'save_positions_state', '_ibkr_time_cache', 'SHORT_TIME_EXIT_MIN')}
bot.save_positions_state = lambda: None
bot.SHORT_TIME_EXIT_MIN = None
_at_et(5, 0)
bot.ib = FakeIB([], [SN(contract=SN(symbol='A'), position=-10, marketPrice=1.0),
                     SN(contract=SN(symbol='B'), position=-10, marketPrice=1.0)])
bot.active_positions.clear()
bot.active_positions['A'] = _pos(10, contract=SN(symbol='A'), exit_after_min=0)   # adopted
bot.active_positions['B'] = _pos(10, contract=SN(symbol='B'))                     # normal entry
bot.check_time_exits()
assert bot.ib.placed == [('BUY', 10)] and bot.active_positions['A']['time_exit_fired'], bot.ib.placed
assert not bot.active_positions['B'].get('time_exit_fired')
bot._scan_last = float('-inf'); _at_et(9, 31); bot.poll_scanner()
assert bot._scan_last == float('-inf')          # gated: no poll after the entry window
# exit_after_min survives a restart, and a short carried from an earlier day is covered at once.
import tempfile, os as _os
from datetime import time as dtime_
_saved_file = bot.POSITIONS_STATE_FILE
bot.POSITIONS_STATE_FILE = _os.path.join(tempfile.mkdtemp(), 'positions_state.json')   # never the live file
bot.save_positions_state = _saved['save_positions_state']
_at_et(5, 0)
bot.active_positions.clear()
bot.active_positions['A'] = _pos(10, contract=SN(symbol='A'), exit_after_min=0)                       # adopted today
bot.active_positions['C'] = _pos(10, contract=SN(symbol='C'), entry_time=bot.get_et() - _dtm.timedelta(days=1))  # yesterday
with bot.positions_lock: bot.save_positions_state()
bot.active_positions.clear()
bot.ib = FakeIB([], [SN(contract=SN(symbol=t), position=-10) for t in 'AC'])
bot.load_positions_state()
assert bot.active_positions['A']['exit_after_min'] == 0 and bot.active_positions['C']['exit_after_min'] == 0
bot.POSITIONS_STATE_FILE = _saved_file
for n, v in _saved.items(): setattr(bot, n, v)
bot.active_positions.clear()
print("entry window ok")

# strategy.json: the live rule (re-selected monthly by research/regime.py) is validated before the bot trades on it.
import json as _json
_tmp = _os.path.join(tempfile.mkdtemp(), 'strategy.json')
def _w(**kw):
    d = dict(rule='trig2 04-0930 holdEOD', trig_pct=100, entry_start='04:00', entry_end='09:30', hold_min=None) | kw
    open(_tmp, 'w').write(_json.dumps(d)); return _tmp
assert bot.load_strategy(_w()) == (100.0, dtime_(4, 0), dtime_(9, 30), None)
assert bot.load_strategy(_w(hold_min=60, entry_start='09:30', entry_end='15:45'))[1:] == (dtime_(9, 30), dtime_(15, 45), 60.0)
for bad in (dict(trig_pct=5), dict(entry_start='10:00', entry_end='09:30'), dict(hold_min=0), dict(entry_end='25:00')):
    try:
        bot.load_strategy(_w(**bad)); raise AssertionError(f"accepted {bad}")
    except ValueError:
        pass
# entries only inside [ENTRY_START_ET, ENTRY_END_ET)
_saved = {n: getattr(bot, n) for n in ('ib', '_ibkr_time_cache', 'STRATEGIES', 'MIN_PCT_CHANGE', 'scan_once')}
bot.ib = FakeIB(); bot.STRATEGIES = [('x', 50.0, dtime_(9, 30), dtime_(15, 45), None)]
bot._scan_last = float('-inf'); _at_et(8, 0); bot.poll_scanner()
assert bot._scan_last == float('-inf')          # before the window: no poll
# a window opening after 04:10 shorts what is already listed at the open (the backtest does); no restart seeding
class _Seen(Exception): pass
def _seen(day): raise _Seen
_su = bot.traded_today
bot.scan_once = lambda *a, **k: [SN(rank=0, contractDetails=SN(contract=SN(symbol='ZZ')))]
bot.traded_today = _seen
bot._scan_prev, bot._scan_last = None, float('-inf'); _at_et(9, 31)
try:
    bot.poll_scanner(); raise AssertionError("seeded at the window open")
except _Seen:
    pass
bot._scan_prev, bot._scan_last = None, float('-inf'); _at_et(10, 30); bot.poll_scanner()   # restart mid-window: seed
assert bot._scan_prev[1] == {'ZZ'}
bot.traded_today = _su; bot._scan_prev = None
for n, v in _saved.items(): setattr(bot, n, v)
print("strategy file ok")

# Two strategies in disjoint windows (main premarket + a regular-hours challenger, challenger.json).
import queue as _q
_saved = {n: getattr(bot, n) for n in ('ib', '_ibkr_time_cache', 'STRATEGIES', 'MIN_PCT_CHANGE', 'order_queue', 'scan_once',
                                       'traded_today', 'restricted_today', 'prev_closes', 'log_signal')}
_P = ('main', 100.0, dtime_(4, 0), dtime_(9, 30), None)
bot.STRATEGIES = [_P]
for bad, good in ((dict(entry_start='08:00', entry_end='10:00'), False), ({}, True)):
    _cf = _w(rule='trig1.5 0930-1545 hold120', trig_pct=50, entry_start='09:30', entry_end='15:45', hold_min=120) if good \
        else _w(**bad)
    try:
        bot.add_challenger(_cf); assert good, "accepted an overlapping challenger"
    except ValueError:
        assert not good
assert bot.STRATEGIES[1] == ('trig1.5 0930-1545 hold120', 50.0, dtime_(9, 30), dtime_(15, 45), 120.0), bot.STRATEGIES
assert bot.active_strategy(dtime_(8, 0))[0] == 'main' and bot.active_strategy(dtime_(10, 0))[1] == 50.0
assert bot.active_strategy(dtime_(15, 50)) is None and bot.active_strategy(dtime_(3, 0)) is None
# at 09:30 the challenger takes over: its trigger, its hold, and stocks already listed premarket count as new
bot.ib = FakeIB(); bot.order_queue = _q.Queue()
bot.scan_once = lambda *a, **k: [SN(rank=0, contractDetails=SN(contract=SN(symbol='ZZ')))]
bot.traded_today = bot.restricted_today = lambda day: set()
bot.prev_closes = lambda syms, day: {'ZZ': 1.0}
bot.log_signal = lambda *a, **k: None
_at_et(9, 45); bot._scan_last = float('-inf')   # a late first challenger poll still counts the open list as new
bot._scan_prev, bot._scan_strategy = (bot.get_et().strftime('%Y-%m-%d'), {'ZZ'}), 'main'
bot.poll_scanner()
o = bot.order_queue.get_nowait()
assert (o['ticker'], o['price'], o['exit_after_min'], o['pct_change']) == ('ZZ', 1.5, 120.0, '>=+50%'), o
bot.pending_tickers.discard('ZZ'); bot._scan_prev = None
for n, v in _saved.items(): setattr(bot, n, v)
assert bot._exit_config_tag(120.0) == 'TIME:120min' and bot._exit_config_tag(None) == 'EOD_ONLY'   # stop_percent column
print("two strategies ok")

# Every scanner poll cancels its IBKR subscription, also when it times out. reqScannerDataAsync only cancels after
# the reply, so timed-out polls stayed open until IBKR refused new ones (error 322, Dec 17 2026).
_saved = {n: getattr(bot, n) for n in ('ib',)}
class _ScanIB:
    cancelled = []
    def reqScannerSubscription(self, *a):
        self.sub = bot.ScanDataList(); return self.sub
    def cancelScannerSubscription(self, s): self.cancelled.append(s)
bot.ib = _ScanIB()
try:
    bot.scan_once([], timeout=0.05); raise AssertionError("no reply but no timeout")
except bot.asyncio.TimeoutError:
    pass
assert bot.ib.cancelled == [bot.ib.sub], "timed-out poll left its subscription open"
def _reply():
    bot.ib.sub.append('row'); bot.ib.sub.updateEvent.emit(bot.ib.sub)
bot.util.getLoop().call_later(0.01, _reply)
assert bot.scan_once([], timeout=2) == ['row'] and len(bot.ib.cancelled) == 2 and bot.ib.cancelled[1] is bot.ib.sub
for n, v in _saved.items(): setattr(bot, n, v)
print("scanner cancel ok")
