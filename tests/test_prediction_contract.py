"""Purpose: prediction envelope and hash contract tests."""
import json
import re
from types import SimpleNamespace

import pytest

from src.agent import tools
from mock_market import server as mock

CFG = SimpleNamespace(roll_no="22I-0123")
SESSION = {"session_id": "demo-01", "event_id": "evt-0007", "as_of": "2025-03-06", "next_session": "2025-03-07"}
MANIFEST = {"model_version": "nvda-v2", "model_sha256": "0123456789abcdef" * 4, "trained_through": "2025-03-05"}
SPEC_KEYS = {"schema_version", "roll_no", "session_id", "event_id", "symbol", "as_of", "target_date", "status",
             "direction", "probability_up", "model_version", "model_sha256", "trained_through", "data_sha256",
             "drift_detected", "reason_code"}


def env(status="PREDICTED", p=0.63, reason=None, manifest=MANIFEST, h="ab" * 32, drift=False):
    return tools.build_envelope(CFG, SESSION, status, p, reason, manifest, h, drift)


def test_predicted_envelope_matches_spec_example():
    e = env()
    assert set(e) == SPEC_KEYS and e["schema_version"] == "1.0" and e["symbol"] == "NVDA"
    assert e["direction"] == "UP" and e["probability_up"] == 0.63 and e["reason_code"] == "OK"
    assert e["target_date"] == "2025-03-07" and e["trained_through"] <= e["as_of"]
    mock.check_prediction(json.loads(json.dumps(e)))  # the mock validates the same contract


@pytest.mark.parametrize("p,d", [(0.63, "UP"), (0.5, "DOWN"), (0.3, "DOWN"), (0.5000001, "UP")])
def test_direction_rule(p, d):
    assert env(p=p)["direction"] == d


@pytest.mark.parametrize("reason", ["INVALID_DATA", "INSUFFICIENT_DATA", "MODEL_UNAVAILABLE", "DRIFT_UNSAFE"])
def test_abstention_shape(reason):
    e = env("ABSTAINED", None, reason, manifest=None if reason == "MODEL_UNAVAILABLE" else MANIFEST)
    assert e["direction"] is None and e["probability_up"] is None and e["reason_code"] == reason
    assert isinstance(e["drift_detected"], bool)
    mock.check_prediction(json.loads(json.dumps(e)))


def test_hashes_are_lowercase_sha256_hex():
    e = env()
    assert re.fullmatch(r"[0-9a-f]{64}", e["model_sha256"]) and re.fullmatch(r"[0-9a-f]{64}", e["data_sha256"])


def test_mock_rejects_contract_violations():
    good = json.loads(json.dumps(env()))
    for bad in ({"probability_up": 1.2}, {"probability_up": float("nan")}, {"direction": "DOWN"},
                {"data_sha256": "ABC"}, {"drift_detected": "no"}, {"trained_through": "2030-01-01"}):
        with pytest.raises(mock.ApiError):
            mock.check_prediction({**good, **bad})


def test_unserializable_snapshot_hash_is_none():
    assert tools.snapshot_hash([{"date": "2025-01-01", "close": float("nan")}]) is None
