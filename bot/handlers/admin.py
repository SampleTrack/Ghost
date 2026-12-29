"""Admin-only management commands: stats, broadcast, bans, force-sub, cookies, maintenance."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

import psutil
from pyrogram import Client, filters
from pyrogram.errors import FloodWait, InputUserDeactivated, PeerIdInvalid, UserIsBlocked
from pyrogram.types import Message

from bot.config import normalize_channel_ref
from bot.downloaders.ytdlp_engine import get_runtime_capabilities
from bot.utils.formatting import escape_html, format_bytes, format_duration
from bot.version import SCHEMA_VERSION, get_version_label

if TYPE_CHECKING:
    from bot.core.state import AppState

logger = logging.getLogger(__name__)


def _state(client: Client) -> AppState:
    return client.state  # type: ignore[attr-defined]


def _is_admin(client: Client, message: Message) -> bool:
    user = message.from_user
    return bool(user and user.id in _state(client).config.admin_ids)


@Client.on_message(filters.command("stats"))
async def cmd_stats(client: Client, message: Message) -> None:
    if not _is_admin(client, message):
        return
    state = _state(client)
    assert state.db.users is not None and state.db.settings is not None
    summary = await state.db.db_stats_summary()
    total_dl, total_bytes = await state.db.users.total_downloads_and_bytes()
    settings_doc = await state.db.settings.get()
    rss_mb = round(psutil.Process().memory_info().rss / (1024 * 1024), 1)
    cookie_status = state.cookies.status
    rl = state.rate_limits.snapshot()
    rl_line = (
        ", ".join(f"{p}:{v['hits']}" for p, v in rl.items())
        if rl
        else "None"
    )

    await message.reply_text(
        "<b>Bot Statistics</b>\n\n"
        f"Version: <code>{get_version_label()}</code> (schema v{SCHEMA_VERSION})\n"
        f"Uptime: <code>{format_duration(state.uptime_seconds)}</code>\n"
        f"RAM Usage: <code>{rss_mb} MB</code>\n"
        f"Active Jobs: <code>{state.active_jobs}/{state.config.max_concurrent_downloads}</code>\n\n"
        f"Users: <code>{summary['users']}</code> (banned: <code>{summary['banned']}</code>)\n"
        f"Downloads: <code>{total_dl}</code> ({format_bytes(total_bytes)})\n"
        f"Cached Media: <code>{summary['cached_media']}</code>\n"
        f"MongoDB Size: <code>{summary['storage_mb']} MB / 512 MB</code>\n\n"
        f"Maintenance: <code>{'ON' if settings_doc.get('maintenance_mode') else 'OFF'}</code>\n"
        f"Force-Sub: <code>{escape_html(str(settings_doc.get('force_sub_channel') or 'Off'))}</code>\n"
        f"Cookies: <code>{cookie_status['source']} ({cookie_status['entries']} entries)</code>\n"
        f"429 Hits: <code>{escape_html(rl_line)}</code>"
    )


@Client.on_message(filters.command("diag"))
async def cmd_diag(client: Client, message: Message) -> None:
    if not _is_admin(client, message):
        return
    state = _state(client)
    caps = get_runtime_capabilities()
    cookie_status = state.cookies.status
    proxy_total = len(state.proxy_pool)
    proxy_ok = state.proxy_pool.healthy_count()
    rl = state.rate_limits.snapshot()
    rl_block = (
        "\n".join(f"• {escape_html(p)}: <code>{v['hits']}</code> hits (streak <code>{v['consecutive']}</code>)" for p, v in rl.items())
        if rl
        else "• None since startup"
    )

    await message.reply_text(
        "<b>Runtime &amp; Anti-429 Diagnostics</b>\n\n"
        f"FFmpeg: <code>{'OK' if caps['ffmpeg'] else 'Missing (switch Render to Docker!)'}</code>\n"
        f"Deno JS: <code>{'OK' if caps['deno'] else 'Missing (switch Render to Docker!)'}</code>\n"
        f"curl_cffi: <code>{'OK' if caps['curl_cffi'] else 'Missing'}</code>\n"
        f"Force IPv4: <code>{state.config.ytdlp_force_ipv4}</code>\n"
        f"Impersonate: <code>{escape_html(state.config.ytdlp_impersonate)}</code>\n"
        f"Request Pacing: <code>{state.config.ytdlp_sleep_requests}s</code>\n"
        f"Cookies: <code>{cookie_status['source']} ({cookie_status['entries']} entries)</code>\n"
        f"Proxy Pool: <code>{proxy_ok}/{proxy_total} healthy</code>\n"
        f"Cobalt Fallback: <code>{'Configured' if state.config.cobalt_api_url else 'Off'}</code>\n"
        f"Probe Cache: <code>{len(state.probe_cache)} entries</code>\n\n"
        "<b>429 Events by Platform</b>\n"
        f"{rl_block}"
    )


@Client.on_message(filters.command("ban"))
async def cmd_ban(client: Client, message: Message) -> None:
    if not _is_admin(client, message):
        return
    state = _state(client)
    assert state.db.users is not None
    parts = (message.text or "").split(maxsplit=2)
    if len(parts) < 2 or not parts[1].lstrip("-").isdigit():
        await message.reply_text("Usage: <code>/ban &lt;user_id&gt; [reason]</code>")
        return
    target_id = int(parts[1])
    if target_id in state.config.admin_ids:
        await message.reply_text("Cannot ban an admin user.")
        return
    reason = parts[2] if len(parts) > 2 else "Policy violation"
    await state.db.users.set_ban(target_id, True, reason)
    await message.reply_text(f"Banned <code>{target_id}</code>. Reason: {escape_html(reason)}")


@Client.on_message(filters.command("unban"))
async def cmd_unban(client: Client, message: Message) -> None:
    if not _is_admin(client, message):
        return
    state = _state(client)
    assert state.db.users is not None
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[1].lstrip("-").isdigit():
        await message.reply_text("Usage: <code>/unban &lt;user_id&gt;</code>")
        return
    target_id = int(parts[1])
    await state.db.users.set_ban(target_id, False, None)
    await message.reply_text(f"Unbanned <code>{target_id}</code>.")


@Client.on_message(filters.command("settings"))
async def cmd_settings(client: Client, message: Message) -> None:
    if not _is_admin(client, message):
        return
    state = _state(client)
    assert state.db.settings is not None
    doc = await state.db.settings.get()
    cookie_status = state.cookies.status
    await message.reply_text(
        "<b>Global Settings</b>\n\n"
        f"Max file MB: <code>{doc.get('max_file_mb', state.config.max_file_size_mb)}</code>\n"
        f"Daily limit: <code>{doc.get('daily_limit', state.config.daily_download_limit)}</code>\n"
        f"Force-Sub: <code>{escape_html(str(doc.get('force_sub_channel') or 'Off'))}</code>\n"
        f"Maintenance: <code>{'ON' if doc.get('maintenance_mode') else 'OFF'}</code>\n"
        f"Cookies: <code>{cookie_status['source']} ({cookie_status['entries']} entries)</code>\n\n"
        "Use /setforcesub, /maintenance, /setcookies, or /clearcookies to update."
    )


@Client.on_message(filters.command("setforcesub"))
async def cmd_setforcesub(client: Client, message: Message) -> None:
    if not _is_admin(client, message):
        return
    state = _state(client)
    assert state.db.settings is not None
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2:
        await message.reply_text("Usage: <code>/setforcesub @channel</code>, <code>/setforcesub -100...</code>, or <code>/setforcesub off</code>")
        return
    arg = parts[1].strip()
    if arg.lower() in {"off", "none", "clear", "disable"}:
        await state.db.settings.set_fields(force_sub_channel=None)
        await message.reply_text("Force-subscribe channel disabled.")
        return
    channel_ref = normalize_channel_ref(arg)
    await state.db.settings.set_fields(force_sub_channel=channel_ref)
    await message.reply_text(
        f"Force-subscribe channel set to <code>{escape_html(str(channel_ref))}</code>.\n"
        "Make sure the bot is an admin in that channel."
    )


@Client.on_message(filters.command("maintenance"))
async def cmd_maintenance(client: Client, message: Message) -> None:
    if not _is_admin(client, message):
        return
    state = _state(client)
    assert state.db.settings is not None
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or parts[1].strip().lower() not in {"on", "off"}:
        await message.reply_text("Usage: <code>/maintenance on</code> or <code>/maintenance off</code>")
        return
    enabled = parts[1].strip().lower() == "on"
    await state.db.settings.set_fields(maintenance_mode=enabled)
    await message.reply_text(f"Maintenance mode turned <b>{'ON' if enabled else 'OFF'}</b>.")


@Client.on_message(filters.command("setcookies"))
async def cmd_setcookies(client: Client, message: Message) -> None:
    if not _is_admin(client, message):
        return
    state = _state(client)
    assert state.db.settings is not None
    reply = message.reply_to_message
    if not reply or not reply.document:
        await message.reply_text("Reply to a Netscape-format <code>cookies.txt</code> document with <code>/setcookies</code>.")
        return
    if (reply.document.file_size or 0) > 2 * 1024 * 1024:
        await message.reply_text("Cookies file must be smaller than 2 MB.")
        return

    dl_path_str = await reply.download(in_memory=False)
    if not dl_path_str:
        await message.reply_text("Failed to download the attached file.")
        return
    dl_path = Path(str(dl_path_str))
    try:
        raw = await asyncio.to_thread(dl_path.read_bytes)
        encoded = state.cookies.apply_raw(raw)
        await state.db.settings.set_fields(
            cookies_b64=encoded,
            cookies_updated_at=datetime.now(UTC),
            cookies_updated_by=message.from_user.id if message.from_user else None,
        )
        status = state.cookies.status
        await message.reply_text(
            f"Cookies updated and persisted to MongoDB (<code>{status['entries']}</code> entries).\n"
            "Tip: Delete the uploaded message from chat for extra security."
        )
    except ValueError as exc:
        await message.reply_text(f"<b>Invalid cookies file:</b> {escape_html(str(exc))}")
    finally:
        await asyncio.to_thread(dl_path.unlink, missing_ok=True)


@Client.on_message(filters.command("cookiestatus"))
async def cmd_cookiestatus(client: Client, message: Message) -> None:
    if not _is_admin(client, message):
        return
    state = _state(client)
    status = state.cookies.status
    await message.reply_text(
        "<b>yt-dlp Cookie Status</b>\n"
        f"Enabled: <code>{status['enabled']}</code>\n"
        f"Source: <code>{status['source']}</code>\n"
        f"Entries: <code>{status['entries']}</code>"
    )


@Client.on_message(filters.command("clearcookies"))
async def cmd_clearcookies(client: Client, message: Message) -> None:
    if not _is_admin(client, message):
        return
    state = _state(client)
    assert state.db.settings is not None
    state.cookies.clear()
    await state.db.settings.set_fields(
        cookies_b64=None,
        cookies_updated_at=datetime.now(UTC),
        cookies_updated_by=message.from_user.id if message.from_user else None,
    )
    await message.reply_text("Stored cookies removed from memory, disk, and MongoDB.")


@Client.on_message(filters.command("broadcast"))
async def cmd_broadcast(client: Client, message: Message) -> None:
    if not _is_admin(client, message):
        return
    state = _state(client)
    assert state.db.users is not None
    source = message.reply_to_message
    if not source:
        await message.reply_text("Reply to a message with <code>/broadcast</code> to send it to all active users.")
        return

    status = await message.reply_text("Starting broadcast...")
    sent = 0
    failed = 0
    blocked = 0

    async for user_id in state.db.users.iter_active_user_ids():
        try:
            await source.copy(chat_id=user_id)
            sent += 1
        except FloodWait as fw:
            await asyncio.sleep(float(getattr(fw, "value", 5)) + 1.0)
            try:
                await source.copy(chat_id=user_id)
                sent += 1
            except Exception:
                failed += 1
        except (UserIsBlocked, InputUserDeactivated, PeerIdInvalid):
            blocked += 1
        except Exception as exc:
            logger.debug("Broadcast error for %s: %s", user_id, exc)
            failed += 1

        total = sent + failed + blocked
        if total % 25 == 0:
            try:
                await status.edit_text(
                    f"Broadcasting...\nSent: <code>{sent}</code> | Blocked: <code>{blocked}</code> | Failed: <code>{failed}</code>"
                )
            except Exception as exc:
                logger.debug("Broadcast progress edit skipped: %s", exc)
        await asyncio.sleep(0.05)

    await status.edit_text(
        "<b>Broadcast Complete</b>\n"
        f"Sent: <code>{sent}</code>\n"
        f"Blocked/Deactivated: <code>{blocked}</code>\n"
        f"Failed: <code>{failed}</code>"
    )
