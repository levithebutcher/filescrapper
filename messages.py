# messages.py
"""
Text Templates for FileScrapper.
Centralizes active static command instructions (/start, /help) and interactive prompts.
"""

import html


def get_welcome_message(user_name: str, bot_name: str = "FileScrapper") -> str:
    """Generate the sleek, minimal /start welcome card."""
    u_esc = html.escape(user_name or "Friend")
    b_esc = html.escape(bot_name)
    return (
        f"<blockquote>⚡ <b>{b_esc}</b> • <i>Media Scraper & Stream Extractor</i></blockquote>\n"
        f"✨ <b>Welcome, {u_esc}!</b>\n\n"
        "Extract verified streaming links, scrape forums & monitor feeds in real-time.\n\n"
        "<b>⚡ Quick Commands:</b>\n"
        "• <code>/today [N]</code> — Today's fresh uploads (DropMMS & LiveCam)\n"
        "• <code>/latest</code> — Latest forum releases\n"
        "• <code>/search &lt;query&gt;</code> — Search topics, models or videos\n"
        "• <code>/scrape &lt;url&gt;</code> — Extract any topic or category\n"
        "• <code>/sethost</code> — Set preferred video player\n"
        "• <code>/channels</code> — 24/7 Channel auto-broadcast\n\n"
        "<blockquote>💡 <i>Tip: Paste any supported link directly in chat to extract instantly.</i></blockquote>"
    )


def get_help_message() -> str:
    """Generate the clean, organized /help user guide."""
    return (
        "<blockquote>📖 <b>FileScrapper User Manual</b></blockquote>\n\n"
        "<b>1️⃣ Instant Extraction</b>\n"
        "Simply send any supported link in chat, or use:\n"
        "• <code>/scrape &lt;post_or_model_url&gt;</code>\n"
        "• <code>/scrape &lt;url&gt; 5</code> (first 5 items)\n"
        "• <code>/scrape &lt;url&gt; 1-10</code> (custom range)\n\n"
        "<b>2️⃣ Date & Range Slices</b>\n"
        "• <code>/today</code> — All uploads from today\n"
        "• <code>/today 4</code> — First 4 uploads from today\n"
        "• <code>/today last 5</code> — Last 5 uploads\n"
        "• <code>/latest</code> — Top 5 newest topics\n\n"
        "<b>3️⃣ Interactive Search</b>\n"
        "• <code>/search</code> — Open interactive platform picker\n"
        "• <code>/search &lt;keyword&gt;</code> — Instant multi-platform search\n\n"
        "<b>4️⃣ Preferences</b>\n"
        "• <code>/sethost</code> — Set preferred streaming player (Streamtape, Vidara, etc.)\n"
        "• <code>/setlink</code> — LiveCam link format (Streaming / Both / Page)\n\n"
        "<b>5️⃣ 24/7 Channel Auto-Poster</b>\n"
        "1. Add bot to your Telegram Channel as <b>Admin</b>.\n"
        "2. Send <code>/setchannel &lt;url&gt;</code> inside the channel.\n"
        "3. The bot will broadcast newly posted items automatically every 15 mins!"
    )


def msg_universal_search_prompt() -> str:
    """Prompt for /search with no arguments."""
    return (
        "<blockquote>"
        "🔍 <b>Universal Search Engine</b>\n\n"
        "Select a platform below or send a search keyword directly in chat:"
        "</blockquote>"
    )


def msg_mmsvibex_video_prompt(card_title: str) -> str:
    """Prompt asking user to choose between Normal Mode and Advance Mode."""
    return (
        "<blockquote>"
        "⚡ <b>MMSVibex Multi-Part Series</b>\n"
        f"🎬 <b>{html.escape(card_title)}</b>\n\n"
        "Select Extraction Mode:\n"
        "• <b>Normal Mode:</b> Single video card + <i>Extract All Parts</i> button\n"
        "• <b>Advance Mode:</b> Automatically extract all parts of this collection"
        "</blockquote>"
    )
