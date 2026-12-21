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

    def test_fallback_widget_syncs_surface_colors_and_disables_hscroll(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtCore import Qt
        from PyQt6.QtWidgets import QApplication, QFrame

        from ui.native_webview import FallbackTextPreviewWidget

        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)

        w = FallbackTextPreviewWidget()
        try:
            self.assertEqual(w.frameShape(), QFrame.Shape.NoFrame)
            self.assertEqual(w.horizontalScrollBarPolicy(), Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            w.set_preview_html(
                "<html><head><style>body { background-color: #1B1E24; color: #E2E4E9; }</style></head>"
                "<body><p>Dark preview</p></body></html>"
            )
            self.assertIn("#1B1E24", w.styleSheet())
            self.assertIn("#E2E4E9", w.styleSheet())
            w.set_preview_html(
                "<html><head><style>body { background-color: #ECEAE2; color: #242422; }</style></head>"
                "<body><p>E-Ink preview</p></body></html>"
            )
            self.assertIn("#ECEAE2", w.styleSheet())
            self.assertIn("#242422", w.styleSheet())
        finally:
            w.close()

    def test_fallback_html_single_page_eink_cover_dropcap_and_placeholder(self):
        from core.css_preview import build_full_preview_html
        from core.css_styles import get_default_css_ui_state

        st = get_default_css_ui_state()
        book_preview = {
            "author": "Александр Бушков",
            "title": "Рыцарь из ниоткуда",
            "series": "Сварог #1",
            "cover_data_uri": "data:image/png;base64,iVBORw0KGgo=",
            "annotation": ["Краткая аннотация книги."],
            "chapter_title": "Пролог — Над самой клеткой льва",
            "blocks": [
                ("p", "Восьмого сентября одна тысяча девятьсот девяносто первого года..."),
                ("p", "Второй абзац текста для проверки вёрстки."),
            ],
        }
        html = build_full_preview_html(
            st,
            font_families={"para": "Georgia", "title": "Georgia", "author": "Georgia", "drop": "Georgia"},
            svg_mode="SVG",
            fonts_dir="",
            app_name="Versto",
            app_version="3.0.1",
            p_al_lbl="По ширине",
            img_al_lbl="По центру",
            use_web_engine=False,
            book_preview=book_preview,
            dropcaps_enable=True,
            single_page_mode=True,
            display_mode="eink",
            viewport_width=320,
            viewport_height=500,
        )
        # Одноколоночная вёрстка без 2-колоночных таблиц 46%/54% и 50%/50%
        self.assertNotIn('width="46%"', html)
        self.assertNotIn('width="54%"', html)
        self.assertNotIn('width="50%"', html)
        # Обложка имеет явную ширину для QTextBrowser (320 - 48 = 272 -> clamp 260)
        self.assertIn('<img width="260" class="book-cover-img"', html)
        # E-Ink монохром: нет сырых red/green/blue цветов из DEFAULT_CSS_UI_STATE
        self.assertNotIn("color: red;", html)
        self.assertNotIn("color: green;", html)
        self.assertNotIn("color: blue;", html)
        self.assertIn("background-color: #ECEAE2;", html)
        # Буквица в fallback без float: left / line-height: 0.82
        self.assertNotIn("float: left;", html)
        self.assertNotIn("line-height: 0.82;", html)
        self.assertIn("font-size: 200%;", html)
        # Якоря разделов сохранены для scrollToAnchor
        self.assertIn('id="sec-cover"', html)
        self.assertIn('id="sec-title"', html)
        self.assertIn('id="sec-chapter"', html)

    def test_fallback_html_dark_mode_and_placeholder_without_fleuron(self):
        from core.css_preview import build_full_preview_html
        from core.css_styles import get_default_css_ui_state

        st = get_default_css_ui_state()
        html = build_full_preview_html(
            st,
            font_families={},
            svg_mode="SVG",
            fonts_dir="",
            app_name="Versto",
            app_version="3.0.1",
            p_al_lbl="По ширине",
            img_al_lbl="По центру",
            use_web_engine=False,
            book_preview=None,
            single_page_mode=True,
            display_mode="dark",
            viewport_width=300,
        )
        self.assertIn("background-color: #1B1E24;", html)
        self.assertIn("color: #E2E4E9;", html)
        self.assertNotIn("&#10086;", html)
        self.assertIn("* * *", html)
        self.assertNotIn("float: left;", html)

    def test_win_webview2_com_dll_discovery_arm64_and_x64(self):
        from ui.win_webview2_com import _detect_webview2_arch, find_embedded_webview2_dll

        self.assertEqual(_detect_webview2_arch(machine="ARM64"), "arm64")
        self.assertEqual(_detect_webview2_arch(machine="AMD64", ptr_bits=64), "x64")
        self.assertEqual(_detect_webview2_arch(machine="x86"), "x86")

        with tempfile.TemporaryDirectory() as td:
            app_root = os.path.join(td, "Microsoft", "EdgeWebView", "Application")
            for ver in ("129.0.2792.52", "131.0.2903.86"):
                for arch in ("arm64", "x64"):
                    dll_dir = os.path.join(app_root, ver, "EBWebView", arch)
                    os.makedirs(dll_dir, exist_ok=True)
                    with open(os.path.join(dll_dir, "EmbeddedBrowserWebView.dll"), "wb") as fh:
                        fh.write(b"MZ")

            arm_dll = find_embedded_webview2_dll(arch="arm64", search_roots=[app_root])
            x64_dll = find_embedded_webview2_dll(arch="x64", search_roots=[app_root])
            self.assertIsNotNone(arm_dll)
            self.assertIsNotNone(x64_dll)
            self.assertIn("131.0.2903.86", arm_dll)
            self.assertIn("arm64", arm_dll)
            self.assertIn("131.0.2903.86", x64_dll)
            self.assertIn("x64", x64_dll)

    def test_win_webview2_com_navigation_guard_and_factory_fallback(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from pathlib import Path

        from PyQt6.QtWidgets import QApplication, QWidget

        from ui.native_webview import create_preview_widget
        from ui.win_webview2_com import WindowsNativeWebView2Widget

        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)

        with tempfile.TemporaryDirectory() as td:
            preview_file = os.path.join(td, "index.html")
            with open(preview_file, "w", encoding="utf-8") as fh:
                fh.write("<html></html>")

            emitted: list[str] = []
            dummy = types.SimpleNamespace(
                _preview_temp_dir=td,
                inspect_element_clicked=types.SimpleNamespace(emit=emitted.append),
            )
            allowed_uri = Path(preview_file).resolve().as_uri()
            self.assertTrue(WindowsNativeWebView2Widget._evaluate_navigation_url(dummy, allowed_uri))
            self.assertTrue(WindowsNativeWebView2Widget._evaluate_navigation_url(dummy, "about:blank"))
            self.assertFalse(WindowsNativeWebView2Widget._evaluate_navigation_url(dummy, "https://example.com"))
            self.assertFalse(
                WindowsNativeWebView2Widget._evaluate_navigation_url(dummy, "versto-inspect://headings")
            )
            app.processEvents()
            self.assertEqual(emitted, ["headings"])

        class _FakeNativeWV2(QWidget):
            def __init__(self, parent=None):
                super().__init__(parent)
                self.using_fallback = False

            def set_preview_html(self, _html):
                pass

            def cleanup(self):
                pass

        with (
            mock.patch("ui.native_webview.sys.platform", "win32"),
            mock.patch("ui.native_webview.WindowsWebView2Widget", side_effect=ImportError("no qtwebview2")),
            mock.patch("ui.win_webview2_com.WindowsNativeWebView2Widget", _FakeNativeWV2),
        ):
            widget, engine = create_preview_widget()
            try:
                self.assertEqual(engine, "webview2")
                self.assertIsInstance(widget, _FakeNativeWV2)
            finally:
                widget.close()

    def test_win_webview2_com_rejects_offscreen_platform_and_refcounts_callbacks(self):
        import ctypes

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication

        from ui.win_webview2_com import (
            _LIVE_COM_CALLBACKS,
            WindowsNativeWebView2Widget,
            _ComCallbackObject,
        )

        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)

        with mock.patch("ui.win_webview2_com.sys.platform", "win32"):
            with self.assertRaises(RuntimeError) as ctx:
                WindowsNativeWebView2Widget()
            self.assertIn("windows", str(ctx.exception).lower())

        cb = _ComCallbackObject((ctypes.c_long, ctypes.c_void_p), lambda _a, _b: 0)
        self.assertIn(cb, _LIVE_COM_CALLBACKS)
        # Имитируем AddRef со стороны COM до того, как Python-владелец отпустит колбэк
        self.assertEqual(cb._cb_addref(cb.ptr), 2)
        cb.release_owner()
        self.assertIn(cb, _LIVE_COM_CALLBACKS)
        # Повторный release_owner идемпотентен
        cb.release_owner()
        self.assertIn(cb, _LIVE_COM_CALLBACKS)
        # Финальный COM Release() освобождает якорь
        self.assertEqual(cb._cb_release(cb.ptr), 0)
        self.assertNotIn(cb, _LIVE_COM_CALLBACKS)


if __name__ == "__main__":
    unittest.main()
