"""Purpose: drift/bias statistics (data-distribution shift + rolling error) with minimum sample sizes."""
import numpy as np
import pandas as pd

from src import policy


def _stats(bars) -> pd.DataFrame:
    """|standardised shift| of the newest R bars vs the M bars before them: mean log-volume and mean return (z-scores),
    volatility and intraday-range (log ratios). One row per bar; the last row is the current check."""
    R, M = policy.DRIFT_RECENT, policy.DRIFT_REF
    df = pd.DataFrame(bars)
    c = df["close"].astype(float)
    r, lv, rg = np.log(c).diff(), np.log1p(df["volume"].astype(float)), (df["high"] - df["low"]) / c

    def z(x):
        return (x.rolling(R).mean() - x.rolling(M).mean().shift(R)) / (x.rolling(M).std().shift(R) / np.sqrt(R))

    return pd.DataFrame({
        "volume_level": z(lv), "return_mean": z(r),
        "volatility": np.log(r.rolling(R).std() / r.rolling(M).std().shift(R)),
        "range": np.log(rg.rolling(R).mean() / rg.rolling(M).mean().shift(R)),
    }).abs()


def check(bars, matured) -> dict:
    """Data shift: each statistic is compared with the DRIFT_NULL_QUANTILE of itself over earlier windows of the same
    history x DRIFT_NULL_MARGIN (an empirical null; textbook KS/z p-values fired on 24% of real NVDA days because prices and volume are
    autocorrelated and regime-y). Bias: mean Brier of the last PERF_MIN_LABELS matured forecasts. The caller skips drift
    on invalid snapshots, so malformed data is never counted as drift."""
    out = {"detected": False, "kind": [], "statistic": None, "threshold": None,
           "window": {"recent": policy.DRIFT_RECENT, "reference": policy.DRIFT_REF}, "series": {}, "performance": None}
    S = _stats(bars).dropna()
    null = S.iloc[-(policy.DRIFT_MAX_CALIBRATION + 1):-1]
    if len(null) < policy.DRIFT_MIN_CALIBRATION:
        out["note"] = f"insufficient samples: {len(null)} calibration windows < {policy.DRIFT_MIN_CALIBRATION}"
    else:
        thr, cur, best = null.quantile(policy.DRIFT_NULL_QUANTILE) * policy.DRIFT_NULL_MARGIN, S.iloc[-1], -1.0
        for k in S.columns:
            out["series"][k] = {"value": float(cur[k]), "threshold": float(thr[k])}
            if cur[k] > thr[k]:
                out["kind"].append(f"DATA_SHIFT:{k}")
            if cur[k] / thr[k] > best:
                best, out["statistic"], out["threshold"] = cur[k] / thr[k], float(cur[k]), float(thr[k])
    last = [x["brier"] for x in matured[: policy.PERF_MIN_LABELS] if x.get("brier") is not None]
    if len(last) >= policy.PERF_MIN_LABELS:
        mb = float(np.mean(last))
        out["performance"] = {"n": len(last), "mean_brier": mb, "threshold": policy.PERF_BRIER_THRESHOLD}
        if mb > policy.PERF_BRIER_THRESHOLD:
            out["kind"].append("PERFORMANCE_DEGRADED")
    else:
        out["performance"] = {"n": len(last), "mean_brier": None, "threshold": policy.PERF_BRIER_THRESHOLD,
                              "note": f"need {policy.PERF_MIN_LABELS} matured labels"}
    out["detected"] = bool(out["kind"])
    return out
