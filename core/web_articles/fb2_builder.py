"""Сборка валидного FictionBook 2.1 (.fb2) для одиночной веб-статьи и дайджеста."""

from __future__ import annotations

import xml.etree.ElementTree as ET

from core.app_identity import APP_NAME
from core.doc_common import (
    _append_notes_and_binaries,
    _append_text_to_fb2_el,
    _build_fb2_shell,
)
from core.epub_importer import _XML_INVALID_CHARS_RE, _fb2_tag, _normalize_lang
from core.metadata_models import split_author_name
from core.web_articles.models import WebArticle, WebArticleError, WebDigest

_FB2_NS = "http:" "//www.gribuser.ru/xml/fictionbook/2.0"
_XLINK_NS = "http:" "//www.w3.org/1999/xlink"
_XLINK_HREF = f"{{{_XLINK_NS}}}href"


def _populate_runs_into_fb2_p(
    p_el: ET.Element,
    runs: list[tuple[str, str, str]],
    *,
    footnotes_for_links: bool,
    footnotes: dict[str, tuple[str, list[str]]],
    note_counter: list[int],
) -> None:
    for kind, txt, href in runs:
        clean = _XML_INVALID_CHARS_RE.sub("", txt)
        if not clean:
            continue
        if kind == "em":
            el = ET.SubElement(p_el, _fb2_tag("emphasis"))
            el.text = clean
        elif kind == "strong":
            el = ET.SubElement(p_el, _fb2_tag("strong"))
            el.text = clean
        elif kind == "code":
            el = ET.SubElement(p_el, _fb2_tag("code"))
            el.text = clean
        elif kind == "link":
            _append_text_to_fb2_el(p_el, clean)
            if footnotes_for_links and href:
                note_counter[0] += 1
                nid = f"link_{note_counter[0]}"
                footnotes[nid] = (f"[{note_counter[0]}]", [href])
                a_el = ET.SubElement(p_el, _fb2_tag("a"), {_XLINK_HREF: f"#{nid}", "type": "note"})
                a_el.text = f"[{note_counter[0]}]"
        else:
            _append_text_to_fb2_el(p_el, clean)


def _append_article_blocks_to_section(
    section_el: ET.Element,
    article: WebArticle,
    *,
    include_images: bool,
    footnotes_for_links: bool,
    footnotes: dict[str, tuple[str, list[str]]],
    note_counter: list[int],
    binaries: dict[str, tuple[str, bytes]],
    xlink_href: str,
    bin_prefix: str = "",
) -> None:
    """Заполняет FB2 <section> блоками статьи (подзаголовки → <subtitle>, картинки с уникальным bin_prefix)."""
    sec_has_content = False
    for blk in article.blocks:
        if blk.kind == "heading":
            clean_h = _XML_INVALID_CHARS_RE.sub("", blk.text).strip()
            if not clean_h:
                continue
            if sec_has_content:
                ET.SubElement(section_el, _fb2_tag("empty-line"))
            sub = ET.SubElement(section_el, _fb2_tag("subtitle"))
            sub.text = clean_h
            sec_has_content = True
        elif blk.kind == "paragraph":
            p_el = ET.SubElement(section_el, _fb2_tag("p"))
            if blk.runs:
                _populate_runs_into_fb2_p(
                    p_el,
                    blk.runs,
                    footnotes_for_links=footnotes_for_links,
                    footnotes=footnotes,
                    note_counter=note_counter,
                )
            else:
                p_el.text = _XML_INVALID_CHARS_RE.sub("", blk.text)
            sec_has_content = True
        elif blk.kind == "quote":
            cite_el = ET.SubElement(section_el, _fb2_tag("cite"))
            p_el = ET.SubElement(cite_el, _fb2_tag("p"))
            if blk.runs:
                _populate_runs_into_fb2_p(
                    p_el,
                    blk.runs,
                    footnotes_for_links=footnotes_for_links,
                    footnotes=footnotes,
                    note_counter=note_counter,
                )
            else:
                p_el.text = _XML_INVALID_CHARS_RE.sub("", blk.text)
            sec_has_content = True
        elif blk.kind == "code":
            for ln in blk.text.splitlines():
                p_el = ET.SubElement(section_el, _fb2_tag("p"))
                code_el = ET.SubElement(p_el, _fb2_tag("code"))
                code_el.text = _XML_INVALID_CHARS_RE.sub("", ln or " ")
            sec_has_content = True
        elif blk.kind == "list":
            for idx, item_txt in enumerate(blk.items, start=1):
                prefix = f"{idx}. " if blk.ordered else "• "
                p_el = ET.SubElement(section_el, _fb2_tag("p"))
                p_el.text = _XML_INVALID_CHARS_RE.sub("", prefix + item_txt)
            sec_has_content = True
        elif blk.kind == "table":
            for row_txt in blk.items:
                p_el = ET.SubElement(section_el, _fb2_tag("p"))
                p_el.text = _XML_INVALID_CHARS_RE.sub("", row_txt)
            sec_has_content = True
        elif blk.kind == "hr":
            ET.SubElement(section_el, _fb2_tag("empty-line"))
            sec_has_content = True
        elif blk.kind == "image" and include_images:
            img_obj = article.images.get(blk.image_url)
            if img_obj is not None and img_obj.raw_bytes and img_obj.bin_id:
                unique_id = f"{bin_prefix}{img_obj.bin_id}"
                binaries[unique_id] = (img_obj.mime_type, img_obj.raw_bytes)
                ET.SubElement(section_el, _fb2_tag("image"), {xlink_href: f"#{unique_id}"})
                if blk.image_caption:
                    cap_p = ET.SubElement(section_el, _fb2_tag("p"))
                    em = ET.SubElement(cap_p, _fb2_tag("emphasis"))
                    em.text = _XML_INVALID_CHARS_RE.sub("", blk.image_caption)
                sec_has_content = True

    if not sec_has_content:
        ET.SubElement(section_el, _fb2_tag("p")).text = _XML_INVALID_CHARS_RE.sub(
            "", article.description or article.title or article.url
        )


def build_web_article_fb2(
    article: WebArticle,
    *,
    include_images: bool = True,
    footnotes_for_links: bool = False,
    cover_bytes: bytes = b"",
    cover_mime: str = "image/jpeg",
) -> bytes:
    """Собирает валидный FictionBook 2.1 (.fb2) из очищенной WebArticle."""
    first, mid, last = split_author_name(article.author or article.site_name or article.domain)
    if not any((first, mid, last)):
        last = article.domain or "Web"

    ann_lines = []
    if article.description:
        ann_lines.append(article.description)
    src_meta = [f"Источник: {article.canonical_url or article.url}"]
    if article.published_at:
        src_meta.append(f"Дата публикации: {article.published_at}")
    if article.fetched_at:
        src_meta.append(f"Сохранено: {article.fetched_at}")
    ann_lines.append(" • ".join(src_meta))

    fb2, body = _build_fb2_shell(
        title=article.title or article.domain or "Article",
        authors=[(first, mid, last)],
        genres=["nonf_publicism"],
        lang=_normalize_lang(article.lang or "ru"),
        annotation="\n".join(ann_lines),
        series=article.series,
        publisher=article.site_name or article.domain,
        program_used=f"{APP_NAME} Web Article Importer",
    )

    ET.register_namespace("", _FB2_NS)
    ET.register_namespace("l", _XLINK_NS)

    desc = fb2.find(_fb2_tag("description"))
    ti = desc.find(_fb2_tag("title-info")) if desc is not None else None
    doc_info = desc.find(_fb2_tag("document-info")) if desc is not None else None
    if doc_info is not None and (article.canonical_url or article.url):
        ET.SubElement(doc_info, _fb2_tag("src-url")).text = _XML_INVALID_CHARS_RE.sub(
            "", article.canonical_url or article.url
        )

    binaries: dict[str, tuple[str, bytes]] = {}
    if cover_bytes:
        cov_ext = "png" if cover_mime == "image/png" else "jpg"
        cov_id = f"cover.{cov_ext}"
        binaries[cov_id] = (cover_mime or "image/jpeg", cover_bytes)
        if ti is not None:
            cp = ET.SubElement(ti, _fb2_tag("coverpage"))
            ET.SubElement(cp, _fb2_tag("image"), {_XLINK_HREF: f"#{cov_id}"})

    body_title = ET.SubElement(body, _fb2_tag("title"))
    ET.SubElement(body_title, _fb2_tag("p")).text = _XML_INVALID_CHARS_RE.sub("", article.title or "")

    footnotes: dict[str, tuple[str, list[str]]] = {}
    note_counter = [0]

    current_sec = ET.SubElement(body, _fb2_tag("section"))
    _append_article_blocks_to_section(
        current_sec,
        article,
        include_images=include_images,
        footnotes_for_links=footnotes_for_links,
        footnotes=footnotes,
        note_counter=note_counter,
        binaries=binaries,
        xlink_href=_XLINK_HREF,
    )

    _append_notes_and_binaries(fb2, footnotes, binaries)
    return ET.tostring(fb2, encoding="utf-8", xml_declaration=True)


def build_web_digest_fb2(
    digest: WebDigest,
    *,
    include_images: bool = True,
    footnotes_for_links: bool = False,
    cover_bytes: bytes = b"",
    cover_mime: str = "image/jpeg",
) -> bytes:
    """Собирает валидный FictionBook 2.1 (.fb2) дайджест/омнибус из нескольких статей."""
    if not digest.articles:
        raise WebArticleError("Список статей дайджеста пуст")

    first, mid, last = split_author_name(digest.author or "FBC Digest")
    if not any((first, mid, last)):
        last = "Digest"

    lang_counts: dict[str, int] = {}
    for a in digest.articles:
        lc = _normalize_lang(a.lang or "ru")
        lang_counts[lc] = lang_counts.get(lc, 0) + 1
    digest_lang = _normalize_lang(digest.lang) if digest.lang else max(lang_counts, key=lang_counts.get)

    ann_lines = [
        f"{i}. {a.title or a.domain} ({a.site_name or a.domain}, ~{a.reading_minutes} min)"
        for i, a in enumerate(digest.articles, start=1)
    ]
    if digest.created_at:
        ann_lines.append(f"Собрано: {digest.created_at}")

    publisher = ", ".join(digest.domains[:3]) or "Web Digest"
    fb2, body = _build_fb2_shell(
        title=digest.title or "Web Digest",
        authors=[(first, mid, last)],
        genres=["nonf_publicism"],
        lang=digest_lang,
        annotation="\n".join(ann_lines),
        series=digest.series,
        publisher=publisher,
        program_used=f"{APP_NAME} Web Digest Builder",
    )

    ET.register_namespace("", _FB2_NS)
    ET.register_namespace("l", _XLINK_NS)

    desc = fb2.find(_fb2_tag("description"))
    ti = desc.find(_fb2_tag("title-info")) if desc is not None else None
    doc_info = desc.find(_fb2_tag("document-info")) if desc is not None else None
    if doc_info is not None:
        for art in digest.articles:
            src = art.canonical_url or art.url
            if src:
                ET.SubElement(doc_info, _fb2_tag("src-url")).text = _XML_INVALID_CHARS_RE.sub("", src)

    binaries: dict[str, tuple[str, bytes]] = {}
    if cover_bytes:
        cov_ext = "png" if cover_mime == "image/png" else "jpg"
        cov_id = f"cover.{cov_ext}"
        binaries[cov_id] = (cover_mime or "image/jpeg", cover_bytes)
        if ti is not None:
            cp = ET.SubElement(ti, _fb2_tag("coverpage"))
            ET.SubElement(cp, _fb2_tag("image"), {_XLINK_HREF: f"#{cov_id}"})

    body_title = ET.SubElement(body, _fb2_tag("title"))
    ET.SubElement(body_title, _fb2_tag("p")).text = _XML_INVALID_CHARS_RE.sub("", digest.title or "Web Digest")

    footnotes: dict[str, tuple[str, list[str]]] = {}
    note_counter = [0]

    for art_idx, art in enumerate(digest.articles, start=1):
        sec = ET.SubElement(body, _fb2_tag("section"))
        sec_title = ET.SubElement(sec, _fb2_tag("title"))
        ET.SubElement(sec_title, _fb2_tag("p")).text = _XML_INVALID_CHARS_RE.sub(
            "", art.title or art.domain or f"Article {art_idx}"
        )

        meta_bits = [art.site_name or art.domain]
        if art.author and art.author.lower() != (art.site_name or "").lower():
            meta_bits.append(art.author)
        if art.published_at:
            meta_bits.append(art.published_at)
        meta_bits.append(f"~{art.reading_minutes} min")
        meta_str = " · ".join(b for b in meta_bits if b)
        if meta_str:
            mp = ET.SubElement(sec, _fb2_tag("p"))
            em = ET.SubElement(mp, _fb2_tag("emphasis"))
            em.text = _XML_INVALID_CHARS_RE.sub("", meta_str)
            ET.SubElement(sec, _fb2_tag("empty-line"))

        _append_article_blocks_to_section(
            sec,
            art,
            include_images=include_images,
            footnotes_for_links=footnotes_for_links,
            footnotes=footnotes,
            note_counter=note_counter,
            binaries=binaries,
            xlink_href=_XLINK_HREF,
            bin_prefix=f"a{art_idx:02d}_",
        )

    _append_notes_and_binaries(fb2, footnotes, binaries)
    return ET.tostring(fb2, encoding="utf-8", xml_declaration=True)
