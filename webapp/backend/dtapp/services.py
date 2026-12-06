"""The application object: settings, store, providers and the jobs the scheduler and the manual buttons run."""
import datetime
import json
import os
import time

from . import ai as ai_mod
from . import discovery as disc
from . import options as opt
from . import regime as regime_mod
from . import candidates as cand
from . import clock, legacy, market as market_mod, newsflow, scans, trades
from .config import Settings
from .db import Store

RANK = {"CANDIDATE": 0, "CONDITIONAL": 1, "INVALIDATED": 2, "WATCH": 3, "NO TRADE": 4}
DEMO_WATCH = ("AXISBANK", "HDFCBANK", "SBIN", "INFY", "TCS", "RELIANCE", "HCLTECH")


class App:
    def __init__(self, settings, store=None, market=None, news=None, ai=None):
        self.settings = settings
        self.store = store or Store(settings.db_path)
        self.market = market or market_mod.make_market(settings)
        self.news = news or newsflow.NewsProvider(settings)
        self.ai = ai or ai_mod.make_ai(settings)
        self._cfg = None
        self._angel = None
        self._angel_day = None

    # ------------------------------------------------------------ clock and config
    def now(self):
        return clock.parse_ist(self.settings.demo_now) if self.settings.demo else clock.now_ist()

    def cfg(self):
        if self._cfg is None:
            self._cfg = cand.load_trader_config(self.settings.trader_config)
        return self._cfg

    def entry_cutoff(self):
        return clock.hhmm(self.cfg().get("no_entries_after"), clock.datetime.time(15, 0))

    # ------------------------------------------------------------ symbols
    def trade_symbols(self):
        return sorted({r["symbol"] for r in self.store.q("SELECT DISTINCT symbol FROM trades WHERE status='open'")})

    def watch_symbols(self):
        """The news watchlist: configured symbols plus active trades."""
        if self.settings.demo:
            base = list(DEMO_WATCH)
        else:
            base = list(self.settings.watchlist) or sorted(legacy.news().watch_from_files())
        return sorted(set(base) | set(self.discovered_symbols()) | set(self.trade_symbols()))

    def scan_symbols(self):
        if self.settings.demo:
            return self.market.symbols()
        found = self.discovered_symbols()
        if self.settings.watchlist or found:
            return sorted(set(self.settings.watchlist) | set(found))
        wl = legacy.news().load_json("trader/watchlist.json") or {}
        syms = [h.get("symbol") for h in wl.get("hits", []) if h.get("symbol")]
        if syms:
            return sorted(set(syms))
        path = "trader/universe.txt"
        if os.path.exists(path):
            with open(path, encoding="utf-8") as fh:
                return [l.strip().upper() for l in fh if l.strip() and not l.startswith("#")][:int(os.environ.get("DT_SCAN_LIMIT", "50"))]
        return []

    def latest_discovery(self):
        row = self.store.one("SELECT * FROM discovery ORDER BY id DESC LIMIT 1")
        if not row:
            return None
        d = json.loads(row["data"])
        d["created_at"] = row["created_at"]
        return d

    def discovered_symbols(self):
        """GO picks and WAIT ideas from the latest discovery run (at most 3 days old). Empty in demo."""
        if self.settings.demo:
            return []
        d = self.latest_discovery()
        if not d:
            return []
        age = (self.now().date() - datetime.date.fromisoformat(d["day"])).days
        return [] if age > 5 else [p["symbol"] for p in d.get("picks", []) + d.get("wait", [])]

    def angel(self):
        """A read-only Angel One options client, or None (with the reason on the provider card)."""
        if self.settings.demo:
            return None
        if hasattr(self.market, "sdk_client"):      # the Angel market provider: share its one login
            try:
                c = self.market.sdk_client(self.now())
            except opt.OptionsError as e:
                self.store.set_provider("angel-options", "market", "UNAVAILABLE", "login failed: %s" % e, None, clock.iso(self.now()))
                return None
            if self._angel is None or self._angel.client is not c:
                self._angel = opt.AngelOptions(c)
            return self._angel
        today = self.now().date()
        if self._angel is not None and self._angel_day != today:
            self._angel = None          # Angel's session ends at midnight: log in again each day
        if self._angel is None:
            if not opt.configured():
                self.store.set_provider("angel-options", "market", "UNAVAILABLE",
                                        "Angel One is not connected: set ANGEL_API_KEY, ANGEL_CLIENT_CODE, ANGEL_PIN, ANGEL_TOTP_SECRET in webapp/.env",
                                        None, clock.iso(self.now()))
                return None
            try:
                self._angel = opt.AngelOptions(opt.connect())
                self._angel_day = today
            except opt.OptionsError as e:
                self.store.set_provider("angel-options", "market", "UNAVAILABLE", "login failed: %s" % e, None, clock.iso(self.now()))
                return None
        return self._angel

    def run_option_picks(self, now, key):
        """Choose and judge a CE/PE contract for each GO idea, using live Angel data. Attaches the answer to the idea."""
        row = self.store.one("SELECT * FROM discovery ORDER BY id DESC LIMIT 1")
        if not row:
            return {"status": "skipped", "reason": "no discovery run yet"}
        data = json.loads(row["data"])
        if (self.now().date() - datetime.date.fromisoformat(data["day"])).days > 5:
            return {"status": "skipped", "reason": "the latest discovery is older than 5 days"}
        client = self.angel()
        if client is None:
            for p in data["picks"]:
                p["option"] = {"status": "not_connected", "message": "Angel One option data is not connected"}
            self.store.x("UPDATE discovery SET data=? WHERE id=?", (json.dumps(data), row["id"]))
            return {"status": "skipped", "reason": "Angel One is not connected"}
        cfg, today, ok, failed = dict(self.cfg()), self.now().date(), 0, 0
        for p in data["picks"]:
            try:
                res = client.pick_for(p["symbol"], p["idea"], p["close"], today, self.now(), cfg)
            except opt.OptionsError as e:
                res = {"status": "error", "message": str(e)}
                failed += 1
            p["option"] = res
            if res.get("status") == "ok":
                ok += 1
                opt.log_pick(self.store, today.isoformat(), p["symbol"], p["score"], res, clock.iso(self.now()))
        self.store.x("UPDATE discovery SET data=? WHERE id=?", (json.dumps(data, default=str), row["id"]))
        self.store.set_provider("angel-options", "market", "PARTIAL" if failed else "LIVE",
                                "%d of %d ideas have a passing contract; %d calls failed" % (ok, len(data["picks"]), failed),
                                clock.iso(self.now()), clock.iso(self.now()))
        return {"status": "partial" if failed else "ok", "ideas": len(data["picks"]), "contracts": ok, "failed": failed}

    def run_option_marks(self, now, key):
        client = self.angel()
        if client is None:
            return {"status": "skipped", "reason": "Angel One is not connected"}
        try:
            n = opt.mark_open(self.store, client, self.now().date().isoformat(), self.now(), self.now().date())
        except opt.OptionsError as e:
            return {"status": "failed", "error": str(e)}
        return {"status": "ok", "marked": n}

    def run_discovery(self, now, key):
        """Nifty gate, sector strength and the 8-point score on yesterday's completed daily bars."""
        if self.settings.demo:
            return {"status": "skipped", "reason": "discovery needs a Nifty 500 download and is off in demo mode"}
        sectors = disc.load_universe()
        symbols = sorted(sectors)
        stocks, index, errors = disc.load_all(symbols, fetch=True, now=clock.naive_utc(now))
        if index is None:
            self.store.set_provider("discovery", "market", "UNAVAILABLE", "no Nifty daily data: %s" % errors.get(disc.INDEX, "unknown"), None, clock.iso(now))
            return {"status": "failed", "errors": list(errors.items())[:3]}
        res = disc.discover(stocks, sectors, index, disc.latest_day(index))
        res["regime"] = regime_mod.classify(index, index["n"] - 1)       # shown on the dashboard only; no signal reads it
        res.update(universe=len(symbols), scored=len(stocks), failed=len(errors), errors=list(errors.items())[:5],
                   source="Yahoo Finance daily bars (unofficial, delayed)", status="DELAYED")
        self.store.x("INSERT INTO discovery(created_at, day, gate, data) VALUES(?,?,?,?)", (clock.iso(now), res["day"], res["gate"], json.dumps(res)))
        self.store.set_provider("discovery", "market", "PARTIAL" if errors else "DELAYED",
                                "gate %s, %d scored of %d%s" % (res["gate"], len(stocks), len(symbols), "; %d failed" % len(errors) if errors else ""),
                                res["day"], clock.iso(now))
        return {"status": "partial" if errors else "ok", "gate": res["gate"], "picks": len(res["picks"]), "scored": len(stocks), "failed": len(errors)}

    # ------------------------------------------------------------ jobs
    def run_job(self, name, key):
        now = self.now()
        fn = {"discovery": lambda: self.run_discovery(now, key), "option_picks": lambda: self.run_option_picks(now, key),
              "option_marks": lambda: self.run_option_marks(now, key), "daily_scan": lambda: scans.run_daily(self, now, key), "orb_scan": lambda: self._orb(now, key),
              "news": lambda: self.run_news(now, key), "monitor": lambda: self.run_monitor(now),
              "candidates": lambda: self.refresh_candidates(now)}.get(name)
        if fn is None:
            raise ValueError("unknown job %r" % name)
        try:
            summary = fn()
            self.store.finish_job(key, "done", summary)
            return {"ok": True, "job": name, "summary": summary}
        except Exception as e:      # recorded and shown; one failing job never stops the scheduler
            self.store.finish_job(key, "failed", {"error": "%s: %s" % (type(e).__name__, str(e)[:200])})
            return {"ok": False, "job": name, "error": "%s: %s" % (type(e).__name__, str(e)[:200])}

    def run_manual(self, name):
        key = "manual:%s:%d" % (name, int(time.time() * 1000))
        self.store.claim_job(key, name, clock.iso(self.now()))
        return self.run_job(name, key)

    def _orb(self, now, key):
        s = scans.run_orb(self, now, key)
        if s["status"] != "skipped":
            self.refresh_candidates(now)
        return s

    def run_news(self, now, key):
        watch = self.watch_symbols()
        started = clock.iso(now)
        if not watch:
            rid, _ = self.store.x("INSERT INTO news_runs(job_key, started_at, status, new_items, sources, errors, analysed, ai_failed) "
                                  "VALUES(?,?,?,?,?,?,?,?)", (key, started, "skipped", 0, "{}", json.dumps(["no watchlist"]), 0, 0))
            return {"status": "skipped", "reason": "no watchlist"}
        raw, sources = self.news.fetch(watch, now)
        names = legacy.news().watch_from_files() if not self.settings.demo else {}
        items = newsflow.normalise(raw, {s: names.get(s) for s in watch}, now)
        ds = "DEMO" if self.settings.demo else "DELAYED"
        new_ids = newsflow.ingest(self.store, items, ds)
        for name, s in sources.items():
            self.store.set_provider("news-" + name, "news", s["status"], s["detail"] or "%d items" % s["count"], None, started)
        errors = [e for s in sources.values() for e in s["errors"]]
        bad = [n for n, s in sources.items() if s["status"] in ("UNAVAILABLE", "PARTIAL")]
        status = "failed" if any(sources[n]["status"] == "UNAVAILABLE" for n in bad) and not items else "partial" if bad else "ok"
        done, failed = newsflow.analyse(self.store, self.ai, newsflow.pending_ids(self.store, now, self.settings.news_max_age_hours), self._reaction_for(now), now)
        if isinstance(self.ai, ai_mod.ClaudeSession):
            self.claude_status(now)
        else:
            state = ("DEMO" if self.settings.demo and not isinstance(self.ai, ai_mod.NoAI) else
                     "UNAVAILABLE" if isinstance(self.ai, ai_mod.NoAI) else "PARTIAL" if failed else "OK")
            detail = (("AI not configured: " + self.ai.reason) if isinstance(self.ai, ai_mod.NoAI) else
                      "%s; %d analysed, %d failed validation or the call" % (self.ai.name, done, failed))
            self.store.set_provider("ai", "ai", state, detail, None, started)
        self.store.x("INSERT INTO news_runs(job_key, started_at, status, new_items, sources, errors, analysed, ai_failed) "
                     "VALUES(?,?,?,?,?,?,?,?)", (key, started, status, len(new_ids), json.dumps(sources), json.dumps(errors), done, failed))
        self.refresh_candidates(now)
        return {"status": status, "new_items": len(new_ids), "errors": errors[:5], "analysed": done, "ai_failed": failed}

    # ------------------------------------------------------------ Claude session mode
    def claude_mode(self):
        return isinstance(self.ai, ai_mod.ClaudeSession)

    def claude_status(self, now):
        """Provider card for the mode: how many items wait for the Claude session and when the last import happened."""
        pend = newsflow.claude_pending(self.store, now, lambda i: {}, hours=self.settings.news_max_age_hours, limit=1)["backlog_total"]
        last = self.store.one("SELECT MAX(created_at) t FROM analyses WHERE model=?", (self.ai.model,))["t"]
        self.store.set_provider("ai", "ai", "PARTIAL" if pend else "OK",
                                "Claude session mode: %d item(s) waiting for analysis; last import %s. Nothing is sent to any API."
                                % (pend, last or "none yet"), None, clock.iso(now))
        return pend

    def claude_pending(self, hours=24, limit=20):
        return newsflow.claude_pending(self.store, self.now(), self._reaction_for(self.now()), hours, limit)

    def claude_import(self, item_id, raw, replace=False):
        now = self.now()
        row = self.store.one("SELECT * FROM news_items WHERE id=?", (item_id,))
        reaction = self._reaction_for(now)(dict(row, symbols=json.loads(row["symbols"]))) if row else {}
        newsflow.import_analysis(self.store, item_id, raw, now, reaction, self.ai.model, replace)
        self.claude_status(now)
        self.refresh_candidates(now)

    def _reaction_for(self, now):
        cache = {}

        def f(item):
            sym = item["symbols"][0] if item.get("symbols") else None
            if not sym or not item.get("published_at"):
                return {"reacted": "unknown", "basis": "no symbol or no timestamp", "data_status": "UNAVAILABLE"}
            if sym not in cache:
                cache[sym] = self.market.intraday(sym, now)
            return market_mod.reaction(cache[sym], clock.parse_ist(item["published_at"]), now)
        return f

    def run_monitor(self, now):
        views = trades.monitor(self.store, self.market, self.settings, now)
        out = {"trades": len(views), "alerts": self.store.one("SELECT COUNT(*) n FROM alerts")["n"]}
        if hasattr(self.market, "check_health"):        # the Angel feed: is it keeping up with the clock?
            try:
                h = self.market.check_health(now)
            except Exception as e:                       # a health check must never break the monitor
                h = {"status": "UNAVAILABLE", "detail": "feed health check failed: %s" % type(e).__name__, "as_of": None}
            self.store.set_provider("feed", "market", h["status"], h["detail"], clock.iso(h["as_of"]) if h.get("as_of") else None, clock.iso(now))
            out["feed"] = h["status"]
        return out

    def refresh_candidates(self, now):
        s, cfg = self.settings, self.cfg()
        cutoff_h = s.news_max_age_hours
        rows = self.store.q("SELECT * FROM news_items WHERE published_at IS NOT NULL ORDER BY published_at DESC LIMIT 60")
        deployed = sum(t["entry_price"] * t["qty"] for t in self.store.q("SELECT * FROM trades WHERE status='open'"))
        charts, cards = {}, []
        watch = set(self.watch_symbols())
        by_symbol = {}
        for row in rows:
            item = newsflow.item_view(self.store, row)
            for sym in item["symbols"]:
                if sym in watch:
                    by_symbol.setdefault(sym, []).append(item)
        for sym, items in by_symbol.items():
            recent = [i for i in items if cand.is_recent(i, now, s.news_max_age_hours)]
            charts[sym] = self.market.intraday(sym, now)
            for item in (recent or items[:1]):      # no recent news: one NO TRADE card, not one per old headline
                card = cand.evaluate_symbol(sym, item, charts[sym], now, s, cfg, deployed)
                card["key"] = "%s|%d" % (sym, item["id"])
                cards.append(card)
        self.store.x("DELETE FROM candidates")
        for c in cards:
            self.store.x("INSERT INTO candidates(key, symbol, state, data, updated_at) VALUES(?,?,?,?,?)",
                         (c["key"], c["symbol"], c["state"], json.dumps(c, default=str), clock.iso(now)))
        if charts:
            order = {"UNAVAILABLE": 0, "STALE": 1, "DELAYED": 2, "DEMO": 3, "LIVE": 4}
            w = min(charts.values(), key=lambda r: order[r["status"]])
            self.store.set_provider("market", "market", w["status"], "%s%s" % (w["source"], (": " + w["error"]) if w.get("error") else ""),
                                    clock.iso(w["as_of"]) if w["as_of"] else None, clock.iso(now))
        return {"cards": len(cards)}

    # ------------------------------------------------------------ read models
    def candidates(self):
        rows = self.store.q("SELECT data FROM candidates")
        cards = [json.loads(r["data"]) for r in rows]
        return sorted(cards, key=lambda c: (RANK.get(c["state"], 9), c["symbol"]))

    def dashboard(self):
        now = self.now()
        st = self.store
        runs = {k: st.one("SELECT * FROM scan_runs WHERE kind=? ORDER BY id DESC LIMIT 1", (k,)) for k in ("daily", "orb")}
        for r in runs.values():
            if r:
                r["warnings"] = json.loads(r["warnings"] or "[]")
                r["detail"] = json.loads(r["detail"] or "{}")
        hits = {k: [json.loads(h["data"]) for h in st.q("SELECT data FROM scan_hits WHERE run_id=?", (r["id"],))] if r else []
                for k, r in runs.items()}
        news = [newsflow.item_view(st, r) for r in st.q("SELECT * FROM news_items ORDER BY priority, published_at DESC LIMIT 40")]
        news.sort(key=lambda n: (n["published_at"] or ""), reverse=True)
        news_runs = st.q("SELECT * FROM news_runs ORDER BY id DESC LIMIT 10")
        for r in news_runs:
            r["sources"], r["errors"] = json.loads(r["sources"] or "{}"), json.loads(r["errors"] or "[]")
        scan_hist = st.q("SELECT id, kind, started_at, data_as_of, status, total, succeeded, failed, skipped, partial, warnings, data_status "
                         "FROM scan_runs ORDER BY id DESC LIMIT 15")
        for r in scan_hist:
            r["warnings"] = json.loads(r["warnings"] or "[]")
        job_runs = st.q("SELECT job_key, name, scheduled_for, status, summary FROM job_runs WHERE job_key NOT LIKE 'manual:%' "
                        "ORDER BY started_at DESC LIMIT 15")
        market = clock.market_status(now)
        banners = []
        if self.settings.demo:
            banners.append("DEMO MODE: recorded fixtures replayed at a fixed demo clock (%s IST). None of this is live or current." % self.settings.demo_now)
        else:
            mp = self.settings.market_provider
            banners.append("A licensed provider is selected but no adapter is installed: prices are UNAVAILABLE." if mp == "licensed" else
                           "Prices come from Angel One's candle API, labelled DELAYED unless the feed-health check passes. %s" % (
                               "LIVE needs it: you declared this feed real-time, and the check must see fresh exchange times while the market is open."
                               if self.market.kind == "realtime" else
                               "Not declared real-time (DT_ANGEL_REALTIME=1 does that, and the health check must still pass).") if mp == "angel" else
                           "Prices come from Yahoo Finance's unofficial feed: DELAYED at best, never real-time. No licensed real-time feed is configured.")
        if self.claude_mode():
            banners.append("CLAUDE SESSION MODE: news analysis is written by Claude in your VS Code session (tell it 'jago' to wake it). Items show waiting until then. Nothing is sent to any AI API.")
        if market["day"]["status"] == "unknown":
            banners.append(market["day"]["reason"])
        return {"mode": "demo" if self.settings.demo else "real", "now_ist": clock.iso(now), "market": market,
                "settings": self.settings.public(), "providers": st.providers(), "scans": runs, "scan_hits": hits,
                "watchlist": self.watch_symbols(), "discovery": self.latest_discovery(), "option_forward": opt.evaluate(self.store), "news": news, "candidates": self.candidates(),
                "trades": trades.monitor(st, self.market, self.settings, now), "alerts": st.q("SELECT * FROM alerts ORDER BY id DESC LIMIT 30"),
                "history": {"scans": scan_hist, "news": news_runs, "jobs": job_runs}, "banners": banners,
                "disclaimer": cand.DISCLAIMER + " Decision support only; this app never places, modifies or cancels orders."}
