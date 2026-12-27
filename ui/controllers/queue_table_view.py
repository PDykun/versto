"""Миксин представления таблицы очереди QTableWidget, фильтрации, выбора и контекстных меню."""

from __future__ import annotations

import os
from collections.abc import Sequence

from PyQt6.QtCore import QItemSelection, QItemSelectionModel, Qt, QTimer
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import QMenu, QTableWidgetItem

from core.comic_converter import is_comic_convertible_format
from core.comic_importer import is_comic_book_data
from core.config import DEFAULT_OUTPUT_FORMAT
from core.fb2_processor import (
    COVER_PREVIEW_SIZE,
    book_matches_filter,
    copy_meta_dict,
    detect_source_format,
    find_duplicate_item_ids,
    refresh_book_warnings,
)
from core.i18n import tr
from core.queue_models import normalize_book_overrides
from core.queue_services import resolve_effective_item_profile
from core.queue_store import compute_reorder, refresh_duplicates
from ui.controllers.queue_table_menus import ContextMenuActionSpec, QueueTableMenusMixin
from ui.dialogs.common import batch_widget_updates
from ui.pages import PAGE_CONVERTER_INDEX
from ui.pages.refs import get_settings_view_if_built
from ui.undo_commands import (
    RemoveBooksCommand,
    ReorderBooksCommand,
    UpdateBooksCommand,
    snapshot_book_state,
)
from ui.widgets import BOOK_FORMAT_BADGE_ROLE

_META_COLUMN_KEYS = ("last", "first", "mid", "series", "num", "title")
_ALL_COLUMN_KEYS = ("file", "last", "first", "mid", "series", "num", "title", "target", "status")



def _cv(host):
    views = getattr(host, "views", None)
    return getattr(views, "converter", None) if views is not None else None


class QueueTableViewMixin(QueueTableMenusMixin):
    """Работа с QTableWidget очереди: строки, статусы, фильтры, чекбоксы, колонки и меню."""

    files_data: dict[str, dict]

    @staticmethod
    def _make_file_cell_item(item_id, data, *, checked=False):
        display_name = data.get("display_name") or os.path.basename(data.get("path", ""))
        fmt_badge = data.get("source_format")
        if not fmt_badge and data.get("path"):
            fmt_badge = detect_source_format(data.get("path", ""), data.get("archive_entry"))
            data["source_format"] = fmt_badge
        it_file = QTableWidgetItem(display_name)
        it_file.setData(Qt.ItemDataRole.UserRole, item_id)
        if fmt_badge:
            it_file.setData(BOOK_FORMAT_BADGE_ROLE, fmt_badge)
        it_file.setFlags((it_file.flags() & ~Qt.ItemFlag.ItemIsEditable) | Qt.ItemFlag.ItemIsUserCheckable)
        it_file.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        return it_file

    def _format_target_cell_text(self, data):
        if is_comic_book_data(data):
            _prof, out_fmt, _preset = resolve_effective_item_profile(
                data,
                self.app_settings,
                presets_dir=getattr(self, "presets_dir", ""),
                bundled_presets_dir=getattr(self, "bundled_presets_dir", ""),
            )
            if is_comic_convertible_format(out_fmt):
                return self._call_simulate_fbc_target(data["meta"], data)
            path = str(data.get("path") or "")
            return os.path.basename(path) if path else str(data.get("display_name") or "")
        return self._call_simulate_fbc_target(data["meta"], data)

    def _call_simulate_fbc_target(self, meta, data):
        try:
            return self.simulate_fbc_target(meta, data)
        except TypeError:
            return self.simulate_fbc_target(meta)

    def _populate_table_row(self, row, item_id, data, *, checked=False):
        meta = data["meta"]
        it_file = self._make_file_cell_item(item_id, data, checked=checked)
        _cv(self).table.setItem(row, 0, it_file)
        for col_idx, key in enumerate(_META_COLUMN_KEYS, start=1):
            _cv(self).table.setItem(row, col_idx, QTableWidgetItem(meta.get(key, "")))
        it_target = QTableWidgetItem(self._format_target_cell_text(data))
        it_target.setFlags(it_target.flags() & ~Qt.ItemFlag.ItemIsEditable)
        _cv(self).table.setItem(row, 7, it_target)
        _cv(self).table.setItem(
            row,
            8,
            self._make_status_item(data.get("status", ""), data.get("status_error", ""), data.get("warnings")),
        )

    def _repopulate_table_from_files_data(self, selected_id=None, checked_ids=None):
        if not (_cv(self) is not None and getattr(_cv(self), "table", None) is not None):
            return
        checked_set = {str(iid) for iid in (checked_ids or ())} if checked_ids else set()
        self._updating_table_items = True
        was_sorting = _cv(self).table.isSortingEnabled()
        _cv(self).table.setSortingEnabled(False)
        _cv(self).table.setUpdatesEnabled(False)
        try:
            _cv(self).table.setRowCount(len(self.files_data))
            sel_row = -1
            for row, (item_id, data) in enumerate(self.files_data.items()):
                data["item_id"] = item_id
                self._populate_table_row(row, item_id, data, checked=(str(item_id) in checked_set))
                if item_id == selected_id:
                    sel_row = row
            if sel_row >= 0:
                _cv(self).table.selectRow(sel_row)
            elif _cv(self).table.rowCount() > 0:
                _cv(self).table.selectRow(0)
        finally:
            _cv(self).table.setUpdatesEnabled(True)
            _cv(self).table.setSortingEnabled(was_sorting)
            self._updating_table_items = False
        self._refresh_duplicates_state()
        self.apply_table_filter()
        self.update_header_status()

    def _append_imported_entries_to_table(self, prepared):
        first_new_row = None
        self._updating_table_items = True
        was_sorting = _cv(self).table.isSortingEnabled()
        _cv(self).table.setSortingEnabled(False)
        _cv(self).table.setUpdatesEnabled(False)
        try:
            for item_id, entry in prepared:
                row = _cv(self).table.rowCount()
                _cv(self).table.insertRow(row)
                self._populate_table_row(row, item_id, entry)
                self.files_data[item_id] = entry
                if first_new_row is None:
                    first_new_row = row
        finally:
            _cv(self).table.setUpdatesEnabled(True)
            _cv(self).table.setSortingEnabled(was_sorting)
            self._updating_table_items = False
        return first_new_row

    def _rebuild_row_index(self):
        index = {}
        if (_cv(self) is not None and getattr(_cv(self), "table", None) is not None):
            for r in range(_cv(self).table.rowCount()):
                it0 = _cv(self).table.item(r, 0)
                if it0 is not None:
                    index[it0.data(Qt.ItemDataRole.UserRole)] = r
        self._row_by_item_id = index
        return index

    def _find_table_row_by_item_id(self, item_id):
        if not (_cv(self) is not None and getattr(_cv(self), "table", None) is not None):
            return None
        cache = getattr(self, "_row_by_item_id", None)
        if isinstance(cache, dict):
            r = cache.get(item_id)
            if r is not None and 0 <= r < _cv(self).table.rowCount():
                it0 = _cv(self).table.item(r, 0)
                if it0 is not None and it0.data(Qt.ItemDataRole.UserRole) == item_id:
                    return r
        return self._rebuild_row_index().get(item_id)

    def _row_item_ids(self, rows, *, sort_rows=True, deduplicate=True):
        if not rows or not (_cv(self) is not None and getattr(_cv(self), "table", None) is not None):
            return []
        ordered_rows = (
            sorted(set(rows))
            if (sort_rows and deduplicate)
            else (sorted(rows) if sort_rows else (list(dict.fromkeys(rows)) if deduplicate else list(rows)))
        )
        item_ids = []
        for r in ordered_rows:
            it0 = _cv(self).table.item(r, 0)
            if not it0:
                continue
            item_id = it0.data(Qt.ItemDataRole.UserRole)
            if item_id is not None:
                item_ids.append(item_id)
        return item_ids

    def _refresh_row_status_cells(self, item_ids: Sequence[str]) -> None:
        if not item_ids or not (_cv(self) is not None and getattr(_cv(self), "table", None) is not None):
            return
        self._updating_table_items = True
        try:
            for iid in item_ids:
                live_data = self.files_data.get(iid)
                cur_row = self._find_table_row_by_item_id(iid)
                if live_data is not None and cur_row is not None and not live_data.get("status"):
                    _cv(self).table.setItem(
                        cur_row,
                        8,
                        self._make_status_item(
                            "",
                            "",
                            live_data.get("warnings"),
                            live_data.get("is_duplicate", False),
                            content_modified=bool(live_data.get("content_modified", False)),
                            clean_summary=live_data.get("clean_summary"),
                        ),
                    )
        finally:
            self._updating_table_items = False
        self._sync_converter_cards_view()

    def _refresh_all_target_filenames(self):
        if not (_cv(self) is not None and getattr(_cv(self), "table", None) is not None):
            return
        self._updating_table_items = True
        row_index = {}
        try:
            with batch_widget_updates(_cv(self).table, disable_sorting=True):
                for r in range(_cv(self).table.rowCount()):
                    it = _cv(self).table.item(r, 0)
                    if not it:
                        continue
                    item_id = it.data(Qt.ItemDataRole.UserRole)
                    row_index[item_id] = r
                    data = self.files_data.get(item_id)
                    if data:
                        it_target = QTableWidgetItem(self._format_target_cell_text(data))
                        it_target.setFlags(it_target.flags() & ~Qt.ItemFlag.ItemIsEditable)
                        _cv(self).table.setItem(r, 7, it_target)
            self._row_by_item_id = row_index
        finally:
            self._updating_table_items = False
        self._sync_converter_cards_view()

    def _refresh_filename_builder_preview(self):
        sample_meta = next(iter(self.files_data.values()))["meta"] if self.files_data else None
        out_fmt = self.app_settings.get("output_format", DEFAULT_OUTPUT_FORMAT)
        srefs = get_settings_view_if_built(self)
        if srefs is not None:
            fb = getattr(srefs, "filename_builder", None)
            if fb is not None:
                fb.set_context(output_format=out_fmt, sample_meta=sample_meta)
            ttb = getattr(srefs, "title_template_builder", None)
            if ttb is not None:
                ttb.set_context(output_format=out_fmt, sample_meta=sample_meta)

    def render_cover_preview(self, img_bytes, is_modified=False, is_loading: bool = False):
        if not img_bytes:
            _cv(self).cover_preview_lbl.setPixmap(QPixmap())
            _cv(self).cover_preview_lbl.setText(
                tr("library.cover_loading") if is_loading else tr("converter.cover_missing")
            )
            _cv(self).cover_info_label.setText(tr("converter.cover_size_empty"))
            return

        pixmap = QPixmap()
        pixmap.loadFromData(img_bytes)
        scaled = pixmap.scaled(
            COVER_PREVIEW_SIZE[0],
            COVER_PREVIEW_SIZE[1],
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        _cv(self).cover_preview_lbl.setPixmap(scaled)
        status = tr("converter.cover_modified") if is_modified else ""
        _cv(self).cover_info_label.setText(tr("converter.cover_size", w=pixmap.width(), h=pixmap.height(), status=status))

    def _format_status_text(self, status_code):
        mapping = {
            "running": tr("converter.status_running"),
            "ok": tr("converter.status_ok"),
            "error": tr("converter.status_error"),
            "cancelled": tr("converter.status_cancelled"),
            "skipped": tr("converter.status_skipped"),
        }
        return mapping.get(status_code or "", "")

    def _make_status_item(
        self,
        status_code="",
        error_msg="",
        warnings=None,
        is_duplicate=False,
        on_reader=False,
        content_modified=False,
        clean_summary=None,
    ):
        txt = self._format_status_text(status_code)
        tooltip_parts = [str(error_msg)] if error_msg else []
        if not status_code:
            if warnings:
                txt = tr("converter.status_warnings", count=len(warnings))
                tooltip_parts.extend(f"⚠ {tr(f'inspector.warn_{code}', count=1)}" for code in warnings)
            elif content_modified:
                txt = tr("converter.status_cleaned")
            elif is_duplicate:
                txt = tr("converter.status_duplicate")
            elif on_reader:
                txt = tr("reader.badge_on_reader")
            if is_duplicate:
                tooltip_parts.append(f"≈ {tr('converter.tooltip_duplicate')}")
        if content_modified:
            removed_cnt = int((clean_summary or {}).get("total_removed", 0) or 0)
            tooltip_parts.append(f"✦ {tr('converter.tooltip_cleaned', count=removed_cnt)}")
        if on_reader:
            reader_tip = (
                self.get_reader_highlight_tooltip()
                if hasattr(self, "get_reader_highlight_tooltip")
                else tr("reader.tooltip_on_reader")
            )
            tooltip_parts.append(reader_tip)
        it = QTableWidgetItem(txt)
        it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
        if (
            on_reader
            and not status_code
            and not warnings
            and not content_modified
            and not is_duplicate
            and hasattr(self, "_get_reader_highlight_color")
        ):
            it.setForeground(self._get_reader_highlight_color())
        if tooltip_parts:
            it.setToolTip("\n".join(tooltip_parts))
        return it

    def _refresh_converter_reader_highlights(self):
        if not (_cv(self) is not None and getattr(_cv(self), "table", None) is not None):
            return
        self._updating_table_items = True
        try:
            with batch_widget_updates(_cv(self).table, disable_sorting=True):
                for r in range(_cv(self).table.rowCount()):
                    it0 = _cv(self).table.item(r, 0)
                    if not it0:
                        continue
                    iid = it0.data(Qt.ItemDataRole.UserRole)
                    data = self.files_data.get(iid)
                    if not data:
                        continue
                    on_reader = hasattr(self, "is_converter_book_on_reader") and self.is_converter_book_on_reader(data)
                    it_target = _cv(self).table.item(r, 7)
                    if it_target is not None:
                        if on_reader and hasattr(self, "_get_reader_highlight_color"):
                            it_target.setForeground(self._get_reader_highlight_color())
                            reader_tip = (
                                self.get_reader_highlight_tooltip()
                                if hasattr(self, "get_reader_highlight_tooltip")
                                else tr("reader.tooltip_on_reader")
                            )
                            it_target.setToolTip(reader_tip)
                        else:
                            it_target.setData(Qt.ItemDataRole.ForegroundRole, None)
                            it_target.setToolTip("")
                    if not data.get("status"):
                        _cv(self).table.setItem(
                            r,
                            8,
                            self._make_status_item(
                                "",
                                "",
                                data.get("warnings"),
                                data.get("is_duplicate", False),
                                on_reader=on_reader,
                                content_modified=bool(data.get("content_modified", False)),
                                clean_summary=data.get("clean_summary"),
                            ),
                        )
        finally:
            self._updating_table_items = False
        self._sync_converter_cards_view()

    def _refresh_duplicates_state(self):
        dup_ids = refresh_duplicates(self.files_data)
        if (_cv(self) is not None and getattr(_cv(self), "btn_remove_duplicates", None) is not None):
            cnt = len(dup_ids)
            _cv(self).btn_remove_duplicates.setText(tr("converter.btn_remove_duplicates"))
            if hasattr(_cv(self).btn_remove_duplicates, "set_badge_count"):
                _cv(self).btn_remove_duplicates.set_badge_count(cnt)
            _cv(self).btn_remove_duplicates.setVisible(cnt > 0)
        self._refresh_converter_reader_highlights()
        return dup_ids

    def remove_duplicate_books(self):
        if not (_cv(self) is not None and getattr(_cv(self), "table", None) is not None):
            return
        dup_ids = find_duplicate_item_ids(self.files_data)
        if not dup_ids:
            return
        removed_entries = []
        for r in range(_cv(self).table.rowCount()):
            it0 = _cv(self).table.item(r, 0)
            if not it0:
                continue
            iid = it0.data(Qt.ItemDataRole.UserRole)
            if iid in dup_ids and iid in self.files_data:
                removed_entries.append((r, iid, self.files_data[iid]))
        if removed_entries:
            self.undo_stack.push(
                RemoveBooksCommand(
                    self._host_or_self(),
                    removed_entries,
                    tr("converter.undo_remove_duplicates", count=len(removed_entries)),
                )
            )

    def _set_item_outputs(self, item_id, paths):
        data = self.files_data.get(item_id)
        if data is not None:
            data["converted_outputs"] = [p for p in (paths or []) if p and os.path.isfile(p)]

    def _schedule_status_filter_refresh(self):
        self._status_filter_dirty = True
        timer = getattr(self, "_status_filter_coalesce_timer", None)
        if timer is None:
            parent = self._qt_parent()
            timer = QTimer(parent)
            timer.setSingleShot(True)
            timer.setInterval(120)
            timer.timeout.connect(self._flush_table_filter_refresh)
            self._status_filter_coalesce_timer = timer
        if not timer.isActive():
            timer.start(120)

    def _flush_table_filter_refresh(self):
        timer = getattr(self, "_status_filter_coalesce_timer", None)
        if timer is not None and timer.isActive():
            timer.stop()
        if getattr(self, "_status_filter_dirty", False):
            self._status_filter_dirty = False
            self.apply_table_filter()

    def _set_item_status(self, item_id, status_code, error_msg=""):
        data = self.files_data.get(item_id)
        warnings = None
        if data is not None:
            data["status"] = status_code
            data["status_error"] = error_msg
            if status_code == "running":
                data["progress"] = 0.5
            elif status_code in ("ok", "skipped"):
                data["progress"] = 1.0
            else:
                data["progress"] = 0.0
            warnings = data.get("warnings")
        if (_cv(self) is not None and getattr(_cv(self), "converter_inspector", None) is not None):
            _cv(self).converter_inspector.sync_batch_settings()
        if not (_cv(self) is not None and getattr(_cv(self), "table", None) is not None):
            return
        r = self._find_table_row_by_item_id(item_id)
        if r is not None:
            self._updating_table_items = True
            try:
                _cv(self).table.setItem(r, 8, self._make_status_item(status_code, error_msg, warnings))
            finally:
                self._updating_table_items = False
        cards_model = (getattr(_cv(self), "converter_cards_model", None) if _cv(self) is not None else None)
        if cards_model is not None:
            cards_model.notify_item_changed(item_id)
        status_filter = getattr(self, "_table_status_filter", "all")
        if status_filter == "all":
            return
        if r is not None and data is not None:
            query = _cv(self).search_edit.text() if (_cv(self) is not None and getattr(_cv(self), "search_edit", None) is not None) else ""
            it_target = _cv(self).table.item(r, 7)
            target_name = it_target.text() if it_target else ""
            visible = book_matches_filter(data, query=query, status_filter=status_filter, target_name=target_name)
            _cv(self).table.setRowHidden(r, not visible)
        self._schedule_status_filter_refresh()

    def focus_table_search(self):
        if hasattr(self, "pages") and self.pages.currentIndex() != PAGE_CONVERTER_INDEX:
            self.switch_page(PAGE_CONVERTER_INDEX)
        if (_cv(self) is not None and getattr(_cv(self), "search_edit", None) is not None):
            _cv(self).search_edit.setFocus()
            _cv(self).search_edit.selectAll()

    def on_table_filter_changed(self, _text=None):
        timer = getattr(self, "_table_search_debounce_timer", None)
        if timer is None:
            parent = self._qt_parent()
            timer = QTimer(parent)
            timer.setSingleShot(True)
            timer.setInterval(180)
            timer.timeout.connect(self.apply_table_filter)
            self._table_search_debounce_timer = timer
        timer.start(180)

    def on_status_filter_changed(self, val):
        self._table_status_filter = val if val in ("all", "pending", "ok", "error", "warnings") else "all"
        self.apply_table_filter()

    def apply_table_filter(self):
        if not (_cv(self) is not None and getattr(_cv(self), "table", None) is not None):
            return
        query = _cv(self).search_edit.text() if (_cv(self) is not None and getattr(_cv(self), "search_edit", None) is not None) else ""
        status_filter = getattr(self, "_table_status_filter", "all")
        total = _cv(self).table.rowCount()
        shown = 0
        with batch_widget_updates(_cv(self).table, disable_sorting=False):
            for r in range(total):
                it0 = _cv(self).table.item(r, 0)
                if not it0:
                    _cv(self).table.setRowHidden(r, False)
                    shown += 1
                    continue
                item_id = it0.data(Qt.ItemDataRole.UserRole)
                data = self.files_data.get(item_id)
                if data is None:
                    _cv(self).table.setRowHidden(r, False)
                    shown += 1
                    continue
                it_target = _cv(self).table.item(r, 7)
                target_name = it_target.text() if it_target else ""
                visible = book_matches_filter(data, query=query, status_filter=status_filter, target_name=target_name)
                _cv(self).table.setRowHidden(r, not visible)
                if visible:
                    shown += 1
        if (_cv(self) is not None and getattr(_cv(self), "table_empty_overlay", None) is not None):
            _cv(self).table_empty_overlay.setVisible(total == 0)
        if (_cv(self) is not None and getattr(_cv(self), "btn_clear", None) is not None):
            _cv(self).btn_clear.setEnabled(total > 0)
        if hasattr(self, "_sync_converter_cover_panel_visibility"):
            self._sync_converter_cover_panel_visibility()
        if (_cv(self) is not None and getattr(_cv(self), "lbl_filter_count", None) is not None):
            _cv(self).lbl_filter_count.setText(tr("converter.filter_count", shown=shown, total=total))
        self._sync_select_all_header_state()
        self._update_convert_selected_button()
        active_rows = self._get_active_visible_rows()
        self._update_selection_action_bar(active_rows)
        if (_cv(self) is not None and getattr(_cv(self), "converter_inspector", None) is not None):
            _cv(self).converter_inspector.sync_selection(active_rows)
        self._sync_converter_cards_view()

    def _update_undo_redo_ui(self, *_args):
        from PyQt6 import sip

        stack = getattr(self, "undo_stack", None)
        if stack is None or sip.isdeleted(stack):
            return
        cv = _cv(self)
        if cv is None:
            return
        btn_undo = getattr(cv, "btn_undo", None)
        if btn_undo is not None and not sip.isdeleted(btn_undo):
            btn_undo.setEnabled(stack.canUndo())
            utxt = stack.undoText()
            btn_undo.setToolTip(f"{tr('converter.btn_undo')}: {utxt}" if utxt else tr("converter.btn_undo"))
        btn_redo = getattr(cv, "btn_redo", None)
        if btn_redo is not None and not sip.isdeleted(btn_redo):
            btn_redo.setEnabled(stack.canRedo())
            rtxt = stack.redoText()
            btn_redo.setToolTip(f"{tr('converter.btn_redo')}: {rtxt}" if rtxt else tr("converter.btn_redo"))

    def undo_last_action(self):
        if hasattr(self, "undo_stack") and self.undo_stack.canUndo():
            self.undo_stack.undo()

    def redo_last_action(self):
        if hasattr(self, "undo_stack") and self.undo_stack.canRedo():
            self.undo_stack.redo()

    def _apply_book_snapshots(self, pairs):
        if not (_cv(self) is not None and getattr(_cv(self), "table", None) is not None):
            return
        row_by_id = self._rebuild_row_index()
        self._updating_table_items = True
        try:
            for item_id, snap in pairs:
                data = self.files_data.get(item_id)
                if data is None:
                    continue
                new_meta = copy_meta_dict(snap["meta"])
                data["meta"] = new_meta
                if "meta_source" in snap:
                    data["meta_source"] = str(snap.get("meta_source") or "file")
                data["cover_bytes"] = snap.get("cover_bytes")
                data["cover_mime"] = snap.get("cover_mime")
                data["cover_modified"] = bool(snap.get("cover_modified", False))
                if "overrides" in snap:
                    data["overrides"] = normalize_book_overrides(snap.get("overrides"))
                prev_cleaned = str(data.get("cleaned_xml_path") or "")
                prev_content_mod = bool(data.get("content_modified", False))
                if "cleaned_xml_path" in snap:
                    data["cleaned_xml_path"] = str(snap.get("cleaned_xml_path") or "")
                if "content_modified" in snap:
                    data["content_modified"] = bool(snap.get("content_modified", False))
                if "clean_summary" in snap:
                    csum = snap.get("clean_summary")
                    data["clean_summary"] = dict(csum) if isinstance(csum, dict) else None
                if (
                    str(data.get("cleaned_xml_path") or "") != prev_cleaned
                    or bool(data.get("content_modified", False)) != prev_content_mod
                ):
                    data["converted_outputs"] = []
                refresh_book_warnings(data)
                r = row_by_id.get(item_id)
                if r is not None:
                    for idx_c, key in enumerate(_META_COLUMN_KEYS, start=1):
                        cell = _cv(self).table.item(r, idx_c)
                        if cell is not None:
                            cell.setText(new_meta.get(key, ""))
                        else:
                            _cv(self).table.setItem(r, idx_c, QTableWidgetItem(new_meta.get(key, "")))
                    it_target = QTableWidgetItem(self._format_target_cell_text(data))
                    it_target.setFlags(it_target.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    _cv(self).table.setItem(r, 7, it_target)
                    if not data.get("status"):
                        _cv(self).table.setItem(
                            r,
                            8,
                            self._make_status_item(
                                "",
                                "",
                                data.get("warnings"),
                                content_modified=bool(data.get("content_modified", False)),
                                clean_summary=data.get("clean_summary"),
                            ),
                        )
        finally:
            self._updating_table_items = False
        self._refresh_duplicates_state()
        self.apply_table_filter()
        self.on_table_selection_changed()
        self._refresh_filename_builder_preview()
        self._sync_lan_server_if_running()

    def _remove_items_by_ids(self, item_ids):
        if not (_cv(self) is not None and getattr(_cv(self), "table", None) is not None):
            return
        drop = set(item_ids)
        first_removed_row = None
        self._updating_table_items = True
        _cv(self).table.setUpdatesEnabled(False)
        try:
            for r in range(_cv(self).table.rowCount() - 1, -1, -1):
                it0 = _cv(self).table.item(r, 0)
                if it0 and it0.data(Qt.ItemDataRole.UserRole) in drop:
                    first_removed_row = r
                    _cv(self).table.removeRow(r)
            for iid in drop:
                self.files_data.pop(iid, None)
            if _cv(self).table.rowCount() > 0 and first_removed_row is not None:
                _cv(self).table.selectRow(min(first_removed_row, _cv(self).table.rowCount() - 1))
        finally:
            _cv(self).table.setUpdatesEnabled(True)
            self._updating_table_items = False
        self._refresh_duplicates_state()
        self.apply_table_filter()
        self.on_table_selection_changed()
        self.update_header_status()
        self._refresh_filename_builder_preview()
        self._sync_lan_server_if_running()

    def _restore_removed_items(self, removed_entries):
        if not (_cv(self) is not None and getattr(_cv(self), "table", None) is not None):
            return
        self._updating_table_items = True
        was_sorting = _cv(self).table.isSortingEnabled()
        _cv(self).table.setSortingEnabled(False)
        _cv(self).table.setUpdatesEnabled(False)
        try:
            restored_rows = []
            for row_idx, item_id, data in sorted(removed_entries, key=lambda x: x[0]):
                data["item_id"] = item_id
                self.files_data[item_id] = data
                pos = max(0, min(row_idx, _cv(self).table.rowCount()))
                _cv(self).table.insertRow(pos)
                self._populate_table_row(pos, item_id, data)
                restored_rows.append(pos)
            _cv(self).table.clearSelection()
            for r in restored_rows:
                _cv(self).table.selectRow(r)
        finally:
            _cv(self).table.setUpdatesEnabled(True)
            _cv(self).table.setSortingEnabled(was_sorting)
            self._updating_table_items = False
        self._refresh_duplicates_state()
        self.apply_table_filter()
        self.on_table_selection_changed()
        self.update_header_status()
        self._refresh_filename_builder_preview()
        self._sync_lan_server_if_running()

    def _apply_table_order(self, ordered_ids, selected_ids=None):
        if not (_cv(self) is not None and getattr(_cv(self), "table", None) is not None):
            return
        checked_ids = set()
        for r in range(_cv(self).table.rowCount()):
            it0 = _cv(self).table.item(r, 0)
            if it0 is not None and it0.checkState() == Qt.CheckState.Checked:
                checked_ids.add(it0.data(Qt.ItemDataRole.UserRole))
        selected_set = set(selected_ids or [])
        existing_order = [iid for iid in ordered_ids if iid in self.files_data]
        existing_set = set(existing_order)
        remaining = [iid for iid in self.files_data.keys() if iid not in existing_set]
        final_order = existing_order + remaining

        self.files_data = {iid: self.files_data[iid] for iid in final_order}

        self._updating_table_items = True
        was_sorting = _cv(self).table.isSortingEnabled()
        _cv(self).table.setSortingEnabled(False)
        _cv(self).table.horizontalHeader().setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        _cv(self).table.setUpdatesEnabled(False)
        try:
            _cv(self).table.setRowCount(0)
            selected_rows = []
            for iid in final_order:
                row = _cv(self).table.rowCount()
                _cv(self).table.insertRow(row)
                self._populate_table_row(row, iid, self.files_data[iid], checked=(iid in checked_ids))
                if iid in selected_set:
                    selected_rows.append(row)
            _cv(self).table.clearSelection()
            for r in selected_rows:
                _cv(self).table.selectRow(r)
        finally:
            _cv(self).table.setUpdatesEnabled(True)
            if was_sorting:
                _cv(self).table.setSortingEnabled(True)
            self._updating_table_items = False
        self.apply_table_filter()
        self.on_table_selection_changed()

    def move_selected_rows(self, delta):
        """Перемещает выбранные видимые строки таблицы вверх (delta=-1) или вниз (delta=+1)."""
        if not (_cv(self) is not None and getattr(_cv(self), "table", None) is not None) or delta == 0:
            return
        row_count = _cv(self).table.rowCount()
        visible_rows = [r for r in range(row_count) if not _cv(self).table.isRowHidden(r)]
        selected_rows = sorted(
            {idx.row() for idx in _cv(self).table.selectionModel().selectedRows() if not _cv(self).table.isRowHidden(idx.row())}
        )
        before_order = []
        for r in range(row_count):
            it0 = _cv(self).table.item(r, 0)
            if it0:
                before_order.append(it0.data(Qt.ItemDataRole.UserRole))
        if len(before_order) != row_count:
            return

        reordered = compute_reorder(before_order, visible_rows, selected_rows, delta)
        if reordered is None:
            return
        after_order, selected_ids = reordered
        self.undo_stack.push(
            ReorderBooksCommand(
                self._host_or_self(),
                before_order,
                after_order,
                selected_ids=selected_ids,
                text=tr("converter.undo_move", count=len(selected_ids)),
            )
        )

    def remove_book_rows(self, rows):
        if not rows:
            return
        removed_entries = []
        for r in sorted(set(rows)):
            it0 = _cv(self).table.item(r, 0)
            if not it0:
                continue
            item_id = it0.data(Qt.ItemDataRole.UserRole)
            data = self.files_data.get(item_id)
            if data is not None:
                removed_entries.append((r, item_id, data))
        if removed_entries:
            self.undo_stack.push(
                RemoveBooksCommand(
                    self._host_or_self(),
                    removed_entries,
                    tr("converter.undo_remove", count=len(removed_entries)),
                )
            )

    def clear_list(self):
        if not self.files_data and _cv(self).table.rowCount() == 0:
            return
        removed_entries = []
        for r in range(_cv(self).table.rowCount()):
            it0 = _cv(self).table.item(r, 0)
            if not it0:
                continue
            item_id = it0.data(Qt.ItemDataRole.UserRole)
            data = self.files_data.get(item_id)
            if data is not None:
                removed_entries.append((r, item_id, data))
        if removed_entries:
            self.undo_stack.push(
                RemoveBooksCommand(
                    self._host_or_self(), removed_entries, tr("converter.undo_clear", count=len(removed_entries))
                )
            )
            return
        _cv(self).table.setRowCount(0)
        self.files_data.clear()
        _cv(self).btn_replace_cover.setEnabled(False)
        _cv(self).btn_reset_cover.setEnabled(False)
        if (_cv(self) is not None and getattr(_cv(self), "btn_lookup_online", None) is not None):
            _cv(self).btn_lookup_online.setEnabled(False)
        if (_cv(self) is not None and getattr(_cv(self), "btn_cover_studio", None) is not None):
            _cv(self).btn_cover_studio.setEnabled(False)
        self._update_convert_selected_button(0)
        self.render_cover_preview(None)
        self.apply_table_filter()
        self.update_header_status()

    def on_table_double_click(self, item):
        if item is None or item.column() in (0, 7, 8):
            return
        _cv(self).table.editItem(item)

    def on_table_item_changed(self, item):
        if getattr(self, "_updating_table_items", False) or item is None:
            return
        row, col = item.row(), item.column()
        if col == 0:
            self._sync_selection_ui_after_check_change()
            return
        if col in (7, 8):
            return
        it0 = _cv(self).table.item(row, 0)
        if not it0:
            return
        item_id = it0.data(Qt.ItemDataRole.UserRole)
        data = self.files_data.get(item_id)
        if not data:
            return

        col_key = _ALL_COLUMN_KEYS[col]
        new_val = item.text().strip()
        old_val = data["meta"].get(col_key, "")

        if old_val == new_val:
            if item.text() != new_val:
                self._updating_table_items = True
                try:
                    item.setText(new_val)
                finally:
                    self._updating_table_items = False
            return

        before = snapshot_book_state(data)
        after_meta = dict(before["meta"])
        after_meta[col_key] = new_val
        after = {**before, "meta": after_meta}
        cols_labels = tr("converter.columns")
        col_label = cols_labels[col] if isinstance(cols_labels, list) and col < len(cols_labels) else col_key
        self.undo_stack.push(
            UpdateBooksCommand(
                self._host_or_self(),
                [{"item_id": item_id, "before": before, "after": after}],
                tr("converter.undo_edit_cell", col=col_label),
            )
        )

    def _sync_converter_cards_view(self):
        cards_view = (getattr(_cv(self), "converter_cards_view", None) if _cv(self) is not None else None)
        cards_model = (getattr(_cv(self), "converter_cards_model", None) if _cv(self) is not None else None)
        if cards_view is None or cards_model is None or not (_cv(self) is not None and getattr(_cv(self), "table", None) is not None):
            return
        visible_rows = []
        total_rows = _cv(self).table.rowCount()
        for r in range(total_rows):
            if _cv(self).table.isRowHidden(r):
                continue
            it0 = _cv(self).table.item(r, 0)
            if it0 is None:
                continue
            item_id = it0.data(Qt.ItemDataRole.UserRole)
            data = self.files_data.get(item_id)
            if data is None:
                continue
            checked = it0.checkState() == Qt.CheckState.Checked
            visible_rows.append((r, item_id, data, checked))
        checker = self.is_converter_book_on_reader if hasattr(self, "is_converter_book_on_reader") else None
        settings = self.app_settings if isinstance(getattr(self, "app_settings", None), dict) else {}
        self._syncing_cards_selection = True
        try:
            cards_model.rebuild(visible_rows, settings, on_reader_checker=checker)
            cards_view.set_empty_state_visible(total_rows == 0)
        finally:
            self._syncing_cards_selection = False
        self._sync_cards_selection_from_table()

    def _sync_cards_checked_states_from_table(self):
        cards_model = (getattr(_cv(self), "converter_cards_model", None) if _cv(self) is not None else None)
        if cards_model is None or not (_cv(self) is not None and getattr(_cv(self), "table", None) is not None):
            return
        for r in range(_cv(self).table.rowCount()):
            it0 = _cv(self).table.item(r, 0)
            if it0 is None:
                continue
            item_id = it0.data(Qt.ItemDataRole.UserRole)
            if item_id is not None:
                cards_model.set_item_checked(item_id, it0.checkState() == Qt.CheckState.Checked)

    def _sync_cards_selection_from_table(self):
        if getattr(self, "_syncing_cards_selection", False):
            return
        cards_view = (getattr(_cv(self), "converter_cards_view", None) if _cv(self) is not None else None)
        cards_model = (getattr(_cv(self), "converter_cards_model", None) if _cv(self) is not None else None)
        if cards_view is None or cards_model is None or not (_cv(self) is not None and getattr(_cv(self), "table", None) is not None):
            return
        sel_model = cards_view.selectionModel()
        if sel_model is None:
            return
        selected_rows = self._get_selected_visible_rows()
        selection = QItemSelection()
        for r in selected_rows:
            it0 = _cv(self).table.item(r, 0)
            if it0 is None:
                continue
            item_id = it0.data(Qt.ItemDataRole.UserRole)
            card_row = cards_model.row_for_item_id(item_id)
            if card_row is not None:
                idx = cards_model.index(card_row, 0)
                selection.select(idx, idx)
        self._syncing_cards_selection = True
        try:
            sel_model.select(selection, QItemSelectionModel.SelectionFlag.ClearAndSelect)
        finally:
            self._syncing_cards_selection = False

    def on_cards_selection_changed(self):
        if getattr(self, "_syncing_cards_selection", False):
            return
        cards_view = (getattr(_cv(self), "converter_cards_view", None) if _cv(self) is not None else None)
        cards_model = (getattr(_cv(self), "converter_cards_model", None) if _cv(self) is not None else None)
        if cards_view is None or cards_model is None or not (_cv(self) is not None and getattr(_cv(self), "table", None) is not None):
            return
        sel_model = cards_view.selectionModel()
        tbl_sel_model = _cv(self).table.selectionModel()
        if sel_model is None or tbl_sel_model is None:
            return
        table_rows = []
        for idx in sel_model.selectedIndexes():
            entry = cards_model.entry_at(idx.row())
            if isinstance(entry, dict) and entry.get("kind") == "book":
                tr_idx = self._find_table_row_by_item_id(entry.get("item_id"))
                if tr_idx is not None:
                    table_rows.append(tr_idx)
        tbl_selection = QItemSelection()
        col_last = max(0, _cv(self).table.columnCount() - 1)
        tbl_model = _cv(self).table.model()
        for r in sorted(set(table_rows)):
            tbl_selection.select(tbl_model.index(r, 0), tbl_model.index(r, col_last))
        self._syncing_cards_selection = True
        try:
            tbl_sel_model.select(
                tbl_selection,
                QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows,
            )
        finally:
            self._syncing_cards_selection = False

    def on_card_checkbox_toggled(self, item_id: str):
        row = self._find_table_row_by_item_id(item_id)
        if row is not None:
            self.toggle_check_state_for_rows([row])

    def on_card_double_clicked(self, item_id: str):
        row = self._find_table_row_by_item_id(item_id)
        if row is None:
            return
        _cv(self).table.selectRow(row)
        if hasattr(self, "edit_book_row"):
            self.edit_book_row(row, item_id)

    def on_card_context_menu(self, item_id: str, global_pos):
        row = self._find_table_row_by_item_id(item_id)
        if row is None:
            return
        selected_rows = self._get_active_visible_rows()
        if row not in selected_rows:
            _cv(self).table.selectRow(row)
            selected_rows = [row]
        primary_id = item_id if len(selected_rows) == 1 else None
        specs = self._build_table_context_menu_spec(selected_rows, row, primary_id)
        self._exec_declarative_menu(specs, global_pos)

    def on_card_quick_action(self, item_id: str, action_name: str, global_pos):
        row = self._find_table_row_by_item_id(item_id)
        if row is None:
            return
        data = self.files_data.get(item_id)
        if action_name == "edit":
            _cv(self).table.selectRow(row)
            if hasattr(self, "edit_book_row"):
                self.edit_book_row(row, item_id)
        elif action_name == "preview":
            _cv(self).table.selectRow(row)
            if data and is_comic_book_data(data) and hasattr(self, "open_comic_preview_row"):
                self.open_comic_preview_row(row, item_id)
            elif hasattr(self, "open_selected_book_in_eink_preview"):
                self.open_selected_book_in_eink_preview()
        elif action_name == "convert":
            _cv(self).table.selectRow(row)
            if hasattr(self, "convert_selected"):
                self.convert_selected()
        elif action_name == "more":
            self.on_card_context_menu(item_id, global_pos)

    def on_converter_view_mode_changed(self, mode: str, *, save: bool = True):
        clean = "table" if str(mode or "").strip().lower() == "table" else "cards"
        stack = (getattr(_cv(self), "converter_queue_stack", None) if _cv(self) is not None else None)
        if stack is not None:
            stack.setCurrentIndex(1 if clean == "table" else 0)
        switch = (getattr(_cv(self), "converter_view_switch", None) if _cv(self) is not None else None)
        if switch is not None and switch.get() != clean:
            switch.set(clean)
        if isinstance(getattr(self, "app_settings", None), dict):
            self.app_settings["converter_view_mode"] = clean
            if save and hasattr(self, "save_app_settings"):
                self.save_app_settings()
        if clean == "cards":
            self._sync_converter_cards_view()


__all__ = [
    "ContextMenuActionSpec",
    "QMenu",
    "QueueTableMenusMixin",
    "QueueTableViewMixin",
]
