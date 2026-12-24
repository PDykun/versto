"""Параллельная загрузка изображений и полный цикл загрузки веб-статей и дайджестов."""

from __future__ import annotations

import base64
import io
import re
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed

from PIL import Image

from core.metadata_models import _detect_image_mime_from_bytes
from core.web_articles.extractor import extract_web_article
from core.web_articles.http_fetch import decode_html_bytes, fetch_url_bytes, normalize_article_url
from core.web_articles.models import (
    IMAGE_HTTP_TIMEOUT_SEC,
    MAX_ARTICLE_IMAGES,
    MAX_EMBEDDED_IMAGE_SIDE,
    MAX_HTML_BYTES,
    MAX_IMAGE_BYTES,
    MAX_IMAGE_WORKERS,
    MAX_INLINE_IMAGE_BYTES,
    MAX_INLINE_IMAGES,
    MAX_TOTAL_IMAGE_BYTES,
    MAX_TOTAL_IMAGES_TIME_SEC,
    WebArticle,
    WebArticleBlock,
    WebArticleError,
    WebArticleImage,
    _facade_attr,
    logger,
)

_DATA_URI_B64_RE = re.compile(r"^data:image/[a-zA-Z0-9.+-]+;base64,(.+)$", re.IGNORECASE | re.DOTALL)


def _normalize_image_for_fb2(raw_bytes: bytes) -> tuple[bytes, str]:
    """Конвертирует WebP/AVIF/большие изображения в JPEG/PNG через Pillow для совместимости с ридерами."""
    mime = _detect_image_mime_from_bytes(raw_bytes)
    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            w, h = img.size
            needs_resize = max(w, h) > MAX_EMBEDDED_IMAGE_SIDE
            needs_convert = mime not in ("image/jpeg", "image/png")
            if not needs_resize and not needs_convert:
                return raw_bytes, mime
            if needs_resize:
                img.thumbnail((MAX_EMBEDDED_IMAGE_SIDE, MAX_EMBEDDED_IMAGE_SIDE), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            if img.mode in ("RGBA", "LA", "P") and mime == "image/png":
                img.convert("RGBA").save(buf, format="PNG", optimize=True)
                return buf.getvalue(), "image/png"
            if img.mode != "RGB":
                bg = Image.new("RGB", img.size, (255, 255, 255))
                if img.mode in ("RGBA", "LA"):
                    bg.paste(img, mask=img.split()[-1])
                else:
                    bg.paste(img.convert("RGB"))
                img = bg
            img.save(buf, format="JPEG", quality=86, optimize=True)
            return buf.getvalue(), "image/jpeg"
    except Exception:
        if mime in ("image/jpeg", "image/png"):
            return raw_bytes, mime
        return b"", ""


def _decode_inline_image_value(
    value: str | bytes,
    *,
    max_bytes: int = MAX_INLINE_IMAGE_BYTES,
) -> tuple[bytes, str]:
    """Декодирует и валидирует inline-изображение от браузера (bytes, data: URI или base64) через Pillow."""
    if isinstance(value, (bytes, bytearray)):
        raw = bytes(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return b"", ""
        m = _DATA_URI_B64_RE.match(text)
        b64_payload = m.group(1) if m else text
        b64_compact = "".join(b64_payload.split())
        max_b64_len = (max_bytes * 4 // 3) + 16
        if not b64_compact or len(b64_compact) > max_b64_len:
            return b"", ""
        try:
            raw = base64.b64decode(b64_compact, validate=True)
        except Exception:
            return b"", ""
    else:
        return b"", ""

    if not raw or len(raw) > max_bytes:
        return b"", ""
    return _normalize_image_for_fb2(raw)


def download_article_images(
    article: WebArticle,
    *,
    include_body_images: bool = True,
    inline_images: dict[str, str | bytes] | None = None,
    cancel_event=None,
    progress_cb: Callable[[str, int, int], None] | None = None,
    max_total_time_sec: float = MAX_TOTAL_IMAGES_TIME_SEC,
) -> None:
    """Параллельно скачивает обложку и изображения статьи с поддержкой inline_images и соблюдением лимитов и SSRF."""
    referer = article.canonical_url or article.url
    deadline = time.monotonic() + max_total_time_sec
    fetch_fn = _facade_attr("fetch_url_bytes", fetch_url_bytes)

    body_blocks: list[WebArticleBlock] = []
    seen_urls: set[str] = set()
    if include_body_images:
        for blk in article.blocks:
            if blk.kind != "image" or not blk.image_url:
                continue
            if blk.image_url in article.images or blk.image_url in seen_urls:
                continue
            seen_urls.add(blk.image_url)
            body_blocks.append(blk)
            if len(body_blocks) >= MAX_ARTICLE_IMAGES:
                break

    urls_to_fetch: list[str] = []
    if article.lead_image_url and not article.lead_image_bytes:
        urls_to_fetch.append(article.lead_image_url)
    for blk in body_blocks:
        if blk.image_url not in urls_to_fetch:
            urls_to_fetch.append(blk.image_url)

    total_imgs = len(urls_to_fetch)
    if total_imgs == 0:
        return

    if progress_cb is not None:
        progress_cb("images", 0, total_imgs)

    fetched_map: dict[str, tuple[bytes, str]] = {}
    network_urls: list[str] = []
    done_count = 0

    if isinstance(inline_images, dict) and inline_images:
        inline_used = 0
        for u in urls_to_fetch:
            if u in inline_images and inline_used < MAX_INLINE_IMAGES:
                inline_used += 1
                norm, mime = _decode_inline_image_value(inline_images[u])
                if norm and mime:
                    fetched_map[u] = (norm, mime)
                    done_count += 1
                    if progress_cb is not None:
                        progress_cb("images", done_count, total_imgs)
                    continue
            network_urls.append(u)
    else:
        network_urls = list(urls_to_fetch)

    def _fetch_one(img_url: str) -> tuple[str, bytes, str]:
        if cancel_event is not None and cancel_event.is_set():
            return img_url, b"", ""
        remaining = deadline - time.monotonic()
        if remaining <= 0.5:
            return img_url, b"", ""
        try:
            raw, _final, _ct = fetch_fn(
                img_url,
                max_bytes=MAX_IMAGE_BYTES,
                timeout_sec=min(IMAGE_HTTP_TIMEOUT_SEC, remaining),
                accept="image/avif,image/webp,image/png,image/jpeg,*/*;q=0.5",
                referer=referer,
                is_document=False,
                cancel_event=cancel_event,
            )
            norm, mime = _normalize_image_for_fb2(raw)
            return img_url, norm, mime
        except Exception as e:
            logger.debug("Пропущено изображение %s: %s", img_url, e)
            return img_url, b"", ""

    if network_urls:
        workers = min(MAX_IMAGE_WORKERS, len(network_urls))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            future_to_url = {pool.submit(_fetch_one, u): u for u in network_urls}
            for fut in as_completed(future_to_url):
                if cancel_event is not None and cancel_event.is_set():
                    for pending in future_to_url:
                        pending.cancel()
                    break
                done_count += 1
                try:
                    u, norm, mime = fut.result()
                    if norm and mime:
                        fetched_map[u] = (norm, mime)
                except Exception as exc:
                    logger.debug("Ошибка получения результата загрузки изображения %s: %s", future_to_url.get(fut), exc)
                if progress_cb is not None:
                    progress_cb("images", done_count, total_imgs)
                if time.monotonic() >= deadline:
                    for pending in future_to_url:
                        pending.cancel()
                    break

    total_bytes = 0
    if article.lead_image_url and not article.lead_image_bytes:
        lead_res = fetched_map.get(article.lead_image_url)
        if lead_res:
            article.lead_image_bytes, article.lead_image_mime = lead_res
            total_bytes += len(lead_res[0])

    img_counter = 0
    for blk in body_blocks:
        res = fetched_map.get(blk.image_url)
        if not res:
            continue
        norm, mime = res
        if total_bytes + len(norm) > MAX_TOTAL_IMAGE_BYTES:
            break
        img_counter += 1
        ext = "png" if mime == "image/png" else "jpg"
        bin_id = f"img_{img_counter:03d}.{ext}"
        article.images[blk.image_url] = WebArticleImage(
            url=blk.image_url,
            alt=blk.image_alt,
            caption=blk.image_caption,
            raw_bytes=norm,
            mime_type=mime,
            bin_id=bin_id,
        )
        total_bytes += len(norm)
        if not article.lead_image_bytes:
            article.lead_image_bytes = norm
            article.lead_image_mime = mime


def extract_web_article_from_html(
    html_text: str,
    url: str,
    *,
    include_images: bool = True,
    inline_images: dict[str, str | bytes] | None = None,
    cancel_event=None,
    progress_cb: Callable[[str, int, int], None] | None = None,
) -> WebArticle:
    """Очищает уже загруженный HTML (например, из браузерного расширения) и подтягивает изображения."""
    if not isinstance(html_text, str):
        raise WebArticleError("HTML payload must be a string")
    if len(html_text.encode("utf-8", errors="replace")) > MAX_HTML_BYTES:
        raise WebArticleError(f"HTML превышает лимит {MAX_HTML_BYTES // (1024 * 1024)} МБ")
    if progress_cb is not None:
        progress_cb("extract", 0, 0)
    article = extract_web_article(html_text, url)
    download_article_images(
        article,
        include_body_images=include_images,
        inline_images=inline_images,
        cancel_event=cancel_event,
        progress_cb=progress_cb,
    )
    return article


def fetch_and_extract_web_article(
    url: str,
    *,
    include_images: bool = True,
    cancel_event=None,
    progress_cb: Callable[[str, int, int], None] | None = None,
) -> WebArticle:
    """Полный цикл: загрузка HTML → очистка trafilatura → параллельное скачивание изображений."""
    if progress_cb is not None:
        progress_cb("page", 0, 0)
    fetch_fn = _facade_attr("fetch_url_bytes", fetch_url_bytes)
    raw_html, final_url, content_type = fetch_fn(url, cancel_event=cancel_event)
    html_text = decode_html_bytes(raw_html, content_type)
    return extract_web_article_from_html(
        html_text,
        final_url,
        include_images=include_images,
        cancel_event=cancel_event,
        progress_cb=progress_cb,
    )


def fetch_and_extract_web_digest(
    urls: list[str],
    *,
    include_images: bool = True,
    cancel_event=None,
    progress_cb: Callable[[int, int, str, str, int, int], None] | None = None,
    article_fetcher: Callable[..., WebArticle] | None = None,
) -> tuple[list[WebArticle], list[tuple[str, str]]]:
    """Загружает и очищает список статей для дайджеста, не прерываясь на одиночных ошибках."""
    clean_urls: list[str] = []
    seen: set[str] = set()
    for raw_u in urls:
        u = normalize_article_url(raw_u)
        if u and u not in seen:
            seen.add(u)
            clean_urls.append(u)

    articles: list[WebArticle] = []
    errors: list[tuple[str, str]] = []
    total_urls = len(clean_urls)

    for idx, u in enumerate(clean_urls, start=1):
        if cancel_event is not None and cancel_event.is_set():
            break

        def _sub_progress(stage: str, done: int, total: int, _idx=idx, _u=u) -> None:
            if progress_cb is not None:
                progress_cb(_idx, total_urls, _u, stage, done, total)

        try:
            if callable(article_fetcher):
                _sub_progress("page", 0, 0)
                art = article_fetcher(u, include_images, cancel_event)
            else:
                art = fetch_and_extract_web_article(
                    u,
                    include_images=include_images,
                    cancel_event=cancel_event,
                    progress_cb=_sub_progress,
                )
            if cancel_event is not None and cancel_event.is_set():
                break
            if art is not None:
                articles.append(art)
        except Exception as e:
            if cancel_event is not None and cancel_event.is_set():
                break
            logger.warning("Дайджест: ошибка загрузки %s: %s", u, e)
            errors.append((u, str(e)))

    return articles, errors
