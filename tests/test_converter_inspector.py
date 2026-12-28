"""Unit- и UI-тесты правого инспектора Конвертера (Этап 2) и per-book переопределений."""

from __future__ import annotations

import os
import re
import tempfile
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import QImage
from PyQt6.QtWidgets import QApplication

from core.i18n import init_locale
from core.queue_models import normalize_book_overrides
from core.queue_services import (
    build_book_overrides_changes,
    build_override_app_settings,
    format_author_display,
    group_items_by_effective_overrides,
    has_book_overrides,
    parse_author_display,
    resolve_effective_item_profile,
)
from ui.pages import PAGE_CONVERTER_INDEX, PAGE_STYLES_INDEX
from ui.state_snapshot import capture_ui_state, restore_ui_state
from ui.theme import build_theme_qss, init_themes
from ui.widgets.converter_inspector import INSPECTOR_WIDTH, ConverterInspectorPanel

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _ensure_qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication(["test_converter_inspector"])
    init_locale(os.path.join(_ROOT, "locales"), os.path.join(_ROOT, "locales"))
    init_themes(os.path.join(_ROOT, "themes"), os.path.join(_ROOT, "themes"))
    return app


def _make_queue_entry(item_id: str, path: str, title: str, last: str, first: str = "", series: str = "", num: str = ""):
    return {
        "item_id": item_id,
        "path": path,
        "archive_entry": None,
        "display_name": os.path.basename(path),
        "source_format": "FB2",
        "meta": {
            "last": last,
            "first": first,
            "mid": "",
            "series": series,
            "num": num,
            "title": title,
            "genres": [],
            "lang": "ru",
            "annotation": "",
            "annotation_rich": False,
            "translators": [],
            "publisher": "",
            "isbn": "",
        },
        "orig_meta": {
            "last": last,
            "first": first,
            "mid": "",
            "series": series,
            "num": num,
            "title": title,
            "genres": [],
            "lang": "ru",
            "annotation": "",
            "annotation_rich": False,
            "translators": [],
            "publisher": "",
            "isbn": "",
        },
        "orig_cover_bytes": None,
        "orig_cover_mime": None,
        "cover_bytes": None,
        "cover_mime": None,
        "cover_modified": False,
        "status": "",
        "status_error": "",
        "warnings": [],
        "is_duplicate": False,
        "cleaned_xml_path": "",
        "content_modified": False,
        "clean_summary": None,
        "progress": 0.0,
        "overrides": normalize_book_overrides(None),
    }


class TestPerBookOverridesHeadless(unittest.TestCase):
    """Чистые headless-тесты модели переопределений и группировки."""

    def test_author_display_roundtrip(self):
        self.assertEqual(format_author_display({"first": "Фёдор", "mid": "", "last": "Достоевский"}), "Фёдор Достоевский")
        self.assertEqual(parse_author_display("Фёдор Достоевский"), ("Фёдор", "", "Достоевский"))
        self.assertEqual(parse_author_display("Лев Николаевич Толстой"), ("Лев", "Николаевич", "Толстой"))
        self.assertEqual(parse_author_display("Толстой"), ("", "", "Толстой"))
        self.assertEqual(parse_author_display(""), ("", "", ""))

    def test_normalize_and_resolve_overrides(self):
        app_settings = {
            "device_profile": "kindle",
            "output_format": "kfx",
            "active_user_preset": "Classic",
        }
        entry_default = {"overrides": normalize_book_overrides(None)}
        self.assertFalse(has_book_overrides(entry_default))
        self.assertEqual(
            resolve_effective_item_profile(entry_default, app_settings),
            ("kindle", "kfx", ""),
        )

        # Профиль kobo автоматически подставляет формат kepub3, если output_format не переопределён
        entry_kobo = {"overrides": normalize_book_overrides({"device_profile": "kobo"})}
        self.assertTrue(has_book_overrides(entry_kobo))
        self.assertEqual(
            resolve_effective_item_profile(entry_kobo, app_settings),
            ("kobo", "kepub3", ""),
        )

        # Явный output_format перекрывает дефолт профиля
        entry_kobo_epub = {
            "overrides": normalize_book_overrides(
                {"device_profile": "kobo", "output_format": "EPUB3", "style_preset": "Vintage"}
            )
        }
        self.assertEqual(
            resolve_effective_item_profile(entry_kobo_epub, app_settings),
            ("kobo", "epub3", "Vintage"),
        )

    def test_group_items_preserves_order_and_splits_by_effective_profile(self):
        app_settings = {"device_profile": "kindle", "output_format": "kfx", "active_user_preset": ""}
        items = [
            {"item_id": "id1", "overrides": normalize_book_overrides(None)},
            {"item_id": "id2", "overrides": normalize_book_overrides({"output_format": "epub3"})},
            {"item_id": "id3", "overrides": normalize_book_overrides(None)},
            {"item_id": "id4", "overrides": normalize_book_overrides({"device_profile": "kobo"})},
        ]
        groups = group_items_by_effective_overrides(items, app_settings)
        self.assertEqual(len(groups), 3)
        self.assertEqual(groups[0]["key"], ("kindle", "kfx", ""))
        self.assertFalse(groups[0]["has_overrides"])
        self.assertEqual([it["item_id"] for it in groups[0]["items"]], ["id1", "id3"])
        self.assertEqual(groups[1]["key"], ("kindle", "epub3", ""))
        self.assertTrue(groups[1]["has_overrides"])
        self.assertEqual([it["item_id"] for it in groups[1]["items"]], ["id2"])
        self.assertEqual(groups[2]["key"], ("kobo", "kepub3", ""))
        self.assertTrue(groups[2]["has_overrides"])
        self.assertEqual([it["item_id"] for it in groups[2]["items"]], ["id4"])

    def test_build_override_app_settings_does_not_mutate_base(self):
        base = {
            "device_profile": "kindle",
            "output_format": "kfx",
            "active_user_preset": "",
            "screen_w": 1236,
            "screen_h": 1648,
        }
        base_copy = dict(base)
        eff, css_override = build_override_app_settings(
            base,
            device_profile="kobo",
            output_format="kepub",
            style_preset="",
            presets_dir="",
        )
        self.assertEqual(base, base_copy)
        self.assertEqual(eff["device_profile"], "kobo")
        self.assertEqual(eff["output_format"], "kepub")
        self.assertIsNone(css_override)

    def test_build_override_device_profile_only_inherits_target_device_css_and_preserves_batch_options(self):
        presets_dir = os.path.join(_ROOT, "presets_defaults")
        base = {
            "device_profile": "kindle_scribe_2024",
            "output_format": "kfx",
            "grayscale": "luma",
            "image_color_profile": "eink_bw",
            "filename_mode": "keep",
            "css_ui_state": {"h1_cl": "black", "drop_color": "black"},
        }
        base_copy = dict(base)
        eff, css_override = build_override_app_settings(
            base,
            device_profile="remarkable",
            output_format=None,
            style_preset=None,
            presets_dir=presets_dir,
        )
        self.assertEqual(base, base_copy)
        self.assertEqual(eff["device_profile"], "remarkable")
        self.assertEqual(eff["output_format"], "pdf")
        self.assertEqual(eff["grayscale"], "none")
        self.assertEqual(eff["image_color_profile"], "eink_gallery3")
        self.assertEqual(eff["screen_width"], "1620")
        self.assertEqual(eff["screen_height"], "2160")
        self.assertEqual(eff["screen_dpi"], "229")
        self.assertEqual(eff["filename_mode"], "keep")
        self.assertEqual(eff["css_ui_state"]["h1_cl"], "red")
        self.assertEqual(eff["css_ui_state"]["drop_color"], "red")
        self.assertIsNotNone(css_override)
        self.assertIn("color: red", css_override or "")

    def test_build_override_mirror_remarkable_to_kindle_inherits_bw_css(self):
        presets_dir = os.path.join(_ROOT, "presets_defaults")
        base = {
            "device_profile": "remarkable",
            "output_format": "pdf",
            "grayscale": "none",
            "image_color_profile": "eink_gallery3",
            "css_ui_state": {"h1_cl": "red", "drop_color": "red"},
        }
        eff, css_override = build_override_app_settings(
            base,
            device_profile="kindle_scribe_2024",
            output_format=None,
            style_preset=None,
            presets_dir=presets_dir,
        )
        self.assertEqual(eff["device_profile"], "kindle_scribe_2024")
        self.assertEqual(eff["output_format"], "kfx")
        self.assertEqual(eff["grayscale"], "luma")
        self.assertEqual(eff["image_color_profile"], "eink_bw")
        self.assertEqual(eff["css_ui_state"]["h1_cl"], "black")
        self.assertEqual(eff["css_ui_state"]["drop_color"], "black")
        self.assertIsNotNone(css_override)
        self.assertIn("color: black", css_override or "")

    def test_build_override_style_preset_only_not_clobbered_by_base_profile(self):
        presets_dir = os.path.join(_ROOT, "presets_defaults")
        base = {
            "device_profile": "kindle_scribe_2024",
            "output_format": "kfx",
            "grayscale": "luma",
            "image_color_profile": "eink_bw",
        }
        eff, css_override = build_override_app_settings(
            base,
            device_profile=None,
            output_format=None,
            style_preset="reMarkable Paper Pro (2024)",
            presets_dir=presets_dir,
        )
        self.assertEqual(eff["device_profile"], "remarkable")
        self.assertEqual(eff["output_format"], "pdf")
        self.assertEqual(eff["grayscale"], "none")
        self.assertEqual(eff["image_color_profile"], "eink_gallery3")
        self.assertEqual(eff["css_ui_state"]["h1_cl"], "red")
        self.assertIsNotNone(css_override)
        self.assertIn("color: red", css_override or "")

    def test_resolve_and_group_with_style_preset_and_explicit_precedence(self):
        presets_dir = os.path.join(_ROOT, "presets_defaults")
        app_settings = {
            "device_profile": "kindle_scribe_2024",
            "output_format": "kfx",
        }
        item_preset_only = {
            "item_id": "p1",
            "overrides": normalize_book_overrides({"style_preset": "reMarkable Paper Pro (2024)"}),
        }
        item_preset_and_dev = {
            "item_id": "p2",
            "overrides": normalize_book_overrides(
                {"style_preset": "reMarkable Paper Pro (2024)", "device_profile": "kobo"}
            ),
        }
        item_all = {
            "item_id": "p3",
            "overrides": normalize_book_overrides(
                {"style_preset": "reMarkable Paper Pro (2024)", "device_profile": "kobo", "output_format": "epub3"}
            ),
        }
        self.assertEqual(
            resolve_effective_item_profile(item_preset_only, app_settings, presets_dir=presets_dir),
            ("remarkable", "pdf", "reMarkable Paper Pro (2024)"),
        )
        self.assertEqual(
            resolve_effective_item_profile(item_preset_and_dev, app_settings, presets_dir=presets_dir),
            ("kobo", "kepub3", "reMarkable Paper Pro (2024)"),
        )
        self.assertEqual(
            resolve_effective_item_profile(item_all, app_settings, presets_dir=presets_dir),
            ("kobo", "epub3", "reMarkable Paper Pro (2024)"),
        )
        groups = group_items_by_effective_overrides(
            [item_preset_only, item_preset_and_dev, item_all],
            app_settings,
            presets_dir=presets_dir,
        )
        self.assertEqual(len(groups), 3)
        self.assertIsNone(groups[0]["override_device_profile"])
        self.assertIsNone(groups[0]["override_output_format"])
        self.assertEqual(groups[0]["override_style_preset"], "reMarkable Paper Pro (2024)")
        self.assertEqual(groups[1]["override_device_profile"], "kobo")
        self.assertIsNone(groups[1]["override_output_format"])
        self.assertEqual(groups[2]["override_output_format"], "epub3")

    def test_build_override_fallback_color_adaptation_when_no_preset_exists(self):
        # 1) Монохромный Kindle -> цветной reMarkable без пресетов на диске
        base_bw = {
            "device_profile": "kindle_scribe_2024",
            "output_format": "kfx",
            "grayscale": "luma",
            "image_color_profile": "eink_bw",
            "css_ui_state": {"h1_cl": "black", "drop_color": "black", "note_bg": "#f4f4f4"},
        }
        eff_color, css_color = build_override_app_settings(
            base_bw,
            device_profile="remarkable",
            output_format=None,
            style_preset=None,
            presets_dir="",
            bundled_presets_dir="",
        )
        self.assertEqual(eff_color["device_profile"], "remarkable")
        self.assertEqual(eff_color["css_ui_state"]["h1_cl"], "red")
        self.assertEqual(eff_color["css_ui_state"]["drop_color"], "red")
        self.assertEqual(eff_color["css_ui_state"]["note_bg"], "#e6e6fa")
        self.assertIsNotNone(css_color)
        self.assertIn("color: red", css_color or "")

        # 2) Цветной reMarkable -> монохромный Kindle без пресетов на диске
        base_color = {
            "device_profile": "remarkable",
            "output_format": "pdf",
            "grayscale": "none",
            "image_color_profile": "eink_gallery3",
            "css_ui_state": {"h1_cl": "red", "drop_color": "red", "note_bg": "#e6e6fa"},
        }
        eff_bw, css_bw = build_override_app_settings(
            base_color,
            device_profile="kindle_scribe_2024",
            output_format=None,
            style_preset=None,
            presets_dir="",
            bundled_presets_dir="",
        )
        self.assertEqual(eff_bw["device_profile"], "kindle_scribe_2024")
        self.assertEqual(eff_bw["css_ui_state"]["h1_cl"], "black")
        self.assertEqual(eff_bw["css_ui_state"]["drop_color"], "black")
        self.assertEqual(eff_bw["css_ui_state"]["note_bg"], "#f4f4f4")
        self.assertIsNotNone(css_bw)
        self.assertIn("color: black", css_bw or "")

    def test_preset_metadata_cache_hits_and_invalidates_on_change(self):
        from core import presets as presets_mod

        with tempfile.TemporaryDirectory() as tmp:
            presets_mod.clear_presets_cache(tmp)
            presets_mod.save_preset(
                tmp,
                "My Custom Preset",
                {"device_profile": "remarkable", "output_format": "pdf"},
                ".dropcap { color: red; }\n",
            )
            with patch.object(presets_mod, "load_preset_file", wraps=presets_mod.load_preset_file) as spy_load:
                p1 = presets_mod.find_preset_payload_by_name(tmp, "My Custom Preset")
                self.assertIsNotNone(p1)
                self.assertEqual(spy_load.call_count, 1)

                # Повторный поиск по имени и по профилю берётся из кэша (без повторного чтения JSON)
                p2 = presets_mod.find_preset_payload_by_name(tmp, "My Custom Preset")
                p3 = presets_mod.find_preset_for_device_profile(tmp, "remarkable")
                self.assertEqual(spy_load.call_count, 1)
                self.assertEqual(p2["settings"]["output_format"], "pdf")
                self.assertEqual(p3["name"], "My Custom Preset")

                # Мутация возвращённого словаря не портит кэш
                p2["settings"]["output_format"] = "epub"
                p4 = presets_mod.find_preset_payload_by_name(tmp, "My Custom Preset")
                self.assertEqual(p4["settings"]["output_format"], "pdf")

                # Пересохранение пресета инвалидирует кэш
                presets_mod.save_preset(
                    tmp,
                    "My Custom Preset",
                    {"device_profile": "remarkable", "output_format": "epub3"},
                    ".dropcap { color: blue; }\n",
                )
                p5 = presets_mod.find_preset_payload_by_name(tmp, "My Custom Preset")
                self.assertEqual(spy_load.call_count, 2)
                self.assertEqual(p5["settings"]["output_format"], "epub3")

    def test_build_book_overrides_changes(self):
        files_data = {
            "a": _make_queue_entry("a", "/tmp/a.fb2", "A", "Author"),
        }
        changes = build_book_overrides_changes(
            files_data,
            ["a"],
            {"output_format": "epub"},
        )
        self.assertEqual(len(changes), 1)
        self.assertIsNone(changes[0].before.overrides["output_format"])
        self.assertEqual(changes[0].after.overrides["output_format"], "epub")


class TestConverterInspectorUI(unittest.TestCase):
    """Интеграционные UI-тесты ConverterInspectorPanel в MainWindow (offscreen)."""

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
            bundled_presets_dir=os.path.join(_ROOT, "presets_defaults"),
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

    def _add_two_books(self):
        p1 = os.path.join(self._tmp.name, "book1.fb2")
        p2 = os.path.join(self._tmp.name, "book2.fb2")
        for p in (p1, p2):
            with open(p, "w", encoding="utf-8") as f:
                f.write("<FictionBook/>")
        self.win.files_data["b1"] = _make_queue_entry("b1", p1, "Преступление", "Достоевский", "Фёдор", "Классика", "1")
        self.win.files_data["b2"] = _make_queue_entry("b2", p2, "Основание", "Азимов", "Айзек", "Академия", "1")
        self.win._repopulate_table_from_files_data()
        self.app.processEvents()

    def test_inspector_geometry_and_three_states(self):
        insp = self.win.views.converter.converter_inspector
        self.assertIsInstance(insp, ConverterInspectorPanel)
        self.assertEqual(insp.width(), INSPECTOR_WIDTH)
        self.assertEqual(INSPECTOR_WIDTH, 320)
        self.assertIs(self.win.views.converter.converter_cover_panel, insp)

        # 0 книг выбрано -> State 0 (Batch)
        self.assertEqual(insp.stack.currentIndex(), ConverterInspectorPanel.STATE_BATCH)

        self._add_two_books()
        # После _repopulate_table_from_files_data выделена строка 0 -> State 1 (Single)
        self.assertEqual(insp.stack.currentIndex(), ConverterInspectorPanel.STATE_SINGLE)
        self.assertEqual(insp.edit_single_title.text(), "Преступление")
        self.assertEqual(insp.edit_single_author.text(), "Фёдор Достоевский")

        # Выделяем обе строки через чекбоксы -> State 2 (Bulk)
        self.win.views.converter.table.item(0, 0).setCheckState(Qt.CheckState.Checked)
        self.win.views.converter.table.item(1, 0).setCheckState(Qt.CheckState.Checked)
        self.app.processEvents()
        self.assertEqual(insp.stack.currentIndex(), ConverterInspectorPanel.STATE_BULK)
        # Разные авторы и серии -> placeholder «— Разные значения —»
        self.assertEqual(insp.edit_bulk_author.text(), "")
        self.assertTrue(insp.edit_bulk_author.placeholderText())
        self.assertEqual(insp.edit_bulk_series.text(), "")
        self.assertTrue(insp.edit_bulk_series.placeholderText())

        # Снимаем выбор -> возвращаемся в State 0 (Batch)
        self.win.on_select_all_books_toggled(False)
        self.app.processEvents()
        self.assertEqual(insp.stack.currentIndex(), ConverterInspectorPanel.STATE_BATCH)

    def test_single_inline_meta_edit_and_undo_redo(self):
        self._add_two_books()
        insp = self.win.views.converter.converter_inspector
        self.assertEqual(insp.stack.currentIndex(), ConverterInspectorPanel.STATE_SINGLE)

        insp.edit_single_title.setText("Преступление и наказание")
        insp.edit_single_annotation.setPlainText("Классический роман.")
        insp._commit_single_meta()
        self.app.processEvents()

        self.assertEqual(self.win.files_data["b1"]["meta"]["title"], "Преступление и наказание")
        self.assertEqual(self.win.files_data["b1"]["meta"]["annotation"], "Классический роман.")
        self.assertEqual(self.win.views.converter.table.item(0, 6).text(), "Преступление и наказание")

        self.win.undo_last_action()
        self.app.processEvents()
        self.assertEqual(self.win.files_data["b1"]["meta"]["title"], "Преступление")
        self.assertEqual(self.win.files_data["b1"]["meta"]["annotation"], "")

        self.win.redo_last_action()
        self.app.processEvents()
        self.assertEqual(self.win.files_data["b1"]["meta"]["title"], "Преступление и наказание")

    def test_cover_drop_and_undo(self):
        self._add_two_books()
        img_path = os.path.join(self._tmp.name, "cover.png")
        img = QImage(120, 180, QImage.Format.Format_RGB32)
        img.fill(Qt.GlobalColor.darkBlue)
        self.assertTrue(img.save(img_path, "PNG"))

        self.win.views.converter.converter_inspector.cover_preview_lbl.image_dropped.emit(img_path)
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and not self.win.files_data["b1"]["cover_modified"]:
            self.app.processEvents()
            time.sleep(0.02)

        self.assertTrue(self.win.files_data["b1"]["cover_modified"])
        self.assertIsNotNone(self.win.files_data["b1"]["cover_bytes"])

        self.win.undo_last_action()
        self.app.processEvents()
        self.assertFalse(self.win.files_data["b1"]["cover_modified"])
        self.assertIsNone(self.win.files_data["b1"]["cover_bytes"])

    def test_per_book_override_updates_target_and_undoes(self):
        self._add_two_books()
        self.win.app_settings["output_format"] = "kfx"
        self.win._refresh_all_target_filenames()
        self.assertTrue(self.win.views.converter.table.item(0, 7).text().lower().endswith(".kfx"))

        insp = self.win.views.converter.converter_inspector
        epub_idx = insp.cb_ovr_format.findData("epub3")
        self.assertGreaterEqual(epub_idx, 0)
        insp.cb_ovr_format.setCurrentIndex(epub_idx)
        self.app.processEvents()

        self.assertEqual(self.win.files_data["b1"]["overrides"]["output_format"], "epub3")
        self.assertTrue(self.win.views.converter.table.item(0, 7).text().lower().endswith(".epub"))
        # Вторая книга осталась в kfx
        self.assertTrue(self.win.views.converter.table.item(1, 7).text().lower().endswith(".kfx"))

        # Undo возвращает наследование
        self.win.undo_last_action()
        self.app.processEvents()
        self.assertIsNone(self.win.files_data["b1"]["overrides"]["output_format"])
        self.assertTrue(self.win.views.converter.table.item(0, 7).text().lower().endswith(".kfx"))

    def test_bulk_edit_dirty_tracking_and_clear_completed(self):
        self._add_two_books()
        self.win.views.converter.table.item(0, 0).setCheckState(Qt.CheckState.Checked)
        self.win.views.converter.table.item(1, 0).setCheckState(Qt.CheckState.Checked)
        self.app.processEvents()

        insp = self.win.views.converter.converter_inspector
        # Меняем только серию (автора не трогаем — он не должен затереться)
        insp.edit_bulk_series.setText("Общая серия")
        insp.edit_bulk_series.textEdited.emit("Общая серия")
        kobo_idx = insp.cb_bulk_device.findData("kobo")
        insp.cb_bulk_device.setCurrentIndex(kobo_idx)
        insp.btn_bulk_apply.click()
        self.app.processEvents()

        self.assertEqual(self.win.files_data["b1"]["meta"]["series"], "Общая серия")
        self.assertEqual(self.win.files_data["b2"]["meta"]["series"], "Общая серия")
        self.assertEqual(self.win.files_data["b1"]["meta"]["last"], "Достоевский")
        self.assertEqual(self.win.files_data["b2"]["meta"]["last"], "Азимов")
        self.assertEqual(self.win.files_data["b1"]["overrides"]["device_profile"], "kobo")
        self.assertEqual(self.win.files_data["b2"]["overrides"]["device_profile"], "kobo")

        # Очистка готовых книг
        self.win._set_item_status("b1", "ok")
        self.assertEqual(self.win.files_data["b1"]["progress"], 1.0)
        self.assertTrue(insp.btn_batch_clear_completed.isEnabled())
        self.win.clear_completed_books()
        self.app.processEvents()
        self.assertNotIn("b1", self.win.files_data)
        self.assertIn("b2", self.win.files_data)

        # Undo восстанавливает очищенную готовую книгу
        self.win.undo_last_action()
        self.app.processEvents()
        self.assertIn("b1", self.win.files_data)

    def test_inspector_collapse_persists_and_snapshot_restores(self):
        self.win.switch_page(PAGE_CONVERTER_INDEX)
        self.assertFalse(self.win.views.converter.converter_inspector.isHidden())

        self.win.toggle_active_right_panel()
        self.assertTrue(self.win.views.converter.converter_inspector.isHidden())
        self.assertEqual(self.win.app_settings.get("converter_inspector_collapsed"), "true")

        snap = capture_ui_state(self.win)
        self.assertFalse(snap.converter_inspector_visible)

        self.win.toggle_active_right_panel()
        self.assertFalse(self.win.views.converter.converter_inspector.isHidden())
        self.assertEqual(self.win.app_settings.get("converter_inspector_collapsed"), "false")

        restore_ui_state(self.win, snap)
        self.assertTrue(self.win.views.converter.converter_inspector.isHidden())

    def test_eink_preview_cta_switches_to_styles_page(self):
        self._add_two_books()
        self.win.views.converter.converter_inspector.btn_eink_preview.click()
        self.app.processEvents()
        self.assertEqual(self.win.pages.currentIndex(), PAGE_STYLES_INDEX)

    def test_eink_preview_respects_per_book_override_without_mutating_global_settings(self):
        from core.i18n import tr

        self._add_two_books()
        self.win.app_settings["device_profile"] = "kindle_scribe_2024"
        self.win.app_settings["output_format"] = "kfx"
        self.win.app_settings["grayscale"] = "luma"
        self.win.app_settings["image_color_profile"] = "eink_bw"
        self.win.app_settings["screen_width"] = "1860"
        self.win.app_settings["screen_height"] = "2480"
        self.win.app_settings["screen_dpi"] = "300"
        global_snap = {
            k: self.win.app_settings.get(k)
            for k in ("device_profile", "output_format", "grayscale", "image_color_profile")
        }

        self.win.files_data["b1"]["overrides"]["device_profile"] = "remarkable"
        self.win.views.converter.table.selectRow(0)
        self.app.processEvents()

        self.win.views.converter.converter_inspector.btn_eink_preview.click()
        self.app.processEvents()

        self.assertEqual(self.win.pages.currentIndex(), PAGE_STYLES_INDEX)
        badge = tr("converter.card_override_badge")
        lbl_text = self.win.views.preview.lbl_preview_active_device.text()
        self.assertIn("reMarkable", lbl_text)
        self.assertIn(badge, lbl_text)

        ctx = self.win.preview_controller._resolve_preview_context()
        self.assertTrue(ctx["is_overridden"])
        self.assertEqual(ctx["active_dev"]["profile_id"], "remarkable")
        self.assertEqual(ctx["active_dev"]["screen_width"], 1620)
        self.assertEqual(ctx["active_dev"]["screen_height"], 2160)
        self.assertEqual(ctx["eff_settings"]["grayscale"], "none")
        self.assertEqual(ctx["eff_settings"]["image_color_profile"], "eink_gallery3")
        self.assertEqual(ctx["eff_css_state"]["h1_cl"], "red")
        self.assertEqual(ctx["eff_css_state"]["drop_color"], "red")
        self.assertIn("color: red", ctx["eff_css_text"])

        html = self.win.preview_controller._build_full_preview_html(for_browser=False)
        self.assertIn("color: red", html)

        # Глобальные настройки не мутировали
        for k, v in global_snap.items():
            self.assertEqual(self.win.app_settings.get(k), v)

        # Переключение на книгу без переопределений восстанавливает глобальный Kindle Scribe
        combo = self.win.views.css.preview_book_combo
        b2_idx = combo.findData("b2")
        self.assertGreaterEqual(b2_idx, 0)
        self.win.preview_controller.on_preview_book_selected(b2_idx)
        self.app.processEvents()
        lbl_b2 = self.win.views.preview.lbl_preview_active_device.text()
        self.assertIn("Kindle Scribe", lbl_b2)
        self.assertNotIn(badge, lbl_b2)
        self.assertFalse(self.win.preview_controller._resolve_preview_context()["is_overridden"])

        # Возврат на b1 -> снова reMarkable, затем переключение на «Образец» -> снова глобальный Kindle
        b1_idx = combo.findData("b1")
        self.win.preview_controller.on_preview_book_selected(b1_idx)
        self.app.processEvents()
        self.assertIn("reMarkable", self.win.views.preview.lbl_preview_active_device.text())

        self.win.preview_controller.on_preview_mode_changed("sample")
        self.app.processEvents()
        lbl_sample = self.win.views.preview.lbl_preview_active_device.text()
        self.assertIn("Kindle Scribe", lbl_sample)
        self.assertNotIn(badge, lbl_sample)
        self.assertFalse(self.win.preview_controller._resolve_preview_context()["is_overridden"])

    def test_real_preview_render_uses_per_book_override_settings_and_css(self):
        from types import SimpleNamespace

        self._add_two_books()
        fake_fbc = os.path.join(self._tmp.name, "fb2cng")
        with open(fake_fbc, "w", encoding="utf-8") as f:
            f.write("")
        self.win.fbc_cmd = fake_fbc
        self.win.preview_controller.fbc_cmd = fake_fbc
        self.win.app_settings["device_profile"] = "kindle_scribe_2024"
        self.win.app_settings["output_format"] = "kfx"
        self.win.app_settings["grayscale"] = "luma"
        self.win.app_settings["image_color_profile"] = "eink_bw"
        self.win.app_settings["preview_real_render"] = "true"
        self.win.files_data["b1"]["overrides"]["device_profile"] = "remarkable"
        self.win.views.converter.table.selectRow(0)
        self.win.preview_source_mode = "book"
        self.win.preview_controller.preview_source_mode = "book"
        self.app.processEvents()

        captured = {}

        def _fake_render(**kwargs):
            captured.update(kwargs)
            return SimpleNamespace(pages_png=[])

        with patch("core.fb2cng_preview_renderer.render_fb2cng_pdf_preview", side_effect=_fake_render):
            self.win.preview_controller._start_real_preview_render(force=True)
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline and not captured:
                self.app.processEvents()
                time.sleep(0.02)

        self.assertTrue(captured, "render_fb2cng_pdf_preview was not called")
        self.assertEqual(captured["device_frame_id"], "remarkable")
        self.assertEqual(captured["app_settings"]["grayscale"], "none")
        self.assertEqual(captured["app_settings"]["image_color_profile"], "eink_gallery3")
        self.assertIn("color: red", captured["css_content"])

    def test_cover_buttons_relayout_without_gaps_in_basic_and_studio_modes(self):
        self._add_two_books()
        insp = self.win.views.converter.converter_inspector
        grid = insp._cover_btn_grid

        # Базовый режим, обложка не изменена -> 2 кнопки в одном верхнем ряду (0,0) и (0,1)
        self.win.apply_ui_mode("basic", save=False)
        self.app.processEvents()
        self.assertTrue(insp.btn_cover_studio.isHidden())
        self.assertTrue(insp.btn_reset_cover.isHidden())
        self.assertEqual(grid.getItemPosition(grid.indexOf(insp.btn_replace_cover)), (0, 0, 1, 1))
        self.assertEqual(grid.getItemPosition(grid.indexOf(insp.btn_lookup_online)), (0, 1, 1, 1))

        # Базовый режим, обложка изменена -> 3 кнопки: (0,0), (0,1) и «Сбросить» во всю ширину (1,0,1,2)
        self.win.files_data["b1"]["cover_modified"] = True
        self.win._update_cover_preview_for_rows([0])
        self.app.processEvents()
        self.assertFalse(insp.btn_reset_cover.isHidden())
        self.assertEqual(grid.getItemPosition(grid.indexOf(insp.btn_replace_cover)), (0, 0, 1, 1))
        self.assertEqual(grid.getItemPosition(grid.indexOf(insp.btn_lookup_online)), (0, 1, 1, 1))
        self.assertEqual(grid.getItemPosition(grid.indexOf(insp.btn_reset_cover)), (1, 0, 1, 2))

        # Режим «Студия» -> все 4 кнопки в полной сетке 2×2
        self.win.apply_ui_mode("studio", save=False)
        self.app.processEvents()
        self.assertFalse(insp.btn_cover_studio.isHidden())
        self.assertFalse(insp.btn_reset_cover.isHidden())
        self.assertEqual(grid.getItemPosition(grid.indexOf(insp.btn_replace_cover)), (0, 0, 1, 1))
        self.assertEqual(grid.getItemPosition(grid.indexOf(insp.btn_reset_cover)), (0, 1, 1, 1))
        self.assertEqual(grid.getItemPosition(grid.indexOf(insp.btn_cover_studio)), (1, 0, 1, 1))
        self.assertEqual(grid.getItemPosition(grid.indexOf(insp.btn_lookup_online)), (1, 1, 1, 1))

    def test_inspector_qss_compiles_for_all_themes(self):
        for family in ("Modern", "Neutral"):
            for mode in ("light", "dark"):
                qss = build_theme_qss(family, family, mode)
                self.assertIn("#ConverterInspectorPanel", qss)
                self.assertIn("#InspectorHeader", qss)
                self.assertIn('QLabel#CoverPanel[dragActive="true"]', qss)
                self.assertIsNone(re.search(r"\{\{[a-zA-Z0-9_]+\}\}", qss))

    def test_banner_contains_only_primary_actions_and_batch_syncs_inspector(self):
        from PyQt6.QtWidgets import QAbstractButton, QComboBox

        from ui.theme import AdaptiveProfileInfoLabel

        conv = self.win.views.converter
        banner = conv.btn_convert.parentWidget()
        self.assertIsNotNone(banner)
        self.assertEqual(banner.objectName(), "BannerCard")
        self.assertEqual(banner.findChildren(QComboBox), [])
        self.assertEqual(banner.findChildren(AdaptiveProfileInfoLabel), [])

        banner_buttons = set(banner.findChildren(QAbstractButton))
        for expected_btn in (
            conv.btn_add_url,
            conv.btn_clear,
            conv.btn_convert,
            conv.btn_sync_device,
            conv.btn_lan_server,
        ):
            self.assertIn(expected_btn, banner_buttons)
        # 5 именованных кнопок + кнопка «Добавить»
        self.assertEqual(len(banner_buttons), 6)

        insp = conv.converter_inspector
        with (
            patch.object(self.win.settings_controller, "save_app_settings", lambda: None),
            patch.object(self.win.settings_controller, "update_fbc_config_file", lambda: None),
        ):
            self.win.on_format_changed("epub3")
            self.app.processEvents()
            self.assertEqual(insp.cb_batch_format.currentData(), "epub3")

            self.win.on_device_profile_changed("kobo")
            self.app.processEvents()
            self.assertEqual(insp.cb_batch_device.currentData(), "kobo")
            self.assertEqual(insp.cb_batch_format.currentData(), self.win.app_settings.get("output_format"))

    def test_responsive_13inch_splitter_minsize_and_auto_collapse(self):
        from PyQt6.QtWidgets import QSplitter

        from ui.widgets.converter_inspector import INSPECTOR_MAX_WIDTH, INSPECTOR_MIN_WIDTH

        self.win.switch_page(PAGE_CONVERTER_INDEX)
        self.assertEqual(self.win.minimumWidth(), 960)
        self.assertEqual(self.win.minimumHeight(), 640)

        conv = self.win.views.converter
        sp = conv.converter_splitter
        insp = conv.converter_inspector
        self.assertIsInstance(sp, QSplitter)
        self.assertEqual(insp.minimumWidth(), INSPECTOR_MIN_WIDTH)
        self.assertEqual(insp.maximumWidth(), INSPECTOR_MAX_WIDTH)
        self.assertEqual(INSPECTOR_MIN_WIDTH, 280)
        self.assertEqual(INSPECTOR_MAX_WIDTH, 340)

        # Сохранение и восстановление позиции сплиттера инспектора
        sp.setSizes([950, 290])
        self.app.processEvents()
        self.win._save_ui_layout_state()
        saved_state = self.win.app_settings.get("converter_splitter_state", "")
        self.assertTrue(saved_state)

        sp.setSizes([900, 340])
        self.app.processEvents()
        self.win._restore_widgets_layout_state()
        self.app.processEvents()
        self.assertGreaterEqual(insp.width(), INSPECTOR_MIN_WIDTH)
        self.assertLessEqual(insp.width(), INSPECTOR_MAX_WIDTH)
        self.assertAlmostEqual(insp.width(), 290, delta=6)

        # Сжатие окна до 960×640: окно сжимается без клиппинга, инспектор автосворачивается без перезаписи настройки
        self.win.resize(960, 640)
        self.app.processEvents()
        self.assertEqual(self.win.width(), 960)
        self.assertEqual(self.win.height(), 640)
        self.assertTrue(insp.isHidden())
        self.assertEqual(self.win.app_settings.get("converter_inspector_collapsed", "false"), "false")

        # Зона гистерезиса (1140 px < 1160 px): инспектор остаётся скрытым
        self.win.resize(1140, 680)
        self.app.processEvents()
        self.assertTrue(insp.isHidden())

        # Расширение окна обратно (>= 1160 px): инспектор возвращается автоматически
        self.win.resize(1280, 800)
        self.app.processEvents()
        self.assertFalse(insp.isHidden())

        # Ручной override (Cmd+I) на узком окне открывает и удерживает инспектор без порчи настройки
        self.win.resize(980, 680)
        self.app.processEvents()
        self.assertTrue(insp.isHidden())

        self.win.toggle_active_right_panel()
        self.app.processEvents()
        self.assertFalse(insp.isHidden())

        self.win.resize(1020, 680)
        self.app.processEvents()
        self.assertFalse(insp.isHidden())

        self.win.toggle_active_right_panel()
        self.app.processEvents()
        self.assertTrue(insp.isHidden())
        self.assertEqual(self.win.app_settings.get("converter_inspector_collapsed", "false"), "false")


class TestConversionControllerOverrideGroups(unittest.TestCase):
    """Тест группировки и изолированного выполнения переопределений в ConversionController."""

    def test_grouped_conversion_uses_isolated_configs_and_cleans_up(self):
        from ui.controllers.conversion_controller import ConversionController

        with tempfile.TemporaryDirectory() as tmp:
            p1 = os.path.join(tmp, "b1.fb2")
            p2 = os.path.join(tmp, "b2.fb2")
            for p in (p1, p2):
                with open(p, "w", encoding="utf-8") as f:
                    f.write("<FictionBook/>")
            cfg_path = os.path.join(tmp, "fbc.toml")
            css_path = os.path.join(tmp, "default.css")
            with open(css_path, "w", encoding="utf-8") as f:
                f.write("p { margin: 0; }\n")

            recorded_runs = []

            class DummySignal:
                def __init__(self):
                    self._cbs = []

                def connect(self, cb):
                    self._cbs.append(cb)

                def disconnect(self):
                    self._cbs.clear()

                def emit(self, *args):
                    for cb in list(self._cbs):
                        cb(*args)

            class FakeWorker:
                def __init__(self, *, items, selected_format, fbc_config, **kwargs):
                    self.fbc_config = fbc_config
                    self.selected_format = selected_format
                    self.items = items
                    self.skipped_count = 0
                    self.convert_progress = DummySignal()
                    self.email_progress = DummySignal()
                    self.item_status = DummySignal()
                    self.item_outputs = DummySignal()
                    self.finished_all = DummySignal()

                def isRunning(self):
                    return False

                def cancel(self):
                    pass

                def deleteLater(self):
                    pass

                def start(self):
                    recorded_runs.append(
                        (
                            self.selected_format,
                            self.fbc_config,
                            [it["item_id"] for it in self.items],
                            os.path.exists(self.fbc_config),
                        )
                    )
                    self.finished_all.emit(len(self.items), [it["path"] for it in self.items], [], "", False, [])

            class FakeDialog:
                def __init__(self, *a, **kw):
                    self.cancel_requested = DummySignal()
                    self._cancelling = False
                    self.closed = False

                def exec(self):
                    return 0

                def update_conversion(self, *a, **kw):
                    pass

                def update_email(self, *a, **kw):
                    pass

                def update_secondary(self, *a, **kw):
                    pass

                def finish_and_close(self):
                    self.closed = True

                def deleteLater(self):
                    pass

            fake_fbc = os.path.join(tmp, "fbc")
            with open(fake_fbc, "w", encoding="utf-8") as f:
                f.write("")

            class FakeHost(ConversionController):
                def __init__(self):
                    self.fbc_cmd = fake_fbc
                    self.fbc_config_path = cfg_path
                    self.css_path = css_path
                    self.base_dir = tmp
                    self.bundle_dir = tmp
                    self.fonts_dir = tmp
                    self.presets_dir = tmp
                    self.app_name = "Versto"
                    self.app_version = "3.0.0"
                    self.app_settings = {
                        "device_profile": "kindle",
                        "output_format": "kfx",
                        "active_user_preset": "",
                        "save_mode": "source",
                        "custom_output_dir": "",
                        "skip_existing": "false",
                        "workers": "1",
                    }
                    self.files_data = {
                        "b1": _make_queue_entry("b1", p1, "Book 1", "Author"),
                        "b2": _make_queue_entry("b2", p2, "Book 2", "Author"),
                    }
                    self.files_data["b2"]["overrides"]["output_format"] = "epub"

                def is_email_auto_send_ready(self):
                    return False

                def _get_title_style_params(self):
                    return {}

                def save_visual_css(self, show_alert=False):
                    pass

                def update_fbc_config_file(self):
                    with open(self.fbc_config_path, "w", encoding="utf-8") as f:
                        f.write("version: 1\ndocument: {}\n")

                def _set_item_status(self, item_id, status_code, error_msg=""):
                    self.files_data[item_id]["status"] = status_code

                def _set_item_outputs(self, item_id, paths):
                    pass

                def _flush_table_filter_refresh(self):
                    pass

            host = FakeHost()
            orig_settings = dict(host.app_settings)
            orig_cfg = host.fbc_config_path
            orig_css = host.css_path

            with (
                patch("ui.controllers.conversion_controller.ConversionWorker", FakeWorker),
                patch("ui.controllers.conversion_controller.ConversionProgressDialog", FakeDialog),
                patch("ui.controllers.conversion_controller.update_fbc_config_file"),
                patch("ui.controllers.conversion_controller.show_conversion_summary_dialog", return_value=False),
            ):
                res = host._run_conversion(list(host.files_data.values()), debug=False, show_summary_on_success=True)

            # Было 2 группы: b1 (kfx) и b2 (epub)
            self.assertEqual(len(recorded_runs), 2)
            self.assertEqual(recorded_runs[0][0], "kfx")
            self.assertEqual(recorded_runs[0][2], ["b1"])
            self.assertEqual(recorded_runs[0][1], orig_cfg)

            self.assertEqual(recorded_runs[1][0], "epub")
            self.assertEqual(recorded_runs[1][2], ["b2"])
            self.assertNotEqual(recorded_runs[1][1], orig_cfg)
            self.assertTrue(recorded_runs[1][3])  # временный конфиг существовал во время запуска
            # После завершения временный каталог удалён
            self.assertFalse(os.path.exists(recorded_runs[1][1]))

            # Глобальные настройки и пути не мутировали
            self.assertEqual(host.app_settings, orig_settings)
            self.assertEqual(host.fbc_config_path, orig_cfg)
            self.assertEqual(host.css_path, orig_css)
            self.assertTrue(res["ok"])
            self.assertEqual(res["success_count"], 2)

    def test_override_groups_receive_device_css_and_per_group_title_style_params(self):
        from ui.controllers.conversion_controller import ConversionController

        with tempfile.TemporaryDirectory() as tmp:
            p1 = os.path.join(tmp, "b1.fb2")
            p2 = os.path.join(tmp, "b2.fb2")
            p3 = os.path.join(tmp, "b3.fb2")
            for p in (p1, p2, p3):
                with open(p, "w", encoding="utf-8") as f:
                    f.write("<FictionBook/>")
            cfg_path = os.path.join(tmp, "fbc.toml")
            css_path = os.path.join(tmp, "default.css")
            with open(css_path, "w", encoding="utf-8") as f:
                f.write(".book-title { color: black; }\n.dropcap { color: black; }\n")

            recorded_runs = []

            class DummySignal:
                def __init__(self):
                    self._cbs = []

                def connect(self, cb):
                    self._cbs.append(cb)

                def disconnect(self):
                    self._cbs.clear()

                def emit(self, *args):
                    for cb in list(self._cbs):
                        cb(*args)

            class FakeWorker:
                def __init__(self, *, items, selected_format, fbc_config, app_settings, title_style_params, **kwargs):
                    self.fbc_config = fbc_config
                    self.selected_format = selected_format
                    self.items = items
                    self.app_settings = dict(app_settings)
                    self.title_style_params = dict(title_style_params)
                    self.skipped_count = 0
                    self.convert_progress = DummySignal()
                    self.email_progress = DummySignal()
                    self.item_status = DummySignal()
                    self.item_outputs = DummySignal()
                    self.finished_all = DummySignal()

                def isRunning(self):
                    return False

                def cancel(self):
                    pass

                def deleteLater(self):
                    pass

                def start(self):
                    ovr_css_path = os.path.join(os.path.dirname(self.fbc_config), "ebook_styles.css")
                    css_text = ""
                    if os.path.isfile(ovr_css_path):
                        with open(ovr_css_path, encoding="utf-8") as fh:
                            css_text = fh.read()
                    recorded_runs.append(
                        {
                            "format": self.selected_format,
                            "cfg": self.fbc_config,
                            "item_ids": [it["item_id"] for it in self.items],
                            "app_settings": self.app_settings,
                            "title_style_params": self.title_style_params,
                            "ovr_css_text": css_text,
                        }
                    )
                    self.finished_all.emit(len(self.items), [it["path"] for it in self.items], [], "", False, [])

            class FakeDialog:
                def __init__(self, *a, **kw):
                    self.cancel_requested = DummySignal()
                    self._cancelling = False

                def exec(self):
                    return 0

                def update_conversion(self, *a, **kw):
                    pass

                def update_email(self, *a, **kw):
                    pass

                def update_secondary(self, *a, **kw):
                    pass

                def finish_and_close(self):
                    pass

                def deleteLater(self):
                    pass

            fake_fbc = os.path.join(tmp, "fbc")
            with open(fake_fbc, "w", encoding="utf-8") as f:
                f.write("")

            class FakeHost(ConversionController):
                def __init__(self):
                    self.fbc_cmd = fake_fbc
                    self.fbc_config_path = cfg_path
                    self.css_path = css_path
                    self.base_dir = tmp
                    self.bundle_dir = tmp
                    self.fonts_dir = tmp
                    self.presets_dir = tmp
                    self.bundled_presets_dir = os.path.join(_ROOT, "presets_defaults")
                    self.app_name = "Versto"
                    self.app_version = "3.0.0"
                    self.app_settings = {
                        "device_profile": "kindle_scribe_2024",
                        "output_format": "kfx",
                        "grayscale": "luma",
                        "image_color_profile": "eink_bw",
                        "active_user_preset": "",
                        "save_mode": "source",
                        "custom_output_dir": "",
                        "skip_existing": "false",
                        "workers": "1",
                        "css_ui_state": {"h1_cl": "black", "drop_color": "black"},
                    }
                    self.files_data = {
                        "b1": _make_queue_entry("b1", p1, "Kindle Book", "Author"),
                        "b2": _make_queue_entry("b2", p2, "reMarkable Dev Book", "Author"),
                        "b3": _make_queue_entry("b3", p3, "reMarkable Preset Book", "Author"),
                    }
                    self.files_data["b2"]["overrides"]["device_profile"] = "remarkable"
                    self.files_data["b3"]["overrides"]["style_preset"] = "reMarkable Paper Pro (2024)"

                def is_email_auto_send_ready(self):
                    return False

                def _get_title_style_params(self):
                    return {"h1_sz": "150%", "h1_cl": "black", "h1_al": "center"}

                def save_visual_css(self, show_alert=False):
                    pass

                def update_fbc_config_file(self):
                    with open(self.fbc_config_path, "w", encoding="utf-8") as f:
                        f.write("version: 1\ndocument: {}\n")

                def _set_item_status(self, item_id, status_code, error_msg=""):
                    self.files_data[item_id]["status"] = status_code

                def _set_item_outputs(self, item_id, paths):
                    pass

                def _flush_table_filter_refresh(self):
                    pass

            host = FakeHost()
            orig_settings = dict(host.app_settings)

            with (
                patch("ui.controllers.conversion_controller.ConversionWorker", FakeWorker),
                patch("ui.controllers.conversion_controller.ConversionProgressDialog", FakeDialog),
                patch("ui.controllers.conversion_controller.update_fbc_config_file"),
                patch("ui.controllers.conversion_controller.show_conversion_summary_dialog", return_value=False),
            ):
                res = host._run_conversion(list(host.files_data.values()), debug=False, show_summary_on_success=True)

            self.assertTrue(res["ok"])
            self.assertEqual(len(recorded_runs), 3)

            # Группа 0: глобальный Kindle Scribe (b1)
            self.assertEqual(recorded_runs[0]["item_ids"], ["b1"])
            self.assertEqual(recorded_runs[0]["format"], "kfx")
            self.assertEqual(recorded_runs[0]["title_style_params"]["h1_cl"], "black")

            # Группа 1: только device_profile="remarkable" (b2) -> цветной PDF + reMarkable CSS + красный h1_cl
            self.assertEqual(recorded_runs[1]["item_ids"], ["b2"])
            self.assertEqual(recorded_runs[1]["format"], "pdf")
            self.assertEqual(recorded_runs[1]["app_settings"]["device_profile"], "remarkable")
            self.assertEqual(recorded_runs[1]["app_settings"]["grayscale"], "none")
            self.assertEqual(recorded_runs[1]["app_settings"]["image_color_profile"], "eink_gallery3")
            self.assertEqual(recorded_runs[1]["title_style_params"]["h1_cl"], "red")
            self.assertIn("color: red", recorded_runs[1]["ovr_css_text"])
            self.assertFalse(os.path.exists(recorded_runs[1]["cfg"]))

            # Группа 2: только style_preset="reMarkable Paper Pro (2024)" (b3) -> не затирается базовым Kindle
            self.assertEqual(recorded_runs[2]["item_ids"], ["b3"])
            self.assertEqual(recorded_runs[2]["format"], "pdf")
            self.assertEqual(recorded_runs[2]["app_settings"]["device_profile"], "remarkable")
            self.assertEqual(recorded_runs[2]["app_settings"]["grayscale"], "none")
            self.assertEqual(recorded_runs[2]["title_style_params"]["h1_cl"], "red")
            self.assertIn("color: red", recorded_runs[2]["ovr_css_text"])
            self.assertFalse(os.path.exists(recorded_runs[2]["cfg"]))

            self.assertEqual(host.app_settings, orig_settings)

    def test_grouped_conversion_summary_lists_unique_formats_and_passes_base_dir(self):
        from core.i18n import LOCALE
        from ui.controllers.conversion_controller import ConversionController

        init_locale(os.path.join(_ROOT, "locales"), os.path.join(_ROOT, "locales"))
        LOCALE.set_language("ru")

        with tempfile.TemporaryDirectory() as tmp:
            p1 = os.path.join(tmp, "b1.fb2")
            p2 = os.path.join(tmp, "b2.fb2")
            for p in (p1, p2):
                with open(p, "w", encoding="utf-8") as f:
                    f.write("<FictionBook/>")
            cfg_path = os.path.join(tmp, "fbc.toml")
            css_path = os.path.join(tmp, "default.css")
            with open(css_path, "w", encoding="utf-8") as f:
                f.write("p { margin: 0; }\n")

            class DummySignal:
                def __init__(self):
                    self._cbs = []

                def connect(self, cb):
                    self._cbs.append(cb)

                def disconnect(self):
                    self._cbs.clear()

                def emit(self, *args):
                    for cb in list(self._cbs):
                        cb(*args)

            class FakeWorker:
                def __init__(self, *, items, selected_format, fbc_config, **kwargs):
                    self.fbc_config = fbc_config
                    self.selected_format = selected_format
                    self.items = items
                    self.skipped_count = 0
                    self.convert_progress = DummySignal()
                    self.email_progress = DummySignal()
                    self.item_status = DummySignal()
                    self.item_outputs = DummySignal()
                    self.finished_all = DummySignal()

                def isRunning(self):
                    return False

                def cancel(self):
                    pass

                def deleteLater(self):
                    pass

                def start(self):
                    self.finished_all.emit(len(self.items), [it["path"] for it in self.items], [], "", False, [])

            class FakeDialog:
                def __init__(self, *a, **kw):
                    self.cancel_requested = DummySignal()
                    self._cancelling = False

                def exec(self):
                    return 0

                def update_conversion(self, *a, **kw):
                    pass

                def update_email(self, *a, **kw):
                    pass

                def update_secondary(self, *a, **kw):
                    pass

                def finish_and_close(self):
                    pass

                def deleteLater(self):
                    pass

            fake_fbc = os.path.join(tmp, "fbc")
            with open(fake_fbc, "w", encoding="utf-8") as f:
                f.write("")

            class FakeHost(ConversionController):
                def __init__(self):
                    self.fbc_cmd = fake_fbc
                    self.fbc_config_path = cfg_path
                    self.css_path = css_path
                    self.base_dir = tmp
                    self.fonts_dir = tmp
                    self.presets_dir = tmp
                    self.app_name = "Versto"
                    self.app_version = "3.1.0"
                    self.app_settings = {
                        "device_profile": "kindle",
                        "output_format": "kfx",
                        "active_user_preset": "",
                        "save_mode": "source",
                        "custom_output_dir": "",
                        "skip_existing": "false",
                        "workers": "1",
                    }
                    self.files_data = {
                        "b1": _make_queue_entry("b1", p1, "Book 1", "Author"),
                        "b2": _make_queue_entry("b2", p2, "Book 2", "Author"),
                    }
                    self.files_data["b2"]["overrides"]["output_format"] = "epub3"

                def is_email_auto_send_ready(self):
                    return False

                def _get_title_style_params(self):
                    return {}

                def save_visual_css(self, show_alert=False):
                    pass

                def update_fbc_config_file(self):
                    with open(self.fbc_config_path, "w", encoding="utf-8") as f:
                        f.write("version: 1\ndocument: {}\n")

                def _set_item_status(self, item_id, status_code, error_msg=""):
                    self.files_data[item_id]["status"] = status_code

                def _set_item_outputs(self, item_id, paths):
                    pass

                def _flush_table_filter_refresh(self):
                    pass

            host = FakeHost()
            with (
                patch("ui.controllers.conversion_controller.ConversionWorker", FakeWorker),
                patch("ui.controllers.conversion_controller.ConversionProgressDialog", FakeDialog),
                patch("ui.controllers.conversion_controller.update_fbc_config_file") as mock_update_cfg,
                patch(
                    "ui.controllers.conversion_controller.show_conversion_summary_dialog",
                    return_value=False,
                ) as mock_summary,
            ):
                res = host._run_conversion(list(host.files_data.values()), debug=False, show_summary_on_success=True)

            self.assertTrue(res["ok"])
            self.assertEqual(mock_update_cfg.call_count, 1)
            self.assertEqual(mock_update_cfg.call_args.kwargs.get("bundle_dir"), tmp)
            self.assertEqual(mock_summary.call_count, 1)
            summary_text = mock_summary.call_args.args[2]
            self.assertIn("KFX, EPUB3", summary_text)


if __name__ == "__main__":
    unittest.main()
