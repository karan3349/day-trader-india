#!/usr/bin/env python3
"""Sends ONE approved ticket to Angel One through the official SmartAPI SDK (trader-broker).

    python3 angel_exec.py place   --index 1 --yes-order <fingerprint>          # dry run
    python3 angel_exec.py place   --index 1 --yes-order <fingerprint> --live   # sends it
    python3 angel_exec.py protect --index 1 --yes-order <fingerprint> --live   # stop-loss + target after the fill
    python3 angel_exec.py cancel  --order-id 240115000012345 --variety STOPLOSS --live
    python3 angel_exec.py orders                                              # read only: the order book
    python3 angel_exec.py positions                                           # read only
    python3 angel_exec.py master                                              # download Angel's public instrument master

It sends nothing unless every gate holds:
  1. --yes-order is the fingerprint of the ticket at --index (copy it from ticket.py show --json
     or the approve output), so an edited order does not match;
  2. trader-risk has a PASS for that exact order from today;
  3. ticket.py approve recorded your explicit yes for it today (place), or the entry was sent and
     is recorded (protect);
  4. the config broker is angel, "paper" is false in trader/config.json AND --live is on the command line.
Anything less prints the call and says DRY RUN. SmartApi is imported only when a call is really made.

Angel One has no idempotency key on orders, so after a live place this script records the order as
"sent" in trader/state/broker.json straight away: a second place for the same ticket is refused.
A rejected order is recorded as "failed" and is not retried without a changed order, a new risk
check and a new yes. After protect the ticket is recorded as "protected", so it cannot be protected twice.

Credentials come from the environment only: ANGEL_API_KEY, ANGEL_CLIENT_CODE, ANGEL_PIN and
ANGEL_TOTP_SECRET (needs pyotp). This file never prints, stores or logs them.
"""

import argparse
import importlib.util
import json
import os
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("trader_broker_ticket", os.path.join(HERE, "ticket.py"))
ticket = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ticket)

TicketError = ticket.TicketError
MASTER_URL = "https://margincalculator.angelbroking.com/OpenAPI_File/files/OpenAPIScripMaster.json"
ENV_NAMES = ("ANGEL_API_KEY", "ANGEL_CLIENT_CODE", "ANGEL_PIN", "ANGEL_TOTP_SECRET")


class ExecError(Exception):
    pass


def load_sdk():
    try:
        import SmartApi
    except ImportError:
        raise ExecError("SmartApi is not installed. Run: pip install smartapi-python pyotp")
    return SmartApi


def connect(env=None, sdk=None):
    """A logged-in SmartConnect client from the environment. Never echoes a credential."""
    env = os.environ if env is None else env
    missing = [n for n in ENV_NAMES if not env.get(n)]
    if missing:
        raise ExecError("set %s in the environment (never in the chat)" % ", ".join(missing))
    sdk = sdk or load_sdk()
    try:
        import pyotp
    except ImportError:
        raise ExecError("the TOTP login needs pyotp: pip install pyotp")
    try:
        smart = sdk.SmartConnect(env["ANGEL_API_KEY"])
        session = smart.generateSession(env["ANGEL_CLIENT_CODE"], env["ANGEL_PIN"],
                                        pyotp.TOTP(env["ANGEL_TOTP_SECRET"]).now())
    except Exception as e:  # the SDK's own class name only; its message can echo the request
        raise ExecError("Angel One login failed: %s" % e.__class__.__name__)
    if not isinstance(session, dict) or not session.get("status"):
        msg = session.get("message") if isinstance(session, dict) else ""
        raise ExecError("Angel One login was refused: %s" % (msg or "no reason given"))
    return smart


def gates(a):
    """Check every gate for the ticket at --index. Returns (order, cfg, rec, live, state)."""
    doc = ticket.read_json(a.orders, "orders file")
    orders = doc.get("orders", doc) if isinstance(doc, dict) else doc
    order = ticket._pick(orders, a.index)
    cfg = ticket.read_json(a.config, "config", required=False) or {}
    risk = ticket.read_json(a.risk, "risk check", required=False)
    state = ticket.load_state(a.state)
    now, today = ticket._clock(a)
    fp = ticket.fingerprint(order)
    if a.yes_order != fp:
        raise ExecError("--yes-order %s does not match order %d (its fingerprint is %s). The order "
                        "changed or the wrong id was given; nothing was sent." % (a.yes_order, a.index, fp))
    if ticket.broker_of(cfg) != "angel":
        raise ExecError("the config broker is %r, not angel; place this one yourself" % ticket.broker_of(cfg))
    rv, why = ticket.risk_verdict(risk, fp, today)
    if rv is None:
        raise ExecError("no risk PASS: " + why)
    if rv.get("verdict") != "PASS":
        raise ExecError("trader-risk BLOCKED this order: " + "; ".join(rv.get("reasons", [])))
    rec = ticket.latest(state, fp, today)
    want = ("approved",) if a.step == "place" else ("sent", "placed")
    if not rec or rec.get("status") not in want:
        raise ExecError("order %d is %s, but this step needs it %s (ticket.py approve first; protect needs "
                        "the entry sent and not yet protected)"
                        % (a.index, "not recorded today" if not rec else rec.get("status"), " or ".join(want)))
    paper = bool(cfg.get("paper", True))
    if a.live and paper:
        raise ExecError('--live refused: "paper" is true in the config. Going live is your own edit; '
                        "this script never changes it.")
    return order, cfg, rec, (a.live and not paper), state


def show_call(method, kwargs, live, name=None):
    print("%s SmartConnect.%s%s with:" % ("CALLING" if live else "DRY RUN (nothing is sent):", method,
                                          (" (%s)" % name) if name else ""))
    print(json.dumps(kwargs, indent=2))
    if not live:
        print("DRY RUN: add --live (and set \"paper\": false in your config) to send it.")


def reply_ok(resp):
    """(ok, order id or message) from a placeOrderFullResponse reply."""
    if isinstance(resp, dict) and resp.get("status") and isinstance(resp.get("data"), dict) \
            and resp["data"].get("orderid"):
        return True, str(resp["data"]["orderid"])
    msg = resp.get("message") if isinstance(resp, dict) else None
    code = resp.get("errorcode") if isinstance(resp, dict) else None
    return False, "%s%s" % (msg or "no order id in the reply", (" (%s)" % code) if code else "")


def record(a, state, rec, status, **extra):
    """Append one record to the broker log: the same fields as the record it follows."""
    now, today = ticket._clock(a)
    new = {"at": ticket.ist_iso(now), "date": today, "index": a.index, "fingerprint": rec["fingerprint"],
           "symbol": rec["symbol"], "side": rec["side"], "plain": rec["plain"], "status": status}
    for k in ("qty", "kind", "max_loss", "stop", "broker_order_id"):
        if rec.get(k) is not None:
            new[k] = rec[k]
    new.update({k: v for k, v in extra.items() if v is not None})
    state.setdefault("orders", []).append(new)
    ticket.write_json(a.state, state)


def cmd_place(a, client_factory):
    order, cfg, rec, live, state = gates(a)
    kwargs = ticket.tool_input(order, cfg)
    show_call("placeOrderFullResponse", kwargs, live)
    if not live:
        return 0
    smart = client_factory()
    resp = smart.placeOrderFullResponse(dict(kwargs))
    ok, what = reply_ok(resp)
    if not ok:
        record(a, state, rec, "failed", note="Angel One rejected the order: " + what)
        raise ExecError("Angel One did not accept the order: %s. Recorded as failed; it is not retried "
                        "without a changed order, a new risk check and a new yes." % what)
    record(a, state, rec, "sent", broker_order_id=what)
    print("Angel One accepted it: order id %s." % what)
    print("Recorded as sent. Now record the fill: ticket.py result --index %d --status placed "
          "--filled-qty Q --filled-price P (the fill is in angel_exec.py orders)." % a.index)
    return 0


def filled_of(book, oid):
    """(status text, filled shares) for one order id in an orderBook reply."""
    rows = book.get("data") if isinstance(book, dict) else None
    for r in rows or []:
        if str(r.get("orderid")) == str(oid):
            status = str(r.get("orderstatus") or r.get("status") or "")
            try:
                filled = int(float(r.get("filledshares") or 0))
            except ValueError:
                filled = 0
            return status, filled
    return "not in the order book", 0


def cmd_protect(a, client_factory):
    order, cfg, rec, live, state = gates(a)
    if not ticket.is_bracket(order):
        raise ExecError("order %d is not a bracket: there is nothing to protect" % a.index)
    qty, smart = None, None
    if live:
        oid = rec.get("broker_order_id")
        if not oid:
            raise ExecError("the record has no broker order id; record it first: ticket.py result "
                            "--index %d --status placed --broker-id <orderid>" % a.index)
        smart = client_factory()
        status, filled = filled_of(smart.orderBook(), oid)
        if filled <= 0:
            raise ExecError("the entry has no filled quantity yet (status: %s); place the stop-loss and the "
                            "target after it fills" % status)
        qty = min(filled, ticket._qty(order))
    legs = ticket.leg_inputs(order, cfg, qty=qty)
    for name, kwargs in legs:
        show_call("placeOrderFullResponse", kwargs, live, name)
    if not live:
        return 0
    ids, failed = [], None
    for name, kwargs in legs:
        resp = smart.placeOrderFullResponse(dict(kwargs))
        ok, what = reply_ok(resp)
        if not ok:
            failed = "%s was not accepted: %s" % (name, what)
            break
        ids.append((name, kwargs["variety"], what))
        print("%s accepted: order id %s (variety %s)." % (name, what, kwargs["variety"]))
    if ids:
        record(a, state, rec, "protected", note="; ".join("%s %s (%s)" % i for i in ids))
    if failed:
        raise ExecError(failed + ". Check angel_exec.py orders now: the entry is filled and %s unprotected."
                        % ("is" if not ids else "is only partly"))
    print("The stop-loss and the target are SEPARATE orders. When one fills, cancel the other:")
    for name, variety, oid in ids:
        print("  angel_exec.py cancel --order-id %s --variety %s --live   (%s)" % (oid, variety, name))
    return 0


def cmd_cancel(a, client_factory):
    cfg = ticket.read_json(a.config, "config", required=False) or {}
    if ticket.broker_of(cfg) != "angel":
        raise ExecError("the config broker is %r, not angel" % ticket.broker_of(cfg))
    paper = bool(cfg.get("paper", True))
    if a.live and paper:
        raise ExecError('--live refused: "paper" is true in the config')
    live = a.live and not paper
    kwargs = {"order_id": a.order_id, "variety": a.variety}
    show_call("cancelOrder", kwargs, live)
    if not live:
        return 0
    smart = client_factory()
    print(json.dumps(smart.cancelOrder(a.order_id, a.variety), indent=2, default=str))
    return 0


def cmd_orders(a, client_factory):
    print(json.dumps(client_factory().orderBook(), indent=2, default=str))
    return 0


def cmd_positions(a, client_factory):
    print(json.dumps(client_factory().position(), indent=2, default=str))
    return 0


def cmd_master(a, client_factory):
    """Download Angel One's public instrument master (no credentials, no order)."""
    req = urllib.request.Request(a.url, headers={"User-Agent": "Mozilla/5.0 (day-trader-skill)"})
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = resp.read()
        rows = json.loads(data.decode("utf-8"))
    except Exception as e:
        raise ExecError("could not download the instrument master from %s: %s" % (a.url, e.__class__.__name__))
    if not isinstance(rows, list) or not rows:
        raise ExecError("the download is not an instrument master (an empty or non-list JSON)")
    d = os.path.dirname(a.out)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = a.out + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(data)
    os.replace(tmp, a.out)
    print("Saved %d instruments to %s. Set \"scrip_master\" in trader/config.json if you put it elsewhere."
          % (len(rows), a.out))
    return 0


def main(argv=None, env=None, sdk=None):
    ap = argparse.ArgumentParser(description="Sends one approved ticket to Angel One (dry run unless every gate holds).")
    sub = ap.add_subparsers(dest="cmd")

    def common(p):
        p.add_argument("--orders", default="trader/orders.json")
        p.add_argument("--config", default="trader/config.json")
        p.add_argument("--risk", default="trader/state/risk.json")
        p.add_argument("--state", default="trader/state/broker.json")
        p.add_argument("--now", help="pretend it is this IST time, e.g. \"2026-11-02 10:15\"")
        p.add_argument("--today", help="YYYY-MM-DD (default: today in India)")
        p.add_argument("--index", type=int, required=True)
        p.add_argument("--yes-order", required=True, help="the ticket's fingerprint (from ticket.py show --json)")
        p.add_argument("--live", action="store_true", help="really send it (also needs \"paper\": false)")

    for name, text in (("place", "send the entry (or a flatten sell)"),
                       ("protect", "place the stop-loss and the target after the entry has filled")):
        p = sub.add_parser(name, help=text)
        common(p)
        p.set_defaults(step=name)
    p = sub.add_parser("cancel", help="cancel one open order (the stop-loss or the target)")
    p.add_argument("--order-id", required=True)
    p.add_argument("--variety", required=True, choices=["NORMAL", "STOPLOSS", "AMO", "ROBO"])
    p.add_argument("--config", default="trader/config.json")
    p.add_argument("--live", action="store_true")
    sub.add_parser("orders", help="today's order book from Angel One (read only)")
    sub.add_parser("positions", help="today's positions from Angel One (read only)")
    p = sub.add_parser("master", help="download Angel One's public instrument master")
    p.add_argument("--url", default=MASTER_URL)
    p.add_argument("--out", default=ticket.MASTER_DEFAULT)
    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 1
    factory = lambda: connect(env, sdk)
    try:
        return {"place": cmd_place, "protect": cmd_protect, "cancel": cmd_cancel, "orders": cmd_orders,
                "positions": cmd_positions, "master": cmd_master}[a.cmd](a, factory)
    except (ExecError, TicketError) as e:
        print("angel_exec.py: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
