# Alertmanager -> Slack delivery evidence

Rehearsal: `scripts/mock_replay.sh` with 30 events, a malformed bar at event 5 and x8 volume drift from event 8
(the real app container in replay mode against the mock; Prometheus scraping the app; Alertmanager -> Slack).

| Alert (rule in `monitoring/prometheus/alerts.yml`) | Prometheus firing window (UTC) |
|---|---|
| NvdaDataValidationFailure | see `p5_rehearsal/prometheus_alert_history.json` |
| NvdaDriftDetected | see `p5_rehearsal/prometheus_alert_history.json` |

Alertmanager's own counters after the run (`p5_rehearsal/alertmanager_slack_counters.txt`):
`alertmanager_notifications_total{integration="slack"} 3`, every `alertmanager_notifications_failed_total` reason = 0.

The webhook URL is injected from `.env` through a file (`api_url_file`); it appears nowhere in this repository or in logs.

**Slack-side proof (screenshot of the channel with workspace/webhook details redacted): TO ADD BY THE STUDENT** — the
agent cannot see Slack. Save it as `evidence/slack_alert.png` and reference it here.
