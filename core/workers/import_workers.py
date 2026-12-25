"""Фоновые воркеры импорта книг и индексации локальных INPX-библиотек."""

import copy
import os
import sys
import threading
import time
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
from core.logger import debug_event, get_logger, trace_action

logger = get_logger("workers")

MAX_OPEN_ZIPS = 16
_PROGRESS_BATCH_COUNT = 8
_PROGRESS_BATCH_INTERVAL_S = 0.1


def _import_max_workers() -> int:
    return max(1, min(4, os.cpu_count() or 2))


def _is_network_or_external_path(path: str) -> bool:
    """Определяет сетевые (SMB/AFP/NFS/UNC) и внешние тома, где параллельные потоки вызывают thrashing HDD."""
    raw = str(path or "").strip()
    if not raw:
        return False
    if raw.startswith(("\\\\", "//")):
        return True
    abs_p = os.path.abspath(raw)
    if sys.platform == "darwin":
        return abs_p.startswith(("/Volumes/", "/Network/"))
    if os.name != "nt":
        return abs_p.startswith(("/mnt/", "/media/", "/run/media/", "/net/"))
    return False


def _has_network_or_external_paths(paths) -> bool:
    return any(_is_network_or_external_path(p) for p in paths if p)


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
        lazy_library_import=False,
    ):
        super().__init__(parent)
        self.filepaths = list(filepaths or [])
        self.explicit_entries = list(explicit_entries or [])
        self.existing_keys = set(existing_keys or ())
        self.library_metadata_policy = normalize_library_metadata_policy(library_metadata_policy)
        self.pdf_import_mode = str(pdf_import_mode or "auto").strip().lower() or "auto"
        self.lazy_library_import = bool(lazy_library_import)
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
        file_size=None,
    ):
        from core.fb2.xml_io import _parse_fb2_root_with_validity

        t0 = time.perf_counter() if logger.isEnabledFor(10) else 0.0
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
        eff_file_size = None
        if isinstance(file_size, (int, float)) and file_size > 0:
            eff_file_size = int(file_size)
        elif archive_entry:
            eff_file_size = len(xml_bytes) if xml_bytes else None
        else:
            if path:
                try:
                    st_size = os.path.getsize(path)
                    if st_size > 0:
                        eff_file_size = int(st_size)
                except OSError:
                    eff_file_size = None
            if eff_file_size is None and xml_bytes:
                eff_file_size = len(xml_bytes)
        entry = {
            "path": path,
            "archive_entry": archive_entry,
            "source_key": source_key,
            "display_name": display_name,
            "source_format": src_fmt,
            "file_size": eff_file_size,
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
        if t0:
            debug_event(
                logger,
                "import.parse_book",
                file=display_name,
                format=src_fmt,
                xml_bytes=len(xml_bytes),
                cover_bytes=len(cover_bytes) if cover_bytes else 0,
                meta_source=meta_source,
                warnings=len(warnings),
                duration_ms=(time.perf_counter() - t0) * 1000.0,
            )
        return entry

    def _build_comic_book_entry(
        self,
        path,
        source_key,
        display_name,
        from_library=False,
        library_meta=None,
        file_size=None,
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
        eff_file_size = None
        if isinstance(file_size, (int, float)) and file_size > 0:
            eff_file_size = int(file_size)
        elif path:
            try:
                st_size = os.path.getsize(path)
                if st_size > 0:
                    eff_file_size = int(st_size)
            except OSError:
                eff_file_size = None
        return {
            "path": path,
            "archive_entry": None,
            "source_key": source_key,
            "display_name": display_name,
            "source_format": src_fmt,
            "file_size": eff_file_size,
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

    def _is_lazy_library_eligible(
        self,
        item: dict,
        path: str,
        archive_entry: str | None,
        is_comic_source_file,
    ) -> bool:
        if not self.lazy_library_import or self.library_metadata_policy != "library_priority":
            return False
        if not item.get("from_library") or not path or not archive_entry:
            return False
        lib_meta = item.get("library_meta")
        if not isinstance(lib_meta, dict) or not str(lib_meta.get("title") or "").strip():
            return False
        if not str(archive_entry).lower().endswith(".fb2"):
            return False
        if is_comic_source_file(path, pdf_mode=self.pdf_import_mode):
            return False
        return True

    def _build_lazy_library_entry(
        self,
        path: str,
        archive_entry: str,
        source_key: str,
        display_name: str,
        library_meta: dict,
        file_size: int | None = None,
    ) -> dict:
        lib_meta_copy = copy.deepcopy(library_meta)
        meta = merge_library_metadata({}, lib_meta_copy, policy=self.library_metadata_policy)
        src_fmt = detect_source_format(path, archive_entry)
        eff_file_size = int(file_size) if isinstance(file_size, (int, float)) and file_size > 0 else None
        entry = {
            "path": path,
            "archive_entry": archive_entry,
            "source_key": source_key,
            "display_name": display_name,
            "source_format": src_fmt,
            "file_size": eff_file_size,
            "from_library": True,
            "meta": meta,
            "orig_meta": None,
            "baseline_meta": copy_meta_dict(meta),
            "library_meta": lib_meta_copy,
            "meta_source": "library",
            "orig_cover_bytes": None,
            "orig_cover_mime": None,
            "cover_bytes": None,
            "cover_mime": None,
            "cover_modified": False,
            "lazy_cover_pending": True,
            "warnings": [],
        }
        if logger.isEnabledFor(10):
            debug_event(
                logger,
                "import.lazy_library",
                file=display_name,
                archive=path,
                entry=archive_entry,
                format=src_fmt,
            )
        return entry

    def _run_explicit_entries(self, seen_keys: set[str], is_comic_source_file):
        import zipfile

        from core.fb2.common import MAX_FB2_XML_BYTES
        from core.fb2.xml_io import _read_zip_entry_limited
        from core.zip_security import (
            ZIP_BUFFERED_READ_SIZE,
            _can_use_fast_zip_read,
            get_cached_zip_dir,
            is_real_zipfile_class,
            open_zipfile_buffered,
            read_zip_entry_from_fp,
            store_cached_zip_dir,
        )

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

        # Ленивый импорт из библиотеки (library_priority): собираем записи сразу из INPX-метаданных
        # без открытия многогигабайтных ZIP-архивов (XML и обложка подгрузятся при выборе или конвертации).
        lazy_results: dict[int, tuple[dict | None, dict | None]] = {}
        io_tasks: list[tuple[int, dict, str, str | None, str, str]] = []
        for t in tasks:
            idx, item, path, archive_entry, display_name, source_key = t
            if self._is_lazy_library_eligible(item, path, archive_entry, is_comic_source_file):
                entry = self._build_lazy_library_entry(
                    path,
                    str(archive_entry),
                    source_key,
                    display_name,
                    item["library_meta"],
                    file_size=item.get("file_size"),
                )
                lazy_results[idx] = (entry, None)
            else:
                io_tasks.append(t)

        if not io_tasks:
            debug_event(
                logger,
                "import.explicit.plan",
                requested=total,
                tasks=len(tasks),
                dedup_skipped=skipped_pre,
                lazy_library=len(lazy_results),
                zip_archives=0,
                single_files=0,
                is_network=False,
                workers=0,
            )
            self.progress.emit(total, total, tasks[-1][4])
            imported = [lazy_results[i][0] for i in sorted(lazy_results) if lazy_results[i][0] is not None]
            return imported, [], False

        skipped_pre += len(lazy_results)
        tasks = io_tasks

        # Группируем задачи по ZIP-архиву: каждый архив открывается ровно 1 раз в одном потоке,
        # пик открытых дескрипторов <= worker_count (<= MAX_OPEN_ZIPS), без LRU-вытеснения.
        zip_groups_map: dict[str, tuple[str, list[tuple[int, dict, str, str | None, str, str]]]] = {}
        zip_units: list[tuple[str, tuple[str, tuple[str, list[tuple[int, dict, str, str | None, str, str]]]]]] = []
        single_units: list[tuple[str, object]] = []
        for t in tasks:
            _idx, _item, path, archive_entry, _display_name, _source_key = t
            if archive_entry is not None and path:
                norm_path = os.path.normcase(os.path.abspath(path))
                grp = zip_groups_map.get(norm_path)
                if grp is None:
                    grp = (path, [])
                    zip_groups_map[norm_path] = grp
                    zip_units.append((norm_path, ("zip", grp)))
                grp[1].append(t)
            else:
                single_units.append(("single", t))

        # Сортируем ZIP-архивы по имени для последовательного доступа к дискам; порядок книг восстановится по idx
        zip_units.sort(key=lambda pair: pair[0])
        work_units: list[tuple[str, object]] = [u for _, u in zip_units] + single_units

        is_network_batch = _has_network_or_external_paths(t[2] for t in tasks)
        if is_network_batch:
            worker_count = 1
        else:
            worker_count = min(_import_max_workers(), MAX_OPEN_ZIPS, len(work_units))

        debug_event(
            logger,
            "import.explicit.plan",
            requested=total,
            tasks=len(tasks),
            dedup_skipped=skipped_pre - len(lazy_results),
            lazy_library=len(lazy_results),
            zip_archives=len(zip_units),
            single_files=len(single_units),
            is_network=is_network_batch,
            workers=worker_count,
        )
        archive_open_counts: dict[str, int] = {}
        archive_open_lock = threading.Lock()

        # Немедленно уведомляем UI до открытия первого архива, чтобы снять статус «Поиск файлов...»
        first_display_name = tasks[0][4]
        self.progress.emit(skipped_pre, total, first_display_name)

        progress_lock = threading.Lock()
        prog_state = {
            "completed": skipped_pre,
            "since_emit": 0,
            "last_emit": time.monotonic(),
        }

        def _report_progress(display_name: str, *, increment: bool = True, force: bool = False) -> None:
            emit_args = None
            with progress_lock:
                if increment:
                    prog_state["completed"] += 1
                    prog_state["since_emit"] += 1
                now = time.monotonic()
                if (
                    force
                    or prog_state["since_emit"] >= _PROGRESS_BATCH_COUNT
                    or (now - prog_state["last_emit"]) >= _PROGRESS_BATCH_INTERVAL_S
                    or prog_state["completed"] >= total
                ):
                    emit_args = (prog_state["completed"], total, display_name)
                    prog_state["since_emit"] = 0
                    prog_state["last_emit"] = now
            if emit_args is not None:
                self.progress.emit(*emit_args)

        def _finalize_fb2_bytes(
            idx: int,
            item: dict,
            path: str,
            resolved_entry: str | None,
            display_name: str,
            source_key: str,
            xml_bytes: bytes | None,
            err_detail: str,
        ) -> tuple[int, dict | None, dict | None]:
            if not xml_bytes:
                return idx, None, {"name": display_name, "reason": "parse_error", "detail": err_detail}
            eff_source_key = f"{path}::{resolved_entry}" if resolved_entry else source_key
            entry = self._build_book_entry(
                path,
                resolved_entry,
                eff_source_key,
                display_name,
                xml_bytes,
                from_library=bool(item.get("from_library", False)),
                library_meta=item.get("library_meta"),
                file_size=item.get("file_size"),
            )
            return idx, entry, None

        def _process_single(task):
            idx, item, path, archive_entry, display_name, source_key = task
            if self.isInterruptionRequested():
                return [(idx, None, None)], True
            if archive_entry is None and is_comic_source_file(path, pdf_mode=self.pdf_import_mode):
                try:
                    entry = self._build_comic_book_entry(
                        path,
                        source_key,
                        display_name,
                        from_library=bool(item.get("from_library", False)),
                        library_meta=item.get("library_meta"),
                        file_size=item.get("file_size"),
                    )
                    _report_progress(display_name)
                    return [(idx, entry, None)], False
                except Exception as e:
                    logger.warning("Не удалось импортировать комикс %s: %s", display_name, e)
                    _report_progress(display_name)
                    return [(idx, None, {"name": display_name, "reason": "parse_error", "detail": str(e)})], False

            xml_bytes = load_book_xml(path, archive_entry)
            rec = _finalize_fb2_bytes(idx, item, path, archive_entry, display_name, source_key, xml_bytes, "")
            _report_progress(display_name)
            return [rec], False

        def _process_zip_group(zip_path: str, group_tasks):
            norm_zp = os.path.normcase(os.path.abspath(zip_path))
            with archive_open_lock:
                open_count = archive_open_counts.get(norm_zp, 0) + 1
                archive_open_counts[norm_zp] = open_count
            archive_bytes = 0
            if logger.isEnabledFor(10):
                try:
                    archive_bytes = os.path.getsize(zip_path)
                except OSError:
                    archive_bytes = 0
            with trace_action(
                logger,
                "import.zip_group",
                archive=zip_path,
                format="zip",
                entries=len(group_tasks),
                archive_bytes=archive_bytes,
                open_count=open_count,
                reopened=open_count > 1,
            ) as ztr:
                res_out, was_cancelled = _process_zip_group_impl(zip_path, group_tasks, ztr)
                if ztr.enabled:
                    ok_cnt = sum(1 for _i, e, _s in res_out if e is not None)
                    fail_cnt = sum(1 for _i, _e, s in res_out if s is not None)
                    ztr.set(
                        status="cancel" if was_cancelled else "ok",
                        imported=ok_cnt,
                        failed=fail_cnt,
                    )
                return res_out, was_cancelled

        def _process_zip_group_impl(zip_path: str, group_tasks, ztr):
            out: list[tuple[int, dict | None, dict | None]] = []
            if self.isInterruptionRequested():
                return out, True
            if not os.path.isfile(zip_path):
                for idx, _item, _p, _ae, display_name, _sk in group_tasks:
                    out.append((idx, None, {"name": display_name, "reason": "parse_error", "detail": "File not found"}))
                    _report_progress(display_name)
                return out, False

            if group_tasks:
                _report_progress(group_tasks[0][4], increment=False, force=is_network_batch)

            real_zf = is_real_zipfile_class()
            cached_dir = get_cached_zip_dir(zip_path) if real_zf else None
            ztr.step("cd_lookup", cd_cache="hit" if cached_dir is not None else "miss", mode="fast_fp" if cached_dir is not None else "zipfile")
            if cached_dir is not None:
                # Быстрый путь (cache hit Central Directory): открываем файл напрямую с буфером 1 MiB
                # и читаем книги строго по возрастанию header_offset без повторного парсинга каталога ZIP.
                resolved_items: list[tuple[int, tuple, object | None, str | None]] = []
                for task in group_tasks:
                    _idx, _item, _p, archive_entry, _dn, _sk = task
                    meta = cached_dir.get(archive_entry)
                    if meta is None:
                        meta = cached_dir.get_by_basename_lower(archive_entry)
                    if meta is not None:
                        resolved_items.append((meta.header_offset, task, meta, meta.filename))
                    else:
                        resolved_items.append((1 << 62, task, None, archive_entry))
                resolved_items.sort(key=lambda r: r[0])

                fallback_zf = None
                try:
                    with open(zip_path, "rb", buffering=ZIP_BUFFERED_READ_SIZE) as fp:
                        for _offset, task, meta, resolved_entry in resolved_items:
                            if self.isInterruptionRequested():
                                return out, True
                            idx, item, path, archive_entry, display_name, source_key = task
                            xml_bytes = None
                            err_detail = ""
                            try:
                                if meta is None:
                                    raise KeyError(
                                        f"There is no item named {archive_entry!r} in the archive"
                                    )
                                if _can_use_fast_zip_read(meta, MAX_FB2_XML_BYTES):
                                    xml_bytes = read_zip_entry_from_fp(fp, meta, max_bytes=MAX_FB2_XML_BYTES)
                                else:
                                    if fallback_zf is None:
                                        fallback_zf = zipfile.ZipFile(zip_path, "r")
                                    xml_bytes = _read_zip_entry_limited(fallback_zf, resolved_entry)
                                if xml_bytes and str(resolved_entry).lower().endswith(".fb3"):
                                    from core.fb3_importer import fb3_bytes_to_fb2_bytes

                                    xml_bytes = fb3_bytes_to_fb2_bytes(
                                        xml_bytes, source_name=os.path.basename(resolved_entry)
                                    )
                            except Exception as e:
                                logger.warning(
                                    "Не удалось прочитать исходный FB2 %s (%s): %s", path, archive_entry, e
                                )
                                xml_bytes = None
                                err_detail = str(e)

                            out.append(
                                _finalize_fb2_bytes(
                                    idx, item, path, resolved_entry, display_name, source_key, xml_bytes, err_detail
                                )
                            )
                            _report_progress(display_name)
                except Exception as e:
                    logger.warning("Не удалось открыть ZIP-архив %s: %s", zip_path, e)
                    done_indices = {rec[0] for rec in out}
                    for idx, _item, _p, _ae, display_name, _sk in group_tasks:
                        if idx not in done_indices:
                            out.append((idx, None, {"name": display_name, "reason": "parse_error", "detail": str(e)}))
                            _report_progress(display_name)
                finally:
                    if fallback_zf is not None:
                        try:
                            fallback_zf.close()
                        except Exception as close_err:
                            logger.debug("Не удалось закрыть резервный ZIP %s: %s", zip_path, close_err)
                return out, False

            by_base_low: dict[str, zipfile.ZipInfo] | None = None
            try:
                with open_zipfile_buffered(zip_path) as zf:
                    if real_zf:
                        store_cached_zip_dir(zip_path, zf)

                    # Резолвим ZipInfo и сортируем по header_offset для последовательного чтения с диска
                    ordered_tasks: list[tuple[int, tuple, zipfile.ZipInfo | None, str | None]] = []
                    for task in group_tasks:
                        _idx, _item, _p, archive_entry, _dn, _sk = task
                        member_info = None
                        resolved_entry = archive_entry
                        try:
                            member_info = zf.getinfo(archive_entry)
                        except KeyError:
                            if by_base_low is None:
                                by_base_low = {}
                                for info in zf.infolist():
                                    if info.is_dir():
                                        continue
                                    low = os.path.basename(info.filename.replace("\\", "/")).lower()
                                    by_base_low.setdefault(low, info)
                            target_low = os.path.basename(str(archive_entry).replace("\\", "/")).lower()
                            member_info = by_base_low.get(target_low)
                            if member_info is not None:
                                resolved_entry = member_info.filename
                        offset = int(member_info.header_offset) if member_info is not None else (1 << 62)
                        ordered_tasks.append((offset, task, member_info, resolved_entry))

                    ordered_tasks.sort(key=lambda r: r[0])

                    for _offset, task, member_info, resolved_entry in ordered_tasks:
                        if self.isInterruptionRequested():
                            return out, True
                        idx, item, path, archive_entry, display_name, source_key = task
                        xml_bytes = None
                        err_detail = ""
                        try:
                            if member_info is None:
                                raise KeyError(f"There is no item named {archive_entry!r} in the archive")
                            xml_bytes = _read_zip_entry_limited(zf, member_info)
                            if xml_bytes and str(resolved_entry).lower().endswith(".fb3"):
                                from core.fb3_importer import fb3_bytes_to_fb2_bytes

                                xml_bytes = fb3_bytes_to_fb2_bytes(
                                    xml_bytes, source_name=os.path.basename(resolved_entry)
                                )
                        except Exception as e:
                            logger.warning("Не удалось прочитать исходный FB2 %s (%s): %s", path, archive_entry, e)
                            xml_bytes = None
                            err_detail = str(e)

                        out.append(
                            _finalize_fb2_bytes(
                                idx, item, path, resolved_entry, display_name, source_key, xml_bytes, err_detail
                            )
                        )
                        _report_progress(display_name)
            except Exception as e:
                logger.warning("Не удалось открыть ZIP-архив %s: %s", zip_path, e)
                done_indices = {rec[0] for rec in out}
                for idx, _item, _p, _ae, display_name, _sk in group_tasks:
                    if idx not in done_indices:
                        out.append((idx, None, {"name": display_name, "reason": "parse_error", "detail": str(e)}))
                        _report_progress(display_name)
            return out, False

        def _process_unit(unit):
            kind, payload = unit
            if kind == "zip":
                zip_path, group_tasks = payload
                return _process_zip_group(zip_path, group_tasks)
            return _process_single(payload)

        results_by_idx: dict[int, tuple[dict | None, dict | None]] = dict(lazy_results)
        if worker_count <= 1:
            for u in work_units:
                if self.isInterruptionRequested():
                    cancelled = True
                    break
                unit_results, was_cancelled = _process_unit(u)
                for idx, entry, skip_rec in unit_results:
                    results_by_idx[idx] = (entry, skip_rec)
                if was_cancelled:
                    cancelled = True
                    break
        else:
            executor = ThreadPoolExecutor(max_workers=worker_count)
            try:
                futures = [executor.submit(_process_unit, u) for u in work_units]
                for fut in as_completed(futures):
                    if self.isInterruptionRequested():
                        cancelled = True
                        for pending in futures:
                            pending.cancel()
                        break
                    unit_results, was_cancelled = fut.result()
                    for idx, entry, skip_rec in unit_results:
                        results_by_idx[idx] = (entry, skip_rec)
                    if was_cancelled:
                        cancelled = True
                        for pending in futures:
                            pending.cancel()
                        break
            finally:
                executor.shutdown(wait=True, cancel_futures=True)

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

        resolved_paths = collect_book_paths(self.filepaths, cancel_check=self.isInterruptionRequested)
        if self.isInterruptionRequested():
            return [], [], True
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

        # Немедленно переключаем UI со статуса сканирования на фактический прогресс импорта
        self.progress.emit(skipped_pre, total, os.path.basename(tasks[0][1]))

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

        worker_count = (
            1
            if _has_network_or_external_paths(t[1] for t in tasks)
            else min(_import_max_workers(), len(tasks))
        )
        if worker_count <= 1:
            for t in tasks:
                if self.isInterruptionRequested():
                    cancelled = True
                    break
                idx, base_name, local_entries, local_skipped, local_cancelled = _process_path(t)
                if local_cancelled:
                    cancelled = True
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
        else:
            executor = ThreadPoolExecutor(max_workers=worker_count)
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

        mode = "explicit" if self.explicit_entries else "filepaths"
        requested = len(self.explicit_entries) if self.explicit_entries else len(self.filepaths)
        with trace_action(
            logger,
            "worker.file_import",
            mode=mode,
            requested=requested,
            existing_keys=len(self.existing_keys),
            policy=self.library_metadata_policy,
        ) as tr:
            if self.explicit_entries:
                imported, skipped, cancelled = self._run_explicit_entries(seen_keys, is_comic_source_file)
            else:
                imported, skipped, cancelled = self._run_filepaths(seen_keys, is_comic_source_file)
            tr.set(
                status="cancel" if cancelled else "ok",
                imported=len(imported),
                skipped=len(skipped),
            )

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
        with trace_action(logger, "worker.inpx_index", inpx=self.inpx_path, db=self.db_path) as tr:
            try:
                index = InpxLibraryIndex(self.db_path)
                info = index.build_index(
                    self.inpx_path,
                    progress_callback=lambda cur, tot, name: self.progress.emit(cur, tot, name),
                    cancel_event=self._cancel_event,
                    compilations_path=self.compilations_path,
                    seven_zip_path=self.seven_zip_path,
                )
                tr.set(books=info.get("total_books", 0) if isinstance(info, dict) else 0)
                self.finished_index.emit(True, info, False)
            except InterruptedError:
                tr.set(status="cancel")
                self.finished_index.emit(False, "", True)
            except Exception as e:
                tr.set(status="error", error=str(e))
                logger.exception("Ошибка индексации INPX (%s): %s", self.inpx_path, e)
                self.finished_index.emit(False, str(e), False)
            finally:
                if index is not None:
                    index.close()


class QueueHydrationWorker(QThread):
    """Единый последовательный фоновый воркер подгрузки обложек и полных метаданных для ленивых книг очереди."""

    item_hydrated = pyqtSignal(str, object, object, object)

    def __init__(self, items=None, *, priority_item_id=None, parent=None):
        super().__init__(parent)
        self._lock = threading.Lock()
        self._cancel_event = threading.Event()
        self._resume_event = threading.Event()
        self._resume_event.set()
        self._pending: dict[str, tuple[str, str | None]] = {}
        self._order: list[str] = []
        self._in_flight: set[str] = set()
        self._done: set[str] = set()
        self._cd_by_path: dict[str, object] = {}
        self._priority_id: str | None = None
        self._last_path: str = ""
        self._exited = False
        if items:
            self.enqueue(items, priority_item_id=priority_item_id)

    def pause_for_preview(self) -> None:
        """Временно приостанавливает открытие новых сетевых архивов на время превью в Библиотеке."""
        self._resume_event.clear()

    def resume_from_preview(self) -> None:
        """Возобновляет фоновую гидратацию после завершения превью в Библиотеке."""
        self._resume_event.set()

    def cancel(self):
        self._cancel_event.set()
        self._resume_event.set()
        self.requestInterruption()

    def enqueue(self, items, *, priority_item_id=None) -> bool:
        """Добавляет книги в очередь гидратации и при необходимости повышает приоритет выбранной строки."""
        with self._lock:
            if self._exited or self._cancel_event.is_set():
                return False
            for item_id, path, archive_entry in items or ():
                if not item_id or not path:
                    continue
                if item_id in self._pending or item_id in self._in_flight or item_id in self._done:
                    continue
                self._order.append(item_id)
                self._pending[item_id] = (str(path), archive_entry)
            if (
                priority_item_id
                and priority_item_id in self._pending
                and priority_item_id not in self._in_flight
                and priority_item_id not in self._done
            ):
                self._priority_id = priority_item_id
            return True

    def prioritize(self, item_id: str) -> None:
        """Переводит указанную книгу в начало очереди гидратации."""
        with self._lock:
            if (
                item_id
                and item_id in self._pending
                and item_id not in self._in_flight
                and item_id not in self._done
            ):
                self._priority_id = item_id

    def _pop_next(self) -> tuple[str, str, str | None] | None:
        with self._lock:
            if self._cancel_event.is_set() or self.isInterruptionRequested():
                self._exited = True
                return None
            if self._priority_id and self._priority_id in self._pending:
                iid = self._priority_id
                self._priority_id = None
                path, ae = self._pending.pop(iid)
                self._in_flight.add(iid)
                self._last_path = path
                return iid, path, ae
            self._priority_id = None
            if self._last_path:
                same_archive = [
                    (iid, rec[0], rec[1])
                    for iid in self._order
                    if (rec := self._pending.get(iid)) is not None and rec[0] == self._last_path
                ]
                if same_archive:
                    chosen_iid = same_archive[0][0]
                    if len(same_archive) > 1:
                        cached_cd = self._cd_by_path.get(self._last_path)
                        if cached_cd is not None:
                            best_offset = 1 << 62
                            for cand_iid, _cand_path, cand_ae in same_archive:
                                if not cand_ae:
                                    continue
                                meta = cached_cd.get(cand_ae) or cached_cd.get_by_basename_lower(cand_ae)
                                offset = int(meta.header_offset) if meta is not None else (1 << 62)
                                if offset < best_offset:
                                    best_offset = offset
                                    chosen_iid = cand_iid
                    rec = self._pending.pop(chosen_iid)
                    self._in_flight.add(chosen_iid)
                    return chosen_iid, rec[0], rec[1]
            while self._order:
                iid = self._order.pop(0)
                rec = self._pending.pop(iid, None)
                if rec is not None:
                    self._in_flight.add(iid)
                    self._last_path = rec[0]
                    return iid, rec[0], rec[1]
            self._exited = True
            return None

    def run(self):
        from core.fb2.common import MAX_FB2_XML_BYTES
        from core.fb2.xml_io import _parse_fb2_root, _win_io_path
        from core.zip_security import (
            ZIP_BUFFERED_READ_SIZE,
            _can_use_fast_zip_read,
            get_cached_zip_dir,
            is_real_zipfile_class,
            open_zipfile_buffered_pair,
            read_zip_entry_from_fp,
            store_cached_zip_dir,
        )

        processed = 0
        t_all = time.perf_counter() if logger.isEnabledFor(10) else 0.0
        cur_zip_path = ""
        cur_fp = None
        cur_cached_cd = None

        def _close_cur_fp() -> None:
            nonlocal cur_zip_path, cur_fp, cur_cached_cd
            if cur_fp is not None:
                try:
                    cur_fp.close()
                except OSError:
                    pass
            cur_zip_path = ""
            cur_fp = None
            cur_cached_cd = None

        try:
            while True:
                nxt = self._pop_next()
                if nxt is None:
                    break
                item_id, path, archive_entry = nxt
                t0 = time.perf_counter() if logger.isEnabledFor(10) else 0.0
                file_meta = None
                cov_bytes = None
                cov_mime = None
                cancelled_item = False
                try:
                    xml_bytes = None
                    if archive_entry is not None and is_real_zipfile_class():
                        io_path = _win_io_path(path)
                        if path != cur_zip_path or cur_fp is None or cur_cached_cd is None:
                            _close_cur_fp()
                            if _is_network_or_external_path(path):
                                while not self._resume_event.is_set():
                                    if self._cancel_event.is_set() or self.isInterruptionRequested():
                                        raise InterruptedError("Queue hydration cancelled")
                                    self._resume_event.wait(timeout=0.05)
                            cached_cd = get_cached_zip_dir(io_path)
                            if cached_cd is not None:
                                cur_fp = open(io_path, "rb", buffering=ZIP_BUFFERED_READ_SIZE)
                                cur_zip_path = path
                                cur_cached_cd = cached_cd
                                self._cd_by_path[path] = cached_cd
                            else:
                                zf, fp = open_zipfile_buffered_pair(io_path)
                                try:
                                    cached_cd = store_cached_zip_dir(io_path, zf)
                                finally:
                                    zf.close()
                                if cached_cd is not None and fp is not None:
                                    cur_zip_path = path
                                    cur_fp = fp
                                    cur_cached_cd = cached_cd
                                    self._cd_by_path[path] = cached_cd
                                elif fp is not None:
                                    try:
                                        fp.close()
                                    except OSError:
                                        pass
                        if cur_fp is not None and cur_cached_cd is not None:
                            meta = cur_cached_cd.get(archive_entry)
                            if meta is None:
                                meta = cur_cached_cd.get_by_basename_lower(archive_entry)
                            if meta is not None:
                                if _can_use_fast_zip_read(meta, MAX_FB2_XML_BYTES):
                                    xml_bytes = read_zip_entry_from_fp(
                                        cur_fp,
                                        meta,
                                        max_bytes=MAX_FB2_XML_BYTES,
                                        cancel_event=self._cancel_event,
                                    )
                                    if xml_bytes and str(meta.filename).lower().endswith(".fb3"):
                                        from core.fb3_importer import fb3_bytes_to_fb2_bytes

                                        xml_bytes = fb3_bytes_to_fb2_bytes(
                                            xml_bytes, source_name=os.path.basename(meta.filename)
                                        )
                                else:
                                    xml_bytes = load_book_xml(
                                        path, archive_entry, cancel_event=self._cancel_event
                                    )
                        else:
                            xml_bytes = load_book_xml(path, archive_entry, cancel_event=self._cancel_event)
                    else:
                        xml_bytes = load_book_xml(path, archive_entry, cancel_event=self._cancel_event)
                    if xml_bytes:
                        root = _parse_fb2_root(xml_bytes)
                        file_meta = parse_metadata(xml_bytes, root=root)
                        if isinstance(file_meta, dict):
                            file_meta["_hydrated_file_size"] = len(xml_bytes)
                        cov_bytes, cov_mime = extract_cover_from_fb2(xml_bytes, root=root)
                except InterruptedError:
                    cancelled_item = True
                except Exception as e:
                    logger.debug("Ошибка фоновой гидратации книги %s (%s): %s", item_id, archive_entry or path, e)
                finally:
                    with self._lock:
                        self._in_flight.discard(item_id)
                        if not cancelled_item:
                            self._done.add(item_id)
                if cancelled_item or self._cancel_event.is_set() or self.isInterruptionRequested():
                    break
                processed += 1
                if t0:
                    debug_event(
                        logger,
                        "worker.queue_hydration.item",
                        item_id=item_id,
                        archive=path,
                        entry=archive_entry,
                        has_meta=bool(file_meta),
                        cover_bytes=len(cov_bytes) if cov_bytes else 0,
                        duration_ms=(time.perf_counter() - t0) * 1000.0,
                    )
                self.item_hydrated.emit(item_id, file_meta, cov_bytes, cov_mime)
        finally:
            _close_cur_fp()
        if t_all and processed > 0:
            debug_event(
                logger,
                "worker.queue_hydration.done",
                processed=processed,
                cancelled=self._cancel_event.is_set() or self.isInterruptionRequested(),
                duration_ms=(time.perf_counter() - t_all) * 1000.0,
            )
