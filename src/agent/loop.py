"""Purpose: listener loop and per-event policy choosing tools; resumes from persisted state."""
import logging
import time
from datetime import datetime, timezone

from src import drift, runtime
from src.agent import tools
from src.agent.client import MarketClient
from src.agent.evidence import Evidence
from src.agent.state import State
from src.serving import metrics

log = logging.getLogger("agent")
TERMINAL = (401, 403, 409, 422)  # never blindly retried


def _parse(ts):
    return datetime.fromisoformat(ts.replace("Z", "+00:00")) if ts else None


class Agent:
    def __init__(self, cfg, client: MarketClient, state: State, ev: Evidence, sleep=time.sleep):
        self.cfg, self.client, self.state, self.ev, self.sleep = cfg, client, state, ev, sleep
        self.poll = cfg.poll_seconds
        self._poll_err = None
        self.status = runtime.state["agent"]

    # ---- helpers ----
    def _set(self, st, action=None, event_id=None):
        self.status.update(state=st)
        if action:
            self.status["last_action"] = action
        if event_id:
            self.status["last_event_id"] = event_id

    def _mv(self):
        m = runtime.state["manifest"]
        return m["model_version"] if m else None

    def _log(self, action, outcome, s, details, central=True):
        self.status["last_action"] = action
        self.ev.agent_event(action, outcome, self.cfg.session_id, s.get("event_id") if s else None, self._mv(), details, central)

    # ---- one poll cycle (testable) ----
    def step(self) -> str:
        r = self.client.session()
        if r.status != 200 or not r.body:
            self._set("ERROR")
            sig = f"{r.status}:{r.error}"
            if sig != self._poll_err:  # log a failure once, not once per poll (bounded log growth)
                self._poll_err = sig
                self.ev.agent_event("ERROR", "SESSION_POLL_FAILED", self.cfg.session_id, None, self._mv(),
                                    {"http_status": r.status, "error": r.error}, central=False)
                if r.status in (401, 403):
                    log.error("authentication/configuration error polling /v1/session (HTTP %s)", r.status)
            return "ERROR"
        if self._poll_err:
            self.ev.agent_event("FETCH", "SESSION_POLL_RECOVERED", self.cfg.session_id, None, self._mv(),
                                {"after": self._poll_err}, central=False)
            self._poll_err = None
        s = r.body
        self.poll = s.get("poll_seconds") or self.cfg.poll_seconds
        phase = s.get("phase")
        runtime.ensure_model(self.cfg.model_dir)
        self.resume_pending(s)
        if phase == "WAITING":
            self._set("WAITING")
            if not self.state.kv_get("warmup_done"):
                self.warmup()
        elif phase == "OPEN":
            if self.state.get_event(self.cfg.session_id, s["event_id"]) is None:
                self.process_event(s)
            else:
                self._set("OPEN_DONE")
        elif phase == "CLOSED":
            self._set("CLOSED")
        elif phase == "FINISHED":
            self._set("FINISHED")
            if not self.state.kv_get("final_settled"):
                self.settle_final()
        self.drain_outbox()
        return phase

    def run_forever(self, stop):
        while not stop.is_set():
            try:
                self.step()
            except Exception as e:  # noqa: BLE001 - the listener must keep running
                log.exception("agent step failed")
                self.ev.agent_event("ERROR", "STEP_EXCEPTION", self.cfg.session_id, None, self._mv(),
                                    {"error": f"{type(e).__name__}: {e}"[:300]}, central=False)
            stop.wait(self.poll)

    # ---- phases ----
    def warmup(self):
        r = self.client.bars(self.cfg.bars_limit)
        if r.status == 200 and r.body:
            v = tools.validate(r.body["bars"])
            self.state.upsert_bars(self._unique_clean(v, r.body["bars"]), None)
            self.state.kv_set("warmup_done", "1")
            self._log("FETCH", "WARMUP_LOADED", None, {"rows": len(r.body["bars"]), "valid": v.ok}, central=False)

    def settle_final(self):
        r = self.client.bars(self.cfg.bars_limit)
        if r.status == 200 and r.body:
            v = tools.validate(r.body["bars"])
            self.state.upsert_bars(self._unique_clean(v, r.body["bars"]), "FINISHED")
            n = self.state.settle_forecasts()
            self.state.kv_set("final_settled", "1")
            self._log("FETCH", "FINAL_SETTLED", None, {"labels_settled": n, "valid": v.ok})

    @staticmethod
    def _unique_clean(v, bars):
        dup = {d for d, c in v.errors if c == "DUPLICATE_DATE"}
        return [b for b in v.clean_rows if b["date"] not in dup]

    def process_event(self, s):
        t0 = time.perf_counter()
        sid, eid = self.cfg.session_id, s["event_id"]
        self._set("PROCESSING", "FETCH", eid)
        r = self.client.bars(self.cfg.bars_limit)
        b = r.body or {}
        if r.status != 200 or b.get("session_id") != s["session_id"] or b.get("event_id") != eid or b.get("as_of") != s["as_of"]:
            self._log("FETCH", "MISMATCH_REPOLL" if r.status == 200 else "FETCH_FAILED", s,
                      {"http_status": r.status, "session_event": eid, "bars_event": b.get("event_id")}, central=r.status == 200)
            return  # discard; next poll starts over (no decision made)
        bars = b["bars"]
        snap = self.ev.snapshot(eid, b)
        self._log("FETCH", "OK", s, {"rows": len(bars), "snapshot": snap})

        v = tools.validate(bars)
        dhash = tools.snapshot_hash(bars)
        self.state.upsert_bars(self._unique_clean(v, bars), eid)
        self.state.settle_forecasts()
        if not v.ok:
            metrics.VALIDATION_FAILURES.inc()
        self._log("VALIDATE", "OK" if v.ok else "INVALID", s, {"errors": [list(e) for e in v.errors[:20]], "n_errors": len(v.errors)})

        runtime_manifest, model = runtime.state["manifest"], runtime.state["model"]
        reason, p = None, None
        if not v.ok:
            reason = "INVALID_DATA"
            d = {"detected": False, "statistic": None, "threshold": None, "window": None}
            self._log("DRIFT_CHECK", "SKIPPED_INVALID_DATA", s, d)
        else:
            d = drift.check(bars, self.state.matured())
            self._log("DRIFT_CHECK", "DETECTED" if d["detected"] else "NO_DRIFT", s, d)
            self.status["drift_detected"] = d["detected"]
            if model is None or runtime_manifest is None or runtime_manifest["trained_through"] > s["as_of"]:
                reason = "MODEL_UNAVAILABLE"
            else:
                p = tools.predict_p(model, bars)
                if p is None:
                    reason = "INSUFFICIENT_DATA"
        status = "PREDICTED" if reason is None else "ABSTAINED"
        env = tools.build_envelope(self.cfg, s, status, p, reason, runtime_manifest if reason != "MODEL_UNAVAILABLE" else None,
                                   dhash, d["detected"])
        self._log("PREDICT" if status == "PREDICTED" else "ABSTAIN", status, s,
                  {"probability_up": p, "reason_code": env["reason_code"], "data_sha256": dhash})
        if not self.state.decide(sid, eid, s["as_of"], s["next_session"], env, p):
            return  # someone already decided this event: never decide twice
        runtime.state["latest_prediction"] = env
        self._set("SUBMITTING", "SUBMIT", eid)
        self.submit(sid, eid, env, s.get("deadline_utc"))
        metrics.LATENCY.observe(time.perf_counter() - t0)

    # ---- submission (persist-before-send, identical retries only) ----
    def submit(self, sid, eid, env, deadline_utc, retry=True) -> bool:
        deadline = _parse(deadline_utc)
        while True:
            n = self.state.bump_attempts(sid, eid)
            resp = self.client.post_prediction(env)
            self.ev.prediction_attempt(sid, eid, n, env, resp)
            if resp.status in (200, 201):
                self.state.set_status(sid, eid, "SUBMITTED", resp.body)
                self.status["last_receipt_id"] = (resp.body or {}).get("receipt_id")
                metrics.PREDICTIONS.labels(status=env["status"]).inc()
                self._log("SUBMIT", "ACCEPTED", {"event_id": eid}, {"http_status": resp.status, "attempts": n,
                                                                    "receipt_id": self.status["last_receipt_id"]})
                return True
            metrics.SUBMISSION_FAILURES.inc()
            if resp.status in TERMINAL:
                self.state.set_status(sid, eid, f"REJECTED_{resp.status}")
                self._log("ERROR", f"SUBMIT_{resp.status}", {"event_id": eid}, {"error": resp.error, "attempts": n})
                return False
            wait = resp.retry_after if resp.status == 429 and resp.retry_after else min(0.5 * n, 3.0)
            if not retry or (deadline and datetime.now(timezone.utc).timestamp() + wait >= deadline.timestamp()):
                self._log("ERROR", "SUBMIT_UNCONFIRMED", {"event_id": eid}, {"http_status": resp.status, "attempts": n})
                return False
            self.sleep(wait)

    def resume_pending(self, s):
        """After a restart (or a lost response) resend the stored identical payload; never re-decide."""
        for row in self.state.pending_events(self.cfg.session_id):
            import json
            env = json.loads(row["envelope"])
            live = s.get("phase") == "OPEN" and s.get("event_id") == row["event_id"]
            ok = self.submit(self.cfg.session_id, row["event_id"], env, s.get("deadline_utc") if live else None, retry=live)
            if not ok and not live and self.state.get_event(self.cfg.session_id, row["event_id"])["status"] == "DECIDED":
                self.state.set_status(self.cfg.session_id, row["event_id"], "EXPIRED_UNCONFIRMED")

    # ---- central evidence (after predictions; never blocks them) ----
    def drain_outbox(self, limit=25):
        for row in self.state.outbox_pending(limit):
            import json
            env = json.loads(row["envelope"])
            resp = self.client.post_evidence(env)
            self.ev.receipt_record(env, resp)
            if resp.status in (200, 201):
                self.state.outbox_mark(row["evidence_id"], "SENT", resp.body)
            elif resp.status in TERMINAL or resp.status == 413:
                self.state.outbox_mark(row["evidence_id"], f"FAILED_{resp.status}")
            else:
                return  # transient (429/503/transport): retry next cycle
