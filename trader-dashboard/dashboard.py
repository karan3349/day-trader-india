#!/usr/bin/env python3
"""A local web dashboard for the day-trading pack. Standard library only.

    python3 dashboard.py                      # reads ./trader, serves http://127.0.0.1:8765
    python3 dashboard.py --trader-dir PATH    # another trader/ folder
    python3 dashboard.py --demo               # realistic sample data (RELIANCE, TCS, SBIN), no trader/ folder needed
    python3 dashboard.py --port 9000

It reads the files the other skills write (nothing is fetched from the internet):
  trader/watchlist.json    trader-scanner      trader/entry.json        trader-entry
  trader/plan.json         trader-exit         trader/timemachine.json  trader-timemachine
  trader/orders.json       trader-budget       trader/state/risk.json   trader-risk
  trader/state/broker.json trader-broker       trader/alerts.json       trader-alerts rules
  trader/state/alerts.json trader-alerts       trader/prices.json       trader-alerts quotes
  trader/news.json         optional: python3 trader-news/news.py --json > trader/news.json
  trader/config.json       your limits and the paper flag
  trader/portfolio.json    read-only Angel One portfolio, written by angel_portfolio.py (this folder)

The Portfolio tab shows holdings, F&O positions, margin and P&L from trader/portfolio.json. Its
"Refresh from Angel One" button runs angel_portfolio.py in this process, only when ANGEL_API_KEY,
ANGEL_CLIENT_CODE, ANGEL_PIN and ANGEL_TOTP_SECRET are all set; that script makes read calls only,
never an order.

It is read-only except for ONE thing: the "Approve order" button. That button sends
nothing to a broker. It records your typed yes in trader/state/broker.json by calling
trader-broker's own ticket.py (cmd_approve), the same record "ticket.py approve" writes.
The button needs trader-risk's PASS for that exact order today, the word YES and the
order's fingerprint typed by you. Placing the order is still /trader-broker's job.

Safety: binds to 127.0.0.1 only, rejects any Host header that is not localhost, sends no
CORS headers, needs a per-run token on the one POST, and escapes every text it renders
(news headlines are untrusted). Education and tooling, not financial advice.
"""

import argparse
import contextlib
import datetime
import hashlib
import http.server
import importlib.util
import io
import json
import os
import secrets
import shutil
import sys
import tempfile
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DEFAULT_PORT = 8765
LOCAL_HOSTS = ("127.0.0.1", "localhost", "[::1]")
IST = datetime.timedelta(hours=5, minutes=30)
MAX_BODY = 4096
NEWS_LIMIT = 30
WATCH_LIMIT = 15
PORTFOLIO_LIMIT = 200
ANGEL_ENV = ("ANGEL_API_KEY", "ANGEL_CLIENT_CODE", "ANGEL_PIN", "ANGEL_TOTP_SECRET")
DEFAULT_CAPITAL = 50000.0  # total trading capital in rupees unless trader/config.json says otherwise


# ---------------------------------------------------------------- small helpers

def load_module(folder, name):
    """Load a sibling skill's script (the folder names have hyphens)."""
    path = os.path.join(ROOT, folder, name + ".py")
    spec = importlib.util.spec_from_file_location("dash_" + name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def read_json(path):
    """A JSON file or None; a missing or broken file never raises."""
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def write_json(path, doc):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2)
        fh.write("\n")


def as_dict(x):
    return x if isinstance(x, dict) else {}


def as_list(x):
    return x if isinstance(x, list) else []


def num(x):
    try:
        v = float(str(x).replace(",", ""))
    except (TypeError, ValueError):
        return None
    return v if v == v and abs(v) != float("inf") else None


def now_utc():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0, tzinfo=None)


def ist_today(utc):
    return (utc + IST).date().isoformat()


def epoch_ms(utc):
    return int((utc - datetime.datetime(1970, 1, 1)).total_seconds() * 1000)


# ---------------------------------------------------------------- the trader/ folder

class Folder(object):
    """The paths of one trader/ folder."""

    def __init__(self, root):
        self.root = root

    def p(self, *parts):
        return os.path.join(self.root, *parts)

    @property
    def orders(self):
        return self.p("orders.json")

    @property
    def config(self):
        return self.p("config.json")

    @property
    def risk(self):
        return self.p("state", "risk.json")

    @property
    def broker(self):
        return self.p("state", "broker.json")


def market_clock(alerts_mod, utc):
    """Market status from trader-alerts' NSE clock plus a countdown to the next open or close."""
    if alerts_mod is None:
        return {"available": False}
    try:
        st = dict(alerts_mod.market_status(utc))
    except Exception as e:  # a broken clock must not take the page down
        return {"available": False, "error": str(e)}
    local = utc + IST
    target = None
    try:
        if st.get("open") and st.get("closes"):
            h, m = [int(v) for v in st["closes"].split(":")]
            target = datetime.datetime.combine(local.date(), datetime.time(h, m))
            st["countdown_label"] = "closes in"
        elif st.get("next_open"):
            day, hm = st["next_open"].split(" ")
            h, m = [int(v) for v in hm.split(":")]
            y, mo, d = [int(v) for v in day.split("-")]
            target = datetime.datetime(y, mo, d, h, m)
            st["countdown_label"] = "opens in"
        elif st.get("opens") and not st.get("open"):
            st["countdown_label"] = "opens in"
    except (ValueError, KeyError):
        target = None
    st["countdown_secs"] = max(0, int((target - local).total_seconds())) if target else None
    st["available"] = True
    st["now_epoch_ms"] = epoch_ms(utc)
    return st


def watchlist_view(doc):
    doc = as_dict(doc)
    hits = [h for h in as_list(doc.get("hits")) if isinstance(h, dict)]
    for h in hits:  # a spark is optional: the scanner does not save closes unless a file adds them
        sp = [num(v) for v in as_list(h.get("spark"))]
        h["spark"] = [v for v in sp if v is not None][-40:] or None
    return {"mode": doc.get("mode"), "as_of": doc.get("as_of"), "universe": doc.get("universe"),
            "scanned": doc.get("scanned"), "count": len(hits), "hits": hits[:WATCH_LIMIT]} if doc else None


def plan_view(doc):
    doc = as_dict(doc)
    if not doc:
        return None
    keys = ("symbol", "setup", "date", "entry", "entry_time", "stop", "stop_label", "target", "target_label",
            "target_r", "risk_per_share", "reward_risk", "flat_by", "opening_range")
    return {k: doc.get(k) for k in keys}


def entry_view(doc):
    doc = as_dict(doc)
    if not doc:
        return None
    keys = ("symbol", "setup", "date", "status", "time", "price", "level", "opening_range", "interval",
            "checked_at", "reason")
    return {k: doc.get(k) for k in keys}


def timemachine_view(doc):
    doc = as_dict(doc)
    mc = as_dict(doc.get("mc"))
    if not mc:
        return None
    hist = as_dict(doc.get("history"))
    trades = [t for t in as_list(hist.get("trades")) if isinstance(t, dict)]
    outcomes = {"target": 0, "stop": 0, "close": 0}
    for t in trades:
        outcomes[t.get("outcome") if t.get("outcome") in outcomes else "close"] += 1
    keys = ("replays", "p_target", "p_stop", "p_neither", "p_green", "avg_R", "median_close", "p5_close",
            "p95_close", "until", "seed")
    out = {k: mc.get(k) for k in keys}
    out["wave"] = wave_for(mc)
    out.update({"symbol": as_dict(doc.get("plan")).get("symbol") or as_dict(doc.get("data")).get("symbol"),
                "verdict": doc.get("verdict"), "notes": [str(n) for n in as_list(doc.get("verdict_notes"))],
                "history": {"sessions": hist.get("sessions"), "triggered": hist.get("triggered", len(trades)),
                            "outcomes": outcomes, "note": hist.get("note")}})
    return out


def risk_for(risk, fp):
    for r in as_list(as_dict(risk).get("results")):
        if isinstance(r, dict) and r.get("fingerprint") == fp:
            return r
    return None


def orders_view(folder, ticket_mod, today):
    """Every proposed order with its risk verdict, the broker status and the ticket."""
    doc = read_json(folder.orders)
    orders = as_list(as_dict(doc).get("orders", doc))
    orders = [o for o in orders if isinstance(o, dict)]
    if not orders:
        return None
    cfg = as_dict(read_json(folder.config))
    risk = read_json(folder.risk)
    state = as_dict(read_json(folder.broker))
    plan_doc = as_dict(read_json(folder.p("plan.json")))
    today_risk = as_dict(as_dict(risk).get("today"))
    out = []
    for i, o in enumerate(orders, 1):
        plan = as_dict(o.get("plan"))
        plan = plan if plan.get("entry_time") else dict(plan_doc, **plan)
        qty = num(o.get("qty"))
        entry = num(plan.get("entry")) or num(o.get("limit_price"))
        item = {"index": i, "symbol": o.get("symbol"), "side": o.get("side"), "qty": o.get("qty"),
                "type": o.get("type"), "order_class": o.get("order_class"),
                "stop": num(o.get("stop_loss_stop_price")) or num(plan.get("stop")),
                "target": num(o.get("take_profit_limit_price")) or num(plan.get("target")),
                "entry": entry, "value": round(qty * entry, 2) if qty and entry else None,
                "max_loss": num(plan.get("max_loss")), "risk_per_share": num(plan.get("risk_per_share")),
                "why": o.get("why"), "fingerprint": None, "ready": False, "status": "unknown",
                "plain": None, "tool_input": None, "after_fill": [], "paper": bool(cfg.get("paper", True)),
                "verdict": None, "reasons": [], "warnings": [], "info": []}
        if ticket_mod is not None:
            try:
                t = ticket_mod.ticket_json(o, i, cfg, risk, state, today)
                item.update({"fingerprint": t["fingerprint"], "ready": bool(t["ready"]), "status": t["status"],
                             "plain": t["plain"], "tool_input": t["tool_input"], "after_fill": t["after_fill"],
                             "paper": t["paper"], "max_loss": t["max_loss"] if t["max_loss"] is not None
                             else item["max_loss"]})
            except Exception as e:  # one odd order must not hide the others
                item["status"] = "cannot build the ticket: %s" % e
                try:
                    item["fingerprint"] = ticket_mod.fingerprint(o)
                except Exception:
                    pass
        else:
            item["status"] = "trader-broker/ticket.py could not be loaded"
        rv = risk_for(risk, item["fingerprint"]) if item["fingerprint"] else None
        if rv:
            item.update({"verdict": rv.get("verdict"), "reasons": [str(x) for x in as_list(rv.get("reasons"))],
                         "warnings": [str(x) for x in as_list(rv.get("warnings"))],
                         "info": [str(x) for x in as_list(rv.get("info"))]})
        item["checks"] = checks_for(item, cfg, plan or plan_doc, today_risk, num(plan_doc.get("reward_risk")))
        out.append(item)
    r = as_dict(risk)
    return {"created_at": as_dict(doc).get("created_at"), "orders": out,
            "risk": {"date": r.get("date"), "now_ist": r.get("now_ist"), "pass": r.get("pass"),
                     "block": r.get("block"), "warnings": [str(x) for x in as_list(r.get("warnings"))],
                     "today": as_dict(r.get("today")), "stale": bool(r) and r.get("date") != today} if r else None}


def alerts_view(folder):
    rules = [r for r in as_list(as_dict(read_json(folder.p("alerts.json"))).get("rules")) if isinstance(r, dict)]
    state = as_dict(read_json(folder.p("state", "alerts.json")))
    rung = as_dict(state.get("rung"))
    if not rules:
        return None
    out = []
    for r in rules:
        if r.get("price") is not None:
            level = {"kind": "price", "value": num(r.get("price"))}
        elif r.get("pct") is not None:
            level = {"kind": "pct", "value": num(r.get("pct"))}
        else:
            level = {"kind": "text", "value": r.get("at") or ""}
        out.append({"id": r.get("id"), "symbol": r.get("symbol"), "type": r.get("type"), "level": level,
                    "date": r.get("date"), "note": r.get("note"), "rang": rung.get(r.get("id"))})
    return {"rules": out, "last_check": state.get("last_check")}


def prices_view(doc):
    doc = as_dict(doc)
    prices = {k: num(v) for k, v in as_dict(doc.get("prices")).items() if num(v) is not None}
    if not prices:
        return None
    prev = {}
    for k, d in as_dict(doc.get("detail")).items():
        pc = num(as_dict(d).get("prev_close"))
        if pc and k in prices:
            prev[k] = round(100.0 * (prices[k] / pc - 1), 2)
    return {"as_of": doc.get("as_of"), "prices": prices, "change_pct": prev}


def news_view(doc):
    items = as_list(as_dict(doc).get("items", doc))
    out = []
    for n in items:
        if not isinstance(n, dict):
            continue
        title = n.get("title") or n.get("headline")
        if not title:
            continue
        tags = n.get("tags")
        out.append({"title": str(title), "ticker": n.get("ticker") or n.get("symbol"),
                    "tags": [str(t) for t in as_list(tags)], "time": n.get("time") or n.get("published"),
                    "link": n.get("link") or n.get("url"), "important": bool(n.get("important"))})
    return {"items": out[:NEWS_LIMIT], "count": len(out)} if out else None


def config_view(cfg):
    cfg = as_dict(cfg)
    if not cfg:
        return None
    keys = ("paper", "broker", "capital", "cash", "max_total_capital_inr", "max_loss_per_trade_usd", "max_daily_loss_usd",
            "max_trades_per_day", "min_reward_risk", "no_entries_before", "no_entries_after", "flat_by")
    return {k: cfg.get(k) for k in keys if k in cfg}


def angel_env_ready(environ=None):
    """Whether all four Angel One variables are set. Only the fact is reported, never a value."""
    environ = os.environ if environ is None else environ
    return all(environ.get(k) for k in ANGEL_ENV)


def capital_limit(cfg):
    v = num(as_dict(cfg).get("max_total_capital_inr"))
    return v if v and v > 0 else DEFAULT_CAPITAL


def numdict(d):
    return dict((str(k), num(v)) for k, v in as_dict(d).items() if num(v) is not None)


def capital_view(holdings, positions, summary, limit):
    """Capital used against the limit: what you paid for the holdings plus the cost of open positions.
    Margin is not added (it is shown on its own), so a short option can use more than this says."""
    hold = summary.get("invested")
    if hold is None:
        hold = sum(h["invested"] or 0.0 for h in holdings)
    cost = sum(abs(p["quantity"]) * p["net_price"] for p in positions
               if p["open"] and p["quantity"] is not None and p["net_price"] is not None)
    used = hold + cost
    return {"limit": limit, "used": round(used, 2), "holdings_cost": round(hold, 2), "positions_cost": round(cost, 2),
            "pct": round(100.0 * used / limit, 1) if limit else None, "over": bool(limit and used > limit)}


def portfolio_view(doc, mtime=None, limit=DEFAULT_CAPITAL):
    """trader/portfolio.json, cleaned for the page. None when there is no usable file."""
    doc = as_dict(doc)
    if not doc or not (doc.get("summary") or doc.get("sip") or doc.get("margin") or doc.get("holdings")):
        return None
    sm = as_dict(doc.get("summary"))
    summary = dict((k, num(sm.get(k))) for k in ("invested", "current_value", "pnl", "pnl_pct", "day_change",
                                                 "fno_realised_pnl", "fno_unrealised_pnl", "holdings_count",
                                                 "priced_holdings", "open_fno_positions"))

    def pos(x):
        x = as_dict(x)
        return {"symbol": str(x.get("symbol") or ""), "segment": x.get("segment"), "exchange": x.get("exchange"),
                "product": x.get("product"), "quantity": num(x.get("quantity")), "net_price": num(x.get("net_price")),
                "ltp": num(x.get("ltp")), "realised_pnl": num(x.get("realised_pnl")),
                "unrealised_pnl": num(x.get("unrealised_pnl")), "open": bool(x.get("open"))}

    holdings = []
    for h in as_list(doc.get("holdings"))[:PORTFOLIO_LIMIT]:
        h = as_dict(h)
        if not h.get("symbol"):
            continue
        holdings.append({"symbol": str(h.get("symbol")), "quantity": num(h.get("quantity")),
                         "average_price": num(h.get("average_price")), "ltp": num(h.get("ltp")),
                         "invested": num(h.get("invested")), "current_value": num(h.get("current_value")),
                         "pnl": num(h.get("pnl")), "pnl_pct": num(h.get("pnl_pct"))})
    positions = as_dict(doc.get("positions"))
    m = as_dict(doc.get("margin"))
    margin = None
    if m:
        margin = dict((k, num(m.get(k))) for k in ("clear_cash", "net_margin_used", "collateral_available", "net",
                                                   "intraday_payin", "limit_margin", "m2m_unrealised", "m2m_realised"))
        margin["fno"] = numdict(m.get("fno"))
        margin["equity"] = numdict(m.get("equity"))
    sip = as_dict(doc.get("sip"))
    sip_out = None
    if sip.get("funds"):
        sip_out = {"label": str(sip.get("label") or "imported, not live"), "source_file": sip.get("source_file"),
                   "imported_at": sip.get("imported_at"), "totals": numdict(sip.get("totals")),
                   "funds": [{"scheme": str(as_dict(x).get("scheme") or ""), "invested": num(as_dict(x).get("invested")),
                              "current_value": num(as_dict(x).get("current_value")),
                              "sip_amount": num(as_dict(x).get("sip_amount")),
                              "frequency": as_dict(x).get("frequency")} for x in as_list(sip.get("funds"))[:60]]}
    errors = []
    for sec, msgs in as_dict(doc.get("errors")).items():
        for msg in as_list(msgs):
            errors.append("%s: %s" % (sec, msg))
    return {"fetched_at": doc.get("fetched_at"), "file_ms": int(mtime * 1000) if mtime else None,
            "summary": summary, "holdings": holdings,
            "cash_positions": [pos(x) for x in as_list(positions.get("cash"))[:PORTFOLIO_LIMIT]],
            "fno": [pos(x) for x in as_list(positions.get("fno"))[:PORTFOLIO_LIMIT]],
            "margin": margin, "sip": sip_out, "sip_note": doc.get("sip_note"),
            "exchanges": [str(x) for x in as_list(as_dict(doc.get("profile")).get("exchanges"))],
            "capital": capital_view(holdings, [pos(x) for x in as_list(positions.get("cash"))] +
                                    [pos(x) for x in as_list(positions.get("fno"))], summary, limit),
            "errors": errors[:12], "notes": [str(n) for n in as_list(doc.get("notes"))[:6]]}


AGENTS = [("scanner", "Scanner"), ("news", "News"), ("entry", "Entry"), ("exit", "Exit"),
          ("timemachine", "Time Machine"), ("budget", "Budget"), ("risk", "Risk"), ("broker", "Broker"),
          ("alerts", "Alerts"), ("analyst", "Analyst")]
PIPELINE = ["scanner", "news", "entry", "exit", "timemachine", "budget", "risk", "broker"]
AGENT_FILES = {
    "scanner": ["watchlist.json"], "news": ["news.json"], "entry": ["entry.json"], "exit": ["plan.json"],
    "timemachine": ["timemachine.json"], "budget": ["orders.json"], "risk": [os.path.join("state", "risk.json")],
    "broker": [os.path.join("state", "broker.json")],
    "alerts": ["alerts.json", os.path.join("state", "alerts.json"), "prices.json"], "analyst": ["metrics.json"]}
FRESH_SECS = 60  # a file written in the last minute: that agent is working right now


def mtime_of(folder, rels):
    best = None
    for rel in rels:
        try:
            m = os.path.getmtime(folder.p(rel))
        except OSError:
            continue
        best = m if best is None or m > best else best
    return best


def analyst_view(doc):
    items = as_list(as_dict(doc).get("companies", doc))
    out = []
    for c in items:
        c = as_dict(c)
        if not c.get("ticker"):
            continue
        out.append({"ticker": str(c.get("ticker")), "name": c.get("name"), "period_end": c.get("period_end"),
                    "currency": c.get("currency"), "revenue_ttm": num(c.get("revenue_ttm")),
                    "net_income_ttm": num(c.get("net_income_ttm")), "eps_ttm": num(c.get("eps_ttm")),
                    "revenue_growth_yoy": num(c.get("revenue_growth_yoy")), "eps_growth_yoy": num(c.get("eps_growth_yoy")),
                    "net_margin": num(c.get("net_margin")), "operating_margin": num(c.get("operating_margin")),
                    "gross_margin": num(c.get("gross_margin"))})
    return {"as_of": as_dict(doc).get("as_of"), "companies": out[:12]} if out else None


def wave_for(tm):
    """A bell-shaped outcome curve from the median and the 5th/95th percentile: an approximation, labelled so."""
    mu, lo, hi = num(tm.get("median_close")), num(tm.get("p5_close")), num(tm.get("p95_close"))
    if mu is None or lo is None or hi is None or hi <= lo:
        return None
    sigma = (hi - lo) / 3.29
    x0, x1 = mu - 3.5 * sigma, mu + 3.5 * sigma
    ys = []
    for i in range(41):
        x = x0 + (x1 - x0) * i / 40.0
        ys.append(round(2.718281828 ** (-0.5 * ((x - mu) / sigma) ** 2), 4))
    return {"x0": round(x0, 2), "x1": round(x1, 2), "ys": ys, "median": mu, "p5": lo, "p95": hi}


def minutes_of(text):
    """'10:15 AM', '15:00' or '09:30' -> minutes after midnight, or None."""
    t = str(text or "").strip().upper()
    pm = t.endswith("PM")
    am = t.endswith("AM")
    t = t.replace("AM", "").replace("PM", "").strip()
    try:
        h, m = [int(v) for v in t.split(":")[:2]]
    except ValueError:
        return None
    if pm and h < 12:
        h += 12
    if am and h == 12:
        h = 0
    return h * 60 + m


def checks_for(item, cfg, plan, today_risk, rr_hint):
    """The limits trader-risk applies, read back for one order. The verdict itself is trader-risk's."""
    out = []
    lim = num(cfg.get("max_loss_per_trade_usd"))
    day = num(cfg.get("max_daily_loss_usd"))
    out.append({"label": "Stop loss is set", "ok": item["stop"] is not None,
                "detail": "stop %s" % item["stop"] if item["stop"] is not None else "no stop"})
    if lim is not None and item["max_loss"] is not None:
        out.append({"label": "Loss at the stop fits the per-trade limit", "ok": item["max_loss"] <= lim + 0.005,
                    "detail": "Rs %.2f of Rs %.2f" % (item["max_loss"], lim)})
    rr = None
    if item["entry"] and item["stop"] and item["target"] and item["entry"] > item["stop"]:
        rr = (item["target"] - item["entry"]) / (item["entry"] - item["stop"])
    rr = rr if rr is not None else rr_hint
    minrr = num(cfg.get("min_reward_risk"))
    if rr is not None and minrr is not None:
        out.append({"label": "Reward to risk meets your minimum", "ok": rr >= minrr - 0.005,
                    "detail": "%.2f R against a minimum of %.2f" % (rr, minrr)})
    if day is not None and item["max_loss"] is not None:
        used = (num(today_risk.get("loss_at_risk")) or 0.0) + item["max_loss"]
        out.append({"label": "Day risk stays inside the daily loss limit", "ok": used <= day + 0.005,
                    "detail": "Rs %.2f of Rs %.2f" % (used, day)})
    mt = num(cfg.get("max_trades_per_day"))
    if mt is not None and today_risk.get("entries_placed") is not None:
        out.append({"label": "Trades today under your cap", "ok": (num(today_risk.get("entries_placed")) or 0) < mt,
                    "detail": "%s placed, cap %d" % (today_risk.get("entries_placed"), int(mt))})
    et, lo, hi = minutes_of(as_dict(plan).get("entry_time")), minutes_of(cfg.get("no_entries_before")), \
        minutes_of(cfg.get("no_entries_after"))
    if et is not None and lo is not None and hi is not None:
        out.append({"label": "Entry is inside your entry window", "ok": lo <= et <= hi,
                    "detail": "%s, window %s to %s" % (plan.get("entry_time"), cfg.get("no_entries_before"),
                                                       cfg.get("no_entries_after"))})
    return out


def flat_countdown(cfg, utc):
    fb = minutes_of(cfg.get("flat_by")) if cfg else None
    if fb is None:
        fb = 15 * 60 + 15
    local = utc + IST
    now_min = local.hour * 60 + local.minute + local.second / 60.0
    secs = int((fb - now_min) * 60)
    open_min = 9 * 60 + 15
    span = max(1, fb - open_min) * 60
    return {"flat_by": "%02d:%02d" % (fb // 60, fb % 60), "secs": max(0, secs), "past": secs <= 0,
            "fraction": max(0.0, min(1.0, secs / float(span)))}


def agents_view(folder, s, utc):
    now = epoch_ms(utc) / 1000.0
    o = s.get("orders")
    items = o["orders"] if o else []
    risk = o["risk"] if o else None
    w, n, e, p, t = s.get("watchlist"), s.get("news"), s.get("entry"), s.get("plan"), s.get("timemachine")
    a, an, cfg = s.get("alerts"), s.get("analyst"), s.get("config") or {}
    out = {}

    def mk(key, state, line, short):
        mt = mtime_of(folder, AGENT_FILES[key])
        age = None if mt is None else max(0, int(now - mt))
        if state == "done" and age is not None and age < FRESH_SECS:
            state, line = "working", "just wrote its file: " + line
        out[key] = {"key": key, "name": dict(AGENTS)[key], "state": state, "line": line, "short": short,
                    "mtime_ms": int(mt * 1000) if mt else None, "age_secs": age}

    if w:
        mk("scanner", "done", "%d hits (%s), %s" % (w["count"], w.get("mode") or "scan", w.get("as_of") or "no date"),
           "%d hits" % w["count"])
    else:
        mk("scanner", "nodata", "no watchlist yet (run /trader-scanner)", "no data")
    if n:
        imp = sum(1 for i in n["items"] if i["important"])
        mk("news", "done", "%d headlines, %d flagged important" % (n["count"], imp), "%d items" % n["count"])
    else:
        mk("news", "nodata", "no news file yet (python3 trader-news/news.py --json > trader/news.json)", "no data")
    if e:
        st = str(e.get("status") or "unknown")
        if st == "triggered":
            mk("entry", "done", "%s triggered at %s, price %s" % (e.get("symbol"), e.get("time"), e.get("price")),
               "triggered")
        elif st == "waiting":
            mk("entry", "working", "%s waiting for the breakout" % e.get("symbol"), "waiting")
        else:
            mk("entry", "idle", "%s: %s" % (e.get("symbol"), st), st[:14])
    else:
        mk("entry", "nodata", "no entry check yet (run /trader-entry)", "no data")
    if p:
        mk("exit", "done", "%s stop %s, target %s (%sR)" % (p.get("symbol"), p.get("stop"), p.get("target"),
                                                              p.get("target_r")), "%sR plan" % p.get("target_r"))
    else:
        mk("exit", "nodata", "no plan yet (run /trader-exit)", "no data")
    if t:
        mk("timemachine", "done", "target first %s, stop first %s over %s replays" % (
            pct1(t.get("p_target")), pct1(t.get("p_stop")), t.get("replays")),
           "%s / %s" % (pct1(t.get("p_target")), pct1(t.get("p_stop"))))
    else:
        mk("timemachine", "nodata", "no simulation yet (run /trader-timemachine)", "no data")
    if items:
        mk("budget", "done", "%d order(s) sized, nothing placed" % len(items), "%d order(s)" % len(items))
    else:
        mk("budget", "nodata", "no sized order yet (run /trader-budget)", "no data")
    if not risk:
        mk("risk", "nodata", "not checked yet (run /trader-risk)", "no data")
    elif risk.get("stale"):
        mk("risk", "idle", "the check is from %s, not today" % risk.get("date"), "stale")
    elif (risk.get("block") or 0) > 0:
        mk("risk", "blocked", "%s PASS, %s BLOCK" % (risk.get("pass"), risk.get("block")),
           "%s PASS %s BLOCK" % (risk.get("pass"), risk.get("block")))
    else:
        mk("risk", "done", "%s PASS, %s BLOCK" % (risk.get("pass"), risk.get("block")), "%s PASS" % risk.get("pass"))
    ready = [i for i in items if i.get("ready")]
    done_b = [i for i in items if str(i.get("status", "")).startswith(("APPROVED", "DONE"))]
    if ready:
        mk("broker", "waiting", "%s waiting for your yes" % ", ".join(str(i["symbol"]) for i in ready), "your yes")
    elif done_b:
        mk("broker", "done", "%d order(s) recorded" % len(done_b), "%d recorded" % len(done_b))
    elif items:
        mk("broker", "idle", "no order is ready (risk has not passed one)", "idle")
    else:
        mk("broker", "nodata", "no order to show yet", "no data")
    if a:
        rang = sum(1 for r in a["rules"] if r.get("rang"))
        mk("alerts", "done", "%d rules, %d rang" % (len(a["rules"]), rang), "%d armed" % (len(a["rules"]) - rang))
    else:
        mk("alerts", "nodata", "no alert rules yet (run /trader-alerts)", "no data")
    if an:
        mk("analyst", "done", "%d companies, as of %s" % (len(an["companies"]), an.get("as_of") or "n/a"),
           "%d cos" % len(an["companies"]))
    else:
        mk("analyst", "nodata", "no analysis file yet (trader/metrics.json)", "no data")
    return [out[k] for k, _ in AGENTS]


def pct1(x):
    v = num(x)
    return "n/a" if v is None else "%.0f%%" % (100 * v)


def pipeline_view(agents):
    by = dict((a["key"], a) for a in agents)
    stages = [{"key": k, "name": by[k]["name"], "state": by[k]["state"]} for k in PIPELINE]
    active = None
    for wanted in ("waiting", "blocked", "working", "done"):  # the furthest stage in the most urgent state
        idx = [i for i, st in enumerate(stages) if st["state"] == wanted]
        if idx:
            active = idx[-1]
            break
    return {"stages": stages, "active": active}


def kpis_view(s, utc):
    o, cfg, p = s.get("orders"), s.get("config") or {}, s.get("plan") or {}
    risk = (o or {}).get("risk") or {}
    today = as_dict(risk.get("today"))
    placed = int(num(today.get("entries_placed")) or 0)
    pending = sum((i.get("max_loss") or 0) for i in (o or {}).get("orders", []) if i.get("ready"))
    at_risk = (num(today.get("loss_at_risk")) or 0.0) + pending
    day = num(cfg.get("max_daily_loss_usd"))
    rr = num(p.get("reward_risk"))
    return {"trades_today": placed, "max_trades": num(cfg.get("max_trades_per_day")), "at_risk": round(at_risk, 2),
            "pending_risk": round(pending, 2), "daily_limit": day,
            "used_pct": round(100.0 * at_risk / day, 1) if day else None, "reward_risk": rr,
            "min_reward_risk": num(cfg.get("min_reward_risk")), "flat": flat_countdown(cfg, utc)}


def trade_view(s, pipeline):
    p = s.get("plan")
    if not p:
        return None
    stage = None
    if pipeline["active"] is not None:
        stage = pipeline["stages"][pipeline["active"]]
    return {"symbol": p.get("symbol"), "entry": p.get("entry"), "stop": p.get("stop"), "target": p.get("target"),
            "stage": stage, "setup": p.get("setup")}


def log_view(folder, s, utc, agents):
    rows = []
    by = dict((a["key"], a) for a in agents)
    for key, _ in AGENTS:
        for rel in AGENT_FILES[key]:
            try:
                m = os.path.getmtime(folder.p(rel))
            except OSError:
                continue
            rows.append({"agent": key, "file": rel.replace(os.sep, "/"), "ms": int(m * 1000),
                         "text": by[key]["line"]})
    pf = s.get("portfolio")
    if pf and pf.get("file_ms"):
        sm = pf["summary"]
        rows.append({"agent": "portfolio", "file": "portfolio.json", "ms": pf["file_ms"],
                     "text": "Angel One portfolio, read-only: %s holdings, %s F&O open" % (
                         int(sm.get("holdings_count") or 0), int(sm.get("open_fno_positions") or 0))})
    state = as_dict(read_json(folder.broker))
    for rec in as_list(state.get("orders"))[-10:]:
        rec = as_dict(rec)
        try:
            at = datetime.datetime.strptime(str(rec.get("at"))[:19], "%Y-%m-%dT%H:%M:%S")
        except ValueError:
            continue
        rows.append({"agent": "broker", "file": "state/broker.json", "ms": epoch_ms(at - IST),
                     "text": "%s: %s" % (rec.get("status"), rec.get("plain") or rec.get("symbol"))})
    rows.sort(key=lambda r: -r["ms"])
    return rows[:40]


def build_state(folder, mods, demo=False, utc=None):
    """Everything the page shows. Each section is None when its file is missing or unreadable."""
    utc = utc or now_utc()
    today = ist_today(utc)
    s = {
        "generated_ist": (utc + IST).strftime("%Y-%m-%d %H:%M:%S"),
        "today": today,
        "demo": demo,
        "trader_dir": "(demo data)" if demo else folder.root,
        "clock": market_clock(mods.get("alerts"), utc),
        "config": config_view(read_json(folder.config)),
        "watchlist": watchlist_view(read_json(folder.p("watchlist.json"))),
        "entry": entry_view(read_json(folder.p("entry.json"))),
        "plan": plan_view(read_json(folder.p("plan.json"))),
        "timemachine": timemachine_view(read_json(folder.p("timemachine.json"))),
        "orders": orders_view(folder, mods.get("ticket"), today),
        "alerts": alerts_view(folder),
        "prices": prices_view(read_json(folder.p("prices.json"))),
        "news": news_view(read_json(folder.p("news.json"))),
        "analyst": analyst_view(read_json(folder.p("metrics.json"))),
        "portfolio": portfolio_view(read_json(folder.p("portfolio.json")), mtime_of(folder, ["portfolio.json"]),
                                    capital_limit(read_json(folder.config))),
        "angel_env": angel_env_ready(),
    }
    s["agents"] = agents_view(folder, s, utc)
    s["pipeline"] = pipeline_view(s["agents"])
    s["kpis"] = kpis_view(s, utc)
    s["trade"] = trade_view(s, s["pipeline"])
    s["log"] = log_view(folder, s, utc, s["agents"])
    return s


# ---------------------------------------------------------------- the one write: record a yes

class ApproveError(Exception):
    def __init__(self, message, status=400):
        Exception.__init__(self, message)
        self.status = status


def approve(folder, ticket_mod, payload, lock):
    """Record the user's yes through trader-broker's own cmd_approve. Nothing is sent to a broker."""
    if ticket_mod is None:
        raise ApproveError("trader-broker/ticket.py could not be loaded, so nothing can be recorded", 500)
    if not isinstance(payload, dict):
        raise ApproveError("bad request")
    fp = str(payload.get("fingerprint") or "")
    if str(payload.get("yes") or "").strip().upper() != "YES":
        raise ApproveError("type the word YES to approve")
    if not fp or str(payload.get("typed_fingerprint") or "").strip() != fp:
        raise ApproveError("type the order's fingerprint exactly as shown on the ticket")
    with lock:
        doc = read_json(folder.orders)
        orders = [o for o in as_list(as_dict(doc).get("orders", doc)) if isinstance(o, dict)]
        index = None
        for i, o in enumerate(orders, 1):
            try:
                if ticket_mod.fingerprint(o) == fp:
                    index = i
                    break
            except Exception:
                continue
        if index is None:
            raise ApproveError("that order is not in trader/orders.json any more (it changed); reload", 409)
        cfg = as_dict(read_json(folder.config))
        risk = read_json(folder.risk)
        state = ticket_mod.load_state(folder.broker)
        today = ist_today(now_utc())
        ready, label, _ = ticket_mod.status_of(orders[index - 1], risk, state, today)
        if not ready:
            raise ApproveError("not ready: %s" % label, 409)
        ns = argparse.Namespace(orders=folder.orders, config=folder.config, risk=folder.risk,
                                state=folder.broker, index=index, reply="yes", now=None, today=None)
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                code = ticket_mod.cmd_approve(ns)
        except ticket_mod.TicketError as e:
            raise ApproveError(str(e), 409)
        text = buf.getvalue().strip()
        if code != 0:
            raise ApproveError(text or "the yes was not recorded", 409)
        return {"recorded": True, "message": text, "paper": bool(cfg.get("paper", True))}


def refresh_portfolio(app):
    """Re-read trader/portfolio.json, after running the read-only Angel One fetch when the variables are set."""
    if app.demo:
        raise ApproveError("this is demo data, there is nothing to refresh from Angel One", 409)
    if not angel_env_ready(app.environ):
        return {"refreshed": False, "reread": True,
                "message": "the ANGEL_API_KEY, ANGEL_CLIENT_CODE, ANGEL_PIN and ANGEL_TOTP_SECRET variables are not all set, so nothing was "
                           "fetched; the page re-read trader/portfolio.json"}
    gp = app.angel()
    if gp is None:
        raise ApproveError("trader-dashboard/angel_portfolio.py could not be loaded", 500)
    fetch = app.portfolio_fetch or (lambda d: gp.fetch_to_file(d, app.environ))
    with app.lock:
        try:
            doc = fetch(app.folder.root)
        except gp.PortfolioError as e:
            raise ApproveError(gp.scrub(e, app.environ), 502)
        except Exception as e:
            raise ApproveError("the Angel One fetch failed: %s" % gp.scrub(e, app.environ), 502)
    problems = sum(len(v) for v in as_dict(as_dict(doc).get("errors")).values() if isinstance(v, list))
    return {"refreshed": True, "fetched_at": as_dict(doc).get("fetched_at"), "problems": problems,
            "message": "fetched from Angel One (read-only)" + ("; %d call(s) had problems, see the errors list" % problems
                                                            if problems else "")}


# ---------------------------------------------------------------- the page

INR_JS = r"""function inr(n, dp) {
  if (n === null || n === undefined || n === "" || isNaN(Number(n))) return "n/a";
  n = Number(n);
  var neg = n < 0;
  n = Math.abs(n);
  var parts = n.toFixed(dp === undefined ? 2 : dp).split(".");
  var i = parts[0], last = i.slice(-3), rest = i.slice(0, -3);
  if (rest) last = rest.replace(/\B(?=(\d{2})+(?!\d))/g, ",") + "," + last;
  return (neg ? "-" : "") + "Rs " + last + (parts[1] ? "." + parts[1] : "");
}"""

PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="dark">
<title>Trader Agent Command Center</title>
<style>
:root{--bg0:#03080f;--bg1:#09182a;--glass:rgba(11,29,47,.68);--glass2:rgba(16,40,63,.55);--line:rgba(80,200,240,.17);
--cyan:#22d3ee;--ice:#9cecff;--teal:#2dd4bf;--amber:#fbbf24;--red:#ff4d5e;--ink:#d8f3ff;--mute:#6f94a9;--dim:#37566b;--rad:16px}
*{box-sizing:border-box}
html,body{margin:0;min-height:100%}
body{color:var(--ink);font:14px/1.45 "Segoe UI",system-ui,-apple-system,Roboto,sans-serif;background:
 radial-gradient(1100px 700px at 50% -10%,#0f3a52 0%,transparent 60%),radial-gradient(900px 600px at 100% 100%,#082a3a 0%,transparent 55%),
 linear-gradient(180deg,var(--bg1),var(--bg0));background-attachment:fixed}
.bgfx{position:fixed;inset:0;pointer-events:none;opacity:.5;background-image:linear-gradient(var(--line) 1px,transparent 1px),linear-gradient(90deg,var(--line) 1px,transparent 1px);background-size:56px 56px;mask-image:radial-gradient(ellipse at center,#000 10%,transparent 72%);-webkit-mask-image:radial-gradient(ellipse at center,#000 10%,transparent 72%)}
.top{position:sticky;top:0;z-index:5;display:flex;flex-wrap:wrap;gap:10px 22px;align-items:center;justify-content:space-between;padding:12px 18px;background:linear-gradient(180deg,rgba(6,16,28,.92),rgba(6,16,28,.6));backdrop-filter:blur(10px);-webkit-backdrop-filter:blur(10px);border-bottom:1px solid var(--line)}
.brand{display:flex;align-items:center;gap:10px;font-weight:700;letter-spacing:.14em;font-size:15px}
.brand small{display:block;font-weight:500;letter-spacing:.2em;font-size:9.5px;color:var(--mute)}
nav{display:flex;gap:6px;flex-wrap:wrap}
nav button{background:transparent;border:1px solid transparent;color:var(--mute);padding:8px 16px;border-radius:10px;font:inherit;font-weight:600;letter-spacing:.08em;text-transform:uppercase;font-size:12px;cursor:pointer;transition:all .25s}
nav button:hover{color:var(--ice)}
nav button.on{color:var(--ice);border-color:var(--line);background:linear-gradient(180deg,rgba(34,211,238,.16),rgba(34,211,238,.03));box-shadow:0 0 18px rgba(34,211,238,.18),inset 0 0 12px rgba(34,211,238,.08)}
.chips{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
.chip{display:inline-block;padding:3px 10px;border-radius:99px;border:1px solid var(--line);font-size:11px;font-weight:700;letter-spacing:.08em;color:var(--ice);background:rgba(34,211,238,.07)}
.chip.red{color:#ffd5d9;border-color:rgba(255,77,94,.5);background:rgba(255,77,94,.14)}
.chip.amber{color:#ffe9a8;border-color:rgba(251,191,36,.45);background:rgba(251,191,36,.12)}
.chip.green{color:#bdfbea;border-color:rgba(45,212,191,.45);background:rgba(45,212,191,.12)}
main{max-width:1500px;margin:0 auto;padding:16px 16px 40px}
.tab{display:none;animation:rise .45s ease both}
.tab.on{display:block}
@keyframes rise{from{opacity:0;transform:translateY(8px)}to{opacity:1;transform:none}}
.panel{position:relative;background:linear-gradient(160deg,var(--glass),var(--glass2));border:1px solid var(--line);border-radius:var(--rad);padding:16px;min-width:0;
 box-shadow:0 12px 32px rgba(0,0,0,.45),inset 0 1px 0 rgba(255,255,255,.05),inset 0 0 30px rgba(34,211,238,.035);backdrop-filter:blur(8px);-webkit-backdrop-filter:blur(8px)}
.panel h2{margin:0 0 12px;font-size:11px;letter-spacing:.22em;text-transform:uppercase;color:var(--mute);font-weight:700;display:flex;justify-content:space-between;gap:8px}
.grid{display:grid;gap:14px}
.cmd{grid-template-columns:minmax(230px,300px) minmax(0,1fr) minmax(260px,360px)}
.cols2{grid-template-columns:repeat(auto-fit,minmax(min(100%,420px),1fr))}
.cols3{grid-template-columns:repeat(auto-fit,minmax(min(100%,330px),1fr))}
@media (max-width:1100px){.cmd{grid-template-columns:1fr 1fr}.cmd .mid{grid-column:1/-1;order:-1}}
@media (max-width:640px){.cmd{grid-template-columns:1fr}}
.dials{display:grid;grid-template-columns:repeat(2,1fr);gap:10px}
@media (max-width:1100px){.dials{grid-template-columns:repeat(3,1fr)}}
@media (max-width:640px){.dials{grid-template-columns:repeat(2,1fr)}}
.dial{text-align:center}
.dial svg{width:100%;max-width:130px;height:auto;display:block;margin:0 auto}
.dial .lab{font-size:10px;letter-spacing:.16em;text-transform:uppercase;color:var(--mute);margin-top:2px}
.dial .sub{font-size:11px;color:var(--dim)}
.dial .arc{transition:stroke-dashoffset .9s cubic-bezier(.2,.8,.2,1)}
.num{font-variant-numeric:tabular-nums}
.wheelbox{position:relative;padding:18px}
.wheelbox::before,.wheelbox::after,.wheelbox i::before,.wheelbox i::after{content:"";position:absolute;width:30px;height:30px;border:2px solid var(--cyan);filter:drop-shadow(0 0 5px var(--cyan));transition:border-color .4s}
.wheelbox::before{left:8px;top:8px;border-right:0;border-bottom:0;border-top-left-radius:8px}
.wheelbox::after{right:8px;top:8px;border-left:0;border-bottom:0;border-top-right-radius:8px}
.wheelbox i::before{left:8px;bottom:8px;border-right:0;border-top:0;border-bottom-left-radius:8px}
.wheelbox i::after{right:8px;bottom:8px;border-left:0;border-top:0;border-bottom-right-radius:8px}
.wheelbox.alert::before,.wheelbox.alert::after,.wheelbox.alert i::before,.wheelbox.alert i::after{border-color:var(--red);filter:drop-shadow(0 0 6px var(--red))}
.wheelbox svg{width:100%;height:auto;display:block;max-width:620px;margin:0 auto}
.sec{cursor:pointer}
.sec path{transition:fill .3s,stroke .3s,filter .3s}
.sec text{pointer-events:none;fill:var(--ink)}
.sec:hover path{stroke-width:2.4}
.ring{transform-origin:300px 300px;animation:spin 90s linear infinite}
.ring2{transform-origin:300px 300px;animation:spin 140s linear infinite reverse}
@keyframes spin{to{transform:rotate(360deg)}}
.sec.working path.body,.sec.waiting path.body{animation:glow 1.8s ease-in-out infinite}
.sec.blocked path.body{animation:glowred 1.4s ease-in-out infinite}
@keyframes glow{0%,100%{filter:drop-shadow(0 0 3px currentColor)}50%{filter:drop-shadow(0 0 13px currentColor)}}
@keyframes glowred{0%,100%{filter:drop-shadow(0 0 3px #ff4d5e)}50%{filter:drop-shadow(0 0 14px #ff4d5e)}}
.flow{animation:flow 1.2s linear infinite}
@keyframes flow{to{stroke-dashoffset:-24}}
.pipe svg{width:100%;height:auto;display:block}
.pipe .node{cursor:pointer}
.legend{display:flex;flex-wrap:wrap;gap:10px 16px;justify-content:center;font-size:11px;color:var(--mute);margin-top:8px}
.legend b{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:5px;vertical-align:baseline}
.st-working{color:var(--cyan)}.st-waiting{color:var(--amber)}.st-done{color:var(--teal)}.st-blocked{color:var(--red)}.st-idle{color:#6e8fa3}.st-nodata{color:var(--dim)}
.kv{display:grid;grid-template-columns:auto 1fr;gap:4px 14px;font-variant-numeric:tabular-nums}
.kv div:nth-child(odd){color:var(--mute)}
.mute{color:var(--mute)}.dimt{color:var(--dim)}.good{color:var(--teal)}.bad{color:var(--red)}.warn{color:var(--amber)}
.big{font-size:26px;font-weight:700;letter-spacing:.02em}
.empty{color:var(--dim);font-style:italic;padding:6px 0}
table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}
td,th{padding:7px 6px;border-bottom:1px solid rgba(80,200,240,.1);text-align:left;vertical-align:middle}
th{font-size:10px;letter-spacing:.16em;color:var(--mute);text-transform:uppercase;font-weight:700}
td.r,th.r{text-align:right}
.bar{display:flex;align-items:center;gap:10px;margin:9px 0}
.bar .lab{width:104px;flex:none;font-size:12px;color:var(--mute)}
.bar .track{flex:1;height:12px;border-radius:7px;background:rgba(255,255,255,.05);box-shadow:inset 0 1px 3px rgba(0,0,0,.6);overflow:hidden}
.bar .fill{height:100%;border-radius:7px;transition:width .9s cubic-bezier(.2,.8,.2,1);box-shadow:0 0 10px rgba(34,211,238,.35)}
.bar .val{width:54px;text-align:right;font-variant-numeric:tabular-nums}
.fill.cyan{background:linear-gradient(90deg,#0b6b86,#22d3ee)}.fill.teal{background:linear-gradient(90deg,#0b6b5e,#2dd4bf)}
.fill.red{background:linear-gradient(90deg,#7f1d2a,#ff4d5e);box-shadow:0 0 10px rgba(255,77,94,.4)}.fill.gray{background:linear-gradient(90deg,#22394a,#4e6f84);box-shadow:none}
.fill.amber{background:linear-gradient(90deg,#7a5b0b,#fbbf24)}
.tag{display:inline-block;padding:1px 8px;margin:0 4px 2px 0;border-radius:99px;font-size:10.5px;font-weight:700;letter-spacing:.06em;text-transform:uppercase;color:var(--ice);border:1px solid var(--line);background:rgba(34,211,238,.08)}
.tag.imp{color:#ffd5d9;border-color:rgba(255,77,94,.5);background:rgba(255,77,94,.13)}
.chk{display:flex;gap:10px;align-items:flex-start;padding:6px 0;border-bottom:1px solid rgba(80,200,240,.08)}
.chk .ic{flex:none;width:20px;height:20px;border-radius:50%;display:grid;place-items:center;font-size:12px;font-weight:800}
.chk.ok .ic{background:rgba(45,212,191,.16);color:var(--teal);box-shadow:0 0 8px rgba(45,212,191,.3)}
.chk.no .ic{background:rgba(255,77,94,.16);color:var(--red);box-shadow:0 0 8px rgba(255,77,94,.35)}
.chk.wn .ic{background:rgba(251,191,36,.14);color:var(--amber)}
.chk small{display:block;color:var(--mute)}
.verdict{display:inline-block;padding:3px 12px;border-radius:8px;font-weight:800;letter-spacing:.12em;font-size:12px}
.verdict.PASS{background:rgba(45,212,191,.16);color:var(--teal);border:1px solid rgba(45,212,191,.45)}
.verdict.BLOCK{background:rgba(255,77,94,.16);color:var(--red);border:1px solid rgba(255,77,94,.5)}
.verdict.NONE{background:rgba(255,255,255,.05);color:var(--mute);border:1px solid var(--line)}
.order{border:1px solid var(--line);border-radius:12px;padding:14px;margin-bottom:12px;background:rgba(3,10,18,.35)}
.row{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-top:10px}
input{padding:9px 11px;border:1px solid var(--line);border-radius:9px;background:rgba(3,10,18,.7);color:var(--ink);font:inherit;min-width:0;flex:1 1 150px}
input:focus{outline:none;border-color:var(--cyan);box-shadow:0 0 0 3px rgba(34,211,238,.18)}
input:disabled{opacity:.4}
button.go{padding:9px 18px;border:1px solid rgba(34,211,238,.6);border-radius:9px;background:linear-gradient(180deg,#0e7490,#0a4f66);color:#eaffff;font:inherit;font-weight:700;letter-spacing:.06em;cursor:pointer;box-shadow:0 0 16px rgba(34,211,238,.3)}
button.go:disabled{background:rgba(255,255,255,.04);border-color:var(--line);color:var(--dim);box-shadow:none;cursor:not-allowed}
button.go2{padding:9px 18px;border:1px solid rgba(34,211,238,.6);border-radius:9px;background:linear-gradient(180deg,#0e7490,#0a4f66);color:#eaffff;font:inherit;font-weight:700;letter-spacing:.06em;cursor:pointer;box-shadow:0 0 16px rgba(34,211,238,.3)}
button.go2:disabled{background:rgba(255,255,255,.04);border-color:var(--line);color:var(--dim);box-shadow:none;cursor:not-allowed}
.dials6{display:grid;grid-template-columns:repeat(auto-fit,minmax(128px,1fr));gap:10px}
.pbar{display:flex;align-items:center;gap:8px}.pbar .track{width:96px;height:8px;border-radius:5px;background:rgba(255,255,255,.05);overflow:hidden;flex:none}.pbar .fill{height:100%}
.steps{margin:8px 0 0;padding-left:20px;color:var(--ink)}.steps li{margin:6px 0}
.wide{grid-column:1/-1}
button.link{background:none;border:0;color:var(--cyan);cursor:pointer;font:inherit;text-decoration:underline;padding:0}
.fp{font-family:ui-monospace,Menlo,Consolas,monospace;background:rgba(34,211,238,.09);color:var(--ice);padding:1px 7px;border-radius:5px;user-select:all}
pre{background:rgba(3,10,18,.6);border:1px solid var(--line);padding:9px;border-radius:8px;overflow:auto;font-size:11.5px;margin:6px 0}
details summary{cursor:pointer;color:var(--cyan)}
a{color:var(--cyan)}
.agent{border:1px solid var(--line);border-radius:12px;padding:12px;background:rgba(3,10,18,.3)}
.agent .hd{display:flex;justify-content:space-between;gap:8px;align-items:baseline;margin-bottom:6px}
.agent .nm{font-weight:800;letter-spacing:.14em;text-transform:uppercase;font-size:12px}
.log li{list-style:none;display:grid;grid-template-columns:78px 110px 1fr;gap:6px 12px;padding:9px 0;border-bottom:1px solid rgba(80,200,240,.09);align-items:baseline}
.log{margin:0;padding:0}
@media (max-width:640px){.log li{grid-template-columns:1fr}}
.spark{display:block}
.note{font-size:11px;color:var(--dim);margin-top:6px}
footer{text-align:center;color:var(--dim);font-size:11px;padding:0 16px 28px}
.selname{font-size:20px;font-weight:800;letter-spacing:.12em;text-transform:uppercase}
.centersym{font-weight:800}
@media (prefers-reduced-motion: reduce){*,*::before,*::after{animation:none!important;transition:none!important;scroll-behavior:auto!important}}
</style>
</head>
<body>
<div class="bgfx"></div>
<header class="top">
  <div class="brand">
    <svg width="30" height="30" viewBox="0 0 30 30" aria-hidden="true"><circle cx="15" cy="15" r="12" fill="none" stroke="#22d3ee" stroke-width="1.5"/><path d="M15 3v8M15 19v8M3 15h8M19 15h8" stroke="#22d3ee" stroke-width="1.5"/><circle cx="15" cy="15" r="3" fill="#22d3ee"/></svg>
    <div>TRADER AGENT<small>COMMAND CENTER &middot; NSE &middot; IST</small></div>
  </div>
  <nav id="tabs" role="tablist">
    <button data-tab="command" class="on">Command</button><button data-tab="agents">Agents</button>
    <button data-tab="trade">Trade</button><button data-tab="market">Market</button><button data-tab="portfolio">Portfolio</button><button data-tab="log">Log</button>
  </nav>
  <div class="chips" id="chips"></div>
</header>
<main>
  <section class="tab on" id="tab-command">
    <div class="grid cmd">
      <div class="panel"><h2>Vitals</h2><div class="dials" id="dials"></div></div>
      <div class="mid">
        <div class="panel wheelbox" id="wheelbox"><i></i><div id="wheel"></div>
          <div class="legend" id="legend"></div></div>
        <div class="panel pipe" style="margin-top:14px"><h2>Pipeline <span class="mute" id="pipeNote"></span></h2><div id="pipe"></div></div>
      </div>
      <div class="panel" id="detail"></div>
    </div>
  </section>
  <section class="tab" id="tab-agents"><div class="grid cols2" id="agents"></div></section>
  <section class="tab" id="tab-trade">
    <div class="grid cols2">
      <div class="panel" id="t-ladder"></div>
      <div class="panel" id="t-odds"></div>
      <div class="panel" id="t-checks"></div>
      <div class="panel" id="t-orders"></div>
    </div>
  </section>
  <section class="tab" id="tab-market">
    <div class="grid cols2">
      <div class="panel" id="m-watch"></div>
      <div class="panel" id="m-prices"></div>
      <div class="panel" id="m-news"></div>
      <div class="panel" id="m-alerts"></div>
      <div class="panel" id="m-analyst" style="grid-column:1/-1"></div>
    </div>
  </section>
  <section class="tab" id="tab-portfolio">
    <div class="panel"><h2>Angel One portfolio <span class="mute">read-only, no orders</span></h2>
      <div class="row" style="margin-top:0"><button class="go2" id="prefresh" type="button">Refresh from Angel One</button><span class="mute" id="pf-meta"></span></div>
      <div class="msg mute" id="pf-msg" style="margin-top:8px"></div><div id="pf-issues"></div></div>
    <div class="grid cols2" style="margin-top:14px">
      <div class="panel wide" id="pf-dials"></div>
      <div class="panel wide" id="pf-hold"></div>
      <div class="panel" id="pf-fno"></div>
      <div class="panel" id="pf-margin"></div>
      <div class="panel wide" id="pf-sip"></div>
    </div>
  </section>
  <section class="tab" id="tab-log"><div class="panel" id="logp"></div></section>
</main>
<footer>Read-only except the Approve button, which records your typed yes and sends nothing to a broker, and the Portfolio refresh, which only reads from Angel One. Refreshes every 5 seconds. Education and tooling, not financial advice.</footer>
<script nonce="__NONCE__">
const TOKEN = "__TOKEN__";
const $ = id => document.getElementById(id);
function esc(s) {
  return String(s === null || s === undefined ? "" : s).replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
}
__INR_JS__
const num = v => (v === null || v === undefined || v === "" || isNaN(Number(v))) ? null : Number(v);
const fx = (v, dp) => num(v) === null ? "n/a" : Number(v).toFixed(dp === undefined ? 2 : dp);
const pc = v => num(v) === null ? "n/a" : (100 * Number(v)).toFixed(1) + "%";
const empty = m => '<div class="empty">' + esc(m) + '</div>';
const safeHref = u => /^https?:\/\//i.test(String(u || "")) ? String(u) : "";
const pad = v => (v < 10 ? "0" : "") + v;
const hms = t => pad(Math.floor(t / 3600)) + ":" + pad(Math.floor(t % 3600 / 60)) + ":" + pad(t % 60);
const COLORS = {working: "#22d3ee", waiting: "#fbbf24", done: "#2dd4bf", blocked: "#ff4d5e", idle: "#6e8fa3", nodata: "#37566b"};
const STATE_WORD = {working: "working", waiting: "waiting for you", done: "done", blocked: "blocked", idle: "idle", nodata: "no data"};
let S = null, fetchedAt = 0, sel = null, tab = "command";
const cache = {};
function put(id, html) { if (cache[id] !== html) { cache[id] = html; $(id).innerHTML = html; } }
function ago(ms) {
  if (!ms) return "never";
  const s = Math.max(0, Math.round((Date.now() - ms) / 1000));
  if (s < 90) return s + "s ago";
  if (s < 5400) return Math.round(s / 60) + "m ago";
  if (s < 172800) return Math.round(s / 3600) + "h ago";
  return Math.round(s / 86400) + "d ago";
}
function show(id, html) { put(id, html); $(id).style.display = html ? "" : "none"; }
function lakh(n) {
  n = Number(n);
  const a = Math.abs(n), sg = n < 0 ? "-" : "";
  return a >= 1e7 ? sg + "Rs " + (a / 1e7).toFixed(2) + " Cr" : a >= 1e5 ? sg + "Rs " + (a / 1e5).toFixed(2) + " L" : inr(n, 0);
}
const sgn = v => (num(v) !== null && Number(v) > 0) ? "+" : "";
const pcls = v => num(v) === null ? "mute" : (Number(v) > 0 ? "good" : (Number(v) < 0 ? "bad" : "mute"));
const pnlText = v => num(v) === null ? "n/a" : sgn(v) + inr(v);
function agentMs(a) { return a.mtime_ms; }
function istStamp(ms) {
  const d = new Date(ms + 19800000);
  return pad(d.getUTCHours()) + ":" + pad(d.getUTCMinutes()) + ":" + pad(d.getUTCSeconds());
}

/* ---------- small charts ---------- */
function spark(arr) {
  if (!arr || arr.length < 2) return '<span class="dimt">no series</span>';
  const lo = Math.min.apply(null, arr), hi = Math.max.apply(null, arr), span = (hi - lo) || 1, w = 88, h = 26;
  const pts = arr.map((v, i) => (i * w / (arr.length - 1)).toFixed(1) + "," + (h - 3 - (v - lo) / span * (h - 6)).toFixed(1)).join(" ");
  const c = arr[arr.length - 1] >= arr[0] ? "#2dd4bf" : "#ff4d5e";
  return '<svg class="spark" width="' + w + '" height="' + h + '" viewBox="0 0 ' + w + " " + h + '"><polyline points="' + pts +
    '" fill="none" stroke="' + c + '" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round"/></svg>';
}
function bar(label, v, cls, valText) {
  const w = Math.max(0, Math.min(100, 100 * Number(v || 0)));
  return '<div class="bar"><div class="lab">' + esc(label) + '</div><div class="track"><div class="fill ' + cls + '" style="width:' + w +
    '%"></div></div><div class="val num">' + esc(valText === undefined ? pc(v) : valText) + '</div></div>';
}
function ladder(p, price) {
  if (!p) return "";
  const vals = [p.stop, p.entry, p.target].map(Number).filter(v => !isNaN(v) && v > 0);
  if (vals.length < 3) return "";
  if (price) vals.push(price);
  const orr = p.opening_range;
  const lo = Math.min.apply(null, vals), hi = Math.max.apply(null, vals), span = (hi - lo) || 1, W = 360, H = 240, top = 20, bot = 20, x0 = 96;
  const y = v => top + (hi - v) / span * (H - top - bot);
  const line = (v, color, label, dash) => '<line x1="' + x0 + '" x2="' + (W - 6) + '" y1="' + y(v) + '" y2="' + y(v) + '" stroke="' + color +
    '" stroke-width="2"' + (dash ? ' stroke-dasharray="5 4"' : "") + ' style="filter:drop-shadow(0 0 4px ' + color + ')"/>' +
    '<text x="' + (x0 - 8) + '" y="' + (y(v) + 4) + '" text-anchor="end" font-size="12" fill="' + color + '">' + esc(label) + '</text>' +
    '<text x="' + (W - 8) + '" y="' + (y(v) - 6) + '" text-anchor="end" font-size="11" fill="#d8f3ff">' + esc(inr(v)) + '</text>';
  let g = '<svg viewBox="0 0 ' + W + " " + H + '" width="100%" role="img" aria-label="price ladder">';
  g += '<rect x="' + x0 + '" y="' + y(p.target) + '" width="' + (W - 6 - x0) + '" height="' + (y(p.entry) - y(p.target)) + '" fill="#2dd4bf" opacity=".10"/>';
  g += '<rect x="' + x0 + '" y="' + y(p.entry) + '" width="' + (W - 6 - x0) + '" height="' + (y(p.stop) - y(p.entry)) + '" fill="#ff4d5e" opacity=".10"/>';
  if (orr && Number(orr.high) && Number(orr.low)) {
    g += '<rect x="' + (x0 - 5) + '" y="' + y(Number(orr.high)) + '" width="4" height="' + Math.max(1, y(Number(orr.low)) - y(Number(orr.high))) + '" fill="#22d3ee"/>';
  }
  g += line(p.target, "#2dd4bf", "target") + line(p.entry, "#d8f3ff", "entry") + line(p.stop, "#ff4d5e", "stop");
  if (price) g += line(price, "#22d3ee", "last", true);
  return g + "</svg>";
}
function wave(tm, plan) {
  const w = tm && tm.wave;
  if (!w) return "";
  const W = 380, H = 150, L = 8, R = 8, T = 10, B = 24, n = w.ys.length;
  const X = v => L + (v - w.x0) / (w.x1 - w.x0) * (W - L - R), Y = v => T + (1 - v) * (H - T - B);
  let d = "";
  w.ys.forEach((v, i) => { d += (i ? "L" : "M") + (L + i * (W - L - R) / (n - 1)).toFixed(1) + "," + Y(v).toFixed(1); });
  const area = d + "L" + (W - R) + "," + (H - B) + "L" + L + "," + (H - B) + "Z";
  let g = '<svg viewBox="0 0 ' + W + " " + H + '" width="100%" role="img" aria-label="outcome distribution">' +
    '<defs><linearGradient id="wv" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#22d3ee" stop-opacity=".55"/><stop offset="1" stop-color="#22d3ee" stop-opacity="0"/></linearGradient></defs>' +
    '<path d="' + area + '" fill="url(#wv)"/><path d="' + d + '" fill="none" stroke="#22d3ee" stroke-width="2" stroke-linejoin="round" style="filter:drop-shadow(0 0 5px #22d3ee)"/>';
  const mark = (v, c, t) => { if (v === null || v === undefined || v < w.x0 || v > w.x1) return ""; const x = X(v);
    return '<line x1="' + x + '" x2="' + x + '" y1="' + T + '" y2="' + (H - B) + '" stroke="' + c + '" stroke-dasharray="4 3"/><text x="' + x + '" y="' + (H - 8) + '" font-size="10" text-anchor="middle" fill="' + c + '">' + esc(t) + "</text>"; };
  if (plan) g += mark(num(plan.stop), "#ff4d5e", "stop") + mark(num(plan.entry), "#d8f3ff", "entry") + mark(num(plan.target), "#2dd4bf", "target");
  g += '<text x="' + L + '" y="' + (H - 8) + '" font-size="10" fill="#6f94a9">' + esc(inr(w.x0, 0)) + '</text><text x="' + (W - R) + '" y="' + (H - 8) + '" font-size="10" text-anchor="end" fill="#6f94a9">' + esc(inr(w.x1, 0)) + "</text>";
  return g + '</svg><div class="note">Bell-shaped approximation drawn from the median close and the 5th and 95th percentiles of the replays.</div>';
}
function dial(id, v01, big, label, sub, color) {
  const r = 48, c = 2 * Math.PI * r, v = Math.max(0, Math.min(1, v01 || 0));
  return '<div class="dial"><svg viewBox="0 0 120 120" role="img" aria-label="' + esc(label) + '"><defs><linearGradient id="dg' + id + '" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="' + color + '"/><stop offset="1" stop-color="#9cecff"/></linearGradient></defs>' +
    '<circle cx="60" cy="60" r="' + r + '" fill="rgba(3,10,18,.55)" stroke="rgba(255,255,255,.07)" stroke-width="9"/>' +
    '<circle id="dr' + id + '" class="arc" cx="60" cy="60" r="' + r + '" fill="none" stroke="url(#dg' + id + ')" stroke-width="9" stroke-linecap="round" stroke-dasharray="' + c.toFixed(1) +
    '" stroke-dashoffset="' + (c * (1 - v)).toFixed(1) + '" transform="rotate(-90 60 60)" style="filter:drop-shadow(0 0 5px ' + color + ')"/>' +
    '<text id="dt' + id + '" x="60" y="66" text-anchor="middle" font-size="' + (String(big).length > 7 ? 15 : 20) + '" font-weight="800" fill="#d8f3ff">' + esc(big) + '</text></svg>' +
    '<div class="lab">' + esc(label) + '</div><div class="sub" id="ds' + id + '">' + esc(sub) + '</div></div>';
}

/* ---------- command: dials, wheel, pipeline ---------- */
function renderDials(s) {
  const k = s.kpis || {}, c = s.clock || {};
  const used = k.used_pct;
  const usedCol = used === null || used === undefined ? "#22d3ee" : used >= 100 ? "#ff4d5e" : used >= 70 ? "#fbbf24" : "#22d3ee";
  const rrBad = k.reward_risk !== null && k.min_reward_risk !== null && k.reward_risk < k.min_reward_risk;
  put("dials",
    dial("tr", k.max_trades ? k.trades_today / k.max_trades : 0, k.trades_today + (k.max_trades ? "/" + k.max_trades : ""), "Trades today", "entries placed", "#22d3ee") +
    dial("rk", used === null || used === undefined ? 0 : used / 100, inr(k.at_risk, 0), "Rs at risk", k.pending_risk ? "incl. " + inr(k.pending_risk, 0) + " pending" : "at the stops", usedCol) +
    dial("us", used === null || used === undefined ? 0 : used / 100, used === null || used === undefined ? "n/a" : used.toFixed(0) + "%", "Risk limit used", "of " + inr(k.daily_limit, 0) + " a day", usedCol) +
    dial("rr", k.reward_risk ? Math.min(1, k.reward_risk / 3) : 0, k.reward_risk ? fx(k.reward_risk, 1) + "R" : "n/a", "Reward : risk", k.min_reward_risk ? "minimum " + fx(k.min_reward_risk, 1) + "R" : "", rrBad ? "#ff4d5e" : "#2dd4bf") +
    dial("fl", 0, "--:--:--", "Flat by " + ((k.flat || {}).flat_by || "15:15"), "IST", "#fbbf24") +
    dial("mk", 0, "--:--", "NSE", "", c.open ? "#2dd4bf" : "#6e8fa3"));
  tickDials();
}
function tickDials() {
  if (!S) return;
  const el = Date.now() - fetchedAt, c = S.clock || {}, k = S.kpis || {};
  const setDial = (id, v, text, sub) => {
    const arc = $("dr" + id), t = $("dt" + id), sb = $("ds" + id);
    if (arc) { const circ = 2 * Math.PI * 48; arc.setAttribute("stroke-dashoffset", (circ * (1 - Math.max(0, Math.min(1, v)))).toFixed(1)); }
    if (t) t.textContent = text;
    if (sb && sub !== undefined) sb.textContent = sub;
  };
  if (c.available) {
    const d = new Date(c.now_epoch_ms + el + 19800000), mins = d.getUTCHours() * 60 + d.getUTCMinutes();
    const prog = c.open ? Math.max(0, Math.min(1, (mins - 555) / 375)) : 0;
    setDial("mk", prog, pad(d.getUTCHours()) + ":" + pad(d.getUTCMinutes()), (c.open ? "OPEN" : "CLOSED") + " " + (c.countdown_label || "") + " " + (c.countdown_secs === null || c.countdown_secs === undefined ? "" : hms(Math.max(0, c.countdown_secs - Math.floor(el / 1000)))));
    const f = k.flat || {};
    if (f.past || !c.open) setDial("fl", 0, c.open ? "FLAT NOW" : "--:--:--", c.open ? "past the flat-by time" : "market closed");
    else {
      const left = Math.max(0, f.secs - Math.floor(el / 1000)), span = f.fraction > 0 ? f.secs / f.fraction : 1;
      setDial("fl", left / span, hms(left), "until flat, IST");
    }
  } else {
    setDial("mk", 0, "n/a", "clock unavailable");
  }
}
function polar(r, deg) { const a = deg * Math.PI / 180; return [300 + r * Math.cos(a), 300 + r * Math.sin(a)]; }
function sector(i, ro, ri) {
  const a0 = -90 - 18 + i * 36 + .9, a1 = -90 - 18 + (i + 1) * 36 - .9;
  const p = (r, a) => polar(r, a).map(v => v.toFixed(2)).join(" ");
  return "M" + p(ro, a0) + " A" + ro + " " + ro + " 0 0 1 " + p(ro, a1) + " L" + p(ri, a1) + " A" + ri + " " + ri + " 0 0 0 " + p(ri, a0) + " Z";
}
function renderWheel(s) {
  const ag = s.agents || [];
  let g = '<svg viewBox="0 0 600 600" role="img" aria-label="Ten trading agents in a wheel, each coloured by what it is doing">' +
    '<defs><radialGradient id="core" cx="50%" cy="50%" r="50%"><stop offset="0" stop-color="#0d3550"/><stop offset="1" stop-color="#06131f"/></radialGradient>' +
    '<radialGradient id="halo" cx="50%" cy="50%" r="50%"><stop offset=".78" stop-color="#22d3ee" stop-opacity="0"/><stop offset="1" stop-color="#22d3ee" stop-opacity=".16"/></radialGradient></defs>' +
    '<circle cx="300" cy="300" r="292" fill="url(#halo)"/>';
  g += '<g class="ring"><circle cx="300" cy="300" r="283" fill="none" stroke="#22d3ee" stroke-opacity=".35" stroke-dasharray="2 9"/>';
  for (let t = 0; t < 72; t++) { const a = t * 5, p0 = polar(272, a), p1 = polar(t % 6 === 0 ? 262 : 267, a);
    g += '<line x1="' + p0[0].toFixed(1) + '" y1="' + p0[1].toFixed(1) + '" x2="' + p1[0].toFixed(1) + '" y2="' + p1[1].toFixed(1) + '" stroke="#22d3ee" stroke-opacity="' + (t % 6 === 0 ? ".6" : ".25") + '"/>'; }
  g += '</g><g class="ring2"><circle cx="300" cy="300" r="112" fill="none" stroke="#22d3ee" stroke-opacity=".3" stroke-dasharray="14 8"/></g>';
  ag.forEach((a, i) => {
    const col = COLORS[a.state] || COLORS.idle, mid = -90 + i * 36, tp = polar(186, mid), isSel = sel === a.key;
    const name = a.name.toUpperCase();
    g += '<g class="sec ' + esc(a.state) + (isSel ? " sel" : "") + '" data-agent="' + esc(a.key) + '" style="color:' + col + '" tabindex="0" role="button" aria-label="' + esc(a.name + ": " + STATE_WORD[a.state] + ". " + a.line) + '">' +
      '<title>' + esc(a.name + " - " + STATE_WORD[a.state] + ": " + a.line + " (" + ago(a.mtime_ms) + ")") + '</title>' +
      '<path class="body" d="' + sector(i, 250, 122) + '" fill="' + col + '" fill-opacity="' + (a.state === "nodata" ? ".04" : isSel ? ".24" : ".12") + '" stroke="' + col + '" stroke-opacity="' + (isSel ? "1" : ".65") + '" stroke-width="' + (isSel ? 2.6 : 1.4) + '"' + (a.state === "nodata" ? ' stroke-dasharray="4 5"' : "") + '/>' +
      '<text x="' + tp[0].toFixed(1) + '" y="' + (tp[1] - 12).toFixed(1) + '" text-anchor="middle" font-size="' + (name.length > 9 ? 11 : 12.5) + '" font-weight="800" letter-spacing="1.2">' + esc(name) + '</text>' +
      '<text x="' + tp[0].toFixed(1) + '" y="' + (tp[1] + 4).toFixed(1) + '" text-anchor="middle" font-size="10.5" style="fill:' + col + '">' + esc(a.short) + '</text>' +
      '<text x="' + tp[0].toFixed(1) + '" y="' + (tp[1] + 19).toFixed(1) + '" text-anchor="middle" font-size="9.5" style="fill:#6f94a9">' + esc(a.mtime_ms ? ago(a.mtime_ms) : "") + '</text></g>';
  });
  const t = s.trade, st = t && t.stage;
  g += '<circle cx="300" cy="300" r="108" fill="url(#core)" stroke="#22d3ee" stroke-opacity=".6" stroke-width="1.5" style="filter:drop-shadow(0 0 12px rgba(34,211,238,.4))"/>';
  if (t) {
    const sym = String(t.symbol || "").replace(/\.(NS|BO)$/, "");
    g += '<text x="300" y="256" text-anchor="middle" font-size="10" letter-spacing="3" fill="#6f94a9">CURRENT TRADE</text>' +
      '<text x="300" y="286" text-anchor="middle" font-size="' + (sym.length > 8 ? 20 : 26) + '" font-weight="800" fill="#d8f3ff">' + esc(sym) + '</text>' +
      '<text x="300" y="310" text-anchor="middle" font-size="11.5" fill="#d8f3ff">in ' + esc(fx(t.entry)) + '</text>' +
      '<text x="300" y="327" text-anchor="middle" font-size="11.5" fill="#ff4d5e">stop ' + esc(fx(t.stop)) + '</text>' +
      '<text x="300" y="344" text-anchor="middle" font-size="11.5" fill="#2dd4bf">target ' + esc(fx(t.target)) + '</text>' +
      '<text x="300" y="366" text-anchor="middle" font-size="10" letter-spacing="2" style="fill:' + (st ? COLORS[st.state] : "#6f94a9") + '">' + esc(st ? st.name.toUpperCase() + " / " + (STATE_WORD[st.state] || "").toUpperCase() : "") + '</text>';
  } else {
    g += '<text x="300" y="296" text-anchor="middle" font-size="12" letter-spacing="3" fill="#6f94a9">NO TRADE YET</text><text x="300" y="316" text-anchor="middle" font-size="10.5" fill="#37566b">run /trader-exit</text>';
  }
  const pf = s.portfolio, ps = pf && pf.summary;
  if (ps && ps.current_value !== null && ps.current_value !== undefined) {
    g += '<g data-gotab="portfolio" style="cursor:pointer"><title>Open the Portfolio tab</title><text x="300" y="392" text-anchor="middle" font-size="10" fill="' + (ps.pnl >= 0 ? "#2dd4bf" : "#ff4d5e") + '">PORTFOLIO ' + esc(lakh(ps.current_value)) +
      (ps.pnl_pct !== null && ps.pnl_pct !== undefined ? " " + (ps.pnl_pct > 0 ? "+" : "") + ps.pnl_pct.toFixed(1) + "%" : "") + "</text></g>";
  }
  put("wheel", g + "</svg>");
  const alert = ag.some(a => a.state === "blocked");
  $("wheelbox").classList.toggle("alert", alert);
  put("legend", ["working", "waiting", "done", "blocked", "idle", "nodata"].map(k => '<span><b style="background:' + COLORS[k] + ';box-shadow:0 0 6px ' + COLORS[k] + '"></b>' + esc(STATE_WORD[k]) + "</span>").join(""));
}
function renderPipe(s) {
  const p = s.pipeline || {stages: [], active: null}, n = p.stages.length || 1, W = 780, H = 96, x = i => 48 + i * ((W - 96) / Math.max(1, n - 1));
  let g = '<svg viewBox="0 0 ' + W + " " + H + '" role="img" aria-label="pipeline from scanner to broker"><defs><linearGradient id="pg" x1="0" x2="1"><stop offset="0" stop-color="#22d3ee"/><stop offset="1" stop-color="#2dd4bf"/></linearGradient></defs>';
  g += '<line x1="' + x(0) + '" x2="' + x(n - 1) + '" y1="34" y2="34" stroke="#1c3a50" stroke-width="4" stroke-linecap="round"/>';
  if (p.active !== null && p.active > 0) {
    g += '<line x1="' + x(0) + '" x2="' + x(p.active) + '" y1="34" y2="34" stroke="url(#pg)" stroke-width="4" stroke-linecap="round" style="filter:drop-shadow(0 0 6px #22d3ee)"/>' +
      '<line class="flow" x1="' + x(p.active - 1) + '" x2="' + x(p.active) + '" y1="34" y2="34" stroke="#eaffff" stroke-width="2" stroke-dasharray="6 6"/>';
  }
  p.stages.forEach((st, i) => {
    const col = COLORS[st.state] || COLORS.idle, act = p.active === i;
    g += '<g class="node" data-agent="' + esc(st.key) + '" style="color:' + col + '"><circle cx="' + x(i) + '" cy="34" r="' + (act ? 15 : 11) + '" fill="#06131f" stroke="' + col + '" stroke-width="' + (act ? 3 : 2) + '" style="filter:drop-shadow(0 0 ' + (act ? 9 : 3) + 'px ' + col + ')"/>' +
      '<text x="' + x(i) + '" y="38.5" text-anchor="middle" font-size="11" font-weight="800" fill="' + col + '">' + (i + 1) + '</text>' +
      '<text x="' + x(i) + '" y="72" text-anchor="middle" font-size="11" fill="' + (act ? "#eaffff" : "#6f94a9") + '" font-weight="' + (act ? 800 : 500) + '">' + esc(st.name) + '</text></g>';
  });
  put("pipe", g + "</svg>");
  const a = p.active === null ? null : p.stages[p.active];
  $("pipeNote").textContent = a ? "now: " + a.name + " (" + (STATE_WORD[a.state] || "") + ")" : "nothing has run yet";
}

/* ---------- agent details ---------- */
function ticketCard(x, withApprove) {
  let h = '<div class="order"><div><span class="verdict ' + esc(x.verdict || "NONE") + '">' + esc(x.verdict || "UNCHECKED") + "</span> <b>" +
    esc(String(x.side || "").toUpperCase()) + " " + esc(x.qty) + " " + esc(x.symbol) + '</b> <span class="mute">#' + esc(x.index) + " " + esc(x.order_class || x.type || "") + "</span></div>";
  h += '<div class="kv" style="margin-top:8px"><div>Entry</div><div>' + esc(inr(x.entry)) + "</div><div>Order value</div><div>" + esc(inr(x.value)) +
    '</div><div>At risk at the stop</div><div class="bad">' + esc(inr(x.max_loss)) + "</div><div>Stop</div><div>" + esc(inr(x.stop)) +
    "</div><div>Target</div><div>" + esc(inr(x.target)) + "</div></div>";
  if (x.why) h += '<div class="note">Sizing: ' + esc(x.why) + "</div>";
  h += "<p><b>Ticket:</b> " + esc(x.plain || "n/a") + '</p><div class="' + (x.ready ? "warn" : "mute") + '">' + esc(x.status) + "</div>";
  if (x.fingerprint) {
    h += '<div class="mute" style="margin-top:6px">Fingerprint <span class="fp">' + esc(x.fingerprint) + "</span> &middot; " + (x.paper ? "dry run (paper)" : "LIVE") + "</div>";
    if (x.tool_input) h += "<details><summary>Broker call (shown here, never sent from here)</summary><pre>" + esc(JSON.stringify(x.tool_input, null, 2)) + "</pre>" +
      (x.after_fill || []).map(l => '<div class="mute">After the fill: ' + esc(l.name) + "</div><pre>" + esc(JSON.stringify(l.tool_input, null, 2)) + "</pre>").join("") + "</details>";
    if (withApprove) {
      h += '<div class="row approve" data-fp="' + esc(x.fingerprint) + '" data-ready="' + (x.ready ? "1" : "0") + '">' +
        '<input class="yes" placeholder="type YES" autocomplete="off" ' + (x.ready ? "" : "disabled") + '>' +
        '<input class="fpi" placeholder="type the fingerprint" autocomplete="off" ' + (x.ready ? "" : "disabled") + '>' +
        '<button class="go" disabled title="' + esc(x.ready ? "type YES and the fingerprint" : x.status) + '">Approve order</button></div><div class="msg mute"></div>';
    } else if (x.ready) {
      h += '<div class="row"><button class="link" data-gotab="trade">Open the Trade tab to approve this order</button></div>';
    }
  }
  return h + "</div>";
}
function checklist(x) {
  let h = '<div class="order"><div><span class="verdict ' + esc(x.verdict || "NONE") + '">' + esc(x.verdict || "UNCHECKED") + "</span> <b>" + esc(x.symbol) + "</b></div>";
  (x.reasons || []).forEach(r => { h += '<div class="chk no"><div class="ic">!</div><div>' + esc(r) + "</div></div>"; });
  (x.warnings || []).forEach(r => { h += '<div class="chk wn"><div class="ic">~</div><div>' + esc(r) + "</div></div>"; });
  (x.checks || []).forEach(c => { h += '<div class="chk ' + (c.ok ? "ok" : "no") + '"><div class="ic">' + (c.ok ? "&#10003;" : "&#10007;") + "</div><div>" + esc(c.label) + "<small>" + esc(c.detail) + "</small></div></div>"; });
  (x.info || []).forEach(r => { h += '<div class="chk ok"><div class="ic">i</div><div>' + esc(r) + "</div></div>"; });
  return h + "</div>";
}
function watchTable(w, withSpark) {
  if (!w) return empty("no watchlist yet (run /trader-scanner)");
  let h = '<div class="mute">' + esc(w.mode || "scan") + " &middot; " + esc(w.as_of || "") + " &middot; " + esc(w.count) + " hits of " + esc(w.scanned === null || w.scanned === undefined ? "?" : w.scanned) + " scanned</div>";
  if (!w.hits.length) return h + empty("no hits");
  h += "<table><tr><th>Symbol</th><th>Setup</th>" + (withSpark ? "<th>Trend</th>" : "") + '<th class="r">Price</th></tr>';
  w.hits.forEach(x => {
    h += "<tr><td><b>" + esc(x.symbol) + "</b></td><td>" + (x.setups || []).map(t => '<span class="tag">' + esc(t) + "</span>").join("") + "</td>" +
      (withSpark ? "<td>" + spark(x.spark) + "</td>" : "") + '<td class="r">' + esc(x.price === undefined ? (x.at || "") : inr(x.price)) + "</td></tr>";
  });
  return h + "</table>";
}
function newsList(n, limit) {
  if (!n) return empty("no news file yet (python3 trader-news/news.py --json > trader/news.json)");
  let h = "<table>";
  n.items.slice(0, limit || 30).forEach(x => {
    const href = safeHref(x.link);
    const title = href ? '<a href="' + esc(href) + '" target="_blank" rel="noopener noreferrer">' + esc(x.title) + "</a>" : esc(x.title);
    h += "<tr><td>" + (x.important ? '<span class="tag imp">alert</span>' : "") + title + '<div class="mute">' + esc(x.ticker || "") + " " +
      (x.tags || []).map(t => '<span class="tag">' + esc(t) + "</span>").join("") + " " + esc(x.time || "") + "</div></td></tr>";
  });
  return h + "</table>";
}
function alertsList(a) {
  if (!a) return empty("no alert rules yet (run /trader-alerts)");
  let h = "<table><tr><th>Rule</th><th>Level</th><th>Status</th></tr>";
  a.rules.forEach(r => {
    const lv = r.level.kind === "price" ? inr(r.level.value) : (r.level.kind === "pct" ? fx(r.level.value, 2) + "%" : r.level.value);
    h += "<tr><td><b>" + esc(r.symbol || "") + "</b> " + esc(r.type || "") + '<div class="mute">' + esc(r.note || r.id || "") + "</div></td><td>" + esc(lv) +
      '</td><td class="' + (r.rang ? "warn" : "mute") + '">' + (r.rang ? "rang " + esc(r.rang) : "watching") + "</td></tr>";
  });
  return h + "</table>" + (a.last_check ? '<div class="note">Last check ' + esc(a.last_check) + "</div>" : "");
}
function oddsBlock(t, plan) {
  if (!t) return empty("no simulation yet (run /trader-timemachine)");
  let h = '<div class="mute">' + esc(t.symbol || "") + " &middot; " + esc(t.replays === null || t.replays === undefined ? "" : Number(t.replays).toLocaleString("en-IN")) + " replays until " + esc(t.until || "") + "</div>";
  h += bar("Target first", t.p_target, "teal") + bar("Stop first", t.p_stop, "red") + bar("Neither", t.p_neither, "gray") + bar("Green at end", t.p_green, "cyan");
  h += wave(t, plan);
  h += '<div class="kv" style="margin-top:10px"><div>Average R</div><div>' + esc(fx(t.avg_R, 3)) + "</div><div>Median close</div><div>" + esc(inr(t.median_close)) + "</div></div>";
  if (t.verdict) h += "<p><b>" + esc(t.verdict) + "</b></p>";
  (t.notes || []).forEach(n => { h += '<div class="mute">' + esc(n) + "</div>"; });
  const hi = t.history;
  if (hi && hi.triggered) {
    const tot = hi.triggered || 1;
    h += '<div class="mute" style="margin-top:8px">History: fired ' + esc(hi.triggered) + " times in " + esc(hi.sessions) + " sessions</div>" +
      bar("Target", hi.outcomes.target / tot, "teal", String(hi.outcomes.target)) + bar("Stop", hi.outcomes.stop / tot, "red", String(hi.outcomes.stop)) + bar("Neither", hi.outcomes.close / tot, "gray", String(hi.outcomes.close));
  }
  return h;
}
function planBlock(s) {
  const p = s.plan;
  if (!p) return empty("no plan yet (run /trader-exit)");
  const sym = String(p.symbol || "").replace(/\.(NS|BO)$/, "");
  const last = s.prices ? (s.prices.prices[sym] || s.prices.prices[p.symbol]) : null;
  return '<div><b>' + esc(p.symbol) + "</b> &middot; " + esc(p.setup || "") + " &middot; " + esc(p.date || "") + "</div>" +
    '<div class="kv" style="margin:8px 0"><div>Entry</div><div>' + esc(inr(p.entry)) + " " + esc(p.entry_time || "") + '</div><div>Stop</div><div class="bad">' + esc(inr(p.stop)) +
    ' <span class="mute">' + esc(p.stop_label || "") + '</span></div><div>Target</div><div class="good">' + esc(inr(p.target)) + ' <span class="mute">' + esc(p.target_label || "") +
    "</span></div><div>Risk per share</div><div>" + esc(inr(p.risk_per_share)) + "</div><div>Reward : risk</div><div>" + esc(fx(p.reward_risk, 2)) + "R</div><div>Flat by</div><div>" + esc(p.flat_by || "n/a") + " IST</div></div>" + ladder(p, last);
}
function analystBlock(a) {
  if (!a) return empty("no analysis file yet (trader/metrics.json is written by trader-analyst)");
  let h = '<div class="mute">As of ' + esc(a.as_of || "n/a") + "</div><table><tr><th>Company</th><th>Revenue growth</th><th>EPS growth</th><th class=\"r\">Net margin</th><th class=\"r\">Op margin</th></tr>";
  const gbar = v => { if (v === null || v === undefined) return '<span class="dimt">n/a</span>'; const w = Math.min(100, Math.abs(v) * 3);
    return '<div style="display:flex;align-items:center;gap:8px"><div class="track" style="width:90px;height:8px;border-radius:5px;background:rgba(255,255,255,.05);overflow:hidden"><div class="fill ' + (v < 0 ? "red" : "teal") + '" style="height:100%;width:' + w + '%"></div></div><span class="' + (v < 0 ? "bad" : "good") + '">' + esc((v > 0 ? "+" : "") + v.toFixed(1)) + "%</span></div>"; };
  a.companies.forEach(c => {
    h += "<tr><td><b>" + esc(c.ticker) + '</b><div class="mute">' + esc(c.name || "") + " " + esc(c.period_end || "") + "</div></td><td>" + gbar(c.revenue_growth_yoy) + "</td><td>" + gbar(c.eps_growth_yoy) +
      '</td><td class="r">' + (c.net_margin === null ? "n/a" : esc(fx(c.net_margin, 1)) + "%") + '</td><td class="r">' + (c.operating_margin === null ? "n/a" : esc(fx(c.operating_margin, 1)) + "%") + "</td></tr>";
  });
  return h + "</table>";
}
function entryBlock(e) {
  if (!e) return empty("no entry check yet (run /trader-entry)");
  const cls = e.status === "triggered" ? "good" : (e.status === "waiting" ? "warn" : "mute");
  let h = '<div class="big ' + cls + '">' + esc(String(e.status || "unknown").toUpperCase()) + "</div><div><b>" + esc(e.symbol) + "</b> &middot; " + esc(e.setup || "") + " &middot; " + esc(e.date || "") + "</div>";
  const o = e.opening_range;
  if (o && num(o.high) !== null && num(o.low) !== null && num(e.price) !== null) {
    const lo = Number(o.low), hi = Number(o.high), px = Number(e.price), a = Math.min(lo, px), b = Math.max(hi, px), sp = (b - a) || 1;
    const X = v => 8 + (v - a) / sp * 304;
    h += '<svg viewBox="0 0 320 60" width="100%" role="img" aria-label="opening range and trigger price"><rect x="' + X(lo) + '" y="22" width="' + Math.max(2, X(hi) - X(lo)) + '" height="16" rx="4" fill="#22d3ee" fill-opacity=".25" stroke="#22d3ee"/>' +
      '<line x1="' + X(px) + '" x2="' + X(px) + '" y1="10" y2="50" stroke="#2dd4bf" stroke-width="2" style="filter:drop-shadow(0 0 4px #2dd4bf)"/><text x="' + X(lo) + '" y="56" font-size="10" fill="#6f94a9" text-anchor="start">' + esc(fx(lo)) +
      '</text><text x="' + X(hi) + '" y="56" font-size="10" fill="#6f94a9" text-anchor="end">' + esc(fx(hi)) + '</text><text x="' + X(px) + '" y="8" font-size="10" fill="#2dd4bf" text-anchor="middle">' + esc(fx(px)) + "</text></svg>";
  }
  const rows = [];
  if (e.time) rows.push(["Triggered at", e.time]);
  if (e.level !== null && e.level !== undefined) rows.push(["Level", inr(e.level)]);
  if (o) rows.push(["Opening range", inr(o.low) + " to " + inr(o.high) + " (" + o.minutes + " min)"]);
  if (rows.length) h += '<div class="kv" style="margin-top:8px">' + rows.map(r => "<div>" + esc(r[0]) + "</div><div>" + esc(r[1]) + "</div>").join("") + "</div>";
  if (e.reason) h += '<p class="mute">' + esc(e.reason) + "</p>";
  return h;
}
function budgetBlock(o, cfg) {
  if (!o) return empty("no sized order yet (run /trader-budget)");
  const lim = num((cfg || {}).max_loss_per_trade_usd);
  return o.orders.map(x => '<div class="order"><b>' + esc(String(x.side || "").toUpperCase()) + " " + esc(x.qty) + " " + esc(x.symbol) + '</b><div class="kv" style="margin-top:6px"><div>Order value</div><div>' + esc(inr(x.value)) +
    "</div><div>Max loss at the stop</div><div>" + esc(inr(x.max_loss)) + "</div></div>" + (lim && x.max_loss !== null ? bar("Per-trade limit", x.max_loss / lim, x.max_loss > lim ? "red" : "cyan", Math.round(100 * x.max_loss / lim) + "%") : "") +
    (x.why ? '<div class="note">' + esc(x.why) + "</div>" : "") + "</div>").join("");
}
function riskBlock(o) {
  if (!o) return empty("not checked yet (run /trader-risk)");
  let h = "";
  if (o.risk) {
    h += '<p><span class="verdict ' + (o.risk.block ? "BLOCK" : "PASS") + '">' + esc(o.risk.pass) + " PASS / " + esc(o.risk.block) + ' BLOCK</span> <span class="mute">risk check ' + esc(o.risk.now_ist || o.risk.date || "") + (o.risk.stale ? " (not from today)" : "") + "</span></p>";
    (o.risk.warnings || []).forEach(w => { h += '<div class="warn">' + esc(w) + "</div>"; });
  } else {
    h += '<p class="warn">trader-risk has not checked these orders yet (run /trader-risk).</p>';
  }
  h += o.orders.map(checklist).join("");
  return h + '<div class="note">The tick list reads your limits back for each order. The PASS or BLOCK verdict is trader-risk\'s.</div>';
}
function agentDetail(key, s) {
  switch (key) {
    case "scanner": return watchTable(s.watchlist, true);
    case "news": return newsList(s.news, 8);
    case "entry": return entryBlock(s.entry);
    case "exit": return planBlock(s);
    case "timemachine": return oddsBlock(s.timemachine, s.plan);
    case "budget": return budgetBlock(s.orders, s.config);
    case "risk": return riskBlock(s.orders);
    case "broker": return s.orders ? s.orders.orders.map(x => ticketCard(x, false)).join("") : empty("no order to show yet");
    case "alerts": return alertsList(s.alerts);
    case "analyst": return analystBlock(s.analyst);
  }
  return "";
}
function agentHead(a) {
  return '<div class="hd"><span class="nm st-' + esc(a.state) + '">' + esc(a.name) + '</span><span class="chip ' + ({blocked: "red", waiting: "amber", done: "green"}[a.state] || "") + '">' + esc(STATE_WORD[a.state]) + "</span></div>" +
    "<div>" + esc(a.line) + '</div><div class="mute" style="margin-bottom:10px">Last run ' + esc(a.mtime_ms ? ago(a.mtime_ms) + " (" + istStamp(a.mtime_ms) + " IST)" : "never") + "</div>";
}
function renderDetail(s) {
  const a = (s.agents || []).filter(x => x.key === sel)[0];
  if (!a) { put("detail", "<h2>Agent</h2>" + empty("click a sector of the wheel")); return; }
  put("detail", '<h2>Agent detail <span class="mute">click a sector</span></h2><div class="selname st-' + esc(a.state) + '">' + esc(a.name) + "</div>" + agentHead(a) + agentDetail(a.key, s));
}
function renderAgents(s) {
  put("agents", (s.agents || []).map(a => '<div class="panel">' + agentHead(a) + agentDetail(a.key, s) + "</div>").join(""));
}
function renderTrade(s) {
  put("t-ladder", "<h2>Price, stop and target</h2>" + planBlock(s));
  put("t-odds", "<h2>Time Machine odds</h2>" + oddsBlock(s.timemachine, s.plan));
  put("t-checks", "<h2>Risk checks</h2>" + riskBlock(s.orders));
  put("t-orders", "<h2>Order ticket</h2>" + (s.orders ? s.orders.orders.map(x => ticketCard(x, true)).join("") : empty("no order yet (run /trader-budget, then /trader-risk)")) +
    '<div class="note">Approving only records your yes in trader/state/broker.json, through trader-broker. Nothing is sent to a broker from this page.</div>');
}
function renderMarket(s) {
  put("m-watch", "<h2>Scanner watchlist</h2>" + watchTable(s.watchlist, true));
  const p = s.prices;
  put("m-prices", "<h2>Prices</h2>" + (p ? "<table><tr><th>Symbol</th><th class=\"r\">Last</th><th class=\"r\">Change</th></tr>" + Object.keys(p.prices).sort().map(k => {
    const c = p.change_pct[k];
    return "<tr><td><b>" + esc(k) + '</b></td><td class="r">' + esc(inr(p.prices[k])) + '</td><td class="r ' + (c > 0 ? "good" : (c < 0 ? "bad" : "mute")) + '">' + esc(c === undefined ? "" : (c > 0 ? "+" : "") + c.toFixed(2) + "%") + "</td></tr>";
  }).join("") + '</table><div class="note">As of ' + esc(p.as_of || "") + ". Delayed quotes; your broker's price is the one that fills.</div>" : empty("no prices yet (alerts.py quote --write)")));
  put("m-news", "<h2>News</h2>" + newsList(s.news, 30));
  put("m-alerts", "<h2>Alerts</h2>" + alertsList(s.alerts));
  put("m-analyst", "<h2>Analyst</h2>" + analystBlock(s.analyst));
}
/* ---------- portfolio (read-only Angel One data) ---------- */
function pnlBar(v, maxAbs) {
  if (num(v) === null) return '<span class="dimt">n/a</span>';
  const w = Math.min(100, maxAbs ? 100 * Math.abs(v) / maxAbs : 0);
  return '<div class="pbar"><div class="track"><div class="fill ' + (v < 0 ? "red" : "teal") + '" style="width:' + w.toFixed(0) + '%"></div></div><span class="num ' + pcls(v) + '">' + esc(pnlText(v)) + "</span></div>";
}
function connectSteps(s) {
  return "<h2>Holdings</h2>" + '<div class="mute">No Angel One data yet. This page only ever reads; it cannot place an order.</div><ol class="steps">' +
    "<li>On Angel One's SmartAPI portal create an app to get your API key, and enable TOTP to get the TOTP secret (the text under the QR code).</li>" +
    "<li>Install the SDK: <span class=\"fp\">python3 -m pip install smartapi-python pyotp logzero websocket-client</span></li>" +
    "<li>In the terminal that starts this dashboard set <span class=\"fp\">ANGEL_API_KEY</span>, <span class=\"fp\">ANGEL_CLIENT_CODE</span>, <span class=\"fp\">ANGEL_PIN</span> and <span class=\"fp\">ANGEL_TOTP_SECRET</span> with <span class=\"fp\">export NAME=...</span>. Never paste them in the chat.</li>" +
    "<li>Run <span class=\"fp\">python3 trader-dashboard/angel_portfolio.py</span>, or press Refresh from Angel One above.</li></ol>" +
    '<div class="note">All four variables set in this dashboard\'s terminal: ' + (s.angel_env ? "yes" : "no") + ".</div>";
}
function holdingsCard(pf) {
  const hs = pf.holdings, mx = Math.max.apply(null, hs.map(h => Math.abs(h.pnl || 0)).concat([1]));
  if (!hs.length) return "<h2>Holdings</h2>" + empty("no holdings in the last fetch");
  let h = "<h2>Holdings <span class=\"mute\">" + esc(hs.length) + " stocks, P&amp;L from the last traded price</span></h2><table><tr><th>Stock</th><th class=\"r\">Qty</th><th class=\"r\">Avg</th><th class=\"r\">Last</th><th class=\"r\">Invested</th><th class=\"r\">Value</th><th>P&amp;L</th><th class=\"r\">%</th></tr>";
  hs.forEach(x => {
    h += "<tr><td><b>" + esc(x.symbol) + '</b></td><td class="r">' + esc(fx(x.quantity, x.quantity % 1 ? 2 : 0)) + '</td><td class="r">' + esc(inr(x.average_price)) + '</td><td class="r">' + esc(inr(x.ltp)) +
      '</td><td class="r">' + esc(inr(x.invested, 0)) + '</td><td class="r">' + esc(inr(x.current_value, 0)) + "</td><td>" + pnlBar(x.pnl, mx) + '</td><td class="r ' + pcls(x.pnl_pct) + '">' + esc(num(x.pnl_pct) === null ? "n/a" : sgn(x.pnl_pct) + x.pnl_pct.toFixed(1) + "%") + "</td></tr>";
  });
  return h + "</table>";
}
function fnoCard(pf) {
  const rows = pf.fno, cash = pf.cash_positions, sm = pf.summary;
  let h = "<h2>F&amp;O positions <span class=\"mute\">" + esc(sm.open_fno_positions === null ? 0 : sm.open_fno_positions) + " open</span></h2>";
  const table = list => {
    let t = "<table><tr><th>Contract</th><th class=\"r\">Qty</th><th class=\"r\">Net price</th><th class=\"r\">Last</th><th class=\"r\">Realised</th><th class=\"r\">Unrealised</th></tr>";
    list.forEach(x => {
      t += "<tr" + (x.open ? "" : ' class="dimt"') + "><td><b>" + esc(x.symbol) + '</b><div class="mute">' + esc((x.product || "") + (x.open ? "" : " closed")) + '</div></td><td class="r">' + esc(num(x.quantity) === null ? "n/a" : x.quantity) +
        '</td><td class="r">' + esc(inr(x.net_price)) + '</td><td class="r">' + esc(inr(x.ltp)) + '</td><td class="r ' + pcls(x.realised_pnl) + '">' + esc(pnlText(x.realised_pnl)) + '</td><td class="r ' + pcls(x.unrealised_pnl) + '">' + esc(pnlText(x.unrealised_pnl)) + "</td></tr>";
    });
    return t + "</table>";
  };
  h += rows.length ? table(rows) + '<div class="kv" style="margin-top:10px"><div>Realised today and carried</div><div class="' + pcls(sm.fno_realised_pnl) + '">' + esc(pnlText(sm.fno_realised_pnl)) +
    '</div><div>Unrealised</div><div class="' + pcls(sm.fno_unrealised_pnl) + '">' + esc(pnlText(sm.fno_unrealised_pnl)) + "</div></div>" : empty("no F&O positions");
  if (cash.length) h += '<div class="mute" style="margin-top:12px">Intraday and other cash positions</div>' + table(cash);
  return h;
}
function marginCard(pf) {
  const m = pf.margin;
  if (!m) return "<h2>Funds and margin</h2>" + empty("no funds data in the last fetch");
  const rows = list => list.filter(r => num(r[1]) !== null).map(r => "<div>" + esc(r[0]) + '</div><div class="' + (r[2] || "") + '">' + esc(inr(r[1])) + "</div>").join("");
  const used = num(m.net_margin_used) || 0, free = num(m.clear_cash) || 0, tot = used + free;
  let h = "<h2>Funds and margin</h2>" + (tot > 0 ? bar("Cash free", free / tot, "teal", pc(free / tot)) + bar("Utilised", used / tot, "amber", pc(used / tot)) : "");
  h += '<div class="kv" style="margin-top:6px">' + rows([["Available cash", m.clear_cash, "good"], ["Utilised debits", m.net_margin_used], ["Net", m.net], ["Available limit margin", m.limit_margin],
    ["Intraday pay-in", m.intraday_payin], ["Collateral", m.collateral_available], ["M2M unrealised", m.m2m_unrealised, pcls(m.m2m_unrealised)], ["M2M realised", m.m2m_realised, pcls(m.m2m_realised)]]) + "</div>";
  const f = m.fno || {}, e = m.equity || {};
  if (Object.keys(f).length) h += '<div class="mute" style="margin-top:12px">F&amp;O</div><div class="kv">' + rows([["SPAN margin", f.span_margin_used], ["Exposure margin", f.exposure_margin_used], ["Option premium", f.option_premium_used]]) + "</div>";
  if (Object.keys(e).length) h += '<div class="mute" style="margin-top:12px">Equity</div><div class="kv">' + rows([["Holding sales", e.holding_sales_used], ["Payout", e.payout_used], ["Turnover", e.turnover_used]]) + "</div>";
  return h;
}
function sipCard(pf) {
  const sp = pf.sip;
  if (!sp) return "<h2>SIPs and mutual funds</h2>" + '<div class="chip amber">NOT AVAILABLE FROM THE ANGEL ONE API</div><p class="mute">' + esc(pf.sip_note || "The SmartAPI SDK has no mutual fund or SIP call. Export your SIP statement from the Angel One app as CSV and run: python3 trader-dashboard/angel_portfolio.py --import-sip FILE.csv") + "</p>";
  const t = sp.totals || {};
  let h = '<h2>SIPs and mutual funds <span class="chip amber">' + esc(sp.label) + "</span></h2><table><tr><th>Scheme</th><th class=\"r\">Invested</th><th class=\"r\">Current</th><th class=\"r\">P&amp;L</th><th class=\"r\">SIP</th></tr>";
  sp.funds.forEach(x => {
    const pnl = (num(x.current_value) !== null && num(x.invested) !== null) ? x.current_value - x.invested : null;
    h += "<tr><td><b>" + esc(x.scheme) + '</b></td><td class="r">' + esc(inr(x.invested, 0)) + '</td><td class="r">' + esc(inr(x.current_value, 0)) + '</td><td class="r ' + pcls(pnl) + '">' + esc(pnlText(pnl)) +
      '</td><td class="r">' + esc(inr(x.sip_amount, 0)) + ' <span class="mute">' + esc(x.frequency || "") + "</span></td></tr>";
  });
  return h + '</table><div class="kv" style="margin-top:10px"><div>Total invested</div><div>' + esc(inr(t.invested, 0)) + "</div><div>Current value</div><div>" + esc(inr(t.current_value, 0)) +
    "</div><div>Monthly SIP total</div><div>" + esc(inr(t.monthly_sip, 0)) + '</div></div><div class="note">From ' + esc(sp.source_file || "a file you imported") + " at " + esc(sp.imported_at || "n/a") + ". Not a live Angel One feed.</div>";
}
function renderPortfolio(s) {
  const pf = s.portfolio, meta = $("pf-meta");
  meta.textContent = (pf ? "Last fetched " + (pf.fetched_at || "never") + (pf.file_ms ? " (file written " + ago(pf.file_ms) + ")" : "") : "No portfolio file yet") +
    " | Angel One variables " + (s.angel_env ? "all set: Refresh calls Angel One, read-only" : "not all set: Refresh only re-reads the file");
  if (!pf) {
    show("pf-dials", ""); show("pf-fno", ""); show("pf-margin", ""); show("pf-sip", "");
    show("pf-hold", connectSteps(s)); put("pf-issues", "");
    return;
  }
  const sm = pf.summary, m = pf.margin || {}, up = num(sm.pnl) !== null && sm.pnl >= 0, pcol = num(sm.pnl) === null ? "#6e8fa3" : (up ? "#2dd4bf" : "#ff4d5e");
  const inv = num(sm.invested) || 0, val = num(sm.current_value), free = num(m.clear_cash), used = num(m.net_margin_used);
  const fnoPnl = (num(sm.fno_realised_pnl) || 0) + (num(sm.fno_unrealised_pnl) || 0);
  const cap = pf.capital || {}, day = num(sm.day_change), capCol = cap.over ? "#ff4d5e" : (num(cap.pct) !== null && cap.pct >= 70 ? "#fbbf24" : "#22d3ee");
  const pk = v => sgn(v) + lakh(v);
  show("pf-dials", "<h2>Capital, value and P&amp;L</h2><div class=\"dials6\">" +
    dial("pk", cap.limit ? Math.min(1, cap.used / cap.limit) : 0, lakh(cap.used || 0), "Capital used", "of " + inr(cap.limit, 0) + " limit (" + (num(cap.pct) === null ? "n/a" : cap.pct.toFixed(0) + "%") + ")", capCol) +
    dial("pi", 1, lakh(inv), "Invested", (sm.holdings_count || 0) + " holdings", "#22d3ee") +
    dial("pv", val === null ? 0 : val / Math.max(inv, val, 1), val === null ? "n/a" : lakh(val), "Current value", (sm.priced_holdings || 0) + " priced", "#2dd4bf") +
    dial("pp", num(sm.pnl_pct) === null ? 0 : Math.min(1, Math.abs(sm.pnl_pct) / 25), num(sm.pnl_pct) === null ? "n/a" : sgn(sm.pnl_pct) + sm.pnl_pct.toFixed(1) + "%", "Total P&L", pnlText(sm.pnl), pcol) +
    dial("pd", day === null || !inv ? 0 : Math.min(1, Math.abs(day) / inv * 20), day === null ? "n/a" : pk(day), "Day P&L", day === null ? "no previous close sent" : "vs previous close", day === null ? "#6e8fa3" : (day < 0 ? "#ff4d5e" : "#2dd4bf")) +
    dial("pn", Math.min(1, Math.abs(fnoPnl) / 50000), pnlText(fnoPnl).replace("Rs ", ""), "F&O P&L", "realised + unrealised", fnoPnl < 0 ? "#ff4d5e" : "#2dd4bf") +
    (free === null ? "" : dial("pc", (free + (used || 0)) ? free / (free + (used || 0)) : 0, lakh(free), "Free cash", "clear cash", "#22d3ee")) +
    (used === null ? "" : dial("pm", (free + used) ? used / (free + used) : 0, lakh(used), "Utilised", "utilised debits", "#fbbf24")) + "</div>");
  show("pf-hold", holdingsCard(pf)); show("pf-fno", fnoCard(pf)); show("pf-margin", marginCard(pf)); show("pf-sip", sipCard(pf));
  put("pf-issues", (cap.over ? '<div class="bad" style="margin-top:8px"><b>Over your capital limit:</b> ' + esc(inr(cap.used, 0)) + " used against " + esc(inr(cap.limit, 0)) + " (holdings cost " + esc(inr(cap.holdings_cost, 0)) + " + open positions cost " + esc(inr(cap.positions_cost, 0)) + ").</div>" : "") +
    '<div class="note">Capital used = what you paid for the holdings + the cost of open positions. Margin is shown separately. The limit is max_total_capital_inr in trader/config.json (default Rs 50,000).</div>' +
    (pf.errors.length ? '<div class="warn" style="margin-top:8px"><b>Some Angel One calls failed</b> (the rest still shows):</div>' + pf.errors.map(e => '<div class="bad">' + esc(e) + "</div>").join("") : "") +
    (pf.notes.length ? '<div class="note" style="margin-top:8px">' + pf.notes.map(esc).join("<br>") + "</div>" : ""));
}
function portfolioRefresh() {
  const b = $("prefresh"), m = $("pf-msg");
  b.disabled = true; m.className = "msg mute"; m.textContent = "Asking Angel One (read-only calls, about 5 seconds)...";
  fetch("/api/portfolio/refresh", {method: "POST", headers: {"Content-Type": "application/json", "X-Dashboard-Token": TOKEN}, body: "{}"})
    .then(r => r.json().then(j => ({ok: r.ok, j: j})))
    .then(res => {
      m.className = "msg " + (res.ok ? (res.j.refreshed ? "good" : "warn") : "bad");
      m.textContent = res.ok ? (res.j.message || "done") : (res.j.error || "refresh failed");
      b.disabled = false;
      if (res.ok) setTimeout(refresh, 300);
    }).catch(() => { m.className = "msg bad"; m.textContent = "request failed"; b.disabled = false; });
}
function renderLog(s) {
  const rows = s.log || [];
  put("logp", "<h2>Activity log <span class=\"mute\">what each agent last wrote, newest first</span></h2>" + (rows.length ? '<ul class="log">' + rows.map(r => {
    const a = (s.agents || []).filter(x => x.key === r.agent)[0];
    return '<li><span class="num mute">' + esc(istStamp(r.ms)) + '</span><span class="nm st-' + esc(a ? a.state : "idle") + '" style="font-weight:800;letter-spacing:.1em;text-transform:uppercase;font-size:12px">' + esc(r.agent) + "</span><span>" + esc(r.text) + ' <span class="dimt">' + esc(r.file) + " &middot; " + esc(ago(r.ms)) + "</span></span></li>";
  }).join("") + "</ul>" : empty("no agent has written a file yet")));
}
function renderChips(s) {
  const cfg = s.config || {}, c = s.clock || {};
  put("chips", (s.demo ? '<span class="chip amber">DEMO DATA</span>' : "") + (cfg.paper === false ? '<span class="chip red">LIVE</span>' : '<span class="chip">PAPER / DRY RUN</span>') +
    (c.available ? '<span class="chip ' + (c.open ? "green" : "") + '">NSE ' + (c.open ? "OPEN" : "CLOSED") + "</span>" : "") +
    '<span class="chip" title="' + esc(s.trader_dir) + '">' + esc(s.today) + "</span>");
}
function render(s) {
  if (!sel || !(s.agents || []).some(a => a.key === sel)) {
    const p = s.pipeline || {}, st = p.active === null || p.active === undefined ? null : p.stages[p.active];
    sel = st ? st.key : "scanner";
  }
  renderChips(s); renderDials(s); renderWheel(s); renderPipe(s); renderDetail(s); renderAgents(s); renderTrade(s); renderMarket(s); renderPortfolio(s); renderLog(s);
}
function refresh() {
  fetch("/api/state", {cache: "no-store"}).then(r => r.json()).then(s => { S = s; fetchedAt = Date.now(); render(s); })
    .catch(() => { put("chips", '<span class="chip red">cannot reach the dashboard server</span>'); });
}

/* ---------- interaction ---------- */
function setTab(t) {
  tab = t;
  document.querySelectorAll("nav button").forEach(b => b.classList.toggle("on", b.getAttribute("data-tab") === t));
  document.querySelectorAll(".tab").forEach(p => p.classList.toggle("on", p.id === "tab-" + t));
  try { history.replaceState(null, "", "#" + t); } catch (e) { /* file or sandbox: no history */ }
}
function pick(key) { sel = key; if (S) { renderWheel(S); renderDetail(S); } setTab("command"); }
document.addEventListener("click", ev => {
  const t = ev.target;
  if (!t.closest) return;
  const nb = t.closest("nav button");
  if (nb) { setTab(nb.getAttribute("data-tab")); return; }
  const gt = t.closest("[data-gotab]");
  if (gt) { setTab(gt.getAttribute("data-gotab")); return; }
  if (t.closest("#prefresh")) { portfolioRefresh(); return; }
  const ag = t.closest("[data-agent]");
  if (ag) { pick(ag.getAttribute("data-agent")); return; }
  const btn = t.closest("button.go");
  if (btn && !btn.disabled) approve(btn);
});
document.addEventListener("keydown", ev => {
  if ((ev.key === "Enter" || ev.key === " ") && ev.target.closest && ev.target.closest(".sec")) { ev.preventDefault(); pick(ev.target.closest(".sec").getAttribute("data-agent")); }
});
function syncApprove(box) {
  const ok = box.getAttribute("data-ready") === "1" && box.querySelector(".yes").value.trim().toUpperCase() === "YES" &&
    box.querySelector(".fpi").value.trim() === box.getAttribute("data-fp");
  box.querySelector(".go").disabled = !ok;
}
document.addEventListener("input", ev => { const box = ev.target.closest ? ev.target.closest(".approve") : null; if (box) syncApprove(box); });
function approve(btn) {
  const box = btn.closest(".approve"), msg = box.nextElementSibling;
  btn.disabled = true;
  fetch("/api/approve", {method: "POST", headers: {"Content-Type": "application/json", "X-Dashboard-Token": TOKEN},
    body: JSON.stringify({fingerprint: box.getAttribute("data-fp"), yes: box.querySelector(".yes").value, typed_fingerprint: box.querySelector(".fpi").value})})
    .then(r => r.json().then(j => ({ok: r.ok, j: j})))
    .then(res => {
      msg.className = "msg " + (res.ok ? "good" : "bad");
      msg.textContent = res.ok ? "Recorded your yes. Nothing was sent to a broker. " + (res.j.message || "") : (res.j.error || "not recorded");
      if (res.ok) setTimeout(refresh, 400);
    }).catch(() => { msg.className = "msg bad"; msg.textContent = "request failed"; });
}
const start = (location.hash || "").replace("#", "");
if (["command", "agents", "trade", "market", "portfolio", "log"].indexOf(start) >= 0) setTab(start);
refresh();
setInterval(refresh, 5000);
setInterval(tickDials, 1000);
</script>
</body>
</html>
"""


def render_page(nonce, token):
    return PAGE.replace("__INR_JS__", INR_JS).replace("__NONCE__", nonce).replace("__TOKEN__", token)


# ---------------------------------------------------------------- the server

class App(object):
    """Everything a request handler needs."""

    def __init__(self, folder, mods, demo=False, cleanup=None):
        self.folder = folder
        self.mods = mods
        self.demo = demo
        self.cleanup = cleanup
        self.token = secrets.token_hex(16)
        self.lock = threading.Lock()
        self.port = None
        self.environ = os.environ  # tests swap this
        self.portfolio_fetch = None  # tests swap this for a fake fetch
        self._angel = None

    def angel(self):
        if self._angel is None:
            try:
                self._angel = load_module("trader-dashboard", "angel_portfolio")
            except Exception:
                return None
        return self._angel


def make_handler(app):
    class Handler(http.server.BaseHTTPRequestHandler):
        server_version = "TraderDashboard"
        sys_version = ""

        def log_message(self, fmt, *args):  # keep the terminal quiet
            pass

        # -- guards
        def host_ok(self):
            host = (self.headers.get("Host") or "").strip().lower()
            if host.startswith("["):
                name, _, rest = host.partition("]")
                name, port = name + "]", rest.lstrip(":")
            else:
                name, _, port = host.partition(":")
            if name not in LOCAL_HOSTS:
                return False
            return port in ("", str(app.port))

        def origin_ok(self):
            origin = self.headers.get("Origin")
            if not origin:
                return True
            return origin.lower() in ["http://%s:%s" % (h, app.port) for h in LOCAL_HOSTS]

        def send(self, status, body, ctype, extra=None):
            data = body if isinstance(body, bytes) else body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def send_json(self, status, doc):
            self.send(status, json.dumps(doc), "application/json; charset=utf-8")

        # -- routes
        def do_GET(self):
            if not self.host_ok():
                return self.send_json(403, {"error": "this dashboard only answers on localhost"})
            path = self.path.split("?", 1)[0]
            if path in ("/", "/index.html"):
                nonce = secrets.token_hex(12)
                csp = ("default-src 'none'; script-src 'nonce-%s'; style-src 'unsafe-inline'; connect-src 'self'; "
                       "base-uri 'none'; form-action 'none'; frame-ancestors 'none'" % nonce)
                return self.send(200, render_page(nonce, app.token), "text/html; charset=utf-8",
                                 {"Content-Security-Policy": csp})
            if path == "/api/state":
                try:
                    return self.send_json(200, build_state(app.folder, app.mods, demo=app.demo))
                except Exception as e:  # last resort: report, never crash the server
                    return self.send_json(500, {"error": "could not build the state: %s" % e})
            return self.send_json(404, {"error": "not found"})

        def do_POST(self):
            if not self.host_ok() or not self.origin_ok():
                return self.send_json(403, {"error": "this dashboard only answers on localhost"})
            route = self.path.split("?", 1)[0]
            if route not in ("/api/approve", "/api/portfolio/refresh"):
                return self.send_json(404, {"error": "not found"})
            if not secrets.compare_digest(self.headers.get("X-Dashboard-Token") or "", app.token):
                return self.send_json(403, {"error": "missing or wrong dashboard token; reload the page"})
            if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
                return self.send_json(415, {"error": "send application/json"})
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if length < 0 or length > MAX_BODY:
                return self.send_json(413, {"error": "request too large"})
            try:
                payload = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            except (ValueError, UnicodeDecodeError):
                return self.send_json(400, {"error": "bad JSON"})
            if route == "/api/portfolio/refresh":
                try:
                    return self.send_json(200, refresh_portfolio(app))
                except ApproveError as e:
                    return self.send_json(e.status, {"error": str(e)})
                except Exception as e:
                    return self.send_json(500, {"error": "could not refresh the portfolio: %s" % e})
            try:
                return self.send_json(200, approve(app.folder, app.mods.get("ticket"), payload, app.lock))
            except ApproveError as e:
                return self.send_json(e.status, {"error": str(e)})
            except Exception as e:
                return self.send_json(500, {"error": "could not record the yes: %s" % e})

        def do_PUT(self):
            self.send_json(405, {"error": "method not allowed"})

        do_DELETE = do_PATCH = do_PUT

        def do_OPTIONS(self):  # no CORS: a preflight gets nothing
            self.send_json(405, {"error": "method not allowed"})

    return Handler


def make_server(app, port=DEFAULT_PORT):
    """A server bound to 127.0.0.1 only. port 0 picks a free port."""
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), make_handler(app))
    srv.daemon_threads = True
    app.port = srv.server_address[1]
    return srv


def load_mods():
    mods = {}
    for key, folder, name in (("alerts", "trader-alerts", "alerts"), ("ticket", "trader-broker", "ticket")):
        try:
            mods[key] = load_module(folder, name)
        except Exception as e:
            print("note: could not load %s/%s.py (%s); that part will show no data" % (folder, name, e),
                  file=sys.stderr)
            mods[key] = None
    return mods


# ---------------------------------------------------------------- demo data

def demo_portfolio(utc):
    """A sample portfolio shaped like Angel One's responses and run through the real builder (about Rs 50,000 of capital)."""
    ap = load_module("trader-dashboard", "angel_portfolio")

    def h(sym, token, isin, qty, avg, ltp, close):
        return {"tradingsymbol": sym + "-EQ", "exchange": "NSE", "isin": isin, "symboltoken": token, "quantity": qty,
                "averageprice": avg, "ltp": ltp, "close": close, "product": "DELIVERY"}
    holdings = {"status": True, "message": "SUCCESS", "data": [
        h("RELIANCE", "2885", "INE002A01018", 6, 1185.4, 1291.4, 1272.0),
        h("TCS", "11536", "INE467B01029", 2, 3650.0, 3921.5, 3930.0),
        h("HDFCBANK", "1333", "INE040A01034", 5, 1560.0, 1722.9, 1709.5),
        h("ITC", "1660", "INE154A01025", 30, 412.0, 398.6, 401.2),
        h("INFY", "1594", "INE009A01021", 2, 1890.0, 1822.6, 1830.4),
        h("SBIN", "3045", "INE062A01020", 8, 790.0, 842.35, 835.1)]}
    positions = {"status": True, "message": "SUCCESS", "data": [
        {"tradingsymbol": "NIFTY25NOV2525000CE", "exchange": "NFO", "producttype": "CARRYFORWARD",
         "instrumenttype": "OPTIDX", "symboltoken": "52001", "netqty": "75", "avgnetprice": "38.00", "ltp": "52.40",
         "realisedprofitandloss": "1250.00", "unrealisedprofitandloss": "1080.00"},
        {"tradingsymbol": "BANKNIFTY25NOV2552000CE", "exchange": "NFO", "producttype": "INTRADAY",
         "instrumenttype": "OPTIDX", "symboltoken": "52002", "netqty": "0", "avgnetprice": "0.00", "ltp": "0.00",
         "realisedprofitandloss": "-2140.00", "unrealisedprofitandloss": "0.00"}]}
    rms = {"status": True, "message": "SUCCESS", "data": {
        "net": "5210.40", "availablecash": "5560.40", "availableintradaypayin": "0.00", "availablelimitmargin": "5560.40",
        "collateral": "0.00", "m2munrealized": "1080.00", "m2mrealized": "-890.00", "utiliseddebits": "350.00",
        "utilisedspan": "0.00", "utilisedoptionpremium": "0.00", "utilisedholdingsales": "0.00",
        "utilisedexposure": "0.00", "utilisedturnover": "0.00", "utilisedpayout": "0.00"}}
    doc = ap.build_document(holdings, positions, rms, {"exchanges": ["NSE", "BSE", "NFO"],
                                                       "products": ["DELIVERY", "INTRADAY", "CARRYFORWARD"]}, {},
                            utc=utc)
    doc["sip"] = {"label": "imported, not live (demo sample)", "source_file": "demo-sips.csv",
                  "imported_at": doc["fetched_at"],
                  "funds": [{"scheme": "UTI Nifty 50 Index Fund", "invested": 12000.0, "current_value": 12870.0,
                             "sip_amount": 1000.0, "frequency": "monthly", "units": None},
                            {"scheme": "Parag Parikh Flexi Cap Fund", "invested": 6000.0, "current_value": 6890.0,
                             "sip_amount": 500.0, "frequency": "monthly", "units": None}],
                  "totals": {"invested": 18000.0, "current_value": 19760.0, "monthly_sip": 1500.0, "pnl": 1760.0}}
    return doc


def build_demo(root, ticket_mod, utc=None):
    """Write realistic sample files (RELIANCE, TCS, SBIN) into root, dated today in IST."""
    utc = utc or now_utc()
    today = ist_today(utc)
    stamp = utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    f = Folder(root)
    # trader-broker builds its Angel One ticket from Angel's instrument master; a tiny sample keeps the demo offline
    master = f.p("state", "OpenAPIScripMaster.json")
    write_json(master, [{"token": tok, "symbol": sym + "-EQ", "name": sym, "expiry": "", "strike": "-1.000000",
                         "lotsize": "1", "instrumenttype": "", "exch_seg": "NSE", "tick_size": "5.000000"}
                        for sym, tok in (("RELIANCE", "2885"), ("SBIN", "3045"), ("TCS", "11536"), ("INFY", "1594"),
                                         ("ITC", "1660"), ("HDFCBANK", "1333"))])
    write_json(f.config, {"paper": True, "broker": "angel", "scrip_master": master, "capital": 500000,
                          "max_total_capital_inr": 50000, "max_loss_per_trade_usd": 1000,
                          "max_daily_loss_usd": 3000, "max_trades_per_day": 3, "min_reward_risk": 1,
                          "no_entries_before": "09:30", "no_entries_after": "15:00", "flat_by": "15:15"})
    write_json(f.p("watchlist.json"), {
        "created_by": "trader-scanner", "mode": "orb", "as_of": "demo " + today, "universe": 495, "scanned": 493,
        "hits": [{"symbol": "RELIANCE", "setups": ["orb"], "price": 1290.0,
                  "spark": [1262, 1266, 1264, 1271, 1275, 1273, 1279, 1284, 1281, 1288, 1290]},
                 {"symbol": "SBIN", "setups": ["orb"], "price": 842.35,
                  "spark": [828, 830, 829, 833, 836, 835, 838, 837, 840, 841, 842.35]},
                 {"symbol": "TCS", "setups": ["20d-high"], "price": 3921.5,
                  "spark": [3850, 3862, 3871, 3866, 3880, 3895, 3902, 3899, 3915, 3918, 3921.5]},
                 {"symbol": "M&M", "setups": ["bull-flag"], "price": 3105.2,
                  "spark": [3180, 3170, 3150, 3128, 3120, 3101, 3098, 3104, 3099, 3103, 3105.2]},
                 {"symbol": "INFY", "setups": ["reclaim-20dma"], "price": 1822.6,
                  "spark": [1790, 1794, 1801, 1798, 1805, 1812, 1809, 1815, 1819, 1821, 1822.6]}]})
    write_json(f.p("entry.json"), {
        "created_by": "trader-entry", "symbol": "RELIANCE.NS", "setup": "orb", "side": "buy", "date": today,
        "status": "triggered", "time": "10:15 AM", "price": 1290.0, "level": None, "interval": "5m",
        "opening_range": {"high": 1288.0, "low": 1275.0, "minutes": 15}, "checked_at": stamp,
        "reason": "the 10:10 bar closed at 1290.00, above the range high 1288.00"})
    write_json(f.p("plan.json"), {
        "created_by": "trader-exit", "symbol": "RELIANCE.NS", "currency": "INR", "exchange": "NSE", "side": "buy",
        "date": today, "setup": "orb", "entry": 1290.0, "entry_time": "10:15 AM",
        "opening_range": {"high": 1288.0, "low": 1275.0, "minutes": 15}, "stop": 1281.5,
        "stop_label": "opening-range midpoint", "target": 1298.5, "target_r": 1.0, "target_label": "1R",
        "risk_per_share": 8.5, "reward_risk": 1.0, "flat_by": "15:15"})
    write_json(f.p("timemachine.json"), {
        "created_by": "trader-timemachine", "plan": {"symbol": "RELIANCE.NS"}, "data": {"symbol": "RELIANCE.NS"},
        "mc": {"replays": 10000, "seed": 19, "until": "15:30", "p_target": 0.381, "p_stop": 0.317,
               "p_neither": 0.302, "p_green": 0.512, "avg_R": 0.064, "median_close": 1291.4,
               "p5_close": 1262.2, "p95_close": 1322.8},
        "history": {"sessions": 54, "triggered": 31, "trades": (
            [{"outcome": "target"}] * 13 + [{"outcome": "stop"}] * 12 + [{"outcome": "close"}] * 6)},
        "verdict": "Close to a coin flip: the target is a little more likely than the stop.",
        "verdict_notes": ["30.2 % of the replays hit neither by 15:30; the price at 15:30 decides those."]})
    orders = [
        {"symbol": "RELIANCE", "side": "buy", "qty": "117", "type": "market", "time_in_force": "day",
         "order_class": "bracket", "take_profit_limit_price": "1298.50", "stop_loss_stop_price": "1281.50",
         "exchange": "NSE", "product": "MIS",
         "why": "opening-range breakout on RELIANCE: 117 shares, bound by your Rs 1,000 max loss per trade "
                "(117 x 8.5 = Rs 994.50 at the stop)",
         "plan": {"entry": 1290.0, "stop": 1281.5, "target": 1298.5, "risk_per_share": 8.5, "max_loss": 994.5,
                  "setup": "orb", "entry_time": "10:15 AM", "flat_by": "15:15"}},
        {"symbol": "SBIN", "side": "buy", "qty": "400", "type": "market", "time_in_force": "day",
         "order_class": "bracket", "take_profit_limit_price": "850.00", "stop_loss_stop_price": "832.00",
         "exchange": "NSE", "product": "MIS",
         "why": "opening-range breakout on SBIN: 400 shares at the position cap",
         "plan": {"entry": 842.35, "stop": 832.0, "target": 850.0, "risk_per_share": 10.35, "max_loss": 4140.0,
                  "setup": "orb", "entry_time": "10:25 AM", "flat_by": "15:15"}}]
    write_json(f.orders, {"created_by": "trader-budget", "created_at": stamp, "status": "proposed", "paper": True,
                          "orders": orders})
    fps = [ticket_mod.fingerprint(o) if ticket_mod else hashlib.sha256(o["symbol"].encode()).hexdigest()[:16]
           for o in orders]
    write_json(f.risk, {
        "date": today, "now_ist": (utc + IST).strftime("%Y-%m-%d %H:%M"), "paper": True, "pass": 1, "block": 1,
        "warnings": [], "cash_after": 349100.0,
        "today": {"orders_placed": 0, "entries_placed": 0, "loss_at_risk": 0.0},
        "results": [
            {"index": 1, "symbol": "RELIANCE", "side": "buy", "kind": "entry", "fingerprint": fps[0],
             "verdict": "PASS", "reasons": [], "warnings": [], "info": ["stop and max loss are inside your limits"]},
            {"index": 2, "symbol": "SBIN", "side": "buy", "kind": "entry", "fingerprint": fps[1],
             "verdict": "BLOCK", "warnings": [], "info": [],
             "reasons": ["max loss: Rs 4,140.00 at the stop is over your Rs 1,000 max loss per trade"]}]})
    write_json(f.p("alerts.json"), {"rules": [
        {"id": "reliance-plan-stop", "symbol": "RELIANCE", "type": "stop", "price": 1281.5, "date": today,
         "note": "plan stop"},
        {"id": "reliance-plan-target", "symbol": "RELIANCE", "type": "target", "price": 1298.5, "date": today,
         "note": "plan target"},
        {"id": "flat-by", "type": "time", "at": "15:15", "note": "flat by close"}]})
    write_json(f.p("state", "alerts.json"), {"rung": {}, "last_check": stamp})
    write_json(f.p("prices.json"), {
        "as_of": stamp, "prices": {"RELIANCE": 1291.4, "TCS": 3921.5, "SBIN": 842.35, "M&M": 3105.2},
        "detail": {"RELIANCE": {"prev_close": 1272.0}, "TCS": {"prev_close": 3930.0},
                   "SBIN": {"prev_close": 835.1}, "M&M": {"prev_close": 3101.0}}})
    write_json(f.p("news.json"), {"items": [
        {"title": "Reliance Industries board to meet on Q2 results", "ticker": "RELIANCE.NS",
         "tags": ["earnings"], "time": today + " 09:40 IST", "link": "https://example.com/reliance",
         "important": True},
        {"title": "SBI hikes MCLR by 5 bps <i>across tenors</i> & cuts fees", "ticker": "SBIN.NS",
         "tags": ["macro"], "time": today + " 09:05 IST", "link": "javascript:alert(1)"},
        {"title": "TCS wins large deal from a European bank", "ticker": "TCS.NS", "tags": ["deal"],
         "time": today + " 08:30 IST", "link": None}]})
    write_json(f.p("metrics.json"), {"as_of": today, "companies": [
        {"ticker": "RELIANCE", "name": "Reliance Industries", "currency": "INR", "period_end": "2026-09-30",
         "revenue_ttm": 9.62e11, "net_income_ttm": 7.9e10, "eps_ttm": 58.4, "revenue_growth_yoy": 9.8,
         "eps_growth_yoy": 12.1, "gross_margin": 31.2, "operating_margin": 16.4, "net_margin": 8.2},
        {"ticker": "TCS", "name": "Tata Consultancy Services", "currency": "INR", "period_end": "2026-09-30",
         "revenue_ttm": 2.58e11, "net_income_ttm": 4.9e10, "eps_ttm": 135.2, "revenue_growth_yoy": 5.1,
         "eps_growth_yoy": 6.4, "gross_margin": 38.5, "operating_margin": 24.9, "net_margin": 19.0},
        {"ticker": "SBIN", "name": "State Bank of India", "currency": "INR", "period_end": "2026-09-30",
         "revenue_ttm": 5.1e11, "net_income_ttm": 7.1e10, "eps_ttm": 79.6, "revenue_growth_yoy": 11.3,
         "eps_growth_yoy": -2.7, "operating_margin": 21.0, "net_margin": 13.9}]})
    write_json(f.p("portfolio.json"), demo_portfolio(utc))
    # stagger the file times so each agent shows a believable "last run": the news monitor is live right now
    now = epoch_ms(utc) / 1000.0
    for rel, back in (("watchlist.json", 5700), ("news.json", 15), ("entry.json", 3000), ("plan.json", 2880),
                      ("timemachine.json", 2820), ("orders.json", 2760), ("metrics.json", 10800),
                      (os.path.join("state", "risk.json"), 2700), ("alerts.json", 1800),
                      (os.path.join("state", "alerts.json"), 600), ("prices.json", 90), ("portfolio.json", 40)):
        try:
            os.utime(f.p(rel), (now - back, now - back))
        except OSError:
            pass
    return f


# ---------------------------------------------------------------- main

def main(argv=None):
    ap = argparse.ArgumentParser(description="Local dashboard for the India day-trading pack.")
    ap.add_argument("--trader-dir", default="trader", help="the trader/ folder to read (default ./trader)")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT, help="port on 127.0.0.1 (default %d)" % DEFAULT_PORT)
    ap.add_argument("--demo", action="store_true", help="serve sample data (RELIANCE, TCS, SBIN) from a temp folder")
    a = ap.parse_args(argv)
    mods = load_mods()
    cleanup = None
    if a.demo:
        tmp = tempfile.mkdtemp(prefix="trader-dashboard-demo-")
        folder = build_demo(tmp, mods.get("ticket"))
        cleanup = tmp
    else:
        folder = Folder(a.trader_dir)
        if not os.path.isdir(a.trader_dir):
            print("note: %s does not exist yet; every panel will say 'no data yet'" % a.trader_dir)
    app = App(folder, mods, demo=a.demo, cleanup=cleanup)
    try:
        srv = make_server(app, a.port)
    except OSError as e:
        print("cannot listen on 127.0.0.1:%d (%s); try --port" % (a.port, e), file=sys.stderr)
        if cleanup:
            shutil.rmtree(cleanup, ignore_errors=True)
        return 1
    print("Trader dashboard on http://127.0.0.1:%d  (Ctrl+C to stop)" % app.port)
    print("Read-only; the Approve button only records your yes, it never sends an order.")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        srv.server_close()
        if cleanup:
            shutil.rmtree(cleanup, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
