import logging
import uuid
from typing import Optional

from aiogram import Router, F
from aiogram.filters import CommandStart
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.services.chat_service import (
    chat_service,
    ChatServiceError,
    DailyLimitExceeded,
    CharacterNotFound,
    EmptySession,
)

logger = logging.getLogger(__name__)

router = Router(name="main")


# ---------- Helpers ----------

def _catalog_keyboard(characters) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for c in characters:
        kb.button(
            text=f"🎭 {c.name}",
            callback_data=f"char:{c.slug}",
        )
    kb.adjust(2)
    return kb.as_markup()


def _action_keyboard(slug: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="🔄 Перегенерировать", callback_data=f"regen:{slug}")
    kb.button(text="🗑 Сбросить чат", callback_data=f"reset:{slug}")
    kb.adjust(2)
    return kb.as_markup()


async def _get_uid(message_or_cb: Message | CallbackQuery) -> uuid.UUID:
    tg_user = message_or_cb.from_user
    user = await chat_service.get_or_create_user(
        provider="telegram",
        provider_id=str(tg_user.id),
        username=tg_user.username or tg_user.first_name,
    )
    return user.id


# ---------- /start ----------

@router.message(CommandStart())
async def cmd_start(message: Message) -> None:
    await _get_uid(message)
    characters = await chat_service.list_characters(only_public=True)
    if not characters:
        await message.answer("Пока нет доступных персонажей 😢")
        return

    text = (
        "👋 Добро пожаловать в <b>AI Roleplay</b>!\n\n"
        "Выбери персонажа, с которым хочешь пообщаться:"
    )
    await message.answer(text, reply_markup=_catalog_keyboard(characters))


# ---------- Choose character ----------

@router.callback_query(F.data.startswith("char:"))
async def cb_choose_character(cb: CallbackQuery) -> None:
    slug = cb.data.split(":", 1)[1]
    uid = await _get_uid(cb)

    try:
        session = await chat_service.start_session(uid, slug)
    except CharacterNotFound:
        await cb.answer("Персонаж не найден", show_alert=True)
        return

    character = session.character
    # Send first message (already saved in DB)
    await cb.message.answer(character.first_message)
    await cb.message.answer(
        f"✨ Ты общаешься с <b>{character.name}</b>.\n"
        f"Просто напиши сообщение. Кнопки ниже — для управления диалогом.",
        reply_markup=_action_keyboard(slug),
    )
    await cb.answer()
    cb_data = slug  # noqa
    # store current character in FSM-ish way: simple dict
    _USER_STATE[cb.from_user.id] = slug


# ---------- Simple per-user state (MVP) ----------
_USER_STATE: dict[int, str] = {}


# ---------- Regenerate ----------

@router.callback_query(F.data.startswith("regen:"))
async def cb_regenerate(cb: CallbackQuery) -> None:
    slug = cb.data.split(":", 1)[1]
    uid = await _get_uid(cb)
    await cb.answer("🔄 Генерирую заново...")

    try:
        reply = await chat_service.regenerate_last_message(uid, slug)
    except EmptySession:
        await cb.message.answer("Нечего перегенерировать. Напиши сообщение первым.")
        return
    except CharacterNotFound:
        await cb.message.answer("Персонаж не найден.")
        return
    except ChatServiceError as e:
        await cb.message.answer(f"Ошибка: {e}")
        return

    await cb.message.answer(reply, reply_markup=_action_keyboard(slug))


# ---------- Reset ----------

@router.callback_query(F.data.startswith("reset:"))
async def cb_reset(cb: CallbackQuery) -> None:
    slug = cb.data.split(":", 1)[1]
    uid = await _get_uid(cb)
    await cb.answer("🗑 Сбрасываю...")

    try:
        first = await chat_service.reset_session(uid, slug)
    except CharacterNotFound:
        await cb.message.answer("Персонаж не найден.")
        return
    except ChatServiceError as e:
        await cb.message.answer(f"Ошибка: {e}")
        return

    await cb.message.answer("🗑 История очищена. Начинаем заново!")
    await cb.message.answer(first, reply_markup=_action_keyboard(slug))


# ---------- Plain text messages ----------

@router.message(F.text & ~F.text.startswith("/"))
async def on_text(message: Message) -> None:
    uid = await _get_uid(message)
    slug: Optional[str] = _USER_STATE.get(message.from_user.id)

    if not slug:
        characters = await chat_service.list_characters(only_public=True)
        await message.answer(
            "Сначала выбери персонажа 👇",
            reply_markup=_catalog_keyboard(characters),
        )
        return

    text = (message.text or "").strip()
    if not text:
        return

    try:
        reply, remaining = await chat_service.send_message(uid, slug, text)
    except DailyLimitExceeded as e:
        await message.answer(
            f"⏳ {e}\n\nЛимит обновится завтра. Хочешь безлимит — оформи VIP ✨"
        )
        return
    except CharacterNotFound:
        await message.answer("Персонаж не найден. Выбери заново: /start")
        _USER_STATE.pop(message.from_user.id, None)
        return
    except ChatServiceError as e:
        await message.answer(f"⚠️ {e}")
        return

    suffix = ""
    if remaining >= 0:
        suffix = f"\n\n<i>Осталось сегодня: {remaining}</i>"

    await message.answer(reply + suffix, reply_markup=_action_keyboard(slug))
