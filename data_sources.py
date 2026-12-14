"""Where daily metrics come from. Swap sources without touching scoring/db.

1. mock   - synthetic data so you can build/test everything today
2. csv    - import an export (columns below)
3. google - live data from the Google Health API (see google_health.py)

CSV columns: date,sleep_hours,hrv_ms,resting_hr,steps,active_minutes,workout_load
"""
import csv
import random
from datetime import date, timedelta

from db import upsert_metrics


def load_mock(conn, user_id, days=45, seed=42):
    """Synthetic data with a hidden 'fatigue' state: hard days lower next-day HRV/sleep and
    raise resting HR, so the score has a real signal to find."""
    rng = random.Random(seed)
    start = date.today() - timedelta(days=days - 1)
    fatigue = 0.0
    for i in range(days):
        d = start + timedelta(days=i)
        workout = rng.random() < 0.6
        load = rng.uniform(40, 120) if workout else rng.uniform(0, 15)
        hrv = rng.gauss(58 - 6 * fatigue, 4)
        rhr = rng.gauss(58 + 3 * fatigue, 1.5)
        sleep = max(4.0, rng.gauss(7.6 - 0.8 * fatigue, 0.6))
        upsert_metrics(
            conn, user_id, d.isoformat(),
            sleep_hours=round(sleep, 2), hrv_ms=round(hrv, 1), resting_hr=round(rhr, 1),
            steps=int(rng.gauss(8500 + load * 20, 1500)),
            active_minutes=int(load * 0.6), workout_load=round(load, 1),
        )
        # fatigue carries over: decays daily, jumps after a hard session
        fatigue = max(0.0, min(2.0, fatigue * 0.6 + load / 100))
    conn.commit()
    return days


def load_csv(conn, user_id, path):
    n = 0
    with open(path, newline="") as f:
        for row in csv.DictReader(f):
            def num(key, cast=float):
                v = (row.get(key) or "").strip()
                return cast(v) if v else None
            upsert_metrics(
                conn, user_id, row["date"].strip(),
                sleep_hours=num("sleep_hours"), hrv_ms=num("hrv_ms"),
                resting_hr=num("resting_hr"), steps=num("steps", int),
                active_minutes=num("active_minutes", int), workout_load=num("workout_load"),
            )
            n += 1
    conn.commit()
    return n


def load_google_health(conn, user_id, days=45):
    """Pull sleep, daily HRV, daily resting HR and exercise from the Google Health API.
    One-time setup and the auth commands are described in google_health.py."""
    import google_health
    return google_health.sync(conn, user_id, days=days)
