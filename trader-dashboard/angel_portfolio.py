#!/usr/bin/env python3
"""Read-only Angel One portfolio for trader-dashboard.

    export ANGEL_API_KEY=...  ANGEL_CLIENT_CODE=...  ANGEL_PIN=...  ANGEL_TOTP_SECRET=...
    python3 -m pip install smartapi-python pyotp logzero websocket-client
    python3 trader-dashboard/angel_portfolio.py           # fetch -> trader/portfolio.json
    python3 trader-dashboard/angel_portfolio.py --import-sip my-sips.csv   # SIP statement -> portfolio.json

It only reads. The SmartAPI SDK calls it makes are generateSession (login), holding, position,
rmsLimit (funds and margin) and ltpData (only for a row that came back with no last price). It
has no order calls at all (a test checks that this file never names one). The login values come
from environment variables only; the JWT, refresh and feed tokens stay inside the SDK object for
the run and are never read out, printed or written.

Facts checked in the SDK source (https://github.com/angel-one/smartapi-python, SmartApi/smartConnect.py,
read 2026-11-03): SmartConnect(api_key), generateSession(clientCode, password, totp), holding(),
position(), rmsLimit(), ltpData(exchange, tradingsymbol, symboltoken). The SDK has no mutual fund
or SIP call, so SIPs are not here; a SIP statement you export can be loaded with --import-sip and is
shown as "imported, not live".

NOT checked: the field names inside the responses. The SDK just returns the server's JSON and
Angel's own reference pages could not be read from here. The parser therefore accepts several
spellings per field (tradingsymbol, averageprice, ltp, netqty, availablecash, utiliseddebits and
friends) and leaves a value empty rather than guess. Check one holding, one position and the funds
against the Angel One app the first time you use it.

Rate limits seen in a third-party write-up of Angel's docs (unverified): holdings and positions
1 request a second, funds 2 a second. The fetch waits a little more than a second between them.
"""

import argparse
import csv
import datetime
import json
import os
import re
import sys
import time

ENV_KEY = "ANGEL_API_KEY"
ENV_CLIENT = "ANGEL_CLIENT_CODE"
ENV_PIN = "ANGEL_PIN"
ENV_TOTP = "ANGEL_TOTP_SECRET"
ENV_ALL = (ENV_KEY, ENV_CLIENT, ENV_PIN, ENV_TOTP)
LTP_LOOKUP_LIMIT = 30   # ltpData calls for rows that arrived without a price
PACE = 1.1              # seconds between holding / position / funds calls
LTP_PACE = 0.25
IST = datetime.timedelta(hours=5, minutes=30)
SIP_LABEL = "imported, not live"
NO_SIP_NOTE = ("Mutual funds and SIPs are not available from the Angel One SmartAPI (the SDK has no such call). "
               "Export your SIP statement from the Angel One app as CSV and run: "
               "python3 trader-dashboard/angel_portfolio.py --import-sip FILE.csv")
INSTALL_HINT = "python3 -m pip install smartapi-python pyotp logzero websocket-client"
FNO_EXCHANGES = ("NFO", "BFO", "MCX", "CDS", "NCDEX")


class PortfolioError(Exception):
    pass


# ---------------------------------------------------------------- small helpers

def f(x):
    """A finite float or None. Angel sends many numbers as strings."""
    try:
        v = float(str(x).replace(",", "").replace("Rs", "").replace("₹", "").strip())
    except (TypeError, ValueError):
        return None
    return v if v == v and abs(v) != float("inf") else None


def r2(x):
    return None if x is None else round(x, 2)


def now_ist_text(utc=None):
    utc = utc or datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    return (utc + IST).strftime("%Y-%m-%d %H:%M:%S") + " IST"


def secrets_in(environ):
    return [environ.get(k) for k in ENV_ALL if environ.get(k)]


def scrub(text, environ):
    """Never let the key, client code, PIN or TOTP secret reach a message, even by accident."""
    text = str(text)
    for s in sorted(secrets_in(environ), key=len, reverse=True):
        text = text.replace(s, "***")
    return text


def env_ready(environ=None):
    """True when all four login variables are set (values are never read out)."""
    environ = os.environ if environ is None else environ
    return all(environ.get(k) for k in ENV_ALL)


def pick(row, *names):
    """The first present value among several spellings of a field, matched without regard to case."""
    low = dict((str(k).lower(), v) for k, v in row.items())
    for n in names:
        v = low.get(n.lower())
        if v is not None and v != "":
            return v
    return None


def data_rows(resp, *keys):
    """Angel answers {"status": .., "data": [...]}; some endpoints nest the list one level down."""
    d = resp.get("data") if isinstance(resp, dict) else resp
    if isinstance(d, dict):
        for k in keys:
            if isinstance(d.get(k), list):
                d = d[k]
                break
    return [x for x in d if isinstance(x, dict)] if isinstance(d, list) else []


def check_ok(resp, what):
    """SmartAPI reports failures as {"status": false, "message": ...} instead of raising."""
    if isinstance(resp, dict) and resp.get("status") is False:
        raise PortfolioError("%s: %s" % (what, resp.get("message") or resp.get("errorcode") or "the API said no"))
    return resp


def display_symbol(ts):
    """RELIANCE-EQ -> RELIANCE (the cash segment suffix); option and future names are left alone."""
    ts = str(ts or "").strip()
    return re.sub(r"-(EQ|BE|SM|ST|BL|IL|GB)$", "", ts)


def is_fno(row):
    exch = str(pick(row, "exchange", "exch_seg") or "").upper()
    inst = str(pick(row, "instrumenttype") or "").upper()
    if exch in FNO_EXCHANGES or inst.startswith(("OPT", "FUT")):
        return True
    return bool(re.search(r"(CE|PE|FUT)$", str(pick(row, "tradingsymbol") or "").upper()) and re.search(r"\d", str(pick(row, "tradingsymbol") or "")))


# ---------------------------------------------------------------- connect and fetch

def connect(environ=None, importer=None):
    """A logged-in SmartConnect object, plus the exchanges and products the account has."""
    environ = os.environ if environ is None else environ
    if not env_ready(environ):
        raise PortfolioError("set %s in your environment first" % ", ".join(ENV_ALL))
    try:
        sdk = importer("SmartApi") if importer else __import__("SmartApi")
        pyotp = importer("pyotp") if importer else __import__("pyotp")
    except ImportError as e:
        raise PortfolioError("a package is missing (%s): %s" % (e, INSTALL_HINT))
    try:
        client = sdk.SmartConnect(environ[ENV_KEY])
        session = client.generateSession(environ[ENV_CLIENT], environ[ENV_PIN], pyotp.TOTP(environ[ENV_TOTP]).now())
        if not isinstance(session, dict) or session.get("status") is not True:
            msg = session.get("message") if isinstance(session, dict) else None
            raise PortfolioError("Angel One login failed: %s" % scrub(msg or "no reason given", environ))
        prof = session.get("data") if isinstance(session.get("data"), dict) else {}
        # keep only the two harmless lists; the tokens in this dict are never copied anywhere
        info = {"exchanges": [str(x) for x in (prof.get("exchanges") or []) if isinstance(x, str)],
                "products": [str(x) for x in (prof.get("products") or []) if isinstance(x, str)]}
        del session, prof
        client.login_info = info
        return client
    except PortfolioError:
        raise
    except Exception as e:
        raise PortfolioError("Angel One login failed: %s" % scrub(e, environ))


def margin_view(resp):
    """Funds and margin from rmsLimit. Only fields that came back are filled."""
    d = resp.get("data") if isinstance(resp, dict) and isinstance(resp.get("data"), dict) else {}
    if not d:
        return None

    def g(*names):
        return r2(f(pick(d, *names)))
    out = {"clear_cash": g("availablecash"), "net_margin_used": g("utiliseddebits"),
           "collateral_available": g("collateral"), "net": g("net"),
           "intraday_payin": g("availableintradaypayin"), "limit_margin": g("availablelimitmargin"),
           "m2m_unrealised": g("m2munrealized", "m2munrealised"), "m2m_realised": g("m2mrealized", "m2mrealised")}
    out["fno"] = dict((k, v) for k, v in (("span_margin_used", g("utilisedspan")),
                                          ("exposure_margin_used", g("utilisedexposure")),
                                          ("option_premium_used", g("utilisedoptionpremium"))) if v is not None)
    out["equity"] = dict((k, v) for k, v in (("holding_sales_used", g("utilisedholdingsales")),
                                             ("payout_used", g("utilisedpayout")),
                                             ("turnover_used", g("utilisedturnover"))) if v is not None)
    return out


def holding_rows(rows, prices):
    out = []
    for h in rows:
        ts = pick(h, "tradingsymbol")
        qty = f(pick(h, "quantity", "totalquantity", "holdingquantity"))
        if not ts or qty is None:
            continue
        exch = str(pick(h, "exchange") or "NSE")
        avg = f(pick(h, "averageprice", "avgprice"))
        ltp = f(pick(h, "ltp"))
        if ltp is None or ltp <= 0:
            ltp = prices.get((exch, str(ts)))
        close = f(pick(h, "close"))
        invested = qty * avg if avg is not None else None
        value = qty * ltp if ltp else None
        pnl = value - invested if value is not None and invested is not None else None
        day = (ltp - close) * qty if ltp and close and close > 0 else None
        out.append({"symbol": display_symbol(ts), "tradingsymbol": str(ts), "exchange": exch, "isin": pick(h, "isin"),
                    "symboltoken": pick(h, "symboltoken"), "quantity": qty, "average_price": r2(avg),
                    "ltp": r2(ltp) if ltp else None, "invested": r2(invested), "current_value": r2(value),
                    "pnl": r2(pnl), "pnl_pct": r2(100.0 * pnl / invested) if pnl is not None and invested else None,
                    "day_change": r2(day)})
    return out


def position_rows(rows, prices):
    out = []
    for p in rows:
        ts = pick(p, "tradingsymbol")
        if not ts:
            continue
        exch = str(pick(p, "exchange") or "NSE")
        qty = f(pick(p, "netqty", "quantity"))
        net = f(pick(p, "avgnetprice", "netprice", "averageprice"))
        if net is None and qty:
            net = f(pick(p, "buyavgprice" if qty > 0 else "sellavgprice"))
        ltp = f(pick(p, "ltp"))
        if ltp is None or ltp <= 0:
            ltp = prices.get((exch, str(ts)))
        realised = f(pick(p, "realisedprofitandloss", "realised", "realisedpnl"))
        unreal = f(pick(p, "unrealisedprofitandloss", "unrealised", "unrealisedpnl"))
        if unreal is None and ltp and net is not None and qty:
            unreal = (ltp - net) * qty
        out.append({"symbol": display_symbol(ts), "tradingsymbol": str(ts), "segment": "FNO" if is_fno(p) else "CASH",
                    "exchange": exch, "product": pick(p, "producttype", "product"), "symboltoken": pick(p, "symboltoken"),
                    "quantity": qty, "net_price": r2(net), "ltp": r2(ltp) if ltp else None,
                    "realised_pnl": r2(realised), "unrealised_pnl": r2(unreal), "open": bool(qty)})
    return out


def build_document(holdings_resp, position_resp, margin_resp, profile, prices, errors=None, utc=None):
    """Pure: the API responses in, the trader/portfolio.json document out."""
    errors = dict(errors or {})
    for k in ("holdings", "positions", "margin", "prices", "profile"):
        errors.setdefault(k, [])
    hold = holding_rows(data_rows(holdings_resp, "holdings"), prices)
    allpos = position_rows(data_rows(position_resp, "net", "positions"), prices)
    fno = [p for p in allpos if p["segment"] == "FNO"]
    cash = [p for p in allpos if p["segment"] == "CASH"]
    priced = [h for h in hold if h["current_value"] is not None]
    inv_all = sum(h["invested"] or 0.0 for h in hold)
    inv_priced = sum(h["invested"] or 0.0 for h in priced)
    value = sum(h["current_value"] for h in priced)
    pnl = value - inv_priced
    dayrows = [h for h in hold if h["day_change"] is not None]
    notes = ["P&L is worked out here from the last price: (last - average) x quantity. Angel's own P&L fields are not used.",
             "F&O unrealised P&L is Angel's own field when it sends one, else (last - net price) x net quantity."]
    if hold and len(priced) < len(hold):
        notes.append("%d of %d holdings have no last price, so they are left out of the current value and P&L."
                     % (len(hold) - len(priced), len(hold)))
    if hold and not dayrows:
        notes.append("Day change is not available: no previous close came back with the holdings.")
    elif hold and len(dayrows) < len(hold):
        notes.append("Day change covers %d of %d holdings (the rest came back without a previous close)."
                     % (len(dayrows), len(hold)))
    return {
        "created_by": "trader-dashboard/angel_portfolio",
        "source": "angel-one", "read_only": True,
        "fetched_at": now_ist_text(utc),
        "summary": {"holdings_count": len(hold), "priced_holdings": len(priced), "invested": r2(inv_all),
                    "current_value": r2(value) if priced else None, "pnl": r2(pnl) if priced else None,
                    "pnl_pct": r2(100.0 * pnl / inv_priced) if priced and inv_priced else None,
                    "day_change": r2(sum(h["day_change"] for h in dayrows)) if dayrows else None,
                    "fno_realised_pnl": r2(sum(p["realised_pnl"] or 0.0 for p in fno)),
                    "fno_unrealised_pnl": r2(sum(p["unrealised_pnl"] or 0.0 for p in fno
                                                 if p["unrealised_pnl"] is not None)),
                    "open_fno_positions": sum(1 for p in fno if p["open"])},
        "holdings": hold,
        "positions": {"cash": cash, "fno": fno},
        "margin": margin_view(margin_resp),
        "profile": {"exchanges": profile.get("exchanges", []), "products": profile.get("products", [])}
        if isinstance(profile, dict) and profile else None,
        "sip": None, "sip_note": NO_SIP_NOTE,
        "errors": errors, "notes": notes,
    }


def fetch_document(client, environ=None, utc=None, pause=None):
    """Run every read call; one failing call is recorded under its section and does not hide the others."""
    environ = os.environ if environ is None else environ
    pause = pause or time.sleep
    errors = {"holdings": [], "positions": [], "margin": [], "prices": [], "profile": []}

    def call(section, label, fn, default):
        try:
            return check_ok(fn(), label)
        except Exception as e:
            errors[section].append("%s: %s" % (label, scrub(e, environ)))
            return default

    holdings = call("holdings", "holding", lambda: client.holding(), {})
    pause(PACE)
    positions = call("positions", "position", lambda: client.position(), {})
    pause(PACE)
    margin = call("margin", "rmsLimit", lambda: client.rmsLimit(), None)
    # a row that came back without a last price gets one ltpData lookup (needs its symboltoken)
    prices, looked = {}, 0
    rows = data_rows(holdings, "holdings") + data_rows(positions, "net", "positions")
    for r in rows:
        ltp = f(pick(r, "ltp"))
        exch, ts, tok = pick(r, "exchange"), pick(r, "tradingsymbol"), pick(r, "symboltoken")
        if (ltp and ltp > 0) or not (exch and ts and tok) or (str(exch), str(ts)) in prices:
            continue
        if f(pick(r, "netqty", "quantity")) == 0:
            continue
        if looked >= LTP_LOOKUP_LIMIT:
            errors["prices"].append("more than %d rows had no price; the rest are left unpriced" % LTP_LOOKUP_LIMIT)
            break
        looked += 1
        pause(LTP_PACE)
        try:
            resp = check_ok(client.ltpData(str(exch), str(ts), str(tok)), "ltpData")
            d = resp.get("data") if isinstance(resp, dict) else None
            v = f(d.get("ltp")) if isinstance(d, dict) else None
            if v:
                prices[(str(exch), str(ts))] = v
        except Exception as e:
            errors["prices"].append("ltpData %s: %s" % (ts, scrub(e, environ)))
    return build_document(holdings, positions, margin, getattr(client, "login_info", None), prices, errors, utc)


# ---------------------------------------------------------------- SIP statement import

SIP_ALIASES = {
    "scheme": ("scheme", "scheme name", "fund", "fund name", "name", "mutual fund", "instrument"),
    "invested": ("invested", "invested amount", "invested value", "amount invested", "investment", "total invested",
                 "cost", "cost value"),
    "current_value": ("current", "current value", "current amount", "market value", "present value", "value"),
    "sip_amount": ("sip", "sip amount", "installment", "instalment", "monthly sip", "monthly amount", "amount"),
    "frequency": ("frequency", "freq", "sip frequency", "period"),
    "units": ("units", "quantity"),
}
PER_MONTH = {"daily": 30.0, "weekly": 52.0 / 12, "fortnightly": 2.0, "monthly": 1.0, "quarterly": 1.0 / 3,
             "half yearly": 1.0 / 6, "yearly": 1.0 / 12, "annual": 1.0 / 12}


def norm_header(h):
    return re.sub(r"[^a-z0-9]+", " ", str(h or "").lower()).strip()


def sip_columns(header):
    """{field: column index}: exact header match first, then a header that contains the alias."""
    cols, taken = {}, set()
    heads = [norm_header(h) for h in header]
    for field in ("scheme", "invested", "current_value", "sip_amount", "frequency", "units"):
        for exact in (True, False):
            for i, h in enumerate(heads):
                if i in taken or not h:
                    continue
                if any((h == a) if exact else (a in h and len(a) > 3) for a in SIP_ALIASES[field]):
                    cols[field] = i
                    taken.add(i)
                    break
            if field in cols:
                break
    return cols


def parse_sip_csv(path):
    """The user's own exported statement -> {"label", "funds", "totals"}. Reads a file, never the network."""
    try:
        with open(path, encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.reader(fh))
    except OSError as e:
        raise PortfolioError("cannot read %s: %s" % (path, e))
    rows = [r for r in rows if any(c.strip() for c in r)]
    start = None
    for i, r in enumerate(rows):  # statements often start with a few title lines: find the header row
        cols = sip_columns(r)
        if "scheme" in cols and len(cols) >= 2:
            start, header_cols = i, cols
            break
    if start is None:
        raise PortfolioError("no header row with a scheme/fund name and at least one amount column found in %s"
                             % os.path.basename(path))
    funds = []
    for r in rows[start + 1:]:
        def cell(field):
            i = header_cols.get(field)
            return r[i].strip() if i is not None and i < len(r) else ""
        name = cell("scheme")
        if not name or name.lower().startswith("total"):
            continue
        funds.append({"scheme": name, "invested": r2(f(cell("invested"))), "current_value": r2(f(cell("current_value"))),
                      "sip_amount": r2(f(cell("sip_amount"))), "frequency": cell("frequency").lower() or None,
                      "units": f(cell("units"))})
    if not funds:
        raise PortfolioError("the header was found but no fund rows followed it in %s" % os.path.basename(path))
    inv = sum(x["invested"] or 0.0 for x in funds)
    cur_rows = [x for x in funds if x["current_value"] is not None]
    cur = sum(x["current_value"] for x in cur_rows)
    monthly = sum((x["sip_amount"] or 0.0) * PER_MONTH.get((x["frequency"] or "monthly"), 1.0) for x in funds)
    return {"label": SIP_LABEL, "source_file": os.path.basename(path), "imported_at": now_ist_text(), "funds": funds,
            "totals": {"invested": r2(inv), "current_value": r2(cur) if cur_rows else None,
                       "monthly_sip": r2(monthly),
                       "pnl": r2(cur - sum(x["invested"] or 0.0 for x in cur_rows)) if cur_rows else None}}


# ---------------------------------------------------------------- the file

def portfolio_path(trader_dir):
    return os.path.join(trader_dir, "portfolio.json")


def read_existing(path):
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError):
        return {}


def write_doc(path, doc):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2)
        fh.write("\n")


def fetch_to_file(trader_dir, environ=None, importer=None, client=None, pause=None):
    """Fetch and write trader/portfolio.json, keeping an imported SIP statement. client is for tests."""
    environ = os.environ if environ is None else environ
    path = portfolio_path(trader_dir)
    old = read_existing(path)
    angel = client if client is not None else connect(environ, importer)
    doc = fetch_document(angel, environ, pause=pause)
    if isinstance(old.get("sip"), dict):
        doc["sip"] = old["sip"]
    write_doc(path, doc)
    return doc


def import_sip_to_file(trader_dir, csv_path):
    path = portfolio_path(trader_dir)
    doc = read_existing(path)
    if not doc:
        doc = {"created_by": "trader-dashboard/angel_portfolio", "source": "none", "read_only": True,
               "fetched_at": None, "summary": None, "holdings": [], "positions": {"cash": [], "fno": []},
               "margin": None, "profile": None, "errors": {}, "notes": []}
    doc["sip"] = parse_sip_csv(csv_path)
    doc["sip_note"] = NO_SIP_NOTE
    write_doc(path, doc)
    return doc


def rupees(v):
    return "n/a" if v is None else "Rs %s" % format(v, ",.2f")


def summary_text(doc):
    s = doc.get("summary") or {}
    lines = ["Angel One portfolio, read-only, %s" % (doc.get("fetched_at") or "not fetched yet")]
    if s:
        lines.append("  holdings: %s (%s priced)   invested %s   current %s   P&L %s (%s%%)" % (
            s.get("holdings_count"), s.get("priced_holdings"), rupees(s.get("invested")), rupees(s.get("current_value")),
            rupees(s.get("pnl")), s.get("pnl_pct")))
        lines.append("  F&O: %s open, realised %s, unrealised %s" % (
            s.get("open_fno_positions"), rupees(s.get("fno_realised_pnl")), rupees(s.get("fno_unrealised_pnl"))))
    m = doc.get("margin") or {}
    if m:
        lines.append("  funds: available cash %s, utilised %s" % (rupees(m.get("clear_cash")), rupees(m.get("net_margin_used"))))
    sip = doc.get("sip")
    if isinstance(sip, dict):
        lines.append("  SIP (%s): %d funds, invested %s" % (sip.get("label"), len(sip.get("funds", [])),
                                                            rupees((sip.get("totals") or {}).get("invested"))))
    for sec, errs in (doc.get("errors") or {}).items():
        for e in errs:
            lines.append("  problem in %s: %s" % (sec, e))
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Read-only Angel One portfolio -> trader/portfolio.json (no orders, ever).")
    ap.add_argument("--trader-dir", default="trader", help="the trader/ folder (default ./trader)")
    ap.add_argument("--import-sip", metavar="FILE.csv", help="load a SIP / mutual fund statement you exported (no network)")
    a = ap.parse_args(argv)
    try:
        if a.import_sip:
            doc = import_sip_to_file(a.trader_dir, a.import_sip)
        else:
            doc = fetch_to_file(a.trader_dir)
    except PortfolioError as e:
        print("error: %s" % e, file=sys.stderr)
        return 1
    print(summary_text(doc))
    print("wrote %s" % portfolio_path(a.trader_dir))
    return 0


if __name__ == "__main__":
    sys.exit(main())
