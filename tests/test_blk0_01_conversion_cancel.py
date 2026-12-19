"""Регрессионные тесты BLK0-01 (STAB-001): безопасная отмена ConversionWorker и cleanup BatchResourceContext."""

from __future__ import annotations

import os
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from PyQt6.QtCore import Qt

from core.fb2.converter import BatchResourceContext
from core.workers.conversion_worker import ConversionWorker


class TestBlk001ConversionCancel(unittest.TestCase):
    def test_cancel_defers_batch_resources_cleanup_until_active_futures_finish(self):
        tmp_root = tempfile.mkdtemp(prefix="versto_blk0_01_")
        css_file = os.path.join(tmp_root, "ebook_styles.css")
        with open(css_file, "w", encoding="utf-8") as fh:
            fh.write("body { margin: 0; }\n")
        batch_ctx = BatchResourceContext(
            tmp_root=tmp_root,
            fonts_src_dir=None,
            vignettes_dir=None,
            css_path=css_file,
        )

        started_count = 0
        started_lock = threading.Lock()
        at_least_one_started = threading.Event()
        all_in_flight_done = threading.Event()
        in_flight = 0
        read_errors: list[Exception] = []
        read_contents: list[str] = []

        def _slow_convert(
            fbc_cmd,
            fbc_config,
            base_dir,
            data,
            dest_dir,
            selected_format,
            title_style_params,
            batch_resources=None,
            cancel_event=None,
            **kwargs,
        ):
            nonlocal started_count, in_flight
            with started_lock:
                started_count += 1
                in_flight += 1
                at_least_one_started.set()
            try:
                if cancel_event is not None:
                    cancel_event.wait(timeout=2.0)
                time.sleep(0.4)
                try:
                    with open(batch_resources.css_path, encoding="utf-8") as fh:
                        read_contents.append(fh.read())
                except Exception as exc:
                    read_errors.append(exc)
                return [os.path.join(dest_dir, "out.epub")]
            finally:
                with started_lock:
                    in_flight -= 1
                    if in_flight == 0:
                        all_in_flight_done.set()

        items = [
            {"item_id": f"id_{i}", "path": f"/tmp/book_{i}.fb2", "meta": {"title": f"Book {i}"}}
            for i in range(4)
        ]
        worker = ConversionWorker(
            items=items,
            selected_format="epub",
            save_mode="source",
            custom_dir="",
            title_style_params={},
            compression="normal",
            email_enabled=False,
            app_settings={"convert_workers": "2"},
        )

        cancelled_flag = threading.Event()
        late_signals: list[tuple[str, str]] = []
        finished_payload = []

        def _on_status(iid, status, err):
            if cancelled_flag.is_set():
                late_signals.append(("status", f"{iid}:{status}"))

        def _on_outputs(iid, files):
            if cancelled_flag.is_set():
                late_signals.append(("outputs", iid))

        worker.item_status.connect(_on_status, Qt.ConnectionType.DirectConnection)
        worker.item_outputs.connect(_on_outputs, Qt.ConnectionType.DirectConnection)
        worker.finished_all.connect(
            lambda *args: finished_payload.append(args),
            Qt.ConnectionType.DirectConnection,
        )

        with patch(
            "core.workers.conversion_worker.prepare_batch_resources",
            return_value=batch_ctx,
        ), patch(
            "core.workers.conversion_worker._resolve_convert_book_file",
            return_value=_slow_convert,
        ):
            t = threading.Thread(target=worker.run, daemon=True)
            t.start()
            self.assertTrue(at_least_one_started.wait(timeout=2.0))
            time.sleep(0.05)
            cancelled_flag.set()
            worker.cancel()
            t.join(timeout=2.0)

        self.assertFalse(t.is_alive(), "ConversionWorker.run() did not exit promptly after cancel")
        self.assertTrue(all_in_flight_done.wait(timeout=2.5), "In-flight worker tasks did not finish")
        # Дать add_done_callback завершиться после выхода из _slow_convert
        deadline = time.monotonic() + 1.5
        while os.path.exists(tmp_root) and time.monotonic() < deadline:
            time.sleep(0.02)

        self.assertEqual(read_errors, [], f"tmp_root был удалён до завершения потоков: {read_errors}")
        self.assertGreaterEqual(len(read_contents), 1)
        self.assertFalse(os.path.exists(tmp_root), "tmp_root должен быть удалён после завершения всех потоков")
        self.assertEqual(late_signals, [], f"Эмитированы сигналы после cancel(): {late_signals}")
        self.assertTrue(finished_payload)
        self.assertTrue(finished_payload[0][4])  # cancelled == True


if __name__ == "__main__":
    unittest.main()
