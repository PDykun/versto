"""Юнит-тесты общих хелперов хромировки Библиотеки (ui/widgets/library_chrome.py)."""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QTextBrowser,
    QWidget,
)

from ui.widgets import (
    create_book_details_card,
    create_library_action_bar,
    create_source_header_card,
)


def _ensure_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _layout_widgets(layout) -> list[QWidget]:
    widgets: list[QWidget] = []
    for idx in range(layout.count()):
        item = layout.itemAt(idx)
        w = item.widget() if item is not None else None
        if w is not None:
            widgets.append(w)
    return widgets


class TestLibraryChrome(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = _ensure_qapp()
        from core.i18n import LOCALE, init_locale

        repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        locales_dir = os.path.join(repo_root, "locales")
        init_locale(locales_dir, locales_dir)
        LOCALE.set_language("ru")

    def tearDown(self):
        self._app.processEvents()

    def test_source_header_card_two_rows_and_optional_extra_rows(self):
        title = QLabel("LitRes")
        sync_btn = QPushButton("Sync")
        opds_btn = QPushButton("OPDS")
        edit_btn = QPushButton("Edit")
        status = QLabel("Synced")
        progress = QProgressBar()
        cancel_btn = QPushButton("Cancel")
        extra_lbl = QLabel("Path: /books/lib.inpx")
        extra_layout = QHBoxLayout()
        extra_layout.addWidget(extra_lbl)

        card, card_lay = create_source_header_card(
            title,
            status,
            right_widgets=[sync_btn, None, opds_btn, edit_btn],
            progress_widget=progress,
            status_trailing_widgets=[cancel_btn, None],
            extra_rows=[extra_layout, None],
        )
        try:
            self.assertEqual(card.objectName(), "SectionCard")
            self.assertEqual(card_lay.count(), 3)
            m = card_lay.contentsMargins()
            self.assertEqual((m.left(), m.top(), m.right(), m.bottom()), (12, 8, 12, 8))
            self.assertEqual(card_lay.spacing(), 4)

            top_row = card_lay.itemAt(0).layout()
            self.assertEqual(_layout_widgets(top_row), [title, sync_btn, opds_btn, edit_btn])

            mid_row = card_lay.itemAt(1).layout()
            self.assertIs(mid_row, extra_layout)

            status_row = card_lay.itemAt(2).layout()
            self.assertEqual(_layout_widgets(status_row), [status, progress, cancel_btn])
        finally:
            card.deleteLater()
            self._app.processEvents()

    def test_library_action_bar_slot_order_and_visibility_invariance(self):
        btn_reader = QPushButton("To Reader")
        btn_conv = QPushButton("To Converter")
        btn_download = QPushButton("Download")
        btn_clear = QPushButton("Clear")
        info_lbl = QLabel("42 books")
        pill_filter = QPushButton("On Reader")

        bar, lay = create_library_action_bar(
            primary_widgets=[btn_reader, btn_conv, btn_download],
            secondary_widgets=[btn_clear, None],
            info_widget=info_lbl,
            trailing_widgets=[pill_filter],
        )
        try:
            self.assertEqual(bar.objectName(), "LibraryActionBar")
            # 3 primary + 1 secondary + 1 stretch + 1 info + 1 trailing = 7 layout items
            self.assertEqual(lay.count(), 7)
            self.assertIs(lay.itemAt(0).widget(), btn_reader)
            self.assertIs(lay.itemAt(1).widget(), btn_conv)
            self.assertIs(lay.itemAt(2).widget(), btn_download)
            self.assertIs(lay.itemAt(3).widget(), btn_clear)
            self.assertIsNotNone(lay.itemAt(4).spacerItem())
            self.assertIs(lay.itemAt(5).widget(), info_lbl)
            self.assertIs(lay.itemAt(6).widget(), pill_filter)

            # Скрытие опциональных кнопок не нарушает порядок оставшихся слотов
            btn_download.setVisible(False)
            btn_clear.setVisible(False)
            bar.resize(900, 36)
            bar.show()
            self._app.processEvents()

            self.assertLess(btn_reader.x(), btn_conv.x())
            self.assertLess(btn_conv.x(), info_lbl.x())
            self.assertLess(info_lbl.x(), pill_filter.x())
        finally:
            bar.close()
            bar.deleteLater()
            self._app.processEvents()

    def test_book_details_card_structure(self):
        tracker = QWidget()
        details = QTextBrowser()
        cover = QLabel("Cover")

        card, card_lay = create_book_details_card(
            details,
            tracker_bar=tracker,
            cover_widget=cover,
        )
        try:
            self.assertEqual(card.objectName(), "SectionCard")
            self.assertEqual(card_lay.count(), 2)
            m = card_lay.contentsMargins()
            self.assertEqual((m.left(), m.top(), m.right(), m.bottom()), (12, 10, 12, 10))
            self.assertEqual(card_lay.spacing(), 12)

            left_col = card_lay.itemAt(0).layout()
            self.assertEqual(_layout_widgets(left_col), [tracker, details])
            self.assertIs(card_lay.itemAt(1).widget(), cover)
        finally:
            card.deleteLater()
            self._app.processEvents()

    def test_book_details_card_without_optional_widgets(self):
        details = QTextBrowser()
        card, card_lay = create_book_details_card(details)
        try:
            self.assertEqual(card.objectName(), "SectionCard")
            self.assertEqual(card_lay.count(), 1)
            left_col = card_lay.itemAt(0).layout()
            self.assertEqual(_layout_widgets(left_col), [details])
        finally:
            card.deleteLater()
            self._app.processEvents()

    def test_inpx_page_uses_unified_header_and_above_table_action_bar(self):
        from ui.pages.library_page import LIB_SOURCE_VIEW_LOCAL, build_library_page
        from ui.pages.refs import WindowViews

        class _DummyWin:
            app_settings = {}

            def __getattr__(self, _name):
                return lambda *a, **kw: None

        win = _DummyWin()
        page = QWidget()
        try:
            win.views = WindowViews(library=build_library_page(win, page))
            win.views.library.lib_source_stack.setCurrentIndex(LIB_SOURCE_VIEW_LOCAL)
            page.resize(1100, 720)
            page.show()
            self._app.processEvents()

            # Боковая колонка источников скрыта (Вариант A: выбор источника перенесён в BannerCard)
            self.assertTrue(win.views.library.lib_source_rail.isHidden())

            # Шапка INPX: 2-строчная BannerCard с переключателем источника слева и единым порядком кнопок справа
            hdr_card = win.views.library.lbl_lib_source_title.parentWidget()
            self.assertEqual(hdr_card.objectName(), "BannerCard")
            self.assertEqual(hdr_card.layout().count(), 2)
            top_row = hdr_card.layout().itemAt(0).layout()
            source_bar = win.views.library.lib_source_combo.parentWidget()
            self.assertEqual(
                _layout_widgets(source_bar.layout()),
                [win.views.library.lib_source_combo, win.views.library.lib_banner_add_btn, win.views.library.lib_banner_io_btn],
            )
            self.assertEqual(
                _layout_widgets(top_row),
                [
                    source_bar,
                    win.views.library.btn_lib_reindex,
                    win.views.library.btn_lib_lan_opds,
                    win.views.library.btn_lib_edit_inpx,
                    win.views.library.btn_lib_delete_inpx,
                ],
            )
            self.assertEqual(win.views.library.btn_lib_reindex.objectName(), "AccentButton")
            self.assertNotIn("btn_lib_choose_inpx", win.__dict__)
            self.assertTrue(win.views.library.lib_inpx_path_edit.isHidden())
            self.assertTrue(win.views.library.lbl_lib_source_title.isHidden())

            # Контекстная панель выделения SelectionBar над таблицей (скрыта по умолчанию)
            self.assertEqual(win.views.library.lib_action_bar.objectName(), "SelectionBar")
            self.assertTrue(win.views.library.lib_action_bar.isHidden())
            act_lay = win.views.library.lib_action_bar.layout()
            self.assertEqual(
                _layout_widgets(act_lay),
                [
                    win.views.library.lbl_lib_sel_count,
                    win.views.library.btn_lib_send_to_reader,
                    win.views.library.btn_lib_add_to_converter,
                    win.views.library.btn_lib_clear_checks,
                ],
            )
            self.assertEqual(win.views.library.btn_lib_send_to_reader.objectName(), "AccentButton")
            self.assertEqual(win.views.library.btn_lib_add_to_converter.objectName(), "SecondaryButton")
            win.views.library.lib_action_bar.setVisible(True)
            self._app.processEvents()
            # Панель действий расположена строго выше таблицы книг, инспектор — справа (280 px, обложка 160x214)
            self.assertLess(win.views.library.lib_action_bar.y(), win.views.library.lib_book_tree.y())
            self.assertEqual(win.views.library.lib_inspector_panel.objectName(), "ConverterInspectorPanel")
            self.assertEqual(win.views.library.lib_inspector_panel.width(), 280)
            self.assertEqual((win.views.library.lib_book_cover.width(), win.views.library.lib_book_cover.height()), (160, 214))
            self.assertEqual(win.views.library.lib_inspector_panel.parentWidget().objectName(), "SectionCard")
        finally:
            page.close()
            page.deleteLater()
            self._app.processEvents()

    def test_online_and_local_folder_view_matches_inpx_header_and_above_table_action_bar(self):
        from ui.pages.library_page import LIB_SOURCE_VIEW_ONLINE, build_library_page
        from ui.pages.refs import WindowViews

        class _DummyWin:
            app_settings = {}

            def __getattr__(self, _name):
                return lambda *a, **kw: None

        win = _DummyWin()
        page = QWidget()
        try:
            win.views = WindowViews(library=build_library_page(win, page))
            win.views.library.lib_source_stack.setCurrentIndex(LIB_SOURCE_VIEW_ONLINE)
            page.resize(1100, 720)
            page.show()
            self._app.processEvents()

            # Шапка онлайн/локальной папки: 2-строчная BannerCard с переключателем источника и тем же порядком кнопок справа
            hdr_card = win.views.library.online_lib_title_lbl.parentWidget()
            self.assertEqual(hdr_card.objectName(), "BannerCard")
            self.assertEqual(hdr_card.layout().count(), 2)
            top_row = hdr_card.layout().itemAt(0).layout()
            source_bar = win.views.library.online_lib_source_combo.parentWidget()
            self.assertEqual(
                _layout_widgets(source_bar.layout()),
                [win.views.library.online_lib_source_combo, win.views.library.online_lib_banner_add_btn, win.views.library.online_lib_banner_io_btn],
            )
            self.assertEqual(
                _layout_widgets(top_row),
                [
                    source_bar,
                    win.views.library.online_lib_sync_btn,
                    win.views.library.online_lib_folder_btn,
                    win.views.library.online_lib_lan_opds_btn,
                    win.views.library.online_lib_edit_btn,
                    win.views.library.online_lib_delete_btn,
                ],
            )
            self.assertEqual(win.views.library.online_lib_sync_btn.objectName(), "AccentButton")
            self.assertTrue(win.views.library.online_lib_title_lbl.isHidden())
            self.assertEqual(win.views.library.online_lib_search_edit.minimumWidth(), 180)

            # Контекстная панель выделения SelectionBar над таблицей (скрыта по умолчанию)
            self.assertEqual(win.views.library.online_lib_action_bar.objectName(), "SelectionBar")
            self.assertTrue(win.views.library.online_lib_action_bar.isHidden())
            act_lay = win.views.library.online_lib_action_bar.layout()
            self.assertEqual(
                _layout_widgets(act_lay),
                [
                    win.views.library.lbl_online_sel_count,
                    win.views.library.online_lib_send_reader_btn,
                    win.views.library.online_lib_add_conv_btn,
                    win.views.library.online_lib_download_sel_btn,
                    win.views.library.online_lib_delete_books_btn,
                    win.views.library.online_lib_clear_checks_btn,
                ],
            )
            self.assertEqual(win.views.library.online_lib_send_reader_btn.objectName(), "AccentButton")
            self.assertEqual(win.views.library.online_lib_add_conv_btn.objectName(), "SecondaryButton")
            win.views.library.online_lib_action_bar.setVisible(True)
            self._app.processEvents()
            # Панель действий расположена строго выше таблицы книг, инспектор — справа (280 px, обложка 160x214)
            self.assertLess(win.views.library.online_lib_action_bar.y(), win.views.library.online_lib_tree.y())
            self.assertEqual(win.views.library.online_lib_inspector_panel.objectName(), "ConverterInspectorPanel")
            self.assertEqual(win.views.library.online_lib_inspector_panel.width(), 280)
            self.assertEqual((win.views.library.online_lib_book_cover.width(), win.views.library.online_lib_book_cover.height()), (160, 214))
            self.assertEqual(win.views.library.online_lib_inspector_panel.parentWidget().objectName(), "SectionCard")
        finally:
            page.close()
            page.deleteLater()
            self._app.processEvents()

    def test_converter_page_aligns_selection_bar_above_table_and_secondary_buttons(self):
        from PyQt6.QtCore import QObject

        from ui.pages.converter_page import build_converter_page

        class _DummyWin(QObject):
            app_settings = {}

            def __getattr__(self, _name):
                return lambda *a, **kw: None

        win = _DummyWin()
        page = QWidget()
        try:
            from ui.pages.refs import WindowViews

            win.views = WindowViews(converter=build_converter_page(win, page))
            win.views.converter.selection_action_bar.setVisible(True)
            page.resize(1100, 720)
            page.show()
            self._app.processEvents()

            self.assertEqual(win.views.converter.btn_convert.objectName(), "AccentButton")
            self.assertEqual(win.views.converter.btn_sync_device.objectName(), "SecondaryButton")
            self.assertEqual(win.views.converter.btn_lan_server.objectName(), "SecondaryButton")
            # Контекстная панель действий над выделенными книгами находится строго выше очереди (карточки/таблица)
            self.assertLess(win.views.converter.selection_action_bar.y(), win.views.converter.converter_queue_stack.y())
        finally:
            page.close()
            page.deleteLater()
            win.deleteLater()
            self._app.processEvents()


    def test_inpx_compact_mode_selector_and_filters_popover(self):
        from ui.controllers.library_tree_view import LibraryTreeViewMixin
        from ui.pages.library_page import LIB_SOURCE_VIEW_LOCAL, build_library_page
        from ui.pages.refs import WindowViews

        class _DummyInpxWin(LibraryTreeViewMixin):
            app_settings = {}

            def __init__(self):
                self.lang_changed_calls = 0
                self.tracker_changed_calls = 0
                self._lib_current_raw_books = None

            def on_library_lang_or_del_changed(self):
                self.lang_changed_calls += 1
                self._update_library_filters_badge()

            def on_library_tracker_filter_changed(self):
                self.tracker_changed_calls += 1
                self._update_library_filters_badge()

            def __getattr__(self, _name):
                return lambda *a, **kw: None

        win = _DummyInpxWin()
        page = QWidget()
        try:
            win.views = WindowViews(library=build_library_page(win, page))
            win.views.library.lib_source_stack.setCurrentIndex(LIB_SOURCE_VIEW_LOCAL)
            page.resize(1100, 720)
            page.show()
            self._app.processEvents()

            # Левая панель расширена, переключатель режимов — компактный сегментированный
            self.assertGreaterEqual(win.views.library.lib_left_panel.minimumWidth(), 242)
            self.assertTrue(win.views.library.lib_mode_selector._compact)
            self.assertTrue(win.views.library.lib_mode_selector._buttons["authors"].property("compact"))

            # При появлении 5-й вкладки «Сборники» (FLibrary / lib.rus.ec) левая панель расширяется без обрезки текста
            win.views.library.lib_mode_selector.set_option_visible("compilations", True)
            win._sync_library_left_panel_width()
            self._app.processEvents()
            for key, btn in win.views.library.lib_mode_selector._buttons.items():
                if not btn.isHidden():
                    self.assertGreaterEqual(
                        btn.width(),
                        btn.sizeHint().width(),
                        f"Tab {key!r} clipped: width={btn.width()} < sizeHint={btn.sizeHint().width()}",
                    )
            # Колонка 0 («Название») в дереве книг не схлопывается при 5 вкладках и наличии инспектора
            self.assertGreaterEqual(win.views.library.lib_book_tree.columnWidth(0), 200)

            # Поповер фильтров содержит все 4 контрола, кнопка «Фильтры» с бейджем в строке фильтров
            self.assertEqual(win.views.library.lib_filters_popover.objectName(), "LibraryFiltersPopover")
            self.assertEqual(win.views.library.btn_lib_filters.badge_count, 0)
            self.assertFalse(win.views.library.btn_lib_filters_reset.isEnabled())
            self.assertTrue(win.views.library.lib_filters_popover.isAncestorOf(win.views.library.lib_lang_combo))
            self.assertTrue(win.views.library.lib_filters_popover.isAncestorOf(win.views.library.lib_status_filter_combo))
            self.assertTrue(win.views.library.lib_filters_popover.isAncestorOf(win.views.library.lib_shelf_filter_combo))
            self.assertTrue(win.views.library.lib_filters_popover.isAncestorOf(win.views.library.chk_lib_hide_deleted))

            # Изменение фильтров обновляет счётчик бейджа и активирует кнопку сброса
            win.views.library.lib_lang_combo.addItem("RU", "ru")
            win.views.library.lib_lang_combo.setCurrentIndex(win.views.library.lib_lang_combo.findData("ru"))
            win.views.library.lib_status_filter_combo.setCurrentIndex(win.views.library.lib_status_filter_combo.findData("unread"))
            win.views.library.chk_lib_hide_deleted.setChecked(False)
            self.assertEqual(win.views.library.btn_lib_filters.badge_count, 3)
            self.assertTrue(win.views.library.btn_lib_filters_reset.isEnabled())

            # Сброс возвращает значения по умолчанию и обнуляет бейдж
            win._reset_library_filters()
            self.assertEqual(win.views.library.lib_lang_combo.currentData(), "all")
            self.assertEqual(win.views.library.lib_status_filter_combo.currentData(), "all")
            self.assertTrue(win.views.library.chk_lib_hide_deleted.isChecked())
            self.assertEqual(win.views.library.btn_lib_filters.badge_count, 0)
            self.assertFalse(win.views.library.btn_lib_filters_reset.isEnabled())
        finally:
            win.views.library.lib_filters_popover.close()
            page.close()
            page.deleteLater()
            self._app.processEvents()


if __name__ == "__main__":
    unittest.main()
