"""Генератор фидов OPDS 1.2 (Atom 1.0 XML) и OpenSearch 1.1 поверх очереди конвертера и INPX-кэша.

Работает полностью средствами стандартной библиотеки Python (`xml.etree.ElementTree`),
гарантируя корректное XML-экранирование всех метаданных.
"""

from __future__ import annotations

import datetime
import os
import urllib.parse
import xml.etree.ElementTree as ET

from core.fb2.xml_io import serialize_xml_with_namespaces
from core.i18n import tr

ATOM_NS = "http://www.w3.org/2005/Atom"
DC_NS = "http://purl.org/dc/terms/"
OPDS_NS = "http://opds-spec.org/2010/catalog"
OPENSEARCH_NS = "http://a9.com/-/spec/opensearch/1.1/"

MIME_NAV = "application/atom+xml;profile=opds-catalog;kind=navigation"
MIME_ACQ = "application/atom+xml;profile=opds-catalog;kind=acquisition"
MIME_OPENSEARCH = "application/opensearchdescription+xml"

REL_ACQ = "http://opds-spec.org/acquisition"
REL_IMAGE = "http://opds-spec.org/image"
REL_THUMBNAIL = "http://opds-spec.org/image/thumbnail"

OPDS_PAGE_SIZE = 50
OPDS_ALPHA_RU = tuple("АБВГДЕЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ")
OPDS_ALPHA_EN = tuple("ABCDEFGHIJKLMNOPQRSTUVWXYZ")


def _utc_now_iso() -> str:
    return datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _atom_tag(local: str) -> str:
    return f"{{{ATOM_NS}}}{local}"


def _dc_tag(local: str) -> str:
    return f"{{{DC_NS}}}{local}"


def _serialize_xml(root: ET.Element) -> bytes:
    root_ns = root.tag[1:].split("}", 1)[0] if isinstance(root.tag, str) and root.tag.startswith("{") else ATOM_NS
    return serialize_xml_with_namespaces(
        root,
        default_ns=root_ns,
        extra_ns={"dc": DC_NS, "opds": OPDS_NS},
    )


def _new_feed(
    *,
    feed_id: str,
    title: str,
    prefix: str,
    self_href: str,
    kind_mime: str,
    app_name: str = "Versto",
    include_search: bool = True,
    next_href: str = "",
    prev_href: str = "",
) -> ET.Element:
    feed = ET.Element(_atom_tag("feed"))
    ET.SubElement(feed, _atom_tag("id")).text = feed_id
    ET.SubElement(feed, _atom_tag("title")).text = title
    ET.SubElement(feed, _atom_tag("updated")).text = _utc_now_iso()
    author = ET.SubElement(feed, _atom_tag("author"))
    ET.SubElement(author, _atom_tag("name")).text = app_name

    ET.SubElement(feed, _atom_tag("link"), {
        "rel": "self",
        "href": self_href,
        "type": kind_mime,
    })
    ET.SubElement(feed, _atom_tag("link"), {
        "rel": "start",
        "href": f"{prefix}/opds",
        "type": MIME_NAV,
    })
    if include_search:
        ET.SubElement(feed, _atom_tag("link"), {
            "rel": "search",
            "href": f"{prefix}/opds/opensearch.xml",
            "type": MIME_OPENSEARCH,
        })
        ET.SubElement(feed, _atom_tag("link"), {
            "rel": "search",
            "href": f"{prefix}/opds/search?q={{searchTerms}}",
            "type": MIME_ACQ,
        })
    if prev_href:
        ET.SubElement(feed, _atom_tag("link"), {
            "rel": "previous",
            "href": prev_href,
            "type": kind_mime,
        })
    if next_href:
        ET.SubElement(feed, _atom_tag("link"), {
            "rel": "next",
            "href": next_href,
            "type": kind_mime,
        })
    return feed


def _add_nav_entry(
    feed: ET.Element,
    *,
    entry_id: str,
    title: str,
    href: str,
    link_type: str = MIME_NAV,
    summary: str = "",
    updated: str = "",
) -> None:
    entry = ET.SubElement(feed, _atom_tag("entry"))
    ET.SubElement(entry, _atom_tag("id")).text = entry_id
    ET.SubElement(entry, _atom_tag("title")).text = title
    ET.SubElement(entry, _atom_tag("updated")).text = updated or _utc_now_iso()
    if summary:
        ET.SubElement(entry, _atom_tag("content"), {"type": "text"}).text = summary
    ET.SubElement(entry, _atom_tag("link"), {
        "rel": "subsection",
        "href": href,
        "type": link_type,
    })


def render_opensearch_xml(prefix: str, *, app_name: str = "Versto") -> bytes:
    """Формирует OpenSearch 1.1 дескриптор для поиска в KOReader, Moon+ Reader и KyBook."""
    root = ET.Element(f"{{{OPENSEARCH_NS}}}OpenSearchDescription")
    ET.SubElement(root, f"{{{OPENSEARCH_NS}}}ShortName").text = app_name
    ET.SubElement(root, f"{{{OPENSEARCH_NS}}}Description").text = tr("lan_server.opds_search_desc")
    ET.SubElement(root, f"{{{OPENSEARCH_NS}}}InputEncoding").text = "UTF-8"
    ET.SubElement(root, f"{{{OPENSEARCH_NS}}}OutputEncoding").text = "UTF-8"
    ET.SubElement(root, f"{{{OPENSEARCH_NS}}}Url", {
        "type": MIME_ACQ,
        "template": f"{prefix}/opds/search?q={{searchTerms}}",
    })
    return _serialize_xml(root)


def render_root_feed(
    prefix: str,
    *,
    app_name: str = "Versto",
    has_inpx: bool = False,
    collection_name: str = "",
    total_inpx_books: int = 0,
    queue_count: int = 0,
    has_user_state: bool = False,
    has_local_folders: bool = False,
    local_folder_count: int = 0,
    total_local_folder_books: int = 0,
    digests_count: int = 0,
) -> bytes:
    """Корневой навигационный OPDS-каталог (очередь конвертера + Периодика + INPX + локальные папки + полки)."""
    title = f"{app_name} — {collection_name}" if (has_inpx and collection_name) else f"{app_name} OPDS"
    now = _utc_now_iso()
    feed = _new_feed(
        feed_id="urn:versto:opds:root",
        title=title,
        prefix=prefix,
        self_href=f"{prefix}/opds",
        kind_mime=MIME_NAV,
        app_name=app_name,
        include_search=bool(has_inpx or has_local_folders),
    )

    _add_nav_entry(
        feed,
        entry_id="urn:versto:opds:queue",
        title=tr("lan_server.opds_section_queue"),
        href=f"{prefix}/opds/queue",
        link_type=MIME_ACQ,
        summary=tr("lan_server.web_books_count", count=queue_count),
        updated=now,
    )

    if has_local_folders:
        _add_nav_entry(
            feed,
            entry_id="urn:versto:opds:local",
            title=tr("lan_server.opds_section_local_folders"),
            href=f"{prefix}/opds/local",
            link_type=MIME_NAV,
            summary=tr(
                "lan_server.opds_section_local_folders_desc",
                folders=local_folder_count,
                count=total_local_folder_books,
            ),
            updated=now,
        )

    if has_inpx:
        _add_nav_entry(
            feed,
            entry_id="urn:versto:opds:authors",
            title=tr("lan_server.opds_section_authors"),
            href=f"{prefix}/opds/authors",
            link_type=MIME_NAV,
            summary=tr("lan_server.opds_section_authors_desc", count=total_inpx_books),
            updated=now,
        )
        _add_nav_entry(
            feed,
            entry_id="urn:versto:opds:series",
            title=tr("lan_server.opds_section_series"),
            href=f"{prefix}/opds/series",
            link_type=MIME_NAV,
            summary=tr("lan_server.opds_section_series_desc"),
            updated=now,
        )
        _add_nav_entry(
            feed,
            entry_id="urn:versto:opds:genres",
            title=tr("lan_server.opds_section_genres"),
            href=f"{prefix}/opds/genres",
            link_type=MIME_NAV,
            summary=tr("lan_server.opds_section_genres_desc"),
            updated=now,
        )

    if digests_count > 0:
        _add_nav_entry(
            feed,
            entry_id="urn:versto:opds:digests",
            title=tr("lan_server.opds_section_digests"),
            href=f"{prefix}/opds/digests",
            link_type=MIME_ACQ,
            summary=tr("lan_server.opds_section_digests_desc", count=digests_count),
            updated=now,
        )

    if has_user_state and (has_inpx or has_local_folders):
        _add_nav_entry(
            feed,
            entry_id="urn:versto:opds:shelves",
            title=tr("lan_server.opds_section_shelves"),
            href=f"{prefix}/opds/shelves",
            link_type=MIME_NAV,
            summary=tr("lan_server.opds_section_shelves_desc"),
            updated=now,
        )

    return _serialize_xml(feed)


def render_alphabet_feed(
    prefix: str,
    *,
    section: str,
    title: str,
    app_name: str = "Versto",
) -> bytes:
    """Алфавитный указатель (А–Я, A–Z, #) для разделов Авторы и Серии."""
    now = _utc_now_iso()
    feed = _new_feed(
        feed_id=f"urn:versto:opds:{section}:alpha",
        title=title,
        prefix=prefix,
        self_href=f"{prefix}/opds/{section}",
        kind_mime=MIME_NAV,
        app_name=app_name,
    )
    for ch in (*OPDS_ALPHA_RU, *OPDS_ALPHA_EN, "#"):
        qch = urllib.parse.quote(ch, safe="")
        _add_nav_entry(
            feed,
            entry_id=f"urn:versto:opds:{section}:letter:{qch}",
            title=ch,
            href=f"{prefix}/opds/{section}/letter/{qch}",
            link_type=MIME_NAV,
            updated=now,
        )
    return _serialize_xml(feed)


def render_navigation_feed(
    prefix: str,
    *,
    feed_id: str,
    title: str,
    items: list[dict],
    self_href: str,
    next_href: str = "",
    prev_href: str = "",
    app_name: str = "Versto",
) -> bytes:
    """Универсальный навигационный OPDS-фид (списки авторов, серий, жанров, полок)."""
    now = _utc_now_iso()
    feed = _new_feed(
        feed_id=feed_id,
        title=title,
        prefix=prefix,
        self_href=self_href,
        kind_mime=MIME_NAV,
        app_name=app_name,
        next_href=next_href,
        prev_href=prev_href,
    )
    for item in items:
        _add_nav_entry(
            feed,
            entry_id=str(item["id"]),
            title=str(item["title"]),
            href=str(item["href"]),
            link_type=str(item.get("link_type") or MIME_ACQ),
            summary=str(item.get("summary") or ""),
            updated=now,
        )
    return _serialize_xml(feed)


def _format_mime_for_convert_format(fmt: str) -> str:
    low = str(fmt or "").strip().lower()
    if low in ("epub2", "epub3", "kepub", "kepub3", "epub"):
        return "application/epub+zip"
    if low in ("fb3", "fb3.zip"):
        return "application/fb3+zip"
    if low == "fb2.zip":
        return "application/fb2+zip"
    if low == "azw3":
        return "application/x-mobi8-ebook"
    if low in ("mobi", "prc", "azw"):
        return "application/x-mobipocket-ebook"
    if low in ("kfx", "azw8"):
        return "application/vnd.amazon.ebook"
    if low == "pdf":
        return "application/pdf"
    if low == "cbz":
        return "application/vnd.comicbook+zip"
    if low == "cbr":
        return "application/vnd.comicbook-rar"
    if low == "fb2":
        return "application/x-fictionbook+xml"
    return "application/octet-stream"


def render_queue_acquisition_feed(
    prefix: str,
    books: list,
    *,
    can_convert: bool = False,
    app_name: str = "Versto",
    guess_mime_fn=None,
) -> bytes:
    """Acquisition-фид OPDS для текущей очереди конвертера."""
    now = _utc_now_iso()
    feed = _new_feed(
        feed_id="urn:versto:opds:queue",
        title=tr("lan_server.opds_section_queue"),
        prefix=prefix,
        self_href=f"{prefix}/opds/queue",
        kind_mime=MIME_ACQ,
        app_name=app_name,
        include_search=False,
    )
    for book in books:
        safe_id = urllib.parse.quote(book.item_id, safe="")
        entry = ET.SubElement(feed, _atom_tag("entry"))
        ET.SubElement(entry, _atom_tag("id")).text = f"urn:versto:queue:{book.item_id}"
        ET.SubElement(entry, _atom_tag("title")).text = book.title or book.target_filename or "Untitled"
        ET.SubElement(entry, _atom_tag("updated")).text = now
        if book.author:
            au = ET.SubElement(entry, _atom_tag("author"))
            ET.SubElement(au, _atom_tag("name")).text = book.author
        if book.series:
            ser_txt = f"{book.series} #{book.num}" if book.num else book.series
            ET.SubElement(entry, _atom_tag("summary"), {"type": "text"}).text = ser_txt
        if book.cover_bytes:
            cov_mime = book.cover_mime or "image/jpeg"
            cov_href = f"{prefix}/queue/{safe_id}/cover"
            ET.SubElement(entry, _atom_tag("link"), {"rel": REL_IMAGE, "href": cov_href, "type": cov_mime})
            ET.SubElement(entry, _atom_tag("link"), {"rel": REL_THUMBNAIL, "href": cov_href, "type": cov_mime})

        valid_ready = [p for p in book.ready_paths if p and os.path.isfile(p)]
        if valid_ready:
            for idx, rp in enumerate(valid_ready):
                mime = guess_mime_fn(rp) if callable(guess_mime_fn) else _format_mime_for_convert_format(book.target_format)
                ET.SubElement(entry, _atom_tag("link"), {
                    "rel": REL_ACQ,
                    "href": f"{prefix}/queue/{safe_id}/download?mode=ready&idx={idx}",
                    "type": mime,
                })
        elif can_convert and (book.source_format or "").upper() != "CBZ":
            ET.SubElement(entry, _atom_tag("link"), {
                "rel": REL_ACQ,
                "href": f"{prefix}/queue/{safe_id}/download?mode=convert",
                "type": _format_mime_for_convert_format(book.target_format),
            })
        if book.source_path and os.path.isfile(book.source_path):
            src_mime = guess_mime_fn(book.archive_entry or book.source_path) if callable(guess_mime_fn) else "application/x-fictionbook+xml"
            ET.SubElement(entry, _atom_tag("link"), {
                "rel": REL_ACQ,
                "href": f"{prefix}/queue/{safe_id}/download?mode=source",
                "type": src_mime,
            })

    return _serialize_xml(feed)


def _add_local_book_entry(
    feed: ET.Element,
    prefix: str,
    rowid: int,
    book,
    *,
    now: str,
    conv_fmt: str,
    offer_convert: bool,
    can_convert: bool = False,
) -> None:
    if rowid <= 0 or book is None:
        return
    entry = ET.SubElement(feed, _atom_tag("entry"))
    ET.SubElement(entry, _atom_tag("id")).text = f"urn:versto:local:{rowid}"
    title_str = (
        str(getattr(book, "title", "") or "").strip()
        or os.path.basename(str(getattr(book, "local_path", "") or getattr(book, "remote_id", "") or ""))
        or f"Book #{rowid}"
    )
    ET.SubElement(entry, _atom_tag("title")).text = title_str
    pub_val = str(getattr(book, "purchased_at", "") or getattr(book, "year", "") or "").strip()
    ET.SubElement(entry, _atom_tag("updated")).text = f"{pub_val[:10]}T00:00:00Z" if len(pub_val) >= 10 else now

    authors_seq = getattr(book, "authors", ()) or ()
    author_names = [str(a).strip() for a in authors_seq if str(a).strip()]
    if not author_names:
        author_str = str(getattr(book, "author_display", "") or "").strip()
        if author_str:
            author_names = [p.strip() for p in author_str.split(",") if p.strip()]
    for a_name in author_names:
        au = ET.SubElement(entry, _atom_tag("author"))
        ET.SubElement(au, _atom_tag("name")).text = a_name

    lang = str(getattr(book, "lang", "") or "").strip()
    if lang:
        ET.SubElement(entry, _dc_tag("language")).text = lang

    genres = getattr(book, "genres", ()) or ()
    for gcode in genres:
        code_s = str(gcode or "").strip()
        if not code_s:
            continue
        g_key = f"genres.{code_s}"
        g_lbl = tr(g_key)
        if g_lbl == g_key:
            g_lbl = code_s
        ET.SubElement(entry, _atom_tag("category"), {"term": code_s, "label": g_lbl})

    summary_parts: list[str] = []
    series = str(getattr(book, "series", "") or "").strip()
    serno = str(getattr(book, "series_index", "") or "").strip()
    if series:
        summary_parts.append(f"{series} #{serno}" if serno else series)
    from core.online_libraries.models import get_book_local_files

    local_files = get_book_local_files(book, verify_exists=False)
    has_local = bool(local_files or str(getattr(book, "local_path", "") or "").strip())
    if not has_local:
        summary_parts.insert(0, tr("lan_server.opds_cloud_badge"))
        raw_fmts = [
            str(f).strip().lstrip(".").lower()
            for f in (getattr(book, "available_formats", ()) or ())
            if str(f).strip()
        ]
        if not raw_fmts:
            dl_urls = getattr(book, "download_urls", None) or {}
            raw_fmts = [str(k).strip().lstrip(".").lower() for k in dl_urls if str(k).strip()]
        fmt_keys = list(dict.fromkeys(raw_fmts)) or ["source"]
        if fmt_keys != ["source"]:
            summary_parts.append("/".join(k.upper() for k in fmt_keys))
    elif local_files:
        fmt_keys = list(local_files.keys())
        summary_parts.append("/".join(k.upper() for k in fmt_keys))
    else:
        native_ext = str(getattr(book, "local_format", "") or "").strip().lstrip(".").lower()
        if not native_ext:
            local_p = str(getattr(book, "local_path", "") or "")
            _, ext_raw = os.path.splitext(local_p)
            native_ext = ext_raw.lstrip(".").lower() or "fb2"
        fmt_keys = [native_ext]
        summary_parts.append(native_ext.upper())
    size_b = int(getattr(book, "local_size", 0) or getattr(book, "size_bytes", 0) or 0)
    if size_b > 0:
        kb = max(1, size_b // 1024)
        summary_parts.append(f"{kb} KB")
    if summary_parts:
        ET.SubElement(entry, _atom_tag("summary"), {"type": "text"}).text = " • ".join(summary_parts)

    if has_local:
        cov_href = f"{prefix}/opds/local/cover/{rowid}"
        ET.SubElement(entry, _atom_tag("link"), {"rel": REL_IMAGE, "href": cov_href, "type": "image/jpeg"})
        ET.SubElement(entry, _atom_tag("link"), {"rel": REL_THUMBNAIL, "href": cov_href, "type": "image/jpeg"})

    emitted_epub = False
    for fk in fmt_keys:
        mime = _format_mime_for_convert_format(fk)
        if mime == "application/epub+zip":
            emitted_epub = True
        ET.SubElement(entry, _atom_tag("link"), {
            "rel": REL_ACQ,
            "href": f"{prefix}/opds/local/book/{rowid}/{urllib.parse.quote(fk, safe='')}",
            "type": mime,
            "title": "BOOK" if fk == "source" else fk.upper(),
        })

    has_convertible = any(fk not in ("cbz", "cbr", "pdf") for fk in fmt_keys)
    if offer_convert and conv_fmt not in fmt_keys and has_convertible:
        conv_mime = _format_mime_for_convert_format(conv_fmt)
        if conv_mime == "application/epub+zip":
            emitted_epub = True
        ET.SubElement(entry, _atom_tag("link"), {
            "rel": REL_ACQ,
            "href": f"{prefix}/opds/local/book/{rowid}/{conv_fmt}",
            "type": conv_mime,
            "title": conv_fmt.upper(),
        })
    if can_convert and has_convertible and not emitted_epub:
        ET.SubElement(entry, _atom_tag("link"), {
            "rel": REL_ACQ,
            "href": f"{prefix}/opds/local/book/{rowid}/epub3",
            "type": "application/epub+zip",
            "title": "EPUB3",
        })


def render_inpx_acquisition_feed(
    prefix: str,
    *,
    feed_id: str,
    title: str,
    books: list[dict],
    self_href: str,
    next_href: str = "",
    prev_href: str = "",
    convert_format: str = "",
    can_convert: bool = False,
    app_name: str = "Versto",
) -> bytes:
    """Acquisition-фид OPDS для книг из INPX-кэша и локальных папок."""
    now = _utc_now_iso()
    feed = _new_feed(
        feed_id=feed_id,
        title=title,
        prefix=prefix,
        self_href=self_href,
        kind_mime=MIME_ACQ,
        app_name=app_name,
        next_href=next_href,
        prev_href=prev_href,
    )

    conv_fmt = str(convert_format or "").strip().lower()
    offer_convert = bool(can_convert and conv_fmt and conv_fmt not in ("fb2", "txt", "md"))

    for row in books:
        if "_local_rowid" in row and row.get("_remote_book") is not None:
            _add_local_book_entry(
                feed,
                prefix,
                int(row.get("_local_rowid") or 0),
                row.get("_remote_book"),
                now=now,
                conv_fmt=conv_fmt,
                offer_convert=offer_convert,
                can_convert=can_convert,
            )
            continue
        bid = int(row.get("id") or 0)
        if bid <= 0:
            continue
        entry = ET.SubElement(feed, _atom_tag("entry"))
        ET.SubElement(entry, _atom_tag("id")).text = f"urn:versto:inpx:{bid}"
        ET.SubElement(entry, _atom_tag("title")).text = str(row.get("title") or row.get("file") or f"Book #{bid}")
        date_val = str(row.get("date") or "").strip()
        ET.SubElement(entry, _atom_tag("updated")).text = f"{date_val}T00:00:00Z" if len(date_val) == 10 else now

        author_str = str(row.get("author") or "").strip()
        if author_str:
            for a_name in [p.strip() for p in author_str.split(",") if p.strip()]:
                au = ET.SubElement(entry, _atom_tag("author"))
                ET.SubElement(au, _atom_tag("name")).text = a_name

        lang = str(row.get("lang") or "").strip()
        if lang:
            ET.SubElement(entry, _dc_tag("language")).text = lang

        genres_raw = str(row.get("genres") or "").strip()
        if genres_raw:
            for gcode in [g.strip() for g in genres_raw.split(",") if g.strip()]:
                g_key = f"genres.{gcode}"
                g_lbl = tr(g_key)
                if g_lbl == g_key:
                    g_lbl = gcode
                ET.SubElement(entry, _atom_tag("category"), {"term": gcode, "label": g_lbl})

        summary_parts: list[str] = []
        series = str(row.get("series") or "").strip()
        serno = str(row.get("serno") or "").strip()
        if series:
            summary_parts.append(f"{series} #{serno}" if serno else series)
        size_b = int(row.get("size") or 0)
        if size_b > 0:
            kb = max(1, size_b // 1024)
            summary_parts.append(f"{kb} KB")
        if summary_parts:
            ET.SubElement(entry, _atom_tag("summary"), {"type": "text"}).text = " • ".join(summary_parts)

        # Обложка загружается лениво по отдельному URL
        cov_href = f"{prefix}/opds/cover/{bid}"
        ET.SubElement(entry, _atom_tag("link"), {"rel": REL_IMAGE, "href": cov_href, "type": "image/jpeg"})
        ET.SubElement(entry, _atom_tag("link"), {"rel": REL_THUMBNAIL, "href": cov_href, "type": "image/jpeg"})

        # 1. Нативный формат из INPX (мгновенно из ZIP без конвертации — FB2, FB3, EPUB и др.)
        native_ext = str(row.get("ext") or "fb2").strip().lstrip(".").lower() or "fb2"
        ET.SubElement(entry, _atom_tag("link"), {
            "rel": REL_ACQ,
            "href": f"{prefix}/opds/book/{bid}/{urllib.parse.quote(native_ext, safe='')}",
            "type": _format_mime_for_convert_format(native_ext),
            "title": native_ext.upper(),
        })

        # 2. Конвертация на лету в текущий целевой формат конвертера (если установлен fbc)
        if offer_convert and conv_fmt != native_ext and native_ext not in ("cbz", "cbr"):
            ET.SubElement(entry, _atom_tag("link"), {
                "rel": REL_ACQ,
                "href": f"{prefix}/opds/book/{bid}/{conv_fmt}",
                "type": _format_mime_for_convert_format(conv_fmt),
                "title": conv_fmt.upper(),
            })

    return _serialize_xml(feed)


def render_digests_acquisition_feed(
    prefix: str,
    runs: list,
    *,
    self_href: str,
    next_href: str = "",
    prev_href: str = "",
    convert_format: str = "",
    can_convert: bool = False,
    app_name: str = "Versto",
) -> bytes:
    """Acquisition-фид OPDS для выпусков дайджестов из раздела «Периодика»."""
    now = _utc_now_iso()
    feed = _new_feed(
        feed_id="urn:versto:opds:digests",
        title=tr("lan_server.opds_section_digests"),
        prefix=prefix,
        self_href=self_href,
        kind_mime=MIME_ACQ,
        app_name=app_name,
        include_search=False,
        next_href=next_href,
        prev_href=prev_href,
    )
    conv_fmt = str(convert_format or "").strip().lower()
    offer_convert = bool(can_convert and conv_fmt and conv_fmt not in ("fb2", "txt", "md"))

    for run in runs:
        rid = int(getattr(run, "id", 0) or 0)
        if rid <= 0:
            continue
        conv_p = str(getattr(run, "converted_path", "") or "")
        fb2_p = str(getattr(run, "fb2_path", "") or "")
        active_p = conv_p if (conv_p and os.path.isfile(conv_p)) else fb2_p
        if not active_p or not os.path.isfile(active_p):
            continue

        entry = ET.SubElement(feed, _atom_tag("entry"))
        ET.SubElement(entry, _atom_tag("id")).text = f"urn:versto:digest:{rid}"
        ET.SubElement(entry, _atom_tag("title")).text = str(getattr(run, "title", "") or f"Digest #{rid}")
        created_at = str(getattr(run, "created_at", "") or "").strip()
        updated_iso = created_at if (len(created_at) >= 19 and "T" in created_at) else now
        ET.SubElement(entry, _atom_tag("updated")).text = updated_iso

        au = ET.SubElement(entry, _atom_tag("author"))
        ET.SubElement(au, _atom_tag("name")).text = app_name

        art_cnt = int(getattr(run, "articles_count", 0) or 0)
        summary_parts: list[str] = []
        if art_cnt > 0:
            summary_parts.append(tr("lan_server.web_digests_articles_count", count=art_cnt))
        try:
            kb = max(1, os.path.getsize(active_p) // 1024)
            summary_parts.append(f"{kb} KB")
        except OSError:
            pass
        if summary_parts:
            ET.SubElement(entry, _atom_tag("summary"), {"type": "text"}).text = " • ".join(summary_parts)

        low_p = active_p.lower()
        if low_p.endswith(".kepub.epub"):
            native_ext = "kepub"
        elif low_p.endswith(".fb2.zip"):
            native_ext = "fb2.zip"
        else:
            _, ext_raw = os.path.splitext(active_p)
            native_ext = ext_raw.lstrip(".").lower() or "fb2"

        emitted_epub = False
        native_mime = _format_mime_for_convert_format(native_ext)
        if native_mime == "application/epub+zip":
            emitted_epub = True
        ET.SubElement(entry, _atom_tag("link"), {
            "rel": REL_ACQ,
            "href": f"{prefix}/opds/digests/book/{rid}/{urllib.parse.quote(native_ext, safe='')}",
            "type": native_mime,
            "title": native_ext.upper(),
        })

        if offer_convert and conv_fmt != native_ext:
            conv_mime = _format_mime_for_convert_format(conv_fmt)
            if conv_mime == "application/epub+zip":
                emitted_epub = True
            ET.SubElement(entry, _atom_tag("link"), {
                "rel": REL_ACQ,
                "href": f"{prefix}/opds/digests/book/{rid}/{conv_fmt}",
                "type": conv_mime,
                "title": conv_fmt.upper(),
            })
        if can_convert and not emitted_epub:
            ET.SubElement(entry, _atom_tag("link"), {
                "rel": REL_ACQ,
                "href": f"{prefix}/opds/digests/book/{rid}/epub3",
                "type": "application/epub+zip",
                "title": "EPUB3",
            })

    return _serialize_xml(feed)
