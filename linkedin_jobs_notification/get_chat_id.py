#!/usr/bin/env python3
"""Print the chat ID(s) of recent messages sent to your Telegram bot.

Usage:
    1. Put TELEGRAM_BOT_TOKEN in .env
    2. Send any message to your bot in Telegram
    3. uv run python get_chat_id.py
"""
import os
import sys

import requests
from dotenv import load_dotenv

load_dotenv()

token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
if not token or token == "your_bot_token_here":
    print("Set TELEGRAM_BOT_TOKEN in .env first (see .env.example).")
    sys.exit(1)

try:
    response = requests.get(
        f"https://api.telegram.org/bot{token}/getUpdates", timeout=20
    ).json()
except Exception as exc:  # noqa: BLE001
    print(f"Could not reach Telegram: {exc}")
    sys.exit(1)

if not response.get("ok"):
    print(f"Telegram error: {response}")
    sys.exit(1)

chats = {}
for update in response.get("result", []):
    for key in ("message", "edited_message", "channel_post", "my_chat_member"):
        obj = update.get(key)
        chat = (obj or {}).get("chat")
        if chat:
            name = (
                chat.get("title")
                or chat.get("username")
                or chat.get("first_name")
                or ""
            )
            chats[chat["id"]] = name

if not chats:
    print("No messages found yet.")
    print("Open your bot in Telegram, send it any message (e.g. 'hi'), then run this again.")
    sys.exit(0)

for chat_id, name in chats.items():
    print(f"TELEGRAM_CHAT_ID={chat_id}    # {name}")
