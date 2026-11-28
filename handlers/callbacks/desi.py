# handlers/callbacks/desi.py
"""
Callback handler module for MMSDesi category navigation and search (desi_*).
"""

import html
import asyncio

from telegram.ext import ContextTypes

from scraper import get_mmsdesi_category_videos
from handlers.callbacks.base import (
    get_target_func,
    prompt_keyword_search,
    render_directory_videos_page,
)

DESI_CAT_NAMES = {
    "trending": "Trending",
    "desi-new": "Desi New",
    "desi-old": "Desi Old",
    "tango-strip": "Tango Strip",
}


async def handle_desi_callback(data: str, update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Handle desi_search, desi_cat, and desi_pg callbacks. Return True if handled."""
    query = update.callback_query

    if data == "desi_search":
        await prompt_keyword_search(
            query,
            context,
            plat="desi",
            scope_name="MMSDesi",
            back_callback="sp_choose:desi",
            prompt_html=(
                "<blockquote>🔍 <b>Search MMSDesi</b>\n\n"
                "✏️ <i>Please send the keyword or title to search (e.g. <code>college</code>):</i></blockquote>"
            ),
            save_active_card=False,
        )
        return True

    if data.startswith("desi_cat:") or data.startswith("desi_pg:"):
        parts = data.split(":")
        cat_key = parts[1]
        page = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 1
        cat_name = DESI_CAT_NAMES.get(cat_key, "Desi New")
        try:
            results = await asyncio.to_thread(
                get_target_func("get_mmsdesi_category_videos", get_mmsdesi_category_videos),
                cat_key,
                page,
                10,
            )
        except Exception as e:
            await query.edit_message_text(f"❌ Error fetching videos: {html.escape(str(e))}")
            return True

        await render_directory_videos_page(
            query,
            context,
            plat="desi",
            scope_name="MMSDesi",
            query_label=f"Category: {cat_name}",
            store_query=cat_name,
            page=page,
            results=results,
            page_callback_prefix=f"desi_pg:{cat_key}",
            back_callback="sp_choose:desi",
            empty_text="<blockquote>❌ No more videos found in this category.</blockquote>",
        )
        return True

    return False
