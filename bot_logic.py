"""Chat logic, independent of WhatsApp so it can be tested offline.

Commands (case-insensitive):
  score               today's recovery score, verdict and explanation
  cal 2100            log calories eaten (adds to today's total)
  goal cut 2200       set goal (cut / maintain / bulk) and daily calorie target
  feedback 3 2        today's soreness and fatigue, each 1-5 (ground truth for the study)
  help
"""
import re
from datetime import date

import agent
import db
from nutrition import calorie_status
from scoring import MIN_BASELINE_DAYS, compute_recovery

HELP = (
    "RecoverAI commands:\n"
    "score - your recovery score and advice\n"
    "cal 2100 - log calories you ate\n"
    "goal cut 2200 - set goal (cut/maintain/bulk) and daily calorie target\n"
    "feedback 3 2 - soreness and fatigue today, each 1 to 5\n"
    "Guidance only, not medical advice."
)
DEFAULT_TARGET = 2200
VERDICT_WORD = {"train": "GREEN", "light": "YELLOW", "rest": "RED"}


def _user(conn, phone):
    u = db.get_user_by_phone(conn, phone)
    if u:
        return u
    uid = db.create_user_with_phone(conn, phone)
    return db.get_user_by_phone(conn, phone) | {"id": uid}


def handle_message(conn, phone, text, use_rag=True, use_llm=None, today=None):
    today = today or date.today().isoformat()
    t = (text or "").strip().lower()
    user = _user(conn, phone)
    uid, goal = user["id"], user["goal"]
    target = user["calorie_target"] or DEFAULT_TARGET

    if m := re.match(r"^(cal|calories|ate)\s+(\d{2,5})\b", t):
        db.log_food(conn, uid, today, int(m.group(2)))
        eaten = db.daily_calories(conn, uid, today)
        _, msg = calorie_status(goal, target, eaten)
        return f"Logged. Today: {eaten} of {target} kcal.\n{msg}\nSend 'score' for tomorrow's advice."

    if m := re.match(r"^goal\s+(cut|maintain|bulk)\s+(\d{3,5})\b", t):
        db.update_profile(conn, uid, m.group(1), int(m.group(2)))
        return f"Saved: goal {m.group(1)}, {m.group(2)} kcal per day."

    if m := re.match(r"^feedback\s+([1-5])\s+([1-5])\b", t):
        db.save_feedback(conn, uid, today, int(m.group(1)), int(m.group(2)))
        return f"Thanks. Saved soreness {m.group(1)} and fatigue {m.group(2)} for today."

    if re.match(r"^(score|recovery|today|tomorrow)\b", t):
        rows = db.get_metrics(conn, uid)
        if len(rows) <= MIN_BASELINE_DAYS:
            return (f"I need more than {MIN_BASELINE_DAYS} days of wearable data to build your baseline "
                    f"(I have {len(rows)}). Sync your data first.")
        latest = rows[-1]
        result = compute_recovery(latest, rows[:-1])
        if result["score"] is None:
            return "Not enough data to score yet."
        db.save_score(conn, uid, latest["date"], result)
        conn.commit()
        eaten = db.daily_calories(conn, uid, today)
        out = agent.explain(result, latest, goal, target, eaten, use_rag=use_rag, use_llm=use_llm)
        reply = f"Recovery {result['score']}/100 ({VERDICT_WORD[result['verdict']]})\n{out['text']}"
        if result.get("confidence") != "high":
            reply += (f"\nLow confidence: only {result['n_components']} of 4 signals were available "
                      "(sleep, HRV, resting HR, training load). Wear your tracker overnight for a reliable score.")
        if not eaten:
            reply += "\nTip: send 'cal 2100' to include what you ate."
        if out["sources"]:
            reply += "\n\nSources:\n" + "\n".join(
                f"[{i}] {s['cite']}" for i, s in enumerate(out["retrieved"], 1)
                if s in out["sources"])
        return reply

    return HELP
