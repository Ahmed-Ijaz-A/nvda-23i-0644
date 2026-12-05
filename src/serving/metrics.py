"""Purpose: Prometheus metric definitions (required nvda_* names), all initialised so they exist before the first event."""
from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest

REGISTRY = CollectorRegistry()
PREDICTIONS = Counter("nvda_predictions_total", "Accepted prediction records", ["status"], registry=REGISTRY)
VALIDATION_FAILURES = Counter("nvda_data_validation_failures_total", "Rejected data snapshots", registry=REGISTRY)
DRIFT = Gauge("nvda_drift_detected", "1 if drift currently detected", registry=REGISTRY)
RETRAINS = Counter("nvda_model_retrains_total", "Retraining outcomes", ["outcome"], registry=REGISTRY)
LATENCY = Histogram("nvda_prediction_latency_seconds", "Event processing time excluding polling", registry=REGISTRY)
SUBMISSION_FAILURES = Counter("nvda_submission_failures_total", "Failed submission attempts", registry=REGISTRY)

DRIFT_STATISTIC = Gauge("nvda_drift_statistic", "Largest KS distance among monitored series (last event)", registry=REGISTRY)
DRIFT_RATIO = Gauge("nvda_drift_statistic_to_threshold", "Drift statistic divided by its empirical-null threshold", registry=REGISTRY)
ROLLING_BRIER = Gauge("nvda_rolling_brier", "Mean Brier of the last matured forecasts", registry=REGISTRY)
LABELS_MATURED = Gauge("nvda_labels_matured", "Forecasts whose outcome has matured", registry=REGISTRY)
RETRAIN_IN_PROGRESS = Gauge("nvda_retrain_in_progress", "1 while a retraining subprocess is running", registry=REGISTRY)
RETRAIN_BLOCKED = Gauge("nvda_retrain_blocked", "1 while a retrain request waits for enough labels", registry=REGISTRY)
MODEL_INFO = Gauge("nvda_model_info", "Currently serving model (value 1, version label)", ["version"], registry=REGISTRY)
EVENTS = Counter("nvda_events_processed_total", "OPEN events processed", registry=REGISTRY)
NOTIFY_DELIVERIES = Counter("nvda_notify_deliveries_total", "Subscriber webhook delivery attempts (incl. test pings)", ["outcome"], registry=REGISTRY)
NOTIFY_SUBSCRIPTIONS = Gauge("nvda_notify_subscriptions_active", "Active notification subscriptions", registry=REGISTRY)
LAST_EVENT_TS = Gauge("nvda_last_event_timestamp_seconds", "Unix time of the last processed event", registry=REGISTRY)

for _s in ("PREDICTED", "ABSTAINED"):
    PREDICTIONS.labels(status=_s)
for _o in ("promoted", "rejected", "failed"):
    RETRAINS.labels(outcome=_o)
for _o in ("ok", "failed"):
    NOTIFY_DELIVERIES.labels(outcome=_o)
DRIFT.set(0)
ROLLING_BRIER.set(float("nan"))  # unknown until enough labels mature (a 0 would look like a perfect score)


def render() -> bytes:
    return generate_latest(REGISTRY)
