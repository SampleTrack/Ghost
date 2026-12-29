"""Streaming aiohttp direct document/media downloader with SSRF redirect validation."""

from __future__ import annotations

import asyncio
import mimetypes
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urljoin, urlsplit

import aiofiles
import aiohttp

from bot.downloaders.detector import classify_extension, validate_public_url
from bot.downloaders.ytdlp_engine import DownloadCancelledError, MediaItem
from bot.utils.formatting import sanitize_filename

CHUNK_SIZE = 64 * 1024  # 64 KB keeps memory flat on Render 512 MB RAM
MAX_REDIRECTS = 5
USER_AGENT = "Mozilla/5.0 (compatible; TelegramMediaDownloaderBot/1.0)"

CD_FILENAME_STAR_RE = re.compile(r"filename\*\s*=\s*(?:UTF-8''|utf-8'')([^;]+)")
CD_FILENAME_RE = re.compile(r'filename\s*=\s*"?([^";]+)"?')


class DirectDownloadError(Exception):
    """Raised when a direct HTTP download fails validation or transfer."""


@dataclass(slots=True)
class DirectProbe:
    """Lightweight HEAD/metadata preview for direct file URLs."""

    filename: str
    content_type: str | None
    content_length: int | None
    media_type: str


def extract_filename_from_headers(
    url: str,
    content_disposition: str | None,
    content_type: str | None,
) -> str:
    """Resolve a safe filename from Content-Disposition, URL path, and MIME type."""
    raw_name: str | None = None
    if content_disposition:
        m_star = CD_FILENAME_STAR_RE.search(content_disposition)
        if m_star:
            raw_name = unquote(m_star.group(1).strip())
        else:
            m = CD_FILENAME_RE.search(content_disposition)
            if m:
                raw_name = unquote(m.group(1).strip())

    if not raw_name:
        path_name = Path(urlsplit(url).path).name
        if path_name:
            raw_name = unquote(path_name)

    name = sanitize_filename(raw_name or "document", fallback="document")
    if "." not in Path(name).name and content_type:
        mime = content_type.split(";")[0].strip().lower()
        guessed = mimetypes.guess_extension(mime) or ""
        if guessed:
            name = sanitize_filename(f"{name}{guessed}", fallback=f"document{guessed}")
    return name


async def _open_with_safe_redirects(
    session: aiohttp.ClientSession,
    method: str,
    url: str,
    *,
    client_timeout: aiohttp.ClientTimeout,
    headers: dict[str, str] | None = None,
) -> tuple[aiohttp.ClientResponse, str]:
    current_url = url
    for _ in range(MAX_REDIRECTS + 1):
        await validate_public_url(current_url)
        resp = await session.request(
            method,
            current_url,
            headers=headers,
            allow_redirects=False,
            timeout=client_timeout,
        )
        if resp.status in {301, 302, 303, 307, 308}:
            location = resp.headers.get("Location")
            await resp.release()
            if not location:
                raise DirectDownloadError("Redirect response missing Location header.")
            current_url = urljoin(current_url, location)
            continue
        return resp, current_url
    raise DirectDownloadError("Too many HTTP redirects.")


def _cleanup_dir_files(directory: Path) -> None:
    for leftover in directory.iterdir():
        if leftover.is_file():
            leftover.unlink(missing_ok=True)


async def probe_direct_url(url: str, *, timeout_seconds: int = 20) -> DirectProbe:
    """Send HEAD (with Range GET fallback) to inspect filename, MIME type, and file size."""
    client_timeout = aiohttp.ClientTimeout(total=timeout_seconds)
    headers = {"User-Agent": USER_AGENT}
    async with aiohttp.ClientSession(headers=headers) as session:
        resp, final_url = await _open_with_safe_redirects(
            session, "HEAD", url, client_timeout=client_timeout
        )
        try:
            if resp.status in {403, 405}:
                await resp.release()
                resp, final_url = await _open_with_safe_redirects(
                    session,
                    "GET",
                    url,
                    client_timeout=client_timeout,
                    headers={"Range": "bytes=0-0"},
                )
            content_type = resp.headers.get("Content-Type")
            cd = resp.headers.get("Content-Disposition")
            cl_raw = resp.headers.get("Content-Length")
            content_range = resp.headers.get("Content-Range") or ""
            content_length: int | None = None
            if "/" in content_range:
                total_part = content_range.rsplit("/", 1)[-1].strip()
                if total_part.isdigit():
                    content_length = int(total_part)
            elif cl_raw and cl_raw.isdigit():
                content_length = int(cl_raw)
            filename = extract_filename_from_headers(final_url, cd, content_type)
            return DirectProbe(
                filename=filename,
                content_type=content_type,
                content_length=content_length,
                media_type=classify_extension(filename),
            )
        finally:
            await resp.release()


async def download_direct_file(
    url: str,
    *,
    job_dir: Path,
    max_bytes: int,
    timeout_seconds: int = 120,
    force_document: bool = True,
    cancel_event: Any = None,
    progress_callback: Callable[[int, int], Awaitable[None]] | None = None,
) -> MediaItem:
    """Stream a public HTTP/HTTPS file straight to disk while enforcing size and SSRF caps."""
    await asyncio.to_thread(job_dir.mkdir, parents=True, exist_ok=True)
    client_timeout = aiohttp.ClientTimeout(total=timeout_seconds, sock_read=30)
    headers = {"User-Agent": USER_AGENT}

    async with aiohttp.ClientSession(headers=headers) as session:
        resp, final_url = await _open_with_safe_redirects(
            session, "GET", url, client_timeout=client_timeout
        )
        try:
            if resp.status >= 400:
                raise DirectDownloadError(f"Source server returned HTTP {resp.status}.")

            cl_raw = resp.headers.get("Content-Length")
            total = int(cl_raw) if (cl_raw and cl_raw.isdigit()) else 0
            if total > max_bytes:
                limit_mb = max_bytes // (1024 * 1024)
                raise DirectDownloadError(f"File exceeds the {limit_mb} MB bot limit.")

            filename = extract_filename_from_headers(
                final_url,
                resp.headers.get("Content-Disposition"),
                resp.headers.get("Content-Type"),
            )
            dest_path = job_dir / filename
            downloaded = 0

            async with aiofiles.open(dest_path, "wb") as out:
                async for chunk in resp.content.iter_chunked(CHUNK_SIZE):
                    if cancel_event is not None and cancel_event.is_set():
                        raise DownloadCancelledError("Download cancelled by user.")
                    downloaded += len(chunk)
                    if downloaded > max_bytes:
                        limit_mb = max_bytes // (1024 * 1024)
                        raise DirectDownloadError(f"File exceeded the {limit_mb} MB bot limit.")
                    await out.write(chunk)
                    if progress_callback is not None:
                        await progress_callback(downloaded, total)

            if downloaded == 0:
                raise DirectDownloadError("Downloaded file is empty.")

            media_type = "document" if force_document else classify_extension(filename)
            return MediaItem(
                path=dest_path,
                media_type=media_type,
                title=filename,
                size_bytes=downloaded,
            )
        except Exception:
            await asyncio.to_thread(_cleanup_dir_files, job_dir)
            raise
        finally:
            await resp.release()
