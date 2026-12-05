"""Purpose: entry point for `make train`: select by walk-forward, gate on a chronological holdout, promote or reject."""
import json
import logging
import os

from sklearn.dummy import DummyClassifier
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from src import policy
from src.config import load_config
from src.data.loader import data_sha256, df_to_bars, dvc_md5, load_csv
from src.data.validation import validate_bars
from src.features import training_frame
from src.training import evaluate, promote, registry

log = logging.getLogger("train")

CANDIDATES = {  # all CPU-light; chosen by mean walk-forward Brier on pre-holdout rows only
    "logreg_C0.1": lambda: make_pipeline(StandardScaler(), LogisticRegression(C=0.1, max_iter=1000)),
    "logreg_C1": lambda: make_pipeline(StandardScaler(), LogisticRegression(C=1.0, max_iter=1000)),
    "hgb_d3": lambda: HistGradientBoostingClassifier(max_depth=3, learning_rate=0.05, max_iter=100,
                                                     l2_regularization=1.0, random_state=0),
}


def train_and_gate(df, model_dir: str, source: dict | None = None) -> dict:
    """Pure of MLflow/network: fit, evaluate, gate, promote/reject. `df` = validated bars DataFrame."""
    bad = validate_bars(df_to_bars(df))
    if not bad.ok:
        raise ValueError(f"training data failed validation: {sorted(bad.codes)}")
    x, y = training_frame(df)
    cut = int(len(x) * (1 - policy.HOLDOUT_FRAC))
    xtr, ytr, xho, yho = x.iloc[:cut], y.iloc[:cut], x.iloc[cut:], y.iloc[cut:]

    wf = {n: evaluate.walk_forward(xtr, ytr, mk, policy.WF_SPLITS, policy.WF_MIN_TRAIN) for n, mk in CANDIDATES.items()}
    best = min(wf, key=lambda n: wf[n]["brier"])

    cand = evaluate.metrics(yho, CANDIDATES[best]().fit(xtr, ytr).predict_proba(xho)[:, 1])
    cand["baseline_brier"] = evaluate.metrics(yho, [evaluate.prior_prob(ytr)] * len(yho))["brier"]

    inc, inc_version = None, None
    loaded = registry.load_current(model_dir)
    if loaded:
        inc_model, inc_manifest = loaded
        inc_version = inc_manifest["model_version"]
        inc = evaluate.metrics(yho, inc_model.predict_proba(xho)[:, 1])

    manifest = registry.save_model(model_dir, CANDIDATES[best]().fit(x, y), {  # serving model uses every labeled row
        "model_family": best,
        # latest observation date used in fitting: the close that labels the last labeled row
        "trained_through": str(df["date"].iloc[-1]),
        "data_sha256": data_sha256(df_to_bars(df)),
        "dataset_md5": (source or {}).get("dataset_md5"),
        "dvc_rev": (source or {}).get("dvc_rev"),
        "n_train_rows": int(len(x)),
        "holdout": {"start": str(yho.index[0]), "end": str(yho.index[-1])},
        "validation_metrics": cand,
        "walk_forward_brier": {n: round(v["brier"], 6) for n, v in wf.items()},
    })
    if inc_version == manifest["model_version"]:
        passed, details = False, {"passed": False, "reason": "identical to incumbent"}
    else:
        passed, details = promote.gate(cand, inc)
    outcome = promote.apply(model_dir, manifest, passed, details, inc_version)
    return {"outcome": outcome, "manifest": manifest, "details": details, "walk_forward": wf, "incumbent": inc_version}


def log_mlflow(result: dict, model_dir: str) -> str | None:
    """Best-effort lineage logging; serving never depends on MLflow being up."""
    uri = os.getenv("MLFLOW_TRACKING_URI")
    if not uri:
        return None
    os.environ.setdefault("MLFLOW_HTTP_REQUEST_TIMEOUT", "10")
    os.environ.setdefault("MLFLOW_HTTP_REQUEST_MAX_RETRIES", "1")
    try:
        import mlflow
        m = result["manifest"]
        mlflow.set_tracking_uri(uri)
        mlflow.set_experiment("nvda-direction")
        with mlflow.start_run(run_name=f"{m['model_version']}-{result['outcome']}") as run:
            mlflow.log_params({k: m.get(k) for k in ("model_family", "data_sha256", "dataset_md5", "dvc_rev",
                                                     "n_train_rows", "trained_through")})
            mlflow.log_params({"holdout_frac": policy.HOLDOUT_FRAC, "wf_splits": policy.WF_SPLITS})
            mlflow.log_metrics({f"holdout_{k}": v for k, v in m["validation_metrics"].items() if v is not None})
            mlflow.log_metrics({f"wf_brier_{n}": v for n, v in m["walk_forward_brier"].items()})
            mlflow.set_tags({"outcome": result["outcome"], "model_version": m["model_version"],
                             "model_sha256": m["model_sha256"], "incumbent": str(result["incumbent"])})
            d = os.path.join(model_dir, m["model_version"])
            mlflow.log_artifact(os.path.join(d, "manifest.json"))
            mlflow.log_artifact(os.path.join(d, "model.joblib"))
            mlflow.log_dict(result["details"], "gate_decision.json")
            registry.update_manifest(model_dir, m["model_version"], {"mlflow_run_id": run.info.run_id})
            return run.info.run_id
    except Exception as e:  # noqa: BLE001 - lineage is best-effort
        log.warning("MLflow logging failed: %s", e)
        return None


def train(dataset_path: str, model_dir: str) -> dict:
    result = train_and_gate(load_csv(dataset_path), model_dir, {
        "dataset_md5": dvc_md5(dataset_path), "dvc_rev": os.getenv("DVC_REV")})
    result["mlflow_run_id"] = log_mlflow(result, model_dir)
    return result


if __name__ == "__main__":
    cfg = load_config()
    r = train(cfg.dataset_path, cfg.model_dir)
    slim = {k: r[k] for k in ("outcome", "incumbent", "mlflow_run_id", "manifest", "details")}
    if os.getenv("TRAIN_RESULT_PATH"):  # the agent's retrain subprocess hands its result back through this file
        with open(os.environ["TRAIN_RESULT_PATH"], "w", encoding="utf-8") as f:
            json.dump(slim, f, default=str)
    print(json.dumps({k: slim[k] for k in ("outcome", "incumbent", "mlflow_run_id")} | {"manifest": r["manifest"]},
                     indent=2, default=str))
