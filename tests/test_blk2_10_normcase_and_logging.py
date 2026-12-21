"""Регрессионные тесты для задачи BLK2-10: os.path.normcase и логирование в USB/XML-обработчиках."""

import os
import unittest
from unittest.mock import patch

from PyQt6.QtCore import QUrl

from core.fb2 import xml_io
from core.fb2cng_yaml_config import _normalize_stylesheet_path
from core.reader_monitor import _MacOsUsbWatcher
from ui.native_webview import _is_preview_url_allowed


def _win_normcase(path: str) -> str:
    return path.replace("/", "\\").lower()


class TestBlk210NormcaseAndLogging(unittest.TestCase):
    def test_is_preview_url_allowed_case_insensitive_via_normcase(self):
        root_native = os.path.abspath(os.path.join(os.sep, "temp", "preview"))
        other_native = os.path.abspath(os.path.join(os.sep, "temp", "other"))
        target_native = os.path.join(
            os.path.abspath(os.path.join(os.sep, "Temp", "Preview")),
            "index.html",
        )
        fake_url = QUrl.fromLocalFile(target_native)
        with (
            patch("ui.native_webview.os.path.realpath", side_effect=lambda p: os.path.normpath(p)),
            patch("ui.native_webview.os.path.normcase", side_effect=lambda p: p.lower()),
        ):
            self.assertTrue(_is_preview_url_allowed(fake_url, root_native))
            self.assertFalse(_is_preview_url_allowed(fake_url, other_native))

    def test_normalize_stylesheet_path_case_insensitive_via_normcase(self):
        with (
            patch("core.fb2cng_yaml_config.os.path.abspath", side_effect=lambda p: p),
            patch("core.fb2cng_yaml_config.os.path.dirname", side_effect=lambda p: p.rsplit("\\", 1)[0]),
            patch("core.fb2cng_yaml_config.os.path.basename", side_effect=lambda p: p.rsplit("\\", 1)[-1]),
            patch("core.fb2cng_yaml_config.os.path.normcase", side_effect=_win_normcase),
        ):
            res = _normalize_stylesheet_path(r"c:\Temp\a\config.yaml", r"C:\Temp\a\ebook_styles.css")
        self.assertEqual(res, "ebook_styles.css")

    def test_macos_usb_watcher_logs_callback_exception(self):
        def _boom():
            raise RuntimeError("usb callback failed")

        watcher = _MacOsUsbWatcher(_boom)
        with self.assertLogs("versto.reader_monitor", level="WARNING") as cm:
            watcher._dispatch_usb_change()
        joined = "\n".join(cm.output)
        self.assertIn("Ошибка в обработчике USB-события", joined)
        self.assertIn("usb callback failed", joined)

    def test_has_disallowed_xml_declarations_logs_debug_on_fallback_error(self):
        with (
            patch.object(xml_io, "_decode_fb2_text", side_effect=RuntimeError("decode boom")),
            self.assertLogs("versto.fb2_processor", level="DEBUG") as cm,
        ):
            self.assertFalse(xml_io._has_disallowed_xml_declarations(b"<broken"))
        joined = "\n".join(cm.output)
        self.assertIn("decode boom", joined)


if __name__ == "__main__":
    unittest.main()
