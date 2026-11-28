# handlers/callbacks/lz.py
"""
Callback handler module for LeakedZone directory navigation and sorting (lz_*).
"""

import html
import asyncio

from telegram.ext import ContextTypes

from keyboards import build_leakedzone_hub_keyboard
from scraper import get_leakedzone_model_videos
from handlers.callbacks.base import (
    get_db,
    get_target_func,
    prompt_keyword_search,
    render_model_hub,
    render_directory_videos_page,
)


async def handle_lz_callback(data: str, update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Handle lz_search, lz_mdl, lz_sort, and lz_pg callbacks. Return True if handled."""
    query = update.callback_query

    if data.startswith("lz_search"):
        model_slug = data.split(":")[1] if ":" in data else ""
        scope_name = f"LeakedZone ({model_slug.title()})" if model_slug else "LeakedZone"
        await prompt_keyword_search(
            query,
            context,
            plat="lz",
            scope_name=scope_name,
            back_callback="sp_choose:lz",
            prompt_html=(
                f"<blockquote>🔍 <b>Search {html.escape(scope_name)}</b>\n\n"
                "✏️ <i>Please send the keyword or title to search (e.g. <code>jasmine</code>):</i></blockquote>"
            ),
            save_active_card=False,
        )
        return True

    if data.startswith("lz_mdl:"):
        target = data.split(":", 1)[1]
        await render_model_hub(
            query,
            context,
            target=target,
            platform_label="LeakedZone",
            icon="📹",
            build_keyboard_fn=lambda slug, back_callback: build_leakedzone_hub_keyboard(model_slug=slug, back_callback=back_callback),
            strip_tokens=("video", "videos"),
            back_query_key="last_lz_query",
            default_back="lz",
            extra_line="🔗 <code>https://leakedzone.com/{slug}</code>",
        )
        return True

    if data.startswith("lz_sort:") or data.startswith("lz_pg:"):
        parts = data.split(":")
        model_slug = parts[1] if len(parts) > 1 and parts[1] else "jasminesherni"
        sort_val = parts[2] if len(parts) > 2 else "newest"
        page = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 1
        target = model_slug
        if target.isdigit():
            real_url = get_db().get_url_from_short_id(int(target))
            if real_url:
                parts_u = [p for p in real_url.strip("/").split("/") if p and p not in ("video", "videos")]
                target = parts_u[-1] if parts_u else target
        try:
            results = await asyncio.to_thread(
                get_target_func("get_leakedzone_model_videos", get_leakedzone_model_videos),
                target,
                sort_val,
                page,
                10,
            )
        except Exception as e:
            await query.edit_message_text(f"❌ Error fetching videos: {html.escape(str(e))}")
            return True

        back_cb = f"lz_mdl:{model_slug}" if model_slug else "sp_choose:lz"
        display_name = target.replace("-", " ").replace("_", " ").title()
        await render_directory_videos_page(
            query,
            context,
            plat="lz",
            scope_name="LeakedZone",
            query_label=f"{display_name} ({sort_val.title()})",
            store_query=target,
            page=page,
            results=results,
            page_callback_prefix=f"lz_pg:{model_slug}:{sort_val}",
            back_callback=back_cb,
        )
        return True

    return False
