"""Inline callback handlers: format download execution, caching, Cobalt fallback, cancel, and force-sub recheck."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pyrogram import Client, filters
from pyrogram.enums import ChatMemberStatus
from pyrogram.errors import RPCError, UserNotParticipant
from pyrogram.types import (
    CallbackQuery,
    InputMediaAudio,
    InputMediaDocument,
    InputMediaPhoto,
    InputMediaVideo,
    Message,
)

from bot.core.progress import ProgressTracker
from bot.downloaders.cobalt_engine import CobaltFallbackError, download_with_cobalt
from bot.downloaders.detector import UnsafeURLError
from bot.downloaders.direct_engine import DirectDownloadError, download_direct_file
from bot.downloaders.ytdlp_engine import (
    DownloadCancelledError,
    MediaItem,
    download_with_ytdlp,
    friendly_ytdlp_error,
    is_bot_or_auth_error,
    is_rate_limit_error,
)
from bot.handlers.download import _handle_url_request
from bot.utils.formatting import build_media_caption, escape_html
from bot.utils.fs import job_temp_dir, prepare_telegram_thumbnail

if TYPE_CHECKING:
    from bot.core.state import AppState

logger = logging.getLogger(__name__)


def _state(client: Client) -> AppState:
    return client.state  # type: ignore[attr-defined]


def _extract_file_id(msg: Message) -> str | None:
    for attr in ("video", "audio", "document"):
        obj = getattr(msg, attr, None)
        if obj and getattr(obj, "file_id", None):
            return str(obj.file_id)
    photo = getattr(msg, "photo", None)
    if photo and getattr(photo, "file_id", None):
        return str(photo.file_id)
    return None


async def _send_cached_item(
    target: Message,
    cached: dict[str, Any],
    *,
    caption: str,
) -> Message:
    file_id = str(cached["file_id"])
    media_type = str(cached.get("media_type", "document"))
    if media_type == "video":
        return await target.reply_video(file_id, caption=caption, supports_streaming=True)
    if media_type == "audio":
        return await target.reply_audio(file_id, caption=caption)
    if media_type == "photo":
        return await target.reply_photo(file_id, caption=caption)
    return await target.reply_document(file_id, caption=caption)


async def _upload_single_item(
    target: Message,
    item: MediaItem,
    *,
    caption: str,
    thumb_path: Path | None,
    progress_cb: Any,
) -> Message:
    thumb = str(thumb_path) if thumb_path is not None else None
    if item.media_type == "video":
        return await target.reply_video(
            video=str(item.path),
            caption=caption,
            duration=item.duration or 0,
            width=item.width or 0,
            height=item.height or 0,
            thumb=thumb,
            supports_streaming=True,
            progress=progress_cb,
        )
    if item.media_type == "audio":
        return await target.reply_audio(
            audio=str(item.path),
            caption=caption,
            duration=item.duration or 0,
            performer=item.performer,
            title=item.title,
            thumb=thumb,
            progress=progress_cb,
        )
    if item.media_type == "photo":
        return await target.reply_photo(
            photo=str(item.path),
            caption=caption,
            progress=progress_cb,
        )
    return await target.reply_document(
        document=str(item.path),
        caption=caption,
        file_name=item.path.name,
        thumb=thumb,
        force_document=True,
        progress=progress_cb,
    )


async def _upload_carousel(
    target: Message,
    items: list[MediaItem],
    *,
    caption: str,
) -> None:
    media_group = []
    for idx, item in enumerate(items[:10]):
        item_caption = caption if idx == 0 else ""
        if item.media_type == "video":
            media_group.append(
                InputMediaVideo(
                    media=str(item.path),
                    caption=item_caption,
                    duration=item.duration or 0,
                    width=item.width or 0,
                    height=item.height or 0,
                    supports_streaming=True,
                )
            )
        elif item.media_type == "photo":
            media_group.append(InputMediaPhoto(media=str(item.path), caption=item_caption))
        elif item.media_type == "audio":
            media_group.append(InputMediaAudio(media=str(item.path), caption=item_caption))
        else:
            media_group.append(InputMediaDocument(media=str(item.path), caption=item_caption))
    if media_group:
        await target.reply_media_group(media_group)


@Client.on_callback_query(filters.regex(r"^fsub:check$"))
async def cb_fsub_check(client: Client, query: CallbackQuery) -> None:
    state = _state(client)
    if not state.db.settings:
        await query.answer("Please try again.", show_alert=True)
        return
    settings_doc = await state.db.settings.get()
    channel_ref = settings_doc.get("force_sub_channel")
    if not channel_ref:
        await query.answer("Verified! Send your link now.", show_alert=True)
        return
    try:
        member = await client.get_chat_member(channel_ref, query.from_user.id)
        if member.status in {
            ChatMemberStatus.OWNER,
            ChatMemberStatus.ADMINISTRATOR,
            ChatMemberStatus.MEMBER,
            ChatMemberStatus.RESTRICTED,
        }:
            await query.message.edit_text("<b>Thank you for joining!</b> Send your link again to download.")
            await query.answer("Membership verified!")
            return
    except UserNotParticipant:
        pass
    except RPCError as exc:
        logger.warning("fsub recheck error: %s", exc)
    await query.answer("You haven't joined the channel yet.", show_alert=True)


@Client.on_callback_query(filters.regex(r"^rf:([0-9a-f]+)$"))
async def cb_refresh_formats(client: Client, query: CallbackQuery) -> None:
    state = _state(client)
    token = query.matches[0].group(1)
    job = await state.db.pending.get(token) if state.db.pending else None
    if not job:
        await query.answer("Selection expired. Please resend the URL.", show_alert=True)
        return
    if job["user_id"] != query.from_user.id and query.from_user.id not in state.config.admin_ids:
        await query.answer("This menu belongs to another user.", show_alert=True)
        return
    if state.db.pending:
        await state.db.pending.delete(token)
    await query.answer("Fetching fresh formats...")
    target_msg = query.message.reply_to_message or query.message
    try:
        await query.message.delete()
    except RPCError:
        pass
    await _handle_url_request(client, target_msg, str(job["url"]), force_refresh=True)


@Client.on_callback_query(filters.regex(r"^pmx:([0-9a-f]+)$"))
async def cb_dismiss_picker(client: Client, query: CallbackQuery) -> None:
    state = _state(client)
    token = query.matches[0].group(1)
    job = await state.db.pending.get(token) if state.db.pending else None
    if job and job["user_id"] != query.from_user.id and query.from_user.id not in state.config.admin_ids:
        await query.answer("This menu belongs to another user.", show_alert=True)
        return
    if state.db.pending:
        await state.db.pending.delete(token)
    try:
        await query.message.edit_text("Download cancelled.")
    except RPCError:
        pass
    await query.answer("Cancelled")


@Client.on_callback_query(filters.regex(r"^cx:([0-9a-f]+)$"))
async def cb_cancel_active(client: Client, query: CallbackQuery) -> None:
    state = _state(client)
    token = query.matches[0].group(1)
    result = state.cancel_job(token, query.from_user.id)
    if result == "forbidden":
        await query.answer("Only the requester or an admin can cancel this job.", show_alert=True)
    elif result == "cancelled":
        await query.answer("Cancelling download...")
    else:
        await query.answer("This job has already finished.")


@Client.on_callback_query(filters.regex(r"^dl:([0-9a-f]+):([a-z0-9_]+)$"))
async def cb_execute_download(client: Client, query: CallbackQuery) -> None:
    state = _state(client)
    if not state.db.pending or not state.db.cache or not state.db.users or not state.db.settings:
        await query.answer("Service initializing, please retry.", show_alert=True)
        return

    token = query.matches[0].group(1)
    fmt_key = query.matches[0].group(2)

    job = await state.db.pending.get(token)
    if not job:
        await query.answer("This link selection expired. Please resend the URL.", show_alert=True)
        try:
            await query.message.edit_text("Selection expired. Please send the link again.")
        except RPCError:
            pass
        return

    user = query.from_user
    is_admin = user.id in state.config.admin_ids
    if job["user_id"] != user.id and not is_admin:
        await query.answer("This selection belongs to another user.", show_alert=True)
        return

    # Delete token immediately to prevent double-click duplicate runs.
    await state.db.pending.delete(token)
    await query.answer("Starting...")

    url = str(job["url"])
    canonical_url = str(job["canonical_url"])
    platform = str(job["platform"])
    title = str(job["title"])
    is_direct = bool(job["is_direct"])

    chosen_fmt = next((f for f in job.get("formats", []) if f.get("key") == fmt_key), None)
    quality_label = str(chosen_fmt.get("label", fmt_key)) if chosen_fmt else fmt_key
    target_msg = query.message.reply_to_message or query.message
    status_msg = query.message

    settings_doc = await state.db.settings.get()
    max_mb = int(settings_doc.get("max_file_mb", state.config.max_file_size_mb))
    max_bytes = max_mb * 1024 * 1024

    # 1. Instant MongoDB file_id cache check (single-item formats only)
    if fmt_key != "carousel" and state.config.cache_enabled:
        cached = await state.db.cache.get(canonical_url, fmt_key)
        if cached:
            try:
                caption = build_media_caption(
                    title=str(cached.get("title") or title),
                    platform=platform,
                    quality_label=quality_label,
                    size_bytes=int(cached.get("size") or 0),
                    bot_username=state.bot_username,
                    source_url=url,
                    cached=True,
                )
                await _send_cached_item(target_msg, cached, caption=caption)
                await state.db.users.record_download(user.id, int(cached.get("size") or 0))
                try:
                    await status_msg.delete()
                except RPCError:
                    pass
                return
            except RPCError as exc:
                logger.info("Stale cached file_id dropped for %s: %s", fmt_key, exc)
                await state.db.cache.delete(canonical_url, fmt_key)

    # 2. Register active cancellable job and respect concurrency semaphore
    cancel_event = state.register_job(token, user.id)
    tracker = ProgressTracker(status_msg, f"Preparing {escape_html(platform)}...", cancel_token=token)
    try:
        if state.semaphore.locked():
            await status_msg.edit_text("<b>Queued</b> — waiting for a free download slot...")

        async with state.semaphore:
            if cancel_event.is_set():
                raise DownloadCancelledError("Cancelled before download started.")

            with job_temp_dir(state.config.temp_dir) as work_dir:
                tracker.set_stage(f"Downloading from {escape_html(platform)}...")
                await status_msg.edit_text(f"<b>Downloading from {escape_html(platform)}...</b>")

                if is_direct:
                    async def _direct_prog(cur: int, tot: int) -> None:
                        await tracker.update(cur, tot, force=(tot > 0 and cur >= tot))

                    item = await download_direct_file(
                        url,
                        job_dir=work_dir,
                        max_bytes=max_bytes,
                        timeout_seconds=state.config.direct_timeout_seconds,
                        force_document=(fmt_key == "doc"),
                        cancel_event=cancel_event,
                        progress_callback=_direct_prog,
                    )
                    items = [item]
                else:
                    async def _ydl_prog(cur: int, tot: int, speed: float | None, eta: float | None) -> None:
                        await tracker.update(cur, tot, speed_bps=speed, eta_seconds=eta)

                    try:
                        items = await download_with_ytdlp(
                            url,
                            platform=platform,
                            job_dir=work_dir,
                            format_key=fmt_key,
                            max_bytes=max_bytes,
                            max_carousel_items=state.config.max_carousel_items,
                            cookie_path=state.cookies.path,
                            proxy_pool=state.proxy_pool,
                            socket_timeout=state.config.ytdlp_socket_timeout,
                            force_ipv4=state.config.ytdlp_force_ipv4,
                            impersonate=state.config.ytdlp_impersonate,
                            sleep_requests=state.config.ytdlp_sleep_requests,
                            rate_limits=state.rate_limits,
                            cancel_event=cancel_event,
                            async_progress=_ydl_prog,
                        )
                    except DownloadCancelledError:
                        raise
                    except Exception as exc:
                        if state.config.cobalt_api_url and (
                            is_rate_limit_error(exc) or is_bot_or_auth_error(exc)
                        ):
                            logger.info("yt-dlp blocked for %s; falling back to Cobalt API", platform)
                            tracker.set_stage(f"Retrying {escape_html(platform)} via fallback extractor...")
                            await status_msg.edit_text(
                                f"<b>Retrying {escape_html(platform)} via fallback extractor...</b>"
                            )

                            async def _cobalt_prog(cur: int, tot: int) -> None:
                                await tracker.update(cur, tot, force=(tot > 0 and cur >= tot))

                            items = await download_with_cobalt(
                                url,
                                cobalt_api_url=state.config.cobalt_api_url,
                                cobalt_api_key=state.config.cobalt_api_key,
                                format_key=fmt_key,
                                job_dir=work_dir,
                                max_bytes=max_bytes,
                                max_items=state.config.max_carousel_items,
                                cancel_event=cancel_event,
                                progress_callback=_cobalt_prog,
                            )
                        else:
                            raise

                if cancel_event.is_set():
                    raise DownloadCancelledError("Download cancelled.")

                total_size = sum(i.size_bytes for i in items)
                tracker.set_stage("Uploading to Telegram...", show_cancel=False)
                await status_msg.edit_text("<b>Uploading to Telegram...</b>")

                if len(items) > 1:
                    caption = build_media_caption(
                        title=title,
                        platform=platform,
                        quality_label=f"{len(items)} items",
                        size_bytes=total_size,
                        bot_username=state.bot_username,
                        source_url=url,
                    )
                    await _upload_carousel(target_msg, items, caption=caption)
                else:
                    item = items[0]
                    thumb_path = prepare_telegram_thumbnail(item.thumbnail_path, work_dir)
                    caption = build_media_caption(
                        title=item.title or title,
                        platform=platform,
                        quality_label=quality_label,
                        size_bytes=item.size_bytes,
                        bot_username=state.bot_username,
                        source_url=url,
                    )
                    sent = await _upload_single_item(
                        target_msg,
                        item,
                        caption=caption,
                        thumb_path=thumb_path,
                        progress_cb=tracker.make_pyrogram_callback(),
                    )
                    file_id = _extract_file_id(sent)
                    if file_id and fmt_key != "carousel":
                        await state.db.cache.put(
                            canonical_url=canonical_url,
                            format_key=fmt_key,
                            platform=platform,
                            media_type=item.media_type,
                            file_id=file_id,
                            title=item.title or title,
                            size=item.size_bytes,
                            file_name=item.path.name,
                        )

                await state.db.users.record_download(user.id, total_size)
                try:
                    await status_msg.delete()
                except RPCError:
                    pass
    except DownloadCancelledError:
        try:
            await status_msg.edit_text("Download cancelled.")
        except RPCError:
            pass
    except (DirectDownloadError, UnsafeURLError, CobaltFallbackError) as exc:
        try:
            await status_msg.edit_text(f"<b>Download failed:</b> {escape_html(str(exc))}")
        except RPCError:
            pass
    except Exception as exc:
        logger.warning("Download failed for %s (%s): %s", platform, fmt_key, exc)
        try:
            await status_msg.edit_text(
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
        except RPCError:
            pass
    finally:
        state.finish_job(token)
