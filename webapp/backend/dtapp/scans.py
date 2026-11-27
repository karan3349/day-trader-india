"""Scheduled scans, reusing trader-scanner's pure functions. Every run records what was scanned, what failed
and what was skipped, so a partial result is never shown as a complete one."""
import json

from . import legacy
from .clock import hhmm, iso, naive_utc, to_ist
import datetime

ORDER = {"UNAVAILABLE": 0, "STALE": 1, "DELAYED": 2, "DEMO": 3, "LIVE": 4}


def _record(app, kind, key, now, as_of, status, total, ok, failed, skipped, warnings, source, data_status, detail, hits):
    rid, _ = app.store.x(
        "INSERT INTO scan_runs(kind, job_key, started_at, data_as_of, status, total, succeeded, failed, skipped, partial, "
        "warnings, source, data_status, detail) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (kind, key, iso(now), as_of, status, total, ok, failed, skipped, 1 if (failed or skipped or warnings) and status != "failed" else 0,
         json.dumps(warnings), source, data_status, json.dumps(detail)))
    for h in hits:
        app.store.x("INSERT INTO scan_hits(run_id, symbol, setup, data) VALUES(?,?,?,?)",
                    (rid, h["symbol"], ",".join(h.get("setups", [])), json.dumps(h)))
    return {"run_id": rid, "status": status, "hits": len(hits), "total": total, "succeeded": ok, "failed": failed,
            "skipped": skipped, "warnings": warnings}


def run_daily(app, now, key):
    """Pre-market scan on the latest COMPLETED daily bars (today's bar is dropped until the close)."""
    scan = legacy.scan()
    symbols = app.scan_symbols()
    if not symbols:
        return _record(app, "daily", key, now, None, "skipped", 0, 0, 0, 0,
                       ["no watchlist: set DT_WATCHLIST or run trader-scanner to write trader/watchlist.json"],
                       app.market.name, "UNAVAILABLE", {}, [])
    data, failed = app.market.daily(symbols, now)
    hits, counts, last_date = scan.scan_daily(data, symbols, naive_utc(now), app.settings.min_price, app.settings.min_volume)
    nfailed = len(symbols) - counts["fetched"]
    skipped = counts["illiquid"] + counts["short"]
    warnings = []
    if nfailed:
        warnings.append("PARTIAL: %d of %d symbols had no data (%s)" % (nfailed, len(symbols), "; ".join(sorted(set(failed.values())))[:160] or "no answer"))
    if skipped:
        warnings.append("%d skipped (under the price/volume floor or under %d daily bars)" % (skipped, scan.MIN_DAILY_BARS))
    status = "failed" if counts["fetched"] == 0 else "partial" if nfailed else "ok"
    ds = "UNAVAILABLE" if counts["fetched"] == 0 else ("DEMO" if app.settings.demo else "DELAYED")
    as_of = ("%s close" % last_date.isoformat()) if last_date else None
    app.store.set_provider("market-daily", "market", ds, "; ".join(warnings) or "daily closes through %s" % as_of, as_of, iso(now))
    return _record(app, "daily", key, now, as_of, status, len(symbols), counts["fetched"], nfailed, skipped, warnings,
                   app.market.name, ds, counts, hits)


def chart_to_series(chart):
    bars = [b for b in chart["bars"]]
    return {"t": [b["t"] for b in bars], "c": [b["c"] for b in bars], "o": [b["o"] for b in bars],
            "h": [b["h"] for b in bars], "l": [b["l"] for b in bars], "v": [b["v"] for b in bars],
            "meta": chart.get("meta") or {}}


def run_orb(app, now, key):
    """Opening-range breakout scan. Refuses until the range's bars are complete (09:35 IST by default)."""
    scan = legacy.scan()
    cfg = app.cfg()
    until = hhmm(cfg.get("no_entries_after"), datetime.time(15, 0))
    try:
        day, cutoff = scan.orb_window(naive_utc(now), None, app.settings.or_minutes, until, None)
    except scan.ScanError as e:
        return _record(app, "orb", key, now, None, "skipped", 0, 0, 0, 0, [str(e)], app.market.name, "UNAVAILABLE", {}, [])
    symbols = app.scan_symbols()
    if not symbols:
        return _record(app, "orb", key, now, None, "skipped", 0, 0, 0, 0, ["no watchlist"], app.market.name, "UNAVAILABLE", {}, [])
    stage1, failed, stale, worst, newest = {}, {}, [], "LIVE", None
    for sym in symbols:
        res = app.market.intraday(sym, now)
        if res["status"] == "UNAVAILABLE":
            failed[sym] = res["error"] or "unavailable"
        elif res["status"] == "STALE":
            stale.append(sym)           # stale data cannot produce a current breakout
        else:
            stage1[sym] = chart_to_series(res["chart"])
            if ORDER[res["status"]] < ORDER.get(worst, 9):
                worst = res["status"]
            if res["as_of"] and (newest is None or res["as_of"] > newest):
                newest = res["as_of"]
    hits, counts, failed2 = scan.scan_orb(stage1, symbols, day, cutoff, app.settings.or_minutes,
                                          app.settings.min_price, app.settings.min_volume, None, None)
    failed.update(failed2)
    skipped = counts["unusable"] + counts["illiquid"] + len(stale)
    warnings = []
    if failed:
        warnings.append("PARTIAL: %d of %d symbols failed (%s)" % (len(failed), len(symbols), "; ".join(sorted(set(failed.values())))[:160]))
    if stale:
        warnings.append("%d symbols skipped: STALE price data (%s)" % (len(stale), ", ".join(stale[:5])))
    if counts["unusable"]:
        warnings.append("%d skipped: a bar was missing between 09:15 and the cutoff" % counts["unusable"])
    status = "failed" if not stage1 else "partial" if (failed or stale or counts["unusable"]) else "ok"
    ds = "UNAVAILABLE" if not stage1 else worst
    as_of = "%s %s IST (newest data %s)" % (day.isoformat(), cutoff.strftime("%H:%M"), iso(newest) if newest else "n/a")
    app.store.set_provider("market", "market", ds, "; ".join(warnings) or "ok", iso(newest) if newest else None, iso(now))
    return _record(app, "orb", key, now, as_of, status, len(symbols), len(stage1), len(failed), skipped, warnings,
                   app.market.name, ds, counts, hits)
