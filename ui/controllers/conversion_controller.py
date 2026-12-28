import os
import shutil
import tempfile

from PyQt6.QtCore import Qt, QTimer

from core.comic_converter import is_comic_convertible_format
from core.comic_importer import is_comic_book_data
from core.config import DEFAULT_OUTPUT_FORMAT, is_library_book_item
from core.css_preview import extract_title_style_params
from core.css_preview import generate_css_content as build_css_content
from core.error_messages import format_user_error
from core.fb2_processor import copy_meta_dict
from core.fb2cng_yaml_config import atomic_write_text, update_fbc_config_file
from core.i18n import tr
from core.logger import get_logger
from core.queue_services import (
    build_override_app_settings,
    group_items_by_effective_overrides,
    resolve_effective_item_profile,
)
from core.workers import ConversionWorker, DeviceSyncWorker
from ui.app_runtime import ContextAwareController
from ui.dialogs import (
    ConversionProgressDialog,
    show_conversion_summary_dialog,
    show_themed_message,
)

logger = get_logger("app")


class ConversionController(ContextAwareController):
    """Контроллер запуска и отслеживания пакетной конвертации книг."""

    _HOST_SYNC_ATTRS = frozenset({
        "_convert_worker",
        "_convert_progress_dlg",
        "_device_sync_worker",
    })

    def convert_all(self, debug=False):
        items = []
        for item_id, data in self.files_data.items():
            data["item_id"] = item_id
            items.append(data)
        self._call_host_or_self("_run_conversion", items, debug=debug)

    def convert_selected(self, debug=False):
        conv_view = getattr(getattr(self, "views", None), "converter", None)
        table = conv_view.table if conv_view is not None else None
        if table is None:
            return
        if hasattr(self, "_get_active_visible_rows"):
            selected_rows = self._get_active_visible_rows()
        else:
            selected_rows = sorted({
                idx.row() for idx in table.selectionModel().selectedRows()
                if not table.isRowHidden(idx.row())
            })
        items = []
        for r in selected_rows:
            it0 = table.item(r, 0)
            if not it0:
                continue
            item_id = it0.data(Qt.ItemDataRole.UserRole)
            data = self.files_data.get(item_id)
            if data:
                data["item_id"] = item_id
                items.append(data)
        self._call_host_or_self("_run_conversion", items, debug=debug)

    @staticmethod
    def _resolve_format_compression(settings, selected_format):
        if selected_format == "azw3":
            return settings.get("azw3_compression", "standard")
        if selected_format in ("kfx", "azw8"):
            return settings.get("kfx_compression", "none")
        return None

    def _prepare_conversion_params(self, debug, device_sync_params):
        selected_format = self.app_settings.get("output_format", DEFAULT_OUTPUT_FORMAT)
        compression = self._resolve_format_compression(self.app_settings, selected_format)

        sync_enabled = bool(device_sync_params) and not debug
        email_enabled = self.is_email_auto_send_ready() and not debug and not sync_enabled
        return {
            "selected_format": selected_format,
            "save_mode": self.app_settings.get("save_mode", "source"),
            "custom_dir": self.app_settings.get("custom_output_dir", ""),
            "title_style_params": self._get_title_style_params(),
            "compression": compression,
            "no_cover": str(self.app_settings.get("no_cover", "false")).lower() == "true",
            "skip_existing": str(self.app_settings.get("skip_existing", "false")).lower() == "true",
            "sync_enabled": sync_enabled,
            "email_enabled": email_enabled,
            "secondary_mode": "sync" if sync_enabled else ("email" if email_enabled else None),
        }

    def _materialize_override_group_config(self, grp, temp_dirs):
        """Создаёт временный изолированный config.yaml, CSS и title_style_params для группы с переопределениями."""
        if not grp.get("has_overrides"):
            return dict(self.app_settings), self.fbc_config_path, None
        ovr_dev = grp.get("override_device_profile") if "override_device_profile" in grp else grp.get("device_profile")
        ovr_fmt = grp.get("override_output_format") if "override_output_format" in grp else grp.get("output_format")
        ovr_preset = grp.get("override_style_preset") if "override_style_preset" in grp else grp.get("style_preset")
        eff_settings, ovr_css = build_override_app_settings(
            self.app_settings,
            device_profile=ovr_dev,
            output_format=ovr_fmt,
            style_preset=ovr_preset,
            presets_dir=getattr(self, "presets_dir", ""),
            bundled_presets_dir=getattr(self, "bundled_presets_dir", ""),
            fonts_dir=getattr(self, "fonts_dir", ""),
        )
        grp_tmp = tempfile.mkdtemp(prefix="versto_ovr_")
        temp_dirs.append(grp_tmp)
        grp_cfg = os.path.join(grp_tmp, "config.yaml")
        base_cfg = getattr(self, "fbc_config_path", "")
        if base_cfg and os.path.isfile(base_cfg):
            shutil.copy2(base_cfg, grp_cfg)
        else:
            atomic_write_text(grp_cfg, "version: 1\ndocument: {}\n")
        if ovr_css is not None:
            grp_css = os.path.join(grp_tmp, "ebook_styles.css")
            atomic_write_text(grp_css, ovr_css)
        elif (
            isinstance(eff_settings.get("css_ui_state"), dict)
            and eff_settings.get("css_ui_state") != self.app_settings.get("css_ui_state")
        ):
            grp_css = os.path.join(grp_tmp, "ebook_styles.css")
            atomic_write_text(grp_css, build_css_content(eff_settings["css_ui_state"], getattr(self, "fonts_dir", "")))
        else:
            grp_css = getattr(self, "css_path", "")
        update_fbc_config_file(
            grp_cfg,
            grp_css,
            eff_settings,
            bundle_dir=getattr(self, "base_dir", ""),
        )
        grp_title_style = (
            extract_title_style_params(eff_settings)
            if isinstance(eff_settings.get("css_ui_state"), dict)
            else None
        )
        return eff_settings, grp_cfg, grp_title_style

    def _start_device_sync_after_conversion(
        self, device_sync_params, save_mode, custom_dir, converted_files, progress_dlg, on_sync_finished
    ):
        sync_files = list(converted_files or [])
        for fp in (device_sync_params.get("existing_files") or []):
            if fp not in sync_files:
                sync_files.append(fp)
        if converted_files:
            if save_mode == "custom" and custom_dir and os.path.isdir(custom_dir):
                sync_src = custom_dir
            else:
                sync_src = os.path.dirname(converted_files[0])
        else:
            sync_src = device_sync_params.get("source_dir") or self._resolve_device_sync_source_dir()

        mode = device_sync_params.get("mode", "mtp")
        device_id = device_sync_params.get("device_id")
        if device_id is None and mode == "mtp" and hasattr(self, "_get_selected_mtp_device_id"):
            device_id = self._get_selected_mtp_device_id()

        meta_map = self._build_sync_book_metadata_map() if hasattr(self, "_build_sync_book_metadata_map") else {}
        sync_worker = DeviceSyncWorker(
            mode=mode,
            source_dir=sync_src,
            target_dir=device_sync_params.get("target_dir", "documents/books"),
            dry_run=bool(device_sync_params.get("dry_run", False)),
            explicit_files=sync_files,
            device_id=device_id,
            app_settings=dict(self.app_settings),
            book_metadata_map=meta_map,
            parent=self._qt_parent(),
        )
        self._device_sync_worker = sync_worker
        sync_worker.sync_progress.connect(progress_dlg.update_secondary)
        sync_worker.finished_sync.connect(on_sync_finished)
        progress_dlg.cancel_requested.connect(sync_worker.cancel)
        sync_worker.start()
        return sync_worker

    def _resolve_conversion_output_dir(self, save_mode, custom_dir, converted_files, items, debug, exclude_dir=""):
        excl_real = os.path.realpath(exclude_dir) if exclude_dir else ""
        visible_files = []
        for fp in (converted_files or []):
            if excl_real:
                try:
                    if os.path.commonpath([excl_real, os.path.realpath(fp)]) == excl_real:
                        continue
                except (ValueError, OSError):
                    pass
            visible_files.append(fp)
        if visible_files:
            first_dir = os.path.dirname(visible_files[0])
            if first_dir and os.path.isdir(first_dir):
                return first_dir
            if save_mode == "custom" and custom_dir and os.path.isdir(custom_dir):
                return custom_dir
            return first_dir
        if debug and items:
            if save_mode == "custom" and custom_dir and os.path.isdir(custom_dir):
                return custom_dir
            return os.path.dirname(items[0]["path"])
        return None

    def _show_conversion_outcome(
        self, params, items, debug, show_summary_on_success, result_box, sync_box, skipped_count, exclude_dir=""
    ):
        success_count = result_box.get("success_count", 0)
        converted_files = result_box.get("converted_files", [])
        convert_errors = result_box.get("convert_errors", [])
        email_error = result_box.get("email_error", "")
        cancelled = result_box.get("cancelled", False)
        failed_items = result_box.get("failed_items", [])
        output_dir = self._resolve_conversion_output_dir(
            params["save_mode"], params["custom_dir"], converted_files, items, debug, exclude_dir=exclude_dir
        )
        err_count = len(convert_errors)
        fmt_upper = params.get("formats_label") or params["selected_format"].upper()
        want_retry = False

        parent = self._qt_parent()
        if cancelled:
            want_retry = show_conversion_summary_dialog(
                parent,
                tr("common.info"),
                tr("converter.msg_cancelled", count=success_count),
                icon_type="warning" if err_count else "info",
                errors=convert_errors,
                output_dir=output_dir,
                allow_retry=bool(failed_items),
            )
        elif params["sync_enabled"] and sync_box:
            sync_ok = bool(sync_box.get("ok"))
            sync_sent = int(sync_box.get("sent_count", 0) or 0)
            if not sync_ok:
                if sync_box.get("error_code") == "permission" and hasattr(self, "_show_sync_permission_dialog"):
                    self._show_sync_permission_dialog(sync_box.get("error_path") or output_dir or "", dry_run=False)
                else:
                    want_retry = show_conversion_summary_dialog(
                        parent,
                        tr("settings.sync_title"),
                        tr("converter.msg_done_sync_err", count=success_count, e=format_user_error(sync_box.get("output", ""))),
                        icon_type="error",
                        errors=convert_errors,
                        output_dir=output_dir,
                        allow_retry=bool(failed_items),
                    )
            else:
                title = tr("converter.err_convert_title") if err_count else tr("common.done")
                summary = (
                    tr("converter.msg_done_sync_with_errors", fmt=fmt_upper, count=success_count, err_count=err_count, sent=sync_sent)
                    if err_count
                    else tr("converter.msg_done_sync", fmt=fmt_upper, count=success_count, sent=sync_sent)
                )
                want_retry = show_conversion_summary_dialog(
                    parent, title, summary, icon_type="warning" if err_count else "info",
                    errors=convert_errors, output_dir=output_dir, allow_retry=bool(failed_items),
                )
        elif params["email_enabled"] and converted_files:
            if email_error:
                want_retry = show_conversion_summary_dialog(
                    parent, tr("converter.err_email_title"), tr("converter.err_email", count=success_count, e=format_user_error(email_error)),
                    icon_type="error", errors=convert_errors, output_dir=output_dir, allow_retry=bool(failed_items),
                )
            else:
                recipient = self.app_settings.get("email_to", "").strip()
                title = tr("converter.err_convert_title") if err_count else tr("common.done")
                summary = (
                    tr("converter.msg_done_email_with_errors", fmt=fmt_upper, count=success_count, err_count=err_count, email=recipient)
                    if err_count
                    else tr("converter.msg_done_email", fmt=fmt_upper, count=success_count, email=recipient)
                )
                want_retry = show_conversion_summary_dialog(
                    parent, title, summary, icon_type="warning" if err_count else "info",
                    errors=convert_errors, output_dir=output_dir, allow_retry=bool(failed_items),
                )
        elif err_count or show_summary_on_success:
            skipped_suffix = tr("converter.msg_skipped_suffix", skipped=skipped_count) if skipped_count > 0 else ""
            if err_count:
                title = tr("converter.err_convert_title")
                summary = tr("converter.msg_done_with_errors", fmt=fmt_upper, count=success_count, err_count=err_count) + skipped_suffix
                icon_type = "error" if success_count == 0 else "warning"
            else:
                title = tr("common.done")
                summary = tr("converter.msg_done", fmt=fmt_upper, count=success_count) + skipped_suffix
                icon_type = "info"
            want_retry = show_conversion_summary_dialog(
                parent, title, summary, icon_type=icon_type,
                errors=convert_errors, output_dir=output_dir, allow_retry=bool(failed_items),
            )

        return want_retry, output_dir

    def _run_conversion(self, items, debug=False, show_summary_on_success=True, device_sync_params=None):
        if getattr(self, "_convert_worker", None) is not None and self._convert_worker.isRunning():
            logger.warning("Повторный запуск конвертации отклонён: конвертация уже выполняется")
            return None
        if not items:
            show_themed_message(self._qt_parent(), tr("common.warning"), tr("converter.warn_empty_list"), "warning")
            return None
        presets_dir = getattr(self, "presets_dir", "")
        bundled_presets_dir = getattr(self, "bundled_presets_dir", "")
        convertible_items = [
            it
            for it in items
            if (
                not is_comic_book_data(it)
                or is_comic_convertible_format(
                    resolve_effective_item_profile(
                        it,
                        self.app_settings,
                        presets_dir=presets_dir,
                        bundled_presets_dir=bundled_presets_dir,
                    )[1]
                )
            )
        ]
        if not convertible_items:
            show_themed_message(self._qt_parent(), tr("common.info"), tr("converter.msg_comic_convert_unsupported"), "info")
            return None
        items = convertible_items
        needs_fbc = any(not is_comic_book_data(it) for it in items)
        fbc_bin = self.fbc_cmd
        if needs_fbc and (not fbc_bin or not os.path.isfile(fbc_bin)):
            self._ensure_fbc_on_startup(
                interactive=True,
                on_ready=lambda it=items, d=debug, sp=device_sync_params: self._run_conversion(
                    it, debug=d, show_summary_on_success=show_summary_on_success, device_sync_params=sp
                ),
            )
            return None

        if hasattr(self, "_flush_pending_style_saves"):
            self._flush_pending_style_saves()
        if needs_fbc:
            self.save_visual_css(show_alert=False)
            self.update_fbc_config_file()
        params = self._prepare_conversion_params(debug, device_sync_params)
        groups = group_items_by_effective_overrides(
            items,
            self.app_settings,
            presets_dir=presets_dir,
            bundled_presets_dir=bundled_presets_dir,
        )
        use_grouped = len(groups) > 1 or any(g.get("has_overrides") for g in groups)
        if len(groups) == 1:
            params["selected_format"] = groups[0]["output_format"]
        elif len(groups) > 1:
            unique_formats = list(dict.fromkeys(g["output_format"].upper() for g in groups if g.get("output_format")))
            params["formats_label"] = ", ".join(unique_formats)

        progress_dlg = ConversionProgressDialog(
            self._qt_parent(), len(items), show_email=params["email_enabled"], secondary_mode=params["secondary_mode"],
        )
        self._convert_progress_dlg = progress_dlg
        bg_task_id = "convert_batch"
        total_items = max(1, len(items))
        if hasattr(self, "begin_bg_task"):
            self.begin_bg_task(
                bg_task_id,
                tr("shell.bg_task_convert", count=len(items)),
                detail=tr("converter.progress_convert_prep"),
                progress=0.0,
                cancel_callback=lambda: _cancel_active_worker(),
            )

        for it in items:
            if it.get("item_id"):
                self._set_item_status(it["item_id"], "", "")

        delete_after_send = bool((device_sync_params or {}).get("delete_after_send", False))
        lib_temp_dir = ""
        ovr_temp_dirs: list[str] = []
        created_workers: list[ConversionWorker] = []
        active_worker_ref: list[ConversionWorker | None] = [None]
        result_box = {
            "success_count": 0,
            "converted_files": [],
            "convert_errors": [],
            "email_error": "",
            "cancelled": False,
            "failed_items": [],
        }
        sync_box = {}
        current_sync_worker = [None]
        skipped_box = [0]

        from core.workers import stop_qthread_safely

        try:
            if params["sync_enabled"] and (
                delete_after_send or any(is_library_book_item(it, self.app_settings) for it in items)
            ):
                lib_temp_dir = tempfile.mkdtemp(prefix="fbc_lib_sync_")

            def _on_sync_finished(ok, output, dry_run):
                sync_box["ok"] = ok
                sync_box["output"] = output
                sync_box["dry_run"] = dry_run
                worker = current_sync_worker[0] or getattr(self, "_device_sync_worker", None)
                sync_box["sent_count"] = int(getattr(worker, "sent_count", 0) or 0) if worker else 0
                sync_box["error_code"] = getattr(worker, "last_error_code", "") if worker else ""
                sync_box["error_path"] = getattr(worker, "last_error_path", "") if worker else ""
                progress_dlg.finish_and_close()

            def _finalize_conversion_batch():
                if getattr(self, "_closing", False):
                    progress_dlg.finish_and_close()
                    return
                if params["sync_enabled"] and not result_box["cancelled"] and (
                    result_box["converted_files"] or skipped_box[0] > 0 or device_sync_params.get("existing_files")
                ):
                    if hasattr(self, "update_bg_task"):
                        self.update_bg_task(bg_task_id, detail=tr("shell.bg_task_sync"), progress=-1.0)
                    current_sync_worker[0] = self._start_device_sync_after_conversion(
                        device_sync_params,
                        params["save_mode"],
                        params["custom_dir"],
                        result_box["converted_files"],
                        progress_dlg,
                        _on_sync_finished,
                    )
                else:
                    progress_dlg.finish_and_close()

            def _cancel_active_worker():
                w = active_worker_ref[0]
                if w is not None:
                    w.cancel()

            progress_dlg.cancel_requested.connect(_cancel_active_worker)

            if not use_grouped:
                worker_items = [{**it, "meta": copy_meta_dict(it.get("meta") or {})} for it in items]
                convert_worker = ConversionWorker(
                    items=worker_items,
                    selected_format=params["selected_format"],
                    save_mode=params["save_mode"],
                    custom_dir=params["custom_dir"],
                    title_style_params=params["title_style_params"],
                    compression=params["compression"],
                    email_enabled=params["email_enabled"],
                    app_settings=dict(self.app_settings),
                    debug=debug,
                    no_cover=params["no_cover"],
                    skip_existing=params["skip_existing"],
                    fbc_cmd=fbc_bin,
                    fbc_config=self.fbc_config_path,
                    base_dir=self.base_dir,
                    app_name=self.app_name,
                    app_version=self.app_version,
                    library_temp_dir=lib_temp_dir,
                    temp_for_all=delete_after_send,
                    parent=self._qt_parent(),
                )
                created_workers.append(convert_worker)
                active_worker_ref[0] = convert_worker
                self._convert_worker = convert_worker
                convert_worker.convert_progress.connect(progress_dlg.update_conversion)
                if hasattr(self, "update_bg_task"):
                    convert_worker.convert_progress.connect(
                        lambda cur, txt: self.update_bg_task(bg_task_id, detail=txt, progress=cur / total_items)
                    )
                convert_worker.email_progress.connect(progress_dlg.update_email)
                convert_worker.item_status.connect(self._set_item_status)
                if hasattr(self, "_set_item_outputs"):
                    convert_worker.item_outputs.connect(self._set_item_outputs)

                def _on_finished(success_count, converted_files, convert_errors, email_error, cancelled, failed_items):
                    effective_cancelled = bool(cancelled or progress_dlg._cancelling)
                    skipped_box[0] = int(getattr(convert_worker, "skipped_count", 0) or 0)
                    result_box.update({
                        "success_count": success_count,
                        "converted_files": list(converted_files or []),
                        "convert_errors": list(convert_errors or []),
                        "email_error": email_error or "",
                        "cancelled": effective_cancelled,
                        "failed_items": list(failed_items or []),
                    })
                    _finalize_conversion_batch()

                convert_worker.finished_all.connect(_on_finished)
                convert_worker.start()
            else:
                group_state = {"index": 0, "offset": 0}

                def _start_group(g_idx):
                    grp = groups[g_idx]
                    grp_items = grp["items"]
                    eff_settings, grp_cfg, grp_title_style = self._materialize_override_group_config(grp, ovr_temp_dirs)
                    grp_format = grp["output_format"]
                    grp_compression = self._resolve_format_compression(eff_settings, grp_format)
                    grp_no_cover = str(eff_settings.get("no_cover", "false")).lower() == "true"
                    grp_skip_existing = str(eff_settings.get("skip_existing", "false")).lower() == "true"
                    worker_items = [{**it, "meta": copy_meta_dict(it.get("meta") or {})} for it in grp_items]
                    w = ConversionWorker(
                        items=worker_items,
                        selected_format=grp_format,
                        save_mode=params["save_mode"],
                        custom_dir=params["custom_dir"],
                        title_style_params=(grp_title_style if grp_title_style is not None else params["title_style_params"]), 
                        compression=grp_compression,
                        email_enabled=params["email_enabled"],
                        app_settings=eff_settings,
                        debug=debug,
                        no_cover=grp_no_cover,
                        skip_existing=grp_skip_existing,
                        fbc_cmd=fbc_bin,
                        fbc_config=grp_cfg,
                        base_dir=self.base_dir,
                        app_name=self.app_name,
                        app_version=self.app_version,
                        library_temp_dir=lib_temp_dir,
                        temp_for_all=delete_after_send,
                        parent=self._qt_parent(),
                    )
                    created_workers.append(w)
                    active_worker_ref[0] = w
                    self._convert_worker = w
                    base_offset = group_state["offset"]
                    w.convert_progress.connect(
                        lambda cur, txt, off=base_offset: progress_dlg.update_conversion(off + cur, txt)
                    )
                    if hasattr(self, "update_bg_task"):
                        w.convert_progress.connect(
                            lambda cur, txt, off=base_offset: self.update_bg_task(
                                bg_task_id, detail=txt, progress=(off + cur) / total_items
                            )
                        )
                    w.email_progress.connect(progress_dlg.update_email)
                    w.item_status.connect(self._set_item_status)
                    if hasattr(self, "_set_item_outputs"):
                        w.item_outputs.connect(self._set_item_outputs)

                    grp_count = len(grp_items)

                    def _on_group_done(
                        success_count,
                        converted_files,
                        convert_errors,
                        email_error,
                        cancelled,
                        failed_items,
                        worker=w,
                        idx=g_idx,
                        count=grp_count,
                    ):
                        effective_cancelled = bool(cancelled or progress_dlg._cancelling)
                        skipped_box[0] += int(getattr(worker, "skipped_count", 0) or 0)
                        result_box["success_count"] += int(success_count or 0)
                        result_box["converted_files"].extend(converted_files or [])
                        result_box["convert_errors"].extend(convert_errors or [])
                        if email_error:
                            result_box["email_error"] = email_error
                        result_box["failed_items"].extend(failed_items or [])
                        if effective_cancelled:
                            result_box["cancelled"] = True
                        group_state["offset"] += count
                        next_idx = idx + 1
                        if not effective_cancelled and not getattr(self, "_closing", False) and next_idx < len(groups):
                            group_state["index"] = next_idx
                            _start_group(next_idx)
                        else:
                            _finalize_conversion_batch()

                    w.finished_all.connect(_on_group_done)
                    w.start()

                _start_group(0)

            progress_dlg.exec()
            for w in created_workers:
                stop_qthread_safely(w, timeout_ms=3000, label="_convert_worker")
            if current_sync_worker[0] is not None:
                stop_qthread_safely(current_sync_worker[0], timeout_ms=3000, label="_device_sync_worker")
        finally:
            self._convert_progress_dlg = None
            for w in created_workers:
                if getattr(self, "_convert_worker", None) is w:
                    self._convert_worker = None
                for sig in (
                    w.convert_progress,
                    w.email_progress,
                    w.finished_all,
                    w.item_status,
                    w.item_outputs,
                ):
                    try:
                        sig.disconnect()
                    except (TypeError, RuntimeError):
                        pass
                try:
                    if not w.isRunning():
                        w.deleteLater()
                except RuntimeError:
                    pass
            if current_sync_worker[0] is not None:
                sw = current_sync_worker[0]
                if getattr(self, "_device_sync_worker", None) is sw:
                    self._device_sync_worker = None
                for sig in (sw.sync_progress, sw.finished_sync):
                    try:
                        sig.disconnect()
                    except (TypeError, RuntimeError):
                        pass
                try:
                    if not sw.isRunning():
                        sw.deleteLater()
                except RuntimeError:
                    pass
            try:
                progress_dlg.deleteLater()
            except RuntimeError:
                pass
            if lib_temp_dir and os.path.isdir(lib_temp_dir):
                shutil.rmtree(lib_temp_dir, ignore_errors=True)
            for td in ovr_temp_dirs:
                if td and os.path.isdir(td):
                    shutil.rmtree(td, ignore_errors=True)
            if hasattr(self, "finish_bg_task"):
                if result_box.get("cancelled"):
                    bg_status = "cancelled"
                elif result_box.get("convert_errors") or (params["sync_enabled"] and sync_box and not sync_box.get("ok")):
                    bg_status = "error"
                else:
                    bg_status = "done"
                self.finish_bg_task(
                    bg_task_id,
                    status=bg_status,
                    detail=f"{result_box.get('success_count', 0)} / {len(items)}",
                )
            if hasattr(self, "_flush_table_filter_refresh"):
                self._flush_table_filter_refresh()

        if getattr(self, "_closing", False):
            return None

        if hasattr(self, "sync_lan_server_queue_snapshot") and hasattr(self, "is_lan_server_running") and self.is_lan_server_running():
            self.sync_lan_server_queue_snapshot()

        skipped_count = skipped_box[0]
        want_retry, output_dir = self._show_conversion_outcome(
            params, items, debug, show_summary_on_success, result_box, sync_box, skipped_count, exclude_dir=lib_temp_dir
        )
        failed_items = result_box.get("failed_items", [])
        if want_retry and failed_items:
            QTimer.singleShot(0, lambda fi=failed_items, d=debug: self._run_conversion(fi, debug=d))
        success_count = result_box.get("success_count", 0)
        cancelled = result_box.get("cancelled", False)
        return {
            "ok": (not cancelled) and (success_count > 0 or skipped_count > 0),
            "cancelled": cancelled,
            "success_count": success_count,
            "err_count": len(result_box.get("convert_errors", [])),
            "output_dir": output_dir,
            "converted_files": result_box.get("converted_files", []),
        }
