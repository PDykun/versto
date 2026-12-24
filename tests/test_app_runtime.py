"""Прямые unit-тесты среды запуска, AppContext и frozen-ветки (ui/app_runtime.py)."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from PyQt6.QtCore import QEvent
from PyQt6.QtWidgets import QApplication, QWidget

from ui.app_runtime import (
    AppContext,
    AppRuntimePaths,
    ContextAwareController,
    FbcApplication,
    _read_startup_debug_flag,
    get_user_guide_url,
    setup_app_environment,
)


class _DummyController(ContextAwareController):
    _HOST_SYNC_ATTRS = frozenset({"synced_flag"})

    def local_action(self, val):
        return f"self:{val}"


class TestAppRuntime(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication([])

    def test_app_runtime_paths_tuple_roundtrip(self):
        orig = AppRuntimePaths(
            base_dir="/b",
            fbc_cmd="/fbc",
            fbc_detected_version="2.1.1",
            fbc_config_path="/b/config.yaml",
            css_path="/b/ebook_styles.css",
            bundled_css_path="/bnd/ebook_styles.css",
            fonts_dir="/b/fonts",
            icons_dir="/b/icons",
            settings_path="/b/settings.json",
            locales_dir="/b/locales",
            bundled_locales_dir="/bnd/locales",
            themes_dir="/b/themes",
            bundled_themes_dir="/bnd/themes",
            presets_dir="/b/presets",
            bundled_presets_dir="/bnd/presets",
            log_path="/b/versto.log",
            migration_report={"ok": True},
        )
        tup = orig.as_env_tuple()
        self.assertEqual(len(tup), 15)
        restored = AppRuntimePaths.from_env_tuple(tup, log_path="/b/versto.log", migration_report={"ok": True})
        self.assertEqual(restored, orig)

    def test_app_context_and_context_aware_controller(self):
        runtime = AppRuntimePaths(base_dir="/runtime/base", settings_path="/runtime/settings.json")
        saved = []
        host = QWidget()
        host.app_settings = {"lang": "ru"}
        host.base_dir = "/host/override"
        host.local_action = lambda v: f"host:{v}"
        host.extra_prop = 42

        ctx = AppContext(
            runtime=runtime,
            settings_store={"lang": "en"},
            host=host,
            app_name="Versto",
            app_version="3.0.0",
            build_number=472,
            save_settings_cb=lambda: saved.append("cb"),
        )
        self.assertIs(ctx.parent_widget, host)
        ctx.save_settings()
        self.assertEqual(saved, ["cb"])

        ctrl = _DummyController(ctx=ctx)
        self.assertIs(ctrl._qt_parent(), host)
        self.assertEqual(ctrl.app_settings, {"lang": "ru"})
        self.assertEqual(ctrl.base_dir, "/host/override")
        self.assertEqual(ctrl.settings_path, "/runtime/settings.json")
        self.assertEqual(ctrl.app_name, "Versto")
        self.assertEqual(ctrl.extra_prop, 42)
        self.assertEqual(ctrl._call_host_or_self("local_action", "x"), "host:x")

        ctrl.synced_flag = True
        self.assertTrue(host.synced_flag)

        with self.assertRaises(AttributeError):
            _ = ctrl.nonexistent_attr

        # Fallback save_settings via host when save_settings_cb is None
        host_mock = SimpleNamespace(save_app_settings=MagicMock())
        ctx2 = AppContext(runtime=runtime, host=host_mock)
        self.assertIsNone(ctx2.parent_widget)
        ctx2.save_settings()
        host_mock.save_app_settings.assert_called_once()
        host.deleteLater()

    def test_setup_app_environment_source_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            with (
                patch("ui.app_runtime.resolve_local_fbc", return_value={"path": "/bin/fbc", "version": "2.1.1"}),
                patch("ui.app_runtime.migrate_fbc_config_211") as mock_mig211,
                patch("ui.app_runtime.run_startup_migrations", return_value="rep") as mock_run_mig,
                patch("ui.app_runtime.sync_bundled_cleaner_rules") as mock_sync_clean,
            ):
                env_paths, report = setup_app_environment(root_dir=tmp, build_number=472)

            self.assertEqual(report, "rep")
            self.assertEqual(env_paths[0], tmp)
            self.assertEqual(env_paths[1], "/bin/fbc")
            self.assertEqual(env_paths[2], "2.1.1")
            self.assertTrue(os.path.isdir(os.path.join(tmp, "presets")))
            mock_sync_clean.assert_called_once()
            mock_mig211.assert_called_once()
            mock_run_mig.assert_called_once()

    def test_setup_app_environment_frozen_mode_copies_assets_and_cleans_legacy_qss(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundle_dir = Path(tmp) / "bundle"
            user_dir = Path(tmp) / "user_data"
            bundle_dir.mkdir()
            (bundle_dir / "config.yaml").write_text("version: 1\n", encoding="utf-8")
            (bundle_dir / "ebook_styles.css").write_text("p {}\n", encoding="utf-8")
            (bundle_dir / "themes").mkdir()
            (bundle_dir / "themes" / "base.qss").write_text("QWidget {}", encoding="utf-8")
            (bundle_dir / "locales").mkdir()
            (bundle_dir / "locales" / "ru.json").write_text("{}", encoding="utf-8")

            # Pre-seed legacy qss in user_data/themes to confirm cleanup
            (user_dir / "themes").mkdir(parents=True)
            legacy_qss = user_dir / "themes" / "modern_dark.qss"
            legacy_qss.write_text("old", encoding="utf-8")

            with (
                patch.object(sys, "frozen", True, create=True),
                patch.object(sys, "_MEIPASS", str(bundle_dir), create=True),
                patch("ui.app_runtime.resolve_runtime_dirs", return_value=(str(user_dir), str(bundle_dir))),
                patch("ui.app_runtime.migrate_from_legacy_fbc_gui") as mock_rebrand,
                patch("ui.app_runtime.resolve_local_fbc", return_value=None),
                patch("ui.app_runtime.migrate_fbc_config_211"),
                patch("ui.app_runtime.run_startup_migrations", return_value=None),
                patch("ui.app_runtime.sync_bundled_cleaner_rules"),
            ):
                env_paths, _report = setup_app_environment(build_number=472)

            mock_rebrand.assert_called_once_with(str(user_dir))
            self.assertEqual(env_paths[0], str(user_dir))
            self.assertEqual(env_paths[1], "")
            self.assertTrue((user_dir / "config.yaml").is_file())
            self.assertTrue((user_dir / "ebook_styles.css").is_file())
            self.assertTrue((user_dir / "locales" / "ru.json").is_file())
            self.assertTrue((user_dir / "themes" / "base.qss").is_file())
            self.assertFalse(legacy_qss.exists())

    def test_setup_app_environment_frozen_mode_copies_modular_qss_and_removes_stale_base_qss(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundle_dir = Path(tmp) / "bundle"
            user_dir = Path(tmp) / "user_data"
            bundle_qss_dir = bundle_dir / "themes" / "qss"
            bundle_qss_dir.mkdir(parents=True)
            (bundle_qss_dir / "shell.qss").write_text("QWidget { color: {{text_primary}}; }\n", encoding="utf-8")
            (bundle_qss_dir / "dialogs.qss").write_text("QDialog { color: {{text_primary}}; }\n", encoding="utf-8")
            (bundle_dir / "themes" / "modern_dark.json").write_text('{"text_primary": "#fff"}', encoding="utf-8")

            # Pre-seed stale base.qss and legacy modern_dark.qss from an older Versto version
            (user_dir / "themes").mkdir(parents=True)
            stale_base = user_dir / "themes" / "base.qss"
            stale_base.write_text("old monolith", encoding="utf-8")
            legacy_qss = user_dir / "themes" / "modern_dark.qss"
            legacy_qss.write_text("old legacy", encoding="utf-8")

            with (
                patch.object(sys, "frozen", True, create=True),
                patch.object(sys, "_MEIPASS", str(bundle_dir), create=True),
                patch("ui.app_runtime.resolve_runtime_dirs", return_value=(str(user_dir), str(bundle_dir))),
                patch("ui.app_runtime.migrate_from_legacy_fbc_gui"),
                patch("ui.app_runtime.resolve_local_fbc", return_value=None),
                patch("ui.app_runtime.migrate_fbc_config_211"),
                patch("ui.app_runtime.run_startup_migrations", return_value=None),
                patch("ui.app_runtime.sync_bundled_cleaner_rules"),
            ):
                setup_app_environment(build_number=538)

            self.assertTrue((user_dir / "themes" / "qss" / "shell.qss").is_file())
            self.assertTrue((user_dir / "themes" / "qss" / "dialogs.qss").is_file())
            self.assertTrue((user_dir / "themes" / "modern_dark.json").is_file())
            self.assertFalse(stale_base.exists())
            self.assertFalse(legacy_qss.exists())

    def test_read_startup_debug_flag_and_user_guide_url(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "settings.json"
            self.assertFalse(_read_startup_debug_flag(str(p)))
            p.write_text(json.dumps({"debug_logging": "true"}), encoding="utf-8-sig")
            self.assertTrue(_read_startup_debug_flag(str(p)))
            p.write_text(json.dumps({"debug_logging": "false"}), encoding="utf-8")
            self.assertFalse(_read_startup_debug_flag(str(p)))
            p.write_text("{bad json", encoding="utf-8")
            self.assertFalse(_read_startup_debug_flag(str(p)))

        self.assertTrue(get_user_guide_url("ru").endswith("/docs/USER_GUIDE_RU.md"))
        self.assertTrue(get_user_guide_url("en").endswith("/docs/USER_GUIDE_EN.md"))
        self.assertTrue(get_user_guide_url(None).endswith("/docs/USER_GUIDE_EN.md"))

    def test_fbc_application_file_open_event_flushes_pending_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            sample = Path(tmp) / "book.fb2"
            sample.write_text("<FictionBook/>", encoding="utf-8")

            # Use a lightweight fake instance bound to FbcApplication methods to avoid constructing 2nd QApplication
            emitted = []
            fake_app = SimpleNamespace(
                _pending_open_files=[],
                _flush_timer=MagicMock(),
                files_opened=SimpleNamespace(emit=lambda batch: emitted.append(batch)),
            )
            fake_ev = MagicMock()
            fake_ev.type.return_value = QEvent.Type.FileOpen
            fake_ev.file.return_value = str(sample)

            handled = FbcApplication.event(fake_app, fake_ev)
            self.assertTrue(handled)
            fake_ev.accept.assert_called_once()
            fake_app._flush_timer.start.assert_called_once_with(120)
            self.assertEqual(fake_app._pending_open_files, [str(sample)])

            FbcApplication._flush_pending_files(fake_app)
            self.assertEqual(emitted, [[str(sample)]])
            self.assertEqual(fake_app._pending_open_files, [])


if __name__ == "__main__":
    unittest.main()
