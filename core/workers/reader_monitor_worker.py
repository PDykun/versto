"""Событийный Qt-монитор подключения ридеров (MTP, USB-тома и reMarkable)."""

from __future__ import annotations

import inspect
import os
import sys
import threading
from collections.abc import Callable

from PyQt6.QtCore import QFileSystemWatcher, QObject, QTimer, pyqtSignal

from core.logger import get_logger
from core.mtp import MtpDeviceBusyError
from core.reader_monitor import (
    ReaderConnectionInfo,
    _MacOsUsbWatcher,
    detect_connected_readers_passive,
)

logger = get_logger("reader_monitor")


class ReaderDeviceMonitor(QObject):
    """Событийный монитор подключённых ридеров для MainWindow (0% CPU в простое)."""

    readers_changed = pyqtSignal(list)
    _scan_completed = pyqtSignal(object)
    _trigger_debounce = pyqtSignal()

    def __init__(
        self,
        parent: QObject | None = None,
        detector: Callable[[], list[ReaderConnectionInfo]] | None = None,
    ):
        super().__init__(parent)
        self._detector = detector or detect_connected_readers_passive
        self._current: list[ReaderConnectionInfo] = []
        self._scan_in_progress = False
        self._rescan_requested = False
        self._stopped = False
        self._scan_thread: threading.Thread | None = None
        self._scan_cancel_event = threading.Event()
        self._mac_usb_watcher: _MacOsUsbWatcher | None = None
        self._vol_watcher: QFileSystemWatcher | None = None
        self._win_poll_timer: QTimer | None = None

        self._debounce_timer = QTimer(self)
        self._debounce_timer.setSingleShot(True)
        self._debounce_timer.setInterval(350)
        self._debounce_timer.timeout.connect(self._start_background_scan)

        self._trigger_debounce.connect(self._schedule_debounced_scan)
        self._scan_completed.connect(self._on_scan_completed)

    @property
    def current_readers(self) -> list[ReaderConnectionInfo]:
        return list(self._current)

    def start(self, initial_scan: bool = True) -> None:
        self._stopped = False
        self._scan_cancel_event.clear()
        if sys.platform == "darwin":
            if os.path.isdir("/Volumes") and self._vol_watcher is None:
                self._vol_watcher = QFileSystemWatcher(["/Volumes"], self)
                self._vol_watcher.directoryChanged.connect(lambda _p: self._schedule_debounced_scan())
            if self._mac_usb_watcher is None:
                self._mac_usb_watcher = _MacOsUsbWatcher(self._on_external_usb_event)
                self._mac_usb_watcher.start()
        elif sys.platform == "win32":
            if self._win_poll_timer is None:
                self._win_poll_timer = QTimer(self)
                self._win_poll_timer.setInterval(5000)
                self._win_poll_timer.timeout.connect(self.refresh_now)
            if not self._win_poll_timer.isActive():
                self._win_poll_timer.start()
        if initial_scan:
            self.refresh_now()

    def stop(self) -> None:
        self._stopped = True
        self._scan_cancel_event.set()
        if self._debounce_timer.isActive():
            self._debounce_timer.stop()
        if self._win_poll_timer is not None and self._win_poll_timer.isActive():
            self._win_poll_timer.stop()
        if self._mac_usb_watcher is not None:
            self._mac_usb_watcher.stop()
            self._mac_usb_watcher = None
        if self._vol_watcher is not None:
            try:
                self._vol_watcher.deleteLater()
            except RuntimeError:
                pass
            self._vol_watcher = None
        scan_th = self._scan_thread
        if scan_th is not None and scan_th.is_alive() and scan_th is not threading.current_thread():
            scan_th.join(timeout=1.5)
        self._scan_thread = None
        self._scan_in_progress = False
        self._rescan_requested = False

    def _on_external_usb_event(self) -> None:
        if not self._stopped:
            logger.debug("Получено событие USB IOKit: запланировано пересканирование ридеров")
            self._trigger_debounce.emit()

    def _schedule_debounced_scan(self) -> None:
        if not self._stopped:
            self._debounce_timer.start()

    def refresh_now(self) -> None:
        if not self._stopped:
            self._start_background_scan()

    def _invoke_detector(self, cancel_ev: threading.Event):
        try:
            params = inspect.signature(self._detector).parameters
            if "cancel_event" in params or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
            ):
                return self._detector(cancel_event=cancel_ev)
        except (TypeError, ValueError):
            pass
        return self._detector()

    def _start_background_scan(self) -> None:
        if self._stopped:
            return
        if self._scan_in_progress:
            self._rescan_requested = True
            return
        self._scan_in_progress = True
        self._rescan_requested = False
        cancel_ev = self._scan_cancel_event
        cancel_ev.clear()

        def _worker():
            if self._stopped or cancel_ev.is_set():
                return
            try:
                found = list(self._invoke_detector(cancel_ev) or [])
            except MtpDeviceBusyError as e:
                logger.debug("Пассивное сканирование ридеров отложено: MTP занят (%s)", e)
                found = None
            except Exception as e:
                logger.debug("Ошибка фонового сканирования ридеров: %s", e)
                found = []
            if not self._stopped and not cancel_ev.is_set():
                try:
                    self._scan_completed.emit(found)
                except RuntimeError:
                    # Qt-объект ReaderDeviceMonitor уже уничтожен при выходе из приложения
                    pass

        th = threading.Thread(target=_worker, name="ReaderPassiveScan", daemon=True)
        self._scan_thread = th
        th.start()

    def _on_scan_completed(self, found: list | None) -> None:
        self._scan_in_progress = False
        if self._stopped:
            return
        if found is None:
            if self._rescan_requested:
                self._rescan_requested = False
                self._debounce_timer.start()
            return
        old_keys = [r.identity_key for r in self._current]
        new_keys = [r.identity_key for r in found]
        if old_keys != new_keys:
            self._current = list(found)
            logger.info(
                "Изменился список подключённых ридеров: %s",
                ", ".join(f"{r.name} [{r.kind}]" for r in self._current) if self._current else "нет",
            )
            self.readers_changed.emit(list(self._current))
        if self._rescan_requested:
            self._rescan_requested = False
            self._debounce_timer.start()
