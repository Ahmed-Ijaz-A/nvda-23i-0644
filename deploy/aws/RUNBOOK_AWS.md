# Runbook: run the replay on AWS EC2

Audience: the operator (me, 23I-0644), running the instructor replay from a cloud VM instead of the laptop.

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

## 1. Security group

Inbound rules (replace `<MY_IP>` with your current public IP, written `/32`):

| Port | Source | Why |
|---|---|---|
| 22/tcp | `<MY_IP>/32` | SSH |
| 3000/tcp | `<MY_IP>/32` | Grafana |
| 8000/tcp | **closed by default.** Open it (`0.0.0.0/0`, or specific IPs) only if `/notify` must be public. | App API and `/notify` |

- Do **not** open 5000 (MLflow), 9090 (Prometheus) or 9093 (Alertmanager). They have no authentication. Reach them through an SSH tunnel: `ssh -i key.pem -L 5000:localhost:5000 -L 9090:localhost:9090 ubuntu@<public-dns>`.
- Compose publishes these ports on all interfaces, so the security group is what keeps them private.
- **Outbound:** the default "all traffic" egress rule is required. The agent needs HTTPS to `MARKET_API_URL` and `hooks.slack.com`; notification webhooks also go out.
- If your IP changes (home ISP), update rules 22 and 3000.

If 8000 is public, `/metrics`, `/agent/status` and `/prediction/latest` become public too. They hold no secrets, but they do show your predictions.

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
