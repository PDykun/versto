"""Регрессионные тесты для BLK3-05: параллельный FileImportWorker (порядок, дедупликация, отмена)."""

from __future__ import annotations

import os
import tempfile
import time
import unittest
import zipfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from core.workers.import_workers import FileImportWorker


def _make_fb2(idx: int) -> bytes:
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0">'
        "<description><title-info>"
        f"<author><first-name>Имя{idx}</first-name><last-name>Автор{idx:02d}</last-name></author>"
        f"<book-title>Книга {idx:02d}</book-title>"
        "<lang>ru</lang>"
        "</title-info></description>"
        f"<body><section><title><p>Глава 1</p></title><p>Текст книги {idx}.</p></section></body>"
        "</FictionBook>"
    ).encode()


class TestBlk305ParallelImport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication([])

    def _create_30_fb2_zips(self, root: str) -> list[str]:
        paths: list[str] = []
        for i in range(30):
            zp = os.path.join(root, f"book_{i:02d}.fb2.zip")
            with zipfile.ZipFile(zp, "w") as zf:
                zf.writestr(f"book_{i:02d}.fb2", _make_fb2(i))
            paths.append(zp)
        return paths

    def test_import_30_fb2_zips_preserves_order_and_deduplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._create_30_fb2_zips(tmp)
            # Duplicate first 3 paths and pre-seed book_05 as already existing
            input_paths = paths + paths[:3]
            existing = {f"{os.path.abspath(paths[5])}::book_05.fb2"}

            worker = FileImportWorker(input_paths, existing_keys=existing)
            results: list[tuple[list, bool, list]] = []
            progress_events: list[tuple[int, int, str]] = []
            worker.progress.connect(lambda c, t, n: progress_events.append((c, t, n)))
            worker.finished_import.connect(lambda imp, canc, skp: results.append((imp, canc, skp)))

            worker.run()
            self._app.processEvents()

            self.assertEqual(len(results), 1)
            imported, cancelled, skipped = results[0]
            self.assertFalse(cancelled)
            self.assertEqual(skipped, [])
            # 30 unique books minus 1 already existing = 29
            self.assertEqual(len(imported), 29)
            expected_titles = [f"Книга {i:02d}" for i in range(30) if i != 5]
            self.assertEqual([e["meta"]["title"] for e in imported], expected_titles)
            # Progress emissions should be batched (< 30 emissions for 30 fast files)
            self.assertGreaterEqual(len(progress_events), 1)
            self.assertLess(len(progress_events), 25)

    def test_import_30_explicit_entries_shared_zip_preserves_order_and_dedups(self):
        with tempfile.TemporaryDirectory() as tmp:
            multi_zip = os.path.join(tmp, "library_chunk.zip")
            entries = []
            with zipfile.ZipFile(multi_zip, "w") as zf:
                for i in range(30):
                    name = f"item_{i:02d}.fb2"
                    zf.writestr(name, _make_fb2(i))
                    entries.append(
                        {
                            "path": multi_zip,
                            "archive_entry": name,
                            "display_name": name,
                            "from_library": True,
                        }
                    )
            # Add duplicates in explicit_entries
            entries_with_dups = entries + entries[:4]
            worker = FileImportWorker([], explicit_entries=entries_with_dups)
            results: list[tuple[list, bool, list]] = []
            worker.finished_import.connect(lambda imp, canc, skp: results.append((imp, canc, skp)))

            worker.run()
            self._app.processEvents()

            self.assertEqual(len(results), 1)
            imported, cancelled, skipped = results[0]
            self.assertFalse(cancelled)
            self.assertEqual(skipped, [])
            self.assertEqual(len(imported), 30)
            self.assertEqual([e["meta"]["title"] for e in imported], [f"Книга {i:02d}" for i in range(30)])

    def test_import_mid_run_cancellation_stops_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = self._create_30_fb2_zips(tmp)
            worker = FileImportWorker(paths)
            orig_build = worker._build_book_entry
            seen = 0

            def _slow_build(*args, **kwargs):
                nonlocal seen
                seen += 1
                if seen >= 3:
                    worker.requestInterruption()
                time.sleep(0.015)
                return orig_build(*args, **kwargs)

            worker._build_book_entry = _slow_build
            results: list[tuple[list, bool, list]] = []
            worker.finished_import.connect(lambda imp, canc, skp: results.append((imp, canc, skp)))

            worker.start()
            self.assertTrue(worker.wait(5000))
            self._app.processEvents()

            self.assertEqual(len(results), 1)
            imported, cancelled, _skipped = results[0]
            self.assertTrue(cancelled)
            self.assertLess(len(imported), 30)


if __name__ == "__main__":
    unittest.main()
