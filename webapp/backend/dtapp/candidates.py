"""Candidate engine. The AI explains news; it never supplies a price. Entry, stop, target, size and the
risk verdict all come from the repo's deterministic tools (trader-entry, trader-exit, trader-budget, trader-risk).

States: WATCH, CANDIDATE, CONDITIONAL, NO TRADE, INVALIDATED."""
import datetime
import json
from decimal import Decimal

from . import legacy
from .clock import hhmm, iso, naive_utc, to_ist
from .market import reaction

DISCLAIMER = "Not financial advice; signals can fail and stops may slip."
USABLE = ("LIVE", "DELAYED", "DEMO")      # STALE and UNAVAILABLE data can never produce a current candidate


def _card(symbol, state, news, why, **kw):
    c = {"symbol": symbol, "market": "NSE", "state": state, "why": why, "news": news, "disclaimer": DISCLAIMER,
         "setup": None, "entry": None, "stop": None, "target": None, "reward_risk": None, "qty": None,
         "risk": None, "condition": None, "invalidation": None, "market_response": None, "data": None,
         "uncertainties": []}
    c.update(kw)
    return c


def news_brief(item):
    a = item.get("analysis") or {}
    data = a.get("data") if a.get("status") == "ok" else None
    return {"id": item["id"], "headline": item["headline"], "source_name": item["source_name"], "kind": item["kind"],
            "published_at": item["published_at"], "sources": item.get("sources", []),
            "impact": data["impact"] if data else None, "analysis_status": a.get("status", "unavailable"),
            "summary": (data["facts"][:2] if data else [])}


def _age_hours(item, now):
    if not item.get("published_at"):
        return None
    return (to_ist(now) - to_ist(datetime.datetime.fromisoformat(item["published_at"]))).total_seconds() / 3600.0


def is_recent(item, now, max_hours):
    age = _age_hours(item, now)
    return age is not None and -0.1 <= age <= max_hours


def evaluate_symbol(symbol, item, res, now, s, cfg, deployed=0.0, entered_today=None):
    """One card for one (symbol, news item) pair. `res` is the market provider's chart result.
    Pure apart from the repo's pure functions, so tests can drive it with fixtures."""
    entry_mod, exit_mod, size_mod, risk_mod = legacy.entry(), legacy.exit_(), legacy.size(), legacy.risk()
    brief = news_brief(item)
    data = {"status": res["status"], "source": res["source"], "as_of": iso(res["as_of"]) if res["as_of"] else None,
            "error": res.get("error")}
    unc = []
    age = _age_hours(item, now)
    if age is None or age > s.news_max_age_hours or age < -0.1:
        return _card(symbol, "NO TRADE", brief, "the news is older than %d hours or has no usable timestamp"
                     % s.news_max_age_hours, data=data)
    if item["mapping_confidence"] == "low":
        return _card(symbol, "NO TRADE", brief, "the headline's link to %s is low confidence" % symbol, data=data)
    if res["status"] not in USABLE or not res.get("chart"):
        why = ("price feed unavailable: %s" % (res.get("error") or "no data") if res["status"] == "UNAVAILABLE"
               else "price data is STALE (last data %s): no current setup can be judged" % data["as_of"])
        return _card(symbol, "NO TRADE", brief, why, data=data)
    react = reaction(res, datetime.datetime.fromisoformat(item["published_at"]), now)
    a = item.get("analysis") or {}
    impact = a["data"]["impact"] if a.get("status") == "ok" else None
    if a.get("status") == "ok":
        unc = list(a["data"]["uncertainty"][:3])
        inval_news = list(a["data"]["invalidation"][:2])
    else:
        inval_news = []
    base = dict(data=data, market_response=react, uncertainties=unc)
    if impact in ("negative",):
        return _card(symbol, "NO TRADE", brief, "the news reads negative and this tool only plans long trades", **base)
    if impact is None:
        return _card(symbol, "WATCH", brief, "AI analysis unavailable: relevant news, but no basis for a setup", **base)
    if impact in ("mixed", "unknown"):
        return _card(symbol, "WATCH", brief, "the news reads %s: watching, no setup is considered" % impact, **base)

    # a positive reading: now the deterministic technical check
    cutoff = hhmm(cfg.get("no_entries_after"), datetime.time(15, 0))
    ev = entry_mod.evaluate(res["chart"], naive_utc(now), "orb", s.or_minutes, "5m", None, None,
                            {"no_entries_before": cfg.get("no_entries_before", "09:30"),
                             "no_entries_after": cfg.get("no_entries_after", "15:00")})
    orr = ev.get("opening_range") or {}
    base["setup"] = "opening-range breakout (%d min, 5-minute bars)" % s.or_minutes
    base["entry_check"] = {"status": ev["status"], "reason": ev["reason"]}
    if ev["status"] == "no-data" or ev.get("phase") in ("closed", "pre-open"):
        return _card(symbol, "WATCH", brief, "no setup data yet: " + ev["reason"], **base)
    if ev.get("phase") == "forming":
        return _card(symbol, "WATCH", brief, ev["reason"], **base)
    if to_ist(now).time() >= cutoff and ev["status"] != "triggered":
        return _card(symbol, "NO TRADE", brief, "past the %s entry cutoff: no new entry candidates" % cfg.get("no_entries_after", "15:00"), **base)
    if ev["status"] == "expired":
        return _card(symbol, "NO TRADE", brief, ev["reason"], **base)
    level = ev.get("level")
    if ev["status"] == "waiting":
        cond = "a 5-minute bar must CLOSE above Rs %.2f (the opening-range high)" % level
        return _card(symbol, "CONDITIONAL", brief, "positive news, setup not triggered yet: " + ev["reason"],
                     condition=cond, invalidation=_inval(orr, inval_news), **base)

    # triggered: does it still hold, and what does the deterministic plan and risk check say?
    last = ev.get("last") or {}
    trig = ev["trigger"]
    if last.get("close") is not None and last["close"] <= level:
        return _card(symbol, "INVALIDATED", brief,
                     "it triggered at %s but the last close Rs %.2f is back at or under the range high Rs %.2f"
                     % (trig["close_time"], last["close"], level), invalidation=_inval(orr, inval_news), **base)
    if to_ist(now).time() >= cutoff:
        return _card(symbol, "NO TRADE", brief, "triggered earlier but it is past the entry cutoff", **base)
    try:
        plan = exit_mod.compute(Decimal(str(trig["price"])), "or_mid", None, "r", Decimal(2), orr.get("high"), orr.get("low"))
    except exit_mod.PlanError as e:
        return _card(symbol, "NO TRADE", brief, "no valid exit plan: %s" % e, **base)
    plan_doc = {"symbol": symbol, "side": "buy", "date": ev["date"], "setup": "orb", "entry": float(plan["entry"]),
                "stop": float(plan["stop"]), "target": float(plan["target"]), "flat_by": cfg.get("flat_by", "15:15"),
                "stop_label": plan["stop_label"], "target_label": plan["target_label"]}
    price = (ev.get("last") or {}).get("close")
    try:
        sizing = size_mod.size_trade(plan_doc, cfg, None, None, price, None, ev["date"], deployed)
    except size_mod.SizeError as e:
        return _card(symbol, "NO TRADE", brief, "sizing refused: %s" % e, **base)
    order = size_mod.bracket_order(sizing)
    levels = {"entry": sizing["entry"], "stop": sizing["stop"], "target": sizing["target"],
              "reward_risk": sizing["reward_risk"], "qty": sizing["qty"], "max_loss": sizing["max_loss"],
              "cost": sizing["cost"], "bound_by": sizing["bound_by"]}
    if not order:
        return _card(symbol, "NO TRADE", brief, sizing["refusal"] or "no order fits your limits", risk={"verdict": "BLOCK", "reasons": [sizing["refusal"]]},
                     **dict(base, **levels_to_kw(levels)))
    price_times = {symbol: naive_utc(res["as_of"])} if res["as_of"] else None
    verdict = risk_mod.check([order], cfg, None, {symbol: float(price)} if price else None, None,
                             ev["date"], naive_utc(now), price_times, None)["results"][0]
    risk = {"verdict": verdict["verdict"], "reasons": verdict["reasons"], "warnings": verdict["warnings"]}
    kw = dict(base, **levels_to_kw(levels))
    if verdict["verdict"] != "PASS":
        return _card(symbol, "NO TRADE", brief, "risk check BLOCK: " + "; ".join(verdict["reasons"][:2]), risk=risk, **kw)
    why = ("the %s bar closed above the opening-range high Rs %.2f at %s; news reads positive; market reaction: %s"
           % (trig["bar_start"], level, trig["close_time"], react["reacted"]))
    return _card(symbol, "CANDIDATE", brief, why, risk=risk, condition=None,
                 invalidation=_inval(orr, inval_news), **kw)


def levels_to_kw(lv):
    return {"entry": lv["entry"], "stop": lv["stop"], "target": lv["target"], "reward_risk": lv["reward_risk"],
            "qty": lv["qty"]}


def _inval(orr, news_inval):
    out = []
    if orr.get("high") is not None:
        out.append("a 5-minute close back under the range high Rs %.2f" % orr["high"])
    if orr.get("low") is not None:
        out.append("price under the stop (range midpoint)")
    return out + list(news_inval)


def load_trader_config(path):
    """Budget and risk rules from trader/config.json, else the repo's example rules (Rs 50,000)."""
    import os
    for p in (path, os.path.join(legacy.ROOT, "trader-budget", "config.example.json")):
        if p and os.path.exists(p):
            with open(p, encoding="utf-8") as fh:
                return json.load(fh)
    return {}
