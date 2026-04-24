from __future__ import annotations

import argparse
import asyncio

import httpx

from app.config import get_settings


async def main() -> None:
    parser = argparse.ArgumentParser(description="Set Telegram webhook for FP Comment Bot.")
    parser.add_argument("url", help="HTTPS webhook URL, e.g. https://example.com/webhooks/telegram")
    args = parser.parse_args()
    settings = get_settings()
    payload = {
        "url": args.url,
        "secret_token": settings.telegram_webhook_secret,
        "allowed_updates": ["message", "callback_query"],
    }
    async with httpx.AsyncClient(timeout=20.0) as client:
        response = await client.post(f"https://api.telegram.org/bot{settings.telegram_bot_token}/setWebhook", json=payload)
    data = response.json()
    if not data.get("ok"):
        raise SystemExit(data)
    print("Telegram webhook configured.")


if __name__ == "__main__":
    asyncio.run(main())

