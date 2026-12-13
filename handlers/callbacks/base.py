# handlers/callbacks/base.py
"""
Shared helpers, constants, and reusable UI card/search renderers for callback routers.
"""

import html
import asyncio
import sys

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

import db as _default_db
from keyboards import build_search_results_clean_keyboard
from ui import format_clean_search_results_page

WP_SITE_INFO = {
    "omaal": ("Omaal63", "https://omaal63.net/"),
    "desijugar": ("DesiJugar", "https://desijugar.me/"),
    "gulabi": ("GulabiHub", "https://gulabihub.com/"),
    "mmsmaza": ("MMSMaza", "https://mmsmaza.im/"),
}
WP_SITE_NAMES = {k: v[0] for k, v in WP_SITE_INFO.items()}

TRANSIENT_RANGE_KEYS = (
    "awaiting_model_range",
    "awaiting_category_range",
    "awaiting_vibex_range",
    "awaiting_wp_range",
)


def get_db():
    """Return active db module (honors monkeypatches on handlers.callbacks.db)."""
    pkg = sys.modules.get("handlers.callbacks")
    return getattr(pkg, "db", _default_db) if pkg else _default_db


def get_target_func(name: str, fallback):
    """Retrieve function from bot module if patched in tests, else fallback."""
    bot_mod = sys.modules.get("bot")
    if bot_mod and hasattr(bot_mod, name):
        return getattr(bot_mod, name)
    return fallback


def clear_transient_states(context: ContextTypes.DEFAULT_TYPE, include_search_results: bool = True):
    """Clear active prompt/selection states to prevent cross-flow input collisions."""
    if not context or not hasattr(context, "user_data") or not isinstance(context.user_data, dict):
        return
    for key in TRANSIENT_RANGE_KEYS:
        context.user_data.pop(key, None)
    context.user_data.pop("awaiting_search", None)
    context.user_data.pop("awaiting_search_flow", None)
    context.user_data.pop("awaiting_watch_flow", None)
    if include_search_results:
        context.user_data.pop("active_search_results", None)


async def prompt_keyword_search(
    query,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    plat: str,
    scope_name: str,
    prompt_html: str,
    back_callback: str,
    back_label: str = "🔙 Back",
    forum_id=None,
    short_id=None,
    site_key: str | None = None,
    save_active_card: bool = True,
):
    """Store awaiting_search_flow state and render a standardized search keyword prompt."""
    clear_transient_states(context)
    flow_state = {
        "plat": plat,
        "scope_name": scope_name,
        "back_callback": back_callback,
        "chat_id": query.message.chat_id,
        "message_id": query.message.message_id,
    }
    if forum_id is not None:
        flow_state["forum_id"] = forum_id
    if short_id is not None:
        flow_state["short_id"] = short_id
    if site_key is not None:
        flow_state["site_key"] = site_key

    context.user_data["awaiting_search_flow"] = flow_state
    if save_active_card:
        context.user_data["active_card_msg_id"] = query.message.message_id

    markup = InlineKeyboardMarkup([[
        InlineKeyboardButton(back_label, callback_data=back_callback),
        InlineKeyboardButton("❌ Cancel", callback_data="sp_cancel"),
    ]])
    await query.edit_message_text(prompt_html, parse_mode=ParseMode.HTML, reply_markup=markup)


async def render_model_hub(
    query,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    target: str,
    platform_label: str,
    icon: str,
    build_keyboard_fn,
    strip_tokens: tuple[str, ...],
    back_query_key: str,
    default_back: str,
    extra_line: str = "",
):
    """Render a creator hub card with standardized slug resolution and sorting keyboard."""
    clear_transient_states(context)
    url = get_db().get_url_from_short_id(int(target)) if target.isdigit() else target
    slug = target
    if url and (url.startswith("http://") or url.startswith("https://")):
        parts_u = [p for p in url.strip("/").split("/") if p and p not in strip_tokens]
        if parts_u:
            slug = parts_u[-1]
    display_name = slug.replace("-", " ").replace("_", " ").title()
    back_cb = f"sp_back_{default_back}" if context.user_data.get(back_query_key) else "cb_search"
    markup = build_keyboard_fn(target, back_callback=back_cb)
    extra_block = f"{extra_line.format(slug=html.escape(slug))}\n" if extra_line else ""
    card_text = (
        "<blockquote>"
        f"{icon} <b>{html.escape(display_name)}</b>\n"
        f"🌐 <b>Platform:</b> {platform_label}\n"
        f"{extra_block}\n"
        "Select sorting order to view videos:"
        "</blockquote>"
    )
    await query.edit_message_text(card_text, parse_mode=ParseMode.HTML, reply_markup=markup)


async def render_directory_videos_page(
    query,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    plat: str,
    scope_name: str,
    query_label: str,
    store_query: str,
    page: int,
    results: list[dict],
    page_callback_prefix: str,
    back_callback: str,
    empty_text: str = "<blockquote>❌ No more videos found.</blockquote>",
):
    """Render clean paginated directory listing results and register active selection state."""
    clear_transient_states(context, include_search_results=False)
    if not results:
        markup = InlineKeyboardMarkup([[
            InlineKeyboardButton("🔙 Back", callback_data=back_callback),
            InlineKeyboardButton("❌ Cancel", callback_data="sp_cancel"),
        ]])
        await query.edit_message_text(empty_text, parse_mode=ParseMode.HTML, reply_markup=markup)
        return

    total_pages = max(page + 1, 2) if len(results) >= 10 else page
    total_count = (page - 1) * 10 + len(results) + (10 if len(results) >= 10 else 0)
    card_text = format_clean_search_results_page(
        query=query_label,
        scope_name=scope_name,
        page=page,
        total_pages=total_pages,
        total_count=total_count,
        items=results,
        delivered_indices=set(),
    )
    markup = build_search_results_clean_keyboard(
        page=page,
        total_pages=total_pages,
        page_callback_prefix=page_callback_prefix,
        back_callback=back_callback,
    )
    context.user_data["active_search_results"] = {
        "plat": plat,
        "query": store_query,
        "scope_name": scope_name,
        "forum_id": None,
        "page": page,
        "total_pages": total_pages,
        "total_count": total_count,
        "items": results,
        "delivered_indices": set(),
        "chat_id": query.message.chat_id,
        "message_id": query.message.message_id,
        "back_callback": back_callback,
        "page_callback_prefix": page_callback_prefix,
    }
    await query.edit_message_text(card_text, parse_mode=ParseMode.HTML, reply_markup=markup)


async def render_forum_categories_hub(
    query,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    plat: str,
    platform_label: str,
    fetch_fn_name: str,
    fetch_fallback,
):
    """Render two-column forum categories hub for Invision community platforms."""
    clear_transient_states(context)
    try:
        await query.edit_message_text(
            f"<blockquote>💬 <b>{platform_label} Forums</b>\n⏳ <i>Fetching forum categories...</i></blockquote>",
            parse_mode=ParseMode.HTML,
        )
    except Exception:
        pass

    forums = await asyncio.to_thread(get_target_func(fetch_fn_name, fetch_fallback))
    buttons = [[InlineKeyboardButton(f"🔍 Search All {platform_label} Topics", callback_data=f"sp_search_site:{plat}")]]
    d = get_db()
    for i in range(0, len(forums), 2):
        row = []
        for f_item in forums[i : i + 2]:
            sid = d.get_or_create_short_id(f_item["url"])
            context.user_data[f"cat_info_{sid}"] = {"title": f_item["title"], "url": f_item["url"]}
            row.append(InlineKeyboardButton(f"📁 {f_item['title']}", callback_data=f"sp_cat:{sid}"))
        buttons.append(row)

    buttons.append([
        InlineKeyboardButton("🔙 Back", callback_data="cb_search"),
        InlineKeyboardButton("❌ Cancel", callback_data="sp_cancel"),
    ])
    card_text = (
        "<blockquote>"
        f"💬 <b>{platform_label} Forums</b>\n"
        "Select a forum category to browse or scrape:"
        "</blockquote>"
    )
    await query.edit_message_text(card_text, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(buttons))
