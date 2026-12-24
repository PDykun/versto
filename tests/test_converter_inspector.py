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
            bundled_presets_dir=os.path.join(_ROOT, "presets"),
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


if __name__ == "__main__":
    unittest.main()
