"""Регрессионные тесты BLK1-04: идемпотентный teardown WKWebView и WebView2."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

_APP = QApplication.instance() or QApplication([])


class TestBlk104WebViewTeardown(unittest.TestCase):
    def test_macos_litres_detach_cleans_up_even_when_never_attached(self) -> None:
        from ui.dialogs.litres_login_dialog import _MacOSLitresBrowserWidget

        widget = _MacOSLitresBrowserWidget.__new__(_MacOSLitresBrowserWidget)
        widget._attached = False
        ucc = MagicMock()
        cfg = MagicMock()
        cfg.userContentController.return_value = ucc
        wk = MagicMock()
        wk.configuration.return_value = cfg
        widget._wk_view = wk
        widget._nav_delegate = MagicMock()
        widget._data_store = MagicMock()

        widget.detach_native_view()

        wk.stopLoading.assert_called_once()
        wk.setNavigationDelegate_.assert_called_once_with(None)
        ucc.removeAllUserScripts.assert_called_once()
        wk.removeFromSuperview.assert_called_once()
        self.assertFalse(widget._attached)
        self.assertIsNone(widget._wk_view)
        self.assertIsNone(widget._nav_delegate)
        self.assertIsNone(widget._data_store)

        # Повторный вызов идемпотентен
        widget.detach_native_view()
        wk.stopLoading.assert_called_once()

        # Асинхронные геттеры после detach возвращают пустые значения без падений
        got_cookies = []
        widget.fetch_litres_cookies(got_cookies.append)
        self.assertEqual(got_cookies, [{}])
        got_api = []
        widget.fetch_captured_api(got_api.append)
        self.assertEqual(got_api, [[]])

    def test_windows_webview2_detach_disconnects_signals_and_releases_widget(self) -> None:
        from ui.native_webview import WindowsWebView2Widget

        widget = WindowsWebView2Widget.__new__(WindowsWebView2Widget)
        wv = MagicMock()
        sig = MagicMock()
        wv.navigationStarting = sig
        wv.navigation_starting = None
        widget._wv = wv
        widget._nav_guard_installed = True
        widget._layout = MagicMock()
        preview_dir = tempfile.mkdtemp(prefix="blk1_04_prev_")
        profile_dir = tempfile.mkdtemp(prefix="blk1_04_prof_")
        widget._preview_temp_dir = preview_dir
        widget._webview_profile_dir = profile_dir
        widget._render_path = str(Path(preview_dir) / "preview.html")

        widget._detach_native_view()

        sig.disconnect.assert_called_once_with(widget._handle_navigation_event)
        wv.hide.assert_called_once()
        wv.close.assert_called_once()
        wv.setParent.assert_called_once_with(None)
        wv.deleteLater.assert_called_once()
        self.assertIsNone(widget._wv)
        self.assertFalse(widget._nav_guard_installed)
        self.assertIsNone(widget._preview_temp_dir)
        self.assertIsNone(widget._webview_profile_dir)
        self.assertFalse(Path(preview_dir).exists())
        self.assertFalse(Path(profile_dir).exists())

        # Повторный вызов идемпотентен
        widget._detach_native_view()
        wv.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
