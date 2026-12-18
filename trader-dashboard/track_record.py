#!/usr/bin/env python3
"""Track record for the day-trading plans. Standard library only.

    python3 trader-dashboard/track_record.py                 # replay every plan, print the scoreboard
    python3 trader-dashboard/track_record.py add --symbol SBIN --date 2026-12-16 --time 09:35 \
        --entry 1098.7 --stop 1043.75 --target 1160 --note "my idea"

morning.py writes each day's trade plans into trader/journal.json. This tool replays
every plan on the real 5-minute bars (entry price as planned, then the first bar after
the entry that touches the stop or the target; if one bar touches both, the stop is
assumed to come first; if neither is touched the trade closes at the last bar of the
day) and prints win rate, average R and total R. A finished day's result is saved in
the journal, so it survives Yahoo's one month of 5-minute history.

The replay assumes you were filled at the planned price. A real fill is later and
worse, so real results are lower. A short sample proves nothing. Not financial advice.
"""

import argparse
import datetime
import json
import os
import re
import sys
import urllib.request

IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
UA = "Mozilla/5.0 (compatible; day-trader-skill)"
JOURNAL = os.path.join("trader", "journal.json")
REPORT = os.path.join("trader", "track-record.txt")
CLOSE = "15:30"


def now_ist():
    return datetime.datetime.now(IST)


def load(path=JOURNAL):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def save(rows, path=JOURNAL):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(rows, fh, indent=1)


def _rs(text):
    m = re.search(r"Rs\s+([\d,]+(?:\.\d+)?)", text or "")
    return float(m.group(1).replace(",", "")) if m else None


def _time(text):
    m = re.search(r"at (\d{1,2}:\d{2} [AP]M)", text or "")
    if not m:
        return None
    return datetime.datetime.strptime(m.group(1), "%I:%M %p").strftime("%H:%M")


def record_plans(plans, day, path=JOURNAL):
    """Append morning.py's ranked plans (best first) to the journal. Returns how many were new."""
    rows = load(path)
    seen = {(r["date"], r["symbol"]) for r in rows}
    added = 0
    for rank, p in enumerate(plans, 1):
        entry, stop, target = _rs(p.get("entry_px")), _rs(p.get("stop")), _rs(p.get("target"))
        tm = _time(p.get("entry_px"))
        if None in (entry, stop, target, tm) or (day, p["symbol"]) in seen:
            continue
        rows.append({"date": day, "symbol": p["symbol"], "time": tm, "entry": entry, "stop": stop,
                     "target": target, "rank": rank, "flag": "", "note": p.get("history") or ""})
        added += 1
    if added:
        save(rows, path)
    return added


def fetch_bars(symbol):
    """[(date, 'HH:MM', high, low, close)] for roughly the last month of 5-minute bars."""
    url = "https://query1.finance.yahoo.com/v8/finance/chart/%s.NS?range=1mo&interval=5m" % symbol.replace("&", "%26")
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    res = json.load(urllib.request.urlopen(req, timeout=30))["chart"]["result"][0]
    q = res["indicators"]["quote"][0]
    out = []
    for i, t in enumerate(res["timestamp"]):
        if q["close"][i] is None or q["high"][i] is None or q["low"][i] is None:
            continue
        d = datetime.datetime.fromtimestamp(t, IST)
        out.append((d.strftime("%Y-%m-%d"), d.strftime("%H:%M"), q["high"][i], q["low"][i], q["close"][i]))
    return out


def replay(rec, bars):
    """-> (outcome, r) for one plan on that day's bars, or None when there are no bars."""
    day = [b for b in bars if b[0] == rec["date"]]
    if not day:
        return None
    risk = rec["entry"] - rec["stop"]
    if risk <= 0:
        return None
    outcome, px = "eod", day[-1][4]
    for _, t, high, low, _close in day:
        if t < rec["time"]:
            continue
        if low <= rec["stop"]:
            outcome, px = "stop", rec["stop"]
            break
        if high >= rec["target"]:
            outcome, px = "target", rec["target"]
            break
    return outcome, round((px - rec["entry"]) / risk, 3)


def resolve(rows, now=None, get_bars=fetch_bars):
    """Fill in outcome and r for every finished day that has none. Returns how many were filled."""
    now = now or now_ist()
    today, clock = now.strftime("%Y-%m-%d"), now.strftime("%H:%M")
    cache, filled = {}, 0
    for rec in rows:
        if "outcome" in rec or rec["date"] > today or (rec["date"] == today and clock < CLOSE):
            continue
        try:
            if rec["symbol"] not in cache:
                cache[rec["symbol"]] = get_bars(rec["symbol"])
            got = replay(rec, cache[rec["symbol"]])
        except Exception:
            continue
        if got:
            rec["outcome"], rec["r"] = got
            filled += 1
    return filled


def summary(name, rows):
    rows = [r for r in rows if "r" in r]
    if not rows:
        return "%-26s no finished plans yet" % name
    n = len(rows)
    win = sum(1 for r in rows if r["r"] > 0)
    tgt = sum(1 for r in rows if r["outcome"] == "target")
    stp = sum(1 for r in rows if r["outcome"] == "stop")
    return "%-26s n=%-3d win %2d (%3.0f%%)  target %d  stop %d  other %d  avg R %+.2f  total R %+.1f" % (
        name, n, win, 100.0 * win / n, tgt, stp, n - tgt - stp, sum(r["r"] for r in rows) / n, sum(r["r"] for r in rows))


def report(rows):
    lines = ["TRACK RECORD (replayed on 5-minute bars, filled at the planned price)", ""]
    for r in sorted(rows, key=lambda x: (x["date"], x.get("rank", 0), x["symbol"])):
        res = "open" if "r" not in r else "%-6s R %+.2f" % (r["outcome"], r["r"])
        lines.append("%s  #%s %-11s %s  entry %.2f stop %.2f target %.2f  %s%s" % (
            r["date"], r.get("rank", "-"), r["symbol"], r["time"], r["entry"], r["stop"], r["target"], res,
            "  [%s]" % r["flag"] if r.get("flag") else ""))
    lines += ["", summary("All plans", rows),
              summary("Daily #1 (best by history)", [r for r in rows if r.get("rank") == 1]),
              summary("Ideas I flagged", [r for r in rows if r.get("flag")]), "",
              "Fills are assumed at the planned price (real fills are later and worse). A short sample proves nothing.",
              "Not financial advice."]
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Replay the journal of trade plans and print the scoreboard.")
    sub = ap.add_subparsers(dest="cmd")
    add = sub.add_parser("add", help="add one plan by hand")
    add.add_argument("--symbol", required=True)
    add.add_argument("--date", default=now_ist().strftime("%Y-%m-%d"))
    add.add_argument("--time", required=True, help="entry time HH:MM IST")
    add.add_argument("--entry", type=float, required=True)
    add.add_argument("--stop", type=float, required=True)
    add.add_argument("--target", type=float, required=True)
    add.add_argument("--rank", type=int, default=0)
    add.add_argument("--flag", default="pick")
    add.add_argument("--note", default="")
    ap.add_argument("--journal", default=JOURNAL)
    args = ap.parse_args(argv)
    rows = load(args.journal)
    if args.cmd == "add":
        if args.stop >= args.entry or args.target <= args.entry:
            raise SystemExit("long side only: stop below the entry, target above it")
        rows.append({"date": args.date, "symbol": args.symbol.upper(), "time": args.time, "entry": args.entry,
                     "stop": args.stop, "target": args.target, "rank": args.rank, "flag": args.flag, "note": args.note})
    filled = resolve(rows)
    if rows:
        save(rows, args.journal)
    text = report(rows) if rows else "The journal is empty: run morning.py, or use the add command."
    print(text)
    if rows:
        with open(REPORT, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
        print("\nResolved %d new plan(s). Saved %s" % (filled, REPORT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
