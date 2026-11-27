import http.client
import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest

from _load import ROOT, load

dash = load("trader-dashboard", "dashboard")
ticket = load("trader-broker", "ticket")
alerts = load("trader-alerts", "alerts")
gp = load("trader-dashboard", "angel_portfolio")
MODS = {"alerts": alerts, "ticket": ticket}


class Served(object):
    """A dashboard on a free port over a temp trader/ folder."""

    def __init__(self, test, demo=True):
        self.tmp = tempfile.mkdtemp(prefix="dash-test-")
        test.addCleanup(shutil.rmtree, self.tmp, True)
        if demo:
            self.folder = dash.build_demo(self.tmp, ticket)
        else:
            self.folder = dash.Folder(self.tmp)
        self.app = dash.App(self.folder, MODS, demo=demo)
        self.srv = dash.make_server(self.app, 0)
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()
        test.addCleanup(self.close)

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()

    def req(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.app.port, timeout=10)
        h = dict(headers or {})
        data = None
        if body is not None:
            data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
            h.setdefault("Content-Type", "application/json")
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        raw = r.read()
        hdrs = dict((k.lower(), v) for k, v in r.getheaders())
        c.close()
        return r.status, raw, hdrs

    def state(self):
        status, raw, _ = self.req("GET", "/api/state")
        assert status == 200, raw
        return json.loads(raw.decode("utf-8"))

    def approve(self, fp, yes="YES", typed=None, token=True, extra=None):
        h = {"X-Dashboard-Token": self.app.token} if token else {}
        h.update(extra or {})
        body = {"fingerprint": fp, "yes": yes, "typed_fingerprint": fp if typed is None else typed}
        status, raw, _ = self.req("POST", "/api/approve", body, h)
        return status, json.loads(raw.decode("utf-8"))


class State(unittest.TestCase):
    def test_demo_state_has_every_section(self):
        st = Served(self).state()
        for k in ("clock", "config", "watchlist", "entry", "plan", "timemachine", "orders", "alerts", "prices", "news"):
            self.assertIsNotNone(st[k], k)
        self.assertTrue(st["demo"])
        self.assertEqual(st["watchlist"]["hits"][0]["symbol"], "RELIANCE")
        self.assertEqual(st["plan"]["stop"], 1281.5)
        self.assertAlmostEqual(st["timemachine"]["p_target"], 0.381)
        self.assertEqual(st["timemachine"]["history"]["outcomes"], {"target": 13, "stop": 12, "close": 6})

    def test_orders_carry_risk_verdict_and_ticket(self):
        o = Served(self).state()["orders"]["orders"]
        self.assertEqual([x["verdict"] for x in o], ["PASS", "BLOCK"])
        rel, sbin = o
        self.assertTrue(rel["ready"])
        self.assertFalse(sbin["ready"])
        self.assertIn("BLOCKED", sbin["status"])
        self.assertEqual(len(rel["fingerprint"]), 16)
        self.assertAlmostEqual(rel["value"], 117 * 1290.0)
        self.assertIn("max loss", rel["why"])
        self.assertTrue(rel["paper"])
        self.assertEqual(rel["tool_input"]["exchange"], "NSE")

    def test_clock_is_the_nse_clock(self):
        c = Served(self).state()["clock"]
        self.assertTrue(c["available"])
        self.assertEqual(c["opens"], "09:15")
        self.assertEqual(c["closes"], "15:30")
        self.assertIn("now_epoch_ms", c)
        self.assertIn(c["countdown_label"], ("opens in", "closes in"))

    def test_empty_folder_never_crashes(self):
        st = Served(self, demo=False).state()
        for k in ("config", "watchlist", "entry", "plan", "timemachine", "orders", "alerts", "prices", "news"):
            self.assertIsNone(st[k], k)
        self.assertTrue(st["clock"]["available"])

    def test_broken_and_odd_files_are_tolerated(self):
        s = Served(self, demo=False)
        f = s.folder
        for name, text in (("watchlist.json", "{not json"), ("plan.json", "[1, 2]"), ("entry.json", "null"),
                           ("timemachine.json", '{"mc": 5}'), ("orders.json", '{"orders": ["x", 3]}'),
                           ("alerts.json", '{"rules": "no"}'), ("prices.json", '{"prices": {"A": "x"}}'),
                           ("news.json", '{"items": [1, {"title": "ok"}, {"nothing": 1}]}')):
            with open(f.p(name), "w") as fh:
                fh.write(text)
        st = s.state()
        self.assertIsNone(st["watchlist"])
        self.assertIsNone(st["orders"])
        self.assertEqual(st["news"]["items"][0]["title"], "ok")
        self.assertEqual(len(st["news"]["items"]), 1)

    def test_stale_risk_check_is_flagged_and_blocks_approval(self):
        s = Served(self)
        risk = dash.read_json(s.folder.risk)
        risk["date"] = "2020-01-01"
        dash.write_json(s.folder.risk, risk)
        o = s.state()["orders"]
        self.assertTrue(o["risk"]["stale"])
        self.assertFalse(o["orders"][0]["ready"])


class Agents(unittest.TestCase):
    def test_every_agent_has_a_state_in_the_demo(self):
        st = Served(self).state()
        keys = [a["key"] for a in st["agents"]]
        self.assertEqual(keys, ["scanner", "news", "entry", "exit", "timemachine", "budget", "risk", "broker",
                                "alerts", "analyst"])
        by = dict((a["key"], a) for a in st["agents"])
        self.assertEqual(by["news"]["state"], "working")      # its file was written seconds ago
        self.assertEqual(by["broker"]["state"], "waiting")    # a PASS order is waiting for the yes
        self.assertEqual(by["risk"]["state"], "blocked")      # the SBIN order was blocked
        self.assertEqual(by["scanner"]["state"], "done")
        self.assertEqual(by["analyst"]["state"], "done")
        for a in st["agents"]:
            self.assertIn(a["state"], ("idle", "working", "waiting", "done", "blocked", "nodata"))
            self.assertTrue(a["line"] and a["short"])
        self.assertIsNotNone(by["scanner"]["mtime_ms"])

    def test_pipeline_lights_the_most_urgent_stage(self):
        p = Served(self).state()["pipeline"]
        self.assertEqual([x["key"] for x in p["stages"]],
                         ["scanner", "news", "entry", "exit", "timemachine", "budget", "risk", "broker"])
        self.assertEqual(p["stages"][p["active"]]["key"], "broker")

    def test_after_the_yes_the_broker_agent_is_done(self):
        s = Served(self)
        fp = s.state()["orders"]["orders"][0]["fingerprint"]
        self.assertEqual(s.approve(fp)[0], 200)
        by = dict((a["key"], a) for a in s.state()["agents"])
        self.assertIn(by["broker"]["state"], ("done", "working"))   # working: the file was just written
        self.assertIn("1 order(s) recorded", by["broker"]["line"])
        self.assertTrue(any(r["agent"] == "broker" and "approved" in r["text"] for r in s.state()["log"]))

    def test_every_agent_says_no_data_on_an_empty_folder(self):
        st = Served(self, demo=False).state()
        for a in st["agents"]:
            self.assertEqual(a["state"], "nodata", a["key"])
        self.assertIsNone(st["pipeline"]["active"])
        self.assertIsNone(st["trade"])
        self.assertEqual(st["log"], [])

    def test_kpis_trade_log_and_wave(self):
        st = Served(self).state()
        k = st["kpis"]
        self.assertEqual(k["max_trades"], 3)
        self.assertAlmostEqual(k["at_risk"], 994.5)
        self.assertAlmostEqual(k["used_pct"], 33.1)
        self.assertEqual(k["flat"]["flat_by"], "15:15")
        self.assertEqual(st["trade"]["symbol"], "RELIANCE.NS")
        self.assertEqual(st["log"], sorted(st["log"], key=lambda r: -r["ms"]))
        self.assertEqual(st["log"][0]["agent"], "news")
        w = st["timemachine"]["wave"]
        self.assertEqual(len(w["ys"]), 41)
        self.assertEqual(max(w["ys"]), 1.0)
        self.assertIsNotNone(st["watchlist"]["hits"][0]["spark"])

    def test_risk_checklist_reads_the_limits_back(self):
        rel, sbin = Served(self).state()["orders"]["orders"]
        self.assertTrue(all(c["ok"] for c in rel["checks"]))
        self.assertTrue(any(not c["ok"] for c in sbin["checks"]))

    def test_old_or_partial_analyst_and_news_files_are_tolerated(self):
        s = Served(self, demo=False)
        dash.write_json(s.folder.p("metrics.json"), {"as_of": "2026-10-13", "companies": [
            {"ticker": "AAPL", "revenue_ttm": "x"}, {"name": "no ticker"}, 7]})
        dash.write_json(s.folder.p("news.json"), {"checked": "x", "moves": [], "items": [{"title": "t", "tags": None}]})
        st = s.state()
        self.assertEqual(st["analyst"]["companies"][0]["ticker"], "AAPL")
        self.assertIsNone(st["analyst"]["companies"][0]["revenue_ttm"])
        self.assertEqual(st["news"]["items"][0]["tags"], [])
        by = dict((a["key"], a) for a in st["agents"])
        self.assertEqual(by["analyst"]["state"], "working")   # just written
        self.assertEqual(by["news"]["state"], "working")


class Safety(unittest.TestCase):
    def test_binds_to_localhost_only(self):
        s = Served(self)
        self.assertEqual(s.srv.server_address[0], "127.0.0.1")

    def test_foreign_host_header_is_rejected(self):
        s = Served(self)
        for host in ("evil.example.com", "evil.example.com:%d" % s.app.port, "127.0.0.1.evil.com",
                     "localhost:1"):
            status, _, _ = s.req("GET", "/api/state", headers={"Host": host})
            self.assertEqual(status, 403, host)
            status, _, _ = s.req("GET", "/", headers={"Host": host})
            self.assertEqual(status, 403, host)
        for host in ("127.0.0.1:%d" % s.app.port, "localhost:%d" % s.app.port):
            self.assertEqual(s.req("GET", "/api/state", headers={"Host": host})[0], 200, host)

    def test_no_cors_headers_and_no_preflight(self):
        s = Served(self)
        status, _, hdrs = s.req("GET", "/api/state")
        self.assertNotIn("access-control-allow-origin", hdrs)
        status, _, hdrs = s.req("OPTIONS", "/api/approve")
        self.assertEqual(status, 405)
        self.assertNotIn("access-control-allow-origin", hdrs)

    def test_page_is_self_contained_with_a_csp_nonce(self):
        s = Served(self)
        status, raw, hdrs = s.req("GET", "/")
        page = raw.decode("utf-8")
        self.assertEqual(status, 200)
        self.assertNotIn("src=\"http", page)
        self.assertNotIn("href=\"http", page)
        self.assertNotIn("//cdn", page)
        self.assertNotIn("__NONCE__", page)
        self.assertNotIn("__TOKEN__", page)
        self.assertNotIn("__INR_JS__", page)
        csp = hdrs["content-security-policy"]
        nonce = csp.split("'nonce-")[1].split("'")[0]
        self.assertIn('nonce="%s"' % nonce, page)
        self.assertIn("default-src 'none'", csp)
        self.assertIn(s.app.token, page)
        self.assertIn("prefers-reduced-motion", page)
        self.assertIn("width=device-width", page)
        for tab in ("command", "agents", "trade", "market", "log"):
            self.assertIn('data-tab="%s"' % tab, page)

    def test_untrusted_text_is_escaped_before_it_reaches_the_page(self):
        with open(os.path.join(ROOT, "trader-dashboard", "dashboard.py"), encoding="utf-8") as fh:
            src = fh.read()
        # every news, alert and order string goes through esc(); links only if http(s)
        self.assertIn("esc(x.title)", src)
        self.assertIn("safeHref", src)
        self.assertNotIn("innerHTML = x.", src)
        # the demo carries a hostile headline and a javascript: link to prove the path
        news = Served(self).state()["news"]["items"]
        self.assertTrue(any("<i>" in n["title"] for n in news))
        self.assertTrue(any(str(n["link"]).startswith("javascript:") for n in news))

    def test_the_post_needs_the_token_json_and_a_local_origin(self):
        s = Served(self)
        fp = s.state()["orders"]["orders"][0]["fingerprint"]
        self.assertEqual(s.approve(fp, token=False)[0], 403)
        status, _ = s.approve(fp, extra={"X-Dashboard-Token": "wrong"})
        self.assertEqual(status, 403)
        self.assertEqual(s.approve(fp, extra={"Origin": "http://evil.example.com"})[0], 403)
        status, raw, _ = s.req("POST", "/api/approve", b"yes", {"X-Dashboard-Token": s.app.token,
                                                              "Content-Type": "text/plain"})
        self.assertEqual(status, 415)
        status, raw, _ = s.req("POST", "/api/approve", b"x" * 5000, {"X-Dashboard-Token": s.app.token})
        self.assertEqual(status, 413)
        status, raw, _ = s.req("POST", "/api/approve", b"{nope", {"X-Dashboard-Token": s.app.token})
        self.assertEqual(status, 400)
        self.assertFalse(os.path.exists(s.folder.broker))

    def test_other_methods_and_paths(self):
        s = Served(self)
        self.assertEqual(s.req("PUT", "/api/approve", {})[0], 405)
        self.assertEqual(s.req("DELETE", "/")[0], 405)
        self.assertEqual(s.req("GET", "/etc/passwd")[0], 404)
        self.assertEqual(s.req("GET", "/api/approve")[0], 404)


class Approve(unittest.TestCase):
    def test_a_pass_order_with_yes_and_fingerprint_is_recorded_by_ticket_py(self):
        s = Served(self)
        fp = s.state()["orders"]["orders"][0]["fingerprint"]
        status, doc = s.approve(fp)
        self.assertEqual(status, 200, doc)
        self.assertTrue(doc["recorded"])
        self.assertIn("Recorded your yes", doc["message"])
        rec = json_file(s.folder.broker)["orders"]
        self.assertEqual(len(rec), 1)
        self.assertEqual(rec[0]["status"], "approved")
        self.assertEqual(rec[0]["fingerprint"], fp)
        self.assertEqual(rec[0]["symbol"], "RELIANCE")
        self.assertEqual(rec[0]["reply"], "yes")
        self.assertTrue(rec[0]["paper"])
        after = s.state()["orders"]["orders"][0]
        self.assertFalse(after["ready"])
        self.assertIn("APPROVED", after["status"])

    def test_the_record_is_the_same_one_ticket_py_would_write(self):
        s = Served(self)
        o = s.state()["orders"]["orders"][0]
        s.approve(o["fingerprint"])
        mine = json_file(s.folder.broker)["orders"][0]
        other = tempfile.mkdtemp(prefix="dash-cli-")
        self.addCleanup(shutil.rmtree, other, True)
        dash.build_demo(other, ticket)
        f = dash.Folder(other)
        out = subprocess.run(["python3", os.path.join(ROOT, "trader-broker", "ticket.py"), "approve",
                              "--index", "1", "--reply", "yes", "--orders", f.orders, "--config", f.config,
                              "--risk", f.risk, "--state", f.broker], stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, universal_newlines=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        cli = json_file(f.broker)["orders"][0]
        for k in ("fingerprint", "symbol", "side", "qty", "kind", "max_loss", "stop", "plain", "status", "reply",
                  "paper", "broker"):
            self.assertEqual(mine.get(k), cli.get(k), k)

    def test_a_blocked_order_cannot_be_approved(self):
        s = Served(self)
        fp = s.state()["orders"]["orders"][1]["fingerprint"]
        status, doc = s.approve(fp)
        self.assertEqual(status, 409)
        self.assertIn("BLOCKED", doc["error"])
        self.assertFalse(os.path.exists(s.folder.broker))

    def test_yes_and_fingerprint_must_be_typed(self):
        s = Served(self)
        fp = s.state()["orders"]["orders"][0]["fingerprint"]
        for yes in ("", "yep", "no", "YES PLEASE", "ok"):
            self.assertEqual(s.approve(fp, yes=yes)[0], 400, yes)
        self.assertEqual(s.approve(fp, typed="")[0], 400)
        self.assertEqual(s.approve(fp, typed=fp[:-1] + "0" if fp[-1] != "0" else fp[:-1] + "1")[0], 400)
        self.assertFalse(os.path.exists(s.folder.broker))
        self.assertEqual(s.approve(fp, yes=" yes ")[0], 200)

    def test_an_order_that_changed_is_refused(self):
        s = Served(self)
        fp = s.state()["orders"]["orders"][0]["fingerprint"]
        doc = dash.read_json(s.folder.orders)
        doc["orders"][0]["qty"] = "118"
        dash.write_json(s.folder.orders, doc)
        status, out = s.approve(fp)
        self.assertEqual(status, 409)
        self.assertIn("changed", out["error"])

    def test_approving_twice_is_refused(self):
        s = Served(self)
        fp = s.state()["orders"]["orders"][0]["fingerprint"]
        self.assertEqual(s.approve(fp)[0], 200)
        status, out = s.approve(fp)
        self.assertEqual(status, 409)
        self.assertEqual(len(json_file(s.folder.broker)["orders"]), 1)

    def test_nothing_is_ever_sent_to_a_broker(self):
        with open(os.path.join(ROOT, "trader-dashboard", "dashboard.py"), encoding="utf-8") as fh:
            src = fh.read()
        for bad in ("urllib.request", "import requests", "socket.create_connection", "kiteconnect"):
            self.assertNotIn(bad, src)


class Pieces(unittest.TestCase):
    def test_indian_digit_grouping(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        js = dash.INR_JS + "\nfor (const v of [0, 5, 999, 1000, 99999, 100000, 1234567.5, 12345678.9, -250000.5, 1298.5]) " \
                           "console.log(inr(v));\nconsole.log(inr(null), inr('x'), inr(100000, 0));"
        out = subprocess.run([node, "-e", js], stdout=subprocess.PIPE, universal_newlines=True).stdout.split("\n")
        self.assertEqual(out[:10], ["Rs 0.00", "Rs 5.00", "Rs 999.00", "Rs 1,000.00", "Rs 99,999.00", "Rs 1,00,000.00",
                                    "Rs 12,34,567.50", "Rs 1,23,45,678.90", "-Rs 2,50,000.50", "Rs 1,298.50"])
        self.assertEqual(out[10], "n/a n/a Rs 1,00,000")

    def test_script_in_the_page_parses(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        page = dash.render_page("n0nce", "tok")
        body = page.split('<script nonce="n0nce">')[1].split("</script>")[0]
        tmp = tempfile.mkdtemp(prefix="dash-js-")
        self.addCleanup(shutil.rmtree, tmp, True)
        path = os.path.join(tmp, "page.js")
        with open(path, "w") as fh:
            fh.write(body)
        out = subprocess.run([node, "--check", path], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             universal_newlines=True)
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_no_em_dashes_and_py38_syntax(self):
        for path in (os.path.join(ROOT, "trader-dashboard", "dashboard.py"),
                     os.path.join(ROOT, "trader-dashboard", "angel_portfolio.py"),
                     os.path.join(ROOT, "trader-dashboard", "SKILL.md")):
            with open(path, encoding="utf-8") as fh:
                src = fh.read()
            self.assertNotIn("\u2014", src, path)
        with open(os.path.join(ROOT, "trader-dashboard", "dashboard.py"), encoding="utf-8") as fh:
            src = fh.read()
        with open(os.path.join(ROOT, "trader-dashboard", "angel_portfolio.py"), encoding="utf-8") as fh:
            src += fh.read()
        for bad in ("import zoneinfo", "from zoneinfo", ".removeprefix(", ".removesuffix(", "list[", "dict[", "tuple["):
            self.assertNotIn(bad, src)


# ---------------------------------------------------------------- the read-only Angel One portfolio

ENV = {"ANGEL_API_KEY": "KEY-ABC", "ANGEL_CLIENT_CODE": "CLIENT-A123", "ANGEL_PIN": "PIN-4321",
       "ANGEL_TOTP_SECRET": "TOTPSECRET-XYZ"}
TOKENS = ("JWT-NEVER", "REFRESH-NEVER", "FEED-NEVER")
HOLDINGS = {"status": True, "message": "SUCCESS", "data": [
    {"tradingsymbol": "RELIANCE-EQ", "exchange": "NSE", "isin": "INE002A01018", "symboltoken": "2885", "quantity": 10,
     "averageprice": 1200.0, "ltp": 1300.0, "close": 1280.0, "product": "DELIVERY"},
    {"tradingsymbol": "ITC-EQ", "exchange": "NSE", "isin": "INE154A01025", "symboltoken": "1660", "quantity": 100,
     "averageprice": 420.5, "ltp": 400.0, "close": 405.0},
    {"tradingsymbol": "NOLTP-EQ", "exchange": "NSE", "isin": "INE000X00000", "symboltoken": "999", "quantity": 5,
     "averageprice": 100.0, "ltp": 0, "close": 0}]}
POSITIONS = {"status": True, "message": "SUCCESS", "data": [
    {"tradingsymbol": "NIFTY25NOV24500CE", "exchange": "NFO", "producttype": "CARRYFORWARD", "instrumenttype": "OPTIDX",
     "symboltoken": "52001", "netqty": "75", "avgnetprice": "180.00", "ltp": "200.00", "realisedprofitandloss": "500.00"},
    {"tradingsymbol": "NIFTY25NOV23800PE", "exchange": "NFO", "producttype": "CARRYFORWARD", "instrumenttype": "OPTIDX",
     "symboltoken": "52002", "netqty": "-75", "avgnetprice": "100.00", "ltp": "80.00",
     "unrealisedprofitandloss": "1500.00"},
    {"tradingsymbol": "BANKNIFTY25NOV52000CE", "exchange": "NFO", "producttype": "INTRADAY", "instrumenttype": "OPTIDX",
     "symboltoken": "52003", "netqty": "0", "avgnetprice": "0.00", "ltp": "0.00", "realisedprofitandloss": "-250.00"},
    {"tradingsymbol": "SBIN-EQ", "exchange": "NSE", "producttype": "INTRADAY", "instrumenttype": "",
     "symboltoken": "3045", "netqty": "10", "avgnetprice": "800.00", "ltp": "810.00"}]}
RMS = {"status": True, "message": "SUCCESS", "data": {
    "net": "4500.25", "availablecash": "1000.50", "availableintradaypayin": "0.00", "availablelimitmargin": "1000.50",
    "collateral": "5000.00", "m2munrealized": "300.00", "m2mrealized": "-20.00", "utiliseddebits": "250.00",
    "utilisedspan": "150.00", "utilisedoptionpremium": "10.00", "utilisedholdingsales": "0.00",
    "utilisedexposure": "50.00", "utilisedturnover": "0.00", "utilisedpayout": "0.00"}}
SESSION = {"status": True, "message": "SUCCESS", "data": {
    "clientcode": "A123456", "name": "Test User", "email": "t@example.com", "exchanges": ["NSE", "BSE", "NFO"],
    "products": ["DELIVERY", "INTRADAY"], "jwtToken": "Bearer JWT-NEVER", "refreshToken": "REFRESH-NEVER",
    "feedToken": "FEED-NEVER"}}


class FakeSmart(object):
    """Stands in for SmartApi.SmartConnect: the SDK's method names, no network, no real keys."""
    inits = []
    logins = []
    session = SESSION

    def __init__(self, api_key=None):
        FakeSmart.inits.append(api_key)
        self.fail = {}
        self.ltp_calls = []

    def generateSession(self, clientCode, password, totp):
        FakeSmart.logins.append((clientCode, password, totp))
        return FakeSmart.session

    def _maybe(self, name):
        if name in self.fail:
            raise RuntimeError(self.fail[name])

    def holding(self):
        self._maybe("holding")
        return HOLDINGS

    def position(self):
        self._maybe("position")
        return POSITIONS

    def rmsLimit(self):
        self._maybe("rmsLimit")
        return RMS

    def ltpData(self, exchange, tradingsymbol, symboltoken):
        self._maybe("ltpData")
        self.ltp_calls.append((exchange, tradingsymbol, symboltoken))
        return {"status": True, "data": {"exchange": exchange, "tradingsymbol": tradingsymbol,
                                         "symboltoken": symboltoken, "ltp": 120.0}}


class FakeModule(object):
    def __init__(self, **kw):
        self.__dict__.update(kw)


def fake_importer(missing=(), smart=FakeSmart):
    class FakeTOTP(object):
        def __init__(self, secret):
            self.secret = secret

        def now(self):
            return "123456"

    mods = {"SmartApi": FakeModule(SmartConnect=smart), "pyotp": FakeModule(TOTP=FakeTOTP)}

    def imp(name):
        if name in missing:
            raise ImportError(name)
        return mods[name]
    return imp


def no_wait(seconds):
    pass


class AngelFetch(unittest.TestCase):
    def client(self, **fail):
        c = FakeSmart("k")
        c.login_info = {"exchanges": ["NSE", "NFO"], "products": ["DELIVERY"]}
        c.fail = fail
        return c

    def doc(self, **fail):
        return gp.fetch_document(self.client(**fail), ENV, pause=no_wait)

    def test_holdings_pnl_is_worked_out_from_the_last_price(self):
        d = self.doc()
        by = dict((h["symbol"], h) for h in d["holdings"])
        self.assertEqual(set(by), {"RELIANCE", "ITC", "NOLTP"})            # the -EQ suffix is dropped for display
        rel = by["RELIANCE"]
        self.assertEqual((rel["invested"], rel["current_value"], rel["pnl"], rel["pnl_pct"]),
                         (12000.0, 13000.0, 1000.0, 8.33))
        self.assertEqual((by["ITC"]["invested"], by["ITC"]["current_value"], by["ITC"]["pnl"]), (42050.0, 40000.0, -2050.0))
        sm = d["summary"]
        self.assertEqual(sm["invested"], 54550.0)
        self.assertEqual(sm["current_value"], 53600.0)    # NOLTP priced through ltpData at 120
        self.assertEqual(sm["pnl"], 53600.0 - 54550.0)
        self.assertEqual((sm["holdings_count"], sm["priced_holdings"]), (3, 3))

    def test_ltpdata_is_asked_only_for_a_row_that_came_back_without_a_price(self):
        c = self.client()
        gp.fetch_document(c, ENV, pause=no_wait)
        self.assertEqual(c.ltp_calls, [("NSE", "NOLTP-EQ", "999")])
        d = self.doc(ltpData="quotes are down")
        noltp = [h for h in d["holdings"] if h["symbol"] == "NOLTP"][0]
        self.assertIsNone(noltp["current_value"])
        self.assertEqual(d["summary"]["priced_holdings"], 2)
        self.assertTrue(d["errors"]["prices"])
        self.assertTrue(any("no last price" in n for n in d["notes"]))

    def test_day_change_uses_the_previous_close_when_it_came_back(self):
        d = self.doc()
        self.assertEqual(d["summary"]["day_change"], (1300.0 - 1280.0) * 10 + (400.0 - 405.0) * 100)
        self.assertTrue(any("covers 2 of 3" in n for n in d["notes"]))

    def test_fno_and_cash_positions_are_split_with_realised_and_unrealised(self):
        d = self.doc()
        fno = dict((p["symbol"], p) for p in d["positions"]["fno"])
        self.assertEqual(set(fno), {"NIFTY25NOV24500CE", "NIFTY25NOV23800PE", "BANKNIFTY25NOV52000CE"})
        self.assertEqual(fno["NIFTY25NOV24500CE"]["unrealised_pnl"], (200.0 - 180.0) * 75)   # computed: none sent
        self.assertEqual(fno["NIFTY25NOV23800PE"]["unrealised_pnl"], 1500.0)                 # Angel's own field wins
        self.assertFalse(fno["BANKNIFTY25NOV52000CE"]["open"])
        self.assertEqual([p["symbol"] for p in d["positions"]["cash"]], ["SBIN"])
        self.assertEqual(d["positions"]["cash"][0]["unrealised_pnl"], 100.0)
        sm = d["summary"]
        self.assertEqual((sm["fno_realised_pnl"], sm["fno_unrealised_pnl"], sm["open_fno_positions"]), (250.0, 3000.0, 2))

    def test_funds_come_from_rmslimit_and_the_profile_keeps_only_two_lists(self):
        d = self.doc()
        m = d["margin"]
        self.assertEqual((m["clear_cash"], m["net_margin_used"], m["net"], m["collateral_available"]),
                         (1000.5, 250.0, 4500.25, 5000.0))
        self.assertEqual(m["fno"]["span_margin_used"], 150.0)
        self.assertEqual(m["fno"]["exposure_margin_used"], 50.0)
        self.assertEqual(m["m2m_realised"], -20.0)
        self.assertEqual(d["profile"], {"exchanges": ["NSE", "NFO"], "products": ["DELIVERY"]})

    def test_one_failing_call_does_not_hide_the_others(self):
        d = self.doc(rmsLimit="boom: funds are down")
        self.assertIsNone(d["margin"])
        self.assertTrue(any("funds are down" in e for e in d["errors"]["margin"]))
        self.assertEqual(len(d["holdings"]), 3)
        self.assertEqual(d["summary"]["open_fno_positions"], 2)
        d = self.doc(holding="holdings are down")
        self.assertEqual(d["holdings"], [])
        self.assertIsNotNone(d["margin"])
        self.assertEqual(len(d["positions"]["fno"]), 3)

    def test_a_false_status_is_an_error_not_a_crash(self):
        c = self.client()
        c.position = lambda: {"status": False, "message": "Invalid Token", "errorcode": "AG8001", "data": None}
        d = gp.fetch_document(c, ENV, pause=no_wait)
        self.assertTrue(any("Invalid Token" in e for e in d["errors"]["positions"]))
        self.assertEqual(len(d["holdings"]), 3)

    def test_the_fetch_paces_holdings_positions_and_funds(self):
        waits = []
        gp.fetch_document(self.client(), ENV, pause=waits.append)
        self.assertEqual(waits[:2], [gp.PACE, gp.PACE])
        self.assertGreaterEqual(gp.PACE, 1.0)

    def test_odd_and_alternative_field_spellings_are_tolerated(self):
        c = self.client()
        c.holding = lambda: {"status": True, "data": [{"TradingSymbol": "ABC-EQ", "Quantity": "3", "AveragePrice": "10", "LTP": "12"},
                                                      {"tradingsymbol": None}, {"quantity": 1}, "junk"]}
        c.position = lambda: {"status": True, "data": {"net": [{"tradingsymbol": "X", "netqty": "2", "buyavgprice": "5", "ltp": "6"}]}}
        c.rmsLimit = lambda: {"status": True, "data": {"availablecash": "bad", "utiliseddebits": "7"}}
        d = gp.fetch_document(c, ENV, pause=no_wait)
        self.assertEqual([(h["symbol"], h["pnl"]) for h in d["holdings"]], [("ABC", 6.0)])
        self.assertEqual(d["positions"]["cash"][0]["unrealised_pnl"], 2.0)
        self.assertIsNone(d["margin"]["clear_cash"])
        self.assertEqual(d["margin"]["net_margin_used"], 7.0)

    def test_no_identity_and_no_token_reaches_the_document(self):
        c = FakeSmart.session
        client = gp.connect(ENV, fake_importer())
        d = gp.fetch_document(client, ENV, pause=no_wait)
        dumped = json.dumps(d) + gp.summary_text(d)
        for secret in TOKENS + ("A123456", "Test User", "t@example.com") + tuple(ENV.values()):
            self.assertNotIn(secret, dumped)
        self.assertEqual(d["profile"], {"exchanges": ["NSE", "BSE", "NFO"], "products": ["DELIVERY", "INTRADAY"]})
        self.assertIs(c, SESSION)

    def test_only_read_calls_exist_in_the_fetcher(self):
        with open(os.path.join(ROOT, "trader-dashboard", "angel_portfolio.py"), encoding="utf-8") as fh:
            src = fh.read()
        low = src.lower()
        for bad in ("placeorder", "modifyorder", "cancelorder", "gtt", "convertposition", "urllib", "import requests",
                    "socket.", "terminatesession", "tradebook", "orderbook"):
            self.assertNotIn(bad, low)
        for good in ("generateSession", "holding()", "position()", "rmsLimit()", "ltpData("):
            self.assertIn(good, src)
        with open(os.path.join(ROOT, "trader-dashboard", "dashboard.py"), encoding="utf-8") as fh:
            dlow = fh.read().lower()
        for bad in ("placeorder", "modifyorder", "cancelorder", "gtt", "convertposition"):
            self.assertNotIn(bad, dlow)


class AngelLogin(unittest.TestCase):
    def setUp(self):
        FakeSmart.inits, FakeSmart.logins, FakeSmart.session = [], [], SESSION

    def test_login_uses_the_sdk_flow_with_a_totp_from_pyotp(self):
        c = gp.connect(ENV, fake_importer())
        self.assertEqual(FakeSmart.inits, ["KEY-ABC"])
        self.assertEqual(FakeSmart.logins, [("CLIENT-A123", "PIN-4321", "123456")])
        self.assertEqual(c.login_info["exchanges"], ["NSE", "BSE", "NFO"])

    def test_all_four_variables_are_needed_and_only_the_fact_is_reported(self):
        self.assertTrue(gp.env_ready(ENV))
        for k in ENV:
            partial = dict(ENV)
            del partial[k]
            self.assertFalse(gp.env_ready(partial), k)
            with self.assertRaises(gp.PortfolioError) as cx:
                gp.connect(partial, fake_importer())
            self.assertIn(k, str(cx.exception))
        self.assertFalse(gp.env_ready({}))

    def test_a_missing_package_says_what_to_install(self):
        for pkg in ("SmartApi", "pyotp"):
            with self.assertRaises(gp.PortfolioError) as cx:
                gp.connect(ENV, fake_importer(missing=(pkg,)))
            self.assertIn("pip install smartapi-python pyotp logzero websocket-client", str(cx.exception))

    def test_a_refused_login_is_a_plain_error(self):
        FakeSmart.session = {"status": False, "message": "Invalid totp", "data": None}
        with self.assertRaises(gp.PortfolioError) as cx:
            gp.connect(ENV, fake_importer())
        self.assertIn("Invalid totp", str(cx.exception))

    def test_a_secret_never_reaches_an_error_message(self):
        class Bad(FakeSmart):
            def generateSession(self, clientCode, password, totp):
                raise RuntimeError("rejected %s / %s / %s / %s" % (clientCode, password, "KEY-ABC", "TOTPSECRET-XYZ"))
        with self.assertRaises(gp.PortfolioError) as cx:
            gp.connect(ENV, fake_importer(smart=Bad))
        msg = str(cx.exception)
        for secret in ENV.values():
            self.assertNotIn(secret, msg)
        self.assertIn("***", msg)
        FakeSmart.session = {"status": False, "message": "bad PIN-4321 for CLIENT-A123", "data": None}
        with self.assertRaises(gp.PortfolioError) as cx:
            gp.connect(ENV, fake_importer())
        self.assertNotIn("PIN-4321", str(cx.exception))

    def test_the_command_line_path_writes_the_file_and_prints_no_token(self):
        tmp = tempfile.mkdtemp(prefix="ap-cli-")
        self.addCleanup(shutil.rmtree, tmp, True)
        doc = gp.fetch_to_file(tmp, ENV, fake_importer(), pause=no_wait)
        on_disk = json_file(os.path.join(tmp, "portfolio.json"))
        self.assertEqual(on_disk["summary"], doc["summary"])
        self.assertTrue(on_disk["fetched_at"].endswith("IST"))
        self.assertTrue(on_disk["read_only"])
        self.assertEqual(on_disk["source"], "angel-one")
        text = gp.summary_text(doc) + json.dumps(on_disk)
        for secret in TOKENS + tuple(ENV.values()):
            self.assertNotIn(secret, text)


SIP_CSV = """Mutual Funds Holdings Statement
Generated on 03-11-2026,,,,
Scheme Name,Invested Amount,Current Value,SIP Amount,Frequency
Parag Parikh Flexi Cap Fund,"Rs 1,20,000.00","1,41,800.50",10000,Monthly
UTI Nifty 50 Index Fund,60000,64350,"1,250",Weekly
Total,180000,206150,,
"""


class AngelSip(unittest.TestCase):
    def csv(self, text=SIP_CSV):
        tmp = tempfile.mkdtemp(prefix="ap-sip-")
        self.addCleanup(shutil.rmtree, tmp, True)
        path = os.path.join(tmp, "sips.csv")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return tmp, path

    def test_a_statement_with_title_lines_and_odd_headers_is_read(self):
        _, path = self.csv()
        sip = gp.parse_sip_csv(path)
        self.assertEqual(sip["label"], "imported, not live")
        self.assertEqual(len(sip["funds"]), 2)           # the Total row is skipped
        self.assertEqual(sip["funds"][0]["invested"], 120000.0)
        self.assertEqual(sip["funds"][0]["current_value"], 141800.5)
        self.assertEqual(sip["funds"][1]["sip_amount"], 1250.0)
        self.assertEqual(sip["totals"]["invested"], 180000.0)
        self.assertAlmostEqual(sip["totals"]["monthly_sip"], 10000 + 1250 * 52 / 12.0, places=1)

    def test_an_unreadable_statement_is_a_plain_error(self):
        _, path = self.csv("a,b\n1,2\n")
        with self.assertRaises(gp.PortfolioError):
            gp.parse_sip_csv(path)
        with self.assertRaises(gp.PortfolioError):
            gp.parse_sip_csv(path + ".missing")

    def test_import_keeps_what_a_fetch_wrote_and_a_fetch_keeps_the_import(self):
        tmp, path = self.csv()
        gp.fetch_to_file(tmp, ENV, fake_importer(), pause=no_wait)
        gp.import_sip_to_file(tmp, path)
        doc = json_file(os.path.join(tmp, "portfolio.json"))
        self.assertEqual(len(doc["holdings"]), 3)
        self.assertEqual(len(doc["sip"]["funds"]), 2)
        gp.fetch_to_file(tmp, ENV, fake_importer(), pause=no_wait)
        self.assertEqual(len(json_file(os.path.join(tmp, "portfolio.json"))["sip"]["funds"]), 2)

    def test_the_dashboard_shows_an_import_even_with_no_fetch(self):
        tmp, path = self.csv()
        gp.import_sip_to_file(tmp, path)
        st = dash.build_state(dash.Folder(tmp), MODS)
        self.assertEqual(st["portfolio"]["sip"]["label"], "imported, not live")
        self.assertEqual(st["portfolio"]["holdings"], [])

    def test_the_note_says_smartapi_has_no_sip_call(self):
        d = gp.build_document({}, {}, None, None, {})
        self.assertIn("SmartAPI", d["sip_note"])
        self.assertIn("--import-sip", d["sip_note"])


class PortfolioTab(unittest.TestCase):
    def test_demo_portfolio_is_in_the_state(self):
        st = Served(self).state()
        pf = st["portfolio"]
        self.assertGreaterEqual(len(pf["holdings"]), 5)
        self.assertIsNotNone(pf["summary"]["current_value"])
        self.assertIsNotNone(pf["summary"]["day_change"])
        self.assertTrue(any(not h["open"] for h in pf["fno"]) and any(h["open"] for h in pf["fno"]))
        self.assertIn("demo sample", pf["sip"]["label"])
        self.assertIsNotNone(pf["margin"]["clear_cash"])
        self.assertEqual(len(st["agents"]), 10)   # the wheel stays ten sectors
        self.assertTrue(any(r["agent"] == "portfolio" for r in st["log"]))
        self.assertIn(st["angel_env"], (True, False))

    def test_capital_used_against_the_limit_in_the_demo(self):
        cap = Served(self).state()["portfolio"]["capital"]
        self.assertEqual(cap["limit"], 50000.0)
        self.assertEqual(cap["positions_cost"], 75 * 38.0)
        self.assertAlmostEqual(cap["used"], cap["holdings_cost"] + cap["positions_cost"], places=2)
        self.assertFalse(cap["over"])
        self.assertAlmostEqual(cap["pct"], 100.0 * cap["used"] / 50000.0, places=1)

    def test_the_limit_comes_from_config_and_defaults_to_50000(self):
        self.assertEqual(dash.capital_limit(None), 50000.0)
        self.assertEqual(dash.capital_limit({}), 50000.0)
        self.assertEqual(dash.capital_limit({"max_total_capital_inr": "75,000"}), 75000.0)
        self.assertEqual(dash.capital_limit({"max_total_capital_inr": 0}), 50000.0)
        self.assertEqual(dash.capital_limit({"max_total_capital_inr": "x"}), 50000.0)
        s = Served(self, demo=False)
        doc = gp.fetch_document(FakeSmart("k"), ENV, pause=no_wait)
        with open(s.folder.p("portfolio.json"), "w") as fh:
            json.dump(doc, fh)
        cap = s.state()["portfolio"]["capital"]
        self.assertEqual(cap["limit"], 50000.0)
        self.assertTrue(cap["over"])    # 54,550 of holdings plus the open positions
        self.assertEqual(cap["positions_cost"], 75 * 180.0 + 75 * 100.0 + 10 * 800.0)
        with open(s.folder.config, "w") as fh:
            json.dump({"max_total_capital_inr": 200000}, fh)
        cap = s.state()["portfolio"]["capital"]
        self.assertEqual(cap["limit"], 200000.0)
        self.assertFalse(cap["over"])

    def test_no_portfolio_file_is_an_empty_state_not_an_error(self):
        st = Served(self, demo=False).state()
        self.assertIsNone(st["portfolio"])
        self.assertIn(st["angel_env"], (True, False))

    def test_odd_portfolio_files_never_crash(self):
        s = Served(self, demo=False)
        for body in ("[]", "{}", "null", "not json", '{"summary": "x", "holdings": 5}',
                     '{"holdings": [1, null, {"symbol": "A", "quantity": "x"}], "summary": {"pnl": "?"}}',
                     '{"margin": {"fno": 3}, "positions": [], "sip": {"funds": "no"}}',
                     '{"holdings": [{"symbol": "A"}], "positions": {"fno": [{"symbol": "B", "open": true, "quantity": "q", "net_price": 1}]}}'):
            with open(s.folder.p("portfolio.json"), "w") as fh:
                fh.write(body)
            self.assertEqual(s.req("GET", "/api/state")[0], 200, body)

    def test_page_has_the_tab_the_refresh_button_the_capital_dial_and_escapes_what_it_draws(self):
        _, raw, _ = Served(self).req("GET", "/")
        page = raw.decode("utf-8")
        self.assertIn('data-tab="portfolio"', page)
        self.assertIn("Refresh from Angel One", page)
        self.assertIn("Angel One portfolio", page)
        self.assertIn("read-only, no orders", page)
        self.assertIn("python3 -m pip install smartapi-python pyotp logzero websocket-client", page)
        for var in ("ANGEL_API_KEY", "ANGEL_CLIENT_CODE", "ANGEL_PIN", "ANGEL_TOTP_SECRET"):
            self.assertIn(var, page)
        self.assertIn("Capital used", page)
        self.assertNotIn("Groww", page)
        for needle in ("esc(x.symbol)", "esc(x.scheme)", "esc(e)"):   # untrusted text goes through esc()
            self.assertIn(needle, page)
        self.assertNotIn("placeOrder", page)

    def test_holding_names_are_data_only_the_page_escapes_them(self):
        s = Served(self, demo=False)
        doc = {"summary": {"invested": 100.0}, "holdings": [{"symbol": "<img src=x onerror=alert(1)>", "quantity": 1,
                                                              "invested": 100.0}]}
        with open(s.folder.p("portfolio.json"), "w") as fh:
            json.dump(doc, fh)
        st = s.state()
        self.assertEqual(st["portfolio"]["holdings"][0]["symbol"], "<img src=x onerror=alert(1)>")
        page = s.req("GET", "/")[1].decode("utf-8")
        self.assertNotIn("onerror=alert(1)", page)


class PortfolioRefresh(unittest.TestCase):
    def post(self, s, token=True, **kw):
        h = {"X-Dashboard-Token": s.app.token} if token else {}
        h.update(kw.pop("headers", {}))
        return s.req("POST", "/api/portfolio/refresh", kw.pop("body", {}), h)

    def test_without_the_variables_it_only_rereads_the_file(self):
        s = Served(self, demo=False)
        s.app.environ = {}
        s.app.portfolio_fetch = lambda d: self.fail("must not fetch without the variables")
        status, raw, _ = self.post(s)
        j = json.loads(raw.decode("utf-8"))
        self.assertEqual(status, 200)
        self.assertEqual((j["refreshed"], j["reread"]), (False, True))
        self.assertIn("ANGEL_API_KEY", j["message"])
        s.app.environ = dict((k, v) for k, v in ENV.items() if k != "ANGEL_PIN")   # three of four is still not enough
        self.assertFalse(json.loads(self.post(s)[1].decode("utf-8"))["refreshed"])

    def test_with_the_variables_it_runs_the_fetch_in_process(self):
        s = Served(self, demo=False)
        s.app.environ = dict(ENV)
        seen = []

        def fake_fetch(trader_dir):
            seen.append(trader_dir)
            return gp.fetch_to_file(trader_dir, s.app.environ, fake_importer(), pause=no_wait)
        s.app.portfolio_fetch = fake_fetch
        status, raw, _ = self.post(s)
        j = json.loads(raw.decode("utf-8"))
        self.assertEqual(status, 200)
        self.assertTrue(j["refreshed"])
        self.assertIn("Angel One", j["message"])
        self.assertEqual(seen, [s.folder.root])
        self.assertEqual(len(s.state()["portfolio"]["holdings"]), 3)

    def test_a_failed_fetch_is_a_502_without_any_secret(self):
        s = Served(self, demo=False)
        s.app.environ = dict(ENV)

        def boom(trader_dir):
            raise RuntimeError("Angel said no to PIN-4321 and TOTPSECRET-XYZ and KEY-ABC")
        s.app.portfolio_fetch = boom
        status, raw, _ = self.post(s)
        self.assertEqual(status, 502)
        for secret in ENV.values():
            self.assertNotIn(secret, raw.decode("utf-8"))

    def test_demo_has_nothing_to_refresh(self):
        s = Served(self)
        s.app.environ = dict(ENV)
        self.assertEqual(self.post(s)[0], 409)

    def test_same_guards_as_the_approve_post(self):
        s = Served(self, demo=False)
        s.app.environ = {}
        self.assertEqual(self.post(s, token=False)[0], 403)
        self.assertEqual(self.post(s, headers={"Host": "evil.example.com"})[0], 403)
        self.assertEqual(self.post(s, headers={"Origin": "http://evil.example.com"})[0], 403)
        self.assertEqual(s.req("POST", "/api/portfolio/refresh", b"{}", {"X-Dashboard-Token": s.app.token,
                                                                      "Content-Type": "text/plain"})[0], 415)
        self.assertEqual(s.req("GET", "/api/portfolio/refresh")[0], 404)
        status, _, hdrs = self.post(s)
        self.assertEqual(status, 200)
        self.assertFalse(any(k.startswith("access-control") for k in hdrs))


def json_file(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


if __name__ == "__main__":
    unittest.main()
