import json
import os
import sys
import tempfile
import unittest
from datetime import UTC, datetime

from core.feeds import (
    execute_digest_recipe,
    flush_pending_usb_runs,
    is_recipe_due,
    list_pending_usb_runs,
    migrate_web_articles_index_to_feed_items,
    record_clipper_event_in_feed_store,
    refresh_all_enabled_feeds,
    refresh_feed,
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

    def test_stage2_core_feeds_modules_are_headless(self):
        for mod_name in ("core.feeds.migration", "core.feeds.scheduler", "core.feeds.usb_queue"):
            mod = sys.modules.get(mod_name)
            self.assertIsNotNone(mod)
            with open(getattr(mod, "__file__", ""), encoding="utf-8") as fh:
                self.assertNotIn("PyQt6", fh.read(), f"Forbidden PyQt6 import in {mod_name}")


if __name__ == "__main__":
    unittest.main()
