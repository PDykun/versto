"""Безопасный headless-парсер RSS 2.0 / Atom 1.0 / Substack на базе lxml и xml_security."""

from __future__ import annotations

import email.utils
import re
import urllib.parse
from datetime import UTC, datetime

from lxml import etree
from lxml import html as lxml_html

from core.feeds.models import MAX_FEED_BYTES, MAX_FEED_ENTRIES, FeedError, ParsedFeed, ParsedFeedEntry
from core.updater import is_safe_http_url
from core.web_articles.library_store import _normalize_url_for_dedup
from core.xml_security import XmlSecurityError, check_xml_prolog_safe

_ATOM_NS = "http://www.w3.org/2005/Atom"
_CONTENT_NS = "http://purl.org/rss/1.0/modules/content/"
_DC_NS = "http://purl.org/dc/elements/1.1/"

_WS_RE = re.compile(r"\s+")
_WORD_RE = re.compile(r"[\wА-Яа-яЁё]+", re.UNICODE)
_SUBSTACK_HOST_RE = re.compile(r"(?:^|\.)substack\.com$", re.IGNORECASE)


def _local_tag(el) -> str:
    tag = getattr(el, "tag", "")
    if not isinstance(tag, str):
        return ""
    if "}" in tag:
        return tag.rsplit("}", 1)[1].lower()
    return tag.lower()


def _clean_text(raw: str | None) -> str:
    return _WS_RE.sub(" ", str(raw or "")).strip()


def _html_to_plain_text(raw_html: str) -> str:
    text = str(raw_html or "").strip()
    if not text:
        return ""
    if "<" not in text and ">" not in text:
        return _clean_text(text)
    try:
        frag = lxml_html.fromstring(f"<div>{text}</div>")
        return _clean_text(frag.text_content())
    except Exception:
        return _clean_text(re.sub(r"<[^>]+>", " ", text))


def _estimate_reading_stats(plain_text: str) -> tuple[int, int]:
    words = len(_WORD_RE.findall(plain_text or ""))
    minutes = max(1, round(words / 200)) if words else 1
    return words, minutes


def _parse_feed_datetime(raw: str | None) -> str:
    """Нормализует RFC 2822 / ISO-8601 дату публикации к UTC ISO-8601 (``YYYY-MM-DDTHH:MM:SSZ``)."""
    txt = str(raw or "").strip()
    if not txt:
        return ""
    # 1. RFC 2822 (RSS pubDate)
    try:
        dt = email.utils.parsedate_to_datetime(txt)
        if dt is not None:
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=UTC)
            return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError, OverflowError):
        pass
    # 2. ISO-8601 (Atom published/updated, dc:date)
    iso = txt[:-1] + "+00:00" if txt.endswith(("Z", "z")) else txt
    try:
        dt = datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        pass
    return txt[:32]


def is_substack_url(url: str) -> bool:
    parts = urllib.parse.urlsplit(str(url or "").strip())
    host = (parts.hostname or "").lower()
    return bool(host and _SUBSTACK_HOST_RE.search(host))


def _detect_feed_kind(root_tag: str, feed_url: str, site_url: str, generator_text: str) -> str:
    if (
        is_substack_url(feed_url)
        or is_substack_url(site_url)
        or "substack" in (generator_text or "").lower()
    ):
        return "substack"
    return "atom" if root_tag == "feed" else "rss"


def _resolve_entry_url(raw_url: str, base_url: str) -> str:
    cand = str(raw_url or "").strip()
    if not cand:
        return ""
    joined = urllib.parse.urljoin(base_url, cand) if base_url else cand
    if not is_safe_http_url(joined, allow_relative=False, require_https=False):
        return ""
    return joined


def _make_excerpt(plain_text: str, max_chars: int = 280) -> str:
    txt = _clean_text(plain_text)
    if len(txt) <= max_chars:
        return txt
    cut = txt[:max_chars].rsplit(" ", 1)[0].strip()
    return (cut or txt[:max_chars]).rstrip(".,;:") + "…"


def _parse_rss_channel(root, feed_url: str) -> ParsedFeed:
    channel = root.find("channel")
    if channel is None:
        for child in root:
            if _local_tag(child) == "channel":
                channel = child
                break
    if channel is None:
        raise FeedError("Некорректная RSS-лента: отсутствует элемент <channel>")

    title = _clean_text(channel.findtext("title")) or feed_url
    site_url = _resolve_entry_url(channel.findtext("link") or "", feed_url)
    description = _html_to_plain_text(channel.findtext("description") or "")
    generator = _clean_text(channel.findtext("generator"))
    feed_kind = _detect_feed_kind("rss", feed_url, site_url, generator)
    base_url = site_url or feed_url

    entries: list[ParsedFeedEntry] = []
    seen_keys: set[str] = set()

    for item in channel:
        if _local_tag(item) != "item":
            continue
        if len(entries) >= MAX_FEED_ENTRIES:
            break

        raw_link = _clean_text(item.findtext("link"))
        raw_guid = _clean_text(item.findtext("guid"))
        if not raw_link and raw_guid and is_safe_http_url(raw_guid, allow_relative=False, require_https=False):
            raw_link = raw_guid
        entry_url = _resolve_entry_url(raw_link, base_url)
        if not entry_url:
            continue
        norm_url = _normalize_url_for_dedup(entry_url) or entry_url.lower()
        guid = raw_guid or norm_url
        dedup_key = f"{guid}|{norm_url}"
        if dedup_key in seen_keys or norm_url in seen_keys:
            continue
        seen_keys.add(dedup_key)
        seen_keys.add(norm_url)

        item_title = _clean_text(item.findtext("title")) or entry_url
        author = _clean_text(item.findtext(f"{{{_DC_NS}}}creator")) or _clean_text(item.findtext("author"))
        pub_raw = item.findtext("pubDate") or item.findtext(f"{{{_DC_NS}}}date")
        published_at = _parse_feed_datetime(pub_raw)

        content_encoded = str(item.findtext(f"{{{_CONTENT_NS}}}encoded") or "").strip()
        desc_html = str(item.findtext("description") or "").strip()
        body_html = content_encoded or desc_html
        plain_body = _html_to_plain_text(body_html)
        plain_desc = _html_to_plain_text(desc_html) or plain_body
        words, minutes = _estimate_reading_stats(plain_body)
        domain = (urllib.parse.urlsplit(entry_url).hostname or "").lower().removeprefix("www.")

        entries.append(
            ParsedFeedEntry(
                guid=guid,
                url=entry_url,
                norm_url=norm_url,
                title=item_title,
                author=author,
                published_at=published_at,
                excerpt=_make_excerpt(plain_desc),
                content_html=body_html,
                word_count=words,
                reading_minutes=minutes,
                domain=domain,
            )
        )

    return ParsedFeed(
        url=feed_url,
        title=title,
        site_url=site_url,
        description=description,
        feed_kind=feed_kind,
        entries=tuple(entries),
    )


def _atom_pick_link(el, base_url: str) -> str:
    fallback = ""
    for child in el:
        if _local_tag(child) != "link":
            continue
        href = str(child.get("href") or "").strip()
        if not href:
            continue
        rel = str(child.get("rel") or "alternate").strip().lower()
        resolved = _resolve_entry_url(href, base_url)
        if not resolved:
            continue
        if rel == "alternate":
            return resolved
        if not fallback and rel != "self":
            fallback = resolved
    return fallback


def _atom_child_text(el, tag_name: str) -> str:
    for child in el:
        if _local_tag(child) == tag_name:
            if child.get("type") == "xhtml" and len(child):
                return "".join(etree.tostring(sub, encoding="unicode") for sub in child)
            return "".join(child.itertext())
    return ""


def _parse_atom_feed(root, feed_url: str) -> ParsedFeed:
    title = _clean_text(_atom_child_text(root, "title")) or feed_url
    site_url = _atom_pick_link(root, feed_url)
    description = _html_to_plain_text(_atom_child_text(root, "subtitle"))
    generator = _clean_text(_atom_child_text(root, "generator"))
    feed_kind = _detect_feed_kind("feed", feed_url, site_url, generator)
    base_url = site_url or feed_url

    entries: list[ParsedFeedEntry] = []
    seen_keys: set[str] = set()

    for entry in root:
        if _local_tag(entry) != "entry":
            continue
        if len(entries) >= MAX_FEED_ENTRIES:
            break

        entry_url = _atom_pick_link(entry, base_url)
        raw_id = _clean_text(_atom_child_text(entry, "id"))
        if not entry_url and raw_id and is_safe_http_url(raw_id, allow_relative=False, require_https=False):
            entry_url = raw_id
        if not entry_url:
            continue
        norm_url = _normalize_url_for_dedup(entry_url) or entry_url.lower()
        guid = raw_id or norm_url
        if norm_url in seen_keys:
            continue
        seen_keys.add(norm_url)

        item_title = _clean_text(_atom_child_text(entry, "title")) or entry_url
        author = ""
        for child in entry:
            if _local_tag(child) == "author":
                author = _clean_text(_atom_child_text(child, "name"))
                if author:
                    break
        pub_raw = _atom_child_text(entry, "published") or _atom_child_text(entry, "updated")
        published_at = _parse_feed_datetime(pub_raw)

        content_html = _atom_child_text(entry, "content").strip()
        summary_html = _atom_child_text(entry, "summary").strip()
        body_html = content_html or summary_html
        plain_body = _html_to_plain_text(body_html)
        plain_summary = _html_to_plain_text(summary_html) or plain_body
        words, minutes = _estimate_reading_stats(plain_body)
        domain = (urllib.parse.urlsplit(entry_url).hostname or "").lower().removeprefix("www.")

        entries.append(
            ParsedFeedEntry(
                guid=guid,
                url=entry_url,
                norm_url=norm_url,
                title=item_title,
                author=author,
                published_at=published_at,
                excerpt=_make_excerpt(plain_summary),
                content_html=body_html,
                word_count=words,
                reading_minutes=minutes,
                domain=domain,
            )
        )

    return ParsedFeed(
        url=feed_url,
        title=title,
        site_url=site_url,
        description=description,
        feed_kind=feed_kind,
        entries=tuple(entries),
    )


def parse_feed_bytes(raw_bytes: bytes, feed_url: str) -> ParsedFeed:
    """Безопасно разбирает RSS 2.0 / Atom 1.0 XML с защитой от XXE и Billion Laughs."""
    if not raw_bytes:
        raise FeedError("Пустой ответ ленты")
    try:
        check_xml_prolog_safe(
            raw_bytes,
            max_bytes=MAX_FEED_BYTES,
            raise_on_expat_error=False,
            error_message="Обнаружены запрещённые XML-декларации DOCTYPE/ENTITY",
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
        raise FeedError(f"Ошибка разбора XML ленты: {exc}") from exc
    if root is None:
        raise FeedError("Не удалось разобрать XML ленты")

    root_tag = _local_tag(root)
    if root_tag in ("rss", "rdf"):
        return _parse_rss_channel(root, feed_url)
    if root_tag == "feed":
        return _parse_atom_feed(root, feed_url)
    raise FeedError(f"Неподдерживаемый формат ленты: <{root_tag or 'unknown'}>")
