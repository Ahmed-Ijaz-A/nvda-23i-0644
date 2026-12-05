"""Purpose: notification webhooks: SSRF blocking, HMAC signature, retry/disable, and isolation from submissions."""
import hashlib
import hmac
import json
import threading
import time

import pytest

from src.notify import safety, service
from src.notify.service import Notifier

PUBLIC = lambda host, port: ["93.184.216.34"]  # noqa: E731 - fake resolver: a public address


@pytest.mark.parametrize("url,reason", [
    ("http://example.com/h", "https_required"),
    ("https://127.0.0.1/h", "blocked_address"),
    ("https://[::1]/h", "blocked_address"),
    ("https://10.1.2.3/h", "blocked_address"),
    ("https://192.168.0.5/h", "blocked_address"),
    ("https://169.254.169.254/latest/meta-data", "blocked_address"),
    ("https://[::ffff:169.254.169.254]/x", "blocked_address"),
    ("https://user:pw@example.com/h", "invalid_host"),
    ("ftp://example.com", "https_required"),
])
def test_ssrf_literals_blocked(url, reason):
    assert safety.check_url(url) == (False, reason)


def test_hostname_resolving_to_private_is_blocked():
    assert safety.check_url("https://evil.example/h", resolve=lambda h, p: ["10.0.0.7"]) == (False, "blocked_address")
    # one private address among public ones is enough to refuse (mixed A records / rebinding tricks)
    assert safety.check_url("https://evil.example/h", resolve=lambda h, p: ["93.184.216.34", "169.254.169.254"])[0] is False
    assert safety.check_url("https://ok.example/h", resolve=PUBLIC) == (True, "ok")


def _notifier(tmp_path, post, clock=None):
    while not service._q.empty():
        service._q.get_nowait()
    return Notifier(str(tmp_path), check=lambda u: safety.check_url(u, resolve=PUBLIC), post=post,
                    clock=clock or time.time)


def test_subscribe_pings_and_deliveries_are_signed(tmp_path):
    got = []
    n = _notifier(tmp_path, lambda url, body, headers: got.append((body, headers)) or 200)
    code, sub = n.subscribe("https://hooks.example/a")
    assert code == 201 and len(sub["secret"]) == 64
    assert json.loads(got[0][0])["type"] == "ping"
    env = {"session_id": "s1", "event_id": "evt-0001", "probability_up": 0.6, "status": "PREDICTED"}
    service.enqueue(env)
    service.enqueue(env)  # identical retry returning 200 must not notify twice
    n.ingest(); n.deliver_due()
    assert len(got) == 2
    body, headers = got[1]
    assert json.loads(body) == env  # exact envelope
    expect = "sha256=" + hmac.new(sub["secret"].encode(), body, hashlib.sha256).hexdigest()
    assert headers["X-Signature"] == expect


def test_failed_ping_creates_no_subscription(tmp_path):
    n = _notifier(tmp_path, lambda *a: 500)
    assert n.subscribe("https://hooks.example/a") == (400, {"error": "test_ping_failed"})
    assert n.active_count() == 0


def test_retry_with_backoff_then_auto_disable(tmp_path):
    now = [1000.0]
    status = {"code": 200}
    n = _notifier(tmp_path, lambda *a: status["code"], clock=lambda: now[0])
    _, sub = n.subscribe("https://hooks.example/a")
    status["code"] = 503
    service.enqueue({"session_id": "s", "event_id": "e1"})
    n.ingest()
    attempts = 0
    for _ in range(10):
        attempts += n.deliver_due()
        now[0] += 100  # past any backoff
    assert attempts == 1 + service.MAX_RETRIES  # first try + 3 retries, then FAILED
    service.enqueue({"session_id": "s", "event_id": "e2"})
    n.ingest()
    for _ in range(10):
        n.deliver_due(); now[0] += 100
    assert n.active_count() == 0  # disabled after DISABLE_AFTER_FAILURES consecutive failures


def test_redirect_is_failure():
    import httpx
    t = httpx.MockTransport(lambda req: httpx.Response(302, headers={"Location": "http://169.254.169.254/"}))
    assert service._post("https://x.example/", b"{}", {}, transport=t) == 302  # not followed


def test_enqueue_never_blocks_or_raises():
    t0 = time.perf_counter()
    for _ in range(service._q.maxsize + 50):  # overflow drops notifications silently
        service.enqueue({"event_id": "x"})
    assert time.perf_counter() - t0 < 1.0
    while not service._q.empty():
        service._q.get_nowait()


def test_hanging_subscriber_does_not_delay_submissions(make_harness, tmp_path):
    from tests.test_agent_flow import run_session
    release, calls = threading.Event(), []

    def hang(url, body, headers):  # a subscriber that never answers (until the test ends)
        if b'"ping"' in body:
            return 200
        calls.append(1)
        release.wait(30)
        return 200

    n = _notifier(tmp_path / "n", hang)
    assert n.subscribe("https://slow.example/h")[0] == 201
    stop = threading.Event()
    threading.Thread(target=n.run_forever, args=(stop, 0.05), daemon=True).start()
    try:
        h = make_harness(n_events=3)
        t0 = time.perf_counter()
        run_session(h, 3)
        elapsed = time.perf_counter() - t0
        preds = h.received()["predictions"]
        for _ in range(40):
            if calls:
                break
            time.sleep(0.05)
        assert calls, "the notifier never picked up a delivery, so the test proves nothing"
        assert len(preds) == 3 and elapsed < 25  # notifier is stuck on its first delivery the whole time
    finally:
        release.set(); stop.set()
