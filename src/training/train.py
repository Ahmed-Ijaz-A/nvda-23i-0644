"""Purpose: entry point for `make train`: chronological holdout eval, fit on all labeled rows, save model."""
import sys

from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, brier_score_loss
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from src.config import load_config
from src.data.loader import data_sha256, df_to_bars, dvc_md5, load_csv
from src.data.validation import validate_bars
from src.features import training_frame
from src.training import registry

HOLDOUT_FRAC = 0.2  # last 20% of labeled rows, strictly after the training rows


def _model():
    return make_pipeline(StandardScaler(), LogisticRegression(C=0.1, max_iter=1000))


def train(dataset_path: str, model_dir: str) -> dict:
    df = load_csv(dataset_path)
    bad = validate_bars(df_to_bars(df))
    if not bad.ok:
        raise ValueError(f"training data failed validation: {sorted(bad.codes)}")
    x, y = training_frame(df)
    cut = int(len(x) * (1 - HOLDOUT_FRAC))
    m = _model().fit(x.iloc[:cut], y.iloc[:cut])
    p = m.predict_proba(x.iloc[cut:])[:, 1]
    yt, base = y.iloc[cut:], y.iloc[:cut].mean()
    metrics = {
        "holdout_n": int(len(yt)),
        "accuracy": float(accuracy_score(yt, p > 0.5)),
        "brier": float(brier_score_loss(yt, p)),
        "baseline_brier": float(brier_score_loss(yt, [base] * len(yt))),
    }
    final = _model().fit(x, y)  # serving model uses every labeled row
    manifest = registry.save_model(model_dir, final, {
        "model_family": "logistic_regression",
        # latest observation date used in fitting: the close that labels the last labeled row
        "trained_through": str(df["date"].iloc[-1]),
        "data_sha256": data_sha256(df_to_bars(df)),
        "dataset_md5": dvc_md5(dataset_path),  # DVC content hash of the tracked snapshot
        "n_train_rows": int(len(x)),
        "validation_metrics": metrics,
    })
    registry.set_current(model_dir, manifest["model_version"])
    return manifest


if __name__ == "__main__":
    cfg = load_config()
    print(train(cfg.dataset_path, cfg.model_dir), file=sys.stdout)
