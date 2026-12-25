"""Единый оркестратор фоновых QThread-воркеров очереди конвертера с защитой reentrancy и _closing."""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from typing import Any

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QWidget

from core.i18n import tr
from core.logger import debug_event, get_logger
from core.workers import BackgroundTaskWorker, FileImportWorker, ProgressTaskWorker, QueueHydrationWorker
from ui.dialogs import ImportProgressDialog, show_themed_message

logger = get_logger("queue")


class QueueTaskRunner:
    """Координирует запуск и жизненный цикл фоновых задач очереди (bg, progress, latest-wins, import)."""

    def __init__(self, host: Any) -> None:
        self._host = host
        self._channel_req_ids: dict[str, int] = {}

    def _parent_widget(self) -> QWidget | None:
        return self._host if isinstance(self._host, QWidget) else None

    def is_closing(self) -> bool:
        return bool(getattr(self._host, "_closing", False))

    @staticmethod
    def _is_worker_running(worker: Any) -> bool:
        if worker is None:
            return False
        try:
            return bool(worker.isRunning())
        except RuntimeError:
            return False

    def is_bg_running(self) -> bool:
        return self._is_worker_running(getattr(self._host, "_bg_task_worker", None))

    def is_import_running(self) -> bool:
        return self._is_worker_running(getattr(self._host, "_import_worker", None))

    def _warn_busy(self) -> None:
        show_themed_message(
            self._parent_widget(),
            tr("common.warning"),
            tr("common.busy_workers_warning"),
            "warning",
        )

    def run_bg(
        self,
        work: Callable[[], Any],
        on_done: Callable[[Any, Exception | None], None],
    ) -> bool:
        """Запускает одиночную фоновую задачу очереди с защитой от повторного входа и закрытия окна."""
        if self.is_closing():
            return False
        if self.is_bg_running():
            self._warn_busy()
            return False

        parent_w = self._parent_widget()
        worker = BackgroundTaskWorker(work, parent=parent_w)
        self._host._bg_task_worker = worker
        t_started = time.perf_counter()
        debug_event(logger, "worker.queue_bg.start")

        def _handle_done(
            result: Any,
            error: Exception | None,
            w: BackgroundTaskWorker = worker,
            t0: float = t_started,
        ) -> None:
            if getattr(self._host, "_bg_task_worker", None) is w:
                self._host._bg_task_worker = None
            debug_event(
                logger,
                "worker.queue_bg.done",
                status="error" if error is not None else "ok",
                duration_ms=round((time.perf_counter() - t0) * 1000.0, 2),
            )
            if self.is_closing():
                return
            on_done(result, error)

        worker.finished_task.connect(_handle_done)
        worker.finished.connect(worker.deleteLater)
        worker.start()
        return True

    def run_progress(
        self,
        work: Callable[[Callable[..., None], Any], Any],
        on_done: Callable[[Any, bool, Exception | None], None],
        *,
        title: str,
        initial_status: str,
        icon: str = "gear",
    ) -> ProgressTaskWorker | None:
        """Запускает отменяемую фоновую задачу с отложенным модальным индикатором прогресса."""
        if self.is_closing():
            return None
        if self.is_bg_running():
            self._warn_busy()
            return None

        parent_w = self._parent_widget()
        worker = ProgressTaskWorker(work, parent=parent_w)
        self._host._bg_task_worker = worker
        prog_dlg: ImportProgressDialog | None = None
        dlg_timer: QTimer | None = None
        bg_task_id = "queue_progress_task"
        if hasattr(self._host, "begin_bg_task"):
            self._host.begin_bg_task(
                bg_task_id,
                title or tr("shell.bg_task_generic"),
                detail=initial_status,
                progress=-1.0,
                cancel_callback=worker.cancel,
            )
        if hasattr(self._host, "update_bg_task"):
            worker.progress.connect(
                lambda cur, tot, name="": self._host.update_bg_task(
                    bg_task_id,
                    detail=str(name or ""),
                    progress=(cur / tot) if tot and tot > 0 else -1.0,
                )
            )

        if parent_w is not None:
            prog_dlg = ImportProgressDialog(
                parent_w,
                title=title,
                initial_status=initial_status,
                cancelling_text=tr("converter.progress_stopping"),
                progress_key="converter.progress_item",
                icon=icon,
            )
            self._host._bg_progress_dlg = prog_dlg
            worker.progress.connect(prog_dlg.update_progress)
            prog_dlg.cancel_requested.connect(worker.cancel)
            dlg_timer = QTimer(parent_w)
            dlg_timer.setSingleShot(True)
            self._host._bg_progress_timer = dlg_timer

            def _show_dlg(w: ProgressTaskWorker = worker, d: ImportProgressDialog = prog_dlg) -> None:
                try:
                    if not self.is_closing() and w.isRunning() and not d.isVisible():
                        d.open()
                except RuntimeError:
                    pass

            dlg_timer.timeout.connect(_show_dlg)
            dlg_timer.start(180)

        def _handle_done(
            result: Any,
            cancelled: bool,
            error: Exception | None,
            w: ProgressTaskWorker = worker,
            d: ImportProgressDialog | None = prog_dlg,
            tm: QTimer | None = dlg_timer,
        ) -> None:
            if getattr(self._host, "_bg_task_worker", None) is w:
                self._host._bg_task_worker = None
            if tm is not None:
                if getattr(self._host, "_bg_progress_timer", None) is tm:
                    self._host._bg_progress_timer = None
                try:
                    if tm.isActive():
                        tm.stop()
                    try:
                        tm.timeout.disconnect()
                    except (TypeError, RuntimeError):
                        pass
                    tm.deleteLater()
                except RuntimeError:
                    pass
            if d is not None:
                if getattr(self._host, "_bg_progress_dlg", None) is d:
                    self._host._bg_progress_dlg = None
                try:
                    d.finish_and_close()
                    d.deleteLater()
                except RuntimeError:
                    pass
            if hasattr(self._host, "finish_bg_task"):
                st = "cancelled" if cancelled else ("error" if error is not None else "done")
                self._host.finish_bg_task(bg_task_id, status=st)
            if self.is_closing():
                return
            on_done(result, bool(cancelled), error)

        worker.finished_task.connect(_handle_done)
        worker.finished.connect(worker.deleteLater)
        worker.start()
        return worker

    def run_latest_bg(
        self,
        channel: str,
        work: Callable[[], Any],
        on_done: Callable[[Any, Exception | None], None],
    ) -> BackgroundTaskWorker | None:
        """Запускает неблокирующую задачу по схеме latest-wins: устаревшие результаты отбрасываются."""
        if self.is_closing():
            return None

        req_id = self._channel_req_ids.get(channel, 0) + 1
        self._channel_req_ids[channel] = req_id
        if channel == "inspect":
            self._host._inspect_req_id = req_id

        workers_set = getattr(self._host, "_inspect_workers", None)
        if workers_set is None:
            workers_set = set()
            self._host._inspect_workers = workers_set

        worker = BackgroundTaskWorker(work, parent=self._parent_widget())
        workers_set.add(worker)

        def _handle_done(
            result: Any,
            error: Exception | None,
            w: BackgroundTaskWorker = worker,
            rid: int = req_id,
            ch: str = channel,
        ) -> None:
            workers_set.discard(w)
            if self.is_closing() or rid != self._channel_req_ids.get(ch, 0):
                return
            on_done(result, error)

        worker.finished_task.connect(_handle_done)
        worker.finished.connect(worker.deleteLater)
        worker.start()
        return worker

    def enqueue_lazy_hydration(
        self,
        items: list[tuple[str, str, str | None]],
        on_item_hydrated: Callable[[str, Any, Any, Any], None],
        *,
        priority_item_id: str | None = None,
    ) -> QueueHydrationWorker | None:
        """Последовательно подгружает обложки и метаданные ленивых книг очереди без конкуренции за диск/SMB."""
        if self.is_closing() or not items:
            return None
        existing = getattr(self._host, "_hydration_worker", None)
        if (
            existing is not None
            and self._is_worker_running(existing)
            and existing.enqueue(items, priority_item_id=priority_item_id)
        ):
            return existing
        worker = QueueHydrationWorker(
            items,
            priority_item_id=priority_item_id,
            parent=self._parent_widget(),
        )
        self._host._hydration_worker = worker

        def _handle_hydrated(item_id: str, file_meta: Any, cov_bytes: Any, cov_mime: Any) -> None:
            if self.is_closing():
                return
            on_item_hydrated(item_id, file_meta, cov_bytes, cov_mime)

        def _handle_finished(w: QueueHydrationWorker = worker) -> None:
            if getattr(self._host, "_hydration_worker", None) is w:
                self._host._hydration_worker = None
            w.deleteLater()

        worker.item_hydrated.connect(_handle_hydrated)
        worker.finished.connect(_handle_finished)
        worker.start()
        return worker

    def run_import(
        self,
        filepaths: list[str],
        existing_keys: set[str],
        on_finished: Callable[[list[dict[str, Any]], bool, list[Any]], None],
        *,
        explicit_entries: list[dict[str, Any]] | None = None,
        library_metadata_policy: str | None = None,
        lazy_library_import: bool = False,
    ) -> bool:
        """Запускает FileImportWorker с отложенным диалогом прогресса и защитой reentrancy."""
        if self.is_closing() or self.is_import_running():
            return False

        parent_w = self._parent_widget()
        initial_status: str | None = None
        if explicit_entries:
            first_item = explicit_entries[0] if isinstance(explicit_entries[0], dict) else {}
            first_name = str(
                first_item.get("display_name") or os.path.basename(str(first_item.get("path") or ""))
            )
            initial_status = tr("converter.import_progress", cur=0, total=len(explicit_entries), name=first_name)
        dlg = ImportProgressDialog(parent_w, initial_status=initial_status)
        self._host._import_progress_dlg = dlg

        worker_kwargs: dict[str, Any] = {
            "parent": parent_w,
            "pdf_import_mode": str((getattr(self._host, "app_settings", None) or {}).get("pdf_import_mode", "auto")),
        }
        if explicit_entries is not None:
            worker_kwargs["explicit_entries"] = explicit_entries
        if library_metadata_policy is not None:
            worker_kwargs["library_metadata_policy"] = library_metadata_policy
        if lazy_library_import:
            worker_kwargs["lazy_library_import"] = True
        worker = FileImportWorker(list(filepaths), existing_keys, **worker_kwargs)
        self._host._import_worker = worker
        import_task_id = "queue_import"
        if hasattr(self._host, "begin_bg_task"):
            self._host.begin_bg_task(
                import_task_id,
                tr("shell.bg_task_import"),
                detail=initial_status or tr("converter.import_scanning"),
                progress=0.0 if explicit_entries else -1.0,
                cancel_callback=self.cancel_import,
            )
        if hasattr(self._host, "update_bg_task"):
            worker.progress.connect(
                lambda cur, tot, name="": self._host.update_bg_task(
                    import_task_id,
                    detail=str(name or ""),
                    progress=(cur / tot) if tot and tot > 0 else -1.0,
                )
            )

        def _on_import_done(added, cancelled, skipped):
            if hasattr(self._host, "finish_bg_task"):
                self._host.finish_bg_task(
                    import_task_id,
                    status="cancelled" if cancelled else "done",
                    detail=f"+{len(added)}",
                )
            on_finished(added, cancelled, skipped)

        worker.progress.connect(dlg.update_progress)
        dlg.cancel_requested.connect(self.cancel_import)
        worker.finished_import.connect(_on_import_done)
        worker.finished.connect(worker.deleteLater)

        timer = QTimer(parent_w)
        timer.setSingleShot(True)
        timer.timeout.connect(self.show_import_progress_dialog)
        self._host._import_dlg_timer = timer
        timer.start(180)

        worker.start()
        return True

    def cancel_import(self) -> None:
        """Безопасно запрашивает прерывание активного FileImportWorker."""
        worker = getattr(self._host, "_import_worker", None)
        if worker is not None:
            debug_event(logger, "worker.queue_import.cancel")
            try:
                worker.requestInterruption()
            except RuntimeError:
                pass

    def show_import_progress_dialog(self) -> None:
        """Открывает диалог прогресса импорта, если воркер ещё активен и окно не закрывается."""
        if self.is_closing():
            return
        dlg = getattr(self._host, "_import_progress_dlg", None)
        if self.is_import_running() and dlg is not None:
            try:
                if not dlg.isVisible():
                    dlg.open()
            except RuntimeError:
                pass
