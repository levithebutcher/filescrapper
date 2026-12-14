# handlers/rss_poller.py
"""
RSS-Style Multi-Site Polling Engine with Telegram Forum Topic Routing.
Polls configured sites, watched models, and selected forum categories,
routes each site to its dedicated Forum Topic, guards against initial floods,
and backs up topics, seen URLs, and watchlist sources to a pinned message.
"""

import re
import html
import json
import time
import logging
import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable
from urllib.parse import urlparse

from telegram.constants import ParseMode

import db
from config import (
    BASE_URL,
    FORUM_GROUP_ID,
    FEED_CHECK_INTERVAL,
    FEED_ENABLED_SITES,
    FEED_INITIAL_POSTS,
    FEED_MAX_NEW_PER_SITE,
    FEED_MAX_POST_AGE_MINUTES,
    FEED_WATCHLIST,
    POST_SEND_DELAY,
)
from engines.base import IST_TZ, format_date_ist, parse_to_ist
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


def _serialize_state_payload(group_id: int, max_hashes_per_site: int = 15) -> str:
    """Serialize topic IDs, watchlist sources, last_poll, and compact URL hashes under 4096 chars."""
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
    hashes_map = db.get_recent_seen_hashes_by_site(limit_per_site=max_hashes_per_site)
    last_poll_raw = db.get_setting(f"last_poll_{group_id}")
    last_poll = int(last_poll_raw) if (last_poll_raw and last_poll_raw.isdigit()) else int(time.time())

    for cap in (max_hashes_per_site, 10, 6, 3, 1, 0):
        trimmed_hashes = {k: v[:cap] for k, v in hashes_map.items() if cap > 0 and v}
        payload = {
            "v": 2,
            "group_id": group_id,
            "last_poll": last_poll,
            "topics": topics_map,
            "sources": sources_list,
            "seen_h": trimmed_hashes,
        }
        encoded = json.dumps(payload, separators=(",", ":"), ensure_ascii=True)
        body = f"{_STATE_MARKER}\n<code>{encoded}</code>"
        if len(body) <= 3900:
            return body

    payload = {
        "v": 2,
        "group_id": group_id,
        "last_poll": last_poll,
        "topics": topics_map,
        "sources": sources_list[:20],
        "seen_h": {},
    }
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
    """Recover topic IDs, watchlist sources, last_poll, and seen hashes from pinned state."""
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
        if isinstance(data.get("last_poll"), (int, float)) and data["last_poll"] > 0:
            db.set_setting(f"last_poll_{group_id}", str(int(data["last_poll"])))

        for sk, tid in (data.get("topics") or {}).items():
            try:
                cfg = SITE_FEED_REGISTRY.get(sk)
                db.set_site_topic(sk, group_id, cfg.topic_name if cfg else sk, int(tid))
            except Exception:
                continue

        for src in (data.get("sources") or []):
            if isinstance(src, dict) and src.get("u") and src.get("s"):
                detected = detect_feed_source_from_url(src["u"])
                actual_sk = detected[0] if detected else src["s"]
                db.add_feed_source(
                    actual_sk,
                    src["u"],
                    label=src.get("l", ""),
                    source_type=src.get("t", "model"),
                )

        # Backwards compatible URL list + compact hash restore
        for sk, urls in (data.get("seen") or {}).items():
            if isinstance(urls, list) and urls:
                db.bulk_mark_posts_seen([(u, "") for u in urls if isinstance(u, str)], site_key=sk)

        for sk, hashes in (data.get("seen_h") or {}).items():
            if isinstance(hashes, list) and hashes:
                db.bulk_mark_hashes_seen(hashes, site_key=sk)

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


def _evaluate_post_freshness(
    raw_date: str | None,
    now_ist: datetime,
    max_age_minutes: int,
    allow_timeless: bool = True,
    is_listing_phase: bool = False,
) -> tuple[bool, bool, str]:
    """
    Validate whether a post falls inside the strict max_age_minutes (e.g. 60m) freshness window.
    Returns (is_fresh, is_definitely_old, reason).
    """
    raw = str(raw_date or "").strip()
    low = raw.lower()
    if not raw or low in ("recent", "recently", "today", "n/a") or low.startswith("discovered:"):
        return (allow_timeless, False, "timeless")

    # Date-only string (YYYY-MM-DD): check calendar day on listing phase, require detail timestamp if needed
    if re.fullmatch(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}", raw):
        dt_only = parse_to_ist(raw)
        if not dt_only:
            return (allow_timeless, False, "unparsed date-only")
        if dt_only.date() < now_ist.date():
            return (False, True, f"older date ({dt_only.date()})")
        if is_listing_phase:
            # Today's post: inspect detail page for exact HH:MM publication time
            return (True, False, "today date-only (needs detail check)")
        return (allow_timeless, False, "today date-only")

    dt_ist = parse_to_ist(raw)
    if not dt_ist:
        return (allow_timeless, False, "unparsed")

    age_mins = (now_ist - dt_ist).total_seconds() / 60.0
    if age_mins <= max_age_minutes and age_mins >= -30:
        return (True, False, f"{max(0, int(age_mins))}m ago")
    if age_mins > max_age_minutes:
        return (False, True, f"{int(age_mins)}m old > {max_age_minutes}m")
    return (False, False, f"future timestamp ({int(age_mins)}m)")


async def poll_site_feed(
    bot,
    group_id: int,
    feed: SiteFeedConfig,
    stats_out: dict | None = None,
) -> bool:
    """Poll one site (global, watchlist models, or selected forums), enforcing 1-hour freshness."""
    stat = stats_out if stats_out is not None else {}
    stat.update({
        "site_key": feed.site_key,
        "topic_name": feed.topic_name,
        "posted": 0,
        "skipped_old": 0,
        "errors": 0,
        "status": "ok",
    })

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
        stat["status"] = "watchlist_empty"
        return False

    if sources and feed.fetch_url_items:
        poll_targets: list[str | None] = [s["source_url"] for s in sources]
    elif feed.default_urls and feed.fetch_url_items:
        poll_targets = list(feed.default_urls)
    elif feed.fetch_latest is not None:
        poll_targets = [None]
    else:
        stat["status"] = "watchlist_empty"
        return False

    state_changed = False
    now_ist = datetime.now(timezone.utc).astimezone(IST_TZ)
    max_age_mins = max(1, FEED_MAX_POST_AGE_MINUTES)
    initial_cap = max(1, FEED_INITIAL_POSTS)
    max_per_cycle = max(1, FEED_MAX_NEW_PER_SITE)

    candidates: list[dict] = []
    seen_batch: set[str] = set()

    for src_url in poll_targets:
        try:
            items = await asyncio.to_thread(_collect_items_for_url, feed, src_url)
        except Exception as e:
            stat["errors"] += 1
            logger.warning(f"RSS poll fetch failed for {feed.site_key} ({src_url or 'default'}): {e}")
            continue

        if not items:
            continue

        already_seen_in_batch = any(
            it.get("url") and db.is_post_seen(it["url"])
            for it in items
        )
        seed_key = f"seeded:{feed.site_key}:{src_url or 'default'}"
        is_source_seeded = bool(db.get_setting(seed_key)) or already_seen_in_batch
        if not is_source_seeded:
            db.set_setting(seed_key, "1")
        elif not db.get_setting(seed_key):
            db.set_setting(seed_key, "1")

        # Pre-filter using listing timestamp (skips old items WITHOUT fetching detail pages)
        fresh_unseen: list[dict] = []
        old_to_mark: list[tuple[str, str]] = []
        consecutive_old = 0

        for it in items:
            u = it.get("url")
            if not u or u in seen_batch or db.is_post_seen(u):
                continue
            seen_batch.add(u)

            list_ts = it.get("raw_date") or it.get("date")
            if list_ts:
                is_fresh, is_old, reason = _evaluate_post_freshness(
                    list_ts,
                    now_ist,
                    max_age_mins,
                    allow_timeless=is_source_seeded,
                    is_listing_phase=True,
                )
                if not is_fresh:
                    old_to_mark.append((u, it.get("title", "")))
                    if is_old:
                        consecutive_old += 1
                        if consecutive_old >= 2:
                            break
                    continue
                consecutive_old = 0

            it_copy = dict(it)
            it_copy["_is_source_seeded"] = is_source_seeded
            fresh_unseen.append(it_copy)

        if old_to_mark:
            db.bulk_mark_posts_seen(old_to_mark, site_key=feed.site_key)
            stat["skipped_old"] += len(old_to_mark)
            state_changed = True

        if not fresh_unseen:
            continue

        cap_for_src = initial_cap if not is_source_seeded else max_per_cycle
        selected = fresh_unseen[:cap_for_src]
        skipped = fresh_unseen[cap_for_src:]
        if skipped:
            db.bulk_mark_posts_seen(
                [(it["url"], it.get("title", "")) for it in skipped],
                site_key=feed.site_key,
            )
            state_changed = True

        candidates.extend(selected)

    if not candidates:
        if stat["errors"] >= len(poll_targets):
            stat["status"] = "error"
        return state_changed

    candidates = candidates[:max_per_cycle]
    detail_fn = feed.fetch_details or get_post_details
    deliver_fn = send_livecam_card if feed.use_livecam_card else send_post_card
    verified_batch: list[tuple[dict, dict, str]] = []

    # Verify exact publication timestamp on detail pages before creating/posting to topic
    for it in candidates:
        post_url = it["url"]
        try:
            details = await asyncio.to_thread(detail_fn, post_url)
            if not details:
                continue
            detail_ts = details.get("raw_date") or details.get("date") or it.get("raw_date") or it.get("date")
            is_fresh, _, reason = _evaluate_post_freshness(
                detail_ts,
                now_ist,
                max_age_mins,
                allow_timeless=bool(it.get("_is_source_seeded")),
                is_listing_phase=False,
            )
            if not is_fresh:
                logger.info("⏭️ Skipped older %s post (%s): %s", feed.site_key, reason, post_url)
                db.mark_post_seen(post_url, details.get("title", it.get("title", "")), site_key=feed.site_key)
                stat["skipped_old"] += 1
                state_changed = True
                continue
            verified_batch.append((it, details, reason))
        except Exception as err:
            stat["errors"] += 1
            logger.warning(f"RSS detail fetch error ({feed.site_key} -> {post_url}): {err}")

    if not verified_batch:
        if stat["errors"] > 0 and stat["posted"] == 0:
            stat["status"] = "error"
        return state_changed

    try:
        thread_id, created_new = await ensure_site_topic(bot, group_id, feed)
        if created_new:
            state_changed = True
    except Exception as e:
        stat["errors"] += 1
        stat["status"] = "error"
        logger.warning(f"Could not ensure topic for {feed.site_key} in {group_id}: {e}")
        return state_changed

    # Deliver oldest-to-newest within verified fresh batch
    for it, details, age_reason in reversed(verified_batch):
        post_url = it["url"]
        try:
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
            logger.info("✅ Posted %s update (%s) to topic %s: %s", feed.site_key, age_reason, thread_id, post_url)
            db.mark_post_seen(post_url, details.get("title", it.get("title", "")), site_key=feed.site_key)
            stat["posted"] += 1
            state_changed = True
            await asyncio.sleep(POST_SEND_DELAY)
        except Exception as err:
            stat["errors"] += 1
            logger.warning(f"RSS item delivery error ({feed.site_key} -> {post_url}): {err}")

    return state_changed


def _format_cycle_notification(
    site_stats: list[dict],
    duration_secs: float,
    completed_ist: datetime | None = None,
) -> tuple[str, int]:
    """Build a concise HTML summary notification for the Forum Group's General topic."""
    now_ist = completed_ist or datetime.now(timezone.utc).astimezone(IST_TZ)
    time_str = format_date_ist(now_ist, include_time=True) or now_ist.strftime("%d %b %Y, %I:%M %p IST")
    next_ist = now_ist + timedelta(seconds=max(60, FEED_CHECK_INTERVAL))
    next_str = next_ist.strftime("%I:%M %p IST").lstrip("0")
    interval_mins = max(1, int(round(FEED_CHECK_INTERVAL / 60)))
    interval_label = f"{interval_mins // 60}h" if interval_mins % 60 == 0 else f"{interval_mins}m"

    secs = max(0, int(round(duration_secs)))
    dur_str = f"{secs // 60}m {secs % 60}s" if secs >= 60 else f"{secs}s"

    active_sites = [s for s in site_stats if s.get("status") != "watchlist_empty"]
    idle_sites = [s for s in site_stats if s.get("status") == "watchlist_empty"]
    posted_sites = [s for s in active_sites if s.get("posted", 0) > 0]
    errored_sites = [s for s in active_sites if s.get("status") == "error"]
    total_posted = sum(int(s.get("posted", 0)) for s in active_sites)

    lines = [
        "🔔 <b>Auto-Feed Cycle Complete</b>",
        f"🕒 <b>Time:</b> {html.escape(time_str)}  •  ⏱️ <b>Took:</b> {dur_str}",
        f"📊 <b>Checked:</b> {len(active_sites)} sites  •  ✅ <b>New Posts:</b> {total_posted}",
    ]

    if posted_sites:
        lines.append("\n📥 <b>Delivered To Topics:</b>")
        for s in posted_sites:
            lines.append(f"• <b>{html.escape(s['topic_name'])}:</b> +{int(s['posted'])}")
    else:
        lines.append(f"\nℹ️ <i>No new posts within the {FEED_MAX_POST_AGE_MINUTES}m window.</i>")

    if errored_sites:
        err_names = ", ".join(html.escape(s["topic_name"]) for s in errored_sites[:6])
        if len(errored_sites) > 6:
            err_names += f" (+{len(errored_sites) - 6} more)"
        lines.append(f"⚠️ <b>Fetch Issues ({len(errored_sites)}):</b> {err_names}")

    if idle_sites:
        lines.append(f"💤 <i>{len(idle_sites)} watchlist-only site(s) idle (add model URLs via /rss_add)</i>")

    lines.append(f"\n⏭️ <b>Next Check:</b> ~{html.escape(next_str)} ({interval_label} interval)")
    return "\n".join(lines), total_posted


async def _send_general_cycle_notification(
    bot,
    group_id: int,
    site_stats: list[dict],
    duration_secs: float,
) -> bool:
    """Send completion summary notification to the Forum Group's General topic."""
    text, total_posted = _format_cycle_notification(site_stats, duration_secs)
    try:
        await bot.send_message(
            chat_id=group_id,
            text=text,
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
            disable_notification=(total_posted == 0),
        )
        return True
    except Exception as e:
        logger.warning(f"Failed to send General topic cycle notification in {group_id}: {e}")
        return False


async def poll_forum_feeds(bot, group_id: int | None = None, ignore_cooldown: bool = False) -> bool:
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

    if not ignore_cooldown:
        last_poll_str = db.get_setting(f"last_poll_{target_group}")
        last_poll = int(last_poll_str) if (last_poll_str and last_poll_str.isdigit()) else 0
        min_gap = max(300, int(FEED_CHECK_INTERVAL * 0.85))
        elapsed = time.time() - last_poll
        if last_poll > 0 and elapsed < min_gap:
            logger.info(
                "⏳ Skipping immediate RSS poll (last poll %dm ago < %dm cooldown)",
                int(elapsed // 60),
                int(min_gap // 60),
            )
            return False

    started_at = time.time()
    any_changed = False
    site_stats: list[dict] = []

    for feed in get_active_site_feeds():
        stat: dict = {
            "site_key": feed.site_key,
            "topic_name": feed.topic_name,
            "posted": 0,
            "skipped_old": 0,
            "errors": 0,
            "status": "ok",
        }
        try:
            changed = await poll_site_feed(bot, target_group, feed, stats_out=stat)
            if changed:
                any_changed = True
        except Exception as e:
            stat["errors"] += 1
            stat["status"] = "error"
            logger.warning(f"RSS site cycle failed ({feed.site_key}): {e}")
        site_stats.append(stat)

    db.set_setting(f"last_poll_{target_group}", str(int(time.time())))
    if any_changed:
        await sync_state_to_pinned(bot, target_group)
    await _send_general_cycle_notification(bot, target_group, site_stats, time.time() - started_at)
    return any_changed
