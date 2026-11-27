"""News: fetch per source with honest status, store, deduplicate, rank official disclosures first, analyse."""
import datetime
import hashlib
import json
import os
import re

from . import ai as ai_mod
from . import aischema, legacy
from .clock import iso, now_ist, to_ist
from .safety import clean_text, safe_url


def fingerprint(headline):
    return hashlib.sha1(re.sub(r"\W+", " ", headline.lower()).strip().encode("utf-8")).hexdigest()


class _DemoFetcher:
    """Offline reader: webapp/demo/news first, then the repo's recorded fixtures."""
    def __init__(self):
        n = legacy.news()
        self.dirs = [os.path.join(legacy.ROOT, "webapp", "demo", "news"),
                     os.path.join(legacy.ROOT, "tests", "fixtures", "trader-news")]
        self.NewsError = n.NewsError

    def _find(self, name):
        for d in self.dirs:
            p = os.path.join(d, name)
            if os.path.isfile(p):
                with open(p, "rb") as fh:
                    return fh.read()
        raise self.NewsError("offline: no demo file %s" % name)

    def get(self, url, name):
        return self._find(name)

    nse = get


class NewsProvider:
    """Yahoo Finance headline RSS (secondary) and, if you opt in, NSE corporate announcements (official)."""

    def __init__(self, settings):
        self.settings = settings
        self.n = legacy.news()
        self.fetcher = _DemoFetcher() if settings.demo else self.n.Fetcher(pause=0.5)

    def fetch(self, symbols, now):
        """-> (items, sources). sources = {name: {status: OK|DEMO|UNAVAILABLE|OFF, detail, count}}.
        A failed fetch is UNAVAILABLE with its error; it is never reported as zero news."""
        n = self.n
        ok_label = "DEMO" if self.settings.demo else "OK"
        sources = {"headlines": {"status": ok_label, "detail": "", "count": 0, "errors": []},
                   "announcements": {"status": ok_label, "detail": "", "count": 0, "errors": []}}
        items = []
        for t in sorted(symbols):
            try:
                got = n.parse_rss(self.fetcher.get(n.YAHOO % n._q(n.yahoo_symbol(t)), "yahoo-%s.xml" % t), t)
                items += got
                sources["headlines"]["count"] += len(got)
            except n.NewsError as e:
                sources["headlines"]["errors"].append("%s: %s" % (t, e))
        if self.settings.nse_announcements or self.settings.demo:
            end = to_ist(now).date()
            start = end - datetime.timedelta(days=4)
            for t in sorted(symbols):
                url = n.NSE_ANN % (n._q(t), start.strftime("%d-%m-%Y"), end.strftime("%d-%m-%Y"))
                try:
                    got = n.parse_nse_announcements(self.fetcher.nse(url, "nse-announcements-%s.json" % t), t)
                    items += got
                    sources["announcements"]["count"] += len(got)
                except n.NewsError as e:
                    if self.settings.demo and "no demo file" in str(e):
                        continue
                    sources["announcements"]["errors"].append("%s: %s" % (t, e))
                    if "HTTP" in str(e) or "could not" in str(e):
                        break       # NSE refuses scripts often; stop hammering it
        else:
            sources["announcements"].update(status="OFF", detail="NSE announcements are off (DT_NSE_ANNOUNCEMENTS=1 to opt in)")
        for name, s in sources.items():
            if s["errors"]:
                tried = len(symbols)
                s["status"] = "UNAVAILABLE" if s["count"] == 0 else "PARTIAL"
                s["detail"] = "feed unavailable: " + "; ".join(s["errors"][:3]) + (" (+%d more)" % (len(s["errors"]) - 3) if len(s["errors"]) > 3 else "")
                s["failed"] = len(s["errors"])
                s["tried"] = tried
        return items, sources


def normalise(items, watch, fetched_at):
    """Legacy news items -> storable dicts: cleaned text, safe link, priority and mapping confidence."""
    n = legacy.news()
    n.tag(items, watch)
    pats = n.mention_patterns(watch)
    out = []
    for it in items:
        headline = clean_text(it.get("title"), 300)
        if not headline:
            continue
        text = "%s %s" % (it.get("title", ""), it.get("summary", ""))
        official = it.get("kind") == "filing"
        mentioned = [t for t, rx in pats.items() if rx.search(text)]
        syms = sorted(set(it.get("touches") or [it["ticker"]]))
        conf = "high" if official else ("medium" if mentioned else "low")
        url = safe_url(it.get("link"))
        out.append({"ext_id": it["id"], "headline": headline, "summary": clean_text(it.get("summary"), 600),
                    "source_name": clean_text(it.get("source"), 60), "kind": it.get("kind") or "headline",
                    "form": clean_text(it.get("form"), 80), "url": url,
                    "published_at": iso(it["time"]) if it.get("time") else None, "fetched_at": iso(fetched_at),
                    "symbols": syms, "mapping_confidence": conf,
                    "priority": 0 if official and it.get("important") else 1 if official else 2,
                    "tags": [clean_text(t, 30) for t in it.get("tags", [])]})
    return out


def ingest(store, items, data_status):
    """Insert new items, merge duplicates (same normalised headline) keeping every source link and symbol.
    Returns the ids of items that are new."""
    new_ids = []
    for it in items:
        fp = fingerprint(it["headline"])
        row = store.one("SELECT * FROM news_items WHERE fingerprint=?", (fp,))
        if row is None:
            iid, _ = store.x(
                "INSERT INTO news_items(fingerprint, ext_id, headline, summary, source_name, kind, form, url, "
                "published_at, fetched_at, symbols, mapping_confidence, priority, tags, data_status) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (fp, it["ext_id"], it["headline"], it["summary"], it["source_name"], it["kind"], it["form"], it["url"],
                 it["published_at"], it["fetched_at"], json.dumps(it["symbols"]), it["mapping_confidence"],
                 it["priority"], json.dumps(it["tags"]), data_status))
            new_ids.append(iid)
        else:
            iid = row["id"]
            syms = sorted(set(json.loads(row["symbols"])) | set(it["symbols"]))
            upgrade = it["priority"] < row["priority"]       # an official copy outranks a secondary one
            store.x("UPDATE news_items SET symbols=?, priority=?, kind=?, mapping_confidence=? WHERE id=?",
                    (json.dumps(syms), min(it["priority"], row["priority"]), it["kind"] if upgrade else row["kind"],
                     it["mapping_confidence"] if upgrade else row["mapping_confidence"], iid))
        if it["url"]:
            store.x("INSERT OR IGNORE INTO news_sources(item_id, source_name, url) VALUES(?,?,?)",
                    (iid, it["source_name"], it["url"]))
    return new_ids


def item_view(store, row):
    """A DB row -> API shape with sources and analysis."""
    d = dict(row)
    for k in ("symbols", "tags"):
        d[k] = json.loads(d[k] or "[]")
    d["sources"] = store.q("SELECT source_name, url FROM news_sources WHERE item_id=?", (row["id"],))
    a = store.one("SELECT * FROM analyses WHERE item_id=?", (row["id"],))
    if a and a["status"] == "ok":
        d["analysis"] = {"status": "ok", "model": a["model"], "created_at": a["created_at"], "data": json.loads(a["analysis"])}
    elif a and a["status"] == "pending":
        d["analysis"] = {"status": "pending", "message": "Waiting for the Claude session to analyse this item"}
    else:
        d["analysis"] = {"status": "unavailable", "message": "AI analysis unavailable" + (": " + a["error"] if a and a["error"] else "")}
    d.pop("fingerprint", None)
    return d


def analyse(store, ai, item_ids, reaction_for, now):
    """Analyse items with the configured AI; validate before saving. Returns (analysed, failed)."""
    done = failed = 0
    if isinstance(ai, ai_mod.ClaudeSession):
        for iid in item_ids:            # nothing is sent anywhere: the items wait for the Claude session
            store.x("INSERT OR IGNORE INTO analyses(item_id, status, analysis, error, model, created_at) VALUES(?,?,?,?,?,?)",
                    (iid, "pending", None, "Waiting for the Claude session", "", iso(now)))
        return 0, 0
    for iid in item_ids:
        row = store.one("SELECT * FROM news_items WHERE id=?", (iid,))
        if not row:
            continue
        item = dict(row, symbols=json.loads(row["symbols"]))
        sources = store.q("SELECT source_name, url FROM news_sources WHERE item_id=?", (iid,))
        reaction = reaction_for(item)
        allowed = {s["url"]: item["published_at"] for s in sources}
        try:
            if not allowed:
                raise ai_mod.AIError("the item has no source link to cite")
            raw = ai.analyze(ai_mod.build_payload(item, sources, reaction))
            clean = aischema.validate(raw, allowed)
            clean["market_reaction"] = reaction     # computed from timestamped data, never from the AI
            store.x("INSERT OR REPLACE INTO analyses(item_id, status, analysis, error, model, created_at) VALUES(?,?,?,?,?,?)",
                    (iid, "ok", json.dumps(clean), None, getattr(ai, "model", ""), iso(now)))
            done += 1
        except ai_mod.AINotConfigured as e:
            store.x("INSERT OR REPLACE INTO analyses(item_id, status, analysis, error, model, created_at) VALUES(?,?,?,?,?,?)",
                    (iid, "unavailable", None, str(e), "", iso(now)))
        except (ai_mod.AIError, aischema.SchemaError) as e:
            store.x("INSERT OR REPLACE INTO analyses(item_id, status, analysis, error, model, created_at) VALUES(?,?,?,?,?,?)",
                    (iid, "unavailable", None, clean_text(str(e), 300), "", iso(now)))
            failed += 1
    return done, failed


def pending_ids(store, now, max_age_hours=24, limit=15, retry_after_min=30):
    """Items never analysed first, then earlier failures older than retry_after_min (so one bad batch cannot
    block newer items), then 'AI not configured' rows once a provider is set up. Newest official items first."""
    cutoff = iso(to_ist(now) - datetime.timedelta(minutes=retry_after_min))
    recent = iso(to_ist(now) - datetime.timedelta(hours=max_age_hours))   # old items are never sent to the AI
    rows = store.q("SELECT n.id FROM news_items n LEFT JOIN analyses a ON a.item_id=n.id "
                   "WHERE n.published_at >= ? AND (a.item_id IS NULL OR (a.status!='ok' AND "
                   "(a.error LIKE 'AI analysis is not configured%' OR a.created_at < ?))) "
                   "ORDER BY (a.item_id IS NOT NULL), n.priority, n.published_at DESC LIMIT ?", (recent, cutoff, limit))
    return [r["id"] for r in rows]


# ------------------------------------------------------------------ Claude session mode (pending list and import)

def claude_pending(store, now, reaction_for, hours=24, limit=20):
    """Items that still need an analysis, as the minimum payload an analyst needs, plus the total backlog."""
    hours = max(1, min(int(hours), 96))
    since = iso(to_ist(now) - datetime.timedelta(hours=hours))
    rows = store.q("SELECT n.* FROM news_items n LEFT JOIN analyses a ON a.item_id=n.id "
                   "WHERE n.published_at >= ? AND (a.item_id IS NULL OR a.status!='ok') "
                   "ORDER BY n.priority, n.published_at DESC", (since,))
    items = []
    for r in rows[:max(1, min(int(limit), 50))]:
        item = dict(r, symbols=json.loads(r["symbols"]))
        sources = store.q("SELECT source_name, url FROM news_sources WHERE item_id=?", (r["id"],))
        payload = ai_mod.build_payload(item, sources, reaction_for(item))
        payload["id"] = r["id"]
        payload["mapping_confidence"] = r["mapping_confidence"]
        items.append(payload)
    return {"backlog_total": len(rows), "returned": len(items), "window_hours": hours, "items": items}


def import_analysis(store, item_id, raw, now, reaction, model_label, replace=False):
    """Validate an analysis written by the Claude session and save it. Raises LookupError, ValueError or aischema.SchemaError."""
    row = store.one("SELECT * FROM news_items WHERE id=?", (item_id,))
    if not row:
        raise LookupError("no news item %s" % item_id)
    prev = store.one("SELECT status FROM analyses WHERE item_id=?", (item_id,))
    if prev and prev["status"] == "ok" and not replace:
        raise ValueError("item %s already has an analysis (send replace: true to overwrite it)" % item_id)
    allowed = {s["url"]: row["published_at"] for s in store.q("SELECT url FROM news_sources WHERE item_id=?", (item_id,))}
    if not allowed:
        raise ValueError("the item has no source link to cite")
    clean = aischema.validate(raw, allowed)
    clean["market_reaction"] = reaction              # computed from timestamped bars, never written by the analyst
    store.x("INSERT OR REPLACE INTO analyses(item_id, status, analysis, error, model, created_at) VALUES(?,?,?,?,?,?)",
            (item_id, "ok", json.dumps(clean), None, model_label, iso(now)))
    return clean
