"""Безопасный HTTP-клиент для локальных и облачных AI-провайдеров (без сторонних зависимостей)."""

from __future__ import annotations

import http.client
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from typing import Any

from core.logger import get_logger
from core.updater import (
    _ORIG_URLOPEN,
    _SENSITIVE_REDIRECT_HEADERS,
    _build_ssl_context,
    _PinnedIPHTTPConnection,
    _PinnedIPHTTPSConnection,
    is_allowed_network_target,
    is_safe_http_url,
    safe_urlopen,
)
from core.version import __version__

logger = get_logger("ai_http")

DEFAULT_AI_MAX_RESPONSE_BYTES = 16 * 1024 * 1024  # 16 МБ
_CHUNK_BYTES = 65536
_ORIG_SAFE_URLOPEN = safe_urlopen
_REDIRECT_STATUS_CODES = frozenset({301, 302, 303, 307, 308})
_RETRIABLE_POOL_ERRORS = (
    http.client.RemoteDisconnected,
    http.client.BadStatusLine,
    http.client.CannotSendRequest,
    ConnectionResetError,
    BrokenPipeError,
)


class _AiKeepAlivePool:
    """Потокобезопасный HTTP/HTTPS Keep-Alive пул с DNS-pinning и SSRF-валидацией."""

    def __init__(self, *, max_idle_per_origin: int = 4, idle_ttl_sec: float = 60.0) -> None:
        self._lock = threading.Lock()
        self._max_idle = max(1, int(max_idle_per_origin))
        self._idle_ttl = max(5.0, float(idle_ttl_sec))
        self._idle: dict[tuple[str, str, int, bool], list[tuple[http.client.HTTPConnection, float]]] = {}
        self._ssl_ctx = None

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
                try:
                    conn.sock.settimeout(timeout)
                except OSError:
                    self._safe_close(conn)
                    continue
                return conn, True
        if scheme == "https":
            conn = _PinnedIPHTTPSConnection(
                host,
                port=port,
                timeout=timeout,
                context=self._get_ssl_context(),
                allow_private=bool(allow_private),
            )
        else:
            conn = _PinnedIPHTTPConnection(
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
        except Exception:
            pass


_AI_HTTP_POOL = _AiKeepAlivePool()


def close_ai_http_pool() -> None:
    """Закрывает все простаивающие Keep-Alive соединения AI HTTP-пула."""
    _AI_HTTP_POOL.close_all()


def allow_local_endpoints(app_settings: Mapping[str, Any] | None) -> bool:
    """Единый парсер настройки ai_allow_local_endpoints (по умолчанию True)."""
    if not isinstance(app_settings, Mapping):
        return True
    raw = app_settings.get("ai_allow_local_endpoints", True)
    if raw is None:
        return True
    if isinstance(raw, bool):
        return raw
    return str(raw).strip().lower() not in ("false", "0", "no", "off")


class AiCancelledError(Exception):
    """Операция AI отменена пользователем."""


class AiHttpError(RuntimeError):
    """Ошибка HTTP-взаимодействия с AI-провайдером."""

    def __init__(self, message: str, *, status_code: int = 0, body: str = "") -> None:
        super().__init__(message)
        self.status_code = int(status_code or 0)
        self.body = str(body or "")


def _check_cancel(cancel_event) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise AiCancelledError("AI request cancelled")


def _ai_http_bytes_pooled(
    url: str,
    *,
    method: str,
    data: bytes | None,
    req_headers: dict[str, str],
    timeout: float,
    require_https: bool,
    max_redirects: int,
    allow_local: bool,
    max_bytes: int,
    cancel_event=None,
) -> tuple[int, dict[str, str], bytes]:
    """Выполняет HTTP-запрос через Keep-Alive пул с полной SSRF/DNS-pinning и redirect защитой."""
    cur_url = url
    cur_method = method
    cur_data = data
    cur_headers = dict(req_headers)
    cur_allow_private = bool(allow_local)
    limit = max(1024, int(max_bytes))

    for redirect_idx in range(max_redirects + 1):
        _check_cancel(cancel_event)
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
            _check_cancel(cancel_event)
            conn, reused = _AI_HTTP_POOL.acquire(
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
            except _RETRIABLE_POOL_ERRORS:
                _AI_HTTP_POOL._safe_close(conn)
                conn = None
                if reused and attempt == 0:
                    continue
                raise
            except Exception:
                _AI_HTTP_POOL._safe_close(conn)
                conn = None
                raise

        assert resp is not None and conn is not None
        status = int(resp.status or 200)
        resp_headers = {k.lower(): v for k, v in resp.getheaders()}
        should_close = resp.will_close or "close" in resp_headers.get("connection", "").lower()

        if status in _REDIRECT_STATUS_CODES and "location" in resp_headers:
            try:
                # Дочитываем короткое тело редиректа, чтобы можно было вернуть сокет в пул
                if not should_close:
                    resp.read(4096)
            except Exception:
                should_close = True
            if should_close:
                _AI_HTTP_POOL._safe_close(conn)
            else:
                _AI_HTTP_POOL.release(scheme, host, port, allow_private=cur_allow_private, conn=conn)

            if redirect_idx >= max_redirects:
                raise AiHttpError(
                    f"HTTP {status}: Too many redirects (>{max_redirects})",
                    status_code=status,
                )
            resolved = urllib.parse.urljoin(cur_url, str(resp_headers["location"] or "").strip())
            if not is_safe_http_url(resolved, allow_relative=False, require_https=require_https):
                raise AiHttpError(f"Blocked unsafe redirect URL: {resolved}")
            old_p = urllib.parse.urlsplit(cur_url)
            new_p = urllib.parse.urlsplit(resolved)
            same_origin = (old_p.scheme.lower(), old_p.netloc.lower()) == (
                new_p.scheme.lower(),
                new_p.netloc.lower(),
            )
            next_allow_private = bool(cur_allow_private and same_origin)
            if not is_allowed_network_target(resolved, allow_private=next_allow_private):
                raise AiHttpError(f"Blocked redirect to disallowed network address: {resolved}")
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
                _AI_HTTP_POOL._safe_close(conn)
            detail = f"HTTP {status}: {err_body[:240]}" if err_body else f"HTTP {status}: {resp.reason}"
            raise AiHttpError(detail, status_code=status, body=err_body)

        chunks: list[bytes] = []
        total = 0
        completed = False
        try:
            while True:
                _check_cancel(cancel_event)
                chunk = resp.read(_CHUNK_BYTES)
                if not chunk:
                    completed = True
                    break
                total += len(chunk)
                if total > limit:
                    raise AiHttpError(f"AI response exceeds size limit ({limit} bytes)", status_code=status)
                chunks.append(chunk)
        finally:
            if completed and not should_close:
                _AI_HTTP_POOL.release(scheme, host, port, allow_private=cur_allow_private, conn=conn)
            else:
                _AI_HTTP_POOL._safe_close(conn)
        return status, resp_headers, b"".join(chunks)

    raise AiHttpError(f"Too many redirects (>{max_redirects})")


def ai_http_bytes(
    url: str,
    *,
    method: str = "GET",
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 30.0,
    allow_local: bool = False,
    max_bytes: int = DEFAULT_AI_MAX_RESPONSE_BYTES,
    cancel_event=None,
) -> tuple[int, dict[str, str], bytes]:
    """Выполняет безопасный HTTP-запрос к AI-эндпоинту с SSRF-защитой, Keep-Alive, лимитом размера и отменой."""
    _check_cancel(cancel_event)

    clean_url = str(url or "").strip()
    require_https = not bool(allow_local)
    if not is_safe_http_url(clean_url, allow_relative=False, require_https=require_https):
        scheme_hint = "HTTPS" if require_https else "HTTP/HTTPS"
        raise AiHttpError(f"Unsupported or unsafe AI URL (requires {scheme_hint}): {clean_url}")

    # is_allowed_network_target всегда блокирует link-local (169.254.0.0/16, fe80::/10), multicast и unspecified
    if not is_allowed_network_target(clean_url, allow_private=bool(allow_local)):
        raise AiHttpError(f"Blocked disallowed AI network address: {clean_url}")

    req_headers = {"User-Agent": f"Versto/{__version__}"}
    if headers:
        for k, v in headers.items():
            if k and v is not None:
                req_headers[str(k)] = str(v)

    eff_method = str(method or "GET").upper()
    eff_timeout = max(1.0, float(timeout))
    max_redirects = 0 if allow_local else 3

    # Если тесты замокали safe_urlopen или urllib.request.urlopen — сохраняем совместимость через safe_urlopen
    if safe_urlopen is _ORIG_SAFE_URLOPEN and urllib.request.urlopen is _ORIG_URLOPEN:
        try:
            return _ai_http_bytes_pooled(
                clean_url,
                method=eff_method,
                data=data,
                req_headers=req_headers,
                timeout=eff_timeout,
                require_https=require_https,
                max_redirects=max_redirects,
                allow_local=bool(allow_local),
                max_bytes=max_bytes,
                cancel_event=cancel_event,
            )
        except AiCancelledError:
            raise
        except AiHttpError:
            raise
        except ValueError as e:
            raise AiHttpError(str(e)) from e
        except Exception as e:
            raise AiHttpError(f"Connection error: {e}") from e

    req = urllib.request.Request(
        clean_url,
        data=data,
        headers=req_headers,
        method=eff_method,
    )
    ctx = _build_ssl_context() if clean_url.lower().startswith("https://") else None

    try:
        with safe_urlopen(
            req,
            timeout=eff_timeout,
            context=ctx,
            require_https=require_https,
            max_redirects=max_redirects,
            allow_private_ips=bool(allow_local),
        ) as resp:
            status = int(getattr(resp, "status", 200) or 200)
            resp_headers = {k.lower(): v for k, v in resp.headers.items()} if getattr(resp, "headers", None) else {}
            chunks: list[bytes] = []
            total = 0
            limit = max(1024, int(max_bytes))
            while True:
                _check_cancel(cancel_event)
                chunk = resp.read(_CHUNK_BYTES)
                if not chunk:
                    break
                total += len(chunk)
                if total > limit:
                    raise AiHttpError(f"AI response exceeds size limit ({limit} bytes)", status_code=status)
                chunks.append(chunk)
            return status, resp_headers, b"".join(chunks)
    except AiCancelledError:
        raise
    except AiHttpError:
        raise
    except urllib.error.HTTPError as e:
        err_body = ""
        try:
            err_body = e.read(4096).decode("utf-8", errors="replace").strip()
        except OSError as read_err:
            logger.debug("Failed to read HTTP error body: %s", read_err)
        detail = f"HTTP {e.code}: {err_body[:240]}" if err_body else f"HTTP {e.code}: {e.reason}"
        raise AiHttpError(detail, status_code=e.code, body=err_body) from e
    except ValueError as e:
        raise AiHttpError(str(e)) from e
    except Exception as e:
        raise AiHttpError(f"Connection error: {e}") from e


def ai_http_json(
    url: str,
    *,
    method: str = "GET",
    payload: dict | list | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 30.0,
    allow_local: bool = False,
    max_bytes: int = DEFAULT_AI_MAX_RESPONSE_BYTES,
    cancel_event=None,
) -> dict | list:
    """Отправляет/получает JSON по HTTP через safe_ai_urlopen."""
    req_headers = {"Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json; charset=utf-8")
        if method.upper() == "GET":
            method = "POST"

    status, _resp_headers, raw = ai_http_bytes(
        url,
        method=method,
        data=data,
        headers=req_headers,
        timeout=timeout,
        allow_local=allow_local,
        max_bytes=max_bytes,
        cancel_event=cancel_event,
    )
    if not raw:
        return {}
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except Exception as e:
        raise AiHttpError(f"Invalid JSON response (HTTP {status}): {e}", status_code=status) from e
    if not isinstance(parsed, (dict, list)):
        raise AiHttpError(f"Unexpected JSON root type: {type(parsed).__name__}", status_code=status)
    return parsed


def ai_http_ndjson_stream(
    url: str,
    *,
    method: str = "POST",
    payload: dict | list | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 120.0,
    allow_local: bool = False,
    on_event=None,
    cancel_event=None,
    max_bytes: int = DEFAULT_AI_MAX_RESPONSE_BYTES,
    max_events: int = 10000,
) -> list[dict]:
    """Выполняет потоковый HTTP-запрос NDJSON (например, Ollama /api/pull) с SSRF-защитой, лимитами и отменой."""
    _check_cancel(cancel_event)

    clean_url = str(url or "").strip()
    require_https = not bool(allow_local)
    if not is_safe_http_url(clean_url, allow_relative=False, require_https=require_https):
        scheme_hint = "HTTPS" if require_https else "HTTP/HTTPS"
        raise AiHttpError(f"Unsupported or unsafe AI URL (requires {scheme_hint}): {clean_url}")

    if not is_allowed_network_target(clean_url, allow_private=bool(allow_local)):
        raise AiHttpError(f"Blocked disallowed AI network address: {clean_url}")

    req_headers = {
        "User-Agent": f"Versto/{__version__}",
        "Accept": "application/x-ndjson, application/json",
    }
    if headers:
        for k, v in headers.items():
            if k and v is not None:
                req_headers[str(k)] = str(v)

    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json; charset=utf-8")

    req = urllib.request.Request(
        clean_url,
        data=data,
        headers=req_headers,
        method=str(method or "POST").upper(),
    )
    ctx = _build_ssl_context() if clean_url.lower().startswith("https://") else None
    max_redirects = 0 if allow_local else 3

    byte_limit = max(1024, int(max_bytes))
    event_limit = max(1, int(max_events))
    total_bytes = 0
    events: list[dict] = []
    try:
        with safe_urlopen(
            req,
            timeout=max(5.0, float(timeout)),
            context=ctx,
            require_https=require_https,
            max_redirects=max_redirects,
            allow_private_ips=bool(allow_local),
        ) as resp:
            status = int(getattr(resp, "status", 200) or 200)
            while True:
                _check_cancel(cancel_event)
                raw_line = resp.readline(65536)
                if not raw_line:
                    break
                total_bytes += len(raw_line)
                if total_bytes > byte_limit:
                    raise AiHttpError(f"NDJSON stream exceeds size limit ({byte_limit} bytes)", status_code=status)
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    evt = json.loads(line)
                except Exception as e:
                    raise AiHttpError(f"Invalid NDJSON line (HTTP {status}): {e}", status_code=status) from e
                if isinstance(evt, dict):
                    if evt.get("error"):
                        raise AiHttpError(str(evt.get("error")), status_code=status)
                    if len(events) >= event_limit:
                        raise AiHttpError(
                            f"NDJSON stream exceeds event limit ({event_limit} events)",
                            status_code=status,
                        )
                    events.append(evt)
                    if on_event is not None:
                        on_event(evt)
            return events
    except AiCancelledError:
        raise
    except AiHttpError:
        raise
    except urllib.error.HTTPError as e:
        err_body = ""
        try:
            err_body = e.read(4096).decode("utf-8", errors="replace").strip()
        except OSError as read_err:
            logger.debug("Failed to read NDJSON HTTP error body: %s", read_err)
        detail = f"HTTP {e.code}: {err_body[:240]}" if err_body else f"HTTP {e.code}: {e.reason}"
        raise AiHttpError(detail, status_code=e.code, body=err_body) from e
    except ValueError as e:
        raise AiHttpError(str(e)) from e
    except Exception as e:
        raise AiHttpError(f"Connection error: {e}") from e
