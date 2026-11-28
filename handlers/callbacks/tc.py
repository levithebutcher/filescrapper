# handlers/callbacks/tc.py
"""
Callback handler module for ThotChicks actor directory and sorting (tc_*).
"""

import html
import asyncio

from telegram.ext import ContextTypes

from keyboards import build_thotchicks_hub_keyboard
from scraper import get_thotchicks_listing_items
from handlers.callbacks.base import (
    get_db,
    get_target_func,
    prompt_keyword_search,
    render_model_hub,
    render_directory_videos_page,
)


async def handle_tc_callback(data: str, update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Handle tc_search, tc_mdl, tc_sort, and tc_pg callbacks. Return True if handled."""
    query = update.callback_query

    if data.startswith("tc_search"):
        actor_slug = data.split(":")[1] if ":" in data else ""
        scope_name = f"ThotChicks ({actor_slug.title()})" if actor_slug else "ThotChicks"
        await prompt_keyword_search(
            query,
            context,
            plat="tc",
            scope_name=scope_name,
            back_callback="sp_choose:tc",
            prompt_html=(
                f"<blockquote>🔍 <b>Search {html.escape(scope_name)}</b>\n\n"
                "✏️ <i>Please send the keyword or actor name to search:</i></blockquote>"
            ),
            save_active_card=False,
        )
        return True

    if data.startswith("tc_mdl:"):
        target = data.split(":", 1)[1]
        await render_model_hub(
            query,
            context,
            target=target,
            platform_label="ThotChicks",
            icon="💃",
            build_keyboard_fn=lambda slug, back_callback: build_thotchicks_hub_keyboard(actor_slug=slug, back_callback=back_callback),
            strip_tokens=("videos", "video", "actor", "actors"),
            back_query_key="last_tc_query",
            default_back="tc",
        )
        return True

    if data.startswith("tc_sort:") or data.startswith("tc_pg:"):
        parts = data.split(":")
        slug = parts[1] if len(parts) > 1 and parts[1] else "jasmine-sherni"
        sort_val = parts[2] if len(parts) > 2 else "newest"
        page = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 1
        target_url = get_db().get_url_from_short_id(int(slug)) if slug.isdigit() else None
        if not target_url:
            target_url = f"https://thotchicks.com/actor/{slug}/"

        try:
            results = await asyncio.to_thread(
                get_target_func("get_thotchicks_listing_items", get_thotchicks_listing_items),
                target_url,
                sort_val,
                page,
                10,
            )
        except Exception as e:
            await query.edit_message_text(f"❌ Error fetching videos: {html.escape(str(e))}")
            return True

        parts_u = [p for p in target_url.strip("/").split("/") if p and p not in ("videos", "video", "tags", "models", "actor", "actors")]
        display_name = parts_u[-1].replace("-", " ").replace("_", " ").title() if parts_u else slug
        await render_directory_videos_page(
            query,
            context,
            plat="tc",
            scope_name="ThotChicks",
            query_label=f"{display_name} ({sort_val.title()})",
            store_query=slug,
            page=page,
            results=results,
            page_callback_prefix=f"tc_pg:{slug}:{sort_val}",
            back_callback=f"tc_mdl:{slug}" if slug else "sp_choose:tc",
        )
        return True

    return False
