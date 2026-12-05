#!/usr/bin/env bash
# Purpose: copy redacted manifests/logs from the evidence volume into repo evidence/.
# Usage: bash scripts/export_evidence.sh [compose args...]   e.g. -p nvda-mock -f compose.yaml -f compose.mock.yaml
set -euo pipefail
cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1
dc() { docker compose "$@"; }
out=evidence/live; mkdir -p "$out"
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
dc "$@" cp app:/evidence/. "$tmp/" 2>/dev/null || true
for f in predictions.jsonl agent_receipts.jsonl agent_events.jsonl; do
  # Redact anything that could be a credential before it lands in git.
  [ -f "$tmp/$f" ] && sed -E 's#hooks\.slack\.com/[^"]*#hooks.slack.com/<redacted>#g; s#(Bearer )[^" ]+#\1<redacted>#g' "$tmp/$f" > "$out/$f"
done
# Current model manifest (the one being served).
ver=$(dc "$@" exec -T app python -c "import json;print(json.load(open('/models/current.json'))['version'])")
dc "$@" exec -T app cat "/models/$ver/manifest.json" > evidence/model_manifest.json
dc "$@" exec -T app sh -c 'cat /models/promotions.jsonl 2>/dev/null' > evidence/promotions.jsonl || true
echo "exported to $out (serving $ver)"; ls -la "$out"
bash scripts/secret_scan.sh
