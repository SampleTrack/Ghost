"""Short-lived pending download job tokens so inline callback_data stays under 64 bytes."""

from __future__ import annotations

import secrets
from datetime import UTC, datetime
from typing import Any

from motor.motor_asyncio import AsyncIOMotorCollection


class PendingJobsRepository:
    """Stores pending URL metadata & selectable formats with TTL expiration."""

    def __init__(self, collection: AsyncIOMotorCollection) -> None:
        self._col = collection

    async def create(
        self,
        *,
        user_id: int,
        url: str,
        canonical_url: str,
        platform: str,
        title: str,
        duration: int | None,
        is_direct: bool,
        formats: list[dict[str, Any]],
        thumbnail_url: str | None = None,
    ) -> str:
        token = secrets.token_hex(6)  # 12 ASCII chars -> fits easily in callback_data
        await self._col.insert_one(
            {
                "_id": token,
                "user_id": user_id,
                "url": url,
                "canonical_url": canonical_url,
                "platform": platform[:32],
                "title": title[:200],
                "duration": duration,
                "is_direct": is_direct,
                "formats": formats[:12],
                "thumbnail_url": thumbnail_url,
                "created_at": datetime.now(UTC),
            }
        )
        return token

    async def get(self, token: str) -> dict[str, Any] | None:
        return await self._col.find_one({"_id": token})

    async def delete(self, token: str) -> None:
        await self._col.delete_one({"_id": token})
