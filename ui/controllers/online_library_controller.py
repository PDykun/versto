"""Тонкий фасад контроллера сетевых библиотек (Литрес, OPDS) во вкладке «Библиотека»."""

from __future__ import annotations

import os

from PyQt6.QtCore import QTimer, QUrl
from PyQt6.QtGui import QAction, QDesktopServices
from PyQt6.QtWidgets import QFileDialog, QMenu

from core.error_messages import format_user_error
from core.i18n import tr
from core.library_services import build_shelf_membership_list
from core.logger import get_logger
from core.online_libraries import (
    AUTH_NONE,
    DEFAULT_PATH_TEMPLATE,
    PROVIDER_OPDS,
    LibrarySourceConfig,
    LocalDeleteSummary,
    OnlineLibraryCatalogIndex,
    OnlineLibraryCredentials,
    RemoteBook,
    delete_local_folder_books,
    get_provider_descriptor,
    is_plugin_provider_type,
    resolve_source_storage_dir,
)
from core.online_libraries.export_import import (
    apply_libraries_import,
    export_libraries_config,
    parse_libraries_import_file,
)
from core.online_libraries.services import (
    apply_source_credentials,
    find_online_source_by_id,
    is_inpx_source,
    is_local_folder_source,
    load_online_library_sources,
    make_online_book_tracker_row,
    migrate_legacy_inpx_setting,
    remove_online_source_from_settings,
    serialize_online_library_sources,
    sort_online_library_sources,
    upsert_online_source,
)
from core.web_articles.library_store import WEB_ARTICLES_SOURCE_ID, migrate_web_articles_library_name
from ui.controllers.library_subcontrollers import OnlineLibraryController
from ui.controllers.online_library_actions_mixin import OnlineLibraryActionsMixin
from ui.controllers.online_library_task_runner import (
    OnlineLibraryDownloadWorker as OnlineLibraryDownloadWorker,
)
from ui.controllers.online_library_task_runner import (
    OnlineLibrarySyncWorker as OnlineLibrarySyncWorker,
)
from ui.controllers.online_library_task_runner import (
    OnlineLibraryTaskRunner,
)
from ui.controllers.online_library_view import (
    _ROLE_ONLINE_RAW_TITLE as _ROLE_ONLINE_RAW_TITLE,
)
from ui.controllers.online_library_view import (
    _ROLE_REMOTE_ID as _ROLE_REMOTE_ID,
)
from ui.controllers.online_library_view import (
    ONLINE_RAIL_WIDTH_COLLAPSED as ONLINE_RAIL_WIDTH_COLLAPSED,
)
from ui.controllers.online_library_view import (
    ONLINE_RAIL_WIDTH_EXPANDED as ONLINE_RAIL_WIDTH_EXPANDED,
)
from ui.controllers.online_library_view import (
    OnlineLibraryViewMixin,
)
from ui.controllers.smart_shelves_controller_mixin import (
    make_smart_shelf_source_id,
    parse_smart_shelf_source_id,
)
from ui.dialogs import (
    OnlineLibrarySourceDialog,
    show_themed_confirm,
    show_themed_message,
)
from ui.dialogs.library_dialogs import BackupImportModeDialog, make_color_dot_icon
from ui.pages.library_page import (
    LIB_SOURCE_VIEW_EMPTY,
    LIB_SOURCE_VIEW_LOCAL,
    LIB_SOURCE_VIEW_ONLINE,
    LIB_SOURCE_VIEW_SMART,
)
from ui.svg_icons import SvgTextButton

logger = get_logger("online_library_controller")

ONLINE_CATALOG_DB_FILENAME = "online_libraries_cache.sqlite"


class OnlineLibraryControllerMixin(OnlineLibraryActionsMixin, OnlineLibraryViewMixin):
    """Тонкий координатор вкладки «Библиотека» для управления сетевыми и локальными источниками."""

    def _download_all_online_books(self) -> None:
        super()._download_all_online_books(confirm_fn=show_themed_confirm)

    def _ensure_online_library_state(self) -> None:
        if not hasattr(self, "_online_catalog_index"):
            self._online_catalog_index: OnlineLibraryCatalogIndex | None = None
        if not hasattr(self, "_online_credentials"):
            self._online_credentials = OnlineLibraryCredentials()
        if not hasattr(self, "_active_library_source_id"):
            saved_src = str(
                (getattr(self, "app_settings", None) or {}).get("online_libraries_active_source") or ""
            ).strip()
            if saved_src == WEB_ARTICLES_SOURCE_ID:
                saved_src = ""
            self._active_library_source_id: str = saved_src
        if not hasattr(self, "_online_rail_buttons"):
            self._online_rail_buttons: dict[str, SvgTextButton] = {}
        if not hasattr(self, "_online_books_by_rid"):
            self._online_books_by_rid: dict[str, RemoteBook] = {}
        if not hasattr(self, "_online_checked_rids"):
            self._online_checked_rids: set[str] = set()
        if not hasattr(self, "_online_lib_sync_worker"):
            self._online_lib_sync_worker: OnlineLibrarySyncWorker | None = None
        if not hasattr(self, "_online_lib_dl_worker"):
            self._online_lib_dl_worker: OnlineLibraryDownloadWorker | None = None
        if not hasattr(self, "_online_lib_bg_worker"):
            self._online_lib_bg_worker = None
        if not hasattr(self, "_online_lib_preview_workers"):
            self._online_lib_preview_workers = set()
        if not hasattr(self, "_online_preview_req_id"):
            self._online_preview_req_id = 0
        if not hasattr(self, "_online_current_book"):
            self._online_current_book: RemoteBook | None = None

    def _get_online_controller(self) -> OnlineLibraryController:
        ctrl = getattr(self, "_online_subcontroller", None)
        if ctrl is None:
            ctrl = OnlineLibraryController(self._host_or_self())
            self._online_subcontroller = ctrl
        return ctrl

    def _get_online_library_task_runner(self) -> OnlineLibraryTaskRunner:
        return self._get_online_controller().get_task_runner()

    def _online_catalog_db_path(self) -> str:
        return os.path.join(getattr(self, "base_dir", "."), ONLINE_CATALOG_DB_FILENAME)

    def _get_online_catalog_index(self) -> OnlineLibraryCatalogIndex:
        return self._get_online_controller().get_catalog_index()

    def _close_online_catalog_index(self) -> None:
        self._get_online_controller().close_catalog_index()

    def _get_online_library_sources(self) -> list[LibrarySourceConfig]:
        return [
            src
            for src in load_online_library_sources(self.app_settings)
            if src.source_id != WEB_ARTICLES_SOURCE_ID
        ]

    def _save_online_library_sources(self, sources: list[LibrarySourceConfig]) -> None:
        self.app_settings["online_libraries"] = serialize_online_library_sources(sources)
        self.save_app_settings()

    def _get_online_source_by_id(self, source_id: str) -> LibrarySourceConfig | None:
        return find_online_source_by_id(self._get_online_library_sources(), source_id)

    def _is_online_library_busy(self) -> bool:
        return self._get_online_library_task_runner().is_busy()

    def _select_library_source(self, source_id: str, *, preserve_checks: bool = False) -> None:
        self._ensure_online_library_state()
        self._flush_online_card_note_save()
        sid = str(source_id or "").strip()
        smart_id = parse_smart_shelf_source_id(sid)
        smart_shelf = None
        if smart_id is not None and hasattr(self, "_get_user_state_store"):
            try:
                smart_shelf = self._get_user_state_store().get_smart_shelf(smart_id)
            except Exception:
                smart_shelf = None
        src = self._get_online_source_by_id(sid) if (sid and smart_shelf is None) else None
        if src is None and smart_shelf is None:
            sorted_all = sort_online_library_sources(self._get_online_library_sources())
            if sorted_all:
                src = sorted_all[0]
                sid = src.source_id
            else:
                shelves = self._list_smart_shelves() if hasattr(self, "_list_smart_shelves") else []
                if shelves:
                    smart_shelf = shelves[0]
                    sid = make_smart_shelf_source_id(smart_shelf.id)
                else:
                    sid = ""

        self._active_library_source_id = sid
        app_settings = getattr(self, "app_settings", None)
        if isinstance(app_settings, dict):
            prev_saved = str(app_settings.get("online_libraries_active_source") or "").strip()
            if prev_saved != sid:
                app_settings["online_libraries_active_source"] = sid
                if hasattr(self, "save_app_settings"):
                    self.save_app_settings()
        if not preserve_checks:
            self._online_checked_rids.clear()
        self._update_library_rail_active_styles()

        stack = self._libv("lib_source_stack")
        if stack is None:
            return

        if smart_shelf is not None:
            stack.setCurrentIndex(LIB_SOURCE_VIEW_SMART)
            if hasattr(self, "_refresh_smart_shelf_view"):
                self._refresh_smart_shelf_view(preserve_checks=preserve_checks)
        elif src is None:
            stack.setCurrentIndex(LIB_SOURCE_VIEW_EMPTY)
        elif is_inpx_source(src):
            stack.setCurrentIndex(LIB_SOURCE_VIEW_LOCAL)
            if hasattr(self, "_on_inpx_source_selected"):
                self._on_inpx_source_selected(src)
        else:
            stack.setCurrentIndex(LIB_SOURCE_VIEW_ONLINE)
            self._refresh_online_books_view()
            db_path = self._online_catalog_db_path()
            if os.path.isfile(db_path):
                def _verify_files(s_id=sid, path=db_path) -> dict[str, int]:
                    return OnlineLibraryCatalogIndex(path).verify_local_files(s_id)

                def _on_verified(stats: dict[str, int], s_id=sid) -> None:
                    if getattr(self, "_closing", False):
                        return
                    cleared = int(stats.get("cleared", 0)) if isinstance(stats, dict) else 0
                    if cleared > 0 and getattr(self, "_active_library_source_id", "") == s_id:
                        self._refresh_online_books_view()

                self._get_online_library_task_runner().start_verify_task(
                    _verify_files,
                    on_done=_on_verified,
                    on_error=lambda err, s_id=sid: logger.debug(
                        "Не удалось сверить локальные файлы источника %s: %s", s_id, err
                    ),
                )

        if hasattr(self, "_sync_titlebar_panel_toggles"):
            self._sync_titlebar_panel_toggles()

    def _refresh_online_library_view_on_show(self, *, preserve_checks: bool = False) -> None:
        self._ensure_online_library_state()
        app_settings = getattr(self, "app_settings", None)
        if isinstance(app_settings, dict):
            migrated = migrate_legacy_inpx_setting(
                app_settings,
                default_name=tr("online_lib.default_name_inpx"),
            )
            if migrate_web_articles_library_name(
                app_settings,
                library_name=tr("web_article.library_name"),
            ):
                migrated = True
            if migrated and hasattr(self, "save_app_settings"):
                self.save_app_settings()
            saved_sid = str(app_settings.get("online_libraries_active_source") or "").strip()
            if saved_sid == WEB_ARTICLES_SOURCE_ID:
                saved_sid = ""
            if self._active_library_source_id == WEB_ARTICLES_SOURCE_ID:
                self._active_library_source_id = ""
            if not self._active_library_source_id or self._active_library_source_id == "local":
                self._active_library_source_id = saved_sid
        self._rebuild_library_source_rail()
        self._select_library_source(self._active_library_source_id, preserve_checks=preserve_checks)

    def _notify_online_toast(self, text: str, kind: str = "info") -> None:
        if hasattr(self, "show_toast"):
            self.show_toast(text, kind=kind)

    def _apply_source_secret(
        self,
        source: LibrarySourceConfig,
        secret: str | None,
        *,
        web_session: dict | None = None,
    ) -> bool:
        self._ensure_online_library_state()
        persisted = apply_source_credentials(
            source,
            self._online_credentials,
            secret,
            web_session=web_session,
        )
        if not persisted:
            self._notify_online_toast(tr("online_lib.warn_keyring_session_only"), kind="warning")
        return persisted

    def _can_auto_sync_source(self, source: LibrarySourceConfig | None) -> bool:
        """Возвращает True, если источник готов к автоматическому сканированию/синхронизации."""
        if source is None or is_inpx_source(source):
            return False
        if is_local_folder_source(source):
            folder = str(source.custom_dir or "").strip()
            return bool(folder and os.path.isdir(folder))
        if is_plugin_provider_type(source.provider_type):
            desc = get_provider_descriptor(source.provider_type)
            if desc is None:
                return False
            if desc.supports_url and not str(source.url or "").strip():
                return False
        if source.provider_type == PROVIDER_OPDS:
            return bool(str(source.url or "").strip())
        if source.auth_type == AUTH_NONE:
            return True
        creds = getattr(self, "_online_credentials", None)
        if creds is None:
            return False
        return bool(
            creds.has_credentials(source.source_id)
            or creds.load_session_json(source.source_id)
        )

    def _add_online_library_source(self) -> None:
        self._ensure_online_library_state()
        if self._is_online_library_busy():
            show_themed_message(self._qt_parent(), tr("common.info"), tr("online_lib.warn_busy"), "info")
            return
        sources = self._get_online_library_sources()
        existing_ids = {s.source_id for s in sources}
        default_tpl = str(
            self.app_settings.get("online_libraries_path_template", DEFAULT_PATH_TEMPLATE) or DEFAULT_PATH_TEMPLATE
        )
        dlg = OnlineLibrarySourceDialog(
            self._qt_parent(),
            source=None,
            existing_ids=existing_ids,
            default_path_template=default_tpl,
            credentials=self._online_credentials,
        )
        try:
            if dlg.exec() == dlg.DialogCode.Accepted and dlg.result_source is not None:
                new_src = dlg.result_source
                self._apply_source_secret(
                    new_src,
                    dlg.result_secret,
                    web_session=getattr(dlg, "result_web_session", None),
                )
                self._save_online_library_sources(upsert_online_source(sources, new_src))
                self._rebuild_library_source_rail()
                self._select_library_source(new_src.source_id)
                self._notify_online_toast(tr("online_lib.toast_source_added", name=new_src.name), kind="success")
                if self._can_auto_sync_source(new_src) and not self._is_online_library_busy():
                    self._sync_active_online_source()
        finally:
            dlg.deleteLater()

    def _edit_active_online_source(self) -> None:
        self._ensure_online_library_state()
        if self._is_online_library_busy():
            show_themed_message(self._qt_parent(), tr("common.info"), tr("online_lib.warn_busy"), "info")
            return
        src = self._get_online_source_by_id(self._active_library_source_id)
        if src is None:
            return
        sources = self._get_online_library_sources()
        existing_ids = {s.source_id for s in sources}
        default_tpl = str(
            self.app_settings.get("online_libraries_path_template", DEFAULT_PATH_TEMPLATE) or DEFAULT_PATH_TEMPLATE
        )
        dlg = OnlineLibrarySourceDialog(
            self._qt_parent(),
            source=src,
            existing_ids=existing_ids,
            default_path_template=default_tpl,
            credentials=self._online_credentials,
        )
        try:
            if dlg.exec() == dlg.DialogCode.Accepted and dlg.result_source is not None:
                updated = dlg.result_source
                local_scan_needed = is_local_folder_source(updated) and (
                    str(updated.custom_dir or "").strip() != str(src.custom_dir or "").strip()
                    or tuple(updated.include_media_types or ()) != tuple(src.include_media_types or ())
                )
                self._apply_source_secret(
                    updated,
                    dlg.result_secret,
                    web_session=getattr(dlg, "result_web_session", None),
                )
                self._save_online_library_sources(upsert_online_source(sources, updated))
                self._rebuild_library_source_rail()
                self._select_library_source(updated.source_id)
                self._notify_online_toast(tr("online_lib.toast_source_saved", name=updated.name), kind="success")
                if local_scan_needed and self._can_auto_sync_source(updated) and not self._is_online_library_busy():
                    self._sync_active_online_source()
        finally:
            dlg.deleteLater()

    def _delete_active_online_source(self) -> None:
        self._ensure_online_library_state()
        if self._is_online_library_busy():
            show_themed_message(self._qt_parent(), tr("common.info"), tr("online_lib.warn_busy"), "info")
            return
        src = self._get_online_source_by_id(self._active_library_source_id)
        if src is None:
            return
        if not show_themed_confirm(
            self._qt_parent(),
            tr("online_lib.confirm_delete_title"),
            tr("online_lib.confirm_delete_msg", name=src.name),
        ):
            return

        remove_online_source_from_settings(self.app_settings, src.source_id)
        self.save_app_settings()
        self._online_credentials.clear_source_credentials(src.source_id)
        try:
            self._get_online_catalog_index().delete_source(src.source_id)
        except Exception as exc:
            logger.warning("Не удалось очистить кэш удалённого источника: %s", exc)

        self._online_books_by_rid.clear()
        if hasattr(self, "_invalidate_online_undownloaded_cache"):
            self._invalidate_online_undownloaded_cache()
        self._online_checked_rids.clear()
        cur_book = getattr(self, "_online_current_book", None)
        if cur_book is not None and cur_book.source_id == src.source_id:
            self._online_current_book = None
        dirty_book = getattr(self, "_online_dirty_note_book", None)
        if dirty_book is not None and dirty_book.source_id == src.source_id:
            self._online_dirty_note_book = None

        next_sid = str(self.app_settings.get("online_libraries_active_source") or "").strip()
        self._active_library_source_id = next_sid
        self._rebuild_library_source_rail()
        self._select_library_source(next_sid)
        self._notify_online_toast(tr("online_lib.toast_source_deleted", name=src.name), kind="info")

    def _open_active_online_folder(self) -> None:
        self._ensure_online_library_state()
        src = self._get_online_source_by_id(self._active_library_source_id)
        if src is None:
            return
        folder = resolve_source_storage_dir(src, getattr(self, "base_dir", "."))
        os.makedirs(folder, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(folder))

    def _delete_selected_online_local_books(self) -> None:
        """Удаляет выбранные книги/статьи активной локальной папки-библиотеки из БД и с диска."""
        self._ensure_online_library_state()
        src = self._get_online_source_by_id(self._active_library_source_id)
        if not is_local_folder_source(src):
            return
        books = self._get_selected_online_books()
        if books:
            self._delete_online_local_books(books)

    def _delete_online_local_books(self, books: list[RemoteBook]) -> None:
        """Подтверждает и удаляет выбранные книги/статьи локальной папки из базы каталога и с диска."""
        self._ensure_online_library_state()
        if self._is_online_library_busy():
            show_themed_message(self._qt_parent(), tr("common.info"), tr("online_lib.warn_busy"), "info")
            return
        src = self._get_online_source_by_id(self._active_library_source_id)
        if not is_local_folder_source(src) or not books:
            return

        target_books = list(books)
        if len(target_books) == 1:
            confirm_msg = tr("online_lib.confirm_delete_book_one_msg", title=target_books[0].title)
        else:
            confirm_msg = tr("online_lib.confirm_delete_books_multi_msg", count=len(target_books))

        if not show_themed_confirm(self._qt_parent(), tr("online_lib.confirm_delete_books_title"), confirm_msg):
            return

        db_path = self._online_catalog_db_path()

        def _run() -> LocalDeleteSummary:
            idx = OnlineLibraryCatalogIndex(db_path)
            return delete_local_folder_books(
                src,
                target_books,
                catalog_index=idx,
            )

        def _on_done(summary: LocalDeleteSummary) -> None:
            if getattr(self, "_closing", False):
                return
            self._set_online_busy_ui(False)
            deleted_rids = {item.remote_id for item in summary.items if item.status == "deleted"}
            if deleted_rids:
                self._online_checked_rids.difference_update(deleted_rids)
                cur_book = getattr(self, "_online_current_book", None)
                if cur_book is not None and cur_book.source_id == src.source_id and cur_book.remote_id in deleted_rids:
                    self._online_current_book = None
                dirty_book = getattr(self, "_online_dirty_note_book", None)
                if (
                    dirty_book is not None
                    and dirty_book.source_id == src.source_id
                    and dirty_book.remote_id in deleted_rids
                ):
                    timer = getattr(self, "_online_note_timer", None)
                    if timer is not None and timer.isActive():
                        timer.stop()
                    self._online_dirty_note_book = None
            self._refresh_online_books_view()
            if summary.failed > 0:
                self._notify_online_toast(
                    tr(
                        "online_lib.toast_delete_books_partial",
                        deleted=summary.deleted,
                        failed=summary.failed,
                    ),
                    kind="warning",
                )
            else:
                self._notify_online_toast(
                    tr("online_lib.toast_delete_books_done", deleted=summary.deleted),
                    kind="success",
                )

        def _on_err(err: str) -> None:
            if getattr(self, "_closing", False):
                return
            self._set_online_busy_ui(False)
            self._refresh_online_books_view()
            show_themed_message(self._qt_parent(), tr("common.error"), tr("online_lib.err_delete_books", error=format_user_error(err)), "error")

        self._set_online_busy_ui(True, tr("online_lib.status_deleting_books", count=len(target_books)))
        self._get_online_library_task_runner().start_bg_task(
            _run,
            on_done=_on_done,
            on_error=_on_err,
        )

    # --- Трекер чтения и пользовательские полки для сетевых библиотек и локальных папок ---

    def _after_online_tracker_mutated(self, *, recheck_filter: bool = True) -> None:
        st_flt, sh_flt = self._get_online_tracker_filters()
        if recheck_filter and (st_flt != "all" or sh_flt is not None):
            self._refresh_online_books_view()
        else:
            self._refresh_online_library_reader_highlights()
        cur_book = getattr(self, "_online_current_book", None)
        if cur_book is not None:
            self._sync_online_card_tracker(cur_book)

    def _on_online_card_status_changed(self) -> None:
        if getattr(self, "_online_syncing_card", False):
            return
        book = getattr(self, "_online_current_book", None)
        st_cb = self._libv("online_lib_tracker_status_combo")
        if book is None or st_cb is None or not hasattr(self, "_get_user_state_store"):
            return
        val = str(st_cb.currentData() or "")
        row = make_online_book_tracker_row(book)
        store = self._get_user_state_store()
        if val:
            store.set_status(row, val)
        else:
            store.clear_status(row)
        self._after_online_tracker_mutated(recheck_filter=True)

    def _on_online_card_rating_changed(self, rating) -> None:
        if getattr(self, "_online_syncing_card", False):
            return
        book = getattr(self, "_online_current_book", None)
        if book is None or not hasattr(self, "_get_user_state_store"):
            return
        self._get_user_state_store().set_rating(make_online_book_tracker_row(book), rating)
        self._after_online_tracker_mutated(recheck_filter=True)

    def _on_online_card_note_edited(self, _text=None) -> None:
        if getattr(self, "_online_syncing_card", False):
            return
        book = getattr(self, "_online_current_book", None)
        if book is None:
            return
        self._online_dirty_note_book = book
        timer = getattr(self, "_online_note_timer", None)
        if timer is None:
            timer = QTimer(self._qt_parent())
            timer.setSingleShot(True)
            timer.timeout.connect(self._flush_online_card_note_save)
            self._online_note_timer = timer
        timer.start(450)

    def _flush_online_card_note_save(self) -> None:
        timer = getattr(self, "_online_note_timer", None)
        if timer is not None and timer.isActive():
            timer.stop()
        book = getattr(self, "_online_dirty_note_book", None)
        note_ed = self._libv("online_lib_tracker_note_edit")
        if book is None or note_ed is None or not hasattr(self, "_get_user_state_store"):
            return
        self._online_dirty_note_book = None
        self._get_user_state_store().set_note(make_online_book_tracker_row(book), note_ed.text())
        self._after_online_tracker_mutated(recheck_filter=False)

    def _apply_online_books_status(self, books: list[RemoteBook], status: str) -> None:
        if not books or not hasattr(self, "_get_user_state_store"):
            return
        rows = [make_online_book_tracker_row(b) for b in books]
        self._get_user_state_store().set_status_bulk(rows, status or None)
        self._after_online_tracker_mutated(recheck_filter=True)

    def _apply_online_books_shelf(self, books: list[RemoteBook], shelf_id: int, present: bool) -> None:
        if not books or not hasattr(self, "_get_user_state_store"):
            return
        store = self._get_user_state_store()
        for bk in books:
            store.set_book_shelf(make_online_book_tracker_row(bk), shelf_id, present)
        self._after_online_tracker_mutated(recheck_filter=True)

    def _create_shelf_and_assign_online_books(self, books: list[RemoteBook]) -> None:
        if not hasattr(self, "_prompt_create_new_shelf"):
            return
        new_sh = self._prompt_create_new_shelf()
        if new_sh is not None:
            self._apply_online_books_shelf(books, new_sh.id, True)

    def _on_online_card_shelves_clicked(self) -> None:
        book = getattr(self, "_online_current_book", None)
        btn = self._libv("online_lib_tracker_shelves_btn")
        if book is None or btn is None or not hasattr(self, "_get_user_state_store"):
            return
        store = self._get_user_state_store()
        rows = [make_online_book_tracker_row(book)]
        menu = QMenu(self._qt_parent())
        try:
            memberships = build_shelf_membership_list(store, rows)
            for m in memberships:
                act = QAction(make_color_dot_icon(m.color_hex), m.name, menu)
                act.setCheckable(True)
                act.setChecked(m.checked)
                target_present = not m.checked
                act.triggered.connect(
                    lambda _=False, sid=m.shelf_id, p=target_present, b=book: self._apply_online_books_shelf(
                        [b], sid, p
                    )
                )
                menu.addAction(act)
            if memberships:
                menu.addSeparator()
            act_new = menu.addAction(tr("library.menu_new_shelf"))
            act_new.triggered.connect(lambda _=False, b=book: self._create_shelf_and_assign_online_books([b]))
            anchor = btn.mapToGlobal(btn.rect().bottomLeft())
            menu.exec(anchor)
        finally:
            menu.deleteLater()

    # --- Экспорт и импорт настроек библиотек ---

    def _show_library_rail_io_menu(self, _checked: bool = False, *, anchor_btn=None) -> None:
        self._ensure_online_library_state()
        btn = anchor_btn if anchor_btn is not None else self._libv("lib_rail_io_btn")
        menu = QMenu(self._qt_parent())
        try:
            act_exp = menu.addAction(tr("online_lib.menu_export_libs"))
            act_exp.triggered.connect(self._export_libraries_config_clicked)
            act_imp = menu.addAction(tr("online_lib.menu_import_libs"))
            act_imp.triggered.connect(self._import_libraries_config_clicked)
            if hasattr(self, "open_manage_smart_shelves_dialog"):
                menu.addSeparator()
                act_smart = menu.addAction(tr("smart_shelves.menu_manage_smart_shelves"))
                act_smart.triggered.connect(self.open_manage_smart_shelves_dialog)
            if hasattr(self, "export_highlights_markdown_clicked"):
                menu.addSeparator()
                act_hl_md = menu.addAction(tr("library.menu_export_highlights_md"))
                act_hl_md.triggered.connect(self.export_highlights_markdown_clicked)
            if anchor_btn is not None:
                menu.exec(anchor_btn.mapToGlobal(anchor_btn.rect().bottomLeft()))
            elif btn is not None and btn.isVisible():
                menu.exec(btn.mapToGlobal(btn.rect().topRight()))
            else:
                menu.exec()
        finally:
            menu.deleteLater()

    def _export_libraries_config_clicked(self) -> None:
        self._ensure_online_library_state()
        default_fp = os.path.join(os.path.expanduser("~"), "versto_libraries_config.json")
        path, _ = QFileDialog.getSaveFileName(
            self._qt_parent(),
            tr("online_lib.dlg_export_libs_title"),
            default_fp,
            tr("library.filter_json"),
        )
        if not path:
            return
        if not path.lower().endswith(".json"):
            path += ".json"
        try:
            count = export_libraries_config(path, self.app_settings)
        except OSError as exc:
            show_themed_message(self._qt_parent(), tr("common.error"), tr("online_lib.err_export_libs", error=format_user_error(exc)), "error")
            return
        self._notify_online_toast(
            tr("online_lib.toast_libs_exported", count=count, path=os.path.basename(path)),
            kind="success",
        )

    def _import_libraries_config_clicked(self) -> None:
        self._ensure_online_library_state()
        if self._is_online_library_busy():
            show_themed_message(self._qt_parent(), tr("common.info"), tr("online_lib.warn_busy"), "info")
            return
        path, _ = QFileDialog.getOpenFileName(
            self._qt_parent(),
            tr("online_lib.dlg_import_libs_title"),
            os.path.expanduser("~"),
            tr("library.filter_json"),
        )
        if not path:
            return
        try:
            preview = parse_libraries_import_file(path)
        except (OSError, ValueError) as exc:
            show_themed_message(self._qt_parent(), tr("common.error"), tr("online_lib.err_import_libs", error=format_user_error(exc)), "error")
            return

        if not preview.sources:
            show_themed_message(self._qt_parent(), tr("common.info"), tr("online_lib.msg_import_libs_empty"), "info")
            return

        existing_sources = self._get_online_library_sources()
        if existing_sources:
            mode = BackupImportModeDialog.ask(self._qt_parent())
            if not mode:
                return
        else:
            mode = "merge"

        summary = apply_libraries_import(self.app_settings, preview, mode=mode)
        self.save_app_settings()
        self._active_library_source_id = str(self.app_settings.get("online_libraries_active_source") or "").strip()
        self._rebuild_library_source_rail()
        self._select_library_source(self._active_library_source_id)
        active_src = self._get_online_source_by_id(self._active_library_source_id)
        if (
            active_src is not None
            and is_local_folder_source(active_src)
            and not active_src.last_sync_ts
            and self._can_auto_sync_source(active_src)
            and not self._is_online_library_busy()
        ):
            self._sync_active_online_source()

        notes: list[str] = [
            tr(
                "online_lib.msg_import_libs_summary",
                added=summary.added,
                updated=summary.updated,
                total=summary.total,
            )
        ]
        if summary.missing_paths:
            shown = [f"• {name}: {missing_path}" for name, missing_path in summary.missing_paths[:5]]
            notes.append(tr("online_lib.msg_import_libs_missing_paths", items="\n".join(shown)))
        if summary.reauth_sources:
            notes.append(tr("online_lib.msg_import_libs_reauth", names=", ".join(summary.reauth_sources)))

        if summary.missing_paths or summary.reauth_sources:
            show_themed_message(self._qt_parent(), tr("common.info"), "\n\n".join(notes), "info")
        else:
            self._notify_online_toast(notes[0], kind="success")
