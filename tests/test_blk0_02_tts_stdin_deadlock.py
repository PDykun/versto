"""Регрессионные тесты BLK0-02 (STAB-003): отсутствие deadlock при большой записи в stdin подпроцесса TTS."""

from __future__ import annotations

import sys
import threading
import time
import unittest

from core.ai.http import AiCancelledError
from core.ai.tts_engines import TtsError, _run_subprocess_cancellable


class TestBlk002TtsStdinDeadlock(unittest.TestCase):
    def test_large_stdin_to_unread_process_times_out_promptly(self):
        payload = b"x" * (512 * 1024)
        t0 = time.monotonic()
        with self.assertRaises(TtsError):
            _run_subprocess_cancellable(
                [sys.executable, "-c", "import time; time.sleep(10)"],
                stdin_bytes=payload,
                timeout=0.5,
            )
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 1.5, f"Subprocess hung on stdin write ({elapsed:.2f}s)")

    def test_large_stdin_to_unread_process_cancels_promptly(self):
        payload = b"x" * (512 * 1024)
        cancel_ev = threading.Event()
        timer = threading.Timer(0.1, cancel_ev.set)
        timer.start()
        try:
            t0 = time.monotonic()
            with self.assertRaises(AiCancelledError):
                _run_subprocess_cancellable(
                    [sys.executable, "-c", "import time; time.sleep(10)"],
                    stdin_bytes=payload,
                    cancel_event=cancel_ev,
                    timeout=10.0,
                )
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 1.5, f"Subprocess hung on cancel during stdin write ({elapsed:.2f}s)")
        finally:
            timer.cancel()

    def test_large_stdin_normal_eof_and_full_read(self):
        payload = b"a" * (256 * 1024)
        res = _run_subprocess_cancellable(
            [sys.executable, "-c", "import sys; data = sys.stdin.buffer.read(); print(len(data))"],
            stdin_bytes=payload,
            timeout=5.0,
        )
        self.assertEqual(res.returncode, 0)
        self.assertEqual(res.stdout.strip(), str(len(payload)).encode("ascii"))


if __name__ == "__main__":
    unittest.main()
