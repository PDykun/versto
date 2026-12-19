"""Общие утилиты и Keep-Alive HTTP-сессия для сетевой доставки книг (WebDAV, SFTP, KOReader)."""

from __future__ import annotations

import base64
import http.client
import ipaddress
import mimetypes
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid

from core.fb2_processor import ConversionCancelledError
from core.logger import get_logger, redact_url_credentials
from core.updater import (
    _build_ssl_context,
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
_STREAM_CHUNK_BYTES = 65536
_MAX_PROPFIND_BYTES = 4 * 1024 * 1024
_RETRIABLE_HTTP_ERRORS = (
    http.client.RemoteDisconnected,
    http.client.BadStatusLine,
    http.client.CannotSendRequest,
    ConnectionResetError,
    BrokenPipeError,
)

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
    boundary = f"----FBCGuiUpload{uuid.uuid4().hex}"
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


class _KeepAliveHttpSession:
    """Потоковая HTTP/HTTPS Keep-Alive сессия на базе _PinnedIPHTTP(S)Connection (чанки 64 КБ)."""

    def __init__(self, base_url: str, *, ctx=None, timeout: int = 30) -> None:
        parsed = urllib.parse.urlsplit(base_url)
        self._scheme = parsed.scheme.lower()
        self._host = (parsed.hostname or "").strip()
        self._port = parsed.port or (443 if self._scheme == "https" else 80)
        self._ctx = ctx if ctx is not None else (_build_ssl_context() if self._scheme == "https" else None)
        self._timeout = max(1.0, float(timeout))
        self._conn: http.client.HTTPConnection | None = None

    def _acquire(self) -> tuple[http.client.HTTPConnection, bool]:
        if self._conn is not None and self._conn.sock is not None:
            return self._conn, True
        self.close()
        if self._scheme == "https":
            conn_cls = _nd_attr("_PinnedIPHTTPSConnection", _PinnedIPHTTPSConnection)
            conn = conn_cls(
                self._host,
                port=self._port,
                timeout=self._timeout,
                context=self._ctx,
                allow_private=True,
            )
        else:
            conn_cls = _nd_attr("_PinnedIPHTTPConnection", _PinnedIPHTTPConnection)
            conn = conn_cls(
                self._host,
                port=self._port,
                timeout=self._timeout,
                allow_private=True,
            )
        self._conn = conn
        return conn, False

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None

    def __enter__(self) -> _KeepAliveHttpSession:
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    @staticmethod
    def _url_to_target(url: str) -> str:
        p = urllib.parse.urlsplit(url)
        target = p.path or "/"
        if p.query:
            target = f"{target}?{p.query}"
        return target

    def request_bytes(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str],
        body: bytes | None = None,
        max_response_bytes: int = 256 * 1024,
    ) -> tuple[int, str, dict[str, str], bytes]:
        target = self._url_to_target(url)
        send_headers = dict(headers)
        send_headers.setdefault("Connection", "keep-alive")
        for attempt in range(2):
            conn, reused = self._acquire()
            try:
                conn.request(method, target, body=body, headers=send_headers)
                resp = conn.getresponse()
                status = int(resp.status or 200)
                reason = str(resp.reason or "")
                resp_headers = {k.lower(): v for k, v in resp.getheaders()}
                should_close = resp.will_close or "close" in resp_headers.get("connection", "").lower()
                raw = b"" if method.upper() == "HEAD" else resp.read(max_response_bytes + 1)
                if method.upper() == "HEAD":
                    resp.read()
                if should_close or len(raw) > max_response_bytes:
                    self.close()
                return status, reason, resp_headers, raw
            except _RETRIABLE_HTTP_ERRORS:
                self.close()
                if reused and attempt == 0:
                    continue
                raise
            except Exception:
                self.close()
                raise
        raise RuntimeError("Keep-Alive HTTP request failed after reconnect")

    def stream_file(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str],
        filepath: str,
        file_size: int,
        prefix: bytes = b"",
        suffix: bytes = b"",
        cancel_event=None,
    ) -> tuple[int, str, dict[str, str]]:
        target = self._url_to_target(url)
        total_len = len(prefix) + int(file_size) + len(suffix)
        send_headers = dict(headers)
        send_headers["Content-Length"] = str(total_len)
        send_headers.setdefault("Connection", "keep-alive")

        for attempt in range(2):
            if cancel_event is not None and cancel_event.is_set():
                raise ConversionCancelledError("Сетевая отправка отменена.")
            conn, reused = self._acquire()
            try:
                conn.putrequest(method, target)
                for hk, hv in send_headers.items():
                    conn.putheader(hk, hv)
                conn.endheaders()
                if prefix:
                    conn.send(prefix)
                remaining = int(file_size)
                with open(filepath, "rb") as fh:
                    while remaining > 0:
                        if cancel_event is not None and cancel_event.is_set():
                            self.close()
                            raise ConversionCancelledError("Сетевая отправка отменена.")
                        chunk = fh.read(min(_STREAM_CHUNK_BYTES, remaining))
                        if not chunk:
                            break
                        conn.send(chunk)
                        remaining -= len(chunk)
                if suffix:
                    conn.send(suffix)
                resp = conn.getresponse()
                status = int(resp.status or 200)
                reason = str(resp.reason or "")
                resp_headers = {k.lower(): v for k, v in resp.getheaders()}
                should_close = resp.will_close or "close" in resp_headers.get("connection", "").lower()
                try:
                    resp.read(65536)
                except Exception:
                    should_close = True
                if should_close:
                    self.close()
                return status, reason, resp_headers
            except ConversionCancelledError:
                self.close()
                raise
            except _RETRIABLE_HTTP_ERRORS:
                self.close()
                if reused and attempt == 0:
                    continue
                raise
            except Exception:
                self.close()
                raise
        raise RuntimeError("Streaming upload failed after reconnect")


