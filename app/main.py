import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import settings
from app.core.logging import setup_logging
from app.core.database import init_db
from app.services.seed import seed_characters
from app.api.routes import api_router, webhook_router
from app.core.llm_client import llm_client

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    setup_logging()
    logger.info("Starting up...")
    await init_db()
    await seed_characters()

    # Register Telegram webhook
    try:
        from app.bot.bot import set_webhook
        await set_webhook()
    except Exception as e:
        logger.exception("Telegram webhook setup failed (continuing): %s", e)

    yield

    # Shutdown
    logger.info("Shutting down...")
    try:
        from app.bot.bot import delete_webhook
        await delete_webhook()
    except Exception:
        pass
    await llm_client.close()


app = FastAPI(
    title="AI Roleplay Platform",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # tighten in production
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router)
app.include_router(webhook_router)


@app.get("/")
async def root():
    return {"service": "AI Roleplay Platform", "status": "running"}
