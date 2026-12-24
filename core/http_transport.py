"""Единый pinned-IP HTTP/HTTPS Keep-Alive транспорт с явными политиками таймаутов, редиректов и SSRF."""

from __future__ import annotations

import http.client
import threading
import time
import urllib.parse
from collections.abc import Callable

from core.logger import get_logger
from core.updater import (
    _SENSITIVE_REDIRECT_HEADERS,
    _build_ssl_context,
    _PinnedIPHTTPConnection,
    _PinnedIPHTTPSConnection,
    is_allowed_network_target,
    is_safe_http_url,
)

logger = get_logger("http_transport")

DEFAULT_STREAM_CHUNK_BYTES = 65536
REDIRECT_STATUS_CODES = frozenset({301, 302, 303, 307, 308})
RETRIABLE_HTTP_ERRORS = (
    http.client.RemoteDisconnected,
    http.client.BadStatusLine,
    http.client.CannotSendRequest,
    ConnectionResetError,
    BrokenPipeError,
)


class HttpTransportError(RuntimeError):
    """Ошибка HTTP-транспорта (статус >= 400, нарушение политики редиректов/SSRF или лимита размера)."""

    def __init__(self, message: str, *, status_code: int = 0, body: str = "") -> None:
        super().__init__(message)
        self.status_code = int(status_code or 0)
        self.body = str(body or "")


class PinnedKeepAlivePool:
    """Потокобезопасный HTTP/HTTPS Keep-Alive пул с DNS-pinning и SSRF-валидацией."""

    def __init__(
        self,
        *,
        max_idle_per_origin: int = 4,
        idle_ttl_sec: float = 60.0,
        http_conn_cls_getter: Callable[[], type[http.client.HTTPConnection]] | None = None,
        https_conn_cls_getter: Callable[[], type[http.client.HTTPSConnection]] | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self._max_idle = max(1, int(max_idle_per_origin))
        self._idle_ttl = max(5.0, float(idle_ttl_sec))
        self._idle: dict[tuple[str, str, int, bool], list[tuple[http.client.HTTPConnection, float]]] = {}
        self._ssl_ctx = None
        self._http_conn_cls_getter = http_conn_cls_getter
        self._https_conn_cls_getter = https_conn_cls_getter

    def _get_ssl_context(self):
        if self._ssl_ctx is None:
            self._ssl_ctx = _build_ssl_context()
        return self._ssl_ctx

    def acquire(
        self,
        scheme: str,
        host: str,
        port: int,
        *,
        timeout: float,
        allow_private: bool,
        ctx=None,
    ) -> tuple[http.client.HTTPConnection, bool]:
        """Возвращает ``(conn, reused)`` для заданного origin."""
        key = (scheme, host, port, bool(allow_private))
        now = time.monotonic()
        with self._lock:
            bucket = self._idle.get(key)
            while bucket:
                conn, ts = bucket.pop()
                if now - ts > self._idle_ttl or conn.sock is None:
                    self._safe_close(conn)
                    continue
                conn.timeout = timeout
                settimeout = getattr(conn.sock, "settimeout", None)
                if callable(settimeout):
                    try:
                        settimeout(timeout)
                    except OSError:
                        self._safe_close(conn)
                        continue
                return conn, True
        if scheme == "https":
            conn_cls = self._https_conn_cls_getter() if self._https_conn_cls_getter else _PinnedIPHTTPSConnection
            conn = conn_cls(
                host,
                port=port,
                timeout=timeout,
                context=ctx if ctx is not None else self._get_ssl_context(),
                allow_private=bool(allow_private),
            )
        else:
            conn_cls = self._http_conn_cls_getter() if self._http_conn_cls_getter else _PinnedIPHTTPConnection
            conn = conn_cls(
                host,
                port=port,
                timeout=timeout,
                allow_private=bool(allow_private),
            )
        return conn, False

    def release(
        self,
        scheme: str,
        host: str,
        port: int,
        *,
        allow_private: bool,
        conn: http.client.HTTPConnection,
    ) -> None:
        """Возвращает живое соединение в пул или закрывает его при переполнении."""
        if conn.sock is None:
            self._safe_close(conn)
            return
        key = (scheme, host, port, bool(allow_private))
        now = time.monotonic()
        with self._lock:
            bucket = self._idle.setdefault(key, [])
            if len(bucket) >= self._max_idle:
                self._safe_close(conn)
                return
            bucket.append((conn, now))

    def close_all(self) -> None:
        with self._lock:
            buckets = list(self._idle.values())
            self._idle.clear()
        for bucket in buckets:
            for conn, _ts in bucket:
                self._safe_close(conn)

    @staticmethod
    def _safe_close(conn: http.client.HTTPConnection) -> None:
        try:
            conn.close()
        except (OSError, http.client.HTTPException):
            pass


def pooled_http_request(
    pool: PinnedKeepAlivePool,
    url: str,
    *,
    method: str = "GET",
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 30.0,
    require_https: bool = True,
    max_redirects: int = 3,
    allow_private: bool = False,
    max_bytes: int = 16 * 1024 * 1024,
    chunk_bytes: int = DEFAULT_STREAM_CHUNK_BYTES,
    cancel_event: threading.Event | None = None,
    cancel_exc: type[BaseException] = RuntimeError,
    cancel_message: str = "HTTP request cancelled",
) -> tuple[int, dict[str, str], bytes]:
    """Выполняет HTTP-запрос через ``PinnedKeepAlivePool`` с явной политикой SSRF/редиректов и отменой."""
    cur_url = url
    cur_method = str(method or "GET").upper()
    cur_data = data
    cur_headers = dict(headers or {})
    cur_allow_private = bool(allow_private)
    limit = max(1024, int(max_bytes))

    def _check_cancel() -> None:
        if cancel_event is not None and cancel_event.is_set():
            raise cancel_exc(cancel_message)

    for redirect_idx in range(max(0, int(max_redirects)) + 1):
        _check_cancel()
        parsed = urllib.parse.urlsplit(cur_url)
        scheme = parsed.scheme.lower()
        host = (parsed.hostname or "").strip()
        port = parsed.port or (443 if scheme == "https" else 80)
        target_path = parsed.path or "/"
        if parsed.query:
            target_path = f"{target_path}?{parsed.query}"

        send_headers = dict(cur_headers)
        if not any(k.lower() == "connection" for k in send_headers):
            send_headers["Connection"] = "keep-alive"

        resp = None
        conn = None
        for attempt in range(2):
            _check_cancel()
            conn, reused = pool.acquire(
                scheme,
                host,
                port,
                timeout=timeout,
                allow_private=cur_allow_private,
            )
            try:
                conn.request(cur_method, target_path, body=cur_data, headers=send_headers)
                resp = conn.getresponse()
                break
            except RETRIABLE_HTTP_ERRORS:
                pool._safe_close(conn)
                conn = None
                if reused and attempt == 0:
                    continue
                raise
            except Exception:
                pool._safe_close(conn)
                conn = None
                raise

        assert resp is not None and conn is not None
        status = int(resp.status or 200)
        resp_headers = {k.lower(): v for k, v in resp.getheaders()}
        should_close = resp.will_close or "close" in resp_headers.get("connection", "").lower()

        if status in REDIRECT_STATUS_CODES and "location" in resp_headers:
            try:
                if not should_close:
                    resp.read(4096)
            except Exception:
                should_close = True
            if should_close:
                pool._safe_close(conn)
            else:
                pool.release(scheme, host, port, allow_private=cur_allow_private, conn=conn)

            if redirect_idx >= max_redirects:
                raise HttpTransportError(
                    f"HTTP {status}: Too many redirects (>{max_redirects})",
                    status_code=status,
                )
            resolved = urllib.parse.urljoin(cur_url, str(resp_headers["location"] or "").strip())
            if not is_safe_http_url(resolved, allow_relative=False, require_https=require_https):
                raise HttpTransportError(f"Blocked unsafe redirect URL: {resolved}")
            old_p = urllib.parse.urlsplit(cur_url)
            new_p = urllib.parse.urlsplit(resolved)
            same_origin = (old_p.scheme.lower(), old_p.netloc.lower()) == (
                new_p.scheme.lower(),
                new_p.netloc.lower(),
            )
            next_allow_private = bool(cur_allow_private and same_origin)
            if not is_allowed_network_target(resolved, allow_private=next_allow_private):
                raise HttpTransportError(f"Blocked redirect to disallowed network address: {resolved}")
            if not same_origin:
                for k in list(cur_headers.keys()):
                    if k.lower() in _SENSITIVE_REDIRECT_HEADERS:
                        del cur_headers[k]
            if status in (301, 302, 303) and cur_method not in ("GET", "HEAD"):
                cur_method = "GET"
                cur_data = None
                for k in list(cur_headers.keys()):
                    if k.lower() in ("content-length", "content-type"):
                        del cur_headers[k]
            cur_url = resolved
            cur_allow_private = next_allow_private
            continue

        if status >= 400:
            err_body = ""
            try:
                err_body = resp.read(4096).decode("utf-8", errors="replace").strip()
            except OSError as read_err:
                logger.debug("Failed to read HTTP error body: %s", read_err)
            finally:
                pool._safe_close(conn)
            detail = f"HTTP {status}: {err_body[:240]}" if err_body else f"HTTP {status}: {resp.reason}"
            raise HttpTransportError(detail, status_code=status, body=err_body)

        chunks: list[bytes] = []
        total = 0
        completed = False
        try:
            while True:
                _check_cancel()
                chunk = resp.read(chunk_bytes)
                if not chunk:
                    completed = True
                    break
                total += len(chunk)
                if total > limit:
                    raise HttpTransportError(f"Response exceeds size limit ({limit} bytes)", status_code=status)
                chunks.append(chunk)
        finally:
            if completed and not should_close:
                pool.release(scheme, host, port, allow_private=cur_allow_private, conn=conn)
            else:
                pool._safe_close(conn)
        return status, resp_headers, b"".join(chunks)

    raise HttpTransportError(f"Too many redirects (>{max_redirects})")


class PinnedHttpSession:
    """Потоковая HTTP/HTTPS Keep-Alive сессия к одному origin на базе ``PinnedKeepAlivePool``."""

    def __init__(
        self,
        base_url: str,
        *,
        ctx=None,
        timeout: float = 30.0,
        allow_private: bool = True,
        chunk_bytes: int = DEFAULT_STREAM_CHUNK_BYTES,
        cancel_exc: type[BaseException] = RuntimeError,
        cancel_message: str = "Сетевая отправка отменена.",
        http_conn_cls_getter: Callable[[], type[http.client.HTTPConnection]] | None = None,
        https_conn_cls_getter: Callable[[], type[http.client.HTTPSConnection]] | None = None,
    ) -> None:
        parsed = urllib.parse.urlsplit(base_url)
        self._scheme = parsed.scheme.lower()
        self._host = (parsed.hostname or "").strip()
        self._port = parsed.port or (443 if self._scheme == "https" else 80)
        self._ctx = ctx if ctx is not None else (_build_ssl_context() if self._scheme == "https" else None)
        self._timeout = max(1.0, float(timeout))
        self._allow_private = bool(allow_private)
        self._chunk_bytes = max(4096, int(chunk_bytes))
        self._cancel_exc = cancel_exc
        self._cancel_message = cancel_message
        self._pool = PinnedKeepAlivePool(
            max_idle_per_origin=1,
            idle_ttl_sec=max(30.0, self._timeout * 2.0),
            http_conn_cls_getter=http_conn_cls_getter,
            https_conn_cls_getter=https_conn_cls_getter,
        )

    def close(self) -> None:
        self._pool.close_all()

    def __enter__(self) -> PinnedHttpSession:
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
            conn, reused = self._pool.acquire(
                self._scheme,
                self._host,
                self._port,
                timeout=self._timeout,
                allow_private=self._allow_private,
                ctx=self._ctx,
            )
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
                    self._pool._safe_close(conn)
                else:
                    self._pool.release(
                        self._scheme,
                        self._host,
                        self._port,
                        allow_private=self._allow_private,
                        conn=conn,
                    )
                return status, reason, resp_headers, raw
            except RETRIABLE_HTTP_ERRORS:
                self._pool._safe_close(conn)
                if reused and attempt == 0:
                    continue
                raise
            except Exception:
                self._pool._safe_close(conn)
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
        cancel_event: threading.Event | None = None,
    ) -> tuple[int, str, dict[str, str]]:
        target = self._url_to_target(url)
        total_len = len(prefix) + int(file_size) + len(suffix)
        send_headers = dict(headers)
        send_headers["Content-Length"] = str(total_len)
        send_headers.setdefault("Connection", "keep-alive")

        for attempt in range(2):
            if cancel_event is not None and cancel_event.is_set():
                raise self._cancel_exc(self._cancel_message)
            conn, reused = self._pool.acquire(
                self._scheme,
                self._host,
                self._port,
                timeout=self._timeout,
                allow_private=self._allow_private,
                ctx=self._ctx,
            )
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
                            self._pool._safe_close(conn)
                            raise self._cancel_exc(self._cancel_message)
                        chunk = fh.read(min(self._chunk_bytes, remaining))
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
                    self._pool._safe_close(conn)
                else:
                    self._pool.release(
                        self._scheme,
                        self._host,
                        self._port,
                        allow_private=self._allow_private,
                        conn=conn,
                    )
                return status, reason, resp_headers
            except self._cancel_exc:
                self._pool._safe_close(conn)
                raise
            except RETRIABLE_HTTP_ERRORS:
                self._pool._safe_close(conn)
                if reused and attempt == 0:
                    continue
                raise
            except Exception:
                self._pool._safe_close(conn)
                raise
        raise RuntimeError("Streaming upload failed after reconnect")


__all__ = [
    "DEFAULT_STREAM_CHUNK_BYTES",
    "REDIRECT_STATUS_CODES",
    "RETRIABLE_HTTP_ERRORS",
    "HttpTransportError",
    "PinnedHttpSession",
    "PinnedKeepAlivePool",
    "pooled_http_request",
]
