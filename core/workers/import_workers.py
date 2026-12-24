"""Фоновые воркеры импорта книг и индексации локальных INPX-библиотек."""

import copy
import os
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, as_completed

from PyQt6.QtCore import QThread, pyqtSignal

from core.fb2_processor import (
    DEFAULT_LIBRARY_METADATA_POLICY,
    collect_book_paths,
    copy_meta_dict,
    detect_source_format,
    extract_cover_from_fb2,
    iter_fb2_from_file,
    load_book_xml,
    merge_library_metadata,
    normalize_library_metadata_policy,
    parse_metadata,
    quick_check_fb2,
)
from core.logger import get_logger

logger = get_logger("workers")

MAX_OPEN_ZIPS = 16
_PROGRESS_BATCH_COUNT = 8
_PROGRESS_BATCH_INTERVAL_S = 0.1


def _import_max_workers() -> int:
    return max(1, min(4, os.cpu_count() or 2))


class FileImportWorker(QThread):
    """Фоновый поток сканирования папок/архивов и разбора метаданных FB2 без хранения сырого XML в памяти."""

    progress = pyqtSignal(int, int, str)
    finished_import = pyqtSignal(list, bool, list)

    def __init__(
        self,
        filepaths,
        existing_keys=None,
        parent=None,
        explicit_entries=None,
        library_metadata_policy=DEFAULT_LIBRARY_METADATA_POLICY,
        pdf_import_mode="auto",
    ):
        super().__init__(parent)
        self.filepaths = list(filepaths or [])
        self.explicit_entries = list(explicit_entries or [])
        self.existing_keys = set(existing_keys or ())
        self.library_metadata_policy = normalize_library_metadata_policy(library_metadata_policy)
        self.pdf_import_mode = str(pdf_import_mode or "auto").strip().lower() or "auto"
        self.skipped_files = []

    def _build_book_entry(
        self,
        path,
        archive_entry,
        source_key,
        display_name,
        xml_bytes,
        from_library=False,
        library_meta=None,
    ):
        from core.fb2.xml_io import _parse_fb2_root_with_validity

        root, xml_valid_strict = _parse_fb2_root_with_validity(xml_bytes)
        file_meta = parse_metadata(xml_bytes, root=root)
        lib_meta_copy = copy.deepcopy(library_meta) if isinstance(library_meta, dict) and library_meta else None
        if lib_meta_copy:
            meta = merge_library_metadata(
                file_meta,
                lib_meta_copy,
                policy=self.library_metadata_policy,
            )
            meta_source = "library" if meta != file_meta else "file"
        else:
            meta = copy_meta_dict(file_meta)
            meta_source = "file"
        cover_bytes, cover_mime = extract_cover_from_fb2(xml_bytes, root=root)
        warnings = quick_check_fb2(
            xml_bytes,
            meta=meta,
            cover_bytes=cover_bytes,
            xml_valid_strict=xml_valid_strict,
        )
        src_fmt = detect_source_format(path, archive_entry)
        entry = {
            "path": path,
            "archive_entry": archive_entry,
            "source_key": source_key,
            "display_name": display_name,
            "source_format": src_fmt,
            "from_library": bool(from_library),
            "meta": meta,
            "orig_meta": copy_meta_dict(file_meta),
            "baseline_meta": copy_meta_dict(meta),
            "library_meta": lib_meta_copy,
            "meta_source": meta_source,
            "orig_cover_bytes": cover_bytes,
            "orig_cover_mime": cover_mime,
            "cover_bytes": cover_bytes,
            "cover_mime": cover_mime,
            "cover_modified": False,
            "warnings": warnings,
        }
        if src_fmt == "PDF":
            entry["is_comic"] = False
        return entry

    def _build_comic_book_entry(
        self,
        path,
        source_key,
        display_name,
        from_library=False,
        library_meta=None,
    ):
        from core.comic_importer import inspect_comic

        info = inspect_comic(path)
        file_meta = info["meta"]
        lib_meta_copy = copy.deepcopy(library_meta) if isinstance(library_meta, dict) and library_meta else None
        if lib_meta_copy:
            meta = merge_library_metadata(
                file_meta,
                lib_meta_copy,
                policy=self.library_metadata_policy,
            )
            meta_source = "library" if meta != file_meta else "file"
        else:
            meta = copy_meta_dict(file_meta)
            meta_source = "file"
        cover_bytes = info.get("cover_bytes")
        cover_mime = info.get("cover_mime")
        src_fmt = detect_source_format(path) or str(info.get("source_format") or "CBZ")
        return {
            "path": path,
            "archive_entry": None,
            "source_key": source_key,
            "display_name": display_name,
            "source_format": src_fmt,
            "is_comic": True,
            "comic_manga": str(info.get("manga") or ""),
            "page_count": int(info.get("page_count", 0) or 0),
            "from_library": bool(from_library),
            "meta": meta,
            "orig_meta": copy_meta_dict(file_meta),
            "baseline_meta": copy_meta_dict(meta),
            "library_meta": lib_meta_copy,
            "meta_source": meta_source,
            "orig_cover_bytes": cover_bytes,
            "orig_cover_mime": cover_mime,
            "cover_bytes": cover_bytes,
            "cover_mime": cover_mime,
            "cover_modified": False,
            "warnings": list(info.get("warnings") or ()),
        }

    def _run_explicit_entries(self, seen_keys: set[str], is_comic_source_file):
        import zipfile

        from core.fb2.xml_io import _read_zip_entry_limited

        total = len(self.explicit_entries)
        cancelled = False
        tasks: list[tuple[int, dict, str, str | None, str, str]] = []
        skipped_pre = 0
        for idx, item in enumerate(self.explicit_entries):
            if self.isInterruptionRequested():
                cancelled = True
                break
            path = item.get("path") or ""
            archive_entry = item.get("archive_entry")
            display_name = item.get("display_name") or os.path.basename(path)
            source_key = f"{path}::{archive_entry}" if archive_entry else os.path.abspath(path)
            if source_key in seen_keys:
                skipped_pre += 1
                continue
            seen_keys.add(source_key)
            tasks.append((idx, item, path, archive_entry, display_name, source_key))

        if cancelled or not tasks:
            if total > 0 and skipped_pre > 0 and not cancelled:
                self.progress.emit(total, total, "")
            return [], [], cancelled

        worker_count = min(_import_max_workers(), len(tasks))
        per_thread_max_zips = max(1, MAX_OPEN_ZIPS // worker_count)

        tls = threading.local()
        all_zip_caches: list[OrderedDict] = []
        cache_lock = threading.Lock()

        def _get_thread_zips() -> OrderedDict:
            zmap = getattr(tls, "open_zips", None)
            if zmap is None:
                zmap = OrderedDict()
                tls.open_zips = zmap
                with cache_lock:
                    all_zip_caches.append(zmap)
            return zmap

        def _process_explicit(task):
            idx, item, path, archive_entry, display_name, source_key = task
            if self.isInterruptionRequested():
                return idx, display_name, None, None, True
            if archive_entry is None and is_comic_source_file(path, pdf_mode=self.pdf_import_mode):
                try:
                    entry = self._build_comic_book_entry(
                        path,
                        source_key,
                        display_name,
                        from_library=bool(item.get("from_library", False)),
                        library_meta=item.get("library_meta"),
                    )
                    return idx, display_name, entry, None, False
                except Exception as e:
                    logger.warning("Не удалось импортировать комикс %s: %s", display_name, e)
                    return idx, display_name, None, {"name": display_name, "reason": "parse_error", "detail": str(e)}, False

            xml_bytes = None
            err_detail = ""
            if archive_entry is not None and path and os.path.isfile(path):
                try:
                    open_zips = _get_thread_zips()
                    zf = open_zips.get(path)
                    if zf is not None:
                        open_zips.move_to_end(path)
                    else:
                        while len(open_zips) >= per_thread_max_zips:
                            _, old_zf = open_zips.popitem(last=False)
                            try:
                                old_zf.close()
                            except (OSError, ValueError):
                                pass
                        zf = zipfile.ZipFile(path, "r")
                        open_zips[path] = zf
                    xml_bytes = _read_zip_entry_limited(zf, archive_entry)
                    if xml_bytes and str(archive_entry).lower().endswith(".fb3"):
                        from core.fb3_importer import fb3_bytes_to_fb2_bytes

                        xml_bytes = fb3_bytes_to_fb2_bytes(xml_bytes, source_name=os.path.basename(archive_entry))
                except Exception as e:
                    logger.warning("Не удалось прочитать исходный FB2 %s (%s): %s", path, archive_entry, e)
                    xml_bytes = None
                    err_detail = str(e)
            else:
                xml_bytes = load_book_xml(path, archive_entry)
            if not xml_bytes:
                return idx, display_name, None, {"name": display_name, "reason": "parse_error", "detail": err_detail}, False
            entry = self._build_book_entry(
                path,
                archive_entry,
                source_key,
                display_name,
                xml_bytes,
                from_library=bool(item.get("from_library", False)),
                library_meta=item.get("library_meta"),
            )
            return idx, display_name, entry, None, False

        results_by_idx: dict[int, tuple[dict | None, dict | None]] = {}
        completed = skipped_pre
        since_emit = 0
        last_emit = time.monotonic()
        last_name = ""

        executor = ThreadPoolExecutor(max_workers=worker_count)
        try:
            futures = [executor.submit(_process_explicit, t) for t in tasks]
            for fut in as_completed(futures):
                if self.isInterruptionRequested():
                    cancelled = True
                    for pending in futures:
                        pending.cancel()
                    break
                idx, display_name, entry, skip_rec, was_cancelled = fut.result()
                if was_cancelled:
                    cancelled = True
                    for pending in futures:
                        pending.cancel()
                    break
                results_by_idx[idx] = (entry, skip_rec)
                completed += 1
                since_emit += 1
                last_name = display_name
                now = time.monotonic()
                if (
                    since_emit >= _PROGRESS_BATCH_COUNT
                    or (now - last_emit) >= _PROGRESS_BATCH_INTERVAL_S
                    or completed >= total
                ):
                    self.progress.emit(completed, total, last_name)
                    since_emit = 0
                    last_emit = now
        finally:
            executor.shutdown(wait=True, cancel_futures=True)
            for zmap in all_zip_caches:
                for zf in zmap.values():
                    try:
                        zf.close()
                    except (OSError, ValueError):
                        pass
                zmap.clear()

        imported: list[dict] = []
        skipped: list[dict] = []
        for idx in sorted(results_by_idx.keys()):
            entry, skip_rec = results_by_idx[idx]
            if entry is not None:
                imported.append(entry)
            if skip_rec is not None:
                skipped.append(skip_rec)
        return imported, skipped, cancelled

    def _run_filepaths(self, seen_keys: set[str], is_comic_source_file):
        from core.epub_importer import EpubDrmError
        from core.fb3_importer import Fb3DrmError
        from core.mobi_importer import MobiDrmError

        resolved_paths = collect_book_paths(self.filepaths)
        total = len(resolved_paths)
        cancelled = False

        # Pre-submit deduplication of identical absolute paths while preserving order
        tasks: list[tuple[int, str]] = []
        seen_paths: set[str] = set()
        skipped_pre = 0
        for idx, path in enumerate(resolved_paths):
            if self.isInterruptionRequested():
                cancelled = True
                break
            abs_p = os.path.abspath(path)
            if abs_p in seen_paths or abs_p in seen_keys:
                skipped_pre += 1
                continue
            seen_paths.add(abs_p)
            tasks.append((idx, path))

        if cancelled or not tasks:
            if total > 0 and skipped_pre > 0 and not cancelled:
                self.progress.emit(total, total, "")
            return [], [], cancelled

        def _process_path(task: tuple[int, str]):
            idx, path = task
            base_name = os.path.basename(path)
            if self.isInterruptionRequested():
                return idx, base_name, [], [], True
            local_entries: list[dict] = []
            local_skipped: list[dict] = []
            if is_comic_source_file(path, pdf_mode=self.pdf_import_mode):
                source_key = os.path.abspath(path)
                try:
                    entry = self._build_comic_book_entry(path, source_key, base_name)
                    local_entries.append(entry)
                except Exception as e:
                    logger.warning("Не удалось импортировать комикс %s: %s", base_name, e)
                    local_skipped.append({"name": base_name, "reason": "parse_error", "detail": str(e)})
                return idx, base_name, local_entries, local_skipped, False

            yielded_any = False
            had_error = False
            local_cancelled = False

            def _on_item_error(name, code, detail, _base=base_name):
                nonlocal had_error
                had_error = True
                local_skipped.append(
                    {
                        "name": name or _base,
                        "reason": code or "parse_error",
                        "detail": str(detail or ""),
                    }
                )

            try:
                for source_key, archive_entry, display_name, xml_bytes in iter_fb2_from_file(
                    path, on_error=_on_item_error
                ):
                    if self.isInterruptionRequested():
                        local_cancelled = True
                        break
                    yielded_any = True
                    if not xml_bytes:
                        continue
                    local_entries.append(
                        self._build_book_entry(path, archive_entry, source_key, display_name, xml_bytes)
                    )
            except (EpubDrmError, MobiDrmError, Fb3DrmError) as e:
                had_error = True
                logger.warning("Пропущена DRM-защищённая книга %s: %s", base_name, e)
                local_skipped.append({"name": base_name, "reason": "drm", "detail": str(e)})
            except Exception as e:
                had_error = True
                logger.warning("Не удалось импортировать файл %s: %s", base_name, e)
                local_skipped.append({"name": base_name, "reason": "parse_error", "detail": str(e)})
            if not local_cancelled and not yielded_any and not had_error:
                local_skipped.append({"name": base_name, "reason": "parse_error", "detail": ""})
            return idx, base_name, local_entries, local_skipped, local_cancelled

        results_by_idx: dict[int, tuple[list[dict], list[dict]]] = {}
        completed = skipped_pre
        since_emit = 0
        last_emit = time.monotonic()
        last_name = ""

        executor = ThreadPoolExecutor(max_workers=min(_import_max_workers(), len(tasks)))
        try:
            futures = [executor.submit(_process_path, t) for t in tasks]
            for fut in as_completed(futures):
                if self.isInterruptionRequested():
                    cancelled = True
                    for pending in futures:
                        pending.cancel()
                    break
                idx, base_name, local_entries, local_skipped, local_cancelled = fut.result()
                if local_cancelled:
                    cancelled = True
                    for pending in futures:
                        pending.cancel()
                    break
                results_by_idx[idx] = (local_entries, local_skipped)
                completed += 1
                since_emit += 1
                last_name = base_name
                now = time.monotonic()
                if (
                    since_emit >= _PROGRESS_BATCH_COUNT
                    or (now - last_emit) >= _PROGRESS_BATCH_INTERVAL_S
                    or completed >= total
                ):
                    self.progress.emit(completed, total, last_name)
                    since_emit = 0
                    last_emit = now
        finally:
            executor.shutdown(wait=True, cancel_futures=True)

        imported: list[dict] = []
        skipped: list[dict] = []
        for idx in sorted(results_by_idx.keys()):
            local_entries, local_skipped = results_by_idx[idx]
            for entry in local_entries:
                sk = entry.get("source_key")
                if sk in seen_keys:
                    continue
                seen_keys.add(sk)
                imported.append(entry)
            skipped.extend(local_skipped)
        return imported, skipped, cancelled

    def run(self):
        seen_keys = set(self.existing_keys)
        from core.pdf_text_importer import is_comic_source_file

        if self.explicit_entries:
            imported, skipped, cancelled = self._run_explicit_entries(seen_keys, is_comic_source_file)
        else:
            imported, skipped, cancelled = self._run_filepaths(seen_keys, is_comic_source_file)

        self.skipped_files = list(skipped)
        self.finished_import.emit(imported, cancelled, skipped)


class InpxIndexWorker(QThread):
    """Фоновый поток индексации локального INPX-файла в SQLite FTS5."""

    progress = pyqtSignal(int, int, str)
    finished_index = pyqtSignal(bool, object, bool)

    def __init__(self, db_path, inpx_path, parent=None, *, compilations_path="", seven_zip_path=""):
        super().__init__(parent)
        self.db_path = db_path
        self.inpx_path = inpx_path
        self.compilations_path = str(compilations_path or "").strip()
        self.seven_zip_path = str(seven_zip_path or "").strip()
        self._cancel_event = threading.Event()

    def cancel(self):
        self._cancel_event.set()
        self.requestInterruption()

    def run(self):
        from core.inpx_library import InpxLibraryIndex

        index = None
        try:
            index = InpxLibraryIndex(self.db_path)
            info = index.build_index(
                self.inpx_path,
                progress_callback=lambda cur, tot, name: self.progress.emit(cur, tot, name),
                cancel_event=self._cancel_event,
                compilations_path=self.compilations_path,
                seven_zip_path=self.seven_zip_path,
            )
            self.finished_index.emit(True, info, False)
        except InterruptedError:
            self.finished_index.emit(False, "", True)
        except Exception as e:
            logger.exception("Ошибка индексации INPX (%s): %s", self.inpx_path, e)
            self.finished_index.emit(False, str(e), False)
        finally:
            if index is not None:
                index.close()
