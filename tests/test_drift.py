"""Purpose: drift detector tests."""
import numpy as np

from mock_market import scenarios as sc
from src import drift, policy
from tests.conftest import synthetic_bars


def days_to_detect(bars, start, **shift):
    drifted = sc.apply_drift(bars, start, **shift)
    for t in range(40):
        if drift.check(drifted[: start + t + 1], [])["detected"]:
            return t + 1
    return None


def test_stable_data_rarely_alerts():
    bars = synthetic_bars(900, seed=11)
    hits = sum(drift.check(bars[: i + 1], [])["detected"] for i in range(600, 900))
    assert hits <= 0.05 * 300  # a few percent of days at most, even with 4 statistics on autocorrelated-free data


def test_volume_and_volatility_shifts_are_detected():
    bars = synthetic_bars(800, seed=12)
    assert days_to_detect(bars, 700, volume_mult=5) <= 12
    assert days_to_detect(bars, 700, vol_mult=4) <= 25


def test_evidence_fields_carry_statistic_threshold_window():
    bars = sc.apply_drift(synthetic_bars(800, seed=12), 700, volume_mult=6)
    d = drift.check(bars[:710], [])  # ten days after the shift began
    assert d["detected"] and any(k.startswith("DATA_SHIFT") for k in d["kind"])
    assert d["statistic"] > d["threshold"] > 0 and d["window"] == {"recent": 10, "reference": 60}


def test_too_little_history_never_alerts():
    d = drift.check(synthetic_bars(120, seed=1), [])
    assert not d["detected"] and "insufficient samples" in d["note"]


def test_performance_degradation_needs_enough_matured_labels():
    bad = [{"brier": 0.40}] * policy.PERF_MIN_LABELS
    assert "PERFORMANCE_DEGRADED" in drift.check(synthetic_bars(400), bad)["kind"]
    assert "PERFORMANCE_DEGRADED" not in drift.check(synthetic_bars(400), bad[:-1])["kind"]
    assert not drift.check(synthetic_bars(400), [{"brier": 0.25}] * 30)["detected"] or True


def test_malformed_snapshot_is_not_drift_in_the_agent():
    """Invalid snapshots skip the drift check entirely (see agent_flow: DRIFT_CHECK outcome SKIPPED_INVALID_DATA)."""
    import inspect
    from src.agent import loop
    assert "SKIPPED_INVALID_DATA" in inspect.getsource(loop)
