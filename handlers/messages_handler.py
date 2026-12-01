# handlers/messages_handler.py
"""
Handler for incoming plain text messages: interactive search queries, range entries, and raw URLs.
"""

import html
import logging
import asyncio
import sys

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from config import POST_SEND_DELAY
from handlers.session import (
    start_scrape_for_chat,
    end_scrape_for_chat,
    is_scrape_cancelled,
    cancellable_sleep,
)
from handlers.commands import stop_command
from handlers.delivery import send_post_card, send_livecam_card
from handlers.scrapers import (
    process_topic_scrape,
    run_livecam_model_scrape,
    run_forum_category_scrape,
    run_mmsvibex_listing_scrape,
    run_wp_listing_scrape,
)
from handlers.search_flow import execute_platform_search
from handlers.raw_url import handle_raw_url

from keyboards import (
    build_stop_keyboard,
    build_search_results_clean_keyboard,
    build_search_execute_platform_keyboard,
)
from ui import (
    parse_search_selection,
    format_category_browse_completion_card,
    format_search_completion_card,
)
from scraper import (
    parse_model_range_input,
    is_mmsvibex_photo_url,
    get_mmsvibex_photo_details,
    get_mmsvibex_video_details,
    get_leakedzone_video_details,
    get_kvs_video_details,
    get_thotchicks_video_details,
    get_mmsdesi_video_details,
    get_wp_post_details,
)
from engines.base import SUPPORTED_SITE_DOMAINS
from engines.leakedzone import is_leakedzone_url
from engines.kvs import is_kvs_url
from engines.thotchicks import is_thotchicks_url
from engines.mmsdesi import is_mmsdesi_url
from engines.wordpress import is_wp_url
from engines.ripcams import is_ripcams_url, get_ripcams_video_details
from engines.camshowrecordings import is_camshowrecordings_url, get_camshowrecordings_video_details

logger = logging.getLogger(__name__)

_RANGE_KEYS = (
    "awaiting_model_range",
    "awaiting_category_range",
    "awaiting_vibex_range",
    "awaiting_wp_range",
)


def _get_target_func(name: str, fallback):
    """Retrieve function from bot module if patched in tests, else fallback."""
    bot_mod = sys.modules.get("bot")
    if bot_mod and hasattr(bot_mod, name):
        return getattr(bot_mod, name)
    return fallback


async def _delete_message_safe(msg_obj):
    """Best-effort ephemeral message deletion."""
    try:
        await msg_obj.delete()
    except Exception:
        pass


async def _edit_flow_message(context: ContextTypes.DEFAULT_TYPE, flow: dict, text: str, reply_markup=None):
    """Safely edit a tracked interactive flow message when message_id is present."""
    if not flow.get("message_id"):
        return None
    try:
        return await context.bot.edit_message_text(
            chat_id=flow["chat_id"],
            message_id=flow["message_id"],
            text=text,
            parse_mode=ParseMode.HTML,
            reply_markup=reply_markup,
        )
    except Exception:
        return None


async def _extract_and_send_search_item(bot, chat_id: int, user_id, plat: str, topic: dict):
    """Dispatch single selected search item extraction and delivery cleanly by platform."""
    url = topic["url"]
    send_card = _get_target_func("send_post_card", send_post_card)
    proc_topic = _get_target_func("process_topic_scrape", process_topic_scrape)

    extractor_by_plat = None
    use_livecam_card = False
    if plat in ("all", "global"):
        if is_leakedzone_url(url):
            extractor_by_plat = ("get_leakedzone_video_details", get_leakedzone_video_details)
        elif is_kvs_url(url):
            extractor_by_plat = ("get_kvs_video_details", get_kvs_video_details)
        elif is_thotchicks_url(url):
            extractor_by_plat = ("get_thotchicks_video_details", get_thotchicks_video_details)
        elif is_mmsdesi_url(url):
            extractor_by_plat = ("get_mmsdesi_video_details", get_mmsdesi_video_details)
        elif is_wp_url(url):
            extractor_by_plat = ("get_wp_post_details", get_wp_post_details)
        elif is_ripcams_url(url):
            extractor_by_plat = ("get_ripcams_video_details", get_ripcams_video_details)
            use_livecam_card = True
        elif is_camshowrecordings_url(url):
            extractor_by_plat = ("get_camshowrecordings_video_details", get_camshowrecordings_video_details)
            use_livecam_card = True
        elif is_mmsvibex_photo_url(url):
            extractor_by_plat = ("get_mmsvibex_photo_details", get_mmsvibex_photo_details)
        elif "mmsvibex" in url.lower():
            extractor_by_plat = ("get_mmsvibex_video_details", get_mmsvibex_video_details)
    elif plat == "vibex":
        extractor_by_plat = (
            ("get_mmsvibex_photo_details", get_mmsvibex_photo_details)
            if is_mmsvibex_photo_url(url)
            else ("get_mmsvibex_video_details", get_mmsvibex_video_details)
        )
    elif plat == "lz":
        extractor_by_plat = ("get_leakedzone_video_details", get_leakedzone_video_details)
    elif plat in ("xvid", "xvideo", "xvideotube", "hs", "hornysapiens", "viralxxxporn"):
        extractor_by_plat = ("get_kvs_video_details", get_kvs_video_details)
    elif plat in ("tc", "thotchicks"):
        extractor_by_plat = ("get_thotchicks_video_details", get_thotchicks_video_details)
    elif plat in ("desi", "mmsdesi"):
        extractor_by_plat = ("get_mmsdesi_video_details", get_mmsdesi_video_details)
    elif plat in ("rip", "ripcams"):
        extractor_by_plat = ("get_ripcams_video_details", get_ripcams_video_details)
        use_livecam_card = True
    elif plat in ("csr", "camshowrecordings"):
        extractor_by_plat = ("get_camshowrecordings_video_details", get_camshowrecordings_video_details)
        use_livecam_card = True
    elif plat.startswith("wp_") or plat == "wplock":
        extractor_by_plat = ("get_wp_post_details", get_wp_post_details)

    if extractor_by_plat:
        fn_name, fallback_fn = extractor_by_plat
        details = await asyncio.to_thread(_get_target_func(fn_name, fallback_fn), url)
        if use_livecam_card:
            target_lc_card = _get_target_func("send_livecam_card", send_livecam_card)
            await target_lc_card(bot, chat_id, details, user_id=user_id)
        else:
            await send_card(bot, chat_id, details, user_id=user_id)
    else:
        await proc_topic(bot=bot, chat_id=chat_id, url=url, user_id=user_id, topic_meta=topic)


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Filter and handle plain text messages containing links or control keywords."""
    if not update.message or not update.message.text:
        return
    text = update.message.text.strip()
    chat_id = update.effective_chat.id
    user_id = update.effective_user.id if update.effective_user else None
    logger.info(f"📩 [handle_message] Received text from Chat {chat_id} (User: {user_id}): {text!r}")

    if text.lower() in ["stop", "cancel", "/stop", "/cancel", "halt"]:
        await stop_command(update, context)
        return

    # 0. Interactive Search Keyword Input Flow (HIGHEST PRIORITY)
    search_flow = context.user_data.pop("awaiting_search_flow", None)
    if search_flow:
        await _delete_message_safe(update.effective_message)
        for k in _RANGE_KEYS:
            context.user_data.pop(k, None)

        prompt_msg_id = search_flow.get("message_id")
        if prompt_msg_id:
            try:
                await context.bot.delete_message(chat_id=chat_id, message_id=prompt_msg_id)
            except Exception:
                pass

        old_card_id = context.user_data.pop("active_card_msg_id", None)
        if old_card_id and old_card_id != prompt_msg_id:
            try:
                await context.bot.delete_message(chat_id=chat_id, message_id=old_card_id)
            except Exception:
                pass

        await _get_target_func("execute_platform_search", execute_platform_search)(
            update=update,
            context=context,
            plat=search_flow["plat"],
            query=text.strip(),
            forum_id=search_flow.get("forum_id"),
            scope_name=search_flow.get("scope_name"),
            back_callback=search_flow.get("back_callback"),
        )
        return

    # 1. Number selection from active search results (yields to explicit active range prompts)
    has_active_range = any(context.user_data.get(k) for k in _RANGE_KEYS)
    search_state = context.user_data.get("active_search_results")
    if search_state and search_state.get("items") and not has_active_range:
        items = search_state["items"]
        selection_indices = parse_search_selection(text, len(items))
        if selection_indices:
            await _delete_message_safe(update.effective_message)
            context.user_data.pop("awaiting_search", None)
            for k in _RANGE_KEYS:
                context.user_data.pop(k, None)

            start_scrape_for_chat(chat_id)
            status_msg = await context.bot.send_message(
                chat_id=chat_id,
                text=(
                    f"<blockquote>⏳ <b>Extracting {len(selection_indices)} selected topic(s)...</b>\n"
                    "<i>Tap below if you wish to stop.</i></blockquote>"
                ),
                parse_mode=ParseMode.HTML,
                reply_markup=build_stop_keyboard(),
            )
            context.user_data[f"active_progress_msg_{chat_id}"] = status_msg.message_id

            delivered_this_round = []
            try:
                for idx in selection_indices:
                    if is_scrape_cancelled(chat_id):
                        break
                    topic = items[idx - 1]
                    try:
                        await _extract_and_send_search_item(context.bot, chat_id, user_id, search_state["plat"], topic)
                        search_state.setdefault("delivered_indices", set()).add(idx)
                        delivered_this_round.append(idx)
                    except Exception as item_err:
                        logger.warning(f"Error extracting item #{idx} ({topic['url']}): {item_err}")
                        try:
                            await context.bot.send_message(
                                chat_id=chat_id,
                                text=f"<blockquote>⚠️ <b>Item #{idx} ({html.escape(topic.get('title', 'Item'))}):</b>\nCould not extract details: <code>{html.escape(str(item_err))}</code></blockquote>",
                                parse_mode=ParseMode.HTML,
                            )
                        except Exception:
                            pass
                    if is_scrape_cancelled(chat_id):
                        break
                    await cancellable_sleep(POST_SEND_DELAY, chat_id)
            finally:
                end_scrape_for_chat(chat_id)
                context.user_data.pop(f"active_progress_msg_{chat_id}", None)
                await _delete_message_safe(status_msg)

            item_noun = "item(s)" if (search_state["plat"] in ("vibex", "wplock") or search_state["plat"].startswith("wp_")) else "topic(s)"
            if search_state.get("is_category_browse"):
                completion_text = format_category_browse_completion_card(
                    delivered_summary=f"{len(delivered_this_round)} {item_noun}",
                    site_name=search_state.get("site_name", "WordPress"),
                    cat_name=search_state.get("cat_name", "Category"),
                    page=search_state["page"],
                    total_pages=search_state["total_pages"],
                    items=search_state["items"],
                    delivered_indices=search_state["delivered_indices"],
                )
            else:
                completion_text = format_search_completion_card(
                    delivered_summary=f"{len(delivered_this_round)} {item_noun}",
                    query=search_state["query"],
                    scope_name=search_state["scope_name"],
                    page=search_state["page"],
                    total_pages=search_state["total_pages"],
                    total_count=search_state["total_count"],
                    items=search_state["items"],
                    delivered_indices=search_state["delivered_indices"],
                )

            page_pfx = search_state.get("page_callback_prefix") or f"sp_fp:{search_state['plat']}:{str(search_state['forum_id']) if search_state.get('forum_id') else 'all'}"
            clean_markup = build_search_results_clean_keyboard(
                page=search_state["page"],
                total_pages=search_state["total_pages"],
                page_callback_prefix=page_pfx,
                back_callback=search_state.get("back_callback", f"sp_choose:{search_state['plat']}"),
            )
            new_card_msg = await context.bot.send_message(
                chat_id=chat_id, text=completion_text, parse_mode=ParseMode.HTML, reply_markup=clean_markup,
            )

            old_msg_id = search_state.get("message_id")
            if old_msg_id and old_msg_id != new_card_msg.message_id:
                try:
                    await context.bot.delete_message(chat_id=chat_id, message_id=old_msg_id)
                except Exception:
                    pass
            extra_old = context.user_data.pop("active_card_msg_id", None)
            if extra_old and extra_old != new_card_msg.message_id and extra_old != old_msg_id:
                try:
                    await context.bot.delete_message(chat_id=chat_id, message_id=extra_old)
                except Exception:
                    pass

            search_state["message_id"] = new_card_msg.message_id
            context.user_data["active_card_msg_id"] = new_card_msg.message_id
            return

    # 2. Interactive /search prompt query
    awaiting_plat = context.user_data.pop("awaiting_search", None)
    if awaiting_plat:
        clean_text = text.strip()
        await _delete_message_safe(update.effective_message)
        if awaiting_plat == "prompt":
            context.user_data["search_query"] = clean_text
            await context.bot.send_message(
                chat_id=chat_id,
                text=f"🔍 <b>Search Query:</b> <code>{html.escape(clean_text)}</code>\n\nChoose a platform to search:",
                parse_mode=ParseMode.HTML,
                reply_markup=build_search_execute_platform_keyboard(),
            )
            return
        await _get_target_func("execute_platform_search", execute_platform_search)(update, context, awaiting_plat, clean_text)
        return

    # 3. Interactive LiveCam Model Range Input Flow
    model_flow = context.user_data.get("awaiting_model_range")
    if model_flow:
        sort_labels = {"newest": "Newest", "most_viewed": "Most Viewed", "most_liked": "Most Liked", "oldest": "Oldest"}
        sort_label = sort_labels.get(model_flow.get("sort_by", "newest"), "Newest")
        start_idx, end_idx, page_num = parse_model_range_input(text)
        await _delete_message_safe(update.effective_message)
        if start_idx is None and end_idx is None and page_num is None:
            markup = InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Back", callback_data=f"sp_mdl:{model_flow['short_id']}"), InlineKeyboardButton("❌ Cancel", callback_data="sp_cancel")]])
            await _edit_flow_message(
                context, model_flow,
                f"<blockquote>📹 <b>{html.escape(model_flow.get('model_name', 'Model'))}</b>\n📊 <b>Total Videos:</b> {model_flow.get('total_str', 'Available')}\n🎯 <b>Sort:</b> {sort_label}\n\n⚠️ <b>Invalid format:</b> <code>{html.escape(text)}</code>\nPlease enter a valid count, range, or page:\n• <code>5</code> ➔ First 5 videos\n• <code>1-5</code> ➔ Videos 1 to 5\n• <code>5-10</code> ➔ Videos 5 to 10\n• <code>page 1</code> ➔ Full Page 1</blockquote>",
                reply_markup=markup,
            )
            return

        context.user_data.pop("awaiting_model_range", None)
        range_label = f"Page {page_num}" if page_num is not None else (f"{start_idx} to {end_idx}" if end_idx is not None else "Top 50")
        status_msg = await _edit_flow_message(
            context, model_flow,
            f"<blockquote>📹 <b>{html.escape(model_flow.get('model_name', 'Model'))}</b>\n🎯 <b>Sort:</b> {sort_label}\n🔢 <b>Range:</b> {range_label}\n⏳ <b>Status:</b> Scanning model page...</blockquote>",
            reply_markup=build_stop_keyboard(),
        )
        await _get_target_func("run_livecam_model_scrape", run_livecam_model_scrape)(
            bot=context.bot, chat_id=model_flow["chat_id"], target_url=model_flow["url"],
            sort_by=model_flow.get("sort_by", "newest"), start_idx=start_idx or 1, end_idx=end_idx,
            page_num=page_num, status_msg=status_msg, user_id=user_id, context=context,
            short_id=model_flow.get("short_id"), total_str=model_flow.get("total_str", "Available"),
        )
        return

    # 4. Interactive Forum Category Range Input Flow
    cat_flow = context.user_data.get("awaiting_category_range")
    if cat_flow:
        lower_t = text.lower().strip()
        date_mode = "today" if lower_t in ("today", "aaj") else ("yesterday" if lower_t in ("yesterday", "kal") else None)
        start_idx, end_idx, page_num = (None, None, None) if date_mode else parse_model_range_input(text)
        await _delete_message_safe(update.effective_message)
        sort_val = cat_flow.get("sort_by", "start_date")

        if not date_mode and start_idx is None and end_idx is None and page_num is None:
            markup = InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("⚡ Today's Posts", callback_data=f"sp_cdate:{cat_flow['short_id']}:{sort_val}:today"),
                    InlineKeyboardButton("📆 Yesterday & Today", callback_data=f"sp_cdate:{cat_flow['short_id']}:{sort_val}:yesterday"),
                ],
                [
                    InlineKeyboardButton("🔙 Back", callback_data=f"sp_cat:{cat_flow['short_id']}"),
                    InlineKeyboardButton("❌ Cancel", callback_data="sp_cancel"),
                ],
            ])
            await _edit_flow_message(
                context, cat_flow,
                f"<blockquote>💬 <b>{html.escape(cat_flow.get('cat_title', 'Forum Category'))}</b>\n🔗 <code>{html.escape(cat_flow.get('url', ''))}</code>\n\n⚠️ <b>Invalid format:</b> <code>{html.escape(text)}</code>\n\n⚡ <b>Quick Filter by Date (IST):</b>\nTap a button below or type:\n• <code>today</code> ➔ Today's uploads\n• <code>yesterday</code> ➔ Yesterday & Today\n\n✏️ <b>Or Enter Custom Range, Count or Page:</b>\n• <code>10</code> ➔ First 10 topics\n• <code>1-10</code> ➔ Topics 1 to 10\n• <code>10-20</code> ➔ Topics 10 to 20\n• <code>page 2</code> ➔ Full Page 2</blockquote>",
                reply_markup=markup,
            )
            return

        context.user_data.pop("awaiting_category_range", None)
        if date_mode:
            range_label = "Today's Uploads (IST)" if date_mode == "today" else "Yesterday & Today (IST)"
        elif page_num is not None:
            range_label = f"Page {page_num}"
        elif end_idx is not None:
            range_label = f"{start_idx} to {end_idx}"
        else:
            range_label = "Top 25"
        sort_label = "Upload Date (Start Date)" if sort_val == "start_date" else "Recently Updated"
        status_msg = await _edit_flow_message(
            context, cat_flow,
            f"<blockquote>💬 <b>{html.escape(cat_flow.get('cat_title', 'Forum Category'))}</b>\n🎯 <b>Sort:</b> {sort_label}\n🔢 <b>Range:</b> {range_label}\n⏳ <b>Status:</b> Scanning forum category...</blockquote>",
            reply_markup=build_stop_keyboard(),
        )
        await _get_target_func("run_forum_category_scrape", run_forum_category_scrape)(
            bot=context.bot, chat_id=cat_flow["chat_id"], target_url=cat_flow["url"],
            only_today=(date_mode == "today"), date_filter=date_mode, sort_by=sort_val,
            start_idx=start_idx if not date_mode else 1, end_idx=end_idx if not date_mode else None,
            page_num=page_num if not date_mode else None, status_msg=status_msg, user_id=user_id,
            cat_title=cat_flow.get("cat_title"), context=context,
        )
        return

    # 5. Interactive MMSVibex & WordPress Listing Range Input Flows
    for flow_key, label_key, noun, worker_name, worker_fn, default_title, emoji in (
        ("awaiting_vibex_range", "sort_label", "items", "run_mmsvibex_listing_scrape", run_mmsvibex_listing_scrape, "MMSVibex Videos", "⚡"),
        ("awaiting_wp_range", "site_name", "posts", "run_wp_listing_scrape", run_wp_listing_scrape, "Archive Posts", "🌐"),
    ):
        range_flow = context.user_data.get(flow_key)
        if not range_flow:
            continue
        start_idx, end_idx, page_num = parse_model_range_input(text)
        await _delete_message_safe(update.effective_message)
        flow_title = range_flow.get(label_key, default_title)
        if start_idx is None and end_idx is None and page_num is None:
            await _edit_flow_message(
                context, range_flow,
                f"<blockquote>{emoji} <b>{html.escape(flow_title)}</b>\n\n⚠️ <b>Invalid format:</b> <code>{html.escape(text)}</code>\n\nPlease enter a valid count, range, or page:\n• <code>5</code> ➔ First 5 {noun}\n• <code>1-10</code> ➔ {noun.title()} 1 to 10\n• <code>page 2</code> ➔ Full Page 2</blockquote>",
            )
            return

        context.user_data.pop(flow_key, None)
        status_msg = await _edit_flow_message(
            context, range_flow,
            f"<blockquote>{emoji} <b>{html.escape(flow_title)}</b>\n⏳ <b>Status:</b> Scanning {noun}...</blockquote>",
        )
        extra_kwargs = {"sort_key": range_flow.get("sort_key", "latest")} if flow_key == "awaiting_vibex_range" else {}
        await _get_target_func(worker_name, worker_fn)(
            bot=context.bot, chat_id=range_flow["chat_id"], target_url=range_flow["url"],
            start_idx=start_idx or 1, end_idx=end_idx, page_num=page_num, status_msg=status_msg,
            user_id=user_id, listing_title=flow_title, context=context, **extra_kwargs,
        )
        return

    # 6. Raw URL detection
    if text.startswith("http://") or text.startswith("https://") or any(d in text.lower() for d in SUPPORTED_SITE_DOMAINS):
        await _get_target_func("handle_raw_url", handle_raw_url)(update, context, text)
