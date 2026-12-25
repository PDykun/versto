import json
import os
import sqlite3
import tempfile
import unittest

from core.user_state import (
    USER_STATE_BACKUP_VERSION,
    USER_STATE_SCHEMA_VERSION,
    UserStateStore,
)


def _u(host: str, path: str = "/") -> str:
    return "https" + "://" + host + path


class TestUserStateFeeds(unittest.TestCase):
    def test_schema_v3_to_v4_migration_preserves_existing_data(self):
        with tempfile.TemporaryDirectory() as td:
            db_path = os.path.join(td, "legacy_v3.db")
            conn = sqlite3.connect(db_path)
            with conn:
                conn.executescript(
                    """
                    CREATE TABLE reading_items (
                        book_key      TEXT PRIMARY KEY,
                        fallback_fp   TEXT,
                        status        TEXT NOT NULL CHECK (status IN ('want', 'reading', 'read', 'dropped')),
                        rating        INTEGER CHECK (rating IS NULL OR (rating BETWEEN 1 AND 5)),
                        progress_pct  INTEGER NOT NULL DEFAULT 0 CHECK (progress_pct BETWEEN 0 AND 100),
                        started_at    TEXT,
                        finished_at   TEXT,
                        user_note     TEXT DEFAULT '',
                        source_device TEXT,
                        updated_at    TEXT NOT NULL
                    );
                    CREATE TABLE shelves (
                        id         INTEGER PRIMARY KEY AUTOINCREMENT,
                        name       TEXT NOT NULL UNIQUE,
                        color_hex  TEXT DEFAULT '#4A90E2',
                        sort_order INTEGER NOT NULL DEFAULT 0
                    );
                    CREATE TABLE book_shelves (
                        book_key TEXT NOT NULL,
                        shelf_id INTEGER NOT NULL REFERENCES shelves(id) ON DELETE CASCADE,
                        PRIMARY KEY (book_key, shelf_id)
                    );
                    CREATE TABLE book_highlights (
                        id            INTEGER PRIMARY KEY AUTOINCREMENT,
                        book_key      TEXT NOT NULL,
                        source_device TEXT NOT NULL,
                        external_uid  TEXT NOT NULL,
                        kind          TEXT NOT NULL CHECK (kind IN ('highlight', 'note', 'bookmark')),
                        quote_text    TEXT NOT NULL DEFAULT '',
                        note_text     TEXT NOT NULL DEFAULT '',
                        chapter       TEXT DEFAULT '',
                        location      TEXT DEFAULT '',
                        progress_pct  INTEGER CHECK (progress_pct IS NULL OR (progress_pct BETWEEN 0 AND 100)),
                        color         TEXT DEFAULT '',
                        created_at    TEXT,
                        updated_at    TEXT NOT NULL,
                        deleted       INTEGER NOT NULL DEFAULT 0,
                        UNIQUE(source_device, external_uid)
                    );
                    CREATE TABLE device_book_links (
                        device_family TEXT NOT NULL,
                        external_id   TEXT NOT NULL,
                        book_key      TEXT NOT NULL,
                        confidence    TEXT NOT NULL DEFAULT 'exact',
                        updated_at    TEXT NOT NULL,
                        PRIMARY KEY (device_family, external_id)
                    );
                    CREATE TABLE sync_cursors (
                        device_id      TEXT PRIMARY KEY,
                        last_synced_at TEXT NOT NULL,
                        last_cursor    TEXT DEFAULT '',
                        stats_json     TEXT DEFAULT '{}'
                    );
                    CREATE TABLE smart_shelves (
                        id         INTEGER PRIMARY KEY AUTOINCREMENT,
                        name       TEXT NOT NULL UNIQUE,
                        color_hex  TEXT NOT NULL DEFAULT '#4A90E2',
                        sort_order INTEGER NOT NULL DEFAULT 0,
                        rules_json TEXT NOT NULL,
                        scope_json TEXT NOT NULL DEFAULT '["inpx","local","online"]',
                        sort_by    TEXT NOT NULL DEFAULT 'author_title',
                        max_items  INTEGER NOT NULL DEFAULT 200,
                        updated_at TEXT NOT NULL
                    );
                    CREATE TABLE device_inventory (
                        device_id   TEXT NOT NULL,
                        device_name TEXT NOT NULL DEFAULT '',
                        match_key   TEXT NOT NULL,
                        updated_at  TEXT NOT NULL,
                        PRIMARY KEY (device_id, match_key)
                    );
                    INSERT INTO reading_items (book_key, fallback_fp, status, rating, progress_pct, updated_at)
                    VALUES ('inpx:77', 'fp:1122334455667788', 'reading', 4, 50, '2026-07-01T10:00:00Z');
                    INSERT INTO smart_shelves (name, rules_json, updated_at)
                    VALUES ('Читаю', '{"match":"all","conditions":[]}', '2026-07-01T10:00:00Z');
                    PRAGMA user_version = 3;
                    """
                )
            conn.close()

            with UserStateStore(db_path) as store:
                self.assertEqual(store.get_schema_version(), USER_STATE_SCHEMA_VERSION)
                self.assertEqual(store.get_schema_version(), 4)
                self.assertEqual(store.get_item("inpx:77").status, "reading")
                self.assertEqual([s.name for s in store.list_smart_shelves()], ["Читаю"])
                tables = {
                    r[0]
                    for r in store._conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                }
                self.assertTrue({"web_feeds", "web_feed_items", "digest_recipes", "digest_runs"}.issubset(tables))
                indexes = {
                    r[0]
                    for r in store._conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()
                }
                self.assertTrue(
                    {
                        "idx_web_feed_items_norm_url",
                        "idx_web_feed_items_feed_guid",
                        "idx_web_feed_items_state_pub",
                        "idx_digest_runs_status",
                    }.issubset(indexes)
                )

    def test_feeds_items_dedup_state_preservation_and_delete_set_null(self):
        with tempfile.TemporaryDirectory() as td:
            db_path = os.path.join(td, "user_state.db")
            feed_url = _u("tech.example.com", "/feed/")
            site_url = _u("tech.example.com", "/")
            with UserStateStore(db_path) as store:
                feed = store.create_web_feed(
                    feed_url,
                    "Tech Blog",
                    site_url=site_url,
                    folder="Tech",
                    feed_kind="rss",
                    now_iso="2026-08-01T08:00:00Z",
                )
                self.assertEqual(feed.title, "Tech Blog")
                self.assertEqual(feed.folder, "Tech")
                self.assertTrue(feed.enabled)
                self.assertEqual(store.get_web_feed_by_url(feed_url).id, feed.id)

                with self.assertRaises(sqlite3.IntegrityError):
                    store.create_web_feed(feed_url, "Dup")

                upd_feed = store.update_web_feed(
                    feed.id,
                    etag='"abc-123"',
                    last_fetched_at="2026-08-01T09:00:00Z",
                    now_iso="2026-08-01T09:00:00Z",
                )
                self.assertEqual(upd_feed.etag, '"abc-123"')
                self.assertEqual(upd_feed.last_fetched_at, "2026-08-01T09:00:00Z")

                item1, created1 = store.upsert_web_feed_item(
                    feed_id=feed.id,
                    source_kind="rss",
                    guid="post-1",
                    url=_u("tech.example.com", "/2026/chips/?utm_source=rss&utm_medium=feed"),
                    title="Chips & AI",
                    author="Alex Author",
                    domain="tech.example.com",
                    word_count=1200,
                    reading_minutes=6,
                    published_at="2026-08-01T07:00:00Z",
                    now_iso="2026-08-01T09:00:00Z",
                )
                self.assertTrue(created1)
                self.assertEqual(item1.state, "inbox")

                changed = store.set_web_feed_items_state([item1.id], "digest_queue", now_iso="2026-08-01T10:00:00Z")
                self.assertEqual(changed, 1)

                # Повторный upsert той же статьи НЕ сбрасывает пользовательский state
                item1_again, created_again = store.upsert_web_feed_item(
                    feed_id=feed.id,
                    source_kind="rss",
                    guid="",
                    url=_u("tech.example.com", "/2026/chips/"),
                    title="Chips & AI (Updated)",
                    excerpt="Updated excerpt",
                    state="inbox",
                    now_iso="2026-08-01T11:00:00Z",
                )
                self.assertFalse(created_again)
                self.assertEqual(item1_again.id, item1.id)
                self.assertEqual(item1_again.title, "Chips & AI (Updated)")
                self.assertEqual(item1_again.state, "digest_queue")

                # Статья из Web Clipper (без feed_id)
                clip, created_clip = store.upsert_web_feed_item(
                    url=_u("example.org", "/deep-dive"),
                    title="Deep Dive Essay",
                    source_kind="clipper",
                    domain="example.org",
                    now_iso="2026-08-01T12:00:00Z",
                )
                self.assertTrue(created_clip)
                self.assertIsNone(clip.feed_id)

                self.assertEqual(store.count_web_feed_items_by_state(), {"digest_queue": 1, "inbox": 1})
                self.assertEqual(len(store.list_web_feed_items(source_kinds=["clipper"])), 1)
                self.assertEqual(len(store.list_web_feed_items(search="Chips")), 1)
                self.assertEqual(len(store.list_web_feed_items(states=["digest_queue"])), 1)

                # Удаление подписки ставит feed_id = NULL у её статей
                self.assertTrue(store.delete_web_feed(feed.id))
                after_del = store.get_web_feed_item(item1.id)
                self.assertIsNotNone(after_del)
                self.assertIsNone(after_del.feed_id)

    def test_digest_recipes_and_runs_crud(self):
        with tempfile.TemporaryDirectory() as td:
            db_path = os.path.join(td, "user_state.db")
            with UserStateStore(db_path) as store:
                recipe = store.create_digest_recipe(
                    "Утренний дайджест",
                    schedule_kind="daily",
                    schedule_config={"time": "07:30"},
                    source_filter={"folders": ["Tech"], "include_clipper": True},
                    max_articles=999,
                    output_format="EPUB",
                    delivery_channel="usb_pending",
                    mark_delivered_state="delivered",
                    now_iso="2026-08-02T07:00:00Z",
                )
                self.assertEqual(recipe.max_articles, 50)
                self.assertEqual(recipe.output_format, "epub")
                self.assertEqual(json.loads(recipe.schedule_config_json), {"time": "07:30"})

                run = store.record_digest_run(
                    "Утренний дайджест — 2026-08-02",
                    recipe_id=recipe.id,
                    articles_count=4,
                    reading_minutes=22,
                    item_ids=[1, 2, 3, 4],
                    fb2_path="/tmp/digest.fb2",
                    output_format="epub",
                    delivery_channel="usb_pending",
                    delivery_status="pending_usb",
                    now_iso="2026-08-02T07:30:00Z",
                )
                self.assertEqual(run.delivery_status, "pending_usb")
                self.assertIsNone(run.delivered_at)
                self.assertEqual(store.get_digest_recipe(recipe.id).last_run_at, "2026-08-02T07:30:00Z")

                sent_run = store.update_digest_run_status(
                    run.id,
                    "sent",
                    converted_path="/tmp/digest.epub",
                    now_iso="2026-08-02T08:15:00Z",
                )
                self.assertEqual(sent_run.delivery_status, "sent")
                self.assertEqual(sent_run.converted_path, "/tmp/digest.epub")
                self.assertEqual(sent_run.delivered_at, "2026-08-02T08:15:00Z")
                self.assertEqual(len(store.list_digest_runs(delivery_status="sent")), 1)

                self.assertTrue(store.delete_digest_recipe(recipe.id))
                runs = store.list_digest_runs()
                self.assertEqual(len(runs), 1)
                self.assertIsNone(runs[0].recipe_id)

    def test_json_backup_v4_feeds_recipes_runs_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            db_a = os.path.join(td, "a.db")
            db_b = os.path.join(td, "b.db")
            backup_path = os.path.join(td, "backup_v4.json")
            feed_url = _u("newsletter.example.org", "/rss/")
            post_url = _u("newsletter.example.org", "/post-1/")

            with UserStateStore(db_a) as sa:
                f = sa.create_web_feed(
                    feed_url,
                    "Engineering Digest",
                    folder="Engineering",
                    feed_kind="substack",
                    now_iso="2026-08-05T10:00:00Z",
                )
                it, _ = sa.upsert_web_feed_item(
                    feed_id=f.id,
                    source_kind="substack",
                    guid="pe-1",
                    url=post_url,
                    title="System Design",
                    state="digest_queue",
                    now_iso="2026-08-05T10:05:00Z",
                )
                rec = sa.create_digest_recipe(
                    "Выходные",
                    schedule_kind="weekly",
                    schedule_config={"weekday": 6, "time": "09:00"},
                    now_iso="2026-08-05T10:10:00Z",
                )
                sa.record_digest_run(
                    "Выходные — выпуск 1",
                    recipe_id=rec.id,
                    articles_count=1,
                    item_ids=[it.id],
                    delivery_status="pending_usb",
                    now_iso="2026-08-05T10:15:00Z",
                )
                payload = sa.export_to_dict()
                self.assertEqual(payload["backup_version"], USER_STATE_BACKUP_VERSION)
                self.assertEqual(payload["schema_version"], USER_STATE_SCHEMA_VERSION)
                exp_stats = sa.export_json(backup_path)
                self.assertEqual(exp_stats["web_feeds"], 1)
                self.assertEqual(exp_stats["web_feed_items"], 1)
                self.assertEqual(exp_stats["digest_recipes"], 1)
                self.assertEqual(exp_stats["digest_runs"], 1)

            with UserStateStore(db_b) as sb:
                sb.create_web_feed(
                    _u("local.example.net", "/rss"),
                    "Local Feed",
                    now_iso="2026-08-01T00:00:00Z",
                )
                m_stats = sb.import_json(backup_path, mode="merge")
                self.assertEqual(m_stats["web_feeds"], 1)
                self.assertEqual(m_stats["web_feed_items"], 1)
                self.assertEqual(m_stats["digest_recipes"], 1)
                self.assertEqual(m_stats["digest_runs"], 1)
                self.assertEqual(len(sb.list_web_feeds()), 2)

                m_stats2 = sb.import_json(backup_path, mode="merge")
                self.assertEqual(m_stats2["digest_runs"], 0)
                self.assertEqual(len(sb.list_digest_runs()), 1)

                imported_item = sb.list_web_feed_items()[0]
                imported_feed = sb.get_web_feed_by_url(feed_url)
                self.assertEqual(imported_item.feed_id, imported_feed.id)
                self.assertEqual(imported_item.state, "digest_queue")

                o_stats = sb.import_json(backup_path, mode="overwrite")
                self.assertEqual(o_stats["web_feeds"], 1)
                self.assertEqual([x.title for x in sb.list_web_feeds()], ["Engineering Digest"])


if __name__ == "__main__":
    unittest.main()
