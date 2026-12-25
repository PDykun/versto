"""Разбор записей INPX-архивов, поиск физических источников книг и извлечение превью."""

import os
import re
import threading
import time
import zipfile
from collections import OrderedDict

from core.fb2_processor import extract_cover_from_fb2, load_book_xml, parse_metadata
from core.logger import debug_event, get_logger, trace_action
from core.zip_security import (
    get_cached_zip_dir,
    is_real_zipfile_class,
    iter_zip_entry_lines_streaming,
    open_zipfile_buffered,
    open_zipfile_buffered_pair,
    read_zip_entry_streaming,
    store_cached_zip_dir,
)

logger = get_logger("inpx_library")

MAX_INPX_ENTRY_BYTES = 128 * 1024 * 1024  # 128 МБ лимит на один .inp-файл (защита от zip-bomb)
MAX_INPX_TOTAL_UNCOMPRESSED_BYTES = 1024 * 1024 * 1024  # 1 ГБ кумулятивный лимит на весь INPX-архив

# Каноническая схема MyHomeLib / Flibusta / Lib.rus.ec (14 колонок без structure.info)
DEFAULT_INP_FIELDS = (
    "AUTHOR",
    "GENRE",
    "TITLE",
    "SERIES",
    "SERNO",
    "FILE",
    "SIZE",
    "LIBID",
    "DEL",
    "EXT",
    "DATE",
    "LANG",
    "LIBRATE",
    "KEYWORDS",
)

_LANG_CODE_RE = re.compile(r"^[a-z]{2,3}(?:-[a-z0-9]{2,4})?$")


def _split_inpx_authors(raw_author):
    """Разбирает поле AUTHOR формата 'Фамилия,Имя,Отчество:Фамилия2,Имя2:' в список уникальных имён."""
    if not raw_author:
        return []
    authors = []
    seen = set()
    for chunk in str(raw_author).split(":"):
        parts = [p.strip() for p in chunk.split(",") if p.strip()]
        if parts:
            name = " ".join(parts)
            low = name.lower()
            if low not in seen:
                seen.add(low)
                authors.append(name)
    return authors


def _split_inpx_genres(raw_genres):
    """Разбирает 'sf_fantasy:prose:' в список уникальных кодов жанров в нижнем регистре."""
    if not raw_genres:
        return []
    out = []
    seen = set()
    for g in str(raw_genres).split(":"):
        code = g.strip().lower()
        if code and code not in seen:
            seen.add(code)
            out.append(code)
    return out


def _parse_serno_int(serno_str):
    s = str(serno_str or "").strip()
    if s.isdigit():
        return int(s)
    m = re.match(r"^(\d+)", s)
    return int(m.group(1)) if m else 999999


def _parse_int_clamped(val_str, min_val=0, max_val=None):
    s = str(val_str or "").strip()
    try:
        n = int(s)
    except (TypeError, ValueError):
        return min_val
    if n < min_val:
        return min_val
    if max_val is not None and n > max_val:
        return max_val
    return n


def _parse_size_int(size_str):
    return _parse_int_clamped(size_str, min_val=0)


def _read_zip_entry_text(zf, info, max_bytes=MAX_INPX_ENTRY_BYTES, budget=None):
    data = read_zip_entry_streaming(zf, info, max_bytes=max_bytes, budget=budget)
    return data.decode("utf-8", errors="replace")


def _iter_zip_entry_lines(zf, info, max_bytes=MAX_INPX_ENTRY_BYTES, budget=None):
    """Потоково читает строки из записи .inp чанками с контролем фактического размера и бюджета архива."""
    yield from iter_zip_entry_lines_streaming(zf, info, max_bytes=max_bytes, budget=budget)


def _parse_structure_info(zf, budget=None):
    for info in zf.infolist():
        if info.filename.lower() == "structure.info":
            text = _read_zip_entry_text(zf, info, max_bytes=65536, budget=budget).strip()
            if text:
                sep = ";" if ";" in text else ","
                cols = [c.strip().upper() for c in text.split(sep) if c.strip()]
                if cols:
                    return tuple(cols)
    return DEFAULT_INP_FIELDS


def _parse_collection_and_version(zf, budget=None):
    collection_name = ""
    version_str = ""
    for info in zf.infolist():
        low = info.filename.lower()
        if low == "collection.info":
            text = _read_zip_entry_text(zf, info, max_bytes=65536, budget=budget)
            lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
            if lines:
                collection_name = lines[0]
        elif low == "version.info":
            text = _read_zip_entry_text(zf, info, max_bytes=4096, budget=budget).strip()
            if text:
                version_str = text.splitlines()[0].strip()
    return collection_name, version_str


def _is_within_dir(root_real, candidate_path):
    """Проверяет, что реальный путь candidate_path находится внутри root_real (защита от path traversal)."""
    try:
        cand_real = os.path.realpath(candidate_path)
        return os.path.commonpath([root_real, cand_real]) == root_real
    except (ValueError, OSError):
        return False


_PREVIEW_ZIP_CACHE_MAX = 16
_PREVIEW_ZIP_CACHE_LOCK = threading.Lock()
_PREVIEW_ZIP_ENTRY_CACHE: OrderedDict[tuple[str, int, int], tuple[set[str], dict[str, str]]] = OrderedDict()


def _get_dir_files_index(dir_path, dir_index):
    """Возвращает {name_lower: exact_name} для файлов в dir_path с однократным os.scandir на пакет."""
    if not dir_path:
        return {}
    norm_dir = os.path.normcase(os.path.abspath(dir_path))
    if isinstance(dir_index, dict) and norm_dir in dir_index:
        return dir_index[norm_dir]
    t0 = time.perf_counter() if logger.isEnabledFor(10) else 0.0
    entries = {}
    ok = True
    try:
        with os.scandir(dir_path) as it:
            for de in it:
                entries[de.name.lower()] = de.name
    except OSError:
        ok = False
        entries = {}
    if isinstance(dir_index, dict):
        dir_index[norm_dir] = entries
    if t0:
        debug_event(
            logger,
            "inpx.dir_scan",
            dir=dir_path,
            exists=ok,
            entries=len(entries),
            duration_ms=(time.perf_counter() - t0) * 1000.0,
        )
    return entries


def _get_zip_entry_lookup(
    zip_path,
    zip_cache=None,
    *,
    use_preview_lru=False,
    open_zip_out=None,
    cancel_event=None,
):
    """Возвращает кортеж (exact_names_set, base_lower_to_name) для ZIP-архива с опциональным кэшем.

    Если передан ``open_zip_out`` (dict), при свежем открытии ``ZipFile`` объект сохраняется
    в ``open_zip_out["zf"]`` (и путь в ``open_zip_out["path"]``), и вызывающий код обязан
    закрыть его в ``finally``.
    """
    if cancel_event is not None and cancel_event.is_set():
        return (set(), {})
    norm_key = os.path.normcase(os.path.abspath(zip_path))
    if isinstance(zip_cache, dict) and norm_key in zip_cache:
        return zip_cache[norm_key]

    lru_key = None
    if use_preview_lru:
        try:
            st = os.stat(zip_path)
            lru_key = (norm_key, int(st.st_mtime_ns), int(st.st_size))
        except OSError:
            lru_key = None
        if lru_key is not None:
            with _PREVIEW_ZIP_CACHE_LOCK:
                cached = _PREVIEW_ZIP_ENTRY_CACHE.get(lru_key)
                if cached is not None:
                    _PREVIEW_ZIP_ENTRY_CACHE.move_to_end(lru_key)
                    if isinstance(zip_cache, dict):
                        zip_cache[norm_key] = cached
                    debug_event(logger, "inpx.zip_lookup", archive=zip_path, cache="preview_lru_hit", entries=len(cached[0]))
                    return cached

    real_zf = is_real_zipfile_class()
    if real_zf:
        cached_cd = get_cached_zip_dir(zip_path)
        if cached_cd is not None:
            exact = set(cached_cd.by_name.keys())
            by_base_low = {}
            for name in cached_cd.by_name:
                low = os.path.basename(name.replace("\\", "/")).lower()
                by_base_low.setdefault(low, name)
            lookup = (exact, by_base_low)
            if isinstance(zip_cache, dict):
                zip_cache[norm_key] = lookup
            if lru_key is not None and exact:
                with _PREVIEW_ZIP_CACHE_LOCK:
                    _PREVIEW_ZIP_ENTRY_CACHE[lru_key] = lookup
                    _PREVIEW_ZIP_ENTRY_CACHE.move_to_end(lru_key)
                    while len(_PREVIEW_ZIP_ENTRY_CACHE) > _PREVIEW_ZIP_CACHE_MAX:
                        _PREVIEW_ZIP_ENTRY_CACHE.popitem(last=False)
            debug_event(logger, "inpx.zip_lookup", archive=zip_path, cache="cd_cache_hit", entries=len(exact))
            return lookup

    if cancel_event is not None and cancel_event.is_set():
        return (set(), {})
    t0 = time.perf_counter() if logger.isEnabledFor(10) else 0.0
    zf = None
    fp = None
    handed_off = False
    try:
        zf, fp = open_zipfile_buffered_pair(zip_path)
        if cancel_event is not None and cancel_event.is_set():
            return (set(), {})
        if real_zf:
            store_cached_zip_dir(zip_path, zf)
        names = zf.namelist()
        exact = set(names)
        by_base_low = {}
        for name in names:
            low = os.path.basename(name.replace("\\", "/")).lower()
            by_base_low.setdefault(low, name)
        lookup = (exact, by_base_low)
        if isinstance(open_zip_out, dict):
            prev_zf = open_zip_out.get("zf")
            prev_fp = open_zip_out.get("fp")
            if prev_zf is not None:
                try:
                    prev_zf.close()
                except OSError:
                    pass
            if prev_fp is not None:
                try:
                    prev_fp.close()
                except OSError:
                    pass
            open_zip_out["zf"] = zf
            open_zip_out["fp"] = fp
            open_zip_out["path"] = zip_path
            handed_off = True
        if t0:
            debug_event(
                logger,
                "inpx.zip_lookup",
                archive=zip_path,
                cache="miss",
                entries=len(names),
                handed_off=handed_off,
                duration_ms=(time.perf_counter() - t0) * 1000.0,
            )
    except (OSError, zipfile.BadZipFile) as e:
        logger.debug("Не удалось прочитать ZIP-архив библиотеки %s: %s", zip_path, e)
        lookup = (set(), {})
    finally:
        if not handed_off:
            if zf is not None:
                try:
                    zf.close()
                except OSError:
                    pass
            if fp is not None:
                try:
                    fp.close()
                except OSError:
                    pass
    if isinstance(zip_cache, dict):
        zip_cache[norm_key] = lookup
    if lru_key is not None and lookup[0]:
        with _PREVIEW_ZIP_CACHE_LOCK:
            _PREVIEW_ZIP_ENTRY_CACHE[lru_key] = lookup
            _PREVIEW_ZIP_ENTRY_CACHE.move_to_end(lru_key)
            while len(_PREVIEW_ZIP_ENTRY_CACHE) > _PREVIEW_ZIP_CACHE_MAX:
                _PREVIEW_ZIP_ENTRY_CACHE.popitem(last=False)
    return lookup


def _find_zip_entry_name(
    zip_path,
    file_stem,
    ext,
    zip_cache=None,
    *,
    use_preview_lru=False,
    open_zip_out=None,
    cancel_event=None,
):
    """Возвращает точное имя записи внутри ZIP-архива (<file>.<ext> или совпадение без учёта регистра)."""
    target = f"{file_stem}.{ext}" if ext else file_stem
    exact, by_base_low = _get_zip_entry_lookup(
        zip_path,
        zip_cache=zip_cache,
        use_preview_lru=use_preview_lru,
        open_zip_out=open_zip_out,
        cancel_event=cancel_event,
    )
    if target in exact:
        return target
    hit = by_base_low.get(target.lower())
    if hit:
        return hit
    if ext:
        return by_base_low.get(f"{file_stem.lower()}.{ext.lower()}")
    return None


def build_inpx_library_meta(book_row):
    """Формирует нормализованный словарь метаданных каталога из строки INPX."""
    if not isinstance(book_row, dict):
        return {}
    genres_raw = str(book_row.get("genres") or "").strip()
    genres = [g.strip().lower() for g in genres_raw.split(",") if g.strip()] if genres_raw else []
    series = str(book_row.get("series") or "").strip()
    serno = str(book_row.get("serno") or "").strip() if series else ""
    return {
        "author": str(book_row.get("author") or "").strip(),
        "title": str(book_row.get("title") or "").strip(),
        "series": series,
        "num": serno,
        "genres": genres,
        "lang": str(book_row.get("lang") or "").strip().lower(),
        "author_order": "last_first",
    }


def _build_inpx_search_roots(inpx_path, books_dir=""):
    """Возвращает упорядоченный список (base_dir, real_dir) для поиска архивов и файлов книг."""
    roots = []
    seen = set()
    raw_books = str(books_dir or "").strip()
    if raw_books:
        b_abs = os.path.abspath(os.path.expanduser(raw_books))
        if os.path.isdir(b_abs):
            seen.add(os.path.normcase(b_abs))
            roots.append((b_abs, os.path.realpath(b_abs)))
    if inpx_path:
        inpx_dir = os.path.dirname(os.path.abspath(inpx_path))
        if os.path.isdir(inpx_dir) and os.path.normcase(inpx_dir) not in seen:
            roots.append((inpx_dir, os.path.realpath(inpx_dir)))
    return roots


def _cached_is_valid_file(cand, root_real, path_cache, dir_index=None):
    if dir_index is not None:
        parent_dir = os.path.dirname(cand)
        base_low = os.path.basename(cand).lower()
        dir_files = _get_dir_files_index(parent_dir, dir_index)
        if base_low not in dir_files:
            return False
    if path_cache is None:
        return os.path.isfile(cand) and _is_within_dir(root_real, cand)
    norm = os.path.normcase(os.path.abspath(cand))
    hit = path_cache.get(norm)
    if hit is not None:
        return hit
    ok = bool(os.path.isfile(cand) and _is_within_dir(root_real, cand))
    path_cache[norm] = ok
    return ok


def resolve_book_source(
    inpx_path,
    book_row,
    zip_cache=None,
    books_dir="",
    *,
    search_roots=None,
    path_cache=None,
    dir_index=None,
    use_preview_lru=False,
    verify_zip_entry=True,
    open_zip_out=None,
    cancel_event=None,
):
    """
    Находит физический путь к книге из записи INPX:
    возвращает dict {'path', 'archive_entry', 'display_name', 'from_library', 'library_meta'} или None,
    если файл/архив не найден.
    """
    if not inpx_path or not isinstance(book_row, dict):
        return None
    if cancel_event is not None and cancel_event.is_set():
        return None
    roots = search_roots if search_roots is not None else _build_inpx_search_roots(inpx_path, books_dir=books_dir)
    if not roots:
        return None

    file_stem = str(book_row.get("file") or "").strip()
    ext = str(book_row.get("ext") or "fb2").strip().lstrip(".") or "fb2"
    folder = str(book_row.get("folder") or "").strip().replace("\\", "/")
    inp_name = str(book_row.get("inp_name") or "").strip()
    if not file_stem:
        return None

    library_meta = build_inpx_library_meta(book_row)
    raw_size = _parse_size_int(book_row.get("size"))
    file_size = raw_size if raw_size > 0 else None

    # 1. Кандидаты ZIP-архивов
    zip_names = []
    if folder:
        f_clean = folder.strip("/")
        f_low = f_clean.lower()
        if f_low.endswith(".zip"):
            zip_names.append(f_clean)
        elif f_low.endswith(".7z"):
            zip_names.append(f"{f_clean[:-3]}.zip")
        else:
            zip_names.append(f"{f_clean}.zip")
    if inp_name:
        inp_zip = f"{inp_name}.zip"
        if inp_zip not in zip_names:
            zip_names.append(inp_zip)

    search_subdirs = ("", "fb2", "arch", "archives", "books")
    checked_zips = set()
    for base_dir, root_real in roots:
        for zname in zip_names:
            for sub in search_subdirs:
                cand = os.path.join(base_dir, sub, zname) if sub else os.path.join(base_dir, zname)
                norm = os.path.normcase(os.path.abspath(cand))
                if norm in checked_zips:
                    continue
                checked_zips.add(norm)
                if cancel_event is not None and cancel_event.is_set():
                    return None
                if _cached_is_valid_file(cand, root_real, path_cache, dir_index=dir_index):
                    if not verify_zip_entry:
                        entry_name = f"{file_stem}.{ext}" if ext else file_stem
                        return {
                            "path": cand,
                            "archive_entry": entry_name,
                            "archive_entry_unverified": True,
                            "display_name": f"{os.path.basename(cand)} / {entry_name}",
                            "from_library": True,
                            "library_meta": library_meta,
                            "file_size": file_size,
                        }
                    entry = _find_zip_entry_name(
                        cand,
                        file_stem,
                        ext,
                        zip_cache=zip_cache,
                        use_preview_lru=use_preview_lru,
                        open_zip_out=open_zip_out,
                        cancel_event=cancel_event,
                    )
                    if entry:
                        entry_name = os.path.basename(entry.replace("\\", "/"))
                        return {
                            "path": cand,
                            "archive_entry": entry,
                            "display_name": f"{os.path.basename(cand)} / {entry_name}",
                            "from_library": True,
                            "library_meta": library_meta,
                            "file_size": file_size,
                        }

    # 2. Распакованные файлы на диске
    filename = f"{file_stem}.{ext}"
    for base_dir, root_real in roots:
        plain_candidates = []
        if folder and not folder.lower().endswith(".zip"):
            plain_candidates.append(os.path.join(base_dir, folder.strip("/"), filename))
        if inp_name:
            plain_candidates.append(os.path.join(base_dir, inp_name, filename))
        plain_candidates.append(os.path.join(base_dir, filename))
        for sub in ("fb2", "books"):
            plain_candidates.append(os.path.join(base_dir, sub, filename))

        for cand in plain_candidates:
            if _cached_is_valid_file(cand, root_real, path_cache, dir_index=dir_index):
                return {
                    "path": cand,
                    "archive_entry": None,
                    "display_name": os.path.basename(cand),
                    "from_library": True,
                    "library_meta": library_meta,
                    "file_size": file_size,
                }

    return None


def resolve_book_sources(
    inpx_path,
    book_rows,
    books_dir="",
    *,
    cancel_event=None,
    progress_callback=None,
    verify_zip_entry=True,
):
    """Пакетно находит источники для списка книг INPX, переиспользуя индекс директорий и ZIP-архивов."""
    rows = list(book_rows or [])
    total = len(rows)
    with trace_action(
        logger,
        "inpx.resolve_sources",
        books=total,
        inpx=inpx_path,
        books_dir=books_dir or None,
        verify_zip_entry=verify_zip_entry,
    ) as tr:
        search_roots = _build_inpx_search_roots(inpx_path, books_dir=books_dir)
        path_cache = {}
        dir_index = {}
        zip_cache = {}
        resolved = []
        missing = []
        cancelled = False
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
            src = resolve_book_source(
                inpx_path,
                book,
                zip_cache=zip_cache,
                books_dir=books_dir,
                search_roots=search_roots,
                path_cache=path_cache,
                dir_index=dir_index,
                verify_zip_entry=verify_zip_entry,
            )
            if src is not None:
                resolved.append(src)
            else:
                missing.append(
                    (book.get("title") if isinstance(book, dict) else "")
                    or (book.get("file") if isinstance(book, dict) else "")
                    or "?"
                )
        if tr.enabled:
            unique_archives = len({s["path"] for s in resolved if s.get("archive_entry")})
            plain_files = sum(1 for s in resolved if not s.get("archive_entry"))
            tr.set(
                status="cancel" if cancelled else "ok",
                resolved=len(resolved),
                missing=len(missing),
                unique_archives=unique_archives,
                plain_files=plain_files,
                dirs_scanned=len(dir_index),
                zip_cd_opened=len(zip_cache),
            )
    return resolved, missing


def load_book_preview_details(inpx_path, book_row, books_dir="", *, cancel_event=None):
    """Извлекает аннотацию, обложку и физический путь к файлу/архиву для панели предпросмотра библиотеки."""
    file_stem = str(book_row.get("file") or "").strip() if isinstance(book_row, dict) else ""
    with trace_action(logger, "inpx.preview", file=file_stem, inpx=inpx_path) as tr:
        res = _load_book_preview_details_impl(inpx_path, book_row, books_dir=books_dir, cancel_event=cancel_event)
        if tr.enabled:
            tr.set(
                status="cancel" if (cancel_event is not None and cancel_event.is_set()) else ("ok" if res.get("found") else "skip"),
                path=res.get("path") or None,
                archive_entry=res.get("archive_entry"),
                has_annotation=bool(res.get("annotation")),
                cover_bytes=len(res["cover_bytes"]) if res.get("cover_bytes") else 0,
            )
        return res


def _load_book_preview_details_impl(inpx_path, book_row, books_dir="", *, cancel_event=None):
    from core.fb2.xml_io import _parse_fb2_root

    result = {
        "found": False,
        "path": "",
        "archive_entry": None,
        "archive_size": 0,
        "annotation": "",
        "cover_bytes": None,
        "cover_mime": None,
    }
    if cancel_event is not None and cancel_event.is_set():
        return result

    open_zip_out = {}
    try:
        src = resolve_book_source(
            inpx_path,
            book_row,
            books_dir=books_dir,
            use_preview_lru=True,
            open_zip_out=open_zip_out,
            cancel_event=cancel_event,
        )
        if not src or (cancel_event is not None and cancel_event.is_set()):
            return result
        result["found"] = True
        result["path"] = src["path"]
        result["archive_entry"] = src["archive_entry"]
        try:
            result["archive_size"] = os.path.getsize(src["path"])
        except OSError:
            result["archive_size"] = 0

        ext = str(book_row.get("ext") or "").strip().lstrip(".").lower()
        src_name = str(src.get("archive_entry") or src.get("path") or "").lower()
        is_comic = ext in ("cbz", "cbr") or src_name.endswith((".cbz", ".cbr"))
        is_fb3 = ext == "fb3" or src_name.endswith(".fb3")

        reused_zf = (
            open_zip_out.get("zf")
            if open_zip_out.get("zf") is not None and open_zip_out.get("path") == src["path"]
            else None
        )

        try:
            if is_comic:
                from core.comic_importer import MAX_COMIC_ARCHIVE_TOTAL_BYTES, inspect_comic

                if src["archive_entry"] is None:
                    info = inspect_comic(src["path"])
                else:
                    import tempfile

                    comic_ext = ".cbr" if src_name.endswith(".cbr") else ".cbz"
                    tmp_path = None
                    try:
                        if reused_zf is not None:
                            raw_comic = read_zip_entry_streaming(
                                reused_zf,
                                reused_zf.getinfo(src["archive_entry"]),
                                max_bytes=MAX_COMIC_ARCHIVE_TOTAL_BYTES,
                                cancel_event=cancel_event,
                            )
                        else:
                            with open_zipfile_buffered(src["path"]) as zf:
                                raw_comic = read_zip_entry_streaming(
                                    zf,
                                    zf.getinfo(src["archive_entry"]),
                                    max_bytes=MAX_COMIC_ARCHIVE_TOTAL_BYTES,
                                    cancel_event=cancel_event,
                                )
                        fd, tmp_path = tempfile.mkstemp(prefix="fbc_inpx_comic_", suffix=comic_ext)
                        os.close(fd)
                        with open(tmp_path, "wb") as fh:
                            fh.write(raw_comic)
                        info = inspect_comic(tmp_path)
                    finally:
                        if tmp_path and os.path.exists(tmp_path):
                            try:
                                os.remove(tmp_path)
                            except OSError:
                                pass
                meta = info.get("meta") or {}
                result["annotation"] = (meta.get("annotation") or "").strip()
                result["cover_bytes"] = info.get("cover_bytes")
                result["cover_mime"] = info.get("cover_mime")
            elif is_fb3:
                from core.epub_xml_utils import _MAX_TOTAL_UNCOMPRESSED_BYTES
                from core.fb3_importer import extract_fb3_metadata_and_cover

                if src["archive_entry"] is None:
                    meta, cover_bytes, cover_mime = extract_fb3_metadata_and_cover(src["path"])
                else:
                    if reused_zf is not None:
                        raw_fb3 = read_zip_entry_streaming(
                            reused_zf,
                            reused_zf.getinfo(src["archive_entry"]),
                            max_bytes=_MAX_TOTAL_UNCOMPRESSED_BYTES,
                            cancel_event=cancel_event,
                        )
                    else:
                        with open_zipfile_buffered(src["path"]) as zf:
                            raw_fb3 = read_zip_entry_streaming(
                                zf,
                                zf.getinfo(src["archive_entry"]),
                                max_bytes=_MAX_TOTAL_UNCOMPRESSED_BYTES,
                                cancel_event=cancel_event,
                            )
                    meta, cover_bytes, cover_mime = extract_fb3_metadata_and_cover(
                        raw_fb3, source_name=src["archive_entry"]
                    )
                result["annotation"] = (meta.get("annotation") or "").strip()
                result["cover_bytes"] = cover_bytes
                result["cover_mime"] = cover_mime
            else:
                if cancel_event is not None and cancel_event.is_set():
                    return result
                if reused_zf is not None:
                    xml_bytes = load_book_xml(
                        src["path"], src["archive_entry"], zf=reused_zf, cancel_event=cancel_event
                    )
                else:
                    xml_bytes = load_book_xml(src["path"], src["archive_entry"], cancel_event=cancel_event)
                if xml_bytes and not (cancel_event is not None and cancel_event.is_set()):
                    root = _parse_fb2_root(xml_bytes)
                    meta = parse_metadata(xml_bytes, root=root)
                    result["annotation"] = (meta.get("annotation") or "").strip()
                    if cancel_event is not None and cancel_event.is_set():
                        return result
                    cover_bytes, cover_mime = extract_cover_from_fb2(xml_bytes, root=root)
                    result["cover_bytes"] = cover_bytes
                    result["cover_mime"] = cover_mime
        except InterruptedError:
            return result
        except Exception as e:
            logger.debug("Не удалось извлечь аннотацию/обложку для %s: %s", src.get("display_name"), e)
        return result
    finally:
        held_zf = open_zip_out.get("zf")
        if held_zf is not None:
            try:
                held_zf.close()
            except OSError:
                pass
        held_fp = open_zip_out.get("fp")
        if held_fp is not None:
            try:
                held_fp.close()
            except OSError:
                pass
