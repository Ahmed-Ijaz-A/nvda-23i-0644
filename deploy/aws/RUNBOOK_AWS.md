# Runbook: deploy on AWS EC2 for evaluation and the replay

Audience: the operator (me, 23I-0644). The goal is to keep the service running on EC2 for a week so the instructor can evaluate it at any time, and to run the replay from there.

**Mode:** run `DATA_MODE=offline` until the instructor announces the replay and gives the API details. Then change `.env` and restart, as described in section 4a.

No credentials, keys or IAM access keys are in this repo. The only secret file is `.env`, copied to the instance by `scp`.

Items marked **(assumption)** are not verified against AWS for this project. Check them in the console before relying on them.

## 0. Choose the instance

- **AMI:** Ubuntu Server 24.04 LTS (x86_64).
- **Type:** at least 4 GB RAM, e.g. `t3.medium`.
  - Measured locally: the stack peaks at about 2–3 GB during a retrain (DECISIONS D8).
  - **(assumption)** A 1 GB `t2.micro`/`t3.micro` will run out of memory during image build or retraining.
  - Check current pricing yourself; it is not stated here.
- **Disk:** 30 GB gp3. That covers the Docker images (app, MLflow, Prometheus, Grafana) plus volumes. **(assumption)** sized with headroom, not measured on EC2.
- **Key pair:** create or download it in the console and keep the `.pem` outside the repo.
- **IAM role:** none needed. The app calls only the instructor API and Slack.

## 1. Security group (public evaluation, no logins)

The instructor must be able to open everything, from anywhere, for a week, without credentials. Inbound rules:

| Port | Source | What the instructor sees |
|---|---|---|
| 22/tcp | `<MY_IP>/32` only | SSH, for you |
| 8000/tcp | `0.0.0.0/0` | App API: `/health`, `/ready`, `/agent/status`, `/prediction/latest`, `/metrics`, `/notify` |
| 3000/tcp | `0.0.0.0/0` | Grafana dashboard. Anonymous viewing, no login. |
| 5000/tcp | `0.0.0.0/0` | MLflow runs, metrics, artifacts, lineage |
| 9090/tcp | `0.0.0.0/0` | Prometheus targets, alert rules, alert state |
| 9093/tcp | `0.0.0.0/0` | Alertmanager |

**Accepted risk (owner's decision: no logins).** MLflow and Alertmanager accept writes from anyone who can reach them: deleting runs, creating silences. Mitigations:
- The served model does not depend on MLflow. `/models` and `current.json` live in their own volume.
- The repo holds exported copies (`evidence/mlflow_runs.json`, `evidence/model_manifest.json`).
- Grafana is view-only for anonymous users. Set a strong `GRAFANA_ADMIN_PASSWORD` in `.env` anyway, because the default `admin` would let anyone edit dashboards.
- Keep the instance for evaluation only, and terminate it afterwards (section 5).

**Outbound:** keep the default "all traffic" egress rule. The agent needs HTTPS to `MARKET_API_URL` and `hooks.slack.com`.

**Stable address:** allocate an **Elastic IP** and associate it with the instance. Without one, the public IP and DNS change whenever the instance is stopped and started. AWS bills public IPv4 addresses; check the current price.

## Links to give the instructor

Replace `<IP>` with the Elastic IP:

- App: `http://<IP>:8000/agent/status`, `http://<IP>:8000/prediction/latest`, `http://<IP>:8000/metrics`, `http://<IP>:8000/notify`
- Grafana: `http://<IP>:3000/d/nvda-ops`
- MLflow: `http://<IP>:5000`
- Prometheus: `http://<IP>:9090/alerts`
- Alertmanager: `http://<IP>:9093`

These are plain http. **(assumption)** Acceptable for a course evaluation; adding TLS needs a domain name.

## 2. Bootstrap

From your laptop (Git Bash or PowerShell):

```bash
scp -i key.pem deploy/aws/bootstrap.sh ubuntu@<public-dns>:~
ssh -i key.pem ubuntu@<public-dns> 'bash bootstrap.sh'     # installs Docker, clones the repo, stops at "Upload .env first"
scp -i key.pem .env ubuntu@<public-dns>:~/nvda-23i-0644/.env
ssh -i key.pem ubuntu@<public-dns> 'bash bootstrap.sh'     # chmod 600 .env, docker compose up --build -d, health check
```

What `bootstrap.sh` does:
- Installs Docker Engine and the compose plugin from Docker's apt repository.
- Enables `docker` and `containerd` on boot.
- Clones the repo and runs `dvc pull` for `data/nvda.csv`. **(assumption)** It installs `dvc==3.*` into a venv; the local version was not pinned in this repo.
- Requires `.env`, then starts the stack and waits for `/ready`.

The `.env` for replay must contain `DATA_MODE=replay` plus the instructor's `MARKET_API_URL`, `MARKET_API_TOKEN` and `SESSION_ID`, along with `ROLL_NO` and `SLACK_WEBHOOK_URL`. Never commit it or paste it into a terminal log.

## 3. Preflight

Run this before the replay window:

```bash
ssh -i key.pem ubuntu@<public-dns>
cd nvda-23i-0644 && bash scripts/preflight.sh
```

Expect `PREFLIGHT OK`. The script checks:
- `.env` is present.
- The app container is running and `/ready` returns 200.
- `MARKET_API_URL` is reachable **from inside the app container**. Any HTTP status counts as reachable; a 401/403 is flagged as a token or session problem.

`FAIL: MARKET_API_URL unreachable…` means the URL, DNS or outbound rule is wrong. Fix it before the replay starts.

Then check that Grafana (`http://<public-dns>:3000`) shows the dashboard. To test Slack, run the steps in `evidence/slack_delivery.md`.

## 4a. Switch to replay when the instructor announces it

```bash
ssh -i key.pem ubuntu@<IP>
cd ~/nvda-23i-0644 && nano .env      # DATA_MODE=replay, MARKET_API_URL, MARKET_API_TOKEN, SESSION_ID
docker compose up -d                 # recreates the app with the new config; volumes (model, state, evidence) are kept
bash scripts/preflight.sh            # must print PREFLIGHT OK, including "MARKET_API_URL reachable from container"
```

**(assumption, check early)** The spec says "HTTPS on shared network". If the instructor API is reachable only from the campus network, an EC2 instance cannot reach it, and preflight will FAIL. Ask the instructor whether the replay API is internet-reachable. If it isn't, run the replay from the laptop on campus, and use EC2 only for evaluation.

## 4. During the replay

- Nothing to do per event; the agent runs on its own.
- To spot-check, run `curl -s localhost:8000/agent/status` over SSH, or watch Grafana.
- A reboot is survivable. Docker starts on boot, every service uses `restart: unless-stopped`, and state lives in named volumes. Events that open while the VM is down are missed.

## 5. After the replay: export evidence, then shut down

On the instance:

```bash
cd ~/nvda-23i-0644
bash scripts/export_evidence.sh          # redacted JSONL -> evidence/live/, current manifest -> evidence/model_manifest.json, runs secret scan
tar czf ~/evidence_$(date -u +%Y%m%dT%H%MZ).tgz evidence/
```

Copy it back to your laptop and commit it from there, so no GitHub credentials ever go on the VM:

```bash
scp -i key.pem 'ubuntu@<public-dns>:~/evidence_*.tgz' .
tar xzf evidence_*.tgz          # into the repo root, then review, run scripts/secret_scan.sh, commit, push
```

Also keep the raw volumes, which the spec asks to retain: `docker run --rm -v nvda-23i-0644_evidence:/v -v ~/:/b alpine tar czf /b/evidence_volume.tgz -C /v .` (and the same for `_state`). Copy those back too.

**(assumption)** Compose names volumes `<project>_<volume>`, and the project name is the folder name `nvda-23i-0644`. Confirm with `docker volume ls`.

Shut down:
1. Run `docker compose down` (keeps the volumes on the disk).
2. **Stop** the instance in the console. Billing for compute stops, but EBS storage still bills.
3. Once the evidence is safely in git and the instructor has collected what they need, **terminate** the instance and delete its EBS volume.
4. Delete the security group and the key pair if they're no longer needed.
5. Revoke or rotate anything that was in `.env` if the instructor allows.

Do not terminate before the instructor's evidence collection: "Keep raw snapshots and local replay logs on persistent volumes; evaluator collects them after replay" (spec, Submission section).
