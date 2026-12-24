"""Тесты Фазы 2: глубокое упрощение режима «Базовый» без разрушения настроек «Студии»."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from PyQt6.QtCore import QEvent
from PyQt6.QtWidgets import QApplication, QHeaderView

import versto
from core.config import UI_MODE_BASIC, UI_MODE_STUDIO
from ui.pages.converter_page import BASIC_CONVERTER_HIDDEN_COLUMNS, CONVERTER_COLUMN_KEYS


def _make_sample_book(item_id: str, title: str, *, cover_modified: bool = False) -> dict:
    return {
        "item_id": item_id,
        "path": f"/tmp/{item_id}.fb2",
        "display_name": f"{item_id}.fb2",
        "source_key": f"/tmp/{item_id}.fb2",
        "source_format": "fb2",
        "meta": {
            "last": "Стругацкий",
            "first": "Аркадий",
            "mid": "Натанович",
            "series": "Мир Полудня",
            "num": "1",
            "title": title,
        },
        "cover_bytes": None,
        "cover_mime": None,
        "cover_modified": cover_modified,
        "status": "",
        "status_error": "",
        "warnings": [],
    }


class TestPhase2BasicModeSimplification(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _create_main_window(self):
        with (
            patch.object(versto.TrayWatchController, "init_tray_and_watch"),
            patch.object(versto.ReaderController, "init_reader_monitor"),
            patch.object(versto.UpdatesController, "_ensure_fbc_on_startup"),
            patch.object(versto.UpdatesController, "_schedule_startup_update_check"),
            patch.object(versto.SettingsController, "save_app_settings"),
            patch.object(versto.SettingsController, "update_fbc_config_file"),
        ):
            win = versto.MainWindow()
            win.resize(1380, 880)
            return win

    def setUp(self):
        self.win = self._create_main_window()

    def tearDown(self):
        self.win._force_quit = True
        self.win.close()
        self.win.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def test_converter_basic_mode_columns_non_destructive_and_filter_bar(self):
        # Сохраняем пользовательский выбор скрытых колонок в Студии
        self.win.apply_ui_mode(UI_MODE_STUDIO, save=False)
        self.win.set_converter_hidden_columns(["mid"], save=False)
        self.assertEqual(self.win.app_settings["converter_hidden_columns"], ["mid"])
        self.assertFalse(self.win.views.converter.table.isColumnHidden(CONVERTER_COLUMN_KEYS.index("series")))
        self.assertTrue(self.win.views.converter.table.isColumnHidden(CONVERTER_COLUMN_KEYS.index("mid")))

        # Переходим в Базовый режим
        self.win.apply_ui_mode(UI_MODE_BASIC, save=False)

        # Баннер и строка фильтров упрощены
        self.assertTrue(self.win.views.converter.lbl_banner_profile_info.isHidden())
        self.assertFalse(self.win.views.converter.banner_basic_spacer.isHidden())
        self.assertTrue(self.win.views.converter.btn_lan_server.isHidden())
        self.assertTrue(self.win.views.converter.status_filter_combo.isHidden())
        self.assertTrue(self.win.views.converter.chk_skip_existing.isHidden())
        self.assertTrue(self.win.views.converter.btn_undo.isHidden())
        self.assertTrue(self.win.views.converter.btn_redo.isHidden())
        self.assertFalse(self.win.views.converter.search_edit.isHidden())
        self.assertFalse(self.win.views.converter.lbl_filter_count.isHidden())

        # Таблица в 4 колонки, app_settings["converter_hidden_columns"] не изменён
        for idx, key in enumerate(CONVERTER_COLUMN_KEYS):
            expected_hidden = key in BASIC_CONVERTER_HIDDEN_COLUMNS
            self.assertEqual(self.win.views.converter.table.isColumnHidden(idx), expected_hidden, f"column {key}")
        self.assertEqual(
            self.win.views.converter.table.horizontalHeader().sectionResizeMode(6),
            QHeaderView.ResizeMode.Stretch,
        )
        self.assertEqual(self.win.app_settings["converter_hidden_columns"], ["mid"])

        # Возврат в Студию восстанавливает сохранённые колонки и режим ширины
        self.win.apply_ui_mode(UI_MODE_STUDIO, save=False)
        self.assertFalse(self.win.views.converter.lbl_banner_profile_info.isHidden())
        self.assertTrue(self.win.views.converter.banner_basic_spacer.isHidden())
        self.assertFalse(self.win.views.converter.status_filter_combo.isHidden())
        self.assertFalse(self.win.views.converter.chk_skip_existing.isHidden())
        self.assertFalse(self.win.views.converter.btn_undo.isHidden())
        self.assertFalse(self.win.views.converter.btn_redo.isHidden())
        self.assertFalse(self.win.views.converter.table.isColumnHidden(CONVERTER_COLUMN_KEYS.index("series")))
        self.assertTrue(self.win.views.converter.table.isColumnHidden(CONVERTER_COLUMN_KEYS.index("mid")))
        self.assertEqual(
            self.win.views.converter.table.horizontalHeader().sectionResizeMode(6),
            QHeaderView.ResizeMode.Interactive,
        )

    def test_converter_cover_panel_and_selection_bar_in_basic_vs_studio(self):
        self.win.apply_ui_mode(UI_MODE_BASIC, save=False)

        # Пустая очередь в Базовом: панель обложки скрыта
        self.assertEqual(self.win.views.converter.table.rowCount(), 0)
        self.assertTrue(self.win.views.converter.converter_cover_panel.isHidden())

        # Добавляем 2 книги
        self.win.files_data["b1"] = _make_sample_book("b1", "Пикник на обочине", cover_modified=False)
        self.win.files_data["b2"] = _make_sample_book("b2", "Трудно быть богом", cover_modified=True)
        self.win._repopulate_table_from_files_data(selected_id="b1")
        self.win.on_table_selection_changed()

        # Панель обложки появилась, Studio-кнопки скрыты, reset скрыт (обложка не изменена)
        self.assertFalse(self.win.views.converter.converter_cover_panel.isHidden())
        self.assertFalse(self.win.views.converter.btn_replace_cover.isHidden())
        self.assertFalse(self.win.views.converter.btn_lookup_online.isHidden())
        self.assertTrue(self.win.views.converter.btn_cover_studio.isHidden())
        self.assertTrue(self.win.views.converter.btn_reset_cover.isHidden())

        # Панель выделения в Базовом: только Edit и Remove
        self.assertFalse(self.win.views.converter.selection_action_bar.isHidden())
        self.assertFalse(self.win.views.converter.btn_sel_edit.isHidden())
        self.assertFalse(self.win.views.converter.btn_sel_remove.isHidden())
        self.assertTrue(self.win.views.converter.btn_sel_inspect.isHidden())
        self.assertTrue(self.win.views.converter.btn_sel_ai.isHidden())
        self.assertTrue(self.win.views.converter.btn_sel_omnibus.isHidden())
        self.assertTrue(self.win.views.converter.btn_sel_more.isHidden())

        # Выбираем книгу с изменённой обложкой — кнопка reset появляется
        self.win.views.converter.table.selectRow(1)
        self.win.on_table_selection_changed()
        self.assertFalse(self.win.views.converter.btn_reset_cover.isHidden())

        # В Студии все кнопки обложки и панели выделения возвращаются
        self.win.apply_ui_mode(UI_MODE_STUDIO, save=False)
        self.assertFalse(self.win.views.converter.converter_cover_panel.isHidden())
        self.assertFalse(self.win.views.converter.btn_cover_studio.isHidden())
        self.assertFalse(self.win.views.converter.btn_reset_cover.isHidden())
        self.assertFalse(self.win.views.converter.btn_sel_inspect.isHidden())
        self.assertFalse(self.win.views.converter.btn_sel_ai.isHidden())
        self.assertFalse(self.win.views.converter.btn_sel_more.isHidden())

    def test_styles_basic_mode_3_cards_and_studio_hint_button(self):
        css_v = self.win.views.css
        self.win.apply_ui_mode(UI_MODE_BASIC, save=False)

        self.assertFalse(css_v.css_fonts_card.isHidden())
        self.assertFalse(css_v.css_headings_card.isHidden())
        self.assertFalse(css_v.css_body_card.isHidden())
        self.assertTrue(css_v.css_extra_card.isHidden())
        self.assertTrue(css_v.css_images_card.isHidden())
        self.assertTrue(css_v.css_vignettes_card.isHidden())
        self.assertTrue(css_v.css_code_card.isHidden())
        self.assertTrue(css_v.styles_center_tabs._buttons["css"].isHidden())
        self.assertFalse(css_v.css_basic_studio_hint_card.isHidden())

        # Если вкладка CSS была активной перед переключением в Базовый — откатываемся на «Базовые»
        self.win.apply_ui_mode(UI_MODE_STUDIO, save=False)
        self.assertFalse(css_v.styles_center_tabs._buttons["css"].isHidden())
        css_v.styles_center_tabs.set("css")
        self.win.on_styles_center_tab_changed("css")
        self.assertEqual(css_v.styles_center_stack.currentIndex(), 2)
        self.win.apply_ui_mode(UI_MODE_BASIC, save=False)
        self.assertTrue(css_v.styles_center_tabs._buttons["css"].isHidden())
        self.assertEqual(css_v.styles_center_tabs.get(), "basic")
        self.assertEqual(css_v.styles_center_stack.currentIndex(), 0)

        # Клик по кнопке перехода в Студию открывает все 7 карточек и возвращает вкладку CSS
        with patch.object(self.win.settings_controller, "save_app_settings"):
            css_v.btn_css_switch_studio.click()
        self.assertEqual(self.win.app_settings["ui_mode"], UI_MODE_STUDIO)
        self.assertFalse(css_v.styles_center_tabs._buttons["css"].isHidden())
        for attr in (
            "css_fonts_card",
            "css_headings_card",
            "css_body_card",
            "css_extra_card",
            "css_images_card",
            "css_vignettes_card",
            "css_code_card",
        ):
            self.assertFalse(getattr(css_v, attr).isHidden(), attr)
        self.assertTrue(css_v.css_basic_studio_hint_card.isHidden())

    def test_settings_basic_mode_5_categories_and_studio_button(self):
        self.win.apply_ui_mode(UI_MODE_BASIC, save=False)

        visible_cats = {k for k, btn in self.win.views.settings.settings_cat_buttons.items() if not btn.isHidden()}
        self.assertEqual(visible_cats, {"general", "format", "delivery", "clipper", "library"})
        self.assertFalse(self.win.views.settings.btn_settings_switch_studio.isHidden())

        # В категории format карточка расширенных параметров скрыта в Базовом
        self.win.select_settings_category("format")
        format_cards = [c for c in self.win.views.settings.settings_cards if c["category"] == "format"]
        adv_cards = [c for c in format_cards if c.get("studio_only")]
        self.assertEqual(len(adv_cards), 1)
        self.assertTrue(adv_cards[0]["card"].isHidden())

        # Клик по кнопке внизу сайдбара переключает в Студию и показывает все 9 категорий + adv_card
        with patch.object(self.win.settings_controller, "save_app_settings"):
            self.win.views.settings.btn_settings_switch_studio.click()
        self.assertEqual(self.win.app_settings["ui_mode"], UI_MODE_STUDIO)
        self.assertTrue(self.win.views.settings.btn_settings_switch_studio.isHidden())
        visible_cats_studio = {k for k, btn in self.win.views.settings.settings_cat_buttons.items() if not btn.isHidden()}
        self.assertEqual(len(visible_cats_studio), 9)
        self.assertFalse(adv_cards[0]["card"].isHidden())

    def test_polish_pass_fixes(self):
        from ui.pages import PAGE_CONVERTER_INDEX, PAGE_STYLES_INDEX

        self.win.apply_ui_mode(UI_MODE_BASIC, save=False)
        self.win.show()
        self.app.processEvents()

        # 1. Кнопка «Очистить» неактивна при пустой очереди и активна при заполненной
        self.win.files_data.clear()
        self.win.views.converter.table.setRowCount(0)
        self.win.apply_table_filter()
        self.assertFalse(self.win.views.converter.btn_clear.isEnabled())

        self.win.files_data["b1"] = _make_sample_book("b1", "Пикник на обочине")
        self.win.files_data["b2"] = _make_sample_book("b2", "Трудно быть богом")
        self.win._repopulate_table_from_files_data(selected_id="b1")
        self.win.apply_table_filter()
        self.win.update_header_status()
        self.app.processEvents()
        self.assertTrue(self.win.views.converter.btn_clear.isEnabled())

        # 2. Пустая обложка показывает текст-заглушку, а не пустой прямоугольник
        self.win.views.converter.table.selectRow(0)
        self.win.on_table_selection_changed()
        self.assertTrue(bool(self.win.views.converter.cover_preview_lbl.text().strip()))
        self.assertTrue(self.win.views.converter.cover_preview_lbl.wordWrap())

        # 3. Активная кнопка «Конвертер» в Activity Rail показывает бейдж без обрезания
        nav_btn = self.win.nav_buttons[PAGE_CONVERTER_INDEX]
        self.assertEqual(nav_btn.badge_count, 2)
        self.assertEqual(nav_btn.width(), 68)
        self.assertEqual(nav_btn.height(), 56)
        self.assertFalse(nav_btn.grab().isNull())

        # 4. ColorPickerWidget на вкладке «Стили» шире и сбрасывает курсор в 0
        css_v = self.win.views.css
        css_v.preview_book_combo.clear()
        css_v.preview_book_combo.addItem("Стругацкий — Пикник на обочине", "b1")
        css_v.preview_book_combo.setVisible(True)
        with patch.object(self.win, "refresh_preview"):
            self.win.switch_page(PAGE_STYLES_INDEX)
            self.app.processEvents()
        self.assertGreaterEqual(css_v.h1_cl_cb.combo.minimumWidth(), 106)
        self.assertEqual(css_v.h1_cl_cb.combo.lineEdit().cursorPosition(), 0)

        # 5. Переключатель «Книга | Образец» не сжимается ниже sizeHint
        sel = css_v.preview_mode_selector
        self.assertGreaterEqual(sel.width(), sel.sizeHint().width())
        for btn in sel._buttons.values():
            self.assertGreaterEqual(btn.width(), btn.sizeHint().width())


if __name__ == "__main__":
    unittest.main()
