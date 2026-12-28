import copy
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from datetime import UTC, datetime, timedelta, timezone
from unittest.mock import patch

from core.feeds import (
    deliver_digest_file,
    execute_digest_recipe,
    flush_pending_usb_runs,
    is_recipe_due,
    list_pending_usb_runs,
    migrate_web_articles_index_to_feed_items,
    prepare_pending_usb_runs,
    record_clipper_event_in_feed_store,
    refresh_all_enabled_feeds,
    refresh_feed,
    resolve_digest_output_format,
    resolve_pending_usb_file,
    select_items_for_recipe,
)
from core.feeds.parser import _CONTENT_NS, _DC_NS
from core.user_state import UserStateStore
from core.user_state_feeds import DigestRecipe
from core.web_articles.models import WEB_ARTICLES_INDEX_FILE, WebArticle, WebArticleBlock


def _u(host: str, path: str = "/") -> str:
    return "https" + "://" + host + path


def _make_sample_rss(host: str) -> bytes:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:content="{_CONTENT_NS}" xmlns:dc="{_DC_NS}">
  <channel>
    <title>Test Feed</title>
    <link>{_u(host, '/')}</link>
    <item>
      <title>Article One</title>
      <link>{_u(host, '/post-1?utm_source=rss')}</link>
      <guid>g-1</guid>
      <dc:creator>Alice</dc:creator>
      <pubDate>Mon, 03 Aug 2026 08:00:00 GMT</pubDate>
      <description>Short summary</description>
      <content:encoded><![CDATA[<p>{' '.join(f'Word{i}' for i in range(60))}</p>]]></content:encoded>
    </item>
    <item>
      <title>Article Two</title>
      <link>{_u(host, '/post-2')}</link>
      <guid>g-2</guid>
      <pubDate>Tue, 04 Aug 2026 09:00:00 GMT</pubDate>
      <description>Another summary</description>
      <content:encoded><![CDATA[<p>{' '.join(f'Text{i}' for i in range(60))}</p>]]></content:encoded>
    </item>
  </channel>
</rss>
""".encode()


class TestFeedsStage2(unittest.TestCase):
    def test_migrate_web_articles_index_idempotent_and_preserves_state(self):
        with tempfile.TemporaryDirectory() as td:
            lib_dir = os.path.join(td, "web_articles")
            os.makedirs(lib_dir, exist_ok=True)
            art_fb2 = os.path.join(lib_dir, "essay.fb2")
            dig_fb2 = os.path.join(lib_dir, "weekend.fb2")
            with open(art_fb2, "wb") as fh:
                fh.write(b"<FictionBook/>")
            with open(dig_fb2, "wb") as fh:
                fh.write(b"<FictionBook/>")

            index_entries = [
                {
                    "filename": "essay.fb2",
                    "url": _u("example.com", "/essay?utm_source=x"),
                    "canonical_url": _u("example.com", "/essay"),
                    "domain": "example.com",
                    "site_name": "Example Blog",
                    "title": "Deep Essay",
                    "author": "Jane Doe",
                    "word_count": 1500,
                    "reading_minutes": 7,
                    "saved_ts": 1785800000.0,
                },
                {
                    "kind": "digest",
                    "filename": "weekend.fb2",
                    "title": "Weekend Digest",
                    "articles_count": 3,
                    "reading_minutes": 18,
                    "saved_ts": 1785900000.0,
                },
            ]
            with open(os.path.join(lib_dir, WEB_ARTICLES_INDEX_FILE), "w", encoding="utf-8") as fh:
                json.dump(index_entries, fh)

            with UserStateStore(os.path.join(td, "user_state.db")) as store:
                st1 = migrate_web_articles_index_to_feed_items(store, lib_dir)
                self.assertEqual(st1["imported_items"], 1)
                self.assertEqual(st1["imported_runs"], 1)

                items = store.list_web_feed_items()
                self.assertEqual(len(items), 1)
                self.assertEqual(items[0].source_kind, "clipper")
                self.assertEqual(items[0].local_fb2_path, art_fb2)
                self.assertEqual(items[0].state, "inbox")

                store.set_web_feed_items_state([items[0].id], "digest_queue")
                st2 = migrate_web_articles_index_to_feed_items(store, lib_dir)
                self.assertEqual(st2["imported_items"], 0)
                self.assertEqual(st2["existing_items"], 1)
                self.assertEqual(st2["imported_runs"], 0)
                self.assertEqual(store.get_web_feed_item(items[0].id).state, "digest_queue")
                self.assertEqual(len(store.list_digest_runs()), 1)

    def test_record_clipper_event_clip_and_digest(self):
        with tempfile.TemporaryDirectory() as td:
            with UserStateStore(os.path.join(td, "user_state.db")) as store:
                item = record_clipper_event_in_feed_store(
                    store,
                    {
                        "kind": "clip",
                        "saved_path": "/tmp/clipped.fb2",
                        "title": "Clipped Article",
                        "author": "Bob",
                        "url": _u("example.org", "/story"),
                        "word_count": 900,
                        "reading_minutes": 5,
                    },
                    now_iso="2026-08-06T10:00:00Z",
                )
                self.assertIsNotNone(item)
                self.assertEqual(item.source_kind, "clipper")
                self.assertEqual(item.local_fb2_path, "/tmp/clipped.fb2")

                run = record_clipper_event_in_feed_store(
                    store,
                    {
                        "kind": "digest",
                        "saved_path": "/tmp/tabs.fb2",
                        "title": "Tabs Digest",
                        "articles_count": 4,
                        "reading_minutes": 16,
                    },
                    now_iso="2026-08-06T10:05:00Z",
                )
                self.assertIsNotNone(run)
                self.assertEqual(run.title, "Tabs Digest")
                self.assertEqual(run.articles_count, 4)

    def test_refresh_feed_and_refresh_all_enabled_feeds(self):
        with tempfile.TemporaryDirectory() as td:
            feed_ok_url = _u("example.com", "/good/rss.xml")
            feed_err_url = _u("example.com", "/bad/rss.xml")
            rss_bytes = _make_sample_rss("example.com")

            def fake_fetcher(url: str, **_kw):
                if url == feed_ok_url:
                    return rss_bytes, url, "application/rss+xml"
                raise RuntimeError("HTTP 503 Unavailable")

            with UserStateStore(os.path.join(td, "user_state.db")) as store:
                f_ok = store.create_web_feed(feed_ok_url, "Good Feed", folder="Tech")
                f_err = store.create_web_feed(feed_err_url, "Bad Feed", folder="Tech")
                store.create_web_feed(_u("example.com", "/disabled/rss"), "Disabled Feed", enabled=False)

                progress_calls = []
                results = refresh_all_enabled_feeds(
                    store,
                    fetcher=fake_fetcher,
                    progress_cb=lambda idx, tot, title: progress_calls.append((idx, tot, title)),
                    now_iso="2026-08-07T08:00:00Z",
                )
                self.assertEqual(len(results), 2)
                self.assertEqual(len(progress_calls), 2)

                by_id = {r.feed_id: r for r in results}
                self.assertTrue(by_id[f_ok.id].ok)
                self.assertEqual(by_id[f_ok.id].new_items, 2)
                self.assertFalse(by_id[f_err.id].ok)
                self.assertIn("503", by_id[f_err.id].error)
                self.assertIn("503", store.get_web_feed(f_err.id).last_error)

                res2 = refresh_feed(store, store.get_web_feed(f_ok.id), fetcher=fake_fetcher)
                self.assertTrue(res2.ok)
                self.assertEqual(res2.new_items, 0)
                self.assertEqual(res2.updated_items, 2)

    def test_is_recipe_due_all_schedule_kinds(self):
        now = datetime(2026, 8, 9, 10, 0, tzinfo=UTC)

        r_manual = DigestRecipe(id=1, name="M", schedule_kind="manual")
        self.assertFalse(is_recipe_due(r_manual, now=now, pending_items_count=10))

        r_disabled = DigestRecipe(id=2, name="D", enabled=False, schedule_kind="daily")
        self.assertFalse(is_recipe_due(r_disabled, now=now))

        r_daily_due = DigestRecipe(
            id=3,
            name="Daily",
            schedule_kind="daily",
            schedule_config_json='{"time": "07:30"}',
            last_run_at="2026-08-08T08:00:00Z",
        )
        self.assertTrue(is_recipe_due(r_daily_due, now=now))

        r_daily_done = DigestRecipe(
            id=4,
            name="DailyDone",
            schedule_kind="daily",
            schedule_config_json='{"time": "07:30"}',
            last_run_at="2026-08-09T07:35:00Z",
        )
        self.assertFalse(is_recipe_due(r_daily_done, now=now))

        r_weekly_due = DigestRecipe(
            id=5,
            name="Weekly",
            schedule_kind="weekly",
            schedule_config_json='{"weekday": 6, "time": "09:00"}',
            last_run_at="2026-08-02T09:05:00Z",
        )
        self.assertTrue(is_recipe_due(r_weekly_due, now=now))

        r_interval = DigestRecipe(
            id=6,
            name="Int",
            schedule_kind="interval_hours",
            schedule_config_json='{"hours": 6}',
            last_run_at="2026-08-09T03:00:00Z",
        )
        self.assertTrue(is_recipe_due(r_interval, now=now))

        r_count = DigestRecipe(
            id=7,
            name="Cnt",
            schedule_kind="on_count",
            schedule_config_json='{"threshold": 3}',
        )
        self.assertFalse(is_recipe_due(r_count, now=now, pending_items_count=2))
        self.assertTrue(is_recipe_due(r_count, now=now, pending_items_count=3))

    def test_is_recipe_due_respects_local_timezone_for_daily_and_weekly(self):
        # UTC+3: 07:31 local == 04:31 UTC (до 07:30 UTC, но после 07:30 локального времени)
        tz_plus3 = timezone(timedelta(hours=3))
        r_daily = DigestRecipe(
            id=11,
            name="Morning Local",
            schedule_kind="daily",
            schedule_config_json='{"time": "07:30"}',
            last_run_at="2026-08-08T05:00:00Z",
        )
        self.assertFalse(is_recipe_due(r_daily, now=datetime(2026, 8, 9, 7, 29, tzinfo=tz_plus3)))
        self.assertTrue(is_recipe_due(r_daily, now=datetime(2026, 8, 9, 7, 31, tzinfo=tz_plus3)))

        r_daily_already_ran = DigestRecipe(
            id=12,
            name="Morning Done Local",
            schedule_kind="daily",
            schedule_config_json='{"time": "07:30"}',
            last_run_at="2026-08-09T04:30:30Z",
        )
        self.assertFalse(is_recipe_due(r_daily_already_ran, now=datetime(2026, 8, 9, 7, 31, tzinfo=tz_plus3)))

        # UTC-5: воскресенье 22:00 local == понедельник 03:00 UTC
        tz_minus5 = timezone(timedelta(hours=-5))
        sunday_night_local = datetime(2026, 8, 9, 22, 0, tzinfo=tz_minus5)
        r_weekly_sun_due = DigestRecipe(
            id=13,
            name="Sunday Evening",
            schedule_kind="weekly",
            schedule_config_json='{"weekday": 6, "time": "21:00"}',
            last_run_at="2026-08-03T02:05:00Z",
        )
        self.assertTrue(is_recipe_due(r_weekly_sun_due, now=sunday_night_local))

        r_weekly_sun_done = DigestRecipe(
            id=14,
            name="Sunday Evening Done",
            schedule_kind="weekly",
            schedule_config_json='{"weekday": 6, "time": "21:00"}',
            last_run_at="2026-08-10T02:05:00Z",
        )
        self.assertFalse(is_recipe_due(r_weekly_sun_done, now=sunday_night_local))

        # UTC+3: суббота 22:00 UTC == воскресенье 01:00 UTC+3 (ещё до 09:00 локального времени)
        r_weekly_sun_p3 = DigestRecipe(
            id=16,
            name="Sunday Morning +3",
            schedule_kind="weekly",
            schedule_config_json='{"weekday": 6, "time": "09:00"}',
            last_run_at="2026-08-02T06:05:00Z",
        )
        self.assertFalse(is_recipe_due(r_weekly_sun_p3, now=datetime(2026, 8, 9, 1, 0, tzinfo=tz_plus3)))
        self.assertTrue(is_recipe_due(r_weekly_sun_p3, now=datetime(2026, 8, 9, 9, 5, tzinfo=tz_plus3)))

        # Рецепт на понедельник 02:00 не должен срабатывать в воскресенье 22:00 локального времени
        r_weekly_mon = DigestRecipe(
            id=15,
            name="Monday Early",
            schedule_kind="weekly",
            schedule_config_json='{"weekday": 0, "time": "02:00"}',
            last_run_at="2026-08-03T07:05:00Z",
        )
        self.assertFalse(is_recipe_due(r_weekly_mon, now=sunday_night_local))

    def test_scheduler_manager_check_now_preserves_local_timezone(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication

        from core.workers import FeedSchedulerManager

        _ = QApplication.instance() or QApplication([])
        tz_plus3 = timezone(timedelta(hours=3))
        with tempfile.TemporaryDirectory() as td:
            with UserStateStore(os.path.join(td, "user_state.db")) as store:
                store.upsert_web_feed_item(url=_u("example.org", "/tz1"), title="TZ Post", state="inbox")
                rec = store.create_digest_recipe(
                    "Morning Local",
                    schedule_kind="daily",
                    schedule_config={"time": "07:30"},
                )
                mgr = FeedSchedulerManager(
                    store_provider=lambda: store,
                    output_dir_provider=lambda: td,
                    auto_refresh_feeds=False,
                    auto_build_due_recipes=False,
                )
                self.assertEqual(mgr.check_now(now=datetime(2026, 8, 9, 7, 29, tzinfo=tz_plus3)), [])
                self.assertEqual(mgr.check_now(now=datetime(2026, 8, 9, 7, 31, tzinfo=tz_plus3)), [rec.id])
                mgr.stop()

    def test_select_execute_recipe_and_usb_pending_queue(self):
        with tempfile.TemporaryDirectory() as td:
            out_dir = os.path.join(td, "digests")
            os.makedirs(out_dir, exist_ok=True)

            def fake_article_fetcher(url: str, **_kw) -> WebArticle:
                return WebArticle(
                    url=url,
                    title=f"Title for {url}",
                    author="Author",
                    domain="example.org",
                    lang="en",
                    blocks=[WebArticleBlock(kind="paragraph", text="Clean article paragraph content for ebook.")],
                    word_count=120,
                    reading_minutes=1,
                    low_content_warning=False,
                )

            with UserStateStore(os.path.join(td, "user_state.db")) as store:
                f_tech = store.create_web_feed(_u("example.org", "/tech/rss"), "TechFeed", folder="Tech")
                f_other = store.create_web_feed(_u("example.org", "/cook/rss"), "OtherFeed", folder="Cooking")

                it_inbox, _ = store.upsert_web_feed_item(
                    feed_id=f_tech.id,
                    url=_u("example.org", "/a1"),
                    title="Tech Inbox",
                    state="inbox",
                    published_at="2026-08-08T12:00:00Z",
                )
                it_queue, _ = store.upsert_web_feed_item(
                    feed_id=f_tech.id,
                    url=_u("example.org", "/a2"),
                    title="Tech Queued",
                    state="digest_queue",
                    published_at="2026-08-07T12:00:00Z",
                )
                store.upsert_web_feed_item(
                    feed_id=f_other.id,
                    url=_u("example.org", "/c1"),
                    title="Cooking Post",
                    state="inbox",
                )
                it_clip, _ = store.upsert_web_feed_item(
                    url=_u("example.net", "/clip"),
                    title="Clipped Post",
                    source_kind="clipper",
                    state="inbox",
                )

                recipe = store.create_digest_recipe(
                    "Tech Morning",
                    schedule_kind="daily",
                    source_filter={"folders": ["Tech"], "include_clipper": True},
                    max_articles=2,
                    include_images=False,
                    delivery_channel="usb_pending",
                    mark_delivered_state="delivered",
                )

                selected = select_items_for_recipe(store, recipe)
                self.assertEqual(len(selected), 2)
                self.assertEqual(selected[0].id, it_queue.id)
                self.assertNotIn("Cooking Post", [x.title for x in selected])

                run = execute_digest_recipe(
                    store,
                    recipe,
                    output_dir=out_dir,
                    article_fetcher=fake_article_fetcher,
                    now_iso="2026-08-09T07:30:00Z",
                )
                self.assertEqual(run.delivery_status, "pending_usb")
                self.assertTrue(os.path.isfile(run.fb2_path))
                self.assertEqual(run.articles_count, 2)
                self.assertEqual(store.get_web_feed_item(it_queue.id).state, "delivered")
                self.assertIn(
                    "delivered",
                    {store.get_web_feed_item(it_inbox.id).state, store.get_web_feed_item(it_clip.id).state},
                )

                pending = list_pending_usb_runs(store)
                self.assertEqual([r.id for r in pending], [run.id])

                st_err = flush_pending_usb_runs(
                    store,
                    lambda _r, _p: (_ for _ in ()).throw(RuntimeError("USB busy")),
                )
                self.assertEqual(st_err["failed"], 1)
                self.assertEqual(len(list_pending_usb_runs(store)), 1)

                delivered_paths = []
                st_ok = flush_pending_usb_runs(
                    store,
                    lambda _r, p: (delivered_paths.append(p) or p),
                    now_iso="2026-08-09T09:00:00Z",
                )
                self.assertEqual(st_ok["sent"], 1)
                self.assertEqual(delivered_paths, [run.fb2_path])
                self.assertEqual(list_pending_usb_runs(store), [])
                self.assertEqual(store.list_digest_runs(delivery_status="sent")[0].delivered_at, "2026-08-09T09:00:00Z")

    def test_qt_feed_workers_and_scheduler_manager_offscreen(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication

        from core.workers import FeedDiscoverWorker, FeedRefreshWorker, FeedSchedulerManager

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as td:
            feed_url = _u("example.com", "/qt/rss.xml")
            rss_bytes = _make_sample_rss("example.com")

            def fake_fetcher(url: str, **_kw):
                return rss_bytes, url, "application/rss+xml"

            with UserStateStore(os.path.join(td, "user_state.db")) as store:
                store.create_web_feed(feed_url, "Qt Test Feed")
                rec = store.create_digest_recipe("Due Now", schedule_kind="on_count", schedule_config={"threshold": 1})

                disc_out = []
                dw = FeedDiscoverWorker(feed_url, fetcher=fake_fetcher)
                dw.finished_discovery.connect(lambda feeds, err: disc_out.append((feeds, err)))
                dw.start()
                self.assertTrue(dw.wait(5000))
                app.processEvents()
                self.assertEqual(len(disc_out), 1)
                self.assertEqual(disc_out[0][1], "")
                self.assertEqual(len(disc_out[0][0]), 1)

                ref_out = []
                rw = FeedRefreshWorker(store, fetcher=fake_fetcher)
                rw.finished_refresh.connect(lambda res, err: ref_out.append((res, err)))
                rw.start()
                self.assertTrue(rw.wait(5000))
                app.processEvents()
                self.assertEqual(len(ref_out), 1)
                self.assertEqual(ref_out[0][1], "")
                self.assertEqual(ref_out[0][0][0].new_items, 2)

                due_emitted = []
                mgr = FeedSchedulerManager(
                    store_provider=lambda: store,
                    output_dir_provider=lambda: td,
                    poll_interval_ms=60_000,
                    auto_refresh_feeds=False,
                    auto_build_due_recipes=False,
                )
                mgr.recipe_due.connect(lambda rid: due_emitted.append(rid))
                mgr.start()
                due = mgr.check_now()
                app.processEvents()
                mgr.stop()
                self.assertEqual(due, [rec.id])
                self.assertEqual(due_emitted, [rec.id])

    def test_refresh_feed_http_caching_etag_last_modified_and_304(self):
        with tempfile.TemporaryDirectory() as td:
            feed_url = _u("example.com", "/cached/rss.xml")
            rss_bytes = _make_sample_rss("example.com")
            seen_calls: list[dict[str, str]] = []

            def caching_fetcher(
                url: str,
                *,
                if_none_match: str = "",
                if_modified_since: str = "",
                response_cache_out: dict | None = None,
                **_kw,
            ):
                seen_calls.append({"if_none_match": if_none_match, "if_modified_since": if_modified_since})
                if if_none_match == '"v1"':
                    if response_cache_out is not None:
                        response_cache_out["not_modified"] = True
                        response_cache_out["etag"] = '"v1"'
                        response_cache_out["last_modified"] = "Tue, 04 Aug 2026 09:00:00 GMT"
                    return b"", url, ""
                if response_cache_out is not None:
                    response_cache_out["not_modified"] = False
                    response_cache_out["etag"] = '"v1"'
                    response_cache_out["last_modified"] = "Tue, 04 Aug 2026 09:00:00 GMT"
                return rss_bytes, url, "application/rss+xml"

            with UserStateStore(os.path.join(td, "user_state.db")) as store:
                feed = store.create_web_feed(feed_url, "Cached Feed")
                res1 = refresh_feed(store, feed, fetcher=caching_fetcher, now_iso="2026-08-07T08:00:00Z")
                self.assertTrue(res1.ok)
                self.assertFalse(res1.not_modified)
                self.assertEqual(res1.new_items, 2)

                updated_feed = store.get_web_feed(feed.id)
                assert updated_feed is not None
                self.assertEqual(updated_feed.etag, '"v1"')
                self.assertEqual(updated_feed.last_modified, "Tue, 04 Aug 2026 09:00:00 GMT")

                res2 = refresh_feed(store, updated_feed, fetcher=caching_fetcher, now_iso="2026-08-07T09:00:00Z")
                self.assertTrue(res2.ok)
                self.assertTrue(res2.not_modified)
                self.assertEqual(res2.new_items, 0)
                self.assertEqual(res2.updated_items, 0)
                self.assertEqual(seen_calls[1]["if_none_match"], '"v1"')
                self.assertEqual(seen_calls[1]["if_modified_since"], "Tue, 04 Aug 2026 09:00:00 GMT")

    def test_resolve_digest_output_format(self):
        self.assertEqual(resolve_digest_output_format("fb2", {}), "fb2")
        self.assertEqual(resolve_digest_output_format("epub", {}), "epub3")
        self.assertEqual(resolve_digest_output_format("kepub", {}), "kepub")
        self.assertEqual(resolve_digest_output_format("azw3", {}), "azw3")
        self.assertEqual(resolve_digest_output_format("kfx", {}), "kfx")
        self.assertEqual(resolve_digest_output_format("pdf", {}), "pdf")
        self.assertEqual(resolve_digest_output_format("", {"output_format": "kepub3"}), "kepub3")
        self.assertEqual(resolve_digest_output_format("", {}), "epub3")
        with self.assertRaises(ValueError):
            resolve_digest_output_format("unknown_fmt", {})

    def test_deliver_digest_file_converts_and_routes_all_channels(self):
        with tempfile.TemporaryDirectory() as td:
            fb2_path = os.path.join(td, "digest.fb2")
            with open(fb2_path, "wb") as fh:
                fh.write(
                    b'<?xml version="1.0" encoding="utf-8"?>'
                    b'<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0">'
                    b'<description><title-info><book-title>Digest</book-title></title-info></description>'
                    b'<body><section><p>Body</p></section></body></FictionBook>'
                )
            fake_fbc = os.path.join(td, "fbc")
            with open(fake_fbc, "wb") as fh:
                fh.write(b"stub")

            def fake_convert(_fbc, _cfg, _base, _item, dest_dir, target_fmt, _style, **_kw):
                ext_map = {
                    "epub3": ".epub",
                    "kepub": ".kepub.epub",
                    "azw3": ".azw3",
                    "kfx": ".kfx",
                    "pdf": ".pdf",
                }
                out_fp = os.path.join(dest_dir, f"digest{ext_map[target_fmt]}")
                with open(out_fp, "wb") as out_fh:
                    out_fh.write(b"converted")
                return [out_fp]

            cfg = {
                "smtp_host": "smtp.example.com",
                "smtp_port": "465",
                "email_to": "reader@example.com",
                "email_from": "versto@example.com",
                "webdav_url": "https://dav.example.com/books",
                "webdav_username": "u",
                "webdav_password": "p",
                "webdav_remote_dir": "Digests",
                "sftp_host": "sftp.example.com",
                "sftp_port": "2222",
                "sftp_username": "u",
                "sftp_remote_dir": "/books",
                "koreader_host": "192.168.1.50",
                "koreader_port": "9090",
                "koreader_password": "secret",
                "koreader_remote_dir": "Digests",
                "remarkable_transport": "usb_web",
                "remarkable_host": "10.11.99.1",
            }

            cases = [
                ("email", "epub", "core.feeds.delivery.send_converted_files_via_email", ".epub"),
                ("webdav", "kepub", "core.feeds.delivery.sync_books_to_webdav", ".kepub.epub"),
                ("sftp", "azw3", "core.feeds.delivery.sync_books_to_sftp", ".azw3"),
                ("koreader", "kfx", "core.feeds.delivery.sync_books_to_koreader", ".kfx"),
                ("remarkable", "pdf", "core.feeds.delivery.sync_books_to_remarkable", ".pdf"),
            ]
            with patch("core.feeds.delivery.convert_book_file", side_effect=fake_convert):
                for channel, fmt, patch_target, expected_ext in cases:
                    rec = DigestRecipe(id=1, name="R", output_format=fmt, delivery_channel=channel)
                    ret_val = None if channel == "email" else {"copied": [f"digest{expected_ext}"], "no_books": False}
                    with patch(patch_target, return_value=ret_val) as mock_transport:
                        out_path = deliver_digest_file(
                            fb2_path,
                            rec,
                            fbc_cmd=fake_fbc,
                            base_dir=td,
                            app_settings=cfg,
                        )
                        self.assertTrue(out_path.endswith(expected_ext), f"{channel}: {out_path}")
                        mock_transport.assert_called_once()
                        if channel == "email":
                            self.assertEqual(mock_transport.call_args.args[1], [out_path])
                        else:
                            self.assertEqual(mock_transport.call_args.kwargs["explicit_files"], [out_path])

            # Несовместимые форматы для сетевых каналов / reMarkable отклоняются с понятной ошибкой
            rec_bad_dav = DigestRecipe(id=2, name="BadDav", output_format="fb2", delivery_channel="webdav")
            with self.assertRaises(ValueError):
                deliver_digest_file(fb2_path, rec_bad_dav, fbc_cmd=fake_fbc, base_dir=td, app_settings=cfg)

            rec_bad_rm = DigestRecipe(id=3, name="BadRm", output_format="azw3", delivery_channel="remarkable")
            with patch("core.feeds.delivery.convert_book_file", side_effect=fake_convert):
                with self.assertRaises(ValueError):
                    deliver_digest_file(fb2_path, rec_bad_rm, fbc_cmd=fake_fbc, base_dir=td, app_settings=cfg)

    def test_execute_digest_recipe_converts_for_usb_pending_and_none_channels(self):
        with tempfile.TemporaryDirectory() as td:
            out_dir = os.path.join(td, "digests")
            os.makedirs(out_dir, exist_ok=True)

            def fake_article_fetcher(url: str, **_kw) -> WebArticle:
                return WebArticle(
                    url=url,
                    title=f"Title {url}",
                    author="Author",
                    domain="example.org",
                    lang="en",
                    blocks=[WebArticleBlock(kind="paragraph", text="Clean article paragraph.")],
                    word_count=80,
                    reading_minutes=1,
                    low_content_warning=False,
                )

            def fake_deliver(fb2_path: str, recipe: DigestRecipe, _build_res, *, cancel_event=None):
                conv = os.path.splitext(fb2_path)[0] + ".epub"
                with open(conv, "wb") as fh:
                    fh.write(b"epub")
                return conv

            with UserStateStore(os.path.join(td, "user_state.db")) as store:
                store.upsert_web_feed_item(url=_u("example.org", "/p1"), title="Post 1", state="inbox")
                rec_usb = store.create_digest_recipe(
                    "USB Epub",
                    schedule_kind="manual",
                    output_format="epub",
                    delivery_channel="usb_pending",
                    mark_delivered_state="keep",
                )
                run_usb = execute_digest_recipe(
                    store,
                    rec_usb,
                    output_dir=out_dir,
                    article_fetcher=fake_article_fetcher,
                    deliver_cb=fake_deliver,
                )
                self.assertEqual(run_usb.delivery_status, "pending_usb")
                self.assertTrue(run_usb.converted_path.endswith(".epub"))

                rec_none = store.create_digest_recipe(
                    "Local Epub",
                    schedule_kind="manual",
                    output_format="epub",
                    delivery_channel="none",
                    mark_delivered_state="keep",
                )
                run_none = execute_digest_recipe(
                    store,
                    rec_none,
                    output_dir=out_dir,
                    article_fetcher=fake_article_fetcher,
                    deliver_cb=fake_deliver,
                )
                self.assertEqual(run_none.delivery_status, "created")
                self.assertTrue(run_none.converted_path.endswith(".epub"))

    def test_scheduler_manager_queues_multiple_due_recipes_sequentially(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication

        from core.workers import FeedSchedulerManager

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as td:
            def fake_article_fetcher(url: str, **_kw) -> WebArticle:
                time.sleep(0.05)
                return WebArticle(
                    url=url,
                    title=f"Title {url}",
                    author="Author",
                    domain="example.org",
                    lang="en",
                    blocks=[WebArticleBlock(kind="paragraph", text="Clean article paragraph.")],
                    word_count=80,
                    reading_minutes=1,
                    low_content_warning=False,
                )

            with UserStateStore(os.path.join(td, "user_state.db")) as store:
                f1 = store.create_web_feed(_u("example.org", "/f1/rss"), "Feed 1")
                f2 = store.create_web_feed(_u("example.org", "/f2/rss"), "Feed 2")
                store.upsert_web_feed_item(feed_id=f1.id, url=_u("example.org", "/f1/a"), title="A1", state="inbox")
                store.upsert_web_feed_item(feed_id=f2.id, url=_u("example.org", "/f2/b"), title="B1", state="inbox")

                rec1 = store.create_digest_recipe(
                    "Alpha",
                    schedule_kind="on_count",
                    schedule_config={"threshold": 1},
                    source_filter={"feed_ids": [f1.id], "include_clipper": False},
                    include_images=False,
                    delivery_channel="none",
                    mark_delivered_state="delivered",
                )
                rec2 = store.create_digest_recipe(
                    "Beta",
                    schedule_kind="on_count",
                    schedule_config={"threshold": 1},
                    source_filter={"feed_ids": [f2.id], "include_clipper": False},
                    include_images=False,
                    delivery_channel="none",
                    mark_delivered_state="delivered",
                )

                built_recipe_ids: list[int] = []
                mgr = FeedSchedulerManager(
                    store_provider=lambda: store,
                    output_dir_provider=lambda: td,
                    poll_interval_ms=60_000,
                    auto_refresh_feeds=False,
                    auto_build_due_recipes=True,
                    article_fetcher=fake_article_fetcher,
                )
                mgr.digest_built.connect(lambda run: built_recipe_ids.append(run.recipe_id))
                due = mgr.check_now()
                self.assertEqual(due, [rec1.id, rec2.id])
                # Повторный check_now при занятом воркере не создаёт дублей в очереди
                mgr.check_now()
                self.assertLessEqual(len(mgr._pending_recipe_queue), 1)

                deadline = time.monotonic() + 8.0
                while len(built_recipe_ids) < 2 and time.monotonic() < deadline:
                    app.processEvents()
                    time.sleep(0.02)
                mgr.stop()

                self.assertEqual(built_recipe_ids, [rec1.id, rec2.id])
                self.assertEqual(len(store.list_digest_runs()), 2)

    def test_digest_delivery_snapshot_captured_on_main_thread_and_isolated_from_mutations(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication

        from core.workers import FeedSchedulerManager
        from ui.controllers.feeds_controller import FeedsController

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as td:
            ctrl = FeedsController()
            ctrl.base_dir = td
            ctrl.fbc_cmd = os.path.join(td, "fbc")
            ctrl.app_settings = {
                "email_to": "before@example.com",
                "nested": {"key": "initial"},
            }

            snapshot_threads: list[threading.Thread] = []
            orig_build_snapshot = ctrl._build_digest_delivery_snapshot

            def tracked_snapshot():
                snapshot_threads.append(threading.current_thread())
                return orig_build_snapshot()

            ctrl._build_digest_delivery_snapshot = tracked_snapshot

            # 1. Прямая проверка замыкания _make_digest_deliver_cb()
            cb = ctrl._make_digest_deliver_cb()
            self.assertEqual(len(snapshot_threads), 1)
            self.assertIs(snapshot_threads[0], threading.main_thread())

            ctrl.app_settings["email_to"] = "mutated_before_worker@example.com"
            ctrl.app_settings["nested"]["key"] = "mutated_nested"
            direct_seen: list[dict] = []
            with patch(
                "ui.controllers.feeds_controller.deliver_digest_file",
                side_effect=lambda fb2_path, _rec, **kw: (direct_seen.append(copy.deepcopy(kw["app_settings"])) or fb2_path),
            ):
                cb(os.path.join(td, "direct.fb2"), None, None)
            self.assertEqual(len(direct_seen), 1)
            self.assertEqual(direct_seen[0]["email_to"], "before@example.com")
            self.assertEqual(direct_seen[0]["nested"]["key"], "initial")

            # 2. Сквозная проверка через FeedSchedulerManager(deliver_cb_factory=...) и фоновый QThread
            snapshot_threads.clear()
            ctrl.app_settings = {
                "email_to": "worker_initial@example.com",
                "nested": {"key": "worker_v1"},
            }
            mutated_event = threading.Event()
            delivered_calls: list[tuple[threading.Thread, dict]] = []
            built_runs: list[object] = []

            def fake_article_fetcher(url: str, **_kw) -> WebArticle:
                mutated_event.wait(timeout=5.0)
                return WebArticle(
                    url=url,
                    title=f"Title {url}",
                    author="Author",
                    domain="example.org",
                    lang="en",
                    blocks=[WebArticleBlock(kind="paragraph", text="Body text for digest.")],
                    word_count=80,
                    reading_minutes=1,
                    low_content_warning=False,
                )

            def fake_deliver_digest_file(fb2_path: str, _recipe, **kw):
                delivered_calls.append((threading.current_thread(), copy.deepcopy(kw["app_settings"])))
                return fb2_path

            with UserStateStore(os.path.join(td, "user_state.db")) as store:
                store.upsert_web_feed_item(url=_u("example.org", "/race-1"), title="Race Post", state="inbox")
                store.create_digest_recipe(
                    "Race Check",
                    schedule_kind="on_count",
                    schedule_config={"threshold": 1},
                    include_images=False,
                    delivery_channel="email",
                    mark_delivered_state="delivered",
                )
                mgr = FeedSchedulerManager(
                    store_provider=lambda: store,
                    output_dir_provider=lambda: td,
                    poll_interval_ms=60_000,
                    auto_refresh_feeds=False,
                    auto_build_due_recipes=True,
                    article_fetcher=fake_article_fetcher,
                    deliver_cb_factory=ctrl._make_digest_deliver_cb,
                )
                mgr.digest_built.connect(lambda run: built_runs.append(run))
                with patch("ui.controllers.feeds_controller.deliver_digest_file", side_effect=fake_deliver_digest_file):
                    mgr.check_now()
                    # Мутируем app_settings в главном потоке уже после запуска фонового воркера
                    ctrl.app_settings["email_to"] = "mutated_after_start@example.com"
                    ctrl.app_settings["nested"]["key"] = "worker_v2"
                    ctrl.app_settings["extra_key"] = "should_not_leak"
                    mutated_event.set()

                    deadline = time.monotonic() + 8.0
                    while not built_runs and time.monotonic() < deadline:
                        app.processEvents()
                        time.sleep(0.02)
                    mgr.stop()

            self.assertEqual(len(snapshot_threads), 1)
            self.assertIs(snapshot_threads[0], threading.main_thread())
            self.assertEqual(len(delivered_calls), 1)
            worker_thread, worker_settings = delivered_calls[0]
            self.assertIsNot(worker_thread, threading.main_thread())
            self.assertEqual(worker_settings["email_to"], "worker_initial@example.com")
            self.assertEqual(worker_settings["nested"]["key"], "worker_v1")
            self.assertNotIn("extra_key", worker_settings)

    def test_prepare_pending_usb_runs_marks_missing_failed_and_resolves_priority(self):
        with tempfile.TemporaryDirectory() as td:
            fb2_fp = os.path.join(td, "issue.fb2")
            epub_fp = os.path.join(td, "issue.epub")
            with open(fb2_fp, "wb") as fh:
                fh.write(b"<FictionBook/>")
            with open(epub_fp, "wb") as fh:
                fh.write(b"epub")

            with UserStateStore(os.path.join(td, "user_state.db")) as store:
                run_missing = store.record_digest_run(
                    recipe_id=None,
                    title="Missing Digest",
                    fb2_path=os.path.join(td, "gone.fb2"),
                    delivery_status="pending_usb",
                )
                run_ok = store.record_digest_run(
                    recipe_id=None,
                    title="Ready Digest",
                    fb2_path=fb2_fp,
                    converted_path=epub_fp,
                    delivery_status="pending_usb",
                )
                self.assertEqual(resolve_pending_usb_file(run_ok), epub_fp)
                self.assertEqual(resolve_pending_usb_file(run_missing), "")

                ready, missing = prepare_pending_usb_runs(store, now_iso="2026-08-10T10:00:00Z")
                self.assertEqual(missing, 1)
                self.assertEqual([(r.id, fp) for r, fp in ready], [(run_ok.id, epub_fp)])

                by_id = {r.id: r for r in store.list_digest_runs()}
                self.assertEqual(by_id[run_missing.id].delivery_status, "failed")
                self.assertTrue(by_id[run_missing.id].error_text)
                self.assertEqual(by_id[run_ok.id].delivery_status, "pending_usb")

    def test_cli_run_feeds_due_pass_explicit_recipe_id_runs_manual_recipe(self):
        import io
        from contextlib import redirect_stdout

        from versto_cli import _run_feeds_due_pass

        with tempfile.TemporaryDirectory() as td:
            out_dir = os.path.join(td, "digests")
            rt = {
                "base_dir": td,
                "fbc_cmd": "",
                "fbc_config": "",
                "css_path": "",
                "fonts_dir": "",
                "presets_dir": "",
                "app_settings": {},
            }
            long_html = f"<p>{' '.join(f'Sentence{i}' for i in range(60))}</p>"
            with UserStateStore(os.path.join(td, "user_state.db")) as store:
                store.upsert_web_feed_item(
                    url=_u("example.org", "/manual-1"),
                    title="Manual Inbox Article",
                    content_html=long_html,
                    word_count=60,
                    reading_minutes=1,
                    state="inbox",
                )
                store.upsert_web_feed_item(
                    url=_u("example.org", "/manual-2"),
                    title="Manual Queued Article",
                    content_html=long_html,
                    word_count=60,
                    reading_minutes=1,
                    state="digest_queue",
                )
                rec = store.create_digest_recipe(
                    "Manual Only",
                    schedule_kind="manual",
                    output_format="fb2",
                    include_images=False,
                    delivery_channel="none",
                    mark_delivered_state="delivered",
                )

                # Общий прогон (recipe_id=None) по-прежнему пропускает manual-рецепт
                built_all, skipped_all, err_all = _run_feeds_due_pass(rt, store, output_dir=out_dir)
                self.assertEqual((built_all, skipped_all, err_all), (0, 1, 0))
                self.assertEqual(store.list_digest_runs(), [])

                # Явный recipe_id пропускает is_recipe_due() и собирает дайджест
                buf_ok = io.StringIO()
                with redirect_stdout(buf_ok):
                    built_one, skipped_one, err_one = _run_feeds_due_pass(
                        rt, store, output_dir=out_dir, recipe_id=rec.id
                    )
                self.assertEqual((built_one, skipped_one, err_one), (1, 0, 0))
                runs = store.list_digest_runs()
                self.assertEqual(len(runs), 1)
                self.assertTrue(os.path.isfile(runs[0].fb2_path))
                self.assertEqual(runs[0].articles_count, 2)

                # Повторный явный запуск без подходящих статей возвращает skip с информативным выводом
                buf_skip = io.StringIO()
                with redirect_stdout(buf_skip):
                    built_empty, skipped_empty, err_empty = _run_feeds_due_pass(
                        rt, store, output_dir=out_dir, recipe_id=rec.id
                    )
                self.assertEqual((built_empty, skipped_empty, err_empty), (0, 1, 0))
                self.assertIn("[SKIP] Manual Only: no matching articles", buf_skip.getvalue())

    def test_stage2_core_feeds_modules_are_headless(self):
        for mod_name in ("core.feeds.delivery", "core.feeds.migration", "core.feeds.scheduler", "core.feeds.usb_queue"):
            mod = sys.modules.get(mod_name)
            self.assertIsNotNone(mod)
            with open(getattr(mod, "__file__", ""), encoding="utf-8") as fh:
                self.assertNotIn("PyQt6", fh.read(), f"Forbidden PyQt6 import in {mod_name}")


if __name__ == "__main__":
    unittest.main()
