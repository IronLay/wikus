"""
Manual DB initializer. Run locally:
    python -m scripts.init_db
"""
import asyncio
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.database import init_db  # noqa: E402
from app.services.seed import seed_characters  # noqa: E402
from app.core.logging import setup_logging  # noqa: E402


async def main() -> None:
    setup_logging()
    await init_db()
    await seed_characters()
    print("✅ DB initialized and seeded.")


if __name__ == "__main__":
    asyncio.run(main())
