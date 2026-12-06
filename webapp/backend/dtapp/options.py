"""Angel One option data (READ ONLY) and the option picker for discovery ideas.

Uses only these SmartAPI calls: generateSession (login, via trader-dashboard/angel_portfolio.connect),
getMarketData (FULL quote: bid/ask depth, open interest, volume) and optionGreek (delta, IV). There is no order
call anywhere in this file; a test checks that.

Strategy rules (yours): expiry 20 to 45 days out, ATM or one strike in the money, delta 0.5 to 0.7, tight bid-ask,
and the whole lot must fit your Rs 50,000. The spread, open-interest and volume floors are my defaults, adjustable
below. NOT checked: earnings and event dates (an IV spike before results is not detected), so look at IV yourself.

NOT verified against a live account: the field names inside Angel's answers (the SDK returns raw server JSON).
Parsers accept several spellings and fail safe: a field that cannot be read means the contract is rejected with the
reason, never guessed. Run `python -m dtapp.options probe SBIN` once to see the shape of each answer."""
import datetime
import json
import os
import re
import sys
import time

from . import legacy

DTE_MIN, DTE_MAX = 20, 45
DELTA_MIN, DELTA_MAX = 0.5, 0.7
SPREAD_MAX_PCT = 5.0        # (ask - bid) / mid, a default
MIN_OI = 500                # contracts, a default
MIN_VOLUME = 20             # contracts today, a default
QUOTE_MAX_AGE_MIN = 5       # an exchange timestamp older than this is not treated as live
PACE = 1.1                  # Angel's Market Data page: 1 request per second, up to 50 symbols per request


def failed(resp):
    """True if an Angel reply says it failed. Angel's docs show a failed reply with status as the TEXT "false"
    (not a boolean), and one reply shape uses success/errorCode, so all of these count as a failure."""
    if not isinstance(resp, dict):
        return False
    return resp.get("status") in (False, "false", "False") or resp.get("success") in (False, "false", "False")
MASTER = os.path.join(legacy.ROOT, "trader", "scripmaster.json")
CONTRACT = re.compile(r"^(?P<name>[A-Z&\-]+?)(?P<dd>\d{2})(?P<mon>[A-Z]{3})(?P<yy>\d{2})(?P<strike>\d+(?:\.\d+)?)(?P<cp>CE|PE)$")


class OptionsError(Exception):
    pass


# ------------------------------------------------------------------ small parsers

def num(x):
    try:
        v = float(str(x).replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    return v if v == v and abs(v) != float("inf") else None


def pick(row, *names):
    """First present key among spellings (case-insensitive)."""
    low = {str(k).lower(): v for k, v in row.items()} if isinstance(row, dict) else {}
    for n in names:
        if n.lower() in low and low[n.lower()] not in (None, ""):
            return low[n.lower()]
    return None


def parse_expiry(text):
    try:
        return datetime.datetime.strptime(str(text).strip().upper(), "%d%b%Y").date()
    except ValueError:
        return None


def load_chain(raw_rows, name):
    """Scrip master rows -> [{symbol, token, expiry, strike, lot, cp}] for one stock's NFO options."""
    out = []
    for r in raw_rows:
        if not isinstance(r, dict) or r.get("exch_seg") != "NFO" or r.get("instrumenttype") != "OPTSTK" \
                or str(r.get("name") or "").upper() != name.upper():
            continue
        m = CONTRACT.match(str(r.get("symbol") or "").upper())
        exp = parse_expiry(r.get("expiry"))
        strike, lot = num(r.get("strike")), num(r.get("lotsize"))
        if not m or not exp or strike is None or not lot:
            continue
        out.append({"symbol": r["symbol"].upper(), "token": str(r.get("token")), "expiry": exp,
                    "strike": strike / 100.0, "lot": int(lot), "cp": m.group("cp")})
    return out


def choose_expiry(expiries, today):
    """The first expiry 20 to 45 days away. If none, say why (never silently take a near-expiry contract)."""
    ds = sorted(set(expiries))
    for d in ds:
        if DTE_MIN <= (d - today).days <= DTE_MAX:
            return d, ""
    future = [d for d in ds if (d - today).days >= DTE_MIN]
    if future:
        return None, "the next expiry %s is %d days away, beyond %d" % (future[0], (future[0] - today).days, DTE_MAX)
    return None, "no expiry at least %d days away (nearest %s)" % (DTE_MIN, ds[-1] if ds else "none")


def candidate_contracts(chain, expiry, cp, spot):
    """ATM and one strike in the money: below spot for a CE, above for a PE."""
    rows = sorted((c for c in chain if c["expiry"] == expiry and c["cp"] == cp), key=lambda c: c["strike"])
    if not rows or not spot:
        return []
    atm = min(rows, key=lambda c: abs(c["strike"] - spot))
    i = rows.index(atm)
    itm = rows[i - 1] if cp == "CE" and i > 0 else rows[i + 1] if cp == "PE" and i + 1 < len(rows) else None
    return [atm] + ([itm] if itm else [])


# ------------------------------------------------------------------ reading Angel's answers (tolerant)

def parse_quotes(resp):
    """getMarketData FULL answer -> {token: {bid, ask, ltp, oi, volume, time}}; empty if the shape is not recognised."""
    data = resp.get("data") if isinstance(resp, dict) else None
    rows = (data.get("fetched") if isinstance(data, dict) else data) or []
    out = {}
    for r in rows if isinstance(rows, list) else []:
        tok = str(pick(r, "symbolToken", "symboltoken", "token") or "")
        depth = pick(r, "depth") or {}
        buys, sells = (depth.get("buy") or []), (depth.get("sell") or [])
        bid = num(pick(buys[0], "price")) if buys and isinstance(buys[0], dict) else None
        ask = num(pick(sells[0], "price")) if sells and isinstance(sells[0], dict) else None
        out[tok] = {"bid": bid or None, "ask": ask or None, "ltp": num(pick(r, "ltp", "lastTradedPrice")),
                    "oi": num(pick(r, "opnInterest", "openInterest", "oi")),
                    "volume": num(pick(r, "tradeVolume", "volume", "totalTradedVolume")),
                    "time": pick(r, "exchFeedTime", "exchTradeTime", "lastTradeTime")}
    return out


def parse_exch_time(text):
    """Angel's '27-Nov-2026 10:15:02' style (IST) -> aware IST datetime or None."""
    from .clock import IST
    for fmt in ("%d-%b-%Y %H:%M:%S", "%d-%b-%Y %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.datetime.strptime(str(text).strip(), fmt).replace(tzinfo=IST)
        except ValueError:
            continue
    return None


def parse_greeks(resp):
    """optionGreek answer -> {(strike, 'CE'|'PE'): {delta, iv}}."""
    rows = resp.get("data") if isinstance(resp, dict) else None
    out = {}
    for r in rows if isinstance(rows, list) else []:
        strike = num(pick(r, "strikePrice", "strike"))
        cp = str(pick(r, "optionType", "type") or "").upper()
        if strike is not None and cp in ("CE", "PE"):
            out[(strike, cp)] = {"delta": num(pick(r, "delta")), "iv": num(pick(r, "impliedVolatility", "iv"))}
    return out


# ------------------------------------------------------------------ the judgement (pure)

def judge(c, quote, greek, now, cfg=None):
    """One contract -> {verdict PASS|FAIL, reasons[], metrics}. Every missing number is a stated reason, not a guess."""
    cfg = cfg or {}
    reasons, m = [], {"symbol": c["symbol"], "strike": c["strike"], "cp": c["cp"], "expiry": c["expiry"].isoformat(),
                      "lot": c["lot"], "dte": None}
    q = quote or {}
    bid, ask = q.get("bid"), q.get("ask")
    m.update(bid=bid, ask=ask, ltp=q.get("ltp"), oi=q.get("oi"), volume=q.get("volume"))
    if not quote:
        reasons.append("no quote returned for this contract")
    elif not bid or not ask or ask < bid:
        reasons.append("no two-sided market (bid %s, ask %s)" % (bid, ask))
    else:
        spread = 100.0 * (ask - bid) / ((ask + bid) / 2.0)
        m["spread_pct"] = round(spread, 2)
        if spread > SPREAD_MAX_PCT:
            reasons.append("bid-ask spread %.1f%% is wider than %.1f%%" % (spread, SPREAD_MAX_PCT))
        m["cost"] = round(ask * c["lot"], 2)
        limit = num(cfg.get("max_order_usd")) or num(cfg.get("budget")) or 0
        if limit and m["cost"] > limit:
            reasons.append("one lot costs Rs %.0f at the ask, over your Rs %.0f order limit" % (m["cost"], limit))
        cap = num(cfg.get("max_total_capital_inr"))
        if cap and m["cost"] > cap:
            reasons.append("one lot costs Rs %.0f, over your Rs %.0f capital limit" % (m["cost"], cap))
    if q.get("oi") is None or q["oi"] < MIN_OI:
        reasons.append("open interest %s is under %d" % (q.get("oi"), MIN_OI))
    if q.get("volume") is None or q["volume"] < MIN_VOLUME:
        reasons.append("volume %s is under %d" % (q.get("volume"), MIN_VOLUME))
    d = (greek or {}).get("delta")
    m["delta"], m["iv"] = d, (greek or {}).get("iv")
    if d is None:
        reasons.append("delta unavailable from the greeks feed")
    elif not DELTA_MIN <= abs(d) <= DELTA_MAX:
        reasons.append("delta %.2f is outside %.1f to %.1f" % (abs(d), DELTA_MIN, DELTA_MAX))
    t = parse_exch_time(q.get("time")) if q.get("time") else None
    if t is None:
        reasons.append("the quote has no exchange timestamp, so its freshness cannot be verified")
        m["data_status"] = "STALE"
    else:
        age = (now - t).total_seconds() / 60.0
        m["quote_time"] = t.isoformat()
        m["data_status"] = "LIVE" if age <= QUOTE_MAX_AGE_MIN else "STALE"
        if age > QUOTE_MAX_AGE_MIN:
            reasons.append("the quote is %.0f minutes old" % age)
    m["dte"] = (c["expiry"] - now.date()).days
    return {"verdict": "FAIL" if reasons else "PASS", "reasons": reasons, "metrics": m}


def choose(results):
    """Of the judged ATM / ITM1 contracts, the PASS with the tightest spread; else None."""
    ok = [r for r in results if r["verdict"] == "PASS"]
    return min(ok, key=lambda r: r["metrics"]["spread_pct"]) if ok else None


# ------------------------------------------------------------------ the Angel client (read only)

class AngelOptions:
    def __init__(self, client, raw_master=None, master_path=MASTER, pace=PACE):
        self.client, self.pace, self._raw, self._path = client, pace, raw_master, master_path

    def master(self):
        if self._raw is None:
            if not os.path.exists(self._path):
                raise OptionsError("the scrip master %s is missing: run `python3 trader-budget/size.py --refresh`" % self._path)
            with open(self._path, encoding="utf-8") as fh:
                self._raw = json.load(fh)
        return self._raw

    def _call(self, fn, *a):
        time.sleep(self.pace)
        try:
            resp = fn(*a)
        except Exception as e:      # SDK and network errors; the message is scrubbed of anything token-like
            raise OptionsError("Angel call failed: %s" % re.sub(r"[A-Za-z0-9_\-]{24,}", "***", str(e))[:160])
        if failed(resp):
            raise OptionsError("Angel said: %s" % str(resp.get("message") or resp.get("errorcode") or resp.get("errorCode") or "no reason")[:120])
        return resp

    def quotes(self, tokens):
        return parse_quotes(self._call(self.client.getMarketData, "FULL", {"NFO": [str(t) for t in tokens]}))

    def greeks(self, name, expiry):
        return parse_greeks(self._call(self.client.optionGreek, {"name": name, "expirydate": expiry.strftime("%d%b%Y").upper()}))

    def pick_for(self, name, idea, spot, today, now, cfg=None):
        """The best option for one discovery idea ('CE' or 'PE'), judged live. Always returns a dict that says why."""
        chain = load_chain(self.master(), name)
        if not chain:
            return {"status": "no_contracts", "message": "%s has no stock options in the scrip master" % name}
        expiry, why = choose_expiry([c["expiry"] for c in chain if c["cp"] == idea], today)
        if expiry is None:
            return {"status": "no_expiry", "message": why}
        cands = candidate_contracts(chain, expiry, idea, spot)
        if not cands:
            return {"status": "no_strike", "message": "no strike near spot %.2f for %s" % (spot, expiry)}
        quotes = self.quotes([c["token"] for c in cands])
        greeks = self.greeks(name, expiry)
        results = [judge(c, quotes.get(c["token"]), greeks.get((c["strike"], c["cp"])), now, cfg) for c in cands]
        best = choose(results)
        return {"status": "ok" if best else "rejected", "expiry": expiry.isoformat(), "spot": spot, "idea": idea,
                "chosen": best["metrics"] if best else None, "judged": results,
                "message": "" if best else "no contract passed: " + "; ".join(sorted({x for r in results for x in r["reasons"]})[:4])}


def quiet_sdk_logs():
    """The SmartAPI SDK logs the WHOLE failed login request (PIN, TOTP code, API key) at error level. Silence it."""
    import logging
    try:
        import logzero
        logzero.logger.setLevel(logging.CRITICAL + 10)
        logzero.logger.disabled = True
        logzero.logger.propagate = False
    except ImportError:
        pass
    for name in ("SmartApi", "smartConnect", "logzero_default"):
        lg = logging.getLogger(name)
        lg.setLevel(logging.CRITICAL + 10)
        lg.disabled = True


def connect():
    """A logged-in read-only client via the repo's angel_portfolio.connect (credentials from the environment only)."""
    quiet_sdk_logs()
    ap = legacy.load("trader-dashboard", "angel_portfolio")
    try:
        return ap.connect()
    except ap.PortfolioError as e:
        raise OptionsError(str(e))


def configured(environ=None):
    environ = os.environ if environ is None else environ
    return all(environ.get(k) for k in ("ANGEL_API_KEY", "ANGEL_CLIENT_CODE", "ANGEL_PIN", "ANGEL_TOTP_SECRET"))


# ------------------------------------------------------------------ forward paper test (the honest way to judge)

def log_pick(store, day, symbol, score, res, now_iso):
    """Record a chosen contract once per day and symbol, at the ASK (what a buyer pays)."""
    ch = res.get("chosen")
    if not ch:
        return False
    _, n = store.x("INSERT OR IGNORE INTO option_log(day, symbol, idea, contract, entry_ask, entry_bid, delta, iv, lot, spot, score, "
                   "expiry, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (day, symbol, res["idea"], ch["symbol"], ch["ask"], ch["bid"], ch.get("delta"), ch.get("iv"), ch["lot"],
                    res["spot"], score, ch["expiry"], now_iso))
    return bool(n)


def mark_open(store, opts, day, now, today):
    """Re-price every logged contract still inside its 10-day window, at the BID (what a seller gets)."""
    rows = store.q("SELECT * FROM option_log WHERE status='open'")
    done = 0
    for r in rows:
        age = (datetime.date.fromisoformat(day) - datetime.date.fromisoformat(r["day"])).days
        if age > 14 or datetime.date.fromisoformat(r["expiry"]) < today:
            store.x("UPDATE option_log SET status='closed' WHERE id=?", (r["id"],))
            continue
        tok = next((c["token"] for c in load_chain(opts.master(), r["symbol"]) if c["symbol"] == r["contract"]), None)
        if not tok:
            continue
        q = opts.quotes([tok]).get(tok)
        if q and q.get("bid"):
            store.x("INSERT OR REPLACE INTO option_marks(log_id, day, bid, ask, ltp) VALUES(?,?,?,?,?)",
                    (r["id"], day, q["bid"], q.get("ask"), q.get("ltp")))
            done += 1
    return done


def evaluate(store):
    """Forward results so far: return on entry (ask in, latest bid out), per contract and in total. Needs weeks."""
    rows = store.q("SELECT * FROM option_log ORDER BY day")
    out, rets = [], []
    for r in rows:
        mk = store.q("SELECT * FROM option_marks WHERE log_id=? ORDER BY day", (r["id"],))
        if not mk:
            continue
        last = mk[-1]
        ret = 100.0 * (last["bid"] / r["entry_ask"] - 1) if r["entry_ask"] else None
        out.append({"contract": r["contract"], "day": r["day"], "score": r["score"], "last_mark": last["day"], "return_pct": round(ret, 1) if ret is not None else None,
                    "best_pct": round(max(100.0 * (m["bid"] / r["entry_ask"] - 1) for m in mk), 1), "marks": len(mk)})
        if ret is not None:
            rets.append(ret)
    return {"picks_logged": len(rows), "picks_marked": len(out), "avg_return_pct": round(sum(rets) / len(rets), 1) if rets else None,
            "win_rate_pct": round(100.0 * sum(1 for x in rets if x > 0) / len(rets), 1) if rets else None, "rows": out,
            "note": "Paper results: bought at the ask, valued at the bid. Fewer than ~30 picks says almost nothing."}


# ------------------------------------------------------------------ CLI

def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(prog="dtapp.options")
    ap.add_argument("cmd", choices=["check", "probe", "pick"])
    ap.add_argument("symbol", nargs="?")
    ap.add_argument("--idea", default="CE", choices=["CE", "PE"])
    ap.add_argument("--spot", type=float)
    a = ap.parse_args(argv)
    if not configured():
        print("Set ANGEL_API_KEY, ANGEL_CLIENT_CODE, ANGEL_PIN, ANGEL_TOTP_SECRET in webapp/.env (values only there, never in chat).")
        return 1
    try:
        client = connect()
        print("login OK (exchanges: %s)" % ", ".join(getattr(client, "login_info", {}).get("exchanges", [])))
        if a.cmd == "check":
            return 0
        opts = AngelOptions(client)
        today = datetime.date.today()
        if a.cmd == "probe":
            chain = load_chain(opts.master(), a.symbol)
            exp, why = choose_expiry([c["expiry"] for c in chain], today)
            print("contracts:", len(chain), "| expiry:", exp or why)
            if exp:
                c = [x for x in chain if x["expiry"] == exp][0]
                raw = client.getMarketData("FULL", {"NFO": [c["token"]]})
                row = ((raw.get("data") or {}).get("fetched") or [{}])[0] if isinstance(raw, dict) else {}
                print("getMarketData keys:", sorted(raw) if isinstance(raw, dict) else type(raw).__name__, "| item keys:", sorted(row))
                g = client.optionGreek({"name": a.symbol, "expirydate": exp.strftime("%d%b%Y").upper()})
                print("optionGreek keys:", sorted(g) if isinstance(g, dict) else type(g).__name__,
                      "| item keys:", sorted((g.get("data") or [{}])[0]) if isinstance(g, dict) else "")
            return 0
        from .clock import now_ist
        cfg = legacy.size().load_config("trader/config.json") if os.path.exists("trader/config.json") else {}
        res = opts.pick_for(a.symbol.upper(), a.idea, a.spot, today, now_ist(), cfg)
        print(json.dumps(res, indent=2, default=str))
        return 0
    except OptionsError as e:
        print("FAILED:", e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
