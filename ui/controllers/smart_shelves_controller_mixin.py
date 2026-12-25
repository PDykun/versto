"""Миксин контроллера библиотеки для отображения и управления умными полками (Smart Shelves)."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QTreeWidgetItem

from core.i18n import tr
from core.logger import get_logger
from core.online_libraries import resolve_book_local_file
from core.online_libraries.services import (
    build_online_import_entry,
    is_inpx_source,
)
from core.smart_shelves import (
    SmartShelf,
    SmartShelfItem,
    SmartShelfResult,
    evaluate_smart_shelf,
)
from ui.dialogs import show_themed_message
from ui.dialogs.smart_shelf_dialog import (
    ManageSmartShelvesDialog,
    SmartShelfEditorDialog,
)

if TYPE_CHECKING:
    pass

logger = get_logger("smart_shelves_controller")

SMART_SHELF_SOURCE_PREFIX = "smart:"
_ROLE_SMART_ITEM = Qt.ItemDataRole.UserRole + 31
_KNOWN_BOOK_STATUSES = frozenset({"unread", "want", "reading", "read", "dropped"})


def make_smart_shelf_source_id(shelf_id: int) -> str:
    """Формирует синтетический source_id для умной полки в боковой панели и комбобоксе."""
    return f"{SMART_SHELF_SOURCE_PREFIX}{int(shelf_id)}"


def parse_smart_shelf_source_id(source_id: str) -> int | None:
    """Извлекает id умной полки из синтетического source_id, иначе None."""
    raw = str(source_id or "").strip()
    if not raw.startswith(SMART_SHELF_SOURCE_PREFIX):
        return None
    tail = raw[len(SMART_SHELF_SOURCE_PREFIX):].strip()
    try:
        val = int(tail)
    except ValueError:
        return None
    return val if val > 0 else None


def _format_smart_series(series: str, series_index: str) -> str:
    s = str(series or "").strip()
    if not s:
        return ""
    idx = str(series_index or "").strip()
    return f"{s} #{idx}" if idx else s


class SmartShelvesControllerMixin:
    """Логика вкладки «Умная полка»: вычисление, фильтрация, отправка книг и диалоги."""

    if TYPE_CHECKING:
        def _get_user_state_store(self) -> Any: ...
        def _libv(self, name: str) -> Any: ...
        def _qt_parent(self) -> Any: ...
        def _select_library_source(self, source_id: str, *, preserve_checks: bool = False) -> None: ...
        def enqueue_library_entries(self, entries: Any) -> None: ...
        def _notify_library_info(self, title: str, text: str) -> None: ...
        def _resolve_active_library_books(self, inpx_path: str, rows: list[dict], *, cancel_event: Any = None) -> tuple[list[dict], list]: ...
        def _finish_send_library_books_to_converter(self, resolved: list[dict], missing: list) -> None: ...
        def _start_library_books_to_reader(self, resolved: list[dict], missing: list) -> None: ...

    def _ensure_smart_shelf_state(self) -> None:
        if not hasattr(self, "_smart_shelf_items"):
            self._smart_shelf_items: list[SmartShelfItem] = []
        if not hasattr(self, "_smart_shelf_result"):
            self._smart_shelf_result: SmartShelfResult | None = None
        if not hasattr(self, "_smart_shelf_checked_keys"):
            self._smart_shelf_checked_keys: set[str] = set()
        if not hasattr(self, "_smart_shelf_updating_tree"):
            self._smart_shelf_updating_tree: bool = False

    def _list_smart_shelves(self) -> list[SmartShelf]:
        if not hasattr(self, "_get_user_state_store"):
            return []
        try:
            return list(self._get_user_state_store().list_smart_shelves())
        except Exception as exc:
            logger.warning("Не удалось загрузить список умных полок: %s", exc)
            return []

    def _get_active_smart_shelf(self) -> SmartShelf | None:
        sid = str(getattr(self, "_active_library_source_id", "") or "").strip()
        shelf_id = parse_smart_shelf_source_id(sid)
        if shelf_id is None or not hasattr(self, "_get_user_state_store"):
            return None
        try:
            return self._get_user_state_store().get_smart_shelf(shelf_id)
        except Exception as exc:
            logger.warning("Не удалось получить умную полку #%s: %s", shelf_id, exc)
            return None

    def _get_smart_shelf_inpx_source(self):
        """Возвращает первый доступный INPX-источник для резолва книг INPX из умной полки."""
        if hasattr(self, "_get_online_library_sources"):
            for src in self._get_online_library_sources():
                if is_inpx_source(src):
                    return src
        return None

    def _get_smart_shelf_inpx_index(self):
        idx = getattr(self, "lib_index", None)
        if idx is not None:
            return idx
        inpx_src = self._get_smart_shelf_inpx_source()
        if inpx_src is not None and hasattr(self, "_get_inpx_controller"):
            inpx_path = str(getattr(inpx_src, "inpx_path", "") or "").strip()
            if inpx_path and os.path.isfile(inpx_path):
                try:
                    return self._get_inpx_controller().open_index(inpx_path)
                except Exception as exc:
                    logger.debug("Не удалось открыть INPX-индекс для умной полки: %s", exc)
        return None

    def _evaluate_smart_shelf_now(self, shelf: SmartShelf) -> SmartShelfResult:
        store = self._get_user_state_store()
        inpx_index = self._get_smart_shelf_inpx_index()
        online_index = (
            self._get_online_catalog_index()
            if hasattr(self, "_get_online_catalog_index")
            else None
        )
        source_configs = (
            self._get_online_library_sources()
            if hasattr(self, "_get_online_library_sources")
            else []
        )
        live_keys = (
            self.build_smart_shelf_live_reader_keys()
            if hasattr(self, "build_smart_shelf_live_reader_keys")
            else None
        )
        return evaluate_smart_shelf(
            shelf,
            store,
            inpx_index=inpx_index,
            online_catalog_index=online_index,
            source_configs=source_configs,
            live_reader_keys=live_keys,
        )

    def _inventory_source_label(self, inventory_source: str) -> str:
        key_map = {
            "live": "smart_shelves.inventory_live",
            "snapshot": "smart_shelves.inventory_snapshot",
            "none": "smart_shelves.inventory_none",
        }
        return tr(key_map.get(str(inventory_source or "none"), "smart_shelves.inventory_none"))

    def _smart_shelf_source_label(self, item: SmartShelfItem, source_names: dict[str, str]) -> str:
        if item.source_id and item.source_id in source_names:
            return source_names[item.source_id]
        if item.source_kind == "inpx":
            return tr("smart_shelves.source_badge_inpx")
        if item.source_kind == "local":
            return tr("smart_shelves.source_badge_local")
        return tr("smart_shelves.source_badge_online")

    @staticmethod
    def _smart_shelf_status_label(item: SmartShelfItem) -> str:
        parts: list[str] = []
        st = str(item.status or "").strip()
        if st in _KNOWN_BOOK_STATUSES:
            parts.append(tr(f"smart_shelves.val_status_{st}"))
        if item.rating and item.rating > 0:
            parts.append("★" * min(5, int(item.rating)))
        if item.on_reader:
            parts.append("📱")
        if item.has_highlights:
            parts.append("❝")
        return "  ".join(parts)

    def _refresh_smart_shelf_view_if_active(self) -> None:
        sid = str(getattr(self, "_active_library_source_id", "") or "").strip()
        if parse_smart_shelf_source_id(sid) is not None:
            self._refresh_smart_shelf_view()

    def _refresh_smart_shelf_view(self, *, preserve_checks: bool = False) -> None:
        self._ensure_smart_shelf_state()
        shelf = self._get_active_smart_shelf()
        if shelf is None:
            self._smart_shelf_result = None
            self._smart_shelf_items = []
            self._smart_shelf_checked_keys.clear()
            self._populate_smart_shelf_tree()
            return

        if not preserve_checks:
            self._smart_shelf_checked_keys.clear()

        result = self._evaluate_smart_shelf_now(shelf)
        self._smart_shelf_result = result
        self._smart_shelf_items = list(result.items)
        valid_keys = {it.book_key for it in self._smart_shelf_items}
        self._smart_shelf_checked_keys.intersection_update(valid_keys)

        status_lbl = self._libv("smart_shelf_status_lbl")
        if status_lbl is not None:
            inv_label = self._inventory_source_label(result.inventory_source)
            if result.total_matched == 0:
                status_lbl.setText(tr("smart_shelves.status_empty", inventory=inv_label))
            elif result.truncated:
                status_lbl.setText(
                    tr(
                        "smart_shelves.status_line_truncated",
                        shown=len(result.items),
                        total=result.total_matched,
                        inventory=inv_label,
                    )
                )
            else:
                status_lbl.setText(
                    tr(
                        "smart_shelves.status_line",
                        count=result.total_matched,
                        inventory=inv_label,
                    )
                )

        self._populate_smart_shelf_tree()

    def _on_smart_shelf_search_changed(self, _text: str = "") -> None:
        self._populate_smart_shelf_tree()

    def _populate_smart_shelf_tree(self) -> None:
        self._ensure_smart_shelf_state()
        tree = self._libv("smart_shelf_tree")
        if tree is None:
            return

        search_edit = self._libv("smart_shelf_search_edit")
        query = str(search_edit.text() if search_edit is not None else "").strip().lower()

        source_names: dict[str, str] = {}
        if hasattr(self, "_get_online_library_sources"):
            for src in self._get_online_library_sources():
                source_names[src.source_id] = src.name

        filtered: list[SmartShelfItem] = []
        for item in self._smart_shelf_items:
            if query:
                hay = f"{item.title} {item.author} {item.series}".lower()
                if query not in hay:
                    continue
            filtered.append(item)

        self._smart_shelf_updating_tree = True
        try:
            tree.clear()
            for item in filtered:
                series_txt = _format_smart_series(item.series, item.series_index)
                source_txt = self._smart_shelf_source_label(item, source_names)
                status_txt = self._smart_shelf_status_label(item)
                row = QTreeWidgetItem(
                    [
                        item.title or "—",
                        item.author or "",
                        series_txt,
                        source_txt,
                        status_txt,
                    ]
                )
                row.setFlags(row.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                row.setCheckState(
                    0,
                    Qt.CheckState.Checked
                    if item.book_key in self._smart_shelf_checked_keys
                    else Qt.CheckState.Unchecked,
                )
                row.setData(0, _ROLE_SMART_ITEM, item)
                tree.addTopLevelItem(row)
        finally:
            self._smart_shelf_updating_tree = False

        count_lbl = self._libv("smart_shelf_count_lbl")
        if count_lbl is not None:
            total = len(self._smart_shelf_items)
            shown = len(filtered)
            count_lbl.setText(f"{shown}/{total}" if query else str(total))

        self._update_smart_shelf_action_bar()

    def _on_smart_shelf_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        self._ensure_smart_shelf_state()
        if self._smart_shelf_updating_tree or column != 0 or item is None:
            return
        data = item.data(0, _ROLE_SMART_ITEM)
        if not isinstance(data, SmartShelfItem):
            return
        if item.checkState(0) == Qt.CheckState.Checked:
            self._smart_shelf_checked_keys.add(data.book_key)
        else:
            self._smart_shelf_checked_keys.discard(data.book_key)
        self._update_smart_shelf_action_bar()

    def _clear_smart_shelf_checks(self) -> None:
        self._ensure_smart_shelf_state()
        self._smart_shelf_checked_keys.clear()
        tree = self._libv("smart_shelf_tree")
        if tree is not None:
            self._smart_shelf_updating_tree = True
            try:
                for idx in range(tree.topLevelItemCount()):
                    it = tree.topLevelItem(idx)
                    if it is not None and it.checkState(0) != Qt.CheckState.Unchecked:
                        it.setCheckState(0, Qt.CheckState.Unchecked)
            finally:
                self._smart_shelf_updating_tree = False
        self._update_smart_shelf_action_bar()

    def _update_smart_shelf_action_bar(self) -> None:
        self._ensure_smart_shelf_state()
        bar = self._libv("smart_shelf_action_bar")
        lbl = self._libv("lbl_smart_sel_count")
        count = len(self._smart_shelf_checked_keys)
        if bar is not None:
            bar.setVisible(count > 0)
        if lbl is not None:
            lbl.setText(tr("library.selected_count", count=count))

    def _get_target_smart_shelf_items(self) -> list[SmartShelfItem]:
        self._ensure_smart_shelf_state()
        if self._smart_shelf_checked_keys:
            by_key = {it.book_key: it for it in self._smart_shelf_items}
            return [by_key[k] for k in self._smart_shelf_checked_keys if k in by_key]
        tree = self._libv("smart_shelf_tree")
        if tree is None:
            return []
        cur = tree.currentItem()
        if cur is None:
            return []
        data = cur.data(0, _ROLE_SMART_ITEM)
        return [data] if isinstance(data, SmartShelfItem) else []

    def _resolve_smart_shelf_import_entries(
        self, items: list[SmartShelfItem]
    ) -> tuple[list[dict], list[dict]]:
        """Разделяет выбранные элементы умной полки на готовые file-entries и INPX-строки."""
        file_entries: list[dict] = []
        inpx_rows: list[dict] = []
        sources_by_id = {}
        if hasattr(self, "_get_online_library_sources"):
            sources_by_id = {s.source_id: s for s in self._get_online_library_sources()}

        for it in items:
            if it.source_kind == "inpx" and isinstance(it.inpx_row, dict):
                inpx_rows.append(it.inpx_row)
            elif it.remote_book is not None:
                src = sources_by_id.get(it.source_id)
                pref = src.format_priority if src is not None else None
                local_path, _fmt = resolve_book_local_file(it.remote_book, preferred_formats=pref)
                if local_path and os.path.isfile(local_path):
                    entry = build_online_import_entry(it.remote_book, preferred_formats=pref)
                    if entry.get("path"):
                        file_entries.append(entry)
        return file_entries, inpx_rows

    def _add_smart_shelf_books_to_converter(self) -> None:
        items = self._get_target_smart_shelf_items()
        if not items:
            return
        file_entries, inpx_rows = self._resolve_smart_shelf_import_entries(items)
        if not file_entries and not inpx_rows:
            show_themed_message(
                self._qt_parent(),
                tr("common.info"),
                tr("smart_shelves.msg_no_sendable_selected"),
                "info",
            )
            return

        if file_entries:
            self.enqueue_library_entries(file_entries)
            if not inpx_rows:
                self._notify_library_info(
                    tr("common.info"),
                    tr("library.msg_added_to_converter", count=len(file_entries)),
                )
        if inpx_rows:
            inpx_src = self._get_smart_shelf_inpx_source()
            inpx_path = str(getattr(inpx_src, "inpx_path", "") or "").strip() if inpx_src is not None else ""
            if inpx_path and os.path.isfile(inpx_path):
                resolved, missing = self._resolve_active_library_books(inpx_path, inpx_rows)
                self._finish_send_library_books_to_converter(resolved, missing)
            elif not file_entries:
                show_themed_message(
                    self._qt_parent(),
                    tr("common.warning"),
                    tr("library.warn_no_inpx"),
                    "warning",
                )

    def _send_smart_shelf_books_to_reader(self) -> None:
        if hasattr(self, "_has_blocking_workers") and self._has_blocking_workers():
            show_themed_message(
                self._qt_parent(),
                tr("common.warning"),
                tr("common.busy_workers_warning"),
                "warning",
            )
            return
        items = self._get_target_smart_shelf_items()
        if not items:
            return
        file_entries, inpx_rows = self._resolve_smart_shelf_import_entries(items)
        all_resolved: list[dict] = list(file_entries)
        missing: list = []
        if inpx_rows:
            inpx_src = self._get_smart_shelf_inpx_source()
            inpx_path = str(getattr(inpx_src, "inpx_path", "") or "").strip() if inpx_src is not None else ""
            if inpx_path and os.path.isfile(inpx_path):
                inpx_resolved, inpx_missing = self._resolve_active_library_books(inpx_path, inpx_rows)
                all_resolved.extend(inpx_resolved)
                missing.extend(inpx_missing)
            else:
                missing.extend(inpx_rows)

        if not all_resolved:
            show_themed_message(
                self._qt_parent(),
                tr("common.info"),
                tr("smart_shelves.msg_no_sendable_selected"),
                "info",
            )
            return
        self._start_library_books_to_reader(all_resolved, missing)

    def _edit_active_smart_shelf_clicked(self) -> None:
        shelf = self._get_active_smart_shelf()
        if shelf is None or not hasattr(self, "_get_user_state_store"):
            return
        updated = SmartShelfEditorDialog.edit_or_create(
            self._get_user_state_store(),
            parent=self._qt_parent(),
            shelf=shelf,
            preview_callback=self._evaluate_smart_shelf_now,
        )
        if updated is not None:
            self._on_smart_shelves_changed(select_shelf_id=updated.id)

    def open_manage_smart_shelves_dialog(self) -> None:
        if not hasattr(self, "_get_user_state_store"):
            return
        ManageSmartShelvesDialog.open_modal(
            self._get_user_state_store(),
            parent=self._qt_parent(),
            preview_callback=self._evaluate_smart_shelf_now,
            on_smart_shelves_changed=self._on_smart_shelves_changed,
        )

    def _on_smart_shelves_changed(self, *, select_shelf_id: int | None = None) -> None:
        if hasattr(self, "_rebuild_library_source_rail"):
            self._rebuild_library_source_rail()
        if select_shelf_id is not None:
            self._select_library_source(make_smart_shelf_source_id(select_shelf_id))
            return
        sid = str(getattr(self, "_active_library_source_id", "") or "").strip()
        shelf_id = parse_smart_shelf_source_id(sid)
        if shelf_id is not None:
            if self._get_active_smart_shelf() is not None:
                self._refresh_smart_shelf_view(preserve_checks=True)
            else:
                self._select_library_source("")
