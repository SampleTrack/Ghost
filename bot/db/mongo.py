"""Async MongoDB connection manager with minimal Atlas M0-friendly indexes."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase
from pymongo.errors import OperationFailure

from bot.config import Settings
from bot.db.cache import CacheRepository
from bot.db.pending import PendingJobsRepository
from bot.db.settings import SettingsRepository
from bot.db.users import UsersRepository
from bot.version import SCHEMA_VERSION

logger = logging.getLogger(__name__)


class Database:
    """Wrapper owning the Motor client, collections, and lightweight repositories."""

    def __init__(self, config: Settings) -> None:
        self._config = config
        self._client: AsyncIOMotorClient | None = None
        self._db: AsyncIOMotorDatabase | None = None
        self.users: UsersRepository | None = None
        self.cache: CacheRepository | None = None
        self.pending: PendingJobsRepository | None = None
        self.settings: SettingsRepository | None = None

    @property
    def raw(self) -> AsyncIOMotorDatabase:
        if self._db is None:
            raise RuntimeError("Database is not connected yet")
        return self._db

    async def connect(self) -> None:
        """Connect to MongoDB, verify connectivity, and ensure minimal TTL indexes."""
        self._client = AsyncIOMotorClient(
            self._config.mongo_uri,
            serverSelectionTimeoutMS=10_000,
            connectTimeoutMS=10_000,
            socketTimeoutMS=20_000,
            maxPoolSize=10,
            tz_aware=True,
        )
        self._db = self._client[self._config.mongo_db_name]
        await self._client.admin.command("ping")

        self.users = UsersRepository(self._db["users"])
        self.cache = CacheRepository(self._db["media_cache"], enabled=self._config.cache_enabled)
        self.pending = PendingJobsRepository(self._db["pending_jobs"])
        self.settings = SettingsRepository(self._db["bot_settings"], defaults=self._config)

        await self._ensure_indexes()
        await self.settings.ensure_initialized(schema_version=SCHEMA_VERSION)
        logger.info("Connected to MongoDB database '%s' (schema v%s)", self._config.mongo_db_name, SCHEMA_VERSION)

    async def _ensure_ttl_index(self, collection_name: str, field: str, ttl_seconds: int) -> None:
        collection = self.raw[collection_name]
        index_name = f"ttl_{field}"
        try:
            await collection.create_index(field, name=index_name, expireAfterSeconds=ttl_seconds)
        except OperationFailure as exc:
            # Handle changed TTL value (IndexOptionsConflict = 85) cleanly.
            if exc.code == 85:
                await self.raw.command(
                    "collMod",
                    collection_name,
                    index={"name": index_name, "expireAfterSeconds": ttl_seconds},
                )
            else:
                raise

    async def _ensure_indexes(self) -> None:
        # Keep index footprint tiny for Atlas M0 free tier (512 MB cap).
        await self._ensure_ttl_index(
            "media_cache",
            "created_at",
            self._config.cache_ttl_days * 86_400,
        )
        await self._ensure_ttl_index(
            "pending_jobs",
            "created_at",
            self._config.pending_ttl_minutes * 60,
        )
        await self.raw["media_cache"].create_index("url_hash", name="idx_url_hash", sparse=True)

    async def ping(self) -> bool:
        """Return True if MongoDB responds to ping, False otherwise."""
        if self._client is None:
            return False
        try:
            await self._client.admin.command("ping")
            return True
        except Exception:
            return False

    async def db_stats_summary(self) -> dict[str, int | float]:
        """Return lightweight collection counts and storage size for /stats."""
        assert self.users is not None and self.cache is not None
        users_count = await self.users.count_all()
        banned_count = await self.users.count_banned()
        cache_count = await self.cache.count_all()
        storage_mb = 0.0
        try:
            stats = await self.raw.command("dbStats")
            storage_mb = round(float(stats.get("dataSize", 0) + stats.get("indexSize", 0)) / (1024 * 1024), 2)
        except Exception as exc:
            logger.debug("Could not fetch dbStats: %s", exc)
        return {
            "users": users_count,
            "banned": banned_count,
            "cached_media": cache_count,
            "storage_mb": storage_mb,
            "checked_at": int(datetime.now(UTC).timestamp()),
        }

    async def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None
            self._db = None
            logger.info("MongoDB connection closed")
