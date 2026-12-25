"""Безопасный импорт и экспорт подписок в формате OPML 2.0."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime

from lxml import etree

from core.feeds.models import MAX_OPML_BYTES, FeedError, OpmlFeedEntry
from core.feeds.parser import is_substack_url
from core.updater import is_safe_http_url
from core.xml_security import XmlSecurityError, check_xml_prolog_safe


def _walk_opml_outlines(
    parent,
    *,
    folder: str,
    out: list[OpmlFeedEntry],
    seen_urls: set[str],
) -> None:
    for node in parent:
        tag = node.tag.rsplit("}", 1)[-1].lower() if isinstance(node.tag, str) else ""
        if tag != "outline":
            continue
        xml_url = str(node.get("xmlUrl") or node.get("xmlurl") or "").strip()
        title = str(node.get("title") or node.get("text") or "").strip()
        site_url = str(node.get("htmlUrl") or node.get("htmlurl") or "").strip()
        raw_type = str(node.get("type") or "").strip().lower()

        if xml_url:
            if is_safe_http_url(xml_url, allow_relative=False, require_https=False) and xml_url not in seen_urls:
                seen_urls.add(xml_url)
                if is_substack_url(xml_url) or is_substack_url(site_url):
                    kind = "substack"
                elif raw_type == "atom":
                    kind = "atom"
                else:
                    kind = "rss"
                safe_site = site_url if is_safe_http_url(site_url, allow_relative=False, require_https=False) else ""
                out.append(
                    OpmlFeedEntry(
                        url=xml_url,
                        title=title or xml_url,
                        site_url=safe_site,
                        folder=folder,
                        feed_kind=kind,
                    )
                )
        else:
            next_folder = f"{folder}/{title}".strip("/") if (folder and title) else (title or folder)
            _walk_opml_outlines(node, folder=next_folder, out=out, seen_urls=seen_urls)


def parse_opml_bytes(raw_bytes: bytes) -> list[OpmlFeedEntry]:
    """Разбирает OPML 2.0 с защитой от XXE и возвращает плоский список подписок с папками."""
    if not raw_bytes:
        raise FeedError("Пустой OPML-файл")
    try:
        check_xml_prolog_safe(
            raw_bytes,
            max_bytes=MAX_OPML_BYTES,
            raise_on_expat_error=False,
            error_message="OPML содержит запрещённые XML-декларации DOCTYPE/ENTITY",
        )
    except XmlSecurityError as exc:
        raise FeedError(str(exc)) from exc

    parser = etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        load_dtd=False,
        huge_tree=False,
        recover=True,
    )
    try:
        root = etree.fromstring(raw_bytes, parser=parser)
    except etree.XMLSyntaxError as exc:
        raise FeedError(f"Ошибка разбора OPML: {exc}") from exc
    if root is None:
        raise FeedError("Не удалось разобрать OPML")

    body = None
    for child in root:
        tag = child.tag.rsplit("}", 1)[-1].lower() if isinstance(child.tag, str) else ""
        if tag == "body":
            body = child
            break
    if body is None:
        raise FeedError("Некорректный OPML: отсутствует элемент <body>")

    entries: list[OpmlFeedEntry] = []
    _walk_opml_outlines(body, folder="", out=entries, seen_urls=set())
    return entries


def export_opml_bytes(
    feeds: Iterable[OpmlFeedEntry],
    *,
    title: str = "Versto Subscriptions",
) -> bytes:
    """Генерирует валидный OPML 2.0 XML (UTF-8) с группировкой подписок по папкам."""
    root = etree.Element("opml", version="2.0")
    head = etree.SubElement(root, "head")
    etree.SubElement(head, "title").text = str(title or "Versto Subscriptions")
    etree.SubElement(head, "dateCreated").text = datetime.now(UTC).strftime("%a, %d %b %Y %H:%M:%S GMT")

    body = etree.SubElement(root, "body")
    folders: dict[str, etree._Element] = {}

    for feed in feeds:
        url = str(feed.url or "").strip()
        if not url:
            continue
        folder_name = str(feed.folder or "").strip()
        parent = body
        if folder_name:
            if folder_name not in folders:
                folders[folder_name] = etree.SubElement(
                    body,
                    "outline",
                    text=folder_name,
                    title=folder_name,
                )
            parent = folders[folder_name]

        attrs = {
            "type": "rss" if feed.feed_kind != "atom" else "atom",
            "text": feed.title or url,
            "title": feed.title or url,
            "xmlUrl": url,
        }
        if feed.site_url:
            attrs["htmlUrl"] = feed.site_url
        etree.SubElement(parent, "outline", **attrs)

    return etree.tostring(root, encoding="utf-8", xml_declaration=True, pretty_print=True)
