#!/usr/bin/env bash
# Purpose: clone fresh, dvc pull each data tag with no credentials, verify md5, train from the pulled data.
# Usage: scripts/verify_clean_clone.sh [repo-path-or-url]   (env DVC=path/to/dvc if not on PATH)
set -euo pipefail
REPO="${1:-.}"; DVC="${DVC:-dvc}"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
git clone -q "$REPO" "$tmp/c"; cd "$tmp/c"
for tag in data-v1 data-v2; do
  git checkout -q "$tag"; rm -f data/nvda.csv; "$DVC" pull -q
  want="$(grep -m1 md5 data/nvda.csv.dvc | awk '{print $3}')"; got="$(md5sum data/nvda.csv | cut -d' ' -f1)"
  [ "$want" = "$got" ] || { echo "FAIL $tag: md5 $got != $want"; exit 1; }
  echo "OK $tag rows=$(($(wc -l < data/nvda.csv)-1)) md5=$got"
done
if command -v docker >/dev/null 2>&1 && docker image inspect mlopsproj-app >/dev/null 2>&1; then
  MSYS_NO_PATHCONV=1 docker run --rm -v "$(pwd -W 2>/dev/null || pwd)/data:/data:ro" -e ROLL_NO=verify -e MODEL_DIR=/tmp/m \
    mlopsproj-app python -m src.training.train | python -c "import sys,ast;m=ast.literal_eval(sys.stdin.read());print('train OK',m['model_version'],'data_sha256',m['data_sha256'][:16],'md5',m['dataset_md5'])"
fi
