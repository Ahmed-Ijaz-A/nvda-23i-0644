"""Purpose: compute accuracy, Brier vs 60-label baseline from evidence logs (spec rubric note).

Usage: python scripts/replay_score.py <predictions.jsonl> <bars.csv with date,close incl. the dates after each as_of>

Implements the published rule: baseline = UP fraction over up to 60 labeled transitions visible at as_of,
clipped to [0.05, 0.95]; missing or abstained forecasts get Brier 1; skill = 2*clamp(1 - model/baseline, 0, 1).
Ties (next close == close) count as DOWN, as in src/features.py.
"""
import json
import sys

import pandas as pd


def score(preds: list[dict], bars: pd.DataFrame) -> dict:
    bars = bars.sort_values("date").reset_index(drop=True)
    close = dict(zip(bars["date"], bars["close"]))
    dates = list(bars["date"])
    up = (bars["close"].shift(-1) > bars["close"]).astype(float)
    last = {}  # latest accepted payload per event (identical retries collapse)
    for p in preds:
        pl = p.get("payload", p)
        if p.get("http_status", 201) in (200, 201):
            last[pl["event_id"]] = pl
    rows = []
    for pl in last.values():
        a, t = pl["as_of"], pl["target_date"]
        if a not in close or t not in close:
            continue  # truth not available (yet)
        y = float(close[t] > close[a])
        i = dates.index(a)
        hist = up.iloc[max(0, i - 60):i]  # transitions fully visible at as_of
        b = min(max(hist.mean() if len(hist) else 0.5, 0.05), 0.95)
        p = pl.get("probability_up") if pl.get("status") == "PREDICTED" else None
        rows.append({"y": y, "p": p, "b": b})
    if not rows:
        return {"events": 0}
    df = pd.DataFrame(rows)
    pred = df.dropna(subset=["p"])
    model_brier = df.apply(lambda r: 1.0 if pd.isna(r.p) else (r.p - r.y) ** 2, axis=1).mean()
    base_brier = ((df.b - df.y) ** 2).mean()
    hit = ((pred.p > 0.5).astype(float) == pred.y) if len(pred) else pd.Series(dtype=float)
    recalls = [hit[pred.y == c].mean() for c in (0.0, 1.0) if (pred.y == c).any()]
    skill = (2.0 if model_brier == 0 else 0.0) if base_brier == 0 else 2 * min(max(1 - model_brier / base_brier, 0), 1)
    return {"events": len(df), "coverage": len(pred) / len(df), "accuracy": float(hit.mean()) if len(pred) else None,
            "balanced_accuracy": float(sum(recalls) / len(recalls)) if len(recalls) == 2 else None,
            "model_brier": float(model_brier), "baseline_brier": float(base_brier), "skill_marks_of_2": float(skill)}


if __name__ == "__main__":
    preds = [json.loads(l) for l in open(sys.argv[1], encoding="utf-8") if l.strip()]
    bars = pd.read_csv(sys.argv[2])
    bars.columns = [c.lower() for c in bars.columns]
    print(json.dumps(score(preds, bars), indent=2))
