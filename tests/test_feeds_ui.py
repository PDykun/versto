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

    def test_hide_and_show_reading_stream_persisted(self):
        self.win.switch_page(PAGE_FEEDS_INDEX)
        self.app.processEvents()
        fv = self.win.views.feeds
        assert fv is not None

        # По умолчанию поток чтения виден, а кнопка возврата потока скрыта
        self.assertFalse(self.win.is_feeds_stream_hidden())
        self.assertFalse(fv.feeds_stream_panel.isHidden())
        self.assertTrue(fv.btn_feeds_show_stream.isHidden())

        # Скрываем «Поток чтения»
        self.win.set_feeds_stream_hidden(True, save=True)
        self.app.processEvents()
        self.assertTrue(self.win.is_feeds_stream_hidden())
        self.assertTrue(fv.feeds_stream_panel.isHidden())
        self.assertFalse(fv.btn_feeds_show_stream.isHidden())
        self.assertEqual(self.win.app_settings.get("feeds_stream_hidden"), "true")

        # Возвращаем «Поток чтения» через toggle
        self.win.toggle_feeds_stream()
        self.app.processEvents()
        self.assertFalse(self.win.is_feeds_stream_hidden())
        self.assertFalse(fv.feeds_stream_panel.isHidden())
        self.assertTrue(fv.btn_feeds_show_stream.isHidden())
        self.assertEqual(self.win.app_settings.get("feeds_stream_hidden"), "false")

    def test_left_and_right_panel_toggles_on_feeds_page(self):
        self.win.switch_page(PAGE_FEEDS_INDEX)
        self.app.processEvents()
        fv = self.win.views.feeds
        assert fv is not None

        self.assertTrue(self.win.unified_titlebar.btn_toggle_left_panel.isEnabled())
        self.assertTrue(self.win.unified_titlebar.btn_toggle_right_panel.isEnabled())

        self.assertFalse(fv.feeds_left_panel.isHidden())
        self.win.toggle_active_left_panel()
        self.assertTrue(fv.feeds_left_panel.isHidden())
        self.assertEqual(self.win.app_settings.get("feeds_left_panel_collapsed"), "true")
        self.win.toggle_active_left_panel()
        self.assertFalse(fv.feeds_left_panel.isHidden())
        self.assertEqual(self.win.app_settings.get("feeds_left_panel_collapsed"), "false")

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

        # Элемент виден в потоке чтения
        self.assertGreaterEqual(fv.feeds_items_list.count(), 1)
        fv.feeds_items_list.setCurrentRow(0)
        self.win.feeds_toggle_selected_item_queued()
        self.app.processEvents()

        queued = store.list_web_feed_items(states=("digest_queue",))
        self.assertEqual(len(queued), 1)
        self.assertIn("1", fv.lbl_feeds_queue_summary.text())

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

        # Проверка отложенной доставки USB-дайджеста при подключении ридера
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
        fake_reader = SimpleNamespace(
            device_id="usb:test",
            name="Test Reader",
            transport="usb",
            mount_path=usb_dir,
        )
        with patch.object(self.win, "enqueue_import_paths", lambda paths: None):
            self.win.on_reader_connected_for_feeds([fake_reader])
        runs = store.list_digest_runs()
        self.assertEqual(runs[0].delivery_status, "sent")


if __name__ == "__main__":
    unittest.main()
