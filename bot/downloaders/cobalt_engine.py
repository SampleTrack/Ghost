"""Optional self-hosted Cobalt API fallback for platforms rate-limiting datacenter IPs."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

import aiofiles
import aiohttp

from bot.downloaders.detector import classify_extension, validate_public_url
from bot.downloaders.direct_engine import CHUNK_SIZE, USER_AGENT, DirectDownloadError
from bot.downloaders.ytdlp_engine import DownloadCancelledError, MediaItem
from bot.utils.formatting import sanitize_filename

logger = logging.getLogger(__name__)


class CobaltFallbackError(Exception):
    """Raised when the configured Cobalt fallback endpoint cannot fulfill a request."""


def _same_origin(url_a: str, url_b: str) -> bool:
    a = urlsplit(url_a)
    b = urlsplit(url_b)
    return (a.scheme.lower(), (a.hostname or "").lower(), a.port) == (
        b.scheme.lower(),
        (b.hostname or "").lower(),
        b.port,
    )


def _cobalt_payload(url: str, format_key: str) -> dict[str, str]:
    payload: dict[str, str] = {"url": url, "filenameStyle": "basic"}
    if format_key in {"mp3", "m4a"}:
        payload["downloadMode"] = "audio"
        payload["audioFormat"] = "mp3" if format_key == "mp3" else "best"
        payload["audioBitrate"] = "192"
    elif format_key.startswith("v") and format_key[1:].isdigit():
        height = int(format_key[1:])
        payload["downloadMode"] = "auto"
        payload["videoQuality"] = str(height)
    else:
        payload["downloadMode"] = "auto"
        payload["videoQuality"] = "720"
    return payload


async def _stream_cobalt_target(
    session: aiohttp.ClientSession,
    media_url: str,
    *,
    cobalt_base_url: str,
    filename_hint: str,
    job_dir: Path,
    max_bytes: int,
    force_document: bool,
    force_audio: bool,
    cancel_event: Any,
    progress_callback: Callable[[int, int], Awaitable[None]] | None,
) -> MediaItem:
    await asyncio.to_thread(job_dir.mkdir, parents=True, exist_ok=True)
    current_url = media_url
    for _ in range(6):
        if not _same_origin(current_url, cobalt_base_url):
            await validate_public_url(current_url)
        resp = await session.get(current_url, allow_redirects=False)
        if resp.status in {301, 302, 303, 307, 308}:
            location = resp.headers.get("Location")
            await resp.release()
            if not location:
                raise CobaltFallbackError("Cobalt redirect missing Location header.")
            current_url = urljoin(current_url, location)
            continue
        break
    else:
        raise CobaltFallbackError("Too many redirects from Cobalt media URL.")

    try:
        if resp.status >= 400:
            raise CobaltFallbackError(f"Cobalt media stream returned HTTP {resp.status}.")
        cl_raw = resp.headers.get("Content-Length") or resp.headers.get("Estimated-Content-Length")
        total = int(cl_raw) if (cl_raw and cl_raw.isdigit()) else 0
        if total > max_bytes:
            raise DirectDownloadError(f"File exceeds the {max_bytes // (1024 * 1024)} MB bot limit.")

        filename = sanitize_filename(filename_hint or "media.mp4", fallback="media.mp4")
        dest_path = job_dir / filename
        downloaded = 0

        async with aiofiles.open(dest_path, "wb") as out:
            async for chunk in resp.content.iter_chunked(CHUNK_SIZE):
                if cancel_event is not None and cancel_event.is_set():
                    raise DownloadCancelledError("Download cancelled by user.")
                downloaded += len(chunk)
                if downloaded > max_bytes:
                    raise DirectDownloadError(
                        f"File exceeded the {max_bytes // (1024 * 1024)} MB bot limit."
                    )
                await out.write(chunk)
                if progress_callback is not None:
                    await progress_callback(downloaded, total)

        if downloaded == 0:
            raise CobaltFallbackError("Cobalt returned an empty file.")

        if force_document:
            media_type = "document"
        elif force_audio:
            media_type = "audio"
        else:
            media_type = classify_extension(filename)

        return MediaItem(
            path=dest_path,
            media_type=media_type,
            title=filename,
            size_bytes=downloaded,
        )
    finally:
        await resp.release()


async def download_with_cobalt(
    url: str,
    *,
    cobalt_api_url: str,
    cobalt_api_key: str | None,
    format_key: str,
    job_dir: Path,
    max_bytes: int,
    max_items: int = 10,
    timeout_seconds: int = 60,
    cancel_event: Any = None,
    progress_callback: Callable[[int, int], Awaitable[None]] | None = None,
) -> list[MediaItem]:
    """Request media via a configured Cobalt v10/v11 API instance and stream to disk."""
    endpoint = cobalt_api_url.rstrip("/") + "/"
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
    }
    if cobalt_api_key:
        headers["Authorization"] = f"Api-Key {cobalt_api_key}"

    client_timeout = aiohttp.ClientTimeout(total=timeout_seconds, sock_read=30)
    payload = _cobalt_payload(url, format_key)
    force_document = format_key == "doc"
    force_audio = format_key in {"mp3", "m4a"}

    async with aiohttp.ClientSession(headers=headers, timeout=client_timeout) as session:
        async with session.post(endpoint, json=payload) as resp:
            if resp.status >= 400:
                raise CobaltFallbackError(f"Cobalt API returned HTTP {resp.status}.")
            data = await resp.json(content_type=None)

        status = str(data.get("status", ""))
        if status in {"tunnel", "redirect"}:
            target_url = str(data.get("url") or "")
            if not target_url:
                raise CobaltFallbackError("Cobalt response missing media URL.")
            filename = str(data.get("filename") or "media.mp4")
            item = await _stream_cobalt_target(
                session,
                target_url,
                cobalt_base_url=cobalt_api_url,
                filename_hint=filename,
                job_dir=job_dir,
                max_bytes=max_bytes,
                force_document=force_document,
                force_audio=force_audio,
                cancel_event=cancel_event,
                progress_callback=progress_callback,
            )
            return [item]

        if status == "picker":
            picker = [p for p in (data.get("picker") or []) if isinstance(p, dict) and p.get("url")]
            if not picker:
                raise CobaltFallbackError("Cobalt returned an empty picker.")
            limit = max_items if format_key == "carousel" else 1
            items: list[MediaItem] = []
            for idx, entry in enumerate(picker[:limit], start=1):
                entry_type = str(entry.get("type") or "photo")
                ext = ".mp4" if entry_type == "video" else (".gif" if entry_type == "gif" else ".jpg")
                item = await _stream_cobalt_target(
                    session,
                    str(entry["url"]),
                    cobalt_base_url=cobalt_api_url,
                    filename_hint=f"item_{idx}{ext}",
                    job_dir=job_dir,
                    max_bytes=max_bytes,
                    force_document=force_document,
                    force_audio=force_audio,
                    cancel_event=cancel_event,
                    progress_callback=progress_callback if limit == 1 else None,
                )
                items.append(item)
            return items

        err = data.get("error") or {}
        err_code = err.get("code") if isinstance(err, dict) else status
        raise CobaltFallbackError(f"Cobalt error: {err_code or 'unknown'}")
