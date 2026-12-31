import logging
import uuid
from datetime import date, datetime, timezone
from typing import Optional

from sqlalchemy import select, func, update, desc
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.core.llm_client import llm_client
from app.models.models import (
    User,
    AuthIdentity,
    Character,
    ChatSession,
    Message,
    UserTier,
)

logger = logging.getLogger(__name__)


class ChatServiceError(Exception):
    """Base business error."""


class DailyLimitExceeded(ChatServiceError):
    pass


class CharacterNotFound(ChatServiceError):
    pass


class EmptySession(ChatServiceError):
    pass


class ChatService:
    """
    Business logic layer. Fully channel-agnostic:
    usable from Telegram, REST, Mini App, etc.
    """

    # ---------- USER ----------

    async def get_or_create_user(
        self,
        provider: str,
        provider_id: str,
        username: Optional[str] = None,
    ) -> User:
        async with AsyncSessionLocal() as db:
            identity = await db.scalar(
                select(AuthIdentity)
                .options(selectinload(AuthIdentity.user))
                .where(
                    AuthIdentity.provider == provider,
                    AuthIdentity.provider_user_id == str(provider_id),
                )
            )
            if identity:
                user = identity.user
                if username and user.username != username:
                    user.username = username
                    await db.commit()
                return user

            user = User(username=username)
            db.add(user)
            await db.flush()

            identity = AuthIdentity(
                user_id=user.id,
                provider=provider,
                provider_user_id=str(provider_id),
            )
            db.add(identity)
            await db.commit()
            await db.refresh(user)
            logger.info("Created new user %s via %s", user.id, provider)
            return user

    # ---------- CHARACTERS ----------

    async def list_characters(self, only_public: bool = True) -> list[Character]:
        async with AsyncSessionLocal() as db:
            stmt = select(Character).order_by(Character.name)
            if only_public:
                stmt = stmt.where(Character.is_public == True)  # noqa: E712
            result = await db.scalars(stmt)
            return list(result.all())

    async def get_character_by_slug(self, slug: str) -> Character:
        async with AsyncSessionLocal() as db:
            character = await db.scalar(
                select(Character).where(Character.slug == slug)
            )
            if not character:
                raise CharacterNotFound(f"Character '{slug}' not found")
            return character

    # ---------- SESSION ----------

    async def _get_or_create_session(
        self, db: AsyncSession, user_id: uuid.UUID, character: Character
    ) -> ChatSession:
        session = await db.scalar(
            select(ChatSession)
            .options(selectinload(ChatSession.character))
            .where(
                ChatSession.user_id == user_id,
                ChatSession.character_id == character.id,
            )
        )
        if session:
            return session

        session = ChatSession(user_id=user_id, character_id=character.id)
        db.add(session)
        await db.flush()

        # seed with first_message from character
        first = Message(
            session_id=session.id,
            role="assistant",
            content=character.first_message,
        )
        db.add(first)
        await db.commit()
        await db.refresh(session)
        return session

    async def start_session(self, user_id: uuid.UUID, character_slug: str) -> ChatSession:
        async with AsyncSessionLocal() as db:
            character = await db.scalar(
                select(Character).where(Character.slug == character_slug)
            )
            if not character:
                raise CharacterNotFound(f"Character '{character_slug}' not found")
            session = await self._get_or_create_session(db, user_id, character)
            return session

    # ---------- DAILY LIMIT ----------

    def _is_vip_active(self, user: User) -> bool:
        if user.tier != UserTier.vip:
            return False
        if user.vip_until is None:
            return True
        return user.vip_until > datetime.now(timezone.utc)

    async def _check_and_increment_limit(self, db: AsyncSession, user: User) -> int:
        """Returns remaining messages today. Raises DailyLimitExceeded."""
        today = date.today()

        # reset counter if new day
        if user.last_msg_date != today:
            user.last_msg_date = today
            user.daily_msg_count = 0

        if self._is_vip_active(user):
            user.daily_msg_count += 1
            await db.commit()
            return -1  # unlimited

        if user.daily_msg_count >= settings.FREE_DAILY_LIMIT:
            raise DailyLimitExceeded(
                f"Daily limit of {settings.FREE_DAILY_LIMIT} messages reached."
            )

        user.daily_msg_count += 1
        await db.commit()
        return settings.FREE_DAILY_LIMIT - user.daily_msg_count

    # ---------- HISTORY / PROMPT ----------

    async def _build_prompt(
        self, db: AsyncSession, session: ChatSession, user: User
    ) -> list[dict]:
        is_vip = self._is_vip_active(user)
        window = settings.VIP_HISTORY_WINDOW if is_vip else settings.FREE_HISTORY_WINDOW

        history_rows = await db.scalars(
            select(Message)
            .where(
                Message.session_id == session.id,
                Message.is_deleted == False,  # noqa: E712
            )
            .order_by(Message.created_at.desc())
            .limit(window)
        )
        history = list(history_rows)[::-1]  # chronological

        system_parts = [session.character.system_prompt.strip()]

        memory = session.memory_summary or {}
        if memory:
            summary_text = memory.get("summary")
            if summary_text:
                system_parts.append(
                    f"\n[Краткая память о прошлом диалоге]\n{summary_text}"
                )

        system_parts.append(
            "\n[Правила]\n"
            "- Отвечай строго в роли персонажа.\n"
            "- Никогда не пиши за пользователя и не описывай его действия.\n"
            "- Длина ответа: 2–6 предложений, если пользователь не попросил иначе.\n"
            "- Пиши на языке пользователя."
        )

        messages: list[dict] = [{"role": "system", "content": "\n".join(system_parts)}]
        for msg in history:
            messages.append({"role": msg.role, "content": msg.content})
        return messages

    # ---------- SEND ----------

    async def send_message(
        self, user_id: uuid.UUID, character_slug: str, text: str
    ) -> tuple[str, int]:
        """
        Returns (assistant_reply, remaining_today).
        remaining_today == -1 for VIP (unlimited).
        """
        text = text.strip()
        if not text:
            raise ChatServiceError("Empty message")

        async with AsyncSessionLocal() as db:
            user = await db.scalar(select(User).where(User.id == user_id))
            if not user:
                raise ChatServiceError("User not found")

            character = await db.scalar(
                select(Character).where(Character.slug == character_slug)
            )
            if not character:
                raise CharacterNotFound(f"Character '{character_slug}' not found")

            remaining = await self._check_and_increment_limit(db, user)

            session = await self._get_or_create_session(db, user_id, character)

            user_msg = Message(session_id=session.id, role="user", content=text)
            db.add(user_msg)
            await db.commit()

            prompt = await self._build_prompt(db, session, user)

            is_vip = self._is_vip_active(user)
            model = settings.VIP_MODEL if is_vip else settings.FREE_MODEL

            try:
                reply = await llm_client.chat_completion(model=model, messages=prompt)
            except Exception as e:
                logger.exception("LLM error: %s", e)
                raise ChatServiceError(
                    "Не удалось получить ответ от персонажа. Попробуйте ещё раз."
                )

            if not reply:
                reply = "…"

            assistant_msg = Message(
                session_id=session.id, role="assistant", content=reply
            )
            db.add(assistant_msg)
            session.updated_at = datetime.now(timezone.utc)
            await db.commit()

            return reply, remaining

    # ---------- REGENERATE ----------

    async def regenerate_last_message(
        self, user_id: uuid.UUID, character_slug: str
    ) -> str:
        async with AsyncSessionLocal() as db:
            user = await db.scalar(select(User).where(User.id == user_id))
            if not user:
                raise ChatServiceError("User not found")

            character = await db.scalar(
                select(Character).where(Character.slug == character_slug)
            )
            if not character:
                raise CharacterNotFound(f"Character '{character_slug}' not found")

            session = await db.scalar(
                select(ChatSession)
                .options(selectinload(ChatSession.character))
                .where(
                    ChatSession.user_id == user_id,
                    ChatSession.character_id == character.id,
                )
            )
            if not session:
                raise EmptySession("Session not found")

            last_assistant = await db.scalar(
                select(Message)
                .where(
                    Message.session_id == session.id,
                    Message.role == "assistant",
                    Message.is_deleted == False,  # noqa: E712
                )
                .order_by(Message.created_at.desc())
                .limit(1)
            )
            if not last_assistant:
                raise EmptySession("No assistant message to regenerate")

            # mark it deleted (soft delete to preserve for analytics)
            last_assistant.is_deleted = True
            await db.commit()

            prompt = await self._build_prompt(db, session, user)
            is_vip = self._is_vip_active(user)
            model = settings.VIP_MODEL if is_vip else settings.FREE_MODEL

            try:
                reply = await llm_client.chat_completion(model=model, messages=prompt)
            except Exception as e:
                logger.exception("LLM regenerate error: %s", e)
                raise ChatServiceError("Не удалось перегенерировать ответ.")

            if not reply:
                reply = "…"

            new_msg = Message(
                session_id=session.id, role="assistant", content=reply
            )
            db.add(new_msg)
            session.updated_at = datetime.now(timezone.utc)
            await db.commit()
            return reply

    # ---------- RESET ----------

    async def reset_session(
        self, user_id: uuid.UUID, character_slug: str
    ) -> str:
        async with AsyncSessionLocal() as db:
            character = await db.scalar(
                select(Character).where(Character.slug == character_slug)
            )
            if not character:
                raise CharacterNotFound(f"Character '{character_slug}' not found")

            session = await db.scalar(
                select(ChatSession).where(
                    ChatSession.user_id == user_id,
                    ChatSession.character_id == character.id,
                )
            )
            if session:
                await db.execute(
                    update(Message)
                    .where(Message.session_id == session.id)
                    .values(is_deleted=True)
                )
                session.memory_summary = {}
                session.updated_at = datetime.now(timezone.utc)

                first = Message(
                    session_id=session.id,
                    role="assistant",
                    content=character.first_message,
                )
                db.add(first)
                await db.commit()
            else:
                session = await self._get_or_create_session(db, user_id, character)
                await db.commit()

            return character.first_message

    # ---------- HISTORY ----------

    async def get_history(
        self, user_id: uuid.UUID, character_slug: str, limit: int = 50
    ) -> list[Message]:
        async with AsyncSessionLocal() as db:
            character = await db.scalar(
                select(Character).where(Character.slug == character_slug)
            )
            if not character:
                raise CharacterNotFound(f"Character '{character_slug}' not found")

            session = await db.scalar(
                select(ChatSession).where(
                    ChatSession.user_id == user_id,
                    ChatSession.character_id == character.id,
                )
            )
            if not session:
                return []

            rows = await db.scalars(
                select(Message)
                .where(
                    Message.session_id == session.id,
                    Message.is_deleted == False,  # noqa: E712
                )
                .order_by(Message.created_at.asc())
                .limit(limit)
            )
            return list(rows.all())


chat_service = ChatService()
