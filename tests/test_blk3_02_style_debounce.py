import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from ui.controllers.presets_controller import PresetsController
from ui.controllers.preview_controller import PreviewController


class _FakeStyleHost(PreviewController, PresetsController):
    def __init__(self):
        self._loading_css = False
        self._closing = False
        self.app_settings = {}
        self.css_saves = 0
        self.settings_saves = 0
        self.fbc_updates = 0
        self.preview_refreshes = 0

    def _get_css_ui_state(self):
        return {"h1_cl": "#000000"}

    def generate_css_content(self):
        return "body {}"

    def save_visual_css(self, show_alert=False):
        self._dirty_css = False
        self.css_saves += 1
        self.save_app_settings()
        return True

    def save_app_settings(self):
        self.settings_saves += 1

    def update_fbc_config_file(self):
        self.fbc_updates += 1

    def refresh_preview(self, force=False):
        self.preview_refreshes += 1


class TestStyleCommitDebounce(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication([])

    def test_rapid_style_changes_coalesce_to_single_disk_write(self):
        host = _FakeStyleHost()
        for _ in range(10):
            host.on_style_param_changed()
        self.assertEqual(host.css_saves, 0)
        self.assertEqual(host.settings_saves, 0)
        self.assertEqual(host.preview_refreshes, 0)
        self.assertTrue(host._style_commit_timer.isActive())
        self.assertTrue(host._preview_refresh_timer.isActive())

        host._flush_pending_style_saves()
        self.assertEqual(host.css_saves, 1)
        self.assertEqual(host.settings_saves, 1)
        self.assertFalse(host._style_commit_timer.isActive())
        host._preview_refresh_timer.stop()

    def test_rapid_vignette_changes_coalesce_and_debounce_preview(self):
        host = _FakeStyleHost()
        for idx in range(5):
            host._commit_vignettes_settings(True, "classic", {"book_title_top": f"v{idx}.svg"})
        self.assertEqual(host.settings_saves, 0)
        self.assertEqual(host.fbc_updates, 0)
        self.assertEqual(host.preview_refreshes, 0)
        self.assertTrue(host._style_commit_timer.isActive())
        self.assertTrue(host._preview_refresh_timer.isActive())

        host._flush_pending_style_saves()
        self.assertEqual(host.settings_saves, 1)
        self.assertEqual(host.fbc_updates, 1)
        self.assertEqual(host.app_settings["vignettes_slots"]["book_title_top"], "v4.svg")
        host._preview_refresh_timer.stop()

    def test_combined_css_and_vignettes_flush_saves_settings_once(self):
        host = _FakeStyleHost()
        host.on_style_param_changed()
        host._commit_vignettes_settings(True, "classic", {"book_title_top": "a.svg"})
        self.assertEqual(host.css_saves, 0)
        self.assertEqual(host.settings_saves, 0)
        self.assertEqual(host.fbc_updates, 0)

        host._flush_pending_style_saves()
        self.assertEqual(host.css_saves, 1)
        self.assertEqual(host.settings_saves, 1)
        self.assertEqual(host.fbc_updates, 1)
        host._preview_refresh_timer.stop()

    def test_preset_export_flushes_pending_style_saves(self):
        host = _FakeStyleHost()
        host.on_style_param_changed()
        host._commit_vignettes_settings(True, "classic", {})
        self.assertEqual(host.css_saves, 0)

        settings, css = host._current_preset_css_and_settings()
        self.assertEqual(host.css_saves, 1)
        self.assertEqual(host.fbc_updates, 1)
        self.assertEqual(css, "body {}")
        self.assertEqual(settings["vignettes_pack"], "classic")
        host._preview_refresh_timer.stop()


if __name__ == "__main__":
    unittest.main()
