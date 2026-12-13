# config.py
import os
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

# Bot Information
BOT_NAME = "FileScrapper Bot"
BOT_VERSION = "2.0.0"

# Telegram Bot Token (from @BotFather)
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()

# Bot Owner Telegram ID (optional, for admin commands)
OWNER_ID = os.getenv("OWNER_ID", "").strip()

# Target website base URL
BASE_URL = os.getenv("BASE_URL", "https://dropmms.com").strip().rstrip("/")

# Default Category URL to monitor for auto-feed if not specified
DEFAULT_CATEGORY_URL = os.getenv("DEFAULT_CATEGORY_URL", f"{BASE_URL}/forum/2-general/").strip()

# Auto-feed background check interval in seconds (default: 3600s = 60 minutes)
FEED_CHECK_INTERVAL = int(os.getenv("FEED_CHECK_INTERVAL", "3600"))

# Target Telegram Supergroup with Topics (Forum mode) for per-site RSS-style feeds
_raw_forum_id = os.getenv("FORUM_GROUP_ID", "-1005985055443").strip()
try:
    FORUM_GROUP_ID = int(_raw_forum_id) if _raw_forum_id else None
except ValueError:
    FORUM_GROUP_ID = None

# Feed baseline, freshness window & rate-limit safeguards
FEED_INITIAL_POSTS = int(os.getenv("FEED_INITIAL_POSTS", "1"))
FEED_MAX_NEW_PER_SITE = int(os.getenv("FEED_MAX_NEW_PER_SITE", "5"))
FEED_MAX_POST_AGE_MINUTES = int(os.getenv("FEED_MAX_POST_AGE_MINUTES", "60"))

# Comma-separated enabled feed site keys for multi-site RSS polling
_DEFAULT_FEED_SITES = (
    "dropmms,mmstown,mmsvibex,leakedzone,xvideo,hornysapiens,"
    "thotchicks,mmsdesi,omaal63,desijugar,gulabihub,mmsmaza,livecamrips,ripcams"
)
_raw_feed_sites = os.getenv("FEED_ENABLED_SITES", _DEFAULT_FEED_SITES)
FEED_ENABLED_SITES = [s.strip().lower() for s in _raw_feed_sites.split(",") if s.strip()]

# Optional comma-separated preset watchlist URLs (models or specific forums)
_raw_watchlist = os.getenv("FEED_WATCHLIST", "")
FEED_WATCHLIST = [u.strip() for u in _raw_watchlist.split(",") if u.strip()]

# Streaming domains list
_custom_domains = os.getenv("STREAMING_DOMAINS")
if _custom_domains:
    STREAMING_DOMAINS = [d.strip().lower() for d in _custom_domains.split(",") if d.strip()]
else:
    STREAMING_DOMAINS = [
        # Streamtape & Mirrors
        "streamtape",
        "strtape",
        "strcloud",
        "strtpe",
        "streamta.pe",
        "tapecontent",
        "shavetape",
        "scloud.online",
        "tapeadsenjoyer",
        "watchadsontape",
        "tapeblocker",
        "adblockeronstape",
        "advertape",
        # LPlayGo / iPlayGo / LuluStream & Mirrors
        "lplaygo",
        "iplaygo",
        "luluvido",
        "luluvise",
        "lulustream",
        "luluvdo",
        "playgo.",
        "lplay.to",
        # Vidara & Mirrors
        "vidara",
        # StreamFiles & Mirrors
        "streamfile",
        "streamfiles",
        # ABStream & Mirrors
        "abstream",
        "abysscdn",
        # Uqload & Mirrors
        "uqload",
        # StreamCash & Mirrors
        "streamcash",
        # Doodstream & Mirrors
        "doodstream",
        "dood.",
        "ds2play",
        "do0od",
        "d000d",
        "d0o0d",
        # StreamWish & Mirrors
        "streamwish",
        "wishembed",
        "wishfast",
        "flaswish",
        "swhoi",
        "sfastwish",
        "embedwish",
        # FileLions & Mirrors
        "filelions",
        "lionembed",
        # DropLoad, MixDrop, StreamRuby, Cloudfam
        "dropload",
        "mixdrop",
        "mdzsmutpcvykb",
        "streamruby",
        "cloudfam",
        "cloudfam.io",
    ]

# Message clean title max length
MAX_TITLE_LENGTH = int(os.getenv("MAX_TITLE_LENGTH", "120"))

# Max posts to fetch per forum page (DropMMS has 24-25 posts per page)
MAX_POSTS_PER_FORUM = int(os.getenv("MAX_POSTS_PER_FORUM", "25"))

# Telegram flood wait protection delay (seconds)
POST_SEND_DELAY = float(os.getenv("POST_SEND_DELAY", "1.5"))

# HTTP Request Timeout (seconds)
REQUEST_TIMEOUT = int(os.getenv("REQUEST_TIMEOUT", "15"))

# Default LiveCamRips link mode: "streaming" (default), "both", "page"
DEFAULT_LIVECAM_LINK_MODE = os.getenv("DEFAULT_LIVECAM_LINK_MODE", "streaming").strip().lower()

# Search Mode for Sites 1-4: "model" (default, LiveCam model profile search) or "video" (direct video keyword search)
DEFAULT_SEARCH_MODE = os.getenv("SEARCH_MODE", "model").strip().lower()

# Proxy configuration
# NOTE: Set SCRAPER_PROXY on Render so Telegram Bot API (httpx) stays direct (0 proxy bandwidth)
# and only Cloudflare-blocked scraper requests fall back to the residential proxy.
HTTP_PROXY = os.getenv("HTTP_PROXY", "").strip()
HTTPS_PROXY = os.getenv("HTTPS_PROXY", "").strip()
SCRAPER_PROXY = os.getenv("SCRAPER_PROXY", "").strip()

PROXIES = {}
if HTTP_PROXY:
    PROXIES["http"] = HTTP_PROXY
if HTTPS_PROXY:
    PROXIES["https"] = HTTPS_PROXY

SCRAPER_PROXIES = {}
if SCRAPER_PROXY:
    SCRAPER_PROXIES["http"] = SCRAPER_PROXY
    SCRAPER_PROXIES["https"] = SCRAPER_PROXY
elif PROXIES:
    SCRAPER_PROXIES = dict(PROXIES)
