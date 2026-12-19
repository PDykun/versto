"""Безопасный HTTP-клиент для локальных и облачных AI-провайдеров (без сторонних зависимостей)."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Mapping
from typing import Any

from core.http_transport import (
    DEFAULT_STREAM_CHUNK_BYTES,
    REDIRECT_STATUS_CODES,
    RETRIABLE_HTTP_ERRORS,
    HttpTransportError,
    PinnedKeepAlivePool,
    pooled_http_request,
)
from core.logger import get_logger
from core.updater import (
    _ORIG_URLOPEN,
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
_CHUNK_BYTES = DEFAULT_STREAM_CHUNK_BYTES
_ORIG_SAFE_URLOPEN = safe_urlopen
_REDIRECT_STATUS_CODES = REDIRECT_STATUS_CODES
_RETRIABLE_POOL_ERRORS = RETRIABLE_HTTP_ERRORS


class _AiKeepAlivePool(PinnedKeepAlivePool):
    """Потокобезопасный HTTP/HTTPS Keep-Alive пул AI-клиента поверх ``PinnedKeepAlivePool``."""

    def __init__(self, *, max_idle_per_origin: int = 4, idle_ttl_sec: float = 60.0) -> None:
        super().__init__(
            max_idle_per_origin=max_idle_per_origin,
            idle_ttl_sec=idle_ttl_sec,
            http_conn_cls_getter=lambda: _PinnedIPHTTPConnection,
            https_conn_cls_getter=lambda: _PinnedIPHTTPSConnection,
        )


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
    """Выполняет HTTP-запрос через общий ``PinnedKeepAlivePool`` с политикой SSRF/редиректов AI."""
    try:
        return pooled_http_request(
            _AI_HTTP_POOL,
            url,
            method=method,
            data=data,
            headers=req_headers,
            timeout=timeout,
            require_https=require_https,
            max_redirects=max_redirects,
            allow_private=bool(allow_local),
            max_bytes=max_bytes,
            chunk_bytes=_CHUNK_BYTES,
            cancel_event=cancel_event,
            cancel_exc=AiCancelledError,
            cancel_message="AI request cancelled",
        )
    except HttpTransportError as exc:
        msg = str(exc)
        if msg.startswith("Response exceeds size limit"):
            msg = f"AI {msg[0].lower()}{msg[1:]}"
        raise AiHttpError(msg, status_code=exc.status_code, body=exc.body) from exc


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
