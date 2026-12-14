"""Offline tests: retrieval, agent (no API key), chat commands, and the webhook (no network)."""
import os
import tempfile
from pathlib import Path

os.environ.pop("ANTHROPIC_API_KEY", None)        # force offline mode
os.environ["WHATSAPP_VERIFY_TOKEN"] = "tok"
os.environ.pop("WHATSAPP_APP_SECRET", None)

import bot_logic
import data_sources
import db
from rag import Retriever


def main():
    # ---- retrieval
    r = Retriever()
    for q, expect in [("low hrv below baseline recovery", "hrv"),
                      ("under-eating low energy availability fatigue", "energy"),
                      ("short sleep inadequate sleep", "sleep"),
                      ("protein deficit training", "protein")]:
        top = r.search(q, k=1)
        print(f"{q!r} -> {top[0]['id']} ({top[0]['score']})")
        assert top and top[0]["topic"] == expect, (q, top)

    # ---- chat logic on mock data
    conn = db.get_conn(Path(tempfile.mkdtemp()) / "bot.db")
    db.init_db(conn)
    phone = "919999900000"
    print("\n> hello\n" + bot_logic.handle_message(conn, phone, "hello"))
    assert "commands" in bot_logic.handle_message(conn, phone, "hello")

    print("\n> score (no data yet)\n" + bot_logic.handle_message(conn, phone, "score"))
    uid = db.get_user_by_phone(conn, phone)["id"]
    data_sources.load_mock(conn, uid)

    print("\n> goal cut 2200\n" + bot_logic.handle_message(conn, phone, "goal cut 2200"))
    print("\n> cal 1200\n" + bot_logic.handle_message(conn, phone, "cal 1200"))
    reply = bot_logic.handle_message(conn, phone, "score")
    print("\n> score\n" + reply)
    assert reply.startswith("Recovery ") and "/100" in reply
    assert "far below" in reply.lower() or "ate 1200" in reply.lower() or "under" in reply.lower()

    print("\n> feedback 3 2\n" + bot_logic.handle_message(conn, phone, "feedback 3 2"))
    assert conn.execute("SELECT soreness, fatigue FROM feedback").fetchone()[:] == (3, 2)

    # ---- RAG ablation hook: same state with and without retrieval
    no_rag = bot_logic.handle_message(conn, phone, "score", use_rag=False)
    assert "Sources:" not in no_rag
    print("\n(no-RAG variant has no sources: OK)")

    # ---- partial data (no sleep or HRV) must be flagged as low confidence
    phone2 = "919999900001"
    bot_logic.handle_message(conn, phone2, "help")
    uid2 = db.get_user_by_phone(conn, phone2)["id"]
    from datetime import date, timedelta
    for i in range(12):
        db.upsert_metrics(conn, uid2, (date.today() - timedelta(days=12 - i)).isoformat(),
                          resting_hr=58 + (i % 3), workout_load=40 + i)
    conn.commit()
    partial = bot_logic.handle_message(conn, phone2, "score")
    print("\n> score (resting HR and load only)\n" + partial)
    assert "Low confidence" in partial and "2 of 4" in partial
    assert "Low confidence" not in reply            # the full-data user is not flagged

    # ---- webhook
    import whatsapp_bot as wb
    sent = []
    wb.send_text = lambda to, body: sent.append((to, body))
    real_get_conn = db.get_conn
    wb.db.get_conn = lambda path=None: real_get_conn(Path(tempfile.mkdtemp()) / "wb.db")
    client = wb.app.test_client()

    assert client.get("/webhook?hub.mode=subscribe&hub.verify_token=tok&hub.challenge=123").data == b"123"
    assert client.get("/webhook?hub.mode=subscribe&hub.verify_token=bad&hub.challenge=1").status_code == 403

    payload = {"object": "whatsapp_business_account", "entry": [{"changes": [{"field": "messages", "value": {
        "messages": [{"from": "911111111111", "id": "wamid.1", "type": "text", "text": {"body": "help"}}]}}]}]}
    assert client.post("/webhook", json=payload).status_code == 200
    import time
    for _ in range(50):
        if sent:
            break
        time.sleep(0.1)
    assert sent and sent[0][0] == "911111111111" and "commands" in sent[0][1], sent
    client.post("/webhook", json=payload)                  # duplicate delivery is ignored
    time.sleep(0.3)
    assert len(sent) == 1, sent
    print("webhook verify, inbound message and duplicate handling: OK")
    print("\nAll checks passed.")


if __name__ == "__main__":
    main()
