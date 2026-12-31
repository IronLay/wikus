import asyncio
import logging
import random
from typing import Optional

from openai import (
    AsyncOpenAI,
    APIConnectionError,
    APIStatusError,
    RateLimitError,
    APITimeoutError,
)

from app.core.config import settings

logger = logging.getLogger(__name__)


class LLMClient:
    """
    Async client for OpenRouter / Featherless / any OpenAI-compatible endpoint.

    Features:
      - Global asyncio.Semaphore to cap concurrent requests.
      - Exponential backoff retries on 429 / 502 / 503 / timeouts.
    """

    RETRYABLE_STATUS = {429, 502, 503, 504}
    MAX_RETRIES = 4
    BASE_DELAY = 1.5

    def __init__(self) -> None:
        self._client = AsyncOpenAI(
            api_key=settings.LLM_API_KEY,
            base_url=settings.LLM_BASE_URL,
            timeout=60.0,
        )
        self._semaphore = asyncio.Semaphore(settings.LLM_MAX_CONCURRENCY)

    async def chat_completion(
        self,
        model: str,
        messages: list[dict],
        temperature: float = 0.85,
        max_tokens: int = 700,
        top_p: float = 0.95,
        presence_penalty: float = 0.4,
    ) -> str:
        """Return assistant message text. Retries on transient errors."""
        attempt = 0
        last_error: Optional[Exception] = None

        while attempt <= self.MAX_RETRIES:
            try:
                async with self._semaphore:
                    response = await self._client.chat.completions.create(
                        model=model,
                        messages=messages,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        top_p=top_p,
                        presence_penalty=presence_penalty,
                    )
                content = response.choices[0].message.content or ""
                return content.strip()
            except (RateLimitError, APITimeoutError, APIConnectionError) as e:
                last_error = e
                logger.warning("LLM transient error (attempt %s): %s", attempt + 1, e)
            except APIStatusError as e:
                if e.status_code in self.RETRYABLE_STATUS:
                    last_error = e
                    logger.warning(
                        "LLM retryable status %s (attempt %s)", e.status_code, attempt + 1
                    )
                else:
                    logger.error("LLM non-retryable error: %s", e)
                    raise

            attempt += 1
            if attempt > self.MAX_RETRIES:
                break

            # exponential backoff with jitter
            delay = self.BASE_DELAY * (2 ** (attempt - 1)) + random.uniform(0, 0.5)
            logger.info("Retrying LLM in %.2fs...", delay)
            await asyncio.sleep(delay)

        logger.error("LLM failed after %s attempts", self.MAX_RETRIES + 1)
        raise RuntimeError(f"LLM request failed: {last_error}")

    async def close(self) -> None:
        await self._client.close()


# singleton
llm_client = LLMClient()
