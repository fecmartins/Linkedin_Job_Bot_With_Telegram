#!/usr/bin/env python3
"""Send a test message to verify the Telegram bot token and chat ID."""
import asyncio
import sys

from config import load_config
from notifier import send_text


async def main() -> int:
    config = load_config()
    try:
        await send_text(
            config.telegram,
            "Jobwatch Telegram test ✅ — your bot is configured correctly.",
        )
    except Exception as exc:  # noqa: BLE001
        print(f"Failed to send test message: {exc}")
        print("Check TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID in .env (and that you sent /start to the bot).")
        return 1
    print("Test message sent. Check Telegram.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
