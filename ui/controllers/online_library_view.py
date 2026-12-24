"""Представление (дерево каталога, выбор, экспорт и контекстное меню) сетевых библиотек."""

from __future__ import annotations

import os
import re
import sqlite3

from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtGui import QAction, QDesktopServices
from PyQt6.QtWidgets import QFileDialog, QMenu, QTreeWidgetItem

from core.error_messages import format_user_error
from core.fs_utils import atomic_write_text
from core.i18n import LOCALE, tr
from core.library_services import build_shelf_membership_list
from core.logger import get_logger
from core.online_libraries import (
    MEDIA_TYPE_COMIC,
    MEDIA_TYPE_TEXT,
    PROVIDER_AUTHOR_TODAY,
    PROVIDER_LITRES,
    OnlineLibraryCatalogIndex,
    RemoteBook,
    get_book_local_files,
    get_provider_descriptor,
    is_plugin_provider_type,
    resolve_book_local_file,
)
from core.online_libraries.services import (
    can_write_back_local_book,
    describe_book_status_tooltip,
    filter_undownloaded_books,
    format_book_series,
    get_book_web_url,
    is_inpx_source,
    is_local_cbr_book,
    is_local_folder_source,
    make_online_book_key,
    make_online_book_tracker_row,
    render_undownloaded_books_html,
    summarize_selected_books,
)
from ui.controllers.library_tree_view import (
    apply_tracker_item_presentation,
    get_tracker_status_labels,
)
from ui.controllers.online_library_rail_mixin import (  # noqa: F401
    _ROLE_ONLINE_RAW_TITLE,
    _ROLE_REMOTE_ID,
    ONLINE_RAIL_WIDTH_COLLAPSED,
    ONLINE_RAIL_WIDTH_EXPANDED,
    OnlineLibraryRailMixin,
)
from ui.dialogs import show_themed_message
from ui.dialogs.library_dialogs import make_color_dot_icon

logger = get_logger("online_library_view")


class OnlineLibraryViewMixin(OnlineLibraryRailMixin):
    """Миксин UI-представления сетевых библиотек: левый rail, дерево книг, подсветка ридера и меню."""

    def _refresh_online_books_view(self, *, select_remote_id: str | None = None) -> None:
        self._ensure_online_library_state()
        self._invalidate_online_undownloaded_cache()
        src = self._get_online_source_by_id(self._active_library_source_id)
        if src is None:
            self._clear_online_book_details()
            return

        is_local = is_local_folder_source(src)
        self._sync_online_toolbar_for_source(src)

        title_lbl = self._libv("online_lib_title_lbl")
        if title_lbl is not None:
            if src.provider_type == PROVIDER_AUTHOR_TODAY:
                ptype_label = "Author.Today"
            elif src.provider_type == PROVIDER_LITRES:
                ptype_label = "LitRes"
            elif is_local:
                ptype_label = tr("online_lib.provider_local_folder_short")
            elif is_plugin_provider_type(src.provider_type):
                desc = get_provider_descriptor(src.provider_type)
                ptype_label = (
                    desc.display_name
                    if desc is not None
                    else f"{src.provider_type} — {tr('online_lib.plugin_unavailable_short')}"
                )
            else:
                ptype_label = src.provider_type.upper()
            title_lbl.setText(f"{src.name}  ({ptype_label})")

        media_types = tuple(src.include_media_types or (MEDIA_TYPE_TEXT,))
        allow_comics = MEDIA_TYPE_COMIC in media_types

        search_edit = self._libv("online_lib_search_edit")
        query = search_edit.text().strip() if search_edit is not None else ""

        status_combo = self._libv("online_lib_status_filter")
        status_filter = str(status_combo.currentData() or "all") if status_combo is not None else "all"
        query_media_types = media_types
        if is_local and status_filter == "text":
            query_media_types = (MEDIA_TYPE_TEXT,)
            query_status_filter = "all"
        elif is_local and status_filter == "comic":
            query_media_types = (MEDIA_TYPE_COMIC,)
            query_status_filter = "all"
        else:
            query_status_filter = "all" if status_filter == "on_reader" else status_filter

        db_path = os.path.abspath(self._online_catalog_db_path())
        source_id = src.source_id
        last_sync_ts = src.last_sync_ts

        def _run_query(
            p: str = db_path,
            sid: str = source_id,
            mtypes: tuple[str, ...] = media_types,
            local_flag: bool = is_local,
            q: str = query,
            qmtypes: tuple[str, ...] = query_media_types,
            qsf: str = query_status_filter,
        ) -> dict:
            index = OnlineLibraryCatalogIndex(p)
            counts = index.get_counts(sid, media_types=mtypes)
            media_counts = index.get_media_counts(sid, media_types=mtypes) if local_flag else None
            res = index.search(
                sid,
                q,
                media_types=qmtypes,
                status_filter=qsf,
                limit=500,
            )
            return {
                "counts": counts,
                "media_counts": media_counts,
                "search": res,
            }

        def _on_done(
            payload: dict,
            sid: str = source_id,
            local_flag: bool = is_local,
            sync_ts: float = last_sync_ts,
            comics_ok: bool = allow_comics,
            s_filter: str = status_filter,
            sel_rid: str | None = select_remote_id,
        ) -> None:
            self._apply_online_books_view_result(
                payload,
                source_id=sid,
                is_local=local_flag,
                last_sync_ts=sync_ts,
                allow_comics=comics_ok,
                status_filter=s_filter,
                select_remote_id=sel_rid,
            )

        def _on_err(_err: str) -> None:
            pass

        self._get_online_library_task_runner().start_query_task(
            _run_query,
            on_done=_on_done,
            on_error=_on_err,
        )

    def _apply_online_books_view_result(
        self,
        payload: dict,
        *,
        source_id: str,
        is_local: bool,
        last_sync_ts: float,
        allow_comics: bool,
        status_filter: str,
        select_remote_id: str | None = None,
    ) -> None:
        if getattr(self, "_closing", False):
            return
        if getattr(self, "_active_library_source_id", "") != source_id:
            return

        counts = payload.get("counts") or {"total": 0, "downloaded": 0, "cloud": 0, "drm": 0}
        media_counts = payload.get("media_counts")
        res = payload.get("search") or {}

        status_lbl = self._libv("online_lib_status_lbl")
        if status_lbl is not None and not self._is_online_library_busy():
            active_src = self._get_online_source_by_id(source_id)
            if (
                active_src is not None
                and is_plugin_provider_type(active_src.provider_type)
                and get_provider_descriptor(active_src.provider_type) is None
            ):
                status_lbl.setText(
                    tr("online_lib.err_plugin_unavailable", provider=active_src.provider_type)
                )
            elif counts["total"] == 0 and last_sync_ts <= 0:
                status_lbl.setText(
                    tr("online_lib.status_not_scanned") if is_local else tr("online_lib.status_not_synced")
                )
            elif is_local and media_counts is not None:
                status_lbl.setText(
                    tr(
                        "online_lib.status_summary_local",
                        total=media_counts["total"],
                        books=media_counts["books"],
                        comics=media_counts["comics"],
                    )
                )
            else:
                status_lbl.setText(
                    tr(
                        "online_lib.status_summary",
                        total=counts["total"],
                        downloaded=counts["downloaded"],
                        cloud=counts["cloud"],
                        drm=counts["drm"],
                    )
                )

        items: list[RemoteBook] = list(res.get("items") or [])
        total = int(res.get("total") or 0)
        truncated = bool(res.get("truncated"))

        if status_filter == "on_reader":
            items = [
                b
                for b in items
                if hasattr(self, "is_online_book_on_reader") and self.is_online_book_on_reader(b)
            ]
            total = len(items)
            truncated = False

        reading_flt, shelf_flt = self._get_online_tracker_filters()
        if (reading_flt != "all" or shelf_flt is not None) and hasattr(self, "_get_user_state_store"):
            try:
                store = self._get_user_state_store()
                items = [
                    b
                    for b in items
                    if store.matches_filter(
                        make_online_book_tracker_row(b),
                        status_filter=reading_flt,
                        shelf_id=shelf_flt,
                    )
                ]
                total = len(items)
                truncated = False
            except (sqlite3.Error, OSError, RuntimeError, ValueError, KeyError, TypeError) as exc:
                logger.debug("Не удалось применить фильтр трекера к списку книг %s: %s", source_id, exc)

        tree = self._libv("online_lib_tree")
        if tree is None:
            return

        prev_rid = select_remote_id
        if not prev_rid:
            cur_it = tree.currentItem()
            if cur_it is not None:
                prev_rid = str(cur_it.data(0, _ROLE_REMOTE_ID) or "") or None

        tree.blockSignals(True)
        tree.setUpdatesEnabled(False)
        try:
            tree.clear()
            self._online_books_by_rid.clear()
            target_item: QTreeWidgetItem | None = None

            for book in items:
                self._online_books_by_rid[book.remote_id] = book
                series_txt = format_book_series(book)
                status_txt = self._format_online_book_status(book)

                item = QTreeWidgetItem([book.title, book.author_display, series_txt, status_txt])
                item.setData(0, _ROLE_REMOTE_ID, book.remote_id)
                item.setData(0, _ROLE_ONLINE_RAW_TITLE, book.title)
                if book.is_text or (allow_comics and book.is_comic):
                    item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    checked = book.remote_id in self._online_checked_rids
                    item.setCheckState(0, Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
                else:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
                status_tip = describe_book_status_tooltip(book)
                if status_tip:
                    item.setToolTip(3, status_tip)
                tree.addTopLevelItem(item)
                if prev_rid and book.remote_id == prev_rid:
                    target_item = item

            if target_item is not None:
                tree.setCurrentItem(target_item)
        finally:
            tree.setUpdatesEnabled(True)
            tree.blockSignals(False)
        self._refresh_online_library_reader_highlights(_from_view=True)
        self._cached_undownloaded_visible_count = len(
            filter_undownloaded_books(list(self._online_books_by_rid.values()), allow_comics=allow_comics)
        )
        self._cached_undownloaded_cache_key = (source_id, bool(allow_comics), len(self._online_books_by_rid))

        count_lbl = self._libv("online_lib_count_lbl")
        if count_lbl is not None:
            if truncated:
                count_lbl.setText(tr("online_lib.results_truncated_compact", shown=len(items), total=total))
                count_lbl.setToolTip(tr("library.results_truncated", shown=len(items), total=total))
            else:
                count_lbl.setText(tr("online_lib.results_count_compact", total=total))
                count_lbl.setToolTip(tr("library.results_count", total=total))

        self._update_online_selection_buttons()
        if target_item is not None:
            self._on_online_book_current_changed(target_item)
        else:
            self._clear_online_book_details()

    def _refresh_online_library_reader_highlights(self, *, _from_view: bool = False) -> None:
        self._ensure_online_library_state()
        if not _from_view:
            status_combo = self._libv("online_lib_status_filter")
            active_src = self._get_online_source_by_id(self._active_library_source_id)
            if (
                active_src is not None
                and not is_inpx_source(active_src)
                and status_combo is not None
                and str(status_combo.currentData() or "all") == "on_reader"
            ):
                self._refresh_online_books_view()
                return

        tree = self._libv("online_lib_tree")
        if tree is None:
            return

        reader_color = self._get_reader_highlight_color() if hasattr(self, "_get_reader_highlight_color") else None
        reader_tip = (
            self.get_reader_highlight_tooltip()
            if hasattr(self, "get_reader_highlight_tooltip")
            else tr("reader.tooltip_on_reader")
        )
        status_colors = self._get_tracker_status_colors() if hasattr(self, "_get_tracker_status_colors") else {}
        store = None
        if hasattr(self, "_get_user_state_store"):
            try:
                store = self._get_user_state_store()
            except Exception:
                store = None
        status_labels = get_tracker_status_labels()
        col_count = tree.columnCount()

        tree.blockSignals(True)
        try:
            for i in range(tree.topLevelItemCount()):
                item = tree.topLevelItem(i)
                if item is None:
                    continue
                rid = str(item.data(0, _ROLE_REMOTE_ID) or "")
                book = self._online_books_by_rid.get(rid)
                raw_title = item.data(0, _ROLE_ONLINE_RAW_TITLE)
                if raw_title is None:
                    raw_title = book.title if book is not None else item.text(0)
                    item.setData(0, _ROLE_ONLINE_RAW_TITLE, raw_title)
                on_r = bool(
                    book is not None
                    and hasattr(self, "is_online_book_on_reader")
                    and self.is_online_book_on_reader(book)
                )
                tr_item = (
                    store.get_item(book_row=make_online_book_tracker_row(book))
                    if (store is not None and book is not None)
                    else None
                )
                apply_tracker_item_presentation(
                    item,
                    str(raw_title),
                    on_reader=on_r,
                    status=tr_item.status if tr_item is not None else None,
                    progress_pct=tr_item.progress_pct if tr_item is not None else 0,
                    col_count=col_count,
                    reader_color=reader_color,
                    reader_tip=reader_tip,
                    status_colors=status_colors,
                    status_labels=status_labels,
                )
        finally:
            tree.blockSignals(False)

    def _on_online_book_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        self._ensure_online_library_state()
        if column != 0 or item is None:
            return
        rid = item.data(0, _ROLE_REMOTE_ID)
        if not rid:
            return
        if item.checkState(0) == Qt.CheckState.Checked:
            self._online_checked_rids.add(str(rid))
        else:
            self._online_checked_rids.discard(str(rid))
        self._update_online_selection_buttons()

    def _clear_online_checked_books(self) -> None:
        self._ensure_online_library_state()
        self._online_checked_rids.clear()
        tree = self._libv("online_lib_tree")
        if tree is not None:
            tree.blockSignals(True)
            for i in range(tree.topLevelItemCount()):
                it = tree.topLevelItem(i)
                if it is not None and (it.flags() & Qt.ItemFlag.ItemIsUserCheckable):
                    it.setCheckState(0, Qt.CheckState.Unchecked)
            tree.blockSignals(False)
        self._update_online_selection_buttons()

    def _select_all_undownloaded_online_books(self) -> None:
        self._ensure_online_library_state()
        allow_comics = self._active_online_allow_comics()
        undownloaded_rids = {
            b.remote_id
            for b in filter_undownloaded_books(list(self._online_books_by_rid.values()), allow_comics=allow_comics)
        }
        if not undownloaded_rids:
            self._notify_online_toast(tr("online_lib.msg_no_undownloaded"), kind="info")
            return
        self._online_checked_rids = set(undownloaded_rids)
        tree = self._libv("online_lib_tree")
        if tree is not None:
            tree.blockSignals(True)
            for i in range(tree.topLevelItemCount()):
                it = tree.topLevelItem(i)
                if it is None or not (it.flags() & Qt.ItemFlag.ItemIsUserCheckable):
                    continue
                rid = str(it.data(0, _ROLE_REMOTE_ID) or "")
                it.setCheckState(
                    0,
                    Qt.CheckState.Checked if rid in undownloaded_rids else Qt.CheckState.Unchecked,
                )
            tree.blockSignals(False)
        self._update_online_selection_buttons()

    def _open_online_book_on_website(self, book: RemoteBook) -> None:
        src = self._get_online_source_by_id(self._active_library_source_id)
        url = get_book_web_url(book, src)
        if url:
            QDesktopServices.openUrl(QUrl(url))

    def _export_undownloaded_online_books_html(self, *, save_path: str | None = None) -> str:
        self._ensure_online_library_state()
        src = self._get_online_source_by_id(self._active_library_source_id)
        allow_comics = self._active_online_allow_comics(src)
        selected = self._get_selected_online_books()
        if selected:
            target_books = filter_undownloaded_books(selected, allow_comics=allow_comics)
        else:
            target_books = filter_undownloaded_books(
                list(self._online_books_by_rid.values()), allow_comics=allow_comics
            )
        if not target_books:
            self._notify_online_toast(tr("online_lib.msg_no_undownloaded"), kind="info")
            return ""

        chosen_path = save_path
        if not chosen_path:
            src_slug = re.sub(r"[^A-Za-z0-9_.-]+", "_", (src.name if src is not None else "books")).strip("_") or "books"
            default_file = os.path.join(os.path.expanduser("~"), f"{src_slug}_undownloaded.html")
            chosen_path, _flt = QFileDialog.getSaveFileName(
                self._qt_parent(),
                tr("online_lib.dlg_export_html_title"),
                default_file,
                tr("online_lib.filter_html"),
            )
        if not chosen_path:
            return ""
        if not chosen_path.lower().endswith((".html", ".htm")):
            chosen_path += ".html"

        src_name = src.name if src is not None else ""
        html_doc = render_undownloaded_books_html(
            target_books,
            source=src,
            source_name=src_name,
            title=tr("online_lib.html_title", name=src_name) if src_name else "",
            lang=getattr(LOCALE, "lang", "ru"),
            status_resolver=self._format_online_book_status,
            col_labels=tr("online_lib.html_columns"),
            link_label=tr("online_lib.html_open_link"),
        )
        try:
            atomic_write_text(chosen_path, html_doc)
        except OSError as exc:
            show_themed_message(self._qt_parent(), tr("common.error"), tr("online_lib.err_export_html", error=format_user_error(exc)), "error")
            return ""

        self._notify_online_toast(
            tr("online_lib.toast_html_exported", count=len(target_books), path=os.path.basename(chosen_path)),
            kind="success",
        )
        return chosen_path

    def _get_selected_online_books(self) -> list[RemoteBook]:
        self._ensure_online_library_state()
        if self._online_checked_rids:
            return [
                self._online_books_by_rid[rid]
                for rid in self._online_checked_rids
                if rid in self._online_books_by_rid
            ]
        tree = self._libv("online_lib_tree")
        if tree is None:
            return []
        selected: list[RemoteBook] = []
        for it in tree.selectedItems():
            rid = it.data(0, _ROLE_REMOTE_ID)
            if rid and str(rid) in self._online_books_by_rid:
                selected.append(self._online_books_by_rid[str(rid)])
        return selected

    def _update_online_selection_buttons(self) -> None:
        self._ensure_online_library_state()
        busy = self._is_online_library_busy()
        src = self._get_online_source_by_id(self._active_library_source_id)
        allow_comics = self._active_online_allow_comics(src)
        selected_books = self._get_selected_online_books()
        selection = summarize_selected_books(
            selected_books,
            allow_comics=allow_comics,
            preferred_formats=src.format_priority if src is not None else None,
        )
        to_dl = len(selection.downloadable)
        downloaded_sel = len(selection.downloaded)
        cache_key = (self._active_library_source_id, bool(allow_comics), len(self._online_books_by_rid))
        cached_cnt = getattr(self, "_cached_undownloaded_visible_count", None)
        if cached_cnt is None or getattr(self, "_cached_undownloaded_cache_key", None) != cache_key:
            cached_cnt = len(
                filter_undownloaded_books(list(self._online_books_by_rid.values()), allow_comics=allow_comics)
            )
            self._cached_undownloaded_visible_count = cached_cnt
            self._cached_undownloaded_cache_key = cache_key
        has_undownloaded_visible = cached_cnt > 0
        has_undownloaded_target = (
            bool(filter_undownloaded_books(selected_books, allow_comics=allow_comics))
            if selected_books
            else has_undownloaded_visible
        )

        checked_cnt = len(self._online_checked_rids)
        clear_btn = self._libv("online_lib_clear_checks_btn")
        if clear_btn is not None:
            clear_btn.setVisible(checked_cnt > 0)
            clear_btn.setText(tr("library.btn_clear_checks"))
            if hasattr(clear_btn, "set_badge_count"):
                clear_btn.set_badge_count(checked_cnt)

        sel_undl_btn = self._libv("online_lib_select_undownloaded_btn")
        if sel_undl_btn is not None:
            sel_undl_btn.setEnabled(has_undownloaded_visible)

        export_html_btn = self._libv("online_lib_export_html_btn")
        if export_html_btn is not None:
            export_html_btn.setEnabled(has_undownloaded_target)

        dl_sel_btn = self._libv("online_lib_download_sel_btn")
        if dl_sel_btn is not None:
            dl_sel_btn.setEnabled((not busy) and to_dl > 0)
            dl_sel_btn.setText(tr("online_lib.btn_download_sel"))
            if hasattr(dl_sel_btn, "set_badge_count"):
                dl_sel_btn.set_badge_count(to_dl)

        add_btn = self._libv("online_lib_add_conv_btn")
        if add_btn is not None:
            add_btn.setEnabled(downloaded_sel > 0)
            add_btn.setText(tr("library.btn_add_to_converter_empty"))
            if hasattr(add_btn, "set_badge_count"):
                add_btn.set_badge_count(downloaded_sel)

        send_btn = self._libv("online_lib_send_reader_btn")
        if send_btn is not None:
            send_btn.setEnabled((not busy) and downloaded_sel > 0)
            send_btn.setText(tr("library.btn_send_to_reader_empty"))
            if hasattr(send_btn, "set_badge_count"):
                send_btn.set_badge_count(downloaded_sel)

        del_books_btn = self._libv("online_lib_delete_books_btn")
        if del_books_btn is not None:
            is_local = is_local_folder_source(src)
            local_sel = len(selected_books) if is_local else 0
            del_books_btn.setVisible(is_local)
            del_books_btn.setEnabled((not busy) and is_local and local_sel > 0)
            del_books_btn.setText(tr("online_lib.btn_delete_books"))
            if hasattr(del_books_btn, "set_badge_count"):
                del_books_btn.set_badge_count(local_sel)

        sel_count = len(selected_books)
        sel_lbl = self._libv("lbl_online_sel_count")
        if sel_lbl is not None:
            sel_lbl.setText(tr("converter.sel_count", count=sel_count))
        action_bar = self._libv("online_lib_action_bar")
        if action_bar is not None:
            action_bar.setVisible(sel_count > 0)

    def _show_online_tree_context_menu(self, pos) -> None:
        tree = self._libv("online_lib_tree")
        if tree is None:
            return
        books = self._get_selected_online_books()
        if not books:
            return

        src = self._get_online_source_by_id(self._active_library_source_id)
        allow_comics = self._active_online_allow_comics(src)
        pref_formats = src.format_priority if src is not None else None
        menu = QMenu(self._qt_parent())
        selection = summarize_selected_books(
            books,
            allow_comics=allow_comics,
            preferred_formats=pref_formats,
        )
        to_dl = selection.downloadable
        downloaded = selection.downloaded
        undownloaded = filter_undownloaded_books(books, allow_comics=allow_comics)

        if to_dl and not self._is_online_library_busy():
            act_dl = menu.addAction(tr("online_lib.ctx_download", count=len(to_dl)))
            act_dl.triggered.connect(self._download_selected_online_books)

        if downloaded:
            act_add = menu.addAction(
                tr("library.ctx_add_one")
                if len(downloaded) == 1
                else tr("library.ctx_add_multi", count=len(downloaded))
            )
            act_add.triggered.connect(self._add_online_books_to_converter)

            act_reader = menu.addAction(
                tr("library.ctx_send_to_reader_one")
                if len(downloaded) == 1
                else tr("library.ctx_send_to_reader_multi", count=len(downloaded))
            )
            act_reader.setEnabled(not self._is_online_library_busy())
            act_reader.triggered.connect(self._send_online_books_to_reader)

            if len(downloaded) == 1:
                single_book = downloaded[0]
                local_copies = get_book_local_files(single_book, verify_exists=True)
                if len(local_copies) > 1:
                    add_fmt_menu = menu.addMenu(tr("online_lib.ctx_format_add_menu"))
                    reader_fmt_menu = menu.addMenu(tr("online_lib.ctx_format_reader_menu"))
                    reader_fmt_menu.setEnabled(not self._is_online_library_busy())
                    folder_fmt_menu = menu.addMenu(tr("online_lib.ctx_format_folder_menu"))
                    for fmt_key, meta in local_copies.items():
                        fmt_label = fmt_key.upper()
                        act_add_f = add_fmt_menu.addAction(fmt_label)
                        act_add_f.triggered.connect(
                            lambda _=False, f=fmt_key: self._add_online_books_to_converter(explicit_format=f)
                        )
                        act_rdr_f = reader_fmt_menu.addAction(fmt_label)
                        act_rdr_f.triggered.connect(
                            lambda _=False, f=fmt_key: self._send_online_books_to_reader(explicit_format=f)
                        )
                        copy_dir = os.path.dirname(str(meta.get("path") or ""))
                        act_dir_f = folder_fmt_menu.addAction(fmt_label)
                        act_dir_f.triggered.connect(
                            lambda _=False, d=copy_dir: QDesktopServices.openUrl(QUrl.fromLocalFile(d))
                        )

            if is_local_folder_source(src):
                act_organize = menu.addAction(
                    tr("online_lib.ctx_organize_one")
                    if len(downloaded) == 1
                    else tr("online_lib.ctx_organize_multi", count=len(downloaded))
                )
                act_organize.setEnabled(not self._is_online_library_busy())
                act_organize.triggered.connect(
                    lambda _=False, bks=list(downloaded): self._organize_online_local_books(bks)
                )

            if len(downloaded) == 1:
                single_book = downloaded[0]
                if can_write_back_local_book(single_book):
                    act_edit = menu.addAction(tr("online_lib.ctx_edit_metadata"))
                    act_edit.setEnabled(not self._is_online_library_busy())
                    act_edit.triggered.connect(lambda _=False, b=single_book: self._edit_online_local_book(b))
                if is_local_cbr_book(single_book):
                    act_cbr = menu.addAction(tr("online_lib.ctx_cbr_to_cbz"))
                    act_cbr.setEnabled(not self._is_online_library_busy())
                    act_cbr.triggered.connect(lambda _=False, b=single_book: self._convert_online_local_cbr(b))
                act_open = menu.addAction(tr("online_lib.ctx_show_in_folder"))
                resolved_path, _resolved_fmt = resolve_book_local_file(
                    single_book,
                    preferred_formats=pref_formats,
                    verify_exists=True,
                )
                target_path = resolved_path or single_book.local_path
                folder = os.path.dirname(target_path)
                act_open.triggered.connect(lambda _=False, d=folder: QDesktopServices.openUrl(QUrl.fromLocalFile(d)))

        if is_local_folder_source(src) and books:
            if not menu.isEmpty():
                menu.addSeparator()
            act_del_books = menu.addAction(
                tr("online_lib.ctx_delete_one")
                if len(books) == 1
                else tr("online_lib.ctx_delete_multi", count=len(books))
            )
            act_del_books.setEnabled(not self._is_online_library_busy())
            act_del_books.triggered.connect(
                lambda _=False, bks=list(books): self._delete_online_local_books(bks)
            )

        if hasattr(self, "_get_user_state_store"):
            if not menu.isEmpty():
                menu.addSeparator()
            store = self._get_user_state_store()
            tracker_rows = [make_online_book_tracker_row(b) for b in books]
            cur_status: str | None = None
            if len(books) == 1:
                cur_it = store.get_item(book_row=tracker_rows[0])
                cur_status = cur_it.status if cur_it is not None else ""

            st_menu = menu.addMenu(tr("library.ctx_status_menu"))
            for label_key, st_val in (
                ("library.status_want", "want"),
                ("library.status_reading", "reading"),
                ("library.status_read", "read"),
                ("library.status_dropped", "dropped"),
                ("library.status_none", ""),
            ):
                act_st = st_menu.addAction(tr(label_key))
                if cur_status is not None:
                    act_st.setCheckable(True)
                    act_st.setChecked(cur_status == st_val)
                act_st.triggered.connect(
                    lambda _=False, bks=books, st=st_val: self._apply_online_books_status(bks, st)
                )

            sh_menu = menu.addMenu(tr("library.ctx_shelves_menu"))
            memberships = build_shelf_membership_list(store, tracker_rows)
            for m in memberships:
                act_sh = QAction(make_color_dot_icon(m.color_hex), m.name, sh_menu)
                act_sh.setCheckable(True)
                act_sh.setChecked(m.checked)
                target_present = not m.checked
                act_sh.triggered.connect(
                    lambda _=False, bks=books, sid=m.shelf_id, p=target_present: self._apply_online_books_shelf(
                        bks, sid, p
                    )
                )
                sh_menu.addAction(act_sh)
            if memberships:
                sh_menu.addSeparator()
            act_new_sh = sh_menu.addAction(tr("library.menu_new_shelf"))
            act_new_sh.triggered.connect(
                lambda _=False, bks=books: self._create_shelf_and_assign_online_books(bks)
            )
            if len(books) == 1 and hasattr(self, "open_book_highlights_dialog"):
                single_b = books[0]
                bk_key = make_online_book_key(single_b)
                hl_count = store.count_highlights(bk_key) if hasattr(store, "count_highlights") else 0
                hl_label = (
                    tr("library.ctx_highlights_count", count=hl_count)
                    if hl_count > 0
                    else tr("library.ctx_highlights")
                )
                act_hl = menu.addAction(hl_label)
                act_hl.triggered.connect(
                    lambda _=False, k=bk_key, t=single_b.title, a=single_b.author_display: self.open_book_highlights_dialog(
                        k, title=t, author=a
                    )
                )

        if len(books) == 1:
            web_url = get_book_web_url(books[0], src)
            if web_url:
                if not menu.isEmpty():
                    menu.addSeparator()
                act_site = menu.addAction(tr("online_lib.ctx_open_website"))
                act_site.triggered.connect(lambda _=False, u=web_url: QDesktopServices.openUrl(QUrl(u)))

        if undownloaded:
            if not menu.isEmpty() and len(books) != 1:
                menu.addSeparator()
            act_export = menu.addAction(tr("online_lib.ctx_export_html", count=len(undownloaded)))
            act_export.triggered.connect(lambda _=False: self._export_undownloaded_online_books_html())

        try:
            if not menu.isEmpty():
                menu.exec(tree.viewport().mapToGlobal(pos))
        finally:
            menu.deleteLater()
