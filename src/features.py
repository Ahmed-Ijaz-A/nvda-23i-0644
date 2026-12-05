"""Purpose: past-only, scale-free features and the next-day label (UP=1, ties DOWN=0)."""
import numpy as np
import pandas as pd

from src import policy

FEATURES = ["r1", "r5", "r10", "vol10", "vol_ratio", "range", "body", "close_pos"]


def make_features(df: pd.DataFrame) -> pd.DataFrame:
    """Row t uses only rows <= t. Scale-free so a price-level jump cannot break the model."""
    c, v = df["close"], df["volume"].astype(float)
    r1 = np.log(c).diff()
    x = pd.DataFrame({
        "r1": r1,
        "r5": np.log(c).diff(5),
        "r10": np.log(c).diff(10),
        "vol10": r1.rolling(10).std(),
        "vol_ratio": np.log((v + 1) / (v.rolling(20).mean() + 1)),
        "range": (df["high"] - df["low"]) / c,
        "body": (c - df["open"]) / df["open"],
        "close_pos": (c - df["low"]) / (df["high"] - df["low"]).replace(0, np.nan),
    })
    x.index = df["date"]
    return x


def make_labels(df: pd.DataFrame) -> pd.Series:
    """1 if the next close is higher, else 0 (ties DOWN). Last row has no label (NaN)."""
    nxt = df["close"].shift(-1)
    y = (nxt > df["close"]).astype(float)
    y[nxt.isna()] = np.nan
    gap = (pd.to_datetime(df["date"]).shift(-1) - pd.to_datetime(df["date"])).dt.days
    y[gap > policy.LABEL_MAX_GAP_DAYS] = np.nan  # the next bar is not the next session (missing/invalid bar between)
    y.index = df["date"]
    return y


def training_frame(df: pd.DataFrame) -> tuple[pd.DataFrame, pd.Series]:
    x, y = make_features(df), make_labels(df)
    ok = x.notna().all(axis=1) & y.notna()
    return x[ok], y[ok].astype(int)
