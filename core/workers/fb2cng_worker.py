"""Фоновый Qt-воркер проверки и установки бинарного файла fb2cng."""

import threading

from PyQt6.QtCore import QThread, pyqtSignal

from core.fb2cng_manager import FBC_TARGET_VERSION, ensure_fbc_available


class FbcEnsureWorker(QThread):
    """Фоновый поток проверки и (при необходимости) загрузки fb2cng с GitHub."""

    status_changed = pyqtSignal(str)
    progress_changed = pyqtSignal(int, int, str)
    finished_check = pyqtSignal(dict)

    def __init__(
        self,
        user_data_dir,
        target_version=FBC_TARGET_VERSION,
        allow_download=True,
        custom_fbc_path="",
        force_download=False,
        parent=None,
    ):
        super().__init__(parent)
        self.user_data_dir = user_data_dir
        self.target_version = target_version
        self.allow_download = allow_download
        self.custom_fbc_path = str(custom_fbc_path or "").strip()
        self.force_download = bool(force_download)
        self._cancel_event = threading.Event()

    def cancel(self):
        self._cancel_event.set()
        self.requestInterruption()

    def run(self):
        res = ensure_fbc_available(
            user_data_dir=self.user_data_dir,
            target_version=self.target_version,
            allow_download=self.allow_download,
            check_github=True,
            custom_fbc_path=self.custom_fbc_path or None,
            force_download=self.force_download,
            progress_callback=lambda dl, tot, name: self.progress_changed.emit(int(dl), int(tot), str(name)),
            status_callback=lambda st: self.status_changed.emit(str(st)),
            cancel_event=self._cancel_event,
        )
        self.finished_check.emit(res)


__all__ = ["FbcEnsureWorker"]
