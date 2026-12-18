"""Регрессионные тесты BLK1-07: очистка одноразовых QTimer и лимит журнала LanServerDialog."""

import unittest

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication, QWidget

from ui.controllers.queue_task_runner import QueueTaskRunner
from ui.dialogs.lan_server_dialog import LanServerDialog


class _DummyHost(QWidget):
    def __init__(self):
        super().__init__()
        self._closing = False
        self._bg_task_worker = None
        self._bg_progress_dlg = None
        self._bg_progress_timer = None


class TestBlk107TimersAndLogCap(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_run_progress_does_not_leak_qtimers(self):
        host = _DummyHost()
        runner = QueueTaskRunner(host)
        initial_timers = len(host.findChildren(QTimer))

        for idx in range(5):
            done = []
            worker = runner.run_progress(
                lambda _prog, _cancel, n=idx: n,
                lambda res, cancelled, err, out=done: out.append((res, cancelled, err)),
                title="Test",
                initial_status="Running",
            )
            self.assertIsNotNone(worker)
            worker.wait(5000)
            for _ in range(10):
                self.app.processEvents()
                if done:
                    break
            self.assertEqual(len(done), 1)
            self.assertEqual(done[0], (idx, False, None))
            self.assertIsNone(host._bg_progress_timer)

        for _ in range(5):
            self.app.processEvents()
        self.assertEqual(len(host.findChildren(QTimer)), initial_timers)
        host.deleteLater()
        self.app.processEvents()

    def test_lan_server_dialog_log_view_maximum_block_count(self):
        dlg = LanServerDialog(
            None,
            ips=["127.0.0.1"],
            port=8080,
            url_builder=lambda ip: f"http://{ip}:8080/",
        )
        try:
            self.assertEqual(dlg.log_view.maximumBlockCount(), 1500)
            for i in range(2000):
                dlg._append_transfer_event(
                    {
                        "timestamp": "12:00:00",
                        "client_label": "Reader",
                        "filename": f"book_{i}.epub",
                        "size_bytes": 1024,
                    }
                )
            self.assertLessEqual(dlg.log_view.blockCount(), 1500)
        finally:
            dlg.close()
            dlg.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
