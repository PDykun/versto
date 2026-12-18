"""Regression tests for BLK1-03 (LEAK-002): bounded LRU of open ZipFile handles in FileImportWorker."""

from __future__ import annotations

import os
import tempfile
import unittest
import zipfile
from unittest import mock

from PyQt6.QtCore import Qt

from core.workers.import_workers import MAX_OPEN_ZIPS, FileImportWorker


def _make_fb2_bytes(title: str) -> bytes:
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0">'
        "<description><title-info>"
        f"<book-title>{title}</book-title>"
        "<author><first-name>Test</first-name><last-name>Author</last-name></author>"
        "<lang>ru</lang>"
        "</title-info></description>"
        "<body><section><p>Sample text</p></section></body>"
        "</FictionBook>"
    ).encode()


class TestFileImportWorkerZipLru(unittest.TestCase):
    def test_explicit_entries_caps_open_zips_at_max_and_preserves_order(self) -> None:
        total_books = 30
        with tempfile.TemporaryDirectory(prefix="versto_zip_lru_") as tmp_dir:
            entries = []
            for i in range(total_books):
                zip_path = os.path.join(tmp_dir, f"archive_{i:02d}.zip")
                member = f"book_{i:02d}.fb2"
                with zipfile.ZipFile(zip_path, "w") as zf:
                    zf.writestr(member, _make_fb2_bytes(f"Book {i:02d}"))
                entries.append(
                    {
                        "path": zip_path,
                        "archive_entry": member,
                        "display_name": member,
                    }
                )

            real_zipfile = zipfile.ZipFile
            open_count = 0
            peak_open = 0

            class _TrackingZipFile(real_zipfile):
                def __init__(self, *args, **kwargs):
                    nonlocal open_count, peak_open
                    super().__init__(*args, **kwargs)
                    self._tracked_closed = False
                    open_count += 1
                    if open_count > peak_open:
                        peak_open = open_count

                def close(self) -> None:
                    nonlocal open_count
                    if not getattr(self, "_tracked_closed", True):
                        self._tracked_closed = True
                        open_count -= 1
                    super().close()

            results: list[tuple[list, bool, list]] = []
            worker = FileImportWorker([], explicit_entries=entries)
            worker.finished_import.connect(
                lambda imp, canc, skp: results.append((imp, canc, skp)),
                Qt.ConnectionType.DirectConnection,
            )

            with mock.patch("zipfile.ZipFile", _TrackingZipFile):
                worker.run()

            self.assertEqual(len(results), 1)
            imported, cancelled, skipped = results[0]
            self.assertFalse(cancelled)
            self.assertEqual(skipped, [])
            self.assertEqual(len(imported), total_books)
            self.assertLessEqual(peak_open, MAX_OPEN_ZIPS)
            self.assertEqual(open_count, 0)
            self.assertEqual(
                [item["meta"]["title"] for item in imported],
                [f"Book {i:02d}" for i in range(total_books)],
            )


if __name__ == "__main__":
    unittest.main()
