"""Purpose: shared in-process state (loaded model, latest prediction, agent status) used by the API and the agent."""
from src.serving import metrics
from src.training import registry

state = {
    "model": None, "manifest": None, "latest_prediction": None,
    "agent": {"last_event_id": None, "state": "IDLE", "last_action": None, "drift_detected": None, "last_receipt_id": None},
}


def ensure_model(model_dir: str) -> None:
    """(Re)load the current model if the on-disk pointer changed (e.g. after promotion or restart)."""
    cur = (state["manifest"] or {}).get("model_version")
    ptr = registry._read_pointer(model_dir).get("version")
    if state["model"] is None or ptr != cur:
        loaded = registry.load_current(model_dir)
        state["model"], state["manifest"] = loaded if loaded else (None, None)
        metrics.MODEL_INFO.clear()
        if state["manifest"]:
            metrics.MODEL_INFO.labels(version=state["manifest"]["model_version"]).set(1)
