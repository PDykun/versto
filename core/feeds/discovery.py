"""Автообнаружение RSS / Atom / Substack лент по URL сайта с SSRF-защитой."""

from __future__ import annotations

import inspect
import urllib.parse
from dataclasses import replace
from typing import Any

from lxml import html as lxml_html

from core.feeds.models import MAX_FEED_BYTES, DiscoveredFeed, FeedError, ParsedFeed
from core.feeds.parser import is_substack_url, parse_feed_bytes
from core.updater import is_safe_http_url
from core.web_articles.http_fetch import decode_html_bytes, fetch_url_bytes, normalize_article_url
from core.web_articles.models import WebArticleError

_FEED_MIME_TYPES = {
    "application/rss+xml": "rss",
    "application/atom+xml": "atom",
    "application/rdf+xml": "rss",
    "application/xml": "rss",
    "text/xml": "rss",
}

_FEED_ACCEPT_HEADER = (
    "application/rss+xml, application/atom+xml, application/xml;q=0.9, "
    "text/xml;q=0.8, text/html;q=0.7, */*;q=0.5"
)


def normalize_substack_feed_url(url: str) -> str:
    """Преобразует URL публикации Substack (``https://name.substack.com/...``) к URL ленты ``/feed``."""
    norm = normalize_article_url(url)
    if not norm or not is_substack_url(norm):
        return ""
    parts = urllib.parse.urlsplit(norm)
    if not parts.hostname:
        return ""
    path = (parts.path or "").rstrip("/")
    if path.lower().endswith("/feed"):
        return norm
    return urllib.parse.urlunsplit((parts.scheme or "https", parts.netloc, "/feed", "", ""))


def extract_feed_links_from_html(html_text: str, base_url: str) -> list[DiscoveredFeed]:
    """Извлекает ссылки ``<link rel="alternate" type="application/rss+xml|atom+xml">`` из HTML-страницы."""
    if not html_text or "<link" not in html_text.lower():
        return []
    try:
        tree = lxml_html.fromstring(html_text)
    except Exception:
        return []

    discovered: list[DiscoveredFeed] = []
    seen_urls: set[str] = set()

    for link_el in tree.xpath("//link[@href]"):
        rel_tokens = {tok.strip().lower() for tok in str(link_el.get("rel") or "").split() if tok.strip()}
        if "alternate" not in rel_tokens:
            continue
        raw_type = str(link_el.get("type") or "").split(";", 1)[0].strip().lower()
        if raw_type not in ("application/rss+xml", "application/atom+xml", "application/rdf+xml"):
            continue
        href = str(link_el.get("href") or "").strip()
        if not href:
            continue
        resolved = urllib.parse.urljoin(base_url, href)
        if not is_safe_http_url(resolved, allow_relative=False, require_https=False):
            continue
        if resolved in seen_urls:
            continue
        seen_urls.add(resolved)
        kind = "substack" if is_substack_url(resolved) or is_substack_url(base_url) else _FEED_MIME_TYPES.get(raw_type, "rss")
        title = str(link_el.get("title") or "").strip()
        discovered.append(DiscoveredFeed(url=resolved, title=title, feed_kind=kind))

    return discovered


def _looks_like_xml_feed(raw_bytes: bytes, content_type: str) -> bool:
    ctype = (content_type or "").split(";", 1)[0].strip().lower()
    if ctype in ("application/rss+xml", "application/atom+xml", "application/rdf+xml", "application/xml", "text/xml"):
        return True
    head = raw_bytes[:512].lstrip().lower()
    return head.startswith((b"<?xml", b"<rss", b"<feed", b"<rdf:rdf"))


def fetch_and_parse_feed(
    url: str,
    *,
    etag: str = "",
    last_modified: str = "",
    cancel_event=None,
    fetcher=None,
) -> ParsedFeed:
    """Загружает и разбирает RSS/Atom-ленту по URL с соблюдением SSRF-проверок и HTTP-кэширования."""
    norm = normalize_article_url(url)
    if not norm:
        raise FeedError("Некорректный URL ленты")
    fetch_fn = fetcher if callable(fetcher) else fetch_url_bytes
    cache_info: dict[str, Any] = {}
    fetch_kwargs: dict[str, Any] = {
        "max_bytes": MAX_FEED_BYTES,
        "accept": _FEED_ACCEPT_HEADER,
        "is_document": True,
        "cancel_event": cancel_event,
    }
    cond_kwargs = {
        "if_none_match": etag,
        "if_modified_since": last_modified,
        "response_cache_out": cache_info,
    }
    if fetch_fn is fetch_url_bytes:
        fetch_kwargs.update(cond_kwargs)
    else:
        try:
            sig = inspect.signature(fetch_fn)
            has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
            for k, v in cond_kwargs.items():
                if has_var_kw or k in sig.parameters:
                    fetch_kwargs[k] = v
        except (TypeError, ValueError):
            fetch_kwargs.update(cond_kwargs)
    try:
        raw, final_url, _ctype = fetch_fn(norm, **fetch_kwargs)
    except WebArticleError as exc:
        raise FeedError(str(exc)) from exc
    eff_url = final_url or norm
    if cache_info.get("not_modified"):
        return ParsedFeed(
            url=eff_url,
            title="",
            etag=str(cache_info.get("etag") or etag),
            last_modified=str(cache_info.get("last_modified") or last_modified),
            not_modified=True,
        )
    parsed = parse_feed_bytes(raw, eff_url)
    return replace(
        parsed,
        etag=str(cache_info.get("etag") or ""),
        last_modified=str(cache_info.get("last_modified") or ""),
        not_modified=False,
    )


def discover_feeds_for_url(
    raw_url: str,
    *,
    cancel_event=None,
    fetcher=None,
) -> list[DiscoveredFeed]:
    """Автоматически определяет RSS / Atom / Substack ленты по URL сайта или прямой ссылке на ленту."""
    norm = normalize_article_url(raw_url)
    if not norm:
        raise FeedError("Введите корректный URL сайта или RSS-ленты")

    fetch_fn = fetcher if callable(fetcher) else fetch_url_bytes

    # 1. Быстрый путь для Substack
    sub_feed = normalize_substack_feed_url(norm)
    if sub_feed:
        try:
            raw_sub, final_sub, _ct_sub = fetch_fn(
                sub_feed,
                max_bytes=MAX_FEED_BYTES,
                accept=_FEED_ACCEPT_HEADER,
                is_document=True,
                cancel_event=cancel_event,
            )
            parsed_sub = parse_feed_bytes(raw_sub, final_sub or sub_feed)
            return [DiscoveredFeed(url=final_sub or sub_feed, title=parsed_sub.title, feed_kind="substack")]
        except (WebArticleError, FeedError):
            pass

    # 2. Загружаем указанный URL
    try:
        raw, final_url, ctype = fetch_fn(
            norm,
            max_bytes=MAX_FEED_BYTES,
            accept=_FEED_ACCEPT_HEADER,
            is_document=True,
            cancel_event=cancel_event,
        )
    except WebArticleError as exc:
        raise FeedError(str(exc)) from exc

    eff_url = final_url or norm

    # 3. Если сам URL уже является валидной XML-лентой
    if _looks_like_xml_feed(raw, ctype):
        try:
            parsed = parse_feed_bytes(raw, eff_url)
            return [DiscoveredFeed(url=eff_url, title=parsed.title, feed_kind=parsed.feed_kind)]
        except FeedError:
            pass

    # 4. Иначе ищем <link rel="alternate"> в HTML-странице
    html_text = decode_html_bytes(raw, ctype)
    links = extract_feed_links_from_html(html_text, eff_url)
    if links:
        return links

    raise FeedError("На странице не найдены RSS- или Atom-ленты")
