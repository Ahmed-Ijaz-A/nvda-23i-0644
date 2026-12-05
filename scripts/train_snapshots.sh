#!/usr/bin/env bash
# Purpose: train one MLflow-logged run per DVC snapshot (data-v1, then data-v2) against the compose stack.
# Needs: docker compose up -d mlflow ; dvc on PATH (or DVC=...). Models go to the real `models` volume.
set -euo pipefail
DVC="${DVC:-dvc}"; out="$(mktemp -d)"; trap 'rm -rf "$out"' EXIT
for tag in data-v1 data-v2; do
  mkdir -p "$out/$tag"
  "$DVC" get . data/nvda.csv --rev "$tag" -o "$out/$tag/nvda.csv" -f -q
  git show "$tag:data/nvda.csv.dvc" > "$out/$tag/nvda.csv.dvc"
  echo "== training on $tag"
  MSYS_NO_PATHCONV=1 docker compose run --rm --no-deps -v "$(cd "$out/$tag" && (pwd -W 2>/dev/null || pwd)):/snap:ro" \
    -e DATASET_PATH=/snap/nvda.csv -e DVC_REV="$tag" app python -m src.training.train
done
