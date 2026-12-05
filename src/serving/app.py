"""Purpose: FastAPI app exposing /health /ready /prediction/latest /metrics /agent/status (+ optional /notify webhooks)."""
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse

import logging
import threading

from src import runtime
from src.agent.client import MarketClient
from src.agent.evidence import Evidence
from src.agent.loop import Agent
from src.agent.state import State
from src.config import load_config
from src.notify.service import Notifier
from src.serving import metrics
from src.training.train import train

cfg = load_config()
state = runtime.state
notifier = None  # optional feature; any failure leaves it None and the core service untouched


@asynccontextmanager
async def lifespan(_app):
    runtime.ensure_model(cfg.model_dir)
    if state["model"] is None and os.path.exists(cfg.dataset_path):
        train(cfg.dataset_path, cfg.model_dir)  # first boot: build the offline model
        runtime.ensure_model(cfg.model_dir)
    stop = threading.Event()
    global notifier
    if os.environ.get("NOTIFY_ENABLED", "true").lower() == "true":
        try:
            notifier = Notifier(cfg.state_path)
            threading.Thread(target=notifier.run_forever, args=(stop,), name="notifier", daemon=True).start()
        except Exception:  # noqa: BLE001 - isolated: never block startup or the agent
            logging.getLogger("notify").exception("notifier disabled")
            notifier = None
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


# ---- optional "get notified" webhooks (isolated from the prediction path) ----
_PAGE = os.path.join(os.path.dirname(__file__), "..", "notify", "static", "notify.html")


@app.get("/notify", response_class=HTMLResponse)
def notify_page():
    with open(_PAGE, encoding="utf-8") as f:
        return f.read()


@app.post("/subscriptions")
async def subscribe(request: Request):
    if notifier is None:
        return JSONResponse({"error": "notifications_disabled"}, status_code=503)
    if not notifier.rate_ok(request.client.host if request.client else "?"):
        return JSONResponse({"error": "rate_limited"}, status_code=429)
    try:
        url = (await request.json()).get("url")
    except Exception:  # noqa: BLE001
        return JSONResponse({"error": "invalid_json"}, status_code=400)
    import anyio
    code, body = await anyio.to_thread.run_sync(notifier.subscribe, url)  # DNS + test ping off the event loop
    return JSONResponse(body, status_code=code)


@app.delete("/subscriptions/{sub_id}")
def unsubscribe(sub_id: str):
    if notifier is None:
        return JSONResponse({"error": "notifications_disabled"}, status_code=503)
    return Response(status_code=204) if notifier.unsubscribe(sub_id) else JSONResponse({"error": "not_found"}, status_code=404)
