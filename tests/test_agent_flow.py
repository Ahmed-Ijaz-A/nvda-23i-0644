"""Purpose: end-to-end agent run against mock_market."""
import hashlib
import json

from src.data.loader import canonical_json


def run_session(h, n):
    h.agent.step()
    for _ in range(n):
        h.adv()
        h.agent.step()
        h.adv()
        h.agent.step()
    h.adv()  # FINISHED
    for _ in range(3):
        h.agent.step()


def test_full_session_with_malformed_event(make_harness):
    h = make_harness(n_events=4, malform={2: "null_close"})
    run_session(h, 4)
    r = h.received()
    by = {p["event_id"]: p for p in r["predictions"]}
    assert sorted(by) == [f"evt-000{i}" for i in range(1, 5)]
    assert by["evt-0002"]["status"] == "ABSTAINED" and by["evt-0002"]["reason_code"] == "INVALID_DATA"
    for e in ("evt-0001", "evt-0003", "evt-0004"):
        assert by[e]["status"] == "PREDICTED" and 0 <= by[e]["probability_up"] <= 1
        assert by[e]["model_sha256"] and by[e]["trained_through"] <= by[e]["as_of"]

    # central evidence: a DRIFT_CHECK for every processed event, validation failure recorded, outbox drained
    ev = r["evidence"]
    assert {e["event_id"] for e in ev if e["action"] == "DRIFT_CHECK"} == set(by)
    assert any(e["action"] == "VALIDATE" and e["outcome"] == "INVALID" for e in ev)
    assert h.agent.state.outbox_pending() == []
    assert len({e["evidence_id"] for e in ev}) == len(ev)

    # local traces
    actions = {a["action"] for a in h.lines("agent_events.jsonl")}
    assert {"FETCH", "VALIDATE", "DRIFT_CHECK", "PREDICT", "ABSTAIN", "SUBMIT"} <= actions
    assert len(h.lines("agent_receipts.jsonl")) == len(ev)

    # data_sha256 equals the canonical hash of the snapshot as archived on disk (received, not repaired)
    snap = json.load(open(h.tmp / "evidence" / "snapshots" / "mock-01__evt-0001.json", encoding="utf-8"))
    assert by["evt-0001"]["data_sha256"] == hashlib.sha256(canonical_json(snap["bars"]).encode()).hexdigest()

    # labels mature only after the target bar is visible; final bar settles the last forecast
    assert len(h.agent.state.matured()) == 3  # evt-0002 abstained (no probability), others settled
    assert "mock-token" not in "".join(p.read_text(encoding="utf-8") for p in (h.tmp / "evidence").glob("*.jsonl"))


def test_offline_config_never_needs_credentials():
    from src.config import load_config
    assert load_config({"ROLL_NO": "23I-0644", "DATA_MODE": "offline"}).market_api_url == ""
    import pytest
    with pytest.raises(ValueError):
        load_config({"ROLL_NO": "23I-0644", "DATA_MODE": "replay"})


def test_api_outage_is_logged_once_not_per_poll(make_harness):
    h = make_harness(n_events=2)
    h.faults("session", [503] * 5)
    for _ in range(5):
        assert h.agent.step() == "ERROR"
    errs = [a for a in h.lines("agent_events.jsonl") if a["outcome"] == "SESSION_POLL_FAILED"]
    assert len(errs) == 1
    h.agent.step()  # recovered
    assert any(a["outcome"] == "SESSION_POLL_RECOVERED" for a in h.lines("agent_events.jsonl"))


def test_drift_triggers_blocked_then_resumed_retrain_while_polling_continues(mock_url, bars, model_dir, tmp_path):
    import shutil
    import time

    from mock_market import server as mock
    from tests.conftest import Harness
    mdir = str(tmp_path / "models")
    shutil.copytree(model_dir, mdir)  # this test promotes/rejects: keep the shared fixture untouched
    mock.build(real=bars, warmup=700, n_events=28, deadline_seconds=60, drift={"from_event": 4, "volume_mult": 8})
    h = Harness(mock_url, bars, mdir, tmp_path)
    run_session(h, 28)
    for _ in range(200):  # let the retrain subprocess finish (the loop keeps polling meanwhile)
        h.agent.step()
        if h.agent.training is None and not h.agent.state.kv_get("retrain"):
            break
        time.sleep(0.5)
    for _ in range(3):
        h.agent.step()
    r = h.received()
    ev = r["evidence"]
    by = lambda a, o=None: [e for e in ev if e["action"] == a and (o is None or e["outcome"] == o)]
    assert by("DRIFT_CHECK", "DETECTED")
    blocked, resumed = by("RETRAIN_REQUESTED", "BLOCKED_INSUFFICIENT_LABELS"), by("RETRAIN_REQUESTED", "RESUMED_SUFFICIENT_LABELS")
    assert blocked and resumed and resumed[0]["timestamp_utc"] >= blocked[0]["timestamp_utc"]
    trigger_ids = {e["evidence_id"] for e in by("DRIFT_CHECK", "DETECTED")}
    assert blocked[0]["details"]["trigger_evidence_id"] in trigger_ids  # request cites the alert that caused it
    assert blocked[0]["details"]["sufficiency"]["new_labels"] < blocked[0]["details"]["sufficiency"]["min_new_labels"]
    assert by("TRAIN", "STARTED") and by("TRAIN", "COMPLETED") and by("QUALITY_CHECK")
    assert by("PROMOTE") or by("REJECT")  # one real, gated outcome
    outcome = (by("PROMOTE") or by("REJECT"))[0]
    if by("PROMOTE"):
        assert outcome["details"]["new_model_is_serving"] is True
    else:
        assert outcome["details"]["incumbent_still_serving"]
    # polling and predicting never stopped: one prediction per event, all 28
    assert len(r["predictions"]) == 28 and all(p["status"] == "PREDICTED" for p in r["predictions"])
    assert any(p["drift_detected"] for p in r["predictions"])
