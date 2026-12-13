# handlers/watchlist.py
"""
Interactive Model Watchlist & Forum Category Selector (/watch, /watchlist).
Lets the bot owner follow specific model/creator profiles on high-volume platforms
and select specific DropMMS / MMSTown forum categories for RSS-style Topic polling.
"""

import html
import logging
import asyncio

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

import db
from config import OWNER_ID, FORUM_GROUP_ID
from handlers.rss_poller import (
    detect_feed_source_from_url,
    sync_state_to_pinned,
)
from engines.invision import (
    CURATED_DROP_FORUMS,
    CURATED_MMSTOWN_FORUMS,
    get_dropmms_forums,
    get_mmstown_forums,
)
from engines.livecam import search_livecam_models
from engines.ripcams import search_ripcams_models
from engines.leakedzone import search_leakedzone_models
from engines.kvs import search_kvs_models
from engines.thotchicks import search_thotchicks_actors

logger = logging.getLogger(__name__)

WATCH_SITES = {
    "livecamrips": ("📹 LiveCamRips", "model"),
    "ripcams": ("🎥 RipCams", "model"),
    "leakedzone": ("🔥 LeakedZone", "model"),
    "xvideo": ("🔞 X-Video Tube", "model"),
    "hornysapiens": ("🔥 HornySapiens", "model"),
    "thotchicks": ("🎀 ThotChicks", "model"),
    "dropmms": ("⚡ DropMMS Forums", "forum"),
    "mmstown": ("💬 MMSTown Forums", "forum"),
}


def _is_owner(update: Update) -> bool:
    """Restrict watchlist mutations to OWNER_ID when configured."""
    owner_str = str(OWNER_ID).strip() if OWNER_ID is not None else ""
    if not owner_str:
        return True
    user = update.effective_user
    uid = str(user.id) if user else ""
    return uid == owner_str


async def _sync_pinned_best_effort(bot):
    """Best-effort backup of updated watchlist into the Forum Group pinned state."""
    if not FORUM_GROUP_ID or not bot:
        return
    try:
        await sync_state_to_pinned(bot, FORUM_GROUP_ID)
    except Exception as e:
        logger.debug(f"Watchlist pinned sync skipped: {e}")


def _get_target_func(name: str, fallback):
    """Retrieve function from bot module if patched in tests, else fallback."""
    import sys
    bot_mod = sys.modules.get("bot")
    if bot_mod and hasattr(bot_mod, name):
        return getattr(bot_mod, name)
    return fallback


def _clear_transient(context: ContextTypes.DEFAULT_TYPE):
    """Safely clear transient conversation prompts without circular imports."""
    from handlers.callbacks.base import clear_transient_states
    clear_transient_states(context)


def build_watch_hub_markup() -> InlineKeyboardMarkup:
    """Build two-column interactive menu for model & forum watchlist setup."""
    buttons = [
        [
            InlineKeyboardButton("📹 LiveCamRips", callback_data="wt_site:livecamrips"),
            InlineKeyboardButton("🎥 RipCams", callback_data="wt_site:ripcams"),
        ],
        [
            InlineKeyboardButton("🔥 LeakedZone", callback_data="wt_site:leakedzone"),
            InlineKeyboardButton("🔞 X-Video Tube", callback_data="wt_site:xvideo"),
        ],
        [
            InlineKeyboardButton("🔥 HornySapiens", callback_data="wt_site:hornysapiens"),
            InlineKeyboardButton("🎀 ThotChicks", callback_data="wt_site:thotchicks"),
        ],
        [
            InlineKeyboardButton("⚡ DropMMS Forums", callback_data="wt_site:dropmms"),
            InlineKeyboardButton("💬 MMSTown Forums", callback_data="wt_site:mmstown"),
        ],
        [
            InlineKeyboardButton("📋 Active Watchlist", callback_data="wt_list"),
            InlineKeyboardButton("❌ Close", callback_data="sp_cancel"),
        ],
    ]
    return InlineKeyboardMarkup(buttons)


def _search_models_for_site(site_key: str, query: str) -> list[dict]:
    """Dispatch synchronous model/creator search for the selected high-volume platform."""
    if site_key == "livecamrips":
        return _get_target_func("search_livecam_models", search_livecam_models)(query, limit=10)
    if site_key == "ripcams":
        return _get_target_func("search_ripcams_models", search_ripcams_models)(query, limit=10)
    if site_key == "leakedzone":
        return _get_target_func("search_leakedzone_models", search_leakedzone_models)(query, limit=10)
    if site_key in ("xvideo", "hornysapiens"):
        return _get_target_func("search_kvs_models", search_kvs_models)(site_key, query, limit=10)
    if site_key == "thotchicks":
        return _get_target_func("search_thotchicks_actors", search_thotchicks_actors)(query, limit=10)
    return []


async def _render_forum_toggle_menu(query, site_key: str):
    """Display curated/live forum categories with ON/OFF checkboxes for DropMMS or MMSTown."""
    label = WATCH_SITES.get(site_key, (site_key, "forum"))[0]
    try:
        if site_key == "dropmms":
            forums = await asyncio.to_thread(_get_target_func("get_dropmms_forums", get_dropmms_forums))
        else:
            forums = await asyncio.to_thread(_get_target_func("get_mmstown_forums", get_mmstown_forums))
    except Exception:
        curated = CURATED_DROP_FORUMS if site_key == "dropmms" else CURATED_MMSTOWN_FORUMS
        forums = list(curated.values())

    active_urls = {row["source_url"].rstrip("/") for row in db.get_feed_sources(site_key)}
    buttons = []
    for f_item in forums[:16]:
        f_url = f_item["url"]
        is_on = f_url.rstrip("/") in active_urls
        icon = "✅" if is_on else "➕"
        sid = db.get_or_create_short_id(f_url)
        buttons.append([
            InlineKeyboardButton(
                f"{icon} {f_item['title'][:36]}",
                callback_data=f"wt_toggle:{site_key}:{sid}",
            )
        ])

    buttons.append([
        InlineKeyboardButton("📋 Watchlist", callback_data="wt_list"),
        InlineKeyboardButton("🔙 Back", callback_data="wt_hub"),
    ])

    text = (
        f"<blockquote>{label}\n\n"
        f"Selected forums: <b>{len(active_urls)}</b>\n"
        "<i>Tap any category below to toggle auto-feed ON/OFF:</i></blockquote>"
    )
    await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(buttons))


async def _render_watchlist(target, is_query: bool = False):
    """Render all watched models and selected forums with 1-tap Remove buttons."""
    rows = db.get_feed_sources()
    if not rows:
        text = (
            "📋 <b>RSS Watchlist is Empty</b>\n\n"
            "• High-volume sites (<code>LiveCamRips, RipCams, LeakedZone, X-Video, HornySapiens, ThotChicks</code>) "
            "sirf tab poll hoti hain jab aap kam se kam 1 model add karein.\n"
            "• <code>DropMMS</code> &amp; <code>MMSTown</code> me bhi specific forum categories select kar sakte hain.\n\n"
            "Use <code>/watch</code> to add models or select forums."
        )
        markup = InlineKeyboardMarkup([[
            InlineKeyboardButton("➕ Add Model / Forum", callback_data="wt_hub"),
            InlineKeyboardButton("❌ Close", callback_data="sp_cancel"),
        ]])
        if is_query:
            await target.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=markup)
        else:
            await target.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=markup)
        return

    lines = [f"📋 <b>Active Watchlist ({len(rows)} sources):</b>\n"]
    buttons = []
    for idx, row in enumerate(rows[:20], start=1):
        sk = row["site_key"]
        site_label = WATCH_SITES.get(sk, (sk.upper(), ""))[0]
        lbl = html.escape(row["label"])
        lines.append(f"{idx}. {site_label} — <b>{lbl}</b>")
        buttons.append([
            InlineKeyboardButton(f"🗑️ {row['label'][:24]} ({sk})", callback_data=f"wt_del:{row['id']}")
        ])

    buttons.append([
        InlineKeyboardButton("➕ Add More", callback_data="wt_hub"),
        InlineKeyboardButton("❌ Close", callback_data="sp_cancel"),
    ])
    text = "\n".join(lines)
    markup = InlineKeyboardMarkup(buttons)
    if is_query:
        await target.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=markup)
    else:
        await target.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=markup)


async def _send_model_search_candidates(
    bot,
    chat_id: int,
    site_key: str,
    query_text: str,
    context: ContextTypes.DEFAULT_TYPE,
    edit_message=None,
):
    """Search models on site_key and render 1-tap follow buttons."""
    site_label = WATCH_SITES.get(site_key, (site_key, "model"))[0]
    models = await asyncio.to_thread(_search_models_for_site, site_key, query_text)
    if not models:
        err_text = (
            f"<blockquote>❌ No models found matching <b>{html.escape(query_text)}</b> on {site_label}.\n\n"
            "Tip: Direct profile URL paste karein ya exact model username try karein.</blockquote>"
        )
        markup = InlineKeyboardMarkup([[
            InlineKeyboardButton("🔄 Try Again", callback_data=f"wt_site:{site_key}"),
            InlineKeyboardButton("🔙 Watch Hub", callback_data="wt_hub"),
        ]])
        if edit_message:
            await edit_message.edit_text(err_text, parse_mode=ParseMode.HTML, reply_markup=markup)
        else:
            await bot.send_message(chat_id=chat_id, text=err_text, parse_mode=ParseMode.HTML, reply_markup=markup)
        return

    buttons = []
    for m in models[:10]:
        m_url = m.get("url")
        if not m_url:
            continue
        m_name = m.get("name") or query_text
        sid = db.get_or_create_short_id(m_url)
        context.user_data[f"watch_cand_{sid}"] = {"name": m_name, "url": m_url}
        buttons.append([InlineKeyboardButton(f"⭐ Follow: {m_name[:35]}", callback_data=f"wt_add:{site_key}:{sid}")])

    buttons.append([
        InlineKeyboardButton("🔙 Watch Hub", callback_data="wt_hub"),
        InlineKeyboardButton("❌ Close", callback_data="sp_cancel"),
    ])
    res_text = (
        f"<blockquote>{site_label} — Models matching <b>{html.escape(query_text)}</b>:\n"
        "<i>Tap a model below to add to 60-min auto-feed:</i></blockquote>"
    )
    if edit_message:
        await edit_message.edit_text(res_text, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(buttons))
    else:
        await bot.send_message(chat_id=chat_id, text=res_text, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(buttons))


async def handle_watch_text_input(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    flow: dict,
    text: str,
) -> bool:
    """Process model name or direct URL entered in response to a /watch prompt."""
    if not _is_owner(update):
        await update.effective_message.reply_text("⛔ This feature is restricted to the bot owner.")
        return True

    chat_id = flow["chat_id"]
    site_key = flow["site_key"]
    site_label = WATCH_SITES.get(site_key, (site_key, "model"))[0]

    # Direct URL pasted
    if text.startswith("http://") or text.startswith("https://"):
        parsed = detect_feed_source_from_url(text)
        if parsed:
            det_site, stype, label = parsed
            db.add_feed_source(det_site, text.strip(), label=label, source_type=stype)
            await _sync_pinned_best_effort(context.bot)
            markup = InlineKeyboardMarkup([[
                InlineKeyboardButton("📋 Watchlist", callback_data="wt_list"),
                InlineKeyboardButton("➕ Add More", callback_data="wt_hub"),
            ]])
            await context.bot.send_message(
                chat_id=chat_id,
                text=f"✅ Added <b>{html.escape(label)}</b> ({det_site}) to RSS Watchlist!",
                parse_mode=ParseMode.HTML,
                reply_markup=markup,
            )
            return True

    status_msg = await context.bot.send_message(
        chat_id=chat_id,
        text=f"⏳ <i>Searching models matching '{html.escape(text)}' on {site_label}...</i>",
        parse_mode=ParseMode.HTML,
    )
    await _send_model_search_candidates(context.bot, chat_id, site_key, text, context, edit_message=status_msg)
    return True


async def watch_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /watch [url | <site> <model_name>] command."""
    if not _is_owner(update):
        await update.effective_message.reply_text("⛔ This command is restricted to the bot owner.")
        return

    msg = update.effective_message
    args = context.args or []

    # 1. No args -> Show interactive hub
    if not args:
        text = (
            "⭐ <b>Model &amp; Forum Watchlist Setup</b>\n\n"
            "• <b>Model Sites:</b> Choose a platform &amp; search model name (or paste URL)\n"
            "• <b>Forums:</b> Toggle specific DropMMS / MMSTown categories\n\n"
            "<i>Quick usage:</i>\n"
            "<code>/watch https://livecamrips.to/model/36773/GoddessAnna</code>\n"
            "<code>/watch ripcams virgin_pika</code>"
        )
        await msg.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=build_watch_hub_markup())
        return

    # 2. Direct URL passed: /watch <url>
    first = args[0].strip()
    if first.startswith("http://") or first.startswith("https://"):
        parsed = detect_feed_source_from_url(first)
        if not parsed:
            await msg.reply_text("❌ Could not recognize a supported model/forum site from that URL.")
            return
        site_key, stype, label = parsed
        db.add_feed_source(site_key, first, label=label, source_type=stype)
        await _sync_pinned_best_effort(context.bot)
        await msg.reply_text(
            f"✅ <b>Added to Watchlist:</b> {html.escape(label)} (<code>{site_key}</code>)\n"
            "<i>New uploads will automatically appear in its Forum Topic.</i>",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("📋 View Watchlist", callback_data="wt_list"),
                InlineKeyboardButton("➕ Add More", callback_data="wt_hub"),
            ]]),
        )
        return

    # 3. Site + Model query: /watch <site_key> <query>
    site_key = first.lower()
    if site_key in WATCH_SITES and len(args) >= 2:
        if WATCH_SITES[site_key][1] == "forum":
            await msg.reply_text(
                f"ℹ️ Use <code>/watch</code> and tap <b>{WATCH_SITES[site_key][0]}</b> to toggle forums, "
                "or paste a direct forum URL with <code>/watch &lt;url&gt;</code>.",
                parse_mode=ParseMode.HTML,
            )
            return
        query_text = " ".join(args[1:]).strip()
        status_msg = await msg.reply_text(
            f"⏳ <i>Searching models matching '{html.escape(query_text)}' on {WATCH_SITES[site_key][0]}...</i>",
            parse_mode=ParseMode.HTML,
        )
        await _send_model_search_candidates(
            context.bot,
            msg.chat_id,
            site_key,
            query_text,
            context,
            edit_message=status_msg,
        )
        return

    await msg.reply_text(
        "ℹ️ <b>Usage:</b>\n"
        "• <code>/watch</code> — Open interactive menu\n"
        "• <code>/watch &lt;model_or_forum_url&gt;</code> — Follow URL directly\n"
        "• <code>/watch &lt;site&gt; &lt;model_name&gt;</code> — Search &amp; follow model\n\n"
        "<i>Sites:</i> <code>livecamrips, ripcams, leakedzone, xvideo, hornysapiens, thotchicks</code>",
        parse_mode=ParseMode.HTML,
    )


async def watchlist_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /watchlist command to inspect and manage active watched models & forums."""
    if not _is_owner(update):
        await update.effective_message.reply_text("⛔ This command is restricted to the bot owner.")
        return
    await _render_watchlist(update.effective_message, is_query=False)


async def handle_watchlist_callback(data: str, update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Route wt_* inline callbacks for /watch and /watchlist menus."""
    if not data.startswith("wt_"):
        return False

    query = update.callback_query
    if not _is_owner(update):
        await query.answer("⛔ Restricted to bot owner.", show_alert=True)
        return True

    if data == "wt_hub":
        _clear_transient(context)
        await query.edit_message_text(
            "⭐ <b>Model &amp; Forum Watchlist Setup</b>\n\nSelect a platform below:",
            parse_mode=ParseMode.HTML,
            reply_markup=build_watch_hub_markup(),
        )
        return True

    if data == "wt_list":
        _clear_transient(context)
        await _render_watchlist(query, is_query=True)
        return True

    if data.startswith("wt_site:"):
        site_key = data.split(":", 1)[1]
        if site_key not in WATCH_SITES:
            return True
        site_label, mode = WATCH_SITES[site_key]
        _clear_transient(context)
        if mode == "forum":
            await _render_forum_toggle_menu(query, site_key)
            return True

        context.user_data["awaiting_watch_flow"] = {
            "site_key": site_key,
            "chat_id": query.message.chat_id,
            "message_id": query.message.message_id,
        }
        markup = InlineKeyboardMarkup([[
            InlineKeyboardButton("🔙 Back", callback_data="wt_hub"),
            InlineKeyboardButton("❌ Cancel", callback_data="sp_cancel"),
        ]])
        await query.edit_message_text(
            f"<blockquote>{site_label}\n\n"
            "✍️ Send the <b>Model Name</b> to search (or paste the <b>Model Profile URL</b> directly):</blockquote>",
            parse_mode=ParseMode.HTML,
            reply_markup=markup,
        )
        return True

    if data.startswith("wt_toggle:"):
        _, site_key, sid_str = data.split(":", 2)
        forum_url = db.get_url_from_short_id(int(sid_str)) if sid_str.isdigit() else None
        if not forum_url:
            await query.answer("⚠️ Category link expired.", show_alert=True)
            return True

        active_urls = {row["source_url"] for row in db.get_feed_sources(site_key)}
        if forum_url in active_urls:
            db.remove_feed_source(forum_url)
            await query.answer("Removed forum from watchlist")
        else:
            parsed = detect_feed_source_from_url(forum_url)
            label = parsed[2] if parsed else forum_url.rstrip("/").split("/")[-1]
            db.add_feed_source(site_key, forum_url, label=label, source_type="forum")
            await query.answer("Added forum to watchlist")
        await _sync_pinned_best_effort(context.bot)
        await _render_forum_toggle_menu(query, site_key)
        return True

    if data.startswith("wt_add:"):
        _, site_key, sid_str = data.split(":", 2)
        sid = int(sid_str) if sid_str.isdigit() else 0
        cand = context.user_data.get(f"watch_cand_{sid}") if sid else None
        model_url = (cand or {}).get("url") or (db.get_url_from_short_id(sid) if sid else None)
        if not model_url:
            await query.edit_message_text("⚠️ Model link expired. Please run /watch again.")
            return True

        parsed = detect_feed_source_from_url(model_url)
        actual_site = parsed[0] if parsed else site_key
        label = (cand or {}).get("name") or (parsed[2] if parsed else model_url.rstrip("/").split("/")[-1])

        db.add_feed_source(actual_site, model_url, label=label, source_type="model")
        await _sync_pinned_best_effort(context.bot)
        site_label = WATCH_SITES.get(actual_site, (actual_site, "model"))[0]
        await query.edit_message_text(
            f"✅ <b>Model Added!</b>\n\n"
            f"📌 <b>Model:</b> {html.escape(label)}\n"
            f"🌐 <b>Site:</b> {site_label}\n\n"
            "<i>New videos will auto-post every polling cycle into its Forum Topic.</i>",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("📋 Watchlist", callback_data="wt_list"),
                InlineKeyboardButton("➕ Add More", callback_data="wt_hub"),
            ]]),
        )
        return True

    if data.startswith("wt_del:"):
        src_id = data.split(":", 1)[1]
        if db.remove_feed_source(src_id):
            await query.answer("Removed from watchlist")
            await _sync_pinned_best_effort(context.bot)
        await _render_watchlist(query, is_query=True)
        return True

    return False
