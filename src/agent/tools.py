"""Purpose: tool functions validate/predict/envelope called by the loop."""
import math

import pandas as pd

from src.data.loader import data_sha256
from src.data.validation import validate_bars
from src.features import FEATURES, make_features

MIN_HISTORY = 30  # rows needed for the 20-day rolling features to be defined at the last row


def snapshot_hash(bars):
    """data_sha256 of the received bars; None only if canonical serialization fails (allowed for INVALID_DATA)."""
    try:
        return data_sha256(bars)
    except (ValueError, TypeError, KeyError):
        return None


def validate(bars):
    return validate_bars(bars)


def predict_p(model, bars):
    """P(UP) for the next session from the last bar, or None if features cannot be computed."""
    if len(bars) < MIN_HISTORY:
        return None
    x = make_features(pd.DataFrame(bars)).iloc[[-1]][FEATURES]
    if x.isna().any(axis=None):
        return None
    p = float(model.predict_proba(x)[0, 1])
    return p if math.isfinite(p) else None


def build_envelope(cfg, session, status, p_up, reason, manifest, data_hash, drift_detected):
    """Spec prediction envelope. direction=UP iff p>0.5; abstentions carry null direction/probability."""
    predicted = status == "PREDICTED"
    return {
        "schema_version": "1.0", "roll_no": cfg.roll_no, "session_id": session["session_id"],
        "event_id": session["event_id"], "symbol": "NVDA", "as_of": session["as_of"],
        "target_date": session["next_session"], "status": status,
        "direction": ("UP" if p_up > 0.5 else "DOWN") if predicted else None,
        "probability_up": p_up if predicted else None,
        "model_version": manifest["model_version"] if manifest else None,
        "model_sha256": manifest["model_sha256"] if manifest else None,
        "trained_through": manifest["trained_through"] if manifest else None,
        "data_sha256": data_hash, "drift_detected": bool(drift_detected),
        "reason_code": "OK" if predicted else reason,
    }
