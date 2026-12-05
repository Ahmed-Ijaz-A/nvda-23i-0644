"""Purpose: bar/snapshot validation per spec section 4; reject, never fabricate."""
import math
from dataclasses import dataclass, field
from datetime import date


@dataclass
class ValidationResult:
    errors: list = field(default_factory=list)  # (date_or_index, code)
    clean_rows: list = field(default_factory=list)  # rows that pass row-level checks

    @property
    def ok(self) -> bool:
        return not self.errors

    @property
    def codes(self) -> set:
        return {c for _, c in self.errors}


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def row_errors(b: dict) -> list:
    """Return error codes for one bar (empty list = valid)."""
    errs = []
    try:
        date.fromisoformat(str(b.get("date")))
    except ValueError:
        errs.append("BAD_DATE")
    px = [b.get(k) for k in ("open", "high", "low", "close")]
    if not all(_num(v) for v in px):
        errs.append("NON_NUMERIC_PRICE")  # null/NaN/inf/string
    else:
        o, h, l, c = px
        if min(px) <= 0:
            errs.append("NON_POSITIVE_PRICE")
        if not (l <= o <= h and l <= c <= h):
            errs.append("BAD_OHLC")
    v = b.get("volume")
    if not _num(v):
        errs.append("BAD_VOLUME")
    elif v < 0 or v != int(v):
        errs.append("BAD_VOLUME")  # negative or fractional
    return errs


def validate_bars(bars: list) -> ValidationResult:
    """Check each row, then snapshot-level duplicate/chronological order. Caller decides abstention."""
    res = ValidationResult()
    seen, prev = set(), None
    for i, b in enumerate(bars):
        key = b.get("date", i) if isinstance(b, dict) else i
        errs = row_errors(b) if isinstance(b, dict) else ["NOT_AN_OBJECT"]
        res.errors += [(key, e) for e in errs]
        if isinstance(b, dict) and "BAD_DATE" not in errs:
            if b["date"] in seen:
                res.errors.append((key, "DUPLICATE_DATE"))
            if prev is not None and b["date"] < prev:
                res.errors.append((key, "NOT_CHRONOLOGICAL"))
            seen.add(b["date"])
            prev = b["date"] if prev is None else max(prev, b["date"])
        if not errs:
            res.clean_rows.append(b)
    return res
