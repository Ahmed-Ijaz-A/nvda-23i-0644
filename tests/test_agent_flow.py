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
