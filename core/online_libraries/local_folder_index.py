"""Индексация, классификация форматов и извлечение метаданных/превью для локальной папки-библиотеки."""

from __future__ import annotations

import json
import os
import re
import time
import zipfile
from collections.abc import Callable, Mapping
from typing import Any

from core.comic_importer import (
    MAX_COMIC_XML_BYTES,
    _list_comic_image_entries,
    _select_comic_info_entry,
    inspect_comic,
    parse_comic_info_xml,
)
from core.comic_rar import is_zip_renamed_as_cbr
from core.doc_common import _infer_author_title_from_filename
from core.epub_opf import _find_opf_path, _parse_opf_package
from core.epub_xml_utils import _effective_build_zip_index, _effective_zip_limits
from core.fb2.metadata import (
    parse_metadata as parse_fb2_metadata,
)
from core.fb2.xml_io import extract_cover_from_fb2, load_book_xml
from core.fb3_importer import extract_fb3_metadata_and_cover
from core.fs_utils import ensure_within_dir, prepare_windows_io_path, split_ebook_ext
from core.logger import get_logger
from core.metadata_models import parse_comic_query
from core.online_libraries.base import OnlineLibraryError
from core.online_libraries.models import (
    MEDIA_TYPE_COMIC,
    MEDIA_TYPE_TEXT,
    RemoteBook,
)
from core.zip_security import (
    DEFAULT_MAX_COMPRESSION_RATIO,
    DEFAULT_MAX_ZIP_ENTRIES,
    ZipReadBudget,
    ZipSecurityError,
    is_zip_symlink,
    normalize_safe_zip_path,
    read_zip_entry_streaming,
    validate_zip_entries_count,
)

logger = get_logger("online_libraries.local_folder")

LOCAL_TEXT_FORMATS = frozenset(
    {
        "fb2",
        "fb2.zip",
        "fb3",
        "fb3.zip",
        "epub",
        "mobi",
        "prc",
        "azw",
        "azw3",
        "docx",
        "rtf",
        "txt",
        "md",
    }
)
LOCAL_COMIC_FORMATS = frozenset({"cbz", "cbr", "pdf"})
LOCAL_SUPPORTED_FORMATS = LOCAL_TEXT_FORMATS | LOCAL_COMIC_FORMATS
LOCAL_WRITABLE_FORMATS = frozenset({"cbz", "fb2", "fb2.zip", "fb3", "epub", "docx", "md"})

_SKIP_DIR_NAMES = frozenset({"__macosx", ".git", ".svn", ".hg", "@eadir", "#recycle", "$recycle.bin"})
_SKIP_FILE_NAMES = frozenset({"thumbs.db", ".ds_store", "desktop.ini"})

_FB2_HEAD_READ_BYTES = 256 * 1024  # 256 КБ достаточно для <description> любого FB2
_FB2_DESC_END_RE = re.compile(rb"</(?:[A-Za-z0-9_.-]+:)?description\s*>", re.IGNORECASE)


def classify_local_file_format(filename: str) -> tuple[str, str] | None:
    """Возвращает ``(format_name, media_type)`` для поддерживаемого файла или ``None``."""
    name = str(filename or "").strip()
    if not name or name.startswith(".") or name.lower() in _SKIP_FILE_NAMES:
        return None
    _stem, ext = split_ebook_ext(name)
    fmt = ext.lower().lstrip(".")
    if fmt in LOCAL_COMIC_FORMATS:
        return fmt, MEDIA_TYPE_COMIC
    if fmt in LOCAL_TEXT_FORMATS:
        return fmt, MEDIA_TYPE_TEXT
    return None


def _is_hidden_or_system_name(name: str) -> bool:
    low = str(name or "").strip().lower()
    if not low or low.startswith("."):
        return True
    return low in _SKIP_DIR_NAMES or low in _SKIP_FILE_NAMES


def _format_person_name(first: str = "", mid: str = "", last: str = "") -> str:
    parts = [str(p or "").strip() for p in (first, mid, last) if str(p or "").strip()]
    return " ".join(parts)


def _fallback_filename_meta(filepath: str) -> dict[str, Any]:
    authors_tuples, title = _infer_author_title_from_filename(filepath)
    authors = [
        _format_person_name(f, m, l)
        for f, m, l in authors_tuples
        if _format_person_name(f, m, l)
    ]
    return {
        "title": title,
        "authors": tuple(authors),
        "series": "",
        "series_index": "",
        "genres": (),
        "lang": "",
        "annotation": "",
        "year": "",
        "extra": {},
    }


def _extract_fb2_head_bytes(filepath: str, is_zip: bool) -> bytes:
    io_path = prepare_windows_io_path(filepath)
    if not is_zip:
        with open(io_path, "rb") as fh:
            return fh.read(_FB2_HEAD_READ_BYTES)
    with zipfile.ZipFile(io_path, "r") as zf:
        infos = validate_zip_entries_count(zf, max_entries=DEFAULT_MAX_ZIP_ENTRIES)
        target = next(
            (i for i in infos if not i.is_dir() and i.filename.lower().endswith(".fb2")),
            None,
        )
        if target is None:
            return b""
        if not normalize_safe_zip_path(target.filename):
            raise ZipSecurityError(f"Unsafe ZIP entry path: {target.filename}")
        if is_zip_symlink(target):
            raise ZipSecurityError(f"ZIP symlink entry is not allowed: {target.filename}")
        if target.compress_type != zipfile.ZIP_STORED:
            compressed = max(1, int(target.compress_size or 0))
            head_declared = min(int(target.file_size or 0), _FB2_HEAD_READ_BYTES)
            if head_declared > 0 and (head_declared / compressed) > DEFAULT_MAX_COMPRESSION_RATIO:
                raise ZipSecurityError(
                    f"ZIP entry compression ratio exceeds safety limit: {target.filename}"
                )
        with zf.open(target, "r") as member:
            raw = member.read(_FB2_HEAD_READ_BYTES)
        if target.compress_type != zipfile.ZIP_STORED and len(raw) > 0:
            compressed = max(1, int(target.compress_size or 0))
            if (len(raw) / compressed) > DEFAULT_MAX_COMPRESSION_RATIO:
                raise ZipSecurityError(
                    f"ZIP entry compression ratio exceeds safety limit: {target.filename}"
                )
        return raw


def _slice_fb2_description_document(raw_head: bytes) -> bytes:
    """Если прочитан не весь FB2, аккуратно закрывает корневой элемент после ``</description>``."""
    if not raw_head:
        return b""
    m = _FB2_DESC_END_RE.search(raw_head)
    if m is None:
        return raw_head
    prefix = raw_head[: m.end()]
    if b"</FictionBook>" in raw_head:
        return raw_head
    return prefix + b"</FictionBook>"


def _extract_fb2_meta(filepath: str, *, is_zip: bool) -> dict[str, Any]:
    raw_head = _extract_fb2_head_bytes(filepath, is_zip=is_zip)
    if not raw_head:
        return _fallback_filename_meta(filepath)
    meta = parse_fb2_metadata(_slice_fb2_description_document(raw_head))
    author = _format_person_name(meta.get("first", ""), meta.get("mid", ""), meta.get("last", ""))
    title = str(meta.get("title") or "").strip()
    if not title:
        fb = _fallback_filename_meta(filepath)
        title = fb["title"]
        if not author and fb["authors"]:
            author = fb["authors"][0]
    extra: dict[str, Any] = {}
    if meta.get("publisher"):
        extra["publisher"] = str(meta["publisher"]).strip()
    if meta.get("isbn"):
        extra["isbn"] = str(meta["isbn"]).strip()
    return {
        "title": title,
        "authors": (author,) if author else (),
        "series": str(meta.get("series") or "").strip(),
        "series_index": str(meta.get("num") or "").strip(),
        "genres": tuple(str(g).strip() for g in (meta.get("genres") or ()) if str(g).strip()),
        "lang": str(meta.get("lang") or "").strip().lower(),
        "annotation": str(meta.get("annotation") or "").strip(),
        "year": "",
        "extra": extra,
    }


def _extract_fb3_meta(filepath: str) -> dict[str, Any]:
    io_path = prepare_windows_io_path(filepath)
    meta, _cover_bytes, _cover_mime = extract_fb3_metadata_and_cover(io_path, include_cover=False)
    author = _format_person_name(meta.get("first", ""), meta.get("mid", ""), meta.get("last", ""))
    title = str(meta.get("title") or "").strip()
    if not title:
        fb = _fallback_filename_meta(filepath)
        title = fb["title"]
        if not author and fb["authors"]:
            author = fb["authors"][0]
    extra: dict[str, Any] = {}
    if meta.get("publisher"):
        extra["publisher"] = str(meta["publisher"]).strip()
    if meta.get("isbn"):
        extra["isbn"] = str(meta["isbn"]).strip()
    return {
        "title": title,
        "authors": (author,) if author else (),
        "series": str(meta.get("series") or "").strip(),
        "series_index": str(meta.get("num") or "").strip(),
        "genres": tuple(str(g).strip() for g in (meta.get("genres") or ()) if str(g).strip()),
        "lang": str(meta.get("lang") or "").strip().lower(),
        "annotation": str(meta.get("annotation") or "").strip(),
        "year": "",
        "extra": extra,
    }


def _extract_epub_meta(filepath: str) -> dict[str, Any]:
    io_path = prepare_windows_io_path(filepath)
    _, max_entry, max_total = _effective_zip_limits()
    budget = ZipReadBudget(max_total_bytes=max_total, max_entry_bytes=max_entry)
    with zipfile.ZipFile(io_path, "r") as zf:
        zindex = _effective_build_zip_index(zf)
        opf_path = _find_opf_path(zf, zindex, budget=budget)
        pkg = _parse_opf_package(zf, zindex, opf_path, budget=budget)
    authors_raw = pkg.get("authors") or []
    authors = [
        _format_person_name(f, m, l)
        for f, m, l in authors_raw
        if _format_person_name(f, m, l)
    ]
    title = str(pkg.get("title") or "").strip()
    if not title:
        fb = _fallback_filename_meta(filepath)
        title = fb["title"]
        if not authors and fb["authors"]:
            authors = list(fb["authors"])
    extra: dict[str, Any] = {}
    if pkg.get("publisher"):
        extra["publisher"] = str(pkg["publisher"]).strip()
    if pkg.get("isbn"):
        extra["isbn"] = str(pkg["isbn"]).strip()
    return {
        "title": title,
        "authors": tuple(authors),
        "series": str(pkg.get("series") or "").strip(),
        "series_index": str(pkg.get("series_num") or "").strip(),
        "genres": tuple(str(g).strip() for g in (pkg.get("genres") or ()) if str(g).strip()),
        "lang": str(pkg.get("lang") or "").strip().lower(),
        "annotation": str(pkg.get("annotation") or "").strip(),
        "year": "",
        "extra": extra,
    }


def _extract_cbz_meta(filepath: str) -> dict[str, Any]:
    io_path = prepare_windows_io_path(filepath)
    with zipfile.ZipFile(io_path, "r") as zf:
        infos = validate_zip_entries_count(zf, max_entries=DEFAULT_MAX_ZIP_ENTRIES)
        image_entries = _list_comic_image_entries(infos)
        ci_info = _select_comic_info_entry(infos)
        parsed: dict[str, Any] = {}
        has_comic_info = False
        if ci_info is not None:
            raw_xml = read_zip_entry_streaming(zf, ci_info, max_bytes=MAX_COMIC_XML_BYTES)
            parsed = parse_comic_info_xml(raw_xml)
            has_comic_info = bool(parsed.get("valid_xml"))

    meta = parsed.get("meta") if isinstance(parsed.get("meta"), dict) else {}
    author = _format_person_name(
        meta.get("first", ""),
        meta.get("mid", ""),
        meta.get("last", ""),
    )
    title = str(meta.get("title") or "").strip()
    series = str(meta.get("series") or "").strip()
    series_index = str(meta.get("num") or "").strip()
    year = str(meta.get("year") or "").strip()

    if not title or (not series and not author):
        q = parse_comic_query(os.path.basename(filepath))
        if not title:
            title = q.title or split_ebook_ext(os.path.basename(filepath))[0]
        if not series and q.series:
            series = q.series
        if not series_index and q.issue:
            series_index = q.issue
        if not author and q.author:
            author = q.author
        if not year and q.year:
            year = q.year

    extra: dict[str, Any] = {
        "is_comic": True,
        "has_comic_info": has_comic_info,
        "page_count": len(image_entries),
    }
    if meta.get("publisher"):
        extra["publisher"] = str(meta["publisher"]).strip()
    if parsed.get("manga"):
        extra["manga"] = str(parsed["manga"]).strip()
    return {
        "title": title,
        "authors": (author,) if author else (),
        "series": series,
        "series_index": series_index,
        "genres": tuple(str(g).strip() for g in (meta.get("genres") or ()) if str(g).strip()),
        "lang": str(meta.get("lang") or "").strip().lower(),
        "annotation": str(meta.get("annotation") or "").strip(),
        "year": year,
        "extra": extra,
    }


def _extract_cbr_meta(filepath: str) -> dict[str, Any]:
    io_path = prepare_windows_io_path(filepath)
    if is_zip_renamed_as_cbr(io_path):
        return _extract_cbz_meta(filepath)
    # Для нативных RAR-архивов не распаковываем весь файл при сканировании папки:
    # быстро разбираем серию/том/год/название из имени файла.
    q = parse_comic_query(os.path.basename(filepath))
    title = q.title or split_ebook_ext(os.path.basename(filepath))[0]
    authors = (q.author,) if q.author else ()
    return {
        "title": title,
        "authors": authors,
        "series": q.series or "",
        "series_index": q.issue or "",
        "genres": (),
        "lang": "",
        "annotation": "",
        "year": q.year or "",
        "extra": {
            "is_comic": True,
            "has_comic_info": False,
        },
    }


def _extract_pdf_meta(filepath: str) -> dict[str, Any]:
    from core.comic_pdf import PdfComicReader, _build_meta_from_pdf_dict

    io_path = prepare_windows_io_path(filepath)
    with PdfComicReader(io_path) as reader:
        meta = _build_meta_from_pdf_dict(reader.raw_metadata, filepath)
        page_count = reader.page_count

    author = _format_person_name(meta.get("first", ""), meta.get("mid", ""), meta.get("last", ""))
    title = str(meta.get("title") or "").strip()
    series = str(meta.get("series") or "").strip()
    series_index = str(meta.get("num") or "").strip()
    year = str(meta.get("year") or "").strip()
    if not title or (not series and not author):
        q = parse_comic_query(os.path.basename(filepath))
        if not title:
            title = q.title or split_ebook_ext(os.path.basename(filepath))[0]
        if not series and q.series:
            series = q.series
        if not series_index and q.issue:
            series_index = q.issue
        if not author and q.author:
            author = q.author
        if not year and q.year:
            year = q.year

    return {
        "title": title,
        "authors": (author,) if author else (),
        "series": series,
        "series_index": series_index,
        "genres": tuple(str(g).strip() for g in (meta.get("genres") or ()) if str(g).strip()),
        "lang": str(meta.get("lang") or "").strip().lower(),
        "annotation": str(meta.get("annotation") or "").strip(),
        "year": year,
        "extra": {
            "is_comic": True,
            "has_comic_info": False,
            "page_count": page_count,
        },
    }


def _extract_rtf_meta(filepath: str) -> dict[str, Any]:
    from core.rtf_importer import extract_rtf_metadata

    io_path = prepare_windows_io_path(filepath)
    meta = extract_rtf_metadata(io_path)
    authors = [
        _format_person_name(f, m, l)
        for f, m, l in (meta.get("authors") or ())
        if _format_person_name(f, m, l)
    ]
    title = str(meta.get("title") or "").strip()
    if not title:
        fb = _fallback_filename_meta(filepath)
        title = fb["title"]
        if not authors and fb["authors"]:
            authors = list(fb["authors"])
    extra: dict[str, Any] = {}
    if meta.get("publisher"):
        extra["publisher"] = str(meta["publisher"]).strip()
    return {
        "title": title,
        "authors": tuple(authors),
        "series": "",
        "series_index": "",
        "genres": tuple(str(g).strip() for g in (meta.get("genres") or ()) if str(g).strip()),
        "lang": str(meta.get("lang") or "").strip().lower(),
        "annotation": str(meta.get("annotation") or "").strip(),
        "year": "",
        "extra": extra,
    }


def extract_local_file_metadata(filepath: str, fmt: str) -> dict[str, Any]:
    """Быстро извлекает метаданные локального файла без полного парсинга тела книги."""
    norm = str(fmt or "").strip().lower().lstrip(".")
    try:
        if norm == "cbz":
            return _extract_cbz_meta(filepath)
        if norm == "cbr":
            return _extract_cbr_meta(filepath)
        if norm == "pdf":
            return _extract_pdf_meta(filepath)
        if norm == "fb2":
            return _extract_fb2_meta(filepath, is_zip=False)
        if norm == "fb2.zip":
            return _extract_fb2_meta(filepath, is_zip=True)
        if norm in ("fb3", "fb3.zip"):
            return _extract_fb3_meta(filepath)
        if norm == "epub":
            return _extract_epub_meta(filepath)
        if norm == "rtf":
            return _extract_rtf_meta(filepath)
    except Exception as exc:
        logger.debug("Не удалось разобрать метаданные %s (%s): %s", filepath, norm, exc)
    return _fallback_filename_meta(filepath)


_MAX_PREVIEW_COVER_BYTES = 20 * 1024 * 1024


def _extract_epub_cover_and_annotation(filepath: str) -> dict[str, Any]:
    io_path = prepare_windows_io_path(filepath)
    _, max_entry, max_total = _effective_zip_limits()
    budget = ZipReadBudget(max_total_bytes=max_total, max_entry_bytes=max_entry)
    cover_bytes: bytes | None = None
    cover_mime = ""
    with zipfile.ZipFile(io_path, "r") as zf:
        zindex = _effective_build_zip_index(zf)
        opf_path = _find_opf_path(zf, zindex, budget=budget)
        pkg = _parse_opf_package(zf, zindex, opf_path, budget=budget)
        cov_path = str(pkg.get("cover_path") or "").strip()
        if cov_path and cov_path in zindex:
            try:
                cover_bytes = read_zip_entry_streaming(
                    zf,
                    zindex[cov_path],
                    max_bytes=min(_MAX_PREVIEW_COVER_BYTES, max_entry),
                    budget=budget,
                )
                cover_mime = str(pkg.get("cover_mime") or "image/jpeg").strip()
            except Exception:
                cover_bytes = None
                cover_mime = ""
    return {
        "annotation": str(pkg.get("annotation") or "").strip(),
        "cover_bytes": cover_bytes,
        "cover_mime": cover_mime,
    }


def extract_local_file_preview(filepath: str, fmt: str = "") -> dict[str, Any]:
    """Извлекает обложку, аннотацию и краткие техпараметры локального файла для карточки превью."""
    result: dict[str, Any] = {
        "annotation": "",
        "cover_bytes": None,
        "cover_mime": "",
        "page_count": 0,
        "manga": "",
        "size_bytes": 0,
    }
    if not filepath or not os.path.isfile(filepath):
        return result

    io_path = prepare_windows_io_path(filepath)
    try:
        result["size_bytes"] = max(0, int(os.path.getsize(io_path)))
    except OSError:
        pass

    norm = str(fmt or "").strip().lower().lstrip(".")
    if not norm:
        _stem, ext = split_ebook_ext(os.path.basename(filepath))
        norm = ext.lower().lstrip(".")

    try:
        if norm in ("cbz", "cbr", "pdf"):
            info = inspect_comic(filepath)
            meta = info.get("meta") if isinstance(info.get("meta"), dict) else {}
            result["annotation"] = str(meta.get("annotation") or "").strip()
            result["cover_bytes"] = info.get("cover_bytes")
            result["cover_mime"] = str(info.get("cover_mime") or "")
            result["page_count"] = int(info.get("page_count") or 0)
            result["manga"] = str(info.get("manga") or "")
            return result
        if norm in ("fb3", "fb3.zip"):
            meta, cover_bytes, cover_mime = extract_fb3_metadata_and_cover(io_path, include_cover=True)
            result["annotation"] = str(meta.get("annotation") or "").strip()
            result["cover_bytes"] = cover_bytes
            result["cover_mime"] = str(cover_mime or "")
            return result
        if norm == "epub":
            ep = _extract_epub_cover_and_annotation(filepath)
            result.update(ep)
            return result
        xml_bytes = load_book_xml(filepath, None)
        if xml_bytes:
            meta = parse_fb2_metadata(xml_bytes)
            cover_bytes, cover_mime = extract_cover_from_fb2(xml_bytes)
            result["annotation"] = str(meta.get("annotation") or "").strip()
            result["cover_bytes"] = cover_bytes
            result["cover_mime"] = str(cover_mime or "")
    except Exception as exc:
        logger.debug("Не удалось извлечь превью для %s (%s): %s", filepath, norm, exc)
    return result


def build_remote_book_from_local_file(
    source_id: str,
    abs_path: str,
    *,
    root_dir: str = "",
    remote_id: str = "",
    now: float | None = None,
    prev_extra: Mapping[str, Any] | None = None,
    base_book: RemoteBook | None = None,
    metadata_extractor: Callable[[str, str], dict[str, Any]] | None = None,
) -> RemoteBook:
    """Строит ``RemoteBook`` из локального файла книги или комикса на диске."""
    norm_abs = os.path.abspath(abs_path)
    classified = classify_local_file_format(os.path.basename(norm_abs))
    if classified is None:
        raise OnlineLibraryError(f"Неподдерживаемый формат файла: {os.path.basename(norm_abs)}")
    fmt, mtype = classified

    st = os.stat(prepare_windows_io_path(norm_abs))
    size_bytes = max(0, int(st.st_size))
    mtime_ns = max(0, int(st.st_mtime_ns))
    ts = time.time() if now is None else float(now)

    rel_posix = ""
    if root_dir:
        norm_root = os.path.abspath(os.path.expanduser(root_dir))
        try:
            ensure_within_dir(norm_root, norm_abs)
            rel_posix = os.path.relpath(norm_abs, norm_root).replace("\\", "/")
        except ValueError:
            rel_posix = ""
    rid = str(remote_id or rel_posix or os.path.basename(norm_abs)).strip()

    extractor = extract_local_file_metadata if metadata_extractor is None else metadata_extractor
    meta = extractor(norm_abs, fmt)
    extra_dict: dict[str, Any] = dict(prev_extra or {})
    extra_dict.update(meta.get("extra") or {})
    if rel_posix:
        extra_dict["rel_path"] = rel_posix

    avail_fmts = (fmt,)
    cover_url = ""
    download_urls: dict[str, str] = {}
    if base_book is not None:
        if base_book.available_formats:
            avail_fmts = tuple(base_book.available_formats)
        cover_url = base_book.cover_url
        download_urls = dict(base_book.download_urls or {})

    return RemoteBook(
        source_id=source_id,
        remote_id=rid,
        title=str(meta.get("title") or split_ebook_ext(os.path.basename(norm_abs))[0]),
        authors=tuple(meta.get("authors") or ()),
        series=str(meta.get("series") or ""),
        series_index=str(meta.get("series_index") or ""),
        genres=tuple(meta.get("genres") or ()),
        lang=str(meta.get("lang") or ""),
        annotation=str(meta.get("annotation") or ""),
        cover_url=cover_url,
        download_urls=download_urls,
        media_type=mtype,
        available_formats=avail_fmts,
        is_drm_only=False,
        size_bytes=size_bytes,
        year=str(meta.get("year") or ""),
        local_path=norm_abs,
        local_format=fmt,
        local_size=size_bytes,
        local_mtime_ns=mtime_ns,
        downloaded_at=ts,
        extra_json=json.dumps(extra_dict, ensure_ascii=False),
    )


def _samefile_safe(path_a: str, path_b: str) -> bool:
    try:
        return os.path.samefile(prepare_windows_io_path(path_a), prepare_windows_io_path(path_b))
    except OSError:
        return False


def _cleanup_empty_parent_dirs(start_dir: str, root_dir: str) -> int:
    """Удаляет опустевшие подпапки строго внутри root_dir (не затрагивая саму root_dir)."""
    abs_root = os.path.abspath(root_dir)
    cur = os.path.abspath(start_dir)
    removed = 0
    while cur and cur != abs_root:
        try:
            ensure_within_dir(abs_root, cur)
        except ValueError:
            break
        try:
            os.rmdir(prepare_windows_io_path(cur))
            removed += 1
        except OSError:
            break
        parent = os.path.dirname(cur)
        if not parent or parent == cur:
            break
        cur = parent
    return removed
