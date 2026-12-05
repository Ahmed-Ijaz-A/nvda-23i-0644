#!/usr/bin/env bash
# Purpose: rehearse a replay against the mock: malformed event, mid-run app restart, then print the evidence summary.
# Usage: scripts/mock_replay.sh [config-json]   (default: 6 events, event 3 malformed)
# Drift + Slack rehearsal: scripts/mock_replay.sh '{"n_events":30,"malform":{"5":"null_close"},"drift":{"from_event":8,"volume_mult":8},"poll_seconds":1,"deadline_seconds":60}'
set -euo pipefail
DC="docker compose -p nvda-mock -f compose.yaml -f compose.mock.yaml"
DEFAULT='{"n_events":6,"malform":{"3":"null_close"},"poll_seconds":1,"deadline_seconds":60}'
CFG="${1:-$DEFAULT}"
N="$(python -c "import json,sys;print(json.loads(sys.argv[1])['n_events'])" "$CFG")"
$DC up -d --build app mock-market prometheus alertmanager grafana >/dev/null 2>&1
wait_app() { for _ in $(seq 1 60); do [ "$(curl -s -o /dev/null -w '%{http_code}' localhost:8000/ready)" = 200 ] && return; sleep 2; done; echo "app not ready"; exit 1; }
wait_app
curl -s -X POST localhost:9000/_mock/config -H 'Content-Type: application/json' -d "$CFG" >/dev/null
sleep 3
for k in $(seq 1 "$N"); do
  curl -s -X POST localhost:9000/_mock/advance >/dev/null; sleep 3          # OPEN: agent should decide + submit
  if [ "$k" = 3 ]; then echo "-- restarting app after event $k"; $DC restart app >/dev/null 2>&1; wait_app; fi
  curl -s -X POST localhost:9000/_mock/advance >/dev/null; sleep 2          # CLOSED
done
curl -s -X POST localhost:9000/_mock/advance >/dev/null; sleep 5            # FINISHED: settle + drain evidence
for _ in $(seq 1 45); do curl -s localhost:8000/metrics | grep -q '^nvda_retrain_in_progress 1.0' || break; sleep 2; done  # let a retrain finish
sleep 20                                                                    # let Prometheus scrape + Alertmanager notify
echo "== mock received"; curl -s localhost:9000/_mock/received | python -c "
import sys,json
r=json.load(sys.stdin)
for p in r['predictions']: print(p['event_id'],p['status'],p['reason_code'],p['probability_up'] and round(p['probability_up'],4),p['model_version'])
print('prediction attempts',r['prediction_attempts'],'| evidence accepted',len(r['evidence']),'attempts',r['evidence_attempts'])
from collections import Counter; print(Counter(e['action'] for e in r['evidence']))"
echo "== app"; curl -s localhost:8000/agent/status; echo; curl -s localhost:8000/metrics | grep -E '^nvda_(predictions_total|data_validation|submission|prediction_latency_seconds_count)'
echo "== files in /evidence"; $DC exec -T app sh -c 'wc -l /evidence/*.jsonl; ls /evidence/snapshots | wc -l'
echo "== retrain/drift metrics"; curl -s localhost:8000/metrics | grep -E '^nvda_(model_retrains_total|drift_detected|retrain|rolling_brier|model_info|labels_matured)'
echo "== prometheus alerts"; curl -s localhost:9090/api/v1/alerts | python -c "
import sys,json
for a in json.load(sys.stdin)['data']['alerts']: print(a['labels']['alertname'],a['state'])"
echo "== alertmanager slack notifications"; curl -s localhost:9093/metrics | grep -E '^alertmanager_notifications_(total|failed_total)\{integration="slack"' | grep -v ' 0$'
