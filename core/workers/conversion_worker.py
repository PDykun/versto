"""Фоновый воркер пакетной конвертации книг через fb2cng и отправки по SMTP."""

from __future__ import annotations

import copy
import os
import sys
import threading
import time
from collections.abc import Sequence
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from typing import Any

from PyQt6.QtCore import QThread, pyqtSignal

from core.comic_converter import convert_comic_file as _default_convert_comic_file
from core.comic_importer import is_comic_book_data
from core.email_sender import EmailCancelledError
from core.email_sender import send_converted_files_via_email as _default_send_email_attachments
from core.fb2.converter import prepare_batch_resources
from core.fb2_processor import (
    ConversionCancelledError,
    should_skip_existing_conversion,
    simulate_fbc_target,
)
from core.fb2_processor import convert_book_file as _default_convert_book_file
from core.i18n import tr
from core.logger import get_logger, trace_action
from core.models import QueueBookItem

logger = get_logger("workers")


def _resolve_convert_book_file():
    facade = sys.modules.get("core.workers")
    if facade is not None and hasattr(facade, "convert_book_file"):
        return facade.convert_book_file
    return _default_convert_book_file


def _resolve_convert_comic_file():
    facade = sys.modules.get("core.workers")
    if facade is not None and hasattr(facade, "convert_comic_file"):
        return facade.convert_comic_file
    return _default_convert_comic_file


def _resolve_send_email_attachments():
    facade = sys.modules.get("core.workers")
    if facade is not None and hasattr(facade, "send_email_attachments"):
        return facade.send_email_attachments
    return _default_send_email_attachments


class ConversionWorker(QThread):
    """Фоновый поток пакетной конвертации книг через fb2cng и опциональной отправки по SMTP."""

    convert_progress = pyqtSignal(int, str)
    email_progress = pyqtSignal(int, str)
    item_status = pyqtSignal(str, str, str)
    item_outputs = pyqtSignal(str, list)
    finished_all = pyqtSignal(int, list, list, str, bool, list)

    def __init__(
        self,
        items: Sequence[QueueBookItem],
        selected_format: str,
        save_mode: str,
        custom_dir: str,
        title_style_params: dict[str, Any],
        compression: Any,
        email_enabled: bool,
        app_settings: dict[str, Any] | None,
        debug: bool = False,
        no_cover: bool = False,
        skip_existing: bool = False,
        fbc_cmd: str = "",
        fbc_config: str = "",
        base_dir: str = "",
        app_name: str = "Versto",
        app_version: str = "",
        library_temp_dir: str = "",
        temp_for_all: bool = False,
        parent: Any = None,
    ) -> None:
        super().__init__(parent)
        self.items = items
        self.selected_format = selected_format
        self.save_mode = save_mode
        self.custom_dir = custom_dir
        self.title_style_params = copy.deepcopy(title_style_params)
        self.compression = compression
        self.email_enabled = email_enabled
        self.app_settings = copy.deepcopy(app_settings or {})
        self.debug = bool(debug)
        self.no_cover = bool(no_cover)
        self.skip_existing = bool(skip_existing)
        self.skipped_count = 0
        self.fbc_cmd = fbc_cmd
        self.fbc_config = fbc_config
        self.base_dir = base_dir
        self.app_name = app_name
        self.app_version = app_version
        self.library_temp_dir = str(library_temp_dir or "")
        self.temp_for_all = bool(temp_for_all)
        self._cancel_event = threading.Event()

    def cancel(self):
        """Немедленно сигнализирует отмену всем активным процессам fbc и очереди задач."""
        self._cancel_event.set()
        self.requestInterruption()

    def _resolve_worker_count(self, total):
        raw = str(self.app_settings.get("convert_workers", "auto")).strip().lower()
        if raw.isdigit():
            workers = max(1, min(8, int(raw)))
        else:
            workers = min(4, max(1, os.cpu_count() or 2))
        return max(1, min(workers, total))

    def _convert_single_item(self, idx: int, data: QueueBookItem, batch_resources: Any = None):
        source_label = data.get("display_name") or os.path.basename(data.get("path") or "")
        with trace_action(
            logger,
            "convert.item",
            idx=idx,
            file=source_label,
            format=self.selected_format,
            path=data.get("path"),
            archive_entry=data.get("archive_entry"),
        ) as tr:
            res = self._convert_single_item_impl(idx, data, batch_resources=batch_resources)
            if tr.enabled:
                _r_idx, _iid, _lbl, out_files, err, was_cancel, _emailed = res
                out_bytes = 0
                for of in (out_files or ()):
                    try:
                        out_bytes += os.path.getsize(of)
                    except OSError:
                        pass
                tr.set(
                    status="cancel" if was_cancel else ("error" if err else "ok"),
                    outputs=len(out_files or ()),
                    out_bytes=out_bytes,
                    error=str(err) if err else None,
                )
            return res

    def _convert_single_item_impl(self, idx: int, data: QueueBookItem, batch_resources: Any = None):
        item_id = data.get("item_id", "")
        original_path = data["path"]
        source_label = data.get("display_name") or os.path.basename(original_path)
        if self._cancel_event.is_set():
            return idx, "", source_label, [], None, True, False
        display_name = simulate_fbc_target(
            data["meta"],
            self.selected_format,
            self.app_settings.get("filename_mode", "default"),
            self.app_settings.get("filename_tokens"),
            source_name=source_label,
            archive_entry=data.get("archive_entry"),
        )
        from core.config import is_library_book_item, resolve_book_output_dir

        is_lib_book = is_library_book_item(data, self.app_settings)
        dest_dir = resolve_book_output_dir(
            data,
            self.save_mode,
            self.custom_dir,
            self.app_settings,
            library_temp_dir=self.library_temp_dir,
            temp_for_all=self.temp_for_all,
        )
        use_temp_dir = bool(self.library_temp_dir and (self.temp_for_all or is_lib_book))
        fn_translit = str(self.app_settings.get("file_name_transliterate", "false")).strip().lower() == "true"

        dir_cache = getattr(self, "_dir_entries_cache", None)
        dir_lock = getattr(self, "_dir_cache_lock", None)
        if (
            self.skip_existing
            and not self.debug
            and not use_temp_dir
            and should_skip_existing_conversion(
                data,
                dest_dir,
                display_name,
                transliterate=fn_translit,
                dir_entries_cache=dir_cache,
                cache_lock=dir_lock,
            )
        ):
            logger.info("Конвертация ПРОПУЩЕНА (актуальный файл уже существует): %s", source_label)
            if self._cancel_event.is_set():
                return idx, display_name, source_label, [], None, True, False
            if item_id:
                self.item_status.emit(item_id, "skipped", "")
            return idx, display_name, source_label, [], None, False, True

        if self._cancel_event.is_set():
            return idx, display_name, source_label, [], None, True, False
        if item_id:
            self.item_status.emit(item_id, "running", "")

        t0 = time.monotonic()
        try:
            try:
                jpeg_q = int(self.app_settings.get("jpeg_quality_level", "95"))
            except (TypeError, ValueError):
                jpeg_q = 95
            if is_comic_book_data(data):
                comic_fn = _resolve_convert_comic_file()
                created = comic_fn(
                    data,
                    dest_dir,
                    self.selected_format,
                    app_settings=self.app_settings,
                    cancel_event=self._cancel_event,
                    no_cover=self.no_cover,
                    claimed_outputs=self._claimed_outputs,
                    image_color_profile=self.app_settings.get("image_color_profile", "none"),
                    jpeg_quality=jpeg_q,
                    image_color_profile_custom=self.app_settings.get("image_color_profile_custom"),
                )
            else:
                convert_fn = _resolve_convert_book_file()
                convert_kwargs = {
                    "compression": self.compression,
                    "cancel_event": self._cancel_event,
                    "debug": self.debug,
                    "no_cover": self.no_cover,
                    "claimed_outputs": self._claimed_outputs,
                    "image_color_profile": self.app_settings.get("image_color_profile", "none"),
                    "jpeg_quality": jpeg_q,
                    "image_color_profile_custom": self.app_settings.get("image_color_profile_custom"),
                }
                batch_res = batch_resources if batch_resources is not None else getattr(self, "_batch_resources", None)
                if batch_res is not None:
                    try:
                        created = convert_fn(
                            self.fbc_cmd,
                            self.fbc_config,
                            self.base_dir,
                            data,
                            dest_dir,
                            self.selected_format,
                            self.title_style_params,
                            batch_resources=batch_res,
                            **convert_kwargs,
                        )
                    except TypeError:
                        created = convert_fn(
                            self.fbc_cmd,
                            self.fbc_config,
                            self.base_dir,
                            data,
                            dest_dir,
                            self.selected_format,
                            self.title_style_params,
                            **convert_kwargs,
                        )
                else:
                    created = convert_fn(
                        self.fbc_cmd,
                        self.fbc_config,
                        self.base_dir,
                        data,
                        dest_dir,
                        self.selected_format,
                        self.title_style_params,
                        **convert_kwargs,
                    )
            if created and dir_cache is not None:
                if dir_lock is not None:
                    with dir_lock:
                        for out_fp in created:
                            norm_dir = os.path.normcase(os.path.abspath(os.path.dirname(out_fp)))
                            cached = dir_cache.get(norm_dir)
                            if cached is not None:
                                exact_map, entries_list = cached
                                fname = os.path.basename(out_fp)
                                if fname not in exact_map:
                                    entries_list.append((fname, out_fp))
                                exact_map[fname] = out_fp
                else:
                    for out_fp in created:
                        norm_dir = os.path.normcase(os.path.abspath(os.path.dirname(out_fp)))
                        cached = dir_cache.get(norm_dir)
                        if cached is not None:
                            exact_map, entries_list = cached
                            fname = os.path.basename(out_fp)
                            if fname not in exact_map:
                                entries_list.append((fname, out_fp))
                            exact_map[fname] = out_fp
            elapsed = time.monotonic() - t0
            logger.info(
                "Конвертация ОК [%.2fs]: %s -> %s",
                elapsed,
                source_label,
                ", ".join(os.path.basename(p) for p in created),
            )
            if self._cancel_event.is_set():
                return idx, display_name, source_label, [], None, True, False
            if item_id:
                if created and not use_temp_dir:
                    self.item_outputs.emit(item_id, list(created))
                self.item_status.emit(item_id, "ok", "")
            return idx, display_name, source_label, created, None, False, False
        except ConversionCancelledError:
            elapsed = time.monotonic() - t0
            logger.info("Конвертация ОТМЕНЕНА [%.2fs]: %s", elapsed, source_label)
            if item_id and not self._cancel_event.is_set():
                self.item_status.emit(item_id, "cancelled", "")
            return idx, display_name, source_label, [], None, True, False
        except Exception as e:
            elapsed = time.monotonic() - t0
            logger.exception("Конвертация ОШИБКА [%.2fs]: %s: %s", elapsed, source_label, e)
            if item_id and not self._cancel_event.is_set():
                self.item_status.emit(item_id, "error", str(e))
            return idx, display_name, source_label, [], str(e), False, False

    def run(self):
        total = len(self.items)
        if total == 0:
            self.finished_all.emit(0, [], [], "", False, [])
            return

        workers = self._resolve_worker_count(total)
        batch_t0 = time.monotonic()
        logger.info(
            "Старт пакетной конвертации: книг=%d, формат=%s, потоков=%d, email=%s, debug=%s",
            total,
            self.selected_format,
            workers,
            self.email_enabled,
            self.debug,
        )

        self._claimed_outputs = set()
        self._dir_entries_cache = {}
        self._dir_cache_lock = threading.Lock()
        results_by_idx = {}
        errors_by_idx = {}
        completed = 0
        cancelled = False
        email_error = ""

        first_item = self.items[0]
        first_display = simulate_fbc_target(
            first_item["meta"],
            self.selected_format,
            self.app_settings.get("filename_mode", "default"),
            self.app_settings.get("filename_tokens"),
            source_name=first_item.get("display_name") or first_item.get("path"),
            archive_entry=first_item.get("archive_entry"),
        )
        self.convert_progress.emit(
            0,
            tr("converter.progress_convert_file", cur=1, total=total, name=first_display),
        )

        has_fbc_items = any(not is_comic_book_data(it) for it in self.items)
        self._batch_resources = (
            prepare_batch_resources(self.base_dir, self.fbc_config) if has_fbc_items else None
        )
        executor = ThreadPoolExecutor(max_workers=workers)
        pending = set()
        try:
            next_idx = 0

            while next_idx < total and len(pending) < workers:
                if self.isInterruptionRequested() or self._cancel_event.is_set():
                    cancelled = True
                    break
                pending.add(
                    executor.submit(self._convert_single_item, next_idx, self.items[next_idx], self._batch_resources)
                )
                next_idx += 1

            while pending:
                done, pending = wait(pending, timeout=0.15, return_when=FIRST_COMPLETED)
                for fut in done:
                    idx, display_name, source_label, created, err_msg, was_cancelled, was_skipped = fut.result()
                    if was_cancelled:
                        cancelled = True
                        continue
                    completed += 1
                    if was_skipped:
                        self.skipped_count += 1
                    elif err_msg:
                        errors_by_idx[idx] = (source_label, err_msg)
                    else:
                        results_by_idx[idx] = created
                    self.convert_progress.emit(
                        completed,
                        tr("converter.progress_convert_file", cur=completed, total=total, name=display_name),
                    )

                if self.isInterruptionRequested() or self._cancel_event.is_set():
                    cancelled = True
                    for fut in list(pending):
                        fut.cancel()
                    break

                while next_idx < total and len(pending) < workers:
                    if self.isInterruptionRequested() or self._cancel_event.is_set():
                        cancelled = True
                        break
                    pending.add(
                        executor.submit(
                            self._convert_single_item, next_idx, self.items[next_idx], self._batch_resources
                        )
                    )
                    next_idx += 1
        finally:
            batch_res = self._batch_resources
            self._batch_resources = None
            is_cancelled = cancelled or self.isInterruptionRequested() or self._cancel_event.is_set()
            if is_cancelled:
                executor.shutdown(wait=False, cancel_futures=True)
                still_running = [fut for fut in pending if not fut.done()]
                if batch_res is not None:
                    if not still_running:
                        batch_res.cleanup()
                    else:
                        cleanup_lock = threading.Lock()
                        remaining = [len(still_running)]
                        cleaned = [False]

                        def _deferred_cleanup(_fut, _res=batch_res):
                            should_clean = False
                            with cleanup_lock:
                                remaining[0] -= 1
                                if remaining[0] <= 0 and not cleaned[0]:
                                    cleaned[0] = True
                                    should_clean = True
                            if should_clean:
                                _res.cleanup()

                        for fut in still_running:
                            fut.add_done_callback(_deferred_cleanup)
            else:
                executor.shutdown(wait=True)
                if batch_res is not None:
                    batch_res.cleanup()

        converted_files = []
        for idx in sorted(results_by_idx.keys()):
            converted_files.extend(results_by_idx[idx])
        success_count = len(results_by_idx)
        convert_errors = [errors_by_idx[idx] for idx in sorted(errors_by_idx.keys())]
        failed_items = [self.items[idx] for idx in sorted(errors_by_idx.keys())]

        logger.info(
            "Завершение конвертации за %.2fs: успешно=%d, ошибок=%d, отменено=%s",
            time.monotonic() - batch_t0,
            success_count,
            len(convert_errors),
            cancelled,
        )

        if not cancelled:
            self.convert_progress.emit(
                total,
                tr("converter.progress_convert_done", total=total),
            )

        if not cancelled and self.email_enabled and converted_files:
            try:
                logger.info(
                    "Отправка %d файлов на %s",
                    len(converted_files),
                    self.app_settings.get("email_to", ""),
                )
                send_fn = _resolve_send_email_attachments()
                send_fn(
                    self.app_settings,
                    converted_files,
                    self.app_name,
                    self.app_version,
                    progress_callback=lambda pct, txt: self.email_progress.emit(pct, txt),
                    cancel_event=self._cancel_event,
                )
                logger.info("Отправка по SMTP завершена успешно")
            except EmailCancelledError:
                logger.info("Отправка по SMTP отменена пользователем")
                cancelled = True
            except Exception as e:
                logger.exception("Ошибка отправки по SMTP: %s", e)
                email_error = str(e)

        self.finished_all.emit(
            success_count,
            converted_files,
            convert_errors,
            email_error,
            cancelled,
            failed_items,
        )
