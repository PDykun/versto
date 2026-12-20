"""Unit- и UI-тесты студии стилей и E-Ink предпросмотра (Vellum-компоновка)."""

from __future__ import annotations

import os
import tempfile
import unittest
from unittest.mock import patch

from PyQt6.QtCore import QUrl
from PyQt6.QtWidgets import QApplication

from core.css_preview import build_full_preview_html
from core.css_styles import (
    DEFAULT_CSS_UI_STATE,
    generate_css_content,
    parse_css_file_to_state,
)
from core.style_presets import (
    BUILTIN_STYLE_PRESETS,
    CHAPTER_STYLE_PRESETS,
    DROPCAP_STYLE_PRESETS,
    PREVIEW_DEVICE_FRAMES,
    VIGNETTE_CARD_PRESETS,
    detect_active_chapter_style,
    detect_active_dropcap_style,
    get_preview_device_frame,
    make_user_style_preset_id,
    normalize_user_style_presets,
    validate_custom_css_syntax,
)
from ui.native_webview import FallbackTextPreviewWidget, _extract_inspect_section


class TestStylePresetsAndCssCore(unittest.TestCase):
    """Чистые unit-тесты модуля core/style_presets.py и новых параметров CSS/превью."""

    def test_builtin_lightweight_presets_do_not_contain_delivery_or_device_keys(self):
        self.assertEqual(len(BUILTIN_STYLE_PRESETS), 5)
        forbidden = {"device_profile", "output_format", "dest_dir", "smtp_host", "reader_copy_enabled"}
        for preset in BUILTIN_STYLE_PRESETS:
            self.assertTrue(preset["id"])
            self.assertTrue(preset["builtin"])
            self.assertIsInstance(preset.get("css"), dict)
            self.assertTrue(forbidden.isdisjoint(preset.keys()))
            self.assertTrue(forbidden.isdisjoint(preset["css"].keys()))

    def test_user_style_preset_normalization_and_id_generation(self):
        raw = [
            {"id": "classic", "name": "Collision with builtin", "css": {}},
            {"id": "user_my_style", "name": "Мой стиль", "css": {"h1_cl": "navy", "line_height": "140%"}},
            {"id": "user_my_style", "name": "Duplicate ID", "css": {}},
            {"id": "", "name": "No ID"},
            "not_a_dict",
        ]
        norm = normalize_user_style_presets(raw)
        self.assertEqual(len(norm), 1)
        self.assertEqual(norm[0]["id"], "user_my_style")
        self.assertEqual(norm[0]["name"], "Мой стиль")
        self.assertEqual(norm[0]["css"]["h1_cl"], "navy")
        self.assertEqual(norm[0]["css"]["line_height"], "140%")

        new_id = make_user_style_preset_id("My Style", {"user_my_style"})
        self.assertEqual(new_id, "user_my_style_2")

    def test_detect_active_chapter_and_dropcap_styles(self):
        self.assertEqual(detect_active_chapter_style({"h2_al": "center", "h2_sz": "135%", "h2_cl": "black"}, False), "classic")
        self.assertEqual(detect_active_chapter_style({"h2_al": "left", "h2_sz": "130%", "h2_cl": "black"}, False), "modern")
        self.assertEqual(detect_active_chapter_style({"h2_al": "center", "h2_sz": "140%", "h2_cl": "darkred"}, True), "ornamental")
        self.assertEqual(detect_active_chapter_style({"h2_al": "center", "h2_sz": "115%", "h2_cl": "dimgray"}, False), "minimal")

        self.assertEqual(detect_active_dropcap_style({}, False), "none")
        self.assertEqual(detect_active_dropcap_style({"drop_color": "black", "drop_size": "3em"}, True), "classic")
        self.assertEqual(detect_active_dropcap_style({"drop_color": "darkred", "drop_size": "4em"}, True), "ornate")
        self.assertEqual(detect_active_dropcap_style({"drop_color": "navy", "drop_size": "3.5em"}, True), "accent")

    def test_validate_custom_css_syntax(self):
        self.assertEqual(validate_custom_css_syntax(""), (True, "empty"))
        self.assertEqual(validate_custom_css_syntax("p { color: #222; }"), (True, "ok"))
        ok_unbal, code_unbal = validate_custom_css_syntax("p { color: red;")
        self.assertFalse(ok_unbal)
        self.assertEqual(code_unbal, "unbalanced_braces")
        ok_unsafe, code_unsafe = validate_custom_css_syntax("body { background: url(https://evil.test/x.png); }")
        self.assertFalse(ok_unsafe)
        self.assertEqual(code_unsafe, "sanitized_warning")

    def test_line_height_and_custom_css_enabled_roundtrip(self):
        # По умолчанию line_height="default" даёт обратно совместимое line-height: 100%;
        css_def = generate_css_content(DEFAULT_CSS_UI_STATE, "")
        self.assertIn("line-height: 100%;", css_def)

        # Кастомный line_height и выключенный custom_css_enabled
        st = {
            **DEFAULT_CSS_UI_STATE,
            "line_height": "145%",
            "custom_css": "p.demo { letter-spacing: 0.05em; }",
            "custom_css_enabled": "false",
        }
        css_disabled = generate_css_content(st, "")
        self.assertIn("line-height: 145%;", css_disabled)
        self.assertNotIn("p.demo", css_disabled)

        st_enabled = {**st, "custom_css_enabled": "true"}
        css_enabled = generate_css_content(st_enabled, "")
        self.assertIn("p.demo", css_enabled)

        with tempfile.TemporaryDirectory() as td:
            css_path = os.path.join(td, "ebook_styles.css")
            with open(css_path, "w", encoding="utf-8") as fh:
                fh.write(css_enabled)
            parsed = parse_css_file_to_state(css_path)
            self.assertEqual(parsed["line_height"], "145%")
            self.assertIn("p.demo", parsed["custom_css"])

    def test_preview_html_supports_display_modes_scale_margins_and_js_free_inspect(self):
        html = build_full_preview_html(
            DEFAULT_CSS_UI_STATE,
            {},
            "Vector",
            "",
            "Versto",
            "3.0.0",
            "justify",
            "center",
            for_browser=True,
            single_page_mode=True,
            display_mode="dark",
            reader_font_scale=120,
            highlight_margins=True,
            inspect_mode=True,
        )
        # Безопасность: строгий CSP (запрет скриптов через default-src 'none') и ровно один </style>
        self.assertIn("default-src 'none'", html)
        self.assertEqual(html.lower().count("</style>"), 1)
        # Якоря навигации, блок цитаты и JS-free ссылки инспектора
        for anchor in ('id="sec-cover"', 'id="sec-chapter"', 'id="sec-epigraph"', 'id="sec-poem"', 'id="sec-footnote"'):
            self.assertIn(anchor, html)
        self.assertIn('class="sample-cite"', html)
        self.assertIn('href="versto-inspect://headings"', html)
        self.assertIn('href="versto-inspect://body"', html)
        self.assertIn("single-page-mode", html)
        self.assertIn("#1B1E24", html)
        self.assertIn("highlight-margins", html)
        self.assertIn("inspect-mode", html)

    def test_extract_inspect_section_allowlist(self):
        self.assertEqual(_extract_inspect_section("versto-inspect://headings"), "headings")
        self.assertEqual(_extract_inspect_section("versto-inspect://dropcap"), "dropcap")
        self.assertIsNone(_extract_inspect_section("versto-inspect://unknown_xyz"))
        self.assertIsNone(_extract_inspect_section("https://example.com/headings"))
        self.assertIsNone(_extract_inspect_section("javascript:alert(1)"))

    def test_device_frames_specs_complete(self):
        self.assertEqual(len(PREVIEW_DEVICE_FRAMES), 6)
        self.assertEqual(len(CHAPTER_STYLE_PRESETS), 4)
        self.assertEqual(len(DROPCAP_STYLE_PRESETS), 4)
        self.assertEqual(len(VIGNETTE_CARD_PRESETS), 6)
        self.assertEqual(get_preview_device_frame("unknown_id")["id"], "kindle")
        self.assertEqual(get_preview_device_frame("kobo")["id"], "kobo")


class TestStylesEinkStudioUI(unittest.TestCase):
    """UI-интеграционные тесты трёхпанельной студии стилей в MainWindow."""

    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication([])

    def tearDown(self):
        from PyQt6.QtCore import QEvent

        self._app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self._app.processEvents()

    def test_fallback_webview_emits_inspect_signal(self):
        w = FallbackTextPreviewWidget()
        received = []
        w.inspect_element_clicked.connect(received.append)
        try:
            w._on_anchor_clicked(QUrl("versto-inspect://headings"))
            w._on_anchor_clicked(QUrl("https://evil.example/"))
            self.assertEqual(received, ["headings"])
        finally:
            w.close()
            w.deleteLater()
            self._app.processEvents()

    def test_three_pane_studio_presets_inspector_device_frames_and_convert_badge(self):
        import versto
        from ui.pages import PAGE_STYLES_INDEX

        with (
            tempfile.TemporaryDirectory() as td,
            patch.object(versto.MainWindow, "init_tray_and_watch"),
            patch.object(versto.MainWindow, "init_reader_monitor"),
            patch.object(versto.MainWindow, "_ensure_fbc_on_startup"),
            patch.object(versto.MainWindow, "_schedule_startup_update_check"),
            patch.object(versto.MainWindow, "update_fbc_config_file", lambda self: None),
            patch.object(versto.MainWindow, "save_app_settings", lambda self: None),
        ):
            win = versto.MainWindow()
            win.css_path = os.path.join(td, "ebook_styles.css")
            try:
                win.resize(1280, 760)
                win.show()
                win.switch_page(PAGE_STYLES_INDEX)
                self._app.processEvents()

                # 1. Трёхпанельная компоновка: левая колонка + центр + правая сцена с рамкой устройства
                self.assertFalse(win.styles_left_pane.isHidden())
                self.assertFalse(win.styles_center_pane.isHidden())
                self.assertTrue(win.reader_device_frame.is_frame_enabled())
                self.assertEqual(len(win._style_theme_cards), 5)

                # Сворачивание и разворачивание левой колонки
                win.toggle_styles_left_panel(True)
                self.assertTrue(win.styles_left_pane.isHidden())
                win.toggle_styles_left_panel(False)
                self.assertFalse(win.styles_left_pane.isHidden())

                # 2. Лёгкий пресет стиля НЕ трогает device_profile, output_format и dest_dir
                win.app_settings["device_profile"] = "kobo_libra_colour"
                win.app_settings["output_format"] = "epub3"
                win.app_settings["dest_dir"] = "/tmp/custom_books"

                win.apply_lightweight_style_preset("minimal")
                self._app.processEvents()
                self.assertEqual(win.app_settings["device_profile"], "kobo_libra_colour")
                self.assertEqual(win.app_settings["output_format"], "epub3")
                self.assertEqual(win.app_settings["dest_dir"], "/tmp/custom_books")
                self.assertEqual(win.app_settings["dropcaps_enable"], "false")
                self.assertEqual(win.app_settings["vignettes_enabled"], "false")
                self.assertEqual(win.app_settings["styles_active_style_preset"], "minimal")

                win.apply_lightweight_style_preset("vintage")
                self._app.processEvents()
                self.assertEqual(win.app_settings["dropcaps_enable"], "true")
                self.assertEqual(win.app_settings["vignettes_enabled"], "true")
                self.assertEqual(win.app_settings["vignettes_pack"], "vintage")

                # 3. Пользовательский стиль: сохранение и удаление
                with patch("ui.controllers.styles_studio_mixin.ask_themed_text", return_value=("Мой уютный", True)):
                    win.save_new_user_style_preset()
                self._app.processEvents()
                user_ids = [pid for pid in win._style_theme_cards if pid.startswith("user_")]
                self.assertEqual(len(user_ids), 1)
                win.delete_user_style_preset(user_ids[0])
                self._app.processEvents()
                self.assertEqual(len(win._style_theme_cards), 5)

                # 4. Визуальные мини-карточки главы и буквицы
                win.on_chapter_style_card_selected("modern")
                self.assertEqual(win.header_vars["h2"]["align"].currentData(), "left")
                win.on_dropcap_style_card_selected("none")
                self.assertEqual(win.app_settings["dropcaps_enable"], "false")
                win.on_dropcap_style_card_selected("accent")
                self.assertEqual(win.app_settings["dropcaps_enable"], "true")

                # 5. Инспектор (двусторонняя синхронизация) переключает вкладки и раскрывает аккордеон
                win.on_preview_inspect_element_clicked("extra")
                self.assertEqual(win.styles_center_stack.currentIndex(), 1)
                self.assertTrue(win.styles_accordion_sections["extra"].is_expanded())
                self.assertFalse(win.styles_accordion_sections["headings"].is_expanded())

                win.on_preview_inspect_element_clicked("body")
                self.assertEqual(win.styles_center_stack.currentIndex(), 0)

                win.on_preview_inspect_element_clicked("css")
                self.assertEqual(win.styles_center_stack.currentIndex(), 2)

                # 6. Отрисовка всех 6 рамок устройств и режима без рамки
                for spec in PREVIEW_DEVICE_FRAMES:
                    win.reader_device_frame.set_device_frame(spec["id"])
                    win.reader_device_frame.set_frame_enabled(True)
                    self.assertFalse(win.reader_device_frame.grab().isNull())
                win.reader_device_frame.set_frame_enabled(False)
                self.assertFalse(win.reader_device_frame.grab().isNull())

                # 7. Синхронизация бейджа кнопки «Конвертировать» на вкладке Стили
                win.files_data = {
                    "1": {"path": "/tmp/a.fb2", "display_name": "a.fb2", "source_key": "/tmp/a.fb2", "meta": {"last": "A", "first": "B", "mid": "", "series": "", "num": "", "title": "T1"}},
                    "2": {"path": "/tmp/b.fb2", "display_name": "b.fb2", "source_key": "/tmp/b.fb2", "meta": {"last": "A", "first": "B", "mid": "", "series": "", "num": "", "title": "T2"}},
                }
                win._repopulate_table_from_files_data("1")
                win.table.selectAll()
                self._app.processEvents()
                self.assertEqual(win.btn_styles_convert.badge_count, 2)

                # 8. Левая колонка расширяема (>=320px), подписи карточек переносятся, hover полей работает
                self.assertGreaterEqual(win.styles_left_pane.maximumWidth(), 320)
                for card in win._style_theme_cards.values():
                    self.assertTrue(card._lbl_sub.wordWrap())
                    self.assertEqual(card.minimumWidth(), 0)
                from PyQt6.QtCore import QEvent

                hover_events = []
                win.page_margin_diagram.marginFocusChanged.connect(hover_events.append)
                win.page_margin_diagram.eventFilter(win.page_margin_top_cb, QEvent(QEvent.Type.Enter))
                win.page_margin_diagram.eventFilter(win.page_margin_top_cb, QEvent(QEvent.Type.Leave))
                self.assertEqual(hover_events, [True, False])
            finally:
                win._force_quit = True
                win.close()
                win.deleteLater()
                self._app.processEvents()


if __name__ == "__main__":
    unittest.main()
