# handlers/callbacks/kvs.py
"""
Callback handler module for KVS directory platforms (xvid_* and hs_*).
"""

import html
import asyncio

from telegram.ext import ContextTypes

from keyboards import build_xvideo_hub_keyboard, build_hornysapiens_hub_keyboard
from scraper import get_kvs_listing_items
from handlers.callbacks.base import (
    get_db,
    get_target_func,
    prompt_keyword_search,
    render_model_hub,
    render_directory_videos_page,
)


def _resolve_kvs_listing_url(site_prefix: str, slug: str) -> str:
    """Resolve short ID or slug cleanly into a canonical KVS listing URL."""
    if slug.isdigit():
        cached_url = get_db().get_url_from_short_id(int(slug))
        if cached_url:
            return cached_url
    if site_prefix == "xvid":
        if "/tags/" in slug or "/models/" in slug:
            return f"https://x-video.tube{slug}" if slug.startswith("/") else f"https://x-video.tube/{slug}"
        if "-onlyfans" in slug or "leaked" in slug:
            return f"https://x-video.tube/tags/{slug}/videos/"
        return f"https://x-video.tube/tags/{slug}-onlyfans-leaked/videos/"
    return f"https://hornysapiens.com/models/{slug}/"


async def handle_kvs_callback(data: str, update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Handle xvid_* and hs_* callbacks cleanly. Return True if handled."""
    query = update.callback_query

    if data.startswith("xvid_search"):
        slug = data.split(":")[1] if ":" in data else ""
        scope_name = f"X-Video ({slug})" if slug else "X-Video Tube"
        await prompt_keyword_search(
            query,
            context,
            plat="xvid",
            scope_name=scope_name,
            back_callback="sp_choose:xvid",
            prompt_html=(
                f"<blockquote>🔍 <b>Search {html.escape(scope_name)}</b>\n\n"
                "✏️ <i>Please send the keyword or tag to search:</i></blockquote>"
            ),
            save_active_card=False,
        )
        return True

    if data.startswith("hs_search"):
        model_slug = data.split(":")[1] if ":" in data else ""
        scope_name = f"HornySapiens ({model_slug.title()})" if model_slug else "HornySapiens"
        await prompt_keyword_search(
            query,
            context,
            plat="hs",
            scope_name=scope_name,
            back_callback="sp_choose:hs",
            prompt_html=(
                f"<blockquote>🔍 <b>Search {html.escape(scope_name)}</b>\n\n"
                "✏️ <i>Please send the keyword or model name to search:</i></blockquote>"
            ),
            save_active_card=False,
        )
        return True

    if data.startswith("xvid_mdl:"):
        target = data.split(":", 1)[1]
        await render_model_hub(
            query,
            context,
            target=target,
            platform_label="X-Video Tube",
            icon="📹",
            build_keyboard_fn=lambda slug, back_callback: build_xvideo_hub_keyboard(tag_or_slug=slug, back_callback=back_callback),
            strip_tokens=("videos", "video", "tags", "models"),
            back_query_key="last_xvid_query",
            default_back="xvid",
        )
        return True

    if data.startswith("hs_mdl:"):
        target = data.split(":", 1)[1]
        await render_model_hub(
            query,
            context,
            target=target,
            platform_label="HornySapiens",
            icon="📹",
            build_keyboard_fn=lambda slug, back_callback: build_hornysapiens_hub_keyboard(model_slug=slug, back_callback=back_callback),
            strip_tokens=("videos", "video", "models", "tags"),
            back_query_key="last_hs_query",
            default_back="hs",
        )
        return True

    if data.startswith("xvid_sort:") or data.startswith("xvid_pg:") or data.startswith("hs_sort:") or data.startswith("hs_pg:"):
        is_xvid = data.startswith("xvid_")
        site_prefix = "xvid" if is_xvid else "hs"
        scope_name = "X-Video Tube" if is_xvid else "HornySapiens"
        default_slug = "jasminesherni-onlyfans-leaked" if is_xvid else "jasmine-sherni"

        parts = data.split(":")
        slug = parts[1] if len(parts) > 1 and parts[1] else default_slug
        sort_val = parts[2] if len(parts) > 2 else "latest"
        page = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 1
        target_url = _resolve_kvs_listing_url(site_prefix, slug)

        try:
            results = await asyncio.to_thread(
                get_target_func("get_kvs_listing_items", get_kvs_listing_items),
                target_url,
                sort_val,
                page,
                10,
            )
        except Exception as e:
            await query.edit_message_text(f"❌ Error fetching videos: {html.escape(str(e))}")
            return True

        parts_u = [p for p in target_url.strip("/").split("/") if p and p not in ("videos", "video", "tags", "models")]
        display_name = parts_u[-1].replace("-", " ").replace("_", " ").title() if parts_u else slug
        await render_directory_videos_page(
            query,
            context,
            plat=site_prefix,
            scope_name=scope_name,
            query_label=f"{display_name} ({sort_val.title()})",
            store_query=slug,
            page=page,
            results=results,
            page_callback_prefix=f"{site_prefix}_pg:{slug}:{sort_val}",
            back_callback=f"{site_prefix}_mdl:{slug}" if slug else f"sp_choose:{site_prefix}",
        )
        return True

    return False
