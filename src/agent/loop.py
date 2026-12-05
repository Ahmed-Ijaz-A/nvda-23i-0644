"""Purpose: listener loop and per-event policy choosing tools; resumes from persisted state."""
import csv
import json
import logging
import os
import subprocess
import sys
import time
from datetime import datetime, timezone

import pandas as pd

from src.notify import service as notify
from src import drift, policy, runtime
from src.agent import tools
from src.agent.client import MarketClient
from src.agent.evidence import Evidence
from src.agent.state import State
from src.features import training_frame
from src.serving import metrics
from src.training import registry

log = logging.getLogger("agent")
TERMINAL = (401, 403, 409, 422)  # never blindly retried


def _parse(ts):
    return datetime.fromisoformat(ts.replace("Z", "+00:00")) if ts else None


class Agent:
    def __init__(self, cfg, client: MarketClient, state: State, ev: Evidence, sleep=time.sleep):
        self.cfg, self.client, self.state, self.ev, self.sleep = cfg, client, state, ev, sleep
        self.poll = cfg.poll_seconds
        self._poll_err = None
        self.training = None  # Popen of the retrain subprocess (polling continues while it runs)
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
        return self.ev.agent_event(action, outcome, self.cfg.session_id, s.get("event_id") if s else None, self._mv(), details, central)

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
        self.poll_training(s)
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
        metrics.EVENTS.inc()
        metrics.LAST_EVENT_TS.set(time.time())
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
            trigger = self._log("DRIFT_CHECK", "DETECTED" if d["detected"] else "NO_DRIFT", s, d)
            self.status["drift_detected"] = d["detected"]
            self._drift_metrics(d)
            self.on_drift(s, d, trigger)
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
                notify.enqueue(env)  # non-blocking, never raises; delivery happens on the notifier thread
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

    # ---- drift -> automatic retraining (subprocess; polling never stops) ----
    def _drift_metrics(self, d):
        metrics.DRIFT.set(1 if d["detected"] else 0)
        if d.get("statistic") is not None:
            metrics.DRIFT_STATISTIC.set(d["statistic"])
            metrics.DRIFT_RATIO.set(d["statistic"] / d["threshold"])
        perf = d.get("performance") or {}
        if perf.get("mean_brier") is not None:
            metrics.ROLLING_BRIER.set(perf["mean_brier"])
        metrics.LABELS_MATURED.set(len(self.state.matured(10_000)))

    def on_drift(self, s, d, trigger_eid):
        n_ev = self.state.next_n("event_n")
        prev = self.state.kv_get("drift_prev") == "1"
        self.state.kv_set("drift_prev", "1" if d["detected"] else "0")
        open_req = self.state.kv_get("retrain")
        last = int(self.state.kv_get("last_req_n", "-1000"))
        if d["detected"] and not open_req and (not prev or n_ev - last >= policy.RETRAIN_COOLDOWN_EVENTS):
            self.request_retrain(s, d, trigger_eid, n_ev)  # every new actionable alert starts retraining
        elif open_req:
            self.advance_retrain(s)

    def _history_df(self):
        return pd.DataFrame(self.state.history())

    def sufficiency(self):
        df = self._history_df()
        if len(df) < 40:
            return {"labels_total": 0, "new_labels": 0, "ok": False, **self._need()}
        x, _ = training_frame(df)
        tt = (runtime.state["manifest"] or {}).get("trained_through", "")
        new = int(sum(1 for d in x.index if d > tt)) if tt else len(x)
        return {"labels_total": int(len(x)), "new_labels": new, **self._need(),
                "ok": len(x) >= policy.MIN_LABELS_TOTAL and new >= policy.MIN_NEW_LABELS}

    @staticmethod
    def _need():
        return {"min_labels_total": policy.MIN_LABELS_TOTAL, "min_new_labels": policy.MIN_NEW_LABELS}

    def _data_version(self):
        h = self.state.history()
        x, _ = training_frame(pd.DataFrame(h)) if len(h) >= 40 else (pd.DataFrame(), None)
        return {"data_sha256": tools.snapshot_hash(h), "n_bars": len(h), "last_bar": h[-1]["date"] if h else None,
                "label_cutoff": str(x.index[-1]) if len(x) else None}

    def request_retrain(self, s, d, trigger_eid, n_ev):
        suff = self.sufficiency()
        req = {"id": f"rt-{n_ev}", "trigger_evidence_id": trigger_eid, "requested_event": s["event_id"], "kinds": d["kind"]}
        self.state.kv_set("last_req_n", n_ev)
        self._log("RETRAIN_REQUESTED", "REQUESTED" if suff["ok"] else "BLOCKED_INSUFFICIENT_LABELS", s,
                  {**req, "trigger": d["kind"], "data_version": self._data_version(), "sufficiency": suff})
        self.state.kv_set("retrain", json.dumps(req))
        metrics.RETRAIN_BLOCKED.set(0 if suff["ok"] else 1)
        if suff["ok"]:
            self.start_training(req, s)

    def advance_retrain(self, s):
        """Blocked request: once enough labels have matured, resume automatically. No-op while a run is in flight."""
        if self.training is not None:
            return
        req = json.loads(self.state.kv_get("retrain"))
        suff = self.sufficiency()
        if suff["ok"]:
            self._log("RETRAIN_REQUESTED", "RESUMED_SUFFICIENT_LABELS", s, {**req, "data_version": self._data_version(), "sufficiency": suff})
            self.start_training(req, s)

    def start_training(self, req, s):
        d = os.path.join(self.cfg.state_path, "retrain")
        os.makedirs(d, exist_ok=True)
        csv_path, res_path = os.path.join(d, f"{req['id']}.csv"), os.path.join(d, f"{req['id']}.json")
        hist = self.state.history()
        with open(csv_path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["date", "open", "high", "low", "close", "volume"])
            for b in hist:
                w.writerow([b["date"], repr(b["open"]), repr(b["high"]), repr(b["low"]), repr(b["close"]), b["volume"]])
        if os.path.exists(res_path):
            os.remove(res_path)
        env = {**os.environ, "ROLL_NO": self.cfg.roll_no, "DATA_MODE": "offline", "DATASET_PATH": csv_path, "TRAIN_RESULT_PATH": res_path,
               "DVC_REV": f"replay:{req['requested_event']}", "MODEL_DIR": self.cfg.model_dir}
        log_f = open(os.path.join(d, f"{req['id']}.log"), "w")
        self.training = subprocess.Popen([sys.executable, "-m", "src.training.train"], env=env, stdout=log_f, stderr=subprocess.STDOUT)
        self.state.kv_set("retrain", json.dumps({**req, "status": "RUNNING", "result": res_path}))
        metrics.RETRAIN_IN_PROGRESS.set(1)
        metrics.RETRAIN_BLOCKED.set(0)
        self._set("RETRAINING", "TRAIN")
        self._log("TRAIN", "STARTED", s, {**req, "data_version": self._data_version(), "rows": len(hist), "dataset": csv_path})

    def poll_training(self, s):
        raw = self.state.kv_get("retrain")
        if self.training is None:
            if raw and json.loads(raw).get("status") == "RUNNING":  # process died with the old agent: run it again
                self.state.kv_set("retrain", json.dumps({k: v for k, v in json.loads(raw).items() if k not in ("status", "result")}))
            return
        if self.training.poll() is None:
            return
        rc, self.training = self.training.returncode, None
        req = json.loads(self.state.kv_get("retrain"))
        s = {"event_id": req["requested_event"]}  # evidence belongs to the event that triggered the retrain
        metrics.RETRAIN_IN_PROGRESS.set(0)
        try:
            with open(req["result"], encoding="utf-8") as f:
                res = json.load(f)
        except (OSError, ValueError):
            res = None
        self.state.kv_set("retrain", "")
        self.state.kv_set("last_req_n", self.state.kv_get("event_n", "0"))
        if rc != 0 or res is None:
            metrics.RETRAINS.labels(outcome="failed").inc()
            self._log("TRAIN", "FAILED", s, {**req, "returncode": rc, "log": req["result"].replace(".json", ".log")})
            return
        m, det = res["manifest"], res["details"]
        runtime.ensure_model(self.cfg.model_dir)  # pick up a promotion immediately
        now_serving = runtime.state["manifest"]
        art = {"model_version": m["model_version"], "model_sha256": m["model_sha256"], "trained_through": m["trained_through"],
               "data_sha256": m["data_sha256"], "mlflow_run_id": res.get("mlflow_run_id")}
        self._log("TRAIN", "COMPLETED", s, {**req, **art})
        self._log("QUALITY_CHECK", "PASSED" if det["passed"] else "FAILED", s,
                  {"candidate": det.get("candidate"), "incumbent": det.get("incumbent"), "checks": det.get("checks"),
                   "criteria": det.get("criteria"), "reason": det.get("reason"), "trigger_evidence_id": req["trigger_evidence_id"]})
        if res["outcome"] == "promoted":
            metrics.RETRAINS.labels(outcome="promoted").inc()
            self._log("PROMOTE", "PROMOTED", s, {"old_version": res["incumbent"], "new_version": m["model_version"],
                                                  "new_sha256": m["model_sha256"], "data_version": m["data_sha256"],
                                                  "serving_version_after": now_serving["model_version"],
                                                  "serving_sha256_after": now_serving["model_sha256"],
                                                  "new_model_is_serving": now_serving["model_version"] == m["model_version"]})
        else:
            metrics.RETRAINS.labels(outcome="rejected").inc()
            self._log("REJECT", "REJECTED", s, {"candidate": m["model_version"], "candidate_sha256": m["model_sha256"],
                                                 "incumbent_still_serving": now_serving["model_version"] if now_serving else None,
                                                 "reason": det.get("reason") or [k for k, v in (det.get("checks") or {}).items() if not v]})
        self._set("IDLE")
