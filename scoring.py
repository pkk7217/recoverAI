"""Personalized recovery score (0-100).

Each metric is compared with the user's OWN recent baseline, not a population norm.
Components:
  hrv    - higher than baseline is better        (weight 0.35)
  rhr    - lower than baseline is better         (weight 0.20)
  sleep  - hours vs a sleep target               (weight 0.30)
  load   - latest day's training load vs the
           previous 7-day average                (weight 0.15)

If a metric is missing, the remaining weights are renormalised.
All weights/thresholds are parameters you can ablate and justify in the paper.
"""
from statistics import mean, pstdev

WEIGHTS = {"hrv": 0.35, "rhr": 0.20, "sleep": 0.30, "load": 0.15}
BASELINE_WINDOW = 14      # days of history used for the baseline
MIN_BASELINE_DAYS = 7     # need at least this many valid days
SLEEP_TARGET_H = 7.5

GREEN_MIN = 70            # >= 70: ready to train hard
YELLOW_MIN = 40           # 40-69: light/moderate; < 40: rest


def _clip(x, lo, hi):
    return max(lo, min(hi, x))


def _z_score(value, history_values):
    """z-score of value against history; None if not enough data."""
    vals = [v for v in history_values if v is not None]
    if value is None or len(vals) < MIN_BASELINE_DAYS:
        return None
    mu = mean(vals)
    sd = max(pstdev(vals), 0.05 * mu)   # floor so tiny variance doesn't explode the z-score
    return (value - mu) / sd


def _z_to_score(z):
    """Map z in [-2, 2] to 0-100 (z=0 -> 50, but see note: 'at baseline' is fine, not great)."""
    return 50 + 25 * _clip(z, -2, 2)


def compute_recovery(today, history, sleep_target=SLEEP_TARGET_H, weights=None):
    """today: dict of the latest day's metrics.
    history: list of dicts for earlier days, oldest first (today NOT included)."""
    weights = weights or WEIGHTS
    hist = history[-BASELINE_WINDOW:]
    comps = {}   # name -> {"score": 0-100, "detail": str}

    z = _z_score(today.get("hrv_ms"), [h.get("hrv_ms") for h in hist])
    if z is not None:
        comps["hrv"] = {"score": _z_to_score(z), "z": round(z, 2)}

    z = _z_score(today.get("resting_hr"), [h.get("resting_hr") for h in hist])
    if z is not None:
        comps["rhr"] = {"score": _z_to_score(-z), "z": round(z, 2)}   # lower RHR = better

    sleep = today.get("sleep_hours")
    if sleep is not None:
        comps["sleep"] = {"score": _clip(sleep / sleep_target, 0, 1) * 100, "hours": sleep}

    load = today.get("workout_load")
    prior_loads = [h.get("workout_load") for h in history[-7:] if h.get("workout_load") is not None]
    if load is not None and len(prior_loads) >= 3 and mean(prior_loads) > 0:
        ratio = load / mean(prior_loads)
        penalty = _clip((ratio - 1.0) * 50, 0, 60)   # a day much harder than usual costs recovery
        comps["load"] = {"score": 100 - penalty, "ratio": round(ratio, 2)}

    if not comps:
        return {"score": None, "verdict": "insufficient_data", "components": {},
                "n_components": 0, "confidence": "none"}

    total_w = sum(weights[k] for k in comps)
    score = sum(comps[k]["score"] * weights[k] for k in comps) / total_w

    if score >= GREEN_MIN:
        verdict = "train"        # green
    elif score >= YELLOW_MIN:
        verdict = "light"        # yellow
    else:
        verdict = "rest"         # red

    return {
        "score": round(score, 1),
        "verdict": verdict,
        "components": {k: {**v, "score": round(v["score"], 1)} for k, v in comps.items()},
        # how many of the 4 signals (hrv, rhr, sleep, load) were available for this day
        "n_components": len(comps),
        "confidence": "high" if len(comps) >= 3 else "low",
    }
