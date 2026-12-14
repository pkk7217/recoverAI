"""Offline test: runs the Google Health sync against FAKE responses (no network, no login).

Sleep and exercise shapes follow Google's documented examples. The shapes for the two daily
types (HRV, resting HR) are GUESSES, because the docs pages I could read didn't show them.
Run `python google_health.py sync --dump` once with real data, open ./raw/, and if the
field names differ, adjust the `hints` in sync().
"""
import tempfile
from datetime import date, timedelta
from pathlib import Path

import db
import google_health as gh


class FakeResp:
    def __init__(self, data, status=200):
        self._d, self.status_code, self.text = data, status, str(data)

    def json(self):
        return self._d


def day(n):
    return (date.today() - timedelta(days=n)).isoformat()


def fake_http(url, params=None, headers=None, timeout=None):
    params = params or {}
    if "sleep/dataPoints:reconcile" in url:
        def night(n, mins, main=True):
            return {"dataPointName": "x", "sleep": {
                "interval": {"startTime": f"{day(n+1)}T22:00:00Z", "startUtcOffset": "0s",
                             "endTime": f"{day(n)}T06:00:00Z", "endUtcOffset": "0s"},
                "metadata": {"mainSleep": main},
                "summary": {"minutesAsleep": str(mins)}}}
        if "pageToken" not in params:     # first page, with a next-page token
            return FakeResp({"dataPoints": [night(1, 420), night(2, 380), night(2, 30, main=False)],
                             "nextPageToken": "abc"})
        return FakeResp({"dataPoints": [night(3, 450)], "nextPageToken": ""})
    if "daily-heart-rate-variability" in url:
        return FakeResp({"dataPoints": [
            {"name": "n", "dailyHeartRateVariability": {
                "date": {"year": date.today().year, "month": (date.today() - timedelta(days=n)).month,
                         "day": (date.today() - timedelta(days=n)).day}, "rmssd": 40.0 + n}}
            for n in (1, 2, 3)]})
    if "daily-resting-heart-rate" in url:
        return FakeResp({"dataPoints": [
            {"name": "n", "dailyRestingHeartRate": {"date": day(n), "beatsPerMinute": str(58 + n)}}
            for n in (1, 2)]})
    if "exercise/dataPoints" in url:
        return FakeResp({"dataPoints": [{"exercise": {
            "interval": {"startTime": f"{day(2)}T13:10:00Z", "startUtcOffset": "-18000s",
                         "endTime": f"{day(2)}T14:10:00Z", "endUtcOffset": "-18000s"},
            "activeDuration": "3600s",
            "metricsSummary": {"caloriesKcal": 400, "steps": "5000", "activeZoneMinutes": "20"}}}],
            "nextPageToken": ""})
    return FakeResp({}, status=404)


def main():
    path = Path(tempfile.mkdtemp()) / "t.db"
    conn = db.get_conn(path)
    db.init_db(conn)
    uid = db.add_user(conn, "t", goal="cut", calorie_target=2200)
    client = gh.HealthClient(token_provider=lambda: "fake", http=fake_http)
    n = gh.sync(conn, uid, days=10, client=client)

    rows = {r["date"]: dict(r) for r in db.get_metrics(conn, uid)}
    for d in sorted(rows):
        r = rows[d]
        print(d, {k: r[k] for k in ("sleep_hours", "hrv_ms", "resting_hr", "active_minutes", "workout_load")})

    assert n == 3, n
    assert rows[day(1)]["sleep_hours"] == 7.0 and rows[day(2)]["sleep_hours"] == 6.33   # nap ignored
    assert rows[day(3)]["sleep_hours"] == 7.5                                         # page 2 read
    assert rows[day(1)]["hrv_ms"] == 41.0 and rows[day(1)]["resting_hr"] == 59.0
    assert rows[day(2)]["workout_load"] == 80.0 and rows[day(2)]["active_minutes"] == 60  # 60 min + 20 AZM
    assert rows[day(1)]["workout_load"] == 0.0                                        # rest day
    print("\nAll checks passed.")


if __name__ == "__main__":
    main()
