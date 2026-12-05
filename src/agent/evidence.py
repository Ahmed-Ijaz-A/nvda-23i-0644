"""Purpose: write predictions.jsonl / agent_events.jsonl / agent_receipts.jsonl and the central evidence outbox."""
import json
import os
from datetime import datetime, timezone


def utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Evidence:
    def __init__(self, cfg, state):
        self.cfg, self.state = cfg, state
        os.makedirs(cfg.evidence_path, exist_ok=True)
        os.makedirs(os.path.join(cfg.evidence_path, "snapshots"), exist_ok=True)

    def _append(self, name, obj):
        line = json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str)
        if self.cfg.market_api_token:
            line = line.replace(self.cfg.market_api_token, "***")  # tokens never reach disk
        with open(os.path.join(self.cfg.evidence_path, name), "a", encoding="utf-8") as f:
            f.write(line + "\n")
            f.flush()
            os.fsync(f.fileno())

    def snapshot(self, event_id, raw: dict):
        """Archive the snapshot exactly as received (never rewritten by later repairs)."""
        path = os.path.join(self.cfg.evidence_path, "snapshots", f"{self.cfg.session_id or 'offline'}__{event_id}.json")
        if not os.path.exists(path):
            with open(path, "w", encoding="utf-8") as f:
                json.dump(raw, f, sort_keys=True, ensure_ascii=False)
        return path

    def prediction_attempt(self, session_id, event_id, attempt_no, payload, resp):
        self._append("predictions.jsonl", {
            "timestamp_utc": utcnow(), "roll_no": self.cfg.roll_no, "session_id": session_id, "event_id": event_id,
            "attempt_no": attempt_no, "payload": payload, "http_status": resp.status,
            "receipt": resp.body if resp.status in (200, 201) else None, "error": resp.error})

    def agent_event(self, action, outcome, session_id, event_id, model_version, details, central=True):
        rec = {"timestamp_utc": utcnow(), "roll_no": self.cfg.roll_no, "session_id": session_id, "event_id": event_id,
               "action": action, "outcome": outcome, "model_version": model_version, "details": details}
        self._append("agent_events.jsonl", rec)
        eid = None
        if central and self.cfg.data_mode == "replay":
            n = self.state.next_n(f"ev:{event_id}:{action}")
            eid = f"{event_id or 'session'}-{action.lower()}-{n}"[:128]
            self.state.enqueue(eid, {"schema_version": "1.0", "roll_no": self.cfg.roll_no, "session_id": session_id,
                                     "event_id": event_id, "evidence_id": eid, "timestamp_utc": rec["timestamp_utc"],
                                     "action": action, "outcome": outcome, "model_version": model_version, "details": details})
        return eid

    def receipt_record(self, payload, resp, error=None):
        self._append("agent_receipts.jsonl", {"payload": payload, "http_status": resp.status,
                                              "receipt": resp.body if resp.status in (200, 201) else None,
                                              "timestamp_utc": utcnow(), "error": resp.error})
