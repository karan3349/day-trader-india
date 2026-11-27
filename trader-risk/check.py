#!/usr/bin/env python3
"""Pre-trade risk check for trader-risk. Standard library only, no network.

Reads the proposed orders (trader/orders.json) and checks every one against
your rules (trader/config.json), your account (trader/portfolio.json),
prices (trader/prices.json) and what was placed today (trader/state/broker.json).
Each order gets PASS or BLOCK with the reasons. Orders are checked in file
order as if each PASS had filled, so buys that are fine one by one but break
a limit together are caught.

    python3 check.py                                 # the trader/ files, writes trader/state/risk.json
    python3 check.py --now "2026-10-19 10:15"        # pin the clock (IST)
    python3 check.py --orders trader/orders.json --json
    python3 check.py --no-write                      # check without recording the verdicts
    python3 check.py --master trader/scripmaster.json  # lot sizes and monthly expiries for F&O orders

Entries and exits. An ENTRY opens or adds to a position (a buy, or a sell
that would go short). An EXIT only reduces what you hold. Getting out must
always be possible: an exit is checked for format, asset and short sales
only; every other rule turns into a warning for it.

What blocks an order (every order):

  format        missing symbol or side, both or neither of qty / notional,
                a rupee amount (notional) instead of qty (Indian brokers take
                whole shares only), a fractional qty, a limit order without a
                limit price, unknown type; a bracket that is not day / gtc or
                misses a leg
  asset         anything that is not an NSE / BSE stock or ETF symbol, or an
                NFO stock future / option (below); futures need
                "allow_stock_fno": true, bought options need "allow_stock_fno"
                and "allow_options" both true
  stock F&O     (an F&O order, on top of asset) only STOCK derivatives with a
                MONTHLY expiry, in Angel One's symbol form: RELIANCE24NOV26FUT
                or RELIANCE24NOV262500CE (name, DDMMMYY, strike). Index
                contracts (NIFTY, BANKNIFTY, FINNIFTY, MIDCPNIFTY, SENSEX) and
                weekly or oddly named contracts are blocked. Exchange must be
                NFO. qty must be a whole number of lots (lot size from the
                scrip master, else plan.lot_size)
  short         selling more than you hold, unless "allow_short": true
                (short options and short futures stay off)

What blocks an entry (on top):

  blocked       a ticker on your "blocked" list
  size          under min_order_usd, over max_order_usd (the _usd keys are
                rupees; the names stay so one config file serves every skill)
  position      the stock would be over max_position_pct of the account
  cash          the buy would dip into your cash buffer, or need margin
  capital       what is already deployed plus this order is over
                max_total_capital_inr (default Rs 50,000). Deployed money is
                a stock at cost, a bought option at premium x qty, a future at
                futures_margin_pct (default 20) of its value: an ESTIMATE, the
                broker's margin calculator is the truth. Open exposure comes
                from trader/portfolio.json, earlier orders in this batch and
                entries trader-broker placed today
  expiry        an F&O contract with fno_no_entry_within_days (default 2)
                trading days or fewer left, counting from tomorrow up to and
                including the expiry day (theta and settlement risk)
  duplicate     the same symbol and side twice in this batch, or already
                placed today (trader/state/broker.json)
  daily limit   max_orders_per_day orders placed today
  stop          no stop while "require_stop": true (a bracket stop_loss_stop_price
                or the order's plan stop); a stop on the wrong side of the entry
  loss          qty x (entry - stop) over max_loss_per_trade_usd. The entry is
                the limit price for a limit order, else the HIGHER of the plan's
                entry and a fresh price (under 15 minutes old), so a stale plan
                cannot understate the risk
  reward:risk   (target - entry) / (entry - stop) under min_reward_risk
  daily loss    the max losses at the stops of today's entries plus this one
                over max_daily_loss_usd (win or lose, each counts in full)
  trades        max_trades_per_day entries already placed today
  window        before no_entries_before or after no_entries_after (IST), or
                the market is closed (weekend, NSE holiday, outside 09:15 to
                15:30)

Defaults are a Rs 50,000 account: max order Rs 25,000, max loss Rs 750 a
trade (1.5%), Rs 1,500 a day (2 full losses). Stock futures and short options
carry physical settlement and unlimited risk: this pack supports bought
options and futures only, and only on monthly stock contracts.

Exit code 0 when every order passes, 1 when any order is blocked.
The verdicts go to trader/state/risk.json with a fingerprint of each order,
so trader-broker only shows an order as ready if THIS exact order passed today.
"""

import argparse
import datetime
import hashlib
import json
import os
import re
import sys

DEFAULTS = {   # a Rs 50,000 account
    "budget": None, "cash_buffer_pct": 10, "max_position_pct": 50, "max_order_usd": 25000,
    "min_order_usd": 500, "max_loss_per_trade_usd": 750, "max_daily_loss_usd": 1500, "max_trades_per_day": 3,
    "max_orders_per_day": 10, "min_reward_risk": 1.0, "require_stop": True,
    "no_entries_before": "09:30", "no_entries_after": "15:00", "flat_by": "15:15",
    "paper": True, "blocked": [], "allow_options": False, "allow_margin": False, "allow_short": False,
    "max_total_capital_inr": 50000, "futures_margin_pct": 20, "allow_stock_fno": False,
    "fno_no_entry_within_days": 2,
}
ORDER_FIELDS = ("symbol", "side", "qty", "notional", "type", "time_in_force", "limit_price",
                 "stop_price", "trail_price", "trail_percent", "extended_hours", "client_order_id",
                 "order_class", "take_profit_limit_price", "stop_loss_stop_price",
                 "stop_loss_limit_price", "advanced_instructions")
PRICE_FIELDS = ("qty", "notional", "limit_price", "stop_price", "take_profit_limit_price",
                "stop_loss_stop_price", "stop_loss_limit_price")
TYPES = {"market", "limit", "stop", "stop_limit", "trailing_stop"}
TIFS = {"day", "gtc", "opg", "cls", "ioc", "fok"}
DERIV = re.compile(r"^[A-Z&\-]+\d{2}[A-Z0-9]*(FUT|CE|PE)$")   # NIFTY26NOVFUT, NIFTY2611324000CE
# Angel One's NFO symbol: name, expiry DDMMMYY, then FUT or strike + CE / PE
CONTRACT = re.compile(r"^(?P<name>[A-Z&\-]+?)(?P<dd>\d{2})(?P<mon>[A-Z]{3})(?P<yy>\d{2})"
                      r"(?:(?P<fut>FUT)|(?P<strike>\d+(?:\.\d+)?)(?P<cp>CE|PE))$")
MONTHS = {m: i for i, m in enumerate(("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT",
                                      "NOV", "DEC"), 1)}
INDEX_NAMES = {"NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "SENSEX", "BANKEX", "NIFTYNXT50"}
FNO_TYPES = ("OPTSTK", "FUTSTK", "OPTIDX", "FUTIDX")
TICKER = re.compile(r"^[A-Z0-9&\-]{1,20}(\.(NS|BO))?$")
HHMM = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
EPS = 0.005
TICK = 0.05   # NSE cash-segment tick size
FRESH_MINUTES = 15
REF_WORDS = {"plan": "the plan's entry", "price": "the latest price", "limit": "the limit price",
             "stop price": "the stop price", "stale price": "an old price"}

NSE_HOLIDAYS = {   # NSE holiday-master API, read 2026-11-03 (weekday closures; weekend ones are harmless)
    "2026-01-15": "Municipal Corporation Election - Maharashtra",
    "2026-01-26": "Republic Day",
    "2026-02-15": "Mahashivratri",
    "2026-03-03": "Holi",
    "2026-03-21": "Id-Ul-Fitr (Ramadan Eid)",
    "2026-03-26": "Shri Ram Navami",
    "2026-03-31": "Shri Mahavir Jayanti",
    "2026-04-03": "Good Friday",
    "2026-04-14": "Dr. Baba Saheb Ambedkar Jayanti",
    "2026-05-01": "Maharashtra Day",
    "2026-05-28": "Bakri Id",
    "2026-06-26": "Muharram",
    "2026-08-15": "Independence Day",
    "2026-09-14": "Ganesh Chaturthi",
    "2026-10-02": "Mahatma Gandhi Jayanti",
    "2026-10-20": "Dussehra",
    "2026-11-08": "Diwali Laxmi Pujan",
    "2026-11-10": "Diwali-Balipratipada",
    "2026-11-24": "Prakash Gurpurb Sri Guru Nanak Dev",
    "2026-12-25": "Christmas",
}
CALENDAR_YEARS = (2026,)
OPEN = datetime.time(9, 15)
CLOSE = datetime.time(15, 30)
IST = datetime.timedelta(hours=5, minutes=30)   # fixed offset, India has no DST


class RiskError(Exception):
    pass


# ---------------------------------------------------------------- time (IST, fixed UTC+5:30)

def to_ist(utc):
    return utc.replace(tzinfo=None) + IST


def ist_to_utc(local):
    return local - IST


def parse_now(text):
    """ISO time -> naive UTC. A time without an offset is taken as IST."""
    if not text:
        return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0, tzinfo=None)
    t = text.strip().replace("Z", "+00:00")
    try:
        dt = datetime.datetime.fromisoformat(t)
    except ValueError:
        raise RiskError("--now wants a time like \"2026-11-03 10:15\" (IST) or ...Z (UTC)")
    if dt.tzinfo is None:
        return ist_to_utc(dt)
    return (dt - dt.utcoffset()).replace(tzinfo=None)


def parse_utc(text):
    if not text:
        return None
    try:
        dt = datetime.datetime.fromisoformat(str(text).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = (dt - dt.utcoffset()).replace(tzinfo=None)
    return dt


def trading_day(d):
    """(is_trading_day, reason). Weekends and the NSE holiday list."""
    if d.weekday() >= 5:
        return False, "weekend"
    name = NSE_HOLIDAYS.get(d.isoformat())
    if name:
        return False, "NSE holiday: " + name
    return True, ""


# ---------------------------------------------------------------- stock F&O helpers

def parse_contract(sym):
    """RELIANCE24NOV26FUT / RELIANCE24NOV262500CE -> dict, or None when it is not that form."""
    m = CONTRACT.match(sym or "")
    if not m or m.group("mon") not in MONTHS:
        return None
    try:
        expiry = datetime.date(2000 + int(m.group("yy")), MONTHS[m.group("mon")], int(m.group("dd")))
    except ValueError:
        return None
    strike = _f(m.group("strike"))
    if not m.group("fut") and not (strike and strike > 0):
        return None
    return {"name": m.group("name"), "expiry": expiry, "kind": "FUT" if m.group("fut") else m.group("cp"),
            "strike": strike}


def master_date(text):
    """Angel's master writes the expiry as 28NOV2026 (a few feeds use 28-Nov-2026)."""
    t = str(text or "").replace("-", "").strip().upper()
    try:
        return datetime.date(int(t[5:9]), MONTHS[t[2:5]], int(t[:2]))
    except (ValueError, KeyError, IndexError):
        return None


def load_master(path):
    """Angel One scrip master (OpenAPIScripMaster.json) -> {"rows": {symbol: row}, "last": {...}}.
    Keeps the NFO derivative rows only. None when the file is missing. "last" maps (name, year, month) to the
    latest expiry of that month: that one is the monthly expiry."""
    if not path or not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError) as e:
        raise RiskError("the scrip master %s is not valid JSON: %s" % (path, e))
    if not isinstance(data, list):
        raise RiskError("the scrip master %s should be a JSON list of instruments" % path)
    rows, last = {}, {}
    for r in data:
        if not isinstance(r, dict) or r.get("exch_seg") != "NFO" or r.get("instrumenttype") not in FNO_TYPES:
            continue
        d = master_date(r.get("expiry"))
        sym = str(r.get("symbol") or "").upper()
        if not d or not sym:
            continue
        lot = _f(r.get("lotsize"))
        rows[sym] = {"name": str(r.get("name") or "").upper(), "expiry": d, "lot": int(lot) if lot else None,
                     "type": r["instrumenttype"], "token": r.get("token")}
        k = (rows[sym]["name"], d.year, d.month)
        if k not in last or d > last[k]:
            last[k] = d
    return {"rows": rows, "last": last}


def is_monthly(info, master_row, master):
    """True when the contract's expiry is its month's monthly expiry. With a scrip master: the latest expiry of
    that name in that month. Without one (a heuristic): a weekday in the last 10 days of the month."""
    d = info["expiry"]
    if master and master_row:
        return master["last"].get((master_row["name"], d.year, d.month)) == d
    nxt = datetime.date(d.year + (d.month == 12), d.month % 12 + 1, 1)
    return d.weekday() < 5 and (nxt - d).days <= 10


def trading_days_left(today, expiry):
    """Trading days after today up to and including the expiry day (0 when it has passed or is today)."""
    n, d = 0, today
    while d < expiry:
        d += datetime.timedelta(days=1)
        if trading_day(d)[0]:
            n += 1
    return n


def fno_exposure(info, value, c):
    """Money an F&O order ties up: a bought option costs its premium, a future needs margin (an estimate)."""
    if info and info["kind"] == "FUT":
        return value * float(c.get("futures_margin_pct") or 20) / 100.0
    return value


def hhmm(value, key):
    """"09:30" -> time(9, 30); None or "" -> None (that bound is off)."""
    if value in (None, "", False):
        return None
    m = HHMM.match(str(value).strip())
    if not m:
        raise RiskError("%s must be an IST time like \"09:30\", got %r" % (key, value))
    return datetime.time(int(m.group(1)), int(m.group(2)))


def window_check(now_ist, c):
    """Reasons an entry cannot be placed now (IST). Empty when the window is off."""
    before = hhmm(c.get("no_entries_before"), "no_entries_before")
    after = hhmm(c.get("no_entries_after"), "no_entries_after")
    if before is None and after is None:
        return [], []
    warns = []
    d, t = now_ist.date(), now_ist.time().replace(second=0, microsecond=0)
    if d.year not in CALENDAR_YEARS:
        warns.append("the holiday list covers %s only: check nseindia.com for %s"
                     % (" and ".join(map(str, CALENDAR_YEARS)), d.isoformat()))
    ok, why = trading_day(d)
    stamp = now_ist.strftime("%a %Y-%m-%d %H:%M")
    if not ok:
        return ["window: the market is closed today (%s, %s IST)" % (why, stamp)], warns
    if t < OPEN or now_ist.time() >= CLOSE:
        return ["window: the market is closed (%s IST; the session is %s to %s)"
                % (stamp, OPEN.strftime("%H:%M"), CLOSE.strftime("%H:%M"))], warns
    if before is not None and t < before:
        return ["window: no new entries before %s IST (it is %s)" % (before.strftime("%H:%M"),
                                                                     t.strftime("%H:%M"))], warns
    if after is not None and t > after:
        return ["window: no new entries after %s IST (it is %s)" % (after.strftime("%H:%M"),
                                                                    t.strftime("%H:%M"))], warns
    return [], warns


# ---------------------------------------------------------------- files and helpers

def read_json(path, what, required=True):
    if not path or not os.path.exists(path):
        if required:
            raise RiskError("no %s at %s" % (what, path))
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except json.JSONDecodeError as e:
        raise RiskError("%s is not valid JSON: %s" % (path, e))


def fingerprint(order):
    """Same function in trader-broker/ticket.py: the exact order that was checked."""
    core = {k: order[k] for k in ORDER_FIELDS if k in order and order[k] is not None}
    blob = json.dumps(core, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def money(x):
    """Rupees with Indian digit grouping: Rs 12,34,567.50"""
    x = float(x)
    sign = "-" if x < 0 else ""
    whole, _, frac = ("%.2f" % abs(x)).partition(".")
    head, tail = whole[:-3], whole[-3:]
    if head:
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        tail = ",".join(parts) + "," + tail
    return "%sRs %s%s" % (sign, tail, "" if frac == "00" else "." + frac)


def _tick(x):
    """A price to the 0.05 tick, half up (1307.475 -> 1307.5)."""
    return int(float(x) / TICK + 0.5 + 1e-9) * TICK


def _p(x):
    return "%.2f" % float(x)


def account(cfg, portfolio, prices):
    """Starting account: cash and position values. No portfolio = a fresh
    account funded with the budget."""
    warnings = []
    if portfolio is None:
        budget = _f(cfg.get("budget"))
        if not budget:
            raise RiskError("no trader/portfolio.json and no budget in the config: "
                            "nothing to check the orders against")
        return {"cash": budget, "shares": {}, "values": {}}, warnings
    cash = _f(portfolio.get("cash"))
    if cash is None:
        raise RiskError("portfolio.json needs a \"cash\" number")
    shares, values = {}, {}
    for p in portfolio.get("positions", []):
        t = str(p.get("ticker") or p.get("symbol") or "").upper()
        if not t:
            continue
        n = _f(p.get("shares", p.get("qty")))
        if n is None:
            n = sum(_f(l.get("shares")) or 0 for l in p.get("lots", []))
        shares[t] = shares.get(t, 0) + n
        info = parse_contract(t)
        if prices.get(t):
            values[t] = fno_exposure(info, shares[t] * prices[t], cfg)
        else:
            basis = sum(_f(l.get("cost")) or 0 for l in p.get("lots", []))
            values[t] = fno_exposure(info, basis, cfg)
            warnings.append("no price for %s: valued at its cost basis %s" % (t, money(basis)))
    return {"cash": cash, "shares": shares, "values": values}, warnings


def rec_day(rec):
    return str(rec.get("date") or str(rec.get("at", ""))[:10])


def rec_is_entry(rec):
    """trader-broker logs the kind trader-risk gave; older records: a buy is an entry."""
    k = rec.get("kind")
    if k:
        return k == "entry"
    return str(rec.get("side", "")).lower() == "buy"


def placed_today(state, today):
    """Orders recorded as placed today by trader-broker."""
    out = []
    for rec in (state or {}).get("orders", []):
        if rec.get("status") == "placed" and rec_day(rec) == today:
            out.append(rec)
    return out


# ---------------------------------------------------------------- the check

def check(orders, cfg, portfolio=None, prices=None, state=None, today=None, now=None, price_times=None,
          master=None):
    """Pure function. Returns {"results": [...], "pass": n, "block": n, "warnings": [...]}.

    now          naive UTC (default: the real clock); its IST date is "today"
    price_times  {SYM: naive UTC time of that price}; None = every price counts as fresh
    master       load_master() of Angel's scrip master: lot sizes and monthly expiries (optional)"""
    c = dict(DEFAULTS)
    c.update(cfg or {})
    prices = {str(k).upper(): float(v) for k, v in (prices or {}).items() if _f(v)}
    now_utc = now or parse_now(None)
    now_ist = to_ist(now_utc)
    today = today or now_ist.date().isoformat()
    acct, top_warn = account(c, portfolio, prices)
    blocked = {str(b).upper() for b in c.get("blocked") or []}
    done_today = placed_today(state, today)
    count_today = len(done_today)
    entries_today = [r for r in done_today if rec_is_entry(r)]
    loss_today = 0.0
    for r in entries_today:
        ml = _f(r.get("max_loss"))
        if ml is None:
            top_warn.append("an entry placed today (%s %s) has no max loss in the log; not counted in "
                            "the daily loss" % (r.get("side"), r.get("symbol")))
        else:
            loss_today += ml
    placed_keys = {(str(r.get("symbol", "")).upper(), r.get("side")) for r in done_today}
    extra = {}   # money tied up by entries placed today that trader/portfolio.json does not show yet
    for r in entries_today:
        rs, rq = str(r.get("symbol", "")).upper(), _f(r.get("qty"))
        if not rs or not rq or rs in acct["values"]:
            continue
        if prices.get(rs):
            extra[rs] = extra.get(rs, 0.0) + fno_exposure(parse_contract(rs), rq * prices[rs], c)
        else:
            top_warn.append("an entry placed today (%s) has no price in trader/prices.json: its money is not "
                            "counted against max_total_capital_inr" % rs)
    win_reasons, win_warns = window_check(now_ist, c)
    seen = set()
    results = []
    batch_entries, batch_loss = 0, 0.0
    if not c.get("paper", True):
        top_warn.append("LIVE account (\"paper\": false): these orders use real money")
    top_warn.extend(win_warns)

    def fresh(sym):
        if sym not in prices:
            return None
        if price_times is None:
            return prices[sym]
        t = price_times.get(sym)
        if t is None:
            return None
        age = (now_utc - t).total_seconds()
        return prices[sym] if -60 <= age <= FRESH_MINUTES * 60 else None

    for i, o in enumerate(orders, 1):
        reasons, warns, info = [], [], []
        later = []                       # entry-only reasons, turned into warnings for an exit
        sym = str(o.get("symbol", "")).strip().upper()
        side = str(o.get("side", "")).strip().lower()
        typ = str(o.get("type", "market")).strip().lower()
        tif = str(o.get("time_in_force", "day")).strip().lower()
        qty, notional = o.get("qty"), o.get("notional")
        plan = o.get("plan") if isinstance(o.get("plan"), dict) else {}
        oc = str(o.get("order_class") or "").strip().lower()
        legs = o.get("take_profit_limit_price") is not None or o.get("stop_loss_stop_price") is not None
        bracket = oc == "bracket" or (not oc and legs)
        value = None

        # format
        if not sym:
            reasons.append("format: no symbol")
        if side not in ("buy", "sell"):
            reasons.append("format: side must be buy or sell, got %r" % o.get("side"))
        if notional is not None:
            reasons.append("format: Indian brokers take a whole-share qty, not a rupee amount (notional)")
        elif qty is None:
            reasons.append("format: give a whole-share qty")
        for k in PRICE_FIELDS:
            if o.get(k) is not None:
                v = _f(o.get(k))
                if v is None or v <= 0:
                    reasons.append("format: %s must be a positive number, got %r" % (k, o.get(k)))
                elif k == "qty" and abs(v - round(v)) > 1e-9:
                    reasons.append("format: qty must be whole shares, got %r" % o.get(k))
        if typ not in TYPES:
            reasons.append("format: unknown order type %r" % typ)
        if tif not in TIFS:
            reasons.append("format: unknown time_in_force %r" % tif)
        if typ in ("limit", "stop_limit") and o.get("limit_price") is None:
            reasons.append("format: a %s order needs a limit_price" % typ)
        if typ in ("stop", "stop_limit") and o.get("stop_price") is None:
            reasons.append("format: a %s order needs a stop_price" % typ)
        if o.get("extended_hours"):
            reasons.append("format: no extended-hours trading on the NSE cash market (09:15 to 15:30 only)")
        if o.get("stop_loss_limit_price") is not None and o.get("stop_loss_stop_price") is None:
            reasons.append("format: stop_loss_limit_price needs a stop_loss_stop_price")
        if bracket:
            if tif not in ("day", "gtc"):
                reasons.append("format: a bracket order needs time_in_force day or gtc, got %r" % tif)
            if o.get("take_profit_limit_price") is None or o.get("stop_loss_stop_price") is None:
                reasons.append("format: a bracket order needs both take_profit_limit_price and "
                               "stop_loss_stop_price")
        elif oc or o.get("advanced_instructions"):
            warns.append("advanced order (%s): check every leg before you say yes"
                         % (oc or "advanced_instructions"))

        # asset
        fno, fno_later = None, []        # fno_later: entry-only F&O rules (an exit only warns)
        exch = str(o.get("exchange") or "").strip().upper()
        deriv = bool(sym and DERIV.match(sym.replace(" ", "")))
        if deriv:
            fno = parse_contract(sym)
            row = master["rows"].get(sym) if master else None
            if not c.get("allow_stock_fno"):
                reasons.append("asset: %s is a futures or options contract; F&O is off "
                               "(\"allow_stock_fno\": false)" % sym)
            elif fno and fno["kind"] != "FUT" and not c.get("allow_options"):
                reasons.append("asset: %s is an option; bought options are off (\"allow_options\": false)" % sym)
            else:
                warns.append("F&O order: contracts trade in lots, a bought option can lose 100%% of what you pay "
                             "and a future can lose more than the margin")
            if exch and exch != "NFO":
                reasons.append("asset: %s trades on NFO, the order says exchange %s" % (sym, exch))
            if fno is None:
                fno_later.append("stock F&O: %s is not a monthly stock contract in Angel One's form (like "
                                 "RELIANCE24NOV26FUT or RELIANCE24NOV262500CE); weekly contracts are not "
                                 "supported" % sym)
            else:
                is_index = fno["name"] in INDEX_NAMES or bool(row and row["type"].endswith("IDX"))
                if is_index:
                    fno_later.append("stock F&O: %s is an index contract (%s); this pack trades stock "
                                     "derivatives only" % (sym, fno["name"]))
                elif master and row is None:
                    fno_later.append("stock F&O: %s is not in the scrip master (refresh it: size.py --refresh)"
                                     % sym)
                elif not is_monthly(fno, row, master):
                    fno_later.append("stock F&O: %s expires %s, which is not the monthly expiry; only monthly "
                                     "contracts are supported" % (sym, fno["expiry"].isoformat()))
                left = trading_days_left(datetime.date.fromisoformat(today), fno["expiry"])
                near = int(c.get("fno_no_entry_within_days") or 0)
                if fno["expiry"] < datetime.date.fromisoformat(today):
                    fno_later.append("expiry: %s expired on %s" % (sym, fno["expiry"].isoformat()))
                elif left <= near:
                    fno_later.append("expiry: %s expires %s, %d trading day%s left; no new entries within %d "
                                     "trading days of expiry (theta and settlement risk)"
                                     % (sym, fno["expiry"].isoformat(), left, "" if left == 1 else "s", near))
        elif exch == "NFO" and sym:
            reasons.append("asset: exchange NFO is for futures and options, %s is not a contract" % sym)
        elif exch in ("BFO", "MCX", "CDS", "NCDEX") and sym:
            reasons.append("asset: exchange %s is not supported (NSE / BSE stocks and NFO stock F&O only)" % exch)
        if sym and not deriv and ("/" in sym or not TICKER.match(sym)):
            reasons.append("asset: %s does not look like an NSE / BSE stock or ETF symbol; "
                           "this pack trades cash-segment stocks and ETFs only" % sym)

        # the reference price: what one share costs to get in
        plan_entry = _f(plan.get("entry"))
        live = fresh(sym)
        ref, ref_from = None, None
        if typ in ("limit", "stop_limit"):
            ref, ref_from = _f(o.get("limit_price")), "limit"
        elif typ == "stop":
            ref, ref_from = _f(o.get("stop_price")), "stop price"
        if ref is None:
            cands = [(p, w) for p, w in ((plan_entry, "plan"), (live, "price")) if p]
            if cands:
                ref, ref_from = max(cands, key=lambda x: x[0])
                ref = round(_tick(ref), 2)
                if live and ref_from == "price" and plan_entry and live > plan_entry + EPS:
                    info.append("%s last %s is above the plan's entry %s: the risk is measured from %s"
                                % (sym, _p(ref), _p(plan_entry), _p(ref)))
            elif sym in prices:
                ref, ref_from = prices[sym], "stale price"
        if plan_entry and live is None and sym in prices and price_times is not None and typ == "market":
            warns.append("the %s price in trader/prices.json is older than %d minutes: not used"
                         % (sym, FRESH_MINUTES))
        q = _f(qty)
        if notional is not None and _f(notional):
            value = _f(notional)
        elif q:
            if ref:
                value = q * ref
        deploy = fno_exposure(fno, value, c) if (fno and value is not None) else value   # money it ties up
        if fno and fno["kind"] == "FUT" and deploy is not None:
            info.append("future: margin is estimated at %s%% of %s = %s (futures_margin_pct); your broker's "
                        "margin calculator has the real number"
                        % (_pct(c.get("futures_margin_pct") or 20), money(value), money(deploy)))
        if fno and q:   # whole lots only
            row = master["rows"].get(sym) if master else None
            lot = row["lot"] if row and row["lot"] else None
            plan_lot = _f(plan.get("lot_size"))
            if lot and plan_lot and int(plan_lot) != lot:
                warns.append("the plan says lot size %d, the scrip master says %d: the master is used"
                             % (int(plan_lot), lot))
            lot = lot or (int(plan_lot) if plan_lot else None)
            if lot is None:
                warns.append("no lot size for %s (no scrip master, no plan.lot_size): lots are not checked" % sym)
            elif abs(q - round(q)) < 1e-9 and int(round(q)) % lot:
                reasons.append("lot size: qty %s is not a whole number of lots; one %s lot is %d"
                               % (qty, sym, lot))

        # entry or exit
        held = acct["shares"].get(sym, 0.0)
        held_value = acct["values"].get(sym, 0.0)
        exiting = False
        if side == "sell" and held > 1e-9:
            if q is not None:
                exiting = q <= held + 1e-9
            elif value is not None:
                exiting = value <= held_value + EPS
        elif side == "buy" and held < -1e-9 and q is not None:
            exiting = q <= -held + 1e-9
        kind = "exit" if exiting else "entry"
        if kind == "entry" and value is None and q:
            later.append("price: no price for %s to size a %s-share order; add it to "
                         "trader/prices.json (trader-alerts: alerts.py quote %s --write)" % (sym, qty, sym))

        # blocked list and size
        later.extend(fno_later)
        if sym in blocked:
            later.append("blocked: %s is on your blocked list" % sym)
        if deploy is not None:
            if deploy < float(c.get("min_order_usd") or 0) - EPS:
                later.append("size: %s is under your %s minimum order"
                             % (money(deploy), money(c["min_order_usd"])))
            if c.get("max_order_usd") and deploy > float(c["max_order_usd"]) + EPS:
                later.append("size: %s is over your %s max order"
                             % (money(deploy), money(c["max_order_usd"])))

        # account effects, simulated in order
        cash = acct["cash"]
        total = cash + sum(acct["values"].values())
        buffer_usd = total * float(c.get("cash_buffer_pct") or 0) / 100.0
        if deploy is not None and side == "buy" and kind == "entry":
            after_cash = cash - deploy
            if after_cash < -EPS and not c.get("allow_margin"):
                later.append("cash: needs %s but only %s cash; that would be margin (borrowed money)"
                             % (money(deploy), money(cash)))
            elif after_cash < buffer_usd - EPS:
                later.append("cash: leaves %s cash, under your %s%% buffer of %s"
                             % (money(max(after_cash, 0)), _pct(c["cash_buffer_pct"]), money(buffer_usd)))
            pos_after = held_value + deploy
            limit = total * float(c.get("max_position_pct") or 100) / 100.0
            if total > 0 and pos_after > limit + EPS:
                later.append("position: %s would be %s, %.1f%% of the %s account, over your %s%% cap"
                             % (sym, money(pos_after), 100.0 * pos_after / total, money(total),
                                _pct(c["max_position_pct"])))
        if deploy is not None and kind == "entry" and side in ("buy", "sell"):
            cap_total = _f(c.get("max_total_capital_inr"))
            if cap_total:
                deployed = sum(acct["values"].values()) + sum(extra.values())
                if deployed + deploy > cap_total + EPS:
                    later.append("capital: %s already deployed plus %s for this order = %s, over your %s total "
                                 "capital limit (max_total_capital_inr)"
                                 % (money(deployed), money(deploy), money(deployed + deploy), money(cap_total)))
        if side == "sell" and sym and kind == "entry":
            if q is not None:
                over = q > held + 1e-9
            elif value is not None:
                over = value > held_value + EPS
            else:
                over = held <= 0
            if over and not c.get("allow_short"):
                reasons.append("short: selling more %s than you hold (%s shares); short selling is off. "
                               "If you bought it, record the fill first (ticket.py fill)" % (sym, _num(held)))

        # day-trade checks: stop, loss, reward:risk, daily loss, trades, window
        max_loss = risk_ps = rr = stop = target = None
        if kind == "entry" and side in ("buy", "sell"):
            long = side == "buy"
            leg_stop, plan_stop = _f(o.get("stop_loss_stop_price")), _f(plan.get("stop"))
            stop = leg_stop if leg_stop else plan_stop
            target = _f(o.get("take_profit_limit_price")) or _f(plan.get("target"))
            if leg_stop and plan_stop and abs(leg_stop - plan_stop) > EPS:
                warns.append("the bracket stop %s differs from the plan's stop %s: the bracket's is the one "
                             "the broker uses" % (_p(leg_stop), _p(plan_stop)))
            if stop and not leg_stop:
                warns.append("the stop %s is in the plan only, not at the broker: set a stop alert "
                             "(trader-alerts: alerts.py add --from-plan)" % _p(stop))
            if not stop:
                if c.get("require_stop", True):
                    later.append("stop: no stop. Every entry needs one (\"require_stop\": true): a bracket "
                                 "stop_loss_stop_price, from trader-exit and trader-budget")
                else:
                    warns.append("no stop: the max loss is not capped, so it is not counted in the daily loss")
            elif ref:
                if (long and stop >= ref - EPS) or (not long and stop <= ref + EPS):
                    later.append("stop: the stop %s must be %s the entry %s for a %s"
                                 % (_p(stop), "below" if long else "above", _p(ref), side))
                else:
                    risk_c = int(round(abs(ref - stop) * 100))
                    risk_ps = risk_c / 100.0
                    shares = q if q is not None else ((value or 0) / ref)
                    max_loss = round(shares * risk_ps, 2)
                    cap = _f(c.get("max_loss_per_trade_usd"))
                    if cap and max_loss > cap + EPS:
                        later.append("loss: %s shares x %s risk a share = %s at the stop, over your %s max loss "
                                     "per trade" % (_num(shares), _p(risk_ps), money(max_loss), money(cap)))
                    min_rr = _f(c.get("min_reward_risk"))
                    if target:
                        if (long and target <= ref + EPS) or (not long and target >= ref - EPS):
                            later.append("target: the target %s must be %s the entry %s"
                                         % (_p(target), "above" if long else "below", _p(ref)))
                        else:
                            rr = round(int(round(abs(target - ref) * 100)) / float(risk_c), 2)
                            if min_rr and rr < min_rr - 1e-9:
                                later.append("reward:risk: %.2f (target %s, entry %s, stop %s) is under your "
                                             "minimum %s" % (rr, _p(target), _p(ref), _p(stop), _num(min_rr)))
                    elif min_rr:
                        later.append("reward:risk: no target to measure it against (min_reward_risk %s)"
                                     % _num(min_rr))
            daily = _f(c.get("max_daily_loss_usd"))
            if daily and max_loss is not None:
                used = loss_today + batch_loss
                if used + max_loss > daily + EPS:
                    later.append("daily loss: %s already at risk today plus %s for this one = %s, over your %s "
                                 "daily loss limit" % (money(used), money(max_loss), money(used + max_loss),
                                                       money(daily)))
            cap_t = int(c.get("max_trades_per_day") or 0)
            if cap_t and len(entries_today) + batch_entries >= cap_t:
                later.append("trades: %d entries placed today plus %d passed earlier in this batch, your limit "
                             "is %d a day" % (len(entries_today), batch_entries, cap_t))
            later.extend(win_reasons)
            if stop and ref and risk_ps:
                info.append("entry %s (%s), stop %s, target %s: risk %s a share"
                            % (_p(ref), REF_WORDS.get(ref_from, ref_from), _p(stop),
                               _p(target) if target else "none", _p(risk_ps)))
                info.append("max loss %s%s, reward:risk %s%s"
                            % (money(max_loss), (" (limit %s)" % money(c["max_loss_per_trade_usd"]))
                               if _f(c.get("max_loss_per_trade_usd")) else "",
                               ("%.2f" % rr) if rr is not None else "n/a",
                               (" (min %s)" % _num(c["min_reward_risk"])) if _f(c.get("min_reward_risk")) else ""))
            if daily or cap_t:
                info.append("today before this: %d of %s trades, %s of %s daily loss"
                            % (len(entries_today) + batch_entries, cap_t or "unlimited",
                               money(loss_today + batch_loss), money(daily) if daily else "no limit on"))

        # duplicates and the daily order limit
        key = (sym, side)
        if key in seen:
            later.append("duplicate: a second %s %s in this batch" % (side, sym))
        if key in placed_keys:
            later.append("duplicate: a %s %s was already placed today" % (side, sym))
        passed_so_far = sum(1 for r in results if r["verdict"] == "PASS")
        cap_n = int(c.get("max_orders_per_day") or 0)
        if cap_n and count_today + passed_so_far >= cap_n:
            later.append("daily limit: %d placed today plus %d passed earlier in this batch, "
                         "your limit is %d a day" % (count_today, passed_so_far, cap_n))
        seen.add(key)

        if kind == "entry":
            reasons.extend(later)
        else:
            warns.extend("exit, not blocked: " + x for x in later)

        verdict = "BLOCK" if reasons else "PASS"
        if verdict == "PASS":
            if kind == "entry" and side in ("buy", "sell"):
                batch_entries += 1
                batch_loss += max_loss or 0.0
            if side == "buy":
                if value is not None:
                    acct["cash"] -= deploy
                    acct["values"][sym] = acct["values"].get(sym, 0.0) + deploy
                if q is not None:
                    acct["shares"][sym] = held + q
                elif ref and value is not None:
                    acct["shares"][sym] = held + value / ref
            elif side == "sell":
                if value is not None:
                    acct["cash"] += value
                    acct["values"][sym] = max(acct["values"].get(sym, 0.0) - value, 0.0)
                if q is not None:
                    acct["shares"][sym] = held - q
                elif ref and value is not None:
                    acct["shares"][sym] = held - value / ref
        results.append({
            "index": i, "symbol": sym, "side": side, "kind": kind,
            "amount": "%s shares" % qty if notional is None else money(_f(notional) or 0),
            "value_inr": round(value, 2) if value is not None else None,
            "deployed_inr": round(deploy, 2) if deploy is not None else None,
            "entry_ref": round(ref, 2) if ref else None, "entry_ref_from": ref_from,
            "stop": stop, "target": target, "risk_per_share": risk_ps, "max_loss": max_loss,
            "reward_risk": rr, "fingerprint": fingerprint(o), "verdict": verdict,
            "reasons": reasons, "warnings": warns, "info": info,
        })

    return {
        "date": today,
        "now_ist": now_ist.strftime("%Y-%m-%d %H:%M"),
        "paper": bool(c.get("paper", True)),
        "results": results,
        "pass": sum(1 for r in results if r["verdict"] == "PASS"),
        "block": sum(1 for r in results if r["verdict"] == "BLOCK"),
        "warnings": top_warn,
        "cash_after": round(acct["cash"], 2),
        "today": {"orders_placed": count_today, "entries_placed": len(entries_today),
                  "loss_at_risk": round(loss_today, 2)},
    }


def _pct(x):
    x = float(x)
    return str(int(x)) if x == int(x) else ("%.2f" % x)


def _num(x):
    x = float(x)
    return str(int(x)) if x == int(x) else ("%.4f" % x).rstrip("0")


def report(res):
    lines = []
    for w in res["warnings"]:
        lines.append("WARNING: " + w)
    if res["warnings"]:
        lines.append("")
    for r in res["results"]:
        lines.append("%-5s #%d %s %s %s, %s" % (r["verdict"], r["index"], r["side"], r["symbol"], r["amount"],
                                                r["kind"]))
        for x in r.get("info", []):
            lines.append("          " + x)
        for x in r["reasons"]:
            lines.append("        - " + x)
        for x in r["warnings"]:
            lines.append("        ~ " + x)
    lines.append("")
    lines.append("%d passed, %d blocked at %s IST. Cash after the passed orders: %s (%s account)."
                 % (res["pass"], res["block"], res["now_ist"], money(res["cash_after"]),
                    "paper" if res["paper"] else "LIVE"))
    if res["block"]:
        lines.append("Blocked orders do not go to the broker. Fix the order or your rules, then check again.")
    else:
        lines.append("Every order passed. trader-broker still asks you yes or no for each one.")
    lines.append("Education and tooling, not financial advice.")
    return "\n".join(lines)


def load_prices(pdoc):
    """prices.json -> ({SYM: price}, {SYM: price time as naive UTC or None}).

    The price time is the quote's own time (detail.time), else when it was fetched
    (detail.fetched), else the file's as_of."""
    if not isinstance(pdoc, dict):
        return {}, {}
    prices = pdoc.get("prices", pdoc)
    if not isinstance(prices, dict):
        return {}, {}
    out, times = {}, {}
    as_of = parse_utc(pdoc.get("as_of"))
    detail = pdoc.get("detail") or {}
    for s, p in prices.items():
        if _f(p) is None:
            continue
        s = str(s).upper()
        out[s] = float(p)
        d = detail.get(s) or {}
        times[s] = parse_utc(d.get("time")) or parse_utc(d.get("fetched")) or as_of
    return out, times


def main(argv=None):
    ap = argparse.ArgumentParser(description="Check proposed orders against your limits (trader-risk).")
    ap.add_argument("--orders", default="trader/orders.json")
    ap.add_argument("--config", default="trader/config.json")
    ap.add_argument("--portfolio", default="trader/portfolio.json",
                    help="your account; if missing, a fresh account funded with the budget")
    ap.add_argument("--prices", default="trader/prices.json")
    ap.add_argument("--state", default="trader/state/broker.json", help="what trader-broker placed today")
    ap.add_argument("--master", default="trader/scripmaster.json",
                    help="Angel One scrip master for lot sizes and monthly expiries (optional; "
                         "size.py --refresh downloads it)")
    ap.add_argument("--now", help="pretend it is this IST time, e.g. \"2026-11-03 10:15\"")
    ap.add_argument("--today", help="YYYY-MM-DD (default: today in IST)")
    ap.add_argument("--out", default="trader/state/risk.json", help="where the verdicts are recorded")
    ap.add_argument("--no-write", action="store_true", help="do not record the verdicts")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        now = parse_now(a.now)
        if a.today and not re.match(r"^\d{4}-\d{2}-\d{2}$", a.today):
            raise RiskError("--today wants a date like 2026-10-19")
        doc = read_json(a.orders, "orders file (run trader-budget first)")
        orders = doc.get("orders", doc) if isinstance(doc, dict) else doc
        if not isinstance(orders, list) or not orders:
            raise RiskError("no orders in %s" % a.orders)
        cfg = read_json(a.config, "config", required=False) or {}
        portfolio = read_json(a.portfolio, "portfolio", required=False)
        pdoc = read_json(a.prices, "prices", required=False) or {}
        prices, times = load_prices(pdoc)
        state = read_json(a.state, "broker state", required=False)
        res = check(orders, cfg, portfolio, prices, state, a.today, now, times, load_master(a.master))
        if pdoc.get("as_of"):
            res["prices_as_of"] = pdoc["as_of"]
        if not a.no_write:
            d = os.path.dirname(a.out)
            if d:
                os.makedirs(d, exist_ok=True)
            rec = dict(res)
            rec["checked_at"] = datetime.datetime.now(datetime.timezone.utc).replace(
                microsecond=0, tzinfo=None).strftime("%Y-%m-%dT%H:%M:%SZ")
            rec["orders_file"] = a.orders
            tmp = a.out + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(rec, fh, indent=2)
                fh.write("\n")
            os.replace(tmp, a.out)
    except RiskError as e:
        print("check.py: %s" % e, file=sys.stderr)
        return 1
    print(json.dumps(res, indent=2) if a.json else report(res))
    return 1 if res["block"] else 0


if __name__ == "__main__":
    sys.exit(main())
