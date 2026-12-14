"""Demo UI.  Run:  streamlit run demo_app.py"""
import pandas as pd
import streamlit as st

import data_sources
import db
from nutrition import calorie_status, final_advice
from scoring import MIN_BASELINE_DAYS, compute_recovery

st.set_page_config(page_title="RecoverAI", page_icon="💪", layout="centered")
st.title("RecoverAI")
st.caption("Wearable-based recovery score and nutrition advisor")

conn = db.get_conn()
db.init_db(conn)


def user_id_for(name, goal="maintain"):
    row = conn.execute("SELECT id FROM users WHERE name = ?", (name,)).fetchone()
    return row["id"] if row else db.add_user(conn, name, goal=goal)


# ---------------------------------------------------------------- sidebar
with st.sidebar:
    st.header("Profile")
    goal = st.selectbox("Goal", ["cut", "maintain", "bulk"])
    target = st.number_input("Daily calorie target (kcal)", 1200, 5000, 2200, 50)

    st.header("Data")
    if st.button("Load demo (mock) data"):
        data_sources.load_mock(conn, user_id_for("demo"))
        st.success("Mock data loaded")
    if st.button("Sync my Google Health data"):
        try:
            data_sources.load_google_health(conn, user_id_for("me"), days=45)
            st.success("Synced")
        except Exception as e:   # noqa: BLE001
            st.error(f"Sync failed: {e}")

    names = [r["name"] for r in conn.execute("SELECT name FROM users ORDER BY id")]
    who = st.selectbox("Show data for", names) if names else None

if not who:
    st.info("Click **Load demo (mock) data** in the sidebar to start.")
    st.stop()

uid = user_id_for(who)
rows = db.get_metrics(conn, uid)
scored = []
for i, today in enumerate(rows):
    if i >= MIN_BASELINE_DAYS:
        scored.append((today, compute_recovery(today, rows[:i])))
if not scored:
    st.warning(f"Need more than {MIN_BASELINE_DAYS} days of data to build a baseline.")
    st.stop()

# ---------------------------------------------------------------- recovery
dates = [t["date"] for t, _ in scored]
chosen = st.selectbox("Day", dates[::-1])
today, result = scored[dates.index(chosen)]

st.header("1. Recovery score")
c1, c2 = st.columns([1, 2])
c1.metric("Score (0-100)", result["score"])
verdict = result["verdict"]
{"train": c2.success, "light": c2.warning, "rest": c2.error}.get(verdict, c2.info)(
    {"train": "Green: ready to train", "light": "Yellow: light or moderate",
     "rest": "Red: rest recommended"}.get(verdict, "Not enough data"))

st.caption("What drove the score (each part 0-100, compared with your own baseline)")
st.bar_chart(pd.Series({k: v["score"] for k, v in result["components"].items()}))
st.dataframe(pd.DataFrame([{k: today[k] for k in
             ("date", "sleep_hours", "hrv_ms", "resting_hr", "workout_load")}]), hide_index=True)

st.caption("Recovery score trend")
st.line_chart(pd.Series({t["date"]: r["score"] for t, r in scored}))

# ---------------------------------------------------------------- calories + advice
st.header("2. Calories")
eaten = st.number_input("Calories eaten today (kcal)", 0, 8000, int(target), 50)
cal_label, cal_msg = calorie_status(goal, target, eaten)
st.write(cal_msg)
if st.button("Save to food log"):
    db.log_food(conn, uid, chosen, int(eaten))
    st.success("Saved")

st.header("3. Tomorrow")
headline, detail = final_advice(verdict, cal_label)
st.subheader(headline)
st.write(detail)
st.caption("Rule-based for now. The LLM and RAG layer will write this explanation "
           "with cited sources. Not medical advice.")
