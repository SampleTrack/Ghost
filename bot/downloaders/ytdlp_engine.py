"""Async wrapper around yt-dlp with anti-429 retry ladder, impersonation, and client rotation."""

from __future__ import annotations

import asyncio
import logging
import random
import re
import shutil
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yt_dlp
from yt_dlp.utils import DownloadError

from bot.core.resilience import ProxyPool, RateLimitTracker
from bot.downloaders.detector import classify_extension, is_social_carousel_platform
from bot.utils.formatting import format_bytes, sanitize_filename

logger = logging.getLogger(__name__)

ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
URL_IN_ERR_RE = re.compile(r"https?://\S+")

DESKTOP_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/136.0.0.0 Safari/537.36"
)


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


@dataclass(frozen=True, slots=True)
class RetryStrategy:
    """Single extraction attempt configuration in the anti-429 fallback ladder."""

    name: str
    use_cookies: bool = True
    proxy: str | None = None
    impersonate_client: str | None = None
    youtube_clients: tuple[str, ...] | None = None


def _find_deno_path() -> str | None:
    on_path = shutil.which("deno")
    if on_path:
        return on_path
    exe_dir = Path(sys.executable).parent
    for candidate in (exe_dir / "deno", exe_dir / "deno.exe"):
        if candidate.is_file():
            return str(candidate)
    return None


def _has_deno() -> bool:
    return _find_deno_path() is not None


def _has_ffmpeg() -> bool:
    return shutil.which("ffmpeg") is not None


def _has_curl_cffi() -> bool:
    try:
        import curl_cffi  # noqa: F401
    except ImportError:
        return False
    return True


def _make_impersonate_target(client: str | None) -> Any | None:
    if not client or client in {"none", "off", "false", "0"} or not _has_curl_cffi():
        return None
    try:
        from yt_dlp.networking.impersonate import ImpersonateTarget

        return ImpersonateTarget(client)
    except Exception:
        return None


def get_runtime_capabilities() -> dict[str, bool]:
    """Return runtime binary/library availability for /diag and /stats."""
    return {
        "ffmpeg": _has_ffmpeg(),
        "deno": _has_deno(),
        "curl_cffi": _has_curl_cffi(),
    }


YTDLP_REPORT_BOILERPLATE_RE = re.compile(
    r";?\s*please report this issue on.*?(?:yt-dlp\s+-U|$)",
    re.IGNORECASE,
)


def sanitize_error_detail(exc: Exception, *, max_len: int = 200) -> str:
    """Return a compact, safe one-line summary of a yt-dlp error without ANSI codes, URLs, or report noise."""
    raw = ANSI_RE.sub("", str(exc))
    raw = raw.replace("ERROR:", "").strip()
    raw = YTDLP_REPORT_BOILERPLATE_RE.sub("", raw)
    raw = URL_IN_ERR_RE.sub("[url]", raw)
    raw = re.sub(r"\s+", " ", raw).strip(" ;.,")
    if len(raw) > max_len:
        raw = raw[: max_len - 1].rstrip() + "…"
    return raw or type(exc).__name__


def is_youtube_url(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    return any(
        host == d or host.endswith("." + d)
        for d in ("youtube.com", "youtu.be", "m.youtube.com", "music.youtube.com", "youtube-nocookie.com")
    )


def is_rate_limit_error(exc: Exception) -> bool:
    low = str(exc).lower()
    return any(
        needle in low
        for needle in (
            "http error 429",
            "too many requests",
            "rate limit",
            "rate-limit",
            "please wait a few minutes",
        )
    )


def is_bot_or_auth_error(exc: Exception) -> bool:
    low = str(exc).lower()
    return any(
        needle in low
        for needle in (
            "sign in to confirm",
            "login required",
            "not a bot",
            "http error 403",
            "forbidden",
            "checkpoint",
            "instagram api is not granting access",
            "empty media response",
            "unable to download json",
        )
    )


def is_network_or_dns_error(exc: Exception) -> bool:
    low = str(exc).lower()
    return any(
        needle in low
        for needle in (
            "curl:",
            "could not resolve host",
            "failed to perform",
            "timed out",
            "connection reset",
            "connection aborted",
            "network is unreachable",
            "name or service not known",
            "ssl",
        )
    )


def is_retryable_error(exc: Exception) -> bool:
    """Return True only when switching client/impersonation/proxy could plausibly succeed."""
    if isinstance(exc, DownloadCancelledError):
        return False
    low = str(exc).lower()
    non_retryable = (
        "file is larger than max-filesize",
        "unsupported url",
        "private video",
        "is private",
        "video has been removed",
        "account associated with this video has been terminated",
    )
    if any(token in low for token in non_retryable):
        return False
    return is_rate_limit_error(exc) or is_bot_or_auth_error(exc) or is_network_or_dns_error(exc) or any(
        token in low
        for token in (
            "temporarily unavailable",
            "requested format is not available",
            "unable to download webpage",
            "unable to extract",
            "failed to extract",
            "player response",
            "initial data",
            "drm protected",
            "impersonat",
            "http error 400",
            "http error 5",
        )
    )


def build_retry_strategies(
    url: str,
    *,
    has_cookies: bool,
    impersonate: str = "chrome",
    proxy_candidates: list[str | None] | None = None,
) -> list[RetryStrategy]:
    """Build an ordered fallback ladder starting with fast native Python IPv4.

    curl_cffi impersonation is intentionally placed *after* plain Python requests because
    bundled libcurl c-ares DNS can stall 30-60s inside some containerized environments.
    """
    proxies = proxy_candidates or [None]
    primary_proxy = proxies[0]
    imp = impersonate if (impersonate and impersonate not in {"none", "off", "false", "0"}) else None
    alt_imp = "safari" if imp == "chrome" else None
    strategies: list[RetryStrategy] = []

    if is_youtube_url(url):
        strategies.append(
            RetryStrategy("yt-primary", use_cookies=has_cookies, proxy=primary_proxy, impersonate_client=None)
        )
        strategies.append(
            RetryStrategy(
                "yt-android-vr-visionos",
                use_cookies=False,
                proxy=proxies[1] if len(proxies) > 1 else primary_proxy,
                impersonate_client=None,
                youtube_clients=("android_vr", "visionos"),
            )
        )
        strategies.append(
            RetryStrategy(
                "yt-visionos",
                use_cookies=False,
                proxy=proxies[-1],
                impersonate_client=None,
                youtube_clients=("visionos",),
            )
        )
        strategies.append(
            RetryStrategy(
                "yt-tv-mweb",
                use_cookies=has_cookies,
                proxy=proxies[-1],
                impersonate_client=None,
                youtube_clients=("tv", "mweb"),
            )
        )
        strategies.append(
            RetryStrategy(
                "yt-safari-embedded",
                use_cookies=False,
                proxy=proxies[-1],
                impersonate_client=None,
                youtube_clients=("web_safari", "web_embedded"),
            )
        )
        if imp:
            strategies.append(
                RetryStrategy(
                    "yt-impersonate",
                    use_cookies=has_cookies,
                    proxy=proxies[-1],
                    impersonate_client=imp,
                )
            )
    else:
        strategies.append(
            RetryStrategy("primary", use_cookies=has_cookies, proxy=primary_proxy, impersonate_client=None)
        )
        if len(proxies) > 1:
            for idx, extra_proxy in enumerate(proxies[1:], start=2):
                strategies.append(
                    RetryStrategy(
                        f"proxy-{idx}",
                        use_cookies=has_cookies,
                        proxy=extra_proxy,
                        impersonate_client=None,
                    )
                )
        if has_cookies:
            strategies.append(
                RetryStrategy(
                    "anonymous",
                    use_cookies=False,
                    proxy=proxies[-1],
                    impersonate_client=None,
                )
            )
        if imp:
            strategies.append(
                RetryStrategy(
                    f"impersonate-{imp}",
                    use_cookies=has_cookies,
                    proxy=proxies[-1],
                    impersonate_client=imp,
                )
            )
        if alt_imp:
            strategies.append(
                RetryStrategy(
                    f"impersonate-{alt_imp}",
                    use_cookies=has_cookies,
                    proxy=proxies[-1],
                    impersonate_client=alt_imp,
                )
            )

    deduped: list[RetryStrategy] = []
    seen: set[tuple[Any, ...]] = set()
    for s in strategies:
        key = (s.use_cookies, s.proxy, s.impersonate_client, s.youtube_clients)
        if key not in seen:
            seen.add(key)
            deduped.append(s)
    return deduped


def _base_ydl_opts(
    *,
    cookie_path: Path | None = None,
    strategy: RetryStrategy | None = None,
    proxy: str | None = None,
    socket_timeout: int = 30,
    force_ipv4: bool = True,
    sleep_requests: float = 0.0,
) -> dict[str, Any]:
    chosen_proxy = strategy.proxy if strategy is not None else proxy
    use_cookies = strategy.use_cookies if strategy is not None else True

    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "no_color": True,
        "socket_timeout": socket_timeout,
        "retries": 2,
        "fragment_retries": 3,
        "extractor_retries": 1,
        "geo_bypass": True,
        "nocheckcertificate": False,
        "concurrent_fragment_downloads": 2,
        "force_ipv4": force_ipv4,
        "retry_sleep_functions": {
            "http": lambda n: min(6.0, 0.6 * (2**n)),
            "fragment": lambda n: min(6.0, 0.5 * (2**n)),
            "extractor": lambda n: min(5.0, 0.6 * (2**n)),
        },
        "http_headers": {"Accept-Language": "en-US,en;q=0.9"},
    }
    if sleep_requests > 0:
        opts["sleep_interval_requests"] = sleep_requests
    if use_cookies and cookie_path and cookie_path.exists():
        opts["cookiefile"] = str(cookie_path)
    if chosen_proxy:
        opts["proxy"] = chosen_proxy
    deno_path = _find_deno_path()
    if deno_path:
        opts["js_runtimes"] = {"deno": {"path": deno_path}}

    target = _make_impersonate_target(strategy.impersonate_client if strategy else None)
    if target is not None:
        opts["impersonate"] = target
    else:
        opts["http_headers"]["User-Agent"] = DESKTOP_USER_AGENT

    if strategy and strategy.youtube_clients:
        opts["extractor_args"] = {"youtube": {"player_client": list(strategy.youtube_clients)}}
    return opts


def _sleep_cancelable(seconds: float, cancel_event: Any) -> None:
    if seconds <= 0:
        return
    if cancel_event is not None:
        if cancel_event.wait(seconds):
            raise DownloadCancelledError("Download cancelled by user.")
    else:
        time.sleep(seconds)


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


def friendly_ytdlp_error(
    exc: Exception,
    max_file_mb: int,
    *,
    platform: str = "the source platform",
    has_cookies: bool = False,
    has_proxies: bool = False,
    has_cobalt: bool = False,
    is_admin: bool = False,
) -> str:
    """Convert raw yt-dlp errors into concise, actionable guidance without hiding real causes."""
    detail = sanitize_error_detail(exc)
    low = detail.lower()
    if "file is larger than max-filesize" in low:
        return f"This file exceeds the bot's size limit ({max_file_mb} MB). Try a lower quality or Audio option."
    if "private video" in low or "is private" in low:
        return f"{platform} reports this media is private. Upload authorized cookies with /setcookies if you own access." if is_admin else "This media is private and cannot be downloaded without authorized cookies."
    if "unsupported url" in low:
        return f"This URL is not supported by {platform} extraction."
    if is_rate_limit_error(exc):
        base = (
            f"{platform} rate-limited this server's IP (HTTP 429) after multiple fallback attempts. "
            "Please wait a few minutes and try again."
        )
        if is_admin:
            tips = []
            if not has_cookies:
                tips.append("upload cookies with /setcookies")
            if not has_proxies:
                tips.append("set YTDLP_PROXIES")
            if not has_cobalt:
                tips.append("or set COBALT_API_URL")
            if tips:
                base += f"\n\nAdmin tip: {', '.join(tips)}. Check /diag for runtime status."
        return base
    if is_bot_or_auth_error(exc) or "cookies" in low:
        base = f"{platform} requested sign-in or blocked anonymous access from this server IP."
        if is_admin:
            base += f"\nDetails: {detail}\nAdmin tip: Upload fresh cookies via /setcookies or check /diag."
        else:
            base += " Ask the bot admin to configure fresh cookies."
        return base
    if is_network_or_dns_error(exc):
        return f"Network or DNS timeout reaching {platform}. Please retry in a moment.\nDetails: {detail}"
    if "failed to extract any player response" in low or "all player responses are invalid" in low:
        base = (
            f"{platform} blocked or withheld player data from this server's IP address "
            "(all fallback clients were tried)."
        )
        if is_admin:
            tips = []
            if not has_cookies:
                tips.append("upload cookies with /setcookies")
            if not has_proxies:
                tips.append("add a residential proxy via YTDLP_PROXIES")
            if not has_cobalt:
                tips.append("or set COBALT_API_URL on a clean IP")
            if tips:
                base += f"\n\nAdmin tip: {', '.join(tips)}. Run /diag to verify status."
        return base
    if "requested format is not available" in low or "no video formats found" in low:
        if platform in {"YouTube", "YouTube Music"}:
            base = f"No compatible format was returned by {platform} for this link."
            if is_admin:
                base += "\nAdmin tip: Check /diag to confirm FFmpeg and Deno JS are OK."
            return base
        base = (
            f"No downloadable video/media format was returned by {platform} "
            "(the post may be photo-only, private, or blocked from this server IP)."
        )
        if is_admin:
            tips = []
            if not has_cookies:
                tips.append("upload cookies with /setcookies")
            if not has_proxies:
                tips.append("set YTDLP_PROXIES")
            if tips:
                base += f"\nAdmin tip: {', '.join(tips)}."
        return base
    if "video unavailable" in low or "not available" in low or "http error 404" in low:
        return f"This {platform} media is unavailable, deleted, or region-restricted."
    return f"Could not extract media from {platform}.\nReason: {detail}"


def _probe_sync(
    url: str,
    *,
    platform: str,
    max_bytes: int,
    max_carousel_items: int,
    cookie_path: Path | None,
    proxy_pool: ProxyPool | None,
    proxy: str | None,
    socket_timeout: int,
    force_ipv4: bool,
    impersonate: str,
    sleep_requests: float,
    rate_limits: RateLimitTracker | None,
) -> ProbeResult:
    has_cookies = bool(cookie_path and cookie_path.exists())
    proxy_candidates = proxy_pool.ordered_candidates(max_items=3) if proxy_pool else [proxy]
    strategies = build_retry_strategies(
        url,
        has_cookies=has_cookies,
        impersonate=impersonate,
        proxy_candidates=proxy_candidates,
    )
    allow_carousel = is_social_carousel_platform(url)

    last_exc: Exception | None = None
    for idx, strategy in enumerate(strategies):
        opts = _base_ydl_opts(
            cookie_path=cookie_path,
            strategy=strategy,
            socket_timeout=socket_timeout,
            force_ipv4=force_ipv4,
            sleep_requests=sleep_requests,
        )
        opts["noplaylist"] = not allow_carousel
        if allow_carousel:
            opts["playlistend"] = max_carousel_items
        else:
            opts["extract_flat"] = False

        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=False)
                if not info:
                    raise DownloadError("No media metadata returned.")
            if proxy_pool:
                proxy_pool.mark_success(strategy.proxy)
            if rate_limits:
                rate_limits.record_success(platform)
            if idx > 0:
                logger.info("Probe succeeded for %s using fallback strategy '%s'", platform, strategy.name)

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
        except Exception as exc:
            if last_exc is None or not is_network_or_dns_error(exc):
                last_exc = exc
            if is_rate_limit_error(exc):
                if proxy_pool:
                    proxy_pool.mark_rate_limited(strategy.proxy)
                if rate_limits:
                    rate_limits.record_429(platform)
            if idx + 1 >= len(strategies) or not is_retryable_error(exc):
                raise
            delay = min(3.5, 0.7 * (1.7**idx)) + random.uniform(0.1, 0.4)
            logger.info(
                "Probe attempt '%s' failed for %s (%s); retrying next strategy in %.1fs",
                strategy.name,
                platform,
                type(exc).__name__,
                delay,
            )
            _sleep_cancelable(delay, None)

    assert last_exc is not None
    raise last_exc


async def probe_url(
    url: str,
    *,
    platform: str = "Web Media",
    max_bytes: int,
    max_carousel_items: int = 10,
    cookie_path: Path | None = None,
    proxy_pool: ProxyPool | None = None,
    proxy: str | None = None,
    socket_timeout: int = 30,
    force_ipv4: bool = True,
    impersonate: str = "chrome",
    sleep_requests: float = 0.0,
    rate_limits: RateLimitTracker | None = None,
) -> ProbeResult:
    """Extract metadata and selectable formats in a worker thread with anti-429 fallbacks."""
    return await asyncio.to_thread(
        _probe_sync,
        url,
        platform=platform,
        max_bytes=max_bytes,
        max_carousel_items=max_carousel_items,
        cookie_path=cookie_path,
        proxy_pool=proxy_pool,
        proxy=proxy,
        socket_timeout=socket_timeout,
        force_ipv4=force_ipv4,
        impersonate=impersonate,
        sleep_requests=sleep_requests,
        rate_limits=rate_limits,
    )


def _find_thumbnail(job_dir: Path, stem: str | None = None) -> Path | None:
    patterns = [f"{stem}.*"] if stem else ["*"]
    for pattern in patterns:
        for candidate in job_dir.glob(pattern):
            if candidate.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"} and candidate.is_file():
                return candidate
    return None


def _clear_job_dir(job_dir: Path) -> None:
    for entry in job_dir.iterdir():
        if entry.is_file():
            entry.unlink(missing_ok=True)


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

    if not items:
        media_files = sorted(
            p
            for p in job_dir.iterdir()
            if p.is_file()
            and p.suffix.lower() not in {".part", ".ytdl", ".temp", ".info.json", ".description"}
            and not p.name.startswith("tg_thumb")
        )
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
    platform: str,
    job_dir: Path,
    format_key: str,
    max_bytes: int,
    max_carousel_items: int,
    cookie_path: Path | None,
    proxy_pool: ProxyPool | None,
    proxy: str | None,
    socket_timeout: int,
    force_ipv4: bool,
    impersonate: str,
    sleep_requests: float,
    rate_limits: RateLimitTracker | None,
    cancel_event: Any,
    progress_callback: Callable[[int, int, float | None, float | None], None] | None,
) -> list[MediaItem]:
    has_ffmpeg = _has_ffmpeg()
    selector, postprocessors, upload_kind = _format_selector_for_key(format_key, has_ffmpeg=has_ffmpeg)
    has_cookies = bool(cookie_path and cookie_path.exists())
    proxy_candidates = proxy_pool.ordered_candidates(max_items=3) if proxy_pool else [proxy]
    strategies = build_retry_strategies(
        url,
        has_cookies=has_cookies,
        impersonate=impersonate,
        proxy_candidates=proxy_candidates,
    )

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

    last_exc: Exception | None = None
    for idx, strategy in enumerate(strategies):
        if cancel_event is not None and cancel_event.is_set():
            raise DownloadCancelledError("Download cancelled by user.")

        opts = _base_ydl_opts(
            cookie_path=cookie_path,
            strategy=strategy,
            socket_timeout=socket_timeout,
            force_ipv4=force_ipv4,
            sleep_requests=sleep_requests,
        )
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
        opts = {k: v for k, v in opts.items() if v is not None}

        try:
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

            if proxy_pool:
                proxy_pool.mark_success(strategy.proxy)
            if rate_limits:
                rate_limits.record_success(platform)
            if idx > 0:
                logger.info("Download succeeded for %s using fallback strategy '%s'", platform, strategy.name)
            return items
        except DownloadCancelledError:
            raise
        except Exception as exc:
            if last_exc is None or not is_network_or_dns_error(exc):
                last_exc = exc
            if is_rate_limit_error(exc):
                if proxy_pool:
                    proxy_pool.mark_rate_limited(strategy.proxy)
                if rate_limits:
                    rate_limits.record_429(platform)
            if idx + 1 >= len(strategies) or not is_retryable_error(exc):
                raise
            _clear_job_dir(job_dir)
            delay = min(3.5, 0.8 * (1.7**idx)) + random.uniform(0.1, 0.4)
            logger.info(
                "Download attempt '%s' failed for %s (%s); retrying next strategy in %.1fs",
                strategy.name,
                platform,
                type(exc).__name__,
                delay,
            )
            _sleep_cancelable(delay, cancel_event)

    assert last_exc is not None
    raise last_exc


async def download_with_ytdlp(
    url: str,
    *,
    platform: str = "Web Media",
    job_dir: Path,
    format_key: str,
    max_bytes: int,
    max_carousel_items: int = 10,
    cookie_path: Path | None = None,
    proxy_pool: ProxyPool | None = None,
    proxy: str | None = None,
    socket_timeout: int = 30,
    force_ipv4: bool = True,
    impersonate: str = "chrome",
    sleep_requests: float = 0.0,
    rate_limits: RateLimitTracker | None = None,
    cancel_event: Any = None,
    async_progress: Callable[[int, int, float | None, float | None], Any] | None = None,
) -> list[MediaItem]:
    """Download media with yt-dlp in a thread executor with anti-429 fallbacks."""
    loop = asyncio.get_running_loop()

    def _bridge(current: int, total: int, speed: float | None, eta: float | None) -> None:
        if async_progress is None:
            return
        asyncio.run_coroutine_threadsafe(async_progress(current, total, speed, eta), loop)

    return await asyncio.to_thread(
        _download_sync,
        url,
        platform=platform,
        job_dir=job_dir,
        format_key=format_key,
        max_bytes=max_bytes,
        max_carousel_items=max_carousel_items,
        cookie_path=cookie_path,
        proxy_pool=proxy_pool,
        proxy=proxy,
        socket_timeout=socket_timeout,
        force_ipv4=force_ipv4,
        impersonate=impersonate,
        sleep_requests=sleep_requests,
        rate_limits=rate_limits,
        cancel_event=cancel_event,
        progress_callback=_bridge if async_progress else None,
    )
