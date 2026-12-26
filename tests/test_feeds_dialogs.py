"""Оффлайн-тесты диалогов и настроек вкладки «Периодика» (Этап 4)."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent, QTime
from PyQt6.QtWidgets import QApplication, QDialog, QVBoxLayout, QWidget

from core.user_state import UserStateStore
from core.user_state_feeds import DigestRecipe, WebFeed
from core.workers.feed_workers import FeedSchedulerManager
from ui.controllers.feeds_controller import FeedsController
from ui.dialogs.feeds_dialogs import AddFeedDialog, DigestManagerDialog, DigestRecipeDialog
from ui.pages.feeds_page import build_feeds_page
from ui.pages.settings.common import SettingsBuildRegistry
from ui.pages.settings.delivery import _build_feeds_section

_APP: QApplication | None = None


def _get_app() -> QApplication:
    global _APP
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    assert isinstance(app, QApplication)
    _APP = app
    return app


def _pump_events(iterations: int = 10) -> None:
    app = _get_app()
    for _ in range(iterations):
        app.processEvents()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)


class TestAddFeedDialog(unittest.TestCase):
    def setUp(self) -> None:
        _get_app()

    def test_manual_url_normalization_and_empty_validation(self) -> None:
        dlg = AddFeedDialog(existing_folders=["Tech", "News"])
        try:
            # Пустой URL не пропускает диалог
            dlg._on_accept()
            self.assertNotEqual(dlg.result(), QDialog.DialogCode.Accepted)
            self.assertTrue(bool(dlg.lbl_status.text().strip()))

            # Ввод без схемы нормализуется в https://
            dlg.feed_url_edit.setText("example.com/rss.xml")
            dlg.title_edit.setText("Example Blog")
            dlg.folder_combo.setCurrentText("Tech")
            idx_atom = dlg.kind_combo.findData("atom")
            dlg.kind_combo.setCurrentIndex(idx_atom)
            dlg._on_accept()

            self.assertEqual(dlg.result(), QDialog.DialogCode.Accepted)
            data = dlg.result_data()
            self.assertEqual(data["url"], "https://example.com/rss.xml")
            self.assertEqual(data["title"], "Example Blog")
            self.assertEqual(data["folder"], "Tech")
            self.assertEqual(data["feed_kind"], "atom")
        finally:
            dlg.close()
            dlg.deleteLater()
            _pump_events()

    def test_async_discovery_populates_list_and_form(self) -> None:
        html_page = (
            b"<html><head>"
            b'<link rel="alternate" type="application/rss+xml" title="Tech Feed" href="/feed.xml">'
            b'<link rel="alternate" type="application/atom+xml" title="Atom Feed" href="/atom.xml">'
            b"</head><body>ok</body></html>"
        )
        rss_bytes = (
            b'<?xml version="1.0" encoding="utf-8"?>'
            b"<rss version='2.0'><channel><title>Tech Feed</title>"
            b"<link>https://blog.example.org</link></channel></rss>"
        )

        def _fake_fetcher(url: str, **_kwargs):
            if url.endswith("feed.xml") or url.endswith("atom.xml"):
                return rss_bytes, url, "application/rss+xml"
            return html_page, url, "text/html"

        dlg = AddFeedDialog(fetcher=_fake_fetcher)
        try:
            dlg.url_edit.setText("blog.example.org")
            dlg.start_discovery()

            for _ in range(80):
                _pump_events(2)
                if dlg._discover_worker is None and dlg.btn_discover.isEnabled():
                    break
                import time

                time.sleep(0.02)

            self.assertGreaterEqual(dlg.discovered_list.count(), 1)
            self.assertTrue(dlg.feed_url_edit.text().startswith("https://blog.example.org/"))
            self.assertEqual(dlg.title_edit.text(), "Tech Feed")

            dlg._on_accept()
            self.assertEqual(dlg.result(), QDialog.DialogCode.Accepted)
            data = dlg.result_data()
            self.assertEqual(data["site_url"], "https://blog.example.org")
        finally:
            dlg.reject()
            dlg.close()
            dlg.deleteLater()
            _pump_events()


class TestDigestRecipeDialog(unittest.TestCase):
    def setUp(self) -> None:
        _get_app()

    def test_empty_name_validation(self) -> None:
        dlg = DigestRecipeDialog()
        try:
            dlg.name_edit.setText("   ")
            dlg._on_accept()
            self.assertNotEqual(dlg.result(), QDialog.DialogCode.Accepted)
            self.assertFalse(dlg.lbl_error.isHidden())
        finally:
            dlg.close()
            dlg.deleteLater()
            _pump_events()

    def test_schedule_visibility_and_payload_across_all_kinds(self) -> None:
        dlg = DigestRecipeDialog()
        try:
            dlg.name_edit.setText("Test Recipe")

            # daily
            dlg.schedule_kind_combo.setCurrentIndex(dlg.schedule_kind_combo.findData("daily"))
            dlg.time_edit.setTime(QTime(8, 15))
            self.assertFalse(dlg.time_edit.isHidden())
            self.assertTrue(dlg.weekday_combo.isHidden())
            self.assertTrue(dlg.interval_hours_spin.isHidden())
            self.assertTrue(dlg.threshold_spin.isHidden())
            self.assertEqual(dlg.result_payload()["schedule_config"], {"time": "08:15"})

            # weekly
            dlg.schedule_kind_combo.setCurrentIndex(dlg.schedule_kind_combo.findData("weekly"))
            dlg.weekday_combo.setCurrentIndex(dlg.weekday_combo.findData(4))
            dlg.time_edit.setTime(QTime(19, 0))
            self.assertFalse(dlg.weekday_combo.isHidden())
            self.assertFalse(dlg.time_edit.isHidden())
            self.assertEqual(dlg.result_payload()["schedule_config"], {"weekday": 4, "time": "19:00"})

            # interval_hours
            dlg.schedule_kind_combo.setCurrentIndex(dlg.schedule_kind_combo.findData("interval_hours"))
            dlg.interval_hours_spin.setValue(6)
            self.assertFalse(dlg.interval_hours_spin.isHidden())
            self.assertTrue(dlg.time_edit.isHidden())
            self.assertEqual(dlg.result_payload()["schedule_config"], {"hours": 6})

            # on_count
            dlg.schedule_kind_combo.setCurrentIndex(dlg.schedule_kind_combo.findData("on_count"))
            dlg.threshold_spin.setValue(7)
            self.assertFalse(dlg.threshold_spin.isHidden())
            self.assertEqual(dlg.result_payload()["schedule_config"], {"threshold": 7})

            # manual
            dlg.schedule_kind_combo.setCurrentIndex(dlg.schedule_kind_combo.findData("manual"))
            self.assertTrue(dlg.time_edit.isHidden())
            self.assertTrue(dlg.weekday_combo.isHidden())
            self.assertTrue(dlg.interval_hours_spin.isHidden())
            self.assertTrue(dlg.threshold_spin.isHidden())
            self.assertEqual(dlg.result_payload()["schedule_config"], {})
        finally:
            dlg.close()
            dlg.deleteLater()
            _pump_events()

    def test_edit_recipe_roundtrip(self) -> None:
        feeds = [
            WebFeed(id=10, url="https://a.example/rss", title="Feed A", folder="Science"),
            WebFeed(id=20, url="https://b.example/rss", title="Feed B", folder="Tech"),
        ]
        recipe = DigestRecipe(
            id=5,
            name="Weekend Science",
            enabled=False,
            schedule_kind="weekly",
            schedule_config_json=json.dumps({"weekday": 5, "time": "09:45"}),
            source_filter_json=json.dumps(
                {
                    "states": ["digest_queue", "inbox"],
                    "include_clipper": False,
                    "feed_ids": [10],
                    "folders": ["Science"],
                    "min_words": 400,
                    "max_age_days": 14,
                }
            ),
            max_articles=12,
            include_images=False,
            footnotes_for_links=True,
            output_format="kepub",
            delivery_channel="email",
            mark_delivered_state="archived",
        )
        dlg = DigestRecipeDialog(recipe=recipe, feeds=feeds, existing_folders=["Science", "Tech"])
        try:
            payload = dlg.result_payload()
            self.assertEqual(payload["name"], "Weekend Science")
            self.assertFalse(payload["enabled"])
            self.assertEqual(payload["schedule_kind"], "weekly")
            self.assertEqual(payload["schedule_config"], {"weekday": 5, "time": "09:45"})
            self.assertEqual(payload["source_filter"]["states"], ["digest_queue", "inbox"])
            self.assertFalse(payload["source_filter"]["include_clipper"])
            self.assertEqual(payload["source_filter"]["feed_ids"], [10])
            self.assertEqual(payload["source_filter"]["folders"], ["Science"])
            self.assertEqual(payload["source_filter"]["min_words"], 400)
            self.assertEqual(payload["source_filter"]["max_age_days"], 14)
            self.assertEqual(payload["max_articles"], 12)
            self.assertFalse(payload["include_images"])
            self.assertTrue(payload["footnotes_for_links"])
            self.assertEqual(payload["output_format"], "kepub")
            self.assertEqual(payload["delivery_channel"], "email")
            self.assertEqual(payload["mark_delivered_state"], "archived")
        finally:
            dlg.close()
            dlg.deleteLater()
            _pump_events()


class TestFeedsSettingsAndControllerIntegration(unittest.TestCase):
    def setUp(self) -> None:
        _get_app()
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self._tmp.name, "user_state.db")
        self.store = UserStateStore(self.db_path)

    def tearDown(self) -> None:
        self.store.close()
        self._tmp.cleanup()
        _pump_events()

    def _make_harness(self):
        host = QWidget()
        layout = QVBoxLayout(host)
        registry = SettingsBuildRegistry()

        saved_calls: list[tuple[str, str]] = []
        settings_map: dict[str, str] = {
            "feeds_auto_refresh_enabled": "true",
            "feeds_refresh_interval_min": "30",
            "feeds_reader_font_scale": "100",
        }

        win = SimpleNamespace()
        win.settings = settings_map
        win.app_settings = settings_map
        win._loading_settings = False
        win._saved = saved_calls

        def _on_setting_changed(key: str, value: str) -> None:
            settings_map[key] = str(value)
            saved_calls.append((key, str(value)))
            ctrl.on_feeds_setting_changed(key, value)

        win.on_setting_changed = _on_setting_changed
        win.show_toast = MagicMock()
        win.notify_user = MagicMock()
        win.enqueue_import_paths = MagicMock()

        # Методы-заглушки, к которым привязывается feeds_page
        for m in (
            "feeds_refresh_all",
            "feeds_add_subscription",
            "feeds_delete_selected_subscription",
            "feeds_open_opml_menu",
            "feeds_open_digest_manager",
            "toggle_active_left_panel",
            "feeds_on_bucket_selected",
            "feeds_on_subscription_selected",
            "refresh_feeds_stream",
            "feeds_update_item_actions",
            "feeds_toggle_focus_mode",
            "feeds_select_prev_item",
            "feeds_select_next_item",
            "feeds_adjust_reader_font_scale",
            "feeds_reset_reader_font_scale",
            "feeds_fetch_selected_article_full_text",
            "feeds_on_reader_link_clicked",
            "feeds_toggle_selected_item_queued",
            "feeds_mark_selected_item_read",
            "feeds_archive_selected_item",
            "feeds_send_selected_item_to_converter",
            "feeds_open_selected_item_in_browser",
            "feeds_build_manual_digest",
            "feeds_clear_digest_queue",
            "feeds_add_recipe",
            "feeds_edit_selected_recipe",
            "feeds_run_selected_recipe",
            "feeds_delete_selected_recipe",
            "feeds_open_selected_run_in_converter",
            "feeds_open_digests_folder",
        ):
            setattr(win, m, MagicMock())

        feeds_container = QWidget()
        feeds_refs = build_feeds_page(win, feeds_container)
        settings_feeds_refs = _build_feeds_section(win, layout, registry)

        views = SimpleNamespace(
            feeds=feeds_refs,
            settings=SimpleNamespace(
                feeds_auto_refresh_selector=settings_feeds_refs.feeds_auto_refresh_selector,
                feeds_refresh_interval_combo=settings_feeds_refs.feeds_refresh_interval_combo,
                feeds_reader_font_scale_combo=settings_feeds_refs.feeds_reader_font_scale_combo,
            ),
        )
        ctx = SimpleNamespace(
            host=win,
            parent_widget=host,
            views=views,
            settings=settings_map,
            user_state_store=self.store,
        )
        win._user_state_store = self.store
        win.views = views
        ctrl = FeedsController(ctx)
        # Привязываем реальный планировщик, но не стартуем фоновые потоки
        ctrl._feed_scheduler = FeedSchedulerManager(
            store_provider=lambda: self.store,
            output_dir_provider=lambda: os.path.join(self._tmp.name, "digests"),
            poll_interval_ms=30 * 60_000,
        )
        return host, feeds_container, feeds_refs, settings_feeds_refs, registry, ctrl, settings_map

    def test_settings_section_and_live_scheduler_reconfigure(self) -> None:
        host, feeds_container, _feeds_refs, _settings_feeds_refs, registry, ctrl, settings_map = self._make_harness()
        try:
            # Секция зарегистрирована в категории clipper
            self.assertEqual(len(registry.cards), 1)
            self.assertEqual(registry.cards[0]["category"], "clipper")
            self.assertEqual(len(registry.rows), 3)

            # Изменение масштаба шрифта ридера обновляет кнопку в панели ридера и настройку
            ctrl.on_feeds_setting_changed("feeds_reader_font_scale", "120")
            self.assertEqual(settings_map["feeds_reader_font_scale"], "120")
            self.assertEqual(_feeds_refs.btn_feeds_font_reset.text(), "120%")

            # Изменение интервала перенастраивает FeedSchedulerManager
            settings_map["feeds_refresh_interval_min"] = "60"
            ctrl.on_feeds_setting_changed("feeds_refresh_interval_min", "60")
            assert ctrl._feed_scheduler is not None
            self.assertEqual(ctrl._feed_scheduler.poll_interval_ms, 60 * 60_000)

            # Отключение автообновления останавливает планировщик
            ctrl._feed_scheduler.start()
            self.assertTrue(ctrl._feed_scheduler.is_running)
            settings_map["feeds_auto_refresh_enabled"] = "false"
            ctrl.on_feeds_setting_changed("feeds_auto_refresh_enabled", "false")
            self.assertFalse(ctrl._feed_scheduler.is_running)
        finally:
            if ctrl._feed_scheduler is not None:
                ctrl._feed_scheduler.stop()
            feeds_container.close()
            feeds_container.deleteLater()
            host.close()
            host.deleteLater()
            _pump_events()

    def test_edit_selected_recipe_persists_to_store(self) -> None:
        host, feeds_container, _feeds_refs, _settings_feeds_refs, _registry, ctrl, _settings_map = self._make_harness()
        dlg = None
        try:
            recipe = self.store.create_digest_recipe(
                name="Original Digest",
                schedule_kind="daily",
                schedule_config={"time": "07:00"},
                delivery_channel="usb_pending",
            )
            dlg = ctrl.feeds_open_digest_manager(initial_tab="recipes")
            self.assertEqual(dlg.recipes_list.count(), 1)
            dlg.recipes_list.setCurrentRow(0)
            self.assertTrue(dlg.btn_edit_recipe.isEnabled())

            updated_payload = {
                "name": "Evening Digest",
                "enabled": True,
                "schedule_kind": "weekly",
                "schedule_config": {"weekday": 6, "time": "20:00"},
                "source_filter": {"states": ["digest_queue"], "include_clipper": True},
                "max_articles": 15,
                "include_images": True,
                "footnotes_for_links": True,
                "output_format": "epub",
                "delivery_channel": "email",
                "mark_delivered_state": "archived",
            }

            class _FakeDialog:
                DialogCode = QDialog.DialogCode

                def __init__(self, *_args, **_kwargs) -> None:
                    pass

                def exec(self) -> int:
                    return int(QDialog.DialogCode.Accepted)

                def result_payload(self) -> dict:
                    return updated_payload

                def deleteLater(self) -> None:
                    pass

            with patch("ui.controllers.feeds_controller.DigestRecipeDialog", _FakeDialog):
                ctrl.feeds_edit_selected_recipe(recipe_id=dlg.selected_recipe_id())

            saved = self.store.get_digest_recipe(recipe.id)
            assert saved is not None
            self.assertEqual(saved.name, "Evening Digest")
            self.assertEqual(saved.schedule_kind, "weekly")
            self.assertEqual(saved.output_format, "epub")
            self.assertEqual(saved.delivery_channel, "email")
            self.assertEqual(saved.mark_delivered_state, "archived")
        finally:
            if dlg is not None:
                dlg.close()
                dlg.deleteLater()
            if ctrl._feed_scheduler is not None:
                ctrl._feed_scheduler.stop()
            feeds_container.close()
            feeds_container.deleteLater()
            host.close()
            host.deleteLater()
            _pump_events()

    def test_digest_manager_dialog_tabs_and_lists(self) -> None:
        host, feeds_container, _feeds_refs, _settings_feeds_refs, _registry, ctrl, _settings_map = self._make_harness()
        dlg: DigestManagerDialog | None = None
        try:
            self.store.upsert_web_feed_item(
                url="https" + "://" + "example.com/q1",
                title="Queued Article",
                domain="example.com",
                source_kind="rss",
                reading_minutes=4,
                state="digest_queue",
            )
            self.store.create_digest_recipe(name="Morning", schedule_kind="daily")
            self.store.record_digest_run(
                recipe_id=None,
                title="Issue #1",
                fb2_path=os.path.join(self._tmp.name, "issue1.fb2"),
                output_format="fb2",
                articles_count=1,
                delivery_status="created",
            )

            dlg = DigestManagerDialog(ctrl, host)
            self.assertEqual(dlg.tabs_stack.currentIndex(), 0)
            self.assertEqual(dlg.queue_list.count(), 1)
            self.assertEqual(dlg.btn_build_digest._badge_count, 1)
            self.assertTrue(dlg.btn_build_digest.isEnabled())

            dlg.select_tab("recipes")
            self.assertEqual(dlg.tabs_stack.currentIndex(), 1)
            self.assertEqual(dlg.recipes_list.count(), 1)
            self.assertIsNotNone(dlg.selected_recipe_id())

            dlg.select_tab("history")
            self.assertEqual(dlg.tabs_stack.currentIndex(), 2)
            self.assertEqual(dlg.runs_list.count(), 1)
            dlg.runs_list.setCurrentRow(0)
            self.assertTrue(dlg.selected_run_path().endswith("issue1.fb2"))
        finally:
            if dlg is not None:
                dlg.close()
                dlg.deleteLater()
            if ctrl._feed_scheduler is not None:
                ctrl._feed_scheduler.stop()
            feeds_container.close()
            feeds_container.deleteLater()
            host.close()
            host.deleteLater()
            _pump_events()


if __name__ == "__main__":
    unittest.main()
