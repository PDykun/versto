"""Тесты жизненного цикла QThread-воркеров и чистого отключения сигналов при таймауте."""

from __future__ import annotations

import threading
import unittest

from PyQt6.QtCore import QObject, QThread, pyqtSignal, qInstallMessageHandler
from PyQt6.QtWidgets import QApplication

from core import workers


class TestWorkersLifecycle(unittest.TestCase):
    def test_stop_qthread_safely_timeout_detaches_cleans_orphan_without_qt_warning(self):
        """При таймауте поток отсоединяется, _cleanup_orphan срабатывает, а QtWarning о destroyed не возникает."""
        app = QApplication.instance() or QApplication([])
        release_ev = threading.Event()
        received_signals: list[str] = []
        qt_messages: list[str] = []

        def _qt_msg_handler(_mode, _context, message):
            qt_messages.append(str(message))

        class _SlowWorker(QThread):
            finished_task = pyqtSignal(object, object)
            progress = pyqtSignal(int, int, str)
            custom_done = pyqtSignal(str)

            def __init__(self, parent=None):
                super().__init__(parent)
                self.cancelled = False

            def cancel(self):
                self.cancelled = True

            def run(self):
                release_ev.wait(timeout=3.0)
                self.progress.emit(1, 1, "done")
                self.finished_task.emit("ok", None)
                self.custom_done.emit("custom")

        parent_obj = QObject()
        worker = _SlowWorker(parent=parent_obj)
        worker.finished_task.connect(lambda *_args: received_signals.append("finished_task"))
        worker.progress.connect(lambda *_args: received_signals.append("progress"))
        worker.custom_done.connect(lambda *_args: received_signals.append("custom_done"))
        worker.finished.connect(lambda: received_signals.append("stale_finished"))

        prev_handler = qInstallMessageHandler(_qt_msg_handler)
        worker.start()
        try:
            stopped = workers.stop_qthread_safely(worker, timeout_ms=30, label="test_timeout_clean")
            self.assertFalse(stopped)
            self.assertTrue(worker.cancelled)
            self.assertIsNone(worker.parent())
            self.assertIn(worker, workers._ORPHANED_THREADS)
        finally:
            release_ev.set()
            worker.wait(2000)
            app.processEvents()
            qInstallMessageHandler(prev_handler)

        self.assertNotIn(worker, workers._ORPHANED_THREADS)
        self.assertEqual(received_signals, [])
        destroyed_warnings = [
            m for m in qt_messages if "destroyed" in m.lower() or "wildcard" in m.lower()
        ]
        self.assertEqual(destroyed_warnings, [], f"Неожиданные QtWarning: {destroyed_warnings}")


if __name__ == "__main__":
    unittest.main()
