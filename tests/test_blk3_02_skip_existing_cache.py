"""Regression tests for BLK3-02 (batch directory entries cache for skip_existing in ConversionWorker)."""

from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from core.fb2.converter import should_skip_existing_conversion
from core.fb2_processor import simulate_fbc_target
from core.workers.conversion_worker import ConversionWorker


class TestBlk302SkipExistingCache(unittest.TestCase):
    def test_conversion_worker_scans_dest_dir_once_for_20_books(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            src_dir = tmp / "src"
            dest_dir = tmp / "out"
            src_dir.mkdir()
            dest_dir.mkdir()

            items = []
            now = time.time()
            for i in range(20):
                fb2 = src_dir / f"book_{i:02d}.fb2"
                fb2.write_text(f"<FictionBook><title>Book {i}</title></FictionBook>", encoding="utf-8")
                os.utime(fb2, (now - 100, now - 100))
                meta = {"first": "Ivan", "last": "Petrov", "title": f"Book {i:02d}", "series": "", "num": ""}
                items.append(
                    {
                        "item_id": f"item_{i:02d}",
                        "path": str(fb2),
                        "display_name": fb2.name,
                        "meta": dict(meta),
                        "orig_meta": dict(meta),
                    }
                )

            # Pre-create 5 up-to-date outputs in dest_dir
            for i in range(5):
                expected_name = simulate_fbc_target(
                    items[i]["meta"], "epub2", "default", None, source_name=items[i]["display_name"]
                )
                existing = dest_dir / expected_name
                existing.write_bytes(b"EPUB")
                os.utime(existing, (now, now))

            scandir_calls: list[str] = []
            listdir_calls: list[str] = []
            real_scandir = os.scandir
            real_listdir = os.listdir

            def spy_scandir(path="."):
                if os.path.normcase(os.path.abspath(str(path))) == os.path.normcase(os.path.abspath(str(dest_dir))):
                    scandir_calls.append(str(path))
                return real_scandir(path)

            def spy_listdir(path="."):
                if os.path.normcase(os.path.abspath(str(path))) == os.path.normcase(os.path.abspath(str(dest_dir))):
                    listdir_calls.append(str(path))
                return real_listdir(path)

            def fake_convert(
                fbc_cmd,
                fbc_config,
                base_dir,
                data,
                out_dir,
                selected_format,
                title_style_params,
                **kwargs,
            ):
                claimed = kwargs.get("claimed_outputs")
                title = data["meta"]["title"]
                out_path = os.path.join(out_dir, f"Petrov Ivan - {title}.epub")
                if claimed is not None:
                    norm = os.path.normcase(os.path.abspath(out_path))
                    claimed.add(norm)
                Path(out_path).write_bytes(b"NEW_EPUB")
                return [out_path]

            worker = ConversionWorker(
                items=items,
                selected_format="epub2",
                save_mode="custom",
                custom_dir=str(dest_dir),
                title_style_params={},
                compression=None,
                email_enabled=False,
                app_settings={
                    "convert_workers": "4",
                    "file_name_transliterate": "true",
                    "filename_mode": "default",
                },
                skip_existing=True,
                fbc_cmd="fbc",
                fbc_config="",
                base_dir=str(tmp),
            )
            finished_payload = []
            worker.finished_all.connect(lambda *args: finished_payload.append(args))

            with (
                mock.patch("core.fb2.converter.os.scandir", side_effect=spy_scandir),
                mock.patch("core.fb2.converter.os.listdir", side_effect=spy_listdir),
                mock.patch("core.workers.conversion_worker._resolve_convert_book_file", return_value=fake_convert),
                mock.patch("core.workers.conversion_worker.prepare_batch_resources", return_value=None),
            ):
                worker.run()

            self.assertEqual(len(scandir_calls), 1, f"Expected 1 scandir on dest_dir, got {len(scandir_calls)}")
            self.assertEqual(len(listdir_calls), 0, f"Expected 0 listdir on dest_dir, got {len(listdir_calls)}")
            self.assertEqual(worker.skipped_count, 5)
            self.assertEqual(len(finished_payload), 1)
            success_count, converted_files, errors, _email_err, cancelled, _failed = finished_payload[0]
            self.assertFalse(cancelled)
            self.assertEqual(errors, [])
            self.assertEqual(success_count, 15)
            self.assertEqual(len(converted_files), 15)

            # Verify newly created files were registered in _dir_entries_cache
            norm_dest = os.path.normcase(os.path.abspath(str(dest_dir)))
            exact_map, _entries = worker._dir_entries_cache[norm_dest]
            self.assertIn("Petrov Ivan - Book 19.epub", exact_map)
            # Re-checking item 19 against the same cache should now skip without another scandir
            self.assertTrue(
                should_skip_existing_conversion(
                    items[19],
                    str(dest_dir),
                    "Petrov Ivan - Book 19.epub",
                    transliterate=True,
                    dir_entries_cache=worker._dir_entries_cache,
                    cache_lock=worker._dir_cache_lock,
                )
            )


if __name__ == "__main__":
    unittest.main()
