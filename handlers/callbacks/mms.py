# handlers/callbacks/mms.py
"""
Callback handlers for platform hubs, MMSVibex, WordPress lockers, and Invision forums.
"""

import re
import html
import asyncio

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from config import POST_SEND_DELAY
from handlers.session import (
    start_scrape_for_chat,
    end_scrape_for_chat,
    is_scrape_cancelled,
    cancellable_sleep,
    get_search_mode,
)
from handlers.delivery import send_post_card
from handlers.search_flow import execute_platform_search
from handlers.scrapers import (
    run_forum_category_scrape,
    run_mmsvibex_listing_scrape,
    run_wp_listing_scrape,
)
from keyboards import (
    build_stop_keyboard,
    build_category_options_keyboard,
    build_forum_sort_keyboard,
    build_mmsvibex_hub_keyboard,
    build_mmsvibex_options_keyboard,
    build_wp_site_hub_keyboard,
    build_wp_categories_keyboard,
    build_mmsdesi_hub_keyboard,
    build_mmsmaza_hub_keyboard,
    build_search_results_clean_keyboard,
)
from ui import (
    format_clean_category_posts_page,
    format_category_options_card,
)
from scraper import (
    parse_model_range_input,
    get_dropmms_forums,
    get_mmstown_forums,
    get_dropmms_category_stats,
    get_mmsvibex_video_details,
    get_mmsvibex_actor_videos,
    get_wp_categories,
    get_wp_listing_posts,
)
from handlers.callbacks.base import (
    WP_SITE_INFO,
    WP_SITE_NAMES,
    get_db,
    get_target_func,
    clear_transient_states,
    prompt_keyword_search,
    render_forum_categories_hub,
)


async def _handle_mv_all(query, context: ContextTypes.DEFAULT_TYPE, sid: int):
    """Extract all parts belonging to a multi-part MMSVibex collection."""
    d = get_db()
    target_url = d.get_url_from_short_id(sid)
    details = context.user_data.get(f"mv_dt_{sid}")
    if not details and target_url:
        details = await asyncio.to_thread(get_target_func("get_mmsvibex_video_details", get_mmsvibex_video_details), target_url)

    col_url = details.get("collection_url") if details else None
    if not col_url and target_url:
        col_url = target_url

    chat_id = query.message.chat_id
    start_scrape_for_chat(chat_id)
    status_msg = await query.message.reply_text("🚀 <i>Extracting all collection parts...</i>", parse_mode=ParseMode.HTML)
    try:
        col_items = await asyncio.to_thread(get_target_func("get_mmsvibex_actor_videos", get_mmsvibex_actor_videos), col_url) if col_url else []
        if not col_items and details:
            col_items = [{"title": details.get("title", "Video"), "url": target_url}]

        await status_msg.edit_text(
            f"<blockquote>📦 <b>Found {len(col_items)} part(s) in collection!</b>\n<i>Extracting direct MP4s...</i></blockquote>",
            parse_mode=ParseMode.HTML,
        )
        for item in col_items:
            if is_scrape_cancelled(chat_id):
                break
            p_details = await asyncio.to_thread(get_target_func("get_mmsvibex_video_details", get_mmsvibex_video_details), item["url"])
            p_details["hide_collection_link"] = True
            await get_target_func("send_post_card", send_post_card)(context.bot, chat_id, p_details, user_id=query.from_user.id)
            if is_scrape_cancelled(chat_id):
                break
            await cancellable_sleep(POST_SEND_DELAY, chat_id)
    finally:
        end_scrape_for_chat(chat_id)
        try:
            await status_msg.delete()
        except Exception:
            pass


async def _serve_wp_category_page(query, context: ContextTypes.DEFAULT_TYPE, site_key: str, cat_sid: int, page: int, handle_empty_loop: bool = False):
    """Fetch and render a paginated WordPress category post listing."""
    clear_transient_states(context, include_search_results=False)
    cat_info = context.user_data.get(f"wpcat_{cat_sid}")
    cat_url = cat_info["url"] if cat_info else get_db().get_url_from_short_id(cat_sid)
    cat_name = cat_info.get("name", "Category") if cat_info else "Category"
    site_name = WP_SITE_NAMES.get(site_key, "WordPress")

    try:
        await query.edit_message_text(
            f"<blockquote>📁 <b>{site_name}: {cat_name}</b>\n⏳ <i>Fetching posts (Page {page})...</i></blockquote>",
            parse_mode=ParseMode.HTML,
        )
    except Exception:
        pass

    wp_fetch = get_target_func("get_wp_listing_posts", get_wp_listing_posts)
    results = await asyncio.to_thread(wp_fetch, cat_url, page, 10)
    back_cb = f"sp_wpcats:{site_key}"

    if not handle_empty_loop and not results:
        markup = InlineKeyboardMarkup([[
            InlineKeyboardButton("🔙 Back", callback_data=back_cb),
            InlineKeyboardButton("❌ Cancel", callback_data="sp_cancel"),
        ]])
        await query.edit_message_text(
            f"<blockquote>📁 <b>{site_name}: {cat_name}</b>\n⚠️ <i>No posts found in this category.</i></blockquote>",
            parse_mode=ParseMode.HTML,
            reply_markup=markup,
        )
        return

    hit_end = False
    if handle_empty_loop and not results and page > 1:
        hit_end = True
        page = max(1, page - 1)
        results = await asyncio.to_thread(wp_fetch, cat_url, page, 10)

    total_pages = page if (hit_end or len(results) < 10) else max(page + 1, 2)
    card_text = format_clean_category_posts_page(
        site_name=site_name,
        cat_name=cat_name,
        page=page,
        total_pages=total_pages,
        total_count=len(results),
        items=results,
        delivered_indices=set(),
    )
    page_pfx = f"sp_wppag_cat:{site_key}:{cat_sid}"
    markup = build_search_results_clean_keyboard(
        page=page,
        total_pages=total_pages,
        page_callback_prefix=page_pfx,
        back_callback=back_cb,
    )
    context.user_data["active_search_results"] = {
        "plat": f"wp_{site_key}",
        "is_category_browse": True,
        "site_name": site_name,
        "cat_name": cat_name,
        "query": cat_name,
        "scope_name": f"{site_name}: {cat_name}",
        "forum_id": None,
        "page": page,
        "total_pages": total_pages,
        "total_count": len(results),
        "items": results,
        "delivered_indices": set(),
        "chat_id": query.message.chat_id,
        "message_id": query.message.message_id,
        "back_callback": back_cb,
        "page_callback_prefix": page_pfx,
        "cat_sid": cat_sid,
        "cat_url": cat_url,
    }
    await query.edit_message_text(card_text, parse_mode=ParseMode.HTML, reply_markup=markup)
    context.user_data["active_card_msg_id"] = query.message.message_id


async def _handle_sp_choose(plat: str, query, context: ContextTypes.DEFAULT_TYPE):
    """Handle main platform selection from /search menu."""
    if plat == "all":
        await prompt_keyword_search(
            query, context, plat="all", scope_name="All Sites (Global Search)", back_callback="cb_search",
            prompt_html=(
                "<blockquote>🌐 <b>Search All Sites (Global Search)</b>\n\n"
                "✏️ <i>Please send the keyword or model name to search across all supported platforms simultaneously:</i></blockquote>"
            ),
        )
    elif plat == "fm":
        await render_forum_categories_hub(
            query, context, plat="fm", platform_label="DropMMS",
            fetch_fn_name="get_dropmms_forums", fetch_fallback=get_dropmms_forums,
        )
    elif plat == "mmst":
        await render_forum_categories_hub(
            query, context, plat="mmst", platform_label="MMSTown",
            fetch_fn_name="get_mmstown_forums", fetch_fallback=get_mmstown_forums,
        )
    elif plat == "vibex":
        clear_transient_states(context)
        await query.edit_message_text(
            "<blockquote>⚡ <b>MMSVibex Hub</b>\nSelect sorting or browse category:</blockquote>",
            parse_mode=ParseMode.HTML,
            reply_markup=build_mmsvibex_hub_keyboard(back_callback="cb_search"),
        )
    elif plat == "wplock":
        clear_transient_states(context)
        buttons = [
            [InlineKeyboardButton("📁 Omaal63", callback_data="sp_wpsite:omaal"), InlineKeyboardButton("📁 DesiJugar", callback_data="sp_wpsite:desijugar")],
            [InlineKeyboardButton("📁 GulabiHub", callback_data="sp_wpsite:gulabi"), InlineKeyboardButton("📁 MMSMaza", callback_data="sp_wpsite:mmsmaza")],
            [InlineKeyboardButton("🔙 Back", callback_data="cb_search"), InlineKeyboardButton("❌ Cancel", callback_data="sp_cancel")],
        ]
        await query.edit_message_text(
            "<blockquote>🌐 <b>WordPress Locker Hub</b>\nSelect a site to browse or scrape:</blockquote>",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(buttons),
        )
    elif plat == "lc":
        await prompt_keyword_search(
            query, context, plat="lc", scope_name="LiveCam Models", back_callback="cb_search",
            prompt_html=(
                "<blockquote>🔍 <b>Searching:</b> 📹 LiveCam Models\n\n"
                "✏️ <i>Please send the keyword or model name to search (e.g. <code>GoddessAnna</code>):</i></blockquote>"
            ),
        )
    elif plat in ("lz", "xvid", "hs", "tc", "rip", "csr"):
        meta = {
            "lz": ("🔓 LeakedZone", "Jasmine Sherni"),
            "xvid": ("📺 X-Video Tube", "Jasmine Sherni"),
            "hs": ("🔞 HornySapiens", "Jasmine Sherni"),
            "tc": ("💃 ThotChicks", "Jasmine Sherni"),
            "rip": ("🎥 RipCams", "Virgin_pika"),
            "csr": ("📽️ CamShowRecordings", "virgin_pika"),
        }[plat]
        plat_base, example_q = meta
        mode = get_search_mode(context=context)
        plat_label = f"{plat_base} Models" if mode == "model" else f"{plat_base} Videos"
        instruction = (
            f"Please send the model name to search (e.g. <code>{example_q}</code>):"
            if mode == "model"
            else f"Please send the video keyword or title to search (e.g. <code>{example_q}</code>):"
        )
        await prompt_keyword_search(
            query, context, plat=plat, scope_name=plat_label, back_callback="cb_search",
            prompt_html=f"<blockquote>🔍 <b>Searching:</b> {plat_label}\n\n✏️ <i>{instruction}</i></blockquote>",
        )
    elif plat == "desi":
        clear_transient_states(context)
        await query.edit_message_text(
            "<blockquote>📹 <b>MMSDesi Hub</b>\nSelect search or browse categories:</blockquote>",
            parse_mode=ParseMode.HTML,
            reply_markup=build_mmsdesi_hub_keyboard(back_callback="cb_search"),
        )
    elif plat == "mmsmaza":
        clear_transient_states(context)
        await query.edit_message_text(
            "<blockquote>📂 <b>MMSMaza Hub</b>\nSelect search or browse releases:</blockquote>",
            parse_mode=ParseMode.HTML,
            reply_markup=build_mmsmaza_hub_keyboard(back_callback="cb_search"),
        )


async def handle_mms_callback(data: str, update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Handle platform hub, MMSVibex, WordPress locker, and Invision forum callbacks."""
    query = update.callback_query
    d = get_db()

    if data.startswith("sp_choose:"):
        await _handle_sp_choose(data.split(":")[1], query, context)
        return True

    if data in ("sp_choose_kw:fm", "sp_choose_kw:mmst", "sp_choose_kw:vibex"):
        kw_meta = {
            "fm": ("fm", "DropMMS Topics", "💬 DropMMS Forum", "1080p video"),
            "mmst": ("mmst", "MMSTown Topics", "💬 MMSTown Forum", "desi video"),
            "vibex": ("vibex", "MMSVibex Videos", "⚡ MMSVibex Videos", "baddie"),
        }[data.split(":")[1]]
        p_key, scope, title_lbl, example = kw_meta
        await prompt_keyword_search(
            query, context, plat=p_key, scope_name=scope, back_callback=f"sp_choose:{p_key}",
            prompt_html=f"<blockquote>🔍 <b>Searching:</b> {title_lbl}\n\n✏️ <i>Please send the keyword or title to search (e.g. <code>{example}</code>):</i></blockquote>",
        )
        return True

    if data.startswith("sp_search_site:"):
        plat = data.split(":")[1]
        plat_label = "DropMMS" if plat == "fm" else "MMSTown"
        await prompt_keyword_search(
            query, context, plat=plat, forum_id=None, scope_name=f"All {plat_label} Topics",
            back_callback=f"sp_choose:{plat}", back_label="🔙 Back to Categories",
            prompt_html=(
                f"<blockquote>🔍 <b>Search {plat_label}</b>\n"
                "🌐 <b>Scope:</b> Entire Website (All Forums)\n"
                "🕒 <b>Sort:</b> Newest Uploads (Date Wise)\n\n"
                "✏️ <i>Please send the keyword or title to search (e.g. <code>baddie</code> or <code>1080p</code>):</i></blockquote>"
            ),
        )
        return True

    if data.startswith("sp_search_forum:"):
        short_id = int(data.split(":")[1])
        url = d.get_url_from_short_id(short_id) or ""
        cat_title = context.user_data.get(f"cat_stats_{short_id}", {}).get("title") or "Forum Category"
        context.user_data["last_short_id"] = short_id
        m_fid = re.search(r"/forum/(\d+)-?", url)
        forum_id = m_fid.group(1) if m_fid else None
        plat = "mmst" if "mmstown" in url.lower() else "fm"
        await prompt_keyword_search(
            query, context, plat=plat, forum_id=forum_id, short_id=short_id, scope_name=cat_title,
            back_callback=f"sp_cat:{short_id}", back_label="🔙 Back to Category",
            prompt_html=(
                f"<blockquote>🔍 <b>Search Inside Category</b>\n"
                f"📁 <b>Forum:</b> {html.escape(cat_title)}\n"
                "🕒 <b>Sort:</b> Newest Uploads (Date Wise)\n\n"
                "✏️ <i>Please send the keyword or title to search (e.g. <code>dance</code>):</i></blockquote>"
            ),
        )
        return True

    if data.startswith("sp_fp:"):
        _, plat, fid_str, page_str = data.split(":")
        forum_id = fid_str if fid_str != "all" else None
        search_state = context.user_data.get("active_search_results", {})
        query_text = search_state.get("query") or context.user_data.get("search_query", "")
        if not query_text:
            await query.edit_message_text("<blockquote>⚠️ Search query expired. Please search again.</blockquote>", parse_mode=ParseMode.HTML)
            return True
        await get_target_func("execute_platform_search", execute_platform_search)(
            update=update,
            context=context,
            plat=plat,
            query=query_text,
            edit_msg=query.message,
            page=int(page_str),
            forum_id=forum_id,
            scope_name=search_state.get("scope_name"),
            back_callback=search_state.get("back_callback", "cb_search"),
        )
        return True

    if data.startswith("sp_vsort:"):
        _, sort_key = data.split(":")
        clear_transient_states(context)
        sort_labels = {"latest": "Newest Videos", "most-viewed": "Most Viewed", "popular": "Popular", "longest": "Longest", "photos": "Photo Albums"}
        sort_label = sort_labels.get(sort_key, "Videos")
        target_url = "https://mmsvibex.life/photos/" if sort_key == "photos" else f"https://mmsvibex.life/?filter={sort_key}"
        context.user_data["awaiting_vibex_range"] = {
            "url": target_url, "sort_key": sort_key, "sort_label": f"MMSVibex: {sort_label}",
            "chat_id": query.message.chat_id, "message_id": query.message.message_id,
        }
        markup = build_mmsvibex_options_keyboard(sort_key=sort_key, back_callback="sp_choose:vibex")
        await query.edit_message_text(
            f"<blockquote>⚡ <b>MMSVibex: {sort_label}</b>\n\nReply in chat with a custom range, count or page:\n• <code>5</code> ➔ First 5 items\n• <code>1-15</code> ➔ Items 1 to 15\n• <code>page 2</code> ➔ Full Page 2</blockquote>",
            parse_mode=ParseMode.HTML, reply_markup=markup,
        )
        context.user_data["active_card_msg_id"] = query.message.message_id
        return True

    if data.startswith("sp_vapply:"):
        _, sort_key, r_str = data.split(":")
        vibex_flow = context.user_data.get("awaiting_vibex_range") or {}
        if sort_key == "custom" and vibex_flow.get("url"):
            target_url = vibex_flow["url"]
        elif sort_key == "photos":
            target_url = "https://mmsvibex.life/photos/"
        else:
            target_url = f"https://mmsvibex.life/?filter={sort_key}"
        start_idx, end_idx, page_num = parse_model_range_input(r_str)
        context.user_data.pop("awaiting_vibex_range", None)
        await get_target_func("run_mmsvibex_listing_scrape", run_mmsvibex_listing_scrape)(
            bot=context.bot, chat_id=query.message.chat_id, target_url=target_url,
            start_idx=start_idx or 1, end_idx=end_idx, page_num=page_num,
            status_msg=query.message, user_id=query.from_user.id,
            listing_title=vibex_flow.get("sort_label") or f"MMSVibex ({sort_key})",
            context=context, sort_key=sort_key,
        )
        return True

    if data.startswith("sp_vrun:"):
        _, sid_str, lim_str = data.split(":")
        sid, lim = int(sid_str), int(lim_str)
        vurl = context.user_data.get(f"vibex_url_{sid}") or d.get_url_from_short_id(sid) or "https://mmsvibex.life/?filter=latest"
        context.user_data.pop("awaiting_vibex_range", None)
        await get_target_func("run_mmsvibex_listing_scrape", run_mmsvibex_listing_scrape)(
            bot=context.bot, chat_id=query.message.chat_id, target_url=vurl,
            start_idx=1, end_idx=lim, status_msg=query.message, user_id=query.from_user.id,
        )
        return True

    if data.startswith("sp_wpsite:"):
        _, site_key = data.split(":")
        site_name, _ = WP_SITE_INFO.get(site_key, ("Omaal63", "https://omaal63.net/"))
        clear_transient_states(context)
        markup = build_mmsmaza_hub_keyboard(back_callback="cb_search") if site_key == "mmsmaza" else build_wp_site_hub_keyboard(site_key=site_key, back_callback="cb_search")
        await query.edit_message_text(
            f"<blockquote>🌐 <b>{site_name} Hub</b>\nSelect an option or search inside this website:</blockquote>",
            parse_mode=ParseMode.HTML, reply_markup=markup,
        )
        context.user_data["active_card_msg_id"] = query.message.message_id
        return True

    if data.startswith("sp_wpsearch:"):
        _, site_key = data.split(":")
        site_name = WP_SITE_NAMES.get(site_key, "Website")
        await prompt_keyword_search(
            query, context, plat=f"wp_{site_key}", site_key=site_key,
            scope_name=f"{site_name} Videos", back_callback=f"sp_wpsite:{site_key}",
            prompt_html=(
                f"<blockquote>🔍 <b>Search {site_name}</b>\n"
                f"🌐 <b>Scope:</b> Entire Website ({site_name})\n\n"
                "✏️ <i>Please send the keyword or title to search (e.g. <code>baddie</code>):</i></blockquote>"
            ),
        )
        return True

    if data.startswith("sp_wplatest:"):
        _, site_key = data.split(":")
        clear_transient_states(context)
        site_name, target_url = WP_SITE_INFO.get(site_key, ("Omaal63", "https://omaal63.net/"))
        context.user_data["awaiting_wp_range"] = {
            "url": target_url, "site_key": site_key, "site_name": site_name,
            "chat_id": query.message.chat_id, "message_id": query.message.message_id,
        }
        markup = InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Back", callback_data=f"sp_wpsite:{site_key}"), InlineKeyboardButton("❌ Cancel", callback_data="sp_cancel")]])
        await query.edit_message_text(
            f"<blockquote>🌐 <b>{site_name}: Latest Posts</b>\n\nReply in chat with a custom range, count or page:\n• <code>5</code> ➔ First 5 posts\n• <code>1-15</code> ➔ Posts 1 to 15\n• <code>page 2</code> ➔ Full Page 2</blockquote>",
            parse_mode=ParseMode.HTML, reply_markup=markup,
        )
        context.user_data["active_card_msg_id"] = query.message.message_id
        return True

    if data.startswith("sp_wpcats:"):
        _, site_key = data.split(":")
        site_name = WP_SITE_NAMES.get(site_key, "Website")
        try:
            await query.edit_message_text(
                f"<blockquote>📁 <b>{site_name} Categories</b>\n⏳ <i>Fetching categories...</i></blockquote>",
                parse_mode=ParseMode.HTML,
            )
        except Exception:
            pass

        raw_cats = await asyncio.to_thread(get_target_func("get_wp_categories", get_wp_categories), site_key)
        if not raw_cats:
            markup = InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Back", callback_data=f"sp_wpsite:{site_key}"), InlineKeyboardButton("❌ Cancel", callback_data="sp_cancel")]])
            await query.edit_message_text(
                f"<blockquote>📁 <b>{site_name} Categories</b>\n⚠️ <i>No categories found or site unreachable.</i></blockquote>",
                parse_mode=ParseMode.HTML, reply_markup=markup,
            )
            return True

        cat_items = []
        for c in raw_cats:
            sid = d.get_or_create_short_id(c["url"])
            context.user_data[f"wpcat_{sid}"] = {"name": c["name"], "url": c["url"], "site_key": site_key}
            cat_items.append({"name": c["name"], "short_id": sid})

        markup = build_wp_categories_keyboard(cat_items, site_key=site_key, back_callback=f"sp_wpsite:{site_key}")
        await query.edit_message_text(
            f"<blockquote>📁 <b>{site_name} Categories</b>\nSelect a category to browse:</blockquote>",
            parse_mode=ParseMode.HTML, reply_markup=markup,
        )
        context.user_data["active_card_msg_id"] = query.message.message_id
        return True

    if data.startswith("sp_wpcat:"):
        parts = data.split(":")
        await _serve_wp_category_page(query, context, parts[1], int(parts[2]), page=1, handle_empty_loop=False)
        return True

    if data.startswith("sp_wppag_cat:"):
        parts = data.split(":")
        await _serve_wp_category_page(query, context, parts[1], int(parts[2]), page=int(parts[3]), handle_empty_loop=True)
        return True

    if data.startswith("sp_wppag_search:"):
        parts = data.split(":")
        site_key, page = parts[1], int(parts[2])
        search_state = context.user_data.get("active_search_results", {})
        s_query = search_state.get("query") or context.user_data.get("search_query", "")
        if not s_query:
            await query.edit_message_text("<blockquote>⚠️ Search query expired. Please search again.</blockquote>", parse_mode=ParseMode.HTML)
            return True
        await get_target_func("execute_platform_search", execute_platform_search)(
            update=update, context=context, plat=f"wp_{site_key}", query=s_query,
            edit_msg=query.message, page=page, back_callback=f"sp_wpsite:{site_key}",
        )
        return True

    if data.startswith("sp_wpapply:"):
        _, site_key, r_str = data.split(":")
        wp_flow = context.user_data.get("awaiting_wp_range") or {}
        if site_key == "custom" and wp_flow.get("url"):
            site_name, target_url = wp_flow.get("site_name", "Archive"), wp_flow["url"]
        else:
            site_name, target_url = WP_SITE_INFO.get(site_key, ("Archive", "https://desijugar.me/"))
        start_idx, end_idx, page_num = parse_model_range_input(r_str)
        context.user_data.pop("awaiting_wp_range", None)
        await get_target_func("run_wp_listing_scrape", run_wp_listing_scrape)(
            bot=context.bot, chat_id=query.message.chat_id, target_url=target_url,
            start_idx=start_idx or 1, end_idx=end_idx, page_num=page_num,
            status_msg=query.message, user_id=query.from_user.id,
            listing_title=f"{site_name} Latest", context=context,
        )
        return True

    if data.startswith("sp_wprun_id:"):
        _, sid_str, lim_str = data.split(":")
        sid, lim = int(sid_str), int(lim_str)
        wpurl = context.user_data.get(f"wp_url_{sid}") or d.get_url_from_short_id(sid) or "https://desijugar.me/"
        context.user_data.pop("awaiting_wp_range", None)
        await get_target_func("run_wp_listing_scrape", run_wp_listing_scrape)(
            bot=context.bot, chat_id=query.message.chat_id, target_url=wpurl,
            start_idx=1, end_idx=lim, status_msg=query.message, user_id=query.from_user.id,
        )
        return True

    if data.startswith("mv_opt:"):
        _, sid_str, mode = data.split(":")
        sid = int(sid_str)
        target_url = d.get_url_from_short_id(sid)
        details = context.user_data.get(f"mv_dt_{sid}")
        if not details and target_url:
            details = await asyncio.to_thread(get_target_func("get_mmsvibex_video_details", get_mmsvibex_video_details), target_url)
        if not details:
            await query.edit_message_text("❌ Session expired. Please send the link again.")
            return True

        if mode == "norm":
            col_markup = None
            if details.get("collection_url"):
                col_markup = InlineKeyboardMarkup([[InlineKeyboardButton("📦 Extract All Collection Parts", callback_data=f"mv_all:{sid}")]])
            chat_id = query.message.chat_id
            start_scrape_for_chat(chat_id)
            try:
                await get_target_func("send_post_card", send_post_card)(
                    context.bot, chat_id, details, user_id=query.from_user.id, reply_markup=col_markup,
                )
            finally:
                end_scrape_for_chat(chat_id)
            try:
                await query.message.delete()
            except Exception:
                pass
            return True
        await _handle_mv_all(query, context, sid)
        return True

    if data.startswith("mv_all:"):
        await _handle_mv_all(query, context, int(data.split(":")[1]))
        return True

    if data.startswith("sp_cat:"):
        clear_transient_states(context)
        short_id = int(data.split(":")[1])
        url = d.get_url_from_short_id(short_id)
        if not url:
            await query.edit_message_text("<blockquote>⚠️ Forum category link expired. Please search again.</blockquote>", parse_mode=ParseMode.HTML)
            return True

        cat_title = context.user_data.get(f"cat_info_{short_id}", {}).get("title")
        if not cat_title:
            parts = [p for p in url.split("?")[0].rstrip("/").split("/") if p]
            raw_slug = parts[-1] if parts else "Forum"
            cat_title = re.sub(r"^\d+-", "", raw_slug).replace("-", " ").title() or "Forum Category"

        try:
            await query.edit_message_text(f"<blockquote>💬 <b>{html.escape(cat_title)}</b>\n⏳ <i>Fetching category stats...</i></blockquote>", parse_mode=ParseMode.HTML)
        except Exception:
            pass

        stats = await asyncio.to_thread(get_target_func("get_dropmms_category_stats", get_dropmms_category_stats), url)
        cat_title = stats.get("title") or cat_title
        total_str = stats.get("total_topics_str") or "Available"
        context.user_data[f"cat_stats_{short_id}"] = {"title": cat_title, "total_str": total_str, "url": stats.get("url") or url}

        back_cb = "sp_choose:mmst" if "mmstown" in url.lower() else "sp_choose:fm"
        await query.edit_message_text(
            f"<blockquote>💬 <b>{html.escape(cat_title)}</b>\n📊 <b>Total Topics:</b> {total_str}\n🎯 Select a sorting order or search inside this forum:</blockquote>",
            parse_mode=ParseMode.HTML,
            reply_markup=build_forum_sort_keyboard(short_id, back_callback=back_cb),
        )
        context.user_data["active_card_msg_id"] = query.message.message_id
        return True

    if data.startswith("sp_csort:"):
        clear_transient_states(context)
        _, short_id_str, sort_val = data.split(":")
        short_id = int(short_id_str)
        url = d.get_url_from_short_id(short_id)
        if not url:
            await query.edit_message_text("<blockquote>⚠️ Forum category link expired. Please search again.</blockquote>", parse_mode=ParseMode.HTML)
            return True

        cached_stats = context.user_data.get(f"cat_stats_{short_id}", {})
        cat_title = cached_stats.get("title")
        total_str = cached_stats.get("total_str")
        if not cat_title or not total_str:
            parts = [p for p in url.split("?")[0].rstrip("/").split("/") if p]
            raw_slug = parts[-1] if parts else "Forum"
            cat_title = re.sub(r"^\d+-", "", raw_slug).replace("-", " ").title() or "Forum Category"
            total_str = "Available"

        context.user_data["awaiting_category_range"] = {
            "short_id": short_id, "url": url, "cat_title": cat_title, "total_str": total_str,
            "sort_by": sort_val, "chat_id": query.message.chat_id, "message_id": query.message.message_id,
        }
        await query.edit_message_text(
            format_category_options_card(cat_title, total_str, sort_val),
            parse_mode=ParseMode.HTML,
            reply_markup=build_category_options_keyboard(short_id, sort_val),
        )
        return True

    if data.startswith("sp_cdate:"):
        _, short_id_str, sort_val, date_mode = data.split(":")
        short_id = int(short_id_str)
        url = d.get_url_from_short_id(short_id)
        if not url:
            await query.edit_message_text("<blockquote>⚠️ Forum category link expired. Please search again.</blockquote>", parse_mode=ParseMode.HTML)
            return True

        context.user_data.pop("awaiting_category_range", None)
        cat_title = (
            context.user_data.get(f"cat_stats_{short_id}", {}).get("title")
            or context.user_data.get(f"cat_info_{short_id}", {}).get("title")
            or "Forum Category"
        )
        range_label = "Today's Uploads (IST)" if date_mode == "today" else "Yesterday & Today (IST)"
        sort_label = "Upload Date (Start Date)" if sort_val == "start_date" else "Recently Updated"
        await query.edit_message_text(
            f"<blockquote>💬 <b>{html.escape(cat_title)}</b>\n🎯 <b>Sort:</b> {sort_label}\n🔢 <b>Range:</b> {range_label}\n⏳ <b>Status:</b> Scanning forum category...</blockquote>",
            parse_mode=ParseMode.HTML, reply_markup=build_stop_keyboard(),
        )
        await get_target_func("run_forum_category_scrape", run_forum_category_scrape)(
            bot=context.bot, chat_id=query.message.chat_id, target_url=url,
            only_today=(date_mode == "today"), date_filter=date_mode, sort_by=sort_val,
            status_msg=query.message, user_id=query.from_user.id, cat_title=cat_title, context=context,
        )
        return True

    if data.startswith("sp_cstm:"):
        clear_transient_states(context)
        short_id = int(data.split(":")[1])
        url = d.get_url_from_short_id(short_id)
        if not url:
            await query.edit_message_text("<blockquote>⚠️ Forum category link expired. Please search again.</blockquote>", parse_mode=ParseMode.HTML)
            return True

        cat_title = context.user_data.get(f"cat_info_{short_id}", {}).get("title")
        if not cat_title:
            parts = [p for p in url.split("?")[0].rstrip("/").split("/") if p]
            raw_slug = parts[-1] if parts else "Forum"
            cat_title = re.sub(r"^\d+-", "", raw_slug).replace("-", " ").title() or "Forum Category"

        context.user_data["awaiting_category_range"] = {
            "short_id": short_id, "url": url, "cat_title": cat_title,
            "chat_id": query.message.chat_id, "message_id": query.message.message_id,
        }
        markup = InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Back", callback_data=f"sp_cat:{short_id}"), InlineKeyboardButton("❌ Cancel", callback_data="sp_cancel")]])
        await query.edit_message_text(
            f"<blockquote>💬 <b>{html.escape(cat_title)}</b>\n🔗 <code>{html.escape(url)}</code>\n\n✏️ <b>Enter Range, Count or Page:</b>\n• <code>5</code> ➔ First 5 topics\n• <code>1-5</code> ➔ Topics 1 to 5\n• <code>5-10</code> ➔ Topics 5 to 10\n• <code>page 2</code> ➔ Full Page 2</blockquote>",
            parse_mode=ParseMode.HTML, reply_markup=markup,
        )
        return True

    if data.startswith("sp_crun:") or data.startswith("sp_ftoday:"):
        if data.startswith("sp_ftoday:"):
            sid_str, mode = data.split(":")[1], "today"
        else:
            _, sid_str, mode = data.split(":")
        url = d.get_url_from_short_id(int(sid_str)) if sid_str.isdigit() else sid_str
        if not url:
            await query.edit_message_text("<blockquote>⚠️ Forum category link expired. Please search again.</blockquote>", parse_mode=ParseMode.HTML)
            return True
        only_today = (mode == "today")
        req_limit = 10 if mode == "10" else (25 if mode == "25" else 50)
        cat_title = context.user_data.get(f"cat_info_{sid_str}", {}).get("title") if sid_str.isdigit() else None
        await get_target_func("run_forum_category_scrape", run_forum_category_scrape)(
            bot=context.bot, chat_id=query.message.chat_id, target_url=url,
            only_today=only_today, date_filter="today" if only_today else None,
            req_limit=req_limit, status_msg=query.message,
            user_id=query.from_user.id, cat_title=cat_title, context=context,
        )
        return True

    return False
