"""Purpose: scripted phases/events and injectors (return/vol/volume drift, malformed rows)."""
import math
import random
from datetime import date, timedelta


def next_bday(d: date) -> date:
    d += timedelta(days=1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def synth_continuation(real: list, n: int, seed: int) -> list:
    """Bootstrap daily log-returns/volumes from `real` to create n future bars after its last date (mock only)."""
    rng = random.Random(seed)
    rets = [math.log(b["close"] / a["close"]) for a, b in zip(real, real[1:])]
    vols = [b["volume"] for b in real]
    out, prev, d = [], real[-1], date.fromisoformat(real[-1]["date"])
    for _ in range(n):
        d = next_bday(d)
        c = prev["close"] * math.exp(rng.choice(rets))
        o = prev["close"] * math.exp(rng.gauss(0, 0.003))
        h = max(o, c) * (1 + abs(rng.gauss(0, 0.004)))
        l = min(o, c) * (1 - abs(rng.gauss(0, 0.004)))
        bar = {"date": d.isoformat(), "open": round(o, 4), "high": round(h, 4), "low": round(l, 4),
               "close": round(c, 4), "volume": int(rng.choice(vols))}
        out.append(bar)
        prev = bar
    return out


def apply_drift(bars: list, from_idx: int, ret_shift=0.0, vol_mult=1.0, volume_mult=1.0) -> list:
    """From from_idx on: log-returns become r*vol_mult+ret_shift, volume*volume_mult; OHLC rescaled consistently."""
    out = [dict(b) for b in bars]
    for i in range(max(from_idx, 1), len(out)):
        r = math.log(bars[i]["close"] / bars[i - 1]["close"]) * vol_mult + ret_shift
        new_close = out[i - 1]["close"] * math.exp(r)
        f = new_close / bars[i]["close"]
        for k in ("open", "high", "low", "close"):
            out[i][k] = round(bars[i][k] * f, 4)
        out[i]["volume"] = int(bars[i]["volume"] * volume_mult)
    return out


MALFORM_KINDS = ("null_close", "dup_date", "neg_volume", "bad_ohlc")


def malform(visible: list, kind: str) -> list:
    """Return a copy of the visible snapshot whose newest bar is deliberately invalid."""
    v = [dict(b) for b in visible]
    last = v[-1]
    if kind == "null_close":
        last["close"] = None
    elif kind == "dup_date":
        v.append(dict(last))
    elif kind == "neg_volume":
        last["volume"] = -abs(last["volume"]) - 1
    elif kind == "bad_ohlc":
        last["high"], last["low"] = last["low"] * 0.9, last["high"] * 1.1
    else:
        raise ValueError(f"unknown malform kind {kind}")
    return v
