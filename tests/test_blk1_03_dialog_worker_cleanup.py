"""Регрессионные тесты BLK1-03: отложенная очистка ресурсов при живых QThread и timeout_ms."""

from __future__ import annotations

import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtWidgets import QApplication

_APP = QApplication.instance() or QApplication([])


class _FakeRunningWorker(QObject):
    finished = pyqtSignal()

    def __init__(self, running: bool = True) -> None:
        super().__init__()
        self._running = running
        self.deleted = False

    def isRunning(self) -> bool:
        return self._running

    def setParent(self, parent) -> None:
        super().setParent(parent)

    def deleteLater(self) -> None:
        self.deleted = True
        super().deleteLater()

    def finish_now(self) -> None:
        self._running = False
        self.finished.emit()


class TestBlk103DialogWorkerCleanup(unittest.TestCase):
    def test_comic_preview_defers_session_close_until_worker_finishes(self) -> None:
        from ui.dialogs.comic_preview_dialog import ComicPreviewDialog

        dlg = ComicPreviewDialog.__new__(ComicPreviewDialog)
        dlg._closing = False
        dlg._debounce_timer = MagicMock()
        dlg._debounce_timer.isActive.return_value = False
        session = MagicMock()
        dlg._session = session
        worker = _FakeRunningWorker(running=True)
        dlg._workers = {worker}

        with patch("core.workers.stop_qthread_safely", return_value=False) as mock_stop:
            dlg._cleanup_resources()

        mock_stop.assert_called_once()
        self.assertGreaterEqual(mock_stop.call_args.kwargs.get("timeout_ms", 0), 1000)
        self.assertIsNone(dlg._session)
        session.close.assert_not_called()

        # Повторный вызов (done -> closeEvent) безопасен
        dlg._cleanup_resources()
        session.close.assert_not_called()

        # Завершение воркера закрывает сессию ровно один раз
        worker.finish_now()
        session.close.assert_called_once()

    def test_comic_preview_closes_session_immediately_when_stopped(self) -> None:
        from ui.dialogs.comic_preview_dialog import ComicPreviewDialog

        dlg = ComicPreviewDialog.__new__(ComicPreviewDialog)
        dlg._closing = False
        dlg._debounce_timer = MagicMock()
        dlg._debounce_timer.isActive.return_value = False
        session = MagicMock()
        dlg._session = session
        worker = _FakeRunningWorker(running=False)
        dlg._workers = {worker}

        with patch("core.workers.stop_qthread_safely", return_value=True):
            dlg._cleanup_resources()

        self.assertIsNone(dlg._session)
        session.close.assert_called_once()

    def test_voice_profiles_defers_tmp_dir_cleanup_until_worker_finishes(self) -> None:
        from ui.dialogs.voice_profiles_dialog import VoiceProfilesDialog

        dlg = VoiceProfilesDialog.__new__(VoiceProfilesDialog)
        dlg._closing = False
        dlg._preview_cancel = threading.Event()
        dlg._play_proc = None
        worker = _FakeRunningWorker(running=True)
        dlg._preview_worker = worker
        tmp_dir = tempfile.TemporaryDirectory(prefix="blk1_03_test_")
        tmp_path = Path(tmp_dir.name)
        dlg._preview_tmp_dir = tmp_dir

        with patch("ui.dialogs.voice_profiles_dialog.stop_qthread_safely", return_value=False) as mock_stop:
            dlg._stop_worker()

        mock_stop.assert_called_once()
        self.assertGreaterEqual(mock_stop.call_args.kwargs.get("timeout_ms", 0), 1000)
        self.assertIsNone(dlg._preview_tmp_dir)
        self.assertTrue(tmp_path.exists(), "tmp_dir must remain alive while worker is still running")

        # Повторный вызов (done -> closeEvent) безопасен
        dlg._stop_worker()
        self.assertTrue(tmp_path.exists())

        worker.finish_now()
        self.assertFalse(tmp_path.exists(), "tmp_dir must be cleaned up after worker finishes")

    def test_voice_profiles_cleans_tmp_dir_immediately_when_stopped(self) -> None:
        from ui.dialogs.voice_profiles_dialog import VoiceProfilesDialog

        dlg = VoiceProfilesDialog.__new__(VoiceProfilesDialog)
        dlg._closing = False
        dlg._preview_cancel = threading.Event()
        dlg._play_proc = None
        worker = _FakeRunningWorker(running=False)
        dlg._preview_worker = worker
        tmp_dir = tempfile.TemporaryDirectory(prefix="blk1_03_test_")
        tmp_path = Path(tmp_dir.name)
        dlg._preview_tmp_dir = tmp_dir

        with patch("ui.dialogs.voice_profiles_dialog.stop_qthread_safely", return_value=True):
            dlg._stop_worker()

        self.assertIsNone(dlg._preview_tmp_dir)
        self.assertFalse(tmp_path.exists())

    def test_all_five_dialogs_use_increased_stop_timeout(self) -> None:
        import re

        root = Path(__file__).resolve().parent.parent / "ui" / "dialogs"
        for filename in (
            "comic_preview_dialog.py",
            "voice_profiles_dialog.py",
            "xray_dialog.py",
            "ollama_pull_dialog.py",
            "tts_script_dialog.py",
        ):
            src = (root / filename).read_text(encoding="utf-8")
            self.assertNotIn("timeout_ms=250", src, f"{filename} still has timeout_ms=250")
            has_timeout_1000 = ("timeout_ms=1000" in src) or bool(
                re.search(r'stop_qthread_safely\([^)]*timeout_ms\s*=\s*timeout_ms', src)
                and re.search(r',\s*1000\s*\)', src)
            )
            self.assertTrue(has_timeout_1000, f"{filename} missing 1000ms stop_qthread_safely timeout")


if __name__ == "__main__":
    unittest.main()
