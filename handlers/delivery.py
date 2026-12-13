# handlers/delivery.py
"""
Card formatting and delivery engine for posts, media previews, and resurfaced listings.
"""

import io
import html
import logging
import asyncio
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode
from telegram.error import RetryAfter
from telegram.ext import ContextTypes

import db
from ui import format_post_card
from scraper import download_image_bytes
from handlers.session import is_scrape_cancelled

logger = logging.getLogger(__name__)

TELEGRAM_TEXT_LIMIT = 4096
TELEGRAM_SAFE_CHUNK = 3900


def _split_html_chunks(text: str, max_len: int = TELEGRAM_SAFE_CHUNK) -> list[str]:
    """Split a long Telegram HTML message along line boundaries under max_len."""
    if len(text) <= TELEGRAM_TEXT_LIMIT:
        return [text]

    chunks = []
    current = ""
    for line in text.splitlines(keepends=True):
        if len(current) + len(line) > max_len:
            if current:
                chunks.append(current.rstrip("\n"))
                current = ""
            while len(line) > max_len:
                chunks.append(line[:max_len])
                line = line[max_len:]
        current += line
    if current:
        chunks.append(current.rstrip("\n"))
    return chunks or [text[:max_len]]


async def _send_text_with_retry(
    bot,
    chat_id: int | str,
    text: str,
    reply_markup=None,
    disable_web_page_preview: bool = True,
    error_context: str = "card",
    message_thread_id: int | None = None,
    raise_on_error: bool = False,
):
    """Send text (chunked if >4096 chars) with RetryAfter handling and cancellation checks."""
    thread_kwargs = {"message_thread_id": message_thread_id} if message_thread_id is not None else {}
    chunks = _split_html_chunks(text)
    for idx, chunk in enumerate(chunks):
        if is_scrape_cancelled(chat_id):
            return
        chunk_markup = reply_markup if idx == len(chunks) - 1 else None
        try:
            await bot.send_message(
                chat_id=chat_id,
                text=chunk,
                parse_mode=ParseMode.HTML,
                disable_web_page_preview=disable_web_page_preview,
                reply_markup=chunk_markup,
                **thread_kwargs,
            )
        except RetryAfter as e:
            await asyncio.sleep(e.retry_after + 1)
            if is_scrape_cancelled(chat_id):
                return
            await bot.send_message(
                chat_id=chat_id,
                text=chunk,
                parse_mode=ParseMode.HTML,
                disable_web_page_preview=disable_web_page_preview,
                reply_markup=chunk_markup,
                **thread_kwargs,
            )
        except Exception as e:
            logger.error(f"Failed to send {error_context} to {chat_id}: {e}")
            if raise_on_error:
                raise
            break


async def _deliver_card(
    bot,
    chat_id: int | str,
    caption: str,
    candidates: list[str],
    *,
    photo_filename: str,
    short_caption: str,
    disable_web_page_preview: bool,
    error_context: str,
    reply_markup=None,
    message_thread_id: int | None = None,
    raise_on_error: bool = False,
):
    """Download first valid thumbnail candidate and deliver card via photo or text fallback."""
    thread_kwargs = {"message_thread_id": message_thread_id} if message_thread_id is not None else {}
    image_bytes = None
    for cand_url in candidates[:8]:
        if is_scrape_cancelled(chat_id):
            return
        try:
            image_bytes = await asyncio.to_thread(download_image_bytes, cand_url)
            if image_bytes:
                break
        except Exception:
            continue

    if is_scrape_cancelled(chat_id):
        return

    if image_bytes and len(caption) <= 1024:
        try:
            photo_file = io.BytesIO(image_bytes)
            photo_file.name = photo_filename
            await bot.send_photo(
                chat_id=chat_id,
                photo=photo_file,
                caption=caption,
                parse_mode=ParseMode.HTML,
                reply_markup=reply_markup,
                **thread_kwargs,
            )
            return
        except RetryAfter as e:
            await asyncio.sleep(e.retry_after + 1)
            if is_scrape_cancelled(chat_id):
                return
            try:
                photo_file = io.BytesIO(image_bytes)
                photo_file.name = photo_filename
                await bot.send_photo(
                    chat_id=chat_id,
                    photo=photo_file,
                    caption=caption,
                    parse_mode=ParseMode.HTML,
                    reply_markup=reply_markup,
                    **thread_kwargs,
                )
                return
            except Exception:
                pass
        except Exception as e:
            logger.warning(f"Thumbnail send failed ({error_context}): {e}")

    if is_scrape_cancelled(chat_id):
        return

    if image_bytes and len(caption) > 1024:
        try:
            photo_file = io.BytesIO(image_bytes)
            photo_file.name = photo_filename
            await bot.send_photo(
                chat_id=chat_id,
                photo=photo_file,
                caption=short_caption,
                parse_mode=ParseMode.HTML,
                **thread_kwargs,
            )
        except Exception as e:
            logger.warning(f"Detached photo send failed ({error_context}): {e}")

    if is_scrape_cancelled(chat_id):
        return

    await _send_text_with_retry(
        bot,
        chat_id,
        caption,
        reply_markup=reply_markup,
        disable_web_page_preview=disable_web_page_preview,
        error_context=error_context,
        message_thread_id=message_thread_id,
        raise_on_error=raise_on_error,
    )


async def send_post_card(
    bot,
    chat_id: int | str,
    details: dict,
    user_id: int = None,
    reply_markup=None,
    message_thread_id: int | None = None,
    raise_on_error: bool = False,
):
    """Deliver a clean post card with downloaded thumbnail bytes and copyable link(s)."""
    if is_scrape_cancelled(chat_id):
        return

    target_uid = user_id if user_id else (chat_id if isinstance(chat_id, int) and chat_id > 0 else 0)
    user_pref = db.get_user_host_preference(target_uid) if target_uid else "streamtape"
    caption = format_post_card(details, user_pref)

    candidates = details.get("thumbnail_candidates", [])
    if not candidates and details.get("thumbnail"):
        candidates = [details["thumbnail"]]

    await _deliver_card(
        bot,
        chat_id,
        caption,
        candidates,
        photo_filename="poster.jpg",
        short_caption=f"<blockquote>🎬 <b>{html.escape(details.get('title', 'Video'))}</b></blockquote>",
        disable_web_page_preview=True,
        error_context="post card",
        reply_markup=reply_markup,
        message_thread_id=message_thread_id,
        raise_on_error=raise_on_error,
    )


async def send_livecam_card(
    bot,
    chat_id: int | str,
    details: dict,
    user_id: int | str = None,
    reply_markup=None,
    message_thread_id: int | None = None,
    raise_on_error: bool = False,
):
    """Deliver a clean LiveCam card with uncropped HD thumbnail and copyable links."""
    if is_scrape_cancelled(chat_id):
        return

    uid = user_id or chat_id
    target_uid = uid if isinstance(uid, int) and uid > 0 else 0
    user_pref = db.get_user_host_preference(target_uid) if target_uid else "streamtape"
    link_mode = db.get_user_link_mode(uid)

    details_copy = dict(details)
    if not details_copy.get("title") and details_copy.get("model_name"):
        details_copy["title"] = details_copy["model_name"]
    details_copy.setdefault("site", "livecam")
    details_copy.setdefault("platform_name", "LiveCamRips")
    if details_copy.get("date") and not details_copy.get("date_ist"):
        details_copy["date_ist"] = details_copy["date"]

    if link_mode == "page" and details_copy.get("video_url"):
        details_copy["streaming_links"] = [details_copy["video_url"]]

    caption = format_post_card(details_copy, user_pref=user_pref)
    thumb_url = details_copy.get("thumbnail")

    await _deliver_card(
        bot,
        chat_id,
        caption,
        [thumb_url] if thumb_url else [],
        photo_filename="thumb.jpg",
        short_caption=f"<blockquote>📹 <b>{html.escape(details_copy.get('title', 'LiveCam Video'))}</b></blockquote>",
        disable_web_page_preview=False,
        error_context="LiveCam card",
        reply_markup=reply_markup,
        message_thread_id=message_thread_id,
        raise_on_error=raise_on_error,
    )


async def send_resurfaced_active_listing(bot, chat_id: int, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """
    Re-surface the active search or category listing at the bottom of the chat after a post is delivered.
    """
    if not hasattr(context, "user_data") or not isinstance(context.user_data, dict):
        return False

    active = context.user_data.get("active_listing")
    if not active or not isinstance(active, dict) or not active.get("items"):
        return False

    items = active["items"]
    delivered_ids = active.get("delivered_ids", set())
    page_idx = active.get("page_idx", 0)
    page_size = active.get("page_size", 5)

    start = page_idx * page_size
    end = start + page_size
    page_items = items[start:end]
    if not page_items:
        return False

    title_hdr = active.get("title_header", "📋 Remaining Results:")
    buttons = []
    for it in page_items:
        sid = it["short_id"]
        label = it["label"]
        prefix = "✅ " if sid in delivered_ids else "🎬 "
        buttons.append([InlineKeyboardButton(f"{prefix}{label}", callback_data=f"sc_{sid}")])

    nav_row = []
    total_pages = (len(items) + page_size - 1) // page_size
    if total_pages > 1:
        if page_idx > 0:
            nav_row.append(InlineKeyboardButton("⬅️ Prev", callback_data=f"lp_{page_idx - 1}"))
        nav_row.append(InlineKeyboardButton(f"📄 {page_idx + 1}/{total_pages}", callback_data="noop"))
        if page_idx < total_pages - 1:
            nav_row.append(InlineKeyboardButton("Next ➡️", callback_data=f"lp_{page_idx + 1}"))
        buttons.append(nav_row)

    buttons.append([
        InlineKeyboardButton("🔍 Search Videos", callback_data="cb_search"),
        InlineKeyboardButton("🏛️ Main Menu", callback_data="cb_main_menu"),
    ])

    new_msg = await bot.send_message(
        chat_id=chat_id,
        text=f"{title_hdr}\n<i>Select any item below:</i>",
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup(buttons),
    )

    old_msg_id = active.get("message_id")
    if old_msg_id and old_msg_id != new_msg.message_id:
        try:
            await bot.delete_message(chat_id=chat_id, message_id=old_msg_id)
        except Exception:
            pass
    active["message_id"] = new_msg.message_id
    return True
