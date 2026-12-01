# handlers/callbacks/__init__.py
"""
Modular Callback Query Router Package.
Exports `callback_query_handler`, `db`, and shared helpers while preserving
100% compatibility with test mocks and prefix-based dispatchers.
"""

import html
import logging
import asyncio

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

import db
from handlers.session import (
    start_scrape_for_chat,
    end_scrape_for_chat,
    cancel_scrape_for_chat,
    set_search_mode,
)
from handlers.commands import (
    start_command,
    help_command,
    search_command,
    sethost_command,
    setlink_command,
    channels_command,
)
from handlers.feed import (
    today_command,
    latest_command,
    domains_command,
    setchannel_command,
)
from handlers.delivery import send_resurfaced_active_listing
from handlers.search_flow import execute_platform_search
from handlers.scrapers import (
    run_livecam_model_scrape,
    process_topic_scrape,
)
from keyboards import (
    build_model_sort_keyboard,
    get_host_settings_keyboard,
    get_link_mode_keyboard,
    get_navigation_keyboard,
)
from scraper import (
    clean_livecam_title,
    get_livecam_model_stats,
)

from handlers.callbacks.base import (
    get_target_func as _get_target_func,
    clear_transient_states as _clear_transient_states,
)
from handlers.callbacks.lz import handle_lz_callback
from handlers.callbacks.kvs import handle_kvs_callback
from handlers.callbacks.tc import handle_tc_callback
from handlers.callbacks.desi import handle_desi_callback
from handlers.callbacks.mms import handle_mms_callback

logger = logging.getLogger(__name__)


async def _handle_livecam_model_callback(data: str, update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Handle LiveCam model inspection, sorting, and batch extraction callbacks."""
    query = update.callback_query

    if data.startswith("sp_mdl:"):
        _clear_transient_states(context)
        short_id = int(data.split(":")[1])
        url = db.get_url_from_short_id(short_id)
        if not url:
            await query.edit_message_text("<blockquote>⚠️ Model link expired. Please search again.</blockquote>", parse_mode=ParseMode.HTML)
            return True

        parts = url.rstrip("/").split("/")
        model_name = clean_livecam_title(parts[-1] if len(parts) >= 3 else "Model")
        try:
            await query.edit_message_text(f"<blockquote>📹 <b>{html.escape(model_name)}</b>\n⏳ <i>Fetching model stats...</i></blockquote>", parse_mode=ParseMode.HTML)
        except Exception:
            pass

        stats = await asyncio.to_thread(_get_target_func("get_livecam_model_stats", get_livecam_model_stats), url)
        model_name = stats.get("name") or model_name
        total_str = stats.get("total_videos_str") or "Available"
        context.user_data[f"model_stats_{short_id}"] = {"name": model_name, "total_str": total_str, "url": stats.get("url") or url}

        back_cb = "sp_back_lc" if context.user_data.get("last_lc_query") else "cb_search"
        await query.edit_message_text(
            f"<blockquote>📹 <b>{html.escape(model_name)}</b>\n📊 <b>Total Videos:</b> {total_str}</blockquote>",
            parse_mode=ParseMode.HTML,
            reply_markup=build_model_sort_keyboard(short_id, back_callback=back_cb),
        )
        return True

    if data.startswith("sp_sort:"):
        _clear_transient_states(context)
        _, short_id_str, sort_val = data.split(":")
        short_id = int(short_id_str)
        url = db.get_url_from_short_id(short_id)
        if not url:
            await query.edit_message_text("<blockquote>⚠️ Model link expired. Please search again.</blockquote>", parse_mode=ParseMode.HTML)
            return True

        cached_stats = context.user_data.get(f"model_stats_{short_id}", {})
        model_name = cached_stats.get("name")
        total_str = cached_stats.get("total_str")
        if not model_name or not total_str:
            parts = url.rstrip("/").split("/")
            model_name = clean_livecam_title(parts[-1] if len(parts) >= 3 else "Model")
            total_str = "Available"

        sort_labels = {"newest": "Newest", "most_viewed": "Most Viewed", "most_liked": "Most Liked", "oldest": "Oldest"}
        sort_label = sort_labels.get(sort_val, "Newest")
        context.user_data["awaiting_model_range"] = {
            "short_id": short_id, "url": url, "model_name": model_name, "total_str": total_str,
            "sort_by": sort_val, "chat_id": query.message.chat_id, "message_id": query.message.message_id,
        }
        markup = InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Back", callback_data=f"sp_mdl:{short_id}"), InlineKeyboardButton("❌ Cancel", callback_data="sp_cancel")]])
        await query.edit_message_text(
            f"<blockquote>📹 <b>{html.escape(model_name)}</b>\n📊 <b>Total Videos:</b> {total_str}\n🎯 <b>Sort:</b> {sort_label}\n\n✏️ <b>Enter Range, Count or Page:</b>\n• <code>5</code> ➔ First 5 videos\n• <code>1-5</code> ➔ Videos 1 to 5\n• <code>5-10</code> ➔ Videos 5 to 10\n• <code>page 1</code> ➔ Full Page 1 (16 videos)</blockquote>",
            parse_mode=ParseMode.HTML, reply_markup=markup,
        )
        return True

    if data.startswith("sp_run:") or data.startswith("sp_mtoday:") or data.startswith("sp_mall:"):
        if data.startswith("sp_run:"):
            _, sid_str, mode = data.split(":")
            only_today = (mode == "today")
            req_limit = 10 if mode == "10" else (25 if mode == "25" else 50)
        else:
            prefix, sid_str = data.split(":")
            only_today = (prefix == "sp_mtoday")
            req_limit = None
        url = db.get_url_from_short_id(int(sid_str)) if sid_str.isdigit() else sid_str
        if not url:
            await query.edit_message_text("⚠️ Model link expired. Please search again.")
            return True
        await _get_target_func("run_livecam_model_scrape", run_livecam_model_scrape)(
            bot=context.bot, chat_id=query.message.chat_id, target_url=url,
            only_today=only_today, req_limit=req_limit,
            status_msg=query.message, user_id=query.from_user.id, context=context,
        )
        return True

    return False


async def callback_query_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Route incoming inline callback queries cleanly to modular platform dispatchers."""
    query = update.callback_query
    if not query:
        return

    await query.answer()
    data = query.data

    # 1. Core commands, menu actions & stop controls
    if data == "btn_stop_scrape":
        cancel_scrape_for_chat(query.message.chat_id)
        try:
            await query.edit_message_text("🛑 <b>Scraping stopped by user.</b>\nRemaining topics will not be processed.", parse_mode=ParseMode.HTML)
        except Exception:
            pass
        return

    simple_routes = {
        "cb_today": today_command,
        "cb_latest": latest_command,
        "cb_search": search_command,
        "cb_main_menu": start_command,
        "cb_start": start_command,
        "cb_help": help_command,
        "cb_domains": domains_command,
        "cb_channel_help": setchannel_command,
        "cb_channels": channels_command,
        "cb_channel_add": setchannel_command,
        "cb_sethost": sethost_command,
        "cb_setlink": setlink_command,
    }
    if data in simple_routes:
        await simple_routes[data](update, context)
        return

    if data == "cb_channel_rm":
        channels = db.get_all_active_channels()
        if not channels:
            await query.edit_message_text("📢 No active channels to remove.")
            return
        rm_buttons = [[InlineKeyboardButton(f"🗑️ {ch.get('title') or ch['channel_id']}", callback_data=f"unlink_{ch['channel_id']}")] for ch in channels]
        rm_buttons.append([InlineKeyboardButton("🔙 Back", callback_data="cb_channels")])
        await query.edit_message_text(
            "🗑️ <b>Select a channel to unlink from auto-feed:</b>",
            parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(rm_buttons),
        )
        return

    if data in ("noop", "sp_noop"):
        return

    if data == "sp_cancel":
        _clear_transient_states(context)
        context.user_data.pop("search_query", None)
        try:
            await query.message.delete()
        except Exception:
            try:
                await query.edit_message_text("<blockquote>❌ Cancelled.</blockquote>", parse_mode=ParseMode.HTML)
            except Exception:
                pass
        return

    # 2. Pagination, platform switch & back navigation
    if data.startswith("sp_p:"):
        parts = data.split(":")
        plat, page = parts[1], int(parts[-1])
        query_text = (":".join(parts[2:-1]).strip() if len(parts) >= 4 else "") or context.user_data.get("search_query", "").strip()
        if not query_text:
            await query.edit_message_text("⚠️ Search query expired. Please run <code>/search</code> again.", parse_mode=ParseMode.HTML)
            return
        await _get_target_func("execute_platform_search", execute_platform_search)(update, context, plat, query_text, edit_msg=query.message, page=page)
        return

    if data.startswith("sp_do:") or data.startswith("sp_switch:"):
        plat = data.split(":")[1]
        query_text = context.user_data.get("search_query", "").strip()
        if not query_text:
            await query.edit_message_text("⚠️ Search query expired. Please run <code>/search</code> again.", parse_mode=ParseMode.HTML)
            return
        await _get_target_func("execute_platform_search", execute_platform_search)(update, context, plat, query_text, edit_msg=query.message, page=1)
        return

    if data in ("sp_back_lc", "sp_back_lz", "sp_back_xvid", "sp_back_hs", "sp_back_tc", "sp_back_rip", "sp_back_csr"):
        plat = data.split("_")[2]
        q = context.user_data.get(f"last_{plat}_query", "").strip()
        if q:
            await _get_target_func("execute_platform_search", execute_platform_search)(update, context, plat, q, edit_msg=query.message)
        else:
            await search_command(update, context)
        return

    # 3. Settings toggles
    if data.startswith("setlink_"):
        new_mode = data[8:]
        db.set_user_link_mode(query.from_user.id, new_mode)
        label = "🍿 Streaming Only (Default)" if new_mode == "streaming" else ("🔗 Both (Page + Stream)" if new_mode == "both" else "🌐 Video Page Only")
        try:
            await query.edit_message_text(
                f"✅ <b>LiveCam Link Mode Updated to {label}!</b>\n\nAll future LiveCam video cards will use this link format.\n\nYou can change your selection anytime below:",
                parse_mode=ParseMode.HTML, reply_markup=get_link_mode_keyboard(new_mode),
            )
        except Exception:
            pass
        return

    if data.startswith("sethost_"):
        new_pref = data[8:]
        db.set_user_host_preference(query.from_user.id, new_pref)
        display_label = new_pref.upper() if new_pref != "all" else "ALL HOSTS"
        try:
            await query.edit_message_text(
                f"✅ <b>Preferred Player Updated to {display_label}!</b>\n\nAll future posts will prioritize this video player (with automatic smart fallback).\n\nYou can change your selection anytime below:",
                parse_mode=ParseMode.HTML, reply_markup=get_host_settings_keyboard(new_pref),
            )
        except Exception:
            pass
        return

    if data.startswith("setmode_"):
        new_mode = data.split("_")[1]
        set_search_mode(new_mode, context=context)
        m_check = " ✅" if new_mode == "model" else ""
        v_check = " ✅" if new_mode == "video" else ""
        markup = InlineKeyboardMarkup([
            [InlineKeyboardButton(f"📹 Model Profile Search (Default){m_check}", callback_data="setmode_model")],
            [InlineKeyboardButton(f"🎬 Direct Video Search{v_check}", callback_data="setmode_video")],
            [InlineKeyboardButton("🔙 Back", callback_data="cb_search"), InlineKeyboardButton("❌ Cancel", callback_data="sp_cancel")],
        ])
        label = "Model Profile Search (Default)" if new_mode == "model" else "Direct Video Search"
        try:
            await query.edit_message_text(
                f"<blockquote>✅ <b>Search Mode Updated to {label}!</b>\n\n• <b>Active Mode:</b> <code>{new_mode.upper()}</code>\n\nAll future searches on sites 1, 2, 3, 4 will use this flow.\nYou can change this anytime with <code>/mode</code> or CLI flag <code>--search-mode</code>.</blockquote>",
                parse_mode=ParseMode.HTML, reply_markup=markup,
            )
        except Exception:
            pass
        return

    # 4. Single item extraction & channel unlinking
    if data.startswith("sc_"):
        target_id = data[3:]
        target_url = db.get_url_from_short_id(int(target_id)) if target_id.isdigit() else target_id
        if target_url:
            chat_id = query.message.chat_id
            start_scrape_for_chat(chat_id)
            try:
                await _get_target_func("process_topic_scrape", process_topic_scrape)(
                    context.bot, chat_id, target_url, user_id=query.from_user.id,
                )
            finally:
                end_scrape_for_chat(chat_id)

            re_sent = False
            active = context.user_data.get("active_listing")
            if active:
                if target_id.isdigit():
                    active.setdefault("delivered_ids", set()).add(int(target_id))
                re_sent = await send_resurfaced_active_listing(context.bot, chat_id, context)

            if not re_sent:
                try:
                    await context.bot.send_message(
                        chat_id=chat_id, text="<i>⚡ What would you like to do next?</i>",
                        parse_mode=ParseMode.HTML, reply_markup=get_navigation_keyboard(),
                    )
                except Exception:
                    pass
        else:
            await query.message.reply_text("⚠️ This link has expired or is invalid. Please search or extract again.")
        return

    if data.startswith("unlink_"):
        try:
            ch_id = int(data[7:])
            db.remove_channel(ch_id)
            await query.edit_message_text(f"✅ Channel {ch_id} has been unlinked.")
        except Exception as e:
            logger.error(f"Error unlinking channel: {e}")
        return

    # 5. Sub-router delegation (LiveCam models & platforms 1-4 + Forums/WP/Tube)
    for router in (
        _handle_livecam_model_callback,
        handle_lz_callback,
        handle_kvs_callback,
        handle_tc_callback,
        handle_desi_callback,
        handle_mms_callback,
    ):
        if await router(data, update, context):
            return


__all__ = [
    "callback_query_handler",
    "db",
    "_get_target_func",
    "_clear_transient_states",
]
