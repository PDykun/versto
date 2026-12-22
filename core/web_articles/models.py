"""Модели данных, константы и вспомогательные функции пакета core.web_articles."""

from __future__ import annotations

import re
import sys
import threading
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from xml.parsers import expat as _xml_expat

from core.logger import get_logger

logger = get_logger("web_article")

WEB_ARTICLES_SOURCE_ID = "web_articles"
WEB_ARTICLES_SUBDIR = "web_articles"
WEB_ARTICLES_INDEX_FILE = "articles_index.json"
_ARTICLES_INDEX_LOCK = threading.Lock()

MAX_HTML_BYTES = 5 * 1024 * 1024  # 5 MB
MAX_IMAGE_BYTES = 3 * 1024 * 1024  # 3 MB per image
MAX_INLINE_IMAGE_BYTES = 2 * 1024 * 1024  # 2 MB per inline image from browser
MAX_INLINE_IMAGES = 15
MAX_TOTAL_IMAGE_BYTES = 20 * 1024 * 1024  # 20 MB total per article
MAX_ARTICLE_IMAGES = 40
MAX_REDIRECTS = 5
DEFAULT_HTTP_TIMEOUT_SEC = 15.0
IMAGE_HTTP_TIMEOUT_SEC = 6.0
MAX_IMAGE_WORKERS = 6
MAX_TOTAL_IMAGES_TIME_SEC = 22.0
MAX_EMBEDDED_IMAGE_SIDE = 1600
LOW_CONTENT_WARNING_CHARS = 250
_MAX_TRAFILATURA_XML_BYTES = 20 * 1024 * 1024

_DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
_AD_NOISE_LINE_RE = re.compile(
    r"^(?:реклама\.?\s*(?:erid\s*=|ооо\b|ао\b|ип\b)?|erid\s*=|инн\s*:|рекламодатель\s*:|copy\s+id$)",
    re.IGNORECASE,
)

_DROP_SUBTREE_TAGS = frozenset({
    "script", "style", "noscript", "iframe", "svg", "canvas", "form",
    "nav", "footer", "aside", "button", "select", "textarea", "input",
    "template", "dialog", "audio", "video", "object", "embed",
})
_CHARSET_RE = re.compile(r"charset\s*=\s*['\"]?([a-zA-Z0-9._-]+)", re.IGNORECASE)
_WHITESPACE_RE = re.compile(r"\s+")
_WORD_RE = re.compile(r"[\wА-Яа-яЁё]+", re.UNICODE)


def _facade_attr(name: str, default: Any) -> Any:
    """Разрешает monkeypatchable-символ через фасад ``core.web_article``, если он загружен."""
    mod = sys.modules.get("core.web_article")
    return getattr(mod, name, default) if mod is not None else default


def _parse_trafilatura_xml_safe(xml_str: str, *, max_bytes: int | None = None) -> ET.Element | None:
    """Безопасно разбирает XML от trafilatura с ограничением размера и запретом DTD/ENTITY."""
    if not xml_str:
        return None
    limit = _MAX_TRAFILATURA_XML_BYTES if max_bytes is None else max_bytes
    xml_bytes = xml_str.encode("utf-8", errors="replace")
    if len(xml_bytes) > limit:
        logger.warning("trafilatura XML превышает лимит %d байт", limit)
        return None
    head = xml_bytes[:4096].lower()
    if b"<!doctype" in head or b"<!entity" in head:
        logger.warning("trafilatura XML содержит запрещённую декларацию DTD/ENTITY")
        return None
    try:
        expat_parser = _xml_expat.ParserCreate()

        def _forbid_dtd(*_args):
            raise _xml_expat.ExpatError("DTD/ENTITY declarations are forbidden")

        expat_parser.StartDoctypeDeclHandler = _forbid_dtd
        expat_parser.EntityDeclHandler = _forbid_dtd
        expat_parser.UnparsedEntityDeclHandler = _forbid_dtd
        expat_parser.Parse(xml_bytes, True)
        return ET.fromstring(xml_bytes)
    except (ET.ParseError, _xml_expat.ExpatError):
        return None


class WebArticleError(RuntimeError):
    """Ошибка загрузки или разбора веб-статьи."""


class WebArticleDuplicateError(WebArticleError):
    """Статья с тем же каноническим URL уже сохранена в Библиотеке URL."""

    def __init__(
        self,
        message: str,
        *,
        existing_entry: dict[str, Any] | None = None,
        existing_path: str = "",
    ) -> None:
        super().__init__(message)
        self.existing_entry: dict[str, Any] = dict(existing_entry or {})
        self.existing_path: str = existing_path


@dataclass
class WebArticleImage:
    """Изображение, найденное в статье (или обложка og:image)."""

    url: str
    alt: str = ""
    caption: str = ""
    raw_bytes: bytes = b""
    mime_type: str = ""
    bin_id: str = ""


@dataclass
class WebArticleBlock:
    """Структурный блок очищенной статьи (подготовлен для сборки одиночного FB2 и будущего омнибуса)."""

    kind: str  # heading | paragraph | quote | code | list | image | hr | table
    text: str = ""
    level: int = 2  # для heading (1..6)
    items: list[str] = field(default_factory=list)  # для list / table rows
    ordered: bool = False  # для list
    image_url: str = ""
    image_alt: str = ""
    image_caption: str = ""
    runs: list[tuple[str, str, str]] = field(default_factory=list)  # (kind: text|em|strong|code|link, text, href)


@dataclass
class WebArticle:
    """Нормализованная модель очищенной веб-статьи."""

    url: str
    canonical_url: str = ""
    domain: str = ""
    site_name: str = ""
    title: str = ""
    author: str = ""
    published_at: str = ""
    fetched_at: str = ""
    lang: str = "ru"
    description: str = ""
    lead_image_url: str = ""
    lead_image_bytes: bytes = b""
    lead_image_mime: str = ""
    blocks: list[WebArticleBlock] = field(default_factory=list)
    images: dict[str, WebArticleImage] = field(default_factory=dict)
    word_count: int = 0
    reading_minutes: int = 1
    low_content_warning: bool = False
    series: str = ""

    def excerpt_paragraphs(self, max_paras: int = 4, max_chars: int = 900) -> list[str]:
        """Возвращает первые несколько содержательных абзацев для превью и обложки."""
        out: list[str] = []
        total = 0
        for blk in self.blocks:
            if blk.kind not in ("paragraph", "quote"):
                continue
            txt = _WHITESPACE_RE.sub(" ", blk.text).strip()
            if len(txt) < 20:
                continue
            if total + len(txt) > max_chars and out:
                break
            out.append(txt)
            total += len(txt)
            if len(out) >= max_paras:
                break
        return out


@dataclass
class WebDigest:
    """Модель омнибуса / дайджеста из нескольких очищенных веб-статей."""

    title: str
    author: str = ""
    series: str = ""
    lang: str = "ru"
    articles: list[WebArticle] = field(default_factory=list)
    created_at: str = ""

    def __post_init__(self) -> None:
        if not self.created_at:
            self.created_at = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")

    @property
    def total_words(self) -> int:
        return sum(max(0, int(a.word_count or 0)) for a in self.articles)

    @property
    def total_reading_minutes(self) -> int:
        words = self.total_words
        return max(1, round(words / 200)) if words else max(1, len(self.articles))

    @property
    def total_images(self) -> int:
        return sum(len(a.images) for a in self.articles)

    @property
    def domains(self) -> list[str]:
        seen: list[str] = []
        for a in self.articles:
            d = (a.domain or a.site_name or "").strip()
            if d and d not in seen:
                seen.append(d)
        return seen
