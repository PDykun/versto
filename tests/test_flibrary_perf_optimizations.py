"""Регрессионные тесты оптимизаций производительности превью и пакетного разрешения FLibrary/INPX."""

from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
import zipfile
from unittest.mock import patch

from core.flibrary import (
    clear_flibrary_annotations_cache,
    clear_flibrary_extra_sources_cache,
    clear_flibrary_reviews_cache,
    list_7z_entries,
    load_flibrary_preview_details,
    resolve_flibrary_book_sources,
    resolve_flibrary_extra_sources,
)
from core.flibrary import extras as flibrary_extras
from core.flibrary import sevenzip as flibrary_sevenzip
from core.flibrary import sources as flibrary_sources
from core.inpx_parser import load_book_preview_details
from core.online_libraries.models import FLIBRARY_EXTRA_ANNOTATIONS

_SAMPLE_FB2 = (
    b'<?xml version="1.0" encoding="utf-8"?>'
    b'<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0">'
    b"<description><title-info>"
    b"<book-title>Test Book</book-title>"
    b"<annotation><p>FB2 embedded annotation text</p></annotation>"
    b"</title-info></description>"
    b"<body><section><p>Body</p></section></body>"
    b"</FictionBook>"
)


class TestFlibraryPerfOptimizations(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        self.inpx_path = os.path.join(self.root, "librusec.inpx")
        with zipfile.ZipFile(self.inpx_path, "w") as zf:
            zf.writestr("collection.info", "Lib.rus.ec\n")
        clear_flibrary_annotations_cache()
        clear_flibrary_reviews_cache()
        clear_flibrary_extra_sources_cache()

    def tearDown(self) -> None:
        clear_flibrary_annotations_cache()
        clear_flibrary_reviews_cache()
        clear_flibrary_extra_sources_cache()
        self._tmp.cleanup()

    def test_resolve_extra_sources_uses_ttl_cache_and_can_bypass(self) -> None:
        with patch.object(os, "listdir", wraps=os.listdir) as spy_listdir:
            first = resolve_flibrary_extra_sources(self.inpx_path)
            calls_after_first = spy_listdir.call_count
            second = resolve_flibrary_extra_sources(self.inpx_path)
            self.assertEqual(spy_listdir.call_count, calls_after_first)
            self.assertEqual(first, second)

            # use_cache=False обходит кэш
            resolve_flibrary_extra_sources(self.inpx_path, use_cache=False)
            self.assertGreater(spy_listdir.call_count, calls_after_first)

            # clear_flibrary_extra_sources_cache сбрасывает кэш
            calls_before_clear = spy_listdir.call_count
            clear_flibrary_extra_sources_cache()
            resolve_flibrary_extra_sources(self.inpx_path)
            self.assertGreater(spy_listdir.call_count, calls_before_clear)

    def test_preview_zip_skips_annotations_7z_and_monthly_reviews_when_additional_reports_none(self) -> None:
        zip_path = os.path.join(self.root, "fb2-001.zip")
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("1001.fb2", _SAMPLE_FB2)

        # Создаём annotations.7z и папку reviews/ с additional.zip (для другой книги) и помесячными .7z
        ann_7z = os.path.join(self.root, "annotations.7z")
        with open(ann_7z, "wb") as fh:
            fh.write(b"7zfake")

        reviews_dir = os.path.join(self.root, "reviews")
        os.makedirs(reviews_dir, exist_ok=True)
        with zipfile.ZipFile(os.path.join(reviews_dir, "additional.zip"), "w") as zf:
            zf.writestr(
                "books.json",
                json.dumps([{"folder": "fb2-999.zip", "file": "9999.fb2", "sum": 5.0, "count": 1}]),
            )
        for ym in ("202501", "202502", "202503"):
            with open(os.path.join(reviews_dir, f"{ym}.7z"), "wb") as fh:
                fh.write(b"7zfake")

        book_row = {"folder": "fb2-001.zip", "inp_name": "fb2-001", "file": "1001", "ext": "fb2"}

        with (
            patch("core.flibrary.books.resolve_flibrary_extra_sources", wraps=resolve_flibrary_extra_sources) as spy_ex,
            patch.object(flibrary_sevenzip, "list_7z_entries") as mock_list_7z,
            patch.object(flibrary_sevenzip, "extract_entry_from_7z") as mock_ext_7z,
        ):
            details = load_flibrary_preview_details(self.inpx_path, book_row)

        self.assertTrue(details["found"])
        self.assertEqual(details["annotation"], "FB2 embedded annotation text")
        self.assertEqual(spy_ex.call_count, 1)
        # Ни annotations.7z, ни помесячные YYYYMM.7z не должны запускать 7z
        mock_list_7z.assert_not_called()
        mock_ext_7z.assert_not_called()

    def test_annotations_7z_uses_cached_entry_map_to_avoid_blind_extract_probes(self) -> None:
        ann_7z = os.path.join(self.root, "annotations.7z")
        with open(ann_7z, "wb") as fh:
            fh.write(b"7zfake")

        with (
            patch.object(
                flibrary_sevenzip,
                "list_7z_entries",
                return_value=["fb2-other.zip", "fb2-existing.xml"],
            ) as mock_list,
            patch.object(flibrary_sevenzip, "extract_entry_from_7z") as mock_ext,
        ):
            # Папки нет в списке записей -> 0 вызовов extract_entry_from_7z
            raw_missing = flibrary_extras._extract_annotations_folder_xml(ann_7z, "fb2-absent")
            self.assertEqual(raw_missing, b"")
            self.assertEqual(mock_list.call_count, 1)
            mock_ext.assert_not_called()

            # Второй вызов по тому же архиву использует кэш list_7z_entries и вызывает extract ровно 1 раз
            mock_ext.return_value = b"<files/>"
            raw_hit = flibrary_extras._extract_annotations_folder_xml(ann_7z, "fb2-existing")
            self.assertEqual(raw_hit, b"<files/>")
            self.assertEqual(mock_list.call_count, 1)
            mock_ext.assert_called_once()
            self.assertEqual(mock_ext.call_args.args[1], "fb2-existing.xml")

    def test_batch_resolve_flibrary_book_sources_caches_7z_misses_and_zip_paths(self) -> None:
        zip_path = os.path.join(self.root, "fb2-batch.zip")
        rows = []
        with zipfile.ZipFile(zip_path, "w") as zf:
            for idx in range(1, 21):
                zf.writestr(f"{idx}.fb2", _SAMPLE_FB2)
                rows.append({"folder": "fb2-batch.zip", "inp_name": "fb2-batch", "file": str(idx), "ext": "fb2"})

        cache_dir = os.path.join(self.root, "cache")
        with (
            patch.object(flibrary_sources, "_build_flibrary_search_roots", wraps=flibrary_sources._build_flibrary_search_roots) as spy_roots,
            patch("os.path.isfile", wraps=os.path.isfile) as spy_isfile,
        ):
            resolved, missing = resolve_flibrary_book_sources(self.inpx_path, rows, cache_dir)

        self.assertEqual(len(resolved), 20)
        self.assertEqual(missing, [])
        # Корни строятся 1 раз на весь пакет (а не 20 раз)
        self.assertLessEqual(spy_roots.call_count, 1)
        # Проверки isfile кэшируются по архиву: для 20 книг в одном ZIP намного меньше, чем 20 * 6
        self.assertLess(spy_isfile.call_count, 20)

    def test_preview_zip_entry_lookup_reuses_lru_cache_across_books(self) -> None:
        zip_path = os.path.join(self.root, "fb2-lru.zip")
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("1.fb2", _SAMPLE_FB2)
            zf.writestr("2.fb2", _SAMPLE_FB2)

        row1 = {"folder": "fb2-lru.zip", "inp_name": "fb2-lru", "file": "1", "ext": "fb2"}
        row2 = {"folder": "fb2-lru.zip", "inp_name": "fb2-lru", "file": "2", "ext": "fb2"}

        with (
            patch("core.inpx_parser.zipfile.ZipFile", wraps=zipfile.ZipFile) as spy_zf,
            patch("core.inpx_parser.load_book_xml", return_value=_SAMPLE_FB2),
        ):
            d1 = load_book_preview_details(self.inpx_path, row1)
            d2 = load_book_preview_details(self.inpx_path, row2)

        self.assertTrue(d1["found"])
        self.assertTrue(d2["found"])
        # Для 2-й книги _get_zip_entry_lookup берёт оглавление из LRU-кэша (только 1 открытие ZipFile на чтение оглавления)
        self.assertEqual(spy_zf.call_count, 1)

    def test_list_7z_entries_honors_cancel_event(self) -> None:
        fake_7z = os.path.join(self.root, "archive.7z")
        with open(fake_7z, "wb") as fh:
            fh.write(b"7zfake")
        cancel = threading.Event()
        cancel.set()
        with patch("core.flibrary.sevenzip.subprocess.Popen") as mock_popen:
            entries = list_7z_entries(fake_7z, cancel_event=cancel)
        self.assertEqual(entries, [])
        mock_popen.assert_not_called()

    def test_extra_sources_manual_annotations_key_still_works(self) -> None:
        ann_zip = os.path.join(self.root, "custom_ann.zip")
        with zipfile.ZipFile(ann_zip, "w") as zf:
            zf.writestr(
                "fb2-001.zip",
                b'<?xml version="1.0" encoding="utf-8"?><files><file name="1001.fb2"><p>Custom Ann</p></file></files>',
            )
        extras = resolve_flibrary_extra_sources(
            self.inpx_path,
            extra_sources={FLIBRARY_EXTRA_ANNOTATIONS: ann_zip},
        )
        self.assertTrue(extras[FLIBRARY_EXTRA_ANNOTATIONS].exists)
        self.assertEqual(extras[FLIBRARY_EXTRA_ANNOTATIONS].mode, "manual")


if __name__ == "__main__":
    unittest.main()
