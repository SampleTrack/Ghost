"""User records, bans, daily quotas, and broadcast cursor."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

from motor.motor_asyncio import AsyncIOMotorCollection


def _today_utc() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d")


class UsersRepository:
    """Compact user storage keyed by Telegram user ID (_id)."""

    def __init__(self, collection: AsyncIOMotorCollection) -> None:
        self._col = collection

    async def upsert_user(self, user_id: int, first_name: str, username: str | None) -> dict[str, Any]:
        now = datetime.now(UTC)
        doc = await self._col.find_one_and_update(
            {"_id": user_id},
            {
                "$set": {
                    "first_name": first_name[:64],
                    "username": username[:32] if username else None,
                    "last_seen": now,
                },
                "$setOnInsert": {
                    "joined_at": now,
                    "banned": False,
                    "ban_reason": None,
                    "downloads": 0,
                    "bytes_sent": 0,
                    "daily_date": _today_utc(),
                    "daily_count": 0,
                },
            },
            upsert=True,
            return_document=True,
        )
        return doc or {"_id": user_id, "banned": False, "downloads": 0, "daily_count": 0}

    async def get_user(self, user_id: int) -> dict[str, Any] | None:
        return await self._col.find_one({"_id": user_id})

    async def is_banned(self, user_id: int) -> tuple[bool, str | None]:
        doc = await self._col.find_one({"_id": user_id}, {"banned": 1, "ban_reason": 1})
        if not doc:
            return False, None
        return bool(doc.get("banned", False)), doc.get("ban_reason")

    async def set_ban(self, user_id: int, banned: bool, reason: str | None = None) -> None:
        await self._col.update_one(
            {"_id": user_id},
            {
                "$set": {
                    "banned": banned,
                    "ban_reason": reason[:200] if (banned and reason) else None,
                },
                "$setOnInsert": {
                    "first_name": "",
                    "username": None,
                    "joined_at": datetime.now(UTC),
                    "last_seen": datetime.now(UTC),
                    "downloads": 0,
                    "bytes_sent": 0,
                    "daily_date": _today_utc(),
                    "daily_count": 0,
                },
            },
            upsert=True,
        )

    async def get_daily_usage(self, user_id: int) -> int:
        doc = await self._col.find_one({"_id": user_id}, {"daily_date": 1, "daily_count": 1})
        if not doc or doc.get("daily_date") != _today_utc():
            return 0
        return int(doc.get("daily_count", 0))

    async def can_download(self, user_id: int, daily_limit: int) -> tuple[bool, int]:
        """Check whether user is under daily_limit (0 = unlimited). Returns (allowed, used_today)."""
        used = await self.get_daily_usage(user_id)
        if daily_limit <= 0:
            return True, used
        return used < daily_limit, used

    async def record_download(self, user_id: int, size_bytes: int) -> None:
        today = _today_utc()
        doc = await self._col.find_one({"_id": user_id}, {"daily_date": 1})
        if doc and doc.get("daily_date") == today:
            await self._col.update_one(
                {"_id": user_id},
                {
                    "$inc": {
                        "downloads": 1,
                        "bytes_sent": max(0, int(size_bytes)),
                        "daily_count": 1,
                    },
                    "$set": {"last_seen": datetime.now(UTC)},
                },
            )
        else:
            await self._col.update_one(
                {"_id": user_id},
                {
                    "$inc": {
                        "downloads": 1,
                        "bytes_sent": max(0, int(size_bytes)),
                    },
                    "$set": {
                        "daily_date": today,
                        "daily_count": 1,
                        "last_seen": datetime.now(UTC),
                    },
                },
                upsert=True,
            )

    async def count_all(self) -> int:
        return int(await self._col.count_documents({}))

    async def count_banned(self) -> int:
        return int(await self._col.count_documents({"banned": True}))

    async def total_downloads_and_bytes(self) -> tuple[int, int]:
        pipeline = [
            {
                "$group": {
                    "_id": None,
                    "downloads": {"$sum": "$downloads"},
                    "bytes_sent": {"$sum": "$bytes_sent"},
                }
            }
        ]
        result = await self._col.aggregate(pipeline).to_list(length=1)
        if not result:
            return 0, 0
        return int(result[0].get("downloads", 0)), int(result[0].get("bytes_sent", 0))

    async def iter_active_user_ids(self) -> AsyncIterator[int]:
        cursor = self._col.find({"banned": {"$ne": True}}, {"_id": 1})
        async for doc in cursor:
            yield int(doc["_id"])
