# handlers/rss_poller.py
"""
RSS-Style Multi-Site Polling Engine with Telegram Forum Topic Routing.
Polls configured sites, watched models, and selected forum categories,
routes each site to its dedicated Forum Topic, guards against initial floods,
and backs up topics, seen URLs, and watchlist sources to a pinned message.
"""

import json
import logging
import asyncio
from dataclasses import dataclass
from typing import Callable
from urllib.parse import urlparse

from telegram.constants import ParseMode

import db
from config import (
    BASE_URL,
    FORUM_GROUP_ID,
    FEED_ENABLED_SITES,
    FEED_INITIAL_POSTS,
    FEED_MAX_NEW_PER_SITE,
    FEED_WATCHLIST,
    POST_SEND_DELAY,
)
from handlers.delivery import send_post_card, send_livecam_card
from engines.invision import (
    get_forum_topics,
    get_post_details,
    is_mmstown_url,
)
from engines.tube import (
    get_mmsvibex_listing_items,
    get_mmsvibex_video_details,
    get_mmsvibex_photo_details,
    is_mmsvibex_photo_url,
    is_mmsvibex_url,
)
from engines.leakedzone import (
    get_leakedzone_model_videos,
    get_leakedzone_video_details,
    is_leakedzone_url,
)
from engines.kvs import (
    get_kvs_listing_items,
    get_kvs_video_details,
    is_kvs_url,
)
from engines.thotchicks import (
    get_thotchicks_listing_items,
    get_thotchicks_video_details,
    is_thotchicks_url,
)
from engines.mmsdesi import (
    get_mmsdesi_category_videos,
    get_mmsdesi_video_details,
    is_mmsdesi_url,
)
from engines.wordpress import (
    get_wp_listing_posts,
    get_wp_post_details,
    is_wp_locker_url,
)
from engines.livecam import (
    get_livecam_model_videos,
    get_livecam_video_details,
    clean_livecam_title,
)
from engines.ripcams import (
    get_ripcams_model_videos,
    get_ripcams_video_details,
    is_ripcams_url,
    clean_ripcams_title,
)

logger = logging.getLogger(__name__)

_STATE_MARKER = "[FS_STATE_V1]"

# Pre-existing topics already created on the target forum group
_KNOWN_GROUP_TOPICS: dict[int, dict[str, int]] = {
    -1005985055443: {
        "dropmms": 4,
        "mmstown": 6,
        "mmsvibex": 7,
        "leakedzone": 8,
        "xvideo": 9,
        "hornysapiens": 10,
        "thotchicks": 11,
        "mmsdesi": 12,
        "omaal63": 13,
        "desijugar": 14,
        "livecamrips": 17,
        "ripcams": 18,
        "gulabihub": 19,
        "mmsmaza": 20,
    },
}


@dataclass(frozen=True)
class SiteFeedConfig:
    """Definition for a polled website feed and its Telegram Forum Topic."""
    site_key: str
    topic_name: str
    fetch_latest: Callable[[], list[dict]] | None = None
    fetch_details: Callable[[str], dict] | None = None
    use_livecam_card: bool = False
    feed_mode: str = "global"  # "global" | "watchlist_only" | "forum_selective"
    default_urls: tuple[str, ...] = ()
    fetch_url_items: Callable[[str], list[dict]] | None = None


def _fetch_mmsvibex_details(url: str) -> dict:
    """Dispatch MMSVibex detail extraction based on photo vs video URL."""
    if is_mmsvibex_photo_url(url):
        return get_mmsvibex_photo_details(url)
    return get_mmsvibex_video_details(url)


def _dropmms_default_url() -> str:
    if "dropmms" in BASE_URL.lower():
        return f"{BASE_URL}/forum/2-general/"
    return "https://dropmms.com/forum/2-general/"


SITE_FEED_REGISTRY: dict[str, SiteFeedConfig] = {
    "dropmms": SiteFeedConfig(
        site_key="dropmms",
        topic_name="DropMMS",
        feed_mode="forum_selective",
        default_urls=(_dropmms_default_url(),),
        fetch_url_items=lambda u: get_forum_topics(u, sort_by="start_date", limit=10),
        fetch_details=get_post_details,
    ),
    "mmstown": SiteFeedConfig(
        site_key="mmstown",
        topic_name="MMSTown",
        feed_mode="forum_selective",
        default_urls=("https://mmstown.com/forum/7-desi-new-videos-hd-sd/",),
        fetch_url_items=lambda u: get_forum_topics(u, sort_by="start_date", limit=10),
        fetch_details=get_post_details,
    ),
    "mmsvibex": SiteFeedConfig(
        site_key="mmsvibex",
        topic_name="MmsVibeX",
        feed_mode="global",
        default_urls=("https://mmsvibex.life/",),
        fetch_url_items=lambda u: get_mmsvibex_listing_items(u, page=1, limit=10),
        fetch_details=_fetch_mmsvibex_details,
    ),
    "leakedzone": SiteFeedConfig(
        site_key="leakedzone",
        topic_name="LeakedZone",
        feed_mode="watchlist_only",
        fetch_url_items=lambda u: get_leakedzone_model_videos(u, sort="newest", page=1, limit=8),
        fetch_details=get_leakedzone_video_details,
    ),
    "xvideo": SiteFeedConfig(
        site_key="xvideo",
        topic_name="X-Video Tube",
        feed_mode="watchlist_only",
        fetch_url_items=lambda u: get_kvs_listing_items(u, sort="latest", page=1, limit=8),
        fetch_details=get_kvs_video_details,
    ),
    "hornysapiens": SiteFeedConfig(
        site_key="hornysapiens",
        topic_name="HornySapiens",
        feed_mode="watchlist_only",
        fetch_url_items=lambda u: get_kvs_listing_items(u, sort="latest", page=1, limit=8),
        fetch_details=get_kvs_video_details,
    ),
    "thotchicks": SiteFeedConfig(
        site_key="thotchicks",
        topic_name="ThotChicks",
        feed_mode="watchlist_only",
        fetch_url_items=lambda u: get_thotchicks_listing_items(u, sort="newest", page=1, limit=8),
        fetch_details=get_thotchicks_video_details,
    ),
    "mmsdesi": SiteFeedConfig(
        site_key="mmsdesi",
        topic_name="MMSDesi",
        feed_mode="global",
        default_urls=("desi-new",),
        fetch_url_items=lambda u: get_mmsdesi_category_videos(u, page=1, limit=10),
        fetch_details=get_mmsdesi_video_details,
    ),
    "omaal63": SiteFeedConfig(
        site_key="omaal63",
        topic_name="Omaal63",
        feed_mode="global",
        default_urls=("https://omaal63.net/",),
        fetch_url_items=lambda u: get_wp_listing_posts(u, page=1, limit=10),
        fetch_details=get_wp_post_details,
    ),
    "desijugar": SiteFeedConfig(
        site_key="desijugar",
        topic_name="DesiJugar",
        feed_mode="global",
        default_urls=("https://desijugar.me/",),
        fetch_url_items=lambda u: get_wp_listing_posts(u, page=1, limit=10),
        fetch_details=get_wp_post_details,
    ),
    "gulabihub": SiteFeedConfig(
        site_key="gulabihub",
        topic_name="GulabiHub",
        feed_mode="global",
        default_urls=("https://gulabihub.com/",),
        fetch_url_items=lambda u: get_wp_listing_posts(u, page=1, limit=10),
        fetch_details=get_wp_post_details,
    ),
    "mmsmaza": SiteFeedConfig(
        site_key="mmsmaza",
        topic_name="MMSMaza",
        feed_mode="global",
        default_urls=("https://mmsmaza.im/",),
        fetch_url_items=lambda u: get_wp_listing_posts(u, page=1, limit=10),
        fetch_details=get_wp_post_details,
    ),
    "livecamrips": SiteFeedConfig(
        site_key="livecamrips",
        topic_name="LiveCamRips",
        feed_mode="watchlist_only",
        fetch_url_items=lambda u: get_livecam_model_videos(u, limit=8),
        fetch_details=get_livecam_video_details,
        use_livecam_card=True,
    ),
    "ripcams": SiteFeedConfig(
        site_key="ripcams",
        topic_name="RipCams",
        feed_mode="watchlist_only",
        fetch_url_items=lambda u: get_ripcams_model_videos(u, limit=8),
        fetch_details=get_ripcams_video_details,
        use_livecam_card=True,
    ),
}


def detect_feed_source_from_url(url: str) -> tuple[str, str, str] | None:
    """
    Identify (site_key, source_type, display_label) from a model profile or forum category URL.
    Returns None if the URL does not belong to a watchlist-capable or forum-selective feed site.
    """
    if not url or not isinstance(url, str):
        return None
    clean = url.strip().split("?")[0].split("#")[0]
    u_low = clean.lower()
    parts = [p for p in urlparse(clean).path.split("/") if p]
    raw_slug = parts[-1] if parts else clean
    slug_label = raw_slug.replace("-", " ").replace("_", " ").strip().title() or clean

    if "dropmms.com" in u_low and "/forum/" in u_low:
        return "dropmms", "forum", slug_label
    if is_mmstown_url(clean) and "/forum/" in u_low:
        return "mmstown", "forum", slug_label
    if "livecamrips." in u_low:
        return "livecamrips", "model", clean_livecam_title(raw_slug)
    if is_ripcams_url(clean):
        return "ripcams", "model", clean_ripcams_title(raw_slug)
    if is_leakedzone_url(clean):
        return "leakedzone", "model", slug_label
    if is_kvs_url(clean):
        site_key = "xvideo" if "x-video.tube" in u_low else "hornysapiens"
        if len(parts) >= 2 and parts[-1].lower() == "videos":
            slug_label = parts[-2].replace("-", " ").replace("_", " ").strip().title()
        return site_key, "model", slug_label
    if is_thotchicks_url(clean):
        return "thotchicks", "model", slug_label
    if is_mmsvibex_url(clean):
        return "mmsvibex", "model", slug_label
    if is_mmsdesi_url(clean):
        return "mmsdesi", "forum", slug_label
    if is_wp_locker_url(clean):
        for dom, key in (("omaal63", "omaal63"), ("desijugar", "desijugar"), ("gulabihub", "gulabihub"), ("mmsmaza", "mmsmaza")):
            if dom in u_low:
                return key, "forum", slug_label
    return None


def seed_env_watchlist():
    """Import any preset FEED_WATCHLIST URLs from environment config into feed_sources."""
    for entry in FEED_WATCHLIST:
        parsed = detect_feed_source_from_url(entry)
        if parsed:
            sk, stype, label = parsed
            db.add_feed_source(sk, entry, label=label, source_type=stype)


def get_active_site_feeds() -> list[SiteFeedConfig]:
    """Return configured SiteFeedConfig objects matching FEED_ENABLED_SITES."""
    return [SITE_FEED_REGISTRY[k] for k in FEED_ENABLED_SITES if k in SITE_FEED_REGISTRY]


def _serialize_state_payload(group_id: int, max_urls_per_site: int = 5) -> str:
    """Serialize topic mappings, watched sources, and recent seen URLs under 4096 chars."""
    topics_map = {
        sk: int(info["thread_id"])
        for sk, info in db.get_all_site_topics(group_id).items()
    }
    sources_list = [
        {
            "s": row["site_key"],
            "t": row["source_type"],
            "l": row["label"],
            "u": row["source_url"],
        }
        for row in db.get_feed_sources()
    ]
    seen_map = db.get_recent_seen_urls_by_site(limit_per_site=max_urls_per_site)

    for cap in (max_urls_per_site, 3, 2, 1, 0):
        trimmed_seen = {k: v[:cap] for k, v in seen_map.items() if cap > 0 and v}
        payload = {
            "v": 1,
            "group_id": group_id,
            "topics": topics_map,
            "sources": sources_list,
            "seen": trimmed_seen,
        }
        encoded = json.dumps(payload, separators=(",", ":"), ensure_ascii=True)
        body = f"{_STATE_MARKER}\n<code>{encoded}</code>"
        if len(body) <= 3900:
            return body

    payload = {"v": 1, "group_id": group_id, "topics": topics_map, "sources": sources_list[:20], "seen": {}}
    encoded = json.dumps(payload, separators=(",", ":"), ensure_ascii=True)
    return f"{_STATE_MARKER}\n<code>{encoded}</code>"


def _parse_state_payload(text: str | None, expected_group_id: int) -> dict | None:
    """Extract and validate pinned JSON state payload."""
    if not text or _STATE_MARKER not in text:
        return None
    idx = text.find("{")
    end_idx = text.rfind("}")
    if idx == -1 or end_idx <= idx:
        return None
    try:
        data = json.loads(text[idx:end_idx + 1])
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    if data.get("group_id") not in (None, expected_group_id):
        return None
    return data


async def restore_state_from_pinned(bot, group_id: int) -> bool:
    """Recover topic IDs, watchlist sources, and recent seen URLs from the pinned state message."""
    known = _KNOWN_GROUP_TOPICS.get(group_id, {})
    for sk, tid in known.items():
        if not db.get_site_topic(sk, group_id):
            cfg = SITE_FEED_REGISTRY.get(sk)
            db.set_site_topic(sk, group_id, cfg.topic_name if cfg else sk, tid)

    seed_env_watchlist()

    try:
        chat = await bot.get_chat(group_id)
        pinned = getattr(chat, "pinned_message", None)
        if not pinned:
            return False
        raw_text = getattr(pinned, "text", None) or getattr(pinned, "caption", None)
        data = _parse_state_payload(raw_text, group_id)
        if not data:
            return False

        db.set_setting(f"state_msg_{group_id}", str(pinned.message_id))

        for sk, tid in (data.get("topics") or {}).items():
            try:
                cfg = SITE_FEED_REGISTRY.get(sk)
                db.set_site_topic(sk, group_id, cfg.topic_name if cfg else sk, int(tid))
            except Exception:
                continue

        for src in (data.get("sources") or []):
            if isinstance(src, dict) and src.get("u") and src.get("s"):
                db.add_feed_source(
                    src["s"],
                    src["u"],
                    label=src.get("l", ""),
                    source_type=src.get("t", "model"),
                )

        for sk, urls in (data.get("seen") or {}).items():
            if isinstance(urls, list) and urls:
                db.bulk_mark_posts_seen([(u, "") for u in urls if isinstance(u, str)], site_key=sk)

        logger.info("♻️ Restored forum state for group %s from pinned message %s", group_id, pinned.message_id)
        return True
    except Exception as e:
        logger.debug(f"Pinned state restore skipped for {group_id}: {e}")
        return False


async def sync_state_to_pinned(bot, group_id: int) -> bool:
    """Persist topic mappings, watchlist sources, and recent seen URLs into General's pinned message."""
    body = _serialize_state_payload(group_id)
    setting_key = f"state_msg_{group_id}"
    stored_id = db.get_setting(setting_key)

    if stored_id:
        try:
            await bot.edit_message_text(
                chat_id=group_id,
                message_id=int(stored_id),
                text=body,
                parse_mode=ParseMode.HTML,
                disable_web_page_preview=True,
            )
            return True
        except Exception as e:
            if "not modified" in str(e).lower():
                return True
            logger.debug(f"Could not edit state message {stored_id}: {e}")

    try:
        sent = await bot.send_message(
            chat_id=group_id,
            text=body,
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
        )
        db.set_setting(setting_key, str(sent.message_id))
        try:
            await bot.pin_chat_message(
                chat_id=group_id,
                message_id=sent.message_id,
                disable_notification=True,
            )
        except Exception as pin_err:
            logger.debug(f"Could not pin state message in {group_id}: {pin_err}")
        return True
    except Exception as e:
        logger.warning(f"Failed to sync state message to group {group_id}: {e}")
        return False


async def ensure_site_topic(
    bot,
    group_id: int,
    feed: SiteFeedConfig,
    force_create: bool = False,
) -> tuple[int, bool]:
    """Return existing message_thread_id for feed or create a new Forum Topic. Returns (thread_id, created_new)."""
    if not force_create:
        existing = db.get_site_topic(feed.site_key, group_id)
        if existing:
            return existing, False

        known = _KNOWN_GROUP_TOPICS.get(group_id, {})
        if feed.site_key in known:
            tid = known[feed.site_key]
            db.set_site_topic(feed.site_key, group_id, feed.topic_name, tid)
            return tid, False

    topic = await bot.create_forum_topic(chat_id=group_id, name=feed.topic_name)
    tid = int(topic.message_thread_id)
    db.set_site_topic(feed.site_key, group_id, feed.topic_name, tid)
    logger.info("🗂️ Created Forum Topic '%s' (thread_id=%s) in group %s", feed.topic_name, tid, group_id)
    return tid, True


def _collect_items_for_url(feed: SiteFeedConfig, src_url: str | None = None) -> list[dict]:
    """Invoke either fetch_url_items(src_url) or legacy fetch_latest()."""
    if src_url and feed.fetch_url_items:
        return feed.fetch_url_items(src_url) or []
    if feed.fetch_latest:
        return feed.fetch_latest() or []
    return []


async def poll_site_feed(bot, group_id: int, feed: SiteFeedConfig) -> bool:
    """Poll one site (global, watchlist models, or selected forums) and deliver new posts. Returns True on state change."""
    raw_sources = db.get_feed_sources(feed.site_key)
    sources = []
    for s in raw_sources:
        detected = detect_feed_source_from_url(s["source_url"])
        if detected and detected[0] != feed.site_key:
            # Reassign mismatched source URL (e.g. hornysapiens.com under xvideo) cleanly
            db.add_feed_source(detected[0], s["source_url"], label=s.get("label") or detected[2], source_type=detected[1])
            continue
        sources.append(s)

    # High-volume sites stay silent until user adds specific watched models/sources
    if feed.feed_mode == "watchlist_only" and not sources and feed.fetch_latest is None:
        return False

    if sources and feed.fetch_url_items:
        poll_targets: list[str | None] = [s["source_url"] for s in sources]
    elif feed.default_urls and feed.fetch_url_items:
        poll_targets = list(feed.default_urls)
    elif feed.fetch_latest is not None:
        poll_targets = [None]
    else:
        return False

    state_changed = False
    to_deliver: list[dict] = []
    seen_batch: set[str] = set()
    initial_cap = max(1, FEED_INITIAL_POSTS)
    max_per_cycle = max(1, FEED_MAX_NEW_PER_SITE)

    for src_url in poll_targets:
        try:
            items = await asyncio.to_thread(_collect_items_for_url, feed, src_url)
        except Exception as e:
            logger.warning(f"RSS poll fetch failed for {feed.site_key} ({src_url or 'default'}): {e}")
            continue

        if not items:
            continue

        unseen = []
        for it in items:
            u = it.get("url")
            if u and u not in seen_batch and not db.is_post_seen(u):
                seen_batch.add(u)
                unseen.append(it)

        if not unseen:
            continue

        already_seen_in_batch = any(
            it.get("url") and db.is_post_seen(it["url"])
            for it in items
        )
        seed_key = f"seeded:{feed.site_key}:{src_url or 'default'}"
        is_source_seeded = bool(db.get_setting(seed_key)) or already_seen_in_batch
        if not is_source_seeded:
            # First time polling this source URL: emit only latest FEED_INITIAL_POSTS and mark rest seen
            selected = unseen[:initial_cap]
            skipped = unseen[initial_cap:]
            if skipped:
                db.bulk_mark_posts_seen(
                    [(it["url"], it.get("title", "")) for it in skipped],
                    site_key=feed.site_key,
                )
                state_changed = True
            db.set_setting(seed_key, "1")
        else:
            if not db.get_setting(seed_key):
                db.set_setting(seed_key, "1")
            selected = unseen[:max_per_cycle]

        to_deliver.extend(selected)

    if not to_deliver:
        return state_changed

    to_deliver = to_deliver[:max_per_cycle]

    try:
        thread_id, created_new = await ensure_site_topic(bot, group_id, feed)
        if created_new:
            state_changed = True
    except Exception as e:
        logger.warning(f"Could not ensure topic for {feed.site_key} in {group_id}: {e}")
        return state_changed

    deliver_fn = send_livecam_card if feed.use_livecam_card else send_post_card
    detail_fn = feed.fetch_details or get_post_details

    # Deliver oldest-to-newest within the new batch
    for it in reversed(to_deliver):
        post_url = it["url"]
        try:
            details = await asyncio.to_thread(detail_fn, post_url)
            if not details:
                continue
            try:
                await deliver_fn(
                    bot,
                    group_id,
                    details,
                    message_thread_id=thread_id,
                    raise_on_error=True,
                )
            except Exception as send_err:
                if "thread not found" in str(send_err).lower():
                    db.delete_site_topic(feed.site_key)
                    thread_id, _ = await ensure_site_topic(bot, group_id, feed, force_create=True)
                    await deliver_fn(
                        bot,
                        group_id,
                        details,
                        message_thread_id=thread_id,
                        raise_on_error=True,
                    )
                else:
                    raise
            db.mark_post_seen(post_url, details.get("title", it.get("title", "")), site_key=feed.site_key)
            state_changed = True
            await asyncio.sleep(POST_SEND_DELAY)
        except Exception as err:
            logger.warning(f"RSS item delivery error ({feed.site_key} -> {post_url}): {err}")

    return state_changed


async def poll_forum_feeds(bot, group_id: int | None = None) -> bool:
    """Run one complete multi-site RSS polling pass into the target Forum Group."""
    target_group = group_id if group_id is not None else FORUM_GROUP_ID
    if not target_group:
        return False

    # Recover state from pinned message if local DB is empty (e.g. Render redeploy)
    if (
        not db.get_all_site_topics(target_group)
        or not db.get_recent_seen_urls_by_site(limit_per_site=1)
        or not db.get_feed_sources()
    ):
        await restore_state_from_pinned(bot, target_group)

    any_changed = False
    for feed in get_active_site_feeds():
        try:
            changed = await poll_site_feed(bot, target_group, feed)
            if changed:
                any_changed = True
        except Exception as e:
            logger.warning(f"RSS site cycle failed ({feed.site_key}): {e}")

    if any_changed:
        await sync_state_to_pinned(bot, target_group)
    return any_changed
