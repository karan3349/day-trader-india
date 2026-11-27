#!/usr/bin/env python3
"""Earnings reader for trader-analyst. Standard library only.

Pulls a company's reported quarterly results from NSE (the XBRL file each
company files with its results) and lays out what changed, quarter by quarter:
revenue, operating and net margins, net profit, diluted EPS, and growth
against the same quarter a year earlier, plus the last four quarters. It also
says when the next results board meeting is, which matters for anyone holding
an option through results.

    python3 facts.py RELIANCE
    python3 facts.py TCS INFY --quarters 8
    python3 facts.py TCS --standalone
    python3 facts.py HDFCBANK --json
    python3 facts.py RELIANCE TCS --results-date      # only the next results meeting
    python3 facts.py TCS --metrics trader/metrics.json
    python3 facts.py --csv my-quarters.csv --name "My Co"   # numbers you typed in

Sources (public NSE pages, no key; NSE sometimes answers 403 to scripts, and
this tool does not try to get around that):
  https://www.nseindia.com/api/corporates-financial-results?index=equities&symbol=TCS&period=Quarterly
      the list of results filings, each with the link to its XBRL file
  https://nsearchives.nseindia.com/corporate/xbrl/<file>.xml    one quarter's numbers
  https://www.nseindia.com/api/corporate-board-meetings?index=equities&symbol=TCS
  https://www.nseindia.com/api/event-calendar?index=equities&symbol=TCS
      board meetings (results dates)

How the quarters are built:
  - Indian companies file every quarter, the fourth too, with the three-month
    figures inside the XBRL file, so nothing is derived. Values are in rupees
    and shown in Rs crore (1 crore = 1,00,00,000).
  - The series uses consolidated results when the newest quarter has them,
    else standalone (--standalone forces standalone). A restated quarter
    (filed again) uses its latest filing.
  - Revenue is "Revenue from operations" (banks: total income). Operating
    profit is profit before tax plus finance costs minus other income (banks:
    operating profit before provisions). Operating margin is blank when a
    company's format has no such line. There is no gross margin: Indian
    results are not filed with a cost of goods line.
  - The fiscal label is the Indian one (April to March): the quarter ending
    31 Dec 2024 is Q3 FY25.

--csv FILE reads quarters you copied from a results PDF or a screener (columns
quarter_end, revenue, operating_profit, net_profit, eps; money in Rs crore, EPS
in Rs; operating_profit and eps may be empty) for when NSE is not reachable.
--metrics FILE merges one row per symbol into a JSON file (for notes or a
sheet). Offline: --offline DIR reads financial-results-<SYMBOL>.json,
<xbrl file name>.xml, board-meetings-<SYMBOL>.json and
event-calendar-<SYMBOL>.json from DIR. The tests use it.

Numbers only: this tool never says whether a stock is a buy.
"""

import argparse
import csv
import datetime as _dt
import gzip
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

NSE_HOME = "https://www.nseindia.com"
RESULTS_URL = ("https://www.nseindia.com/api/corporates-financial-results?index=equities"
               "&symbol=%s&period=Quarterly")
BOARD_URL = "https://www.nseindia.com/api/corporate-board-meetings?index=equities&symbol=%s"
CALENDAR_URL = "https://www.nseindia.com/api/event-calendar?index=equities&symbol=%s"
BY_HAND = "https://www.nseindia.com/companies-listing/corporate-filings-financial-results"
UA = "Mozilla/5.0 (compatible; day-trader-skill/2.0; +https://github.com/Jakeschincariol/day-trader-skill)"
CRORE = 1e7
STALE_DAYS = 135  # a quarter older than this, and NSE's list may be behind
THIS_WEEK_DAYS = 7

# XBRL element names (local part) per metric, first one present wins.
REVENUE = {False: ["RevenueFromOperations", "Income"], True: ["Income"]}
NET_INCOME = ["ProfitOrLossAttributableToOwnersOfParent",
              "ProfitLossAfterTaxesMinorityInterestAndShareOfProfitLossOfAssociates",
              "ProfitLossForPeriod", "ProfitLossForThePeriod"]
EPS = ["DilutedEarningsLossPerShareFromContinuingAndDiscontinuedOperations",
       "DilutedEarningsPerShareAfterExtraordinaryItems",
       "DilutedEarningsLossPerShareFromContinuingOperations",
       "BasicEarningsLossPerShareFromContinuingAndDiscontinuedOperations",
       "BasicEarningsPerShareAfterExtraordinaryItems"]
WANTED = set(sum(REVENUE.values(), []) + NET_INCOME + EPS + [
    "OtherIncome", "FinanceCosts", "ProfitBeforeExceptionalItemsAndTax", "ProfitBeforeTax",
    "ExceptionalItemsBeforeTax", "OperatingProfitBeforeProvisionAndContingencies"])


class FactsError(Exception):
    pass


def symbol_of(text):
    """RELIANCE, reliance.ns and RELIANCE.BO all mean the NSE symbol RELIANCE."""
    return re.sub(r"\.(NS|BO)$", "", text.strip().upper())


class Fetcher(object):
    def __init__(self, offline=None, pause=0.6):
        self.offline, self.pause, self._last, self._primed = offline, pause, 0.0, False
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def _get(self, url, timeout=20):
        gap = time.time() - self._last
        if gap < self.pause:
            time.sleep(self.pause - gap)
        self._last = time.time()
        req = urllib.request.Request(url, headers={
            "User-Agent": UA, "Accept": "application/json, text/xml, */*",
            "Referer": NSE_HOME + "/"})
        try:
            with self.opener.open(req, timeout=timeout) as resp:
                data = resp.read()
                if resp.headers.get("Content-Encoding") == "gzip":
                    data = gzip.decompress(data)
                return data
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise FactsError("NSE refused the request (HTTP %s). It often blocks scripts; "
                                 "read the results by hand at %s, or pass numbers with --csv"
                                 % (exc.code, BY_HAND))
            raise FactsError("HTTP %s for %s" % (exc.code, url))
        except urllib.error.URLError as exc:
            raise FactsError("could not reach %s: %s" % (url, exc.reason))
        except OSError as exc:  # a read timeout is not a URLError
            raise FactsError("NSE did not answer within %ds (%s). It sometimes stalls scripts: try "
                             "again later, read the results by hand at %s, or pass numbers with --csv"
                             % (timeout, exc, BY_HAND))

    def read(self, url, name):
        """Bytes of one NSE page, or of DIR/name when offline."""
        if self.offline:
            path = os.path.join(self.offline, name)
            if not os.path.isfile(path):
                raise FactsError("offline: no file %s" % path)
            with open(path, "rb") as fh:
                return fh.read()
        if not self._primed:
            self._primed = True
            try:
                self._get(NSE_HOME, timeout=8)  # cookies come from the home page; it may be slow or refuse, the API may not
            except FactsError:
                pass
        return self._get(url)

    def json(self, url, name):
        try:
            return json.loads(self.read(url, name).decode("utf-8"))
        except ValueError:
            raise FactsError("NSE answered with something that is not JSON for %s" % url)


# ---------------------------------------------------------------- dates and money

def _date(s):
    return _dt.date.fromisoformat(s)


def nse_date(text):
    """'09-Jan-2025' or '27-Oct-2026 19:20:14' -> date, or None."""
    m = re.match(r"\s*(\d{1,2})-([A-Za-z]{3})-(\d{4})", text or "")
    if not m:
        return None
    months = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
    try:
        return _dt.date(int(m.group(3)), months.index(m.group(2).lower()) + 1, int(m.group(1)))
    except ValueError:
        return None


def fiscal_label(end):
    """Indian fiscal quarter for a quarter-end date: 2024-12-31 -> 'Q3 FY25'."""
    d = _date(end)
    q = {6: 1, 9: 2, 12: 3, 3: 4}.get(d.month)
    if q is None:
        return ""
    fy = d.year + 1 if d.month > 3 else d.year
    return "Q%d FY%02d" % (q, fy % 100)


def indian(n, places=0):
    """1234567.891 -> '12,34,567' (lakh and crore grouping)."""
    if n is None:
        return "-"
    neg = n < 0
    s = "%.*f" % (places, abs(n))
    whole, _, frac = s.partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        head = re.sub(r"(\d)(?=(\d\d)+$)", r"\1,", head)
        whole = head + "," + tail
    return ("-" if neg else "") + whole + ("." + frac if frac else "")


def crore(v):
    return None if v is None else v / CRORE


def pct(a, b):
    if a is None or b in (None, 0):
        return None
    return round(100.0 * (a - b) / abs(b), 1)


def margin(part, whole):
    if part is None or not whole:
        return None
    return round(100.0 * part / whole, 1)


# ---------------------------------------------------------------- results filings

def pick_filings(rows, standalone=False):
    """One filing per quarter end on one basis (consolidated if the newest quarter has it).

    Returns (basis, bank, [filing newest first])."""
    q = [r for r in rows if r.get("period", "Quarterly") == "Quarterly" and nse_date(r.get("toDate"))]
    if not q:
        raise FactsError("NSE lists no quarterly results for this symbol")
    newest = max(nse_date(r["toDate"]) for r in q)
    has_cons = any(nse_date(r["toDate"]) == newest and r.get("consolidated") == "Consolidated" for r in q)
    basis = "Standalone" if standalone or not has_cons else "Consolidated"
    want = "Non-Consolidated" if basis == "Standalone" else "Consolidated"
    best = {}
    for r in q:
        if r.get("consolidated") != want:
            continue
        end = nse_date(r["toDate"])
        stamp = (nse_date(r.get("broadCastDate") or r.get("filingDate") or "") or _dt.date.min,
                 r.get("broadCastDate") or "")
        if end not in best or stamp > best[end][0]:
            best[end] = (stamp, r)
    out = [best[e][1] for e in sorted(best, reverse=True)]
    if not out:
        raise FactsError("NSE lists no %s quarterly results for this symbol" % basis.lower())
    bank = out[0].get("bank") in ("Y", "B")
    return basis, bank, out


def parse_xbrl(data, to_date):
    """{element local name: value} for the three-month period ending to_date.

    to_date is an ISO date. Contexts with a scenario (segments, dimensions)
    are skipped; the plain three-month context holds the company totals."""
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise FactsError("an XBRL file would not parse: %s" % exc)
    plain = []
    for el in root.iter():
        if el.tag.endswith("}context"):
            ids = el.get("id")
            if any(c.tag.endswith("}scenario") for c in el):
                continue
            start = end = None
            for c in el.iter():
                if c.tag.endswith("}startDate"):
                    start = (c.text or "").strip()
                elif c.tag.endswith("}endDate"):
                    end = (c.text or "").strip()
            if start and end == to_date and 80 <= (_date(end) - _date(start)).days <= 100:
                plain.append(ids)
    if not plain:
        raise FactsError("no three-month context ending %s in the XBRL file" % to_date)
    facts = {}
    for el in root:
        if el.get("contextRef") not in plain:
            continue
        name = el.tag.split("}")[-1]
        if name in WANTED and name not in facts and (el.text or "").strip():
            try:
                facts[name] = float(el.text)
            except ValueError:
                pass
    return facts


def first_of(facts, names):
    for n in names:
        if n in facts:
            return facts[n]
    return None


def first_nonzero(facts, names):
    """Like first_of, but a 0.00 is skipped when a later name has a real value.

    Some filings put 0.00 in the diluted EPS line while basic EPS is filled in."""
    got = [facts[n] for n in names if n in facts]
    return next((v for v in got if v), got[0] if got else None)


def record_from_facts(facts, bank):
    """The few numbers the report needs, in rupees (EPS in rupees per share)."""
    rev = first_of(facts, REVENUE[bank])
    if bank:
        oi = facts.get("OperatingProfitBeforeProvisionAndContingencies")
    else:
        pbt = first_of(facts, ["ProfitBeforeExceptionalItemsAndTax", "ProfitBeforeTax"])
        oi = None
        if pbt is not None and "FinanceCosts" in facts:
            oi = pbt + facts["FinanceCosts"] - facts.get("OtherIncome", 0.0)
    return {"revenue": rev, "operating_income": oi, "net_income": first_of(facts, NET_INCOME),
            "eps": first_nonzero(facts, EPS), "exceptional": facts.get("ExceptionalItemsBeforeTax")}


def records_from_nse(symbol, fetcher, quarters, standalone=False):
    """({end: record}, entity, basis, bank) for the newest quarters+4 filings (the 4 give year-on-year)."""
    rows = fetcher.json(RESULTS_URL % urllib.parse.quote(symbol), "financial-results-%s.json" % symbol)
    if not isinstance(rows, list):
        raise FactsError("NSE answered with an unexpected shape for %s" % symbol)
    basis, bank, filings = pick_filings(rows, standalone)
    recs, errors = {}, []
    for f in filings[:quarters + 4]:
        link = f.get("xbrl") or ""
        if not link.startswith("http"):
            errors.append("no XBRL link for the quarter ending %s" % f["toDate"])
            continue
        end = nse_date(f["toDate"]).isoformat()
        try:
            facts = parse_xbrl(fetcher.read(link, os.path.basename(link)), end)
        except FactsError as exc:
            errors.append("%s: %s" % (f["toDate"], exc))
            continue
        rec = record_from_facts(facts, bank)
        rec["filed"] = (nse_date(f.get("broadCastDate") or f.get("filingDate")) or _dt.date.min).isoformat()
        rec["audited"] = f.get("audited")
        recs[end] = rec
    if not recs:
        raise FactsError("could not read any XBRL file (%s)" % "; ".join(errors[:2]))
    return recs, filings[0].get("companyName"), basis, bank, errors


def records_from_csv(path):
    """{end: record} from a CSV typed in by hand (Rs crore, EPS in Rs)."""
    recs = {}
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            key = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
            raw = key.get("quarter_end", "")
            try:
                d = nse_date(raw) or _date(raw)
            except ValueError:
                raise FactsError("%s: quarter_end %r is not a date (use 2025-03-31 or 31-Mar-2025)" % (path, raw))

            def num(name, scale=1.0):
                try:
                    return float(key[name].replace(",", "")) * scale if key.get(name) else None
                except ValueError:
                    raise FactsError("%s: %s %r is not a number" % (path, name, key.get(name)))
            recs[d.isoformat()] = {"revenue": num("revenue", CRORE), "operating_income": num("operating_profit", CRORE),
                                   "net_income": num("net_profit", CRORE), "eps": num("eps"),
                                   "exceptional": None, "filed": None, "audited": None}
    if not recs:
        raise FactsError("%s has no rows" % path)
    return recs


# ---------------------------------------------------------------- analysis

def _yoy_match(recs, end, key, days=365, slack=10):
    target = _date(end) - _dt.timedelta(days=days)
    best = None
    for e, r in recs.items():
        gap = abs((_date(e) - target).days)
        if r.get(key) is not None and gap <= slack and (best is None or gap < best[0]):
            best = (gap, r[key])
    return best[1] if best else None


def analyse(recs, entity, quarters=6, basis=None, bank=False):
    """Every number in the report, as a dict."""
    ends = sorted(recs, reverse=True)[:quarters]
    rows = []
    for end in ends:
        r = recs[end]
        rev, oi, ni, eps = r["revenue"], r["operating_income"], r["net_income"], r["eps"]
        rows.append({
            "end": end, "fiscal": fiscal_label(end),
            "revenue": rev, "operating_income": oi, "net_income": ni,
            "eps_diluted": round(eps, 2) if eps is not None else None,
            "operating_margin": margin(oi, rev), "net_margin": margin(ni, rev),
            "revenue_yoy": pct(rev, _yoy_match(recs, end, "revenue")),
            "net_income_yoy": pct(ni, _yoy_match(recs, end, "net_income")),
            "eps_yoy": pct(eps, _yoy_match(recs, end, "eps")),
            "exceptional": r.get("exceptional") or None, "filed": r.get("filed"),
            "audited": r.get("audited"),
        })
    ttm = {}
    for key, out in (("revenue", "revenue"), ("net_income", "net_income"), ("eps", "eps_diluted")):
        have = sorted(e for e in recs if recs[e].get(key) is not None)[-4:]
        if len(have) == 4 and 250 < (_date(have[-1]) - _date(have[0])).days < 300:
            ttm[out] = sum(recs[e][key] for e in have)
    if "eps_diluted" in ttm:
        ttm["eps_diluted"] = round(ttm["eps_diluted"], 2)
    return {"entity": entity, "basis": basis, "bank": bank, "rows": rows, "ttm": ttm}


def stale_note(result, today=None):
    """A note when the newest quarter NSE returned looks too old to be the latest."""
    if not result["rows"]:
        return None
    latest = _date(result["rows"][0]["end"])
    days = ((today or _dt.date.today()) - latest).days
    if days > STALE_DAYS:
        return ("The newest quarter NSE returned ends %s, %d days ago. A newer result may exist: "
                "check %s before relying on this." % (latest.isoformat(), days, BY_HAND))
    return None


def changes(result):
    """Plain sentences: what changed in the latest quarter."""
    rows = result["rows"]
    if not rows:
        return []
    cur = rows[0]
    prev = rows[1] if len(rows) > 1 else None

    def money(v):
        return "n/a" if v is None else "Rs %s crore" % indian(crore(v))

    line = "Quarter ending %s (%s): revenue %s" % (cur["end"], cur["fiscal"], money(cur["revenue"]))
    if cur["revenue_yoy"] is not None:
        line += " (%+.1f%% vs a year earlier)" % cur["revenue_yoy"]
    line += ", net profit %s" % money(cur["net_income"])
    if cur["net_income_yoy"] is not None:
        line += " (%+.1f%%)" % cur["net_income_yoy"]
    if cur["eps_diluted"] is not None:
        line += ", diluted EPS Rs %.2f" % cur["eps_diluted"]
        if cur["eps_yoy"] is not None:
            line += " (%+.1f%%)" % cur["eps_yoy"]
    out = [line + "."]
    for key, name in (("operating_margin", "Operating margin"), ("net_margin", "Net margin")):
        if cur[key] is None:
            continue
        s = "%s %.1f%%" % (name, cur[key])
        if prev and prev[key] is not None:
            s += " (%+.1f points vs the quarter before)" % (cur[key] - prev[key])
        out.append(s + ".")
    if cur["exceptional"]:
        out.append("The quarter includes an exceptional item of Rs %s crore: net profit is not "
                   "a clean read of the business. Read the results note." % indian(crore(cur["exceptional"]), 1))
    if prev and cur["revenue"] is not None and prev["revenue"]:
        out.append("Revenue %+.1f%% vs the quarter before (many businesses are seasonal: "
                   "compare with a year earlier first)." % pct(cur["revenue"], prev["revenue"]))
    if cur.get("audited") and str(cur["audited"]).lower().startswith("un"):
        out.append("These results are unaudited (limited review), as most quarterly results are.")
    return out


# ---------------------------------------------------------------- results date

def results_meetings(board, calendar):
    """Board meetings about results, from both NSE lists: [(date, text, announced date or None)]."""
    found = {}
    for b in board or []:
        d = nse_date(b.get("bm_date"))
        text = "%s %s" % (b.get("bm_purpose") or "", b.get("bm_desc") or "")
        if d and re.search(r"financial result|results|quarter|half year|annual", text, re.I) \
                and not re.search(r"loss of share", text, re.I):
            found.setdefault(d, (d, (b.get("bm_desc") or b.get("bm_purpose") or "").strip(),
                                 nse_date(b.get("bm_timestamp"))))
    for c in calendar or []:
        d = nse_date(c.get("date"))
        text = "%s %s" % (c.get("purpose") or "", c.get("bm_desc") or "")
        if d and re.search(r"result", text, re.I):
            found.setdefault(d, (d, (c.get("bm_desc") or c.get("purpose") or "").strip(), None))
    return sorted(found.values())


def next_results(symbol, fetcher, today=None):
    """What NSE says about this company's next and last results meeting."""
    today = today or _dt.date.today()
    errors = []

    def get(url, name):
        try:
            return fetcher.json(url % urllib.parse.quote(symbol), name % symbol)
        except FactsError as exc:
            errors.append(str(exc))
            return []
    board = get(BOARD_URL, "board-meetings-%s.json")
    calendar = get(CALENDAR_URL, "event-calendar-%s.json")
    meetings = results_meetings(board, calendar)
    upcoming = [m for m in meetings if m[0] >= today]
    past = [m for m in meetings if m[0] < today]
    nxt = upcoming[0] if upcoming else None
    last = past[-1] if past else None
    out = {"symbol": symbol, "next": None, "last": None, "this_week": False, "errors": errors}
    if nxt:
        days = (nxt[0] - today).days
        out["next"] = {"date": nxt[0].isoformat(), "days": days, "what": nxt[1][:200],
                       "announced": nxt[2].isoformat() if nxt[2] else None}
        out["this_week"] = days <= THIS_WEEK_DAYS
    if last:
        out["last"] = {"date": last[0].isoformat(), "what": last[1][:200]}
    return out


def render_results(res):
    if res["next"]:
        n = res["next"]
        when = "TODAY" if n["days"] == 0 else "in %d day%s" % (n["days"], "" if n["days"] == 1 else "s")
        line = "%s: next results board meeting %s (%s)%s. %s" % (
            res["symbol"], n["date"], when, "  REPORTS THIS WEEK" if res["this_week"] else "", n["what"])
    else:
        line = "%s: NSE shows no upcoming results meeting yet." % res["symbol"]
        if res["last"]:
            line += " The last one was %s." % res["last"]["date"]
    if res["errors"]:
        line += "  (%s)" % res["errors"][0]
    elif not res["next"]:
        line += " That is not proof it is far away: companies announce the date shortly before the meeting."
    return line


# ---------------------------------------------------------------- output

def _c(v):
    return "-" if v is None else indian(crore(v))


def _p(v):
    return "-" if v is None else "%+.1f%%" % v if v else "0.0%"


def _pm(v):
    return "-" if v is None else "%.1f%%" % v


def render(symbol, result, results=None, note=None, errors=None):
    head = "%s (%s)%s. Rs crore except EPS (Rs). Source: NSE results XBRL." % (
        result["entity"] or symbol, symbol, ", " + result["basis"].lower() if result["basis"] else "")
    out = [head, ""]
    out.append("%-11s %-8s %11s %8s %7s %7s %10s %8s %7s" % (
        "quarter end", "fiscal", "revenue", "rev yoy", "oper", "net", "net profit", "EPS dil", "EPS yoy"))
    for r in result["rows"]:
        out.append("%-11s %-8s %11s %8s %7s %7s %10s %8s %7s" % (
            r["end"], r["fiscal"], _c(r["revenue"]), _p(r["revenue_yoy"]),
            _pm(r["operating_margin"]), _pm(r["net_margin"]), _c(r["net_income"]),
            "-" if r["eps_diluted"] is None else "%.2f" % r["eps_diluted"], _p(r["eps_yoy"])))
    t = result["ttm"]
    if t:
        out.append("")
        out.append("Last 4 quarters: revenue Rs %s crore, net profit Rs %s crore, diluted EPS %s." % (
            _c(t.get("revenue")), _c(t.get("net_income")),
            "Rs %.2f" % t["eps_diluted"] if t.get("eps_diluted") is not None else "-"))
    out.append("")
    out.append("What changed:")
    for line in changes(result):
        out.append("  - " + line)
    if result["bank"]:
        out.append("")
        out.append("Bank format: revenue is total income and 'oper' is profit before provisions.")
    if results is not None:
        out.append("")
        out.append(render_results(results))
    for e in errors or []:
        out.append("")
        out.append("NOTE: " + e)
    if note:
        out.append("")
        out.append("NOTE: " + note)
    return "\n".join(out) + "\n"


def metrics_row(symbol, result):
    rows = result["rows"]
    cur = rows[0] if rows else {}
    t = result["ttm"]
    return {"ticker": symbol, "name": result["entity"], "basis": result["basis"],
            "period_end": cur.get("end"), "revenue_ttm_inr": t.get("revenue"),
            "net_income_ttm_inr": t.get("net_income"), "eps_ttm": t.get("eps_diluted"),
            "revenue_growth_yoy": cur.get("revenue_yoy"), "eps_growth_yoy": cur.get("eps_yoy"),
            "net_income_growth_yoy": cur.get("net_income_yoy"),
            "operating_margin": cur.get("operating_margin"), "net_margin": cur.get("net_margin"),
            "source": "NSE results XBRL"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("tickers", nargs="*", help="NSE symbols, e.g. RELIANCE TCS M&M")
    ap.add_argument("--quarters", type=int, default=6)
    ap.add_argument("--standalone", action="store_true", help="use standalone, not consolidated, results")
    ap.add_argument("--results-date", action="store_true", help="only the next results board meeting")
    ap.add_argument("--no-calendar", action="store_true", help="skip the next-results lookup in a full report")
    ap.add_argument("--csv", metavar="FILE", help="quarters you typed in (Rs crore), instead of NSE")
    ap.add_argument("--name", help="company name for --csv")
    ap.add_argument("--metrics", metavar="FILE", help="merge a row per symbol into this JSON")
    ap.add_argument("--offline", metavar="DIR")
    ap.add_argument("--today", help="ISO date, for reproducible runs")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    if not args.tickers and not args.csv:
        ap.print_help()
        return 2
    today = _date(args.today) if args.today else _dt.date.today()
    fetcher = Fetcher(offline=args.offline)
    results, rows, failed = [], [], 0

    if args.csv:
        try:
            result = analyse(records_from_csv(args.csv), args.name or os.path.basename(args.csv),
                             args.quarters, basis="as typed")
        except FactsError as exc:
            print("facts: %s" % exc, file=sys.stderr)
            return 2
        note = stale_note(result, today)
        results.append({"ticker": args.name or "CSV", "result": result, "changes": changes(result), "note": note})
        if not args.json:
            sys.stdout.write(render(args.name or "csv", result, note=note))
        if args.json:
            print(json.dumps(results, indent=2))
        return 0

    for t in args.tickers:
        sym = symbol_of(t)
        if args.results_date:
            res = next_results(sym, fetcher, today)
            results.append(res)
            if not args.json:
                print(render_results(res))
            continue
        try:
            recs, entity, basis, bank, errors = records_from_nse(sym, fetcher, args.quarters, args.standalone)
            result = analyse(recs, entity, args.quarters, basis, bank)
        except FactsError as exc:
            print("facts: %s: %s" % (sym, exc), file=sys.stderr)
            failed += 1
            continue
        nxt = None if args.no_calendar else next_results(sym, fetcher, today)
        note = stale_note(result, today)
        results.append({"ticker": sym, "result": result, "next_results": nxt,
                        "changes": changes(result), "note": note, "errors": errors})
        rows.append(metrics_row(sym, result))
        if not args.json:
            sys.stdout.write(render(sym, result, nxt, note, errors))
            sys.stdout.write("\n")
    if args.json:
        print(json.dumps(results, indent=2))
    if args.metrics and rows:
        existing = {}
        if os.path.isfile(args.metrics):
            with open(args.metrics, encoding="utf-8") as fh:
                existing = {r["ticker"]: r for r in json.load(fh).get("companies", [])}
        for r in rows:
            existing[r["ticker"]] = r
        folder = os.path.dirname(args.metrics)
        if folder:
            os.makedirs(folder, exist_ok=True)
        with open(args.metrics, "w", encoding="utf-8") as fh:
            json.dump({"as_of": today.isoformat(),
                       "companies": sorted(existing.values(), key=lambda r: r["ticker"])},
                      fh, indent=2)
            fh.write("\n")
        if not args.json:
            print("wrote %s (%d companies)" % (args.metrics, len(existing)))
    if args.results_date:
        return 0 if results else 2
    return 0 if results and not failed else (1 if results else 2)


if __name__ == "__main__":
    sys.exit(main())
