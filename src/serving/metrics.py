"""Purpose: Prometheus metric definitions (required nvda_* names), all initialised so they exist before the first event."""
from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest

REGISTRY = CollectorRegistry()
PREDICTIONS = Counter("nvda_predictions_total", "Accepted prediction records", ["status"], registry=REGISTRY)
VALIDATION_FAILURES = Counter("nvda_data_validation_failures_total", "Rejected data snapshots", registry=REGISTRY)
DRIFT = Gauge("nvda_drift_detected", "1 if drift currently detected", registry=REGISTRY)
RETRAINS = Counter("nvda_model_retrains_total", "Retraining outcomes", ["outcome"], registry=REGISTRY)
LATENCY = Histogram("nvda_prediction_latency_seconds", "Event processing time excluding polling", registry=REGISTRY)
SUBMISSION_FAILURES = Counter("nvda_submission_failures_total", "Failed submission attempts", registry=REGISTRY)

for _s in ("PREDICTED", "ABSTAINED"):
    PREDICTIONS.labels(status=_s)
for _o in ("promoted", "rejected", "failed"):
    RETRAINS.labels(outcome=_o)
DRIFT.set(0)


def render() -> bytes:
    return generate_latest(REGISTRY)
