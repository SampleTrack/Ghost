"""Telegram file_id cache keyed by canonical URL hash and format key."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from typing import Any

from motor.motor_asyncio import AsyncIOMotorCollection


def build_url_hash(canonical_url: str) -> str:
    """Return compact 24-char SHA-256 prefix identifying a canonical URL."""
    return hashlib.sha256(canonical_url.encode()).hexdigest()[:24]


def build_cache_key(canonical_url: str, format_key: str) -> str:
    """Return compact 32-char SHA-256 prefix for URL + format combination."""
    digest = hashlib.sha256(f"{canonical_url}|{format_key}".encode()).hexdigest()
    return digest[:32]


class CacheRepository:
    """Stores Telegram file_id references so repeated downloads cost zero bandwidth."""

    def __init__(self, collection: AsyncIOMotorCollection, *, enabled: bool = True) -> None:
        self._col = collection
        self.enabled = enabled

    async def get(self, canonical_url: str, format_key: str) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        key = build_cache_key(canonical_url, format_key)
        return await self._col.find_one({"_id": key})

    async def find_by_url(self, canonical_url: str) -> list[dict[str, Any]]:
        """Return all cached format entries for canonical_url (zero upstream requests)."""
        if not self.enabled:
            return []
        url_hash = build_url_hash(canonical_url)
        cursor = self._col.find({"url_hash": url_hash}).limit(10)
        return [doc async for doc in cursor]

    async def put(
        self,
        *,
        canonical_url: str,
        format_key: str,
        platform: str,
        media_type: str,
        file_id: str,
        title: str,
        size: int,
        file_name: str | None = None,
    ) -> None:
        if not self.enabled or not file_id:
            return
        key = build_cache_key(canonical_url, format_key)
        await self._col.replace_one(
            {"_id": key},
            {
                "_id": key,
                "url_hash": build_url_hash(canonical_url),
                "fmt": format_key[:32],
                "platform": platform[:32],
                "media_type": media_type[:16],
                "file_id": file_id,
                "title": title[:160],
                "file_name": file_name[:160] if file_name else None,
                "size": max(0, int(size)),
                "created_at": datetime.now(UTC),
            },
            upsert=True,
        )

    async def delete(self, canonical_url: str, format_key: str) -> None:
        key = build_cache_key(canonical_url, format_key)
        await self._col.delete_one({"_id": key})

    async def count_all(self) -> int:
        return int(await self._col.count_documents({}))
