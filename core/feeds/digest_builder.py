"""Сборка FB2-дайджеста из элементов потока чтения с fallback на контент RSS/Substack."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path

from core.feeds.models import DigestBuildResult, FeedError
from core.logger import get_logger
from core.user_state_feeds import WebFeedItem
from core.web_articles.cover_renderer import render_web_digest_preview_cover
from core.web_articles.fb2_builder import build_web_digest_fb2
from core.web_articles.media_fetcher import extract_web_article_from_html, fetch_and_extract_web_article
from core.web_articles.models import LOW_CONTENT_WARNING_CHARS, WebArticle, WebDigest

logger = get_logger("feeds.digest_builder")


def _wrap_feed_html_document(item: WebFeedItem) -> str:
    """Оборачивает HTML-фрагмент из RSS ``<content:encoded>`` / Atom ``<content>`` в полноценный HTML-документ."""
    title_safe = (item.title or item.domain or "Article").replace("<", "&lt;").replace(">", "&gt;")
    author_meta = (
        f'<meta name="author" content="{item.author.replace(chr(34), "&quot;")}" />' if item.author else ""
    )
    return (
        f"<!DOCTYPE html><html><head><meta charset='utf-8'>"
        f"<title>{title_safe}</title>{author_meta}</head>"
        f"<body><article><h1>{title_safe}</h1>{item.content_html}</article></body></html>"
    )


def _article_from_feed_item(
    item: WebFeedItem,
    *,
    include_images: bool,
    prefer_feed_content: bool,
    cancel_event=None,
    article_fetcher: Callable[..., WebArticle] | None = None,
) -> WebArticle:
    """Извлекает WebArticle для элемента ленты: живая загрузка или fallback на ``content_html`` при paywall/сбое."""
    has_inline_html = len(item.content_html.strip()) >= LOW_CONTENT_WARNING_CHARS

    def _from_inline() -> WebArticle:
        art = extract_web_article_from_html(
            _wrap_feed_html_document(item),
            item.url,
            include_images=include_images,
            cancel_event=cancel_event,
        )
        if not art.title and item.title:
            art.title = item.title
        if not art.author and item.author:
            art.author = item.author
        if not art.site_name and item.site_name:
            art.site_name = item.site_name
        if not art.published_at and item.published_at:
            art.published_at = item.published_at
        return art

    if prefer_feed_content and has_inline_html:
        return _from_inline()

    live_article: WebArticle | None = None
    live_error: Exception | None = None
    try:
        if callable(article_fetcher):
            live_article = article_fetcher(item.url, include_images=include_images, cancel_event=cancel_event)
        else:
            live_article = fetch_and_extract_web_article(
                item.url,
                include_images=include_images,
                cancel_event=cancel_event,
            )
    except Exception as exc:
        live_error = exc
        logger.debug("Ошибка живой загрузки %s (fallback на RSS-контент=%s): %s", item.url, has_inline_html, exc)

    if live_article is not None and not live_article.low_content_warning:
        if not live_article.author and item.author:
            live_article.author = item.author
        if not live_article.site_name and item.site_name:
            live_article.site_name = item.site_name
        return live_article

    if has_inline_html:
        inline_art = _from_inline()
        if live_article is None or inline_art.word_count > live_article.word_count:
            return inline_art

    if live_article is not None:
        return live_article
    raise FeedError(str(live_error or f"Не удалось загрузить статью: {item.url}"))


def build_digest_from_feed_items(
    items: Sequence[WebFeedItem],
    *,
    title: str = "",
    author: str = "Versto Digest",
    series: str = "Периодика",
    lang: str = "",
    include_images: bool = True,
    footnotes_for_links: bool = False,
    prefer_feed_content: bool = False,
    fonts_dir: Path | str | None = None,
    cancel_event=None,
    article_fetcher: Callable[..., WebArticle] | None = None,
) -> DigestBuildResult:
    """Собирает единый FB2-дайджест с обложкой из выбранных элементов ``WebFeedItem``."""
    if not items:
        raise FeedError("Нет статей для сборки дайджеста")

    articles: list[WebArticle] = []
    included_ids: list[int] = []
    errors: list[tuple[int, str, str]] = []

    for item in items:
        if cancel_event is not None and cancel_event.is_set():
            break
        try:
            art = _article_from_feed_item(
                item,
                include_images=include_images,
                prefer_feed_content=prefer_feed_content,
                cancel_event=cancel_event,
                article_fetcher=article_fetcher,
            )
            articles.append(art)
            included_ids.append(item.id)
        except Exception as exc:
            errors.append((item.id, item.url, str(exc)))

    if not articles:
        first_err = errors[0][2] if errors else "пустой список"
        raise FeedError(f"Не удалось подготовить ни одной статьи для дайджеста: {first_err}")

    eff_title = str(title or "").strip() or f"Дайджест — {datetime.now(UTC).strftime('%Y-%m-%d')}"
    digest = WebDigest(
        title=eff_title,
        author=author,
        series=series,
        lang=lang,
        articles=articles,
    )
    cover_bytes, cover_mime = render_web_digest_preview_cover(digest, fonts_dir=fonts_dir)
    fb2_bytes = build_web_digest_fb2(
        digest,
        include_images=include_images,
        footnotes_for_links=footnotes_for_links,
        cover_bytes=cover_bytes,
        cover_mime=cover_mime,
    )
    return DigestBuildResult(
        digest=digest,
        fb2_bytes=fb2_bytes,
        cover_bytes=cover_bytes,
        cover_mime=cover_mime,
        included_item_ids=included_ids,
        errors=errors,
    )
