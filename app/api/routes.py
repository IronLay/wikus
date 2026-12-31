import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Header, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session
from app.core.config import settings
from app.schemas.schemas import (
    CharacterOut,
    SendMessageIn,
    SendMessageOut,
    RegenerateIn,
    ResetIn,
    ErrorOut,
)
from app.services.chat_service import (
    chat_service,
    ChatServiceError,
    DailyLimitExceeded,
    CharacterNotFound,
    EmptySession,
)

logger = logging.getLogger(__name__)

api_router = APIRouter(prefix="/api/v1", tags=["api"])
webhook_router = APIRouter(tags=["telegram"])


# ---------- Demo auth via header X-User-Id ----------
# In production replace with JWT / Telegram initData validation / OAuth.

async def get_current_user_id(
    x_user_id: str | None = Header(default=None, alias="X-User-Id"),
) -> str:
    """
    MVP authentication: frontend sends the internal user UUID in header.
    Replace with real auth when adding React / Mini App.
    """
    if not x_user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing X-User-Id header",
        )
    return x_user_id


# ---------- Characters ----------

@api_router.get("/characters", response_model=list[CharacterOut])
async def list_characters() -> list[CharacterOut]:
    chars = await chat_service.list_characters(only_public=True)
    return [CharacterOut.model_validate(c) for c in chars]


# ---------- Chat ----------

@api_router.post("/chat/send", response_model=SendMessageOut)
async def chat_send(
    payload: SendMessageIn,
    user_id: Annotated[str, Depends(get_current_user_id)],
) -> SendMessageOut:
    import uuid as _uuid

    try:
        uid = _uuid.UUID(user_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid X-User-Id")

    try:
        reply, remaining = await chat_service.send_message(
            uid, payload.character_slug, payload.text
        )
    except DailyLimitExceeded as e:
        raise HTTPException(status_code=429, detail=str(e))
    except CharacterNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ChatServiceError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return SendMessageOut(
        reply=reply,
        character_slug=payload.character_slug,
        remaining_today=remaining,
    )


@api_router.post("/chat/regenerate", response_model=SendMessageOut)
async def chat_regenerate(
    payload: RegenerateIn,
    user_id: Annotated[str, Depends(get_current_user_id)],
) -> SendMessageOut:
    import uuid as _uuid

    try:
        uid = _uuid.UUID(user_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid X-User-Id")

    try:
        reply = await chat_service.regenerate_last_message(uid, payload.character_slug)
    except CharacterNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    except EmptySession as e:
        raise HTTPException(status_code=400, detail=str(e))
    except ChatServiceError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return SendMessageOut(
        reply=reply,
        character_slug=payload.character_slug,
        remaining_today=-1,
    )


@api_router.post("/chat/reset", response_model=SendMessageOut)
async def chat_reset(
    payload: ResetIn,
    user_id: Annotated[str, Depends(get_current_user_id)],
) -> SendMessageOut:
    import uuid as _uuid

    try:
        uid = _uuid.UUID(user_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid X-User-Id")

    try:
        first = await chat_service.reset_session(uid, payload.character_slug)
    except CharacterNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ChatServiceError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return SendMessageOut(
        reply=first,
        character_slug=payload.character_slug,
        remaining_today=-1,
    )


# ---------- Telegram webhook ----------

@webhook_router.post("/webhook/telegram")
async def telegram_webhook(
    request: Request,
    x_telegram_bot_api_secret_token: str | None = Header(default=None, alias="X-Telegram-Bot-Api-Secret-Token"),
) -> dict:
    """
    Receives updates from Telegram.
    Verifies secret token (if configured), then feeds update into aiogram Dispatcher.
    """
    # Verify secret token if configured
    if settings.WEBHOOK_SECRET:
        if x_telegram_bot_api_secret_token != settings.WEBHOOK_SECRET:
            logger.warning("Webhook secret mismatch!")
            raise HTTPException(status_code=403, detail="Forbidden")

    # Local import to avoid circular imports at module load
    from app.bot.bot import get_bot, get_dispatcher
    from aiogram.types import Update

    bot = get_bot()
    dp = get_dispatcher()

    data = await request.json()
    update = Update.model_validate(data, context={"bot": bot})
    await dp.feed_update(bot=bot, update=update)
    return {"ok": True}


@webhook_router.get("/health")
async def health() -> dict:
    return {"status": "ok"}
