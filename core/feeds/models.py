"""Модели данных и исключения подсистемы RSS / Atom / Substack и автодайджестов."""

from __future__ import annotations

from dataclasses import dataclass, field

from core.web_articles.models import WebDigest

MAX_FEED_BYTES = 5 * 1024 * 1024  # 5 MB
MAX_OPML_BYTES = 2 * 1024 * 1024  # 2 MB
MAX_FEED_ENTRIES = 200


class FeedError(RuntimeError):
    """Ошибка загрузки, разбора или обнаружения RSS / Atom / OPML."""


@dataclass(frozen=True)
class ParsedFeedEntry:
    """Одна нормализованная запись, извлечённая из RSS 2.0 или Atom 1.0."""

    guid: str
    url: str
    norm_url: str
    title: str
    author: str = ""
    published_at: str = ""
    excerpt: str = ""
    content_html: str = ""
    word_count: int = 0
    reading_minutes: int = 1
    domain: str = ""


@dataclass(frozen=True)
class ParsedFeed:
    """Разобранная RSS / Atom / Substack лента."""

    url: str
    title: str
    site_url: str = ""
    description: str = ""
    feed_kind: str = "rss"  # "rss" | "atom" | "substack"
    entries: tuple[ParsedFeedEntry, ...] = ()
    etag: str = ""
    last_modified: str = ""
    not_modified: bool = False


@dataclass(frozen=True)
class DiscoveredFeed:
    """Найденная при автообнаружении лента."""

    url: str
    title: str = ""
    feed_kind: str = "rss"  # "rss" | "atom" | "substack"


@dataclass(frozen=True)
class OpmlFeedEntry:
    """Запись подписки из файла OPML."""

    url: str
    title: str
    site_url: str = ""
    folder: str = ""
    feed_kind: str = "rss"


@dataclass
class DigestBuildResult:
    """Результат сборки дайджеста из элементов потока чтения."""

    digest: WebDigest
    fb2_bytes: bytes
    cover_bytes: bytes = b""
    cover_mime: str = "image/jpeg"
    included_item_ids: list[int] = field(default_factory=list)
    errors: list[tuple[int, str, str]] = field(default_factory=list)  # (item_id, url, error)
