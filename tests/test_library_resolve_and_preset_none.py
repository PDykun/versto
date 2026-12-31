"""Регрессионные тесты: выбор пресета «Нет» в конвертере, подготовка книг из библиотеки и быстрое закрытие потоков."""

from __future__ import annotations

import os
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch

from core.flibrary.books import resolve_flibrary_book_sources
from core.inpx_parser import resolve_book_sources
from core.workers import BackgroundTaskWorker, stop_qthread_safely
from ui.controllers.library_controller import LibraryController
from ui.controllers.presets_controller import PresetsController
from ui.window_lifecycle_mixin import MainWindowLifecycleMixin


class _DummyPresetsHost(PresetsController):
    def __init__(self):
        self.reset_called = 0
        self.applied_names: list[str] = []

    def reset_to_default_preset(self):
        self.reset_called += 1

    def apply_preset_by_name(self, name):
        self.applied_names.append(name)


class TestLibraryResolveAndPresetNone(unittest.TestCase):
    def test_quick_preset_selected_none_resets_to_default(self):
        host = _DummyPresetsHost()

        host.on_quick_preset_selected("")
        host.on_quick_preset_selected(None)
        host.on_quick_preset_selected(PresetsController._PRESET_NONE_DATA)

        self.assertEqual(host.reset_called, 3)
        self.assertEqual(host.applied_names, [])

    def test_quick_preset_selected_string_applies_preset_by_name(self):
        host = _DummyPresetsHost()

        host.on_quick_preset_selected("Kindle Paperwhite")

        self.assertEqual(host.reset_called, 0)
        self.assertEqual(host.applied_names, ["Kindle Paperwhite"])

    def test_background_task_worker_cancel_sets_cancel_event(self):
        ev = threading.Event()
        worker = BackgroundTaskWorker(lambda: None, cancel_event=ev)
        self.assertFalse(ev.is_set())
        with patch.object(worker, "requestInterruption") as mock_interrupt:
            worker.cancel()
        self.assertTrue(ev.is_set())
        mock_interrupt.assert_called_once()

    def test_stop_qthread_safely_zero_timeout_detaches_without_waiting(self):
        fake_worker = MagicMock()
        fake_worker.isRunning.return_value = True

        done = stop_qthread_safely(fake_worker, timeout_ms=0, label="hung_worker")

        self.assertFalse(done)
        fake_worker.cancel.assert_called_once()
        fake_worker.requestInterruption.assert_called_once()
        fake_worker.wait.assert_not_called()
        fake_worker.setParent.assert_called_once_with(None)

    def test_stop_background_workers_uses_shared_deadline_and_cancels_lib_runner(self):
        class _FakeHost(MainWindowLifecycleMixin):
            def __init__(self):
                self._lib_task_runner = MagicMock()
                self._lib_query_workers = []

            def _get_active_workers(self, names=None):
                return []

        host = _FakeHost()
        wait_calls: list[int] = []
        now = [0.0]

        def _make_hung_worker():
            w = MagicMock()
            w.isRunning.return_value = True

            def _wait(ms):
                wait_calls.append(int(ms))
                now[0] += min(0.08, max(0.0, ms / 1000.0))
                return False

            w.wait.side_effect = _wait
            return w

        host._lib_query_workers = [_make_hung_worker() for _ in range(5)]

        with patch("ui.window_lifecycle_mixin.time.monotonic", side_effect=lambda: now[0]):
            host._stop_background_workers(timeout_ms=120)

        host._lib_task_runner.cancel_all_channels.assert_called_once()
        # Общий дедлайн 120 мс: 1-й воркер ждёт 80 мс, 2-й получает остаток 40 мс, остальные 3 отцепляются без wait()
        self.assertEqual(wait_calls, [120, 40])
        self.assertAlmostEqual(now[0], 0.12, places=6)
        for worker in host._lib_query_workers:
            worker.setParent.assert_called_once_with(None)

    def test_resolve_book_sources_supports_cancel_and_progress(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            inpx_file = os.path.join(tmp_dir, "lib.inpx")
            with open(inpx_file, "wb"):
                pass
            rows = [
                {"title": "Book 1", "file": "1", "ext": "fb2", "folder": "a.zip"},
                {"title": "Book 2", "file": "2", "ext": "fb2", "folder": "a.zip"},
                {"title": "Book 3", "file": "3", "ext": "fb2", "folder": "a.zip"},
            ]
            cancel_ev = threading.Event()
            progress_calls: list[tuple[int, int, str]] = []

            def _on_progress(cur, total, name):
                progress_calls.append((cur, total, name))
                if cur == 2:
                    cancel_ev.set()

            with patch("core.inpx_parser.resolve_book_source", return_value={"path": "x"}):
                resolved, missing = resolve_book_sources(
                    inpx_file,
                    rows,
                    cancel_event=cancel_ev,
                    progress_callback=_on_progress,
                )

            self.assertEqual(len(resolved), 2)
            self.assertEqual(missing, [])
            self.assertEqual(progress_calls, [(1, 3, "Book 1"), (2, 3, "Book 2")])

    def test_resolve_flibrary_book_sources_supports_cancel_and_progress(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            inpx_file = os.path.join(tmp_dir, "lib.inpx")
            with open(inpx_file, "wb"):
                pass
            rows = [
                {"title": "Book A", "file": "10", "ext": "fb2", "folder": "a.7z"},
                {"title": "Book B", "file": "11", "ext": "fb2", "folder": "a.7z"},
            ]
            cancel_ev = threading.Event()
            progress_calls: list[tuple[int, int, str]] = []

            def _fake_materialize(*_args, **_kwargs):
                cancel_ev.set()
                return None

            with (
                patch("core.flibrary.books.materialize_flibrary_book", side_effect=_fake_materialize),
                patch("core.flibrary.books.resolve_book_source") as mock_fallback,
            ):
                resolved, missing = resolve_flibrary_book_sources(
                    inpx_file,
                    rows,
                    os.path.join(tmp_dir, "cache"),
                    cancel_event=cancel_ev,
                    progress_callback=lambda cur, total, name: progress_calls.append((cur, total, name)),
                )

            self.assertEqual(resolved, [])
            self.assertEqual(missing, [])
            self.assertEqual(progress_calls, [(1, 2, "Book A")])
            mock_fallback.assert_not_called()

    def test_send_library_books_to_converter_clears_status_on_error_and_empty(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            inpx_file = os.path.join(tmp_dir, "lib.inpx")
            with open(inpx_file, "wb"):
                pass

            lbl = MagicMock()
            captured_callbacks = []

            dummy = MagicMock()
            dummy._get_active_inpx_path.return_value = inpx_file
            dummy._qt_parent.return_value = None
            dummy._libv.side_effect = lambda name: lbl if name == "lbl_lib_results_info" else None
            dummy._finish_send_library_books_to_converter = (
                lambda resolved, missing: LibraryController._finish_send_library_books_to_converter(
                    dummy, resolved, missing
                )
            )

            def _capture_bg(req_attr, work, on_done, cancel_event=None):
                captured_callbacks.append((req_attr, work, on_done, cancel_event))
                return True

            dummy._run_library_bg_query.side_effect = _capture_bg

            LibraryController._send_library_books_to_converter(dummy, [{"id": 1, "title": "Test"}])
            self.assertEqual(len(captured_callbacks), 1)
            _req_attr, _work, on_done, _ce = captured_callbacks[0]

            with patch("ui.controllers.library_controller.show_themed_message") as mock_msg:
                on_done(None, OSError("SMB timeout"))
                mock_msg.assert_called_once()
                lbl.setText.assert_called_with("")

            with patch("ui.controllers.library_controller.show_themed_message") as mock_msg:
                on_done(([], ["Test"]), None)
                mock_msg.assert_called_once()
                lbl.setText.assert_called_with("")


if __name__ == "__main__":
    unittest.main()
