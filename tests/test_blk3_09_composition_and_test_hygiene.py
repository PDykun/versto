"""Тесты Task 36 (BLK3-09): AppRuntimePaths, AppContext-композиция контроллеров и гигиена тестов."""

from __future__ import annotations

import logging
import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from PyQt6.QtWidgets import QApplication

import core.logger as logger_mod
from core.i18n import LOCALE
from tests import isolated_global_state, reset_test_global_state
from ui.app_runtime import AppContext, AppRuntimePaths
from ui.controllers import (
    ConversionController,
    LanServerController,
    LibraryController,
    PresetsController,
    PreviewController,
    QueueController,
    ReaderController,
    SettingsController,
    TrayWatchController,
    UpdatesController,
)


class _FakeDialogService:
    def __init__(self, *, confirm_result: bool = True, update_result: bool = False):
        self.messages: list[tuple[str, str, str]] = []
        self.confirms: list[tuple[str, str, str]] = []
        self.update_dialogs: list[tuple[str, str, str, str]] = []
        self.confirm_result = confirm_result
        self.update_result = update_result

    def show_message(self, _parent, title: str, text: str, kind: str = "info"):
        self.messages.append((title, text, kind))

    def show_confirm(self, _parent, title: str, text: str, ok_label: str):
        self.confirms.append((title, text, ok_label))
        return self.confirm_result

    def show_update_dialog(self, _parent, title: str, msg: str, ok_label: str, cancel_label: str):
        self.update_dialogs.append((title, msg, ok_label, cancel_label))
        return self.update_result


class TestBlk309CompositionAndTestHygiene(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls._app = QApplication.instance() or QApplication([])

    def _make_runtime(self, base_dir: str) -> AppRuntimePaths:
        repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        return AppRuntimePaths(
            base_dir=base_dir,
            fbc_cmd="/usr/local/bin/fbc",
            fbc_detected_version="2.1.1",
            fbc_config_path=os.path.join(base_dir, "config.yaml"),
            css_path=os.path.join(base_dir, "ebook_styles.css"),
            bundled_css_path=os.path.join(repo_root, "ebook_styles.css"),
            fonts_dir=os.path.join(repo_root, "fonts"),
            icons_dir=os.path.join(repo_root, "icons"),
            settings_path=os.path.join(base_dir, "settings.json"),
            locales_dir=os.path.join(base_dir, "locales"),
            bundled_locales_dir=os.path.join(repo_root, "locales"),
            themes_dir=os.path.join(base_dir, "themes"),
            bundled_themes_dir=os.path.join(repo_root, "themes"),
            presets_dir=os.path.join(base_dir, "presets"),
            bundled_presets_dir=os.path.join(repo_root, "presets_defaults"),
            log_path=os.path.join(base_dir, "versto.log"),
        )

    def test_app_runtime_paths_roundtrip_and_main_window_accepts_runtime(self):
        import versto

        with tempfile.TemporaryDirectory() as td:
            rt = self._make_runtime(td)
            tup = rt.as_env_tuple()
            self.assertEqual(len(tup), 15)
            restored = AppRuntimePaths.from_env_tuple(tup, log_path=rt.log_path)
            self.assertEqual(restored, rt)

            # MainWindow принимает runtime=... и компонует контроллеры без MRO-дублей
            self.assertFalse(issubclass(versto.MainWindow, UpdatesController))
            self.assertFalse(issubclass(versto.MainWindow, LanServerController))
            self.assertFalse(issubclass(versto.MainWindow, TrayWatchController))
            self.assertFalse(issubclass(versto.MainWindow, ConversionController))
            self.assertFalse(issubclass(versto.MainWindow, PresetsController))
            self.assertFalse(issubclass(versto.MainWindow, PreviewController))
            self.assertFalse(issubclass(versto.MainWindow, ReaderController))
            self.assertFalse(issubclass(versto.MainWindow, SettingsController))
            self.assertFalse(issubclass(versto.MainWindow, QueueController))
            self.assertFalse(issubclass(versto.MainWindow, LibraryController))
            with (
                patch.object(versto.SettingsController, "load_app_settings", lambda self: None),
                patch.object(versto.UpdatesController, "_ensure_fbc_on_startup", lambda self, *a, **kw: None),
                patch.object(versto.UpdatesController, "_schedule_startup_update_check", lambda self, *a, **kw: None),
                patch.object(versto.TrayWatchController, "init_tray_and_watch", lambda self: None),
                patch.object(versto.ReaderController, "init_reader_monitor", lambda self: None),
                patch.object(versto.PreviewController, "save_visual_css", lambda self, *a, **kw: None),
            ):
                win = versto.MainWindow(runtime=rt)
                try:
                    self.assertIs(win.runtime, rt)
                    self.assertEqual(win.base_dir, td)
                    self.assertEqual(win.presets_dir, rt.presets_dir)
                    self.assertIsInstance(win.updates_controller, UpdatesController)
                    self.assertIsInstance(win.lan_server_controller, LanServerController)
                    self.assertIsInstance(win.tray_watch_controller, TrayWatchController)
                    self.assertIsInstance(win.conversion_controller, ConversionController)
                    self.assertIsInstance(win.presets_controller, PresetsController)
                    self.assertIsInstance(win.preview_controller, PreviewController)
                    self.assertIsInstance(win.reader_controller, ReaderController)
                    self.assertIsInstance(win.settings_controller, SettingsController)
                    self.assertIsInstance(win.queue_controller, QueueController)
                    self.assertIsInstance(win.library_controller, LibraryController)
                    self.assertIs(win.app_context.controllers["conversion"], win.conversion_controller)
                    self.assertIs(win.app_context.controllers["presets"], win.presets_controller)
                    self.assertIs(win.app_context.controllers["preview"], win.preview_controller)
                    self.assertIs(win.app_context.controllers["reader"], win.reader_controller)
                    self.assertIs(win.app_context.controllers["settings"], win.settings_controller)
                    self.assertIs(win.app_context.controllers["queue"], win.queue_controller)
                    self.assertIs(win.app_context.controllers["library"], win.library_controller)
                    self.assertFalse(win.is_lan_server_running())
                finally:
                    from PyQt6.QtCore import QEvent

                    win._force_quit = True
                    win.close()
                    win.deleteLater()
                    self._app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                    self._app.processEvents()

    def test_updates_controller_standalone_with_fake_app_context(self):
        saved = []
        dialogs = _FakeDialogService()
        with tempfile.TemporaryDirectory() as td:
            ctx = AppContext(
                runtime=self._make_runtime(td),
                settings_store={"onboarding_completed": "false"},
                dialog_service=dialogs,
                app_name="Versto",
                app_version="3.0.0",
                build_number=3100,
                save_settings_cb=lambda: saved.append(True),
            )
            ctrl = UpdatesController(ctx)

            self.assertTrue(ctrl._should_show_first_run_wizard())
            ctx.settings_store["onboarding_completed"] = "true"
            self.assertFalse(ctrl._should_show_first_run_wizard())

            # _on_fbc_check_finished с unverified показывает предупреждение один раз через dialog_service
            ctrl._on_fbc_check_finished(
                {"ok": True, "path": "/opt/fbc", "version": "2.1.1", "unverified": True, "reason": "offline"}
            )
            ctrl._on_fbc_check_finished(
                {"ok": True, "path": "/opt/fbc", "version": "2.1.1", "unverified": True, "reason": "offline"}
            )
            self.assertEqual(ctrl.fbc_cmd, "/opt/fbc")
            self.assertEqual(len(dialogs.messages), 1)
            self.assertEqual(dialogs.messages[0][2], "warning")

            # _on_update_check_finished (нет обновлений, manual=True) сохраняет last_update_check и показывает info
            ctrl._on_update_check_finished({"has_update": False}, manual=True)
            self.assertIn("last_update_check", ctx.settings_store)
            self.assertEqual(len(saved), 1)
            self.assertEqual(dialogs.messages[-1][2], "info")

            # _on_update_dl_finished с ошибкой SHA-256 показывает error через dialog_service
            ctrl._on_update_dl_finished({"ok": False, "hash_mismatch": True, "error": "sha mismatch"})
            self.assertEqual(dialogs.messages[-1][2], "error")

    def test_lan_server_controller_standalone_with_fake_app_context(self):
        saved = []
        dialogs = _FakeDialogService()
        with tempfile.TemporaryDirectory() as td:
            ctx = AppContext(
                runtime=self._make_runtime(td),
                settings_store={
                    "output_format": "epub3",
                    "lan_server_port": 8080,
                    "lan_server_auth_mode": "none",
                    "lan_server_lan_only": "true",
                    "lan_server_opds_enabled": "true",
                    "lan_server_autostart": "false",
                },
                dialog_service=dialogs,
                app_name="Versto",
                app_version="3.0.0",
                save_settings_cb=lambda: saved.append(True),
            )
            ctrl = LanServerController(ctx)

            self.assertFalse(ctrl.is_lan_server_running())
            self.assertEqual(ctrl.get_lan_server_urls(), ("", ""))

            ctrl.on_lan_server_setting_changed("lan_server_opds_enabled", "false")
            self.assertEqual(ctx.settings_store["lan_server_opds_enabled"], "false")
            self.assertEqual(len(saved), 1)

            # Имитируем запуск фонового LAN-сервера без реального socket.bind
            fake_srv = MagicMock()
            fake_srv.is_running = True
            fake_srv.opds_enabled = True
            fake_srv.build_base_url.side_effect = lambda ip: f"http:" f"//{ip}:8080/"
            fake_srv.build_opds_url.side_effect = lambda ip: f"http:" f"//{ip}:8080/opds"

            with (
                patch("ui.controllers.lan_server_controller.LanDeliveryServer", return_value=fake_srv),
                patch("ui.controllers.lan_server_controller.get_lan_ipv4_addresses", return_value=["192.168.1.42"]),
            ):
                ok = ctrl.start_lan_server_background(quiet=True)
                self.assertTrue(ok)
                self.assertTrue(ctrl.is_lan_server_running())
                web_url, opds_url = ctrl.get_lan_server_urls()
                self.assertIn("192.168.1.42:8080", web_url)
                self.assertTrue(opds_url.endswith("/opds"))

                ctrl.stop_lan_server()
                self.assertFalse(ctrl.is_lan_server_running())
                fake_srv.stop.assert_called_once()

    def test_tray_watch_controller_standalone_with_fake_app_context(self):
        saved = []
        dialogs = _FakeDialogService()
        with tempfile.TemporaryDirectory() as td:
            ctx = AppContext(
                runtime=self._make_runtime(td),
                settings_store={
                    "tray_enabled": "false",
                    "tray_minimize_on_close": "true",
                    "watch_notifications_enabled": "true",
                    "watch_folders": [],
                },
                dialog_service=dialogs,
                app_name="Versto",
                app_version="3.0.0",
                save_settings_cb=lambda: saved.append(True),
            )
            ctrl = TrayWatchController(ctx)

            self.assertFalse(ctrl.is_tray_active())
            self.assertFalse(ctrl.should_minimize_to_tray_on_close())

            ctrl.on_watch_notifications_changed("false")
            self.assertEqual(ctx.settings_store["watch_notifications_enabled"], "false")
            self.assertEqual(len(saved), 1)

            suffix = ctrl._format_watch_prep_suffix({"repaired_count": 2, "cleaned_count": 1})
            self.assertTrue(suffix.startswith(" • "))

            ctrl._apply_updated_watch_rules([{"folder": td, "name": "Inbox", "enabled": False}])
            self.assertEqual(len(ctx.settings_store["watch_folders"]), 1)
            self.assertEqual(ctx.settings_store["watch_folders"][0]["name"], "Inbox")

    def test_isolated_global_state_restores_locale_and_logger(self):
        orig_lang = LOCALE.lang_code
        orig_debug = logger_mod._DEBUG_LOGGING_ENABLED
        orig_qt = logger_mod._QT_EVENT_LOOP_ACTIVE
        base_log = logging.getLogger("versto")
        orig_level = base_log.level

        with isolated_global_state():
            LOCALE.lang_code = "en"
            LOCALE.strings["__blk3_09_temp__"] = "temp"
            logger_mod._DEBUG_LOGGING_ENABLED = True
            logger_mod._QT_EVENT_LOOP_ACTIVE = True
            base_log.setLevel(logging.DEBUG)

            reset_test_global_state()
            self.assertEqual(LOCALE.lang_code, "ru")
            self.assertFalse(logger_mod._DEBUG_LOGGING_ENABLED)
            self.assertFalse(logger_mod._QT_EVENT_LOOP_ACTIVE)
            self.assertEqual(base_log.level, logging.INFO)

        self.assertEqual(LOCALE.lang_code, orig_lang)
        self.assertNotIn("__blk3_09_temp__", LOCALE.strings)
        self.assertEqual(logger_mod._DEBUG_LOGGING_ENABLED, orig_debug)
        self.assertEqual(logger_mod._QT_EVENT_LOOP_ACTIVE, orig_qt)
        self.assertEqual(base_log.level, orig_level)

    def test_isolated_global_state_restores_theme_registry_and_app_context_desktop_service(self):
        from ui.app_runtime import DesktopService
        from ui.theme import THEME_REGISTRY

        orig_themes = THEME_REGISTRY.themes_dir
        orig_bundled = THEME_REGISTRY.bundled_dir
        with isolated_global_state():
            THEME_REGISTRY.themes_dir = "/tmp/fake_themes"
            THEME_REGISTRY.bundled_dir = "/tmp/fake_bundled"
        self.assertEqual(THEME_REGISTRY.themes_dir, orig_themes)
        self.assertEqual(THEME_REGISTRY.bundled_dir, orig_bundled)

        with tempfile.TemporaryDirectory() as td:
            ctx = AppContext(runtime=self._make_runtime(td))
            self.assertIsInstance(ctx.desktop_service, DesktopService)

    def test_controller_dispatch_map_and_host_or_self_without_recursion(self):
        import versto
        from ui.app_runtime import ContextAwareController, build_controller_dispatch_map

        class _CtrlA(ContextAwareController):
            def alpha(self):
                return "a"

            def _notify_message(self):
                return "skip"

        class _CtrlB(ContextAwareController):
            def beta(self):
                return "b"

            def _notify_message(self):
                return "skip"

        class _CtrlCollide(ContextAwareController):
            def alpha(self):
                return "dup"

        dispatch = build_controller_dispatch_map((("a", _CtrlA), ("b", _CtrlB)))
        self.assertEqual(dispatch["alpha"], "a")
        self.assertEqual(dispatch["beta"], "b")
        self.assertNotIn("_notify_message", dispatch)

        with self.assertRaises(ValueError):
            build_controller_dispatch_map((("a", _CtrlA), ("c", _CtrlCollide)))

        # _host_or_self возвращает host в композиции и self в standalone/legacy режиме
        with tempfile.TemporaryDirectory() as td:
            rt = self._make_runtime(td)
            standalone = _CtrlA(AppContext(runtime=rt))
            self.assertIs(standalone._host_or_self(), standalone)
            fake_host = object()
            composed = _CtrlA(AppContext(runtime=rt, host=fake_host))
            self.assertIs(composed._host_or_self(), fake_host)
            legacy = _CtrlA()
            self.assertIs(legacy._host_or_self(), legacy)

            # MainWindow не держит ручных прокси-методов в __dict__, регистрирует контроллеры в AppContext
            # и не уходит в рекурсию на несуществующих атрибутах
            for removed_proxy in (
                "open_first_run_wizard",
                "is_lan_server_running",
                "init_tray_and_watch",
                "refresh_watch_folders_table",
            ):
                self.assertNotIn(removed_proxy, versto.MainWindow.__dict__)
                self.assertIn(removed_proxy, versto.MainWindow._CONTROLLER_DISPATCH)

            with (
                patch.object(versto.SettingsController, "load_app_settings", lambda self: None),
                patch.object(versto.UpdatesController, "_ensure_fbc_on_startup", lambda self, *a, **kw: None),
                patch.object(versto.UpdatesController, "_schedule_startup_update_check", lambda self, *a, **kw: None),
                patch.object(versto.TrayWatchController, "init_tray_and_watch", lambda self: None),
                patch.object(versto.ReaderController, "init_reader_monitor", lambda self: None),
                patch.object(versto.PreviewController, "save_visual_css", lambda self, *a, **kw: None),
            ):
                win = versto.MainWindow(runtime=rt)
                try:
                    self.assertIs(win.app_context.controllers["updates"], win.updates_controller)
                    self.assertIs(win.app_context.controllers["lan_server"], win.lan_server_controller)
                    self.assertIs(win.app_context.controllers["tray_watch"], win.tray_watch_controller)
                    self.assertFalse(win.is_lan_server_running())
                    with self.assertRaises(AttributeError):
                        _ = win.nonexistent_attr_stage0_xyz
                    with self.assertRaises(AttributeError):
                        _ = win.updates_controller.nonexistent_attr_stage0_xyz
                finally:
                    from PyQt6.QtCore import QEvent

                    win._force_quit = True
                    win.close()
                    win.deleteLater()
                    self._app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                    self._app.processEvents()

    def test_conversion_and_presets_controllers_standalone_with_fake_app_context(self):
        from core.presets import save_preset

        with tempfile.TemporaryDirectory() as td:
            rt = self._make_runtime(td)
            os.makedirs(rt.presets_dir, exist_ok=True)
            save_preset(rt.presets_dir, "Kindle Fast", {"output_format": "kfx", "device_profile": "kindle"}, "body {}")

            class _FakeHost:
                def __init__(self):
                    self.app_settings = {
                        "output_format": "azw3",
                        "azw3_compression": "high",
                        "save_mode": "source",
                        "custom_output_dir": "",
                        "no_cover": "false",
                        "skip_existing": "true",
                    }
                    self.files_data = {}
                    self._convert_worker = None
                    self._convert_progress_dlg = None
                    self._device_sync_worker = None
                    self.page_settings = None

                def is_email_auto_send_ready(self):
                    return False

                def _get_title_style_params(self):
                    return {}

            host = _FakeHost()
            ctx = AppContext(runtime=rt, settings_store=host.app_settings, host=host)

            conv = ConversionController(ctx)
            params = conv._prepare_conversion_params(debug=False, device_sync_params=None)
            self.assertEqual(params["selected_format"], "azw3")
            self.assertEqual(params["compression"], "high")
            self.assertTrue(params["skip_existing"])
            sentinel_worker = object()
            conv._convert_worker = sentinel_worker
            self.assertIs(host._convert_worker, sentinel_worker)
            conv._convert_worker = None
            with patch("ui.controllers.conversion_controller.show_themed_message") as mock_msg:
                self.assertIsNone(conv._run_conversion([]))
                mock_msg.assert_called_once()
                self.assertIsNone(mock_msg.call_args[0][0])

            presets = PresetsController(ctx)
            listed = presets._list_presets_with_profiles()
            self.assertEqual(len(listed), 1)
            self.assertEqual(listed[0]["name"], "Kindle Fast")
            self.assertEqual(listed[0]["device_profile"], "kindle")
            sentinel_page = object()
            presets.page_settings = sentinel_page
            self.assertIs(host.page_settings, sentinel_page)

            reader = ReaderController(ctx)
            self.assertTrue(reader.is_reader_highlight_enabled())
            reader.init_reader_monitor(start_watcher=False)
            self.assertEqual(host._connected_readers, [])
            self.assertIsNotNone(host._reader_monitor)
            reader.stop_reader_monitor()

            settings_ctrl = SettingsController(ctx)
            self.assertFalse(settings_ctrl.is_debug_logging_enabled())
            settings_ctrl._settings_active_category = "ai"
            self.assertEqual(host._settings_active_category, "ai")
            self.assertFalse(settings_ctrl.is_email_auto_send_ready())

            queue_ctrl = QueueController(ctx)
            queue_ctrl._table_status_filter = "warnings"
            self.assertEqual(host._table_status_filter, "warnings")
            queue_ctrl._updating_table_items = True
            self.assertTrue(host._updating_table_items)
            runner = queue_ctrl._get_queue_task_runner()
            self.assertIs(runner._host, host)

            lib_ctrl = LibraryController(ctx)
            self.assertFalse(lib_ctrl.is_library_enabled())
            lib_ctrl._active_library_source_id = "inpx_default"
            self.assertEqual(host._active_library_source_id, "inpx_default")
            self.assertIs(lib_ctrl._get_inpx_controller()._host, host)
            self.assertIs(lib_ctrl._get_backup_controller()._host, host)
            self.assertIs(lib_ctrl._get_online_controller()._host, host)


if __name__ == "__main__":
    unittest.main()
