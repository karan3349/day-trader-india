#!/usr/bin/env python3
"""Order tickets and the decision log for trader-broker. Standard library only.

This tool never talks to a broker and never places anything. It does its
work around the one moment that matters, your yes:

  show      renders each proposed order as a plain-English ticket plus the
            exact orderparams of the Angel One SmartAPI call (SmartConnect
            placeOrderFullResponse) that sends it. Angel One has no bracket
            order here, so a bracket is three separate orders: the entry,
            then (once it has filled) a stop-loss order and a target order.
            They do NOT cancel each other. The ticket shows the stop-loss,
            the target, the max loss at the stop and, for F&O, the lots and
            the lot size. An order is READY only if trader-risk passed THIS
            exact order today (matched by fingerprint) and nobody has decided
            on it yet.
  approve   records your explicit yes for ONE order, with your reply word for
            word. It refuses "yes to all", "sure", "ok", a yes that names a
            different stock or amount, and any order that is not READY.
  decline   records a no.
  angel     prints the exact SmartApi Python call for an approved ticket
            (step place) or for the stop-loss and target after the fill
            (step protect). Print only: angel_exec.py is the script that can
            run it.
  result    records what happened after the order was sent:
            placed (with the broker's order id), denied, or failed.
  fill      records a fill in trader/portfolio.json (cash and shares).
  flatten   builds a sell ticket that closes a symbol's open position by
            flat_by. It still goes through trader-risk and your yes.
  log       prints today's decisions.

    python3 ticket.py show                    # every order, READY or not
    python3 ticket.py show --index 1 --json   # one ticket as JSON
    python3 ticket.py approve --index 1 --reply "yes"
    python3 ticket.py angel --index 1         # the SmartApi call, printed only
    python3 ticket.py result --index 1 --status placed --broker-id 240115000012345
    python3 ticket.py fill --symbol RELIANCE --side buy --qty 117 --price 1290.40
    python3 ticket.py flatten --symbol RELIANCE --qty 117
    python3 ticket.py log

Angel One wants a symbol token and, for F&O, the lot size. Both come from
Angel's public instrument master (OpenAPIScripMaster.json), read from the file
named by "scrip_master" in trader/config.json (default
trader/state/OpenAPIScripMaster.json). angel_exec.py master downloads it; this
file only reads it. A cash symbol is looked up as SYMBOL-EQ on NSE (or BSE for
.BO). A derivative is looked up by its exact Angel tradingsymbol
(RELIANCE23NOV261300CE, RELIANCE23NOV26FUT) or by the compact form
NAME + DD + MON [+ YY] + STRIKE + CE|PE (RELIANCE23NOV1300CE) or
NAME + DD + MON [+ YY] + FUT, and goes to NFO. For F&O, qty is units, that is
lots x lot size, and must be a whole number of lots.

"paper": true in trader/config.json (the default) is a dry run: Angel One has
no paper account, so nothing is sent anywhere and fills are recorded by hand.
Everything is written to trader/state/broker.json (append only). Dates are
India dates (IST); --now "2026-11-02 10:15" pins the clock. Broker credentials
are read only by angel_exec.py, from the environment, and never by this file.
"""

import argparse
import datetime
import hashlib
import json
import os
import re
import sys

# The proposal fields trader-risk fingerprints: keep this tuple identical to ORDER_FIELDS in
# trader-risk/check.py, or no order will ever match its risk verdict.
ORDER_FIELDS = ("symbol", "side", "qty", "notional", "type", "time_in_force", "limit_price",
                "stop_price", "trail_price", "trail_percent", "extended_hours", "client_order_id",
                "order_class", "take_profit_limit_price", "stop_loss_stop_price",
                "stop_loss_limit_price", "advanced_instructions")
TIF_WORDS = {"day": "good for today", "ioc": "immediate or cancel", "gtc": "good until canceled",
             "opg": "at the open", "cls": "at the close", "fok": "fill or kill"}
# Angel One orderparams (SmartAPI): ordertype by our order type; the stop types go in variety STOPLOSS
ANGEL_ORDER_TYPES = {"market": "MARKET", "limit": "LIMIT", "stop": "STOPLOSS_MARKET", "stop_limit": "STOPLOSS_LIMIT"}
ANGEL_DURATION = {"day": "DAY", "ioc": "IOC"}
BROKERS = {"angel": "Angel One", "manual": "your broker's own app"}
LEG_STOP = "stop-loss order"
LEG_TARGET = "target order"
TICK = 0.05           # NSE tick size when the instrument master does not say (it gives tick_size in paise)
SL_LIMIT_BUFFER = 0.5  # percent under the trigger for a STOPLOSS_LIMIT order
MASTER_DEFAULT = "trader/state/OpenAPIScripMaster.json"
YES_WORDS = ("yes", "y")
BATCH_WORDS = {"all", "every", "everything", "rest", "remaining", "them", "both", "batch", "each"}
DOUBT_WORDS = {"no", "not", "dont", "don't", "wait", "cancel", "stop", "but", "maybe", "later",
               "hold", "unless", "if"}
IST = datetime.timedelta(hours=5, minutes=30)


class TicketError(Exception):
    pass


# ---------------------------------------------------------------- time (IST, UTC+5:30, no DST)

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
        raise TicketError("--now wants a time like \"2026-11-02 10:15\" (IST) or ...Z (UTC)")
    if dt.tzinfo is None:
        return ist_to_utc(dt)
    return (dt - dt.utcoffset()).replace(tzinfo=None)


def ist_iso(now_utc):
    """naive UTC -> "2026-11-02T10:15:00+05:30" (IST wall clock with its offset)."""
    return to_ist(now_utc).replace(microsecond=0).isoformat() + "+05:30"


# ---------------------------------------------------------------- files

def read_json(path, what, required=True):
    if not path or not os.path.exists(path):
        if required:
            raise TicketError("no %s at %s" % (what, path))
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except json.JSONDecodeError as e:
        raise TicketError("%s is not valid JSON: %s" % (path, e))


def write_json(path, data):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
        fh.write("\n")
    os.replace(tmp, path)


def rec_day(rec):
    """The trading day a decision belongs to: its "date" (the day it was made under), else the day of "at"."""
    return str(rec.get("date") or str(rec.get("at", ""))[:10])


# ---------------------------------------------------------------- the order

def fingerprint(order):
    """Same function as trader-risk/check.py: identifies the exact order."""
    core = {k: order[k] for k in ORDER_FIELDS if k in order and order[k] is not None}
    blob = json.dumps(core, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def _str_num(v):
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        f = float(v)
        return str(int(f)) if f == int(f) else repr(f)
    return str(v)


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def base_symbol(sym):
    """RELIANCE.NS -> RELIANCE. Angel One wants its own tradingsymbol, which resolve() looks up."""
    return re.sub(r"\.(NS|BO)$", "", str(sym or "").strip().upper())


def exchange_of(order, cfg):
    sym = str(order.get("symbol", "")).upper()
    return str(order.get("exchange") or ("BSE" if sym.endswith(".BO") else None)
               or (cfg or {}).get("exchange") or "NSE").upper()


def product_of(order, cfg):
    return str(order.get("product") or (cfg or {}).get("product") or "MIS").upper()


def tick_down(v, tick=TICK):
    return round(int(float(v) / tick + 1e-9) * tick, 2)


def broker_of(cfg):
    b = str((cfg or {}).get("broker", "angel")).lower()
    return b if b in BROKERS else "manual"


# ---------------------------------------------------------------- the instrument master

_MASTER = {}
_DERIV = re.compile(r"^(.+?)(\d{2})([A-Z]{3})(\d*\.?\d*)(CE|PE|FUT)$")


def master_path(cfg):
    return str((cfg or {}).get("scrip_master") or MASTER_DEFAULT)


def _strike_key(v):
    return "%g" % float(v)


def _alt_key(r):
    """(name, DDMON, strike, kind) for a derivative row of the master, so a compact symbol can find it."""
    exp = str(r.get("expiry") or "").upper()
    sym = str(r.get("symbol") or "").upper()
    kind = sym[-2:] if sym.endswith(("CE", "PE")) else ("FUT" if sym.endswith("FUT") else None)
    if kind is None or len(exp) < 5:
        return None
    strike = _strike_key(float(r.get("strike") or 0) / 100.0) if kind != "FUT" else ""
    return (str(r.get("name") or "").upper(), exp[:5], strike, kind)


def load_master(path):
    """Index of Angel One's instrument master: by (exch_seg, symbol), plus the F&O rows by _alt_key."""
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        raise TicketError("no instrument master at %s: run angel_exec.py master (it downloads Angel One's "
                          "public file), or set scrip_master in trader/config.json" % path)
    hit = _MASTER.get(path)
    if hit and hit[0] == mtime:
        return hit[1]
    rows = read_json(path, "instrument master")
    if not isinstance(rows, list):
        raise TicketError("%s is not an Angel One instrument master (a JSON list)" % path)
    by_sym, alt = {}, {}
    for r in rows:
        exch = str(r.get("exch_seg") or "").upper()
        if exch not in ("NSE", "BSE", "NFO"):
            continue
        by_sym[(exch, str(r.get("symbol") or "").upper())] = r
        if exch == "NFO":
            k = _alt_key(r)
            if k:
                alt.setdefault(k, []).append(r)
    _MASTER[path] = (mtime, (by_sym, alt))
    return by_sym, alt


def _compact(sym, alt):
    """RELIANCE23NOV1300CE / RELIANCE23NOV261300CE / RELIANCE23NOV26FUT -> the master row, or None."""
    m = _DERIV.match(sym)
    if not m:
        return None
    name, dd, mon, rest, kind = m.groups()
    if kind == "FUT":
        cands = [(None, "")] if rest == "" else ([(rest, "")] if len(rest) == 2 else [])
    else:
        cands = [(None, rest)] + ([(rest[:2], rest[2:])] if len(rest) > 2 else [])
    found = []
    for yy, strike in cands:
        try:
            skey = _strike_key(strike) if strike else ""
        except ValueError:
            continue
        for r in alt.get((name, dd + mon, skey, kind), []):
            if yy is None or str(r.get("expiry", ""))[7:9] == yy:
                found.append(r)
    uniq = {id(r): r for r in found}
    if len(uniq) > 1:
        raise TicketError("%s matches more than one contract; write the full Angel tradingsymbol with the "
                          "year, like %s" % (sym, sorted(r["symbol"] for r in uniq.values())[0]))
    return next(iter(uniq.values()), None)


def resolve(order, cfg=None):
    """The Angel One instrument for an order's symbol: exchange, tradingsymbol, symboltoken, lot size."""
    by_sym, alt = load_master(master_path(cfg))
    sym = base_symbol(order.get("symbol"))
    want = exchange_of(order, cfg)
    rec = by_sym.get(("NFO", sym)) or _compact(sym, alt)
    if rec is None and want in ("NSE", "BSE"):
        rec = by_sym.get((want, sym + "-EQ")) or by_sym.get((want, sym))
    if rec is None:
        raise TicketError("%s is not in the instrument master %s (cash symbols are looked up as SYMBOL-EQ on %s, "
                          "derivatives by Angel tradingsymbol)" % (sym, master_path(cfg), want))
    try:
        tick = round(float(rec.get("tick_size") or 0) / 100.0, 2) or TICK
    except ValueError:
        tick = TICK
    exch = str(rec["exch_seg"]).upper()
    return {"exchange": exch, "tradingsymbol": rec["symbol"], "symboltoken": str(rec["token"]),
            "lotsize": max(1, int(float(rec.get("lotsize") or 1))), "tick": tick,
            "derivative": exch == "NFO", "instrumenttype": rec.get("instrumenttype") or "",
            "expiry": rec.get("expiry") or ""}


def angel_product(order, cfg, inst):
    """Our product word -> Angel One's producttype. MIS is intraday; CNC is cash delivery; NRML carries F&O."""
    prod = product_of(order, cfg)
    table = ({"MIS": "INTRADAY", "NRML": "CARRYFORWARD", "CNC": "CARRYFORWARD"} if inst["derivative"]
             else {"MIS": "INTRADAY", "CNC": "DELIVERY"})
    if prod not in table:
        raise TicketError("%s orders take product %s, not %r" % (
            "F&O" if inst["derivative"] else "cash", " or ".join(sorted(table)), prod))
    return table[prod]


def _qty(order, inst=None):
    q = _f(order.get("qty"))
    if q is None or q <= 0 or q != int(q):
        raise TicketError("orders are whole units: qty %r is not" % (order.get("qty"),))
    q = int(q)
    if inst and inst["derivative"] and q % inst["lotsize"]:
        raise TicketError("%s trades in lots of %d: qty %d is not a whole number of lots"
                          % (inst["tradingsymbol"], inst["lotsize"], q))
    return q


def instrument_line(order, cfg):
    """One line saying what the symbol resolved to, with the lots for F&O."""
    inst = resolve(order, cfg)
    q = _qty(order, inst)
    prod = angel_product(order, cfg, inst)
    if inst["derivative"]:
        lots = q // inst["lotsize"]
        return ("F&O on NFO: %d lot%s x %d = %d units of %s (expiry %s), product %s"
                % (lots, "" if lots == 1 else "s", inst["lotsize"], q, inst["tradingsymbol"], inst["expiry"], prod))
    return "%s %s, symbol token %s, product %s" % (inst["exchange"], inst["tradingsymbol"], inst["symboltoken"], prod)


# ---------------------------------------------------------------- the Angel One calls

def _base_params(order, cfg, inst, side, qty, product):
    return {"variety": "NORMAL", "tradingsymbol": inst["tradingsymbol"], "symboltoken": inst["symboltoken"],
            "transactiontype": side, "exchange": inst["exchange"], "ordertype": "MARKET", "producttype": product,
            "duration": "DAY", "price": "0", "squareoff": "0", "stoploss": "0", "quantity": str(qty)}


def tool_input(order, cfg=None):
    """The orderparams for SmartConnect.placeOrderFullResponse (the entry order). Angel One has no
    bracket here: the stop-loss and the target are separate orders (leg_inputs).
    "why" and "plan" are ours and are never sent."""
    if order.get("notional") is not None:
        raise TicketError("Indian orders take a quantity, not a rupee amount")
    typ = str(order.get("type", "market")).lower()
    if typ not in ANGEL_ORDER_TYPES:
        raise TicketError("Angel One has no %r order type here (market, limit, stop, stop_limit)" % typ)
    tif = str(order.get("time_in_force", "day")).lower()
    if tif not in ANGEL_DURATION:
        raise TicketError("Angel One orders here are valid for the day (or IOC), not %r" % tif)
    side = str(order.get("side", "")).upper()
    if side not in ("BUY", "SELL"):
        raise TicketError("side must be buy or sell, not %r" % order.get("side"))
    inst = resolve(order, cfg)
    out = _base_params(order, cfg, inst, side, _qty(order, inst), angel_product(order, cfg, inst))
    out["ordertype"], out["duration"] = ANGEL_ORDER_TYPES[typ], ANGEL_DURATION[tif]
    if typ in ("limit", "stop_limit"):
        if _f(order.get("limit_price")) is None:
            raise TicketError("a %s order needs a limit_price" % typ)
        out["price"] = _p(order["limit_price"])
    if typ in ("stop", "stop_limit"):
        if _f(order.get("stop_price")) is None:
            raise TicketError("a %s order needs a stop_price" % typ)
        out["variety"], out["triggerprice"] = "STOPLOSS", _p(order["stop_price"])
    return out


def leg_inputs(order, cfg=None, qty=None):
    """The two orders that follow a bracket's entry fill: a stop-loss order and a target order, as
    [(name, orderparams)]. They are separate orders: when one fills, the other stays open until you
    cancel it. [] if the order is not a bracket. qty is the filled quantity when known."""
    if not is_bracket(order):
        return []
    stop = _f(order.get("stop_loss_stop_price"))
    tp = _f(order.get("take_profit_limit_price"))
    if stop is None or tp is None:
        raise TicketError("a bracket needs both a stop-loss and a target; this one has only one")
    inst = resolve(order, cfg)
    prod = angel_product(order, cfg, inst)
    q = _qty(dict(order, qty=qty if qty is not None else order.get("qty")), inst)
    side = str(order.get("side", "")).upper()
    if side not in ("BUY", "SELL"):
        raise TicketError("side must be buy or sell, not %r" % order.get("side"))
    opp = "SELL" if side == "BUY" else "BUY"
    lim = _f(order.get("stop_loss_limit_price"))
    kind = str((cfg or {}).get("stop_order_type", "SL-M")).upper().replace("-", "_")
    if lim is None and kind == "SL":
        lim = tick_down(stop * (1 - SL_LIMIT_BUFFER / 100.0), inst["tick"])
    sl = _base_params(order, cfg, inst, opp, q, prod)
    sl["variety"], sl["triggerprice"] = "STOPLOSS", _p(stop)
    if lim is not None:
        sl["ordertype"], sl["price"] = "STOPLOSS_LIMIT", _p(lim)
    else:
        sl["ordertype"] = "STOPLOSS_MARKET"
    tg = _base_params(order, cfg, inst, opp, q, prod)
    tg["ordertype"], tg["price"] = "LIMIT", _p(tp)
    return [(LEG_STOP, sl), (LEG_TARGET, tg)]


def angel_snippet(kwargs, note=None):
    """The Python for one SmartApi order call, ready to read (credentials come from the environment,
    never inline)."""
    lines = ["import os", "import pyotp", "from SmartApi import SmartConnect", "",
             "smart = SmartConnect(api_key=os.environ[\"ANGEL_API_KEY\"])",
             "session = smart.generateSession(os.environ[\"ANGEL_CLIENT_CODE\"], os.environ[\"ANGEL_PIN\"],",
             "                                pyotp.TOTP(os.environ[\"ANGEL_TOTP_SECRET\"]).now())",
             "assert session[\"status\"], \"login failed\"", ""]
    if note:
        lines.append("# " + note)
    lines.append("orderparams = " + json.dumps(kwargs, indent=4))
    lines += ["response = smart.placeOrderFullResponse(orderparams)", "print(response)"]
    return "\n".join(lines)


def _money(v):
    f = float(v)
    s = "{:,.2f}".format(f)
    return "Rs " + (s[:-3] if s.endswith(".00") else s)


def _p(v):
    return "%.2f" % float(v)


def is_bracket(order):
    oc = str(order.get("order_class") or "").lower()
    legs = order.get("take_profit_limit_price") is not None or order.get("stop_loss_stop_price") is not None
    return oc == "bracket" or (not oc and legs)


def max_loss(order):
    """(rupees, stop) lost if the stop fills exactly at the stop, or (None, stop)."""
    stop = _f(order.get("stop_loss_stop_price")) or _f((order.get("plan") or {}).get("stop"))
    q = _f(order.get("qty"))
    if not stop or not q:
        return None, stop
    plan = order.get("plan") or {}
    if str(order.get("type", "market")) == "limit" and _f(order.get("limit_price")):
        entry = _f(order["limit_price"])
    elif _f(plan.get("max_loss")) is not None:
        return round(_f(plan["max_loss"]), 2), stop
    else:
        entry = _f(plan.get("entry"))
    if not entry:
        return None, stop
    risk = abs(entry - stop)
    return round(q * int(round(risk * 100)) / 100.0, 2), stop


def plain_parts(order):
    """The ticket in plain words, one part per line."""
    side = str(order.get("side", "")).upper()
    sym = order.get("symbol", "?")
    typ = str(order.get("type", "market"))
    tif = TIF_WORDS.get(str(order.get("time_in_force", "day")), order.get("time_in_force"))
    if is_bracket(order):
        how = "limit %s" % _p(order["limit_price"]) if typ == "limit" and order.get("limit_price") else typ
        parts = ["%s %s %s, %s, %s" % (side, _str_num(order.get("qty")), sym, how, tif)]
        if order.get("stop_loss_stop_price") is not None:
            leg = "stop-loss %s" % _p(order["stop_loss_stop_price"])
            if order.get("stop_loss_limit_price") is not None:
                leg += " (limit %s)" % _p(order["stop_loss_limit_price"])
            parts.append(leg)
        if order.get("take_profit_limit_price") is not None:
            parts.append("target %s" % _p(order["take_profit_limit_price"]))
        loss, stop = max_loss(order)
        if loss is not None:
            parts.append("max loss about %s if the stop fills at %s (it can fill worse in a fast market)"
                         % (_money(loss), _p(stop)))
        return parts
    q = _str_num(order.get("qty"))
    what = "%s share%s of %s" % (q, "" if q == "1" else "s", sym)
    if typ == "limit":
        how = "limit order at %s" % _money(order.get("limit_price"))
    elif typ == "stop":
        how = "stop-loss market order triggering at %s" % _money(order.get("stop_price"))
    elif typ == "stop_limit":
        how = "stop-loss limit order, trigger %s, limit %s" % (_money(order.get("stop_price")),
                                                              _money(order.get("limit_price")))
    else:
        how = "%s order" % typ.replace("_", " ")
    return ["%s %s, %s, %s" % (side, what, how, tif)]


def plain(order):
    """BUY 1 share of INFY, limit order at Rs 1,500, good for today
    BUY 117 RELIANCE, market, good for today / stop-loss 1281.50 / target 1298.50 / max loss about Rs 994.50 ..."""
    return " / ".join(plain_parts(order))


def amount_numbers(order):
    nums = []
    for k in ("qty", "limit_price", "stop_loss_stop_price", "take_profit_limit_price",
              "stop_loss_limit_price"):
        if order.get(k) is not None:
            v = _f(order[k])
            if v is not None:
                nums.append(v)
    loss, _ = max_loss(order)
    if loss is not None:
        nums.append(loss)
    return nums


def parse_yes(reply, order, batch_symbols=()):
    """Is this reply an explicit yes for THIS one order? Returns (ok, why)."""
    raw = (reply or "").strip()
    if not raw:
        return False, "the reply is empty"
    if "?" in raw:
        return False, "the reply is a question, not a yes"
    words = re.findall(r"[a-z']+", raw.lower())
    if not words or words[0] not in YES_WORDS:
        return False, "only a reply that starts with \"yes\" counts (not ok, sure, go, do it)"
    if BATCH_WORDS & set(words):
        return False, "a yes covers one order at a time, not a batch"
    if DOUBT_WORDS & set(words[1:]):
        return False, "the reply has a condition or a doubt in it; ask again"
    sym = base_symbol(order.get("symbol"))
    tokens = {base_symbol(t) for t in re.findall(r"[A-Z][A-Z0-9&.\-]{0,19}", raw.upper())}
    others = {base_symbol(s) for s in batch_symbols} - {sym}
    named = tokens & others
    if named:
        return False, "the reply names %s, but this order is for %s" % (", ".join(sorted(named)), sym)
    nums = [float(n.replace(",", "")) for n in re.findall(r"\d[\d,]*(?:\.\d+)?", raw)]
    if nums:
        want = amount_numbers(order)
        if not any(abs(n - w) < 0.005 for n in nums for w in want):
            return False, "the reply says %s, but this order is %s" % (
                ", ".join(_str_num(n) for n in nums), plain(order))
    return True, "explicit yes for %s" % plain(order)


# ---------------------------------------------------------------- state

def load_state(path):
    return read_json(path, "broker state", required=False) or {"orders": []}


def latest(state, fp, today):
    """The latest decision recorded today for this fingerprint, or None."""
    found = None
    for rec in state.get("orders", []):
        if rec.get("fingerprint") == fp and rec_day(rec) == today:
            found = rec
    return found


def risk_verdict(risk, fp, today):
    if not risk:
        return None, "trader-risk has not checked these orders (run check.py)"
    if risk.get("date") != today:
        return None, "the risk check is from %s, not today; run check.py again" % risk.get("date")
    for r in risk.get("results", []):
        if r.get("fingerprint") == fp:
            return r, None
    return None, "this exact order was not in the last risk check (it changed or is new); run check.py again"


def status_of(order, risk, state, today):
    """(ready, label, risk_result)"""
    fp = fingerprint(order)
    rv, why = risk_verdict(risk, fp, today)
    if rv is None:
        return False, "NOT READY: " + why, None
    if rv.get("verdict") != "PASS":
        return False, "BLOCKED by trader-risk: " + "; ".join(rv.get("reasons", [])), rv
    rec = latest(state, fp, today)
    if rec:
        st = rec.get("status")
        if st == "approved":
            return False, "APPROVED by you at %s, waiting for the order to be sent" % rec.get("at"), rv
        return False, "DONE: %s at %s" % (st, rec.get("at")), rv
    return True, "READY: trader-risk PASS, waiting for your yes", rv


def kind_of(order, rv):
    """entry or exit, as trader-risk saw it (older checks: a buy is an entry)."""
    if rv and rv.get("kind"):
        return rv["kind"]
    return "entry" if str(order.get("side", "")).lower() == "buy" else "exit"


# ---------------------------------------------------------------- rendering

def _calls_block(order, cfg):
    """(entry call, [(label, leg call)]) or raises TicketError."""
    return tool_input(order, cfg), leg_inputs(order, cfg)


def _json_lines(obj, indent="    "):
    return [indent + l for l in json.dumps(obj, indent=2).splitlines()]


def account_label(cfg):
    if cfg.get("paper", True):
        return "DRY RUN (paper): nothing is sent to any broker"
    return "LIVE ACCOUNT, REAL MONEY, %s" % BROKERS[broker_of(cfg)]


def render(order, idx, total, cfg, risk, state, today):
    ready, label, rv = status_of(order, risk, state, today)
    broker, paper = broker_of(cfg), cfg.get("paper", True)
    calls = None
    try:
        calls = _calls_block(order, cfg)
    except TicketError as e:
        ready, label = False, "NOT READY: cannot build the broker call (%s)" % e
    lines = ["ORDER %d of %d, %s" % (idx, total, account_label(cfg))]
    for part in plain_parts(order):
        lines.append("  " + part)
    if order.get("why"):
        lines.append("  why: " + order["why"])
    lines.append("  " + label)
    for w in (rv or {}).get("warnings", []):
        lines.append("  note: " + w)
    if calls:
        try:
            lines.append("  " + instrument_line(order, cfg))
        except TicketError:
            pass
    if paper:
        lines.append("  Dry run: Angel One has no paper account, so nothing will be sent. After your yes, the")
        lines.append("  fill is recorded by hand (ticket.py result --filled-qty / --filled-price).")
    elif broker == "angel" and calls:
        entry, legs = calls
        lines.append("  angel_exec.py will call SmartConnect.placeOrderFullResponse with exactly:")
        lines += _json_lines(entry)
        if legs:
            lines.append("  Angel One has no bracket order here. Once the entry has FILLED, two separate orders are")
            lines.append("  placed (placeOrderFullResponse again), after their own approval:")
            for name, leg in legs:
                lines.append("  %s:" % name)
                lines += _json_lines(leg)
            lines.append("  These two do NOT cancel each other. When one fills, you must cancel the other")
            lines.append("  (angel_exec.py cancel), or it can open a position you did not want. MIS orders end at the")
            lines.append("  broker's auto square-off, about 15:20 IST.")
    elif not paper:
        lines.append("  Place this one yourself in %s; this tool only records your yes and the result." % BROKERS[broker])
    if ready:
        lines.append("  Reply \"yes\" to place this one order%s, or \"no\" to skip it."
                     % (" and its stop-loss and target" if is_bracket(order) else ""))
        if not paper and broker == "angel":
            lines.append("  Claude's own permission card for running angel_exec.py then asks again: Allow once")
            lines.append("  sends it, Deny stops it.")
    return "\n".join(lines), ready


def ticket_json(order, idx, cfg, risk, state, today):
    ready, label, rv = status_of(order, risk, state, today)
    loss, stop = max_loss(order)
    entry, legs, err, inst = None, [], None, None
    try:
        entry, legs = _calls_block(order, cfg)
        inst = resolve(order, cfg)
        inst["lots"] = _qty(order, inst) // inst["lotsize"]
    except TicketError as e:
        ready, label, err = False, "NOT READY: cannot build the broker call (%s)" % e, str(e)
    return {"index": idx, "ready": ready, "status": label, "plain": plain(order),
            "fingerprint": fingerprint(order), "paper": bool(cfg.get("paper", True)),
            "broker": broker_of(cfg), "tool": "angel.placeOrderFullResponse", "tool_input": entry,
            "after_fill": [{"name": n, "tool": "angel.placeOrderFullResponse", "tool_input": c} for n, c in legs],
            "instrument": inst, "error": err, "why": order.get("why", ""),
            "bracket": is_bracket(order), "max_loss": loss, "stop": stop}


# ---------------------------------------------------------------- fills -> portfolio

def apply_fill(portfolio_path, cfg, symbol, side, qty, price, date):
    """Record a filled order in trader/portfolio.json: cash and shares, with a
    cost-basis lot per buy (oldest lots are relieved first on a sell)."""
    pf = read_json(portfolio_path, "portfolio", required=False)
    if pf is None:
        budget = cfg.get("budget")
        if not budget:
            raise TicketError("no %s yet and no budget in the config to start it from" % portfolio_path)
        pf = {"cash": float(budget), "positions": []}
    symbol = symbol.upper()
    qty, price = float(qty), float(price)
    if qty <= 0 or price <= 0:
        raise TicketError("a fill needs a positive qty and price")
    cost = round(qty * price, 2)
    pos = None
    for p in pf.setdefault("positions", []):
        if str(p.get("ticker", "")).upper() == symbol:
            pos = p
    if side == "buy":
        if pos is None:
            pos = {"ticker": symbol, "shares": 0.0, "lots": []}
            pf["positions"].append(pos)
        lots = pos.setdefault("lots", [])
        lots.append({"id": "%s-%d" % (symbol, len(lots) + 1), "date": date, "shares": qty, "cost": cost})
        pos["shares"] = round(float(pos.get("shares", 0)) + qty, 6)
        pf["cash"] = round(float(pf.get("cash", 0)) - cost, 2)
    else:
        if pos is None or float(pos.get("shares", 0)) + 1e-9 < qty:
            raise TicketError("cannot record selling %s %s: the portfolio holds %s"
                              % (_str_num(qty), symbol, pos.get("shares", 0) if pos else 0))
        left = qty
        for lot in sorted(pos.get("lots", []), key=lambda l: l.get("date", "")):
            if left <= 1e-9:
                break
            take = min(left, float(lot["shares"]))
            per = float(lot["cost"]) / float(lot["shares"]) if float(lot["shares"]) else 0
            lot["cost"] = round(float(lot["cost"]) - per * take, 2)
            lot["shares"] = round(float(lot["shares"]) - take, 6)
            left -= take
        pos["lots"] = [l for l in pos.get("lots", []) if float(l["shares"]) > 1e-9]
        pos["shares"] = round(float(pos["shares"]) - qty, 6)
        if pos["shares"] <= 1e-9:
            pf["positions"].remove(pos)
        pf["cash"] = round(float(pf.get("cash", 0)) + cost, 2)
    write_json(portfolio_path, pf)
    return pf


def log_fill(state_path, now, today, symbol, side, qty, price):
    """A fill in the log, so trader-risk can count day trades (a buy and a sell the same day)."""
    state = load_state(state_path)
    state.setdefault("orders", []).append({
        "at": ist_iso(now), "date": today, "status": "filled", "symbol": symbol.upper(), "side": side,
        "qty": _str_num(float(qty)), "price": float(price),
        "plain": "%s %s %s at %s" % (side.upper(), _str_num(float(qty)), symbol.upper(), _p(price))})
    write_json(state_path, state)


# ---------------------------------------------------------------- commands

def _clock(a):
    now = parse_now(getattr(a, "now", None))
    today = getattr(a, "today", None) or to_ist(now).date().isoformat()
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", today):
        raise TicketError("--today wants a date like 2026-11-02")
    return now, today


def _load(a):
    doc = read_json(a.orders, "orders file (run trader-budget, or ticket.py flatten, first)")
    orders = doc.get("orders", doc) if isinstance(doc, dict) else doc
    if not isinstance(orders, list) or not orders:
        raise TicketError("no orders in %s" % a.orders)
    cfg = read_json(a.config, "config", required=False) or {}
    risk = read_json(a.risk, "risk check", required=False)
    state = load_state(a.state)
    now, today = _clock(a)
    return orders, cfg, risk, state, today, now


def _pick(orders, index):
    if index is None:
        raise TicketError("say which order: --index N")
    if not 1 <= index <= len(orders):
        raise TicketError("there is no order %d (there are %d)" % (index, len(orders)))
    return orders[index - 1]


def cmd_show(a):
    orders, cfg, risk, state, today, now = _load(a)
    picks = [(a.index, _pick(orders, a.index))] if a.index else list(enumerate(orders, 1))
    if a.json:
        out = [ticket_json(o, i, cfg, risk, state, today) for i, o in picks]
        print(json.dumps(out[0] if a.index else out, indent=2))
        return 0 if any(t["ready"] for t in out) else 1
    blocks, any_ready = [], False
    for i, o in picks:
        text, ready = render(o, i, len(orders), cfg, risk, state, today)
        blocks.append(text)
        any_ready = any_ready or ready
    print("\n\n".join(blocks))
    print("\nOne order at a time: a yes covers one ticket, never the batch. Education and tooling, "
          "not financial advice.")
    return 0 if any_ready else 1


def cmd_approve(a):
    orders, cfg, risk, state, today, now = _load(a)
    order = _pick(orders, a.index)
    ready, label, rv = status_of(order, risk, state, today)
    if not ready:
        raise TicketError("order %d is not ready: %s" % (a.index, label))
    ok, why = parse_yes(a.reply, order, [o.get("symbol", "") for o in orders])
    if not ok:
        print("Not recorded: %s. Ask the user again with the ticket for order %d." % (why, a.index))
        return 1
    loss, stop = max_loss(order)
    rec = {"at": ist_iso(now), "date": today, "index": a.index, "fingerprint": fingerprint(order),
           "symbol": str(order.get("symbol", "")).upper(), "side": order.get("side"),
           "qty": order.get("qty"), "kind": kind_of(order, rv), "max_loss": loss, "stop": stop,
           "plain": plain(order), "status": "approved", "reply": a.reply,
           "paper": bool(cfg.get("paper", True)), "broker": broker_of(cfg)}
    state.setdefault("orders", []).append(rec)
    write_json(a.state, state)
    print("Recorded your yes for order %d: %s." % (a.index, plain(order)))
    if cfg.get("paper", True):
        print("Dry run: nothing is sent. Record the simulated fill with ticket.py result --index %d "
              "--status placed --filled-qty Q --filled-price P." % a.index)
    elif broker_of(cfg) == "angel":
        try:
            entry, legs = _calls_block(order, cfg)
        except TicketError as e:
            raise TicketError("cannot build the Angel One call: %s" % e)
        fp = fingerprint(order)
        exe = os.path.join(os.path.dirname(os.path.abspath(__file__)), "angel_exec.py")
        print("Now send it. SmartConnect.placeOrderFullResponse will get exactly:")
        print(json.dumps(entry, indent=2))
        print("Run (Claude's permission card shows Allow once / Deny):")
        print("  python3 %s place --index %d --yes-order %s --live" % (exe, a.index, fp))
        print("It records the order as sent. Then: ticket.py result --index %d --status placed|denied|failed "
              "--filled-qty Q --filled-price P" % a.index)
        if legs:
            print("After the entry FILLS, place the stop-loss and the target (two separate orders):")
            print("  python3 %s protect --index %d --yes-order %s --live" % (exe, a.index, fp))
            print("They do NOT cancel each other: when one fills, cancel the other with angel_exec.py cancel.")
    else:
        print("Place it yourself in %s; then: ticket.py result --index %d --status placed|denied|failed"
              % (BROKERS[broker_of(cfg)], a.index))
    return 0


def cmd_angel(a):
    """Print the SmartApi call for an approved ticket. Never executes it."""
    orders, cfg, risk, state, today, now = _load(a)
    order = _pick(orders, a.index)
    if broker_of(cfg) != "angel":
        raise TicketError("the config broker is %r, not angel; this ticket is placed by hand" % broker_of(cfg))
    fp = fingerprint(order)
    rec = latest(state, fp, today)
    ok = ("approved",) if a.step == "place" else ("sent", "placed")
    if not rec or rec.get("status") not in ok:
        raise TicketError("order %d is not %s yet (ticket.py approve first%s)"
                          % (a.index, "approved" if a.step == "place" else "placed",
                             "; and angel_exec.py place before protect" if a.step == "protect" else ""))
    if a.step == "place":
        print(angel_snippet(tool_input(order, cfg)))
    else:
        legs = leg_inputs(order, cfg)
        if not legs:
            raise TicketError("order %d is not a bracket: there is nothing to protect" % a.index)
        for name, kwargs in legs:
            print(angel_snippet(kwargs, note=name))
            print()
    print("# Printed only. angel_exec.py %s --index %d --yes-order %s --live is the script that sends it."
          % (a.step, a.index, fp))
    return 0


def cmd_decline(a):
    orders, cfg, risk, state, today, now = _load(a)
    order = _pick(orders, a.index)
    rec = {"at": ist_iso(now), "date": today, "index": a.index, "fingerprint": fingerprint(order),
           "symbol": str(order.get("symbol", "")).upper(), "side": order.get("side"),
           "plain": plain(order), "status": "declined", "reply": a.reply or "no"}
    state.setdefault("orders", []).append(rec)
    write_json(a.state, state)
    print("Recorded: you said no to order %d (%s). Nothing was sent." % (a.index, plain(order)))
    return 0


def cmd_result(a):
    orders, cfg, risk, state, today, now = _load(a)
    order = _pick(orders, a.index)
    fp = fingerprint(order)
    rec = latest(state, fp, today)
    if not rec or rec.get("status") not in ("approved", "sent"):
        raise TicketError("order %d has no yes recorded today; a result can only follow an approval" % a.index)
    new = {"at": ist_iso(now), "date": today, "index": a.index, "fingerprint": fp, "symbol": rec["symbol"],
           "side": rec["side"], "plain": rec["plain"], "status": a.status}
    for k in ("qty", "kind", "max_loss", "stop"):
        if rec.get(k) is not None:
            new[k] = rec[k]
    if a.broker_id:
        new["broker_order_id"] = a.broker_id
    elif rec.get("broker_order_id"):
        new["broker_order_id"] = rec["broker_order_id"]
    if a.note:
        new["note"] = a.note
    state["orders"].append(new)
    write_json(a.state, state)
    print("Recorded order %d as %s." % (a.index, a.status))
    if a.status == "placed" and a.filled_qty and a.filled_price:
        apply_fill(a.portfolio, cfg, rec["symbol"], rec["side"], a.filled_qty, a.filled_price, today)
        log_fill(a.state, now, today, rec["symbol"], rec["side"], a.filled_qty, a.filled_price)
        print("Added the fill to %s." % a.portfolio)
    elif a.status == "placed":
        print("When it fills, record it: ticket.py fill --symbol %s --side %s --qty Q --price P"
              % (rec["symbol"], rec["side"]))
    if a.status == "placed" and rec.get("kind") == "entry" and is_bracket(order):
        print("Once the entry has filled, place the stop-loss and the target from the ticket with")
        print("angel_exec.py protect. They do not cancel each other: when one fills, cancel the other with")
        print("angel_exec.py cancel, and record the sell with ticket.py fill.")
    return 0


def cmd_fill(a):
    cfg = read_json(a.config, "config", required=False) or {}
    now = parse_now(a.now)
    date = a.date or to_ist(now).date().isoformat()
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", date):
        raise TicketError("--date wants a date like 2026-11-02")
    pf = apply_fill(a.portfolio, cfg, a.symbol, a.side, a.qty, a.price, date)
    log_fill(a.state, now, date, a.symbol, a.side, a.qty, a.price)
    print("Recorded %s %s %s at %s on %s in %s. Cash now %s." % (a.side, a.qty, a.symbol.upper(),
                                                                _money(a.price), date, a.portfolio,
                                                                _money(pf["cash"])))
    return 0


def cmd_flatten(a):
    cfg = read_json(a.config, "config", required=False) or {}
    sym = a.symbol.strip().upper()
    now, today = _clock(a)
    source = "the broker, SmartConnect.position()"
    if a.qty is not None:
        qty = _f(a.qty)
        if qty is None or qty <= 0:
            raise TicketError("--qty wants the number of shares you hold, like --qty 117")
    else:
        pf = read_json(a.portfolio, "portfolio", required=False) or {}
        qty = sum(_f(p.get("shares", p.get("qty"))) or 0 for p in pf.get("positions", [])
                  if str(p.get("ticker") or p.get("symbol") or "").upper() == sym)
        source = a.portfolio
        if qty <= 1e-9:
            raise TicketError("nothing to flatten: no %s shares in %s. Check the broker (angel_exec.py positions, "
                              "%s) and pass --qty if you do hold some" % (sym, a.portfolio, sym))
    plan = read_json(a.plan, "plan", required=False) or {}
    flat_by = (plan.get("flat_by") if str(plan.get("symbol", "")).upper() == sym else None) \
        or cfg.get("flat_by") or "15:15"
    order = {"symbol": sym, "side": "sell", "qty": _str_num(qty), "type": "market", "time_in_force": "day",
             "why": "flat by %s IST: closes the %s day trade before the broker auto square-off (qty from %s)"
             % (flat_by, sym, source)}
    old = read_json(a.orders, "orders", required=False)
    replaced = len(old.get("orders", [])) if isinstance(old, dict) else 0
    doc = {"created_by": "trader-broker", "created_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "status": "proposed",
           "paper": bool(cfg.get("paper", True)),
           "note": "Flatten ticket. Nothing is placed until trader-risk passes it and you say yes in the chat.",
           "source": "ticket.py flatten %s on %s" % (sym, today), "orders": [order]}
    write_json(a.orders, doc)
    print("Flatten %s: %s (flat by %s IST)." % (sym, plain(order), flat_by))
    print("Wrote it to %s%s." % (a.orders, (" (it replaced %d earlier proposal%s)"
                                             % (replaced, "" if replaced == 1 else "s")) if replaced else ""))
    if a.qty is None:
        print("The qty comes from %s. Check it against angel_exec.py positions (%s) before you say yes." % (source, sym))
    print("Next:")
    print("  1. trader-risk: check.py. A sell that only closes what you hold is never blocked by the daily")
    print("     limits or the entry window.")
    print("  2. ticket.py show, then the user's yes for this one order.")
    print("  3. If the stop-loss and target orders are still open at the broker, cancel them first:")
    print("     angel_exec.py orders (read only) lists their order ids, then angel_exec.py cancel --order-id ID")
    print("     --variety STOPLOSS|NORMAL --live (Needs approval). Left open, one of them can still fill and")
    print("     leave you with a position you did not want. Then send the ticket with angel_exec.py place.")
    print("  MIS positions are squared off by the broker around 15:20 IST, with extra charges: flatten")
    print("  yourself before that.")
    return 0


def cmd_log(a):
    state = load_state(a.state)
    now, today = _clock(a)
    rows = [r for r in state.get("orders", []) if a.all or rec_day(r) == today]
    if not rows:
        print("No decisions recorded%s." % ("" if a.all else " today"))
        return 1
    for r in rows:
        extra = (" id " + r["broker_order_id"]) if r.get("broker_order_id") else ""
        reply = (' reply "%s"' % r["reply"]) if r.get("reply") and r["status"] in ("approved", "declined") else ""
        loss = (" max loss %s" % _money(r["max_loss"])) if r.get("max_loss") is not None and r["status"] == "placed" else ""
        idx = ("#%s" % r["index"]) if r.get("index") is not None else "  "
        print("%s  %s %-9s %s%s%s%s" % (r.get("at"), idx, r.get("status"), r.get("plain"), reply, loss, extra))
    placed = sum(1 for r in rows if r.get("status") == "placed")
    print("%d placed%s." % (placed, "" if a.all else " today"))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Order tickets and your yes (trader-broker). Never places orders.")
    sub = ap.add_subparsers(dest="cmd")

    def clock(p):
        p.add_argument("--now", help="pretend it is this IST time, e.g. \"2026-11-02 10:15\"")
        p.add_argument("--today", help="YYYY-MM-DD (default: today in India)")

    def common(p):
        p.add_argument("--orders", default="trader/orders.json")
        p.add_argument("--config", default="trader/config.json")
        p.add_argument("--risk", default="trader/state/risk.json")
        p.add_argument("--state", default="trader/state/broker.json")
        clock(p)

    p = sub.add_parser("show", help="render the tickets")
    common(p)
    p.add_argument("--index", type=int)
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("approve", help="record the user's explicit yes for one order")
    common(p)
    p.add_argument("--index", type=int, required=True)
    p.add_argument("--reply", required=True, help="the user's reply, word for word")
    p = sub.add_parser("decline", help="record a no")
    common(p)
    p.add_argument("--index", type=int, required=True)
    p.add_argument("--reply")
    p = sub.add_parser("angel", help="print the SmartApi call for an approved ticket (never runs it)")
    common(p)
    p.add_argument("--index", type=int, required=True)
    p.add_argument("--step", choices=["place", "protect"], default="place")
    p = sub.add_parser("result", help="record what happened after the order was sent")
    common(p)
    p.add_argument("--index", type=int, required=True)
    p.add_argument("--status", required=True, choices=["placed", "denied", "failed"])
    p.add_argument("--broker-id")
    p.add_argument("--note")
    p.add_argument("--filled-qty")
    p.add_argument("--filled-price")
    p.add_argument("--portfolio", default="trader/portfolio.json")
    p = sub.add_parser("fill", help="record a fill in trader/portfolio.json")
    p.add_argument("--symbol", required=True)
    p.add_argument("--side", required=True, choices=["buy", "sell"])
    p.add_argument("--qty", required=True)
    p.add_argument("--price", required=True)
    p.add_argument("--date", help="YYYY-MM-DD (default: today in India)")
    p.add_argument("--now")
    p.add_argument("--portfolio", default="trader/portfolio.json")
    p.add_argument("--config", default="trader/config.json")
    p.add_argument("--state", default="trader/state/broker.json")
    p = sub.add_parser("flatten", help="a sell ticket that closes a symbol's position by flat_by")
    p.add_argument("--symbol", required=True)
    p.add_argument("--qty", help="shares you hold, from angel_exec.py positions (default: trader/portfolio.json)")
    p.add_argument("--orders", default="trader/orders.json", help="where the ticket is written")
    p.add_argument("--portfolio", default="trader/portfolio.json")
    p.add_argument("--plan", default="trader/plan.json")
    p.add_argument("--config", default="trader/config.json")
    clock(p)
    p = sub.add_parser("log", help="today's decisions")
    p.add_argument("--state", default="trader/state/broker.json")
    clock(p)
    p.add_argument("--all", action="store_true")
    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 1
    try:
        return {"show": cmd_show, "approve": cmd_approve, "decline": cmd_decline, "result": cmd_result,
                "fill": cmd_fill, "flatten": cmd_flatten, "log": cmd_log, "angel": cmd_angel}[a.cmd](a)
    except TicketError as e:
        print("ticket.py: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
