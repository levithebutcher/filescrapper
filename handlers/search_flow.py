# handlers/search_flow.py
"""
Search execution, platform routing, creator profile searches, and pagination workflows.
"""

import html
import logging
import asyncio
import sys
from urllib.parse import quote_plus

from telegram import Update, InlineKeyboardMarkup, InlineKeyboardButton
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

import db
from config import BASE_URL
from handlers.session import get_search_mode
from handlers.global_search import execute_global_search

from ui import format_clean_search_results_page
from keyboards import (
    build_search_results_clean_keyboard,
    build_models_keyboard,
    build_livecam_models_keyboard,
)

from scraper import (
    search_livecam_models,
    search_mmsvibex,
    search_forum_advanced,
)
from engines.wordpress import get_wp_listing_posts
from engines.leakedzone import search_leakedzone, search_leakedzone_models
from engines.kvs import search_kvs, search_kvs_models
from engines.thotchicks import search_thotchicks, search_thotchicks_actors
from engines.mmsdesi import search_mmsdesi
from engines.ripcams import search_ripcams_models, search_ripcams_videos
from engines.camshowrecordings import search_camshowrecordings_models, search_camshowrecordings_videos

logger = logging.getLogger(__name__)

_WP_SEARCH_DOMAINS = {
    "omaal": ("Omaal63", "https://omaal63.net"),
    "desijugar": ("DesiJugar", "https://desijugar.me"),
    "gulabi": ("GulabiHub", "https://gulabihub.com"),
    "mmsmaza": ("MMSMaza", "https://mmsmaza.im"),
}


def _get_target_func(name: str, fallback):
    """Retrieve function from bot module if patched in tests, else fallback."""
    bot_mod = sys.modules.get("bot")
    if bot_mod and hasattr(bot_mod, name):
        return getattr(bot_mod, name)
    return fallback


async def _edit_or_send(status_msg, chat_id, context, text: str, reply_markup=None):
    """Edit status message HTML, falling back cleanly to a new message when unavailable."""
    try:
        return await status_msg.edit_text(text, parse_mode=ParseMode.HTML, reply_markup=reply_markup)
    except Exception as e:
        logger.debug(f"edit_text fallback to send_message: {e}")
        if chat_id and context:
            return await context.bot.send_message(
                chat_id=chat_id, text=text, parse_mode=ParseMode.HTML, reply_markup=reply_markup,
            )
    return status_msg


async def _render_model_profile_results(
    status_msg,
    chat_id,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    clean_query: str,
    results: list[dict],
    platform_label: str,
    last_query_key: str,
    header_title: str,
    empty_html: str,
    empty_back_cb: str,
    callback_prefix: str = "",
    icon: str = "📹",
    is_livecam: bool = False,
):
    """Render candidate creator/model selection keyboard from search results."""
    if not results:
        markup = InlineKeyboardMarkup([[
            InlineKeyboardButton("🔙 Back", callback_data=empty_back_cb),
            InlineKeyboardButton("❌ Cancel", callback_data="sp_cancel"),
        ]])
        context.user_data["search_query"] = clean_query
        await status_msg.edit_text(empty_html, parse_mode=ParseMode.HTML, reply_markup=markup)
        return

    models_data = []
    for m in results:
        short_id = db.get_or_create_short_id(m["url"])
        item = {"name": m["name"], "short_id": short_id}
        if not is_livecam:
            item["slug"] = m.get("slug")
        models_data.append(item)

    context.user_data[last_query_key] = clean_query
    if is_livecam:
        markup = build_livecam_models_keyboard(models_data, back_callback="cb_search")
    else:
        markup = build_models_keyboard(models_data, callback_prefix=callback_prefix, back_callback="cb_search", icon=icon)

    card_text = f"<blockquote>🔎 <b>{header_title}</b>\n<i>Matching '{html.escape(clean_query)}'</i></blockquote>"
    await _edit_or_send(status_msg, chat_id, context, card_text, reply_markup=markup)


async def _render_clean_search_page(
    status_msg,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    plat: str,
    clean_query: str,
    scope_name: str,
    results: list[dict],
    page: int,
    page_pfx: str,
    back_cb: str,
    empty_html: str | None = None,
    empty_markup=None,
    total_count: int | None = None,
    total_pages: int | None = None,
    forum_id=None,
    store_page_pfx: bool = False,
    set_search_query: bool = True,
    extra_state: dict | None = None,
):
    """Render paginated text-numbered search results card and store session state."""
    if not results:
        markup = empty_markup or InlineKeyboardMarkup([[
            InlineKeyboardButton("🔙 Back", callback_data=back_cb),
            InlineKeyboardButton("❌ Cancel", callback_data="sp_cancel"),
        ]])
        context.user_data["search_query"] = clean_query
        text = empty_html or f"<blockquote>❌ No videos found on <b>{html.escape(scope_name)}</b> for <code>{html.escape(clean_query)}</code>.</blockquote>"
        await status_msg.edit_text(text, parse_mode=ParseMode.HTML, reply_markup=markup)
        return

    calc_pages = total_pages if total_pages is not None else (max(page + 1, 2) if len(results) == 10 else page)
    calc_count = total_count if total_count is not None else (page * 10 if len(results) == 10 else (page - 1) * 10 + len(results))

    card_text = format_clean_search_results_page(
        query=clean_query,
        scope_name=scope_name,
        page=page,
        total_pages=calc_pages,
        total_count=calc_count,
        items=results,
        delivered_indices=set(),
    )
    markup = build_search_results_clean_keyboard(
        page=page,
        total_pages=calc_pages,
        page_callback_prefix=page_pfx,
        back_callback=back_cb,
    )

    if set_search_query:
        context.user_data["search_query"] = clean_query

    state = {
        "plat": plat,
        "query": clean_query,
        "scope_name": scope_name,
        "forum_id": forum_id,
        "page": page,
        "total_pages": calc_pages,
        "total_count": calc_count,
        "items": results,
        "delivered_indices": set(),
        "chat_id": status_msg.chat_id,
        "message_id": status_msg.message_id,
        "back_callback": back_cb,
    }
    if store_page_pfx:
        state["page_callback_prefix"] = page_pfx
    if extra_state:
        state.update(extra_state)
    context.user_data["active_search_results"] = state

    await status_msg.edit_text(card_text, parse_mode=ParseMode.HTML, reply_markup=markup)


async def execute_platform_search(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    plat: str,
    query: str,
    edit_msg=None,
    page: int = 1,
    forum_id: int | str | None = None,
    scope_name: str | None = None,
    back_callback: str | None = None,
):
    """Execute search on the selected platform with total counts and multi-page pagination."""
    clean_query = query.strip()
    if not clean_query:
        if edit_msg:
            await edit_msg.edit_text("⚠️ Search query cannot be empty.")
        else:
            await update.effective_message.reply_text("⚠️ Search query cannot be empty.")
        return

    for k in ("awaiting_search", "awaiting_search_flow", "awaiting_model_range", "awaiting_category_range", "awaiting_vibex_range", "awaiting_wp_range"):
        context.user_data.pop(k, None)

    plat_names = {
        "lc": "LiveCam Models",
        "rip": "RipCams",
        "ripcams": "RipCams",
        "csr": "CamShowRecordings",
        "camshowrecordings": "CamShowRecordings",
        "fm": "DropMMS",
        "mmst": "MMSTown",
        "vibex": "MMSVibex Videos",
        "wplock": "WordPress Lockers",
    }
    plat_label = plat_names.get(plat, "Platform")
    display_scope = scope_name or plat_label
    status_text = f"🔍 <i>Searching {display_scope} for '<b>{html.escape(clean_query)}</b>' (Page {page})...</i>"

    chat_id = update.effective_chat.id if update.effective_chat else None
    if edit_msg:
        try:
            status_msg = await edit_msg.edit_text(status_text, parse_mode=ParseMode.HTML)
        except Exception:
            status_msg = await context.bot.send_message(chat_id=chat_id, text=status_text, parse_mode=ParseMode.HTML)
    else:
        status_msg = await context.bot.send_message(chat_id=chat_id, text=status_text, parse_mode=ParseMode.HTML)
    context.user_data["active_card_msg_id"] = status_msg.message_id

    if plat == "lc":
        try:
            results = await asyncio.to_thread(_get_target_func("search_livecam_models", search_livecam_models), clean_query, 8)
        except Exception as e:
            await status_msg.edit_text(f"❌ Search error: {html.escape(str(e))}")
            return
        await _render_model_profile_results(
            status_msg, chat_id, context,
            clean_query=clean_query, results=results, platform_label="LiveCam",
            last_query_key="last_lc_query", header_title="Select LiveCam Model:",
            empty_html=f"❌ No LiveCam models found for <b>{html.escape(clean_query)}</b>.\n\n<i>Tip: Check spelling or try a shorter name.</i>",
            empty_back_cb="cb_search", is_livecam=True,
        )
        return

    cam_cfg = {
        "rip": ("rip", "RipCams", "last_rip_query", search_ripcams_models, "search_ripcams_models", search_ripcams_videos, "search_ripcams_videos"),
        "ripcams": ("rip", "RipCams", "last_rip_query", search_ripcams_models, "search_ripcams_models", search_ripcams_videos, "search_ripcams_videos"),
        "csr": ("csr", "CamShowRecordings", "last_csr_query", search_camshowrecordings_models, "search_camshowrecordings_models", search_camshowrecordings_videos, "search_camshowrecordings_videos"),
        "camshowrecordings": ("csr", "CamShowRecordings", "last_csr_query", search_camshowrecordings_models, "search_camshowrecordings_models", search_camshowrecordings_videos, "search_camshowrecordings_videos"),
    }
    if plat in cam_cfg:
        norm_cam, cam_label, last_key, m_fn, m_name, v_fn, v_name = cam_cfg[plat]
        if get_search_mode(context=context) == "model":
            try:
                results = await asyncio.to_thread(_get_target_func(m_name, m_fn), clean_query, 8)
            except Exception as e:
                await status_msg.edit_text(f"❌ Search error: {html.escape(str(e))}")
                return
            await _render_model_profile_results(
                status_msg, chat_id, context,
                clean_query=clean_query, results=results, platform_label=cam_label,
                last_query_key=last_key, header_title=f"Select {cam_label} Model:",
                empty_html=f"<blockquote>❌ No models found on <b>{cam_label}</b> matching <code>{html.escape(clean_query)}</code>.</blockquote>",
                empty_back_cb=f"sp_choose:{norm_cam}", is_livecam=True,
            )
        else:
            try:
                results = await asyncio.to_thread(_get_target_func(v_name, v_fn), clean_query, page, 10)
            except Exception as e:
                await status_msg.edit_text(f"❌ Search error: {html.escape(str(e))}")
                return
            await _render_clean_search_page(
                status_msg, context,
                plat=norm_cam, clean_query=clean_query, scope_name=cam_label,
                results=results, page=page, page_pfx=f"sp_fp:{norm_cam}:all", back_cb=f"sp_choose:{norm_cam}",
            )
        return

    if plat == "vibex":
        try:
            results = await asyncio.to_thread(_get_target_func("search_mmsvibex", search_mmsvibex), clean_query, page=page, limit=10)
        except Exception as e:
            await status_msg.edit_text(f"❌ Search error: {html.escape(str(e))}")
            return
        await _render_clean_search_page(
            status_msg, context,
            plat="vibex", clean_query=clean_query, scope_name="MMSVibex",
            results=results, page=page, page_pfx="sp_fp:vibex:all", back_cb="sp_choose:vibex",
            empty_html=f"❌ No MMSVibex videos found for <b>{html.escape(clean_query)}</b>.",
            set_search_query=False,
        )
        return

    if plat in ("wplock", "omaal", "desijugar", "gulabi", "mmsmaza") or plat.startswith("wp_"):
        site_key = plat.replace("wp_", "") if plat != "wplock" else "desijugar"
        site_name, base_url = _WP_SEARCH_DOMAINS.get(site_key, ("Omaal63", "https://omaal63.net"))
        search_url = f"{base_url}/?s={quote_plus(clean_query)}"
        try:
            results = await asyncio.to_thread(_get_target_func("get_wp_listing_posts", get_wp_listing_posts), search_url, page, 10)
        except Exception as e:
            await status_msg.edit_text(f"❌ Search error: {html.escape(str(e))}")
            return
        await _render_clean_search_page(
            status_msg, context,
            plat=f"wp_{site_key}", clean_query=clean_query, scope_name=site_name,
            results=results, page=page, page_pfx=f"sp_wppag_search:{site_key}", back_cb=f"sp_wpsite:{site_key}",
            empty_html=f"<blockquote>❌ No posts found on <b>{site_name}</b> for <code>{html.escape(clean_query)}</code>.</blockquote>",
            store_page_pfx=True,
        )
        return

    # Sites 1-4 (LeakedZone, X-Video Tube, HornySapiens/ViralXXXPorn, ThotChicks)
    site14_cfg = {
        "lz": ("lz", "LeakedZone", "sp_choose:lz", "last_lz_query", "lz_mdl", "📹", "Select LeakedZone Model:", "models", search_leakedzone_models, "search_leakedzone_models", search_leakedzone, "search_leakedzone", ()),
        "xvid": ("xvid", "X-Video Tube", "sp_choose:xvid", "last_xvid_query", "xvid_mdl", "📹", "Select X-Video Tube Model:", "models", search_kvs_models, "search_kvs_models", search_kvs, "search_kvs", ("xvideotube",)),
        "xvideo": ("xvid", "X-Video Tube", "sp_choose:xvid", "last_xvid_query", "xvid_mdl", "📹", "Select X-Video Tube Model:", "models", search_kvs_models, "search_kvs_models", search_kvs, "search_kvs", ("xvideotube",)),
        "xvideotube": ("xvid", "X-Video Tube", "sp_choose:xvid", "last_xvid_query", "xvid_mdl", "📹", "Select X-Video Tube Model:", "models", search_kvs_models, "search_kvs_models", search_kvs, "search_kvs", ("xvideotube",)),
        "hs": ("hs", "HornySapiens", "sp_choose:hs", "last_hs_query", "hs_mdl", "📹", "Select HornySapiens Model:", "models", search_kvs_models, "search_kvs_models", search_kvs, "search_kvs", ("hornysapiens",)),
        "hornysapiens": ("hs", "HornySapiens", "sp_choose:hs", "last_hs_query", "hs_mdl", "📹", "Select HornySapiens Model:", "models", search_kvs_models, "search_kvs_models", search_kvs, "search_kvs", ("hornysapiens",)),
        "viralxxxporn": ("hs", "ViralXXXPorn", "sp_choose:hs", "last_hs_query", "hs_mdl", "📹", "Select ViralXXXPorn Model:", "models", search_kvs_models, "search_kvs_models", search_kvs, "search_kvs", ("viralxxxporn",)),
        "tc": ("tc", "ThotChicks", "sp_choose:tc", "last_tc_query", "tc_mdl", "💃", "Select ThotChicks Actor:", "actors", search_thotchicks_actors, "search_thotchicks_actors", search_thotchicks, "search_thotchicks", ()),
        "thotchicks": ("tc", "ThotChicks", "sp_choose:tc", "last_tc_query", "tc_mdl", "💃", "Select ThotChicks Actor:", "actors", search_thotchicks_actors, "search_thotchicks_actors", search_thotchicks, "search_thotchicks", ()),
    }
    if plat in site14_cfg:
        norm_plat, label, back_cb, last_key, cb_pfx, icon, hdr_title, noun, m_fn, m_name, v_fn, v_name, extra_args = site14_cfg[plat]
        if get_search_mode(context=context) == "model":
            try:
                results = await asyncio.to_thread(_get_target_func(m_name, m_fn), *extra_args, clean_query, 8)
            except Exception as e:
                await status_msg.edit_text(f"❌ Search error: {html.escape(str(e))}")
                return
            await _render_model_profile_results(
                status_msg, chat_id, context,
                clean_query=clean_query, results=results, platform_label=label,
                last_query_key=last_key, header_title=hdr_title,
                empty_html=f"<blockquote>❌ No {noun} found on <b>{label}</b> matching <code>{html.escape(clean_query)}</code>.</blockquote>",
                empty_back_cb=back_cb, callback_prefix=cb_pfx, icon=icon,
            )
        else:
            try:
                results = await asyncio.to_thread(_get_target_func(v_name, v_fn), *extra_args, clean_query, page, 10)
            except Exception as e:
                await status_msg.edit_text(f"❌ Search error: {html.escape(str(e))}")
                return
            await _render_clean_search_page(
                status_msg, context,
                plat=norm_plat, clean_query=clean_query, scope_name=label,
                results=results, page=page, page_pfx=f"sp_fp:{norm_plat}:all", back_cb=back_cb,
            )
        return

    if plat in ("desi", "mmsdesi"):
        try:
            results = await asyncio.to_thread(_get_target_func("search_mmsdesi", search_mmsdesi), clean_query, page, 10)
        except Exception as e:
            await status_msg.edit_text(f"❌ Search error: {html.escape(str(e))}")
            return
        await _render_clean_search_page(
            status_msg, context,
            plat="desi", clean_query=clean_query, scope_name="MMSDesi",
            results=results, page=page, page_pfx="sp_fp:desi:all", back_cb="sp_choose:desi",
            set_search_query=False,
        )
        return

    if plat in ("all", "global"):
        try:
            all_results = await execute_global_search(clean_query, page=page, limit_per_engine=6)
        except Exception as e:
            await status_msg.edit_text(f"❌ Global Search error: {html.escape(str(e))}")
            return
        total_pages = max(page + 1, 2) if len(all_results) >= 6 else page
        total_count = (page - 1) * 10 + len(all_results) + (10 if len(all_results) >= 6 else 0)
        paged_results = all_results[:10]
        await _render_clean_search_page(
            status_msg, context,
            plat="all", clean_query=clean_query, scope_name="All Sites (Global Search)",
            results=paged_results, page=page, page_pfx="sp_fp:all:all", back_cb="cb_search",
            empty_html=f"<blockquote>❌ No matching items found across all platforms for <code>{html.escape(clean_query)}</code>.</blockquote>",
            total_count=total_count, total_pages=total_pages, store_page_pfx=True,
            extra_state={"all_items": all_results},
        )
        return

    # Forum search (DropMMS or MMSTown)
    base_search_url = "https://mmstown.com" if plat == "mmst" else BASE_URL
    try:
        search_res = await asyncio.to_thread(
            search_forum_advanced, clean_query, page, 10, "titles", "newest", base_search_url, forum_id,
        )
        results = search_res.get("topics", [])
        total_count = search_res.get("total_count", len(results))
        total_pages = search_res.get("total_pages", 1)
    except Exception as e:
        await status_msg.edit_text(f"❌ Search error: {html.escape(str(e))}")
        return

    fid_str = str(forum_id) if forum_id else "all"
    back_cb = back_callback or (f"sp_choose:{plat}" if not forum_id else f"sp_cat:{context.user_data.get('last_short_id', '')}")
    empty_markup = InlineKeyboardMarkup([
        [InlineKeyboardButton(f"🔄 Search {display_scope} Again", callback_data=back_cb)],
        [InlineKeyboardButton("🔙 Back to Search", callback_data="cb_search")],
        [InlineKeyboardButton("❌ Cancel", callback_data="sp_cancel")],
    ])
    await _render_clean_search_page(
        status_msg, context,
        plat=plat, clean_query=clean_query, scope_name=display_scope,
        results=results, page=page, page_pfx=f"sp_fp:{plat}:{fid_str}", back_cb=back_cb,
        empty_html=(
            f"❌ No topics found on {html.escape(display_scope)} for <b>{html.escape(clean_query)}</b>.\n\n"
            "<i>Tip: Check spelling or try a broader keyword.</i>"
        ),
        empty_markup=empty_markup, total_count=total_count, total_pages=total_pages,
        forum_id=forum_id, set_search_query=False,
    )
