import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from beanie import init_beanie
from pymongo import AsyncMongoClient

from app.config import get_settings
from app.models import BrokenUser, User
from app.monitoring import register_command_logger

logger = logging.getLogger(__name__)

@asynccontextmanager
async def mongo_client() -> AsyncIterator[AsyncMongoClient]:

    settings = get_settings()

    if settings.log_mongo_commands:
        # rejestracja musi nastąpić przed utworzeniem klienta
        register_command_logger()

    client: AsyncMongoClient = AsyncMongoClient(
        settings.mongo_uri,
        # krótki timeout, żeby błąd konfiguracji był widoczny od razu
        serverSelectionTimeoutMS=5_000,
        # daty wracają z bazy jako aware, reguła porównuje je z datetime.now(UTC)
        tz_aware=True,
    )

    try:
        await init_beanie(
            database=client[settings.mongo_db_name],
            document_models=[BrokenUser, User],
        )
        logger.info("Connected to MongoDB, database=%s", settings.mongo_db_name)
        yield client
    finally:
        await client.close()
