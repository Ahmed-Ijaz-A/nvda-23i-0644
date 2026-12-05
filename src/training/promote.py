"""Purpose: quality gate, atomic promotion, rejection, fallback."""
import math
from datetime import datetime, timezone

from src import policy
from src.training import registry


def gate(cand: dict, incumbent: dict | None) -> tuple[bool, dict]:
    """cand/incumbent: holdout metrics on the SAME rows. Returns (passed, details incl. criteria)."""
    finite = all(isinstance(cand.get(k), (int, float)) and math.isfinite(cand[k]) for k in ("brier", "baseline_brier"))
    bootstrap = incumbent is None  # nothing to fall back to: serve the best candidate, report skill honestly
    checks = {
        "finite_metrics": finite,
        "enough_holdout": cand.get("n", 0) >= policy.MIN_HOLDOUT,
        "beats_baseline": finite and cand["brier"] <= cand["baseline_brier"],
        "beats_incumbent": bootstrap or (finite and cand["brier"] <= incumbent["brier"] - policy.MIN_IMPROVEMENT),
    }
    required = ("finite_metrics", "enough_holdout") if bootstrap else tuple(checks)
    passed = all(checks[k] for k in required)
    return passed, {
        "passed": passed, "bootstrap": bootstrap, "checks": checks, "candidate": cand, "incumbent": incumbent,
        "criteria": {"min_holdout": policy.MIN_HOLDOUT, "min_improvement": policy.MIN_IMPROVEMENT,
                     "rule": "brier<=baseline_brier and brier<=incumbent_brier-min_improvement"},
    }


def apply(model_dir: str, manifest: dict, passed: bool, details: dict, incumbent_version: str | None) -> str:
    """Promote (atomic pointer swap, old model kept as fallback) or reject (incumbent untouched). Audit-logged."""
    outcome = "promoted" if passed else "rejected"
    if passed:
        registry.set_current(model_dir, manifest["model_version"])
    registry.append_record(model_dir, {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "outcome": outcome, "candidate": manifest["model_version"], "candidate_sha256": manifest["model_sha256"],
        "incumbent": incumbent_version, "details": details,
    })
    return outcome
