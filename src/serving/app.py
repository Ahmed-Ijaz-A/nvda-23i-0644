"""Purpose: FastAPI app exposing /health /ready /prediction/latest /metrics /agent/status."""
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Response
from fastapi.responses import JSONResponse

import logging
import threading

from src import runtime
from src.agent.client import MarketClient
from src.agent.evidence import Evidence
from src.agent.loop import Agent
from src.agent.state import State
from src.config import load_config
from src.serving import metrics
from src.training.train import train

cfg = load_config()
state = runtime.state


@asynccontextmanager
async def lifespan(_app):
    runtime.ensure_model(cfg.model_dir)
    if state["model"] is None and os.path.exists(cfg.dataset_path):
        train(cfg.dataset_path, cfg.model_dir)  # first boot: build the offline model
        runtime.ensure_model(cfg.model_dir)
    stop = threading.Event()
    if cfg.data_mode == "replay":  # offline never contacts the instructor API
        st = State(cfg.state_path)
        agent = Agent(cfg, MarketClient(cfg.market_api_url, cfg.market_api_token), st, Evidence(cfg, st))
        threading.Thread(target=agent.run_forever, args=(stop,), name="agent", daemon=True).start()
        logging.getLogger("agent").info("replay listener started")
    else:
        state["agent"]["state"] = "OFFLINE"
    yield
    stop.set()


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
    return {"roll_no": cfg.roll_no, **state["agent"], "model_version": version}


@app.get("/metrics")
def metrics_endpoint():
    return Response(metrics.render(), media_type="text/plain; version=0.0.4")
