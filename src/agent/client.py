"""Purpose: authenticated HTTP client for the instructor API; returns raw outcomes, never raises on HTTP/transport errors."""
from dataclasses import dataclass

import httpx


@dataclass
class Resp:
    status: int | None      # None = transport error / timeout
    body: dict | None
    retry_after: float | None = None
    error: str | None = None


class MarketClient:
    def __init__(self, base_url: str, token: str, timeout: float = 10.0):
        self.base = base_url.rstrip("/")
        self.http = httpx.Client(timeout=timeout, headers={"Authorization": f"Bearer {token}"})

    def _call(self, method, path, **kw) -> Resp:
        try:
            r = self.http.request(method, self.base + path, **kw)
        except httpx.HTTPError as e:
            return Resp(None, None, None, f"{type(e).__name__}: {e}"[:200])  # message never contains the header
        try:
            body = r.json()
        except ValueError:
            body = None
        ra = r.headers.get("Retry-After")
        try:
            ra = float(ra) if ra is not None else None
        except ValueError:
            ra = None
        err = None if r.status_code < 400 else (body or {}).get("error_code", f"HTTP {r.status_code}") if isinstance(body, dict) else f"HTTP {r.status_code}"
        return Resp(r.status_code, body if isinstance(body, dict) else None, ra, err)

    def session(self) -> Resp:
        return self._call("GET", "/v1/session")

    def bars(self, limit: int) -> Resp:
        return self._call("GET", "/v1/bars", params={"limit": limit})

    def post_prediction(self, envelope: dict) -> Resp:
        return self._call("POST", "/v1/predictions", json=envelope)

    def post_evidence(self, envelope: dict) -> Resp:
        return self._call("POST", "/v1/agent-events", json=envelope)
