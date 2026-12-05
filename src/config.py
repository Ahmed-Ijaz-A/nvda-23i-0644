"""Purpose: read env vars once; fail clearly if replay lacks credentials."""
import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Config:
    roll_no: str
    data_mode: str
    dataset_path: str
    market_api_url: str
    market_api_token: str
    session_id: str
    poll_seconds: float
    bars_limit: int
    evidence_path: str
    state_path: str
    model_dir: str


def load_config(env=os.environ) -> Config:
    c = Config(
        roll_no=env.get("ROLL_NO", ""),
        data_mode=env.get("DATA_MODE", "offline"),
        dataset_path=env.get("DATASET_PATH", "/data/nvda.csv"),
        market_api_url=env.get("MARKET_API_URL", "").rstrip("/"),
        market_api_token=env.get("MARKET_API_TOKEN", ""),
        session_id=env.get("SESSION_ID", ""),
        poll_seconds=float(env.get("POLL_SECONDS") or 5),
        bars_limit=int(env.get("BARS_LIMIT") or 750),
        evidence_path=env.get("EVIDENCE_PATH", "/evidence"),
        state_path=env.get("STATE_PATH", "/state"),
        model_dir=env.get("MODEL_DIR", "/models"),
    )
    if not c.roll_no:
        raise ValueError("ROLL_NO is required")
    if c.data_mode not in ("offline", "replay"):
        raise ValueError("DATA_MODE must be offline or replay")
    if not 1 <= c.bars_limit <= 1500 or c.poll_seconds <= 0:
        raise ValueError("BARS_LIMIT must be 1-1500 and POLL_SECONDS positive")
    if c.data_mode == "replay":
        missing = [k for k in ("market_api_url", "market_api_token", "session_id") if not getattr(c, k)]
        if missing:
            raise ValueError(f"replay mode requires: {', '.join(m.upper() for m in missing)}")
    return c
