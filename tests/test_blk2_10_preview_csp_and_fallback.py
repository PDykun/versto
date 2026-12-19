"""Регрессионные тесты CSP превью, защиты от инъекции </style> и безопасного fallback staging (BLK2-10)."""

from __future__ import annotations

import os
import sys
import tempfile
import types
import unittest
from unittest import mock

from core.css_preview import _build_preview_font_faces
from core.preview_templates import _build_preview_stylesheet, _render_preview_rich_html


class TestBlk210PreviewCspAndFallback(unittest.TestCase):
    @staticmethod
    def _sample_ctx(custom_css: str = "") -> dict:
        return {
            "font_faces": "",
            "para_stack": "Georgia, serif",
            "preview_base_font_size": "15px",
            "page_outline_css": "",
            "eink_override_css": "",
            "custom_css": custom_css,
        }

    def test_csp_has_no_font_src_file_and_keeps_data(self):
        html = _render_preview_rich_html(
            self._sample_ctx(),
            app_name="Versto",
            running_header_esc="Header",
            cover_html="<div>Cover</div>",
            right_inner="<p>Title</p>",
            body_parts=["<p>Body</p>"],
            extra_table_html="",
            footer_note="Footer",
        )
        self.assertIn("font-src data:;", html)
        self.assertNotIn("font-src file:", html)

    def test_custom_css_neutralizes_close_style_script_injection(self):
        payload = "p { color: red; } </STYLE><script>alert(1)</script><style>body{}"
        css = _build_preview_stylesheet(self._sample_ctx(custom_css=payload))
        self.assertNotIn("</style>", css.lower())
        self.assertIn(r"<\/style>", css)

    def test_preview_font_faces_embed_small_fonts_as_data_uri(self):
        with tempfile.TemporaryDirectory() as td:
            font_path = os.path.join(td, "CustomFont.ttf")
            with open(font_path, "wb") as fh:
                fh.write(b"\x00\x01\x00\x00FAKEFONT")
            ff_css, _stacks = _build_preview_font_faces(
                td, "CustomFont.ttf", "__none__", "__none__", "__none__"
            )
            self.assertIn("data:font/ttf;base64,", ff_css)
            self.assertNotIn("file://", ff_css)

    def test_webview2_staging_failure_activates_qtextedit_fallback(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication, QWidget

        from ui.native_webview import FallbackTextPreviewWidget, WindowsWebView2Widget

        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)

        class _FakeWV2(QWidget):
            def __init__(self, parent=None):
                super().__init__(parent)
                self.html_called = False

            def set_script_enabled(self, _flag):
                pass

            def set_navigation_filter(self, _fn):
                pass

            def setHtml(self, _html):
                self.html_called = True

            def navigate_to_string(self, _html):
                self.html_called = True

        fake_mod = types.SimpleNamespace(QtWebView=_FakeWV2)
        with (
            mock.patch.dict(sys.modules, {"qtwebview2": fake_mod}),
            mock.patch("ui.native_webview._stage_isolated_preview", side_effect=OSError("disk full")),
        ):
            w = WindowsWebView2Widget()
            try:
                self.assertFalse(w.using_fallback)
                w.set_preview_html("<html><body><p>Hello</p></body></html>")
                self.assertTrue(w.using_fallback)
                self.assertIsInstance(w._fallback_view, FallbackTextPreviewWidget)
                self.assertIn("Hello", w._fallback_view.toPlainText())
            finally:
                w.close()


if __name__ == "__main__":
    unittest.main()
