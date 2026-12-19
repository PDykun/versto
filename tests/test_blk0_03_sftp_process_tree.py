"""Регрессионные тесты BLK0-03 (STAB-004): завершение дерева процессов sftp + ssh."""

from __future__ import annotations

import io
import os
import subprocess
import tempfile
import threading
import unittest
from unittest import mock

from core.fb2_processor import ConversionCancelledError
from core.network_delivery import sync_books_to_sftp


class TestBlk003SftpProcessTree(unittest.TestCase):
    def test_sftp_popen_uses_process_group_and_terminate_process_tree_on_cancel(self):
        with tempfile.TemporaryDirectory() as tmp:
            book = os.path.join(tmp, "sample.epub")
            with open(book, "wb") as f:
                f.write(b"epubdata")

            cancel_ev = threading.Event()
            captured_kwargs: dict = {}

            class _FakeProc:
                def __init__(self):
                    self.returncode = None
                    self.stdin = io.StringIO()
                    self.stdout = io.StringIO("")
                    self.stderr = io.StringIO("")

                def poll(self):
                    cancel_ev.set()
                    return self.returncode

            fake_proc = _FakeProc()

            def _fake_popen(_cmd, **kwargs):
                captured_kwargs.update(kwargs)
                return fake_proc

            terminated_procs = []

            def _fake_terminate(proc, **kwargs):
                terminated_procs.append(proc)
                proc.returncode = -15

            with (
                mock.patch("core.network_delivery.safe_which", return_value="/usr/bin/sftp"),
                mock.patch("core.network_delivery.subprocess.Popen", side_effect=_fake_popen),
                mock.patch("core.network_delivery.terminate_process_tree", side_effect=_fake_terminate),
            ):
                with self.assertRaises(ConversionCancelledError):
                    sync_books_to_sftp(tmp, "nas.local", username="reader", cancel_event=cancel_ev, timeout=10)

            if os.name == "nt":
                expected_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
                    subprocess, "CREATE_NEW_PROCESS_GROUP", 0
                )
                self.assertEqual(captured_kwargs.get("creationflags"), expected_flags)
            else:
                self.assertTrue(captured_kwargs.get("start_new_session"))
            self.assertIn(fake_proc, terminated_procs)


if __name__ == "__main__":
    unittest.main()
