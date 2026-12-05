"""Purpose: replay_score implements the published scoring rule (abstain = Brier 1, clipped 60-label baseline)."""
import importlib.util
import pathlib

import pandas as pd

spec = importlib.util.spec_from_file_location("rs", pathlib.Path(__file__).parents[1] / "scripts" / "replay_score.py")
rs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rs)


def test_score_rule():
    dates = pd.bdate_range("2020-01-01", periods=70).strftime("%Y-%m-%d").tolist()
    closes = [100 + (i % 2) for i in range(70)]  # alternating up/down -> baseline ~0.5
    bars = pd.DataFrame({"date": dates, "close": closes})
    up_day, down_day = dates[64], dates[65]  # close 100 -> 101 (UP), 101 -> 100 (DOWN)
    preds = [
        {"http_status": 201, "payload": {"event_id": "e1", "as_of": up_day, "target_date": dates[65],
                                         "status": "PREDICTED", "probability_up": 0.9}},
        {"http_status": 201, "payload": {"event_id": "e2", "as_of": down_day, "target_date": dates[66],
                                         "status": "ABSTAINED", "probability_up": None}},
    ]
    r = rs.score(preds, bars)
    assert r["events"] == 2 and r["coverage"] == 0.5 and r["accuracy"] == 1.0
    assert abs(r["model_brier"] - ((0.1 ** 2) + 1.0) / 2) < 1e-12  # abstention costs Brier 1
    assert abs(r["baseline_brier"] - 0.25) < 1e-12 and r["skill_marks_of_2"] == 0.0
