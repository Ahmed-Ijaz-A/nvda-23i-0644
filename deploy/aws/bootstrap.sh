#!/usr/bin/env bash
# Purpose: one-time setup of an Ubuntu 24.04 EC2 instance: Docker Engine + compose plugin (enabled on boot), clone repo,
# then start the stack once the operator has uploaded .env. Contains no credentials; run as the default 'ubuntu' user.
# Usage: curl/scp this file to the instance, then: bash bootstrap.sh            (re-runnable)
set -euo pipefail
REPO_URL="${REPO_URL:-https://github.com/Ahmed-Ijaz-A/nvda-23i-0644.git}"
APP_DIR="${APP_DIR:-$HOME/nvda-23i-0644}"

# 0) 4 GB swap file (persists across reboots): a memory spike during image build/retrain slows down instead of OOM-killing
if ! swapon --show | grep -q /swapfile; then
  sudo fallocate -l 4G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
fi

# 1) Docker Engine + compose plugin from Docker's official apt repository (docs.docker.com/engine/install/ubuntu)
if ! command -v docker >/dev/null 2>&1; then
  sudo apt-get update -y
  sudo apt-get install -y ca-certificates curl git
  sudo install -m 0755 -d /etc/apt/keyrings
  sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  sudo chmod a+r /etc/apt/keyrings/docker.asc
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
    | sudo tee /etc/apt/sources.list.d/docker.list >/dev/null
  sudo apt-get update -y
  sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi
sudo systemctl enable --now docker containerd     # start on boot; containers use restart: unless-stopped
sudo usermod -aG docker "$USER" || true
DOCKER="docker"; groups | grep -qw docker || DOCKER="sudo docker"   # group applies on next login

# 2) Code + data (the data snapshot is in the repo's DVC remote; dvc pull restores data/nvda.csv)
[ -d "$APP_DIR/.git" ] || git clone "$REPO_URL" "$APP_DIR"
cd "$APP_DIR" && git pull --ff-only
if [ ! -f data/nvda.csv ]; then
  sudo apt-get install -y python3-venv
  python3 -m venv "$HOME/.dvcenv" && "$HOME/.dvcenv/bin/pip" install -q "dvc==3.*"
  "$HOME/.dvcenv/bin/dvc" pull
fi

# 3) .env must be uploaded by the operator (never stored in this script or the repo)
if [ ! -f .env ]; then
  echo "Upload .env first:  scp -i <key.pem> .env ubuntu@<public-dns>:$APP_DIR/.env   then re-run this script."; exit 2
fi
chmod 600 .env

# 4) Start + health check
$DOCKER compose up --build -d
for _ in $(seq 1 90); do curl -fsS -m 3 http://localhost:8000/ready >/dev/null 2>&1 && break; sleep 5; done
curl -fsS http://localhost:8000/ready && echo && $DOCKER compose ps
echo "Next: bash scripts/preflight.sh"
