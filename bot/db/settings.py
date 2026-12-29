"""Global bot settings persisted in MongoDB (survives Render restarts)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from motor.motor_asyncio import AsyncIOMotorCollection

from bot.config import Settings

GLOBAL_DOC_ID = "global"


class SettingsRepository:
    """Single-document runtime configuration overrides persisted across deploys."""

    def __init__(self, collection: AsyncIOMotorCollection, defaults: Settings) -> None:
        self._col = collection
        self._defaults = defaults

    async def ensure_initialized(self, *, schema_version: int) -> None:
        now = datetime.now(UTC)
        await self._col.update_one(
            {"_id": GLOBAL_DOC_ID},
            {
                "$setOnInsert": {
                    "schema_version": schema_version,
                    "force_sub_channel": self._defaults.force_sub_channel,
                    "maintenance_mode": False,
                    "max_file_mb": self._defaults.max_file_size_mb,
                    "daily_limit": self._defaults.daily_download_limit,
                    "cookies_b64": None,
                    "cookies_updated_at": None,
                    "cookies_updated_by": None,
                    "created_at": now,
                },
                "$set": {
                    "schema_version": schema_version,
                    "updated_at": now,
                },
            },
            upsert=True,
        )

    async def get(self) -> dict[str, Any]:
        doc = await self._col.find_one({"_id": GLOBAL_DOC_ID})
        if doc:
            return doc
        return {
            "_id": GLOBAL_DOC_ID,
            "force_sub_channel": self._defaults.force_sub_channel,
            "maintenance_mode": False,
            "max_file_mb": self._defaults.max_file_size_mb,
            "daily_limit": self._defaults.daily_download_limit,
            "cookies_b64": None,
            "cookies_updated_at": None,
        }

    async def set_fields(self, **fields: Any) -> None:
        fields["updated_at"] = datetime.now(UTC)
        await self._col.update_one(
            {"_id": GLOBAL_DOC_ID},
            {"$set": fields},
            upsert=True,
        )
