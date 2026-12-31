from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Telegram
    BOT_TOKEN: str = Field(default="", alias="BOT_TOKEN")
    WEBHOOK_URL: str = Field(default="", alias="WEBHOOK_URL")
    WEBHOOK_SECRET: str = Field(default="", alias="WEBHOOK_SECRET")

    # DB
    DATABASE_URL: str = Field(alias="DATABASE_URL")

    # LLM
    LLM_API_KEY: str = Field(alias="LLM_API_KEY")
    LLM_BASE_URL: str = Field(default="https://openrouter.ai/api/v1", alias="LLM_BASE_URL")
    FREE_MODEL: str = Field(alias="FREE_MODEL")
    VIP_MODEL: str = Field(alias="VIP_MODEL")

    # App tuning
    LLM_MAX_CONCURRENCY: int = Field(default=8, alias="LLM_MAX_CONCURRENCY")
    FREE_DAILY_LIMIT: int = Field(default=15, alias="FREE_DAILY_LIMIT")
    LOG_LEVEL: str = Field(default="INFO", alias="LOG_LEVEL")

    # History windows
    FREE_HISTORY_WINDOW: int = 10
    VIP_HISTORY_WINDOW: int = 20


settings = Settings()
