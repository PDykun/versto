"""Миксин представления дерева книг, левого списка, карточки трекера и контекстного меню библиотеки."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QAction, QColor, QFont, QPixmap
from PyQt6.QtWidgets import QApplication, QListWidgetItem, QMenu, QTreeWidgetItem

from core.i18n import tr
from core.library_models import TrackerFilter
from core.library_services import (
    build_book_details_html,
    build_book_tree_model,
    build_shelf_membership_list,
    filter_and_sort_genres,
)
from core.logger import get_logger
from core.user_state import make_book_key
from ui.app_runtime import ContextAwareController
from ui.dialogs.library_dialogs import make_color_dot_icon
from ui.pages import PAGE_LIBRARY_INDEX

logger = get_logger("app")

_ROLE_KIND = Qt.ItemDataRole.UserRole + 1
_ROLE_BOOK = Qt.ItemDataRole.UserRole + 2
_ROLE_ENTITY = Qt.ItemDataRole.UserRole + 3
_ROLE_RAW_TITLE = Qt.ItemDataRole.UserRole + 4
_ROLE_RAW_SERIES = Qt.ItemDataRole.UserRole + 5
_ROLE_SERIES_BOOKS = Qt.ItemDataRole.UserRole + 6


@dataclass(frozen=True, slots=True)
class LibraryMenuActionSpec:
    """Декларативное описание пункта контекстного меню дерева книг и полок."""

    label: str = ""
    handler: Callable[[], None] | None = None
    submenu: tuple[LibraryMenuActionSpec, ...] = ()
    separator: bool = False
    checkable: bool = False
    checked: bool = False
    icon_color: str = ""


_TRACKER_STATUS_GLYPHS: dict[str, str] = {
    "read": "✔",
    "reading": "◉",
    "want": "★",
    "dropped": "⊘",
}


def get_tracker_status_labels() -> dict[str, str]:
    """Возвращает локализованные подписи статусов трекера чтения."""
    return {
        "read": tr("library.status_read"),
        "reading": tr("library.status_reading"),
        "want": tr("library.status_want"),
        "dropped": tr("library.status_dropped"),
    }


def apply_tracker_item_presentation(
    item: QTreeWidgetItem,
    raw_title: str,
    *,
    on_reader: bool,
    status: str | None,
    progress_pct: int,
    col_count: int,
    reader_color: QColor | None,
    reader_tip: str,
    status_colors: Mapping[str, QColor],
    status_labels: Mapping[str, str],
) -> None:
    """Форматирует префикс, подсказку и цвет строки дерева книг по статусу трекера и наличию на ридере."""
    prefixes: list[str] = []
    tips: list[str] = []
    if on_reader:
        prefixes.append("✓")
        tips.append(reader_tip)
    if status:
        glyph = _TRACKER_STATUS_GLYPHS.get(status, "")
        if status == "reading" and progress_pct > 0:
            prefixes.append(f"{glyph} {progress_pct}%")
            tips.append(f"{status_labels.get(status, status)} ({progress_pct}%)")
        elif glyph:
            prefixes.append(glyph)
            tips.append(status_labels.get(status, status))

    display_title = f"{' '.join(prefixes)} {raw_title}" if prefixes else str(raw_title)
    item.setText(0, display_title)
    item.setToolTip(0, "  •  ".join(tips))

    if on_reader and not status:
        if reader_color is not None:
            item.setForeground(0, reader_color)
        for col in range(1, col_count):
            item.setData(col, Qt.ItemDataRole.ForegroundRole, None)
    elif status:
        st_col = status_colors.get(status)
        if on_reader and reader_color is not None and status != "read":
            item.setForeground(0, reader_color)
        elif st_col is not None:
            item.setForeground(0, st_col)
        else:
            item.setData(0, Qt.ItemDataRole.ForegroundRole, None)
        if status == "read" and st_col is not None:
            for col in range(1, col_count):
                item.setForeground(col, st_col)
        else:
            for col in range(1, col_count):
                item.setData(col, Qt.ItemDataRole.ForegroundRole, None)
    else:
        for col in range(col_count):
            item.setData(col, Qt.ItemDataRole.ForegroundRole, None)


class LibraryTreeViewMixin(ContextAwareController):
    """Рендеринг QTreeWidget, левого списка, чекбоксов, подсветки, карточки трекера и меню библиотеки."""

    def _libv(self, name: str):
        lib_view = getattr(getattr(self, "views", None), "library", None)
        return getattr(lib_view, name, None) if lib_view is not None else None

    def _get_tracker_status_colors(self) -> dict[str, QColor]:
        tokens = getattr(self, "_current_theme_tokens", None) or {}
        is_dark = getattr(self, "_current_eff_mode", "dark") == "dark"
        text_sec = QColor(tokens.get("text_secondary") or ("#9AA2B1" if is_dark else "#5B6270"))
        dropped = QColor(text_sec)
        dropped.setAlpha(175)
        return {
            "read": text_sec,
            "reading": QColor(tokens.get("accent") or ("#5E9BFF" if is_dark else "#2B6BE6")),
            "want": QColor(tokens.get("status_warn") or ("#E5B567" if is_dark else "#B27316")),
            "dropped": dropped,
        }

    def _clear_library_views(self) -> None:
        self._lib_loaded_inpx_path: str | None = None
        if self._libv("lib_entity_list") is not None:
            self._libv("lib_entity_list").clear()
        self._clear_library_book_tree()
        self._clear_library_details()
        if self._libv("lbl_lib_results_info") is not None:
            self._libv("lbl_lib_results_info").setText("")

    def _clear_library_book_tree(self) -> None:
        self._lib_updating_tree = True
        try:
            if self._libv("lib_book_tree") is not None:
                self._libv("lib_book_tree").clear()
        finally:
            self._lib_updating_tree = False
        self.on_library_selection_changed()

    def _clear_library_details(self) -> None:
        if hasattr(self, "flush_library_card_note_save"):
            self.flush_library_card_note_save()
        self._lib_current_book = None
        self._lib_preview_req_id = getattr(self, "_lib_preview_req_id", 0) + 1
        self._sync_library_card_tracker(None)
        if self._libv("lib_book_details") is not None:
            self._libv("lib_book_details").clear()
        if self._libv("lib_book_cover") is not None:
            self._libv("lib_book_cover").setPixmap(QPixmap())
            self._libv("lib_book_cover").setText(tr("library.cover_placeholder"))

    def _get_library_tracker_filters(self) -> tuple[str, int | None]:
        st = self._libv("lib_status_filter_combo").currentData() if self._libv("lib_status_filter_combo") is not None else "all"
        sh = self._libv("lib_shelf_filter_combo").currentData() if self._libv("lib_shelf_filter_combo") is not None else None
        return (st or "all"), sh

    def _sync_library_left_panel_width(self) -> None:
        left_panel = self._libv("lib_left_panel")
        sel = self._libv("lib_mode_selector")
        if left_panel is None or sel is None:
            return
        sel.ensurePolished()
        for btn in getattr(sel, "_buttons", {}).values():
            btn.ensurePolished()
        sel.updateGeometry()
        req_w = max(242, sel.sizeHint().width() + 8)
        left_panel.setMinimumWidth(req_w)
        splitter = self._libv("lib_main_splitter")
        if splitter is not None:
            sizes = splitter.sizes()
            if len(sizes) == 2:
                total = sum(sizes)
                if total > req_w and sizes[0] < req_w:
                    splitter.setSizes([req_w + 4, max(300, total - req_w - 4)])

    def _count_active_library_filters(self) -> int:
        count = 0
        lang_cb = self._libv("lib_lang_combo")
        if lang_cb is not None and (lang_cb.currentData() or "all") != "all":
            count += 1
        st, sh = self._get_library_tracker_filters()
        if st != "all":
            count += 1
        if sh is not None:
            count += 1
        chk_del = self._libv("chk_lib_hide_deleted")
        if chk_del is not None and not chk_del.isChecked():
            count += 1
        return count

    def _update_library_filters_badge(self) -> None:
        cnt = self._count_active_library_filters()
        btn = self._libv("btn_lib_filters")
        if btn is not None and hasattr(btn, "set_badge_count"):
            btn.set_badge_count(cnt)
        reset_btn = self._libv("btn_lib_filters_reset")
        if reset_btn is not None:
            reset_btn.setEnabled(cnt > 0)

    def _toggle_library_filters_popover(self) -> None:
        pop = self._libv("lib_filters_popover")
        btn = self._libv("btn_lib_filters")
        if pop is None or btn is None:
            return
        if pop.isVisible():
            pop.hide()
            return
        self._update_library_filters_badge()
        pop.adjustSize()
        pos = btn.mapToGlobal(btn.rect().bottomLeft())
        pos.setY(pos.y() + 4)
        screen = QApplication.screenAt(pos) or QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            max_x = avail.right() - pop.width() - 8
            max_y = avail.bottom() - pop.height() - 8
            if pos.x() > max_x:
                pos.setX(max(avail.left() + 8, max_x))
            if pos.y() > max_y:
                above_y = btn.mapToGlobal(btn.rect().topLeft()).y() - pop.height() - 4
                pos.setY(max(avail.top() + 8, above_y))
        pop.move(pos)
        pop.show()
        pop.raise_()

    def _reset_library_filters(self) -> None:
        lang_cb = self._libv("lib_lang_combo")
        if lang_cb is not None:
            lang_cb.blockSignals(True)
            try:
                idx = lang_cb.findData("all")
                lang_cb.setCurrentIndex(idx if idx >= 0 else 0)
            finally:
                lang_cb.blockSignals(False)
        st_cb = self._libv("lib_status_filter_combo")
        if st_cb is not None:
            st_cb.blockSignals(True)
            try:
                idx = st_cb.findData("all")
                st_cb.setCurrentIndex(idx if idx >= 0 else 0)
            finally:
                st_cb.blockSignals(False)
        sh_cb = self._libv("lib_shelf_filter_combo")
        if sh_cb is not None:
            sh_cb.blockSignals(True)
            try:
                sh_cb.setCurrentIndex(0)
            finally:
                sh_cb.blockSignals(False)
        chk_del = self._libv("chk_lib_hide_deleted")
        if chk_del is not None:
            chk_del.blockSignals(True)
            try:
                chk_del.setChecked(True)
            finally:
                chk_del.blockSignals(False)
        self._update_library_filters_badge()
        if hasattr(self, "on_library_lang_or_del_changed"):
            self.on_library_lang_or_del_changed()
        if getattr(self, "_lib_current_raw_books", None) is not None and hasattr(
            self, "on_library_tracker_filter_changed"
        ):
            self.on_library_tracker_filter_changed()

    def _refresh_library_shelves_filter(self) -> None:
        has_local_combo = self._libv("lib_shelf_filter_combo") is not None
        online_combo = self._libv("online_lib_shelf_filter")
        if not has_local_combo and online_combo is None:
            return
        try:
            shelves = self._get_user_state_store().list_shelves()
        except Exception as e:
            logger.warning("Не удалось загрузить список полок: %s", e)
            shelves = []
        has_shelves = len(shelves) > 0
        if has_local_combo:
            cur_id = self._libv("lib_shelf_filter_combo").currentData()
            self._libv("lib_shelf_filter_combo").blockSignals(True)
            try:
                self._libv("lib_shelf_filter_combo").clear()
                self._libv("lib_shelf_filter_combo").addItem(tr("library.filter_shelf_all"), None)
                for sh in shelves:
                    self._libv("lib_shelf_filter_combo").addItem(make_color_dot_icon(sh.color_hex), sh.name, sh.id)
                idx = self._libv("lib_shelf_filter_combo").findData(cur_id)
                self._libv("lib_shelf_filter_combo").setCurrentIndex(idx if idx >= 0 else 0)
                self._libv("lib_shelf_filter_combo").setVisible(has_shelves)
                if self._libv("lbl_lib_shelf_filter") is not None:
                    self._libv("lbl_lib_shelf_filter").setVisible(has_shelves)
            finally:
                self._libv("lib_shelf_filter_combo").blockSignals(False)
        if online_combo is not None:
            cur_oid = online_combo.currentData()
            online_combo.blockSignals(True)
            try:
                online_combo.clear()
                online_combo.addItem(tr("library.filter_shelf_all"), None)
                for sh in shelves:
                    online_combo.addItem(make_color_dot_icon(sh.color_hex), sh.name, sh.id)
                oidx = online_combo.findData(cur_oid)
                online_combo.setCurrentIndex(oidx if oidx >= 0 else 0)
                online_combo.setVisible(has_shelves)
            finally:
                online_combo.blockSignals(False)
        self._update_library_filters_badge()

    def _apply_library_left_rows(self, mode: str, rows: Sequence[Mapping[str, Any]], filter_txt: str) -> None:
        if self._libv("lib_entity_list") is None:
            return
        self._libv("lib_entity_list").blockSignals(True)
        try:
            self._libv("lib_entity_list").clear()
            if mode == "authors":
                for row in rows:
                    it = QListWidgetItem(f"{row['name']} ({row['count']})")
                    it.setData(_ROLE_ENTITY, ("author", row["id"], row["name"]))
                    self._libv("lib_entity_list").addItem(it)
            elif mode == "series":
                for row in rows:
                    it = QListWidgetItem(f"{row['name']} ({row['count']})")
                    it.setData(_ROLE_ENTITY, ("series", row["name"], row["name"]))
                    self._libv("lib_entity_list").addItem(it)
            elif mode == "genres":
                for label, code, cnt in filter_and_sort_genres(rows, filter_txt, tr):
                    it = QListWidgetItem(f"{label} ({cnt})")
                    it.setData(_ROLE_ENTITY, ("genre", code, label))
                    self._libv("lib_entity_list").addItem(it)
            elif mode == "compilations":
                for row in rows:
                    it = QListWidgetItem(f"{row['title']} ({row['count']})")
                    it.setData(_ROLE_ENTITY, ("compilation", row["id"], row["title"]))
                    self._libv("lib_entity_list").addItem(it)
        finally:
            self._libv("lib_entity_list").blockSignals(False)

        if self._libv("lib_entity_list").count() > 0:
            self._libv("lib_entity_list").setCurrentRow(0)
        else:
            self._clear_library_book_tree()
            self._clear_library_details()
            if self._libv("lbl_lib_results_info") is not None:
                self._libv("lbl_lib_results_info").setText(tr("library.results_count", total=0))

    # --- Дерево книг (Автор -> Серия -> Книги) ---

    def _populate_library_book_tree(
        self,
        books: Sequence[Mapping[str, Any]],
        *,
        total: int | None = None,
        truncated: bool = False,
        _from_filter: bool = False,
    ) -> None:
        if self._libv("lib_book_tree") is None:
            return
        if not _from_filter:
            self._lib_current_raw_books = list(books or [])
            self._lib_current_total = len(self._lib_current_raw_books) if total is None else int(total)
            self._lib_current_truncated = bool(truncated)

        status_flt, shelf_flt = self._get_library_tracker_filters()
        tracker_filter = TrackerFilter(status=status_flt, shelf_id=shelf_flt)
        store = self._get_user_state_store() if hasattr(self, "_get_user_state_store") else None

        vm = build_book_tree_model(
            books or [],
            user_state=store,
            tracker_filter=tracker_filter,
            tr_fn=tr,
            total=total,
            truncated=truncated,
        )

        prev_checked_ids = (
            {bk.get("id") for bk in self._collect_checked_books() if bk.get("id") is not None}
            if _from_filter
            else set()
        )
        reader_color = (
            self._get_reader_highlight_color() if hasattr(self, "_get_reader_highlight_color") else None
        )
        reader_tip = (
            self.get_reader_highlight_tooltip()
            if hasattr(self, "get_reader_highlight_tooltip")
            else tr("reader.tooltip_on_reader")
        )
        status_colors = self._get_tracker_status_colors()
        status_labels = get_tracker_status_labels()
        has_on_reader_check = hasattr(self, "is_library_book_on_reader")
        col_count = self._libv("lib_book_tree").columnCount()

        self._lib_updating_tree = True
        first_book_item: QTreeWidgetItem | None = None
        checked_book_items: list[QTreeWidgetItem] = []
        self._libv("lib_book_tree").setUpdatesEnabled(False)
        try:
            self._libv("lib_book_tree").clear()
            bold_font = QFont()
            bold_font.setBold(True)

            for author_node in vm.authors:
                a_item = QTreeWidgetItem(self._libv("lib_book_tree"))
                a_item.setText(0, author_node.name)
                a_item.setFont(0, bold_font)
                a_item.setFlags(a_item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                a_item.setCheckState(0, Qt.CheckState.Unchecked)
                a_item.setData(0, _ROLE_KIND, "author")

                for series_node in author_node.series:
                    parent_node = a_item
                    if series_node.name:
                        s_item = QTreeWidgetItem(a_item)
                        prog = series_node.progress
                        if prog.marked_count > 0:
                            s_item.setText(0, f"{series_node.name}  [{prog.read_count} / {prog.total_count}]")
                            s_item.setToolTip(
                                0,
                                tr("library.tooltip_series_progress", read=prog.read_count, total=prog.total_count),
                            )
                        else:
                            s_item.setText(0, series_node.name)
                        s_item.setFont(0, bold_font)
                        s_item.setFlags(s_item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                        s_item.setCheckState(0, Qt.CheckState.Unchecked)
                        s_item.setData(0, _ROLE_KIND, "series")
                        if series_node.all_series_books:
                            s_item.setData(0, _ROLE_BOOK, series_node.all_series_books[0])
                        s_item.setData(0, _ROLE_RAW_SERIES, series_node.name)
                        s_item.setData(0, _ROLE_SERIES_BOOKS, list(series_node.all_series_books))
                        parent_node = s_item

                    for b_node in series_node.books:
                        b_item = QTreeWidgetItem(parent_node)
                        b_item.setData(0, _ROLE_RAW_TITLE, b_node.raw_title)
                        on_r = bool(b_node.book) and has_on_reader_check and self.is_library_book_on_reader(b_node.book)
                        b_item.setText(1, b_node.serno)
                        b_item.setText(2, b_node.size_label)
                        b_item.setText(3, b_node.rating_stars)
                        b_item.setText(4, b_node.date_str)
                        b_item.setText(5, b_node.genres_label)
                        b_item.setFlags(b_item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                        is_checked = bool(prev_checked_ids) and (b_node.book.get("id") in prev_checked_ids)
                        b_item.setCheckState(
                            0,
                            Qt.CheckState.Checked if is_checked else Qt.CheckState.Unchecked,
                        )
                        b_item.setData(0, _ROLE_KIND, "book")
                        b_item.setData(0, _ROLE_BOOK, b_node.book)
                        apply_tracker_item_presentation(
                            b_item,
                            b_node.raw_title,
                            on_reader=on_r,
                            status=b_node.status,
                            progress_pct=b_node.progress_pct,
                            col_count=col_count,
                            reader_color=reader_color,
                            reader_tip=reader_tip,
                            status_colors=status_colors,
                            status_labels=status_labels,
                        )

                        if is_checked:
                            checked_book_items.append(b_item)
                        if first_book_item is None:
                            first_book_item = b_item

            for it in checked_book_items:
                self._update_parent_check_state(it)
            self._libv("lib_book_tree").expandAll()
        finally:
            self._libv("lib_book_tree").setUpdatesEnabled(True)
            self._lib_updating_tree = False

        if self._libv("lbl_lib_results_info") is not None:
            if vm.truncated:
                self._libv("lbl_lib_results_info").setText(
                    tr("library.results_truncated", shown=vm.shown_count, total=vm.total_count)
                )
            else:
                self._libv("lbl_lib_results_info").setText(tr("library.results_count", total=vm.total_count))

        if first_book_item is not None:
            self._libv("lib_book_tree").setCurrentItem(first_book_item)
        else:
            self._clear_library_details()
        self.on_library_selection_changed()

    def _refresh_library_reader_highlights(self) -> None:
        if self._libv("lib_book_tree") is None:
            return
        self._lib_updating_tree = True
        try:
            reader_color = (
                self._get_reader_highlight_color() if hasattr(self, "_get_reader_highlight_color") else None
            )
            reader_tip = (
                self.get_reader_highlight_tooltip()
                if hasattr(self, "get_reader_highlight_tooltip")
                else tr("reader.tooltip_on_reader")
            )
            status_colors = self._get_tracker_status_colors()
            try:
                store = self._get_user_state_store() if hasattr(self, "_get_user_state_store") else None
            except Exception as e:
                logger.debug("Не удалось открыть user_state_store для подсветки: %s", e)
                store = None

            status_labels = get_tracker_status_labels()
            col_count = self._libv("lib_book_tree").columnCount()

            def _walk(node: QTreeWidgetItem) -> None:
                kind = node.data(0, _ROLE_KIND)
                if kind == "series":
                    raw_series = node.data(0, _ROLE_RAW_SERIES)
                    if raw_series is None:
                        raw_series = node.text(0)
                        node.setData(0, _ROLE_RAW_SERIES, raw_series)
                    s_books = node.data(0, _ROLE_SERIES_BOOKS) or []
                    if store is not None and s_books:
                        read_cnt, marked_cnt, total_cnt = store.compute_series_progress(s_books)
                        if marked_cnt > 0:
                            node.setText(0, f"{raw_series}  [{read_cnt} / {total_cnt}]")
                            node.setToolTip(
                                0, tr("library.tooltip_series_progress", read=read_cnt, total=total_cnt)
                            )
                        else:
                            node.setText(0, raw_series)
                            node.setToolTip(0, "")
                    else:
                        node.setText(0, raw_series)
                        node.setToolTip(0, "")
                elif kind == "book":
                    bk = node.data(0, _ROLE_BOOK)
                    raw_title = node.data(0, _ROLE_RAW_TITLE)
                    if raw_title is None:
                        raw_title = node.text(0)
                        node.setData(0, _ROLE_RAW_TITLE, raw_title)
                    on_r = (
                        bool(bk)
                        and hasattr(self, "is_library_book_on_reader")
                        and self.is_library_book_on_reader(bk)
                    )
                    item = store.get_item(book_row=bk) if (store is not None and bk) else None
                    apply_tracker_item_presentation(
                        node,
                        str(raw_title),
                        on_reader=on_r,
                        status=item.status if item is not None else None,
                        progress_pct=item.progress_pct if item is not None else 0,
                        col_count=col_count,
                        reader_color=reader_color,
                        reader_tip=reader_tip,
                        status_colors=status_colors,
                        status_labels=status_labels,
                    )
                for i in range(node.childCount()):
                    _walk(node.child(i))

            root = self._libv("lib_book_tree").invisibleRootItem()
            for i in range(root.childCount()):
                _walk(root.child(i))
        finally:
            self._lib_updating_tree = False

    def _set_subtree_check_state(self, item: QTreeWidgetItem, state: Qt.CheckState) -> None:
        for i in range(item.childCount()):
            child = item.child(i)
            child.setCheckState(0, state)
            self._set_subtree_check_state(child, state)

    def _update_parent_check_state(self, item: QTreeWidgetItem) -> None:
        parent = item.parent()
        if parent is None:
            return
        checked = 0
        unchecked = 0
        for i in range(parent.childCount()):
            st = parent.child(i).checkState(0)
            if st == Qt.CheckState.Checked:
                checked += 1
            elif st == Qt.CheckState.Unchecked:
                unchecked += 1
        if checked == parent.childCount():
            parent.setCheckState(0, Qt.CheckState.Checked)
        elif unchecked == parent.childCount():
            parent.setCheckState(0, Qt.CheckState.Unchecked)
        else:
            parent.setCheckState(0, Qt.CheckState.PartiallyChecked)
        self._update_parent_check_state(parent)

    def on_library_tree_item_changed(self, item: QTreeWidgetItem | None, column: int) -> None:
        if getattr(self, "_lib_updating_tree", False) or column != 0 or item is None:
            return
        self._lib_updating_tree = True
        try:
            state = item.checkState(0)
            if state != Qt.CheckState.PartiallyChecked and item.childCount() > 0:
                self._set_subtree_check_state(item, state)
            self._update_parent_check_state(item)
        finally:
            self._lib_updating_tree = False
        self.on_library_selection_changed()

    def _collect_checked_books(self) -> list[dict[str, Any]]:
        if self._libv("lib_book_tree") is None:
            return []
        books: list[dict[str, Any]] = []
        seen_ids: set[Any] = set()

        def _walk(node: QTreeWidgetItem) -> None:
            if node.data(0, _ROLE_KIND) == "book" and node.checkState(0) == Qt.CheckState.Checked:
                bk = node.data(0, _ROLE_BOOK)
                if bk and bk.get("id") not in seen_ids:
                    seen_ids.add(bk.get("id"))
                    books.append(bk)
            for i in range(node.childCount()):
                _walk(node.child(i))

        root = self._libv("lib_book_tree").invisibleRootItem()
        for i in range(root.childCount()):
            _walk(root.child(i))
        return books

    def _collect_books_from_item(self, item: QTreeWidgetItem | None) -> list[dict[str, Any]]:
        books: list[dict[str, Any]] = []
        seen_ids: set[Any] = set()

        def _walk(node: QTreeWidgetItem) -> None:
            if node.data(0, _ROLE_KIND) == "book":
                bk = node.data(0, _ROLE_BOOK)
                if bk and bk.get("id") not in seen_ids:
                    seen_ids.add(bk.get("id"))
                    books.append(bk)
            for i in range(node.childCount()):
                _walk(node.child(i))

        if item is not None:
            _walk(item)
        return books

    def _get_target_library_books(self) -> list[dict[str, Any]]:
        """Возвращает отмеченные чекбоксами книги; если ничего не отмечено — выделенные строки дерева."""
        checked = self._collect_checked_books()
        if checked:
            return checked
        if self._libv("lib_book_tree") is None:
            return []
        books: list[dict[str, Any]] = []
        seen_ids: set[Any] = set()
        for item in self._libv("lib_book_tree").selectedItems():
            for bk in self._collect_books_from_item(item):
                if bk.get("id") not in seen_ids:
                    seen_ids.add(bk.get("id"))
                    books.append(bk)
        return books

    def _update_library_nav_badge(self, count: int | None = None) -> None:
        btn = getattr(self, "nav_buttons", {}).get(PAGE_LIBRARY_INDEX)
        if btn is None or not hasattr(btn, "set_badge_count"):
            return
        cnt = len(self._collect_checked_books()) if count is None else max(0, int(count or 0))
        btn.set_badge_count(cnt)

    def clear_library_checked_books(self) -> None:
        """Снимает все чекбоксы в дереве книг Библиотеки и обновляет счётчики."""
        if self._libv("lib_book_tree") is None:
            return
        self._lib_updating_tree = True
        try:
            root = self._libv("lib_book_tree").invisibleRootItem()
            for i in range(root.childCount()):
                node = root.child(i)
                node.setCheckState(0, Qt.CheckState.Unchecked)
                self._set_subtree_check_state(node, Qt.CheckState.Unchecked)
        finally:
            self._lib_updating_tree = False
        self.on_library_selection_changed()

    def on_library_selection_changed(self) -> None:
        checked_cnt = len(self._collect_checked_books())
        self._update_library_nav_badge(checked_cnt)
        if self._libv("btn_lib_clear_checks") is not None:
            self._libv("btn_lib_clear_checks").setVisible(checked_cnt > 0)
            self._libv("btn_lib_clear_checks").setText(tr("library.btn_clear_checks"))
            if hasattr(self._libv("btn_lib_clear_checks"), "set_badge_count"):
                self._libv("btn_lib_clear_checks").set_badge_count(checked_cnt)
        has_add = self._libv("btn_lib_add_to_converter") is not None
        has_send = self._libv("btn_lib_send_to_reader") is not None
        if not has_add and not has_send:
            return
        cnt = len(self._get_target_library_books())
        if has_add:
            self._libv("btn_lib_add_to_converter").setEnabled(cnt > 0)
            self._libv("btn_lib_add_to_converter").setText(tr("library.btn_add_to_converter_empty"))
            if hasattr(self._libv("btn_lib_add_to_converter"), "set_badge_count"):
                self._libv("btn_lib_add_to_converter").set_badge_count(cnt)
        if has_send:
            self._libv("btn_lib_send_to_reader").setEnabled(cnt > 0)
            self._libv("btn_lib_send_to_reader").setText(tr("library.btn_send_to_reader_empty"))
            if hasattr(self._libv("btn_lib_send_to_reader"), "set_badge_count"):
                self._libv("btn_lib_send_to_reader").set_badge_count(cnt)
        sel_lbl = self._libv("lbl_lib_sel_count")
        if sel_lbl is not None:
            sel_lbl.setText(tr("converter.sel_count", count=cnt))
        action_bar = self._libv("lib_action_bar")
        if action_bar is not None:
            action_bar.setVisible(cnt > 0)

    # --- Карточка трекера, HTML описания и превью обложки ---

    def _sync_library_card_tracker(self, book: Mapping[str, Any] | None) -> None:
        if self._libv("lib_tracker_bar") is None:
            return
        self._lib_syncing_card = True
        try:
            if not book:
                self._libv("lib_tracker_bar").setEnabled(False)
                if self._libv("lib_tracker_status_combo") is not None:
                    self._libv("lib_tracker_status_combo").setCurrentIndex(0)
                if self._libv("lib_tracker_rating") is not None:
                    self._libv("lib_tracker_rating").set_rating(None, emit=False)
                if self._libv("btn_lib_tracker_shelves") is not None:
                    self._libv("btn_lib_tracker_shelves").setText(tr("library.btn_shelves"))
                    if hasattr(self._libv("btn_lib_tracker_shelves"), "set_badge_count"):
                        self._libv("btn_lib_tracker_shelves").set_badge_count(0)
                if self._libv("lib_tracker_note_edit") is not None:
                    self._libv("lib_tracker_note_edit").clear()
                return

            self._libv("lib_tracker_bar").setEnabled(True)
            store = self._get_user_state_store()
            item = store.get_item(book_row=book)
            bk_key = item.book_key if item is not None else make_book_key(book)
            shelf_ids = store.get_book_shelf_ids(bk_key)

            if self._libv("lib_tracker_status_combo") is not None:
                st_val = item.status if item is not None else ""
                idx = self._libv("lib_tracker_status_combo").findData(st_val)
                self._libv("lib_tracker_status_combo").setCurrentIndex(idx if idx >= 0 else 0)
            if self._libv("lib_tracker_rating") is not None:
                self._libv("lib_tracker_rating").set_rating(item.rating if item is not None else None, emit=False)
            if self._libv("btn_lib_tracker_shelves") is not None:
                self._libv("btn_lib_tracker_shelves").setText(tr("library.btn_shelves"))
                if hasattr(self._libv("btn_lib_tracker_shelves"), "set_badge_count"):
                    self._libv("btn_lib_tracker_shelves").set_badge_count(len(shelf_ids))
            if self._libv("lib_tracker_note_edit") is not None:
                self._libv("lib_tracker_note_edit").setText(item.user_note if item is not None else "")
        finally:
            self._lib_syncing_card = False

    def _render_book_details_html(
        self,
        book: Mapping[str, Any],
        details: Mapping[str, Any] | None = None,
    ) -> None:
        if self._libv("lib_book_details") is None:
            return
        self._lib_current_book_details = details
        tokens = getattr(self, "_current_theme_tokens", None) or {}
        is_dark = getattr(self, "_current_eff_mode", "dark") == "dark"
        link_color = tokens.get("accent") or ("#5E9BFF" if is_dark else "#2B6BE6")
        doc_html = build_book_details_html(book, details, link_color=link_color, tr_fn=tr)
        self._libv("lib_book_details").setHtml(doc_html)

    def _apply_book_preview_result(
        self,
        req_id: int,
        book: Mapping[str, Any],
        details: Mapping[str, Any] | None,
    ) -> None:
        if getattr(self, "_closing", False) or req_id != getattr(self, "_lib_preview_req_id", 0):
            return
        try:
            self._render_book_details_html(book, details=details or {"found": False})
            if self._libv("lib_book_cover") is None:
                return
            cover_bytes = (details or {}).get("cover_bytes")
            if cover_bytes:
                pm = QPixmap()
                if pm.loadFromData(cover_bytes):
                    target_w = max(140, self._libv("lib_book_cover").width() - 8)
                    target_h = max(180, self._libv("lib_book_cover").height() - 8)
                    self._libv("lib_book_cover").setPixmap(
                        pm.scaled(
                            target_w,
                            target_h,
                            Qt.AspectRatioMode.KeepAspectRatio,
                            Qt.TransformationMode.SmoothTransformation,
                        )
                    )
                    self._libv("lib_book_cover").setText("")
                    return
            self._libv("lib_book_cover").setPixmap(QPixmap())
            self._libv("lib_book_cover").setText(tr("library.cover_missing"))
        except Exception as e:
            logger.exception("Ошибка обновления карточки предпросмотра книги: %s", e)

    # --- Декларативное контекстное меню и меню полок карточки ---

    def _apply_books_status(self, books: Sequence[Mapping[str, Any]], status: str) -> None:
        self._get_user_state_store().set_status_bulk(books, status or None)
        self._after_library_state_mutated(recheck_filter=True)

    def _apply_books_shelf(self, books: Sequence[Mapping[str, Any]], shelf_id: int, present: bool) -> None:
        store = self._get_user_state_store()
        for bk in books:
            store.set_book_shelf(bk, shelf_id, present)
        self._after_library_state_mutated(recheck_filter=True)

    def _create_shelf_and_assign_books(self, books: Sequence[Mapping[str, Any]]) -> None:
        new_sh = self._prompt_create_new_shelf()
        if new_sh is not None:
            self._apply_books_shelf(books, new_sh.id, True)

    def _build_shelves_menu_specs(
        self,
        books: Sequence[Mapping[str, Any]],
    ) -> tuple[LibraryMenuActionSpec, ...]:
        memberships = build_shelf_membership_list(self._get_user_state_store(), books)
        specs: list[LibraryMenuActionSpec] = []
        for m in memberships:
            target_present = not m.checked
            specs.append(
                LibraryMenuActionSpec(
                    label=m.name,
                    handler=lambda sid=m.shelf_id, p=target_present, bks=books: self._apply_books_shelf(bks, sid, p),
                    checkable=True,
                    checked=m.checked,
                    icon_color=m.color_hex,
                )
            )
        if memberships:
            specs.append(LibraryMenuActionSpec(separator=True))
        specs.append(
            LibraryMenuActionSpec(
                label=tr("library.menu_new_shelf"),
                handler=lambda bks=books: self._create_shelf_and_assign_books(bks),
            )
        )
        return tuple(specs)

    def _build_tree_context_menu_spec(
        self,
        books_to_add: Sequence[Mapping[str, Any]],
        *,
        ref_book: Mapping[str, Any] | None = None,
    ) -> list[LibraryMenuActionSpec]:
        """Строит единую декларативную спецификацию контекстного меню для 1 и N книг (и серий)."""
        books = list(books_to_add)
        is_single = len(books) == 1
        store = self._get_user_state_store()
        ref = ref_book if ref_book is not None else (books[0] if books else {})
        series_name = str((ref or {}).get("series") or "").strip()

        specs: list[LibraryMenuActionSpec] = [
            LibraryMenuActionSpec(
                label=tr("library.ctx_add_one") if is_single else tr("library.ctx_add_multi", count=len(books)),
                handler=lambda bks=books: self._send_library_books_to_converter(bks),
            ),
            LibraryMenuActionSpec(
                label=(
                    tr("library.ctx_send_to_reader_one")
                    if is_single
                    else tr("library.ctx_send_to_reader_multi", count=len(books))
                ),
                handler=lambda bks=books: self._send_library_books_to_reader(bks),
            ),
            LibraryMenuActionSpec(separator=True),
        ]

        cur_status: str | None = None
        if is_single:
            cur_it = store.get_item(book_row=books[0])
            cur_status = cur_it.status if cur_it is not None else ""

        status_sub = tuple(
            LibraryMenuActionSpec(
                label=tr(label_key),
                handler=lambda st=st_val, bks=books: self._apply_books_status(bks, st),
                checkable=(cur_status is not None),
                checked=(cur_status == st_val) if cur_status is not None else False,
            )
            for label_key, st_val in (
                ("library.status_want", "want"),
                ("library.status_reading", "reading"),
                ("library.status_read", "read"),
                ("library.status_dropped", "dropped"),
                ("library.status_none", ""),
            )
        )
        specs.append(LibraryMenuActionSpec(label=tr("library.ctx_status_menu"), submenu=status_sub))
        specs.append(
            LibraryMenuActionSpec(
                label=tr("library.ctx_shelves_menu"),
                submenu=self._build_shelves_menu_specs(books),
            )
        )
        if is_single and hasattr(self, "open_book_highlights_dialog"):
            single_book = books[0]
            bk_key = make_book_key(single_book)
            hl_count = store.count_highlights(bk_key) if hasattr(store, "count_highlights") else 0
            hl_label = (
                tr("library.ctx_highlights_count", count=hl_count)
                if hl_count > 0
                else tr("library.ctx_highlights")
            )
            bk_title = str(single_book.get("title") or "")
            bk_author = str(single_book.get("author") or "")
            specs.append(
                LibraryMenuActionSpec(
                    label=hl_label,
                    handler=lambda k=bk_key, t=bk_title, a=bk_author: self.open_book_highlights_dialog(
                        k, title=t, author=a
                    ),
                )
            )

        if series_name:
            specs.extend(
                (
                    LibraryMenuActionSpec(separator=True),
                    LibraryMenuActionSpec(
                        label=tr("library.ctx_add_series", series=series_name),
                        handler=lambda rb=ref: self.add_library_series_to_converter(rb),
                    ),
                    LibraryMenuActionSpec(
                        label=tr("library.ctx_series_add_unread"),
                        handler=lambda rb=ref: self.add_unread_library_series_to_converter(rb),
                    ),
                    LibraryMenuActionSpec(
                        label=tr("library.ctx_series_mark_read"),
                        handler=lambda rb=ref: self.mark_library_series_status(rb, "read"),
                    ),
                    LibraryMenuActionSpec(
                        label=tr("library.ctx_series_clear_status"),
                        handler=lambda rb=ref: self.mark_library_series_status(rb, None),
                    ),
                )
            )
        return specs

    def _exec_library_menu(self, specs: Sequence[LibraryMenuActionSpec], global_pos: Any) -> Any:
        menu = QMenu(self._qt_parent())
        handlers: dict[Any, Callable[[], None]] = {}

        def _populate(target_menu: QMenu, items: Sequence[LibraryMenuActionSpec]) -> None:
            for spec in items:
                if spec.separator:
                    target_menu.addSeparator()
                elif spec.submenu:
                    sub = target_menu.addMenu(spec.label)
                    _populate(sub, spec.submenu)
                else:
                    if spec.icon_color:
                        act = QAction(make_color_dot_icon(spec.icon_color), spec.label, target_menu)
                        target_menu.addAction(act)
                    else:
                        act = target_menu.addAction(spec.label)
                    if spec.checkable:
                        act.setCheckable(True)
                        act.setChecked(spec.checked)
                    if spec.handler is not None:
                        handlers[act] = spec.handler

        try:
            _populate(menu, specs)
            chosen = menu.exec(global_pos)
            if chosen is not None and chosen in handlers:
                handlers[chosen]()
            return chosen
        finally:
            menu.deleteLater()

    def on_library_card_shelves_clicked(self) -> None:
        book = getattr(self, "_lib_current_book", None)
        if not book or self._libv("btn_lib_tracker_shelves") is None:
            return
        specs = self._build_shelves_menu_specs([book])
        anchor = self._libv("btn_lib_tracker_shelves").mapToGlobal(self._libv("btn_lib_tracker_shelves").rect().bottomLeft())
        self._exec_library_menu(specs, anchor)

    def on_library_tree_context_menu(self, pos: Any) -> None:
        item = self._libv("lib_book_tree").itemAt(pos)
        if item is None:
            return
        item_kind = item.data(0, _ROLE_KIND)
        clicked_books = self._collect_books_from_item(item)
        target_books = self._get_target_library_books()
        books_to_add = target_books if len(target_books) > len(clicked_books) else clicked_books
        if not books_to_add:
            return
        ref_book = item.data(0, _ROLE_BOOK) if item_kind in ("book", "series") else books_to_add[0]
        specs = self._build_tree_context_menu_spec(books_to_add, ref_book=ref_book)
        self._exec_library_menu(specs, self._libv("lib_book_tree").viewport().mapToGlobal(pos))
