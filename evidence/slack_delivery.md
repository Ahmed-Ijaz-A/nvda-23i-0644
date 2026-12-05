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

**Slack-side proof:** [slack_alert.png](slack_alert.png), a screenshot of the private channel `#nvda-alerts`. It shows:
- the manual test delivery (FIRING and RESOLVED, 11:25);
- the rehearsal alerts from the stack, delivered through Alertmanager: `[FIRING] NvdaDataValidationFailure` and `[FIRING]`/`[RESOLVED] NvdaDriftDetected` at 12:57 (local time, UTC+5), and `[RESOLVED] NvdaDataValidationFailure` at 13:07.

These match the P5 rehearsal (malformed bar at event 5, volume shift from event 8). No webhook URL appears in the image.
