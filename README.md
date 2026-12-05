# NVDA Market Intelligence (nvda-23i-0644)

A self-operating service that predicts `P(next close > close)` for NVDA. In replay mode it polls the instructor's market API, decides which tool to run for each event, submits one prediction or abstention per event, and sends lifecycle evidence. It watches for data and performance drift, retrains on its own when drift appears, and promotes a new model only when that model passes a fixed quality gate.

- Spec: [docs/ASSIGNMENT_SPEC.md](docs/ASSIGNMENT_SPEC.md)
- Plan and its evolution: [PLAN.md](PLAN.md)
- Alternatives, thresholds, risks and the debugging log: [DECISIONS.md](DECISIONS.md)
- Exported evidence: [evidence/](evidence/)
- AI log: [prompts.jsonl](prompts.jsonl) and [docs/AI_LOG.md](docs/AI_LOG.md)

## Live deployment (AWS EC2, for evaluation)

The service runs on EC2 at Elastic IP `13.237.114.143`. All links are plain http and need no login:

| What | Link |
|---|---|
| Agent status | http://13.237.114.143:8000/agent/status |
| Readiness / served model | http://13.237.114.143:8000/ready |
| Latest prediction | http://13.237.114.143:8000/prediction/latest |
| Prometheus metrics (raw) | http://13.237.114.143:8000/metrics |
| Notification page | http://13.237.114.143:8000/notify |
| Grafana dashboard | http://13.237.114.143:3000/d/nvda-ops |
| MLflow | http://13.237.114.143:5000 |
| Prometheus alerts | http://13.237.114.143:9090/alerts |
| Alertmanager | http://13.237.114.143:9093 |

Deployment steps are in [deploy/aws/RUNBOOK_AWS.md](deploy/aws/RUNBOOK_AWS.md). The instance runs in offline mode until the instructor announces the replay, then switches to replay mode with a configuration-only change.

## Quickstart

You need Docker with Compose v2, plus `git` and `dvc` to fetch the data.

```bash
git clone https://github.com/Ahmed-Ijaz-A/nvda-23i-0644 && cd nvda-23i-0644
dvc pull                       # data/nvda.csv from the committed local remote dvc-store/ (no account needed)
cp .env.example .env           # set ROLL_NO, SLACK_WEBHOOK_URL; DATA_MODE=offline for development
docker compose up --build -d   # app, mlflow, prometheus, alertmanager, grafana
curl localhost:8000/ready      # {"ready":true,"model_version":"nvda-..."}
```

On first boot with no model, the app trains one from `DATASET_PATH` before it reports ready.

| URL | What |
|---|---|
| http://localhost:8000 | `/health`, `/ready`, `/prediction/latest`, `/agent/status`, `/metrics` |
| http://localhost:5000 | MLflow (runs, artifacts, lineage) |
| http://localhost:9090 | Prometheus (`/alerts`) |
| http://localhost:9093 | Alertmanager |
| http://localhost:3000 | Grafana dashboard "NVDA ops" (anonymous viewer; admin password from `GRAFANA_ADMIN_PASSWORD`) |

## Configuration

Configuration lives in `.env` only and is never committed (see [.env.example](.env.example)). The same `docker compose up --build -d` command serves both modes; only `DATA_MODE` changes.

| Key | Notes |
|---|---|
| `ROLL_NO` | Required. Kept as a string, so leading zeroes are preserved. |
| `DATA_MODE` | `offline`: serves from the CSV and needs no credentials. `replay`: starts the agent. In replay mode, a missing `MARKET_API_URL`, `MARKET_API_TOKEN` or `SESSION_ID` stops startup with a clear error. |
| `DATASET_PATH` | `/data/nvda.csv` (`./data` is mounted read-only). |
| `POLL_SECONDS` | Fallback poll interval. The server's `poll_seconds` takes precedence when present. |
| `BARS_LIMIT` | 1–1500, default 750. |
| `EVIDENCE_PATH` | `/evidence` (named volume). |
| `SLACK_WEBHOOK_URL` | Runtime secret. Alertmanager reads it from a file written at container start, so it never appears in a committed config. |

Drift thresholds, quality-gate criteria and retraining rules are frozen in source ([src/policy.py](src/policy.py)) and justified in DECISIONS.md D4–D6. They cannot be set at runtime.

## Architecture

```
            instructor API (replay)                     Slack
                   │  bearer token                        ▲
   ┌───────────────▼────────────────┐   /metrics   ┌──────┴──────┐
   │ app (FastAPI + agent thread)   │◄─────────────│ prometheus  │──► alertmanager
   │  poll /v1/session → decide:    │              └──────┬──────┘
   │  warmup | fetch→validate→drift │                     ▼
   │  →predict|abstain→submit       │                  grafana
   │  retrain subprocess → gate     │──runs/artifacts──► mlflow
   └──┬──────────┬─────────┬────────┘
   state(SQLite) evidence  models (versioned + current.json pointer)   ← named volumes
```

- **Agent** ([src/agent/loop.py](src/agent/loop.py)):
  - Acts on the server phase: WAITING means warm up, OPEN means process the event, FINISHED means settle and drain.
  - Each event runs fetch, then validate (abstaining with `INVALID_DATA` on bad bars), then the drift check, then predict, then submit. Each step is written to `agent_events.jsonl` and delivered to `/v1/agent-events` through a SQLite outbox.
- **Submissions:** the agent persists each envelope before sending it, resends the identical envelope on retry, and records the receipts. 401/403/409/422 are terminal. 429, 503 and transport errors retry with Retry-After until the deadline.
- **Restart safety:** after a restart the agent resumes from SQLite state.
- **Model reload:** `/ready` and predictions follow the atomic `current.json` pointer. The previous version is kept for fallback.

## Training

```bash
make train            # = docker compose run --rm --no-deps app python -m src.training.train
bash scripts/train_snapshots.sh   # trains on DVC tags data-v1 then data-v2 (shows gate reject/promote)
```

- **Setup:** 8 causal features ([src/features.py](src/features.py)). The label is next close > close, with ties counted as DOWN, and no label across calendar holes longer than 4 days.
- **Model selection:** expanding-window walk-forward over logistic regression (C=0.1 and C=1) and HistGradientBoosting (depth 3) on the first 80%. The last 20% is held out for the gate.
- **Gate** ([src/training/promote.py](src/training/promote.py)): finite metrics, at least 60 holdout rows, Brier ≤ the 60-label baseline, and Brier ≤ the incumbent's Brier on the same rows.
- **Runs and records:** every run is logged to MLflow (params, metrics, model artifact, data hash, DVC revision). The manifest ([evidence/model_manifest.json](evidence/model_manifest.json)) records model path, version, sha256, training cutoff, data sha256, DVC revision, MLflow run ID and validation metrics. Promotions and rejections are appended to [evidence/promotions.jsonl](evidence/promotions.jsonl).

## DVC

- `data/nvda.csv.dvc` tracks the NVDA rows of the development CSV.
- Tags: `data-v1` (first 80%, 1007 rows, md5 `41d3fbba…`) and `data-v2` (full file, 1259 rows, md5 `17eca3c1…`).
- The remote is `dvc-store/`, committed to the repo, so `dvc pull` and `dvc get . data/nvda.csv --rev data-v1` work from a fresh clone without credentials. DECISIONS D3 explains why.
- `scripts/verify_clean_clone.sh` checks the round trip.

## Monitoring

- **Prometheus metrics:** `nvda_*` metrics (predictions, abstentions, validation failures, submission outcomes, latency, drift statistic and flag, rolling Brier, retrains, model info). They are scraped every 15 s.
- **Alerts** ([monitoring/alerts.yml](monitoring/alerts.yml)): `NvdaDataValidationFailure` and `NvdaDriftDetected`. Both route Alertmanager → Slack, with resolve notifications.
- **Grafana:** the dashboard is provisioned from [monitoring/grafana/dashboards/nvda.json](monitoring/grafana/dashboards/nvda.json). Screenshot: [evidence/grafana.png](evidence/grafana.png). Panel queries and alert history are in [evidence/p5_rehearsal/](evidence/p5_rehearsal/).

## Testing

```bash
make test             # = docker compose run --rm --no-deps app pytest -q   (61 tests)
bash scripts/mock_replay.sh       # full replay rehearsal against the local mock API (malformed event + mid-run restart)
bash scripts/durability_check.sh  # restart and down/up keep model, state, evidence
bash scripts/secret_scan.sh       # fails on tracked tokens/webhooks
```

- **What the tests cover:** data quality, leakage (features ignore future rows, no label across calendar holes), the prediction contract and canonical hash, duplicate and idempotent submission, retry rules, gate promote, reject and corrupt-pointer fallback, drift detection and no false alarm on stable data, and an end-to-end agent run against the mock. The agent run includes an outage and a drift → blocked → resumed retrain.
- **CI:** [.github/workflows/ci.yml](.github/workflows/ci.yml) runs the tests on every push, builds the image, reruns the tests inside it, and publishes `ghcr.io/ahmed-ijaz-a/nvda-23i-0644` on `main`. See [evidence/ci.md](evidence/ci.md).

## Replay operation (unattended)

1. In `.env`, set `DATA_MODE=replay` and the instructor's `MARKET_API_URL`, `MARKET_API_TOKEN` and `SESSION_ID`. These are configuration-only changes.
2. Run `docker compose up --build -d`, then confirm `curl localhost:8000/agent/status` shows `WAITING` or `PROCESSING`.
3. Leave the machine awake and on power (DECISIONS D8). No per-event action is needed.
4. Afterwards, run `bash scripts/export_evidence.sh` to copy redacted logs and the current manifest into `evidence/`. Then run `python scripts/replay_score.py evidence/live/predictions.jsonl <bars.csv>` to compute coverage, accuracy and Brier against the published baseline.

## Optional: "Get notified" webhooks

`GET /notify` serves a static page with a subscribe popup. The API behind it:
- `POST /subscriptions` with `{"url": "https://..."}` returns 201 `{id, secret}`. The secret is shown once.
- `DELETE /subscriptions/{id}` returns 204.

After each new **accepted** prediction, subscribers receive a POST whose body is the exact prediction envelope. The header `X-Signature: sha256=<HMAC-SHA256(secret, raw body)>` lets them verify it.

- **Isolation:**
  - The agent only does a non-blocking in-memory `put_nowait` after a receipt.
  - Persistence (`/state/notify.db`, separate from the agent DB), DNS and HTTP all run on a separate notifier thread.
  - A hanging subscriber cannot delay submissions, and a test covers this.
  - `NOTIFY_ENABLED=false` turns the feature off.
- **Safety** ([src/notify/](src/notify/)):
  - Only https URLs are accepted. Every resolved address must be public: loopback, private, link-local, `169.254.169.254` and IPv4-mapped forms are blocked. The check runs again at every send.
  - No redirects, 5 s timeout, 3 retries with 2/4/8 s backoff.
  - A subscription is disabled after 5 consecutive failed attempts. Active subscriptions are capped at 20, and subscribing is rate-limited to 5 per IP per 10 min.
  - A signed test ping is sent on subscribe, and the subscription is created only if the ping returns 2xx.
  - Logs show subscription id and hostname only, never URLs or secrets.
- **Metrics:** `nvda_notify_deliveries_total{outcome="ok|failed"}` and `nvda_notify_subscriptions_active`.
- **Known limits:**
  - DNS is checked just before the connection rather than pinned, so a fast DNS-rebinding attacker could still race it.
  - Notifications still in the in-memory queue are lost if the container dies before the notifier persists them, about 1 s.
  - Secrets are stored in plaintext in the state volume, because they are needed to sign.
  - There is no auth on `DELETE`; the 128-bit random id acts as the capability.

## Cloud deployment (optional)

See [deploy/aws/RUNBOOK_AWS.md](deploy/aws/RUNBOOK_AWS.md) and [deploy/aws/bootstrap.sh](deploy/aws/bootstrap.sh) for Ubuntu 24.04 on EC2. Before a replay, run `bash scripts/preflight.sh`. It checks stack health and that `MARKET_API_URL` is reachable from inside the app container.

## Limitations

- **Uncertainty:** daily direction is close to a coin flip. On the holdout the v1 model scored Brier 0.2508, against 0.2464 for the 60-label baseline. That is no skill, and the model is not claimed to have any. Its probabilities sit close to 0.5.
- **Data availability:** the model uses daily OHLCV from one adjusted source. It has no news, intraday, options or macro data. Labels mature one session late, so performance drift is detected with at least about 30 sessions of lag, and retraining needs at least 20 new labels.
- **Drift:** the detector flags shifts in volume, return, volatility and range against a calibrated null. It cannot tell a regime change from a short shock, and a retrained model may still not beat the incumbent.
- **Operations:** the service runs on one Windows host with Docker Desktop. Sleep, reboot or a network loss means missed events, with no failover.
- **No guarantee of returns:** this is a coursework system, not investment advice. Do not trade on its output.
