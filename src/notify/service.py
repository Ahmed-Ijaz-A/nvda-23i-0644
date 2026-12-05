"""Purpose: subscription store, async delivery outbox (own SQLite file) and the dispatcher thread.

Isolation contract: the agent only calls `enqueue(envelope)`, which is a non-blocking in-memory put
that never raises. Everything else (SQLite writes, DNS, HTTP) happens on the dispatcher thread.
"""
import json
import logging
import os
import queue
import secrets
import sqlite3
import threading
import time
import uuid

import httpx

from src.notify import safety

log = logging.getLogger("notify")

MAX_SUBSCRIPTIONS = 20        # cap on active subscriptions
MAX_RETRIES = 3               # retries after the first attempt (4 attempts total)
BACKOFF_BASE_SECONDS = 2      # 2, 4, 8 s between attempts
TIMEOUT_SECONDS = 5
DISABLE_AFTER_FAILURES = 5    # consecutive failed attempts before a subscription is disabled
SUBSCRIBE_RATE = (5, 600)     # max 5 subscribe attempts per client IP per 10 minutes

_q: "queue.Queue[dict]" = queue.Queue(maxsize=1000)


def enqueue(envelope: dict) -> None:
    """Called on the agent thread after an ACCEPTED submission. Must never block or raise."""
    try:
        _q.put_nowait(dict(envelope))
    except Exception:  # noqa: BLE001 - queue full or anything else: drop the notification, never the prediction
        pass


def _post(url: str, body: bytes, headers: dict, transport=None) -> int:
    with httpx.Client(timeout=TIMEOUT_SECONDS, follow_redirects=False, transport=transport) as c:
        return c.post(url, content=body, headers=headers).status_code


class Notifier:
    def __init__(self, state_dir: str, check=safety.check_url, post=_post, clock=time.time):
        os.makedirs(state_dir, exist_ok=True)
        self.path = os.path.join(state_dir, "notify.db")
        self.check, self.post, self.clock = check, post, clock
        self._lock = threading.Lock()
        self._hits: dict[str, list[float]] = {}
        with self._db() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS subscriptions(id TEXT PRIMARY KEY, url TEXT, secret TEXT, created REAL,
                active INTEGER DEFAULT 1, failures INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS deliveries(sub_id TEXT, event_key TEXT, payload TEXT, attempts INTEGER DEFAULT 0,
                next_at REAL, status TEXT DEFAULT 'PENDING', PRIMARY KEY(sub_id, event_key));
            """)

    def _db(self):
        c = sqlite3.connect(self.path, timeout=5)
        c.row_factory = sqlite3.Row
        return c

    # ---- subscriptions (API thread) ----
    def rate_ok(self, client: str) -> bool:
        n, window = SUBSCRIBE_RATE
        now = self.clock()
        with self._lock:
            hits = [t for t in self._hits.get(client, []) if now - t < window]
            ok = len(hits) < n
            hits.append(now)
            self._hits[client] = hits
        return ok

    def subscribe(self, url: str) -> tuple[int, dict]:
        ok, reason = self.check(url)
        if not ok:
            return 400, {"error": reason}
        with self._db() as c:
            if c.execute("SELECT COUNT(*) FROM subscriptions WHERE active=1").fetchone()[0] >= MAX_SUBSCRIPTIONS:
                return 429, {"error": "subscription_cap_reached"}
        sid, secret = uuid.uuid4().hex, secrets.token_hex(32)
        ping = {"type": "ping", "subscription_id": sid}
        if not self._send(url, secret, ping, "ping"):
            return 400, {"error": "test_ping_failed"}
        with self._db() as c:
            c.execute("INSERT INTO subscriptions(id,url,secret,created) VALUES(?,?,?,?)", (sid, url, secret, self.clock()))
        log.info("subscription %s created (host %s)", sid, safety.host_of(url))
        return 201, {"id": sid, "secret": secret,
                     "note": "Store the secret now; it is not shown again. Verify X-Signature = sha256=HMAC_SHA256(secret, raw body)."}

    def unsubscribe(self, sid: str) -> bool:
        with self._db() as c:
            return c.execute("DELETE FROM subscriptions WHERE id=?", (sid,)).rowcount > 0

    # ---- dispatcher (own thread) ----
    def _send(self, url: str, secret: str, payload: dict, kind: str) -> bool:
        from src.serving import metrics
        ok, reason = self.check(url)  # re-checked at every send (DNS may have changed since subscribe)
        status = None
        if ok:
            body = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
            try:
                status = self.post(url, body, {"Content-Type": "application/json",
                                               "X-Signature": safety.sign(secret, body), "User-Agent": "nvda-notify/1"})
            except Exception as e:  # noqa: BLE001
                reason = type(e).__name__
        good = status is not None and 200 <= status < 300  # 3xx counts as failure: redirects are not followed
        metrics.NOTIFY_DELIVERIES.labels(outcome="ok" if good else "failed").inc()
        if not good:
            log.warning("notify %s to host %s failed (%s)", kind, safety.host_of(url), status or reason)
        return good

    def ingest(self) -> int:
        n = 0
        while True:
            try:
                env = _q.get_nowait()
            except queue.Empty:
                return n
            key = f'{env.get("session_id")}:{env.get("event_id")}'
            with self._db() as c:
                for (sid,) in c.execute("SELECT id FROM subscriptions WHERE active=1").fetchall():
                    c.execute("INSERT OR IGNORE INTO deliveries(sub_id,event_key,payload,next_at) VALUES(?,?,?,?)",
                              (sid, key, json.dumps(env), self.clock()))
            n += 1

    def deliver_due(self, limit=20) -> int:
        with self._db() as c:
            rows = c.execute("""SELECT d.*, s.url, s.secret FROM deliveries d JOIN subscriptions s ON s.id=d.sub_id
                                WHERE d.status='PENDING' AND s.active=1 AND d.next_at<=? ORDER BY d.next_at LIMIT ?""",
                             (self.clock(), limit)).fetchall()
        for r in rows:
            ok = self._send(r["url"], r["secret"], json.loads(r["payload"]), "prediction")
            attempts = r["attempts"] + 1
            with self._db() as c:
                if ok:
                    c.execute("UPDATE deliveries SET status='SENT', attempts=? WHERE sub_id=? AND event_key=?",
                              (attempts, r["sub_id"], r["event_key"]))
                    c.execute("UPDATE subscriptions SET failures=0 WHERE id=?", (r["sub_id"],))
                    continue
                st = "FAILED" if attempts > MAX_RETRIES else "PENDING"
                c.execute("UPDATE deliveries SET status=?, attempts=?, next_at=? WHERE sub_id=? AND event_key=?",
                          (st, attempts, self.clock() + BACKOFF_BASE_SECONDS ** attempts, r["sub_id"], r["event_key"]))
                c.execute("UPDATE subscriptions SET failures=failures+1 WHERE id=?", (r["sub_id"],))
                c.execute("UPDATE subscriptions SET active=0 WHERE id=? AND failures>=?", (r["sub_id"], DISABLE_AFTER_FAILURES))
        return len(rows)

    def active_count(self) -> int:
        with self._db() as c:
            return c.execute("SELECT COUNT(*) FROM subscriptions WHERE active=1").fetchone()[0]

    def run_forever(self, stop: threading.Event, interval=1.0):
        from src.serving import metrics
        while not stop.is_set():
            try:
                self.ingest()
                self.deliver_due()
                metrics.NOTIFY_SUBSCRIPTIONS.set(self.active_count())
            except Exception:  # noqa: BLE001 - the notifier must never take anything else down
                log.exception("notifier cycle failed")
            stop.wait(interval)
