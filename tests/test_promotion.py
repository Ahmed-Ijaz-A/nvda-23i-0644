"""Purpose: promotion, rejection, fallback and reload tests."""
import json
import os

import numpy as np
import pandas as pd
import pytest

from src.training import promote, registry
from src.training.train import train_and_gate


def cand(brier, base=0.25, n=100):
    return {"brier": brier, "baseline_brier": base, "n": n}


def test_gate_passes_better_candidate_and_fails_worse():
    assert promote.gate(cand(0.24), {"brier": 0.245})[0]
    assert not promote.gate(cand(0.246), {"brier": 0.245})[0]  # worse than incumbent
    assert not promote.gate(cand(0.26), {"brier": 0.30})[0]  # worse than baseline even if better than incumbent
    ok, d = promote.gate(cand(0.26), None)
    assert ok and d["bootstrap"] and not d["checks"]["beats_baseline"]  # first model: nothing to fall back to
    assert not promote.gate(cand(0.2, n=10), None)[0]  # too little holdout
    assert not promote.gate(cand(float("nan")), None)[0]  # non-finite
    assert promote.gate(cand(0.24), None)[0]


def _fake_model(model_dir, tag):
    class M:  # picklable stand-in
        pass
    return registry.save_model(model_dir, {"tag": tag}, {"trained_through": "2020-01-01"})


def test_promote_swaps_pointer_and_keeps_previous(tmp_path):
    d = str(tmp_path)
    a, b = _fake_model(d, "a"), _fake_model(d, "b")
    promote.apply(d, a, True, {}, None)
    promote.apply(d, b, True, {}, a["model_version"])
    ptr = json.load(open(os.path.join(d, "current.json")))
    assert ptr == {"version": b["model_version"], "previous": a["model_version"]}
    assert registry.load_current(d)[1]["model_version"] == b["model_version"]  # reload serves new model


def test_rejection_keeps_incumbent(tmp_path):
    d = str(tmp_path)
    a, b = _fake_model(d, "a"), _fake_model(d, "b")
    promote.apply(d, a, True, {}, None)
    assert promote.apply(d, b, False, {"passed": False}, a["model_version"]) == "rejected"
    assert registry.load_current(d)[1]["model_version"] == a["model_version"]
    recs = [json.loads(line) for line in open(os.path.join(d, "promotions.jsonl"))]
    assert [r["outcome"] for r in recs] == ["promoted", "rejected"]


def test_corrupt_current_falls_back_to_previous(tmp_path):
    d = str(tmp_path)
    a, b = _fake_model(d, "a"), _fake_model(d, "b")
    promote.apply(d, a, True, {}, None)
    promote.apply(d, b, True, {}, a["model_version"])
    with open(os.path.join(d, b["model_version"], "model.joblib"), "ab") as f:
        f.write(b"corrupt")
    assert registry.load_current(d)[1]["model_version"] == a["model_version"]


def test_nothing_loadable_returns_none(tmp_path):
    assert registry.load_current(str(tmp_path)) is None


def _market(n, seed, drift=0.0):
    rng = np.random.default_rng(seed)
    r = rng.normal(drift, 0.02, n)
    c = 50 * np.exp(np.cumsum(r))
    return pd.DataFrame({"date": pd.bdate_range("2018-01-01", periods=n).strftime("%Y-%m-%d"),
                         "open": c, "high": c * 1.01, "low": c * 0.99, "close": c, "volume": 1_000_000})


def test_end_to_end_first_model_then_identical_retrain_rejected(tmp_path):
    d, df = str(tmp_path), _market(700, 1)
    r1 = train_and_gate(df, d)
    assert r1["manifest"]["trained_through"] == df["date"].iloc[-1]
    assert r1["manifest"]["holdout"]["start"] > df["date"].iloc[300]
    if r1["outcome"] == "promoted":
        r2 = train_and_gate(df, d)  # same data -> same artifact -> not a new model
        assert r2["outcome"] == "rejected" and r2["details"]["reason"] == "identical to incumbent"
        assert registry.load_current(d)[1]["model_version"] == r1["manifest"]["model_version"]


def test_invalid_training_data_is_refused(tmp_path):
    df = _market(700, 1)
    df.loc[10, "close"] = float("nan")
    with pytest.raises(ValueError):
        train_and_gate(df, str(tmp_path))
