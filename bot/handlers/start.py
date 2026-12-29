"""Public informational and utility commands: /start, /help, /platforms, /myusage, /ping, /version, /about."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from pyrogram import Client, filters
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup, LinkPreviewOptions, Message

from bot.utils.formatting import escape_html, format_bytes, format_duration
from bot.version import APP_NAME, SCHEMA_VERSION, get_commit_sha, get_version_label

if TYPE_CHECKING:
    from bot.core.state import AppState

NO_PREVIEW = LinkPreviewOptions(is_disabled=True)


def _state(client: Client) -> AppState:
    return client.state  # type: ignore[attr-defined]


def _start_keyboard(client: Client) -> InlineKeyboardMarkup | None:
    support_url = _state(client).config.support_url
    rows: list[list[InlineKeyboardButton]] = []
    if support_url:
        rows.append([InlineKeyboardButton("Support / Updates", url=support_url)])
    return InlineKeyboardMarkup(rows) if rows else None


@Client.on_message(filters.command("start") & filters.private)
async def cmd_start(client: Client, message: Message) -> None:
    state = _state(client)
    user = message.from_user
    if user and state.db.users:
        await state.db.users.upsert_user(user.id, user.first_name or "User", user.username)

    settings_doc = await state.db.settings.get() if state.db.settings else {}
    max_mb = int(settings_doc.get("max_file_mb", state.config.max_file_size_mb))
    daily_limit = int(settings_doc.get("daily_limit", state.config.daily_download_limit))
    limit_text = f"{daily_limit}/day" if daily_limit > 0 else "Unlimited"

    name = escape_html(user.first_name if user else "there")
    text = (
        f"Hi <b>{name}</b>! Welcome to <b>{APP_NAME}</b>.\n\n"
        "Send any public link and choose your format:\n"
        "• <b>Videos:</b> YouTube, Instagram Reels/Posts, TikTok, X/Twitter, Facebook, Reddit, Pinterest, Vimeo &amp; 1,000+ sites\n"
        "• <b>Music / Audio:</b> Extract MP3 or M4A audio\n"
        "• <b>Documents &amp; Files:</b> Direct PDF, ZIP, APK, DOCX, PPTX, images &amp; more\n\n"
        f"Max file size: <code>{max_mb} MB</code> | Daily quota: <code>{limit_text}</code>\n"
        f"Version: <code>{get_version_label()}</code>\n\n"
        "Just paste a URL or use /help for tips."
    )
    await message.reply_text(
        text,
        reply_markup=_start_keyboard(client),
        link_preview_options=NO_PREVIEW,
    )


@Client.on_message(filters.command("help"))
async def cmd_help(client: Client, message: Message) -> None:
    state = _state(client)
    max_mb = state.config.max_file_size_mb
    text = (
        "<b>How to Use</b>\n\n"
        "1. Paste any supported link in private chat (or use <code>/dl &lt;url&gt;</code> in groups).\n"
        "2. Pick your preferred quality: <code>360p–1080p MP4</code>, <code>Best Video</code>, "
        "<code>Document</code>, <code>Audio MP3</code>, or <code>Audio M4A</code>.\n"
        "3. Wait for the progress bar to complete — repeated links deliver instantly from cache.\n\n"
        "<b>Commands</b>\n"
        "/platforms — Supported sites &amp; file types\n"
        "/myusage — Your download stats &amp; daily quota\n"
        "/ping — Latency check\n"
        "/version — Current release version\n"
        "/about — Architecture &amp; credits\n\n"
        f"<i>Current upload limit: {max_mb} MB per file. Only public or authorized links are supported.</i>"
    )
    await message.reply_text(text, link_preview_options=NO_PREVIEW)


@Client.on_message(filters.command("platforms"))
async def cmd_platforms(client: Client, message: Message) -> None:
    state = _state(client)
    text = (
        "<b>Supported Platforms &amp; Formats</b>\n\n"
        "<b>Social &amp; Video (via yt-dlp)</b>\n"
        "• YouTube &amp; YouTube Shorts / Music\n"
        "• Instagram Reels, Posts &amp; Carousels\n"
        "• TikTok, X (Twitter), Facebook, Threads\n"
        "• Reddit, Pinterest, Vimeo, Twitch Clips, Dailymotion\n"
        "• SoundCloud &amp; 1,000+ yt-dlp extractors\n\n"
        "<b>Direct File &amp; Document Links</b>\n"
        "• Documents: PDF, DOC/DOCX, XLS/XLSX, PPT/PPTX, TXT, CSV, EPUB\n"
        "• Archives &amp; Apps: ZIP, RAR, 7Z, TAR/GZ, APK\n"
        "• Direct Audio/Video/Images: MP3, M4A, FLAC, MP4, MKV, JPG, PNG, WEBP\n\n"
        f"<b>Limits</b>\n"
        f"• Max file size: <code>{state.config.max_file_size_mb} MB</code>\n"
        f"• Carousel cap: <code>{state.config.max_carousel_items} items/post</code>\n"
        f"• Active concurrency: <code>{state.config.max_concurrent_downloads} jobs</code>"
    )
    await message.reply_text(text, link_preview_options=NO_PREVIEW)


@Client.on_message(filters.command("myusage") & filters.private)
async def cmd_myusage(client: Client, message: Message) -> None:
    state = _state(client)
    user = message.from_user
    if not user or not state.db.users:
        return
    doc = await state.db.users.get_user(user.id) or {}
    used_today = await state.db.users.get_daily_usage(user.id)
    settings_doc = await state.db.settings.get() if state.db.settings else {}
    daily_limit = int(settings_doc.get("daily_limit", state.config.daily_download_limit))
    quota_str = f"{used_today} / {daily_limit}" if daily_limit > 0 else f"{used_today} (Unlimited)"
    total_dl = int(doc.get("downloads", 0))
    total_bytes = int(doc.get("bytes_sent", 0))

    await message.reply_text(
        "<b>Your Usage</b>\n\n"
        f"Today: <code>{quota_str}</code>\n"
        f"Total downloads: <code>{total_dl}</code>\n"
        f"Total data sent: <code>{format_bytes(total_bytes)}</code>"
    )


@Client.on_message(filters.command("ping"))
async def cmd_ping(client: Client, message: Message) -> None:
    state = _state(client)
    t0 = time.monotonic()
    reply = await message.reply_text("Checking...")
    latency_ms = int((time.monotonic() - t0) * 1000)
    db_ok = await state.db.ping()
    await reply.edit_text(
        f"<b>Pong!</b> <code>{latency_ms} ms</code>\n"
        f"Database: <code>{'OK' if db_ok else 'Degraded'}</code>\n"
        f"Uptime: <code>{format_duration(state.uptime_seconds)}</code>\n"
        f"Version: <code>{get_version_label()}</code>"
    )


@Client.on_message(filters.command(["version", "about"]))
async def cmd_version(client: Client, message: Message) -> None:
    state = _state(client)
    commit = get_commit_sha() or "local"
    await message.reply_text(
        f"<b>{APP_NAME}</b>\n\n"
        f"Version: <code>{get_version_label()}</code>\n"
        f"Commit: <code>{commit}</code>\n"
        f"DB Schema: <code>v{SCHEMA_VERSION}</code>\n"
        f"Engine: <code>Kurigram + yt-dlp + aiohttp</code>\n"
        f"Database: <code>MongoDB</code>\n"
        f"Cache: <code>{'Enabled' if state.config.cache_enabled else 'Disabled'}</code>"
    )
