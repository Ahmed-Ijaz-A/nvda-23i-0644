"""Purpose: load dev CSV, canonical dtypes, canonical JSON + data_sha256 (spec reference serialization)."""
import hashlib
import json

import pandas as pd

COLUMNS = ["date", "open", "high", "low", "close", "volume"]


def load_csv(path: str) -> pd.DataFrame:
    df = pd.read_csv(path, float_precision="round_trip")
    if "Name" in df:  # raw multi-ticker file: keep NVDA only
        df = df[df["Name"] == "NVDA"]
    return df[COLUMNS].sort_values("date", kind="stable").reset_index(drop=True)


def canonical_json(bars: list[dict]) -> str:
    bars = sorted(bars, key=lambda b: b["date"])  # stable for duplicate dates
    return json.dumps(bars, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def data_sha256(bars: list[dict]) -> str:
    return hashlib.sha256(canonical_json(bars).encode("utf-8")).hexdigest()


def df_to_bars(df: pd.DataFrame) -> list[dict]:
    return [
        {"date": str(r.date), "open": float(r.open), "high": float(r.high), "low": float(r.low),
         "close": float(r.close), "volume": int(r.volume)}
        for r in df.itertuples()
    ]


def dvc_md5(dataset_path: str):
    """md5 recorded in <dataset>.dvc (the DVC snapshot id), or None if untracked."""
    try:
        with open(dataset_path + ".dvc", encoding="utf-8") as f:
            for line in f:
                if line.strip().startswith("- md5:"):
                    return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return None
