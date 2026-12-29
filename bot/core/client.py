"""Kurigram (Pyrogram fork) Client factory and Telegram command menu setup."""

from __future__ import annotations

import logging

from pyrogram import Client
from pyrogram.enums import ParseMode
from pyrogram.types import BotCommand, BotCommandScopeAllPrivateChats, BotCommandScopeChat

from bot.config import Settings
from bot.version import APP_NAME, get_version_label

logger = logging.getLogger(__name__)


def create_bot_client(config: Settings) -> Client:
    """Create a configured Kurigram bot client using plugin auto-discovery."""
    # Store session in memory so ephemeral Render disks never keep stale SQLite locks.
    return Client(
        name=config.session_name,
        api_id=config.api_id,
        api_hash=config.api_hash,
        bot_token=config.bot_token,
        in_memory=True,
        workers=8,
        parse_mode=ParseMode.HTML,
        plugins={"root": "bot/handlers"},
    )


async def register_bot_commands(app: Client, admin_ids: frozenset[int]) -> None:
    """Register user and admin slash commands in Telegram's command menu."""
    user_commands = [
        BotCommand("start", "Welcome & quick guide"),
        BotCommand("help", "How to download videos, music & docs"),
        BotCommand("platforms", "Supported platforms & limits"),
        BotCommand("myusage", "Check your download usage"),
        BotCommand("ping", "Check bot latency"),
        BotCommand("version", "Bot version & release info"),
        BotCommand("about", "About this bot"),
    ]
    admin_commands = user_commands + [
        BotCommand("stats", "Bot statistics & system health"),
        BotCommand("diag", "Anti-429 & runtime diagnostics"),
        BotCommand("broadcast", "Reply to a message to broadcast"),
        BotCommand("ban", "Ban a user ID"),
        BotCommand("unban", "Unban a user ID"),
        BotCommand("settings", "View/update global settings"),
        BotCommand("setforcesub", "Set or clear force-sub channel"),
        BotCommand("setcookies", "Upload cookies.txt (reply to file)"),
        BotCommand("cookiestatus", "Check cookie status"),
        BotCommand("clearcookies", "Remove stored cookies"),
        BotCommand("maintenance", "Toggle maintenance mode"),
    ]

    try:
        await app.set_bot_commands(user_commands, scope=BotCommandScopeAllPrivateChats())
        for admin_id in admin_ids:
            try:
                await app.set_bot_commands(admin_commands, scope=BotCommandScopeChat(chat_id=admin_id))
            except Exception as exc:
                logger.debug("Could not register admin menu for %s: %s", admin_id, exc)
    except Exception as exc:
        logger.warning("Failed to set bot commands: %s", exc)


async def notify_startup(app: Client, config: Settings) -> None:
    """Send a concise startup message to LOG_CHANNEL_ID if configured."""
    if not config.log_channel_id:
        return
    try:
        await app.send_message(
            config.log_channel_id,
            (
                f"<b>{APP_NAME}</b> started\n"
                f"Version: <code>{get_version_label()}</code>\n"
                f"Max file: <code>{config.max_file_size_mb} MB</code> | "
                f"Concurrency: <code>{config.max_concurrent_downloads}</code>"
            ),
        )
    except Exception as exc:
        logger.warning("Startup notification failed: %s", exc)
