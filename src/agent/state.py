"""Purpose: SQLite store for event state, pending envelopes, receipts, bar history, evidence outbox."""
import json
import os
import sqlite3
from contextlib import contextmanager

SCHEMA = """
CREATE TABLE IF NOT EXISTS events(
  session_id TEXT, event_id TEXT, as_of TEXT, target_date TEXT, status TEXT, envelope TEXT,
  receipt TEXT, attempts INTEGER DEFAULT 0, p_up REAL, y INTEGER, brier REAL,
  PRIMARY KEY(session_id, event_id));
CREATE TABLE IF NOT EXISTS bars(date TEXT PRIMARY KEY, bar TEXT, event_id TEXT);
CREATE TABLE IF NOT EXISTS outbox(
  evidence_id TEXT PRIMARY KEY, seq INTEGER, envelope TEXT, status TEXT DEFAULT 'PENDING', receipt TEXT);
CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT);
"""


class State:
    def __init__(self, state_dir: str):
        os.makedirs(state_dir, exist_ok=True)
        self.path = os.path.join(state_dir, "agent.db")
        with self.conn() as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript(SCHEMA)

    @contextmanager
    def conn(self):
        c = sqlite3.connect(self.path, timeout=30)
        c.row_factory = sqlite3.Row
        try:
            with c:
                yield c
        finally:
            c.close()

    # --- one decision per (session, event): INSERT OR IGNORE on the primary key ---
    def decide(self, session_id, event_id, as_of, target_date, envelope: dict, p_up=None) -> bool:
        with self.conn() as c:
            cur = c.execute("INSERT OR IGNORE INTO events(session_id,event_id,as_of,target_date,status,envelope,p_up)"
                            " VALUES(?,?,?,?,?,?,?)",
                            (session_id, event_id, as_of, target_date, "DECIDED", json.dumps(envelope, sort_keys=True), p_up))
            return cur.rowcount == 1

    def get_event(self, session_id, event_id):
        with self.conn() as c:
            r = c.execute("SELECT * FROM events WHERE session_id=? AND event_id=?", (session_id, event_id)).fetchone()
        return dict(r) if r else None

    def pending_events(self, session_id):
        with self.conn() as c:
            return [dict(r) for r in c.execute("SELECT * FROM events WHERE session_id=? AND status='DECIDED'", (session_id,))]

    def set_status(self, session_id, event_id, status, receipt=None):
        with self.conn() as c:
            c.execute("UPDATE events SET status=?, receipt=COALESCE(?,receipt) WHERE session_id=? AND event_id=?",
                      (status, json.dumps(receipt) if receipt else None, session_id, event_id))

    def bump_attempts(self, session_id, event_id) -> int:
        with self.conn() as c:
            c.execute("UPDATE events SET attempts=attempts+1 WHERE session_id=? AND event_id=?", (session_id, event_id))
            return c.execute("SELECT attempts FROM events WHERE session_id=? AND event_id=?", (session_id, event_id)).fetchone()[0]

    # --- valid bar history (latest snapshot is authoritative for the dates it covers) ---
    def upsert_bars(self, bars, event_id):
        with self.conn() as c:
            c.executemany("INSERT INTO bars(date,bar,event_id) VALUES(?,?,?) ON CONFLICT(date) DO UPDATE SET bar=excluded.bar,"
                          " event_id=excluded.event_id", [(b["date"], json.dumps(b, sort_keys=True), event_id) for b in bars])

    def history(self):
        with self.conn() as c:
            return [json.loads(r["bar"]) for r in c.execute("SELECT bar FROM bars ORDER BY date")]

    def settle_forecasts(self) -> int:
        """Fill y/brier only for forecasts whose target-day bar has matured (ties DOWN). Returns number settled."""
        n = 0
        with self.conn() as c:
            rows = c.execute("SELECT session_id,event_id,as_of,target_date,p_up FROM events WHERE p_up IS NOT NULL AND y IS NULL").fetchall()
            for r in rows:
                a = c.execute("SELECT bar FROM bars WHERE date=?", (r["as_of"],)).fetchone()
                t = c.execute("SELECT bar FROM bars WHERE date=?", (r["target_date"],)).fetchone()
                if a and t:
                    y = int(json.loads(t["bar"])["close"] > json.loads(a["bar"])["close"])
                    c.execute("UPDATE events SET y=?, brier=? WHERE session_id=? AND event_id=?",
                              (y, (r["p_up"] - y) ** 2, r["session_id"], r["event_id"]))
                    n += 1
        return n

    def matured(self, limit=500):
        with self.conn() as c:
            return [dict(r) for r in c.execute("SELECT as_of,p_up,y,brier FROM events WHERE y IS NOT NULL ORDER BY as_of DESC LIMIT ?", (limit,))]

    # --- central evidence outbox: exact envelope persisted before any send ---
    def next_n(self, key) -> int:
        with self.conn() as c:
            row = c.execute("SELECT v FROM kv WHERE k=?", (key,)).fetchone()
            n = int(row["v"]) + 1 if row else 1
            c.execute("INSERT OR REPLACE INTO kv(k,v) VALUES(?,?)", (key, str(n)))
            return n

    def enqueue(self, evidence_id, envelope: dict):
        with self.conn() as c:
            seq = (c.execute("SELECT COALESCE(MAX(seq),0)+1 FROM outbox").fetchone()[0])
            c.execute("INSERT OR IGNORE INTO outbox(evidence_id,seq,envelope) VALUES(?,?,?)",
                      (evidence_id, seq, json.dumps(envelope, sort_keys=True)))

    def outbox_pending(self, limit=50):
        with self.conn() as c:
            return [dict(r) for r in c.execute("SELECT * FROM outbox WHERE status='PENDING' ORDER BY seq LIMIT ?", (limit,))]

    def outbox_mark(self, evidence_id, status, receipt=None):
        with self.conn() as c:
            c.execute("UPDATE outbox SET status=?, receipt=? WHERE evidence_id=?",
                      (status, json.dumps(receipt) if receipt else None, evidence_id))

    def kv_get(self, k, default=None):
        with self.conn() as c:
            r = c.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
        return r["v"] if r else default

    def kv_set(self, k, v):
        with self.conn() as c:
            c.execute("INSERT OR REPLACE INTO kv(k,v) VALUES(?,?)", (k, str(v)))
