"""Week 1 runner: init DB, load data (mock or CSV), score every day, print the latest results.

Usage:
    python run_week1.py                 # mock data
    python run_week1.py --csv my.csv    # your own export
    python run_week1.py --google        # live Google Health data (run google_health.py auth first)
    python run_week1.py --reset         # delete recovery.db first
"""
import argparse
import json

import db
import data_sources
from scoring import compute_recovery, MIN_BASELINE_DAYS

ICON = {"train": "GREEN ", "light": "YELLOW", "rest": "RED   ", "insufficient_data": "n/a   "}
ADVICE = {
    "train": "Good to train hard tomorrow.",
    "light": "Light/moderate session or active recovery.",
    "rest": "Take a rest day.",
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", help="path to CSV export")
    ap.add_argument("--google", action="store_true", help="pull live data from the Google Health API")
    ap.add_argument("--days", type=int, default=45, help="days of history to pull with --google")
    ap.add_argument("--reset", action="store_true", help="delete existing database first")
    ap.add_argument("--name", default="me")
    ap.add_argument("--goal", default="cut", choices=["cut", "maintain", "bulk"])
    ap.add_argument("--calories", type=int, default=2200, help="daily calorie target")
    args = ap.parse_args()

    if args.reset and db.DB_PATH.exists():
        db.DB_PATH.unlink()

    conn = db.get_conn()
    db.init_db(conn)

    user = conn.execute("SELECT id FROM users WHERE name = ?", (args.name,)).fetchone()
    user_id = user["id"] if user else db.add_user(
        conn, args.name, goal=args.goal, calorie_target=args.calories)

    if args.csv:
        n, src = data_sources.load_csv(conn, user_id, args.csv), "CSV"
    elif args.google:
        n, src = data_sources.load_google_health(conn, user_id, args.days), "Google Health"
    else:
        n, src = data_sources.load_mock(conn, user_id), "mock"
    print(f"Loaded {n} days of {src} data for user '{args.name}'.\n")

    rows = db.get_metrics(conn, user_id)
    scored = 0
    for i, today in enumerate(rows):
        if i < MIN_BASELINE_DAYS:
            continue   # not enough history for a personal baseline yet
        result = compute_recovery(today, rows[:i])
        db.save_score(conn, user_id, today["date"], result)
        scored += 1
    conn.commit()
    print(f"Scored {scored} days (first {MIN_BASELINE_DAYS} days are baseline-building).\n")

    print(f"{'date':<12}{'score':>6}  {'status':<7} {'sleep':>5} {'hrv':>5} {'rhr':>5} {'load':>6}   advice")
    for r in conn.execute(
        """SELECT s.date, s.score, s.verdict, m.sleep_hours, m.hrv_ms, m.resting_hr, m.workout_load
           FROM recovery_scores s JOIN daily_metrics m
             ON m.user_id = s.user_id AND m.date = s.date
           WHERE s.user_id = ? ORDER BY s.date DESC LIMIT 10""", (user_id,)).fetchall()[::-1]:
        print(f"{r['date']:<12}{r['score']:>6}  {ICON[r['verdict']]:<7} "
              f"{r['sleep_hours']:>5} {r['hrv_ms']:>5} {r['resting_hr']:>5} {r['workout_load']:>6}   "
              f"{ADVICE.get(r['verdict'], '')}")

    latest = conn.execute(
        "SELECT * FROM recovery_scores WHERE user_id = ? ORDER BY date DESC LIMIT 1", (user_id,)
    ).fetchone()
    print(f"\nLatest breakdown ({latest['date']}):")
    print(json.dumps(json.loads(latest["components_json"]), indent=2))


if __name__ == "__main__":
    main()
