# db.py
"""
Lightweight SQLite database manager for FileScrapper bot.
Handles persistent channel links, auto-feed settings, and seen posts tracking.
Uses Python's standard sqlite3 library (zero external dependencies).
"""

import sqlite3
import hashlib
import logging
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

DB_PATH = Path(__file__).resolve().parent / "filescrapper.db"


@contextmanager
def get_connection():
    """Yield a managed SQLite connection that commits and always closes."""
    conn = sqlite3.connect(DB_PATH, timeout=15.0)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    """Initialize database tables with indexes."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")

        # 1. Connected Channels / Groups table
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS channels (
                channel_id INTEGER PRIMARY KEY,
                title TEXT,
                username TEXT,
                category_url TEXT,
                is_active INTEGER DEFAULT 1,
                added_by INTEGER,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )

        # 2. Seen Posts (to prevent duplicate auto-posting to channels / forum topics)
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS seen_posts (
                post_url TEXT PRIMARY KEY,
                title TEXT,
                site_key TEXT DEFAULT '',
                first_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        cursor.execute("PRAGMA table_info(seen_posts)")
        seen_cols = [r[1] for r in cursor.fetchall()]
        if "site_key" not in seen_cols:
            cursor.execute("ALTER TABLE seen_posts ADD COLUMN site_key TEXT DEFAULT ''")
        if "url_hash" not in seen_cols:
            cursor.execute("ALTER TABLE seen_posts ADD COLUMN url_hash TEXT DEFAULT ''")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_seen_posts_hash ON seen_posts(url_hash)")

        # 2b. Forum Topic Registry (maps site_key -> Telegram message_thread_id)
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS site_topics (
                site_key TEXT PRIMARY KEY,
                chat_id INTEGER NOT NULL,
                topic_name TEXT NOT NULL,
                thread_id INTEGER NOT NULL,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )

        # 2c. Per-Site Feed Sources (specific model profiles or forum categories to poll)
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS feed_sources (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                site_key TEXT NOT NULL,
                source_type TEXT NOT NULL DEFAULT 'model',
                label TEXT NOT NULL,
                source_url TEXT NOT NULL UNIQUE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )

        # 3. Key-Value Bot Settings
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT
            )
            """
        )

        # 4. Short URL Reference Cache (to keep Telegram callback_data well under 64-byte limit)
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS url_cache (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                url TEXT UNIQUE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )

        # 5. User Host Preferences (e.g. streamtape, vidara, all - Default: streamtape)
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS user_preferences (
                user_id INTEGER PRIMARY KEY,
                preferred_host TEXT DEFAULT 'streamtape',
                livecam_link_mode TEXT DEFAULT 'streaming',
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        # Ensure livecam_link_mode column exists in user_preferences for existing databases
        cursor.execute("PRAGMA table_info(user_preferences)")
        cols = [r[1] for r in cursor.fetchall()]
        if "livecam_link_mode" not in cols:
            cursor.execute("ALTER TABLE user_preferences ADD COLUMN livecam_link_mode TEXT DEFAULT 'streaming'")

        # Auto-migrate any existing rows with legacy default 'vidara' to 'streamtape'
        cursor.execute("UPDATE user_preferences SET preferred_host = 'streamtape' WHERE preferred_host = 'vidara'")

        conn.commit()
        logger.info("✅ Database initialized successfully at %s", DB_PATH)


# --- Channel Management ---

def add_or_update_channel(channel_id: int, title: str, username: str = None, category_url: str = None, added_by: int = None) -> bool:
    """Link a channel with a target category URL."""
    try:
        with get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO channels (channel_id, title, username, category_url, is_active, added_by, created_at)
                VALUES (?, ?, ?, ?, 1, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(channel_id) DO UPDATE SET
                    title = excluded.title,
                    username = COALESCE(excluded.username, channels.username),
                    category_url = COALESCE(excluded.category_url, channels.category_url),
                    is_active = 1
                """,
                (channel_id, title, username, category_url, added_by),
            )
            conn.commit()
            return True
    except Exception as e:
        logger.error(f"Error adding channel {channel_id}: {e}")
        return False


def get_channel(channel_id: int):
    """Fetch single channel configuration."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM channels WHERE channel_id = ?", (channel_id,))
        row = cursor.fetchone()
        return dict(row) if row else None


def get_all_active_channels() -> list[dict]:
    """Retrieve all active channels configured for auto-feed."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM channels WHERE is_active = 1")
        return [dict(row) for row in cursor.fetchall()]


def remove_channel(channel_id: int) -> bool:
    """Unlink and delete a channel from auto-feed."""
    try:
        with get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM channels WHERE channel_id = ?", (channel_id,))
            conn.commit()
            return cursor.rowcount > 0
    except Exception as e:
        logger.error(f"Error removing channel {channel_id}: {e}")
        return False


# --- Seen Posts Tracker ---

def compute_url_hash(post_url: str) -> str:
    """Compute canonical 10-char SHA-1 hash for a post URL (trailing-slash & host-case invariant)."""
    clean = (post_url or "").strip().split("#")[0]
    try:
        parsed = urlparse(clean)
        if parsed.scheme and parsed.netloc:
            path = (parsed.path or "/").rstrip("/") or "/"
            norm = f"{parsed.scheme.lower()}://{parsed.netloc.lower()}{path}"
            if parsed.query:
                norm += f"?{parsed.query}"
        else:
            norm = clean.rstrip("/")
    except Exception:
        norm = clean.rstrip("/")
    return hashlib.sha1(norm.encode("utf-8", errors="ignore")).hexdigest()[:10]


def is_post_seen(post_url: str) -> bool:
    """Check if a post (by exact URL or canonical URL hash) has already been seen."""
    u_hash = compute_url_hash(post_url)
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT 1 FROM seen_posts WHERE post_url = ? OR (url_hash != '' AND url_hash = ?) LIMIT 1",
            (post_url, u_hash),
        )
        return cursor.fetchone() is not None


def mark_post_seen(post_url: str, title: str = "", site_key: str = ""):
    """Record a post as posted to avoid duplicates."""
    u_hash = compute_url_hash(post_url)
    try:
        with get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO seen_posts (post_url, title, site_key, url_hash, first_seen)
                VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(post_url) DO UPDATE SET
                    site_key = CASE WHEN excluded.site_key != '' THEN excluded.site_key ELSE seen_posts.site_key END,
                    url_hash = CASE WHEN excluded.url_hash != '' THEN excluded.url_hash ELSE seen_posts.url_hash END
                """,
                (post_url, title, site_key, u_hash),
            )
            conn.commit()
    except Exception as e:
        logger.error(f"Error marking post as seen: {e}")


def bulk_mark_posts_seen(items: list[tuple[str, str]], site_key: str = ""):
    """Record multiple posts as seen in a single transaction (used for baseline seeding)."""
    if not items:
        return
    try:
        with get_connection() as conn:
            cursor = conn.cursor()
            cursor.executemany(
                """
                INSERT OR IGNORE INTO seen_posts (post_url, title, site_key, url_hash, first_seen)
                VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
                """,
                [(url, title or "", site_key, compute_url_hash(url)) for url, title in items if url],
            )
            conn.commit()
    except Exception as e:
        logger.error(f"Error bulk-marking posts seen for {site_key}: {e}")


def bulk_mark_hashes_seen(hashes: list[str], site_key: str = ""):
    """Restore compact URL hashes from pinned backup state into seen_posts."""
    if not hashes:
        return
    try:
        with get_connection() as conn:
            cursor = conn.cursor()
            cursor.executemany(
                """
                INSERT OR IGNORE INTO seen_posts (post_url, title, site_key, url_hash, first_seen)
                VALUES (?, '', ?, ?, CURRENT_TIMESTAMP)
                """,
                [(f"hash://{h}", site_key, h) for h in hashes if isinstance(h, str) and h],
            )
            conn.commit()
    except Exception as e:
        logger.error(f"Error restoring seen hashes for {site_key}: {e}")


def has_seen_posts_for_site(site_key: str) -> bool:
    """Check whether any baseline/seen posts exist for a given feed site."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT 1 FROM seen_posts WHERE site_key = ? LIMIT 1", (site_key,))
        return cursor.fetchone() is not None


def get_recent_seen_urls_by_site(limit_per_site: int = 8) -> dict[str, list[str]]:
    """Return recent seen post URLs grouped by site_key."""
    grouped: dict[str, list[str]] = {}
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT site_key, post_url
            FROM seen_posts
            WHERE site_key != '' AND post_url NOT LIKE 'hash://%'
            ORDER BY rowid DESC
            """
        )
        for row in cursor.fetchall():
            sk = row["site_key"]
            bucket = grouped.setdefault(sk, [])
            if len(bucket) < limit_per_site:
                bucket.append(row["post_url"])
    return grouped


def get_recent_seen_hashes_by_site(limit_per_site: int = 12) -> dict[str, list[str]]:
    """Return compact 10-char URL hashes grouped by site_key for dense pinned backups."""
    grouped: dict[str, list[str]] = {}
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT site_key, post_url, url_hash
            FROM seen_posts
            WHERE site_key != ''
            ORDER BY rowid DESC
            """
        )
        for row in cursor.fetchall():
            sk = row["site_key"]
            h = row["url_hash"] or compute_url_hash(row["post_url"])
            bucket = grouped.setdefault(sk, [])
            if h not in bucket and len(bucket) < limit_per_site:
                bucket.append(h)
    return grouped


# --- Forum Topic Registry ---

def get_site_topic(site_key: str, chat_id: int | None = None) -> int | None:
    """Get stored Telegram forum message_thread_id for a feed site."""
    with get_connection() as conn:
        cursor = conn.cursor()
        if chat_id is not None:
            cursor.execute(
                "SELECT thread_id FROM site_topics WHERE site_key = ? AND chat_id = ?",
                (site_key, int(chat_id)),
            )
        else:
            cursor.execute("SELECT thread_id FROM site_topics WHERE site_key = ?", (site_key,))
        row = cursor.fetchone()
        return int(row["thread_id"]) if row else None


def set_site_topic(site_key: str, chat_id: int, topic_name: str, thread_id: int) -> bool:
    """Persist Telegram forum topic ID mapping for a site."""
    try:
        with get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO site_topics (site_key, chat_id, topic_name, thread_id, updated_at)
                VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(site_key) DO UPDATE SET
                    chat_id = excluded.chat_id,
                    topic_name = excluded.topic_name,
                    thread_id = excluded.thread_id,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (site_key, int(chat_id), topic_name, int(thread_id)),
            )
            conn.commit()
            return True
    except Exception as e:
        logger.error(f"Error saving topic mapping for {site_key}: {e}")
        return False


def get_all_site_topics(chat_id: int | None = None) -> dict[str, dict]:
    """Retrieve all saved site -> forum topic mappings."""
    with get_connection() as conn:
        cursor = conn.cursor()
        if chat_id is not None:
            cursor.execute("SELECT * FROM site_topics WHERE chat_id = ?", (int(chat_id),))
        else:
            cursor.execute("SELECT * FROM site_topics")
        return {row["site_key"]: dict(row) for row in cursor.fetchall()}


def delete_site_topic(site_key: str) -> bool:
    """Remove a stale forum topic mapping so it can be recreated."""
    try:
        with get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM site_topics WHERE site_key = ?", (site_key,))
            conn.commit()
            return cursor.rowcount > 0
    except Exception as e:
        logger.error(f"Error deleting topic mapping for {site_key}: {e}")
        return False


# --- Per-Site Feed Sources (Watched Models & Selected Forums) ---

def add_feed_source(site_key: str, source_url: str, label: str = "", source_type: str = "model") -> bool:
    """Add or update a watched model profile or forum category URL for polling."""
    clean_url = source_url.strip()
    if not clean_url:
        return False
    clean_site = site_key.strip().lower()
    clean_type = source_type.strip().lower() if source_type else "model"
    clean_label = (label or clean_url).strip()
    try:
        with get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO feed_sources (site_key, source_type, label, source_url)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(source_url) DO UPDATE SET
                    site_key = excluded.site_key,
                    source_type = excluded.source_type,
                    label = CASE WHEN excluded.label != '' THEN excluded.label ELSE feed_sources.label END
                """,
                (clean_site, clean_type, clean_label, clean_url),
            )
            conn.commit()
            return True
    except Exception as e:
        logger.error(f"Error adding feed source {clean_url}: {e}")
        return False


def remove_feed_source(source_url_or_id: str | int) -> bool:
    """Remove a watched model or forum source by numeric id or URL."""
    try:
        with get_connection() as conn:
            cursor = conn.cursor()
            val = str(source_url_or_id).strip()
            if val.isdigit():
                cursor.execute("DELETE FROM feed_sources WHERE id = ?", (int(val),))
            else:
                cursor.execute("DELETE FROM feed_sources WHERE source_url = ?", (val,))
            conn.commit()
            return cursor.rowcount > 0
    except Exception as e:
        logger.error(f"Error removing feed source {source_url_or_id}: {e}")
        return False


def get_feed_sources(site_key: str | None = None) -> list[dict]:
    """List watched models/forums globally or for a specific site_key."""
    with get_connection() as conn:
        cursor = conn.cursor()
        if site_key:
            cursor.execute(
                "SELECT * FROM feed_sources WHERE site_key = ? ORDER BY id ASC",
                (site_key.strip().lower(),),
            )
        else:
            cursor.execute("SELECT * FROM feed_sources ORDER BY site_key ASC, id ASC")
        return [dict(row) for row in cursor.fetchall()]


# --- Bot Settings (Key-Value) ---

def get_setting(key: str, default: str = None) -> str:
    """Fetch setting value."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT value FROM settings WHERE key = ?", (key,))
        row = cursor.fetchone()
        return row["value"] if row else default


def set_setting(key: str, value: str):
    """Persist setting value."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value)),
        )
        conn.commit()


# --- URL Short Reference Cache ---

def get_or_create_short_id(url: str) -> int:
    """
    Get or create integer ID for a URL so it fits easily within Telegram's 64-byte callback_data.
    """
    try:
        with get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT id FROM url_cache WHERE url = ?", (url,))
            row = cursor.fetchone()
            if row:
                return row["id"]
            cursor.execute("INSERT OR IGNORE INTO url_cache (url) VALUES (?)", (url,))
            conn.commit()
            if cursor.lastrowid:
                return cursor.lastrowid
            # In case of race condition
            cursor.execute("SELECT id FROM url_cache WHERE url = ?", (url,))
            row = cursor.fetchone()
            return row["id"] if row else 0
    except Exception as e:
        logger.error(f"Error getting short_id for url {url}: {e}")
        return 0


def get_url_from_short_id(short_id: int) -> str | None:
    """Retrieve full URL from short reference ID."""
    try:
        with get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT url FROM url_cache WHERE id = ?", (short_id,))
            row = cursor.fetchone()
            return row["url"] if row else None
    except Exception as e:
        logger.error(f"Error resolving short_id {short_id}: {e}")
        return None


# --- User Preferences (Preferred Host) ---

def get_user_host_preference(user_id: int) -> str:
    """
    Get user's preferred streaming host (default: 'streamtape').
    Possible values: 'streamtape', 'vidara', 'streamfiles', 'iplaygo', 'abstream', 'uqload', 'doodstream', 'streamwish', 'all'
    """
    try:
        with get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT preferred_host FROM user_preferences WHERE user_id = ?", (user_id,))
            row = cursor.fetchone()
            return row["preferred_host"] if row and row["preferred_host"] else "streamtape"
    except Exception as e:
        logger.error(f"Error fetching user preference for {user_id}: {e}")
        return "streamtape"


def set_user_host_preference(user_id: int, host: str) -> bool:
    """Save user's preferred streaming host."""
    try:
        with get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO user_preferences (user_id, preferred_host, updated_at)
                VALUES (?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(user_id) DO UPDATE SET
                    preferred_host = excluded.preferred_host,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (user_id, host.lower().strip()),
            )
            conn.commit()
            return True
    except Exception as e:
        logger.error(f"Error saving host preference for {user_id}: {e}")
        return False


def get_user_link_mode(user_id: int | str) -> str:
    """
    Get user's preferred LiveCam link display mode (default: 'streaming').
    Possible values: 'streaming', 'both', 'page'
    """
    try:
        uid = int(user_id)
        with get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT livecam_link_mode FROM user_preferences WHERE user_id = ?", (uid,))
            row = cursor.fetchone()
            if row and row["livecam_link_mode"]:
                return row["livecam_link_mode"].lower().strip()
            return "streaming"
    except Exception as e:
        logger.error(f"Error fetching livecam link mode for {user_id}: {e}")
        return "streaming"


def set_user_link_mode(user_id: int | str, mode: str) -> bool:
    """
    Save user's preferred LiveCam link display mode ('streaming', 'both', or 'page').
    """
    try:
        uid = int(user_id)
        clean_mode = mode.lower().strip()
        if clean_mode not in ["streaming", "both", "page"]:
            clean_mode = "streaming"

        with get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO user_preferences (user_id, livecam_link_mode, updated_at)
                VALUES (?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(user_id) DO UPDATE SET
                    livecam_link_mode = excluded.livecam_link_mode,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (uid, clean_mode),
            )
            conn.commit()
            return True
    except Exception as e:
        logger.error(f"Error saving livecam link mode for {user_id}: {e}")
        return False


def get_or_record_first_seen(url: str, title: str = "") -> datetime:
    """
    Get or record the first seen timestamp for a URL in UTC and return as datetime.
    Used for platforms without native publication timestamps (e.g. MMSVibex).
    """
    from datetime import timezone
    clean_url = url.strip()
    try:
        with get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT first_seen FROM seen_posts WHERE post_url = ?", (clean_url,))
            row = cursor.fetchone()
            if row and row["first_seen"]:
                try:
                    return datetime.strptime(row["first_seen"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
                except Exception:
                    pass
            now_utc = datetime.now(timezone.utc)
            cursor.execute(
                """
                INSERT OR IGNORE INTO seen_posts (post_url, title, first_seen)
                VALUES (?, ?, CURRENT_TIMESTAMP)
                """,
                (clean_url, title or "Discovered Media"),
            )
            conn.commit()
            return now_utc
    except Exception as e:
        logger.warning(f"Error in get_or_record_first_seen for {url}: {e}")
        from datetime import timezone
        return datetime.now(timezone.utc)


