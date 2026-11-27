"""IST clock, NSE trading-day status and the scheduler's job plan. Holidays come from the repo's calendar."""
import datetime

from . import legacy

IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
OPEN = datetime.time(9, 15)
CLOSE = datetime.time(15, 30)


def now_ist():
    return datetime.datetime.now(IST)


def to_ist(dt):
    if dt.tzinfo is None:
        return dt.replace(tzinfo=IST)
    return dt.astimezone(IST)


def parse_ist(text):
    """'2026-11-03 10:30' (IST) or an ISO time with offset -> aware IST datetime."""
    dt = datetime.datetime.fromisoformat(str(text).strip().replace("Z", "+00:00"))
    return to_ist(dt)


def naive_utc(dt):
    return to_ist(dt).astimezone(datetime.timezone.utc).replace(tzinfo=None)


def iso(dt):
    return to_ist(dt).replace(microsecond=0).isoformat()


def day_status(day):
    """{status: trading|closed|unknown, reason, calendar_known}. Never invents a holiday list."""
    a = legacy.alerts()
    if day.weekday() >= 5:
        return {"status": "closed", "reason": "weekend", "calendar_known": True}
    known = day.year in a.CALENDAR_YEARS
    ok, reason = a.trading_day(day)
    if not ok:
        return {"status": "closed", "reason": reason, "calendar_known": known}
    if not known:
        return {"status": "unknown", "calendar_known": False,
                "reason": "the NSE holiday calendar in this repo does not cover %d: holiday status unknown" % day.year}
    return {"status": "trading", "reason": "", "calendar_known": True}


def market_status(now):
    now = to_ist(now)
    ds = day_status(now.date())
    t = now.time()
    if ds["status"] == "closed":
        phase = "closed"
    elif t < OPEN:
        phase = "pre-open"
    elif t < CLOSE:
        phase = "open"
    else:
        phase = "after-close"
    return {"now_ist": iso(now), "date": now.date().isoformat(), "phase": phase, "day": ds,
            "opens": "09:15", "closes": "15:30"}


def hhmm(text, default):
    try:
        h, m = str(text).split(":")
        return datetime.time(int(h), int(m))
    except (ValueError, AttributeError):
        return default


def orb_ready_time(day, or_minutes, grace_min):
    """First moment an ORB run is meaningful: the range's last bar closed (09:30 for 15 min) plus a grace."""
    return datetime.datetime.combine(day, OPEN, IST) + datetime.timedelta(minutes=or_minutes + grace_min)


def plan_jobs(day, s, entry_cutoff):
    """Every scheduled slot of `day`: [{name, slot, key}] sorted by time. Pure."""
    jobs = []
    start = datetime.datetime.combine(day, OPEN, IST)
    close = datetime.datetime.combine(day, CLOSE, IST)
    cutoff = datetime.datetime.combine(day, entry_cutoff, IST)

    def add(name, first, every, last):
        t = first
        while t <= last:
            jobs.append({"name": name, "slot": t, "key": "%s:%s" % (name, t.strftime("%Y-%m-%dT%H:%M")),
                         "repeat": every is not None})
            if every is None:
                break
            t += datetime.timedelta(minutes=every)

    add("discovery", start, None, start)                                    # daily-bar stock discovery runs first
    add("option_picks", datetime.datetime.combine(day, datetime.time(10, 0), IST), None, close)   # after the open's wide spreads
    add("option_marks", datetime.datetime.combine(day, datetime.time(15, 15), IST), None, close)
    add("daily_scan", start, None, start)                                   # latest completed daily bars
    add("news", start, s.news_interval_min, close)
    add("monitor", start, s.monitor_interval_min, close)
    add("orb_scan", orb_ready_time(day, s.or_minutes, s.orb_grace_min), s.scan_interval_min, cutoff)
    return sorted(jobs, key=lambda j: (j["slot"], 0 if j["name"] == "discovery" else 1, j["name"]))


def due_jobs(now, s, entry_cutoff, claimed):
    """Jobs to run now. One-shot jobs that were missed run once; a repeating job runs only its latest
    due slot (missed intermediate slots are skipped, not replayed). Slots already claimed are never returned."""
    now = to_ist(now)
    if day_status(now.date())["status"] == "closed":
        return []
    close = datetime.datetime.combine(now.date(), CLOSE, IST)
    if now >= close:
        return []
    latest = {}
    for j in plan_jobs(now.date(), s, entry_cutoff):
        if j["slot"] <= now:
            latest[j["name"]] = j        # sorted by time, so the last one wins
    return [j for j in latest.values() if j["key"] not in claimed]
