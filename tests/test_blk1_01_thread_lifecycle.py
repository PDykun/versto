"""Регрессионные тесты жизненного цикла потоков и отмены BLK1-01 (STAB-003, STAB-004)."""

from __future__ import annotations

import asyncio
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from PyQt6.QtCore import Qt

from core.ai.http import AiCancelledError
from core.ai.tts_engines import synthesize_text_chunk
from core.email_sender import EmailCancelledError, send_test_email
from core.workers import (
    _ORPHANED_THREADS,
    ConversionWorker,
    TestEmailWorker,
    wait_orphaned_threads,
)


class TestBlk101ThreadLifecycle(unittest.TestCase):
    def test_edge_tts_python_fallback_cancels_promptly_and_cleans_temp(self):
        class _SlowCommunicate:
            def __init__(self, text, voice="", rate=""):
                self.text = text

            async def save(self, path):
                Path(path).write_bytes(b"partial")
                await asyncio.sleep(10.0)

        fake_edge = types.ModuleType("edge_tts")
        fake_edge.Communicate = _SlowCommunicate

        cancel_ev = threading.Event()
        timer = threading.Timer(0.1, cancel_ev.set)
        timer.start()
        try:
            with tempfile.TemporaryDirectory() as td, patch(
                "core.ai.tts_engines._find_binary", return_value=""
            ), patch.dict(sys.modules, {"edge_tts": fake_edge}):
                t0 = time.monotonic()
                with self.assertRaises(AiCancelledError):
                    synthesize_text_chunk(
                        "Привет мир",
                        Path(td),
                        "chunk_001",
                        engine="edge_tts",
                        cancel_event=cancel_ev,
                    )
                elapsed = time.monotonic() - t0
                self.assertLess(elapsed, 1.0)
                self.assertEqual(list(Path(td).iterdir()), [])
        finally:
            timer.cancel()

    def test_edge_tts_python_fallback_atomic_replace_on_success(self):
        class _FastCommunicate:
            def __init__(self, text, voice="", rate=""):
                pass

            async def save(self, path):
                Path(path).write_bytes(b"ID3mp3data")

        fake_edge = types.ModuleType("edge_tts")
        fake_edge.Communicate = _FastCommunicate

        with tempfile.TemporaryDirectory() as td, patch(
            "core.ai.tts_engines._find_binary", return_value=""
        ), patch.dict(sys.modules, {"edge_tts": fake_edge}):
            out = synthesize_text_chunk(
                "Привет мир",
                Path(td),
                "chunk_ok",
                engine="edge_tts",
                cancel_event=threading.Event(),
            )
            self.assertTrue(out.is_file())
            self.assertEqual(out.read_bytes(), b"ID3mp3data")
            self.assertFalse((Path(td) / ".chunk_ok.tmp.mp3").exists())

    def test_conversion_worker_cancel_does_not_block_on_hung_future(self):
        started = threading.Event()
        release = threading.Event()

        def _hung_convert(*args, **kwargs):
            started.set()
            release.wait(timeout=5.0)
            return []

        items = [
            {"item_id": "1", "path": "/tmp/book1.fb2", "meta": {"title": "Book 1"}},
            {"item_id": "2", "path": "/tmp/book2.fb2", "meta": {"title": "Book 2"}},
        ]
        worker = ConversionWorker(
            items=items,
            selected_format="epub",
            save_mode="source",
            custom_dir="",
            title_style_params={},
            compression="normal",
            email_enabled=False,
            app_settings={"convert_workers": "1"},
        )
        finished_payload = []
        worker.finished_all.connect(
            lambda *args: finished_payload.append(args),
            Qt.ConnectionType.DirectConnection,
        )

        with patch("core.workers.conversion_worker._resolve_convert_book_file", return_value=_hung_convert):
            t = threading.Thread(target=worker.run, daemon=True)
            t.start()
            self.assertTrue(started.wait(timeout=2.0))
            t0 = time.monotonic()
            worker.cancel()
            t.join(timeout=1.5)
            elapsed = time.monotonic() - t0
            release.set()

        self.assertFalse(t.is_alive(), "ConversionWorker.run() blocked on hung future after cancel")
        self.assertLess(elapsed, 1.5)
        self.assertTrue(finished_payload)
        self.assertTrue(finished_payload[0][4])  # cancelled == True

    def test_email_worker_cancel_and_send_test_email_cancel_event(self):
        worker = TestEmailWorker({"smtp_host": "smtp.example.com"})
        self.assertFalse(worker._cancel_event.is_set())
        worker.cancel()
        self.assertTrue(worker._cancel_event.is_set())

        ev = threading.Event()
        ev.set()
        with self.assertRaises(EmailCancelledError):
            send_test_email(
                {
                    "smtp_host": "smtp.example.com",
                    "smtp_port": "465",
                    "smtp_security": "ssl",
                    "smtp_user": "user@example.com",
                    "email_to": "reader@example.com",
                },
                "Versto",
                "3.0",
                cancel_event=ev,
            )

    def test_wait_orphaned_threads_waits_and_clears_finished(self):
        fake_done = MagicMock()
        fake_done.isRunning.return_value = True
        fake_done.wait.return_value = True

        fake_stuck = MagicMock()
        fake_stuck.isRunning.return_value = True
        fake_stuck.wait.return_value = False

        _ORPHANED_THREADS.add(fake_done)
        _ORPHANED_THREADS.add(fake_stuck)
        try:
            res = wait_orphaned_threads(timeout_ms=100)
            self.assertFalse(res)
            self.assertNotIn(fake_done, _ORPHANED_THREADS)
            self.assertIn(fake_stuck, _ORPHANED_THREADS)
            fake_done.wait.assert_called_once()
            fake_stuck.wait.assert_called_once()
        finally:
            _ORPHANED_THREADS.discard(fake_done)
            _ORPHANED_THREADS.discard(fake_stuck)


if __name__ == "__main__":
    unittest.main()
