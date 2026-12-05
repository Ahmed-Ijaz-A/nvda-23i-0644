"""Purpose: walk-forward (past-only) evaluation and metrics."""
import math

import numpy as np
from sklearn.metrics import accuracy_score, balanced_accuracy_score, brier_score_loss, log_loss

from src.policy import BASELINE_CLIP


def prior_prob(y) -> float:
    return float(np.clip(np.mean(y), *BASELINE_CLIP))


def metrics(y_true, p) -> dict:
    y_true, p = np.asarray(y_true), np.asarray(p, dtype=float)
    both = len(set(y_true.tolist())) == 2
    return {
        "n": int(len(y_true)),
        "brier": float(brier_score_loss(y_true, p)),
        "logloss": float(log_loss(y_true, np.clip(p, 1e-6, 1 - 1e-6), labels=[0, 1])),
        "accuracy": float(accuracy_score(y_true, p > 0.5)),
        "balanced_accuracy": float(balanced_accuracy_score(y_true, p > 0.5)) if both else None,
    }


def walk_forward(x, y, make_model, n_splits: int, min_train: int) -> dict:
    """Expanding window: fit on rows [:k], score the next block. Mean Brier over folds vs prior baseline."""
    size = (len(x) - min_train) // n_splits
    if size < 1:
        raise ValueError("not enough rows for walk-forward evaluation")
    model_b, base_b = [], []
    for i in range(n_splits):
        k = min_train + i * size
        m = make_model().fit(x.iloc[:k], y.iloc[:k])
        yt = y.iloc[k:k + size]
        model_b.append(brier_score_loss(yt, m.predict_proba(x.iloc[k:k + size])[:, 1]))
        base_b.append(brier_score_loss(yt, [prior_prob(y.iloc[:k])] * len(yt)))
    return {"brier": float(np.mean(model_b)), "baseline_brier": float(np.mean(base_b)), "folds": n_splits}


def is_finite(*vals) -> bool:
    return all(v is not None and math.isfinite(v) for v in vals)
