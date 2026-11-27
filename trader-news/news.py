#!/usr/bin/env python3
"""News monitor for trader-news. Standard library only.

Watches headlines and NSE corporate announcements for the stocks you watch or
hold and prints only what is new since the last check, newest first, with how
far each stock has moved today and a flag on anything that touches your
tickers.

    python3 news.py                                  # watchlist + plan + portfolio tickers
    python3 news.py --tickers RELIANCE TCS INFY
    python3 news.py --tickers TCS --all --hours 72   # everything in the last 3 days, seen or not
    python3 news.py --no-filings                     # headlines only
    python3 news.py --no-moves                       # skip the price line per ticker

Your tickers, when --tickers is not given: every hit in trader/watchlist.json
(trader-scanner), the symbol in trader/plan.json (trader-exit) and the
positions in trader/portfolio.json. RELIANCE and RELIANCE.NS mean the same
stock; M&M and BAJAJ-AUTO work as typed.

Sources, one request each per ticker:
  - Yahoo Finance headline RSS:
    https://feeds.finance.yahoo.com/rss/2.0/headline?s=<SYMBOL>.NS&region=IN&lang=en-IN
  - NSE corporate announcements for the company (results, board meetings,
    dividends, acquisitions, insider and takeover disclosures, trading window,
    director and KMP changes, SEBI Regulation 30 events):
    https://www.nseindia.com/api/corporate-announcements?index=equities&symbol=<SYMBOL>&from_date=DD-MM-YYYY&to_date=DD-MM-YYYY
    NSE's API wants the cookies its home page hands out, so one GET of
    https://www.nseindia.com comes first. NSE often refuses scripts (HTTP
    403); the tool does not try to get around that. The announcements part is
    then skipped with one note, headlines still run, and the same list is on
    https://www.nseindia.com/companies-listing/corporate-filings-announcements
    for the user to read by hand.
  - The move: Yahoo Finance's chart endpoint (unofficial, can lag), the last
    price against yesterday's close:
    https://query2.finance.yahoo.com/v8/finance/chart/<SYMBOL>.NS?range=1d&interval=5m

Times print in Indian Standard Time (IST, UTC+5:30, no daylight saving).
State: trader/state/news.json remembers what you have seen (30 days), so an
item shows once. Routine noise (lost share certificates, newspaper copies,
ESOP allotments) is dropped. Offline: --offline DIR reads yahoo-<SYMBOL>.xml,
chart-<SYMBOL>.json and nse-announcements-<SYMBOL>.json from DIR. The tests
use it.

Headlines are leads, not facts: open the story before acting, and treat
nothing here as advice.
"""

import argparse
import datetime as _dt
import email.utils
import gzip
import hashlib
import http.cookiejar
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

YAHOO = "https://feeds.finance.yahoo.com/rss/2.0/headline?s=%s&region=IN&lang=en-IN"
CHART = "https://%s.finance.yahoo.com/v8/finance/chart/%s?range=1d&interval=5m"
NSE_HOME = "https://www.nseindia.com"
NSE_ANN = ("https://www.nseindia.com/api/corporate-announcements?index=equities&symbol=%s"
           "&from_date=%s&to_date=%s")
YAHOO_UA = "Mozilla/5.0 (compatible; day-trader-skill/2.0; +https://github.com/Jakeschincariol/day-trader-skill)"
NSE_UA = YAHOO_UA  # NSE gets the same honest User-Agent; if it answers 403 we say so and move on
KEEP_DAYS = 30
MOVE_PCT = 3.0  # a stock this far from yesterday's close is flagged as moving
IST = _dt.timedelta(hours=5, minutes=30)

# Announcement categories (NSE "desc") that are routine paperwork, not news.
NOISE_DESC = re.compile(r"loss of share certificate|copy of newspaper|allotment of esop|esops?/es[op]s|"
                        r"duplicate share|certificate under reg|"
                        r"compliance certificate|statement of investor complaints|"
                        r"reconciliation of share capital", re.I)
# Categories too vague to say anything: the title borrows the start of the text.
GENERIC_DESC = re.compile(r"^(?:general )?updates?$|^press release$|^miscellaneous$|^media release$", re.I)
# Categories that can move a stock on the day (the "!" mark).
IMPORTANT_DESC = re.compile(r"financial result|outcome of board meeting|acquisition|scheme of arrangement|"
                            r"amalgamation|buyback|dividend|credit rating|change in director|appointment|"
                            r"resignation|cessation|key managerial|action\(s\) taken|orders passed|"
                            r"upsi|material event|fraud|default|insolvency|bankruptcy|delisting|"
                            r"fund raising|other restructuring", re.I)
# (tag, regex over the announcement category), in addition to the keyword tags below.
DESC_TAGS = [
    ("earnings", r"financial result|results update|investor presentation|analysts?/institutional|con\. call"),
    ("board", r"board meeting"),
    ("capital", r"dividend|buyback|record date|book closure|bonus|split|rights|fund raising|allotment of "
                r"(?:equity|securities)|preferential"),
    ("deal", r"acquisition|scheme of arrangement|amalgamation|merger|restructuring|takeover"),
    ("insider", r"insider trading|prohibition of insider|reg\.?\s*7\(|reg\.?\s*29|reg\.?\s*31"),
    ("sast", r"takeover regulations|substantial acq|sast"),
    ("trading window", r"trading window"),
    ("people", r"appointment|change in director|resignation|cessation|key managerial|\bkmp\b"),
    ("regulatory", r"action\(s\) taken|orders passed|regulation 30|credit rating"),
    ("risk", r"fraud|default|insolvency|bankruptcy|delisting|disruption"),
]
KEYWORDS = [
    ("earnings", r"\bearnings\b|\bresults\b|\bEPS\b|\bguidance\b|\bQ[1-4]\s?FY\d{2}\b|\bquarterly\b"),
    ("analyst", r"\bupgrade[sd]?\b|\bdowngrade[sd]?\b|target price|price target|\bbuy rating\b|"
                r"\boutperform\b|\bunderperform\b|\bbrokerage\b"),
    ("legal", r"\blawsuit\b|\bsued\b|\bprobe\b|\binvestigation\b|\bNCLT\b|\bhigh court\b|"
              r"\bsupreme court\b|\bED\b|\bCBI\b|\bcourt\b"),
    ("deal", r"\bacqui(?:re|res|red|sition)\b|\bmerger\b|\bbuyout\b|\btakeover\b|\bdeal\b|\bstake sale\b"),
    ("capital", r"\bdividend\b|\bbuyback\b|\bbonus\b|\bstock split\b|\bQIP\b|\bIPO\b|\bOFS\b|\bOFFER for sale\b"),
    ("people", r"\bCEO\b|\bCFO\b|\bMD\b|\bresign|\bsteps down\b|\bappoint"),
    ("risk", r"\brecall\b|\bbankrupt|\bdefault\b|\bdelist|\bhack|\bbreach\b|\boutage\b|\bfraud\b"),
    ("halt", r"\bhalt(?:s|ed)?\b|\bcircuit\b|\bprice band\b|\bASM\b|\bGSM\b|\btrade[- ]to[- ]trade\b|"
             r"\btrading (?:pause|suspen)"),
    ("regulatory", r"\bSEBI\b|\bRBI\b|\bCCI\b|\bapproval\b|\bapproves\b|\bclinical\b|\bUSFDA\b|\bFDA\b"),
    ("macro", r"\bRBI policy\b|\brepo rate\b|\bNifty\b|\bSensex\b|\bGIFT Nifty\b|\binflation\b|\bCPI\b|"
              r"\bGST\b|\bFII\b|\bFPI\b|\bbudget\b|\btariffs?\b|\bcrude\b|\bfutures\b"),
]


class NewsError(Exception):
    pass


# ---------------------------------------------------------------- time

def to_ist(utc):
    """Aware or naive UTC -> naive IST wall-clock time (UTC+5:30, no daylight saving)."""
    if utc.tzinfo is not None:
        utc = utc.astimezone(_dt.timezone.utc)
    return utc.replace(tzinfo=None) + IST


def ist_to_utc(naive_ist):
    return (naive_ist - IST).replace(tzinfo=_dt.timezone.utc)


# ---------------------------------------------------------------- inputs

def load_json(path):
    if path and os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    return None


def watch_from_files(portfolio="trader/portfolio.json", watchlist="trader/watchlist.json",
                     plan="trader/plan.json"):
    """{ticker: name or None}: the scanner's hits, the planned trade and your holdings."""
    out = {}
    wl = load_json(watchlist) or {}
    for h in wl.get("hits", []):
        sym = h.get("symbol") or h.get("ticker")
        if sym:
            out[plain_symbol(sym)] = h.get("name")
    pl = load_json(plan) or {}
    if pl.get("symbol"):
        out.setdefault(plain_symbol(pl["symbol"]), pl.get("name"))
    pf = load_json(portfolio) or {}
    for p in pf.get("positions", []):
        sym = p.get("ticker") or p.get("symbol")
        if sym:
            out[plain_symbol(sym)] = p.get("name") or out.get(plain_symbol(sym))
    return out


def plain_symbol(ticker):
    """RELIANCE.NS -> RELIANCE. A .BO (BSE) ticker keeps its suffix."""
    t = ticker.strip().upper()
    return t[:-3] if t.endswith(".NS") else t


def yahoo_symbol(ticker):
    """What Yahoo wants for an Indian stock: RELIANCE -> RELIANCE.NS. The dot stays."""
    t = ticker.strip().upper()
    return t if t.endswith((".NS", ".BO")) else t + ".NS"


def _q(symbol):
    return urllib.parse.quote(symbol, safe=".-")


# ---------------------------------------------------------------- fetching

class Fetcher(object):
    def __init__(self, offline=None, pause=0.3):
        self.offline = offline
        self.pause = pause
        self._last = 0.0
        self._nse = None  # opener holding NSE's cookies, built on first use

    def _wait(self):
        gap = time.time() - self._last
        if gap < self.pause:
            time.sleep(self.pause - gap)
        self._last = time.time()

    def _offline(self, name):
        path = os.path.join(self.offline, name)
        if not os.path.isfile(path):
            raise NewsError("offline: no file %s" % path)
        with open(path, "rb") as fh:
            return fh.read()

    def _read(self, resp):
        data = resp.read()
        if resp.headers.get("Content-Encoding") == "gzip":
            data = gzip.decompress(data)
        return data

    def get(self, url, name):
        if self.offline:
            return self._offline(name)
        self._wait()
        req = urllib.request.Request(url, headers={"User-Agent": YAHOO_UA, "Accept-Encoding": "gzip"})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return self._read(resp)
        except urllib.error.HTTPError as exc:
            raise NewsError("HTTP %s for %s" % (exc.code, url))
        except urllib.error.URLError as exc:
            raise NewsError("could not reach %s: %s" % (url, exc.reason))
        except OSError as exc:  # a read timeout is not a URLError
            raise NewsError("could not read %s: %s" % (url, exc))

    def _nse_open(self):
        jar = http.cookiejar.CookieJar()
        self._nse = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
        req = urllib.request.Request(NSE_HOME, headers={"User-Agent": NSE_UA,
                                                        "Accept": "text/html", "Accept-Encoding": "gzip"})
        self._wait()
        try:
            with self._nse.open(req, timeout=8) as resp:
                resp.read()
        except (urllib.error.URLError, OSError):
            pass  # the home page is slow or refuses scripts; the API answered without its cookies when tested

    def nse(self, url, name):
        """GET an NSE API URL with the cookies NSE hands out on its home page."""
        if self.offline:
            return self._offline(name)
        headers = {"User-Agent": NSE_UA, "Accept": "application/json, text/plain, */*",
                   "Accept-Encoding": "gzip", "Referer": NSE_HOME + "/"}
        for attempt in (1, 2):
            try:
                if self._nse is None:
                    self._nse_open()
                self._wait()
                with self._nse.open(urllib.request.Request(url, headers=headers), timeout=30) as resp:
                    return self._read(resp)
            except urllib.error.HTTPError as exc:
                if exc.code in (401, 403) and attempt == 1:
                    self._nse = None  # stale cookies: start a new session once
                    continue
                raise NewsError("HTTP %s from NSE (NSE often refuses scripts)" % exc.code)
            except urllib.error.URLError as exc:
                raise NewsError("could not reach NSE: %s" % exc.reason)
            except OSError as exc:  # a read timeout is not a URLError
                raise NewsError("could not reach NSE: %s" % exc)


# ---------------------------------------------------------------- parsing

def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _text(el, name):
    for c in el.iter():
        if _local(c.tag) == name:
            return (c.text or "").strip()
    return ""


def parse_time(value):
    """RFC 822 (RSS) or ISO 8601 (Atom) -> aware UTC datetime, or None."""
    value = (value or "").strip()
    if not value:
        return None
    try:
        d = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        d = None
    if d is None:
        try:
            d = _dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=_dt.timezone.utc)
    return d.astimezone(_dt.timezone.utc)


def parse_rss(data, ticker):
    """Yahoo headline RSS -> items."""
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise NewsError("RSS for %s is not valid XML: %s" % (ticker, exc))
    out = []
    for it in root.iter("item"):
        title = _text(it, "title")
        link = _text(it, "link")
        guid = _text(it, "guid") or link
        out.append({"id": "rss:" + guid, "source": "Yahoo Finance", "kind": "headline",
                    "ticker": ticker, "title": title, "summary": _text(it, "description"),
                    "link": link, "time": parse_time(_text(it, "pubDate"))})
    return out


def parse_nse_time(value):
    """NSE's "01-Nov-2026 23:09:22" (IST wall clock) -> aware UTC datetime, or None."""
    for fmt in ("%d-%b-%Y %H:%M:%S", "%d-%b-%Y %H:%M", "%d-%b-%Y"):
        try:
            return ist_to_utc(_dt.datetime.strptime((value or "").strip(), fmt))
        except ValueError:
            continue
    return None


def parse_nse_announcements(data, ticker):
    """NSE corporate-announcements JSON -> items. Routine paperwork is dropped."""
    try:
        rows = json.loads(data.decode("utf-8") if isinstance(data, bytes) else data)
    except ValueError:
        raise NewsError("NSE announcements for %s are not valid JSON" % ticker)
    if isinstance(rows, dict):
        rows = rows.get("data") or []
    out = []
    for r in rows:
        desc = (r.get("desc") or "").strip()
        if not desc or NOISE_DESC.search(desc):
            continue
        company = (r.get("sm_name") or ticker).strip()
        text = " ".join((r.get("attchmntText") or "").split())
        when = r.get("an_dt") or r.get("exchdisstime") or ""
        title = "%s: %s" % (company, desc)
        if GENERIC_DESC.match(desc) and text:
            title += " - " + (text if len(text) <= 110 else text[:107].rstrip() + "...")
        out.append({"id": "nse:%s" % (r.get("seq_id") or "%s|%s|%s" % (ticker, desc, when)),
                    "source": "NSE", "kind": "filing", "form": desc, "ticker": ticker,
                    "title": title, "summary": text,
                    "important": bool(IMPORTANT_DESC.search(desc)),
                    "link": r.get("attchmntFile") or "", "time": parse_nse_time(when)})
    return out


def parse_chart(data, ticker):
    """Yahoo chart JSON -> {"ticker", "price", "prev_close", "pct", "time"} or raise."""
    try:
        doc = json.loads(data.decode("utf-8") if isinstance(data, bytes) else data)
        meta = doc["chart"]["result"][0]["meta"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise NewsError("chart for %s is not usable" % ticker)
    price = meta.get("regularMarketPrice")
    prev = meta.get("chartPreviousClose") or meta.get("previousClose")
    if not price or not prev:
        raise NewsError("chart for %s has no price" % ticker)
    when = meta.get("regularMarketTime")
    return {"ticker": ticker, "price": round(float(price), 2), "prev_close": round(float(prev), 2),
            "pct": round((float(price) / float(prev) - 1) * 100, 2),
            "time": _dt.datetime.fromtimestamp(when, _dt.timezone.utc) if when else None}


def parse_now(text):
    """--now: an ISO time. Without an offset it is taken as IST."""
    try:
        d = _dt.datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        raise NewsError("--now wants a time like \"2026-11-03 10:15\" (IST) or ...Z (UTC)")
    return ist_to_utc(d) if d.tzinfo is None else d.astimezone(_dt.timezone.utc)


def collect_moves(fetcher, watch, errors=None):
    errors = [] if errors is None else errors
    out = []
    for t in sorted(watch):
        name = "chart-%s.json" % t
        try:
            try:
                data = fetcher.get(CHART % ("query2", _q(yahoo_symbol(t))), name)
            except NewsError as exc:
                if fetcher.offline or not re.search(r"HTTP (429|5\d\d)", str(exc)):
                    raise
                data = fetcher.get(CHART % ("query1", _q(yahoo_symbol(t))), name)
            out.append(parse_chart(data, t))
        except NewsError as exc:
            if not (fetcher.offline and "no file" in str(exc)):
                errors.append("price for %s: %s" % (t, exc))
    return out


def mention_patterns(watch):
    pats = {}
    for t, name in watch.items():
        base = t[:-3] if t.endswith(".BO") else t
        alts = [r"\(%s\)" % re.escape(base), r"\b(?:NSE|BSE)\s*:\s*%s\b" % re.escape(base)]
        if name and len(name) >= 4:
            alts.append(r"\b%s\b" % re.escape(name).replace(r"\ ", r"[\s-]"))
        pats[t] = re.compile("|".join(alts), re.I)
    return pats


def tag(items, watch):
    """Which of your tickers each item touches, and why it matters."""
    pats = mention_patterns(watch)
    for it in items:
        hay = "%s %s" % (it["title"], it.get("summary") or "")
        touches = {it["ticker"]} if it["ticker"] in watch else set()
        for t, rx in pats.items():
            if rx.search(hay):
                touches.add(t)
        it["touches"] = sorted(touches)
        it["tags"] = [label for label, rx in KEYWORDS if re.search(rx, hay, re.I)]
        if it["kind"] == "filing":
            for label, rx in reversed(DESC_TAGS):
                if re.search(rx, it.get("form") or "", re.I):
                    if label in it["tags"]:
                        it["tags"].remove(label)
                    it["tags"].insert(0, label)
    return items


def dedupe(items):
    """One item per story: same id, or same link, or same title the same day."""
    seen, out = {}, []
    for it in items:
        keys = [it["id"], it["link"],
                "%s|%s" % (re.sub(r"\W+", " ", it["title"].lower()).strip(),
                           it["time"].date() if it["time"] else "")]
        hit = next((seen[k] for k in keys if k and k in seen), None)
        if hit is not None:
            for t in it.get("touches", []):
                if t not in hit["touches"]:
                    hit["touches"].append(t)
            hit["touches"].sort()
            continue
        for k in keys:
            if k:
                seen[k] = it
        out.append(it)
    return out


def fingerprint(it):
    return hashlib.sha1(it["id"].encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------- the check

def collect(fetcher, watch, now, filings=True, hours=48, errors=None):
    errors = [] if errors is None else errors
    items = []
    for t in sorted(watch):
        try:
            items += parse_rss(fetcher.get(YAHOO % _q(yahoo_symbol(t)), "yahoo-%s.xml" % t), t)
        except NewsError as exc:
            errors.append("headlines for %s: %s" % (t, exc))
    if filings:
        end = to_ist(now).date()
        start = end - _dt.timedelta(days=int(hours // 24) + 2)
        nse_down = False
        for t in sorted(watch):
            if t.endswith(".BO"):
                errors.append("NSE announcements skipped for %s (a BSE ticker)" % t)
                continue
            if nse_down:
                break
            url = NSE_ANN % (_q(t), start.strftime("%d-%m-%Y"), end.strftime("%d-%m-%Y"))
            try:
                items += parse_nse_announcements(fetcher.nse(url, "nse-announcements-%s.json" % t), t)
            except NewsError as exc:
                if fetcher.offline and "no file" in str(exc):
                    continue
                errors.append("NSE announcements for %s: %s" % (t, exc))
                if "HTTP" in str(exc) or "could not" in str(exc):
                    nse_down = True
                    errors.append("NSE announcements skipped for the rest; headlines still ran")
    return items


def select(items, state, now, hours=48, show_all=False):
    """Items within the window; only unseen ones unless show_all."""
    seen = state.setdefault("seen", {})
    cutoff = now - _dt.timedelta(hours=hours)
    ahead = now + _dt.timedelta(minutes=10)  # a pinned --now: nothing from after it
    out = []
    for it in items:
        if it["time"] is not None and (it["time"] < cutoff or it["time"] > ahead):
            continue
        fp = fingerprint(it)
        it["new"] = fp not in seen
        if it["new"] or show_all:
            out.append(it)
    out.sort(key=lambda i: (i["time"] or now), reverse=True)
    return out


def remember(items, state, now):
    seen = state.setdefault("seen", {})
    stamp = now.isoformat()
    for it in items:
        seen.setdefault(fingerprint(it), stamp)
    cutoff = (now - _dt.timedelta(days=KEEP_DAYS)).isoformat()
    state["seen"] = {k: v for k, v in seen.items() if v >= cutoff}
    state["last_check"] = stamp


def render_moves(moves, move_pct=MOVE_PCT):
    out = []
    for m in moves:
        flag = "MOVING" if abs(m["pct"]) >= move_pct else ""
        when = (" at %s IST" % to_ist(m["time"]).strftime("%H:%M")) if m.get("time") else ""
        out.append("%-10s %s %+.2f%% vs yesterday's close %s%s  %s" % (
            m["ticker"], "{:,.2f}".format(m["price"]), m["pct"], "{:,.2f}".format(m["prev_close"]),
            when, flag))
    return out


def render(items, errors, now, moves=None, move_pct=MOVE_PCT):
    out = render_moves(moves or [], move_pct)
    if out:
        out.append("")
    if not items:
        out.append("Nothing new.")
    for it in items:
        when = to_ist(it["time"]).strftime("%Y-%m-%d %H:%M IST") if it["time"] else "time unknown"
        mark = "!" if it.get("important") else " "
        who = ",".join(it["touches"]) or it["ticker"]
        out.append("%s %s  %-11s %-13s %s" % (mark, when, who, it["source"], it["title"]))
        extra = []
        if it["tags"]:
            extra.append("tags: " + ", ".join(it["tags"]))
        extra.append(it["link"])
        out.append("      " + "  ".join(extra))
    for e in errors:
        out.append("note: %s" % e)
    out.append("Checked %s. Headlines are leads, not facts; open the story before acting. "
               "Not financial advice." % to_ist(now).strftime("%Y-%m-%d %H:%M IST"))
    return "\n".join(out) + "\n"


def _json_ready(items):
    out = []
    for it in items:
        d = dict(it)
        d["time"] = it["time"].isoformat() if it["time"] else None
        out.append(d)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--tickers", nargs="*", help="default: watchlist + plan + portfolio")
    ap.add_argument("--portfolio", default="trader/portfolio.json")
    ap.add_argument("--watchlist", default="trader/watchlist.json")
    ap.add_argument("--plan", default="trader/plan.json")
    ap.add_argument("--state", default="trader/state/news.json")
    ap.add_argument("--hours", type=float, default=48, help="ignore items older than this")
    ap.add_argument("--all", action="store_true", help="show seen items too")
    ap.add_argument("--no-filings", action="store_true", help="headlines only, skip NSE announcements")
    ap.add_argument("--no-moves", action="store_true", help="skip the price line per ticker")
    ap.add_argument("--move-pct", type=float, default=MOVE_PCT, help="flag a move this big (percent)")
    ap.add_argument("--offline", metavar="DIR")
    ap.add_argument("--now", help="ISO time, for reproducible runs")
    ap.add_argument("--dry-run", action="store_true", help="do not update the state file")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    if args.tickers:
        watch = {plain_symbol(t): None for t in args.tickers}
        known = watch_from_files(args.portfolio, args.watchlist, args.plan)
        watch.update({t: known[t] for t in watch if known.get(t)})
    else:
        watch = watch_from_files(args.portfolio, args.watchlist, args.plan)
    if not watch:
        print("news: no tickers. Pass --tickers, or run /trader-scanner first (it writes "
              "trader/watchlist.json).", file=sys.stderr)
        return 2
    try:
        now = parse_now(args.now) if args.now else _dt.datetime.now(_dt.timezone.utc)
    except NewsError as exc:
        print("news: %s" % exc, file=sys.stderr)
        return 2
    state = load_json(args.state) or {}
    errors = []
    fetcher = Fetcher(offline=args.offline)
    items = collect(fetcher, watch, now, filings=not args.no_filings, hours=args.hours, errors=errors)
    items = dedupe(tag(items, watch))
    shown = select(items, state, now, hours=args.hours, show_all=args.all)
    moves = [] if args.no_moves else collect_moves(fetcher, watch, errors)
    if args.json:
        mv = [dict(m, time=m["time"].isoformat() if m.get("time") else None,
                   moving=abs(m["pct"]) >= args.move_pct) for m in moves]
        print(json.dumps({"checked": now.isoformat(), "moves": mv, "items": _json_ready(shown),
                          "notes": errors}, indent=2))
    else:
        sys.stdout.write(render(shown, errors, now, moves, args.move_pct))
    if not args.dry_run:
        remember(items, state, now)
        folder = os.path.dirname(args.state)
        if folder:
            os.makedirs(folder, exist_ok=True)
        with open(args.state, "w", encoding="utf-8") as fh:
            json.dump(state, fh, indent=2)
            fh.write("\n")
    return 0 if any(i["new"] for i in shown) else 1


if __name__ == "__main__":
    sys.exit(main())
