"""SQLite store. One file per mode, so demo rows can never mix with real ones."""
import json
import os
import sqlite3
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS job_runs(job_key TEXT PRIMARY KEY, name TEXT, scheduled_for TEXT, started_at REAL,
  finished_at REAL, status TEXT, summary TEXT);
CREATE TABLE IF NOT EXISTS lease(name TEXT PRIMARY KEY, owner TEXT, expires_at REAL);
CREATE TABLE IF NOT EXISTS scan_runs(id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, job_key TEXT,
  started_at TEXT, data_as_of TEXT, status TEXT, total INTEGER, succeeded INTEGER, failed INTEGER, skipped INTEGER,
  partial INTEGER, warnings TEXT, source TEXT, data_status TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS scan_hits(id INTEGER PRIMARY KEY AUTOINCREMENT, run_id INTEGER, symbol TEXT, setup TEXT, data TEXT);
CREATE TABLE IF NOT EXISTS news_items(id INTEGER PRIMARY KEY AUTOINCREMENT, fingerprint TEXT UNIQUE, ext_id TEXT,
  headline TEXT, summary TEXT, source_name TEXT, kind TEXT, form TEXT, url TEXT, published_at TEXT, fetched_at TEXT,
  symbols TEXT, mapping_confidence TEXT, priority INTEGER, tags TEXT, data_status TEXT);
CREATE TABLE IF NOT EXISTS news_sources(item_id INTEGER, source_name TEXT, url TEXT, UNIQUE(item_id, url));
CREATE TABLE IF NOT EXISTS analyses(item_id INTEGER PRIMARY KEY, status TEXT, analysis TEXT, error TEXT, model TEXT,
  created_at TEXT);
CREATE TABLE IF NOT EXISTS news_runs(id INTEGER PRIMARY KEY AUTOINCREMENT, job_key TEXT, started_at TEXT,
  status TEXT, new_items INTEGER, sources TEXT, errors TEXT, analysed INTEGER, ai_failed INTEGER);
CREATE TABLE IF NOT EXISTS candidates(key TEXT PRIMARY KEY, symbol TEXT, state TEXT, data TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS trades(id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT, entry_price REAL, qty INTEGER,
  stop REAL, target REAL, opened_at TEXT, status TEXT DEFAULT 'open', note TEXT, source TEXT DEFAULT 'user');
CREATE TABLE IF NOT EXISTS alerts(id INTEGER PRIMARY KEY AUTOINCREMENT, dedupe_key TEXT UNIQUE, severity TEXT,
  symbol TEXT, kind TEXT, message TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS discovery(id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT, day TEXT, gate TEXT, data TEXT);
CREATE TABLE IF NOT EXISTS option_log(id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT, symbol TEXT, idea TEXT, contract TEXT,
  entry_ask REAL, entry_bid REAL, delta REAL, iv REAL, lot INTEGER, spot REAL, score INTEGER, expiry TEXT, created_at TEXT,
  status TEXT DEFAULT 'open', UNIQUE(day, symbol));
CREATE TABLE IF NOT EXISTS option_marks(log_id INTEGER, day TEXT, bid REAL, ask REAL, ltp REAL, UNIQUE(log_id, day));
CREATE TABLE IF NOT EXISTS provider_status(name TEXT PRIMARY KEY, kind TEXT, status TEXT, detail TEXT, as_of TEXT,
  updated_at TEXT);
"""


def _j(v):
    return json.dumps(v, default=str)


class Store:
    def __init__(self, path):
        self.path = path
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(path, timeout=15, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        if path != ":memory:":
            self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA busy_timeout=15000")
        self.conn.executescript(SCHEMA)

    # ------------------------------------------------------------ helpers
    def q(self, sql, args=()):
        with self._lock:
            return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    def one(self, sql, args=()):
        rows = self.q(sql, args)
        return rows[0] if rows else None

    def x(self, sql, args=()):
        with self._lock:
            cur = self.conn.execute(sql, args)
            return cur.lastrowid, cur.rowcount

    # ------------------------------------------------------------ scheduler: lease and job claims
    def acquire_lease(self, owner, ttl=90, name="scheduler"):
        """Only one scheduler process at a time. Returns True if `owner` holds the lease."""
        now = time.time()
        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                row = self.conn.execute("SELECT owner, expires_at FROM lease WHERE name=?", (name,)).fetchone()
                if row is None or row["owner"] == owner or row["expires_at"] < now:
                    self.conn.execute("INSERT OR REPLACE INTO lease(name, owner, expires_at) VALUES(?,?,?)",
                                      (name, owner, now + ttl))
                    ok = True
                else:
                    ok = False
                self.conn.execute("COMMIT")
                return ok
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

    def claim_job(self, key, name, scheduled_for, stale_after=900):
        """Atomic: the UNIQUE job_key means a slot runs once, even with two processes or a restart.
        A claim left 'running' by a crash is taken over after stale_after seconds."""
        now = time.time()
        with self._lock:
            _, n = self.x("INSERT OR IGNORE INTO job_runs(job_key, name, scheduled_for, started_at, status) "
                          "VALUES(?,?,?,?, 'running')", (key, name, scheduled_for, now))
            if n:
                return True
            _, n = self.x("UPDATE job_runs SET started_at=?, status='running' WHERE job_key=? AND status='running' "
                          "AND started_at < ?", (now, key, now - stale_after))
            return bool(n)

    def finish_job(self, key, status, summary):
        self.x("UPDATE job_runs SET status=?, finished_at=?, summary=? WHERE job_key=?",
               (status, time.time(), _j(summary), key))

    def claimed_keys(self, day_prefix=""):
        return {r["job_key"] for r in self.q("SELECT job_key FROM job_runs WHERE job_key LIKE ?", (day_prefix + "%",))}

    # ------------------------------------------------------------ provider status
    def set_provider(self, name, kind, status, detail, as_of, now_iso):
        self.x("INSERT OR REPLACE INTO provider_status(name, kind, status, detail, as_of, updated_at) VALUES(?,?,?,?,?,?)",
               (name, kind, status, detail, as_of, now_iso))

    def providers(self):
        return self.q("SELECT * FROM provider_status ORDER BY kind, name")

    # ------------------------------------------------------------ alerts
    def add_alert(self, dedupe_key, severity, symbol, kind, message, now_iso):
        _, n = self.x("INSERT OR IGNORE INTO alerts(dedupe_key, severity, symbol, kind, message, created_at) "
                      "VALUES(?,?,?,?,?,?)", (dedupe_key, severity, symbol, kind, message, now_iso))
        return bool(n)
