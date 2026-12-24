"""Фоновые Qt-воркеры проверки и загрузки обновлений приложения."""

import threading

from PyQt6.QtCore import QThread, pyqtSignal

from core.app_identity import USER_AGENT_PRODUCT
from core.logger import get_logger
from core.updater import (
    DEFAULT_ALLOWED_UPDATE_HOSTS,
    DEFAULT_MANIFEST_URL,
    DEFAULT_RELEASES_URL,
    UpdateCancelledError,
    UpdateHashMismatchError,
    apply_downloaded_update,
    download_and_verify_update,
    fetch_update_info,
)

logger = get_logger("updater")


class UpdateCheckWorker(QThread):
    """Фоновый поток для проверки обновлений без блокировки GUI."""

    checked = pyqtSignal(dict, bool)

    def __init__(
        self,
        local_ver,
        local_build,
        manifest_url=DEFAULT_MANIFEST_URL,
        manual=False,
        lang="ru",
        fallback_url=DEFAULT_RELEASES_URL,
        parent=None,
    ):
        super().__init__(parent)
        self.local_ver = local_ver
        self.local_build = local_build
        self.manifest_url = manifest_url
        self.manual = manual
        self.lang = lang
        self.fallback_url = fallback_url

    def run(self):
        if self.isInterruptionRequested():
            return
        info = fetch_update_info(
            self.local_ver,
            self.local_build,
            self.manifest_url,
            lang=self.lang,
            fallback_url=self.fallback_url,
        )
        if not self.isInterruptionRequested():
            self.checked.emit(info, self.manual)


class UpdateDownloadWorker(QThread):
    """Фоновый поток скачивания, SHA-256 верификации и запуска обновления."""

    status_changed = pyqtSignal(str)
    progress_changed = pyqtSignal(int, int, str)
    finished_download = pyqtSignal(dict)

    def __init__(
        self,
        download_url,
        expected_sha256,
        filename="",
        kind="auto",
        app_version="",
        parent=None,
    ):
        super().__init__(parent)
        self.download_url = download_url
        self.expected_sha256 = expected_sha256
        self.filename = filename
        self.kind = kind
        self.app_version = app_version
        self._cancel_event = threading.Event()

    def cancel(self):
        self._cancel_event.set()
        self.requestInterruption()

    def run(self):
        try:
            path = download_and_verify_update(
                download_url=self.download_url,
                expected_sha256=self.expected_sha256,
                filename=self.filename,
                progress_callback=lambda dl, tot, name: self.progress_changed.emit(int(dl), int(tot), str(name)),
                status_callback=lambda st: self.status_changed.emit(str(st)),
                cancel_event=self._cancel_event,
                user_agent=f"{USER_AGENT_PRODUCT}/{self.app_version or 'update'}",
                allowed_hosts=DEFAULT_ALLOWED_UPDATE_HOSTS,
            )
            self.status_changed.emit("installing")
            apply_res = apply_downloaded_update(path, kind=self.kind)
            self.finished_download.emit({
                "ok": True,
                "cancelled": False,
                "error": "",
                **apply_res,
            })
        except UpdateCancelledError:
            self.finished_download.emit({
                "ok": False,
                "cancelled": True,
                "error": "cancelled",
            })
        except UpdateHashMismatchError as e:
            logger.error("Ошибка проверки SHA-256 обновления: %s", e)
            self.finished_download.emit({
                "ok": False,
                "cancelled": False,
                "hash_mismatch": True,
                "error": str(e),
            })
        except Exception as e:
            logger.exception("Ошибка загрузки/установки обновления: %s", e)
            self.finished_download.emit({
                "ok": False,
                "cancelled": False,
                "error": str(e),
            })


__all__ = ["UpdateCheckWorker", "UpdateDownloadWorker"]
