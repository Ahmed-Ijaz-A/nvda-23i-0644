# DECISIONS.md

Purpose: alternatives, risks, debugging and policy rationale (graded: justified decisions). Filled as work proceeds; D3 is filled at plan time.

## D1 Orchestration (P4): one in-process agent thread (+ training subprocess in P5)
Alternatives: separate worker container (extra image, IPC for shared state, a second thing to keep alive) vs. in-process thread. Chosen: a daemon thread started by the API's lifespan when `DATA_MODE=replay`; offline never creates it, so offline cannot contact the instructor API. Training will run as a subprocess (P5) so polling is never blocked.
Decision protocol per OPEN event: (1) `/v1/session`, (2) `/v1/bars`, discard and re-poll if session/event/as_of differ, (3) archive the raw snapshot, (4) validate, (5) drift check, (6) predict or abstain, (7) `INSERT OR IGNORE` the exact envelope into SQLite (primary key session+event = at most one decision), (8) POST it; on timeout/429/503 resend the *stored* envelope until the deadline, on 401/403/409/422 stop (no blind retry). A restart finds any `DECIDED` row and resends it unchanged. Central evidence is queued in a SQLite outbox and drained only after the prediction path, so uploads never delay a forecast.
Choices worth knowing: any invalid row in a snapshot abstains the event with `INVALID_DATA` (we never repair or impute; clean rows are still kept in the history table, latest snapshot authoritative per date); a poll failure is logged once per distinct failure, not once per poll (found when an outage wrote 217 identical lines in a rehearsal); labels are settled only when the target bar is visible in a valid snapshot.
## D2 Model family, features, evaluation (P3)
- **Task:** P(next close > close). Features (8, all scale-free, past-only): 1/5/10-day log return, 10-day return volatility, log volume vs 20-day mean, (high-low)/close, (close-open)/open, close position in the day's range. Scale-free so a price-level jump (split-adjustment basis, PLAN A1) cannot shift inputs.
- **Candidates:** logistic regression (C=0.1, C=1) and a small HistGradientBoosting (depth 3). Chosen by mean **expanding-window walk-forward Brier** on the older 80% of labeled rows only; the newest 20% is a never-fitted holdout (HOLDOUT_FRAC). Brier because the replay score is Brier vs a prior-fraction baseline.
- **Result (honest):** logistic C=0.1 wins selection; holdout Brier 0.2444 vs baseline 0.2465 on v2 (accuracy 0.56), 0.2508 vs 0.2464 on v1. Daily direction has very little signal; we expect roughly baseline-level skill and report it as such. Gradient boosting was worse (overfits ~1000 rows).
- **Serving model** is refit on every labeled row after selection and gating; the gate judges the pre-holdout fit (so the holdout is honest) while the served file adds the holdout rows. `trained_through` is the date of the last close used, including labels.
## D3 DVC hosting (decided at plan time; facts checked 2026-12-05)

Requirement: evaluator runs `dvc pull` with **no personal login**; two snapshots (initial `data-v1`, changed `data-v2`); hashes feed MLflow params, `data_sha256`, and the model manifest.

| Option | Facts checked | No-login pull? | Verdict |
|---|---|---|---|
| (a) DagsHub remote | Pricing page: free plan lists "Unlimited public repositories", "20GB of DagsHub Storage"; S3-compatible endpoint `https://dagshub.com/api/v1/repo-buckets/s3/<user>` per its storage docs | **Unverified** (must test from a clean machine with a public repo; push needs my token) | Optional extra after P2 |
| (b) S3-compatible free-tier bucket | AWS S3 pricing page fetched but gave no usable free-tier terms; **not verified** | Only if bucket public-read via DVC `http` remote; otherwise credentials needed | Not chosen |
| (c) Google Drive | DVC docs: needs OAuth browser login or a service account with your own GCP project | **No** (evaluator would need credentials) | Rejected |
| (d) Packaged cache in repo | CSV is ~tens of KB for NVDA only; DVC local remote directory `dvc-store/` committed to Git (or `.dvc/cache`) | **Yes**, `git clone && dvc pull` works offline | **Chosen (guaranteed fallback)** |

Plan: `dvc init`; `dvc remote add -d packaged ./dvc-store`; track `data/nvda.csv` (v1), commit + tag `data-v1`; extend to v2, commit + tag `data-v2`. `src/data/loader.py` computes `data_sha256` (canonical bars JSON, per spec) and also records the DVC md5 from `data/nvda.csv.dvc`; MLflow logs both plus the git tag; `models/<version>/manifest.json` stores `dvc_rev`, `dataset_md5`, `data_sha256`. Proof: `scripts/verify_clean_clone.sh`. Raw multi-ticker source CSV is never committed; only the filtered NVDA file (see PLAN A1).
## D4 Drift statistic, thresholds, min samples — TODO P5
## D5 Quality gate and promotion/rollback policy (P3; constants in src/policy.py, frozen)
A candidate is promoted only if ALL hold on the same chronological holdout rows: finite metrics; at least MIN_HOLDOUT=60 labels; Brier <= prior-fraction baseline Brier; Brier <= incumbent Brier - MIN_IMPROVEMENT(0). The incumbent is scored from its stored artifact, so it may have seen part of the holdout; that favors the incumbent, i.e. the gate is conservative. An identical artifact (same sha) is rejected as "identical to incumbent".
**Bootstrap exception:** with no incumbent there is no fallback and an empty service would abstain every event (zero coverage), so the best walk-forward candidate is served; the baseline check is still computed and logged (`bootstrap: true`). Later candidates face the full gate.
Promotion = atomic rename of `current.json`; the old pointer is kept as `previous`; `load_current` falls back to `previous` if the current file is missing or fails its sha256 check. Every decision is appended to `promotions.jsonl` with criteria and measured values.
**Observed on real data:** v1 promoted (bootstrap, Brier 0.2508 > baseline 0.2464, reported). v2 rejected: Brier 0.2444 beat the baseline but not the incumbent's 0.2435 on the same rows, so the incumbent keeps serving (`evidence/promotions.jsonl`, `evidence/mlflow_runs.json`).
## D6 Retrain sufficiency and blocked behavior — TODO P5
## D7 Alertmanager Slack secret injection — TODO P5
## D8 Durability and host risks — summary of PLAN.md section 4b
## Debugging log
## Risks that materialized

- P3: `pip install mlflow` into the app image hung in dependency resolution against the pinned pandas/numpy; fixed by `mlflow-skinny==3.18.0` in the app (client) and a separate pinned server image. MLflow 3.18 server rejected `Host: mlflow:5000` (403 Invalid Host header) until `--allowed-hosts` was set. A first-model rejection would have left nothing to serve, which led to the bootstrap rule (D5).
- P4: the mock cleared its own state before validating a bad config, so one malformed request left every later call as HTTP 500 (found in the first Docker rehearsal; fixed to validate first). Bash `${1:-{...}}` split my JSON default; use a separate variable.
