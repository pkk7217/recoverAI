"""WhatsApp Cloud API webhook.  Run:  python whatsapp_bot.py   (then expose port 5000, e.g. with ngrok)

Environment variables (set them in the terminal before running):
  WHATSAPP_VERIFY_TOKEN     any string you choose; paste the same one into Meta's webhook settings
  WHATSAPP_ACCESS_TOKEN     token from Meta's WhatsApp "API setup" page
  WHATSAPP_PHONE_NUMBER_ID  the phone number ID shown on that same page
  WHATSAPP_APP_SECRET       (optional, recommended) lets us verify requests really come from Meta
  ALLOWED_NUMBERS           (optional) comma-separated numbers allowed to use the bot, digits only
  GRAPH_VERSION             (optional) Graph API version, default v23.0
  ANTHROPIC_API_KEY         (optional) enables Claude; without it the bot uses the offline template

PowerShell example:   $env:WHATSAPP_VERIFY_TOKEN = "my-secret-word"
"""
import hashlib
import hmac
import os
import threading

import requests
from flask import Flask, request

import bot_logic
import db

app = Flask(__name__)
_seen = set()   # message ids already handled (Meta can deliver the same webhook twice)


def send_text(to, body):
    url = (f"https://graph.facebook.com/{os.getenv('GRAPH_VERSION', 'v23.0')}/"
           f"{os.environ['WHATSAPP_PHONE_NUMBER_ID']}/messages")
    r = requests.post(
        url, timeout=30,
        headers={"Authorization": f"Bearer {os.environ['WHATSAPP_ACCESS_TOKEN']}",
                 "Content-Type": "application/json"},
        json={"messaging_product": "whatsapp", "to": to, "type": "text", "text": {"body": body[:4000]}})
    if r.status_code >= 300:
        print("send failed:", r.status_code, r.text[:300])


def _process(phone, text):
    conn = db.get_conn()          # one connection per thread
    try:
        db.init_db(conn)
        reply = bot_logic.handle_message(conn, phone, text)
    except Exception as e:        # noqa: BLE001
        print("handler error:", repr(e))
        reply = "Sorry, something went wrong. Please try again."
    finally:
        conn.close()
    send_text(phone, reply)


def extract_messages(payload):
    """Yield (message_id, sender_number, text) for every inbound text message."""
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            for msg in change.get("value", {}).get("messages", []) or []:
                if msg.get("type") == "text":
                    yield msg.get("id"), msg["from"], msg["text"]["body"]


def _signature_ok(raw, header):
    secret = os.getenv("WHATSAPP_APP_SECRET")
    if not secret:
        return True   # signature check is optional
    expected = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header or "")


@app.get("/webhook")
def verify():
    """Meta calls this once when you save the webhook URL."""
    if (request.args.get("hub.mode") == "subscribe"
            and request.args.get("hub.verify_token") == os.getenv("WHATSAPP_VERIFY_TOKEN")):
        return request.args.get("hub.challenge", ""), 200
    return "forbidden", 403


@app.post("/webhook")
def receive():
    if not _signature_ok(request.get_data(), request.headers.get("X-Hub-Signature-256")):
        return "bad signature", 403
    allowed = {n.strip() for n in os.getenv("ALLOWED_NUMBERS", "").split(",") if n.strip()}
    for msg_id, phone, text in extract_messages(request.get_json(silent=True) or {}):
        if msg_id in _seen or (allowed and phone not in allowed):
            continue
        _seen.add(msg_id)
        # answer in a thread so Meta gets its 200 straight away (Claude can take a few seconds)
        threading.Thread(target=_process, args=(phone, text), daemon=True).start()
    return "ok", 200


if __name__ == "__main__":
    app.run(port=int(os.getenv("PORT", "5000")))
