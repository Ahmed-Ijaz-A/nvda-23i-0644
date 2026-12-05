#!/usr/bin/env bash
# Purpose: pre-replay checks run on the host: stack healthy, model ready, and MARKET_API_URL reachable from INSIDE the app container.
# Usage: bash scripts/preflight.sh [compose args...]
# Test the FAIL path: PREFLIGHT_EXEC_ENV="-e DATA_MODE=replay -e MARKET_API_URL=https://x.invalid" bash scripts/preflight.sh
set -uo pipefail
cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1
fail=0
ok()  { echo "PASS: $*"; }
bad() { echo "FAIL: $*"; fail=1; }

[ -f .env ] && ok ".env present" || bad ".env missing (scp it to the repo root, chmod 600)"
docker compose "$@" ps --status running --services 2>/dev/null | grep -qx app && ok "app container running" || bad "app container not running (docker compose up --build -d)"
code=$(curl -s -o /dev/null -w '%{http_code}' -m 5 http://localhost:8000/ready)
[ "$code" = 200 ] && ok "/ready 200" || bad "/ready returned $code"

# Reachability of the instructor API from inside the container (same network path the agent uses).
# Any HTTP status (even 401/404) proves reachability; only a transport error fails. The token is never printed.
out=$(docker compose "$@" exec -T ${PREFLIGHT_EXEC_ENV:-} app python - <<'P' 2>&1
import os, sys, httpx
u = os.environ.get("MARKET_API_URL", "").rstrip("/")
if os.environ.get("DATA_MODE") != "replay":
    print("SKIP DATA_MODE is not replay"); sys.exit(0)
if not u:
    print("FAIL MARKET_API_URL is empty"); sys.exit(1)
try:
    r = httpx.get(u + "/v1/session", timeout=10, headers={"Authorization": "Bearer " + os.environ.get("MARKET_API_TOKEN", "")})
    print(f"OK HTTP {r.status_code}" + (" (check token/SESSION_ID)" if r.status_code in (401, 403) else ""))
except Exception as e:
    print(f"FAIL {type(e).__name__}: cannot reach MARKET_API_URL from the container"); sys.exit(1)
P
)
case "$out" in
  OK*)   ok "MARKET_API_URL reachable from container: ${out#OK }";;
  SKIP*) echo "SKIP: ${out#SKIP } (reachability check only runs in replay mode)";;
  *)     bad "MARKET_API_URL unreachable from the app container: ${out#FAIL }. Check the URL, outbound HTTPS (security group egress / proxy) and DNS.";;
esac
curl -s -m 5 http://localhost:8000/agent/status >/dev/null && ok "/agent/status responds" || bad "/agent/status not responding"
[ $fail -eq 0 ] && echo "PREFLIGHT OK" || { echo "PREFLIGHT FAILED"; exit 1; }
