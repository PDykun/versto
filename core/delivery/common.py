"""Общие утилиты и Keep-Alive HTTP-сессия для сетевой доставки книг (WebDAV, SFTP, KOReader)."""

from __future__ import annotations

import base64
import ipaddress
import mimetypes
import re
import sys
import urllib.parse
import uuid

from core.fb2_processor import ConversionCancelledError
from core.http_transport import (
    DEFAULT_STREAM_CHUNK_BYTES,
    RETRIABLE_HTTP_ERRORS,
    PinnedHttpSession,
)
from core.logger import get_logger, redact_url_credentials
from core.updater import (
    _PinnedIPHTTPConnection,
    _PinnedIPHTTPSConnection,
    safe_urlopen,
)

logger = get_logger("network_delivery")


def _nd_attr(name: str, default):
    """Разрешает символы через фасад core.network_delivery для совместимости с mock.patch."""
    mod = sys.modules.get("core.network_delivery")
    return getattr(mod, name, default) if mod is not None else default


_ORIG_SAFE_URLOPEN = safe_urlopen
_STREAM_CHUNK_BYTES = DEFAULT_STREAM_CHUNK_BYTES
_MAX_PROPFIND_BYTES = 4 * 1024 * 1024
_RETRIABLE_HTTP_ERRORS = RETRIABLE_HTTP_ERRORS

_SAFE_HOST_RE = re.compile(r"^[A-Za-z0-9._:\[\]-]{1,253}$")
_SAFE_USER_RE = re.compile(r"^[A-Za-z0-9._@+-]{1,128}$")

# Максимальный размер одного файла при сетевой отправке в память (WebDAV PUT / KOReader HTTP)
MAX_NETWORK_UPLOAD_BYTES = 512 * 1024 * 1024

# Стандартные порты UDP-рассылки KOReader / Calibre Wireless Device
KOREADER_DISCOVERY_PORTS = (54982, 48123, 39001, 44044, 59678)

# Коды операций протокола Calibre SmartDevice / KOReader Wireless
_OP_OK = 0
_OP_GET_INITIALIZATION_INFO = 0
_OP_GET_DEVICE_INFORMATION = 3
_OP_SEND_BOOK = 8
_OP_NOOP = 12


def _clean_remote_segments(remote_dir: str) -> list[str]:
    raw = str(remote_dir or "").replace("\\", "/").strip("/")
    if not raw:
        return []
    parts = [p.strip() for p in raw.split("/") if p.strip() and p.strip() not in (".", "..")]
    return parts


def _basic_auth_header(username: str, password: str) -> str:
    token = base64.b64encode(f"{username}:{password}".encode()).decode("ascii")
    return f"Basic {token}"


def _is_local_http_auth_host(url: str) -> bool:
    """Возвращает True для локальных/приватных хостов (localhost, RFC1918, .local, .lan)."""
    host = (urllib.parse.urlparse(str(url or "")).hostname or "").strip().lower().rstrip(".")
    if not host:
        return False
    if host == "localhost" or host.endswith((".local", ".lan")):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return bool(ip.is_loopback or ip.is_private)


def _warn_if_insecure_basic_auth(url: str, service_label: str) -> None:
    """Запрещает отправку Basic Auth по HTTP на публичные хосты; для LAN/localhost логирует предупреждение."""
    scheme = (urllib.parse.urlparse(str(url or "")).scheme or "").strip().lower()
    if scheme != "http":
        return
    if not _is_local_http_auth_host(url):
        raise ValueError(
            f"Отправка Basic Auth по незашифрованному HTTP на публичный хост ({service_label}) "
            f"запрещена: {redact_url_credentials(url)}. Используйте HTTPS."
        )
    _nd_attr("logger", logger).warning(
        "Отправка Basic Auth по незашифрованному HTTP (%s): %s",
        service_label,
        redact_url_credentials(url),
    )


def _guess_mime(filepath: str) -> str:
    low = str(filepath or "").lower()
    if low.endswith(".epub"):
        return "application/epub+zip"
    if low.endswith(".pdf"):
        return "application/pdf"
    if low.endswith(".azw3") or low.endswith(".mobi"):
        return "application/x-mobipocket-ebook"
    if low.endswith(".cbz"):
        return "application/vnd.comicbook+zip"
    if low.endswith(".cbr"):
        return "application/vnd.comicbook-rar"
    return mimetypes.guess_type(filepath)[0] or "application/octet-stream"


def _build_multipart_envelope(field_name: str, filename: str, content_type: str) -> tuple[bytes, bytes, str]:
    boundary = f"----VerstoUpload{uuid.uuid4().hex}"
    safe_fname = filename.replace('"', "'").replace("\r", "").replace("\n", "")
    head = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{field_name}"; filename="{safe_fname}"\r\n'
        f"Content-Type: {content_type}\r\n\r\n"
    ).encode()
    tail = f"\r\n--{boundary}--\r\n".encode()
    return head, tail, f"multipart/form-data; boundary={boundary}"


def _build_multipart_body(field_name: str, filename: str, file_bytes: bytes, content_type: str) -> tuple[bytes, str]:
    head, tail, ctype = _build_multipart_envelope(field_name, filename, content_type)
    return head + file_bytes + tail, ctype


class _KeepAliveHttpSession(PinnedHttpSession):
    """Потоковая HTTP/HTTPS Keep-Alive сессия сетевой доставки поверх ``PinnedHttpSession``."""

    def __init__(self, base_url: str, *, ctx=None, timeout: int = 30) -> None:
        super().__init__(
            base_url,
            ctx=ctx,
            timeout=timeout,
            allow_private=True,
            chunk_bytes=_STREAM_CHUNK_BYTES,
            cancel_exc=ConversionCancelledError,
            cancel_message="Сетевая отправка отменена.",
            http_conn_cls_getter=lambda: _nd_attr("_PinnedIPHTTPConnection", _PinnedIPHTTPConnection),
            https_conn_cls_getter=lambda: _nd_attr("_PinnedIPHTTPSConnection", _PinnedIPHTTPSConnection),
        )


