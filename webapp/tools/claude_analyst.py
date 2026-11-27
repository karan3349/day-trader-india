#!/usr/bin/env python3
"""Helper for CLAUDE SESSION MODE (AI_PROVIDER=claude_session, AI_BASE_URL empty). Standard library only, localhost only.

    python3 webapp/tools/claude_analyst.py status
    python3 webapp/tools/claude_analyst.py pending [--hours 24] [--limit 20]
    python3 webapp/tools/claude_analyst.py submit analyses.json     # a JSON list of {"item_id": N, "analysis": {...}}
    python3 webapp/tools/claude_analyst.py refresh news             # pull fresh headlines now (news, candidates or monitor only)

It talks only to the local app (default http://127.0.0.1:8000) and refuses any other host. It uses the same CSRF token flow as
the dashboard buttons. The app validates every analysis with the strict schema; this script never edits or invents anything."""
import argparse
import json
import sys
import urllib.error
import urllib.parse
import urllib.request

LOCAL = ("127.0.0.1", "localhost", "::1")


def base_url(text):
    u = urllib.parse.urlparse(text)
    if u.scheme != "http" or u.hostname not in LOCAL:
        raise SystemExit("refusing %r: this helper only talks to the local app (http://127.0.0.1:PORT)" % text)
    return text.rstrip("/")


def call(base, method, path, body=None, token=None):
    headers = {"Origin": base, "Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers.update({"Content-Type": "application/json", "X-CSRF-Token": token or ""})
    req = urllib.request.Request(base + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8"))
        except ValueError:
            return e.code, {"detail": "HTTP %d" % e.code}
    except (urllib.error.URLError, OSError) as e:
        raise SystemExit("cannot reach the app at %s: %s" % (base, getattr(e, "reason", e)))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=["status", "pending", "submit", "refresh"])
    ap.add_argument("file", nargs="?")
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    ap.add_argument("--hours", type=int, default=24)
    ap.add_argument("--limit", type=int, default=20)
    a = ap.parse_args(argv)
    base = base_url(a.base)
    if a.cmd == "status":
        code, d = call(base, "GET", "/api/analysis/pending?hours=%d&limit=1" % a.hours)
        if code != 200:
            print("not in Claude session mode: %s" % d.get("detail"))
            return 1
        print("Claude session mode ON. %d item(s) waiting (last %d h)." % (d["backlog_total"], d["window_hours"]))
        return 0
    if a.cmd == "refresh":
        if a.file not in ("news", "candidates", "monitor"):
            raise SystemExit("refresh takes one of: news, candidates, monitor")
        code, tok = call(base, "GET", "/api/csrf")
        code, res = call(base, "POST", "/api/refresh/" + a.file, {}, tok.get("token"))
        print("refresh %s: %s" % (a.file, json.dumps(res.get("summary", res))[:300]))
        return 0 if code == 200 and res.get("ok", True) else 1
    if a.cmd == "pending":
        code, d = call(base, "GET", "/api/analysis/pending?hours=%d&limit=%d" % (a.hours, a.limit))
        print(json.dumps(d, indent=1, ensure_ascii=False))
        return 0 if code == 200 else 1
    if not a.file:
        raise SystemExit("submit needs a JSON file")
    with open(a.file, encoding="utf-8") as fh:
        batch = json.load(fh)
    if not isinstance(batch, list):
        raise SystemExit("the file must hold a JSON list of {item_id, analysis}")
    code, tok = call(base, "GET", "/api/csrf")
    if code != 200:
        raise SystemExit("could not get a CSRF token: %s" % tok)
    bad = 0
    for doc in batch:
        code, res = call(base, "POST", "/api/analysis/import", doc, tok["token"])
        ok = code == 200
        bad += 0 if ok else 1
        print("item %s: %s%s" % (doc.get("item_id"), "saved" if ok else "REJECTED (%d) " % code, "" if ok else res.get("detail")))
    print("done: %d saved, %d rejected" % (len(batch) - bad, bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
