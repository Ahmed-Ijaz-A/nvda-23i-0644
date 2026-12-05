# DECISIONS.md

Purpose: alternatives, risks, debugging and policy rationale (graded: justified decisions). Filled as work proceeds; D3 is filled at plan time.

## D1 Orchestration (in-process agent thread + training subprocess) — TODO justify
## D2 Model family, features, evaluation — TODO P3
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
## D5 Quality gate and promotion/rollback policy — TODO P3
## D6 Retrain sufficiency and blocked behavior — TODO P5
## D7 Alertmanager Slack secret injection — TODO P5
## D8 Durability and host risks — summary of PLAN.md section 4b
## Debugging log
## Risks that materialized
