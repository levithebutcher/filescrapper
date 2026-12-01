# engines/camshowrecordings.py
"""
CamShowRecordings Engine.
Supports CamShowRecordings (camshowrecordings.com) webcam recordings, model archives, and search.
"""

import re
import html
import logging
from datetime import datetime, timezone, timedelta
from urllib.parse import urljoin, quote, quote_plus

from bs4 import BeautifulSoup

from engines.base import (
    BaseEngine,
    UniversalSort,
    IST_TZ,
    _fetch_soup,
    _extract_streaming_links_from_html,
    parse_to_ist,
    format_date_ist,
)

logger = logging.getLogger(__name__)


def is_camshowrecordings_url(url: str) -> bool:
    """Check if URL belongs to camshowrecordings.com."""
    if not url or not isinstance(url, str):
        return False
    return "camshowrecordings.com" in url.lower().strip()


def is_camshowrecordings_video_url(url: str) -> bool:
    """Check if URL represents an individual CamShowRecordings video post."""
    if not is_camshowrecordings_url(url):
        return False
    return bool(re.search(r"/\d{4}/\d{2}/\d{2}/", url))


def is_camshowrecordings_model_url(url: str) -> bool:
    """Check if URL represents a CamShowRecordings model page."""
    if not is_camshowrecordings_url(url):
        return False
    u = url.lower()
    return "/model/" in u or "/models/" in u


def clean_camshow_title(raw_title: str) -> str:
    """Clean recording title by stripping recording prefixes, platform tags, and dates."""
    if not raw_title:
        return "Model"
    cleaned = raw_title
    cleaned = re.sub(r"camshowrecordings\.com", "", cleaned, flags=re.I)
    cleaned = re.sub(r"^stripchat-", "", cleaned, flags=re.I)
    cleaned = re.sub(r"^chaturbate-", "", cleaned, flags=re.I)
    cleaned = re.sub(r"^bongacams-", "", cleaned, flags=re.I)
    cleaned = re.sub(r"^camsoda-", "", cleaned, flags=re.I)
    cleaned = re.sub(r"-\d{2}-\d{2}-\d{2}$", "", cleaned)
    cleaned = re.sub(r"\bstripchat\b", "", cleaned, flags=re.I)
    cleaned = re.sub(r"\brecording\b", "", cleaned, flags=re.I)
    cleaned = re.sub(r"^[\s\-_–—:]+|[\s\-_–—:]+$", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned or "Model"


def extract_model_from_camshow_url(url: str) -> str:
    """Extract and normalize model name from CamShowRecordings URL slug or path."""
    clean_u = url.split("?")[0].split("#")[0].rstrip("/")
    if "/model/" in clean_u:
        slug = clean_u.split("/model/")[-1].split("/")[0]
        return slug.replace("_", " ").replace("-", " ").title()

    m_vid = re.search(r"/\d{4}/\d{2}/\d{2}/(?:[a-zA-Z]+-)?([a-zA-Z0-9_\-]+?)(?:-\d{2}-\d{2}-\d{2})?$", clean_u)
    if m_vid:
        slug = m_vid.group(1)
        return slug.replace("_", " ").replace("-", " ").title()

    return "Model"


def get_camshowrecordings_video_details(video_url: str) -> dict:
    """Fetch video details from CamShowRecordings post, extracting streaming links and metadata."""
    soup = None
    try:
        soup = _fetch_soup(video_url)
    except Exception as e:
        logger.warning(f"Could not fetch CamShowRecordings video details for {video_url}: {e}")
        soup = BeautifulSoup("<html><body></body></html>", "html.parser")

    title = None
    thumbnail = None
    duration = None
    raw_date = None
    streaming_links = []
    seen_links = set()

    # 1. Date extraction from URL or meta
    m_date = re.search(r"/(\d{4})/(\d{2})/(\d{2})/", video_url)
    if m_date:
        y, mo, d = m_date.groups()
        raw_date = f"{y}-{mo}-{d}"

    # 2. Extract title from HTML
    h1 = soup.find("h1")
    if h1:
        title = h1.get_text(strip=True)
    elif soup.title:
        title = soup.title.get_text(strip=True)
    else:
        # Fallback to slug
        slug = video_url.rstrip("/").split("/")[-1]
        title = slug.replace("-", " ").replace("_", " ").title()

    clean_title = clean_camshow_title(title)
    model_name = extract_model_from_camshow_url(video_url)

    # If soup has model link
    for a in soup.find_all("a", href=True):
        if "/model/" in a["href"]:
            cand = a.get_text(strip=True)
            if cand and not cand.lower().startswith("model"):
                model_name = cand
                break

    # 3. Streaming links from iframes, videos, sources, and regex
    for tag in soup.find_all(["iframe", "embed", "source", "video"], src=True):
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

    # 4. Thumbnail
    og_img = soup.find("meta", property="og:image")
    if og_img and og_img.get("content"):
        thumbnail = og_img["content"].strip()
    if not thumbnail:
        art_img = soup.find("img")
        if art_img and art_img.get("src"):
            thumbnail = art_img["src"].strip()

    if thumbnail and not thumbnail.startswith("http"):
        thumbnail = urljoin("https://www.camshowrecordings.com", thumbnail)

    # 5. Webcam network platform
    full_text = f"{video_url} {title} {soup.get_text()}".lower()
    if "chaturbate" in full_text:
        platform = "Chaturbate"
    elif "camsoda" in full_text:
        platform = "CamSoda"
    elif "bongacams" in full_text:
        platform = "BongaCams"
    else:
        platform = "Stripchat"

    date_display = format_date_ist(parse_to_ist(raw_date)) if raw_date else "Recent"

    return {
        "model_name": model_name,
        "title": clean_title or model_name,
        "clean_title": clean_title or model_name,
        "date": date_display,
        "date_ist": date_display,
        "raw_date": raw_date,
        "duration": duration,
        "platform": platform,
        "platform_name": "CamShowRecordings",
        "tags": [model_name, platform],
        "thumbnail": thumbnail,
        "thumbnail_candidates": [thumbnail] if thumbnail else [],
        "streaming_links": streaming_links,
        "video_url": video_url,
        "post_url": video_url,
        "site": "camshowrecordings",
        "is_livecam": True,
    }


def get_camshowrecordings_model_stats(model_url: str) -> dict:
    """Fetch model statistics from CamShowRecordings model page."""
    clean_base = model_url.split("?")[0].split("#")[0].rstrip("/")
    slug = clean_base.split("/model/")[-1].split("/")[0] if "/model/" in clean_base else clean_base.split("/")[-1]
    fallback_name = slug.replace("_", " ").replace("-", " ").title()

    soup = None
    try:
        soup = _fetch_soup(clean_base)
    except Exception as e:
        logger.warning(f"Could not fetch CamShowRecordings model stats for {clean_base}: {e}")

    if not soup:
        return {
            "name": fallback_name,
            "total_pages": 1,
            "total_videos_str": "Available",
            "url": clean_base,
        }

    h1 = soup.find("h1")
    name = h1.get_text(strip=True) if h1 else fallback_name
    name = clean_camshow_title(name)

    pages = []
    for a in soup.find_all("a", href=True):
        href = a["href"]
        m_page = re.search(r"/page/(\d+)/?", href)
        if m_page:
            pages.append(int(m_page.group(1)))

    max_page = max(pages) if pages else 1
    articles = soup.find_all("article") or [a for a in soup.find_all("a", href=True) if re.search(r"/\d{4}/\d{2}/\d{2}/", a["href"])]
    art_count = len(articles)

    if max_page == 1:
        total_str = f"{art_count} videos" if art_count > 0 else "Available"
    else:
        total_str = f"{max_page * 10} ({max_page} Pages)"

    return {
        "name": name,
        "total_pages": max_page,
        "total_videos_str": total_str,
        "url": clean_base,
    }


def _parse_camshow_article(art) -> tuple[dict | None, datetime | None]:
    """Extract normalized video item and optional datetime from a CamShowRecordings article card."""
    a_tag = art.find("a", href=lambda h: h and re.search(r"/\d{4}/\d{2}/\d{2}/", h))
    if not a_tag:
        return None, None

    video_url = urljoin("https://www.camshowrecordings.com", a_tag["href"].strip())

    img = art.find("img")
    thumb = img.get("src") if img else None
    if thumb and not thumb.startswith("http"):
        thumb = urljoin("https://www.camshowrecordings.com", thumb)

    h2 = art.find(["h2", "h3", "h4"])
    raw_title = h2.get_text(strip=True) if h2 else a_tag.get_text(strip=True)
    title = clean_camshow_title(raw_title)

    m_d = re.search(r"/(\d{4})/(\d{2})/(\d{2})/", video_url)
    date_display = "Recent"
    dt_obj = None
    if m_d:
        y, mo, d = m_d.groups()
        dt_obj = datetime(int(y), int(mo), int(d), tzinfo=timezone.utc)
        date_display = dt_obj.strftime("%d %b %Y")

    model_name = extract_model_from_camshow_url(video_url)

    return {
        "video_url": video_url,
        "post_url": video_url,
        "url": video_url,
        "title": title or model_name,
        "clean_title": title or model_name,
        "thumb": thumb,
        "thumbnail": thumb,
        "duration": None,
        "date": date_display,
        "model_name": model_name,
        "platform": "Stripchat",
        "platform_name": "CamShowRecordings",
        "site": "camshowrecordings",
    }, dt_obj


def _is_antibot_block(err_or_soup) -> bool:
    """Detect whether a fetch error or HTML page indicates an anti-bot or proof-of-work gate."""
    text = str(err_or_soup or "").lower()
    return any(
        sig in text
        for sig in (
            "403",
            "forbidden",
            "cloudflare",
            "just a moment",
            "verifygate",
            "<title>bot check</title>",
            "cf-mitigated",
        )
    )


def _extract_camshow_items_from_soup(soup: BeautifulSoup) -> list[tuple[dict, datetime | None]]:
    """Extract normalized video items from article/post containers or direct date-permalink anchors."""
    containers = soup.find_all("article")
    if not containers:
        containers = soup.find_all("div", class_=re.compile(r"post|video|item|thumb|entry", re.I))

    parsed: list[tuple[dict, datetime | None]] = []
    seen_urls: set[str] = set()

    for art in containers:
        item, dt_obj = _parse_camshow_article(art)
        if item and item["video_url"] not in seen_urls:
            seen_urls.add(item["video_url"])
            parsed.append((item, dt_obj))

    if parsed:
        return parsed

    # Fallback: scan direct date-permalink anchors if container wrappers use non-standard classes
    for a_tag in soup.find_all("a", href=lambda h: h and re.search(r"/\d{4}/\d{2}/\d{2}/", h)):
        wrapper = a_tag.parent if a_tag.parent else a_tag
        item, dt_obj = _parse_camshow_article(wrapper)
        if not item:
            video_url = urljoin("https://www.camshowrecordings.com", a_tag["href"].strip())
            if video_url in seen_urls:
                continue
            raw_title = a_tag.get("title") or a_tag.get_text(strip=True) or ""
            title = clean_camshow_title(raw_title)
            model_name = extract_model_from_camshow_url(video_url)
            m_d = re.search(r"/(\d{4})/(\d{2})/(\d{2})/", video_url)
            date_display = "Recent"
            dt_obj = None
            if m_d:
                y, mo, d = m_d.groups()
                dt_obj = datetime(int(y), int(mo), int(d), tzinfo=timezone.utc)
                date_display = dt_obj.strftime("%d %b %Y")
            img = a_tag.find("img")
            thumb = img.get("src") if img else None
            if thumb and not thumb.startswith("http"):
                thumb = urljoin("https://www.camshowrecordings.com", thumb)
            item = {
                "video_url": video_url,
                "post_url": video_url,
                "url": video_url,
                "title": title or model_name,
                "clean_title": title or model_name,
                "thumb": thumb,
                "thumbnail": thumb,
                "duration": None,
                "date": date_display,
                "model_name": model_name,
                "platform": "Stripchat",
                "platform_name": "CamShowRecordings",
                "site": "camshowrecordings",
            }
        if item["video_url"] not in seen_urls:
            seen_urls.add(item["video_url"])
            parsed.append((item, dt_obj))

    return parsed


def get_camshowrecordings_model_videos(
    model_url: str,
    only_today: bool = False,
    limit: int | None = None,
    sort_by: str = "newest",
    start_page: int | None = None,
    **kwargs,
) -> list[dict]:
    """Extract videos from a CamShowRecordings model page."""
    clean_base = model_url.split("?")[0].split("#")[0].rstrip("/")
    req_limit = limit or (50 if not only_today else 200)
    page_to_start = max(1, start_page or 1)
    pages_to_scan = 10 if only_today else max(5, (req_limit + 9) // 10)
    max_pages = page_to_start + pages_to_scan - 1

    videos = []
    seen_urls = set()
    current_page = page_to_start

    while len(videos) < req_limit and current_page <= max_pages:
        target_url = f"{clean_base}/page/{current_page}/" if current_page > 1 else clean_base
        try:
            logger.info(f"📄 Fetching CamShowRecordings model page {current_page}: {target_url}")
            soup = _fetch_soup(target_url)
        except Exception as e:
            logger.warning(f"Could not fetch CamShowRecordings model page {current_page} ({target_url}): {e}")
            if current_page == page_to_start and _is_antibot_block(e):
                raise RuntimeError(
                    "CamShowRecordings blocked the request with an anti-bot / Cloudflare Bot Check gate (HTTP 403)."
                )
            break

        if _is_antibot_block(soup):
            if current_page == page_to_start:
                raise RuntimeError(
                    "CamShowRecordings returned an anti-bot / Bot Check gate instead of model posts."
                )
            break

        parsed_items = _extract_camshow_items_from_soup(soup)
        if not parsed_items:
            break

        hit_older = False
        new_on_page = 0

        for item, dt_obj in parsed_items:
            if item["video_url"] in seen_urls:
                continue

            seen_urls.add(item["video_url"])
            new_on_page += 1

            if only_today and dt_obj:
                now_utc = datetime.now(timezone.utc)
                if dt_obj.date() != now_utc.date():
                    if dt_obj.date() < now_utc.date():
                        hit_older = True
                    continue

            videos.append(item)

            if len(videos) >= req_limit:
                break

        if hit_older or new_on_page == 0:
            break

        current_page += 1

    return videos


def search_camshowrecordings_videos(query: str, page: int = 1, limit: int = 10) -> list[dict]:
    """Search for video recordings on CamShowRecordings by keyword."""
    if not query or not query.strip():
        return []

    norm_q = query.strip()
    search_url = (
        f"https://www.camshowrecordings.com/page/{page}/?s={quote_plus(norm_q)}"
        if page > 1
        else f"https://www.camshowrecordings.com/?s={quote_plus(norm_q)}"
    )

    try:
        soup = _fetch_soup(search_url)
    except Exception as e:
        logger.debug(f"CamShowRecordings video search note for {search_url}: {e}")
        return []

    if _is_antibot_block(soup):
        return []

    results = []
    for item, _ in _extract_camshow_items_from_soup(soup):
        results.append(item)
        if len(results) >= limit:
            break

    return results


def search_camshowrecordings_models(query: str, limit: int = 10) -> list[dict]:
    """Search for models on CamShowRecordings by query."""
    if not query:
        return []

    norm_q = query.strip()
    slug = re.sub(r"[^a-zA-Z0-9_\-]+", "_", norm_q).strip("_").lower()

    results = []
    blocked_err = None

    # Try direct model URL first
    direct_url = f"https://www.camshowrecordings.com/model/{slug}"
    try:
        soup = _fetch_soup(direct_url)
        if _is_antibot_block(soup):
            blocked_err = "CamShowRecordings returned an anti-bot / Bot Check gate instead of model posts."
        elif soup and (soup.find("article") or bool(re.search(r"/\d{4}/\d{2}/\d{2}/", str(soup)))):
            h1 = soup.find("h1")
            name = clean_camshow_title(h1.get_text(strip=True)) if h1 else slug.replace("_", " ").title()
            results.append({
                "name": name,
                "url": direct_url,
                "thumb": None,
            })
    except Exception as e:
        if _is_antibot_block(e):
            blocked_err = "CamShowRecordings blocked the request with an anti-bot / Cloudflare Bot Check gate (HTTP 403)."

    # Try standard WordPress search
    if not results and not blocked_err:
        search_url = f"https://www.camshowrecordings.com/?s={quote_plus(norm_q)}"
        try:
            s_soup = _fetch_soup(search_url)
            if _is_antibot_block(s_soup):
                blocked_err = "CamShowRecordings returned an anti-bot / Bot Check gate instead of search results."
            elif s_soup:
                seen_urls = set()
                for a in s_soup.find_all("a", href=True):
                    h = a["href"].strip()
                    if "/model/" in h and h not in seen_urls:
                        seen_urls.add(h)
                        name = clean_camshow_title(a.get_text(strip=True))
                        if name and name.lower() not in ("model", "models"):
                            results.append({
                                "name": name,
                                "url": h,
                                "thumb": None,
                            })
                            if len(results) >= limit:
                                break
        except Exception as e:
            if _is_antibot_block(e):
                blocked_err = "CamShowRecordings blocked the request with an anti-bot / Cloudflare Bot Check gate (HTTP 403)."
            else:
                logger.debug(f"CamShowRecordings search note: {e}")

    if not results and blocked_err:
        raise RuntimeError(blocked_err)

    return results


def search_camshowrecordings(query: str, limit: int = 10) -> list[dict]:
    """Backward-compatible alias for model search on CamShowRecordings."""
    return search_camshowrecordings_models(query, limit=limit)


class CamShowRecordingsEngine(BaseEngine):
    """CamShowRecordings Engine."""
    name: str = "CamShowRecordings"
    domains: list[str] = ["camshowrecordings.com"]
    supported_sorts: dict[UniversalSort, str] = {
        UniversalSort.NEWEST: "newest",
    }

    def is_listing_url(self, url: str) -> bool:
        return is_camshowrecordings_model_url(url)

    def is_detail_url(self, url: str) -> bool:
        return is_camshowrecordings_video_url(url)

    def get_details(self, url: str) -> dict:
        return get_camshowrecordings_video_details(url)

    def get_listing_items(self, url: str, **kwargs) -> list[dict]:
        return get_camshowrecordings_model_videos(url, **kwargs)

    def search(self, query: str, limit: int = 10, **kwargs) -> list[dict]:
        return search_camshowrecordings(query, limit=limit)
