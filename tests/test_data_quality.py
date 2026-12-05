"""Purpose: data validation and loader tests (plan section 7)."""
import pytest

from src.data.loader import canonical_json, data_sha256, load_csv
from src.data.validation import validate_bars

GOOD = {"date": "2025-03-06", "open": 120.0, "high": 124.0, "low": 119.0, "close": 123.0, "volume": 210000000}


def bar(**kw):
    return {**GOOD, **kw}


def test_valid_snapshot_passes():
    r = validate_bars([bar(date="2025-03-05"), bar()])
    assert r.ok and len(r.clean_rows) == 2


@pytest.mark.parametrize("kw,code", [
    ({"close": None}, "NON_NUMERIC_PRICE"),
    ({"close": float("nan")}, "NON_NUMERIC_PRICE"),
    ({"high": float("inf")}, "NON_NUMERIC_PRICE"),
    ({"open": 0}, "NON_POSITIVE_PRICE"),
    ({"low": -1.0}, "NON_POSITIVE_PRICE"),
    ({"high": 118.0}, "BAD_OHLC"),  # high < low
    ({"open": 130.0}, "BAD_OHLC"),  # open outside range
    ({"close": 100.0}, "BAD_OHLC"),  # close below low
    ({"volume": -5}, "BAD_VOLUME"),
    ({"volume": 10.5}, "BAD_VOLUME"),
    ({"volume": None}, "BAD_VOLUME"),
    ({"date": "2025-13-40"}, "BAD_DATE"),
])
def test_bad_rows_are_rejected_not_repaired(kw, code):
    r = validate_bars([bar(**kw)])
    assert not r.ok and code in r.codes and r.clean_rows == []


def test_zero_volume_is_allowed():
    assert validate_bars([bar(volume=0)]).ok


def test_duplicate_and_unsorted_dates_flagged():
    assert "DUPLICATE_DATE" in validate_bars([bar(), bar()]).codes
    assert "NOT_CHRONOLOGICAL" in validate_bars([bar(date="2025-03-07"), bar(date="2025-03-06")]).codes


def test_bad_row_does_not_hide_good_rows():
    r = validate_bars([bar(date="2025-03-05"), bar(close=None)])
    assert not r.ok and len(r.clean_rows) == 1


def test_loader_filters_nvda_and_sorts(tmp_path):
    p = tmp_path / "raw.csv"
    p.write_text("date,open,high,low,close,volume,Name\n"
                 "2018-01-03,2,3,1,2,10,NVDA\n2018-01-02,2,3,1,2,10,AAL\n2018-01-02,2,3,1,2,10,NVDA\n")
    df = load_csv(str(p))
    assert list(df["date"]) == ["2018-01-02", "2018-01-03"] and "Name" not in df


def test_canonical_hash_matches_spec_reference():
    import hashlib
    import json
    bars = [bar(date="2025-03-06"), bar(date="2025-03-05")]
    ref = json.dumps(sorted(bars, key=lambda b: b["date"]), sort_keys=True, separators=(",", ":"),
                     ensure_ascii=False, allow_nan=False)
    assert canonical_json(bars) == ref
    assert data_sha256(bars) == hashlib.sha256(ref.encode("utf-8")).hexdigest()
    assert canonical_json([bar()]) == ('[{"close":123.0,"date":"2025-03-06","high":124.0,'
                                       '"low":119.0,"open":120.0,"volume":210000000}]')
