"""Координатор синхронизации, скачивания, импорта и локальных операций сетевых библиотек."""

from __future__ import annotations

import os

from core.error_messages import format_user_error
from core.i18n import tr
from core.logger import get_logger
from core.online_libraries import (
    MEDIA_TYPE_COMIC,
    MEDIA_TYPE_TEXT,
    LibrarySourceConfig,
    LocalOrganizeSummary,
    OnlineLibraryCatalogIndex,
    RemoteBook,
    apply_local_book_edit_and_sync,
    convert_local_cbr_to_cbz_and_sync,
    get_provider_descriptor,
    is_plugin_provider_type,
    is_strict_format_priority,
    load_local_book_for_edit,
    organize_local_folder_books,
    resolve_source_storage_dir,
)
from core.online_libraries.services import (
    build_online_import_entry,
    can_write_back_local_book,
    describe_download_summary,
    is_book_downloadable,
    is_inpx_source,
    is_local_cbr_book,
    is_local_folder_source,
    mark_source_synced,
    summarize_selected_books,
)
from core.online_libraries.storage import MAX_ONLINE_SEARCH_LIMIT
from ui.app_runtime import ContextAwareController
from ui.dialogs import (
    BookEditDialog,
    show_themed_confirm,
    show_themed_message,
)

logger = get_logger("online_library_controller")


class OnlineLibraryActionsMixin(ContextAwareController):
    """Фоновые операции сетевых библиотек: синк, скачивание, импорт, правка и упорядочивание."""

    def _sync_active_online_source(self) -> None:
        self._ensure_online_library_state()
        if self._is_online_library_busy():
            return
        src = self._get_online_source_by_id(self._active_library_source_id)
        if src is None:
            return
        if is_plugin_provider_type(src.provider_type) and get_provider_descriptor(src.provider_type) is None:
            self._notify_online_toast(
                tr("online_lib.err_plugin_unavailable", provider=src.provider_type),
                kind="warning",
            )
            return

        status_key = "online_lib.status_scanning" if is_local_folder_source(src) else "online_lib.status_syncing"
        self._set_online_busy_ui(True, tr(status_key, name=src.name))
        lib_view = getattr(getattr(self, "views", None), "library", None)
        prog = getattr(lib_view, "online_lib_progress_bar", None) if lib_view is not None else None
        if prog is not None:
            prog.setRange(0, 0)

        self._get_online_library_task_runner().start_sync(
            src,
            self._online_credentials,
            db_path=self._online_catalog_db_path() if is_local_folder_source(src) else "",
            on_progress=self._on_online_sync_progress,
            on_done=self._on_online_sync_done,
            on_error=self._on_online_sync_error,
        )

    def _on_online_sync_done(
        self,
        source_id: str,
        books: list[RemoteBook],
        sync_result,
        was_cancelled: bool = False,
    ) -> None:
        if getattr(self, "_closing", False):
            return
        self._set_online_busy_ui(False)

        if was_cancelled:
            self._notify_online_toast(tr("online_lib.status_cancelled"), kind="info")
            self._refresh_online_books_view()
            return

        index = self._get_online_catalog_index()
        stats = index.upsert_books(source_id, books, prune_missing=True)
        index.verify_local_files(source_id)
        synced_src = self._get_online_source_by_id(source_id)
        if synced_src is not None and not is_local_folder_source(synced_src) and not is_inpx_source(synced_src):
            try:
                storage_root = resolve_source_storage_dir(synced_src, getattr(self, "base_dir", "."))
                raw_tokens = self.app_settings.get("filename_tokens")
                fn_tokens = raw_tokens if isinstance(raw_tokens, list) else None
                fn_mode = str(self.app_settings.get("filename_mode", "default") or "default")
                index.reconcile_existing_files(
                    synced_src,
                    storage_root,
                    filename_tokens=fn_tokens,
                    app_filename_mode=fn_mode,
                )
            except Exception as exc:
                logger.debug("Не удалось сопоставить локальные файлы источника %s: %s", source_id, exc)

        sources = mark_source_synced(self._get_online_library_sources(), source_id)
        self._save_online_library_sources(sources)

        self._refresh_online_books_view()
        self._notify_online_toast(
            tr(
                "online_lib.toast_sync_done",
                total=len(books),
                added=stats.get("added", 0),
                updated=stats.get("updated", 0),
            ),
            kind="success",
        )

    def _on_online_sync_error(self, err: str) -> None:
        if getattr(self, "_closing", False):
            return
        self._set_online_busy_ui(False)
        self._refresh_online_books_view()
        show_themed_message(self._qt_parent(), tr("common.error"), tr("online_lib.err_sync", error=format_user_error(err)), "error")

    def _download_selected_online_books(self) -> None:
        self._ensure_online_library_state()
        src = self._get_online_source_by_id(self._active_library_source_id)
        if src is None:
            return
        allow_comics = MEDIA_TYPE_COMIC in (src.include_media_types or ())
        selection = summarize_selected_books(
            self._get_selected_online_books(),
            allow_comics=allow_comics,
            preferred_formats=src.format_priority,
        )
        if not selection.downloadable:
            self._notify_online_toast(tr("online_lib.msg_nothing_to_download"), kind="info")
            return
        self._start_online_download(src, selection.downloadable)

    def _download_all_online_books(self, *, confirm_fn=None) -> None:
        self._ensure_online_library_state()
        src = self._get_online_source_by_id(self._active_library_source_id)
        if src is None:
            return
        media_types = tuple(src.include_media_types or (MEDIA_TYPE_TEXT,))
        allow_comics = MEDIA_TYPE_COMIC in media_types
        strict_fmt = is_strict_format_priority(src.format_priority)
        index = self._get_online_catalog_index()
        status_filter = "all" if strict_fmt else "cloud"
        raw_books: list[RemoteBook] = []
        offset = 0
        while True:
            res = index.search(
                src.source_id,
                "",
                media_types=media_types,
                status_filter=status_filter,
                limit=MAX_ONLINE_SEARCH_LIMIT,
                offset=offset,
            )
            batch = list(res.get("items") or [])
            if not batch:
                break
            raw_books.extend(batch)
            if not res.get("truncated"):
                break
            offset += len(batch)
        books = [
            b
            for b in raw_books
            if is_book_downloadable(
                b,
                allow_comics=allow_comics,
                preferred_formats=src.format_priority,
            )
        ]
        if not books:
            self._notify_online_toast(tr("online_lib.msg_nothing_to_download"), kind="info")
            return
        if len(books) > 25:
            confirm = confirm_fn if confirm_fn is not None else show_themed_confirm
            if not confirm(
                self._qt_parent(),
                tr("online_lib.confirm_dl_all_title"),
                tr("online_lib.confirm_dl_all_msg", count=len(books), name=src.name),
            ):
                return
        self._start_online_download(src, books)

    def _start_online_download(self, source: LibrarySourceConfig, books: list[RemoteBook]) -> None:
        if self._is_online_library_busy() or not books:
            return
        if is_plugin_provider_type(source.provider_type) and get_provider_descriptor(source.provider_type) is None:
            self._notify_online_toast(
                tr("online_lib.err_plugin_unavailable", provider=source.provider_type),
                kind="warning",
            )
            return
        storage_root = resolve_source_storage_dir(source, getattr(self, "base_dir", "."))
        raw_tokens = self.app_settings.get("filename_tokens")
        filename_tokens = raw_tokens if isinstance(raw_tokens, list) else None
        fn_mode = str(self.app_settings.get("filename_mode", "default") or "default")

        self._set_online_busy_ui(True, tr("online_lib.status_downloading", cur=0, total=len(books), title=""))
        lib_view = getattr(getattr(self, "views", None), "library", None)
        prog = getattr(lib_view, "online_lib_progress_bar", None) if lib_view is not None else None
        if prog is not None:
            prog.setRange(0, len(books))
            prog.setValue(0)

        self._get_online_library_task_runner().start_download(
            source,
            self._online_credentials,
            db_path=self._online_catalog_db_path(),
            storage_root=storage_root,
            books=books,
            filename_tokens=filename_tokens,
            app_filename_mode=fn_mode,
            on_progress=self._on_online_dl_progress,
            on_done=self._on_online_dl_done,
            on_error=self._on_online_dl_error,
        )

    def _on_online_dl_done(self, summary) -> None:
        if getattr(self, "_closing", False):
            return
        self._set_online_busy_ui(False)
        self._refresh_online_books_view()
        toast = describe_download_summary(summary)
        msg = tr(toast.i18n_key, **toast.params) + toast.suffix
        self._notify_online_toast(msg, kind=toast.kind)

    def _on_online_dl_error(self, err: str) -> None:
        if getattr(self, "_closing", False):
            return
        self._set_online_busy_ui(False)
        self._refresh_online_books_view()
        show_themed_message(self._qt_parent(), tr("common.error"), tr("online_lib.err_download", error=format_user_error(err)), "error")

    def _cancel_online_library_task(self) -> None:
        self._get_online_library_task_runner().cancel_active()
        lib_view = getattr(getattr(self, "views", None), "library", None)
        cancel_btn = getattr(lib_view, "online_lib_cancel_btn", None) if lib_view is not None else None
        if cancel_btn is not None:
            cancel_btn.setEnabled(False)
        lbl = getattr(lib_view, "online_lib_status_lbl", None) if lib_view is not None else None
        if lbl is not None:
            lbl.setText(tr("online_lib.status_cancelling"))

    @staticmethod
    def _build_online_import_entry(book: RemoteBook) -> dict:
        return build_online_import_entry(book)

    def _resolve_online_import_entries(self, *, explicit_format: str = "") -> list[dict]:
        src = self._get_online_source_by_id(self._active_library_source_id)
        pref = src.format_priority if src is not None else None
        selected = self._get_selected_online_books()
        if explicit_format:
            entries: list[dict] = []
            for book in selected:
                entry = build_online_import_entry(
                    book,
                    preferred_formats=pref,
                    explicit_format=explicit_format,
                )
                if entry.get("path"):
                    entries.append(entry)
            return entries
        return summarize_selected_books(selected, preferred_formats=pref).import_entries

    def _add_online_books_to_converter(self, _checked: bool = False, *, explicit_format: str = "") -> None:
        entries = self._resolve_online_import_entries(explicit_format=explicit_format)
        if not entries:
            self._notify_online_toast(tr("online_lib.msg_no_downloaded_selected"), kind="info")
            return
        self.enqueue_library_entries(entries)
        self._notify_online_toast(tr("library.msg_added_to_converter", count=len(entries)), kind="success")

    def _send_online_books_to_reader(self, _checked: bool = False, *, explicit_format: str = "") -> None:
        self._ensure_online_library_state()
        if hasattr(self, "_has_blocking_workers") and self._has_blocking_workers():
            show_themed_message(self._qt_parent(), tr("common.warning"), tr("common.busy_workers_warning"), "warning")
            return
        if self._is_online_library_busy():
            show_themed_message(self._qt_parent(), tr("common.info"), tr("online_lib.warn_busy"), "info")
            return
        entries = self._resolve_online_import_entries(explicit_format=explicit_format)
        if not entries:
            self._notify_online_toast(tr("online_lib.msg_no_downloaded_selected"), kind="info")
            return

        policy = self.app_settings.get("library_metadata_policy", "library_priority")

        def _on_loaded(imported_items, cancelled, skipped_items=None):
            skipped = list(skipped_items or [])
            if skipped and not cancelled:
                max_shown = 10
                lines = [tr("converter.msg_import_skipped_header", count=len(skipped)), ""]
                for item in skipped[:max_shown]:
                    name = (item.get("name") if isinstance(item, dict) else str(item)) or "?"
                    reason_code = item.get("reason") if isinstance(item, dict) else "parse_error"
                    reason_label = (
                        tr("converter.import_reason_drm")
                        if reason_code == "drm"
                        else tr("converter.import_reason_error")
                    )
                    lines.append(f"• {name} — {reason_label}")
                if len(skipped) > max_shown:
                    lines.append(tr("converter.msg_import_skipped_more", count=len(skipped) - max_shown))
                show_themed_message(self._qt_parent(), tr("common.warning"), "\n".join(lines), "warning")
            if cancelled or not imported_items:
                return
            self.send_to_reader_clicked(target_items=imported_items)

        self._get_online_library_task_runner().start_import_for_reader(
            entries,
            library_metadata_policy=policy,
            on_loaded=_on_loaded,
        )

    def _edit_online_local_book(self, book: RemoteBook) -> None:
        """Открывает редактор метаданных/обложки для локальной книги или комикса и сразу обновляет кэш."""
        self._ensure_online_library_state()
        if self._is_online_library_busy():
            show_themed_message(self._qt_parent(), tr("common.info"), tr("online_lib.warn_busy"), "info")
            return
        if not can_write_back_local_book(book):
            return

        src = self._get_online_source_by_id(book.source_id)
        root_dir = str(src.custom_dir or "") if is_local_folder_source(src) else ""
        db_path = self._online_catalog_db_path()

        def _on_loaded(data: dict) -> None:
            if getattr(self, "_closing", False):
                return
            self._set_online_busy_ui(False)
            out_fmt = str(self.app_settings.get("format", "epub") or "epub")
            fn_mode = str(self.app_settings.get("filename_mode", "default") or "default")
            fn_tokens = self.app_settings.get("filename_tokens")
            dlg = BookEditDialog(
                self._qt_parent(),
                data,
                out_fmt,
                filename_mode=fn_mode,
                filename_tokens=fn_tokens if isinstance(fn_tokens, list) else None,
                app_settings=self.app_settings,
            )
            dlg.chk_save_source.setChecked(True)
            dlg.chk_save_source.setEnabled(False)
            try:
                if dlg.exec() != dlg.DialogCode.Accepted:
                    return
                data["meta"] = dlg.get_meta()
                cov_bytes, cov_mime, cov_mod = dlg.get_cover_state()
                if cov_mod:
                    data["cover_bytes"] = cov_bytes
                    data["cover_mime"] = cov_mime
                    data["cover_modified"] = True
                cs_spec = dlg.get_cover_studio_spec()
                if cs_spec and cs_spec != self.app_settings.get("cover_studio_spec"):
                    self.app_settings["cover_studio_spec"] = cs_spec
                    self.save_app_settings()
            finally:
                dlg.deleteLater()

            def _save_fn() -> RemoteBook:
                idx = OnlineLibraryCatalogIndex(db_path)
                return apply_local_book_edit_and_sync(
                    data,
                    book,
                    catalog_index=idx,
                    root_dir=root_dir,
                )

            def _on_saved(updated: RemoteBook) -> None:
                if getattr(self, "_closing", False):
                    return
                self._set_online_busy_ui(False)
                self._refresh_online_books_view(select_remote_id=updated.remote_id)
                self._notify_online_toast(tr("online_lib.toast_meta_saved", title=updated.title), kind="success")

            def _on_save_err(err: str) -> None:
                if getattr(self, "_closing", False):
                    return
                self._set_online_busy_ui(False)
                self._refresh_online_books_view()
                show_themed_message(self._qt_parent(), tr("common.error"), tr("online_lib.err_edit_meta", error=format_user_error(err)), "error")

            self._set_online_busy_ui(True)
            self._get_online_library_task_runner().start_bg_task(
                _save_fn,
                on_done=_on_saved,
                on_error=_on_save_err,
            )

        def _on_load_err(err: str) -> None:
            if getattr(self, "_closing", False):
                return
            self._set_online_busy_ui(False)
            show_themed_message(self._qt_parent(), tr("common.error"), tr("online_lib.err_edit_meta", error=format_user_error(err)), "error")

        self._set_online_busy_ui(True)
        self._get_online_library_task_runner().start_bg_task(
            lambda: load_local_book_for_edit(book),
            on_done=_on_loaded,
            on_error=_on_load_err,
        )

    def _convert_online_local_cbr(self, book: RemoteBook) -> None:
        """Конвертирует локальный .cbr в .cbz рядом с исходником и сразу регистрирует его в каталоге."""
        self._ensure_online_library_state()
        if self._is_online_library_busy():
            show_themed_message(self._qt_parent(), tr("common.info"), tr("online_lib.warn_busy"), "info")
            return
        if not is_local_cbr_book(book):
            return

        src = self._get_online_source_by_id(book.source_id)
        root_dir = str(src.custom_dir or "") if is_local_folder_source(src) else ""
        db_path = self._online_catalog_db_path()

        def _conv_fn() -> RemoteBook:
            idx = OnlineLibraryCatalogIndex(db_path)
            return convert_local_cbr_to_cbz_and_sync(
                book,
                catalog_index=idx,
                root_dir=root_dir,
            )

        def _on_done(new_book: RemoteBook) -> None:
            if getattr(self, "_closing", False):
                return
            self._set_online_busy_ui(False)
            self._refresh_online_books_view(select_remote_id=new_book.remote_id)
            self._notify_online_toast(
                tr("online_lib.toast_cbr_converted", name=os.path.basename(new_book.local_path)),
                kind="success",
            )

        def _on_err(err: str) -> None:
            if getattr(self, "_closing", False):
                return
            self._set_online_busy_ui(False)
            self._refresh_online_books_view()
            show_themed_message(self._qt_parent(), tr("common.error"), tr("online_lib.err_cbr_to_cbz", error=format_user_error(err)), "error")

        self._set_online_busy_ui(True)
        self._get_online_library_task_runner().start_bg_task(
            _conv_fn,
            on_done=_on_done,
            on_error=_on_err,
        )

    def _organize_online_local_books(self, books: list[RemoteBook]) -> None:
        """Перемещает выбранные файлы локальной папки-библиотеки по шаблону пути и обновляет индекс."""
        self._ensure_online_library_state()
        if self._is_online_library_busy():
            show_themed_message(self._qt_parent(), tr("common.info"), tr("online_lib.warn_busy"), "info")
            return
        src = self._get_online_source_by_id(self._active_library_source_id)
        if not is_local_folder_source(src) or not books:
            return

        db_path = self._online_catalog_db_path()
        raw_tokens = self.app_settings.get("filename_tokens")
        filename_tokens = raw_tokens if isinstance(raw_tokens, list) else None
        app_fn_mode = str(self.app_settings.get("filename_mode", "default") or "default")
        target_books = list(books)

        def _run() -> LocalOrganizeSummary:
            idx = OnlineLibraryCatalogIndex(db_path)
            return organize_local_folder_books(
                src,
                target_books,
                catalog_index=idx,
                user_state=None,
                filename_tokens=filename_tokens,
                app_filename_mode=app_fn_mode,
            )

        def _on_done(summary: LocalOrganizeSummary) -> None:
            if getattr(self, "_closing", False):
                return
            self._set_online_busy_ui(False)
            user_state = self._get_user_state_store() if hasattr(self, "_get_user_state_store") else None
            for item in summary.items:
                if item.status == "moved":
                    if (
                        user_state is not None
                        and item.new_remote_id
                        and item.new_remote_id != item.old_remote_id
                    ):
                        try:
                            user_state.migrate_book_key(
                                f"lib:{src.source_id}:{item.old_remote_id}",
                                f"lib:{src.source_id}:{item.new_remote_id}",
                            )
                        except Exception as exc:
                            logger.warning(
                                "Не удалось перенести ключ трекера %s -> %s: %s",
                                item.old_remote_id,
                                item.new_remote_id,
                                exc,
                            )
                    if item.old_remote_id in self._online_checked_rids:
                        self._online_checked_rids.discard(item.old_remote_id)
                        if item.new_remote_id:
                            self._online_checked_rids.add(item.new_remote_id)
            select_rid = None
            if len(target_books) == 1 and summary.items and summary.items[0].new_remote_id:
                select_rid = summary.items[0].new_remote_id
            self._refresh_online_books_view(select_remote_id=select_rid)
            if summary.failed > 0:
                self._notify_online_toast(
                    tr(
                        "online_lib.toast_organize_partial",
                        moved=summary.moved,
                        in_place=summary.already_in_place,
                        failed=summary.failed,
                    ),
                    kind="warning",
                )
            elif summary.moved == 0 and summary.already_in_place > 0:
                self._notify_online_toast(
                    tr("online_lib.toast_organize_all_in_place", count=summary.already_in_place),
                    kind="info",
                )
            else:
                self._notify_online_toast(
                    tr(
                        "online_lib.toast_organize_done",
                        moved=summary.moved,
                        in_place=summary.already_in_place,
                    ),
                    kind="success",
                )

        def _on_err(err: str) -> None:
            if getattr(self, "_closing", False):
                return
            self._set_online_busy_ui(False)
            self._refresh_online_books_view()
            show_themed_message(self._qt_parent(), tr("common.error"), tr("online_lib.err_organize", error=format_user_error(err)), "error")

        self._set_online_busy_ui(True, tr("online_lib.status_organizing", count=len(target_books)))
        self._get_online_library_task_runner().start_bg_task(
            _run,
            on_done=_on_done,
            on_error=_on_err,
        )
