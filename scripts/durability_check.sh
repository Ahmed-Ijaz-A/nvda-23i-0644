#!/usr/bin/env bash
# Purpose: restart/down/up and assert state, model and receipts survive.
# Usage: bash scripts/durability_check.sh [compose args...]   (stack must already be up)
set -euo pipefail
cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1
dc() { docker compose "$@"; }
args=("$@")
wait_ready() {
  for _ in $(seq 1 90); do curl -fsS -m 3 http://localhost:8000/ready >/dev/null 2>&1 && return 0; sleep 2; done
  echo "FAIL: /ready not 200"; dc "${args[@]}" logs --tail 40 app; exit 1
}
snap() {  # model version | state rows | evidence line counts
  local v; v=$(curl -fsS -m 5 http://localhost:8000/agent/status | python -c "import sys,json;d=json.load(sys.stdin);print(d.get('model_version') or d.get('model',{}).get('model_version'))")
  local c; c=$(dc "${args[@]}" exec -T app python -c "import glob;print(sum(sum(1 for _ in open(f)) for f in glob.glob('/evidence/*.jsonl')))")
  local s; s=$(dc "${args[@]}" exec -T app python -c "import sqlite3,os;p='/state/agent.db';print(sqlite3.connect(p).execute('select count(*) from events').fetchone()[0] if os.path.exists(p) else 0)")
  echo "$v|$s|$c"
}
wait_ready; a=$(snap); echo "before:          $a"
dc "${args[@]}" restart app >/dev/null; wait_ready; b=$(snap); echo "after restart:   $b"
dc "${args[@]}" down >/dev/null; dc "${args[@]}" up -d >/dev/null; wait_ready; c=$(snap); echo "after down/up:   $c"
ok=1
for x in "$b" "$c"; do
  [ "${x%%|*}" = "${a%%|*}" ] || { echo "FAIL: model changed ${a%%|*} -> ${x%%|*}"; ok=0; }
  IFS='|' read -r _ s0 e0 <<<"$a"; IFS='|' read -r _ s1 e1 <<<"$x"
  [ "$s1" -ge "$s0" ] && [ "$e1" -ge "$e0" ] || { echo "FAIL: state/evidence shrank ($a -> $x)"; ok=0; }
done
dc "${args[@]}" ps
[ $ok -eq 1 ] && echo "DURABILITY OK: model, state and evidence survived restart and down/up" || exit 1
