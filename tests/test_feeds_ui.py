"""Офлайн UI- и интеграционные тесты вкладки «Периодика» (Этап 3)."""

from __future__ import annotations

import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent
from PyQt6.QtWidgets import QApplication

from core.i18n import init_locale
from core.online_libraries import LibrarySourceConfig
from core.online_libraries.services import serialize_online_library_sources
from core.web_articles.library_store import WEB_ARTICLES_SOURCE_ID
from ui.pages import PAGE_FEEDS_INDEX
from ui.shell import ActivityRail, collect_window_commands
from ui.theme import init_themes

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _u(host: str, path: str = "/") -> str:
    return "https" + "://" + host + path


def _ensure_qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication(["test_feeds_ui"])
    init_locale(os.path.join(_ROOT, "locales"), os.path.join(_ROOT, "locales"))
    init_themes(os.path.join(_ROOT, "themes"), os.path.join(_ROOT, "themes"))
    return app


class TestFeedsUiIntegration(unittest.TestCase):
    """Интеграционные тесты вкладки «Периодика» в MainWindow (offscreen)."""

    @classmethod
    def setUpClass(cls):
        cls.app = _ensure_qapp()

    def setUp(self):
        import versto
        from ui.app_runtime import AppRuntimePaths

        self._tmp = tempfile.TemporaryDirectory()
        base = self._tmp.name
        fonts_dir = os.path.join(base, "fonts")
        presets_dir = os.path.join(base, "presets")
        os.makedirs(fonts_dir, exist_ok=True)
        os.makedirs(presets_dir, exist_ok=True)

        self._runtime = AppRuntimePaths(
            base_dir=base,
            fbc_cmd="",
            fbc_detected_version="",
            fbc_config_path=os.path.join(base, "fbc.toml"),
            css_path=os.path.join(base, "default.css"),
            bundled_css_path=os.path.join(_ROOT, "default.css"),
            fonts_dir=fonts_dir,
            icons_dir=os.path.join(_ROOT, "icons"),
            settings_path=os.path.join(base, "settings.json"),
            locales_dir=os.path.join(_ROOT, "locales"),
            bundled_locales_dir=os.path.join(_ROOT, "locales"),
            themes_dir=os.path.join(_ROOT, "themes"),
            bundled_themes_dir=os.path.join(_ROOT, "themes"),
            presets_dir=presets_dir,
            bundled_presets_dir=os.path.join(_ROOT, "presets"),
            log_path=os.path.join(base, "versto.log"),
        )

        self._patches = [
            patch.object(versto.ReaderController, "init_reader_monitor", lambda self: None),
            patch.object(versto.TrayWatchController, "init_tray_and_watch", lambda self: None),
            patch.object(versto.UpdatesController, "_ensure_fbc_on_startup", lambda self, *a, **kw: None),
            patch.object(versto.UpdatesController, "_schedule_startup_update_check", lambda self: None),
        ]
        for p in self._patches:
            p.start()

        self.win = versto.MainWindow(runtime=self._runtime)
        self.win.show()
        self.app.processEvents()

    def tearDown(self):
        try:
            self.win._force_quit = True
            self.win.close()
            self.win.deleteLater()
            self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.app.processEvents()
        finally:
            for p in self._patches:
                p.stop()
            self._tmp.cleanup()

    def test_activity_rail_and_command_palette_include_feeds(self):
        rail = ActivityRail()
        try:
            self.assertIn(PAGE_FEEDS_INDEX, rail.nav_buttons)
            self.assertFalse(rail.nav_buttons[PAGE_FEEDS_INDEX].isHidden())
        finally:
            rail.close()

        self.assertIn(PAGE_FEEDS_INDEX, self.win.nav_buttons)
        self.assertFalse(self.win.nav_buttons[PAGE_FEEDS_INDEX].isHidden())

        commands = collect_window_commands(self.win)
        cmd_ids = {entry.id for entry in commands}
        self.assertIn("nav:feeds", cmd_ids)

        self.win.switch_page(PAGE_FEEDS_INDEX)
        self.app.processEvents()
        self.assertEqual(self.win.pages.currentIndex(), PAGE_FEEDS_INDEX)
        self.assertIsNotNone(self.win.views.feeds)

    def test_left_and_right_panel_toggles_on_feeds_page(self):
        self.win.switch_page(PAGE_FEEDS_INDEX)
        self.app.processEvents()
        fv = self.win.views.feeds
        assert fv is not None

        self.assertTrue(self.win.unified_titlebar.btn_toggle_left_panel.isEnabled())
        self.assertTrue(self.win.unified_titlebar.btn_toggle_right_panel.isEnabled())
        self.assertFalse(fv.feeds_stream_panel.isHidden())
        self.assertEqual(fv.btn_feeds_toggle_left._icon_name, "sidebar_collapse")

        self.assertFalse(fv.feeds_left_panel.isHidden())
        fv.btn_feeds_toggle_left.click()
        self.app.processEvents()
        self.assertTrue(fv.feeds_left_panel.isHidden())
        self.assertEqual(self.win.app_settings.get("feeds_left_panel_collapsed"), "true")
        self.assertEqual(fv.btn_feeds_toggle_left._icon_name, "sidebar_expand")
        self.win.toggle_active_left_panel()
        self.assertFalse(fv.feeds_left_panel.isHidden())
        self.assertEqual(self.win.app_settings.get("feeds_left_panel_collapsed"), "false")
        self.assertEqual(fv.btn_feeds_toggle_left._icon_name, "sidebar_collapse")

        self.assertFalse(fv.feeds_right_panel.isHidden())
        self.win.toggle_active_right_panel()
        self.assertTrue(fv.feeds_right_panel.isHidden())
        self.assertEqual(self.win.app_settings.get("feeds_right_panel_collapsed"), "true")
        self.win.toggle_active_right_panel()
        self.assertFalse(fv.feeds_right_panel.isHidden())
        self.assertEqual(self.win.app_settings.get("feeds_right_panel_collapsed"), "false")

    def test_web_articles_source_excluded_from_library_ui(self):
        web_src = LibrarySourceConfig(
            source_id=WEB_ARTICLES_SOURCE_ID,
            provider_type="local_folder",
            name="Веб-статьи",
            custom_dir=os.path.join(self._tmp.name, "web_articles"),
        )
        other_src = LibrarySourceConfig(
            source_id="local_books_1",
            provider_type="local_folder",
            name="Мои книги",
            custom_dir=os.path.join(self._tmp.name, "books"),
        )
        self.win.app_settings["online_libraries"] = serialize_online_library_sources([web_src, other_src])
        self.win.app_settings["online_libraries_active_source"] = WEB_ARTICLES_SOURCE_ID

        sources = self.win._get_online_library_sources()
        source_ids = [s.source_id for s in sources]
        self.assertNotIn(WEB_ARTICLES_SOURCE_ID, source_ids)
        self.assertIn("local_books_1", source_ids)

    def test_clipper_event_appears_in_feeds_stream_and_item_states_work(self):
        self.win.switch_page(PAGE_FEEDS_INDEX)
        self.app.processEvents()
        fv = self.win.views.feeds
        assert fv is not None

        lib_dir = self.win._ensure_clipper_library_dir()
        fb2_path = os.path.join(lib_dir, "clipped_note.fb2")
        with open(fb2_path, "wb") as fh:
            fh.write(
                (
                    '<?xml version="1.0" encoding="utf-8"?>'
                    '<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0">'
                    "<description><title-info><book-title>Заметка из клиппера</book-title></title-info></description>"
                    "<body><section><p>Текст заметки.</p></section></body></FictionBook>"
                ).encode()
            )

        with patch("ui.controllers.lan_server_controller.send_system_notification"):
            self.win._on_clipper_saved_ui(
                {
                    "saved_path": fb2_path,
                    "action": "library",
                    "title": "Заметка из клиппера",
                    "url": _u("example.com", "/clipped-note"),
                    "kind": "article",
                    "articles_count": 1,
                }
            )
        self.app.processEvents()

        store = self.win._get_user_state_store()
        items = store.list_web_feed_items(source_kinds=("clipper",))
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].title, "Заметка из клиппера")

        # Элемент виден в потоке чтения, счётчик и бейдж на боковой панели обновлены
        self.assertGreaterEqual(fv.feeds_items_list.count(), 1)
        self.assertEqual(fv.feeds_stream_count_badge.count, 1)
        self.assertTrue(fv.lbl_feeds_stream_status.isHidden())
        self.assertEqual(self.win.nav_buttons[PAGE_FEEDS_INDEX]._badge_count, 1)

        fv.feeds_items_list.setCurrentRow(0)
        self.win.feeds_toggle_selected_item_queued()
        self.app.processEvents()

        queued = store.list_web_feed_items(states=("digest_queue",))
        self.assertEqual(len(queued), 1)
        self.assertEqual(fv.btn_feeds_digests._badge_count, 1)
        dlg = self.win.feeds_open_digest_manager()
        self.app.processEvents()
        assert dlg is not None
        try:
            self.assertIn("1", dlg.lbl_queue_summary.text())
            self.assertEqual(dlg.btn_build_digest._badge_count, 1)
            self.assertEqual(dlg.btn_build_send._badge_count, 1)
            self.assertEqual(dlg.btn_clear_queue._badge_count, 1)
        finally:
            dlg.close()

    def test_opml_import_export_and_reader_connected_usb_flush(self):
        self.win.switch_page(PAGE_FEEDS_INDEX)
        self.app.processEvents()

        opml_in = os.path.join(self._tmp.name, "subs.opml")
        opml_out = os.path.join(self._tmp.name, "exported.opml")
        feed_url = _u("example.org", "/rss.xml")
        site_url = _u("example.org", "/")
        with open(opml_in, "w", encoding="utf-8") as fh:
            fh.write(
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<opml version="2.0"><head><title>Test</title></head><body>\n'
                '<outline text="Tech" title="Tech">\n'
                f'  <outline type="rss" text="Example Feed" title="Example Feed" xmlUrl="{feed_url}" htmlUrl="{site_url}" />\n'
                "</outline>\n</body></opml>\n"
            )

        self.win.feeds_import_opml_file(opml_in)
        self.app.processEvents()
        store = self.win._get_user_state_store()
        feeds = store.list_web_feeds()
        self.assertEqual(len(feeds), 1)
        self.assertEqual(feeds[0].title, "Example Feed")

        self.win.feeds_export_opml_file(opml_out)
        self.assertTrue(os.path.isfile(opml_out))
        with open(opml_out, encoding="utf-8") as fh:
            exported = fh.read()
        self.assertIn("Example Feed", exported)
        self.assertIn(feed_url, exported)

        # Проверка отложенной доставки USB-дайджеста при подключении ридера (асинхронно, без очереди Конвертера)
        import time

        from core.reader_monitor import ReaderConnectionInfo

        usb_dir = os.path.join(self._tmp.name, "usb_reader")
        os.makedirs(usb_dir, exist_ok=True)
        digest_fp = os.path.join(self._tmp.name, "morning_digest.fb2")
        with open(digest_fp, "wb") as fh:
            fh.write(b"<FictionBook/>")
        store.record_digest_run(
            recipe_id=None,
            title="Утренний дайджест",
            fb2_path=digest_fp,
            output_format="fb2",
            articles_count=2,
            delivery_status="pending_usb",
        )
        fake_reader = ReaderConnectionInfo(
            kind="folder",
            name="Test Reader",
            device_id=usb_dir,
            path=usb_dir,
        )
        self.win._connected_readers = [fake_reader]
        with patch.object(self.win, "enqueue_import_paths") as mock_enqueue:
            self.win.on_reader_connected_for_feeds([fake_reader])
            for _ in range(100):
                self.app.processEvents()
                if self.win.feeds_controller._feed_usb_flush_worker is None:
                    break
                time.sleep(0.02)
            mock_enqueue.assert_not_called()
        runs = store.list_digest_runs()
        self.assertEqual(runs[0].delivery_status, "sent")
        self.assertEqual(runs[0].error_text, "")
        self.assertTrue(os.path.isfile(os.path.join(usb_dir, "morning_digest.fb2")))

    def test_pending_usb_delivery_error_keeps_pending_and_no_sync_to_device(self):
        import time

        from core.reader_monitor import ReaderConnectionInfo

        feeds_ctrl_path = os.path.join(_ROOT, "ui", "controllers", "feeds_controller.py")
        with open(feeds_ctrl_path, encoding="utf-8") as fh:
            self.assertNotIn("sync_to_device", fh.read())

        self.win.switch_page(PAGE_FEEDS_INDEX)
        self.app.processEvents()
        store = self.win._get_user_state_store()

        usb_dir = os.path.join(self._tmp.name, "usb_reader_err")
        os.makedirs(usb_dir, exist_ok=True)
        digest_fp = os.path.join(self._tmp.name, "evening_digest.fb2")
        with open(digest_fp, "wb") as fh:
            fh.write(b"<FictionBook/>")
        run = store.record_digest_run(
            recipe_id=None,
            title="Вечерний дайджест",
            fb2_path=digest_fp,
            output_format="fb2",
            articles_count=1,
            delivery_status="pending_usb",
        )

        # 1. Без подключённого ридера статус остаётся pending_usb
        self.win._connected_readers = []
        self.win.on_reader_connected_for_feeds([])
        self.assertIsNone(self.win.feeds_controller._feed_usb_flush_worker)
        self.assertEqual(store.list_digest_runs()[0].delivery_status, "pending_usb")

        # 2. При занятом блокирующем воркере статус остаётся pending_usb
        reader = ReaderConnectionInfo(kind="folder", name="Test Reader", device_id=usb_dir, path=usb_dir)
        self.win._connected_readers = [reader]
        busy_worker = SimpleNamespace(isRunning=lambda: True)
        self.win._convert_worker = busy_worker
        try:
            self.win.on_reader_connected_for_feeds([reader])
            self.assertIsNone(self.win.feeds_controller._feed_usb_flush_worker)
            self.assertEqual(store.list_digest_runs()[0].delivery_status, "pending_usb")
        finally:
            self.win._convert_worker = None

        # 3. При ошибке доставки выпуск остаётся pending_usb с error_text и не переходит в sent
        toasts: list[tuple[str, str]] = []
        with (
            patch.object(
                self.win.feeds_controller,
                "_deliver_pending_usb_file",
                side_effect=RuntimeError("USB write failed"),
            ),
            patch.object(self.win, "enqueue_import_paths") as mock_enqueue,
            patch.object(self.win, "show_toast", side_effect=lambda text, kind="info": toasts.append((text, kind))),
        ):
            self.win.on_reader_connected_for_feeds([reader])
            for _ in range(100):
                self.app.processEvents()
                if self.win.feeds_controller._feed_usb_flush_worker is None:
                    break
                time.sleep(0.02)
            mock_enqueue.assert_not_called()

        after_err = [r for r in store.list_digest_runs() if r.id == run.id][0]
        self.assertEqual(after_err.delivery_status, "pending_usb")
        self.assertIn("USB write failed", after_err.error_text)
        self.assertTrue(any(kind == "warning" for _, kind in toasts))

        # 4. При повторной успешной доставке выпуск переходит в sent и error_text очищается
        toasts.clear()
        with patch.object(self.win, "show_toast", side_effect=lambda text, kind="info": toasts.append((text, kind))):
            self.win.on_reader_connected_for_feeds([reader])
            for _ in range(100):
                self.app.processEvents()
                if self.win.feeds_controller._feed_usb_flush_worker is None:
                    break
                time.sleep(0.02)

        after_ok = [r for r in store.list_digest_runs() if r.id == run.id][0]
        self.assertEqual(after_ok.delivery_status, "sent")
        self.assertEqual(after_ok.error_text, "")
        self.assertTrue(os.path.isfile(os.path.join(usb_dir, "evening_digest.fb2")))
        self.assertTrue(any(kind == "success" for _, kind in toasts))

    def test_feeds_refresh_counts_new_items_for_toast_and_scheduler(self):
        from core.feeds.scheduler import FeedRefreshResult

        self.win.switch_page(PAGE_FEEDS_INDEX)
        self.app.processEvents()

        results = [
            FeedRefreshResult(feed_id=1, title="Feed A", ok=True, new_items=3),
            FeedRefreshResult(feed_id=2, title="Feed B", ok=True, new_items=2),
        ]
        toasts: list[tuple[str, str]] = []
        with patch.object(self.win, "show_toast", side_effect=lambda text, kind="info": toasts.append((text, kind))):
            self.win._on_feeds_refreshed(results, "")
        self.assertEqual(len(toasts), 1)
        self.assertIn("5", toasts[0][0])
        self.assertEqual(toasts[0][1], "success")

        with patch.object(self.win.feeds_controller, "refresh_feeds_view") as mock_refresh:
            self.win._on_scheduler_feeds_refreshed([FeedRefreshResult(feed_id=1, title="A", ok=True, new_items=0)])
            mock_refresh.assert_not_called()
            self.win._on_scheduler_feeds_refreshed(results)
            mock_refresh.assert_called_once()

    def test_feeds_reader_font_scale_focus_mode_and_full_text_fetch(self):
        import time

        from PyQt6.QtCore import Qt
        from PyQt6.QtGui import QKeyEvent

        from core.web_articles.models import WebArticle, WebArticleBlock

        self.win.switch_page(PAGE_FEEDS_INDEX)
        self.app.processEvents()
        fv = self.win.views.feeds
        sv = self.win.views.settings
        assert fv is not None and sv is not None and sv.feeds_reader_font_scale_combo is not None

        # Масштаб шрифта: кнопки A+/A−/100% и синхронизация с Настройками
        self.assertEqual(fv.btn_feeds_font_reset.text(), "100%")
        self.assertEqual(sv.feeds_reader_font_scale_combo.currentData(), "100")

        fv.btn_feeds_font_inc.click()
        self.app.processEvents()
        self.assertEqual(fv.btn_feeds_font_reset.text(), "110%")
        self.assertEqual(self.win.app_settings.get("feeds_reader_font_scale"), "110")
        self.assertEqual(sv.feeds_reader_font_scale_combo.currentData(), "110")

        fv.btn_feeds_font_dec.click()
        self.app.processEvents()
        self.assertEqual(fv.btn_feeds_font_reset.text(), "100%")

        self.win.on_feeds_setting_changed("feeds_reader_font_scale", "130")
        self.app.processEvents()
        self.assertEqual(fv.btn_feeds_font_reset.text(), "130%")

        fv.btn_feeds_font_reset.click()
        self.app.processEvents()
        self.assertEqual(fv.btn_feeds_font_reset.text(), "100%")

        # Режим «Фокус чтения» + выход по Esc
        fv.btn_feeds_focus.click()
        self.app.processEvents()
        self.assertTrue(fv.feeds_left_panel.isHidden())
        self.assertTrue(fv.feeds_stream_panel.isHidden())
        self.assertFalse(fv.feeds_right_panel.isHidden())
        self.assertFalse(fv.btn_feeds_prev_item.isHidden())
        self.assertFalse(fv.btn_feeds_next_item.isHidden())
        self.assertEqual(fv.feeds_reader_browser.maximumWidth(), 760)

        esc_ev = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
        self.win.keyPressEvent(esc_ev)
        self.app.processEvents()
        self.assertFalse(fv.feeds_left_panel.isHidden())
        self.assertFalse(fv.feeds_stream_panel.isHidden())
        self.assertTrue(fv.btn_feeds_prev_item.isHidden())
        self.assertTrue(fv.btn_feeds_next_item.isHidden())

        # Дозагрузка полного текста с кэшированием в SQLite
        store = self.win._get_user_state_store()
        item, _ = store.upsert_web_feed_item(
            url=_u("example.com", "/excerpt-post"),
            title="Короткий пост",
            domain="example.com",
            source_kind="rss",
            content_html="",
            excerpt="Только анонс.",
            state="inbox",
        )
        self.win.refresh_feeds_view()
        self.app.processEvents()
        fv.feeds_items_list.setCurrentRow(0)
        self.app.processEvents()
        self.assertTrue(fv.btn_feeds_fetch_full.isEnabled())

        fake_article = WebArticle(
            url=_u("example.com", "/excerpt-post"),
            title="Короткий пост",
            blocks=[WebArticleBlock(kind="paragraph", text="Полный загруженный абзац статьи.")],
        )
        with patch("core.web_article.fetch_and_extract_web_article", return_value=fake_article):
            fv.btn_feeds_fetch_full.click()
            for _ in range(80):
                self.app.processEvents()
                if self.win.feeds_controller._feed_article_fetch_worker is None:
                    break
                time.sleep(0.02)
        self.app.processEvents()
        updated = store.get_web_feed_item(item.id)
        assert updated is not None
        self.assertIn("Полный загруженный абзац статьи.", updated.content_html)
        self.assertIn("Полный загруженный абзац статьи.", fv.feeds_reader_browser.toPlainText())

    def test_deliver_digest_path_routes_without_usb_reader_and_without_converter_queue(self):
        from core.user_state_feeds import DigestRecipe, DigestRun

        digest_fp = os.path.join(self._tmp.name, "recipe_digest.fb2")
        with open(digest_fp, "wb") as fh:
            fh.write(b"<FictionBook/>")
        epub_fp = os.path.join(self._tmp.name, "recipe_digest.epub")
        with open(epub_fp, "wb") as fh:
            fh.write(b"epub")

        self.win._connected_readers = []
        self.win._connected_reader = None
        recipe = DigestRecipe(
            id=1,
            name="Morning WebDAV",
            output_format="epub",
            delivery_channel="webdav",
        )

        with (
            patch("ui.controllers.feeds_controller.deliver_digest_file", return_value=epub_fp) as mock_deliver,
            patch.object(self.win, "enqueue_import_paths") as mock_enqueue,
        ):
            out = self.win.feeds_controller._deliver_digest_path(digest_fp, recipe, None)
            self.assertEqual(out, epub_fp)
            mock_deliver.assert_called_once()
            mock_enqueue.assert_not_called()

            # _on_digest_built не добавляет дайджест в очередь Конвертера (ни при ручной, ни при рецептной сборке)
            for channel, status in (("webdav", "sent"), ("none", "created")):
                run = DigestRun(
                    id=1,
                    recipe_id=1 if channel == "webdav" else None,
                    title="Morning WebDAV",
                    articles_count=2,
                    fb2_path=digest_fp,
                    converted_path=epub_fp if channel == "webdav" else "",
                    output_format="epub" if channel == "webdav" else "fb2",
                    delivery_channel=channel,
                    delivery_status=status,
                )
                self.win.feeds_controller._on_digest_built(run, "")
            mock_enqueue.assert_not_called()

    def test_stream_multiselect_batch_actions_and_preview_panel(self):
        from PyQt6.QtWidgets import QAbstractItemView

        self.win.switch_page(PAGE_FEEDS_INDEX)
        self.app.processEvents()
        fv = self.win.views.feeds
        assert fv is not None
        self.assertEqual(fv.feeds_items_list.selectionMode(), QAbstractItemView.SelectionMode.ExtendedSelection)

        store = self.win._get_user_state_store()
        it1, _ = store.upsert_web_feed_item(
            url=_u("example.com", "/art-1"),
            title="Статья один",
            author="Алиса",
            domain="example.com",
            source_kind="rss",
            content_html="<p>Первый абзац.</p><p>Второй абзац.</p>",
            excerpt="Короткая выдержка 1",
            reading_minutes=4,
            state="inbox",
        )
        it2, _ = store.upsert_web_feed_item(
            url=_u("example.com", "/art-2"),
            title="Статья два",
            author="Боб",
            domain="example.com",
            source_kind="rss",
            content_html="",
            excerpt="Только выдержка второй статьи.",
            reading_minutes=6,
            state="inbox",
        )
        it3, _ = store.upsert_web_feed_item(
            url=_u("example.com", "/art-3"),
            title="Статья три",
            domain="example.com",
            source_kind="rss",
            content_html="",
            excerpt="",
            reading_minutes=2,
            state="inbox",
        )
        self.win.refresh_feeds_view()
        self.app.processEvents()
        self.assertEqual(fv.feeds_items_list.count(), 3)

        # Пустой выбор -> заглушка в ридере и выключенные кнопки
        fv.feeds_items_list.clearSelection()
        self.app.processEvents()
        self.assertFalse(fv.btn_feeds_item_queue.isEnabled())
        self.assertFalse(fv.btn_feeds_item_read.isEnabled())
        self.assertFalse(fv.btn_feeds_item_archive.isEnabled())
        self.assertFalse(fv.btn_feeds_item_open.isEnabled())
        self.assertFalse(fv.btn_feeds_item_converter.isEnabled())
        self.assertFalse(fv.btn_feeds_fetch_full.isEnabled())
        self.assertNotIn("Статья один", fv.feeds_reader_browser.toPlainText())

        # Одиночный выбор с HTML-текстом -> абзацы без сырых HTML-тегов
        by_id = {}
        for row in range(fv.feeds_items_list.count()):
            lw = fv.feeds_items_list.item(row)
            by_id[int(lw.data(0x0100))] = lw
        by_id[it1.id].setSelected(True)
        self.app.processEvents()
        reader_text = fv.feeds_reader_browser.toPlainText()
        self.assertIn("Статья один", reader_text)
        self.assertIn("Первый абзац.", reader_text)
        self.assertIn("Второй абзац.", reader_text)
        self.assertNotIn("<p>", reader_text)
        self.assertTrue(fv.btn_feeds_item_open.isEnabled())
        self.assertTrue(fv.btn_feeds_fetch_full.isEnabled())
        self.assertFalse(fv.btn_feeds_item_converter.isEnabled())

        # Одиночный выбор без content_html -> fallback на excerpt
        fv.feeds_items_list.clearSelection()
        by_id[it2.id].setSelected(True)
        self.app.processEvents()
        self.assertIn("Только выдержка второй статьи.", fv.feeds_reader_browser.toPlainText())

        # Мультивыбор (3 статьи) -> счётчики в кнопках, иконочные кнопки выключены, сводка в ридере
        by_id[it1.id].setSelected(True)
        by_id[it2.id].setSelected(True)
        by_id[it3.id].setSelected(True)
        self.app.processEvents()
        self.assertIn("(3)", fv.btn_feeds_item_queue.text())
        self.assertIn("(3)", fv.btn_feeds_item_read.text())
        self.assertIn("(3)", fv.btn_feeds_item_archive.text())
        self.assertFalse(fv.btn_feeds_item_open.isEnabled())
        self.assertFalse(fv.btn_feeds_item_converter.isEnabled())
        self.assertFalse(fv.btn_feeds_fetch_full.isEnabled())
        multi_text = fv.feeds_reader_browser.toPlainText()
        self.assertIn("3", multi_text)
        self.assertIn("12", multi_text)

        # Пакетное добавление в очередь
        self.win.feeds_toggle_selected_item_queued()
        self.app.processEvents()
        queued = store.list_web_feed_items(states=("digest_queue",))
        self.assertEqual(len(queued), 3)

        # Пакетное снятие с очереди (когда все выбранные уже в очереди)
        for row in range(fv.feeds_items_list.count()):
            fv.feeds_items_list.item(row).setSelected(True)
        self.app.processEvents()
        self.win.feeds_toggle_selected_item_queued()
        self.app.processEvents()
        self.assertEqual(len(store.list_web_feed_items(states=("digest_queue",))), 0)

        # Пакетная пометка прочитанным
        for row in range(fv.feeds_items_list.count()):
            fv.feeds_items_list.item(row).setSelected(True)
        self.win.feeds_mark_selected_item_read()
        self.app.processEvents()
        self.assertEqual(len(store.list_web_feed_items(states=("delivered",))), 3)

        # Пакетная архивация
        for row in range(fv.feeds_items_list.count()):
            fv.feeds_items_list.item(row).setSelected(True)
        self.win.feeds_archive_selected_item()
        self.app.processEvents()
        self.assertEqual(len(store.list_web_feed_items(states=("archived",))), 3)

    def test_feeds_add_url_button_opens_web_article_dialog(self):
        self.win.switch_page(PAGE_FEEDS_INDEX)
        self.app.processEvents()
        fv = self.win.views.feeds
        assert fv is not None

        with patch.object(self.win.queue_controller, "open_web_article_dialog") as mock_open:
            fv.btn_feeds_add_url.click()
            self.app.processEvents()
        mock_open.assert_called_once_with()

    def test_standard_splitter_handle_width_across_pages(self):
        from ui.theme import STANDARD_SPLITTER_HANDLE_WIDTH

        self.win.resize(1280, 820)
        self.win.switch_page(PAGE_FEEDS_INDEX)
        self.app.processEvents()
        fv = self.win.views.feeds
        cv = self.win.views.converter
        lv = self.win.views.library
        assert fv is not None and cv is not None and lv is not None

        for sp in (fv.feeds_splitter, cv.converter_splitter, lv.lib_main_splitter):
            self.assertEqual(sp.handleWidth(), STANDARD_SPLITTER_HANDLE_WIDTH)
            for idx in range(1, sp.count()):
                self.assertEqual(sp.handle(idx).width(), STANDARD_SPLITTER_HANDLE_WIDTH)

    def test_feeds_auto_refresh_setting_toggles_interval_row_visibility(self):
        from ui.pages import PAGE_SETTINGS_INDEX

        self.win.app_settings["feeds_auto_refresh_enabled"] = "true"
        self.win.switch_page(PAGE_SETTINGS_INDEX)
        self.win.select_settings_category("clipper")
        self.app.processEvents()
        sv = self.win.views.settings
        assert sv is not None and sv.feeds_refresh_interval_combo is not None

        interval_rows = [
            entry["widget"]
            for entry in sv.settings_rows
            if entry["widget"].isAncestorOf(sv.feeds_refresh_interval_combo)
        ]
        self.assertEqual(len(interval_rows), 1)
        interval_row = interval_rows[0]
        self.assertFalse(interval_row.isHidden())

        with patch.object(
            self.win.settings_controller,
            "refresh_settings_visibility",
            wraps=self.win.settings_controller.refresh_settings_visibility,
        ) as mock_refresh:
            self.win.on_feeds_setting_changed("feeds_auto_refresh_enabled", "false")
            self.app.processEvents()

            mock_refresh.assert_called_once_with()
            self.assertTrue(interval_row.isHidden())

            self.win.on_feeds_setting_changed("feeds_auto_refresh_enabled", "true")
            self.app.processEvents()

            self.assertEqual(mock_refresh.call_count, 2)
            self.assertFalse(interval_row.isHidden())

    def test_opml_menu_calls_delete_later_when_dismissed(self):
        from PyQt6.QtWidgets import QMenu

        self.win.switch_page(PAGE_FEEDS_INDEX)
        self.app.processEvents()

        delete_calls: list[QMenu] = []
        orig_delete_later = QMenu.deleteLater

        def _spy_delete_later(menu_self):
            delete_calls.append(menu_self)
            return orig_delete_later(menu_self)

        with (
            patch.object(QMenu, "exec", return_value=None) as mock_exec,
            patch.object(QMenu, "deleteLater", _spy_delete_later),
        ):
            self.win.feeds_open_opml_menu()
            self.app.processEvents()

        mock_exec.assert_called_once()
        self.assertEqual(len(delete_calls), 1)

    def test_manual_digest_send_to_reader_uses_webdav_and_output_format(self):
        self.win.switch_page(PAGE_FEEDS_INDEX)
        self.app.processEvents()
        store = self.win._get_user_state_store()
        store.upsert_web_feed_item(
            url=_u("example.com", "/manual-webdav"),
            title="Статья для WebDAV",
            domain="example.com",
            source_kind="rss",
            content_html="<p>Текст для отправки.</p>",
            state="digest_queue",
        )
        self.win.app_settings["device_sync_mode"] = "webdav"
        self.win.app_settings["output_format"] = "kepub"

        captured = []

        class _DummyWorker:
            def __init__(self, _store, recipe, **kwargs):
                captured.append((recipe, kwargs))
                self.finished_digest = SimpleNamespace(connect=lambda *_a, **_kw: None)
                self.finished = SimpleNamespace(connect=lambda *_a, **_kw: None)

            def isRunning(self) -> bool:
                return False

            def start(self) -> None:
                pass

            def deleteLater(self) -> None:
                pass

        with patch("ui.controllers.feeds_controller.DigestBuildWorker", _DummyWorker):
            self.win.feeds_build_manual_digest(send_to_reader=True)

        self.assertEqual(len(captured), 1)
        recipe, kwargs = captured[0]
        self.assertEqual(recipe.delivery_channel, "webdav")
        self.assertEqual(recipe.output_format, "kepub")
        self.assertIsNotNone(kwargs.get("deliver_cb"))

    def test_manual_digest_mtp_with_connected_reader_triggers_immediate_delivery(self):
        import time

        from core.reader_monitor import ReaderConnectionInfo

        self.win.switch_page(PAGE_FEEDS_INDEX)
        self.app.processEvents()
        store = self.win._get_user_state_store()
        store.upsert_web_feed_item(
            url=_u("example.com", "/manual-mtp"),
            title="Статья для MTP",
            domain="example.com",
            source_kind="rss",
            content_html="<p>" + ("Подробный текст статьи для офлайн-сборки дайджеста на подключённый ридер. " * 8) + "</p>",
            state="digest_queue",
        )
        self.win.app_settings["device_sync_mode"] = "mtp"
        self.win.app_settings["output_format"] = "fb2"

        fake_reader = ReaderConnectionInfo(
            kind="mtp",
            name="PocketBook MTP",
            device_id="mtp-1",
            path="",
        )
        self.win._connected_readers = [fake_reader]

        with (
            patch.object(self.win.feeds_controller, "_notify_message") as mock_notify,
            patch.object(
                self.win.feeds_controller,
                "on_reader_connected_for_feeds",
                wraps=self.win.feeds_controller.on_reader_connected_for_feeds,
            ) as mock_flush,
            patch.object(
                self.win.feeds_controller,
                "_deliver_pending_usb_file",
                side_effect=lambda run, fp, *_a, **_kw: fp,
            ) as mock_deliver,
        ):
            self.win.feeds_build_manual_digest(send_to_reader=True)
            for _ in range(150):
                self.app.processEvents()
                if (
                    self.win.feeds_controller._feed_digest_worker is None
                    and self.win.feeds_controller._feed_usb_flush_worker is None
                    and mock_flush.called
                ):
                    break
                time.sleep(0.02)

        mock_notify.assert_not_called()
        mock_flush.assert_called_once()
        mock_deliver.assert_called_once()
        runs = store.list_digest_runs()
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0].delivery_status, "sent")
        self.assertEqual(runs[0].output_format, "fb2")


if __name__ == "__main__":
    unittest.main()
