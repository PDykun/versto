"""Превью, материализация .fb2 в кэш и диагностика сжатых коллекций FLibrary."""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
import zipfile
from dataclasses import dataclass, field
from typing import Any

from core.fb2_processor import _parse_fb2_root, extract_cover_from_fb2, parse_metadata
from core.flibrary import sevenzip
from core.flibrary.extras import (
    has_flibrary_reviews_additional_index,
    list_flibrary_review_archives,
    read_flibrary_annotation,
    read_flibrary_book_reviews,
    read_flibrary_review_summary,
)
from core.flibrary.sidecars import (
    FlibrarySidecarZipCache,
    extract_referenced_binary_ids,
    read_flibrary_cover,
    read_flibrary_images,
    reconstruct_fb2_with_binaries,
)
from core.flibrary.sources import (
    FlibraryExtraSourceInfo,
    _build_flibrary_search_roots,
    has_any_flibrary_7z_archives,
    resolve_flibrary_archive_path,
    resolve_flibrary_extra_sources,
)
from core.fs_utils import atomic_replace, prepare_windows_io_path
from core.inpx_parser import (
    _build_inpx_search_roots,
    build_inpx_library_meta,
    load_book_preview_details,
    resolve_book_source,
)
from core.logger import get_logger, trace_action
from core.online_libraries.models import (
    FLIBRARY_EXTRA_ANNOTATIONS,
    FLIBRARY_EXTRA_COMPILATIONS,
    FLIBRARY_EXTRA_COVERS_DIR,
    FLIBRARY_EXTRA_IMAGES_DIR,
    FLIBRARY_EXTRA_REVIEWS_DIR,
)

logger = get_logger("flibrary_7z")

DEFAULT_CACHE_MAX_FILES = 100
DEFAULT_CACHE_MAX_BYTES = 512 * 1024 * 1024  # 512 МБ
_SAFE_STEM_RE = re.compile(r"[^A-Za-z0-9_.-]+")


def load_flibrary_preview_details(
    inpx_path: str,
    book_row: dict[str, Any],
    *,
    seven_zip_path: str = "",
    books_dir: str = "",
    extra_sources: dict[str, str] | None = None,
    extra_sources_disabled: tuple[str, ...] | list[str] | set[str] | None = None,
    cancel_event=None,
) -> dict[str, Any]:
    """Извлекает обложку (из covers/*.zip) и аннотацию (из annotations.* или .7z) для панели превью."""
    file_stem = str(book_row.get("file") or "").strip() if isinstance(book_row, dict) else ""
    ext = str(book_row.get("ext") or "fb2").strip().lstrip(".").lower() or "fb2" if isinstance(book_row, dict) else "fb2"
    with trace_action(logger, "flibrary.preview", file=file_stem, ext=ext, inpx=inpx_path) as tr:
        res = _load_flibrary_preview_details_impl(
            inpx_path,
            book_row,
            seven_zip_path=seven_zip_path,
            books_dir=books_dir,
            extra_sources=extra_sources,
            extra_sources_disabled=extra_sources_disabled,
            cancel_event=cancel_event,
        )
        if tr.enabled:
            tr.set(
                status="cancel" if (cancel_event is not None and cancel_event.is_set()) else ("ok" if res.get("found") else "skip"),
                path=res.get("path") or None,
                has_annotation=bool(res.get("annotation")),
                cover_bytes=len(res["cover_bytes"]) if res.get("cover_bytes") else 0,
                reviews=len(res.get("reviews") or []),
            )
        return res


def _load_flibrary_preview_details_impl(
    inpx_path: str,
    book_row: dict[str, Any],
    *,
    seven_zip_path: str = "",
    books_dir: str = "",
    extra_sources: dict[str, str] | None = None,
    extra_sources_disabled: tuple[str, ...] | list[str] | set[str] | None = None,
    cancel_event=None,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "found": False,
        "path": "",
        "archive_entry": None,
        "archive_size": 0,
        "annotation": "",
        "cover_bytes": None,
        "cover_mime": None,
    }
    file_stem = str(book_row.get("file") or "").strip()
    ext = str(book_row.get("ext") or "fb2").strip().lstrip(".").lower() or "fb2"
    if not file_stem:
        return result
    if cancel_event is not None and cancel_event.is_set():
        return result

    extras = resolve_flibrary_extra_sources(
        inpx_path,
        books_dir=books_dir,
        extra_sources=extra_sources,
        extra_sources_disabled=extra_sources_disabled,
    )

    def _attach_reviews(target: dict[str, Any], stem: str) -> None:
        if cancel_event is not None and cancel_event.is_set():
            return
        rev = read_flibrary_review_summary(
            inpx_path,
            stem,
            file_stem,
            ext=ext,
            folder=str(book_row.get("folder") or ""),
            books_dir=books_dir,
            extra_sources=extra_sources,
            extra_sources_disabled=extra_sources_disabled,
            resolved_extras=extras,
        )
        if rev is not None:
            target["review_summary"] = rev
        # Если reviews/additional.zip присутствует и непуст, но книга в нём отсутствует —
        # отзывов у неё нет; не сканируем все помесячные YYYYMM.7z/.zip архивы.
        if rev is not None or not has_flibrary_reviews_additional_index(
            inpx_path,
            books_dir=books_dir,
            extra_sources=extra_sources,
            extra_sources_disabled=extra_sources_disabled,
            resolved_extras=extras,
        ):
            book_reviews = read_flibrary_book_reviews(
                inpx_path,
                stem,
                file_stem,
                ext=ext,
                folder=str(book_row.get("folder") or ""),
                books_dir=books_dir,
                seven_zip_path=seven_zip_path,
                extra_sources=extra_sources,
                extra_sources_disabled=extra_sources_disabled,
                resolved_extras=extras,
                cancel_event=cancel_event,
            )
            if book_reviews:
                target["reviews"] = book_reviews

    search_roots = _build_flibrary_search_roots(inpx_path, books_dir=books_dir)
    archive_path, archive_stem = resolve_flibrary_archive_path(
        inpx_path,
        book_row,
        books_dir=books_dir,
        search_roots=search_roots,
    )
    if not archive_path:
        if cancel_event is not None and cancel_event.is_set():
            return result
        # Фолбэк для коллекций, где книги упакованы в .zip (или лежат распакованными), а не в .7z
        zip_details = load_book_preview_details(
            inpx_path,
            book_row,
            books_dir=books_dir,
            cancel_event=cancel_event,
        )
        if cancel_event is not None and cancel_event.is_set():
            return zip_details
        if zip_details.get("found"):
            zip_stem = (
                os.path.splitext(os.path.basename(zip_details["path"]))[0]
                if zip_details.get("path")
                else archive_stem
            )
            eff_stem = zip_stem or archive_stem
            if not zip_details.get("cover_bytes"):
                if cancel_event is not None and cancel_event.is_set():
                    return zip_details
                cov_bytes, cov_mime = read_flibrary_cover(
                    inpx_path,
                    eff_stem,
                    file_stem,
                    archive_path=zip_details.get("path"),
                    books_dir=books_dir,
                    extra_sources=extra_sources,
                    extra_sources_disabled=extra_sources_disabled,
                )
                if cov_bytes:
                    zip_details["cover_bytes"] = cov_bytes
                    zip_details["cover_mime"] = cov_mime
            if not zip_details.get("annotation"):
                if cancel_event is not None and cancel_event.is_set():
                    return zip_details
                ann = read_flibrary_annotation(
                    inpx_path,
                    eff_stem,
                    file_stem,
                    ext=ext,
                    books_dir=books_dir,
                    seven_zip_path=seven_zip_path,
                    extra_sources=extra_sources,
                    extra_sources_disabled=extra_sources_disabled,
                    resolved_extras=extras,
                    cancel_event=cancel_event,
                )
                if ann:
                    zip_details["annotation"] = ann
            _attach_reviews(zip_details, eff_stem)
            return zip_details

        # Архив книги недоступен (оффлайн-режим): всё равно пробуем показать обложку и аннотацию из доп. источников
        if archive_stem:
            if cancel_event is not None and cancel_event.is_set():
                return result
            cov_bytes, cov_mime = read_flibrary_cover(
                inpx_path,
                archive_stem,
                file_stem,
                books_dir=books_dir,
                extra_sources=extra_sources,
                extra_sources_disabled=extra_sources_disabled,
            )
            if cov_bytes:
                result["cover_bytes"] = cov_bytes
                result["cover_mime"] = cov_mime
            if cancel_event is not None and cancel_event.is_set():
                return result
            ann = read_flibrary_annotation(
                inpx_path,
                archive_stem,
                file_stem,
                ext=ext,
                books_dir=books_dir,
                seven_zip_path=seven_zip_path,
                extra_sources=extra_sources,
                extra_sources_disabled=extra_sources_disabled,
                resolved_extras=extras,
                cancel_event=cancel_event,
            )
            if ann:
                result["annotation"] = ann
        _attach_reviews(result, archive_stem)
        return result

    entry_name = f"{file_stem}.{ext}"
    result["found"] = True
    result["path"] = archive_path
    result["archive_entry"] = entry_name
    try:
        result["archive_size"] = os.path.getsize(prepare_windows_io_path(archive_path))
    except OSError:
        result["archive_size"] = 0

    # 1. Быстрая обложка из covers/<archive_stem>.zip (без запуска 7z)
    if cancel_event is not None and cancel_event.is_set():
        return result
    cov_bytes, cov_mime = read_flibrary_cover(
        inpx_path,
        archive_stem,
        file_stem,
        archive_path=archive_path,
        books_dir=books_dir,
        extra_sources=extra_sources,
        extra_sources_disabled=extra_sources_disabled,
    )
    if cov_bytes:
        result["cover_bytes"] = cov_bytes
        result["cover_mime"] = cov_mime

    # 2. Быстрая аннотация из annotations.zip / annotations.7z (без распаковки архива книги)
    if cancel_event is not None and cancel_event.is_set():
        return result
    ann = read_flibrary_annotation(
        inpx_path,
        archive_stem,
        file_stem,
        ext=ext,
        books_dir=books_dir,
        seven_zip_path=seven_zip_path,
        extra_sources=extra_sources,
        extra_sources_disabled=extra_sources_disabled,
        resolved_extras=extras,
        cancel_event=cancel_event,
    )
    if ann:
        result["annotation"] = ann

    # 3. Аннотация и/или встроенная обложка из FB2 XML внутри .7z (только если чего-то не хватило)
    if cancel_event is not None and cancel_event.is_set():
        return result
    if ext == "fb2" and (not result["annotation"] or not result["cover_bytes"]):
        try:
            xml_bytes = sevenzip.extract_entry_from_7z(
                archive_path,
                entry_name,
                seven_zip_path=seven_zip_path,
                cancel_event=cancel_event,
            )
            if xml_bytes:
                root = _parse_fb2_root(xml_bytes)
                if not result["annotation"]:
                    meta = parse_metadata(xml_bytes, root=root)
                    result["annotation"] = (meta.get("annotation") or "").strip()
                if not result["cover_bytes"]:
                    emb_bytes, emb_mime = extract_cover_from_fb2(xml_bytes, root=root)
                    if emb_bytes:
                        result["cover_bytes"] = emb_bytes
                        result["cover_mime"] = emb_mime
        except Exception as exc:
            logger.debug("Не удалось извлечь аннотацию для %s (%s): %s", entry_name, archive_path, exc)

    _attach_reviews(result, archive_stem)
    return result


def prune_flibrary_cache(
    cache_dir: str,
    *,
    max_files: int = DEFAULT_CACHE_MAX_FILES,
    max_bytes: int = DEFAULT_CACHE_MAX_BYTES,
) -> int:
    """Очищает устаревшие материализованные .fb2 из кэша по LRU (mtime), возвращая число удалённых."""
    if not cache_dir or not os.path.isdir(cache_dir):
        return 0
    with trace_action(logger, "flibrary.cache.prune", cache_dir=cache_dir, max_files=max_files, max_bytes=max_bytes) as tr:
        entries: list[tuple[float, int, str]] = []
        total_size = 0
        try:
            for name in os.listdir(cache_dir):
                full = os.path.join(cache_dir, name)
                if not os.path.isfile(full) or not name.lower().endswith(".fb2"):
                    continue
                try:
                    st = os.stat(full)
                    entries.append((st.st_mtime, st.st_size, full))
                    total_size += st.st_size
                except OSError:
                    continue
        except OSError:
            tr.set(status="skip", reason="listdir_error")
            return 0

        if len(entries) <= max_files and total_size <= max_bytes:
            tr.set(status="skip", scanned=len(entries), total_bytes=total_size, removed=0)
            return 0

        entries.sort(key=lambda item: item[0])  # самые старые первыми
        removed = 0
        removed_bytes = 0
        remaining_files = len(entries)
        for _mtime, fsize, fpath in entries:
            if remaining_files <= max_files and total_size <= max_bytes:
                break
            try:
                os.remove(fpath)
                removed += 1
                removed_bytes += fsize
                remaining_files -= 1
                total_size -= fsize
            except OSError:
                continue
        tr.set(
            scanned=len(entries),
            removed=removed,
            removed_bytes=removed_bytes,
            remaining_files=remaining_files,
            remaining_bytes=total_size,
        )
        return removed


def materialize_flibrary_book(
    inpx_path: str,
    book_row: dict[str, Any],
    cache_dir: str,
    *,
    seven_zip_path: str = "",
    books_dir: str = "",
    extra_sources: dict[str, str] | None = None,
    extra_sources_disabled: tuple[str, ...] | list[str] | set[str] | None = None,
    cancel_event=None,
    search_roots: list[tuple[str, str]] | None = None,
    archive_cache: dict[tuple[str, str], tuple[str | None, str]] | None = None,
    dir_index: dict[str, set[str] | None] | None = None,
    preextracted_xml: bytes | None = None,
    sidecar_cache: FlibrarySidecarZipCache | None = None,
    prune_cache: bool = True,
) -> dict[str, Any] | None:
    """Собирает полноценный .fb2 (XML + обложка + картинки с декодированием JXL) в кэш и возвращает запись импорта."""
    file_stem = str(book_row.get("file") or "").strip()
    ext = str(book_row.get("ext") or "fb2").strip().lstrip(".").lower() or "fb2"
    with trace_action(
        logger,
        "flibrary.materialize",
        file=file_stem,
        ext=ext,
        preextracted=preextracted_xml is not None,
    ) as tr:
        archive_path, archive_stem = resolve_flibrary_archive_path(
            inpx_path,
            book_row,
            books_dir=books_dir,
            search_roots=search_roots,
            archive_cache=archive_cache,
            dir_index=dir_index,
        )
        if not archive_path:
            tr.set(status="skip", reason="archive_not_found")
            return None
        if not file_stem or ext != "fb2":
            tr.set(status="skip", reason="unsupported_ext", archive=archive_path)
            return None
        tr.step("resolve_archive", archive=archive_path)

        entry_name = f"{file_stem}.{ext}"
        if preextracted_xml is not None:
            xml_bytes: bytes | None = preextracted_xml
            tr.step("xml_source", mode="preextracted", xml_bytes=len(xml_bytes))
        else:
            xml_bytes = sevenzip.extract_entry_from_7z(
                archive_path,
                entry_name,
                seven_zip_path=seven_zip_path,
                cancel_event=cancel_event,
            )
            tr.step("extract_7z", mode="single", xml_bytes=len(xml_bytes) if xml_bytes else 0)
        if not xml_bytes:
            tr.set(status="skip", reason="empty_xml")
            return None

        refs = extract_referenced_binary_ids(xml_bytes)
        tr.step("scan_refs", refs_count=len(refs))

        cov_bytes, cov_mime = read_flibrary_cover(
            inpx_path,
            archive_stem,
            file_stem,
            archive_path=archive_path,
            books_dir=books_dir,
            extra_sources=extra_sources,
            extra_sources_disabled=extra_sources_disabled,
            sidecar_cache=sidecar_cache,
        )
        cover_tuple = (cov_bytes, cov_mime) if cov_bytes else None
        tr.step("sidecar_cover", found=bool(cov_bytes), cover_bytes=len(cov_bytes) if cov_bytes else 0)

        needed_images = {r for r in refs if r.lower() != "cover"}
        images_map = read_flibrary_images(
            inpx_path,
            archive_stem,
            file_stem,
            needed_images,
            archive_path=archive_path,
            books_dir=books_dir,
            extra_sources=extra_sources,
            extra_sources_disabled=extra_sources_disabled,
            sidecar_cache=sidecar_cache,
        )
        tr.step("sidecar_images", requested=len(needed_images), loaded=len(images_map))

        rebuilt_xml = reconstruct_fb2_with_binaries(
            xml_bytes,
            cover_data=cover_tuple,
            images_map=images_map,
        )
        tr.step("reconstruct_fb2", out_bytes=len(rebuilt_xml))

        os.makedirs(cache_dir, exist_ok=True)
        key_raw = f"{os.path.abspath(archive_path)}::{entry_name}".encode("utf-8", errors="replace")
        digest = hashlib.sha1(key_raw).hexdigest()[:16]
        safe_stem = _SAFE_STEM_RE.sub("_", file_stem).strip("_")[:48] or "book"
        target_path = os.path.abspath(os.path.join(cache_dir, f"{digest}_{safe_stem}.fb2"))

        fd, tmp_path = tempfile.mkstemp(prefix=".fbc_fl7z_", suffix=".fb2", dir=cache_dir)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(rebuilt_xml)
            atomic_replace(tmp_path, target_path)
        except Exception:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
            raise
        tr.step("atomic_write", target=target_path, bytes=len(rebuilt_xml))

        if prune_cache:
            prune_flibrary_cache(cache_dir)

        tr.set(archive=archive_path, target=target_path, bytes=len(rebuilt_xml))
        return {
            "path": target_path,
            "archive_entry": None,
            "display_name": f"{os.path.basename(archive_path)} / {entry_name}",
            "from_library": True,
            "library_meta": build_inpx_library_meta(book_row),
            "file_size": len(rebuilt_xml),
        }


def resolve_flibrary_book_sources(
    inpx_path: str,
    book_rows: list[dict[str, Any]],
    cache_dir: str,
    *,
    seven_zip_path: str = "",
    books_dir: str = "",
    extra_sources: dict[str, str] | None = None,
    extra_sources_disabled: tuple[str, ...] | list[str] | set[str] | None = None,
    cancel_event=None,
    progress_callback=None,
    verify_zip_entry: bool = True,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Пакетно материализует выбранные книги сжатой коллекции в кэш для конвертера/ридера."""
    resolved: list[dict[str, Any]] = []
    missing: list[str] = []
    flibrary_roots = _build_flibrary_search_roots(inpx_path, books_dir=books_dir)
    dir_index: dict[str, set[str] | None] = {}
    archive_cache: dict[tuple[str, str], tuple[str | None, str]] = {}
    inpx_roots = _build_inpx_search_roots(inpx_path, books_dir=books_dir)
    path_cache: dict[str, bool] = {}
    zip_cache: dict[str, Any] = {}
    rows = list(book_rows or [])
    total = len(rows)
    if not rows:
        return resolved, missing

    with trace_action(
        logger,
        "flibrary.resolve_sources",
        books=total,
        inpx=inpx_path,
        books_dir=books_dir or None,
        cache_dir=cache_dir,
        verify_zip_entry=verify_zip_entry,
    ) as tr:
        has_7z = has_any_flibrary_7z_archives(flibrary_roots, dir_index=dir_index)
        tr.step("probe_7z", has_7z=has_7z, roots=len(flibrary_roots))
        row_7z_keys: list[tuple[str, str] | None] = [None] * total
        preextracted_map: dict[tuple[str, str], bytes] = {}
        if has_7z:
            # Предварительно определяем .7z-архивы и группируем multi-book архивы для пакетного извлечения.
            grouped_7z: dict[str, list[str]] = {}
            for i, book in enumerate(rows):
                if cancel_event is not None and cancel_event.is_set():
                    tr.set(status="cancel", resolved=len(resolved), missing=len(missing))
                    return resolved, missing
                archive_path, _archive_stem = resolve_flibrary_archive_path(
                    inpx_path,
                    book,
                    books_dir=books_dir,
                    search_roots=flibrary_roots,
                    archive_cache=archive_cache,
                    dir_index=dir_index,
                )
                file_stem = str(book.get("file") or "").strip() if isinstance(book, dict) else ""
                ext = (
                    (str(book.get("ext") or "fb2").strip().lstrip(".").lower() or "fb2")
                    if isinstance(book, dict)
                    else "fb2"
                )
                if archive_path and file_stem and ext == "fb2":
                    entry_name = f"{file_stem}.{ext}"
                    row_7z_keys[i] = (archive_path, entry_name)
                    grouped_7z.setdefault(archive_path, []).append(entry_name)

            batch_archives = sum(1 for v in grouped_7z.values() if len(v) >= 2)
            tr.step(
                "group_7z",
                archives_7z=len(grouped_7z),
                batch_archives=batch_archives,
                single_archives=len(grouped_7z) - batch_archives,
            )

            for archive_path, entry_names in grouped_7z.items():
                if cancel_event is not None and cancel_event.is_set():
                    tr.set(status="cancel", resolved=len(resolved), missing=len(missing))
                    return resolved, missing
                if len(entry_names) < 2:
                    continue
                try:
                    extracted_batch = sevenzip.extract_entries_from_7z_batch(
                        archive_path,
                        entry_names,
                        seven_zip_path=seven_zip_path,
                        cancel_event=cancel_event,
                    )
                    for ename, data in extracted_batch.items():
                        if data:
                            preextracted_map[(archive_path, ename)] = data
                except Exception as exc:
                    logger.debug("Пакетное извлечение .7z %s не удалось, фолбэк поштучно: %s", archive_path, exc)
            if batch_archives:
                tr.step("batch_extract_7z", preextracted=len(preextracted_map))

        materialized_any = False
        materialized_count = 0
        inpx_zip_count = 0
        cancelled = False
        with FlibrarySidecarZipCache() as sidecar_cache:
            for idx, book in enumerate(rows, 1):
                if cancel_event is not None and cancel_event.is_set():
                    cancelled = True
                    break
                if progress_callback is not None:
                    label = (
                        (book.get("title") if isinstance(book, dict) else "")
                        or (book.get("file") if isinstance(book, dict) else "")
                        or "?"
                    )
                    progress_callback(idx, total, label)
                key_7z = row_7z_keys[idx - 1]
                pre_xml = preextracted_map.get(key_7z) if key_7z is not None else None
                try:
                    entry = materialize_flibrary_book(
                        inpx_path,
                        book,
                        cache_dir,
                        seven_zip_path=seven_zip_path,
                        books_dir=books_dir,
                        extra_sources=extra_sources,
                        extra_sources_disabled=extra_sources_disabled,
                        cancel_event=cancel_event,
                        search_roots=flibrary_roots,
                        archive_cache=archive_cache,
                        dir_index=dir_index,
                        preextracted_xml=pre_xml,
                        sidecar_cache=sidecar_cache,
                        prune_cache=False,
                    )
                    if entry is not None:
                        materialized_any = True
                        materialized_count += 1
                except Exception as exc:
                    logger.warning("Не удалось извлечь книгу из FLibrary 7z (%s): %s", book.get("file"), exc)
                    entry = None
                if cancel_event is not None and cancel_event.is_set():
                    cancelled = True
                    break
                if entry is None:
                    entry = resolve_book_source(
                        inpx_path,
                        book,
                        zip_cache=zip_cache,
                        books_dir=books_dir,
                        search_roots=inpx_roots,
                        path_cache=path_cache,
                        dir_index=dir_index,
                        verify_zip_entry=verify_zip_entry,
                    )
                    if entry is not None:
                        inpx_zip_count += 1
                if entry is not None:
                    resolved.append(entry)
                else:
                    missing.append(
                        (book.get("title") if isinstance(book, dict) else "")
                        or (book.get("file") if isinstance(book, dict) else "")
                        or "?"
                    )
        tr.step(
            "materialize_and_resolve",
            resolved=len(resolved),
            missing=len(missing),
            materialized_7z=materialized_count,
            resolved_inpx_zip=inpx_zip_count,
        )
        if materialized_any:
            removed = prune_flibrary_cache(cache_dir)
            tr.step("prune_cache", removed=removed)
        tr.set(
            status="cancel" if cancelled else "ok",
            resolved=len(resolved),
            missing=len(missing),
            materialized_7z=materialized_count,
            resolved_inpx_zip=inpx_zip_count,
        )
    return resolved, missing


@dataclass(frozen=True)
class FlibraryCollectionCheckResult:
    """Результат диагностики сжатой коллекции FLibrary (.inpx + .7z + covers/images + JXL + доп. источники)."""

    ok: bool
    inpx_exists: bool
    seven_zip_path: str | None
    archives_7z_count: int = 0
    covers_zip_count: int = 0
    images_zip_count: int = 0
    jxl_available: bool = False
    summary: str = ""
    extra_sources: dict[str, FlibraryExtraSourceInfo] = field(default_factory=dict)


def _count_files_with_ext(dir_path: str, ext: str) -> int:
    if not dir_path or not os.path.isdir(dir_path):
        return 0
    count = 0
    try:
        for name in os.listdir(dir_path):
            if name.lower().endswith(ext):
                count += 1
    except OSError:
        pass
    return count


def check_flibrary_collection(
    inpx_path: str,
    *,
    seven_zip_path: str = "",
    books_dir: str = "",
    extra_sources: dict[str, str] | None = None,
    extra_sources_disabled: tuple[str, ...] | list[str] | set[str] | None = None,
) -> FlibraryCollectionCheckResult:
    """Проверяет корректность сжатой коллекции FLibrary: файл .inpx, наличие 7z/7zz, .7z-архивов, JXL и доп. источников."""
    clean_inpx = str(inpx_path or "").strip()
    abs_inpx = os.path.abspath(os.path.expanduser(clean_inpx)) if clean_inpx else ""
    inpx_exists = bool(
        abs_inpx
        and os.path.isfile(prepare_windows_io_path(abs_inpx))
        and zipfile.is_zipfile(prepare_windows_io_path(abs_inpx))
    )
    exe = sevenzip.find_7z_executable(seven_zip_path)
    jxl_ok = sevenzip.is_jxl_decoder_available()
    resolved_extras = resolve_flibrary_extra_sources(
        abs_inpx,
        books_dir=books_dir,
        extra_sources=extra_sources,
        extra_sources_disabled=extra_sources_disabled,
        use_cache=False,
    )

    if not inpx_exists or not exe:
        return FlibraryCollectionCheckResult(
            ok=False,
            inpx_exists=inpx_exists,
            seven_zip_path=exe,
            jxl_available=jxl_ok,
            summary="invalid" if not inpx_exists else "7z missing",
            extra_sources=resolved_extras,
        )

    raw_books = str(books_dir or "").strip()
    lib_dir = os.path.abspath(os.path.expanduser(raw_books)) if raw_books else os.path.dirname(abs_inpx)
    seven_z_count = _count_files_with_ext(lib_dir, ".7z")
    zip_count = _count_files_with_ext(lib_dir, ".zip") if seven_z_count == 0 else 0
    covers_info = resolved_extras.get(FLIBRARY_EXTRA_COVERS_DIR)
    images_info = resolved_extras.get(FLIBRARY_EXTRA_IMAGES_DIR)
    covers_count = (
        _count_files_with_ext(covers_info.path, ".zip") if (covers_info and covers_info.exists) else 0
    )
    images_count = (
        _count_files_with_ext(images_info.path, ".zip") if (images_info and images_info.exists) else 0
    )
    parts = [
        f"7z: {os.path.basename(exe)}",
        f".zip: {zip_count}" if (seven_z_count == 0 and zip_count > 0) else f".7z: {seven_z_count}",
        f"covers: {covers_count}",
        f"images: {images_count}",
        "JXL: OK" if jxl_ok else "JXL: N/A",
    ]
    for extra_key, label in (
        (FLIBRARY_EXTRA_ANNOTATIONS, "annotations"),
        (FLIBRARY_EXTRA_COMPILATIONS, "compilations"),
        (FLIBRARY_EXTRA_REVIEWS_DIR, "reviews"),
    ):
        ex_info = resolved_extras.get(extra_key)
        if ex_info and ex_info.exists:
            if extra_key == FLIBRARY_EXTRA_REVIEWS_DIR:
                rev_archives = list_flibrary_review_archives(ex_info.path)
                parts.append(f"reviews: OK ({len(rev_archives)})" if rev_archives else "reviews: OK")
            else:
                parts.append(f"{label}: OK")
    return FlibraryCollectionCheckResult(
        ok=True,
        inpx_exists=True,
        seven_zip_path=exe,
        archives_7z_count=seven_z_count,
        covers_zip_count=covers_count,
        images_zip_count=images_count,
        jxl_available=jxl_ok,
        summary=", ".join(parts),
        extra_sources=resolved_extras,
    )
