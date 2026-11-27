"""Claude session mode: AI_PROVIDER=claude_session with AI_BASE_URL empty. The analyst is Claude in VS Code, via the local API."""
import copy
import datetime
import json
import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "webapp", "backend"))
sys.path.insert(0, os.path.join(ROOT, "webapp", "tools"))

from dtapp import ai as ai_mod, aischema, clock, config, newsflow  # noqa: E402
from dtapp.services import App  # noqa: E402

try:
    from fastapi.testclient import TestClient
    from dtapp import api
    HAVE_API = True
except ImportError:
    HAVE_API = False

import claude_analyst  # noqa: E402

NOW = "2026-11-27 11:00"


class StubNews:
    def __init__(self, items):
        self.items = items

    def fetch(self, symbols, now):
        return self.items, {"headlines": {"status": "OK", "detail": "", "count": len(self.items), "errors": []},
                            "announcements": {"status": "OFF", "detail": "off", "count": 0, "errors": []}}


def raw_item(n, title=None, hours_ago=2, kind="headline"):
    t = datetime.datetime(2026, 11, 27, 5, 30, tzinfo=datetime.timezone.utc) - datetime.timedelta(hours=hours_ago)
    return {"id": "rss:%d" % n, "source": "Yahoo Finance", "kind": kind, "ticker": "SBIN", "title": title or "State Bank of India (NSE: SBIN) wins order %d" % n,
            "summary": "text %d" % n, "link": "https://news.example/%d" % n, "time": t, "touches": ["SBIN"], "tags": []}


def claude_app(items=3, **kw):
    s = config.Settings(demo=False, db_path=":memory:", ai_provider="claude_session", ai_base_url="", watchlist=("SBIN",), **kw)
    app = App(s, news=StubNews([raw_item(i) for i in range(items)]))
    app.run_discovery = lambda now, key: {"status": "stubbed"}
    app.now = lambda: clock.parse_ist(NOW)
    return app


def good(url):
    return {"facts": ["The headline says the bank won an order."], "inference": ["Could support revenue."], "event_category": "order",
            "affected": {"symbols": ["SBIN"], "sector": "Banks", "mapping_confidence": "medium"}, "impact": "positive",
            "time_horizon": {"value": "days", "why": "orders convert over days"}, "evidence": ["headline"], "counterpoints": ["may be priced in"],
            "uncertainty": ["size unknown"], "invalidation": ["company denies it"], "confirmation": "reported",
            "sources": [{"url": url, "published_at": None}]}


class Mode(unittest.TestCase):
    def test_only_active_when_base_url_is_empty(self):
        mk = lambda **kw: ai_mod.make_ai(config.Settings(demo=False, db_path=":memory:", **kw))
        self.assertIsInstance(mk(ai_provider="claude_session", ai_base_url=""), ai_mod.ClaudeSession)
        refused = mk(ai_provider="claude_session", ai_base_url="https://openrouter.ai/api/v1")
        self.assertIsInstance(refused, ai_mod.NoAI)
        self.assertIn("AI_BASE_URL to be empty", refused.reason)
        self.assertNotIsInstance(mk(ai_provider="openai_compatible", ai_model="m", ai_api_key="k", ai_base_url="https://x.example/v1"), ai_mod.ClaudeSession)
        self.assertNotIsInstance(mk(ai_provider="none"), ai_mod.ClaudeSession)

    def test_the_session_never_calls_an_api(self):
        with self.assertRaises(ai_mod.AIError):
            ai_mod.ClaudeSession().analyze({})


class Flow(unittest.TestCase):
    def test_news_waits_and_nothing_is_marked_analysed_or_unavailable(self):
        app = claude_app()
        app.store.claim_job("n", "news", "x")
        r = app.run_job("news", "n")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["summary"]["analysed"], 0)
        views = app.dashboard()["news"]
        self.assertEqual({v["analysis"]["status"] for v in views}, {"pending"})
        self.assertIn("Waiting", views[0]["analysis"]["message"])
        prov = {p["name"]: p for p in app.store.providers()}
        self.assertEqual(prov["ai"]["status"], "PARTIAL")
        self.assertIn("3 item(s) waiting", prov["ai"]["detail"])
        self.assertTrue(any("CLAUDE SESSION MODE" in b for b in app.dashboard()["banners"]))

    def test_pending_lists_the_minimum_payload_and_the_backlog(self):
        app = claude_app(items=4)
        app.store.claim_job("n", "news", "x"); app.run_job("news", "n")
        d = app.claude_pending(24, 2)
        self.assertEqual((d["backlog_total"], d["returned"]), (4, 2))
        item = d["items"][0]
        self.assertEqual(set(item) - {"id", "mapping_confidence"}, {"symbol", "headline", "excerpt", "source_name", "official_disclosure", "published_at", "sources", "market_data_note"})
        self.assertTrue(item["sources"][0]["url"].startswith("https://news.example/"))
        self.assertNotIn("api_key", json.dumps(d).lower())

    def test_old_items_are_outside_the_window(self):
        app = claude_app(items=1)
        app.news = StubNews([raw_item(1, hours_ago=60)])
        app.store.claim_job("n", "news", "x"); app.run_job("news", "n")
        self.assertEqual(app.claude_pending(24, 20)["backlog_total"], 0)
        self.assertEqual(app.claude_pending(96, 20)["backlog_total"], 1)

    def test_a_valid_analysis_is_saved_labelled_and_used(self):
        app = claude_app(items=1)
        app.store.claim_job("n", "news", "x"); app.run_job("news", "n")
        it = app.claude_pending()["items"][0]
        app.claude_import(it["id"], good(it["sources"][0]["url"]))
        v = [x for x in app.dashboard()["news"] if x["id"] == it["id"]][0]
        self.assertEqual(v["analysis"]["status"], "ok")
        self.assertEqual(v["analysis"]["model"], "Claude (VS Code session)")
        self.assertIn("market_reaction", v["analysis"]["data"])                    # added by the backend, never by the analyst
        self.assertEqual(v["analysis"]["data"]["sources"][0]["published_at"], v["published_at"])   # the stored time, not the analyst's
        self.assertEqual(app.claude_pending()["backlog_total"], 0)
        self.assertEqual({p["name"]: p for p in app.store.providers()}["ai"]["status"], "OK")

    def test_the_schema_is_enforced_exactly_as_for_an_api(self):
        app = claude_app(items=1)
        app.store.claim_job("n", "news", "x"); app.run_job("news", "n")
        it = app.claude_pending()["items"][0]
        url = it["sources"][0]["url"]
        for mutate in (lambda d: d.__setitem__("probability", 0.9), lambda d: d.__setitem__("entry_price", 100),
                       lambda d: d.__setitem__("impact", "very bullish"),
                       lambda d: d.__setitem__("sources", [{"url": "https://made.up/x", "published_at": None}])):
            bad = good(url)
            mutate(bad)
            with self.assertRaises(aischema.SchemaError):
                app.claude_import(it["id"], bad)
        self.assertEqual(app.claude_pending()["backlog_total"], 1)                 # nothing rejected was saved

    def test_overwrite_needs_replace_and_unknown_items_are_rejected(self):
        app = claude_app(items=1)
        app.store.claim_job("n", "news", "x"); app.run_job("news", "n")
        it = app.claude_pending()["items"][0]
        app.claude_import(it["id"], good(it["sources"][0]["url"]))
        with self.assertRaises(ValueError):
            app.claude_import(it["id"], good(it["sources"][0]["url"]))
        app.claude_import(it["id"], good(it["sources"][0]["url"]), replace=True)
        with self.assertRaises((LookupError, TypeError, AttributeError)):
            app.claude_import(99999, good("https://x.example"))

    def test_a_positive_imported_analysis_feeds_the_candidate_engine_not_a_signal(self):
        app = claude_app(items=1)
        app.store.claim_job("n", "news", "x"); app.run_job("news", "n")
        it = app.claude_pending()["items"][0]
        app.claude_import(it["id"], good(it["sources"][0]["url"]))
        for c in app.candidates():
            self.assertNotEqual(c["state"], "CANDIDATE")        # no chart in this stub, so it can never become a candidate on news alone

    def test_other_modes_have_no_pending_endpoint_state(self):
        s = config.Settings(demo=False, db_path=":memory:", ai_provider="none")
        self.assertFalse(App(s).claude_mode())


@unittest.skipUnless(HAVE_API, "FastAPI not installed: run webapp/test.sh")
class Endpoints(unittest.TestCase):
    def setUp(self):
        self.app = claude_app(items=2)
        self.app.store.claim_job("n", "news", "x"); self.app.run_job("news", "n")
        self.client = TestClient(api.create_app(self.app))
        self.hdr = {"Origin": "http://127.0.0.1:5173"}

    def token(self):
        return self.client.get("/api/csrf", headers=self.hdr).json()["token"]

    def test_pending_endpoint_and_import_with_csrf(self):
        d = self.client.get("/api/analysis/pending").json()
        self.assertEqual(d["backlog_total"], 2)
        it = d["items"][0]
        body = {"item_id": it["id"], "analysis": good(it["sources"][0]["url"])}
        self.assertEqual(self.client.post("/api/analysis/import", json=body, headers=self.hdr).status_code, 403)         # no token
        h = dict(self.hdr, **{"X-CSRF-Token": self.token()})
        self.assertEqual(self.client.post("/api/analysis/import", json=body, headers={"Origin": "https://evil.example", "X-CSRF-Token": self.token()}).status_code, 403)
        ok = self.client.post("/api/analysis/import", json=body, headers=h)
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual(self.client.get("/api/analysis/pending").json()["backlog_total"], 1)

    def test_rejections_are_422_409_404(self):
        d = self.client.get("/api/analysis/pending").json()
        it = d["items"][0]
        h = dict(self.hdr, **{"X-CSRF-Token": self.token()})
        bad = good(it["sources"][0]["url"]); bad["probability"] = 0.8
        r = self.client.post("/api/analysis/import", json={"item_id": it["id"], "analysis": bad}, headers=h)
        self.assertEqual(r.status_code, 422)
        self.assertIn("unsupported field", r.json()["detail"])
        self.assertEqual(self.client.post("/api/analysis/import", json={"item_id": 99999, "analysis": good("https://x.example")}, headers=h).status_code, 404)
        self.assertEqual(self.client.post("/api/analysis/import", json={"item_id": "x", "analysis": {}}, headers=h).status_code, 422)
        self.assertEqual(self.client.post("/api/analysis/import", json={"item_id": it["id"], "analysis": good("https://x.example"), "extra": 1}, headers=h).status_code, 422)

    def test_the_endpoints_are_closed_in_other_modes(self):
        other = App(config.Settings(demo=False, db_path=":memory:", ai_provider="none"))
        c = TestClient(api.create_app(other))
        self.assertEqual(c.get("/api/analysis/pending").status_code, 409)
        t = c.get("/api/csrf", headers=self.hdr).json()["token"]
        self.assertEqual(c.post("/api/analysis/import", json={"item_id": 1, "analysis": {}}, headers=dict(self.hdr, **{"X-CSRF-Token": t})).status_code, 409)


class Helper(unittest.TestCase):
    def test_helper_refuses_any_non_local_host(self):
        for bad in ("http://example.com", "https://127.0.0.1:8000", "http://192.168.1.5:8000", "http://evil.localhost.example"):
            with self.assertRaises(SystemExit):
                claude_analyst.base_url(bad)
        self.assertEqual(claude_analyst.base_url("http://127.0.0.1:8000/"), "http://127.0.0.1:8000")

    def test_helper_has_no_order_code_and_no_secrets(self):
        src = open(os.path.join(ROOT, "webapp", "tools", "claude_analyst.py"), encoding="utf-8").read().lower()
        for bad in ("placeorder", "angel", "api_key", "authorization", "smartapi"):
            self.assertNotIn(bad, src)

    def test_helper_submit_needs_a_file_and_a_list(self):
        with self.assertRaises(SystemExit):
            claude_analyst.main(["submit", "--base", "http://127.0.0.1:9"])


class Isolation(unittest.TestCase):
    def test_no_broker_or_order_code_was_added(self):
        for name in ("ai.py", "newsflow.py", "api.py", "services.py"):
            src = open(os.path.join(ROOT, "webapp", "backend", "dtapp", name), encoding="utf-8").read().lower()
            for bad in ("placeorder", "modifyorder", "cancelorder", "angel_exec", "trader-broker"):
                self.assertNotIn(bad, src, name)

    def test_the_procedure_documents_the_rules(self):
        doc = open(os.path.join(ROOT, "webapp", "CLAUDE-SESSION.md"), encoding="utf-8").read()
        for needle in ("jago", "15:30", "AI_BASE_URL", "untrusted", "never places"):
            self.assertIn(needle, doc)


if __name__ == "__main__":
    unittest.main()
