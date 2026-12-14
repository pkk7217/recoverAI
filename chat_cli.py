"""Chat with the bot in the terminal (same logic as WhatsApp).  Run:  python chat_cli.py

Uses demo data if the database has none yet. Type 'quit' to exit.
"""
import bot_logic
import data_sources
import db

PHONE = "local-demo"

conn = db.get_conn()
db.init_db(conn)
user = db.get_user_by_phone(conn, PHONE)
if not user:
    db.create_user_with_phone(conn, PHONE, name="local")
    user = db.get_user_by_phone(conn, PHONE)
if not db.get_metrics(conn, user["id"]):
    data_sources.load_mock(conn, user["id"])
    print("(loaded demo data)")

print("RecoverAI chat. Try: score | cal 2100 | goal cut 2200 | feedback 3 2 | help | quit\n")
while True:
    try:
        text = input("you> ").strip()
    except (EOFError, KeyboardInterrupt):
        break
    if text.lower() in ("quit", "exit"):
        break
    print("\nbot>", bot_logic.handle_message(conn, PHONE, text), "\n")
