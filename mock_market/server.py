"""Purpose: FastAPI mock implementing /v1/session, /v1/bars, /v1/predictions, /v1/agent-events (test tool only)."""
import csv
import json
import math
import os
import re
import uuid
from collections import deque
from datetime import datetime, timedelta, timezone

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from mock_market import scenarios

TOKEN = os.getenv("MOCK_TOKEN", "mock-token")
ROLL = os.getenv("MOCK_ROLL_NO", "23I-0644")
SESSION = os.getenv("MOCK_SESSION_ID", "mock-01")
CSV_PATH = os.getenv("MOCK_CSV", "/data/nvda.csv")
ACTIONS = {"FETCH", "VALIDATE", "DRIFT_CHECK", "RETRAIN_REQUESTED", "TRAIN", "QUALITY_CHECK", "PROMOTE",
           "REJECT", "PREDICT", "SUBMIT", "ABSTAIN", "ERROR"}
REASONS = {"INVALID_DATA", "INSUFFICIENT_DATA", "MODEL_UNAVAILABLE", "DRIFT_UNSAFE"}
HEX64 = re.compile(r"^[0-9a-f]{64}$")
PRED_KEYS = ["schema_version", "roll_no", "session_id", "event_id", "symbol", "as_of", "target_date", "status",
             "direction", "probability_up", "model_version", "model_sha256", "trained_through", "data_sha256",
             "drift_detected", "reason_code"]
EV_KEYS = ["schema_version", "roll_no", "session_id", "event_id", "evidence_id", "timestamp_utc", "action",
           "outcome", "model_version", "details"]

app = FastAPI(title="mock instructor API (test tool)")
S: dict = {}


class ApiError(Exception):
    def __init__(self, status, code, msg, headers=None):
        self.status, self.code, self.msg, self.headers = status, code, msg, headers or {}


@app.exception_handler(ApiError)
async def _api_error(_req, e: ApiError):
    return JSONResponse({"error_code": e.code, "message": e.msg}, status_code=e.status, headers=e.headers)


def now() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def load_real(path=None) -> list:
    with open(path or CSV_PATH, newline="") as f:
        return [{"date": r["date"], "open": float(r["open"]), "high": float(r["high"]), "low": float(r["low"]),
                 "close": float(r["close"]), "volume": int(float(r["volume"]))} for r in csv.DictReader(f)]


def build(real=None, n_events=10, seed=7, deadline_seconds=90, poll_seconds=5, malform=None, drift=None,
          race_events=None, warmup=750, evidence_seconds=600) -> None:
    """(Re)initialise the whole scenario. drift={from_event, ret_shift, vol_mult, volume_mult}; malform={event:kind}."""
    real = (real or load_real())[-warmup:]
    start = len(real) - 1
    truth = real + scenarios.synth_continuation(real, n_events + 2, seed)
    if drift:
        truth = scenarios.apply_drift(truth, start + int(drift["from_event"]), drift.get("ret_shift", 0.0),
                                      drift.get("vol_mult", 1.0), drift.get("volume_mult", 1.0))
    mal = {int(k): v for k, v in (malform or {}).items()}  # validate before touching live state
    S.clear()
    S.update(truth=truth, start=start, n=n_events, k=0, phase="WAITING", deadline=None, deadline_seconds=deadline_seconds,
             poll_seconds=poll_seconds, malform=mal,
             race=set(race_events or []), evidence_seconds=evidence_seconds, evidence_deadline=None,
             evidence_closed=False, faults={}, preds={}, pred_log=[], ev={}, ev_log=[])


def vidx() -> int:
    if S["phase"] == "WAITING":
        return S["start"]
    return S["start"] + (S["n"] + 1 if S["phase"] == "FINISHED" else S["k"])


def event_id(k=None) -> str:
    return f"evt-{(S['k'] if k is None else k):04d}"


def auth(request: Request) -> None:
    h = request.headers.get("authorization", "")
    if h != f"Bearer {TOKEN}":
        raise ApiError(401, "UNAUTHORIZED", "invalid credentials")


def fault(endpoint: str):
    q = S["faults"].get(endpoint)
    return q.popleft() if q else None


def raise_fault(f):
    if isinstance(f, int):
        h = {"Retry-After": "1"} if f == 429 else {}
        raise ApiError(f, "RATE_LIMITED" if f == 429 else "UNAVAILABLE", "injected fault", h)


@app.get("/v1/session")
def session(request: Request):
    auth(request)
    raise_fault(fault("session"))
    ph, v = S["phase"], vidx()
    open_ = ph == "OPEN"
    return {"session_id": SESSION, "symbol": "NVDA", "mode": "REPLAY", "phase": ph,
            "as_of": S["truth"][S["start"] + (S["n"] if ph == "FINISHED" else S["k"])]["date"] if ph != "WAITING" else None,
            "next_session": S["truth"][v + 1]["date"] if ph in ("OPEN", "CLOSED") else None,
            "event_id": event_id() if open_ else None,
            "deadline_utc": iso(S["deadline"]) if open_ else None,
            "poll_seconds": S["poll_seconds"],
            "evidence_deadline_utc": iso(S["evidence_deadline"]) if S["evidence_deadline"] else None}


@app.get("/v1/bars")
def bars(request: Request, limit: int = 750):
    auth(request)
    raise_fault(fault("bars"))
    if not 1 <= limit <= 1500:
        raise ApiError(422, "INVALID_PARAM", "limit must be 1..1500")
    v = vidx()
    visible = S["truth"][: v + 1]
    ph, k = S["phase"], S["k"]
    if ph == "OPEN" and S["malform"].get(k):
        visible = scenarios.malform(visible, S["malform"][k])
    eid = event_id() if ph == "OPEN" else None
    if ph == "OPEN" and k in S["race"]:
        S["race"].discard(k)
        eid = event_id(k + 1)  # simulate the event changing between /session and /bars
    as_of = S["truth"][S["start"] + (S["n"] if ph == "FINISHED" else k)]["date"] if ph != "WAITING" else None
    return {"session_id": SESSION, "event_id": eid, "as_of": as_of, "bars": visible[-limit:]}


def _422(msg):
    raise ApiError(422, "INVALID_PAYLOAD", msg)


def check_prediction(p: dict) -> None:
    for k in PRED_KEYS:
        if k not in p:
            _422(f"missing key {k}")
    if p["schema_version"] != "1.0" or p["symbol"] != "NVDA":
        _422("bad schema_version/symbol")
    if p["status"] == "PREDICTED":
        pu = p["probability_up"]
        if isinstance(pu, bool) or not isinstance(pu, (int, float)) or not math.isfinite(pu) or not 0 <= pu <= 1:
            _422("probability_up must be finite in [0,1]")
        if p["direction"] != ("UP" if pu > 0.5 else "DOWN"):
            _422("direction inconsistent with probability_up")
    elif p["status"] == "ABSTAINED":
        if p["direction"] is not None or p["probability_up"] is not None or p["reason_code"] not in REASONS:
            _422("bad abstention")
    else:
        _422("status must be PREDICTED or ABSTAINED")
    if not isinstance(p["drift_detected"], bool):
        _422("drift_detected must be boolean")
    for k in ("model_sha256", "data_sha256"):
        if p[k] is not None and not HEX64.match(str(p[k])):
            _422(f"{k} must be lowercase sha256 hex")
    if p["trained_through"] is not None and p["trained_through"] > p["as_of"]:
        _422("trained_through after as_of")


async def body_json(request: Request, limit=None):
    raw = await request.body()
    if limit and len(raw) > limit:
        raise ApiError(413, "TOO_LARGE", "body over 64 KiB")
    try:
        obj = json.loads(raw)
    except ValueError:
        _422("invalid JSON")
    if not isinstance(obj, dict):
        _422("body must be an object")
    return obj


@app.post("/v1/predictions")
async def predictions(request: Request):
    auth(request)
    f = fault("predictions")
    if f != "accept_then_503":
        raise_fault(f)
    p = await body_json(request)
    check_prediction(p)
    if p["roll_no"] != ROLL or p["session_id"] != SESSION:
        raise ApiError(403, "IDENTITY_MISMATCH", "roll_no/session_id do not match credentials")
    key = (p["session_id"], p["roll_no"], p["event_id"])
    S["pred_log"].append(p)
    if key in S["preds"]:
        old, receipt = S["preds"][key]
        if old == p:
            return JSONResponse(receipt, status_code=200)
        raise ApiError(409, "CONFLICT", "conflicting second submission")
    if S["phase"] != "OPEN" or p["event_id"] != event_id() or now() > S["deadline"]:
        raise ApiError(409, "STALE_EVENT", "event closed or stale")
    if p["as_of"] != S["truth"][S["start"] + S["k"]]["date"] or p["target_date"] != S["truth"][vidx() + 1]["date"]:
        _422("as_of/target_date do not match the event")
    receipt = {"receipt_id": uuid.uuid4().hex, "accepted_at": iso(now()), "status": "ACCEPTED"}
    S["preds"][key] = (p, receipt)
    if f == "accept_then_503":
        raise ApiError(503, "UNAVAILABLE", "injected: accepted but response lost")
    return JSONResponse(receipt, status_code=201)


@app.post("/v1/agent-events")
async def agent_events(request: Request):
    auth(request)
    raise_fault(fault("agent-events"))
    e = await body_json(request, limit=64 * 1024)
    for k in EV_KEYS:
        if k not in e:
            _422(f"missing key {k}")
    if e["schema_version"] != "1.0" or e["action"] not in ACTIONS or not isinstance(e["details"], dict):
        _422("bad schema_version/action/details")
    if not isinstance(e["outcome"], str) or not e["outcome"]:
        _422("outcome must be a nonempty string")
    if not isinstance(e["evidence_id"], str) or not 1 <= len(e["evidence_id"]) <= 128:
        _422("evidence_id must be 1..128 chars")
    if e["model_version"] is not None and not isinstance(e["model_version"], str):
        _422("model_version must be string or null")
    try:
        datetime.fromisoformat(str(e["timestamp_utc"]).replace("Z", "+00:00"))
    except ValueError:
        _422("timestamp_utc must be RFC3339")
    if e["roll_no"] != ROLL or e["session_id"] != SESSION:
        raise ApiError(403, "IDENTITY_MISMATCH", "roll_no/session_id do not match credentials")
    if e["event_id"] is not None and not (re.fullmatch(r"evt-\d{4}", str(e["event_id"])) and int(e["event_id"][4:]) <= S["k"]):
        raise ApiError(409, "UNKNOWN_EVENT", "event not released")
    S["ev_log"].append(e)
    key = (e["session_id"], e["roll_no"], e["evidence_id"])
    if key in S["ev"]:
        old, receipt = S["ev"][key]
        if old == e:
            return JSONResponse(receipt, status_code=200)
        raise ApiError(409, "CONFLICT", "evidence_id reused with different content")
    if S["evidence_closed"]:
        raise ApiError(409, "EVIDENCE_CLOSED", "evidence cutoff passed")
    receipt = {"receipt_id": uuid.uuid4().hex, "accepted_at": iso(now()), "status": "ACCEPTED"}
    S["ev"][key] = (e, receipt)
    return JSONResponse(receipt, status_code=201)


# ---- test-only control surface (not part of the instructor contract) ----
@app.post("/_mock/advance")
def advance():
    ph = S["phase"]
    if ph == "WAITING" or (ph == "CLOSED" and S["k"] < S["n"]):
        S["k"] += 1
        S["phase"] = "OPEN"
        S["deadline"] = now() + timedelta(seconds=S["deadline_seconds"])
    elif ph == "OPEN":
        S["phase"] = "CLOSED"
    elif ph == "CLOSED":
        S["phase"] = "FINISHED"
        S["evidence_deadline"] = now() + timedelta(seconds=S["evidence_seconds"])
    return {"phase": S["phase"], "k": S["k"]}


@app.post("/_mock/config")
async def config(request: Request):
    build(**await request.json())
    return {"ok": True, "n_events": S["n"]}


@app.post("/_mock/faults")
async def faults(request: Request):
    b = await request.json()  # {"endpoint": "predictions", "sequence": [503, 429, "accept_then_503"]}
    S["faults"][b["endpoint"]] = deque(b["sequence"])
    return {"ok": True}


@app.post("/_mock/close_evidence")
def close_evidence():
    S["evidence_closed"] = True
    return {"ok": True}


@app.get("/_mock/received")
def received():
    return {"predictions": [v[0] for v in S["preds"].values()], "prediction_attempts": len(S["pred_log"]),
            "evidence": [v[0] for v in S["ev"].values()], "evidence_attempts": len(S["ev_log"]),
            "truth_tail": S["truth"][S["start"]:]}


def _boot():
    if os.path.exists(CSV_PATH):
        build()


_boot()
