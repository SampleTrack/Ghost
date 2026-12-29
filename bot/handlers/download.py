"""URL intake handler: validates user access, checks cache-first, probes link, and shows format picker."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from pyrogram import Client, filters
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup, LinkPreviewOptions, Message

from bot.downloaders.detector import (
    UnsafeURLError,
    canonicalize_url,
    detect_platform,
    extract_url,
    is_direct_file_url,
    validate_public_url,
)
from bot.downloaders.direct_engine import DirectDownloadError, probe_direct_url
from bot.downloaders.ytdlp_engine import (
    friendly_ytdlp_error,
    is_bot_or_auth_error,
    is_rate_limit_error,
    probe_url,
)
from bot.utils.force_sub import ensure_subscribed
from bot.utils.formatting import escape_html, format_bytes, format_duration, truncate

if TYPE_CHECKING:
    from bot.core.state import AppState

logger = logging.getLogger(__name__)

NO_PREVIEW = LinkPreviewOptions(is_disabled=True)

_FMT_LABELS = {
    "v1080": "1080p MP4",
    "v720": "720p MP4",
    "v480": "480p MP4",
    "v360": "360p MP4",
    "best": "Best Video",
    "doc": "Document",
    "mp3": "Audio MP3",
    "m4a": "Audio M4A",
    "video": "Video",
    "audio": "Audio",
    "photo": "Photo",
}


def _state(client: Client) -> AppState:
    return client.state  # type: ignore[attr-defined]


def _build_format_keyboard(
    token: str,
    formats: list[dict[str, object]],
    *,
    include_refresh: bool = False,
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    current_row: list[InlineKeyboardButton] = []
    for fmt in formats:
        btn = InlineKeyboardButton(
            text=str(fmt["label"])[:48],
            callback_data=f"dl:{token}:{fmt['key']}",
        )
        current_row.append(btn)
        if len(current_row) == 2:
            rows.append(current_row)
            current_row = []
    if current_row:
        rows.append(current_row)
    footer = [InlineKeyboardButton("Cancel", callback_data=f"pmx:{token}")]
    if include_refresh:
        footer.insert(0, InlineKeyboardButton("Fetch Fresh Formats", callback_data=f"rf:{token}"))
    rows.append(footer)
    return InlineKeyboardMarkup(rows)


def _cached_entries_to_formats(entries: list[dict[str, object]]) -> tuple[str, list[dict[str, object]]]:
    title = str(entries[0].get("title") or "Cached Media")
    formats: list[dict[str, object]] = []
    seen: set[str] = set()
    for entry in entries:
        key = str(entry.get("fmt") or "")
        if not key or key in seen:
            continue
        seen.add(key)
        base_label = _FMT_LABELS.get(key, key.upper())
        size = int(entry.get("size") or 0)
        size_hint = f" ({format_bytes(size)})" if size > 0 else ""
        formats.append({"key": key, "label": f"Cached: {base_label}{size_hint}", "kind": "cached"})
    return title, formats


def _cobalt_fallback_formats() -> list[dict[str, object]]:
    return [
        {"key": "v720", "label": "720p MP4 (Fallback)", "kind": "video"},
        {"key": "best", "label": "Best Video (Fallback)", "kind": "video"},
        {"key": "mp3", "label": "Audio MP3 (Fallback)", "kind": "audio"},
        {"key": "doc", "label": "Document (Fallback)", "kind": "document"},
    ]


async def _handle_url_request(
    client: Client,
    message: Message,
    url: str,
    *,
    force_refresh: bool = False,
) -> None:
    state = _state(client)
    user = message.from_user
    if not user or not state.db.users or not state.db.pending or not state.db.settings:
        return

    is_admin = user.id in state.config.admin_ids
    await state.db.users.upsert_user(user.id, user.first_name or "User", user.username)

    settings_doc = await state.db.settings.get()
    if settings_doc.get("maintenance_mode") and not is_admin:
        await message.reply_text("Bot is currently under maintenance. Please try again later.")
        return

    banned, reason = await state.db.users.is_banned(user.id)
    if banned and not is_admin:
        reason_text = f"\nReason: {escape_html(reason)}" if reason else ""
        await message.reply_text(f"You are banned from using this bot.{reason_text}")
        return

    fsub_channel = settings_doc.get("force_sub_channel")
    if not await ensure_subscribed(client, message, fsub_channel, admin_ids=state.config.admin_ids):
        return

    if not force_refresh:
        cooldown = state.check_cooldown(user.id)
        if cooldown > 0:
            await message.reply_text(f"Please wait <code>{cooldown}s</code> before sending another link.")
            return

    daily_limit = int(settings_doc.get("daily_limit", state.config.daily_download_limit))
    if not is_admin:
        allowed, used = await state.db.users.can_download(user.id, daily_limit)
        if not allowed:
            await message.reply_text(
                f"You reached your daily limit (<code>{used}/{daily_limit}</code>). Please try again tomorrow (UTC)."
            )
            return

    max_mb = int(settings_doc.get("max_file_mb", state.config.max_file_size_mb))
    max_bytes = max_mb * 1024 * 1024

    try:
        await validate_public_url(url)
    except UnsafeURLError as exc:
        await message.reply_text(f"<b>Invalid link:</b> {escape_html(str(exc))}")
        return

    platform = detect_platform(url)
    canonical = canonicalize_url(url)

    # Layer 1: Cache-first check avoids ANY upstream request for already-cached links.
    if not force_refresh and state.config.cache_enabled and state.db.cache:
        cached_entries = await state.db.cache.find_by_url(canonical)
        if cached_entries:
            title, formats = _cached_entries_to_formats(cached_entries)
            if formats:
                token = await state.db.pending.create(
                    user_id=user.id,
                    url=url,
                    canonical_url=canonical,
                    platform=platform,
                    title=title,
                    duration=None,
                    is_direct=is_direct_file_url(url),
                    formats=formats,
                )
                await message.reply_text(
                    f"<b>{escape_html(truncate(title, 140))}</b>\n"
                    f"Source: <code>{escape_html(platform)}</code> • <i>Instant cache hit</i>\n\n"
                    "Choose a cached format or fetch fresh options:",
                    reply_markup=_build_format_keyboard(token, formats, include_refresh=True),
                    link_preview_options=NO_PREVIEW,
                )
                return

    status = await message.reply_text(f"Inspecting <b>{escape_html(platform)}</b> link...")

    try:
        is_direct = False
        title = "Media"
        duration: int | None = None
        thumbnail_url: str | None = None
        formats: list[dict[str, object]] = []
        used_fallback_picker = False

        if is_direct_file_url(url):
            try:
                direct = await probe_direct_url(url)
                ctype = (direct.content_type or "").lower()
                if "text/html" not in ctype:
                    if direct.content_length and direct.content_length > max_bytes:
                        await status.edit_text(
                            f"This file is <code>{format_bytes(direct.content_length)}</code>, "
                            f"which exceeds the <code>{max_mb} MB</code> limit."
                        )
                        return
                    is_direct = True
                    title = direct.filename
                    size_hint = f" ({format_bytes(direct.content_length)})" if direct.content_length else ""
                    formats = [{"key": "doc", "label": f"Download Document{size_hint}", "kind": "document"}]
                    if direct.media_type in {"video", "audio", "photo"}:
                        formats.insert(
                            0,
                            {
                                "key": direct.media_type,
                                "label": f"Send as {direct.media_type.title()}{size_hint}",
                                "kind": direct.media_type,
                            },
                        )
            except (DirectDownloadError, UnsafeURLError):
                raise
            except Exception as exc:
                logger.debug("Direct probe fell back to yt-dlp for %s: %s", url, exc)

        if not is_direct:
            probe_cache_key = f"{canonical}|{max_mb}"
            probe = None if force_refresh else state.probe_cache.get(probe_cache_key)
            if probe is None:
                try:
                    probe = await probe_url(
                        url,
                        platform=platform,
                        max_bytes=max_bytes,
                        max_carousel_items=state.config.max_carousel_items,
                        cookie_path=state.cookies.path,
                        proxy_pool=state.proxy_pool,
                        socket_timeout=state.config.ytdlp_socket_timeout,
                        force_ipv4=state.config.ytdlp_force_ipv4,
                        impersonate=state.config.ytdlp_impersonate,
                        sleep_requests=state.config.ytdlp_sleep_requests,
                        rate_limits=state.rate_limits,
                    )
                    state.probe_cache.set(probe_cache_key, probe)
                except Exception as exc:
                    if state.config.cobalt_api_url and (is_rate_limit_error(exc) or is_bot_or_auth_error(exc)):
                        logger.info("Probe blocked for %s; offering Cobalt fallback picker", platform)
                        title = f"{platform} Media"
                        formats = _cobalt_fallback_formats()
                        used_fallback_picker = True
                    else:
                        raise
            if probe is not None:
                title = probe.title
                duration = probe.duration
                thumbnail_url = probe.thumbnail_url
                formats = probe.formats

        if not formats:
            await status.edit_text("No downloadable formats within the current size limit were found.")
            return

        token = await state.db.pending.create(
            user_id=user.id,
            url=url,
            canonical_url=canonical,
            platform=platform,
            title=title,
            duration=duration,
            is_direct=is_direct,
            formats=formats,
            thumbnail_url=thumbnail_url,
        )

        lines = [
            f"<b>{escape_html(truncate(title, 140))}</b>",
            f"Source: <code>{escape_html(platform)}</code>",
        ]
        if duration:
            lines.append(f"Duration: <code>{format_duration(duration)}</code>")
        if used_fallback_picker:
            lines.append("<i>Primary probe was rate-limited — fallback extractor ready.</i>")
        lines.append("\nSelect a format to download:")

        await status.edit_text(
            "\n".join(lines),
            reply_markup=_build_format_keyboard(token, formats),
            link_preview_options=NO_PREVIEW,
        )
    except UnsafeURLError as exc:
        await status.edit_text(f"<b>Blocked link:</b> {escape_html(str(exc))}")
    except DirectDownloadError as exc:
        await status.edit_text(f"<b>Download error:</b> {escape_html(str(exc))}")
    except Exception as exc:
        logger.warning("Probe failed for platform=%s: %s", platform, exc)
        await status.edit_text(
            escape_html(
                friendly_ytdlp_error(
                    exc,
                    max_mb,
                    platform=platform,
                    has_cookies=state.cookies.path is not None,
                    has_proxies=state.proxy_pool.configured,
                    has_cobalt=bool(state.config.cobalt_api_url),
                    is_admin=is_admin,
                )
            )
        )


@Client.on_message(filters.command("dl"))
async def cmd_dl(client: Client, message: Message) -> None:
    parts = (message.text or "").split(maxsplit=1)
    raw = parts[1] if len(parts) > 1 else ""
    if not raw and message.reply_to_message:
        raw = message.reply_to_message.text or message.reply_to_message.caption or ""
    url = extract_url(raw)
    if not url:
        await message.reply_text("Usage: <code>/dl https://...</code> (or reply to a message containing a link).")
        return
    await _handle_url_request(client, message, url)


@Client.on_message(
    filters.private
    & ~filters.command(
        [
            "start",
            "help",
            "platforms",
            "myusage",
            "ping",
            "version",
            "about",
            "dl",
            "stats",
            "diag",
            "broadcast",
            "ban",
            "unban",
            "settings",
            "setforcesub",
            "setcookies",
            "cookiestatus",
            "clearcookies",
            "maintenance",
        ]
    )
    & (filters.text | filters.caption)
)
async def on_private_url(client: Client, message: Message) -> None:
    url = extract_url(message.text or message.caption)
    if not url:
        return
    await _handle_url_request(client, message, url)
