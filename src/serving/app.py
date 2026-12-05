"""Purpose: FastAPI app exposing /health /ready /prediction/latest /metrics /agent/status."""
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Response
from fastapi.responses import JSONResponse

from src.config import load_config
from src.serving import metrics
from src.training import registry
from src.training.train import train

cfg = load_config()
state = {"model": None, "manifest": None, "latest_prediction": None}


def reload_model() -> None:
    loaded = registry.load_current(cfg.model_dir)
    state["model"], state["manifest"] = loaded if loaded else (None, None)


@asynccontextmanager
async def lifespan(_app):
    reload_model()
    if state["model"] is None and os.path.exists(cfg.dataset_path):
        train(cfg.dataset_path, cfg.model_dir)  # first boot: build the offline model
        reload_model()
    yield


app = FastAPI(title="NVDA Market Intelligence", lifespan=lifespan)


@app.get("/health")
def health():
    return {"status": "ok", "roll_no": cfg.roll_no}


@app.get("/ready")
def ready():
    version = state["manifest"]["model_version"] if state["manifest"] else None
    body = {"ready": state["model"] is not None, "model_version": version}
    return JSONResponse(body, status_code=200 if body["ready"] else 503)


@app.get("/prediction/latest")
def prediction_latest():
    if state["latest_prediction"] is None:
        return JSONResponse({"error": "no prediction attempted yet"}, status_code=404)
    return state["latest_prediction"]


@app.get("/agent/status")
def agent_status():
    version = state["manifest"]["model_version"] if state["manifest"] else None
    return {"roll_no": cfg.roll_no, "last_event_id": None, "state": "IDLE", "last_action": None,
            "model_version": version, "drift_detected": False, "last_receipt_id": None}


@app.get("/metrics")
def metrics_endpoint():
    return Response(metrics.render(), media_type="text/plain; version=0.0.4")
