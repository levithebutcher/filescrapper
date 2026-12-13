# engines/ripcams.py
"""
RipCams Engine.
Supports RipCams (ripcams.com) webcam recording playback, model profiles, and search.
"""

import re
import json
import logging
from datetime import datetime, timezone
from urllib.parse import urljoin, quote_plus

from bs4 import BeautifulSoup

from engines.base import (
    BaseEngine,
    UniversalSort,
    IST_TZ,
    _fetch_soup,
    _extract_streaming_links_from_html,
)

logger = logging.getLogger(__name__)


def is_ripcams_url(url: str) -> bool:
    """Check if URL belongs to ripcams.com."""
    if not url or not isinstance(url, str):
        return False
    return "ripcams.com" in url.lower().strip()


def is_ripcams_video_url(url: str) -> bool:
    """Check if URL represents an individual RipCams video."""
    if not is_ripcams_url(url):
        return False
    return "/watch/" in url.lower()


def is_ripcams_model_url(url: str) -> bool:
    """Check if URL represents a RipCams model page."""
    if not is_ripcams_url(url):
        return False
    u = url.lower()
    return "/model/" in u or "/models/" in u


def clean_ripcams_title(raw_title: str) -> str:
    """Clean RipCams title by removing redundant site suffixes and tags."""
    if not raw_title:
        return "Model"
    cleaned = raw_title
    cleaned = re.sub(r"[—–-]\s*ripcams", "", cleaned, flags=re.I)
    cleaned = re.sub(r"Porn Videos & Webcam Recordings", "", cleaned, flags=re.I)
    cleaned = re.sub(r"Webcam Recordings", "", cleaned, flags=re.I)
    cleaned = re.sub(r"Porn Videos", "", cleaned, flags=re.I)
    cleaned = re.sub(r"live cam show", "", cleaned, flags=re.I)
    cleaned = re.sub(r"live cam video", "", cleaned, flags=re.I)
    cleaned = re.sub(r"cam show", "", cleaned, flags=re.I)
    cleaned = re.sub(r"cam video", "", cleaned, flags=re.I)
    cleaned = re.sub(r"on Stripchat", "", cleaned, flags=re.I)
    cleaned = re.sub(r"Stripchat", "", cleaned, flags=re.I)
    cleaned = re.sub(r"^[\s\-_–—:]+|[\s\-_–—:]+$", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned or "Model"


def parse_iso_duration(dur_str: str | None) -> str:
    """Convert ISO 8601 duration (e.g. PT12M44S, PT7M52S) to standard MM:SS or HH:MM:SS."""
    if not dur_str:
        return ""
    dur_str = dur_str.strip()
    m = re.match(r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$", dur_str, re.I)
    if m:
        h, m_val, s = m.groups()
        hours = int(h) if h else 0
        minutes = int(m_val) if m_val else 0
        seconds = int(s) if s else 0
        if hours > 0:
            return f"{hours}:{minutes:02d}:{seconds:02d}"
        return f"{minutes}:{seconds:02d}"
    return dur_str


def parse_ripcams_date(date_raw: str | None, url: str | None = None) -> tuple[str, str]:
    """Parse RipCams ISO uploadDate or URL date slug into readable date and IST string."""
    dt_utc = None
    if date_raw:
        try:
            # Handle ISO formats like 2026-11-21T17:49:00.000Z
            clean_d = date_raw.replace("Z", "+00:00")
            dt_utc = datetime.fromisoformat(clean_d)
        except Exception:
            dt_utc = None

    if not dt_utc and url:
        m = re.search(r"(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})", url)
        if m:
            try:
                y, mo, d, h, mn = map(int, m.groups())
                dt_utc = datetime(y, mo, d, h, mn, tzinfo=timezone.utc)
            except Exception:
                dt_utc = None

    if dt_utc:
        dt_ist = dt_utc.astimezone(IST_TZ)
        date_str = dt_ist.strftime("%d %b %Y, %H:%M")
        return date_str, date_str

    return "Recent", "Recent"


def get_ripcams_video_details(video_url: str) -> dict:
    """Fetch video details from RipCams watch page, parsing JSON-LD and HTML fallbacks."""
    soup = None
    try:
        soup = _fetch_soup(video_url)
    except Exception as e:
        logger.warning(f"Could not fetch RipCams video details for {video_url}: {e}")
        soup = BeautifulSoup("<html><body></body></html>", "html.parser")

    title = None
    description = None
    thumbnail = None
    duration = None
    upload_date = None
    streaming_links = []
    seen_links = set()

    # 1. Parse Schema.org JSON-LD VideoObject
    for s in soup.find_all("script", type="application/ld+json"):
        if not s.string:
            continue
        try:
            data = json.loads(s.string)
            items = data if isinstance(data, list) else [data]
            for item in items:
                if isinstance(item, dict) and item.get("@type") == "VideoObject":
                    title = item.get("name")
                    description = item.get("description")
                    thumbnail = item.get("thumbnailUrl")
                    duration = parse_iso_duration(item.get("duration"))
                    upload_date = item.get("uploadDate")
                    embed_url = item.get("embedUrl")
                    if embed_url and embed_url not in seen_links:
                        seen_links.add(embed_url)
                        streaming_links.append(embed_url)
                    break
            if title:
                break
        except Exception as err:
            logger.debug(f"JSON-LD parse notice for RipCams: {err}")

    # 2. Extract model name from breadcrumbs or links
    model_name = None
    for a in soup.find_all("a", href=True):
        if a["href"].startswith("/model/"):
            cand = a.get_text(strip=True)
            if cand and not cand.lower().startswith("browse all") and not cand.lower().startswith("all from"):
                model_name = clean_ripcams_title(cand)
                break

    # Fallback title & model name from HTML tags or URL slug
    if not title:
        h1 = soup.find("h1")
        if h1:
            title = h1.get_text(strip=True)
        elif soup.title:
            title = soup.title.get_text(strip=True)
        else:
            title = "RipCams Video"

    clean_title = clean_ripcams_title(title)
    if not model_name:
        model_name = clean_title.split("—")[0].split("-")[0].strip() or "Model"

    # 3. Fallback embeds & streaming links from iframes / HTML
    for tag in soup.find_all(["iframe", "embed", "source"], src=True):
        src = tag["src"].strip()
        full_src = urljoin(video_url, src)
        if full_src not in seen_links:
            seen_links.add(full_src)
            streaming_links.append(full_src)

    more_links = _extract_streaming_links_from_html(soup, video_url)
    for ml in more_links:
        if ml not in seen_links:
            seen_links.add(ml)
            streaming_links.append(ml)

    # 4. Fallback thumbnail
    if not thumbnail:
        og_img = soup.find("meta", property="og:image")
        if og_img and og_img.get("content"):
            thumbnail = og_img["content"].strip()

    if thumbnail and not thumbnail.startswith("http"):
        thumbnail = urljoin("https://ripcams.com", thumbnail)

    # 5. Determine originating webcam network platform
    full_text = f"{title} {description or ''} {soup.get_text()}".lower()
    if "chaturbate" in full_text:
        platform = "Chaturbate"
    elif "camsoda" in full_text:
        platform = "CamSoda"
    elif "bongacams" in full_text:
        platform = "BongaCams"
    else:
        platform = "Stripchat"

    date_display, date_ist = parse_ripcams_date(upload_date, video_url)

    return {
        "model_name": model_name,
        "title": clean_title or model_name,
        "clean_title": clean_title or model_name,
        "date": date_display,
        "date_ist": date_ist,
        "raw_date": upload_date,
        "duration": duration,
        "platform": platform,
        "platform_name": "RipCams",
        "tags": [model_name, platform],
        "thumbnail": thumbnail,
        "thumbnail_candidates": [thumbnail] if thumbnail else [],
        "streaming_links": streaming_links,
        "video_url": video_url,
        "post_url": video_url,
        "site": "ripcams",
        "is_livecam": True,
    }


def get_ripcams_model_stats(model_url: str) -> dict:
    """Fetch model statistics (name, total shows, available pages) from RipCams model page."""
    clean_base = model_url.split("?")[0].split("#")[0].rstrip("/")
    # Handle possible trailing copy-paste typos like virgin-pika1
    urls_to_try = [clean_base]
    m_trailing = re.search(r"^(.*?/model/[a-zA-Z0-9_\-]+?)(\d+)$", clean_base)
    if m_trailing:
        urls_to_try.append(m_trailing.group(1))

    soup = None
    final_url = clean_base
    for u in urls_to_try:
        try:
            soup = _fetch_soup(u)
            final_url = u
            if soup and soup.find("article"):
                break
        except Exception:
            continue

    parts = [p for p in final_url.split("/") if p]
    fallback_name = parts[-1].replace("-", " ").title() if parts else "Model"

    if not soup:
        return {
            "name": fallback_name,
            "total_pages": 1,
            "total_videos_str": "Available",
            "url": final_url,
        }

    h1 = soup.find("h1")
    name = clean_ripcams_title(h1.get_text(strip=True)) if h1 else fallback_name

    text = soup.get_text(" ", strip=True)
    m_shows = re.search(r"Recorded shows\s*(\d+)", text, re.I)
    if not m_shows:
        m_shows = re.search(r"(\d+)\s*(?:shows|videos)\b", text, re.I)

    total_count = int(m_shows.group(1)) if m_shows else len(soup.find_all("article"))
    total_pages = max(1, (total_count + 19) // 20) if total_count > 0 else 1

    total_str = f"{total_count} videos ({total_pages} Pages)" if total_pages > 1 else f"{total_count} videos"

    return {
        "name": name,
        "total_pages": total_pages,
        "total_videos_str": total_str,
        "total_count": total_count,
        "url": final_url,
    }


def _parse_ripcams_article(art, fallback_model_name: str | None = None) -> dict | None:
    """Extract normalized video metadata from a RipCams <article> card."""
    a_tag = art.find("a", href=lambda h: h and h.startswith("/watch/"))
    if not a_tag:
        return None

    watch_url = urljoin("https://ripcams.com", a_tag["href"].strip())

    img = art.find("img")
    thumb = img.get("src") if img else None
    if thumb and not thumb.startswith("http"):
        thumb = urljoin("https://ripcams.com", thumb)

    dur_span = art.find("span", class_=re.compile(r"absolute bottom-", re.I))
    duration = dur_span.get_text(strip=True) if dur_span else None

    h3 = art.find("h3")
    raw_title = h3.get_text(strip=True) if h3 else (img.get("alt") if img else "Live Cam Video")
    title = clean_ripcams_title(raw_title)

    m_a = art.find("a", href=lambda h: h and h.startswith("/model/"))
    model_name = clean_ripcams_title(m_a.get_text(strip=True)) if m_a else fallback_model_name
    if not model_name:
        model_name = "Model"

    date_display, _ = parse_ripcams_date(None, watch_url)
    raw_date_iso = None
    m_dt = re.search(r"(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})", watch_url)
    if m_dt:
        try:
            y, mo, d, h, mn = map(int, m_dt.groups())
            raw_date_iso = datetime(y, mo, d, h, mn, tzinfo=timezone.utc).isoformat()
        except Exception:
            raw_date_iso = None

    return {
        "video_url": watch_url,
        "post_url": watch_url,
        "url": watch_url,
        "title": title or model_name,
        "clean_title": title or model_name,
        "thumb": thumb,
        "thumbnail": thumb,
        "duration": duration,
        "date": date_display,
        "raw_date": raw_date_iso,
        "model_name": model_name,
        "platform": "Stripchat",
        "platform_name": "RipCams",
        "site": "ripcams",
    }


def get_ripcams_model_videos(
    model_url: str,
    only_today: bool = False,
    limit: int | None = None,
    sort_by: str = "newest",
    start_page: int | None = None,
    **kwargs,
) -> list[dict]:
    """Extract videos from a RipCams model page, supporting pagination and today's date filter."""
    clean_base = model_url.split("?")[0].split("#")[0].rstrip("/")
    m_trailing = re.search(r"^(.*?/model/[a-zA-Z0-9_\-]+?)(\d+)$", clean_base)
    if m_trailing:
        clean_base = m_trailing.group(1)

    fallback_model = clean_base.split("/")[-1].replace("-", " ").title()
    req_limit = limit or (50 if not only_today else 200)
    page_to_start = max(1, start_page or 1)
    pages_to_scan = 10 if only_today else max(5, (req_limit + 19) // 20)
    max_pages = page_to_start + pages_to_scan - 1

    videos = []
    seen_urls = set()
    current_page = page_to_start

    while len(videos) < req_limit and current_page <= max_pages:
        target_url = f"{clean_base}?page={current_page}" if current_page > 1 else clean_base
        try:
            logger.info(f"📄 Fetching RipCams model page {current_page}: {target_url}")
            soup = _fetch_soup(target_url)
        except Exception as e:
            logger.warning(f"Could not fetch RipCams model page {current_page} ({target_url}): {e}")
            break

        articles = soup.find_all("article")
        if not articles:
            break

        hit_older = False
        new_on_page = 0

        for art in articles:
            item = _parse_ripcams_article(art, fallback_model_name=fallback_model)
            if not item or item["video_url"] in seen_urls:
                continue

            seen_urls.add(item["video_url"])
            new_on_page += 1

            # Check today's date filter if required
            if only_today:
                m_slug_date = re.search(r"(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})", item["video_url"])
                if m_slug_date:
                    y, mo, d, h, mn = map(int, m_slug_date.groups())
                    dt_utc = datetime(y, mo, d, h, mn, tzinfo=timezone.utc)
                    dt_ist = dt_utc.astimezone(IST_TZ)
                    now_ist = datetime.now(timezone.utc).astimezone(IST_TZ)
                    if dt_ist.date() != now_ist.date():
                        if dt_ist.date() < now_ist.date():
                            hit_older = True
                        continue

            videos.append(item)

            if len(videos) >= req_limit:
                break

        if hit_older or new_on_page == 0:
            break

        current_page += 1

    return videos


def search_ripcams_videos(query: str, page: int = 1, limit: int = 10) -> list[dict]:
    """Search for videos on RipCams by keyword or model name."""
    if not query or not query.strip():
        return []

    q_search = query.strip().replace("-", " ")
    search_url = f"https://ripcams.com/search?q={quote_plus(q_search)}"
    if page > 1:
        search_url += f"&page={page}"

    try:
        soup = _fetch_soup(search_url)
    except Exception as e:
        logger.warning(f"RipCams video search failed for {search_url}: {e}")
        return []

    results = []
    seen_urls = set()
    for art in soup.find_all("article"):
        item = _parse_ripcams_article(art)
        if not item or item["video_url"] in seen_urls:
            continue
        seen_urls.add(item["video_url"])
        results.append(item)
        if len(results) >= limit:
            break

    return results


def search_ripcams_models(query: str, limit: int = 10) -> list[dict]:
    """Search for models on RipCams by query."""
    if not query:
        return []

    # Clean query: replace hyphens with spaces for reliable search results
    norm_q = query.strip()
    q_search = norm_q.replace("-", " ")

    search_url = f"https://ripcams.com/search?q={quote_plus(q_search)}"
    results = []
    seen_urls = set()

    try:
        soup = _fetch_soup(search_url)
    except Exception as e:
        logger.warning(f"RipCams search failed for {search_url}: {e}")
        soup = None

    if soup:
        for a in soup.find_all("a", href=lambda h: h and h.startswith("/model/")):
            href = a["href"].strip()
            full_url = urljoin("https://ripcams.com", href)
            clean_url = full_url.split("?")[0].rstrip("/")
            if clean_url in seen_urls:
                continue

            name = clean_ripcams_title(a.get_text(strip=True))
            if not name or name.lower() in ("models", "all models"):
                continue

            q_clean = norm_q.lower().replace("-", " ").replace("_", " ")
            name_clean = name.lower().replace("-", " ").replace("_", " ")
            if q_clean not in name_clean and name_clean not in q_clean:
                q_tokens = set(q_clean.split())
                name_tokens = set(name_clean.split())
                if not q_tokens.intersection(name_tokens):
                    continue

            thumb = None
            parent_art = a.find_parent("article")
            if parent_art:
                img = parent_art.find("img")
                if img and img.get("src"):
                    thumb = urljoin("https://ripcams.com", img["src"])

            seen_urls.add(clean_url)
            results.append({
                "name": name,
                "url": clean_url,
                "thumb": thumb,
            })
            if len(results) >= limit:
                break

    # Also probe direct slug URL if no search results found
    if not results:
        direct_slug = re.sub(r"[^a-zA-Z0-9_\-]+", "-", norm_q).strip("-").lower()
        direct_url = f"https://ripcams.com/model/{direct_slug}"
        try:
            m_soup = _fetch_soup(direct_url)
            if m_soup and m_soup.find("article"):
                h1 = m_soup.find("h1")
                name = clean_ripcams_title(h1.get_text(strip=True)) if h1 else direct_slug.replace("-", " ").title()
                results.append({
                    "name": name,
                    "url": direct_url,
                    "thumb": None,
                })
        except Exception:
            pass

    return results


class RipCamsEngine(BaseEngine):
    """RipCams Engine."""
    name: str = "RipCams"
    domains: list[str] = ["ripcams.com"]
    supported_sorts: dict[UniversalSort, str] = {
        UniversalSort.NEWEST: "newest",
    }

    def is_listing_url(self, url: str) -> bool:
        return is_ripcams_model_url(url)

    def is_detail_url(self, url: str) -> bool:
        return is_ripcams_video_url(url)

    def get_details(self, url: str) -> dict:
        return get_ripcams_video_details(url)

    def get_listing_items(self, url: str, **kwargs) -> list[dict]:
        return get_ripcams_model_videos(url, **kwargs)

    def search(self, query: str, limit: int = 10, **kwargs) -> list[dict]:
        return search_ripcams_models(query, limit=limit)
