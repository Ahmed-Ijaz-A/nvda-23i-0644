"""Purpose: idempotence, duplicate/repaired bar and retry tests."""
import httpx
import pytest


class Crash(Exception):
    pass


def open_event(h):
    h.agent.step()  # WAITING warm-up
    h.adv()         # -> OPEN evt-0001


def test_repeated_polls_make_one_decision(make_harness):
    h = make_harness(n_events=3)
    open_event(h)
    for _ in range(4):
        h.agent.step()
    r = h.received()
    assert len(r["predictions"]) == 1 and r["prediction_attempts"] == 1
    assert len(h.lines("predictions.jsonl")) == 1


def test_lost_response_retry_returns_original_receipt(make_harness):
    h = make_harness(n_events=3)
    h.faults("predictions", ["accept_then_503"])  # server stores it, but the response is lost
    open_event(h)
    h.agent.step()
    attempts = h.lines("predictions.jsonl")
    assert [a["http_status"] for a in attempts] == [503, 200]
    assert attempts[0]["payload"] == attempts[1]["payload"]  # identical retry, not a new forecast
    assert len(h.received()["predictions"]) == 1
    row = h.agent.state.get_event("mock-01", "evt-0001")
    assert row["status"] == "SUBMITTED" and attempts[1]["receipt"]["receipt_id"] in row["receipt"]


def test_restart_after_decision_resends_identical_payload(make_harness):
    h = make_harness(n_events=3)
    open_event(h)

    def crash(_env):
        raise Crash

    h.agent.client.post_prediction = crash  # process dies after the decision is persisted, before the send
    with pytest.raises(Crash):
        h.agent.step()
    stored = h.agent.state.get_event("mock-01", "evt-0001")
    assert stored["status"] == "DECIDED" and h.received()["predictions"] == []
    a2 = h.new_agent()  # restart: fresh process state, same volumes
    a2.step()
    got = h.received()["predictions"]
    import json
    assert len(got) == 1 and got[0] == json.loads(stored["envelope"])
    assert a2.state.get_event("mock-01", "evt-0001")["status"] == "SUBMITTED"
    a2.step()
    assert h.received()["prediction_attempts"] == 1  # no second decision, no second send


def test_conflict_409_is_not_retried(make_harness):
    h = make_harness(n_events=3)
    open_event(h)
    s = httpx.get(h.url + "/v1/session", headers={"Authorization": "Bearer mock-token"}).json()
    other = {"schema_version": "1.0", "roll_no": "23I-0644", "session_id": "mock-01", "event_id": s["event_id"],
             "symbol": "NVDA", "as_of": s["as_of"], "target_date": s["next_session"], "status": "ABSTAINED",
             "direction": None, "probability_up": None, "model_version": None, "model_sha256": None,
             "trained_through": None, "data_sha256": None, "drift_detected": False, "reason_code": "MODEL_UNAVAILABLE"}
    assert httpx.post(h.url + "/v1/predictions", json=other, headers={"Authorization": "Bearer mock-token"}).status_code == 201
    h.agent.step()
    att = h.lines("predictions.jsonl")
    assert [a["http_status"] for a in att] == [409]  # logged once, never blindly retried
    assert h.agent.state.get_event("mock-01", "evt-0001")["status"] == "REJECTED_409"


def test_429_respects_retry_after(make_harness):
    h = make_harness(n_events=3)
    h.faults("predictions", [429])
    open_event(h)
    h.agent.step()
    assert h.sleeps and h.sleeps[0] == 1.0
    assert [a["http_status"] for a in h.lines("predictions.jsonl")] == [429, 201]


def test_event_change_between_session_and_bars_makes_no_decision(make_harness):
    h = make_harness(n_events=3, race_events=[1])
    open_event(h)
    h.agent.step()  # /bars answers with a different event id: discard and re-poll
    assert h.received()["prediction_attempts"] == 0
    assert h.agent.state.get_event("mock-01", "evt-0001") is None
    h.agent.step()
    assert len(h.received()["predictions"]) == 1


def test_duplicate_date_snapshot_abstains_and_keeps_one_bar_per_date(make_harness):
    h = make_harness(n_events=3, malform={1: "dup_date"})
    open_event(h)
    h.agent.step()
    p = h.received()["predictions"][0]
    assert p["status"] == "ABSTAINED" and p["reason_code"] == "INVALID_DATA" and p["probability_up"] is None
    dates = [b["date"] for b in h.agent.state.history()]
    assert len(dates) == len(set(dates))
