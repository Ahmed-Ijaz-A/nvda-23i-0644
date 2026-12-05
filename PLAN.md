# PLAN.md — NVDA Market Intelligence (roll 23I-0644, repo `nvda-23i-0644`)

Source of truth: [docs/ASSIGNMENT_SPEC.md](docs/ASSIGNMENT_SPEC.md) (student pack v2.0, unmodified copy). "§" below = spec section/heading. Anything not in the spec is marked **(assumption)**.
Budget: 240 min. This file is the initial plan (3 marks: "Initial plan in Git history"); evolution is recorded in the "Plan log" at the bottom.

## 1. Scope (own words)

Build a self-operating service, not a notebook. Offline mode trains on the supplied NVDA CSV; replay mode polls the instructor API, and for each OPEN event it fetches bars, validates them, checks drift, predicts P(next close > close) and submits exactly one prediction or abstention. Every action is traced locally and posted to `/v1/agent-events`. A drift/bias alert automatically triggers retraining; a candidate is promoted only if it passes fixed quality gates, otherwise the incumbent keeps serving. Everything runs from `docker compose up --build -d` with state on named volumes, monitored by Prometheus/Grafana/Alertmanager→Slack, tested with pytest, built and published by GitHub Actions. Offline never contacts the instructor API; replay never uses external market data. Not in scope: UI, Airflow, trading, GPUs. Kubernetes is a last-resort bonus (§ rubric: 5 marks max, 3+2).

## 2. Traceability table

Evidence files live in `evidence/` (exported) and the `evidence` named volume (live). "Cmd" is run from repo root.

| Rubric row (marks) | Concrete requirement | Lives in | Proof | 
|---|---|---|---|
| **Planning (10)** | | | |
| Initial plan in Git history (3) | This file committed first, before any code | `PLAN.md`, first commit | `git log --reverse` shows plan commit first |
| Justified decisions/risks (3) | Alternatives + rationale + risks | `DECISIONS.md`, §6 here | doc review |
| Incremental dev/debugging (2) | One commit per phase (§5), debug notes | git history, `DECISIONS.md` "Debugging log" | `git log --oneline` |
| Individualized exercise (2) | Answer + evidence in time | `challenge.md` | file + linked evidence |
| **Data pipeline (10)** | | | |
| Ingestion/normalization (3) | Filter `Name==NVDA` from supplied CSV (**assumption**, see A1), keep `date,open,high,low,close,volume`, sort, canonical dtypes | `src/data/loader.py` | `tests/test_data_quality.py::test_loader_*` |
| Validation (4) | Rules from §4 table: unique/chronological date, positive finite prices, low≤open,close≤high, volume nonneg integer; reject, never fabricate | `src/data/validation.py` | `tests/test_data_quality.py` (null close, dup date, neg volume, bad OHLC, NaN/inf, fractional volume) |
| Reproducible DVC versions (3) | Two tracked snapshots, hashes recorded, `dvc pull` works with no login | `.dvc/`, `data/*.dvc`, `dvc.yaml` | clean-clone `dvc pull && make train` → same `data_sha256` (`scripts/verify_clean_clone.sh`) |
| **ML (15)** | | | |
| Chronological leakage-safe design (5) | Features at t use only ≤t; label = close[t+1]>close[t] (ties DOWN); walk-forward/expanding split; last row unlabeled | `src/features.py`, `src/training/train.py` | `tests/test_leakage.py` (shift test: perturb future rows → features unchanged; last row has no label; trained_through ≤ as_of) |
| Model selection + OOS eval (4) | Compare baseline vs ≥1–2 CPU models by walk-forward Brier/log-loss/accuracy; justify | `src/training/evaluate.py`, MLflow, `DECISIONS.md` | MLflow run metrics + `evidence/model_manifest.json` |
| Valid predictions + replay skill (6) | 4 = valid timely predictions on clean events (coverage); 2 = Brier vs 60-label-UP-fraction baseline (§ rubric note) | `src/agent/*`, `src/training` | mock replay run; own Brier vs baseline printed by `scripts/replay_score.py` |
| **Model lifecycle (10)** | | | |
| MLflow real runs + lineage (4) | ≥2 real runs (initial, changed snapshot) with params, metrics, `data_sha256`, DVC rev, artifacts | `src/training/train.py`, `mlflow` service | MLflow UI/API export in `evidence/mlflow_runs.json` |
| Reloadable versioned model (3) | Versioned file in `models` volume, loaded at start, reload after promotion & restart | `src/training/registry.py` | `tests/test_promotion.py::test_reload_after_restart`; `docker compose restart app` evidence |
| Promotion/rollback gate (3) | Fixed gate constants; promote atomically; reject keeps incumbent; previous model retained for fallback | `src/training/promote.py`, `src/policy.py` | `tests/test_promotion.py` (pass→serve, fail→incumbent, corrupt candidate→fallback) |
| **DevOps (15)** | | | |
| Compose boot/network/persistence (6) | Services on one network, healthchecks, named volumes, restart policy | `compose.yaml` | `docker compose up --build -d && docker compose ps`; restart test keeps state |
| Actions tests + build (5) | On push: pytest, docker build | `.github/workflows/ci.yml` | green run URL in `evidence/ci.md` |
| Versioned image publish (2) | On main/tag: push `ghcr.io/<owner>/nvda-23i-0644:<sha>` + semver via `GITHUB_TOKEN` | `.github/workflows/ci.yml` | GHCR package page link |
| Config/secret hygiene (2) | `.env` ignored, no secrets in logs/traces/dashboards, no hardcoded dates/roll/paths | `.gitignore`, `src/config.py`, `.env.example` | `scripts/secret_scan.sh` (grep for token/webhook) + redaction test |
| **Agent (15)** | | | |
| Autonomous event/tool decisions + traces (6) | Policy loop picks tools (fetch/validate/drift/predict/submit/retrain) per event; trace each | `src/agent/loop.py`, `tools.py` | `evidence/agent_events.jsonl` from mock run; `tests/test_agent_flow.py` |
| Reliable authenticated submissions + idempotence (5) | Persist envelope before POST; attach receipt; retry same envelope on timeout/429/503; no re-decide after accept; 201/200/409 handling; never log token | `src/agent/client.py`, `state.py` | `tests/test_duplicates.py`, kill-and-restart test mid-event |
| Central evidence + replay completion (4) | POST `/v1/agent-events` for DRIFT_CHECK each event + failures/alerts/retrain/quality/promote; `agent_receipts.jsonl`; continue after FINISHED until evidence cutoff | `src/agent/evidence.py` | mock run: receipts file, evidence outbox drained |
| **Monitoring (15)** | | | |
| Prometheus metrics + Grafana panels (4) | All 6 required metrics + extras; dashboard: data quality, drift, submissions, latency, model lifecycle | `src/serving/metrics.py`, `monitoring/prometheus`, `monitoring/grafana` | `curl :8000/metrics`; Grafana screenshot `evidence/grafana.png`; panel queries return data |
| Alertmanager→Slack (3) | Alert rule on data-quality or drift; real delivery; redacted evidence | `monitoring/alertmanager`, `monitoring/prometheus/alerts.yml` | `evidence/slack_delivery.md` (redacted screenshot + Alertmanager log lines) |
| Drift detection + auto trigger (4) | Defined statistic/thresholds/min sample; DETECTED → RETRAIN_REQUESTED automatically | `src/drift.py`, `src/policy.py` | `tests/test_drift.py`; injected-drift mock run |
| Auto retrain, gate, deploy, fallback (4) | See lifecycle; blocked when insufficient labels, auto-resume | `src/training/*`, `src/agent/loop.py` | mock run shows one PROMOTE and one REJECT in `agent_events.jsonl` |
| **Testing (5)** | | | |
| Meaningful tests for required cases (4) | data quality, leakage, prediction contract, duplicates, promotion/fallback (§7) | `tests/` | `make test` |
| Passing on fresh build (1) | Tests run inside the image | `Makefile`, CI | `docker compose run --rm app pytest` on clean clone |
| **Prompts (5)** | `prompts.jsonl` per spec format + reflection | `prompts.jsonl`, `docs/AI_LOG.md` | §8 |
| **Bonus (5)** | K8s deployment + scaling — only if ≥30 min spare | `k8s/` (not created) | — |

## 3. Ambiguities & assumptions

| # | Question | Proposed default | Ask instructor? |
|---|---|---|---|
| A1 | The CSV on disk is `all_stocks_5yr.csv`: multi-ticker (`Name` column), 2013-02-08→2018-02-07, 1,259 NVDA rows, **not** "the complete NVDA CSV with exactly 6 columns" (§2, §4). Is it the intended file? Prices are pre-2021/2024-split and replay "continues after its final date" (§ Replay data) | Filter `Name=="NVDA"`, drop `Name`; train on **scale-free features only** (log returns, ratios, rolling z-scores) so a price-level jump to the adjusted basis cannot break the model | **Yes** — confirm file and adjustment basis |
| A2 | DVC "accessible storage or packaged cache" (§3): which, and how does evaluator pull? | Packaged cache committed in repo (`.dvc/cache` via git-tracked `dvc-store/` local remote) = guaranteed no-login pull; DagsHub public remote only as optional extra (DECISIONS D3) | Yes — confirm cache-in-repo counts |
| A3 | "Changed snapshot" for 2nd DVC version | same path `data/nvda.csv`; v1 = first ~80% of NVDA rows, v2 = full file (**assumption**; simulates new data arriving). Two git tags `data-v1`, `data-v2`, each tracked by DVC with its own md5 and each trained in its own MLflow run | No — document in DECISIONS |
| A4 | "Keeps working for a week" (user requirement, not in spec) | Survives: restarts, Docker Desktop restart, laptop sleep (resumes polling), log growth, disk; no date-dependent code; see §4b durability | n/a |
| A5 | Orchestration: in-process loop vs worker | **In-process agent thread inside the API process** + training in a **subprocess** (see A9). One image, one container, simplest | No |
| A6 | `model_sha256` / `data_sha256` / `trained_through` | `model_sha256` = SHA-256 of the exact serialized `model.joblib` bytes; `data_sha256` = spec reference `json.dumps(bars, sort_keys=True, separators=(',',':'), ensure_ascii=False, allow_nan=False)` over the **received** bars; `trained_through` = latest date of any close used incl. label (= date of t+1 for last labeled row t). Stored in `models/<version>/manifest.json` and mirrored to `evidence/model_manifest.json` | No |
| A7 | Retrain sufficiency & blocked behavior | Gate constants in `src/policy.py`: need ≥ `MIN_LABELS_TOTAL` (≈500) valid labeled transitions **and** ≥ `MIN_NEW_LABELS` (≈30) matured since last fit. Else log action `RETRAIN_REQUESTED` with outcome `BLOCKED_INSUFFICIENT_LABELS`, persist the pending request, and re-check on every matured label until met. Numbers tuned in P5, then frozen | No |
| A8 | Where evidence lives | Live on `evidence` named volume (`/evidence`); a `make export-evidence` copies manifests/logs (redacted) into repo `evidence/`. Raw snapshots stay in volume under `/evidence/snapshots/` (size small) and are also exported at final | No |
| A9 | Polling while training runs | Training = `multiprocessing`/`subprocess` child (separate process, no GIL contention); agent thread keeps polling; result handed back via file + state DB | No |
| A10 | Alertmanager doesn't expand env vars | Alertmanager docs list `slack_api_url_file` / `api_url_file` (checked in upstream `docs/configuration.md`, main branch). Compose entrypoint writes `$SLACK_WEBHOOK_URL` into a tmpfs file at start; config references the file. **Need to verify the pinned image tag supports it** (P5) | No |
| A11 | `.env.example` says "Add your documented drift and quality-gate configuration" but §Deployment says runtime settings must not override frozen criteria | Criteria are **code constants** (`src/policy.py`), justified in DECISIONS.md; `.env.example` only lists non-decision settings. Env overrides honored only when `DATA_MODE=offline` and `ALLOW_POLICY_OVERRIDE=1` (tests); ignored in replay | Yes (low priority) |
| A12 | `ROLL_NO` string: repo name uses `23i-0644`; spec examples use uppercase `22I-0123` | Use **`23I-0644`** in `.env`; confirm exact registered form since server matches identity (403 on mismatch) | **Yes** — critical |
| A13 | Prediction when snapshot is short (<enough history for features) | `ABSTAINED` + `INSUFFICIENT_DATA` | No |
| A14 | Which duplicate-date / repaired-bar policy | Latest snapshot authoritative for covered dates; keep separate "last known valid" history keyed by date; invalid current bar → `INVALID_DATA` abstention (never impute) | No |
| A15 | Event deadline short (default 90 s) vs slow work | Predict path must be <5 s: no training/MLflow calls on the hot path; model preloaded in memory | No |

## 4. Architecture

```
            ┌────────────── compose network "nvda" ──────────────┐
 .env ───►  │  app (FastAPI :8000 + agent thread)                │
 CSV  ───►  │   ├─ agent loop: poll → validate → drift → predict │──► instructor API (replay only)
 (DVC)      │   │             → submit → evidence outbox          │
            │   ├─ train subprocess (retrain/make train)         │──► mlflow:5000
            │   └─ /metrics /health /ready /prediction/latest    │
            │  volumes: state (SQLite), evidence (JSONL, snapshots),│
            │           models (versioned + manifest), mlflow     │
            │  mlflow  ◄─ runs/artifacts                          │
            │  prometheus ── scrape app:8000 ──► alertmanager ──► Slack
            │  grafana  ◄─ prometheus (provisioned dashboard)     │
            │  mock-market (profile "mock"; test tool only)       │
            └─────────────────────────────────────────────────────┘
```

Justification: one Python image keeps build/CI/compose small (fits ~1.5–2 GB RAM total: app ~0.5, mlflow ~0.4, prometheus ~0.15, grafana ~0.2, alertmanager ~0.05). Agent in-process avoids a second container and shared-state IPC; training isolated in a subprocess so polling never blocks (spec: "Poll even when training is running"). SQLite on a volume is the single source of truth for event state (`PENDING → DECIDED → SUBMITTED(receipt)`), written **before** each external call. Model-serving state = `models/current` pointer file → atomic rename on promotion; app reloads on start and after promotion. MLflow backend = SQLite + local artifact dir on its volume (no Postgres). MLflow is for tracking/lineage; the serving path reads the model file, not MLflow, so an MLflow outage cannot cause missed events.

Agent policy (not an LLM): per event a small state machine chooses tools: `FETCH → VALIDATE → (INVALID→ABSTAIN) → DRIFT_CHECK → (DETECTED→RETRAIN_REQUESTED async) → PREDICT → SUBMIT`. Drift (A7/P5): feature-distribution shift (PSI or KS on return/vol/volume windows) plus rolling Brier degradation on matured labels, each with a minimum sample size. Choice and thresholds go to DECISIONS.md.

### 4b. Durability ("must work a week later")

- **Restart/crash:** `restart: unless-stopped` on all services; startup is idempotent: read SQLite, resume any `DECIDED` but unsent envelope (resend identical), never re-decide an event that has a receipt, drain the evidence outbox.
- **Persistence:** named volumes `state`, `evidence`, `models`, `mlflow`, `prometheus-data`, `grafana-data`; evaluator's `docker compose down` must not use `-v`.
- **Healthchecks:** app `/health`; `/ready` only after model load; `depends_on: condition: service_healthy` where useful.
- **Bounded growth:** Docker `json-file` logging with `max-size`/`max-file`; Prometheus `--storage.tsdb.retention.time` and size cap; evidence JSONL append-only but tiny; raw snapshots stored once per event (≤750 rows).
- **Reproducibility:** pinned image tags (no `latest`), Python base pinned, `requirements.txt` produced by `pip-compile` with hashes or `uv pip compile` (P1), `dvc.lock`, fixed seeds.
- **No hardcodes:** dates from server only (never "+1 day"), paths via env, secrets via `.env`; Alertmanager secret via file (A10).
- **Model reload:** on start load `models/current`; on corrupt/missing → fall back to previous version, else `MODEL_UNAVAILABLE` abstentions and `/ready` 503.
- **Rebuild from scratch:** `git clone && dvc pull && make train && docker compose up --build -d`; verified by `scripts/verify_clean_clone.sh`.
- **Host risks & mitigations:** Windows sleep/hibernate stops polling → set power plan "never sleep" while plugged in and run `powercfg /change standby-timeout-ac 0` (check when replay is announced; **do not assume** a replay time); Docker Desktop restarts → containers have restart policy but Docker Desktop must auto-start (Settings → "Start Docker Desktop when you sign in"); WSL2 memory → cap via `.wslconfig` (e.g. 6–8 GB); Windows Update reboot → pause updates around replay; clock drift → rely on server `deadline_utc`, not local clock. **Cloud VM:** optional and not planned by default (extra ~20–30 min, needs payment details/tier terms I have **not verified**). Worth it only if you can't keep the laptop awake and online during the announced replay; decide at minute ~200. Replay is event-driven by the instructor ("released manually"), so a week-long uptime is a safety margin, not a spec requirement (**assumption**: replay is a short announced session).

### 4c. Mock instructor API (`mock_market/`, test tool only)

FastAPI app, Compose profile `mock`, never imported by `src/`. Implements §Shared contract: `GET /v1/session`, `GET /v1/bars?limit=`, `POST /v1/predictions`, `POST /v1/agent-events`. Features: scripted scenario file (JSON) defining phases WAITING→OPEN→CLOSED→…→FINISHED, `event_id`s, `deadline_utc`, `poll_seconds`, `evidence_deadline_utc`; bearer check (401), identity mismatch (403), schema errors (422), 429 with `Retry-After`, 503 flaps, 409 for stale/conflict, 201 new / 200 identical retry (store payload hash per `(session,roll,event)`), 413 for >64 KiB evidence; bars snapshots from a held-out slice of the dev CSV plus **injectors**: return shift, volatility ×k, volume ×k, malformed rows (null close, duplicate date, negative volume, bad OHLC), repaired earlier bar on next release, event change between `/session` and `/bars`. Control endpoint `POST /_mock/advance` (mock-only) so tests step time deterministically. Also writes what it received for assertions.

## 5. Timeline (240 min, walking skeleton first)

| Phase | Min | Do | Definition of done | Verify | Commit |
|---|---|---|---|---|---|
| P0 | 0–15 | Plan + scaffold (this) | PLAN/DECISIONS/skeleton committed | `git log` | `docs: initial plan, decisions skeleton, repo scaffold` |
| P1 | 15–50 | **Walking skeleton**: NVDA loader, minimal features, logistic baseline, save model+manifest, FastAPI `/health /ready /prediction/latest`, Dockerfile, compose with `app`, `make train/up` | `docker compose up --build -d` → `/ready` 200, `/prediction/latest` 404 before first attempt | `curl localhost:8000/ready` | `feat: walking skeleton data->train->api->compose` |
| P2 | 50–75 | Validation module + DVC (two snapshots, remote/cache) + data & leakage tests | tests green; clean-clone `dvc pull` works | `make test && scripts/verify_clean_clone.sh` | `feat: validation, dvc snapshots, data/leakage tests` |
| P3 | 75–100 | Proper features, walk-forward eval, model choice, MLflow service + 2 runs, manifest, promotion gate + tests | MLflow shows 2 runs w/ data hash; promote/reject tests pass | `make train && pytest tests/test_promotion.py` | `feat: mlflow lineage, eval, promotion gate` |
| P4 | 100–140 | Mock API; agent loop; SQLite state; prediction contract; idempotent submit/retry; evidence JSONL + central evidence + receipts | Mock replay end-to-end; kill/restart mid-event yields 1 accepted record | `make mock-replay` | `feat: replay agent, mock market, idempotent submission` |
| P5 | 140–170 | Metrics (6 required + extras), Prometheus, Grafana dashboard, drift + auto retrain (+blocked/resume), Alertmanager→Slack | Injected drift → alert in Slack, retrain, PROMOTE and a forced REJECT in trace | `make mock-replay SCENARIO=drift` | `feat: monitoring, drift, auto-retrain, slack alert` |
| P6 | 170–185 | GitHub Actions (test+build, GHCR on main), repo push | green run, package visible | Actions URL | `ci: tests, build, ghcr publish` |
| P7 | 185–200 | Durability pass: restart tests, healthchecks, log bounds, secret scan, exports | `docker compose restart`/`down`/`up` keeps state | `scripts/durability_check.sh` | `chore: durability and hygiene` |
| P8 | 200–220 | **Reserve: individualized exercise** (`challenge.md`; it is issued during the lab — if it arrives earlier, take it earlier and shift) | answered with evidence | file | `docs: challenge.md` |
| P9 | 220–240 | README, DECISIONS finalize, evidence export, `submission.json`, prompts reflection, tag, submit URL+SHA | fresh-clone boot passes | `scripts/verify_clean_clone.sh` | `docs: final readme, evidence, submission` |

**Cut-line (drop in this order if behind):** 1) Kubernetes (never start) → 2) cloud VM → 3) DagsHub extra remote → 4) Grafana polish beyond 5 core panels → 5) second model family (keep baseline + one) → 6) GHCR semver tags (keep sha tag) → 7) extra metrics. **Never cut:** idempotent submission, central evidence endpoint, Slack delivery, promotion gate with fallback, tests for the 5 required cases, plan commit.

## 6. Risks & mitigations

| Risk | Mitigation |
|---|---|
| Spec/contract misread | Quote spec; contract tests built from §Shared contract examples verbatim |
| Dataset ≠ expected (A1) / price-level jump | Scale-free features; ask instructor early |
| Spend too long on model quality | Fixed 25-min box; baseline + one model; skill is only 2 marks |
| Missed deadline (90 s) | Hot path preloaded, no MLflow/disk-heavy work; latency histogram |
| Duplicate/conflicting submission | Persist-before-send, one decision per event in SQLite unique key |
| Retraining blocks polling | Subprocess; agent thread never joins training |
| Alertmanager secret injection fails | File-based `api_url_file`; fallback: render config at build-time into volume (not committed) |
| Slack webhook leak | Only in `.env`; redact in traces; `secret_scan.sh` |
| Windows/Docker host failure | §4b mitigations; document in README limitations |
| Over-engineering | Ponytail rules: one image, SQLite, no extra services |
| No instructor API in dev | Mock built from contract; stated as assumption in README |
| GHCR publish fails (permissions) | `permissions: packages: write`, lowercase repo name; check early in P6 |

## 7. Test plan (pytest, `tests/`)

| File | Cases |
|---|---|
| `test_data_quality.py` | valid CSV passes; null close, duplicate date, unsorted dates, negative/fractional volume, high<low, open outside range, NaN/inf, non-positive prices → rejected (not repaired); NVDA filter |
| `test_leakage.py` | label = next close > close, tie→DOWN; last row unlabeled; features at t unchanged when rows >t are perturbed; train/val split strictly chronological; `trained_through ≤ as_of`; scaler fit on train only |
| `test_prediction_contract.py` | envelope keys/types vs spec example; direction = UP iff p>0.5; p finite in [0,1]; ABSTAINED has null direction/prob and valid reason_code; sha256 lowercase hex 64; `data_sha256` matches reference serialization; canonical-JSON golden vector |
| `test_duplicates.py` | repeated poll of same event → one decision; restart after DECIDED resends identical payload; 200 on identical retry keeps original receipt; 409 handled without blind retry; duplicate dates in snapshot; repaired bar replaces earlier (no blind append); evidence_id uniqueness |
| `test_promotion.py` | better candidate promoted and served after reload; worse candidate rejected, incumbent unchanged; corrupt candidate → fallback to previous; blocked retrain (insufficient labels) recorded and resumes; atomic pointer swap |
| `test_drift.py` | no-drift stable; injected shift detected only above min sample; malformed data does not count as drift |
| `test_agent_flow.py` | mock scenario end-to-end: phases, 429 Retry-After, 503 retry within deadline, event change between `/session` and `/bars` |

Gate: `make test` runs inside the image (`docker compose run --rm app pytest -q`).

## 8. AI usage log convention (`prompts.jsonl`)

JSON Lines, one object per substantive AI turn, keys exactly: `id` (`P001`…), `timestamp_utc`, `tool`, `task`, `prompt`, `response` (or path to redacted transcript under `docs/transcripts/`), `parent_id`, `decision` (accepted/rejected/modified + why), `verification` (command + observed result), `evidence_ref` (commit/file/test). Rules: log failures and follow-ups too; redact tokens/webhooks/personal data; no hidden reasoning; append at the end of each phase (not retroactively invented); final `docs/AI_LOG.md` reflection: what AI got wrong, how I caught it. This session's planning prompts are P001+.

## Plan log (evolution)

- P0: initial plan written from the full spec; old tutorial scaffold (Airflow/k8s/notebooks/serving) removed, backed up outside the repo.
- P1: walking skeleton built; v1 model reloads after restart.
- P2: DVC remote is a git-tracked local store (dvc-store/); needed `dvc-store/** -text` in .gitattributes because Windows autocrlf corrupted blobs on clone (md5 mismatch). Verified by scripts/verify_clean_clone.sh.
- P3: MLflow server in its own pinned image, client is mlflow-skinny; bootstrap promotion rule added (DECISIONS D5). Ran well past its 25-minute box because Docker downloads were ~300 kB/s.
- P4: agent loop, SQLite state/outbox, idempotent submit, JSONL traces, mock + Docker rehearsal (scripts/mock_replay.sh).
- P5: drift detector (empirical-null design after measuring a textbook KS test at 24% false alerts on real NVDA), auto-retrain subprocess with blocked/resume, Grafana 12.4.16 (13.3.2 could not render panels), full-stack Docker rehearsal with real Slack delivery. Running ~45 min over plan cumulatively; remaining: CI/GHCR (P6), durability (P7), challenge, final docs.
- P6: GitHub Actions: pytest, image build, tests rerun in the image, GHCR publish on main (run 47498269368 green). Earlier runs failed on the previous workflow version.
- P7: secret scan, durability check (restart and down/up keep model, SQLite state and evidence; run against both the mock replay stack and the offline main stack), evidence export; D8 host risks filled in. P8 (cloud) cut, as planned at the cut-line.
- P9: README, submission.json, prompts.jsonl built from the actual transcript, docs/AI_LOG.md reflection, replay_score.py for the published scoring rule. challenge.md waits for the exercise to be issued.
