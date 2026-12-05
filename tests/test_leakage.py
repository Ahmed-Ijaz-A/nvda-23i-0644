"""Purpose: date/label leakage tests."""
import numpy as np
import pandas as pd

from src.features import FEATURES, make_features, make_labels, training_frame


def _df(n=60, seed=0):
    rng = np.random.default_rng(seed)
    c = 100 * np.exp(np.cumsum(rng.normal(0, 0.02, n)))
    return pd.DataFrame({"date": pd.bdate_range("2024-01-01", periods=n).strftime("%Y-%m-%d"),
                         "open": c, "high": c * 1.01, "low": c * 0.99, "close": c,
                         "volume": rng.integers(1_000, 2_000, n)})


def test_label_is_next_close_higher_ties_down():
    df = pd.DataFrame({"date": ["2025-03-06", "2025-03-07", "2025-03-10", "2025-03-11"], "open": 1, "high": 1, "low": 1,
                       "close": [123.0, 125.0, 121.0, 121.0], "volume": 1})
    y = make_labels(df)
    assert list(y.iloc[:3]) == [1.0, 0.0, 0.0]  # up, down, tie -> DOWN
    assert np.isnan(y.iloc[3])  # last row has no label


def test_features_at_t_ignore_future_rows():
    df = _df()
    base = make_features(df)
    alt = df.copy()
    alt.loc[40:, ["open", "high", "low", "close"]] *= 3  # perturb everything after row 39
    pert = make_features(alt)
    pd.testing.assert_frame_equal(base.iloc[:40][FEATURES], pert.iloc[:40][FEATURES])


def test_training_frame_excludes_unlabeled_last_row():
    df = _df()
    x, y = training_frame(df)
    assert df["date"].iloc[-1] not in x.index and len(x) == len(y)


def test_no_label_across_a_calendar_hole():
    df = pd.DataFrame({"date": ["2025-03-03", "2025-03-04", "2025-03-14", "2025-03-17"], "open": 1, "high": 1,
                       "low": 1, "close": [1.0, 2.0, 3.0, 4.0], "volume": 1})
    y = make_labels(df)
    assert y.iloc[0] == 1.0 and np.isnan(y.iloc[1]) and y.iloc[2] == 1.0  # Mar 4 -> Mar 14 is a hole, not a session
