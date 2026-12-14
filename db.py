"""SQLite storage for the recovery agent (Week 1)."""
import json
import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).parent / "recovery.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id             INTEGER PRIMARY KEY,
    name           TEXT NOT NULL,
    goal           TEXT NOT NULL CHECK (goal IN ('cut', 'maintain', 'bulk')),
    weight_kg      REAL,
    calorie_target INTEGER,
    phone          TEXT                        -- WhatsApp number, digits only
);

CREATE TABLE IF NOT EXISTS daily_metrics (
    user_id        INTEGER NOT NULL REFERENCES users(id),
    date           TEXT NOT NULL,              -- YYYY-MM-DD
    sleep_hours    REAL,
    hrv_ms         REAL,
    resting_hr     REAL,
    steps          INTEGER,
    active_minutes INTEGER,
    workout_load   REAL,                       -- e.g. active minutes x intensity
    PRIMARY KEY (user_id, date)
);

CREATE TABLE IF NOT EXISTS food_log (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id  INTEGER NOT NULL REFERENCES users(id),
    date     TEXT NOT NULL,
    calories INTEGER NOT NULL,
    note     TEXT
);

CREATE TABLE IF NOT EXISTS recovery_scores (
    user_id         INTEGER NOT NULL REFERENCES users(id),
    date            TEXT NOT NULL,
    score           REAL,
    verdict         TEXT,
    components_json TEXT,
    explanation     TEXT,                      -- filled by the LLM agent in Week 2
    PRIMARY KEY (user_id, date)
);

-- Ground truth for the paper's evaluation: daily self-reported ratings (1-5)
CREATE TABLE IF NOT EXISTS feedback (
    user_id  INTEGER NOT NULL REFERENCES users(id),
    date     TEXT NOT NULL,
    soreness INTEGER CHECK (soreness BETWEEN 1 AND 5),
    fatigue  INTEGER CHECK (fatigue BETWEEN 1 AND 5),
    PRIMARY KEY (user_id, date)
);
"""

METRIC_COLS = ["sleep_hours", "hrv_ms", "resting_hr", "steps", "active_minutes", "workout_load"]


def get_conn(path=DB_PATH):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(conn):
    conn.executescript(SCHEMA)
    cols = [r["name"] for r in conn.execute("PRAGMA table_info(users)")]
    if "phone" not in cols:   # database created before WhatsApp support
        conn.execute("ALTER TABLE users ADD COLUMN phone TEXT")
    conn.commit()


def add_user(conn, name, goal="maintain", weight_kg=None, calorie_target=None):
    cur = conn.execute(
        "INSERT INTO users (name, goal, weight_kg, calorie_target) VALUES (?, ?, ?, ?)",
        (name, goal, weight_kg, calorie_target),
    )
    conn.commit()
    return cur.lastrowid


def upsert_metrics(conn, user_id, date, **metrics):
    values = [metrics.get(c) for c in METRIC_COLS]
    conn.execute(
        f"""INSERT INTO daily_metrics (user_id, date, {', '.join(METRIC_COLS)})
            VALUES (?, ?, {', '.join('?' for _ in METRIC_COLS)})
            ON CONFLICT(user_id, date) DO UPDATE SET
            {', '.join(f'{c}=excluded.{c}' for c in METRIC_COLS)}""",
        [user_id, date, *values],
    )


def get_metrics(conn, user_id):
    """All metric rows for a user, oldest first, as plain dicts."""
    rows = conn.execute(
        "SELECT * FROM daily_metrics WHERE user_id = ? ORDER BY date", (user_id,)
    ).fetchall()
    return [dict(r) for r in rows]


def log_food(conn, user_id, date, calories, note=None):
    conn.execute(
        "INSERT INTO food_log (user_id, date, calories, note) VALUES (?, ?, ?, ?)",
        (user_id, date, calories, note),
    )
    conn.commit()


def daily_calories(conn, user_id, date):
    row = conn.execute(
        "SELECT COALESCE(SUM(calories), 0) AS total FROM food_log WHERE user_id = ? AND date = ?",
        (user_id, date),
    ).fetchone()
    return row["total"]


def save_score(conn, user_id, date, result, explanation=None):
    conn.execute(
        """INSERT INTO recovery_scores (user_id, date, score, verdict, components_json, explanation)
           VALUES (?, ?, ?, ?, ?, ?)
           ON CONFLICT(user_id, date) DO UPDATE SET
           score=excluded.score, verdict=excluded.verdict,
           components_json=excluded.components_json, explanation=excluded.explanation""",
        (user_id, date, result["score"], result["verdict"],
         json.dumps(result["components"]), explanation),
    )


# ---------------------------------------------------------------- WhatsApp helpers
def get_user_by_phone(conn, phone):
    row = conn.execute("SELECT * FROM users WHERE phone = ?", (phone,)).fetchone()
    return dict(row) if row else None


def create_user_with_phone(conn, phone, name=None):
    cur = conn.execute(
        "INSERT INTO users (name, goal, phone) VALUES (?, 'maintain', ?)",
        (name or f"user_{phone[-4:]}", phone))
    conn.commit()
    return cur.lastrowid


def update_profile(conn, user_id, goal, calorie_target):
    conn.execute("UPDATE users SET goal = ?, calorie_target = ? WHERE id = ?",
                 (goal, calorie_target, user_id))
    conn.commit()


def save_feedback(conn, user_id, date, soreness, fatigue):
    conn.execute(
        """INSERT INTO feedback (user_id, date, soreness, fatigue) VALUES (?, ?, ?, ?)
           ON CONFLICT(user_id, date) DO UPDATE SET soreness=excluded.soreness, fatigue=excluded.fatigue""",
        (user_id, date, soreness, fatigue))
    conn.commit()
