"""Безопасный HTTP-загрузчик веб-статей с защитой от SSRF, редиректами и gzip-лимитом."""

from __future__ import annotations

import re
import urllib.error
import urllib.parse
import urllib.request
import zlib
from typing import Any

from core.fs_utils import decode_bytes_with_fallback
from core.updater import (
    _build_ssl_context,
    _PinnedIPHTTPHandler,
    _PinnedIPHTTPSHandler,
    is_allowed_network_target,
    is_safe_http_url,
)
from core.web_articles.models import (
    _CHARSET_RE,
    _DEFAULT_USER_AGENT,
    DEFAULT_HTTP_TIMEOUT_SEC,
    MAX_HTML_BYTES,
    MAX_REDIRECTS,
    WebArticleError,
    _facade_attr,
)

_MD_LINK_URL_RE = re.compile(r"\[[^\]]*\]\((https?://[^\s)]+)\)", re.IGNORECASE)
_BARE_HTTP_URL_RE = re.compile(r"https?://[^\s<>\"'`\])]+", re.IGNORECASE)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def normalize_article_url(raw_url: str) -> str:
    """Нормализует введённый пользователем URL и проверяет базовую безопасность."""
    url = str(raw_url or "").strip()
    if not url:
        return ""
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", url):
        if "." in url.split("/", 1)[0] and " " not in url:
            url = "https://" + url
    return url


def parse_article_urls(raw_text: str) -> list[str]:
    """Извлекает и дедуплицирует список http(s) URL из многострочного текста (по строкам, списком или Markdown)."""
    urls: list[str] = []
    seen: set[str] = set()

    def _add(cand: str) -> None:
        cleaned = cand.strip().rstrip(",;.")
        norm = normalize_article_url(cleaned)
        if not norm or norm in seen:
            return
        if not is_safe_http_url(norm, allow_relative=False, require_https=False):
            return
        seen.add(norm)
        urls.append(norm)

    for raw_line in str(raw_text or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        # Снимаем маркеры списка (-, *, •, 1.)
        line = re.sub(r"^(?:[-*•]|\d+[.)])\s+", "", line).strip()
        if not line:
            continue
        md_matches = _MD_LINK_URL_RE.findall(line)
        if md_matches:
            for m in md_matches:
                _add(m)
            continue
        http_matches = _BARE_HTTP_URL_RE.findall(line)
        if http_matches:
            for m in http_matches:
                _add(m)
            continue
        # Домен без схемы (например, example.com/post)
        for token in re.split(r"[\s,;]+", line):
            tok = token.strip()
            if tok and "." in tok.split("/", 1)[0]:
                _add(tok)
    return urls


def _validate_public_http_url(url: str) -> None:
    if not is_safe_http_url(url, allow_relative=False, require_https=False):
        raise WebArticleError("Поддерживаются только ссылки http и https")
    allow_net = _facade_attr("is_allowed_network_target", is_allowed_network_target)
    if not allow_net(url, allow_private=False, resolve_dns=True):
        raise WebArticleError("Доступ к локальным и приватным сетевым адресам запрещён")


def _decompress_bounded(raw: bytes, encoding: str, max_bytes: int) -> bytes:
    """Распаковывает gzip/deflate с жёстким контролем лимита байт (защита от gzip-бомбы)."""
    enc = (encoding or "").strip().lower()
    if not enc or enc == "identity":
        return raw
    if enc in ("gzip", "x-gzip"):
        dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
    elif enc == "deflate":
        dec = zlib.decompressobj(zlib.MAX_WBITS)
    else:
        return raw

    out_chunks: list[bytes] = []
    total = 0
    try:
        mv = memoryview(raw)
        step = 65536
        for pos in range(0, len(mv), step):
            part = dec.decompress(mv[pos : pos + step], max_bytes - total + 1)
            total += len(part)
            if total > max_bytes or dec.unconsumed_tail:
                raise WebArticleError(f"Размер ответа превышает лимит ({max_bytes // (1024 * 1024)} МБ)")
            out_chunks.append(part)
        tail = dec.flush(max_bytes - total + 1)
        total += len(tail)
        if total > max_bytes:
            raise WebArticleError(f"Размер ответа превышает лимит ({max_bytes // (1024 * 1024)} МБ)")
        out_chunks.append(tail)
        return b"".join(out_chunks)
    except zlib.error:
        if enc == "deflate":
            dec2 = zlib.decompressobj(-zlib.MAX_WBITS)
            data2 = dec2.decompress(raw, max_bytes + 1)
            if len(data2) > max_bytes or dec2.unconsumed_tail:
                raise WebArticleError(f"Размер ответа превышает лимит ({max_bytes // (1024 * 1024)} МБ)") from None
            return data2
        return raw


def fetch_url_bytes(
    url: str,
    *,
    max_bytes: int = MAX_HTML_BYTES,
    timeout_sec: float = DEFAULT_HTTP_TIMEOUT_SEC,
    accept: str = "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    referer: str = "",
    is_document: bool = True,
    cancel_event=None,
    if_none_match: str = "",
    if_modified_since: str = "",
    response_cache_out: dict[str, Any] | None = None,
) -> tuple[bytes, str, str]:
    """Безопасно скачивает URL с проверкой SSRF на каждом редиректе, поддержкой gzip и лимитом байт.

    Возвращает ``(raw_bytes, final_url, content_type)``.
    """
    current_url = normalize_article_url(url)
    _validate_public_http_url(current_url)

    ssl_ctx = _build_ssl_context()
    opener = urllib.request.build_opener(
        _PinnedIPHTTPHandler(allow_private=False),
        _PinnedIPHTTPSHandler(context=ssl_ctx, allow_private=False),
        _NoRedirectHandler(),
    )

    for _hop in range(MAX_REDIRECTS + 1):
        if cancel_event is not None and cancel_event.is_set():
            raise WebArticleError("Загрузка отменена")
        headers = {
            "User-Agent": _DEFAULT_USER_AGENT,
            "Accept": accept,
            "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
            "Accept-Encoding": "gzip, deflate",
        }
        if is_document:
            headers.update({
                "Sec-Fetch-Dest": "document",
                "Sec-Fetch-Mode": "navigate",
                "Sec-Fetch-Site": "none",
                "Upgrade-Insecure-Requests": "1",
            })
        elif referer:
            headers["Referer"] = referer
            headers["Sec-Fetch-Dest"] = "image"
            headers["Sec-Fetch-Mode"] = "no-cors"
        inm = str(if_none_match or "").strip()
        ims = str(if_modified_since or "").strip()
        if inm:
            headers["If-None-Match"] = inm
        if ims:
            headers["If-Modified-Since"] = ims

        req = urllib.request.Request(current_url, headers=headers)
        try:
            resp = opener.open(req, timeout=timeout_sec)
        except urllib.error.HTTPError as e:
            if e.code in (301, 302, 303, 307, 308):
                loc = e.headers.get("Location") if e.headers else ""
                e.close()
                if not loc:
                    raise WebArticleError(f"HTTP {e.code}: пустой заголовок Location") from e
                next_url = urllib.parse.urljoin(current_url, loc.strip())
                _validate_public_http_url(next_url)
                current_url = next_url
                continue
            if e.code == 304 and (inm or ims):
                if response_cache_out is not None:
                    response_cache_out["not_modified"] = True
                    if e.headers:
                        response_cache_out["etag"] = str(e.headers.get("ETag") or "").strip()
                        response_cache_out["last_modified"] = str(e.headers.get("Last-Modified") or "").strip()
                e.close()
                return b"", current_url, ""
            code = getattr(e, "code", 0)
            reason = getattr(e, "reason", "") or str(e)
            e.close()
            raise WebArticleError(f"HTTP {code}: {reason}") from e
        except ValueError as e:
            raise WebArticleError("Доступ к локальным и приватным сетевым адресам запрещён") from e
        except urllib.error.URLError as e:
            raise WebArticleError(f"Ошибка сети: {e.reason}") from e
        except OSError as e:
            raise WebArticleError(f"Ошибка соединения: {e}") from e

        with resp:
            ctype = str(resp.headers.get("Content-Type") or "").strip()
            cenc = str(resp.headers.get("Content-Encoding") or "").strip().lower()
            cl_raw = resp.headers.get("Content-Length")
            if cl_raw and cl_raw.isdigit() and int(cl_raw) > max_bytes:
                raise WebArticleError(f"Размер ответа превышает лимит ({max_bytes // (1024 * 1024)} МБ)")
            chunks: list[bytes] = []
            total = 0
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise WebArticleError("Загрузка отменена")
                chunk = resp.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise WebArticleError(f"Размер ответа превышает лимит ({max_bytes // (1024 * 1024)} МБ)")
                chunks.append(chunk)
            raw_data = b"".join(chunks)
            if cenc and cenc != "identity":
                raw_data = _decompress_bounded(raw_data, cenc, max_bytes)
            if response_cache_out is not None:
                response_cache_out["not_modified"] = False
                response_cache_out["etag"] = str(resp.headers.get("ETag") or "").strip()
                response_cache_out["last_modified"] = str(resp.headers.get("Last-Modified") or "").strip()
            return raw_data, current_url, ctype

    raise WebArticleError("Слишком много перенаправлений")


def decode_html_bytes(raw: bytes, content_type: str = "") -> str:
    """Декодирует HTML-байты с учётом Content-Type и <meta charset>."""
    if not raw:
        return ""
    m = _CHARSET_RE.search(content_type or "")
    if m:
        enc = m.group(1).strip()
        try:
            return raw.decode(enc, errors="replace")
        except LookupError:
            pass
    head = raw[:4096].decode("ascii", errors="ignore")
    m2 = _CHARSET_RE.search(head)
    if m2:
        enc = m2.group(1).strip()
        try:
            return raw.decode(enc, errors="replace")
        except LookupError:
            pass
    return decode_bytes_with_fallback(raw)
