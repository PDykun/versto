"""Регрессионные тесты производительности пайплайна Библиотека → Конвертер/Превью/FLibrary."""

from __future__ import annotations

import base64
import os
import tempfile
import threading
import unittest
import zipfile
from unittest.mock import MagicMock, patch

from PyQt6.QtWidgets import QApplication

from core.fb2.xml_io import _has_disallowed_xml_declarations
from core.flibrary import books as flib_books
from core.flibrary import sidecars as flib_sidecars
from core.inpx_parser import (
    load_book_preview_details,
    resolve_book_sources,
)
from core.workers.import_workers import MAX_OPEN_ZIPS, FileImportWorker
from ui.controllers.library_controller import LibraryController


def _make_fb2_bytes(title: str, annotation: str = "Тестовая аннотация", with_cover: bool = False) -> bytes:
    cover_block = ""
    binary_block = ""
    if with_cover:
        # Валидный 1x1 PNG
        png_b64 = (
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
            "+A8AAQUBAScY42YAAAAASUVORK5CYII="
        )
        cover_block = '<coverpage><image l:href="#cover.png"/></coverpage>'
        binary_block = f'<binary id="cover.png" content-type="image/png">{png_b64}</binary>'
    xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0" '
        'xmlns:l="http://www.w3.org/1999/xlink">'
        "<description><title-info>"
        "<author><first-name>Иван</first-name><last-name>Тестов</last-name></author>"
        f"<book-title>{title}</book-title>"
        f"<annotation><p>{annotation}</p></annotation>"
        f"{cover_block}"
        "</title-info></description>"
        "<body><section><p>Текст книги</p></section></body>"
        f"{binary_block}"
        "</FictionBook>"
    )
    return xml.encode("utf-8")


class TestLibraryPerfPipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def test_interleaved_30_books_10_zips_zero_resolve_opens_and_single_import_open_per_zip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            inpx_path = os.path.join(tmp_dir, "lib.inpx")
            with open(inpx_path, "wb"):
                pass

            # 10 ZIP-архивов по 3 книги, перемешанные в порядке выбора (interleaved)
            zip_names = [f"fb2-{i:03d}.zip" for i in range(10)]
            for z_idx, z_name in enumerate(zip_names):
                z_path = os.path.join(tmp_dir, z_name)
                with zipfile.ZipFile(z_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                    for b_idx in range(3):
                        book_num = z_idx * 10 + b_idx
                        zf.writestr(f"{book_num}.fb2", _make_fb2_bytes(f"Book {book_num}"))

            rows: list[dict[str, str]] = []
            expected_titles: list[str] = []
            for b_idx in range(3):
                for z_idx, z_name in enumerate(zip_names):
                    book_num = z_idx * 10 + b_idx
                    title = f"Book {book_num}"
                    expected_titles.append(title)
                    rows.append(
                        {
                            "title": title,
                            "file": str(book_num),
                            "ext": "fb2",
                            "folder": z_name,
                        }
                    )

            # Этап 1: resolve_book_sources(..., verify_zip_entry=False) НЕ должен открывать ни одного ZIP
            real_zipfile = zipfile.ZipFile
            resolve_opens: list[str] = []

            def _spy_resolve_zip(file, *args, **kwargs):
                resolve_opens.append(str(file))
                return real_zipfile(file, *args, **kwargs)

            with patch("zipfile.ZipFile", side_effect=_spy_resolve_zip):
                resolved, missing = resolve_book_sources(inpx_path, rows, verify_zip_entry=False)

            self.assertEqual(missing, [])
            self.assertEqual(len(resolved), 30)
            self.assertEqual(resolve_opens, [], "verify_zip_entry=False не должен открывать ZIP-архивы")

            # Этап 2: FileImportWorker должен открыть каждый из 10 ZIP ровно 1 раз (не 30!)
            lock = threading.Lock()
            open_now = 0
            peak_open = 0
            opened_paths: list[str] = []

            class _TrackingZipFile(real_zipfile):
                def __init__(self, file, *args, **kwargs):
                    nonlocal open_now, peak_open
                    super().__init__(file, *args, **kwargs)
                    with lock:
                        opened_paths.append(os.path.normcase(os.path.abspath(str(file))))
                        open_now += 1
                        if open_now > peak_open:
                            peak_open = open_now

                def close(self):
                    nonlocal open_now
                    was_open = self.fp is not None
                    super().close()
                    if was_open:
                        with lock:
                            open_now -= 1

            worker = FileImportWorker(
                [],
                existing_keys=set(),
                explicit_entries=resolved,
            )
            imported: list[dict] = []
            worker.finished_import.connect(lambda books, _cancelled, _skipped: imported.extend(books))

            with patch("zipfile.ZipFile", _TrackingZipFile):
                worker.run()

            self.assertEqual(len(imported), 30)
            self.assertEqual([b["meta"]["title"] for b in imported], expected_titles)
            self.assertEqual(len(opened_paths), 10, "Каждый из 10 ZIP должен быть открыт строго 1 раз")
            self.assertEqual(len(set(opened_paths)), 10)
            self.assertEqual(open_now, 0, "Все ZIP-хэндлы должны быть закрыты после импорта")
            self.assertLessEqual(peak_open, 4)
            self.assertLessEqual(peak_open, MAX_OPEN_ZIPS)

    def test_import_worker_case_insensitive_and_nested_entry_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            zip_path = os.path.join(tmp_dir, "nested.zip")
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr("sub/dir/101.FB2", _make_fb2_bytes("Nested Case Book"))

            explicit = [
                {
                    "path": zip_path,
                    "archive_entry": "101.fb2",
                    "display_name": "nested.zip / 101.fb2",
                    "from_library": True,
                }
            ]
            worker = FileImportWorker([], existing_keys=set(), explicit_entries=explicit)
            imported: list[dict] = []
            worker.finished_import.connect(lambda books, _cancelled, _skipped: imported.extend(books))
            worker.run()

            self.assertEqual(len(imported), 1)
            self.assertEqual(imported[0]["meta"]["title"], "Nested Case Book")
            self.assertEqual(imported[0]["archive_entry"], "sub/dir/101.FB2")

    def test_xml_prolog_check_skips_full_decode_on_valid_fb2_and_blocks_xxe(self) -> None:
        big_binary = base64.b64encode(b"x" * 200_000).decode("ascii")
        valid_fb2 = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0">'
            "<description><title-info><book-title>OK</book-title></title-info></description>"
            f'<body><section><p>Hi</p></section></body><binary id="b1" content-type="image/jpeg">{big_binary}</binary>'
            "</FictionBook>"
        ).encode()

        with patch("core.fb2.xml_io._decode_fb2_text") as mock_decode:
            self.assertFalse(_has_disallowed_xml_declarations(valid_fb2))
            mock_decode.assert_not_called()

        xxe_utf8 = (
            b'<?xml version="1.0" encoding="utf-8"?>'
            b'<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
            b"<FictionBook/>"
        )
        self.assertTrue(_has_disallowed_xml_declarations(xxe_utf8))

        xxe_utf16 = (
            '<?xml version="1.0" encoding="utf-16"?>'
            '<!DOCTYPE foo [<!ENTITY xxe "boom">]>'
            "<FictionBook/>"
        ).encode("utf-16")
        self.assertTrue(_has_disallowed_xml_declarations(xxe_utf16))

    def test_preview_cold_zip_opens_zip_once_and_parses_xml_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            inpx_path = os.path.join(tmp_dir, "lib.inpx")
            with open(inpx_path, "wb"):
                pass
            zip_path = os.path.join(tmp_dir, "arch1.zip")
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr("42.fb2", _make_fb2_bytes("Preview Book", "Аннотация превью", with_cover=True))

            row = {"file": "42", "ext": "fb2", "folder": "arch1.zip", "title": "Preview Book"}
            real_zipfile = zipfile.ZipFile
            open_count = 0

            def _spy_zip(file, *args, **kwargs):
                nonlocal open_count
                open_count += 1
                return real_zipfile(file, *args, **kwargs)

            from core.fb2_processor import _parse_fb2_root as real_parse_root

            with (
                patch("zipfile.ZipFile", side_effect=_spy_zip),
                patch("core.fb2.xml_io._parse_fb2_root", side_effect=real_parse_root) as spy_parse_root,
            ):
                details = load_book_preview_details(inpx_path, row)

            self.assertTrue(details["found"])
            self.assertEqual(details["annotation"], "Аннотация превью")
            self.assertIsNotNone(details["cover_bytes"])
            self.assertEqual(open_count, 1, "Холодное превью ZIP должно открывать ZipFile ровно 1 раз")
            self.assertEqual(spy_parse_root.call_count, 1, "FB2 XML должен парситься 1 раз (не 2)")

    def test_flibrary_preview_parses_fb2_xml_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            inpx_path = os.path.join(tmp_dir, "lib.inpx")
            with open(inpx_path, "wb"):
                pass
            arch_7z = os.path.join(tmp_dir, "vol1.7z")
            with open(arch_7z, "wb") as fh:
                fh.write(b"7z")

            fb2_bytes = _make_fb2_bytes("7z Preview", "Аннотация 7z", with_cover=True)
            row = {"file": "77", "ext": "fb2", "folder": "vol1.7z", "title": "7z Preview"}

            from core.fb2_processor import _parse_fb2_root as real_parse_root

            with (
                patch.object(flib_books.sevenzip, "extract_entry_from_7z", return_value=fb2_bytes),
                patch("core.flibrary.books._parse_fb2_root", side_effect=real_parse_root) as spy_parse,
            ):
                details = flib_books.load_flibrary_preview_details(inpx_path, row)

            self.assertTrue(details["found"])
            self.assertEqual(details["annotation"], "Аннотация 7z")
            self.assertIsNotNone(details["cover_bytes"])
            self.assertEqual(spy_parse.call_count, 1)

    def test_flibrary_7z_batch_extraction_sidecar_cache_and_single_prune(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            inpx_path = os.path.join(tmp_dir, "lib.inpx")
            with open(inpx_path, "wb"):
                pass
            arch_7z = os.path.join(tmp_dir, "pack.7z")
            with open(arch_7z, "wb") as fh:
                fh.write(b"7z")

            covers_dir = os.path.join(tmp_dir, "covers")
            os.makedirs(covers_dir, exist_ok=True)
            covers_zip = os.path.join(covers_dir, "pack.zip")
            fake_jpg = b"\xff\xd8\xff\xe0" + b"\x00" * 32
            with zipfile.ZipFile(covers_zip, "w") as zf:
                for bid in ("1", "2", "3"):
                    zf.writestr(f"{bid}.jpg", fake_jpg)

            rows = [
                {"file": "1", "ext": "fb2", "folder": "pack.7z", "title": "Book 1"},
                {"file": "2", "ext": "fb2", "folder": "pack.7z", "title": "Book 2"},
                {"file": "3", "ext": "fb2", "folder": "pack.7z", "title": "Book 3"},
            ]
            batch_payload = {
                "1.fb2": _make_fb2_bytes("Book 1"),
                "2.fb2": _make_fb2_bytes("Book 2"),
                "3.fb2": _make_fb2_bytes("Book 3"),
            }
            cache_dir = os.path.join(tmp_dir, "cache")

            real_zipfile = zipfile.ZipFile
            sidecar_opens: list[str] = []

            def _spy_sidecar_zip(file, *args, **kwargs):
                sidecar_opens.append(str(file))
                return real_zipfile(file, *args, **kwargs)

            with (
                patch.object(
                    flib_books.sevenzip, "extract_entries_from_7z_batch", return_value=batch_payload
                ) as spy_batch,
                patch.object(flib_books.sevenzip, "extract_entry_from_7z") as spy_single,
                patch.object(flib_books, "prune_flibrary_cache", wraps=flib_books.prune_flibrary_cache) as spy_prune,
                patch.object(flib_sidecars.zipfile, "ZipFile", side_effect=_spy_sidecar_zip),
            ):
                resolved, missing = flib_books.resolve_flibrary_book_sources(inpx_path, rows, cache_dir)

            self.assertEqual(missing, [])
            self.assertEqual(len(resolved), 3)
            spy_batch.assert_called_once()
            spy_single.assert_not_called()
            self.assertEqual(len(sidecar_opens), 1, "covers/pack.zip должен открываться ровно 1 раз на батч")
            self.assertEqual(spy_prune.call_count, 1, "prune_flibrary_cache должен вызываться 1 раз на батч")

    def test_cleanup_library_resolve_progress_disconnects_signal_not_qobject(self) -> None:
        host = MagicMock()
        bridge = MagicMock()

        LibraryController._cleanup_library_resolve_progress(host, bridge=bridge)

        bridge.progress.disconnect.assert_called_once()
        bridge.disconnect.assert_not_called()
        bridge.deleteLater.assert_called_once()

    def test_network_path_uses_single_sequential_worker(self) -> None:
        from core.workers.import_workers import _is_network_or_external_path

        self.assertTrue(_is_network_or_external_path("\\\\nas\\books\\lib.zip"))
        self.assertTrue(_is_network_or_external_path("//nas/books/lib.zip"))
        self.assertFalse(_is_network_or_external_path("/tmp/local_book.zip"))

        with tempfile.TemporaryDirectory() as tmp_dir:
            entries = []
            for i in range(4):
                zp = os.path.join(tmp_dir, f"net_{i:02d}.zip")
                with zipfile.ZipFile(zp, "w") as zf:
                    zf.writestr(f"book_{i}.fb2", _make_fb2_bytes(f"Net Book {i}"))
                entries.append({"path": zp, "archive_entry": f"book_{i}.fb2", "display_name": f"book_{i}.fb2"})

            worker = FileImportWorker([], explicit_entries=entries)
            imported: list[dict] = []
            worker.finished_import.connect(lambda books, _c, _s: imported.extend(books))

            with (
                patch("core.workers.import_workers._is_network_or_external_path", return_value=True),
                patch(
                    "core.workers.import_workers.ThreadPoolExecutor",
                    side_effect=AssertionError("На сетевых томах не должен запускаться ThreadPoolExecutor"),
                ),
            ):
                worker.run()

            self.assertEqual([b["meta"]["title"] for b in imported], [f"Net Book {i}" for i in range(4)])

    def test_explicit_import_emits_initial_progress_before_first_zip_open(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            zp = os.path.join(tmp_dir, "first.zip")
            with zipfile.ZipFile(zp, "w") as zf:
                zf.writestr("1.fb2", _make_fb2_bytes("First Book"))

            entries = [{"path": zp, "archive_entry": "1.fb2", "display_name": "First Book.fb2"}]
            worker = FileImportWorker([], explicit_entries=entries)
            events: list[tuple[str, object]] = []
            worker.progress.connect(lambda c, t, n: events.append(("progress", (c, t, n))))

            real_zipfile = zipfile.ZipFile

            def _spy_zip(file, *args, **kwargs):
                events.append(("zip_open", str(file)))
                return real_zipfile(file, *args, **kwargs)

            with patch("zipfile.ZipFile", side_effect=_spy_zip):
                worker.run()

            self.assertGreaterEqual(len(events), 2)
            self.assertEqual(events[0][0], "progress", "Первый сигнал progress должен приходить ДО открытия ZIP")
            self.assertEqual(events[0][1], (0, 1, "First Book.fb2"))

    def test_zip_group_reads_in_ascending_header_offset_order_and_preserves_output_order(self) -> None:
        from core.zip_security import clear_zip_cd_cache, read_zip_entry_from_fp

        clear_zip_cd_cache()
        with tempfile.TemporaryDirectory() as tmp_dir:
            zp = os.path.join(tmp_dir, "ordered.zip")
            names = [f"b_{i}.fb2" for i in range(5)]
            with zipfile.ZipFile(zp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for i, name in enumerate(names):
                    zf.writestr(name, _make_fb2_bytes(f"Book {i}"))

            # Передаём в обратном порядке, чтобы проверить сортировку чтения по header_offset
            entries = [
                {"path": zp, "archive_entry": name, "display_name": name}
                for name in reversed(names)
            ]
            read_order: list[str] = []

            def _spy_read_fp(fp, info, *args, **kwargs):
                read_order.append(info.filename)
                return read_zip_entry_from_fp(fp, info, *args, **kwargs)

            worker = FileImportWorker([], explicit_entries=entries)
            imported: list[dict] = []
            worker.finished_import.connect(lambda books, _c, _s: imported.extend(books))

            with patch("core.zip_security.read_zip_entry_from_fp", side_effect=_spy_read_fp):
                worker.run()

            self.assertEqual(read_order, names, "Чтение из ZIP должно идти по возрастанию header_offset")
            self.assertEqual(
                [b["meta"]["title"] for b in imported],
                [f"Book {i}" for i in reversed(range(5))],
                "Выходной порядок книг должен строго сохранять исходный порядок выбора",
            )

    def test_zip_cd_cache_reuses_cached_directory_and_enforces_security(self) -> None:
        from core.zip_security import (
            ZipSecurityError,
            clear_zip_cd_cache,
            get_cached_zip_dir,
            read_zip_entry_fast,
        )

        clear_zip_cd_cache()
        with tempfile.TemporaryDirectory() as tmp_dir:
            zp = os.path.join(tmp_dir, "cached.zip")
            with zipfile.ZipFile(zp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("10.fb2", _make_fb2_bytes("Cached Book 10", with_cover=True))
                zf.writestr("11.fb2", _make_fb2_bytes("Stored Book 11"), compress_type=zipfile.ZIP_STORED)

            entries = [
                {"path": zp, "archive_entry": "10.fb2", "display_name": "10.fb2"},
                {"path": zp, "archive_entry": "11.fb2", "display_name": "11.fb2"},
            ]

            # Прогон 1 (холодный): заполняет CD-кэш
            w1 = FileImportWorker([], explicit_entries=entries)
            imp1: list[dict] = []
            w1.finished_import.connect(lambda books, _c, _s: imp1.extend(books))
            w1.run()
            self.assertEqual([b["meta"]["title"] for b in imp1], ["Cached Book 10", "Stored Book 11"])
            self.assertIsNotNone(get_cached_zip_dir(zp))

            # Прогон 2 (тёплый): использует CD-кэш без повторного store_cached_zip_dir
            w2 = FileImportWorker([], explicit_entries=entries)
            imp2: list[dict] = []
            w2.finished_import.connect(lambda books, _c, _s: imp2.extend(books))
            with patch(
                "core.zip_security.store_cached_zip_dir",
                side_effect=AssertionError("Повторный импорт должен использовать кэш Central Directory"),
            ):
                w2.run()
            self.assertEqual([b["meta"]["title"] for b in imp2], ["Cached Book 10", "Stored Book 11"])

            # Проверка безопасности read_zip_entry_fast: неверный CRC и zip-бомба отклоняются
            with zipfile.ZipFile(zp, "r") as zf:
                info = zf.getinfo("10.fb2")
                info.CRC ^= 0x12345678
                with self.assertRaises(zipfile.BadZipFile):
                    read_zip_entry_fast(zf, info)

            bomb_zp = os.path.join(tmp_dir, "bomb.zip")
            with zipfile.ZipFile(bomb_zp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("bomb.fb2", b"\x00" * (2 * 1024 * 1024))
            with zipfile.ZipFile(bomb_zp, "r") as zf:
                with self.assertRaises(ZipSecurityError):
                    read_zip_entry_fast(zf, "bomb.fb2", max_compression_ratio=200.0)

    def test_collect_book_paths_supports_cancellation(self) -> None:
        from core.fb2.xml_io import collect_book_paths

        with tempfile.TemporaryDirectory() as tmp_dir:
            for i in range(5):
                with open(os.path.join(tmp_dir, f"b{i}.fb2"), "wb") as fh:
                    fh.write(b"<FictionBook/>")

            checks = 0

            def _cancel_after_two() -> bool:
                nonlocal checks
                checks += 1
                return checks > 3

            found = collect_book_paths([tmp_dir], cancel_check=_cancel_after_two)
            self.assertLess(len(found), 5)

    def test_run_library_resolve_books_cancels_active_preview(self) -> None:
        host = MagicMock()
        timer = MagicMock()
        timer.isActive.return_value = True
        host._lib_preview_timer = timer
        runner = MagicMock()
        runner.run_latest_query.return_value = False
        host._get_library_task_runner.return_value = runner
        host._libv.return_value = None
        host._qt_parent.return_value = None
        host._run_library_bg_query.return_value = False

        LibraryController._run_library_resolve_books(host, "/tmp/lib.inpx", [{"file": "1"}], lambda *_: None)

        timer.stop.assert_called_once()
        runner.invalidate_channel.assert_called_with("preview")

    def test_task_runners_pass_non_scanning_initial_status_for_explicit_entries(self) -> None:
        from PyQt6.QtWidgets import QWidget

        from core.i18n import LOCALE, init_locale, tr
        from ui.controllers.library_task_runner import LibraryTaskRunner
        from ui.controllers.queue_task_runner import QueueTaskRunner

        locales_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "locales")
        init_locale(locales_dir, locales_dir)
        LOCALE.set_language("ru")
        entries = [{"path": "/tmp/a.zip", "archive_entry": "1.fb2", "display_name": "Book Alpha.fb2"}]

        class _FakeHost(QWidget):
            def __init__(self):
                super().__init__()
                self._closing = False
                self._import_worker = None
                self.app_settings = {}
                self.bg_calls = []

            def begin_bg_task(self, *args, **kwargs):
                self.bg_calls.append((args, kwargs))

        host = _FakeHost()
        scanning_text = tr("converter.import_scanning")
        try:
            with (
                patch("ui.controllers.queue_task_runner.FileImportWorker") as mock_fw,
                patch("ui.controllers.queue_task_runner.ImportProgressDialog") as mock_dlg,
            ):
                mock_fw.return_value.isRunning.return_value = False
                q_runner = QueueTaskRunner(host)
                q_runner.run_import([], set(), lambda *_: None, explicit_entries=entries)
                init_status = mock_dlg.call_args.kwargs.get("initial_status")
                self.assertIsNotNone(init_status)
                self.assertNotEqual(init_status, scanning_text)
                self.assertIn("Book Alpha.fb2", init_status)
                self.assertNotEqual(host.bg_calls[0][1].get("detail"), scanning_text)

            with (
                patch("ui.controllers.library_task_runner.FileImportWorker") as mock_fw2,
                patch("ui.controllers.library_task_runner.ImportProgressDialog") as mock_dlg2,
            ):
                mock_fw2.return_value.isRunning.return_value = False
                l_runner = LibraryTaskRunner(host)
                l_runner.start_import_for_reader(entries, library_metadata_policy="prefer_file", on_loaded=lambda *_: None)
                init_status2 = mock_dlg2.call_args.kwargs.get("initial_status")
                self.assertIsNotNone(init_status2)
                self.assertNotEqual(init_status2, scanning_text)
                self.assertIn("Book Alpha.fb2", init_status2)
        finally:
            host.deleteLater()

    def test_lazy_library_import_skips_zip_open_and_supports_file_priority_fallback(self) -> None:
        from core.queue_services import can_reload_meta_from_file

        with tempfile.TemporaryDirectory() as tmp_dir:
            entries = []
            for i in range(3):
                zp = os.path.join(tmp_dir, f"lib_{i}.zip")
                with zipfile.ZipFile(zp, "w") as zf:
                    zf.writestr(f"{i}.fb2", _make_fb2_bytes(f"XML Title {i}", with_cover=True))
                entries.append(
                    {
                        "path": zp,
                        "archive_entry": f"{i}.fb2",
                        "display_name": f"lib_{i}.zip / {i}.fb2",
                        "from_library": True,
                        "library_meta": {
                            "author": "Иванов Иван",
                            "title": f"Catalog Title {i}",
                            "series": "Цикл",
                            "num": str(i + 1),
                            "genres": ["sf"],
                            "lang": "ru",
                            "author_order": "last_first",
                        },
                    }
                )

            # library_priority + lazy_library_import=True: ZERO ZIP opens during import
            worker = FileImportWorker(
                [],
                existing_keys=set(),
                explicit_entries=entries,
                library_metadata_policy="library_priority",
                lazy_library_import=True,
            )
            imported: list[dict] = []
            worker.finished_import.connect(lambda books, _c, _s: imported.extend(books))
            with patch(
                "zipfile.ZipFile",
                side_effect=AssertionError("Ленивый импорт не должен открывать ZIP-архивы"),
            ):
                worker.run()

            self.assertEqual(len(imported), 3)
            self.assertEqual([b["meta"]["title"] for b in imported], [f"Catalog Title {i}" for i in range(3)])
            for item in imported:
                self.assertIsNone(item["orig_meta"])
                self.assertTrue(item["lazy_cover_pending"])
                self.assertEqual(item["meta_source"], "library")
                self.assertEqual(item["baseline_meta"], item["meta"])
            self.assertTrue(can_reload_meta_from_file({"k0": imported[0]}, ["k0"]))

            # file_priority: MUST still open ZIPs even if lazy_library_import=True
            worker_fp = FileImportWorker(
                [],
                existing_keys=set(),
                explicit_entries=entries[:1],
                library_metadata_policy="file_priority",
                lazy_library_import=True,
            )
            imported_fp: list[dict] = []
            worker_fp.finished_import.connect(lambda books, _c, _s: imported_fp.extend(books))
            worker_fp.run()
            self.assertEqual(len(imported_fp), 1)
            self.assertEqual(imported_fp[0]["meta"]["title"], "XML Title 0")
            self.assertIsNotNone(imported_fp[0]["orig_meta"])
            self.assertIsNotNone(imported_fp[0]["cover_bytes"])

    def test_library_task_runner_serializes_preview_workers_and_coalesces_latest(self) -> None:
        from ui.controllers.library_task_runner import LibraryTaskRunner

        class _FakeWorker:
            def __init__(self, work, parent=None, cancel_event=None):
                self._work = work
                self._running = False
                self._done_cbs = []
                self._fin_cbs = []
                self.finished_task = MagicMock()
                self.finished_task.connect = self._done_cbs.append
                self.finished = MagicMock()
                self.finished.connect = self._fin_cbs.append

            def isRunning(self):
                return self._running

            def start(self):
                self._running = True
                started_workers.append(self)

            def finish(self):
                res = self._work()
                self._running = False
                for cb in list(self._done_cbs):
                    cb(res, None)
                for cb in list(self._fin_cbs):
                    cb()

            def deleteLater(self):
                pass

        started_workers: list[_FakeWorker] = []
        executed: list[int] = []
        delivered: list[int] = []
        host = MagicMock()
        host._closing = False
        host._inpx_index_worker = None
        host._lib_preview_worker = None
        host._lib_preview_workers = set()
        host._lib_preview_req_id = 0

        runner = LibraryTaskRunner(host, bg_worker_factory=lambda: _FakeWorker)
        for i in range(1, 5):
            runner.run_latest_query(
                "preview",
                lambda idx=i: (executed.append(idx) or idx),
                lambda res, _err: delivered.append(res),
                max_concurrent=2,
            )

        # При лимите max_concurrent=2 (локальный SSD) запросы #1 и #2 запускаются сразу (без блокировки
        # медленным архивом #1), а #3 и #4 схлопываются в последний (#4)
        self.assertEqual(len(started_workers), 2)
        started_workers[0].finish()
        # После завершения #1 освобождается слот и автоматически стартует последний (#4), минуя #3
        self.assertEqual(len(started_workers), 3)
        started_workers[1].finish()
        started_workers[2].finish()
        self.assertEqual(executed, [1, 2, 4])
        self.assertEqual(delivered, [4])

    def test_flibrary_preview_cancel_event_skips_annotation_after_zip_preview(self) -> None:
        cancel_ev = threading.Event()

        def _fake_zip_preview(_inpx, _row, books_dir="", cancel_event=None):
            cancel_ev.set()
            return {
                "found": True,
                "path": "/tmp/books.zip",
                "archive_entry": "1.fb2",
                "archive_size": 100,
                "annotation": "",
                "cover_bytes": b"img",
                "cover_mime": "image/jpeg",
            }

        with (
            patch("core.flibrary.books.resolve_flibrary_extra_sources", return_value={}),
            patch("core.flibrary.books.resolve_flibrary_archive_path", return_value=(None, "books")),
            patch("core.flibrary.books.load_book_preview_details", side_effect=_fake_zip_preview),
            patch("core.flibrary.books.read_flibrary_annotation") as mock_ann,
            patch("core.flibrary.books.read_flibrary_review_summary") as mock_rev,
        ):
            res = flib_books.load_flibrary_preview_details(
                "/tmp/lib.inpx",
                {"file": "1", "ext": "fb2", "folder": "books.zip"},
                cancel_event=cancel_ev,
            )

        self.assertTrue(res["found"])
        mock_ann.assert_not_called()
        mock_rev.assert_not_called()

    def test_open_zipfile_buffered_and_has_any_7z_ttl_cache(self) -> None:
        from core.flibrary import sources as flib_sources
        from core.zip_security import open_zipfile_buffered

        with tempfile.TemporaryDirectory() as tmp_dir:
            zp = os.path.join(tmp_dir, "buf.zip")
            with zipfile.ZipFile(zp, "w") as zf:
                zf.writestr("hello.txt", b"world")
            with open_zipfile_buffered(zp) as zf:
                self.assertEqual(zf.read("hello.txt"), b"world")

            flib_sources.clear_flibrary_extra_sources_cache()
            roots = [(tmp_dir, os.path.realpath(tmp_dir))]
            self.assertFalse(flib_sources.has_any_flibrary_7z_archives(roots, {}))
            with patch(
                "core.flibrary.sources.os.scandir",
                side_effect=AssertionError("Повторный вызов has_any_flibrary_7z_archives должен идти из TTL-кэша"),
            ):
                self.assertFalse(flib_sources.has_any_flibrary_7z_archives(roots, {}))
            flib_sources.clear_flibrary_extra_sources_cache()

    def test_preview_warm_zip_reuses_cd_cache_without_reopening_zipfile(self) -> None:
        from core.zip_security import clear_zip_cd_cache

        clear_zip_cd_cache()
        with tempfile.TemporaryDirectory() as tmp_dir:
            inpx_path = os.path.join(tmp_dir, "lib.inpx")
            with open(inpx_path, "wb"):
                pass
            zip_path = os.path.join(tmp_dir, "warm.zip")
            with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("1.fb2", _make_fb2_bytes("Book One", "Аннотация 1", with_cover=True))
                zf.writestr("2.fb2", _make_fb2_bytes("Book Two", "Аннотация 2", with_cover=True))

            # Холодное превью первой книги прогревает _ZIP_CD_CACHE
            r1 = load_book_preview_details(
                inpx_path, {"file": "1", "ext": "fb2", "folder": "warm.zip", "title": "Book One"}
            )
            self.assertTrue(r1["found"])
            self.assertEqual(r1["annotation"], "Аннотация 1")
            self.assertIsNotNone(r1["cover_bytes"])

            # Превью второй книги из того же архива НЕ должно переоткрывать ZIP через open_zipfile_buffered
            with (
                patch(
                    "core.zip_security.open_zipfile_buffered",
                    side_effect=AssertionError("Тёплое превью должно читать через _ZIP_CD_CACHE без open_zipfile_buffered"),
                ),
                patch(
                    "core.zip_security.store_cached_zip_dir",
                    side_effect=AssertionError("Тёплое превью не должно повторно парсить Central Directory"),
                ),
            ):
                r2 = load_book_preview_details(
                    inpx_path, {"file": "2", "ext": "fb2", "folder": "warm.zip", "title": "Book Two"}
                )
            self.assertTrue(r2["found"])
            self.assertEqual(r2["annotation"], "Аннотация 2")
            self.assertIsNotNone(r2["cover_bytes"])

            # Отменённый cancel_event должен прерывать превью до I/O
            ev = threading.Event()
            ev.set()
            r_cancel = load_book_preview_details(
                inpx_path, {"file": "2", "ext": "fb2", "folder": "warm.zip"}, cancel_event=ev
            )
            self.assertFalse(r_cancel["found"])

    def test_has_any_flibrary_7z_archives_ignores_extra_7z_files(self) -> None:
        from core.flibrary import sources as flib_sources

        with tempfile.TemporaryDirectory() as tmp_dir:
            for extra_name in (
                "annotations.7z",
                "compilations.7z",
                "lib-annotations.7z",
                "lib_compilations.7z",
            ):
                with open(os.path.join(tmp_dir, extra_name), "wb") as fh:
                    fh.write(b"7z")

            flib_sources.clear_flibrary_extra_sources_cache()
            roots = [(tmp_dir, os.path.realpath(tmp_dir))]
            self.assertFalse(
                flib_sources.has_any_flibrary_7z_archives(roots, {}),
                "Служебные annotations.7z / compilations.7z не должны включать режим has_7z",
            )

            with open(os.path.join(tmp_dir, "fb2-001.7z"), "wb") as fh:
                fh.write(b"7z")
            flib_sources.clear_flibrary_extra_sources_cache()
            self.assertTrue(flib_sources.has_any_flibrary_7z_archives(roots, {}))
            flib_sources.clear_flibrary_extra_sources_cache()

    def test_queue_hydration_worker_prioritizes_selected_and_groups_by_archive(self) -> None:
        from core.workers.import_workers import QueueHydrationWorker
        from core.zip_security import clear_zip_cd_cache

        clear_zip_cd_cache()
        with tempfile.TemporaryDirectory() as tmp_dir:
            z_a = os.path.join(tmp_dir, "a.zip")
            z_b = os.path.join(tmp_dir, "b.zip")
            with zipfile.ZipFile(z_a, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("1.fb2", _make_fb2_bytes("Book A1", "Аннотация A1", with_cover=True))
                zf.writestr("2.fb2", _make_fb2_bytes("Book A2", "Аннотация A2", with_cover=True))
                zf.writestr("3.fb2", _make_fb2_bytes("Book A3", "Аннотация A3", with_cover=True))
            with zipfile.ZipFile(z_b, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("9.fb2", _make_fb2_bytes("Book B9", "Аннотация B9", with_cover=True))

            # Специально подаём записи a.zip в обратном порядке (3, 2, 1), чтобы проверить
            # сортировку по возрастанию header_offset после прогрева _ZIP_CD_CACHE на первой записи (id_a3).
            items = [
                ("id_a3", z_a, "3.fb2"),
                ("id_b9", z_b, "9.fb2"),
                ("id_a2", z_a, "2.fb2"),
                ("id_a1", z_a, "1.fb2"),
            ]
            worker = QueueHydrationWorker(items, priority_item_id="id_b9")
            hydrated: list[tuple[str, dict | None, bytes | None, str | None]] = []
            worker.item_hydrated.connect(lambda iid, fm, cb, cm: hydrated.append((iid, fm, cb, cm)))

            worker.run()

            # Сначала выбранный id_b9, затем первый элемент a.zip (id_a3 прогревает CD-кэш),
            # а оставшиеся записи a.zip идут строго по возрастанию header_offset: id_a1 -> id_a2
            self.assertEqual([h[0] for h in hydrated], ["id_b9", "id_a3", "id_a1", "id_a2"])
            by_id = {h[0]: h for h in hydrated}
            self.assertEqual(by_id["id_a1"][1]["annotation"], "Аннотация A1")
            self.assertEqual(by_id["id_a2"][1]["annotation"], "Аннотация A2")
            self.assertEqual(by_id["id_a3"][1]["annotation"], "Аннотация A3")
            self.assertEqual(by_id["id_b9"][1]["annotation"], "Аннотация B9")
            for iid in ("id_a1", "id_a2", "id_a3", "id_b9"):
                self.assertIsNotNone(by_id[iid][2])

    def test_apply_hydrated_library_data_populates_meta_notifies_cards_and_syncs_inspector(self) -> None:
        from PyQt6.QtCore import Qt

        from ui.controllers.queue_table_menus import QueueTableMenusMixin

        host = MagicMock()
        host.files_data = {
            "id1": {
                "meta": {
                    "title": "Catalog Title",
                    "first": "Иван",
                    "last": "Иванов",
                    "mid": "",
                    "series": "",
                    "num": "",
                    "genres": ["sf"],
                    "lang": "ru",
                    "annotation": "",
                    "annotation_has_rich_xml": False,
                    "publisher": "",
                    "isbn": "",
                },
                "baseline_meta": {
                    "title": "Catalog Title",
                    "first": "Иван",
                    "last": "Иванов",
                    "mid": "",
                    "series": "",
                    "num": "",
                    "genres": ["sf"],
                    "lang": "ru",
                    "annotation": "",
                    "annotation_has_rich_xml": False,
                    "publisher": "",
                    "isbn": "",
                },
                "orig_meta": None,
                "cover_bytes": None,
                "cover_mime": None,
                "cover_modified": False,
                "lazy_cover_pending": True,
            },
            "id2": {
                "meta": {"title": "Second Book", "annotation": ""},
                "baseline_meta": {"title": "Second Book", "annotation": ""},
                "orig_meta": None,
                "cover_bytes": None,
                "cover_mime": None,
                "cover_modified": False,
                "lazy_cover_pending": True,
            },
        }
        table_item = MagicMock()
        table_item.data.side_effect = lambda role: "id1" if role == Qt.ItemDataRole.UserRole else None
        host.views.converter.table.item.return_value = table_item
        host._get_selected_visible_rows.return_value = [0]
        host._get_active_visible_rows.return_value = [0]

        file_meta_1 = {
            "title": "XML Title Should Not Overwrite Catalog",
            "annotation": "Полная аннотация из FB2",
            "annotation_has_rich_xml": True,
            "publisher": "Издательство",
            "isbn": "978-5-00000-000-1",
            "series": "Из файла",
        }
        QueueTableMenusMixin._apply_hydrated_library_data(host, "id1", file_meta_1, b"pngdata", "image/png")

        d1 = host.files_data["id1"]
        self.assertFalse(d1["lazy_cover_pending"])
        self.assertEqual(d1["meta"]["title"], "Catalog Title")
        self.assertEqual(d1["meta"]["annotation"], "Полная аннотация из FB2")
        self.assertTrue(d1["meta"]["annotation_has_rich_xml"])
        self.assertEqual(d1["meta"]["publisher"], "Издательство")
        self.assertEqual(d1["meta"]["isbn"], "978-5-00000-000-1")
        self.assertEqual(d1["meta"]["series"], "Из файла")
        self.assertEqual(d1["cover_bytes"], b"pngdata")
        self.assertEqual(d1["orig_meta"]["title"], "XML Title Should Not Overwrite Catalog")
        host.views.converter.converter_cards_model.notify_item_changed.assert_called_with("id1")
        host.render_cover_preview.assert_called_once_with(b"pngdata", False)
        host.views.converter.converter_inspector.sync_selection.assert_called_once_with([0])

        # Невыделенная строка id2 также сохраняет обложку и уведомляет модель карточек (не отбрасывается!)
        host.render_cover_preview.reset_mock()
        host.views.converter.converter_inspector.sync_selection.reset_mock()
        QueueTableMenusMixin._apply_hydrated_library_data(
            host, "id2", {"annotation": "Аннотация 2"}, b"jpgdata", "image/jpeg"
        )
        self.assertEqual(host.files_data["id2"]["cover_bytes"], b"jpgdata")
        self.assertEqual(host.files_data["id2"]["meta"]["annotation"], "Аннотация 2")
        host.views.converter.converter_cards_model.notify_item_changed.assert_called_with("id2")
        host.render_cover_preview.assert_not_called()
        host.views.converter.converter_inspector.sync_selection.assert_not_called()

    def test_queue_hydration_worker_no_duplicate_on_reenqueue_and_prioritize_in_flight(self) -> None:
        from core.workers.import_workers import QueueHydrationWorker
        from core.zip_security import clear_zip_cd_cache, read_zip_entry_from_fp

        clear_zip_cd_cache()
        with tempfile.TemporaryDirectory() as tmp_dir:
            zp = os.path.join(tmp_dir, "dedup.zip")
            with zipfile.ZipFile(zp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("1.fb2", _make_fb2_bytes("Book 1", "Аннотация 1", with_cover=True))
                zf.writestr("2.fb2", _make_fb2_bytes("Book 2", "Аннотация 2", with_cover=True))

            items = [("id1", zp, "1.fb2"), ("id2", zp, "2.fb2")]
            worker = QueueHydrationWorker(items, priority_item_id="id1")
            hydrated_ids: list[str] = []
            read_entries: list[str] = []
            worker.item_hydrated.connect(lambda iid, _fm, _cb, _cm: hydrated_ids.append(iid))

            def _spy_read(fp, meta, *args, **kwargs):
                read_entries.append(meta.filename)
                if meta.filename == "1.fb2":
                    # Повторный enqueue и prioritize для книги, находящейся в _in_flight
                    self.assertTrue(worker.enqueue(items, priority_item_id="id1"))
                    worker.prioritize("id1")
                elif meta.filename == "2.fb2":
                    # Повторный enqueue и prioritize для уже завершённой книги (_done)
                    self.assertTrue(worker.enqueue([("id1", zp, "1.fb2")], priority_item_id="id1"))
                    worker.prioritize("id1")
                return read_zip_entry_from_fp(fp, meta, *args, **kwargs)

            with patch("core.zip_security.read_zip_entry_from_fp", side_effect=_spy_read):
                worker.run()

            self.assertEqual(read_entries, ["1.fb2", "2.fb2"])
            self.assertEqual(hydrated_ids, ["id1", "id2"])

    def test_queue_hydration_worker_reuses_file_descriptor_for_same_zip(self) -> None:
        import builtins

        from core.workers.import_workers import QueueHydrationWorker
        from core.zip_security import clear_zip_cd_cache, get_cached_zip_dir

        clear_zip_cd_cache()
        with tempfile.TemporaryDirectory() as tmp_dir:
            zp = os.path.join(tmp_dir, "batch5.zip")
            with zipfile.ZipFile(zp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for i in range(1, 6):
                    zf.writestr(f"{i}.fb2", _make_fb2_bytes(f"Book {i}", f"Аннотация {i}", with_cover=True))

            norm_zp = os.path.normcase(os.path.abspath(zp))
            items = [(f"id{i}", zp, f"{i}.fb2") for i in range(1, 6)]

            # Прогон 1 (холодный кэш) и прогон 2 (тёплый кэш): оба должны открывать ZIP ровно 1 раз
            real_open = builtins.open
            for run_idx in range(2):
                open_count = 0
                cd_calls = 0

                def _spy_open(file, *args, **kwargs):
                    nonlocal open_count
                    if isinstance(file, (str, os.PathLike)):
                        try:
                            if os.path.normcase(os.path.abspath(os.fspath(file))) == norm_zp:
                                open_count += 1
                        except OSError:
                            pass
                    return real_open(file, *args, **kwargs)

                def _spy_get_cd(path):
                    nonlocal cd_calls
                    if os.path.normcase(os.path.abspath(str(path))) == norm_zp:
                        cd_calls += 1
                    return get_cached_zip_dir(path)

                worker = QueueHydrationWorker(items, priority_item_id="id1")
                hydrated: list[tuple[str, dict | None, bytes | None]] = []
                worker.item_hydrated.connect(lambda iid, fm, cb, _cm, out=hydrated: out.append((iid, fm, cb)))

                with (
                    patch("builtins.open", side_effect=_spy_open),
                    patch("core.zip_security.get_cached_zip_dir", side_effect=_spy_get_cd),
                ):
                    worker.run()

                self.assertEqual(len(hydrated), 5, f"run={run_idx}: должны гидратироваться все 5 книг")
                self.assertEqual(open_count, 1, f"run={run_idx}: 5 книг из одного ZIP должны открывать файл 1 раз")
                self.assertEqual(cd_calls, 1, f"run={run_idx}: get_cached_zip_dir должен вызываться 1 раз на архив")

    def test_queue_hydration_worker_no_io_while_holding_lock(self) -> None:
        from core.workers.import_workers import QueueHydrationWorker
        from core.zip_security import clear_zip_cd_cache, get_cached_zip_dir

        clear_zip_cd_cache()
        with tempfile.TemporaryDirectory() as tmp_dir:
            zp = os.path.join(tmp_dir, "lockcheck.zip")
            with zipfile.ZipFile(zp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for i in range(1, 4):
                    zf.writestr(f"{i}.fb2", _make_fb2_bytes(f"Book {i}", f"Аннотация {i}", with_cover=True))

            items = [(f"id{i}", zp, f"{i}.fb2") for i in range(3, 0, -1)]
            worker = QueueHydrationWorker(items, priority_item_id="id3")
            hydrated_ids: list[str] = []
            worker.item_hydrated.connect(lambda iid, _fm, _cb, _cm: hydrated_ids.append(iid))

            real_stat = os.stat
            lock_held_on_io: list[str] = []

            def _spy_get_cd(path):
                if worker._lock.locked():
                    lock_held_on_io.append("get_cached_zip_dir")
                return get_cached_zip_dir(path)

            def _spy_stat(path, *args, **kwargs):
                if worker._lock.locked():
                    lock_held_on_io.append("os.stat")
                return real_stat(path, *args, **kwargs)

            with (
                patch("core.zip_security.get_cached_zip_dir", side_effect=_spy_get_cd),
                patch("os.stat", side_effect=_spy_stat),
            ):
                worker.run()

            self.assertEqual(hydrated_ids, ["id3", "id1", "id2"])
            self.assertEqual(
                lock_held_on_io,
                [],
                "get_cached_zip_dir и os.stat не должны вызываться при удержании worker._lock",
            )

    def test_library_preview_network_path_limits_to_single_worker_and_pauses_hydration(self) -> None:
        from ui.controllers.library_task_runner import LibraryTaskRunner

        class _FakeWorker:
            def __init__(self, work, parent=None, cancel_event=None):
                self._work = work
                self._running = False
                self._done_cbs = []
                self._fin_cbs = []
                self.finished_task = MagicMock()
                self.finished_task.connect = self._done_cbs.append
                self.finished = MagicMock()
                self.finished.connect = self._fin_cbs.append

            def isRunning(self):
                return self._running

            def start(self):
                self._running = True
                started_workers.append(self)

            def finish(self):
                res = self._work()
                self._running = False
                for cb in list(self._done_cbs):
                    cb(res, None)
                for cb in list(self._fin_cbs):
                    cb()

            def deleteLater(self):
                pass

        started_workers: list[_FakeWorker] = []
        hydration_events: list[str] = []

        class _FakeHydration:
            def pause_for_preview(self):
                hydration_events.append("pause")

            def resume_from_preview(self):
                hydration_events.append("resume")

        class _HostStub(LibraryController):
            def __init__(self):
                self._closing = False
                self._inpx_index_worker = None
                self._lib_preview_worker = None
                self._lib_preview_workers = set()
                self._lib_preview_req_id = 0
                self._lib_preview_timer = MagicMock()
                self._lib_preview_timer.isActive.return_value = False
                self._hydration_worker = _FakeHydration()
                self._runner = LibraryTaskRunner(self, bg_worker_factory=lambda: _FakeWorker)
                self.applied: list[tuple[int, dict, dict]] = []

            def _get_active_inpx_path(self):
                return "/Volumes/NAS/lib.inpx"

            def _get_active_inpx_books_dir(self):
                return ""

            def _get_active_inpx_source(self):
                return None

            def _get_library_task_runner(self):
                return self._runner

            def _get_library_index(self):
                return MagicMock()

            def _libv(self, name):
                return None

            def _apply_book_preview_result(self, req_id, book, details):
                self.applied.append((req_id, book, details))

        host = _HostStub()
        books = [
            {"file": str(i), "ext": "fb2", "folder": f"arch{i}.zip", "title": f"Book {i}"}
            for i in range(1, 5)
        ]

        with (
            patch("sys.platform", "darwin"),
            patch("ui.controllers.library_controller.os.path.isfile", return_value=True),
            patch(
                "ui.controllers.library_controller.load_book_preview_details",
                side_effect=lambda _p, b, **_kw: {"found": True, "annotation": f"Ann {b['file']}", "cover_bytes": b"img"},
            ) as mock_preview,
        ):
            # Сетевой debounce >= 300 мс (320 мс)
            host._schedule_book_details_load(books[0])
            host._lib_preview_timer.start.assert_called_once()
            debounce_ms = host._lib_preview_timer.start.call_args.args[0]
            self.assertGreaterEqual(debounce_ms, 300)
            self.assertLessEqual(debounce_ms, 350)

            # 4 быстрых запроса по сетевому пути: одновременно работает строго <= 1 воркер, новые схлопываются в _pending_preview
            for bk in books:
                host._load_book_details_async(bk)

            self.assertEqual(len(started_workers), 1, "На сетевом томе (/Volumes/...) должен работать максимум 1 воркер превью")
            self.assertIsNotNone(host._runner._pending_preview)
            self.assertIn("pause", hydration_events)
            self.assertNotIn("resume", hydration_events)

            # Завершаем #1 -> запускается только последний (#4), минуя #2 и #3
            started_workers[0].finish()
            self.assertEqual(len(started_workers), 2)
            self.assertNotIn("resume", hydration_events)

            started_workers[1].finish()
            self.assertEqual(mock_preview.call_count, 2)
            self.assertEqual([call.args[1]["file"] for call in mock_preview.call_args_list], ["1", "4"])
            self.assertEqual(len(host.applied), 1)
            self.assertEqual(host.applied[0][2]["annotation"], "Ann 4")
            self.assertEqual(hydration_events[-1], "resume")

    def test_library_preview_lru_cache_returns_instantly_without_reloading(self) -> None:
        from ui.controllers.library_task_runner import LibraryTaskRunner

        class _SyncWorker:
            def __init__(self, work, parent=None, cancel_event=None):
                self._work = work
                self._done_cbs = []
                self._fin_cbs = []
                self.finished_task = MagicMock()
                self.finished_task.connect = self._done_cbs.append
                self.finished = MagicMock()
                self.finished.connect = self._fin_cbs.append

            def isRunning(self):
                return False

            def start(self):
                res = self._work()
                for cb in list(self._done_cbs):
                    cb(res, None)
                for cb in list(self._fin_cbs):
                    cb()

            def deleteLater(self):
                pass

        cover_label = MagicMock()
        debounce_timer = MagicMock()
        debounce_timer.isActive.return_value = False

        with tempfile.TemporaryDirectory() as tmp_dir:
            inpx_path = os.path.join(tmp_dir, "lib.inpx")
            with open(inpx_path, "wb"):
                pass

            class _HostStub(LibraryController):
                def __init__(self):
                    self._closing = False
                    self._inpx_index_worker = None
                    self._lib_preview_worker = None
                    self._lib_preview_workers = set()
                    self._lib_preview_req_id = 0
                    self._lib_preview_timer = debounce_timer
                    self._runner = LibraryTaskRunner(self, bg_worker_factory=lambda: _SyncWorker)
                    self.applied: list[tuple[int, dict, dict]] = []

                def _get_active_inpx_path(self):
                    return inpx_path

                def _get_active_inpx_books_dir(self):
                    return ""

                def _get_active_inpx_source(self):
                    return None

                def _get_library_task_runner(self):
                    return self._runner

                def _get_library_index(self):
                    return MagicMock()

                def _libv(self, name):
                    return cover_label if name == "lib_book_cover" else None

                def _apply_book_preview_result(self, req_id, book, details):
                    self.applied.append((req_id, book, details))

            host = _HostStub()
            book = {"file": "42", "ext": "fb2", "folder": "arch1.zip", "title": "Cached Book"}
            preview_payload = {"found": True, "annotation": "Кэшированная аннотация", "cover_bytes": b"png"}

            with patch(
                "ui.controllers.library_controller.load_book_preview_details",
                return_value=preview_payload,
            ) as mock_preview:
                # Первое открытие заполняет LRU-кэш
                host._load_book_details_async(book)
                self.assertEqual(mock_preview.call_count, 1)
                self.assertEqual(len(host.applied), 1)

                # Повторный выбор через _schedule_book_details_load: синхронно из кэша, без таймера и мигания «Загрузка...»
                cover_label.reset_mock()
                debounce_timer.reset_mock()
                host._schedule_book_details_load(book)

                self.assertEqual(mock_preview.call_count, 1, "Повторный выбор из LRU-кэша не должен вызывать load_book_preview_details")
                debounce_timer.start.assert_not_called()
                cover_label.setText.assert_not_called()
                self.assertEqual(len(host.applied), 2)
                self.assertEqual(host.applied[1][2]["annotation"], "Кэшированная аннотация")
                self.assertEqual(host.applied[1][2]["cover_bytes"], b"png")

                # После сброса кэша (смена/переиндексация источника) загрузка снова обращается к load_book_preview_details
                host._clear_preview_cache()
                host._load_book_details_async(book)
                self.assertEqual(mock_preview.call_count, 2)

    def test_load_book_preview_details_checks_cancel_event_around_zip_open(self) -> None:
        from core.zip_security import clear_zip_cd_cache, open_zipfile_buffered_pair

        clear_zip_cd_cache()
        with tempfile.TemporaryDirectory() as tmp_dir:
            inpx_path = os.path.join(tmp_dir, "lib.inpx")
            with open(inpx_path, "wb"):
                pass
            zip_path = os.path.join(tmp_dir, "slow.zip")
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr("99.fb2", _make_fb2_bytes("Slow Book", "Ann", with_cover=True))

            cancel_ev = threading.Event()

            def _open_and_cancel(path, *args, **kwargs):
                pair = open_zipfile_buffered_pair(path, *args, **kwargs)
                cancel_ev.set()
                return pair

            with (
                patch("core.inpx_parser.open_zipfile_buffered_pair", side_effect=_open_and_cancel),
                patch("core.inpx_parser.load_book_xml") as mock_load_xml,
            ):
                res = load_book_preview_details(
                    inpx_path,
                    {"file": "99", "ext": "fb2", "folder": "slow.zip"},
                    cancel_event=cancel_ev,
                )

            self.assertFalse(res["found"])
            mock_load_xml.assert_not_called()

    def test_queue_hydration_worker_pauses_before_next_network_archive_during_preview(self) -> None:
        from core.workers.import_workers import QueueHydrationWorker
        from core.zip_security import clear_zip_cd_cache

        clear_zip_cd_cache()
        with tempfile.TemporaryDirectory() as tmp_dir:
            z1 = os.path.join(tmp_dir, "n1.zip")
            z2 = os.path.join(tmp_dir, "n2.zip")
            with zipfile.ZipFile(z1, "w") as zf:
                zf.writestr("1.fb2", _make_fb2_bytes("Net 1", with_cover=True))
            with zipfile.ZipFile(z2, "w") as zf:
                zf.writestr("2.fb2", _make_fb2_bytes("Net 2", with_cover=True))

            worker = QueueHydrationWorker([("id1", z1, "1.fb2"), ("id2", z2, "2.fb2")])
            hydrated: list[str] = []
            first_done = threading.Event()

            def _on_item(iid, _fm, _cb, _cm):
                hydrated.append(iid)
                if iid == "id1":
                    worker.pause_for_preview()
                    first_done.set()

            from PyQt6.QtCore import Qt

            worker.item_hydrated.connect(_on_item, Qt.ConnectionType.DirectConnection)

            with patch("core.workers.import_workers._is_network_or_external_path", return_value=True):
                t = threading.Thread(target=worker.run, daemon=True)
                t.start()
                self.assertTrue(first_done.wait(timeout=3.0))
                # Пока превью активно, второй сетевой архив не открывается
                t.join(timeout=0.15)
                self.assertTrue(t.is_alive())
                self.assertEqual(hydrated, ["id1"])
                # После завершения превью гидратация немедленно продолжает работу
                worker.resume_from_preview()
                t.join(timeout=3.0)
                self.assertFalse(t.is_alive())
                self.assertEqual(hydrated, ["id1", "id2"])

    def test_inpx_resolve_and_import_and_hydration_propagate_real_file_size(self) -> None:
        from PyQt6.QtCore import Qt

        from core.workers.import_workers import QueueHydrationWorker
        from core.zip_security import clear_zip_cd_cache
        from ui.controllers.queue_table_menus import QueueTableMenusMixin

        clear_zip_cd_cache()
        with tempfile.TemporaryDirectory() as tmp_dir:
            inpx_path = os.path.join(tmp_dir, "lib.inpx")
            with open(inpx_path, "wb"):
                pass
            zip_path = os.path.join(tmp_dir, "arch.zip")
            xml1 = _make_fb2_bytes("Book With Size", "Аннотация 1")
            xml2 = _make_fb2_bytes("Book Without INPX Size", "Аннотация 2")
            with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("141934.fb2", xml1)
                zf.writestr("141935.fb2", xml2)

            rows = [
                {
                    "title": "Book With Size",
                    "author": "Иванов Иван",
                    "file": "141934",
                    "ext": "fb2",
                    "folder": "arch.zip",
                    "size": "1258291",
                },
                {
                    "title": "Book Without INPX Size",
                    "author": "Петров Пётр",
                    "file": "141935",
                    "ext": "fb2",
                    "folder": "arch.zip",
                    "size": "",
                },
            ]
            resolved, missing = resolve_book_sources(inpx_path, rows, verify_zip_entry=False)
            self.assertEqual(missing, [])
            self.assertEqual(resolved[0]["file_size"], 1258291)
            self.assertIsNone(resolved[1]["file_size"])

            # 1. Ленивый импорт сохраняет file_size из INPX без открытия ZIP
            for idx, entry in enumerate(resolved):
                entry["library_meta"] = {
                    "author": rows[idx]["author"],
                    "title": rows[idx]["title"],
                    "series": "",
                    "num": "",
                    "genres": [],
                    "lang": "ru",
                    "author_order": "last_first",
                }
            lazy_worker = FileImportWorker(
                [],
                existing_keys=set(),
                explicit_entries=resolved,
                library_metadata_policy="library_priority",
                lazy_library_import=True,
            )
            lazy_books: list[dict] = []
            lazy_worker.finished_import.connect(lambda books, _c, _s: lazy_books.extend(books))
            lazy_worker.run()
            self.assertEqual(lazy_books[0]["file_size"], 1258291)
            self.assertIsNone(lazy_books[1]["file_size"])

            # 2. Гидратация заполняет file_size из len(xml_bytes) для книги без INPX size
            hyd_worker = QueueHydrationWorker([("id2", zip_path, "141935.fb2")])
            hydrated: list[tuple[str, dict | None, bytes | None, str | None]] = []
            hyd_worker.item_hydrated.connect(lambda iid, fm, cb, cm: hydrated.append((iid, fm, cb, cm)))
            hyd_worker.run()
            self.assertEqual(len(hydrated), 1)
            self.assertEqual(hydrated[0][1]["_hydrated_file_size"], len(xml2))

            host = MagicMock()
            host.files_data = {"id2": lazy_books[1]}
            table_item = MagicMock()
            table_item.data.side_effect = lambda role: "id2" if role == Qt.ItemDataRole.UserRole else None
            host.views.converter.table.item.return_value = table_item
            host._get_selected_visible_rows.return_value = [0]
            host._get_active_visible_rows.return_value = [0]

            QueueTableMenusMixin._apply_hydrated_library_data(host, *hydrated[0])
            self.assertEqual(host.files_data["id2"]["file_size"], len(xml2))
            self.assertNotIn("_hydrated_file_size", host.files_data["id2"]["orig_meta"])

            # 3. Неленивый импорт: сохраняет INPX size и подставляет len(xml_bytes), если size не задан
            eager_worker = FileImportWorker(
                [],
                existing_keys=set(),
                explicit_entries=resolved,
                library_metadata_policy="file_priority",
                lazy_library_import=False,
            )
            eager_books: list[dict] = []
            eager_worker.finished_import.connect(lambda books, _c, _s: eager_books.extend(books))
            eager_worker.run()
            self.assertEqual(eager_books[0]["file_size"], 1258291)
            self.assertEqual(eager_books[1]["file_size"], len(xml2))


if __name__ == "__main__":
    unittest.main()
