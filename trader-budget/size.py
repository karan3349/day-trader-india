#!/usr/bin/env python3
"""Position sizing for trader-budget. Standard library only, no network.

Default mode: sizes ONE day trade from trader/plan.json (written by
trader-exit) to your budget and your max loss per trade, then writes one
bracket order (entry, stop-loss, take-profit) to trader/orders.json for the
NSE (exchange NSE, product MIS, prices in rupees). It never places anything:
trader-risk checks the order and trader-broker asks you yes or no.

    python3 size.py                                  # trader/plan.json + trader/config.json
    python3 size.py --write                          # write trader/orders.json
    python3 size.py --limit                          # a limit order at the plan's entry
    python3 size.py --limit 1310.40 --write          # a limit order at Rs 1310.40
    python3 size.py --now "2026-11-02 10:15" --json  # pin the clock (IST)

How many shares. Whole shares only: the NSE cash segment has no fractions (lot size 1).

    shares = floor of the smallest of
      max loss       max_loss_per_trade_usd / risk per share (entry minus stop)
      position cap   budget x max_position_pct / entry
      max order      max_order_usd / entry
      cash           (budget minus the cash buffer) / entry
                     (and no more than the cash in trader/portfolio.json, if you have one)

The entry it sizes at: a limit order's limit price; for a market order the
plan's entry, or the price in trader/prices.json if that is fresh (under 15
minutes old) and higher, because a price that ran up since the plan means a
bigger loss at the same stop. Prices are in rupees and sit on the NSE tick
(Rs 0.05): the entry rounds to the nearest tick, the stop and the target round
down (a lower stop is more risk, a lower target is less reward: both safe). Zero shares (the stop is too far away for your
max loss) is a plain refusal: no order is written. So is a reward:risk under
min_reward_risk (the price ran toward the target since the plan).

The Rs 50,000 profile. The defaults are a Rs 50,000 account: max_total_capital_inr
50000 (the most money you ever have deployed, a hard cap; 0 turns it off),
max order Rs 25,000, max loss Rs 750 a trade (1.5%), Rs 1,500 a day. A fifth
limit joins the four above, "capital cap": shares fit in what is left of
max_total_capital_inr after what trader/portfolio.json already holds.

Stock F&O mode (monthly stock contracts only, long options and futures):

    python3 size.py --fno RELIANCE --kind call --strike 1300 --premium 25 --stop 23.5 --target 28
    python3 size.py --fno TATASTEEL --kind future --price 170 --stop 168 --target 174 --write
    python3 size.py --refresh                        # download Angel One's scrip master (trader/scripmaster.json)
    python3 size.py --fno SBIN --kind put --strike 900 --premium 12 --stop 10 --target 16 --lots 1 --carry

  The contract comes from Angel One's scrip master (lot size, symbol, expiry). Only STOCK derivatives
  (OPTSTK, FUTSTK) with the MONTHLY expiry. Index contracts (NIFTY, BANKNIFTY, FINNIFTY, MIDCPNIFTY,
  SENSEX) and weekly contracts are refused. No --expiry means the nearest monthly expiry that is more
  than fno_no_entry_within_days (default 2) trading days away. Lots, whole lots only:

    lots = floor of the smallest of
      max loss       max_loss_per_trade_usd / loss per lot at your stop
      capital cap    (max_total_capital_inr minus what is deployed) / money one lot ties up
      max order      max_order_usd / money one lot ties up
      position cap   budget x max_position_pct / money one lot ties up
      cash           (budget minus the cash buffer) / money one lot ties up

  Money one lot ties up: a bought option costs premium x lot size; a future needs margin, estimated at
  futures_margin_pct (default 20) of price x lot size. That is an ESTIMATE: Angel One's margin
  calculator is the truth. If not even ONE lot fits, you get a plain refusal that says what one lot
  needs. Stock futures and short options carry physical settlement and unlimited risk; this pack only
  supports long options and long futures, intraday (MIS) by default, carry (NRML) only with --carry.

Weights mode (kept from v1, no longer the headline): split a budget across a
list of stocks by weight.

    python3 size.py --weights HDFCBANK=22.04,RELIANCE=17.14,ICICIBANK=12.62,INFY=10.86,TCS=9.20
    python3 size.py --targets my-weights.json --budget 5000 --write
    python3 size.py --weights ... --whole-shares --prices trader/prices.json

  1. cash buffer   budget x cash_buffer_pct stays in cash, never invested
  2. weights       renormalised to 100 over the stocks you keep (blocked
                   tickers are dropped first; --top N keeps the N biggest)
  3. cap           no stock gets more than max_position_pct of the budget;
                   anything over the cap is shared out to the others by
                   weight, again and again until nobody is over
  4. min order     a slice under min_order_usd is dropped and its weight
                   shared out, so you never place a Rs 2 order
  5. rounding      whole rupees by default (--paise for paise); the rounding
                   rupee goes to the biggest position that is not capped
  6. whole shares  the default ("fractional" stays false: the NSE sells no fractions); needs prices

Money that cannot be invested is reported as "left idle", never hidden.
"""

import argparse
import datetime
import json
import math
import os
import re
import sys
import urllib.error
import urllib.request

# v2 defaults: the contract's config.example.json. Missing keys fall back to these.
DEFAULTS = {   # a Rs 50,000 account
    "budget": None,  # rupees; the *_usd key names are kept so every skill reads one config
    "max_total_capital_inr": 50000,   # the most money ever deployed; 0 = no cap
    "cash_buffer_pct": 10,
    "max_position_pct": 50,
    "max_order_usd": 25000,
    "min_order_usd": 500,
    "max_loss_per_trade_usd": 750,
    "max_daily_loss_usd": 1500,
    "max_trades_per_day": 3,
    "max_orders_per_day": 10,
    "min_reward_risk": 1.0,
    "require_stop": True,
    "no_entries_before": "09:30",
    "no_entries_after": "15:00",
    "flat_by": "15:15",
    "fractional": False,
    "broker": "angelone",
    "paper": True,
    "blocked": [],
    "allow_options": False,
    "allow_stock_fno": False,
    "futures_margin_pct": 20,
    "fno_no_entry_within_days": 2,
    "allow_margin": False,
    "allow_short": False,
    "pdt_guard": False,
}
EPS = 1e-9
FRESH_MINUTES = 15
SETUP_WORDS = {"orb": "opening-range breakout", "flag": "flag", "bounce": "oversold bounce"}


class SizeError(Exception):
    pass


# ---------------------------------------------------------------- time (IST, fixed UTC+5:30, no DST)

IST = datetime.timedelta(hours=5, minutes=30)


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
        raise SizeError("--now wants a time like \"2026-11-02 10:15\" (IST) or ...Z (UTC)")
    if dt.tzinfo is None:
        return ist_to_utc(dt)
    return (dt - dt.utcoffset()).replace(tzinfo=None)


def parse_utc(text):
    """"2026-10-19T14:52:13Z" -> naive UTC, or None."""
    if not text:
        return None
    try:
        dt = datetime.datetime.fromisoformat(str(text).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = (dt - dt.utcoffset()).replace(tzinfo=None)
    return dt


def utc_iso(now_utc=None):
    now_utc = now_utc or datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    return now_utc.replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------- inputs

def read_json(path, what):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        raise SizeError("no %s at %s" % (what, path))
    except json.JSONDecodeError as e:
        raise SizeError("%s is not valid JSON: %s" % (path, e))


def load_config(path):
    cfg = dict(DEFAULTS)
    if path and os.path.exists(path):
        cfg.update(read_json(path, "config"))
    return cfg


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def parse_weights(data):
    """Accept a weights file, a {ticker: weight} dict or a list of rows.

    Returns [{"ticker", "name", "weight"}] with weight as a float."""
    if isinstance(data, dict) and "weights" in data:
        data = data["weights"]
    rows = []
    if isinstance(data, dict):
        for t, w in data.items():
            rows.append({"ticker": t, "name": "", "weight": w})
    elif isinstance(data, list):
        for i, r in enumerate(data):
            if not isinstance(r, dict):
                raise SizeError("weights[%d] is not an object" % i)
            t = r.get("ticker") or r.get("symbol")
            w = r.get("weight", r.get("weight_pct", r.get("pct")))
            if not t or w is None:
                raise SizeError("weights[%d] needs a ticker and a weight" % i)
            rows.append({"ticker": t, "name": r.get("name", ""), "weight": w})
    else:
        raise SizeError("weights must be a list or an object")
    out = []
    for r in rows:
        try:
            w = float(r["weight"])
        except (TypeError, ValueError):
            raise SizeError("weight for %s is not a number: %r" % (r["ticker"], r["weight"]))
        out.append({"ticker": str(r["ticker"]).strip().upper(), "name": r["name"] or "", "weight": w})
    return out


def weights_from_arg(text):
    """HDFCBANK=22.04,RELIANCE=17.14 -> {ticker: weight}"""
    out = {}
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        if "=" not in part:
            raise SizeError("--weights wants TICKER=WEIGHT pairs, got %r" % part)
        t, w = part.split("=", 1)
        out[t.strip().upper()] = w.strip()
    return out


def load_prices(path):
    if not path:
        return {}
    data = read_json(path, "prices")
    prices = data.get("prices", data) if isinstance(data, dict) else {}
    out = {}
    for t, p in prices.items():
        try:
            out[str(t).upper()] = float(p)
        except (TypeError, ValueError):
            continue
    return out


def price_time(doc, sym):
    """When this symbol's price is from: the quote's own time (detail[sym].time), else when it
    was fetched (detail[sym].fetched), else the file's as_of."""
    det = ((doc or {}).get("detail") or {}).get(sym) or {}
    for key in ("time", "fetched"):
        t = parse_utc(det.get(key))
        if t:
            return t
    return parse_utc((doc or {}).get("as_of"))


def fresh_price(doc, sym, now_utc, minutes=FRESH_MINUTES):
    """(price, fetched_utc, fresh) for sym from a prices.json doc, or (None, None, False)."""
    if not isinstance(doc, dict):
        return None, None, False
    p = _f((doc.get("prices") or {}).get(sym))
    if p is None or p <= 0:
        return None, None, False
    t = price_time(doc, sym)
    if t is None:
        return p, None, False
    age = (now_utc - t).total_seconds()
    return p, t, -60 <= age <= minutes * 60


# ---------------------------------------------------------------- money helpers

TICK = 5   # NSE tick in paise (Rs 0.05)


def _paise(x):
    return int(math.floor(float(x) * 100 + 0.5 + EPS))


def round_tick(x):
    """Round a price to the nearest NSE tick (Rs 0.05, half up)."""
    return (_paise(x) + TICK // 2) // TICK * TICK / 100.0


def floor_tick(x):
    """Round a price down to the NSE tick."""
    return _paise(x) // TICK * TICK / 100.0


def shares_for(inr, per_share):
    """Whole shares that fit in inr at per_share, in exact integer paise."""
    u, p = int(round(float(inr) * 100)), int(round(float(per_share) * 100))
    if p <= 0 or u <= 0:
        return 0
    return u // p


def _price(x):
    """1310.4 -> "1310.40": order prices go out as strings."""
    return "%.2f" % round_tick(x)


def _num(x):
    """1250 -> "1250", 1118.13 -> "1118.13" (order amounts go out as strings)."""
    x = round(float(x), 2)
    if abs(x - round(x)) < 0.005:
        return str(int(round(x)))
    return "%.2f" % x


def _group(n, decimals):
    """Indian digit grouping: 1234567.5 -> 12,34,567.50 (last three digits, then pairs)."""
    s = "%.*f" % (decimals, abs(n))
    whole, _, frac = s.partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        whole = ",".join(parts + [tail])
    return ("-" if n < 0 else "") + whole + ("." + frac if frac else "")


def money(x):
    x = float(x)
    if abs(x - round(x)) < 0.005:
        return "Rs " + _group(round(x), 0)
    return "Rs " + _group(x, 2)


# ---------------------------------------------------------------- stock F&O: the scrip master and the contract

NSE_HOLIDAYS = {   # NSE holiday-master API, read 2026-11-03 (weekday closures; weekend ones are harmless)
    "2026-01-15", "2026-01-26", "2026-02-15", "2026-03-03", "2026-03-21", "2026-03-26", "2026-03-31",
    "2026-04-03", "2026-04-14", "2026-05-01", "2026-05-28", "2026-06-26", "2026-08-15", "2026-09-14",
    "2026-10-02", "2026-10-20", "2026-11-08", "2026-11-10", "2026-11-24", "2026-12-25",
}
CALENDAR_YEARS = (2026,)
MASTER_URL = "https://margincalculator.angelbroking.com/OpenAPI_File/files/OpenAPIScripMaster.json"
MONTHS = {m: i for i, m in enumerate(("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT",
                                      "NOV", "DEC"), 1)}
INDEX_NAMES = {"NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "SENSEX", "BANKEX", "NIFTYNXT50"}
FNO_TYPES = ("OPTSTK", "FUTSTK", "OPTIDX", "FUTIDX")
# Angel One's NFO symbol: name, expiry DDMMMYY, then FUT or strike + CE / PE
CONTRACT = re.compile(r"^(?P<name>[A-Z&\-]+?)(?P<dd>\d{2})(?P<mon>[A-Z]{3})(?P<yy>\d{2})"
                      r"(?:(?P<fut>FUT)|(?P<strike>\d+(?:\.\d+)?)(?P<cp>CE|PE))$")
KINDS = {"future": "FUT", "call": "CE", "put": "PE"}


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


def build_symbol(name, expiry, kind, strike=None):
    """The Angel One tradingsymbol for a contract: RELIANCE29DEC26FUT, RELIANCE29DEC261300CE."""
    tail = "FUT" if kind == "FUT" else "%s%s" % (("%g" % strike), kind)
    return "%s%02d%s%02d%s" % (name, expiry.day, list(MONTHS)[expiry.month - 1], expiry.year % 100, tail)


def master_date(text):
    """Angel's master writes the expiry as 28NOV2026 (a few feeds use 28-Nov-2026)."""
    t = str(text or "").replace("-", "").strip().upper()
    try:
        return datetime.date(int(t[5:9]), MONTHS[t[2:5]], int(t[:2]))
    except (ValueError, KeyError, IndexError):
        return None


def load_master(path):
    """Angel One scrip master -> {"rows": {symbol: row}, "last": {(name, year, month): latest expiry}}.
    Keeps the NFO derivative rows only. None when the file is missing. The latest expiry of a name in a
    month is its monthly expiry."""
    if not path or not os.path.exists(path):
        return None
    data = read_json(path, "scrip master")
    if not isinstance(data, list):
        raise SizeError("the scrip master %s should be a JSON list of instruments" % path)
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


def refresh_master(path, fetch=None):
    """Download Angel One's public scrip master and keep the NFO derivative rows (a much smaller file).
    fetch(url) -> bytes is injectable for tests. Returns the number of rows kept."""
    if fetch is None:
        def fetch(url):
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; day-trader-skill)"})
            with urllib.request.urlopen(req, timeout=120) as resp:
                return resp.read()
    try:
        raw = fetch(MASTER_URL)
        data = json.loads(raw.decode("utf-8"))
    except (urllib.error.URLError, OSError) as e:
        raise SizeError("could not download the scrip master (%s): %s. A firewall, proxy or TLS problem "
                        "can block margincalculator.angelbroking.com; download %s in a browser and pass the "
                        "file with --master" % (type(e).__name__, e, MASTER_URL))
    except ValueError:
        raise SizeError("the scrip master download was not JSON (a firewall page?); download %s in a "
                        "browser and pass the file with --master" % MASTER_URL)
    kept = [r for r in data if isinstance(r, dict) and r.get("exch_seg") == "NFO"
            and r.get("instrumenttype") in FNO_TYPES]
    if not kept:
        raise SizeError("the scrip master had no NFO futures or options rows")
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(kept, fh, separators=(",", ":"))
    os.replace(tmp, path)
    return len(kept)


def trading_day(d):
    return d.weekday() < 5 and d.isoformat() not in NSE_HOLIDAYS


def trading_days_left(today, expiry):
    """Trading days after today up to and including the expiry day (0 when it has passed or is today)."""
    n, d = 0, today
    while d < expiry:
        d += datetime.timedelta(days=1)
        if trading_day(d):
            n += 1
    return n


def monthly_expiries(master, name):
    """The monthly expiry dates of a stock in the master, soonest first."""
    return sorted(d for (n, y, m), d in master["last"].items() if n == name)


def open_exposure(portfolio, prices, cfg):
    """Rupees tied up by what trader/portfolio.json holds: shares at the price (else cost), a bought option at
    premium x qty, a future at futures_margin_pct of its value (an estimate)."""
    total = 0.0
    for p in (portfolio or {}).get("positions", []):
        t = str(p.get("ticker") or p.get("symbol") or "").upper()
        n = _f(p.get("shares", p.get("qty")))
        if n is None:
            n = sum(_f(l.get("shares")) or 0 for l in p.get("lots", []))
        v = n * prices[t] if prices.get(t) else sum(_f(l.get("cost")) or 0 for l in p.get("lots", []))
        info = parse_contract(t)
        if info and info["kind"] == "FUT":
            v *= float(cfg.get("futures_margin_pct") or 20) / 100.0
        total += v
    return round(total, 2)


# ---------------------------------------------------------------- stock F&O sizing

def size_fno(req, cfg, master=None, today=None, deployed=None, cash=None):
    """Pure function: one long stock-F&O idea + your rules -> the sizing (a dict). lots may be 0.

    req     name, kind (future / call / put), strike, expiry (a date or None = nearest monthly), entry (the
            premium of an option, the price of a future), stop, target (same units), lots (cap, or None),
            limit (True: a limit order at entry), carry (True: NRML instead of MIS), lot_size (only without
            a master)
    master  load_master() result; without one you must give expiry and lot_size and the contract is unverified
    today   the IST date; deployed rupees already tied up; cash from trader/portfolio.json"""
    c = dict(DEFAULTS)
    c.update(cfg or {})
    name = str(req.get("name") or "").strip().upper()
    kind = str(req.get("kind") or "").strip().lower()
    if not name:
        raise SizeError("give the stock: --fno RELIANCE")
    if kind not in KINDS:
        raise SizeError("--kind must be future, call or put (long positions only), got %r" % kind)
    if name in INDEX_NAMES:
        raise SizeError("%s is an index. This pack trades STOCK F&O only (monthly expiry): pick a stock" % name)
    if name in {str(b).upper() for b in (c.get("blocked") or [])}:
        raise SizeError("%s is on your blocked list" % name)
    today = today or datetime.date.today()
    strike = _f(req.get("strike"))
    if kind != "future" and not (strike and strike > 0):
        raise SizeError("an option needs --strike, like --strike 1300")
    entry, stop, target = _f(req.get("entry")), _f(req.get("stop")), _f(req.get("target"))
    unit = "premium" if kind != "future" else "price"
    for label, v in (("--premium" if kind != "future" else "--price", entry), ("--stop", stop), ("--target", target)):
        if v is None or v <= 0:
            raise SizeError("%s must be a positive number: a bracket needs entry, stop and target (%s of the "
                            "%s; trader-risk blocks an entry without a stop)"
                            % (label, unit, "option" if kind != "future" else "future"))
    entry, stop, target = round_tick(entry), floor_tick(stop), floor_tick(target)
    if stop >= entry:
        raise SizeError("the stop %s is not below the entry %s; a long trade needs its stop underneath"
                        % (_price(stop), _price(entry)))
    if target <= entry:
        raise SizeError("the target %s is not above the entry %s" % (_price(target), _price(entry)))

    notes = []
    near = int(c.get("fno_no_entry_within_days") or 0)
    expiry = req.get("expiry")
    if master:
        months = monthly_expiries(master, name)
        if not months:
            raise SizeError("%s has no stock futures or options in the scrip master: it is not an F&O stock "
                            "(or the master is old: size.py --refresh)" % name)
        ok = [d for d in months if d > today and trading_days_left(today, d) > near]
        if expiry is None:
            if not ok:
                raise SizeError("no monthly expiry for %s more than %d trading days away in the master"
                                % (name, near))
            expiry = ok[0]
            notes.append("expiry %s: the nearest monthly expiry more than %d trading days away"
                         % (expiry.isoformat(), near))
        elif expiry not in months:
            raise SizeError("%s is not a monthly expiry of %s; the monthly expiries are %s. Weekly and "
                            "mid-month contracts are not supported"
                            % (expiry.isoformat(), name, ", ".join(d.isoformat() for d in months)))
        elif expiry <= today or trading_days_left(today, expiry) <= near:
            raise SizeError("%s expires %s, %d trading day(s) away: no new entries within %d trading days "
                            "of expiry (theta and settlement risk). Next: %s"
                            % (name, expiry.isoformat(), trading_days_left(today, expiry), near,
                               ok[0].isoformat() if ok else "none in the master"))
        found = None
        for sym, r in master["rows"].items():
            if r["name"] != name or r["expiry"] != expiry:
                continue
            info = parse_contract(sym)
            if not info or info["kind"] != KINDS[kind] or r["type"] not in ("FUTSTK", "OPTSTK"):
                continue
            if kind == "future" or abs(info["strike"] - strike) < 1e-6:
                found = (sym, r)
                break
        if not found:
            have = sorted({parse_contract(sy)["strike"] for sy, r in master["rows"].items()
                           if r["name"] == name and r["expiry"] == expiry and parse_contract(sy)
                           and parse_contract(sy)["kind"] == KINDS[kind] and r["type"] == "OPTSTK"})
            raise SizeError("no %s %s contract for %s expiring %s in the master%s"
                            % (kind, ("strike %g" % strike) if kind != "future" else "", name, expiry.isoformat(),
                               ("; strikes there: " + ", ".join("%g" % k for k in have[:12])) if have else ""))
        symbol, row = found
        lot, instrument = row["lot"], row["type"]
        if not lot:
            raise SizeError("the master has no lot size for %s" % symbol)
    else:
        lot = int(_f(req.get("lot_size")) or 0)
        if expiry is None or lot <= 0:
            raise SizeError("no scrip master at hand: run size.py --refresh (or pass --master FILE). Without "
                            "it you must give --expiry and --lot-size yourself")
        nxt = datetime.date(expiry.year + (expiry.month == 12), expiry.month % 12 + 1, 1)
        if expiry.weekday() >= 5 or (nxt - expiry).days > 10:
            raise SizeError("%s does not look like a monthly expiry (the last days of the month); only monthly "
                            "contracts are supported" % expiry.isoformat())
        if expiry <= today or trading_days_left(today, expiry) <= near:
            raise SizeError("%s is %d trading day(s) away: no new entries within %d trading days of expiry"
                            % (expiry.isoformat(), trading_days_left(today, expiry), near))
        symbol, instrument = build_symbol(name, expiry, KINDS[kind], strike), \
            ("FUTSTK" if kind == "future" else "OPTSTK")
        notes.append("no scrip master: the contract, the lot size and the monthly expiry are NOT verified. "
                     "Run size.py --refresh and size again before you trade it.")
    if today.year not in CALENDAR_YEARS:
        notes.append("the holiday list covers %s only: trading days to expiry may be off"
                     % " and ".join(map(str, CALENDAR_YEARS)))

    budget = float(c.get("budget") or 0)
    if budget <= 0:
        raise SizeError("no budget: set \"budget\" in trader/config.json")
    buf_pct = float(c.get("cash_buffer_pct") or 0)
    cash_buffer = round(budget * buf_pct / 100.0, 2)
    available = max(round(budget - cash_buffer, 2), 0.0)
    if cash is not None and cash - cash_buffer < available:
        available = max(round(cash - cash_buffer, 2), 0.0)

    margin_pct = float(c.get("futures_margin_pct") or 20)
    notional = round(entry * lot, 2)                       # one lot at the entry
    tied = round(notional * margin_pct / 100.0, 2) if kind == "future" else notional
    tied_how = ("%s margin estimate: %g%% of %s x %d = %s" % ("futures", margin_pct, _price(entry), lot, money(tied))
                if kind == "future" else "%s premium x %d = %s" % (_price(entry), lot, money(tied)))
    risk_lot = round((_paise(entry) - _paise(stop)) * lot / 100.0, 2)   # loss per lot at the stop
    reward_lot = round((_paise(target) - _paise(entry)) * lot / 100.0, 2)

    limits = []
    max_loss = _f(c.get("max_loss_per_trade_usd"))
    if max_loss:
        limits.append({"name": "max loss", "usd": max_loss, "per": risk_lot, "lots": shares_for(max_loss, risk_lot),
                       "how": "%s max loss / %s a lot at the stop" % (money(max_loss), money(risk_lot))})
    cap_total = _f(c.get("max_total_capital_inr"))
    if cap_total:
        room = max(round(cap_total - float(deployed or 0), 2), 0.0)
        limits.append({"name": "capital cap", "usd": room, "per": tied, "lots": shares_for(room, tied),
                       "how": "%s total capital limit minus %s deployed = %s / %s a lot"
                              % (money(cap_total), money(deployed or 0), money(room), money(tied))})
    max_order = _f(c.get("max_order_usd"))
    if max_order:
        limits.append({"name": "max order", "usd": max_order, "per": tied, "lots": shares_for(max_order, tied),
                       "how": "%s / %s a lot" % (money(max_order), money(tied))})
    cap_pct = _f(c.get("max_position_pct"))
    if cap_pct:
        cap = round(budget * cap_pct / 100.0, 2)
        limits.append({"name": "position cap", "usd": cap, "per": tied, "lots": shares_for(cap, tied),
                       "how": "%s%% of %s = %s / %s a lot" % (_num(cap_pct), money(budget), money(cap), money(tied))})
    limits.append({"name": "cash", "usd": available, "per": tied, "lots": shares_for(available, tied),
                   "how": "budget minus the %s cash buffer = %s / %s a lot" % (money(cash_buffer), money(available),
                                                                              money(tied))})
    lots = max(0, min(l["lots"] for l in limits))
    want = req.get("lots")
    if want is not None and int(want) < lots:
        limits.append({"name": "your --lots", "usd": 0, "per": tied, "lots": int(want),
                       "how": "you asked for %d lot%s" % (int(want), "" if int(want) == 1 else "s")})
        lots = max(0, int(want))
    bound = [l["name"] for l in limits if l["lots"] == lots]
    for l in limits:
        l["binds"] = l["name"] == bound[0]
    deploy = round(lots * tied, 2)
    loss = round(lots * risk_lot, 2)
    refusal = None
    if lots == 0:
        # money limits first: "one lot does not fit your capital" is the plain answer before "your stop is wide"
        money_zero = [l for l in limits if l["name"] != "max loss" and l["lots"] == 0]
        if money_zero:
            bound[0] = money_zero[0]["name"]
            for l in limits:
                l["binds"] = l["name"] == bound[0]
        b = next(l for l in limits if l["name"] == bound[0])
        if bound[0] == "max loss":
            refusal = ("one lot of %s risks %s at your stop (entry %s, stop %s, %d units), more than your %s max "
                       "loss per trade. No order. Tighten the stop or pick a cheaper contract."
                       % (symbol, money(risk_lot), _price(entry), _price(stop), lot, money(max_loss)))
        else:
            limit_word = ("%s limit" % money(cap_total) if bound[0] == "capital cap"
                          else "%s %s limit" % (money(b["usd"]), bound[0]))
            refusal = ("one lot of %s needs about %s (%s), over your %s (%s). Pick a cheaper stock%s. "
                       "No order."
                       % (symbol, money(tied), tied_how, limit_word, b["how"],
                          " or a nearer-the-money option with a lower premium" if kind != "future"
                          else ", or buy an option instead (it risks only its premium)"))
    elif _f(c.get("min_reward_risk")) and reward_lot < _f(c["min_reward_risk"]) * risk_lot - EPS:
        refusal = ("reward:risk %.2f (target %s, entry %s, stop %s) is under your minimum %s, so trader-risk "
                   "would block it. No order." % (reward_lot / risk_lot, _price(target), _price(entry),
                                                  _price(stop), _num(c["min_reward_risk"])))
    elif deploy < float(c.get("min_order_usd") or 0) - 0.005:
        refusal = "%s ties up %s, under your %s minimum order. No order." % (symbol, money(deploy),
                                                                           money(c["min_order_usd"]))
    elif not c.get("allow_stock_fno"):
        notes.append("\"allow_stock_fno\" is false in your config: trader-risk will BLOCK this order until you set "
                     "it to true%s." % ("" if kind == "future" else " (and \"allow_options\": true for a bought option)"))
    elif kind != "future" and not c.get("allow_options"):
        notes.append("\"allow_options\" is false in your config: trader-risk will BLOCK a bought option until you "
                     "set it to true.")
    return {
        "mode": "fno", "symbol": symbol, "underlying": name, "kind": kind, "strike": strike,
        "expiry": expiry.isoformat(), "instrument": instrument, "lot_size": lot, "lots": lots, "qty": lots * lot,
        "entry": entry, "stop": stop, "target": target, "unit": unit,
        "risk_per_lot": risk_lot, "reward_per_lot": reward_lot, "reward_risk": round(reward_lot / risk_lot, 2),
        "tied_per_lot": tied, "tied_how": tied_how, "notional_per_lot": notional,
        "margin_estimate": kind == "future", "futures_margin_pct": margin_pct,
        "deployed_inr": deploy, "max_loss": loss, "max_loss_per_trade_usd": max_loss, "limits": limits,
        "bound_by": bound[0], "order_type": "limit" if req.get("limit", True) else "market",
        "product": "NRML" if req.get("carry") else "MIS", "flat_by": None if req.get("carry") else c.get("flat_by"),
        "budget": budget, "cash_buffer": cash_buffer, "notes": notes, "refusal": refusal,
        "verified_in_master": bool(master),
    }


def fno_order(s):
    """The one proposed F&O order: a long bracket on the NFO, whole lots, with the lot details under plan."""
    if s["refusal"] or s["lots"] <= 0:
        return None
    what = {"future": "future", "call": "call option", "put": "put option"}[s["kind"]]
    o = {"symbol": s["symbol"], "side": "buy", "qty": str(int(s["qty"])), "type": s["order_type"],
         "time_in_force": "day", "exchange": "NFO", "product": s["product"]}
    if s["order_type"] == "limit":
        o["limit_price"] = _price(s["entry"])
    why = ("stock %s on %s: %d lot%s of %d = %d, ties up %s%s, %s at the stop"
           % (what, s["underlying"], s["lots"], "" if s["lots"] == 1 else "s", s["lot_size"], s["qty"],
              money(s["deployed_inr"]), " (margin estimate)" if s["margin_estimate"] else "", money(s["max_loss"])))
    o.update({
        "order_class": "bracket",
        "entry": _price(s["entry"]), "stop": _price(s["stop"]), "target": _price(s["target"]),
        "take_profit_limit_price": _price(s["target"]),
        "stop_loss_stop_price": _price(s["stop"]),
        "why": why,
        "plan": {"entry": s["entry"], "stop": s["stop"], "target": s["target"],
                 "risk_per_share": round(s["risk_per_lot"] / s["lot_size"], 2), "max_loss": s["max_loss"],
                 "setup": "stock " + what, "entry_time": "", "flat_by": s["flat_by"],
                 "instrument": s["instrument"], "underlying": s["underlying"], "lots": s["lots"],
                 "lot_size": s["lot_size"], "expiry": s["expiry"], "strike": s["strike"],
                 "option_type": KINDS[s["kind"]] if s["kind"] != "future" else None,
                 "exposure_inr": s["deployed_inr"], "margin_estimate": s["margin_estimate"]},
    })
    return o


def fno_report(s, order):
    what = {"future": "future", "call": "call option", "put": "put option"}[s["kind"]]
    lines = ["%s long, stock %s, expiry %s (monthly), lot size %d" % (s["underlying"], what, s["expiry"], s["lot_size"]),
             "Contract %s (%s%s)" % (s["symbol"], s["instrument"], "" if s["verified_in_master"] else ", NOT verified"),
             "Entry %s, stop %s, target %s (%s). Loss per lot at the stop %s, reward:risk %.2f."
             % (_price(s["entry"]), _price(s["stop"]), _price(s["target"]), s["unit"], money(s["risk_per_lot"]),
                s["reward_risk"])]
    lines.extend(s["notes"])
    lines.append("One lot ties up %s (%s)." % (money(s["tied_per_lot"]), s["tied_how"]))
    if s["margin_estimate"]:
        lines.append("The margin is an ESTIMATE (futures_margin_pct %g); Angel One's margin calculator has the real "
                     "number." % s["futures_margin_pct"])
    lines.append("")
    lines.append("Limits (whole lots; the smallest one wins):")
    for l in s["limits"]:
        lines.append("  %-13s %-70s %3d lot%s%s" % (l["name"], l["how"], l["lots"], "" if l["lots"] == 1 else "s",
                                                    "  <- binds" if l["binds"] else ""))
    lines.append("")
    if order is None:
        lines.append("No order: " + s["refusal"])
        lines.append("Education and tooling, not financial advice.")
        return "\n".join(lines)
    lines.append("Size: %d lot%s of %d = %d units of %s, ties up %s. Max loss at the stop: %s."
                 % (s["lots"], "" if s["lots"] == 1 else "s", s["lot_size"], s["qty"], s["symbol"],
                    money(s["deployed_inr"]), money(s["max_loss"])))
    if s["kind"] != "future":
        lines.append("A bought option can lose all of its premium, and its stop can fill far below the stop price "
                     "in a gap or a thin market.")
    else:
        lines.append("A future can lose more than its margin. A stop is an order, not a promise.")
    lines.append("")
    lines.append("Proposed bracket order (NFO, %s, nothing has been placed):" % s["product"])
    how = "limit %s" % order["limit_price"] if order["type"] == "limit" else "market"
    lines.append("  buy %s %s on NFO (%s), %s, day, take-profit %s, stop-loss %s"
                 % (order["qty"], order["symbol"], s["product"], how, order["take_profit_limit_price"],
                    order["stop_loss_stop_price"]))
    if s["flat_by"]:
        lines.append("Flat by %s IST: anything still open then gets closed." % s["flat_by"])
    else:
        lines.append("Carry (NRML): it stays open overnight. trader-alerts does not flatten it for you.")
    lines.append("")
    lines.append("Next: trader-risk checks it, then trader-broker asks you yes or no.")
    lines.append("Education and tooling, not financial advice.")
    return "\n".join(lines)


# ---------------------------------------------------------------- plan mode (the default)

def size_trade(plan, cfg, budget=None, limit=None, price=None, cash=None, today=None, deployed=None):
    """Pure function: one plan + your rules -> the sizing (a dict). qty may be 0.

    limit  the limit price for a limit order (None = market)
    price  a FRESH latest price; a market order is sized at the higher of it and the plan's entry
    cash   the cash in trader/portfolio.json, if there is one
    today  IST date (YYYY-MM-DD); a plan for another day is refused
    deployed  rupees already tied up in open positions (counts against max_total_capital_inr)"""
    c = dict(DEFAULTS)
    c.update(cfg or {})
    if not isinstance(plan, dict):
        raise SizeError("the plan is not a JSON object")
    sym = str(plan.get("symbol") or "").strip().upper()
    if not sym:
        raise SizeError("the plan has no symbol (run trader-exit)")
    side = str(plan.get("side") or "buy").strip().lower()
    if side != "buy":
        raise SizeError("this pack sizes long (buy) day trades only; the plan says %r" % side)
    if today and plan.get("date") and str(plan["date"]) != today:
        raise SizeError("the plan is for %s and today is %s in IST: make a new plan with trader-exit"
                        % (plan["date"], today))
    entry_plan, stop, target = _f(plan.get("entry")), _f(plan.get("stop")), _f(plan.get("target"))
    for name, v in (("entry", entry_plan), ("stop", stop), ("target", target)):
        if v is None or v <= 0:
            raise SizeError("the plan needs a positive %s (run trader-exit); a bracket order needs entry, "
                            "stop and target" % name)
    blocked = {str(b).upper() for b in (c.get("blocked") or [])}
    if sym in blocked:
        raise SizeError("%s is on your blocked list" % sym)

    budget = float(budget if budget is not None else (c.get("budget") or 0))
    if budget <= 0:
        raise SizeError("no budget: pass --budget or set \"budget\" in trader/config.json")
    buf_pct = float(c.get("cash_buffer_pct") or 0)
    if not 0 <= buf_pct < 100:
        raise SizeError("cash_buffer_pct must be between 0 and 100")

    if limit is not None:
        ref, ref_from = round_tick(limit), "limit"
    elif price is not None and round_tick(price) > round_tick(entry_plan):
        ref, ref_from = round_tick(price), "price"
    else:
        ref, ref_from = round_tick(entry_plan), "plan"
    stop, target = floor_tick(stop), floor_tick(target)
    if stop >= ref:
        raise SizeError("the stop %s is not below the entry %s; a long trade needs its stop underneath"
                        % (_price(stop), _price(ref)))
    if target <= ref:
        raise SizeError("the target %s is not above the entry %s: the move has already happened. "
                        "Skip it or make a new plan with trader-exit" % (_price(target), _price(ref)))
    risk_c = _paise(ref) - _paise(stop)
    reward_c = _paise(target) - _paise(ref)
    risk = risk_c / 100.0

    cash_buffer = round(budget * buf_pct / 100.0, 2)
    available = budget - cash_buffer
    cash_note = "budget %s minus the %s cash buffer" % (money(budget), money(cash_buffer))
    if cash is not None and cash - cash_buffer < available - 0.005:
        available = cash - cash_buffer
        cash_note = "cash %s in trader/portfolio.json minus the %s buffer" % (money(cash), money(cash_buffer))
    available = max(round(available, 2), 0.0)

    limits = []
    max_loss = _f(c.get("max_loss_per_trade_usd"))
    if max_loss:
        limits.append({"name": "max loss", "usd": max_loss, "per": risk, "shares": shares_for(max_loss, risk),
                       "how": "%s max loss / %s risk a share" % (money(max_loss), _price(risk))})
    cap_pct = _f(c.get("max_position_pct"))
    if cap_pct:
        cap = round(budget * cap_pct / 100.0, 2)
        limits.append({"name": "position cap", "usd": cap, "per": ref, "shares": shares_for(cap, ref),
                       "how": "%s%% of %s = %s / %s" % (_num(cap_pct), money(budget), money(cap), _price(ref))})
    max_order = _f(c.get("max_order_usd"))
    if max_order:
        limits.append({"name": "max order", "usd": max_order, "per": ref, "shares": shares_for(max_order, ref),
                       "how": "%s / %s" % (money(max_order), _price(ref))})
    cap_total = _f(c.get("max_total_capital_inr"))
    if cap_total:
        room = max(round(cap_total - float(deployed or 0), 2), 0.0)
        limits.append({"name": "capital cap", "usd": room, "per": ref, "shares": shares_for(room, ref),
                       "how": "%s total capital limit minus %s deployed = %s / %s"
                              % (money(cap_total), money(deployed or 0), money(room), _price(ref))})
    limits.append({"name": "cash", "usd": available, "per": ref, "shares": shares_for(available, ref),
                   "how": "%s = %s / %s" % (cash_note, money(available), _price(ref))})

    qty = max(0, min(l["shares"] for l in limits))
    bound = [l["name"] for l in limits if l["shares"] == qty]
    for l in limits:
        l["binds"] = l["name"] == bound[0]
    cost = round(qty * ref, 2)
    loss = round(qty * risk_c / 100.0, 2)
    refusal = None
    if qty == 0:
        if bound[0] == "max loss":
            refusal = ("one share risks %s (entry %s minus stop %s), more than your %s max loss per trade. "
                       "No order. Skip this trade, or plan a closer stop with trader-exit."
                       % (money(risk), _price(ref), _price(stop), money(max_loss)))
        else:
            refusal = ("one share of %s costs %s, more than your %s limit (%s). No order."
                       % (sym, money(ref), bound[0], limits[[l["name"] for l in limits].index(bound[0])]["how"]))
    elif _f(c.get("min_reward_risk")) and reward_c < _f(c["min_reward_risk"]) * risk_c - EPS:
        refusal = ("reward:risk %.2f (target %s, entry %s, stop %s) is under your minimum %s, so trader-risk "
                   "would block it. No order. Skip it, or make a new plan with trader-exit."
                   % (reward_c / float(risk_c), _price(target), _price(ref), _price(stop), _num(c["min_reward_risk"])))
    elif cost < float(c.get("min_order_usd") or 0) - 0.005:
        refusal = ("%d share%s of %s is %s, under your %s minimum order. No order."
                   % (qty, "" if qty == 1 else "s", sym, money(cost), money(c["min_order_usd"])))
    return {
        "symbol": sym, "side": "buy", "setup": plan.get("setup", ""), "date": plan.get("date"),
        "entry_time": plan.get("entry_time", ""), "entry_plan": round_tick(entry_plan),
        "entry": ref, "entry_from": ref_from, "stop": stop, "target": target,
        "risk_per_share": risk, "reward_risk": round(reward_c / float(risk_c), 2),
        "stop_label": plan.get("stop_label", ""), "target_label": plan.get("target_label", ""),
        "budget": budget, "cash_buffer_pct": buf_pct, "cash_buffer": cash_buffer, "cash_available": available,
        "max_loss_per_trade_usd": max_loss, "limits": limits, "qty": qty, "bound_by": bound[0],
        "cost": cost, "max_loss": loss, "flat_by": plan.get("flat_by") or c.get("flat_by"),
        "order_type": "limit" if limit is not None else "market", "refusal": refusal,
    }


def bracket_order(s):
    """The one proposed order: bracket fields (strings) for the NSE, product MIS, plus why and plan."""
    if s["refusal"] or s["qty"] <= 0:
        return None
    o = {"symbol": s["symbol"], "side": "buy", "qty": str(int(s["qty"])), "type": s["order_type"],
         "time_in_force": "day", "exchange": "NSE", "product": "MIS"}
    if s["order_type"] == "limit":
        o["limit_price"] = _price(s["entry"])
    setup = SETUP_WORDS.get(s["setup"], s["setup"] or "day trade")
    why = ("%s on %s: %d shares, bound by your %s (%d x %s = %s at the stop)"
           % (setup, s["symbol"], s["qty"], {"max loss": "%s max loss per trade" % money(s["max_loss_per_trade_usd"] or 0),
                                             "position cap": "position cap", "max order": "max order",
                                             "capital cap": "total capital limit",
                                             "cash": "cash after the buffer"}[s["bound_by"]],
              s["qty"], _price(s["risk_per_share"]), money(s["max_loss"])))
    o.update({
        "order_class": "bracket",
        "entry": _price(s["entry"]), "stop": _price(s["stop"]), "target": _price(s["target"]),
        "take_profit_limit_price": _price(s["target"]),
        "stop_loss_stop_price": _price(s["stop"]),
        "why": why,
        "plan": {"entry": s["entry"], "stop": s["stop"], "target": s["target"],
                 "risk_per_share": s["risk_per_share"], "max_loss": s["max_loss"], "setup": s["setup"],
                 "entry_time": s["entry_time"], "flat_by": s["flat_by"]},
    })
    return o


def plan_report(s, order, notes=()):
    lines = []
    setup = SETUP_WORDS.get(s["setup"], s["setup"] or "setup")
    lines.append("%s buy, %s, entry %s%s" % (s["symbol"], setup, _price(s["entry_plan"]),
                                            (" at " + s["entry_time"]) if s["entry_time"] else ""))
    lines.append("Stop %s%s. Target %s%s." % (_price(s["stop"]), (": " + s["stop_label"]) if s["stop_label"] else "",
                                             _price(s["target"]),
                                             (": " + s["target_label"]) if s["target_label"] else ""))
    for n in notes:
        lines.append(n)
    src = {"plan": "the plan's entry", "price": "the latest price, above the plan's entry",
           "limit": "your limit price"}[s["entry_from"]]
    lines.append("Sized at %s (%s). Risk %s a share (entry %s minus stop %s). Reward:risk %.2f."
                 % (_price(s["entry"]), src, _price(s["risk_per_share"]), _price(s["entry"]), _price(s["stop"]),
                    s["reward_risk"]))
    lines.append("")
    lines.append("Limits (whole shares; the smallest one wins):")
    for l in s["limits"]:
        lines.append("  %-13s %-58s %3d shares%s" % (l["name"], l["how"], l["shares"],
                                                      "  <- binds" if l["binds"] else ""))
    lines.append("")
    if order is None:
        lines.append("No order: " + s["refusal"])
        lines.append("Education and tooling, not financial advice.")
        return "\n".join(lines)
    lines.append("Size: %d shares of %s = %s at %s. Max loss at the stop: %d x %s = %s."
                 % (s["qty"], s["symbol"], money(s["cost"]), _price(s["entry"]), s["qty"],
                    _price(s["risk_per_share"]), money(s["max_loss"])))
    lines.append("A stop is an order, not a promise: in a fast market it can fill below %s." % _price(s["stop"]))
    lines.append("")
    lines.append("Proposed bracket order (NSE, MIS, nothing has been placed):")
    how = "limit %s" % order["limit_price"] if order["type"] == "limit" else "market"
    lines.append("  buy %s %s on NSE (MIS), %s, day, take-profit %s, stop-loss %s"
                 % (order["qty"], order["symbol"], how, order["take_profit_limit_price"],
                    order["stop_loss_stop_price"]))
    if s["flat_by"]:
        lines.append("Flat by %s IST: anything still open then gets closed (trader-alerts rings, "
                     "trader-broker flatten)." % s["flat_by"])
    lines.append("")
    lines.append("Next: trader-risk checks it, then trader-broker asks you yes or no.")
    lines.append("Education and tooling, not financial advice.")
    return "\n".join(lines)


# ---------------------------------------------------------------- weights mode (v1)

def normalise(rows, blocked=(), top=None):
    """Drop blocked and non-positive weights, keep the top N, renormalise to 100."""
    blocked = {str(b).upper() for b in (blocked or [])}
    dropped, keep, seen = [], [], set()
    for r in rows:
        if r["ticker"] in seen:
            raise SizeError("%s is listed twice in the weights" % r["ticker"])
        seen.add(r["ticker"])
        if r["ticker"] in blocked:
            dropped.append({"ticker": r["ticker"], "reason": "on your blocked list"})
        elif r["weight"] <= 0:
            dropped.append({"ticker": r["ticker"], "reason": "weight is zero or negative"})
        else:
            keep.append(dict(r))
    keep.sort(key=lambda r: -r["weight"])
    if top:
        for r in keep[top:]:
            dropped.append({"ticker": r["ticker"], "reason": "outside the top %d" % top})
        keep = keep[:top]
    total = sum(r["weight"] for r in keep)
    for r in keep:
        r["source_weight"] = r["weight"]
        r["weight"] = 100.0 * r["weight"] / total if total else 0.0
    return keep, dropped


def allocate(rows, investable, cap):
    """Exact (unrounded) rupees per ticker with the cap enforced.

    Proportional to weight; any stock over the cap is pinned at the cap and
    the rest of the money is shared over the others, repeated until no stock
    is over. Returns ({ticker: rupees}, set of capped tickers)."""
    alloc, capped = {}, set()
    active = [r for r in rows]
    money_left = investable
    while active:
        wsum = sum(r["weight"] for r in active)
        trial = {r["ticker"]: money_left * r["weight"] / wsum for r in active}
        over = [r for r in active if trial[r["ticker"]] > cap + EPS]
        if not over:
            alloc.update(trial)
            break
        for r in over:
            alloc[r["ticker"]] = cap
            capped.add(r["ticker"])
            money_left -= cap
        active = [r for r in active if r["ticker"] not in capped]
        if money_left <= EPS:
            for r in active:
                alloc[r["ticker"]] = 0.0
            break
    return alloc, capped


def round_to_unit(exact, capped, order, cap, unit):
    """Round to whole rupees (unit 1) or paise (unit 0.01) and keep the total.

    The total placed is the exact total rounded DOWN to the unit, so it never
    spends money you do not have. Each slice is rounded to the nearest unit,
    then the difference (usually one unit) goes to the biggest stock that is
    not capped, then the next, never pushing anyone over the cap."""
    def units(x):
        return int(math.floor(x / unit + EPS))

    cap_u = units(cap)
    total_u = units(sum(exact.values()))
    out = {}
    for t, v in exact.items():
        out[t] = cap_u if t in capped else int(math.floor(v / unit + 0.5 + EPS))
    diff = total_u - sum(out.values())
    takers = [t for t in order if t not in capped]
    guard = 0
    while diff != 0 and takers and guard < 100000:
        moved = False
        for t in takers:
            if diff == 0:
                break
            if diff > 0 and out[t] + 1 <= cap_u:
                out[t] += 1
                diff -= 1
                moved = True
            elif diff < 0 and out[t] > 0:
                out[t] -= 1
                diff += 1
                moved = True
        if not moved:
            break
        guard += 1
    return {t: round(u * unit, 2) for t, u in out.items()}


def whole_shares(dollars, prices, order, cap, cash):
    """Whole shares: floor each slice, then buy one more share at a time for the
    stock furthest below its slice while cash lasts and the cap holds."""
    shares = {}
    for t in order:
        shares[t] = int(math.floor(dollars[t] / prices[t] + EPS)) if dollars[t] > 0 else 0
    spent = sum(shares[t] * prices[t] for t in order)
    left = cash - spent
    while True:
        best, gap = None, None
        for t in order:
            p = prices[t]
            if p > left + EPS or (shares[t] + 1) * p > cap + EPS:
                continue
            g = dollars[t] - shares[t] * p
            if best is None or g > gap + EPS:
                best, gap = t, g
        if best is None:
            break
        shares[best] += 1
        left -= prices[best]
    return shares


def size(rows, cfg, budget=None, prices=None, whole=None, cents=False, top=None):
    """Weights mode. Pure function: weights + rules -> the full sizing result (a dict)."""
    budget = float(budget if budget is not None else (cfg.get("budget") or 0))
    if budget <= 0:
        raise SizeError("no budget: pass --budget or set \"budget\" in trader/config.json")
    buf_pct = float(cfg.get("cash_buffer_pct", 10))
    cap_pct = float(cfg.get("max_position_pct", 25))
    min_order = float(cfg.get("min_order_usd", 5) or 0)
    if not 0 <= buf_pct < 100:
        raise SizeError("cash_buffer_pct must be between 0 and 100")
    if not 0 < cap_pct <= 100:
        raise SizeError("max_position_pct must be above 0 and at most 100")
    if whole is None:
        whole = not cfg.get("fractional", False)
    prices = prices or {}

    keep, dropped = normalise(rows, cfg.get("blocked"), top)
    if not keep:
        raise SizeError("nothing to size: no weights left after the blocked list")

    cash_buffer = round(budget * buf_pct / 100.0, 2)
    investable = round(budget - cash_buffer, 2)
    cap = round(budget * cap_pct / 100.0, 2)
    total_cap = _f(cfg.get("max_total_capital_inr"))
    capital_capped = bool(total_cap and investable > total_cap + EPS)
    if capital_capped:
        investable = round(total_cap, 2)   # never deploy more than the total capital limit
    unit = 0.01 if (cents or whole) else 1.0

    if whole:
        missing = [r["ticker"] for r in keep if not prices.get(r["ticker"])]
        if missing:
            raise SizeError("whole shares need a price for: %s (add them to trader/prices.json, "
                            "e.g. with trader-alerts: alerts.py quote %s --write)"
                            % (", ".join(missing), " ".join(missing)))

    while True:
        live = [dict(r) for r in keep]
        tot = sum(r["source_weight"] for r in live)
        for r in live:
            r["weight"] = 100.0 * r["source_weight"] / tot
        exact, capped = allocate(live, investable, cap)
        order = [r["ticker"] for r in sorted(live, key=lambda r: -exact[r["ticker"]])]
        dollars = round_to_unit(exact, capped, order, cap, unit)
        shares = None
        if whole:
            shares = whole_shares(dollars, prices, order, cap, sum(dollars.values()))
            dollars = {t: round(shares[t] * prices[t], 2) for t in order}
        small = [r for r in live if dollars[r["ticker"]] < min_order - EPS]
        if not small:
            break
        worst = min(small, key=lambda r: (r["source_weight"], r["ticker"]))
        if whole and shares is not None and shares[worst["ticker"]] == 0 and prices.get(worst["ticker"], 0) > 0:
            reason = ("one share costs Rs %s, more than its slice; it cannot be bought in whole shares"
                      % _num(prices[worst["ticker"]]))
        else:
            reason = "its slice (Rs %s) is under your Rs %s minimum order" % (
                _num(dollars[worst["ticker"]]), _num(min_order))
        dropped.append({"ticker": worst["ticker"], "reason": reason})
        keep = [r for r in keep if r["ticker"] != worst["ticker"]]
        if not keep:
            raise SizeError("every slice is under your minimum order; raise the budget or hold fewer stocks")

    positions = []
    for r in sorted(live, key=lambda r: -r["weight"]):
        t = r["ticker"]
        p = {"ticker": t, "name": r["name"], "weight": round(r["weight"], 2),
             "source_weight": r["source_weight"], "dollars": dollars[t],
             "capped": t in capped}
        if prices.get(t):
            p["price"] = prices[t]
            p["shares"] = shares[t] if whole else round(dollars[t] / prices[t], 4)
        positions.append(p)
    invested = round(sum(p["dollars"] for p in positions), 2)
    return {
        "budget": budget, "cash_buffer_pct": buf_pct, "cash_buffer": cash_buffer,
        "investable": investable, "max_position_pct": cap_pct, "cap": cap,
        "min_order_usd": min_order, "whole_shares": bool(whole),
        "positions": positions, "invested": invested,
        "idle": round(investable - invested, 2), "dropped": dropped,
        "max_total_capital_inr": total_cap or 0, "capital_capped": capital_capped,
    }


def orders_from(result, source=""):
    """Weights mode: proposed buy orders, one per position, whole shares on the NSE."""
    out = []
    for p in result["positions"]:
        if p["dollars"] <= 0:
            continue
        why = "%.2f%% of the split" % p["weight"]
        if source:
            why = "%s, weights from %s" % (why, source)
        if p["capped"]:
            why += "; capped at %s%% of the %s budget" % (_num(result["max_position_pct"]), money(result["budget"]))
        o = {"symbol": p["ticker"], "side": "buy"}
        if result["whole_shares"]:
            o["qty"] = str(int(p["shares"]))
        else:
            o["notional"] = _num(p["dollars"])
        o.update({"type": "market", "time_in_force": "day", "exchange": "NSE", "product": "MIS", "why": why})
        out.append(o)
    return out


def report(result, orders, source=""):
    """Weights mode table."""
    r = result
    lines = []
    if source:
        lines.append("Weights from: %s" % source)
    lines.append("Budget %s, cash buffer %s%% = %s, investing %s, cap %s%% = %s per stock"
                 % (money(r["budget"]), _num(r["cash_buffer_pct"]), money(r["cash_buffer"]),
                    money(r["investable"]), _num(r["max_position_pct"]), money(r["cap"])))
    if r.get("capital_capped"):
        lines.append("Capped at your %s total capital limit (max_total_capital_inr): the rest of the budget "
                     "stays in cash." % money(r["max_total_capital_inr"]))
    lines.append("")
    has_price = any("price" in p for p in r["positions"])
    head = "%-7s %-22s %8s %11s" % ("ticker", "name", "weight", "rupees")
    if has_price:
        head += " %10s %10s" % ("price", "shares")
    lines.append(head + "  note")
    for p in r["positions"]:
        row = "%-7s %-22s %7.2f%% %11s" % (p["ticker"], (p["name"] or "")[:22], p["weight"], money(p["dollars"]))
        if has_price:
            row += " %10s %10s" % (money(p["price"]) if "price" in p else "", p.get("shares", ""))
        if p["capped"]:
            row += "  capped at %s%%" % _num(r["max_position_pct"])
        lines.append(row)
    lines.append("%-7s %-22s %8s %11s" % ("", "invested", "", money(r["invested"])))
    lines.append("%-7s %-22s %8s %11s" % ("", "cash buffer", "", money(r["cash_buffer"])))
    lines.append("%-7s %-22s %8s %11s" % ("", "left idle", "", money(r["idle"])))
    if r["idle"] >= 1:
        lines.append("")
        lines.append("Left idle %s: %s" % (money(r["idle"]), (
            "whole shares do not divide evenly" if r["whole_shares"]
            else "every stock is at its cap; add stocks or raise max_position_pct")))
    for d in r["dropped"]:
        lines.append("Dropped %s: %s" % (d["ticker"], d["reason"]))
    lines.append("")
    lines.append("Proposed orders (nothing has been placed):")
    for o in orders:
        amount = ("notional \"%s\"" % o["notional"]) if "notional" in o else ("qty \"%s\"" % o["qty"])
        lines.append("  %s %s %s, %s, %s" % (o["side"], o["symbol"], amount, o["type"], o["time_in_force"]))
    lines.append("")
    lines.append("These buys have no stop. trader-risk blocks them while \"require_stop\" is true and applies "
                 "your day-trade limits to every buy.")
    lines.append("Next: trader-risk checks every order, then trader-broker asks you yes or no for each one.")
    lines.append("Education and tooling, not financial advice.")
    return "\n".join(lines)


# ---------------------------------------------------------------- orders file

def write_orders(path, orders, cfg, source="", now_utc=None):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    doc = {
        "created_by": "trader-budget",
        "created_at": utc_iso(now_utc),
        "status": "proposed",
        "paper": bool(cfg.get("paper", True)),
        "note": ("Proposals only. Nothing is placed until trader-risk passes each order "
                 "and you say yes to it in the chat."),
        "source": source,
        "orders": orders,
    }
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2)
        fh.write("\n")
    os.replace(tmp, path)


# ---------------------------------------------------------------- main

def run_plan(a, cfg):
    now = parse_now(a.now)
    today = to_ist(now).date().isoformat()
    plan = read_json(a.plan, "plan (run trader-exit first, or use --weights for a split)")
    limit = None
    if a.limit is not None:
        if a.limit == "plan":
            limit = _f((plan or {}).get("entry"))
        else:
            limit = _f(a.limit)
            if limit is None or limit <= 0:
                raise SizeError("--limit wants a price, like --limit 1310.40")
    sym = str((plan or {}).get("symbol") or "").upper()
    notes, price = [], None
    ppath = a.prices or ("trader/prices.json" if os.path.exists("trader/prices.json") else None)
    if ppath and limit is None and sym:
        pdoc = read_json(ppath, "prices")
        p, t, fresh = fresh_price(pdoc, sym, now)
        if p is not None and fresh:
            price = p
            if round_tick(p) > round_tick(_f(plan.get("entry")) or 0):
                notes.append("%s last %s (as of %s IST) is above the plan's entry %s, so the risk "
                             "is bigger: sized at %s." % (sym, _price(p), to_ist(t).strftime("%H:%M"),
                                                          _price(plan.get("entry")), _price(p)))
        elif p is not None:
            notes.append("%s in %s is %s: not used (older than %d minutes). Sized at the plan's entry."
                         % (sym, ppath, ("from " + to_ist(t).strftime("%Y-%m-%d %H:%M") + " IST")
                            if t else "undated", FRESH_MINUTES))
    cash = None
    if a.portfolio and os.path.exists(a.portfolio):
        pf = read_json(a.portfolio, "portfolio")
        cash = _f(pf.get("cash")) if isinstance(pf, dict) else None
    deployed = 0.0
    if a.portfolio and os.path.exists(a.portfolio):
        pdoc = read_json(ppath, "prices") if ppath else {}
        deployed = open_exposure(read_json(a.portfolio, "portfolio"), load_prices_doc(pdoc), cfg)
    s = size_trade(plan, cfg, a.budget, limit, price, cash, today, deployed)
    order = bracket_order(s)
    if order and a.write:
        src = "trader/plan.json (%s %s %s)" % (s["symbol"], s["setup"] or "plan", s["date"] or today)
        write_orders(a.write, [order], cfg, src, now)
    if a.json:
        print(json.dumps({"sizing": s, "orders": [order] if order else [], "notes": notes}, indent=2))
    else:
        print(plan_report(s, order, notes))
        if order and a.write:
            print("Wrote 1 proposed bracket order to %s" % a.write)
    return 0 if order else 1


def load_prices_doc(pdoc):
    """A prices.json document -> {SYM: price} (empty when it has none)."""
    out = {}
    for k, v in ((pdoc or {}).get("prices") or {}).items():
        if _f(v):
            out[str(k).upper()] = float(v)
    return out


def run_fno(a, cfg):
    now = parse_now(a.now)
    today = to_ist(now).date()
    master = load_master(a.master)
    expiry = None
    if a.expiry:
        try:
            expiry = datetime.date.fromisoformat(a.expiry)
        except ValueError:
            raise SizeError("--expiry wants a date like 2026-12-29")
    req = {"name": a.fno, "kind": a.kind, "strike": a.strike, "expiry": expiry, "entry": a.premium, "stop": a.stop,
           "target": a.target, "lots": a.lots, "limit": not a.market, "carry": a.carry, "lot_size": a.lot_size}
    if not a.carry and a.plan and os.path.exists(a.plan):
        plan = read_json(a.plan, "plan")
        if isinstance(plan, dict) and str(plan.get("product", "")).upper() == "NRML":
            req["carry"] = True   # the plan says carry
    deployed, cash = 0.0, None
    if a.portfolio and os.path.exists(a.portfolio):
        pf = read_json(a.portfolio, "portfolio")
        ppath = a.prices or ("trader/prices.json" if os.path.exists("trader/prices.json") else None)
        deployed = open_exposure(pf, load_prices_doc(read_json(ppath, "prices")) if ppath else {}, cfg)
        cash = _f(pf.get("cash")) if isinstance(pf, dict) else None
    if a.budget:
        cfg = dict(cfg, budget=a.budget)
    s = size_fno(req, cfg, master, today, deployed, cash)
    order = fno_order(s)
    if order and a.write:
        write_orders(a.write, [order], cfg, "size.py --fno %s %s" % (s["underlying"], s["kind"]), now)
    if a.json:
        print(json.dumps({"sizing": s, "orders": [order] if order else []}, indent=2, default=str))
    else:
        print(fno_report(s, order))
        if order and a.write:
            print("Wrote 1 proposed bracket order to %s" % a.write)
    return 0 if order else 1


def run_weights(a, cfg):
    source = ""
    if a.weights:
        rows = parse_weights(weights_from_arg(a.weights))
    else:
        data = read_json(a.targets, "weights file")
        rows = parse_weights(data)
        if isinstance(data, dict):
            source = data.get("source", "")
    prices = load_prices(a.prices)
    if not prices and os.path.exists("trader/prices.json") and not a.prices:
        prices = load_prices("trader/prices.json")
    whole = True if a.whole_shares else None
    result = size(rows, cfg, a.budget, prices, whole, a.cents, a.top)
    orders = orders_from(result, source)
    if a.write:
        write_orders(a.write, orders, cfg, source, parse_now(a.now))
    if a.json:
        print(json.dumps({"result": result, "orders": orders}, indent=2))
    else:
        print(report(result, orders, source))
        if a.write:
            print("Wrote %d proposed orders to %s" % (len(orders), a.write))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Size a day trade to your budget and max loss (trader-budget).")
    ap.add_argument("--plan", default="trader/plan.json", help="the trade plan (default trader/plan.json)")
    ap.add_argument("--config", default="trader/config.json", help="rules (default trader/config.json)")
    ap.add_argument("--budget", type=float, help="override the budget in the config")
    ap.add_argument("--limit", nargs="?", const="plan", metavar="PRICE",
                    help="a limit order instead of market, at the plan's entry or at PRICE")
    ap.add_argument("--prices", help="prices JSON (default trader/prices.json if it exists)")
    ap.add_argument("--portfolio", default="trader/portfolio.json",
                    help="your account; its cash caps the size if it exists")
    ap.add_argument("--now", help="pretend it is this IST time, e.g. \"2026-11-02 10:15\"")
    ap.add_argument("--write", nargs="?", const="trader/orders.json", metavar="PATH",
                    help="write the proposed order (default trader/orders.json)")
    ap.add_argument("--json", action="store_true", help="print JSON instead of the report")
    f = ap.add_argument_group("stock F&O mode (monthly stock futures and options, long only)")
    f.add_argument("--fno", metavar="STOCK", help="the stock, like RELIANCE (index contracts are refused)")
    f.add_argument("--kind", choices=sorted(KINDS), help="future, call or put (always bought)")
    f.add_argument("--strike", type=float, help="an option's strike, like 1300")
    f.add_argument("--expiry", help="a monthly expiry, YYYY-MM-DD (default: the nearest allowed one)")
    f.add_argument("--premium", "--price", type=float, dest="premium",
                   help="the option premium, or the future's price, you enter at")
    f.add_argument("--stop", type=float, help="stop, in premium (option) or price (future)")
    f.add_argument("--target", type=float, help="target, in premium (option) or price (future)")
    f.add_argument("--lots", type=int, help="at most this many lots (default: as many as the limits allow)")
    f.add_argument("--market", action="store_true", help="a market order instead of a limit at the entry")
    f.add_argument("--carry", action="store_true", help="carry overnight (NRML) instead of intraday (MIS)")
    f.add_argument("--lot-size", type=int, help="lot size, only when you have no scrip master")
    f.add_argument("--master", default="trader/scripmaster.json",
                   help="Angel One scrip master (default trader/scripmaster.json)")
    f.add_argument("--refresh", action="store_true", help="download the scrip master to --master, then continue")
    g = ap.add_argument_group("weights mode (split a budget across a list)")
    g.add_argument("--weights", help="inline weights: HDFCBANK=22.04,RELIANCE=17.14")
    g.add_argument("--targets", help="a weights file: {\"weights\": [{\"ticker\", \"weight\"}]}")
    g.add_argument("--top", type=int, help="keep only the N biggest weights")
    g.add_argument("--whole-shares", action="store_true", help="whole shares only (needs --prices)")
    g.add_argument("--paise", "--cents", dest="cents", action="store_true", help="size to the paisa instead of whole rupees")
    a = ap.parse_args(argv)
    try:
        cfg = load_config(a.config)
        if a.refresh:
            n = refresh_master(a.master)
            print("Saved %d NFO futures and options rows to %s" % (n, a.master))
            if not a.fno:
                return 0
        if a.fno:
            if a.weights or a.targets:
                raise SizeError("--fno works on its own, not with --weights or --targets")
            if not a.kind:
                raise SizeError("--fno needs --kind future, call or put")
            return run_fno(a, cfg)
        if a.weights or a.targets:
            return run_weights(a, cfg)
        if a.top or a.whole_shares or a.cents:
            raise SizeError("--top, --whole-shares and --paise work with --weights or --targets")
        return run_plan(a, cfg)
    except SizeError as e:
        print("size.py: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
