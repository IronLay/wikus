import logging
from typing import Optional

from aiogram import Bot, Dispatcher
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.client.default import DefaultBotProperties

from app.core.config import settings

logger = logging.getLogger(__name__)

_bot: Optional[Bot] = None
_dp: Optional[Dispatcher] = None


def get_bot() -> Bot:
    global _bot
    if _bot is None:
        _bot = Bot(
            token=settings.BOT_TOKEN,
            default=DefaultBotProperties(parse_mode=ParseMode.HTML),
        )
    return _bot


def get_dispatcher() -> Dispatcher:
    global _dp
    if _dp is None:
        _dp = Dispatcher(storage=MemoryStorage())
        # register handlers
        from app.bot import handlers  # noqa: F401
        _dp.include_router(handlers.router)
    return _dp


async def set_webhook() -> None:
    """Register webhook on Telegram. Called on startup if WEBHOOK_URL is set."""
    if not settings.WEBHOOK_URL or not settings.BOT_TOKEN:
        logger.warning("WEBHOOK_URL or BOT_TOKEN not set; skipping webhook setup")
        return
    bot = get_bot()
    url = f"{settings.WEBHOOK_URL.rstrip('/')}/webhook/telegram"
    try:
        await bot.set_webhook(
            url=url,
            secret_token=settings.WEBHOOK_SECRET or None,
            drop_pending_updates=True,
            allowed_updates=["message", "callback_query"],
        )
        logger.info("Webhook set to %s", url)
    except Exception as e:
        logger.exception("Failed to set webhook: %s", e)


async def delete_webhook() -> None:
    try:
        bot = get_bot()
        await bot.delete_webhook(drop_pending_updates=True)
        logger.info("Webhook deleted")
    except Exception as e:
        logger.exception("Failed to delete webhook: %s", e)
