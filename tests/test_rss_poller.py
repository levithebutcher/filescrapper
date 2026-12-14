import sys
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch, MagicMock, AsyncMock
from datetime import datetime, timezone, timedelta
from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


class TestLightweightDateParser(unittest.TestCase):
    """Verify stdlib-based date parser upgrades and pinned-topic Invision fixes."""

    def test_parse_rfc2822_ordinals_and_ist_suffix(self):
        from engines.base import parse_to_ist

        # RFC-2822 UTC -> IST (+5:30)
        dt_rfc = parse_to_ist("Sun, 13 Dec 2026 04:44:16 +0000")
        self.assertIsNotNone(dt_rfc)
        self.assertEqual((dt_rfc.day, dt_rfc.hour, dt_rfc.minute), (13, 10, 14))

        # Ordinals ('13th')
        dt_ord = parse_to_ist("Dec 13th, 2026 at 04:00 PM IST")
        self.assertIsNotNone(dt_ord)
        self.assertEqual((dt_ord.year, dt_ord.month, dt_ord.day, dt_ord.hour), (2026, 12, 13, 16))

        dt_ord2 = parse_to_ist("1st Jan 2026")
        self.assertIsNotNone(dt_ord2)
        self.assertEqual((dt_ord2.year, dt_ord2.month, dt_ord2.day), (2026, 1, 1))

    def test_parse_relative_extended_phrases_and_weekdays(self):
        from engines.base import parse_relative_to_ist, IST_TZ

        self.assertIsNotNone(parse_relative_to_ist("an hour ago"))
        self.assertIsNotNone(parse_relative_to_ist("a day ago"))
        self.assertIsNotNone(parse_relative_to_ist("a minute ago"))
        self.assertIsNotNone(parse_relative_to_ist("2 wks ago"))
        self.assertIsNotNone(parse_relative_to_ist("3 mos ago"))
        self.assertIsNotNone(parse_relative_to_ist("10 secs ago"))

        dt_wd = parse_relative_to_ist("Monday at 9:30 PM")
        self.assertIsNotNone(dt_wd)
        self.assertEqual(dt_wd.weekday(), 0)
        self.assertEqual((dt_wd.hour, dt_wd.minute), (21, 30))
        now_ist = datetime.now(timezone.utc).astimezone(IST_TZ)
        self.assertLessEqual(dt_wd, now_ist)

    def test_invision_pinned_old_topics_do_not_break_today_scan(self):
        from engines.invision import _extract_topics_from_soup
        from engines.base import IST_TZ

        now_ist = datetime.now(timezone.utc).astimezone(IST_TZ)
        today_iso = now_ist.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        old_iso = (now_ist - timedelta(days=10)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        html = f"""
        <ul>
            <li class="ipsDataItem ipsDataItem_pinned">
                <h4 class="ipsDataItem_title"><a href="https://dropmms.com/topic/1-rules/">Pinned Rules</a></h4>
                <div class="ipsDataItem_meta"><time datetime="{old_iso}">10 days ago</time></div>
            </li>
            <li class="ipsDataItem" data-pinned="1">
                <h4 class="ipsDataItem_title"><a href="https://dropmms.com/topic/2-notice/">Notice</a></h4>
                <div class="ipsDataItem_meta"><time datetime="{old_iso}">10 days ago</time></div>
            </li>
            <li class="ipsDataItem">
                <span class="ipsBadge ipsBadge_pinned">Pinned</span>
                <h4 class="ipsDataItem_title"><a href="https://dropmms.com/topic/3-faq/">FAQ</a></h4>
                <div class="ipsDataItem_meta"><time datetime="{old_iso}">10 days ago</time></div>
            </li>
            <li class="ipsDataItem">
                <h4 class="ipsDataItem_title"><a href="https://dropmms.com/topic/99-fresh/">Fresh Today Video</a></h4>
                <div class="ipsDataItem_meta"><time datetime="{today_iso}">Just now</time></div>
            </li>
        </ul>
        """
        soup = BeautifulSoup(html, "html.parser")
        topics, hit_older, _ = _extract_topics_from_soup(
            soup,
            "https://dropmms.com/forum/2-general/",
            seen=set(),
            limit=10,
            active_date_filter="today",
        )
        self.assertFalse(hit_older)
        self.assertEqual(len(topics), 1)
        self.assertEqual(topics[0]["url"], "https://dropmms.com/topic/99-fresh/")


class TestRssPollerAndTopicRouting(unittest.IsolatedAsyncioTestCase):
    """Verify multi-site RSS polling, baseline flood guard, topic routing, and pinned state recovery."""

    def setUp(self):
        import db
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.orig_db_path = db.DB_PATH
        db.DB_PATH = Path(self.tmp_dir.name) / "test_rss.db"
        db.init_db()

    def tearDown(self):
        import db
        db.DB_PATH = self.orig_db_path
        self.tmp_dir.cleanup()

    async def test_send_post_card_passes_message_thread_id_and_raises_on_error(self):
        from handlers.delivery import send_post_card

        bot = MagicMock()
        bot.send_message = AsyncMock()
        bot.send_photo = AsyncMock()

        details = {
            "title": "Sample Drop",
            "post_url": "https://dropmms.com/topic/1-sample/",
            "streaming_links": ["https://streamtape.com/v/abc"],
            "site": "dropmms",
            "platform_name": "DropMMS",
        }

        with patch("handlers.delivery.download_image_bytes", return_value=None):
            await send_post_card(bot, -1005985055443, details, message_thread_id=4)
            bot.send_message.assert_awaited_once()
            self.assertEqual(bot.send_message.await_args.kwargs.get("message_thread_id"), 4)

            bot.send_message.reset_mock()
            await send_post_card(bot, 12345, details)
            self.assertNotIn("message_thread_id", bot.send_message.await_args.kwargs)

            bot.send_message.side_effect = RuntimeError("Bad Request: message thread not found")
            with self.assertRaises(RuntimeError):
                await send_post_card(bot, -1005985055443, details, message_thread_id=4, raise_on_error=True)

    async def test_poll_site_feed_baseline_flood_guard_and_incremental_updates(self):
        import db
        from handlers.rss_poller import SiteFeedConfig, poll_site_feed

        fresh_iso = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
        items_cycle1 = [
            {"title": "Newest Post", "url": "https://mmstown.com/topic/30-new/", "date": fresh_iso},
            {"title": "Older Post 2", "url": "https://mmstown.com/topic/29-old/", "date": fresh_iso},
            {"title": "Older Post 1", "url": "https://mmstown.com/topic/28-old/", "date": fresh_iso},
        ]

        bot = MagicMock()
        bot.create_forum_topic = AsyncMock(return_value=MagicMock(message_thread_id=77))

        feed = SiteFeedConfig(
            site_key="mmstown",
            topic_name="MMSTown",
            fetch_latest=lambda: items_cycle1,
            fetch_details=lambda u: {"title": f"Details {u}", "post_url": u, "site": "mmstown", "date": fresh_iso},
        )

        with patch.dict("handlers.rss_poller._KNOWN_GROUP_TOPICS", {}, clear=True), \
             patch("handlers.rss_poller.send_post_card", new_callable=AsyncMock) as mock_send, \
             patch("handlers.rss_poller.asyncio.sleep", new_callable=AsyncMock):
            changed = await poll_site_feed(bot, -1005985055443, feed)
            self.assertTrue(changed)
            # Only latest 1 sent on initial baseline; older items bulk-marked seen
            mock_send.assert_awaited_once()
            self.assertEqual(mock_send.await_args.kwargs["message_thread_id"], 77)
            self.assertEqual(mock_send.await_args.args[2]["post_url"], "https://mmstown.com/topic/30-new/")
            self.assertTrue(db.is_post_seen("https://mmstown.com/topic/29-old/"))
            self.assertTrue(db.is_post_seen("https://mmstown.com/topic/28-old/"))

            # Re-running with same items delivers nothing
            mock_send.reset_mock()
            changed2 = await poll_site_feed(bot, -1005985055443, feed)
            self.assertFalse(changed2)
            mock_send.assert_not_called()

            # Cycle 2 with one truly new post reuses topic 77 without recreating
            bot.create_forum_topic.reset_mock()
            feed2 = SiteFeedConfig(
                site_key="mmstown",
                topic_name="MMSTown",
                fetch_latest=lambda: [{"title": "Brand New", "url": "https://mmstown.com/topic/31-fresh/", "date": fresh_iso}] + items_cycle1,
                fetch_details=lambda u: {"title": "Brand New", "post_url": u, "site": "mmstown", "date": fresh_iso},
            )
            changed3 = await poll_site_feed(bot, -1005985055443, feed2)
            self.assertTrue(changed3)
            bot.create_forum_topic.assert_not_called()
            mock_send.assert_awaited_once()
            self.assertEqual(mock_send.await_args.args[2]["post_url"], "https://mmstown.com/topic/31-fresh/")

    async def test_poll_site_feed_recreates_deleted_topic_on_thread_not_found(self):
        import db
        from handlers.rss_poller import SiteFeedConfig, poll_site_feed

        db.set_site_topic("mmsvibex", -1005985055443, "MmsVibeX", 12)
        db.mark_post_seen("https://mmsvibex.life/old/", "Old", site_key="mmsvibex")

        bot = MagicMock()
        bot.create_forum_topic = AsyncMock(return_value=MagicMock(message_thread_id=88))

        fresh_iso = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        feed = SiteFeedConfig(
            site_key="mmsvibex",
            topic_name="MmsVibeX",
            fetch_latest=lambda: [{"title": "Fresh Clip", "url": "https://mmsvibex.life/fresh/", "date": fresh_iso}],
            fetch_details=lambda u: {"title": "Fresh Clip", "post_url": u, "site": "mmsvibex", "date": fresh_iso},
        )

        with patch("handlers.rss_poller.send_post_card", new_callable=AsyncMock) as mock_send, \
             patch("handlers.rss_poller.asyncio.sleep", new_callable=AsyncMock):
            mock_send.side_effect = [RuntimeError("Bad Request: message thread not found"), None]
            changed = await poll_site_feed(bot, -1005985055443, feed)

        self.assertTrue(changed)
        bot.create_forum_topic.assert_awaited_once_with(chat_id=-1005985055443, name="MmsVibeX")
        self.assertEqual(db.get_site_topic("mmsvibex", -1005985055443), 88)
        self.assertEqual(mock_send.await_count, 2)

    async def test_pinned_state_sync_and_recovery_after_db_reset(self):
        import db
        from handlers.rss_poller import sync_state_to_pinned, restore_state_from_pinned

        group_id = -1005985055443
        db.set_site_topic("dropmms", group_id, "DropMMS", 4)
        db.set_site_topic("mmstown", group_id, "MMSTown", 9)
        db.mark_post_seen("https://dropmms.com/topic/10-test/", "Test 10", site_key="dropmms")

        sent_texts = []
        bot = MagicMock()

        async def _fake_send(chat_id, text, **kwargs):
            sent_texts.append(text)
            return MagicMock(message_id=501)

        bot.send_message = AsyncMock(side_effect=_fake_send)
        bot.pin_chat_message = AsyncMock()

        ok = await sync_state_to_pinned(bot, group_id)
        self.assertTrue(ok)
        self.assertEqual(len(sent_texts), 1)
        bot.pin_chat_message.assert_awaited_once()

        # Simulate Render ephemeral wipe: fresh empty SQLite DB
        with tempfile.TemporaryDirectory() as wipe_dir:
            db.DB_PATH = Path(wipe_dir) / "wiped.db"
            db.init_db()
            self.assertEqual(db.get_all_site_topics(group_id), {})
            self.assertFalse(db.is_post_seen("https://dropmms.com/topic/10-test/"))

            bot.get_chat = AsyncMock(
                return_value=MagicMock(pinned_message=MagicMock(message_id=501, text=sent_texts[0]))
            )
            restored = await restore_state_from_pinned(bot, group_id)
            self.assertTrue(restored)
            self.assertEqual(db.get_site_topic("dropmms", group_id), 4)
            self.assertEqual(db.get_site_topic("mmstown", group_id), 9)
            self.assertTrue(db.is_post_seen("https://dropmms.com/topic/10-test/"))

    async def test_poll_site_feed_livecam_uses_send_livecam_card_with_thread_id(self):
        import db
        from handlers.rss_poller import SiteFeedConfig, poll_site_feed

        db.set_site_topic("livecamrips", -1005985055443, "LiveCamRips", 17)
        db.mark_post_seen("https://livecamrips.to/video/100", "Old Cam", site_key="livecamrips")

        fresh_iso = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        bot = MagicMock()
        feed = SiteFeedConfig(
            site_key="livecamrips",
            topic_name="LiveCamRips",
            fetch_latest=lambda: [{"title": "CamModel", "url": "https://livecamrips.to/video/200", "raw_date": fresh_iso}],
            fetch_details=lambda u: {"title": "CamModel", "video_url": u, "site": "livecam", "raw_date": fresh_iso},
            use_livecam_card=True,
        )

        with patch("handlers.rss_poller.send_livecam_card", new_callable=AsyncMock) as mock_cam_send, \
             patch("handlers.rss_poller.send_post_card", new_callable=AsyncMock) as mock_post_send, \
             patch("handlers.rss_poller.asyncio.sleep", new_callable=AsyncMock):
            changed = await poll_site_feed(bot, -1005985055443, feed)

        self.assertTrue(changed)
        mock_post_send.assert_not_called()
        mock_cam_send.assert_awaited_once()
        self.assertEqual(mock_cam_send.await_args.kwargs["message_thread_id"], 17)
        self.assertTrue(mock_cam_send.await_args.kwargs["raise_on_error"])

    async def test_watchlist_only_gating_and_per_model_polling(self):
        import db
        from handlers.rss_poller import SiteFeedConfig, poll_site_feed, detect_feed_source_from_url

        self.assertEqual(
            detect_feed_source_from_url("https://livecamrips.to/model/36773/GoddessAnna")[0],
            "livecamrips",
        )
        self.assertEqual(
            detect_feed_source_from_url("https://dropmms.com/forum/4-desi-new/"),
            ("dropmms", "forum", "4 Desi New"),
        )
        self.assertEqual(
            detect_feed_source_from_url("https://gulabihub.com/sample-post/")[0],
            "gulabihub",
        )
        self.assertEqual(
            detect_feed_source_from_url("https://mmsmaza.im/sample-post/")[0],
            "mmsmaza",
        )

        bot = MagicMock()
        bot.create_forum_topic = AsyncMock(return_value=MagicMock(message_thread_id=88))
        fetched_urls = []

        fresh_iso = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()

        def _fetch_model(src_url: str):
            fetched_urls.append(src_url)
            return [
                {"title": "Latest Clip", "url": f"{src_url.rstrip('/')}/vid-2", "date": fresh_iso},
                {"title": "Older Clip", "url": f"{src_url.rstrip('/')}/vid-1", "date": fresh_iso},
            ]

        feed = SiteFeedConfig(
            site_key="leakedzone",
            topic_name="LeakedZone",
            feed_mode="watchlist_only",
            fetch_url_items=_fetch_model,
            fetch_details=lambda u: {"title": "Clip", "post_url": u, "site": "leakedzone", "date": fresh_iso},
        )

        # Empty watchlist -> must NOT poll or send
        with patch("handlers.rss_poller.send_post_card", new_callable=AsyncMock) as mock_send:
            changed_empty = await poll_site_feed(bot, -1005985055443, feed)
            self.assertFalse(changed_empty)
            self.assertEqual(fetched_urls, [])
            mock_send.assert_not_called()

        # Add 1 watched model -> polls only that model and sends latest 1
        db.add_feed_source("leakedzone", "https://leakedzone.com/samplemodel", label="SampleModel", source_type="model")
        with patch("handlers.rss_poller.send_post_card", new_callable=AsyncMock) as mock_send, \
             patch("handlers.rss_poller.asyncio.sleep", new_callable=AsyncMock):
            changed_watched = await poll_site_feed(bot, -1005985055443, feed)
            self.assertTrue(changed_watched)
            self.assertEqual(fetched_urls, ["https://leakedzone.com/samplemodel"])
            mock_send.assert_awaited_once()
            self.assertEqual(mock_send.await_args.kwargs["message_thread_id"], 8)
            self.assertEqual(
                mock_send.await_args.args[2]["post_url"],
                "https://leakedzone.com/samplemodel/vid-2",
            )
            self.assertTrue(db.is_post_seen("https://leakedzone.com/samplemodel/vid-1"))

    async def test_watch_commands_callbacks_and_pinned_sources_restore(self):
        import db
        from handlers.rss_poller import sync_state_to_pinned, restore_state_from_pinned
        from handlers.watchlist import watch_command, handle_watchlist_callback

        group_id = -1005985055443

        # 1. /watch direct URL
        update = MagicMock()
        update.effective_user = MagicMock(id=99999)
        update.effective_message = MagicMock()
        update.effective_message.chat_id = 12345
        update.effective_message.reply_text = AsyncMock()
        context = MagicMock()
        context.bot = MagicMock()
        context.user_data = {}
        context.args = ["https://ripcams.com/model/virgin_pika"]

        with patch("handlers.watchlist._is_owner", return_value=True), \
             patch("handlers.watchlist._sync_pinned_best_effort", new_callable=AsyncMock):
            await watch_command(update, context)
            sources = db.get_feed_sources("ripcams")
            self.assertEqual(len(sources), 1)
            self.assertEqual(sources[0]["source_url"], "https://ripcams.com/model/virgin_pika")

        # 2. Forum toggle callback (DropMMS Forum 4 ON then OFF)
        forum_url = "https://dropmms.com/forum/4-desi-new/"
        sid = db.get_or_create_short_id(forum_url)
        cb_update = MagicMock()
        cb_update.effective_user = MagicMock(id=99999)
        cb_update.callback_query = MagicMock()
        cb_update.callback_query.answer = AsyncMock()
        cb_update.callback_query.edit_message_text = AsyncMock()

        with patch("handlers.watchlist._is_owner", return_value=True), \
             patch("handlers.watchlist._sync_pinned_best_effort", new_callable=AsyncMock), \
             patch("handlers.watchlist._render_forum_toggle_menu", new_callable=AsyncMock):
            handled = await handle_watchlist_callback(f"wt_toggle:dropmms:{sid}", cb_update, context)
            self.assertTrue(handled)
            self.assertEqual(len(db.get_feed_sources("dropmms")), 1)

        # 3. Sync & Restore preserves feed_sources after DB wipe
        sent_texts = []
        bot = MagicMock()
        bot.send_message = AsyncMock(side_effect=lambda chat_id, text, **kw: sent_texts.append(text) or MagicMock(message_id=701))
        bot.pin_chat_message = AsyncMock()
        await sync_state_to_pinned(bot, group_id)

        with tempfile.TemporaryDirectory() as wipe_dir:
            db.DB_PATH = Path(wipe_dir) / "wiped_watch.db"
            db.init_db()
            self.assertEqual(db.get_feed_sources(), [])
            bot.get_chat = AsyncMock(return_value=MagicMock(pinned_message=MagicMock(message_id=701, text=sent_texts[0])))
            restored = await restore_state_from_pinned(bot, group_id)
            self.assertTrue(restored)
            self.assertEqual(len(db.get_feed_sources("ripcams")), 1)
            self.assertEqual(len(db.get_feed_sources("dropmms")), 1)

    def test_kvs_xvideo_key_normalization_and_leakedzone_dot_slugs(self):
        from bs4 import BeautifulSoup
        from engines.kvs import search_kvs, search_kvs_models
        from engines.leakedzone import search_leakedzone_models
        from engines.base import _fetch_soup, _try_cf_fetch

        # 1. 'xvideo' key must hit x-video.tube (not hornysapiens.com)
        with patch("engines.kvs.get_kvs_listing_items", return_value=[]) as mock_list:
            search_kvs("xvideo", "sample")
            self.assertIn("https://x-video.tube/search/sample/", mock_list.call_args[0][0])

        with patch("engines.kvs._fetch_soup", return_value=None):
            # Verify search_kvs_models resolves candidate URLs against x-video.tube
            with patch("engines.kvs._fetch_soup") as mock_fetch:
                mock_soup = BeautifulSoup(
                    "<html><title>Polly - X-video</title><a href='/videos/123/clip'>Clip</a></html>",
                    "html.parser",
                )
                mock_fetch.return_value = mock_soup
                res = search_kvs_models("xvideo", "polly", limit=5)
                self.assertTrue(any("https://x-video.tube/" in m["url"] for m in res))

        # 2. LeakedZone creators regex matches slugs containing dots and trailing slashes
        lz_html = """
        <html><body>
            <a href="https://leakedzone.com/sample.creator/">Sample.Creator</a>
        </body></html>
        """
        with patch("engines.leakedzone._fetch_soup", return_value=BeautifulSoup(lz_html, "html.parser")):
            lz_res = search_leakedzone_models("sample", limit=5)
            self.assertTrue(any(m["slug"] == "sample.creator" for m in lz_res))

        # 3. _fetch_soup handles curl_cffi-style HTTPError (with .response.status_code) as HTTP Error 404/403
        class CustomCfHttpError(Exception):
            def __init__(self, status_code):
                self.response = MagicMock(status_code=status_code, reason="Forbidden")
                super().__init__(f"HTTP Error {status_code}: Forbidden")

        with patch("engines.base._fetch_url", side_effect=CustomCfHttpError(403)):
            with self.assertRaises(RuntimeError) as ctx:
                _fetch_soup("https://livecamrips.to/search/test")
            self.assertIn("HTTP Error 403", str(ctx.exception))

        # 4. _try_cf_fetch rotates browser profiles on 403 and preserves last_resp
        mock_sess = MagicMock()
        r_403 = MagicMock(status_code=403)
        r_200 = MagicMock(status_code=200)
        mock_sess.get.side_effect = [r_403, r_200]
        with patch("engines.base.get_cffi_session", return_value=mock_sess), \
             patch("engines.base.HAS_CLOUDSCRAPER", False):
            got = _try_cf_fetch("https://desijugar.me/", {"Referer": "https://desijugar.me/"}, 10, ("chrome131", "chrome124"))
            self.assertIs(got, r_200)

    def test_direct_first_proxy_fallback_and_mmsmaza_beauty(self):
        import requests
        from engines.base import _fetch_url, download_image_bytes
        from engines.wordpress import is_wp_locker_url
        from handlers.rss_poller import detect_feed_source_from_url

        self.assertTrue(is_wp_locker_url("https://mmsmaza.beauty/sample-clip/"))
        self.assertEqual(detect_feed_source_from_url("https://mmsmaza.beauty/sample-clip/")[0], "mmsmaza")

        r_403 = MagicMock(status_code=403)
        r_403.raise_for_status.side_effect = requests.exceptions.HTTPError("403 Forbidden")
        r_200 = MagicMock(status_code=200, text="<html>ok</html>")

        # 1. Direct succeeds -> proxy never touched
        with patch("engines.base.SCRAPER_PROXIES", {"https": "http://u:p@proxy:7777"}), \
             patch("engines.base._try_cf_fetch", return_value=r_200) as mock_cf:
            got = _fetch_url("https://livecamrips.to/search/test", timeout=5)
            self.assertIs(got, r_200)
            mock_cf.assert_called_once()
            self.assertFalse(mock_cf.call_args.kwargs.get("use_proxy", False))

        # 2. Direct gets 403 -> single fallback call with use_proxy=True
        with patch("engines.base.SCRAPER_PROXIES", {"https": "http://u:p@proxy:7777"}), \
             patch("engines.base._try_cf_fetch", side_effect=[r_403, r_200]) as mock_cf, \
             patch("engines.base._session.get", return_value=r_403):
            got = _fetch_url("https://livecamrips.to/search/test", timeout=5)
            self.assertIs(got, r_200)
            self.assertEqual(mock_cf.call_count, 2)
            self.assertFalse(mock_cf.call_args_list[0].kwargs.get("use_proxy", False))
            self.assertTrue(mock_cf.call_args_list[1].kwargs.get("use_proxy", False))

        # 3. Image downloads always keep allow_proxy=False
        with patch("engines.base._fetch_url", return_value=MagicMock(status_code=404, content=b"")) as mock_fu:
            download_image_bytes("https://example.com/thumb.jpg")
            self.assertFalse(mock_fu.call_args.kwargs.get("allow_proxy", True))

    async def test_wt_add_enforces_domain_lock_against_kvs_mixup(self):
        import db
        from handlers.watchlist import handle_watchlist_callback

        hs_url = "https://hornysapiens.com/models/angela-white/"
        sid = db.get_or_create_short_id(hs_url)
        cb_update = MagicMock()
        cb_update.effective_user = MagicMock(id=99999)
        cb_update.callback_query = MagicMock()
        cb_update.callback_query.answer = AsyncMock()
        cb_update.callback_query.edit_message_text = AsyncMock()
        context = MagicMock()
        context.bot = MagicMock()
        context.user_data = {f"watch_cand_{sid}": {"name": "Angela White", "url": hs_url}}

        with patch("handlers.watchlist._is_owner", return_value=True), \
             patch("handlers.watchlist._sync_pinned_best_effort", new_callable=AsyncMock):
            # Even if callback says xvideo, domain lock saves under hornysapiens!
            handled = await handle_watchlist_callback(f"wt_add:xvideo:{sid}", cb_update, context)
            self.assertTrue(handled)
            self.assertEqual(db.get_feed_sources("xvideo"), [])
            hs_rows = db.get_feed_sources("hornysapiens")
            self.assertEqual(len(hs_rows), 1)
            self.assertEqual(hs_rows[0]["source_url"], hs_url)

    async def test_one_hour_freshness_filter_and_rolling_deploy_cooldown(self):
        import time
        import db
        from handlers.rss_poller import SiteFeedConfig, poll_site_feed, poll_forum_feeds

        fresh_iso = (datetime.now(timezone.utc) - timedelta(minutes=15)).isoformat()
        stale_iso = (datetime.now(timezone.utc) - timedelta(minutes=180)).isoformat()

        # 1. Listing items > 60m old must NEVER call fetch_details or send
        detail_calls = []
        feed = SiteFeedConfig(
            site_key="xvideo",
            topic_name="X-Video Tube",
            fetch_latest=lambda: [
                {"title": "Fresh Video", "url": "https://x-video.tube/video/101/fresh/"},
                {"title": "Very Old Video", "url": "https://x-video.tube/video/99/old/", "date": stale_iso},
            ],
            fetch_details=lambda u: detail_calls.append(u) or (
                {"title": "Fresh Video", "post_url": u, "site": "xvideo", "date": fresh_iso}
                if "fresh" in u
                else {"title": "Old", "post_url": u, "site": "xvideo", "date": stale_iso}
            ),
        )
        bot = MagicMock()
        with patch("handlers.rss_poller.send_post_card", new_callable=AsyncMock) as mock_send, \
             patch("handlers.rss_poller.asyncio.sleep", new_callable=AsyncMock):
            await poll_site_feed(bot, -1005985055443, feed)
            self.assertEqual(detail_calls, ["https://x-video.tube/video/101/fresh/"])
            mock_send.assert_awaited_once()
            self.assertTrue(db.is_post_seen("https://x-video.tube/video/99/old"))  # trailing slash hash invariance!

        # 2. Stale item on detail page (where listing had no date) is skipped & marked seen
        detail_calls.clear()
        feed_detail_stale = SiteFeedConfig(
            site_key="thotchicks",
            topic_name="ThotChicks",
            fetch_latest=lambda: [{"title": "Archived Clip", "url": "https://thotchicks.com/archived-clip/"}],
            fetch_details=lambda u: {"title": "Archived Clip", "post_url": u, "site": "thotchicks", "date": stale_iso},
        )
        with patch("handlers.rss_poller.send_post_card", new_callable=AsyncMock) as mock_send:
            await poll_site_feed(bot, -1005985055443, feed_detail_stale)
            mock_send.assert_not_called()
            self.assertTrue(db.is_post_seen("https://thotchicks.com/archived-clip/"))

        # 3. Timeless cold start seeds silently (0 spam), then Cycle 2 sends newly appearing timeless post
        cycle_items = [{"title": "Old Timeless", "url": "https://mmsvibex.life/timeless-1/"}]
        feed_timeless = SiteFeedConfig(
            site_key="mmsvibex",
            topic_name="MmsVibeX",
            fetch_latest=lambda: cycle_items,
            fetch_details=lambda u: {"title": "Timeless", "post_url": u, "site": "mmsvibex", "date": None},
        )
        with patch("handlers.rss_poller.send_post_card", new_callable=AsyncMock) as mock_send, \
             patch("handlers.rss_poller.asyncio.sleep", new_callable=AsyncMock):
            await poll_site_feed(bot, -1005985055443, feed_timeless)
            mock_send.assert_not_called()
            self.assertTrue(db.is_post_seen("https://mmsvibex.life/timeless-1/"))

            cycle_items.insert(0, {"title": "Brand New Timeless", "url": "https://mmsvibex.life/timeless-2/"})
            await poll_site_feed(bot, -1005985055443, feed_timeless)
            mock_send.assert_awaited_once()

        # 4. Rolling deploy cooldown prevents immediate re-poll if last_poll was recent
        db.set_setting("last_poll_-1005985055443", str(int(time.time()) - 120))
        with patch("handlers.rss_poller.poll_site_feed", new_callable=AsyncMock) as mock_poll_site:
            ran = await poll_forum_feeds(bot, -1005985055443)
            self.assertFalse(ran)
            mock_poll_site.assert_not_called()

    async def test_poll_forum_feeds_sends_general_cycle_notification(self):
        import db
        from handlers.rss_poller import SiteFeedConfig, poll_forum_feeds

        fresh_iso = (datetime.now(timezone.utc) - timedelta(minutes=8)).isoformat()
        db.set_site_topic("dropmms", -1005985055443, "DropMMS", 4)
        db.mark_post_seen("https://dropmms.com/topic/1-old/", "Old", site_key="dropmms")

        feeds = [
            SiteFeedConfig(
                site_key="dropmms",
                topic_name="DropMMS",
                fetch_latest=lambda: [{"title": "Fresh Drop", "url": "https://dropmms.com/topic/2-fresh/", "date": fresh_iso}],
                fetch_details=lambda u: {"title": "Fresh Drop", "post_url": u, "site": "invision", "date": fresh_iso},
            ),
            SiteFeedConfig(
                site_key="leakedzone",
                topic_name="LeakedZone",
                feed_mode="watchlist_only",
            ),
            SiteFeedConfig(
                site_key="omaal63",
                topic_name="Omaal63",
                fetch_latest=lambda: (_ for _ in ()).throw(RuntimeError("HTTP 403")),
                fetch_details=lambda u: {},
            ),
        ]

        bot = MagicMock()
        bot.send_message = AsyncMock(return_value=MagicMock(message_id=900))
        bot.edit_message_text = AsyncMock()
        bot.pin_chat_message = AsyncMock()
        bot.get_chat = AsyncMock(return_value=MagicMock(pinned_message=None))

        with patch("handlers.rss_poller.get_active_site_feeds", return_value=feeds), \
             patch("handlers.rss_poller.send_post_card", new_callable=AsyncMock), \
             patch("handlers.rss_poller.sync_state_to_pinned", new_callable=AsyncMock), \
             patch("handlers.rss_poller.asyncio.sleep", new_callable=AsyncMock):
            changed = await poll_forum_feeds(bot, -1005985055443, ignore_cooldown=True)
            self.assertTrue(changed)
            bot.send_message.assert_awaited_once()
            kwargs = bot.send_message.await_args.kwargs
            self.assertEqual(kwargs["chat_id"], -1005985055443)
            self.assertNotIn("message_thread_id", kwargs)
            self.assertFalse(kwargs["disable_notification"])
            self.assertIn("Auto-Feed Cycle Complete", kwargs["text"])
            self.assertIn("DropMMS:</b> +1", kwargs["text"])
            self.assertIn("Omaal63", kwargs["text"])
            self.assertIn("1 watchlist-only site(s) idle", kwargs["text"])

            # Quiet 0-new cycle sends silent notification to General topic
            bot.send_message.reset_mock()
            feeds_quiet = [
                SiteFeedConfig(
                    site_key="dropmms",
                    topic_name="DropMMS",
                    fetch_latest=lambda: [{"title": "Fresh Drop", "url": "https://dropmms.com/topic/2-fresh/", "date": fresh_iso}],
                    fetch_details=lambda u: {"title": "Fresh Drop", "post_url": u, "site": "invision", "date": fresh_iso},
                ),
            ]
            with patch("handlers.rss_poller.get_active_site_feeds", return_value=feeds_quiet):
                changed_quiet = await poll_forum_feeds(bot, -1005985055443, ignore_cooldown=True)
                self.assertFalse(changed_quiet)
                bot.send_message.assert_awaited_once()
                q_kwargs = bot.send_message.await_args.kwargs
                self.assertTrue(q_kwargs["disable_notification"])
                self.assertIn("No new posts within", q_kwargs["text"])


if __name__ == "__main__":
    unittest.main()
