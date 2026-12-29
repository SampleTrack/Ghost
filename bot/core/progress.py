"""Throttled Telegram progress message updater for downloads and uploads."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable

from pyrogram.errors import FloodWait, MessageIdInvalid, MessageNotModified
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.utils.formatting import format_bytes, format_eta, format_progress_bar

logger = logging.getLogger(__name__)

MIN_EDIT_INTERVAL = 3.0


class ProgressTracker:
    """Edits a status message at most once every MIN_EDIT_INTERVAL seconds."""

    def __init__(
        self,
        status_message: Message,
        stage_label: str,
        *,
        cancel_token: str | None = None,
        min_interval: float = MIN_EDIT_INTERVAL,
    ) -> None:
        self._msg = status_message
        self._stage = stage_label
        self._cancel_token = cancel_token
        self._min_interval = min_interval
        self._last_edit = 0.0
        self._started_at = time.monotonic()
        self._last_text = ""

    def set_stage(self, stage_label: str, *, show_cancel: bool = True) -> None:
        self._stage = stage_label
        self._started_at = time.monotonic()
        self._last_edit = 0.0
        if not show_cancel:
            self._cancel_token = None

    def _markup(self) -> InlineKeyboardMarkup | None:
        if not self._cancel_token:
            return None
        return InlineKeyboardMarkup(
            [[InlineKeyboardButton("Cancel", callback_data=f"cx:{self._cancel_token}")]]
        )

    async def update(
        self,
        current: int,
        total: int,
        *,
        speed_bps: float | None = None,
        eta_seconds: float | None = None,
        force: bool = False,
    ) -> None:
        now = time.monotonic()
        if not force and (now - self._last_edit) < self._min_interval:
            return

        elapsed = max(0.001, now - self._started_at)
        calc_speed = speed_bps if (speed_bps and speed_bps > 0) else (current / elapsed if current > 0 else 0.0)
        calc_eta = eta_seconds
        if calc_eta is None and total > current and calc_speed > 0:
            calc_eta = (total - current) / calc_speed

        percent = (current / total * 100.0) if total > 0 else 0.0
        bar = format_progress_bar(percent)
        total_str = format_bytes(total) if total > 0 else "Unknown"
        text = (
            f"<b>{self._stage}</b>\n"
            f"<code>{bar}</code> <b>{percent:.1f}%</b>\n"
            f"Size: <code>{format_bytes(current)} / {total_str}</code>\n"
            f"Speed: <code>{format_bytes(calc_speed)}/s</code> | ETA: <code>{format_eta(calc_eta)}</code>"
        )
        if text == self._last_text:
            return

        self._last_edit = now
        self._last_text = text
        try:
            await self._msg.edit_text(text, reply_markup=self._markup())
        except FloodWait as fw:
            self._last_edit = now + float(getattr(fw, "value", 5))
        except (MessageNotModified, MessageIdInvalid):
            pass
        except Exception as exc:
            logger.debug("Progress edit skipped: %s", exc)

    def make_pyrogram_callback(self) -> Callable[[int, int], asyncio.Future[None] | None]:
        """Return async callback compatible with Kurigram/Pyrogram upload progress."""

        async def _cb(current: int, total: int) -> None:
            await self.update(current, total, force=(total > 0 and current >= total))

        return _cb
