"""Боковая панель источников, тулбар и карточка деталей/трекера для сетевых библиотек."""

from __future__ import annotations

from dataclasses import replace as dataclass_replace

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import QTreeWidgetItem

from core.i18n import tr
from core.online_libraries import (
    MEDIA_TYPE_COMIC,
    PROVIDER_AUTHOR_TODAY,
    PROVIDER_INPX,
    PROVIDER_INPX_7Z,
    PROVIDER_LITRES,
    PROVIDER_LOCAL_FOLDER,
    RemoteBook,
    get_provider_descriptor,
    is_plugin_provider_type,
    resolve_book_local_file,
)
from core.online_libraries.services import (
    build_book_format_badges,
    build_online_book_details_html,
    describe_book_formats_tooltip,
    describe_book_status,
    format_book_series,
    is_local_folder_source,
    make_online_book_key,
    make_online_book_tracker_row,
    sort_online_library_sources,
)
from ui.app_runtime import ContextAwareController
from ui.svg_icons import SvgTextButton, render_svg_icon

ONLINE_RAIL_WIDTH_EXPANDED = 192
ONLINE_RAIL_WIDTH_COLLAPSED = 52

_ROLE_REMOTE_ID = Qt.ItemDataRole.UserRole + 101
_ROLE_ONLINE_RAW_TITLE = Qt.ItemDataRole.UserRole + 102


class OnlineLibraryRailMixin(ContextAwareController):
    _active_library_source_id: str
    _cached_undownloaded_visible_count: int | None
    _cached_undownloaded_cache_key: tuple[str, bool, int] | None
    """Миксин левой панели источников, прогресса и карточки превью/трекера книги."""

    def _libv(self, name: str):
        lib_view = getattr(getattr(self, "views", None), "library", None)
        return getattr(lib_view, name, None) if lib_view is not None else None

    def _is_library_rail_collapsed(self) -> bool:
        return str(self.app_settings.get("online_libraries_sidebar_collapsed", "false")).strip().lower() == "true"

    def _toggle_library_source_rail(self) -> None:
        self._apply_library_rail_collapsed(not self._is_library_rail_collapsed(), save=True)

    def _apply_library_rail_collapsed(self, collapsed: bool, *, save: bool = False) -> None:
        self._ensure_online_library_state()
        is_col = bool(collapsed)
        if save:
            self.app_settings["online_libraries_sidebar_collapsed"] = "true" if is_col else "false"
            self.save_app_settings()

        rail = self._libv("lib_source_rail")
        if rail is None:
            return
        rail.setFixedWidth(ONLINE_RAIL_WIDTH_COLLAPSED if is_col else ONLINE_RAIL_WIDTH_EXPANDED)
        rail.setProperty("collapsed", "true" if is_col else "false")
        st = rail.style()
        if st is not None:
            st.unpolish(rail)
            st.polish(rail)

        title_lbl = self._libv("lib_rail_title_lbl")
        if title_lbl is not None:
            title_lbl.setVisible(not is_col)

        toggle_btn = self._libv("lib_rail_toggle_btn")
        if toggle_btn is not None:
            toggle_btn.set_icon_name("sidebar_expand" if is_col else "sidebar_collapse")
            toggle_btn.setToolTip(
                tr("online_lib.tip_expand_rail") if is_col else tr("online_lib.tip_collapse_rail")
            )

        for btn in self._online_rail_buttons.values():
            btn.set_icon_only(is_col)

        add_btn = self._libv("lib_rail_add_btn")
        if add_btn is not None:
            add_btn.set_icon_only(is_col)
            add_btn.setToolTip(tr("online_lib.btn_add_source"))

        io_btn = self._libv("lib_rail_io_btn")
        if io_btn is not None:
            io_btn.set_icon_only(is_col)
            io_btn.setToolTip(tr("online_lib.btn_io_menu"))

        if hasattr(self, "_sync_titlebar_panel_toggles"):
            self._sync_titlebar_panel_toggles()

    @staticmethod
    def _library_source_icon_and_label(src) -> tuple[str, str]:
        if src.provider_type == PROVIDER_LITRES:
            return "litres", "LitRes"
        if src.provider_type == PROVIDER_AUTHOR_TODAY:
            return "author_today", "Author.Today"
        if src.provider_type == PROVIDER_LOCAL_FOLDER:
            return "folder", tr("online_lib.provider_local_folder_short")
        if src.provider_type == PROVIDER_INPX:
            return "books", tr("online_lib.provider_inpx_short")
        if src.provider_type == PROVIDER_INPX_7Z:
            return "books", tr("online_lib.provider_inpx_7z_short")
        if is_plugin_provider_type(src.provider_type):
            desc = get_provider_descriptor(src.provider_type)
            label = (
                desc.display_name
                if desc is not None
                else f"{src.provider_type} — {tr('online_lib.plugin_unavailable_short')}"
            )
            return "globe", label
        return "globe", src.provider_type.upper()

    def _sync_library_source_combos(self, sorted_sources=None) -> None:
        from ui.controllers.smart_shelves_controller_mixin import make_smart_shelf_source_id

        self._ensure_online_library_state()
        if sorted_sources is None:
            sorted_sources = sort_online_library_sources(self._get_online_library_sources())
        smart_shelves = self._list_smart_shelves() if hasattr(self, "_list_smart_shelves") else []
        active_id = self._active_library_source_id or ""
        for attr in ("lib_source_combo", "online_lib_source_combo", "smart_shelf_source_combo"):
            cb = self._libv(attr)
            if cb is None:
                continue
            cb.blockSignals(True)
            try:
                cb.clear()
                color = cb.palette().text().color()
                for src in sorted_sources:
                    icon_name, ptype_label = self._library_source_icon_and_label(src)
                    icon = render_svg_icon(icon_name, color=color, size=15)
                    cb.addItem(icon, f"{src.name}  ({ptype_label})", src.source_id)
                if smart_shelves:
                    smart_icon = render_svg_icon("sparkles", color=color, size=15)
                    smart_tag = tr("smart_shelves.tab_title")
                    for sh in smart_shelves:
                        cb.addItem(smart_icon, f"{sh.name}  ({smart_tag})", make_smart_shelf_source_id(sh.id))
                if active_id:
                    idx = cb.findData(active_id)
                    if idx >= 0:
                        cb.setCurrentIndex(idx)
            finally:
                cb.blockSignals(False)

    def _on_library_source_combo_changed(self, combo) -> None:
        self._ensure_online_library_state()
        if combo is None:
            return
        sid = str(combo.currentData() or "").strip()
        if sid and sid != self._active_library_source_id:
            self._select_library_source(sid)

    def _rebuild_library_source_rail(self) -> None:
        from ui.controllers.smart_shelves_controller_mixin import make_smart_shelf_source_id

        self._ensure_online_library_state()
        lay = self._libv("lib_rail_sources_layout")
        if lay is None:
            return

        for btn in list(self._online_rail_buttons.values()):
            lay.removeWidget(btn)
            btn.deleteLater()
        self._online_rail_buttons.clear()

        collapsed = self._is_library_rail_collapsed()
        sorted_sources = sort_online_library_sources(self._get_online_library_sources())

        for src in sorted_sources:
            icon_name, ptype_label = self._library_source_icon_and_label(src)
            btn = SvgTextButton(icon_name, src.name, icon_size=15, icon_only=collapsed)
            btn.setObjectName("SourceRailBtn")
            btn.setProperty("source_id", src.source_id)
            btn.setToolTip(f"{src.name} ({ptype_label})")
            sid = src.source_id
            btn.clicked.connect(lambda _checked=False, s=sid: self._select_library_source(s))
            lay.addWidget(btn)
            self._online_rail_buttons[sid] = btn

        smart_shelves = self._list_smart_shelves() if hasattr(self, "_list_smart_shelves") else []
        smart_tag = tr("smart_shelves.tab_title")
        for sh in smart_shelves:
            sid = make_smart_shelf_source_id(sh.id)
            btn = SvgTextButton("sparkles", sh.name, icon_size=15, icon_only=collapsed)
            btn.setObjectName("SourceRailBtn")
            btn.setProperty("source_id", sid)
            btn.setToolTip(f"{sh.name} ({smart_tag})")
            btn.clicked.connect(lambda _checked=False, s=sid: self._select_library_source(s))
            lay.addWidget(btn)
            self._online_rail_buttons[sid] = btn

        if self._active_library_source_id not in self._online_rail_buttons:
            self._active_library_source_id = next(iter(self._online_rail_buttons), "")

        self._sync_library_source_combos(sorted_sources)
        self._apply_library_rail_collapsed(collapsed, save=False)
        self._update_library_rail_active_styles()

    def _update_library_rail_active_styles(self) -> None:
        self._ensure_online_library_state()
        active_id = self._active_library_source_id or ""
        for sid, btn in self._online_rail_buttons.items():
            btn.setProperty("active", "true" if sid == active_id else "false")
            st = btn.style()
            if st is not None:
                st.unpolish(btn)
                st.polish(btn)
        for attr in ("lib_source_combo", "online_lib_source_combo", "smart_shelf_source_combo"):
            cb = self._libv(attr)
            if cb is None:
                continue
            idx = cb.findData(active_id)
            if idx >= 0 and cb.currentIndex() != idx:
                cb.blockSignals(True)
                try:
                    cb.setCurrentIndex(idx)
                finally:
                    cb.blockSignals(False)

    def _set_online_busy_ui(self, busy: bool, status_text: str = "") -> None:
        for attr in (
            "online_lib_sync_btn",
            "online_lib_edit_btn",
            "online_lib_delete_btn",
            "online_lib_download_sel_btn",
            "online_lib_download_all_btn",
            "online_lib_send_reader_btn",
            "online_lib_delete_books_btn",
        ):
            w = self._libv(attr)
            if w is not None:
                w.setEnabled(not busy)

        prog = self._libv("online_lib_progress_bar")
        if prog is not None:
            prog.setVisible(busy)
            if not busy:
                prog.setRange(0, 100)
                prog.setValue(0)
        cancel_btn = self._libv("online_lib_cancel_btn")
        if cancel_btn is not None:
            cancel_btn.setVisible(busy)
            cancel_btn.setEnabled(busy)

        if status_text:
            lbl = self._libv("online_lib_status_lbl")
            if lbl is not None:
                lbl.setText(status_text)

        if not busy:
            self._update_online_selection_buttons()

    def _on_online_sync_progress(self, cur: int, total: int, msg: str) -> None:
        prog = self._libv("online_lib_progress_bar")
        if prog is not None:
            if total > 0:
                prog.setRange(0, total)
                prog.setValue(min(cur, total))
            else:
                prog.setRange(0, 0)
        lbl = self._libv("online_lib_status_lbl")
        if lbl is not None:
            lbl.setText(tr("online_lib.status_sync_progress", count=cur, detail=msg))

    def _on_online_dl_progress(self, done: int, total: int, _dl_b: int, _exp_b: int, title: str) -> None:
        prog = self._libv("online_lib_progress_bar")
        if prog is not None:
            prog.setRange(0, max(1, total))
            prog.setValue(min(done, max(1, total)))
        lbl = self._libv("online_lib_status_lbl")
        if lbl is not None:
            lbl.setText(tr("online_lib.status_downloading", cur=done, total=total, title=title))

    def _active_online_allow_comics(self, src=None) -> bool:
        if src is None:
            src = self._get_online_source_by_id(self._active_library_source_id)
        return bool(src is not None and MEDIA_TYPE_COMIC in tuple(src.include_media_types or ()))

    def _sync_online_toolbar_for_source(self, src) -> None:
        is_local = is_local_folder_source(src)
        for attr in (
            "online_lib_download_sel_btn",
            "online_lib_download_all_btn",
            "online_lib_select_undownloaded_btn",
            "online_lib_export_html_btn",
        ):
            w = self._libv(attr)
            if w is not None:
                w.setVisible(not is_local)

        del_books_btn = self._libv("online_lib_delete_books_btn")
        if del_books_btn is not None:
            del_books_btn.setVisible(is_local)

        sync_btn = self._libv("online_lib_sync_btn")
        if sync_btn is not None:
            sync_btn.setText(tr("online_lib.btn_rescan") if is_local else tr("online_lib.btn_sync"))

        status_combo = self._libv("online_lib_status_filter")
        target_mode = "local" if is_local else "cloud"
        if status_combo is not None and getattr(self, "_online_filter_mode", None) != target_mode:
            self._online_filter_mode = target_mode
            status_combo.blockSignals(True)
            status_combo.clear()
            if is_local:
                status_combo.addItem(tr("online_lib.filter_all"), "all")
                status_combo.addItem(tr("online_lib.filter_books"), "text")
                status_combo.addItem(tr("online_lib.filter_comics"), "comic")
                status_combo.addItem(tr("online_lib.filter_on_reader"), "on_reader")
            else:
                status_combo.addItem(tr("online_lib.filter_all"), "all")
                status_combo.addItem(tr("online_lib.filter_downloaded"), "downloaded")
                status_combo.addItem(tr("online_lib.filter_cloud"), "cloud")
                status_combo.addItem(tr("online_lib.filter_drm"), "drm")
                status_combo.addItem(tr("online_lib.filter_on_reader"), "on_reader")
            status_combo.setCurrentIndex(0)
            status_combo.blockSignals(False)

    def _format_online_book_status(self, book: RemoteBook) -> str:
        src = self._get_online_source_by_id(self._active_library_source_id)
        key, params = describe_book_status(
            book,
            allow_comics=self._active_online_allow_comics(src),
            local_folder=is_local_folder_source(src),
        )
        return tr(key, **params)

    def _get_online_tracker_filters(self) -> tuple[str, int | None]:
        st_cb = self._libv("online_lib_reading_filter")
        sh_cb = self._libv("online_lib_shelf_filter")
        st = str(st_cb.currentData() or "all") if st_cb is not None else "all"
        sh_raw = sh_cb.currentData() if sh_cb is not None else None
        sh = int(sh_raw) if sh_raw else None
        return st, sh

    def _sync_online_card_tracker(self, book: RemoteBook | None) -> None:
        bar = self._libv("online_lib_tracker_bar")
        if bar is None:
            return
        self._online_syncing_card = True
        try:
            if book is None or not hasattr(self, "_get_user_state_store"):
                bar.setEnabled(False)
                st_cb = self._libv("online_lib_tracker_status_combo")
                if st_cb is not None:
                    st_cb.setCurrentIndex(0)
                rat = self._libv("online_lib_tracker_rating")
                if rat is not None:
                    rat.set_rating(None, emit=False)
                sh_btn = self._libv("online_lib_tracker_shelves_btn")
                if sh_btn is not None:
                    sh_btn.setText(tr("library.btn_shelves"))
                    if hasattr(sh_btn, "set_badge_count"):
                        sh_btn.set_badge_count(0)
                note_ed = self._libv("online_lib_tracker_note_edit")
                if note_ed is not None:
                    note_ed.clear()
                return

            bar.setEnabled(True)
            store = self._get_user_state_store()
            row = make_online_book_tracker_row(book)
            item = store.get_item(book_row=row)
            bk_key = item.book_key if item is not None else make_online_book_key(book)
            shelf_ids = store.get_book_shelf_ids(bk_key)

            st_cb = self._libv("online_lib_tracker_status_combo")
            if st_cb is not None:
                st_val = item.status if item is not None else ""
                idx = st_cb.findData(st_val)
                st_cb.setCurrentIndex(idx if idx >= 0 else 0)
            rat = self._libv("online_lib_tracker_rating")
            if rat is not None:
                rat.set_rating(item.rating if item is not None else None, emit=False)
            sh_btn = self._libv("online_lib_tracker_shelves_btn")
            if sh_btn is not None:
                sh_btn.setText(tr("library.btn_shelves"))
                if hasattr(sh_btn, "set_badge_count"):
                    sh_btn.set_badge_count(len(shelf_ids))
            note_ed = self._libv("online_lib_tracker_note_edit")
            if note_ed is not None:
                note_ed.setText(item.user_note if item is not None else "")
        finally:
            self._online_syncing_card = False

    def _clear_online_book_details(self) -> None:
        self._ensure_online_library_state()
        if hasattr(self, "_flush_online_card_note_save"):
            self._flush_online_card_note_save()
        self._online_preview_req_id = int(getattr(self, "_online_preview_req_id", 0)) + 1
        self._online_current_book = None
        self._sync_online_card_tracker(None)
        strip = self._libv("online_lib_formats_strip")
        if strip is not None:
            strip.clear()
        det = self._libv("online_lib_book_details")
        if det is not None:
            det.clear()
        cov = self._libv("online_lib_book_cover")
        if cov is not None:
            cov.setPixmap(QPixmap())
            cov.setText(tr("library.cover_placeholder"))

    def _render_online_book_details(self, book: RemoteBook, details: dict | None = None) -> None:
        src = self._get_online_source_by_id(self._active_library_source_id)
        strip = self._libv("online_lib_formats_strip")
        if strip is not None:
            badges, overflow = build_book_format_badges(book, max_items=12)
            strip.set_badges(
                badges,
                overflow=overflow,
                tooltip=describe_book_formats_tooltip(book, tr_fn=tr),
            )
        det = self._libv("online_lib_book_details")
        if det is not None:
            html_txt = build_online_book_details_html(
                book,
                details,
                tr_fn=tr,
                is_local_folder=is_local_folder_source(src),
            )
            det.setHtml(html_txt)
        cov = self._libv("online_lib_book_cover")
        if cov is not None:
            if details is None:
                cov.setPixmap(QPixmap())
                cov.setText(tr("library.cover_loading"))
            else:
                cov_bytes = details.get("cover_bytes")
                if cov_bytes:
                    pix = QPixmap()
                    if pix.loadFromData(cov_bytes) and not pix.isNull():
                        scaled = pix.scaled(
                            152,
                            206,
                            Qt.AspectRatioMode.KeepAspectRatio,
                            Qt.TransformationMode.SmoothTransformation,
                        )
                        cov.setText("")
                        cov.setPixmap(scaled)
                    else:
                        cov.setPixmap(QPixmap())
                        cov.setText(tr("library.cover_missing"))
                else:
                    cov.setPixmap(QPixmap())
                    cov.setText(tr("library.cover_missing"))

    def _on_online_book_current_changed(self, current: QTreeWidgetItem | None, _previous=None) -> None:
        self._ensure_online_library_state()
        if hasattr(self, "_flush_online_card_note_save"):
            self._flush_online_card_note_save()
        if current is None:
            self._clear_online_book_details()
            return
        rid = str(current.data(0, _ROLE_REMOTE_ID) or "")
        book = self._online_books_by_rid.get(rid)
        if book is None:
            self._clear_online_book_details()
            return
        self._online_current_book = book
        self._sync_online_card_tracker(book)
        self._online_preview_req_id = int(getattr(self, "_online_preview_req_id", 0)) + 1
        req_id = self._online_preview_req_id
        src = self._get_online_source_by_id(self._active_library_source_id)
        resolved_path, resolved_fmt = resolve_book_local_file(
            book,
            preferred_formats=src.format_priority if src is not None else None,
            verify_exists=True,
        )
        if resolved_path:
            preview_book = (
                dataclass_replace(book, local_path=resolved_path, local_format=resolved_fmt)
                if resolved_path != book.local_path
                else book
            )
            self._render_online_book_details(book, details=None)
            self._get_online_library_task_runner().start_preview(
                req_id,
                preview_book,
                on_done=self._apply_online_book_preview,
            )
        elif src is not None and not is_local_folder_source(src) and (
            src.provider_type == PROVIDER_LITRES or bool(book.cover_url)
        ):
            self._render_online_book_details(book, details=None)
            self._get_online_library_task_runner().start_preview(
                req_id,
                book,
                source=src,
                credentials=getattr(self, "_online_credentials", None),
                db_path=self._online_catalog_db_path() if hasattr(self, "_online_catalog_db_path") else "",
                on_done=self._apply_online_book_preview,
            )
        else:
            self._render_online_book_details(book, details={})

    def _apply_online_book_preview(self, req_id: int, book: RemoteBook, details: dict) -> None:
        if getattr(self, "_closing", False):
            return
        if req_id != getattr(self, "_online_preview_req_id", 0):
            return
        if book.remote_id in self._online_books_by_rid:
            self._online_books_by_rid[book.remote_id] = book
        if self._online_current_book is not None and self._online_current_book.remote_id == book.remote_id:
            self._online_current_book = book
        tree = self._libv("online_lib_tree")
        if tree is not None:
            cur_it = tree.currentItem()
            if cur_it is not None and str(cur_it.data(0, _ROLE_REMOTE_ID) or "") == book.remote_id:
                new_series = format_book_series(book)
                if new_series and cur_it.text(2) != new_series:
                    cur_it.setText(2, new_series)
        self._render_online_book_details(book, details=details)

    def _schedule_online_books_search_refresh(self, delay_ms: int = 220) -> None:
        if getattr(self, "_closing", False):
            return
        timer = getattr(self, "_online_search_debounce_timer", None)
        if timer is None:
            timer = QTimer(self._qt_parent())
            timer.setSingleShot(True)
            timer.timeout.connect(self._refresh_online_books_view)
            self._online_search_debounce_timer = timer
        timer.start(int(delay_ms))

    def _invalidate_online_undownloaded_cache(self) -> None:
        self._cached_undownloaded_visible_count = None
        self._cached_undownloaded_cache_key = None
