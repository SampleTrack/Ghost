"""Async wrapper around yt-dlp for multi-platform video, audio, and carousel extraction."""

from __future__ import annotations

import asyncio
import logging
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yt_dlp
from yt_dlp.utils import DownloadError

from bot.downloaders.detector import classify_extension, is_social_carousel_platform
from bot.utils.formatting import format_bytes, sanitize_filename

logger = logging.getLogger(__name__)


class DownloadCancelledError(Exception):
    """Raised when a user or admin cancels an in-progress download."""


@dataclass(slots=True)
class MediaItem:
    """Single downloaded media artifact ready for Telegram upload."""

    path: Path
    media_type: str  # "video", "audio", "photo", "document"
    title: str
    size_bytes: int
    duration: int | None = None
    width: int | None = None
    height: int | None = None
    performer: str | None = None
    thumbnail_path: Path | None = None


@dataclass(slots=True)
class ProbeResult:
    """Metadata and selectable format options returned before download."""

    title: str
    duration: int | None
    thumbnail_url: str | None
    formats: list[dict[str, Any]]
    is_carousel: bool = False
    item_count: int = 1


def _has_deno() -> bool:
    return shutil.which("deno") is not None


def _has_ffmpeg() -> bool:
    return shutil.which("ffmpeg") is not None


def _base_ydl_opts(
    *,
    cookie_path: Path | None = None,
    proxy: str | None = None,
    socket_timeout: int = 30,
) -> dict[str, Any]:
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "no_color": True,
        "socket_timeout": socket_timeout,
        "retries": 3,
        "fragment_retries": 3,
        "geo_bypass": True,
        "nocheckcertificate": False,
        "concurrent_fragment_downloads": 2,
    }
    if cookie_path and cookie_path.exists():
        opts["cookiefile"] = str(cookie_path)
    if proxy:
        opts["proxy"] = proxy
    if _has_deno():
        opts["js_runtimes"] = {"deno": {}}
    return opts


def _estimate_size(fmt: dict[str, Any]) -> int | None:
    for key in ("filesize", "filesize_approx"):
        val = fmt.get(key)
        if isinstance(val, (int, float)) and val > 0:
            return int(val)
    return None


def build_format_options(info: dict[str, Any], max_bytes: int) -> list[dict[str, Any]]:
    """Build compact selectable Telegram button options from a yt-dlp info dict."""
    raw_formats: list[dict[str, Any]] = info.get("formats") or []
    entries: list[dict[str, Any]] = [e for e in (info.get("entries") or []) if isinstance(e, dict)]

    # Multi-item carousel (e.g. Instagram album / X multi-media post)
    if entries and len(entries) > 1:
        return [
            {"key": "carousel", "label": f"Download All ({len(entries)} items)", "kind": "carousel", "size": None},
            {"key": "best", "label": "Best First Item", "kind": "video", "size": None},
        ]

    # Pick best audio size as reference when estimating merged DASH video+audio sizes
    best_audio_size = 0
    for fmt in raw_formats:
        if fmt.get("vcodec") == "none" and fmt.get("acodec") not in (None, "none"):
            est = _estimate_size(fmt) or 0
            if est > best_audio_size:
                best_audio_size = est

    heights_seen: dict[int, int] = {}
    has_video = False
    for fmt in raw_formats:
        vcodec = fmt.get("vcodec")
        height = fmt.get("height")
        if vcodec not in (None, "none") and isinstance(height, int) and height > 0:
            has_video = True
            size = _estimate_size(fmt) or 0
            if fmt.get("acodec") in (None, "none") and best_audio_size:
                size += best_audio_size
            # Keep smallest/reasonable estimate per standard tier
            if height not in heights_seen or (size and (heights_seen[height] == 0 or size < heights_seen[height])):
                heights_seen[height] = size

    options: list[dict[str, Any]] = []
    if has_video:
        target_buckets = (
            (1080, 900, 1080),
            (720, 600, 720),
            (480, 400, 480),
            (360, 200, 399),
        )
        added_heights: set[int] = set()
        for tier, min_h, max_h in target_buckets:
            candidates = [h for h in heights_seen if min_h <= h <= max_h and h not in added_heights]
            if not candidates:
                continue
            chosen = max(candidates)
            est = heights_seen.get(chosen) or None
            if est and est > max_bytes:
                continue
            added_heights.add(chosen)
            size_hint = f" (~{format_bytes(est)})" if est else ""
            options.append(
                {
                    "key": f"v{tier}",
                    "label": f"{chosen}p MP4{size_hint}",
                    "kind": "video",
                    "height": tier,
                    "size": est,
                }
            )

        options.append({"key": "best", "label": "Best Video", "kind": "video", "size": None})
        options.append({"key": "doc", "label": "Video as Document", "kind": "document", "size": None})

    if _has_ffmpeg():
        options.append({"key": "mp3", "label": "Audio MP3", "kind": "audio", "size": None})
    options.append({"key": "m4a", "label": "Audio M4A", "kind": "audio", "size": None})

    # If extractor returned no video formats and no audio (e.g. direct image post), offer best fallback
    if not options:
        options.append({"key": "best", "label": "Download Media", "kind": "best", "size": None})
    return options[:8]


def _format_selector_for_key(key: str, *, has_ffmpeg: bool) -> tuple[str, list[dict[str, Any]], str]:
    """Return (yt-dlp format selector, postprocessors, upload media kind)."""
    if key == "mp3":
        if has_ffmpeg:
            return (
                "bestaudio/best",
                [
                    {
                        "key": "FFmpegExtractAudio",
                        "preferredcodec": "mp3",
                        "preferredquality": "192",
                    },
                    {"key": "FFmpegMetadata"},
                ],
                "audio",
            )
        return ("bestaudio[ext=m4a]/bestaudio/best", [], "audio")

    if key == "m4a":
        if has_ffmpeg:
            return (
                "bestaudio[ext=m4a]/bestaudio/best",
                [
                    {
                        "key": "FFmpegExtractAudio",
                        "preferredcodec": "m4a",
                        "preferredquality": "192",
                    },
                ],
                "audio",
            )
        return ("bestaudio[ext=m4a]/bestaudio/best", [], "audio")

    if key.startswith("v") and key[1:].isdigit():
        height = int(key[1:])
        if has_ffmpeg:
            selector = (
                f"bestvideo[height<={height}][ext=mp4]+bestaudio[ext=m4a]/"
                f"bestvideo[height<={height}]+bestaudio/"
                f"best[height<={height}][ext=mp4]/best[height<={height}]/best"
            )
        else:
            selector = f"best[height<={height}][ext=mp4]/best[height<={height}]/best"
        return (selector, [], "video")

    if key == "doc":
        selector = "bestvideo[ext=mp4]+bestaudio[ext=m4a]/bestvideo+bestaudio/best" if has_ffmpeg else "best"
        return (selector, [], "document")

    if key == "carousel":
        selector = "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best" if has_ffmpeg else "best"
        return (selector, [], "carousel")

    selector = "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best" if has_ffmpeg else "best"
    return (selector, [], "video")


def friendly_ytdlp_error(exc: Exception, max_file_mb: int) -> str:
    """Convert raw yt-dlp errors into concise, user-friendly guidance."""
    msg = str(exc)
    low = msg.lower()
    if "file is larger than max-filesize" in low:
        return f"This file exceeds the bot's size limit ({max_file_mb} MB). Try a lower quality or Audio option."
    if "private video" in low or "is private" in low:
        return "This media is private and cannot be downloaded without authorized cookies."
    if "sign in to confirm" in low or "login required" in low or "cookies" in low:
        return "This platform requested sign-in or bot verification. Ask the bot admin to configure fresh cookies."
    if "unsupported url" in low:
        return "This URL is not supported for extraction."
    if "http error 429" in low or "too many requests" in low:
        return "Rate-limited by the source platform. Please try again in a few minutes."
    if "video unavailable" in low or "not available" in low or "404" in low:
        return "This media is unavailable, deleted, or region-restricted."
    return "Could not extract or download media from this link. Please verify the link is public and try again."


def _probe_sync(
    url: str,
    *,
    max_bytes: int,
    max_carousel_items: int,
    cookie_path: Path | None,
    proxy: str | None,
    socket_timeout: int,
) -> ProbeResult:
    opts = _base_ydl_opts(cookie_path=cookie_path, proxy=proxy, socket_timeout=socket_timeout)
    allow_carousel = is_social_carousel_platform(url)
    opts["noplaylist"] = not allow_carousel
    if allow_carousel:
        opts["playlistend"] = max_carousel_items
    else:
        opts["extract_flat"] = False

    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
        if not info:
            raise DownloadError("No media metadata returned.")

    entries = [e for e in (info.get("entries") or []) if isinstance(e, dict)]
    if entries and not allow_carousel:
        info = entries[0]
        entries = []

    title = str(info.get("title") or info.get("description") or "Media").strip()[:160]
    duration = int(info["duration"]) if isinstance(info.get("duration"), (int, float)) else None
    thumbnail_url = info.get("thumbnail")
    formats = build_format_options(info, max_bytes=max_bytes)

    return ProbeResult(
        title=title,
        duration=duration,
        thumbnail_url=thumbnail_url if isinstance(thumbnail_url, str) else None,
        formats=formats,
        is_carousel=len(entries) > 1,
        item_count=len(entries) if entries else 1,
    )


async def probe_url(
    url: str,
    *,
    max_bytes: int,
    max_carousel_items: int = 10,
    cookie_path: Path | None = None,
    proxy: str | None = None,
    socket_timeout: int = 30,
) -> ProbeResult:
    """Extract metadata and selectable formats in a worker thread."""
    return await asyncio.to_thread(
        _probe_sync,
        url,
        max_bytes=max_bytes,
        max_carousel_items=max_carousel_items,
        cookie_path=cookie_path,
        proxy=proxy,
        socket_timeout=socket_timeout,
    )


def _find_thumbnail(job_dir: Path, stem: str | None = None) -> Path | None:
    patterns = [f"{stem}.*"] if stem else ["*"]
    for pattern in patterns:
        for candidate in job_dir.glob(pattern):
            if candidate.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"} and candidate.is_file():
                return candidate
    return None


def _collect_media_items(
    job_dir: Path,
    info: dict[str, Any],
    preferred_kind: str,
    fallback_title: str,
) -> list[MediaItem]:
    entries = [e for e in (info.get("entries") or []) if isinstance(e, dict)] if preferred_kind == "carousel" else [info]
    if not entries:
        entries = [info]

    items: list[MediaItem] = []
    seen_paths: set[Path] = set()

    for entry in entries:
        requested = entry.get("requested_downloads") or []
        candidate_path: Path | None = None
        for req in requested:
            fp = req.get("filepath")
            if fp and Path(fp).is_file():
                candidate_path = Path(fp)
                break
        if candidate_path is None:
            filename = entry.get("_filename")
            if filename and Path(filename).is_file():
                candidate_path = Path(filename)

        if candidate_path is None or candidate_path in seen_paths:
            continue
        if candidate_path.suffix.lower() in {".part", ".ytdl", ".temp"}:
            continue
        seen_paths.add(candidate_path)

        size_bytes = candidate_path.stat().st_size
        detected_kind = classify_extension(candidate_path.name)
        if preferred_kind == "document":
            media_type = "document"
        elif preferred_kind == "audio":
            media_type = "audio"
        elif preferred_kind == "carousel":
            media_type = detected_kind
        else:
            media_type = "photo" if detected_kind == "photo" else ("audio" if detected_kind == "audio" else "video")

        title = str(entry.get("title") or fallback_title).strip()[:160]
        duration = int(entry["duration"]) if isinstance(entry.get("duration"), (int, float)) else None
        width = int(entry["width"]) if isinstance(entry.get("width"), (int, float)) else None
        height = int(entry["height"]) if isinstance(entry.get("height"), (int, float)) else None
        performer = entry.get("artist") or entry.get("uploader") or entry.get("channel")
        thumb = _find_thumbnail(job_dir, candidate_path.stem) if media_type in {"video", "audio"} else None

        items.append(
            MediaItem(
                path=candidate_path,
                media_type=media_type,
                title=title,
                size_bytes=size_bytes,
                duration=duration,
                width=width,
                height=height,
                performer=str(performer)[:80] if performer else None,
                thumbnail_path=thumb,
            )
        )

    # Fallback scan if yt-dlp postprocessor renamed output file unexpectedly
    if not items:
        media_files = sorted(
            p
            for p in job_dir.iterdir()
            if p.is_file()
            and p.suffix.lower() not in {".part", ".ytdl", ".temp", ".info.json", ".description"}
            and not p.name.startswith("tg_thumb")
        )
        # Prefer non-image files when downloading video/audio
        if preferred_kind in {"video", "audio", "document"}:
            non_img = [p for p in media_files if classify_extension(p.name) != "photo"]
            if non_img:
                media_files = non_img
        for file_path in media_files:
            detected_kind = classify_extension(file_path.name)
            media_type = preferred_kind if preferred_kind in {"audio", "document"} else detected_kind
            if media_type == "carousel":
                media_type = detected_kind
            items.append(
                MediaItem(
                    path=file_path,
                    media_type=media_type,
                    title=fallback_title,
                    size_bytes=file_path.stat().st_size,
                    thumbnail_path=_find_thumbnail(job_dir) if media_type in {"video", "audio"} else None,
                )
            )
    return items


def _download_sync(
    url: str,
    *,
    job_dir: Path,
    format_key: str,
    max_bytes: int,
    max_carousel_items: int,
    cookie_path: Path | None,
    proxy: str | None,
    socket_timeout: int,
    cancel_event: Any,
    progress_callback: Callable[[int, int, float | None, float | None], None] | None,
) -> list[MediaItem]:
    has_ffmpeg = _has_ffmpeg()
    selector, postprocessors, upload_kind = _format_selector_for_key(format_key, has_ffmpeg=has_ffmpeg)

    def _hook(status: dict[str, Any]) -> None:
        if cancel_event is not None and cancel_event.is_set():
            raise DownloadCancelledError("Download cancelled by user.")
        if progress_callback is None:
            return
        if status.get("status") == "downloading":
            downloaded = int(status.get("downloaded_bytes") or 0)
            total = int(status.get("total_bytes") or status.get("total_bytes_estimate") or 0)
            speed = status.get("speed")
            eta = status.get("eta")
            progress_callback(
                downloaded,
                total,
                float(speed) if isinstance(speed, (int, float)) else None,
                float(eta) if isinstance(eta, (int, float)) else None,
            )

    opts = _base_ydl_opts(cookie_path=cookie_path, proxy=proxy, socket_timeout=socket_timeout)
    opts.update(
        {
            "format": selector,
            "paths": {"home": str(job_dir)},
            "outtmpl": "%(title).80B [%(id)s].%(ext)s",
            "max_filesize": max_bytes,
            "noplaylist": format_key != "carousel",
            "writethumbnail": upload_kind in {"video", "audio"},
            "progress_hooks": [_hook],
            "postprocessors": postprocessors,
            "merge_output_format": "mp4" if (has_ffmpeg and upload_kind in {"video", "document"}) else None,
        }
    )
    if format_key == "carousel":
        opts["playlistend"] = max_carousel_items

    # Drop None values so yt-dlp doesn't complain
    opts = {k: v for k, v in opts.items() if v is not None}

    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        if not info:
            raise DownloadError("Download completed without output metadata.")

    fallback_title = sanitize_filename(str(info.get("title") or "Media"), fallback="media")
    items = _collect_media_items(job_dir, info, upload_kind, fallback_title)
    if not items:
        raise DownloadError("No output file was produced.")

    for item in items:
        if item.size_bytes > max_bytes:
            raise DownloadError("File is larger than max-filesize")
    return items


async def download_with_ytdlp(
    url: str,
    *,
    job_dir: Path,
    format_key: str,
    max_bytes: int,
    max_carousel_items: int = 10,
    cookie_path: Path | None = None,
    proxy: str | None = None,
    socket_timeout: int = 30,
    cancel_event: Any = None,
    async_progress: Callable[[int, int, float | None, float | None], Any] | None = None,
) -> list[MediaItem]:
    """Download media with yt-dlp in a thread executor and bridge progress safely."""
    loop = asyncio.get_running_loop()

    def _bridge(current: int, total: int, speed: float | None, eta: float | None) -> None:
        if async_progress is None:
            return
        asyncio.run_coroutine_threadsafe(async_progress(current, total, speed, eta), loop)

    return await asyncio.to_thread(
        _download_sync,
        url,
        job_dir=job_dir,
        format_key=format_key,
        max_bytes=max_bytes,
        max_carousel_items=max_carousel_items,
        cookie_path=cookie_path,
        proxy=proxy,
        socket_timeout=socket_timeout,
        cancel_event=cancel_event,
        progress_callback=_bridge if async_progress else None,
    )
