"""Снимок состояния интерфейса (UiStateSnapshot) для сохранения контекста при смене языка."""

from __future__ import annotations

from dataclasses import dataclass, field

from PyQt6.QtCore import Qt


@dataclass
class UiStateSnapshot:
    """Хранит состояние всех ключевых вкладок вокруг пересоздания виджетов в apply_language()."""

    active_page: int = 0
    converter_search: str = ""
    converter_status_filter: str = "all"
    converter_selected_id: str | None = None
    converter_checked_ids: set[str] = field(default_factory=set)
    converter_scroll: int = 0
    converter_view_mode: str = "cards"
    converter_cards_scroll: int = 0
    converter_inspector_visible: bool = True
    settings_category: str = "general"
    settings_search: str = ""
    settings_scroll: int = 0
    css_code_expanded: bool = False
    preview_fullscreen: bool = False
    reader_scope: str | None = None
    reader_search: str = ""
    library_left_mode: str = "authors"
    library_left_filter: str = ""
    library_expanded_groups: list[str] = field(default_factory=list)
    library_checked_book_ids: set[int] = field(default_factory=set)
    library_scroll: int = 0
    library_active_source_id: str = "local"
    online_lib_search: str = ""
    online_lib_status_filter: str = "all"
    online_lib_checked_rids: set[str] = field(default_factory=set)


def capture_ui_state(win) -> UiStateSnapshot:
    """Снимает текущий контекст UI перед пересозданием виджетов."""
    snap = UiStateSnapshot()

    if hasattr(win, "pages"):
        snap.active_page = win.pages.currentIndex()

    conv_view = getattr(getattr(win, "views", None), "converter", None)
    snap.converter_status_filter = getattr(win, "_table_status_filter", "all") or "all"
    if conv_view is not None:
        snap.converter_search = conv_view.search_edit.text()
        sel_rows = conv_view.table.selectionModel().selectedRows()
        if sel_rows:
            it = conv_view.table.item(sel_rows[0].row(), 0)
            if it is not None:
                snap.converter_selected_id = it.data(Qt.ItemDataRole.UserRole)
        checked_ids: set[str] = set()
        for r in range(conv_view.table.rowCount()):
            it0 = conv_view.table.item(r, 0)
            if it0 is not None and it0.checkState() == Qt.CheckState.Checked:
                iid = it0.data(Qt.ItemDataRole.UserRole)
                if iid is not None:
                    checked_ids.add(str(iid))
        snap.converter_checked_ids = checked_ids
        sb = conv_view.table.verticalScrollBar()
        if sb is not None:
            snap.converter_scroll = sb.value()
        snap.converter_view_mode = str(conv_view.converter_view_switch.get() or "cards")
        csb = conv_view.converter_cards_view.verticalScrollBar()
        if csb is not None:
            snap.converter_cards_scroll = csb.value()
        snap.converter_inspector_visible = not conv_view.converter_cover_panel.isHidden()

    from ui.pages.refs import get_settings_view_if_built

    settings_view = get_settings_view_if_built(win)
    snap.settings_category = (
        getattr(win, "_settings_active_category", None)
        or (getattr(settings_view, "active_category", None) if settings_view is not None else None)
        or "general"
    )
    if settings_view is not None:
        if getattr(settings_view, "settings_search_edit", None) is not None:
            snap.settings_search = settings_view.settings_search_edit.text()
        if getattr(settings_view, "settings_scroll", None) is not None:
            sb = settings_view.settings_scroll.verticalScrollBar()
            if sb is not None:
                snap.settings_scroll = sb.value()

    css_view = getattr(getattr(win, "views", None), "css", None)
    if css_view is not None and getattr(css_view, "btn_toggle_css_code", None) is not None:
        snap.css_code_expanded = bool(css_view.btn_toggle_css_code.isChecked())
    snap.preview_fullscreen = bool(getattr(win, "_preview_fullscreen", False))

    reader_view = getattr(getattr(win, "views", None), "reader", None)
    if reader_view is not None:
        snap.reader_scope = reader_view.reader_scope_combo.currentData()
        snap.reader_search = reader_view.reader_search_edit.text()

    lib_view = getattr(getattr(win, "views", None), "library", None)
    if lib_view is not None:
        if getattr(lib_view, "lib_mode_selector", None) is not None:
            snap.library_left_mode = lib_view.lib_mode_selector.get() or "authors"
        if getattr(lib_view, "lib_left_filter_edit", None) is not None:
            snap.library_left_filter = lib_view.lib_left_filter_edit.text()
        tree = getattr(lib_view, "lib_book_tree", None)
        if tree is not None:
            expanded = []
            for i in range(tree.topLevelItemCount()):
                top = tree.topLevelItem(i)
                if top is not None and top.isExpanded():
                    expanded.append(top.text(0))
            snap.library_expanded_groups = expanded
            if hasattr(win, "_collect_checked_books"):
                try:
                    snap.library_checked_book_ids = {
                        int(b["id"]) for b in win._collect_checked_books() if b.get("id") is not None
                    }
                except Exception:
                    snap.library_checked_book_ids = set()
            sb = tree.verticalScrollBar()
            if sb is not None:
                snap.library_scroll = sb.value()
    snap.library_active_source_id = getattr(win, "_active_library_source_id", "local") or "local"
    if lib_view is not None:
        if getattr(lib_view, "online_lib_search_edit", None) is not None:
            snap.online_lib_search = lib_view.online_lib_search_edit.text()
        if getattr(lib_view, "online_lib_status_filter", None) is not None:
            snap.online_lib_status_filter = str(lib_view.online_lib_status_filter.currentData() or "all")
    snap.online_lib_checked_rids = set(getattr(win, "_online_checked_rids", set()) or set())

    return snap


def restore_ui_state(win, snap: UiStateSnapshot) -> None:
    """Восстанавливает контекст UI после create_widgets() и перенаполнения данных."""
    if snap is None:
        return

    # 1. Конвертер
    conv_view = getattr(getattr(win, "views", None), "converter", None)
    if conv_view is not None:
        win._table_status_filter = snap.converter_status_filter
        idx = conv_view.status_filter_combo.findData(snap.converter_status_filter)
        if idx >= 0:
            conv_view.status_filter_combo.blockSignals(True)
            conv_view.status_filter_combo.setCurrentIndex(idx)
            conv_view.status_filter_combo.blockSignals(False)
        if snap.converter_search:
            conv_view.search_edit.blockSignals(True)
            conv_view.search_edit.setText(snap.converter_search)
            conv_view.search_edit.blockSignals(False)
    if hasattr(win, "on_converter_view_mode_changed"):
        win.on_converter_view_mode_changed(snap.converter_view_mode, save=False)
    if conv_view is not None:
        conv_view.converter_cover_panel.setVisible(bool(snap.converter_inspector_visible))
        if hasattr(win, "_sync_titlebar_panel_toggles"):
            win._sync_titlebar_panel_toggles()

    # 2. Ридер
    reader_view = getattr(getattr(win, "views", None), "reader", None)
    if reader_view is not None:
        if snap.reader_scope is not None:
            reader_view.reader_scope_combo.blockSignals(True)
            r_idx = reader_view.reader_scope_combo.findData(snap.reader_scope)
            if r_idx >= 0:
                reader_view.reader_scope_combo.setCurrentIndex(r_idx)
            reader_view.reader_scope_combo.blockSignals(False)
        if snap.reader_search:
            reader_view.reader_search_edit.blockSignals(True)
            reader_view.reader_search_edit.setText(snap.reader_search)
            reader_view.reader_search_edit.blockSignals(False)
    if getattr(win, "_connected_readers", None) and hasattr(win, "_sync_reader_device_selector"):
        win._sync_reader_device_selector()
    if getattr(win, "_reader_books", None) and hasattr(win, "_populate_reader_table"):
        win._populate_reader_table(win._reader_books)

    # 3. Стили: состояние раскрытия блока CSS-кода и полноэкранного предпросмотра
    css_view = getattr(getattr(win, "views", None), "css", None)
    if snap.css_code_expanded and css_view is not None and getattr(css_view, "btn_toggle_css_code", None) is not None:
        css_view.btn_toggle_css_code.setChecked(True)
    if snap.preview_fullscreen and hasattr(win, "set_preview_fullscreen"):
        win.set_preview_fullscreen(True)

    # 4. Настройки: активная категория, поиск и прокрутка
    from ui.pages.refs import get_settings_view_if_built

    win._settings_active_category = snap.settings_category
    settings_view = get_settings_view_if_built(win)
    if settings_view is None and (snap.settings_search or snap.settings_scroll > 0):
        views = getattr(win, "views", None)
        settings_view = getattr(views, "settings", None) if views is not None else None
    if settings_view is not None:
        settings_view.active_category = snap.settings_category
        if getattr(settings_view, "settings_search_edit", None) is not None:
            settings_view.settings_search_edit.blockSignals(True)
            settings_view.settings_search_edit.setText(snap.settings_search)
            settings_view.settings_search_edit.blockSignals(False)
    from ui.pages.settings import apply_settings_filter_and_visibility

    apply_settings_filter_and_visibility(win, reset_scroll=False)
    if (
        settings_view is not None
        and getattr(settings_view, "settings_scroll", None) is not None
        and snap.settings_scroll > 0
    ):
        sb = settings_view.settings_scroll.verticalScrollBar()
        if sb is not None:
            sb.setValue(snap.settings_scroll)

    # 5. Библиотека: режим, фильтр, раскрытые ветки, чекбоксы и скролл
    lib_view = getattr(getattr(win, "views", None), "library", None)
    if lib_view is not None:
        if getattr(lib_view, "lib_mode_selector", None) is not None and snap.library_left_mode:
            lib_view.lib_mode_selector.set(snap.library_left_mode)
        if snap.library_left_filter and getattr(lib_view, "lib_left_filter_edit", None) is not None:
            lib_view.lib_left_filter_edit.blockSignals(True)
            lib_view.lib_left_filter_edit.setText(snap.library_left_filter)
            lib_view.lib_left_filter_edit.blockSignals(False)
    raw_books = getattr(win, "_lib_current_raw_books", None)
    if raw_books and hasattr(win, "_populate_library_book_tree"):
        win._populate_library_book_tree(
            raw_books,
            total=getattr(win, "_lib_current_total", None),
            truncated=bool(getattr(win, "_lib_current_truncated", False)),
        )
        tree = getattr(lib_view, "lib_book_tree", None) if lib_view is not None else None
        if tree is not None:
            from ui.controllers.library_controller import _ROLE_BOOK, _ROLE_KIND

            exp_set = set(snap.library_expanded_groups)
            checked_ids = set(snap.library_checked_book_ids)

            def _restore_checked(node):
                if node.data(0, _ROLE_KIND) == "book":
                    bdata = node.data(0, _ROLE_BOOK)
                    if isinstance(bdata, dict) and bdata.get("id") in checked_ids:
                        node.setCheckState(0, Qt.CheckState.Checked)
                    return
                for c_idx in range(node.childCount()):
                    _restore_checked(node.child(c_idx))

            for i in range(tree.topLevelItemCount()):
                top = tree.topLevelItem(i)
                if top is None:
                    continue
                if exp_set:
                    top.setExpanded(top.text(0) in exp_set)
                if checked_ids:
                    _restore_checked(top)
            if snap.library_scroll > 0:
                sb = tree.verticalScrollBar()
                if sb is not None:
                    sb.setValue(snap.library_scroll)
    win._active_library_source_id = snap.library_active_source_id or "local"
    if lib_view is not None:
        if getattr(lib_view, "online_lib_search_edit", None) is not None:
            lib_view.online_lib_search_edit.blockSignals(True)
            lib_view.online_lib_search_edit.setText(snap.online_lib_search)
            lib_view.online_lib_search_edit.blockSignals(False)
        if getattr(lib_view, "online_lib_status_filter", None) is not None:
            ol_idx = lib_view.online_lib_status_filter.findData(snap.online_lib_status_filter)
            if ol_idx >= 0:
                lib_view.online_lib_status_filter.blockSignals(True)
                lib_view.online_lib_status_filter.setCurrentIndex(ol_idx)
                lib_view.online_lib_status_filter.blockSignals(False)
    if hasattr(win, "_online_checked_rids"):
        win._online_checked_rids = set(snap.online_lib_checked_rids)
    if hasattr(win, "_refresh_online_library_view_on_show"):
        win._refresh_online_library_view_on_show(preserve_checks=True)


def restore_converter_scroll(win, snap: UiStateSnapshot) -> None:
    """Восстанавливает позицию скролла таблицы и карточек Конвертера после перенаполнения строк."""
    if snap is None:
        return
    conv_view = getattr(getattr(win, "views", None), "converter", None)
    if conv_view is None:
        return
    if snap.converter_scroll > 0:
        sb = conv_view.table.verticalScrollBar()
        if sb is not None:
            sb.setValue(snap.converter_scroll)
    if snap.converter_cards_scroll > 0:
        csb = conv_view.converter_cards_view.verticalScrollBar()
        if csb is not None:
            csb.setValue(snap.converter_cards_scroll)
