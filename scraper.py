# scraper.py
"""
Scraper Module & Facade.
Maintains 100% backward compatibility with all existing imports, test suites, and bot handlers
by re-exporting all engines, helpers, and configurations from the modular `engines` package.
"""

import re
import io
import html
import logging
from datetime import datetime, timezone, timedelta
from urllib.parse import urljoin, urlparse, quote, quote_plus
from PIL import Image
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from bs4 import BeautifulSoup

from config import (
    STREAMING_DOMAINS,
    BASE_URL,
    MAX_TITLE_LENGTH,
    MAX_POSTS_PER_FORUM,
    REQUEST_TIMEOUT,
    PROXIES,
)

from engines.base import (
    BaseEngine,
    UniversalSort,
    SORT_DISPLAY_NAMES,
    UniversalDateResolver,
    parse_relative_to_ist,
    HEADERS,
    IST_TZ,
    PROVIDER_PRIORITY,
    HAS_CURL_CFFI,
    HAS_CLOUDSCRAPER,
    cffi_requests,
    cloudscraper,
    _create_session,
    _session,
    _cffi_session,
    get_cffi_session,
    _fetch_url,
    _fetch_soup,
    _is_streaming_link,
    _extract_streaming_links_from_html,
    get_host_display_name,
    get_host_key,
    filter_links_by_preference,
    extract_tags_and_quality,
    parse_to_ist,
    extract_date_from_url,
    format_date_ist,
    check_date_filter_match,
    _is_posted_today,
    _is_valid_thumbnail_url,
    _clean_highres_image_url,
    _extract_all_image_candidates,
    _extract_thumbnail,
    is_valid_image_bytes,
    is_valid_thumbnail_image,
    optimize_image_for_telegram,
    _resolve_image_viewer_url,
    download_image_bytes,
    parse_slicing_args,
    apply_slice,
    parse_model_range_input,
)

from engines.invision import (
    InvisionCommunityEngine,
    CURATED_DROP_FORUMS,
    CURATED_FORUM_IDS,
    DEFAULT_DROP_FORUMS,
    CURATED_MMSTOWN_FORUMS,
    CURATED_MMSTOWN_FORUM_IDS,
    MMSTOWN_BASE_URL,
    _clean_topic_url,
    is_topic_url,
    is_forum_url,
    is_mmstown_url,
    is_mmstown_topic_url,
    is_mmstown_forum_url,
    _extract_topics_from_soup,
    get_forum_topics,
    get_dropmms_forums,
    get_mmstown_forums,
    get_dropmms_category_stats,
    get_ips_category_stats,
    search_forum,
    search_forum_advanced,
    get_post_links_from_forum,
    get_post_details,
)

from engines.wordpress import (
    WordPressLockerEngine,
    is_wp_locker_url,
    is_wp_locker_listing_url,
    is_wp_locker_post_url,
    get_wp_post_details,
    get_wp_listing_posts,
    get_wp_categories,
)

from engines.tube import (
    MediaTubeEngine,
    is_mmsvibex_url,
    is_mmsvibex_photo_url,
    is_mmsvibex_listing_url,
    is_mmsvibex_video_url,
    get_mmsvibex_video_details,
    get_mmsvibex_actor_videos,
    get_mmsvibex_photo_details,
    get_mmsvibex_listing_items,
    search_mmsvibex,
)

from engines.livecam import (
    LiveCamEngine,
    is_livecam_url,
    is_livecam_video_url,
    is_livecam_model_url,
    clean_livecam_title,
    format_livecam_date,
    is_livecam_today,
    is_livecam_older_than_today,
    get_livecam_model_stats,
    get_livecam_model_videos,
    get_livecam_video_details,
    format_livecam_card,
    search_livecam_models,
)

from engines.ripcams import (
    RipCamsEngine,
    is_ripcams_url,
    is_ripcams_video_url,
    is_ripcams_model_url,
    clean_ripcams_title,
    get_ripcams_video_details,
    get_ripcams_model_stats,
    get_ripcams_model_videos,
    search_ripcams_models,
)

from engines.camshowrecordings import (
    CamShowRecordingsEngine,
    is_camshowrecordings_url,
    is_camshowrecordings_video_url,
    is_camshowrecordings_model_url,
    clean_camshow_title,
    get_camshowrecordings_video_details,
    get_camshowrecordings_model_stats,
    get_camshowrecordings_model_videos,
    search_camshowrecordings,
)

from engines.leakedzone import (
    LeakedZoneEngine,
    is_leakedzone_url,
    is_leakedzone_video_url,
    is_leakedzone_model_url,
    decode_leakedzone_token,
    get_leakedzone_video_details,
    get_leakedzone_model_videos,
    search_leakedzone,
    search_leakedzone_models,
)

from engines.kvs import (
    KvsEngine,
    is_kvs_url,
    is_kvs_video_url,
    is_kvs_listing_url,
    clean_kvs_video_url,
    get_kvs_video_details,
    get_kvs_listing_items,
    search_kvs,
    search_kvs_models,
)

from engines.thotchicks import (
    ThotChicksEngine,
    is_thotchicks_url,
    is_thotchicks_actor_url,
    is_thotchicks_video_url,
    get_thotchicks_video_details,
    get_thotchicks_listing_items,
    search_thotchicks,
    search_thotchicks_actors,
)

from engines.mmsdesi import (
    MmsDesiEngine,
    MMSDESI_CATEGORIES,
    is_mmsdesi_url,
    is_mmsdesi_video_url,
    is_mmsdesi_listing_url,
    get_mmsdesi_video_details,
    get_mmsdesi_category_videos,
    search_mmsdesi,
)

from engines.universal import (
    UniversalFallbackEngine,
    is_valid_http_url,
    get_universal_post_details,
)

from engines.registry import (
    EngineRegistry,
    registry,
    get_engine_for_url,
)

logger = logging.getLogger(__name__)

__all__ = [
    "BaseEngine",
    "UniversalSort",
    "SORT_DISPLAY_NAMES",
    "UniversalDateResolver",
    "parse_relative_to_ist",
    "HEADERS",
    "IST_TZ",
    "PROVIDER_PRIORITY",
    "STREAMING_DOMAINS",
    "BASE_URL",
    "MAX_TITLE_LENGTH",
    "MAX_POSTS_PER_FORUM",
    "REQUEST_TIMEOUT",
    "PROXIES",
    "HAS_CURL_CFFI",
    "HAS_CLOUDSCRAPER",
    "cffi_requests",
    "cloudscraper",
    "_create_session",
    "_session",
    "_cffi_session",
    "get_cffi_session",
    "_fetch_url",
    "_fetch_soup",
    "_is_streaming_link",
    "get_host_display_name",
    "get_host_key",
    "filter_links_by_preference",
    "extract_tags_and_quality",
    "parse_to_ist",
    "format_date_ist",
    "check_date_filter_match",
    "_is_posted_today",
    "_is_valid_thumbnail_url",
    "_clean_highres_image_url",
    "_extract_all_image_candidates",
    "_extract_thumbnail",
    "is_valid_image_bytes",
    "is_valid_thumbnail_image",
    "optimize_image_for_telegram",
    "_resolve_image_viewer_url",
    "download_image_bytes",
    "parse_slicing_args",
    "apply_slice",
    "parse_model_range_input",
    "InvisionCommunityEngine",
    "CURATED_DROP_FORUMS",
    "CURATED_FORUM_IDS",
    "DEFAULT_DROP_FORUMS",
    "CURATED_MMSTOWN_FORUMS",
    "CURATED_MMSTOWN_FORUM_IDS",
    "MMSTOWN_BASE_URL",
    "_clean_topic_url",
    "is_topic_url",
    "is_forum_url",
    "is_mmstown_url",
    "is_mmstown_topic_url",
    "is_mmstown_forum_url",
    "_extract_streaming_links_from_html",
    "_extract_topics_from_soup",
    "get_forum_topics",
    "get_dropmms_forums",
    "get_mmstown_forums",
    "get_dropmms_category_stats",
    "get_ips_category_stats",
    "search_forum",
    "get_post_links_from_forum",
    "get_post_details",
    "WordPressLockerEngine",
    "is_wp_locker_url",
    "is_wp_locker_listing_url",
    "is_wp_locker_post_url",
    "get_wp_post_details",
    "get_wp_listing_posts",
    "get_wp_categories",
    "MediaTubeEngine",
    "is_mmsvibex_url",
    "is_mmsvibex_photo_url",
    "is_mmsvibex_listing_url",
    "is_mmsvibex_video_url",
    "get_mmsvibex_video_details",
    "get_mmsvibex_actor_videos",
    "get_mmsvibex_photo_details",
    "get_mmsvibex_listing_items",
    "search_mmsvibex",
    "LiveCamEngine",
    "is_livecam_url",
    "is_livecam_video_url",
    "is_livecam_model_url",
    "clean_livecam_title",
    "format_livecam_date",
    "is_livecam_today",
    "is_livecam_older_than_today",
    "get_livecam_model_stats",
    "get_livecam_model_videos",
    "get_livecam_video_details",
    "format_livecam_card",
    "search_livecam_models",
    "search_leakedzone_models",
    "search_kvs_models",
    "search_thotchicks_actors",
    "EngineRegistry",
    "registry",
    "get_engine_for_url",
    "logger",
]
