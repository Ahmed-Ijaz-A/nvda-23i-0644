"""Purpose: frozen drift/quality-gate/retrain constants (not env-overridable in replay); justified in DECISIONS.md."""

# --- evaluation (chronological, past-only) ---
HOLDOUT_FRAC = 0.2          # most recent 20% of labeled rows are never used to fit/select the evaluated candidate
WF_SPLITS = 5               # expanding-window walk-forward folds used for model selection (pre-holdout rows only)
WF_MIN_TRAIN = 250          # about one trading year before the first fold
BASELINE_CLIP = (0.05, 0.95)  # prior UP-fraction baseline, same clipping as the instructor baseline

# --- promotion gate: candidate is promoted only if ALL hold ---
MIN_HOLDOUT = 60            # need at least this many matured holdout labels to judge anything
MIN_IMPROVEMENT = 0.0       # candidate Brier must be <= incumbent Brier - this (0 = no worse than incumbent)
# candidate Brier must also be <= the prior-fraction baseline Brier on the same holdout

# --- drift / bias detection (frozen; rationale + measured operating point in DECISIONS D4) ---
DRIFT_RECENT = 10            # newest bars compared ...
DRIFT_REF = 60               # ... against the 60 bars immediately before them (local baseline: real volume has slow regimes)
DRIFT_NULL_QUANTILE = 0.99   # a statistic is compared with its own 99th percentile over earlier windows of this history ...
DRIFT_NULL_MARGIN = 1.25     # ... times this safety factor (the null comes from ~45 independent windows, so its quantile is optimistic)
DRIFT_MAX_CALIBRATION = 450  # earlier windows used for that null (past-only; bounds cost) ...
DRIFT_MIN_CALIBRATION = 100  # ... and fewer than this many = "insufficient samples", never an alert
PERF_MIN_LABELS = 30         # matured forecasts needed before judging performance
PERF_BRIER_THRESHOLD = 0.30  # mean Brier of the last PERF_MIN_LABELS forecasts; 0.25 = coin-flip, margin ~2 standard errors

# --- retraining ---
RETRAIN_COOLDOWN_EVENTS = 10  # while drift persists, at most one new request per this many events
MIN_LABELS_TOTAL = 400        # labeled transitions needed to fit/select/evaluate at all
MIN_NEW_LABELS = 20           # labels matured since the serving model's trained_through
LABEL_MAX_GAP_DAYS = 4        # a next bar further away than this is a hole, not the next session: no label
