"""FastAPI app. Read endpoints plus a few CSRF-protected state changes. There is no route that touches a broker."""
import asyncio
import hmac
import re
import secrets
import time

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

import os

from . import aischema, config, newsflow, trades
from . import live as live_mod
from .clock import iso
from .services import App

JOBS = ("option_picks", "option_marks", "discovery", "daily_scan", "orb_scan", "news", "monitor", "candidates")
SYMBOL = re.compile(r"^[A-Z0-9&\-]{1,20}$")


def create_app(app_obj=None):
    core = app_obj or App(config.load())
    s = core.settings
    api = FastAPI(title="Day-trader decision support", docs_url=None, redoc_url=None, openapi_url=None)
    token = secrets.token_urlsafe(32)
    last_run = {}
    feed = live_mod.LiveFeed(core)

    api.add_middleware(CORSMiddleware, allow_origins=list(s.allowed_origins), allow_credentials=False,
                       allow_methods=["GET", "POST"], allow_headers=["Content-Type", "X-CSRF-Token"])

    def origin_ok(origin):
        return origin is None or origin in s.allowed_origins or origin.rstrip("/") in (
            "http://127.0.0.1:%d" % s.port, "http://localhost:%d" % s.port)

    def csrf(request: Request, x_csrf_token: str = Header(default="")):
        """State-changing routes need the per-process token (readable only by an allowed origin),
        an allowed Origin, and a JSON content type (a cross-site HTML form cannot send one)."""
        if not origin_ok(request.headers.get("origin")):
            raise HTTPException(403, "origin not allowed")
        if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
            raise HTTPException(415, "send application/json")
        if not hmac.compare_digest(x_csrf_token.encode(), token.encode()):
            raise HTTPException(403, "missing or wrong CSRF token")

    @api.get("/api/health")
    def health():
        return {"ok": True, "mode": "demo" if s.demo else "real"}

    @api.get("/api/csrf")
    def get_csrf(request: Request):
        if not origin_ok(request.headers.get("origin")):
            raise HTTPException(403, "origin not allowed")
        return {"token": token}

    @api.get("/api/dashboard")
    def dashboard():
        return core.dashboard()

    @api.get("/api/live")
    def live_now():
        return feed.snapshot()

    @api.get("/api/stream")
    async def live_stream(request: Request, limit: int = 0):
        """Server-Sent Events: one `live` event per tick (3 s while open with quotes, 30 s otherwise). limit is for tests."""
        async def gen():
            sent = 0
            while True:
                snap = await asyncio.to_thread(feed.snapshot)
                yield live_mod.sse(snap)
                sent += 1
                if limit and sent >= min(limit, 5):
                    return
                waited = 0.0
                while waited < snap["interval_s"]:
                    if await request.is_disconnected():
                        return
                    await asyncio.sleep(0.5)
                    waited += 0.5
        return StreamingResponse(gen(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @api.get("/api/chart/{symbol}")
    def chart(symbol: str):
        sym = symbol.upper().strip()
        if not SYMBOL.match(sym):
            raise HTTPException(422, "not an NSE symbol")
        return live_mod.chart_view(core, sym)

    @api.get("/api/news/{item_id}")
    def news_item(item_id: int):
        row = core.store.one("SELECT * FROM news_items WHERE id=?", (item_id,))
        if not row:
            raise HTTPException(404, "no such news item")
        return newsflow.item_view(core.store, row)

    @api.get("/api/analysis/pending")
    def analysis_pending(hours: int = 24, limit: int = 20):
        if not core.claude_mode():
            raise HTTPException(409, "not in claude_session mode (set AI_PROVIDER=claude_session and leave AI_BASE_URL empty)")
        return core.claude_pending(hours, limit)

    @api.post("/api/analysis/import", dependencies=[Depends(csrf)])
    def analysis_import(doc: dict):
        if not core.claude_mode():
            raise HTTPException(409, "not in claude_session mode")
        if not isinstance(doc, dict) or set(doc) - {"item_id", "analysis", "replace"} or not isinstance(doc.get("item_id"), int):
            raise HTTPException(422, "send {item_id: int, analysis: {...}, replace: bool optional}")
        try:
            core.claude_import(doc["item_id"], doc.get("analysis"), bool(doc.get("replace")))
        except LookupError as e:
            raise HTTPException(404, str(e))
        except aischema.SchemaError as e:
            raise HTTPException(422, "analysis rejected: %s" % e)
        except ValueError as e:
            raise HTTPException(409, str(e))
        return {"ok": True, "item_id": doc["item_id"], "note": "Saved after the strict schema check. It is an interpretation, not advice."}

    @api.get("/api/trades")
    def list_trades():
        return trades.monitor(core.store, core.market, s, core.now())

    @api.post("/api/trades", dependencies=[Depends(csrf)])
    def add_trade(doc: dict):
        try:
            t = trades.validate_trade(doc)
        except ValueError as e:
            raise HTTPException(422, str(e))
        tid, _ = core.store.x("INSERT INTO trades(symbol, entry_price, qty, stop, target, opened_at, note, source) "
                              "VALUES(?,?,?,?,?,?,?, 'user')",
                              (t["symbol"], t["entry_price"], t["qty"], t["stop"], t["target"],
                               t["opened_at"] or iso(core.now()), t["note"]))
        return {"id": tid, "note": "Recorded as entered by you. It is not a broker fill and nothing was sent to a broker."}

    @api.post("/api/trades/{trade_id}/close", dependencies=[Depends(csrf)])
    def close_trade(trade_id: int):
        _, n = core.store.x("UPDATE trades SET status='closed' WHERE id=? AND status='open'", (trade_id,))
        if not n:
            raise HTTPException(404, "no open trade with that id")
        return {"closed": trade_id, "note": "Marked closed in this app only; no broker order was sent."}

    @api.post("/api/refresh/{job}", dependencies=[Depends(csrf)])
    def refresh(job: str):
        if job not in JOBS:
            raise HTTPException(404, "unknown job")
        wait = 10 - (time.time() - last_run.get(job, 0))
        if wait > 0:
            raise HTTPException(429, "refreshed a moment ago; wait %d s (providers are rate limited)" % (wait + 1),
                                headers={"Retry-After": str(int(wait) + 1)})
        last_run[job] = time.time()
        return core.run_manual(job)

    dist = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "frontend", "dist")
    if os.path.isdir(dist):
        api.mount("/assets", StaticFiles(directory=os.path.join(dist, "assets")), name="assets")

        @api.get("/{path:path}")
        def spa(path: str):
            if path.startswith("api/") or path == "api":
                raise HTTPException(404, "no such endpoint")
            f = os.path.join(dist, path)
            return FileResponse(f if path and os.path.isfile(f) and os.path.commonpath([dist, os.path.abspath(f)]) == dist
                                else os.path.join(dist, "index.html"))
    api.state.core = core
    return api


def build():
    return create_app()
