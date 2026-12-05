"""Purpose: shared fixtures: in-process mock instructor API on a free port, a trained model, agent factory."""
import socket
import threading
import time

import httpx
import numpy as np
import pytest
import uvicorn

from src import runtime
from src.agent.client import MarketClient
from src.agent.evidence import Evidence
from src.agent.loop import Agent
from src.agent.state import State
from src.config import load_config
from src.data.loader import df_to_bars
from src.training.train import train_and_gate
from mock_market import server as mock

import pandas as pd

TOKEN = "mock-token"


def synthetic_bars(n=700, seed=1):
    rng = np.random.default_rng(seed)
    c = 50 * np.exp(np.cumsum(rng.normal(0, 0.02, n)))
    o = c * np.exp(rng.normal(0, 0.003, n))
    hi = np.maximum(o, c) * 1.005
    lo = np.minimum(o, c) * 0.995
    dates = pd.bdate_range("2016-01-01", periods=n).strftime("%Y-%m-%d")
    return [{"date": d, "open": float(a), "high": float(h), "low": float(l), "close": float(b), "volume": int(v)}
            for d, a, h, l, b, v in zip(dates, o, hi, lo, c, rng.integers(1_000_000, 2_000_000, n))]


@pytest.fixture(scope="session")
def bars():
    return synthetic_bars()


@pytest.fixture(scope="session")
def model_dir(tmp_path_factory, bars):
    d = str(tmp_path_factory.mktemp("models"))
    r = train_and_gate(pd.DataFrame(bars), d)
    assert r["outcome"] == "promoted"
    return d


@pytest.fixture(scope="session")
def mock_url():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(mock.app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True


class Harness:
    def __init__(self, url, bars, model_dir, tmp_path):
        self.url, self.bars, self.model_dir, self.tmp = url, bars, model_dir, tmp_path
        self.sleeps = []
        self.agent = self.new_agent()

    def new_agent(self):
        cfg = load_config({"ROLL_NO": "23I-0644", "DATA_MODE": "replay", "MARKET_API_URL": self.url,
                           "MARKET_API_TOKEN": TOKEN, "SESSION_ID": "mock-01", "POLL_SECONDS": "1",
                           "EVIDENCE_PATH": str(self.tmp / "evidence"), "STATE_PATH": str(self.tmp / "state"),
                           "MODEL_DIR": self.model_dir})
        st = State(cfg.state_path)
        runtime.state["model"] = runtime.state["manifest"] = None
        return Agent(cfg, MarketClient(self.url, TOKEN), st, Evidence(cfg, st), sleep=self.sleeps.append)

    def adv(self):
        return httpx.post(self.url + "/_mock/advance").json()

    def received(self):
        return httpx.get(self.url + "/_mock/received").json()

    def faults(self, endpoint, seq):
        httpx.post(self.url + "/_mock/faults", json={"endpoint": endpoint, "sequence": seq})

    def lines(self, name):
        import json
        p = self.tmp / "evidence" / name
        return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


@pytest.fixture
def make_harness(mock_url, bars, model_dir, tmp_path):
    def _make(**build_kw):
        mock.build(real=bars, warmup=700, deadline_seconds=30, **build_kw)
        return Harness(mock_url, bars, model_dir, tmp_path)
    return _make
