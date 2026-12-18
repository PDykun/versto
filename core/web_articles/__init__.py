"""Пакет core.web_articles: загрузка, очистка, обложки, FB2-сборка и библиотека веб-статей."""

from core.web_articles.cover_renderer import (
    render_web_article_preview_cover,
    render_web_digest_preview_cover,
)
from core.web_articles.extractor import extract_web_article
from core.web_articles.fb2_builder import (
    build_web_article_fb2,
    build_web_digest_fb2,
)
from core.web_articles.http_fetch import (
    decode_html_bytes,
    fetch_url_bytes,
    normalize_article_url,
    parse_article_urls,
)
from core.web_articles.library_store import (
    ensure_web_articles_library_source,
    extract_url_from_drop_file,
    get_web_articles_dir,
    save_web_article_to_library,
    save_web_digest_to_library,
)
from core.web_articles.media_fetcher import (
    download_article_images,
    fetch_and_extract_web_article,
    fetch_and_extract_web_digest,
)
from core.web_articles.models import (
    DEFAULT_HTTP_TIMEOUT_SEC,
    IMAGE_HTTP_TIMEOUT_SEC,
    LOW_CONTENT_WARNING_CHARS,
    MAX_ARTICLE_IMAGES,
    MAX_EMBEDDED_IMAGE_SIDE,
    MAX_HTML_BYTES,
    MAX_IMAGE_BYTES,
    MAX_IMAGE_WORKERS,
    MAX_REDIRECTS,
    MAX_TOTAL_IMAGE_BYTES,
    MAX_TOTAL_IMAGES_TIME_SEC,
    WEB_ARTICLES_INDEX_FILE,
    WEB_ARTICLES_SOURCE_ID,
    WEB_ARTICLES_SUBDIR,
    WebArticle,
    WebArticleBlock,
    WebArticleError,
    WebArticleImage,
    WebDigest,
)

__all__ = [
    "DEFAULT_HTTP_TIMEOUT_SEC",
    "IMAGE_HTTP_TIMEOUT_SEC",
    "LOW_CONTENT_WARNING_CHARS",
    "MAX_ARTICLE_IMAGES",
    "MAX_EMBEDDED_IMAGE_SIDE",
    "MAX_HTML_BYTES",
    "MAX_IMAGE_BYTES",
    "MAX_IMAGE_WORKERS",
    "MAX_REDIRECTS",
    "MAX_TOTAL_IMAGE_BYTES",
    "MAX_TOTAL_IMAGES_TIME_SEC",
    "WEB_ARTICLES_INDEX_FILE",
    "WEB_ARTICLES_SOURCE_ID",
    "WEB_ARTICLES_SUBDIR",
    "WebArticle",
    "WebArticleBlock",
    "WebArticleError",
    "WebArticleImage",
    "WebDigest",
    "build_web_article_fb2",
    "build_web_digest_fb2",
    "decode_html_bytes",
    "download_article_images",
    "ensure_web_articles_library_source",
    "extract_url_from_drop_file",
    "extract_web_article",
    "fetch_and_extract_web_article",
    "fetch_and_extract_web_digest",
    "fetch_url_bytes",
    "get_web_articles_dir",
    "normalize_article_url",
    "parse_article_urls",
    "render_web_article_preview_cover",
    "render_web_digest_preview_cover",
    "save_web_article_to_library",
    "save_web_digest_to_library",
]
