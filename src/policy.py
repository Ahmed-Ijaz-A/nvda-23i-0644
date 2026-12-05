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
