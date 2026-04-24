from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Request, Response

from app.agent import CommentAgent
from app.config import get_settings
from app.meta_client import MetaClient, verify_meta_signature
from app.storage import Storage
from app.telegram_bot import TelegramBot


settings = get_settings()
storage = Storage(settings.database_path)
meta_client = MetaClient(graph_api_version=settings.graph_api_version, timeout=settings.request_timeout_seconds)
telegram_bot = TelegramBot(
    token=settings.telegram_bot_token,
    admin_ids=settings.telegram_admin_ids,
    storage=storage,
    secret_token=settings.telegram_webhook_secret,
)
agent = CommentAgent(settings=settings, storage=storage, meta=meta_client, telegram=telegram_bot)
telegram_bot.bind_agent(agent)


@asynccontextmanager
async def lifespan(_: FastAPI):
    storage.init()
    storage.seed_defaults(system_user_token=settings.system_user_access_token, running=settings.agent_default_running)
    agent.start_worker()
    yield
    await agent.stop_worker()


app = FastAPI(title="FP Comment Bot", version="0.1.0", lifespan=lifespan)


@app.get("/health")
async def health() -> dict[str, Any]:
    return {
        "ok": True,
        "running": storage.is_running(),
        "queue_size": agent.queue.qsize(),
        "fan_pages": len(storage.list_fan_pages(enabled_only=True)),
    }


@app.get("/webhooks/meta")
async def verify_meta_webhook(request: Request) -> Response:
    params = request.query_params
    if params.get("hub.mode") == "subscribe" and params.get("hub.verify_token") == settings.meta_verify_token:
        return Response(content=params.get("hub.challenge", ""), media_type="text/plain")
    raise HTTPException(status_code=403, detail="Invalid Meta verify token")


@app.post("/webhooks/meta")
async def meta_webhook(
    request: Request,
    x_hub_signature_256: str | None = Header(default=None),
) -> dict[str, Any]:
    body = await request.body()
    if not verify_meta_signature(settings.meta_app_secret, body, x_hub_signature_256):
        raise HTTPException(status_code=403, detail="Invalid Meta signature")
    payload = await request.json()
    queued = await agent.enqueue_meta_payload(payload)
    return {"ok": True, "queued": queued}


@app.post("/webhooks/telegram")
async def telegram_webhook(
    request: Request,
    x_telegram_bot_api_secret_token: str | None = Header(default=None),
) -> dict[str, Any]:
    if settings.telegram_webhook_secret and x_telegram_bot_api_secret_token != settings.telegram_webhook_secret:
        raise HTTPException(status_code=403, detail="Invalid Telegram secret")
    payload = await request.json()
    await telegram_bot.handle_update(payload)
    return {"ok": True}

