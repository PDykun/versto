"""Тесты группированного карточного вида очереди Конвертера и переключателя Карточки/Таблица (Этап 3)."""

import json
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QBuffer, QIODevice, QObject, QPoint, QRect, Qt
from PyQt6.QtGui import QColor, QImage, QPainter, QPixmap
from PyQt6.QtWidgets import QApplication, QStyle, QStyleOptionViewItem, QWidget

from core.i18n import LOCALE, init_locale
from core.queue_services import (
    build_converter_queue_groups,
    format_file_size_human,
    format_group_book_count,
)
from ui.controllers.queue_table_view import QueueTableViewMixin
from ui.pages.converter_page import build_converter_page
from ui.theme import DEFAULT_THEME_TOKENS, build_theme_qss, refresh_widget_halos
from ui.widgets.converter_queue_cards import (
    ROLE_ITEM_ID,
    ROLE_KIND,
    ConverterQueueCardDelegate,
    ConverterQueueCardsView,
    ConverterQueueModel,
)


def _ensure_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _make_sample_png_bytes() -> bytes:
    img = QImage(40, 60, QImage.Format.Format_ARGB32)
    img.fill(QColor("#3A6EA5"))
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


def _make_book(
    item_id: str,
    title: str,
    *,
    first: str = "Фёдор",
    last: str = "Достоевский",
    series: str = "",
    num: str = "",
    overrides: dict | None = None,
    status: str = "",
    progress: float = 0.0,
    cover_bytes: bytes | None = None,
    file_size: int = 1_250_000,
) -> dict:
    return {
        "item_id": item_id,
        "path": f"/tmp/{item_id}.fb2",
        "display_name": f"{item_id}.fb2",
        "source_format": "fb2",
        "file_size": file_size,
        "meta": {
            "title": title,
            "first": first,
            "mid": "",
            "last": last,
            "series": series,
            "num": num,
            "lang": "ru",
            "annotation": "",
        },
        "overrides": overrides or {},
        "status": status,
        "status_error": "",
        "progress": progress,
        "warnings": [],
        "cover_bytes": cover_bytes,
        "cover_modified": False,
        "converted_outputs": [],
    }


class _DummyConverterHost(QueueTableViewMixin, QObject):
    def __init__(self, app_settings=None):
        super().__init__()
        self.app_settings = dict(app_settings or {"device_profile": "kindle", "output_format": "kfx"})
        self.files_data = {}
        self.presets_dir = ""
        self._table_status_filter = "all"
        self._updating_table_items = False
        self._syncing_cards_selection = False
        self._halos_active = False
        self.watch_table_row_delegate = None
        self.saved_count = 0
        self.actions_log: list[tuple] = []

    def simulate_fbc_target(self, meta, data=None):
        title = (meta or {}).get("title") or "book"
        fmt = self.app_settings.get("output_format", "kfx")
        return f"{title}.{fmt}"

    def save_app_settings(self):
        self.saved_count += 1

    def update_header_status(self):
        pass

    def update_convert_button_text(self):
        pass

    def edit_book_row(self, row, item_id):
        self.actions_log.append(("edit", row, item_id))

    def open_selected_book_in_eink_preview(self):
        self.actions_log.append(("preview",))

    def convert_selected(self, debug=False):
        self.actions_log.append(("convert", debug))

    def _exec_declarative_menu(self, specs, global_pos):
        self.actions_log.append(("menu", len(specs)))

    def __getattr__(self, _name):
        return lambda *a, **kw: None


class TestHeadlessQueueCardsHelpers(unittest.TestCase):
    def test_format_file_size_human_ru_and_en(self):
        self.assertEqual(format_file_size_human(None, "ru"), "")
        self.assertEqual(format_file_size_human(0, "ru"), "")
        self.assertEqual(format_file_size_human(512, "ru"), "512 Б")
        self.assertEqual(format_file_size_human(512, "en"), "512 B")
        self.assertEqual(format_file_size_human(840 * 1024, "ru"), "840 КБ")
        self.assertEqual(format_file_size_human(840 * 1024, "en"), "840 KB")
        self.assertEqual(format_file_size_human(int(1.2 * 1024 * 1024), "ru"), "1.2 МБ")
        self.assertEqual(format_file_size_human(int(1.2 * 1024 * 1024), "en"), "1.2 MB")

    def test_format_group_book_count_declensions(self):
        self.assertEqual(format_group_book_count(1, "ru"), "1 книга")
        self.assertEqual(format_group_book_count(2, "ru"), "2 книги")
        self.assertEqual(format_group_book_count(3, "ru"), "3 книги")
        self.assertEqual(format_group_book_count(5, "ru"), "5 книг")
        self.assertEqual(format_group_book_count(11, "ru"), "11 книг")
        self.assertEqual(format_group_book_count(21, "ru"), "21 книга")
        self.assertEqual(format_group_book_count(22, "ru"), "22 книги")
        self.assertEqual(format_group_book_count(1, "en"), "1 book")
        self.assertEqual(format_group_book_count(3, "en"), "3 books")

    def test_build_converter_queue_groups_preserves_order_and_splits_overrides(self):
        settings = {"device_profile": "kindle", "output_format": "kfx"}
        b1 = _make_book("b1", "Преступление и наказание")
        b2 = _make_book("b2", "Дюна", overrides={"device_profile": "kobo", "output_format": "kepub"})
        b3 = _make_book("b3", "Мастер и Маргарита")
        b4 = _make_book("b4", "Основание", overrides={"style_preset": "Classic Serif"})

        groups = build_converter_queue_groups([("b1", b1), ("b2", b2), ("b3", b3), ("b4", b4)], settings)
        self.assertEqual(len(groups), 3)
        self.assertEqual(groups[0]["device_profile"], "kindle")
        self.assertEqual(groups[0]["output_format"], "kfx")
        self.assertEqual(groups[0]["item_ids"], ["b1", "b3"])
        self.assertEqual(groups[1]["device_profile"], "kobo")
        self.assertEqual(groups[1]["output_format"], "kepub")
        self.assertEqual(groups[1]["item_ids"], ["b2"])
        self.assertEqual(groups[2]["style_preset"], "Classic Serif")
        self.assertEqual(groups[2]["item_ids"], ["b4"])


class TestConverterQueueCardsWidget(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = _ensure_qapp()
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        loc_dir = os.path.join(root, "locales")
        init_locale(loc_dir, loc_dir)
        LOCALE.set_language("ru")

    def tearDown(self):
        self._app.processEvents()

    def test_model_flags_and_delegate_paint_and_hit_test(self):
        LOCALE.set_language("ru")
        model = ConverterQueueModel()
        settings = {"device_profile": "kindle", "output_format": "kfx"}
        b1 = _make_book(
            "b1",
            "Преступление и наказание",
            series="Русская классика",
            num="1",
            status="running",
            progress=0.45,
            cover_bytes=_make_sample_png_bytes(),
        )
        b2 = _make_book(
            "b2",
            "Основание",
            first="Айзек",
            last="Азимов",
            overrides={"style_preset": "Serif"},
        )
        model.rebuild([(0, "b1", b1, True), (1, "b2", b2, False)], settings, lang="ru")

        # 2 группы (b1 в дефолтной, b2 в пресете Serif) + 2 карточки = 4 строки
        self.assertEqual(model.rowCount(), 4)
        idx_hdr = model.index(0, 0)
        idx_b1 = model.index(1, 0)
        self.assertEqual(idx_hdr.data(ROLE_KIND), "group")
        self.assertFalse(bool(model.flags(idx_hdr) & Qt.ItemFlag.ItemIsSelectable))
        self.assertEqual(idx_b1.data(ROLE_KIND), "book")
        self.assertEqual(idx_b1.data(ROLE_ITEM_ID), "b1")
        self.assertTrue(bool(model.flags(idx_b1) & Qt.ItemFlag.ItemIsSelectable))

        # Отрисовка в обеих темах (dark и light) без ошибок
        view = ConverterQueueCardsView()
        try:
            view.setModel(model)
            delegate = ConverterQueueCardDelegate(view, tokens=DEFAULT_THEME_TOKENS["dark"])
            canvas = QPixmap(720, 400)
            canvas.fill(Qt.GlobalColor.transparent)
            painter = QPainter(canvas)
            for row in range(model.rowCount()):
                opt = QStyleOptionViewItem()
                opt.rect = QRect(0, row * 80, 700, 78)
                opt.widget = view
                if row == 1:
                    opt.state |= QStyle.StateFlag.State_Selected
                delegate.paint(painter, opt, model.index(row, 0))
            delegate.set_tokens(DEFAULT_THEME_TOKENS["light"])
            opt_l = QStyleOptionViewItem()
            opt_l.rect = QRect(0, 0, 700, 78)
            opt_l.widget = view
            delegate.paint(painter, opt_l, model.index(3, 0))
            painter.end()

            # Hit-testing чекбокса и всех 4 быстрых кнопок
            slot_rect = QRect(0, 0, 700, 78)
            card = delegate.card_rect(slot_rect)
            cb_center = delegate.checkbox_rect(card).center().toPoint()
            self.assertEqual(delegate.hit_test(slot_rect, cb_center, show_actions=False), "checkbox")
            for act_id, brect in delegate.action_button_rects(card):
                self.assertEqual(
                    delegate.hit_test(slot_rect, brect.center().toPoint(), show_actions=True),
                    act_id,
                )
        finally:
            view.deleteLater()

    def test_converter_page_cards_table_switcher_and_bidirectional_sync(self):
        LOCALE.set_language("ru")
        win = _DummyConverterHost({"device_profile": "kindle", "output_format": "kfx"})
        page = QWidget()
        try:
            from ui.pages.refs import WindowViews

            win.views = WindowViews(converter=build_converter_page(win, page))
            page.resize(1120, 720)
            page.show()
            self._app.processEvents()

            # По умолчанию открыт карточный вид (индекс 0)
            self.assertEqual(win.views.converter.converter_view_switch.get(), "cards")
            self.assertEqual(win.views.converter.converter_queue_stack.currentIndex(), 0)
            self.assertTrue(win.views.converter.converter_cards_view.empty_overlay.isVisible())

            # Наполняем очередь 2 книгами
            win.files_data = {
                "b1": _make_book("b1", "Преступление и наказание"),
                "b2": _make_book("b2", "Дюна", overrides={"device_profile": "kobo", "output_format": "kepub"}),
            }
            win._repopulate_table_from_files_data()
            self._app.processEvents()

            # 2 группы + 2 книги = 4 элемента, пустой оверлей скрыт
            self.assertEqual(win.views.converter.converter_cards_model.rowCount(), 4)
            self.assertFalse(win.views.converter.converter_cards_view.empty_overlay.isVisible())

            # Выбор карточки синхронизируется с таблицей и инспектором
            b2_card_row = win.views.converter.converter_cards_model.row_for_item_id("b2")
            self.assertIsNotNone(b2_card_row)
            win.views.converter.converter_cards_view.setCurrentIndex(win.views.converter.converter_cards_model.index(b2_card_row, 0))
            self._app.processEvents()
            self.assertEqual(win._get_selected_visible_rows(), [1])
            self.assertEqual(win.views.converter.converter_inspector._current_item_id, "b2")

            # Чекбокс на карточке переключает чекбокс таблицы
            win.on_card_checkbox_toggled("b2")
            self._app.processEvents()
            self.assertEqual(win.views.converter.table.item(1, 0).checkState(), Qt.CheckState.Checked)
            self.assertTrue(win.views.converter.converter_cards_model.entry_at(b2_card_row)["checked"])

            # Быстрые действия на карточке
            win.on_card_quick_action("b1", "edit", QPoint(10, 10))
            win.on_card_quick_action("b1", "preview", QPoint(10, 10))
            win.on_card_quick_action("b1", "convert", QPoint(10, 10))
            win.on_card_quick_action("b1", "more", QPoint(10, 10))
            action_kinds = [entry[0] for entry in win.actions_log]
            self.assertEqual(action_kinds, ["edit", "preview", "convert", "menu"])

            # Переключение в Таблицу и обратно в Карточки сохраняет настройку
            win.on_converter_view_mode_changed("table")
            self.assertEqual(win.views.converter.converter_queue_stack.currentIndex(), 1)
            self.assertEqual(win.app_settings["converter_view_mode"], "table")
            self.assertGreaterEqual(win.saved_count, 1)

            win.on_converter_view_mode_changed("cards")
            self.assertEqual(win.views.converter.converter_queue_stack.currentIndex(), 0)
            self.assertEqual(win.app_settings["converter_view_mode"], "cards")

            # refresh_widget_halos обновляет токены делегата карточек
            qss_light = build_theme_qss("Modern", "Modern", "light")
            refresh_widget_halos(win, qss_light, "light")
            self.assertEqual(
                win.views.converter.converter_cards_delegate._tokens["row_sel_border"],
                DEFAULT_THEME_TOKENS["light"]["row_sel_border"],
            )
        finally:
            page.close()
            page.deleteLater()
            win.deleteLater()
            self._app.processEvents()

    def test_ru_en_locale_keys_for_stage3_cards(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "locales", "ru.json"), encoding="utf-8") as f_ru:
            ru = json.load(f_ru)["converter"]
        with open(os.path.join(root, "locales", "en.json"), encoding="utf-8") as f_en:
            en = json.load(f_en)["converter"]

        required = (
            "view_cards",
            "view_table",
            "view_cards_tip",
            "view_table_tip",
            "card_override_badge",
            "card_status_ready",
            "card_act_edit",
            "card_act_preview",
            "card_act_convert",
            "card_act_more",
        )
        for key in required:
            self.assertIn(key, ru)
            self.assertIn(key, en)
            self.assertTrue(str(ru[key]).strip())
            self.assertTrue(str(en[key]).strip())

    def test_archive_entry_uses_book_file_size_and_never_stats_zip_or_network_path(self):
        from unittest.mock import patch

        LOCALE.set_language("ru")
        model = ConverterQueueModel()
        settings = {"device_profile": "kindle", "output_format": "kfx"}
        zip_path = "/tmp/multi_volume_930mb.zip"

        b_known = _make_book("b1", "Книга с размером", file_size=1258291)
        b_known["path"] = zip_path
        b_known["archive_entry"] = "141934.fb2"

        b_unknown = _make_book("b2", "Книга без размера", file_size=0)
        b_unknown["path"] = zip_path
        b_unknown["archive_entry"] = "141935.fb2"
        b_unknown["file_size"] = None

        b_second_known = _make_book("b3", "Вторая книга в том же ZIP", file_size=739328)
        b_second_known["path"] = zip_path
        b_second_known["archive_entry"] = "141936.fb2"

        b_net_plain = _make_book("b4", "Сетевая книга", file_size=0)
        b_net_plain["path"] = "//nas/books/book.fb2"
        b_net_plain["file_size"] = None

        with patch(
            "ui.widgets.converter_queue_cards.os.stat",
            side_effect=AssertionError("os.stat не должен вызываться для archive_entry и сетевых путей"),
        ):
            model.rebuild(
                [
                    (0, "b1", b_known, False),
                    (1, "b2", b_unknown, False),
                    (2, "b3", b_second_known, False),
                    (3, "b4", b_net_plain, False),
                ],
                settings,
                lang="ru",
            )

        r1 = model.row_for_item_id("b1")
        r2 = model.row_for_item_id("b2")
        r3 = model.row_for_item_id("b3")
        r4 = model.row_for_item_id("b4")
        self.assertEqual(model.entry_at(r1)["file_size_text"], "1.2 МБ")
        self.assertEqual(model.entry_at(r2)["file_size_text"], "")
        self.assertEqual(model.entry_at(r3)["file_size_text"], "722 КБ")
        self.assertEqual(model.entry_at(r4)["file_size_text"], "")

        # После гидратации file_size подтягивается через notify_item_changed без os.stat
        b_unknown["file_size"] = 936960
        with patch(
            "ui.widgets.converter_queue_cards.os.stat",
            side_effect=AssertionError("notify_item_changed не должен вызывать os.stat для archive_entry"),
        ):
            model.notify_item_changed("b2")
        self.assertEqual(model.entry_at(r2)["file_size_text"], "915 КБ")

    def test_lazy_cover_pending_card_paint_and_inspector_loading_to_missing_transition(self):
        from types import SimpleNamespace
        from unittest.mock import MagicMock

        from PyQt6.QtWidgets import QLabel

        from core.i18n import tr

        LOCALE.set_language("ru")

        # 1. Отрисовка карточки с lazy_cover_pending=True и cover_bytes=None в обеих темах
        model = ConverterQueueModel()
        settings = {"device_profile": "kindle", "output_format": "kfx"}
        b_lazy = _make_book("lazy1", "Ленивая книга", cover_bytes=None, file_size=1258291)
        b_lazy["lazy_cover_pending"] = True
        model.rebuild([(0, "lazy1", b_lazy, False)], settings, lang="ru")

        view = ConverterQueueCardsView()
        try:
            view.setModel(model)
            delegate = ConverterQueueCardDelegate(view, tokens=DEFAULT_THEME_TOKENS["dark"])
            canvas = QPixmap(720, 100)
            canvas.fill(Qt.GlobalColor.transparent)
            painter = QPainter(canvas)
            book_idx = model.index(model.row_for_item_id("lazy1"), 0)
            for theme_name in ("dark", "light"):
                delegate.set_tokens(DEFAULT_THEME_TOKENS[theme_name])
                opt = QStyleOptionViewItem()
                opt.rect = QRect(0, 0, 700, 78)
                opt.widget = view
                delegate.paint(painter, opt, book_idx)
            painter.end()
        finally:
            view.deleteLater()

        # 2. Инспектор: lazy_cover_pending=True -> «Загрузка обложки...», после гидратации -> «Обложка отсутствует»
        class _InspectorHost(QueueTableViewMixin, QObject):
            def __init__(self):
                super().__init__()
                self.app_settings = {}
                self.files_data = {
                    "lazy1": {
                        "item_id": "lazy1",
                        "path": "/tmp/lib.zip",
                        "archive_entry": "141934.fb2",
                        "meta": {"title": "Ленивая книга", "annotation": ""},
                        "baseline_meta": {"title": "Ленивая книга", "annotation": ""},
                        "orig_meta": None,
                        "cover_bytes": None,
                        "cover_mime": None,
                        "cover_modified": False,
                        "lazy_cover_pending": True,
                    }
                }
                self._cover_lbl = QLabel()
                self._cover_info_lbl = QLabel()
                self._table_item = MagicMock()
                self._table_item.data.side_effect = lambda role: "lazy1" if role == Qt.ItemDataRole.UserRole else None
                table = MagicMock()
                table.item.return_value = self._table_item
                self.views = SimpleNamespace(
                    converter=SimpleNamespace(
                        cover_preview_lbl=self._cover_lbl,
                        cover_info_label=self._cover_info_lbl,
                        btn_replace_cover=MagicMock(),
                        btn_reset_cover=MagicMock(),
                        btn_lookup_online=MagicMock(),
                        btn_cover_studio=MagicMock(),
                        table=table,
                        converter_cards_model=MagicMock(),
                        converter_inspector=MagicMock(),
                    )
                )

            def _get_selected_visible_rows(self):
                return [0]

            def _get_active_visible_rows(self):
                return [0]

        host = _InspectorHost()
        try:
            host._update_cover_preview_for_rows([0])
            self.assertEqual(host._cover_lbl.text(), tr("library.cover_loading"))

            host._apply_hydrated_library_data("lazy1", None, None, None)
            self.assertFalse(host.files_data["lazy1"]["lazy_cover_pending"])
            self.assertEqual(host._cover_lbl.text(), tr("converter.cover_missing"))
        finally:
            host._cover_lbl.deleteLater()
            host._cover_info_lbl.deleteLater()
            host.deleteLater()


if __name__ == "__main__":
    unittest.main()
