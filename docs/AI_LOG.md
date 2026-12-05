# AI usage reflection

Tool: Claude Code (Claude Opus) inside VS Code, used for planning, code, tests, Docker and debugging. The full interaction log is in [../prompts.jsonl](../prompts.jsonl), one entry per substantive prompt, with the decision, the verification and a commit or file reference. Prompts were phase-scoped (P0–P9, as in PLAN.md) and carried fixed constraints: no invented spec facts, assumptions marked as such, placeholders instead of secrets, and no Airflow, UI or Kubernetes.

## What the AI got wrong, and how each mistake was caught

| # | AI output | How it was caught | Correction |
|---|---|---|---|
| 1 | Drift test using a textbook KS p-value | Measured on the real NVDA history: it flagged 24% of days | Z and log-ratio statistics against an empirical 99th-percentile null with a 1.25 margin. Measured afterwards: about 1.5% false-alert days, and a volume ×3 shift detected in about 8 days (D4) |
| 2 | Drift unit test checked a bar 100 days after the shift | It passed for the wrong reason: by then the baseline had absorbed the shift | The test now checks 10 days after onset |
| 3 | DVC remote committed with default line endings | `scripts/verify_clean_clone.sh` on a fresh Windows clone reported "missing cache files" | `.gitattributes dvc-store/** -text`; history rebuilt before tagging |
| 4 | `pip install mlflow` in the app image | The build hung in dependency resolution | `mlflow-skinny` client in the app, plus a separate pinned server image |
| 5 | MLflow 3.18 server with default flags | The app got 403 "Invalid Host header" | `--allowed-hosts` |
| 6 | Gate that rejects the very first model | The rehearsal showed `/ready` stuck at 503 with nothing to serve | Bootstrap rule: with no incumbent, only finite metrics and enough holdout rows are required, and the lack of skill is reported (D5) |
| 7 | Grafana 13.3.2 | The API health check passed, but a browser screenshot showed every panel as "No data" (plugin module 404) | Pinned 12.4.16 |
| 8 | Agent logged an outage on every poll | `agent_events.jsonl` held 217 identical lines after a rehearsal | Log once per error signature plus a recovery line; a test covers it |
| 9 | Mock cleared its state before validating config | One bad config made every later call return HTTP 500 | Validate first, then clear |
| 10 | Rerun after a fix used a stale image | Same failure after "fixing" it | Always rebuild; code is copied into the image, not mounted |
| 11 | My own durability harness omitted the poll hint | Only 1 of 3 events was predicted | The agent was correct (the spec says to obey server `poll_seconds`). Documented in evidence/durability |

## How suggestions were verified

- Nothing was accepted on a passing message alone. Each phase ended with an executed check: pytest inside the built image (61 tests), mock replays through the real container, a Docker-level restart, down/up, promtool/amtool, Grafana screenshots, a clean-clone DVC pull, and a GitHub Actions run with GHCR publish.
- Thresholds (drift, gate, retrain sufficiency) were chosen from measured operating points, not suggested defaults.
- Secrets: the Slack webhook lives only in the git-ignored `.env`. `scripts/secret_scan.sh` runs on every evidence export and was itself tested with a planted fake token.

## What I would do differently

- Ask for measurement before design on statistical components. The KS mistake would have been caught in minutes with a false-alert-rate check first.
- Test from a clean clone on day one; the CRLF problem cost a history rewrite.
