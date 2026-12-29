"""Force-subscribe channel membership verification helper."""

from __future__ import annotations

import logging

from pyrogram import Client
from pyrogram.enums import ChatMemberStatus
from pyrogram.errors import ChatAdminRequired, RPCError, UserNotParticipant
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

logger = logging.getLogger(__name__)


async def ensure_subscribed(
    client: Client,
    message: Message,
    channel_ref: int | str | None,
    *,
    admin_ids: frozenset[int] = frozenset(),
) -> bool:
    """Return True if user may proceed, otherwise send join prompt and return False."""
    if not channel_ref:
        return True
    user = message.from_user
    if not user or user.id in admin_ids:
        return True

    try:
        member = await client.get_chat_member(channel_ref, user.id)
        if member.status in {
            ChatMemberStatus.OWNER,
            ChatMemberStatus.ADMINISTRATOR,
            ChatMemberStatus.MEMBER,
            ChatMemberStatus.RESTRICTED,
        }:
            return True
    except UserNotParticipant:
        pass
    except ChatAdminRequired:
        logger.warning("Bot lacks admin rights in force-sub channel %s; skipping check", channel_ref)
        return True
    except RPCError as exc:
        logger.warning("Force-sub check failed for %s: %s", channel_ref, exc)
        return True

    join_url = await _resolve_join_url(client, channel_ref)
    buttons = []
    if join_url:
        buttons.append([InlineKeyboardButton("Join Channel", url=join_url)])
    buttons.append([InlineKeyboardButton("I Joined — Check Again", callback_data="fsub:check")])

    await message.reply_text(
        "<b>Subscription Required</b>\n"
        "Please join our updates channel first, then tap <b>Check Again</b> or resend your link.",
        reply_markup=InlineKeyboardMarkup(buttons),
    )
    return False


async def _resolve_join_url(client: Client, channel_ref: int | str) -> str | None:
    if isinstance(channel_ref, str):
        if channel_ref.startswith("https://t.me/"):
            return channel_ref
        if channel_ref.startswith("@"):
            return f"https://t.me/{channel_ref.lstrip('@')}"
    try:
        chat = await client.get_chat(channel_ref)
        if getattr(chat, "username", None):
            return f"https://t.me/{chat.username}"
        if getattr(chat, "invite_link", None):
            return str(chat.invite_link)
        return str(await client.export_chat_invite_link(channel_ref))
    except Exception:
        return None
