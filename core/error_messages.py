"""Централизованное форматирование пользовательских сообщений об ошибках (без PyQt6)."""

from __future__ import annotations

import errno
import re
import smtplib
import socket
import sqlite3
import ssl
import urllib.error

from core.i18n import tr
from core.logger import redact_url_credentials

_MAX_DETAIL_LEN = 400

_ERRNO_EADDRINUSE = getattr(errno, "EADDRINUSE", 48)
_ERRNO_EACCES = getattr(errno, "EACCES", 13)
_ERRNO_EPERM = getattr(errno, "EPERM", 1)
_ERRNO_ENOENT = getattr(errno, "ENOENT", 2)
_ERRNO_ETIMEDOUT = getattr(errno, "ETIMEDOUT", 60)
_ERRNO_ENOSPC = getattr(errno, "ENOSPC", 28)
_ERRNO_CONN = frozenset(
    code
    for name in ("ECONNREFUSED", "ECONNRESET", "EHOSTUNREACH", "ENETUNREACH", "ECONNABORTED")
    if (code := getattr(errno, name, None)) is not None
)

_TEXT_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)address already in use|\berrno\s*(?:48|98)\b|winerror\s*10048"), "errors.port_in_use"),
    (
        re.compile(r"(?i)smtpauthenticationerror|\(\s*535\b|\b535[\s-]5\.7\.|authentication failed|invalid credentials"),
        "errors.smtp_auth",
    ),
    (
        re.compile(r"(?i)certificate_verify_failed|sslcertverificationerror|self[- ]signed certificate|ssl:\s*wrong_version"),
        "errors.ssl_verify",
    ),
    (
        re.compile(r"(?i)sqlite3\.|database is locked|database disk image is malformed|no such table|disk i/o error"),
        "errors.database_error",
    ),
    (re.compile(r"(?i)permission denied|access is denied|\berrno\s*(?:1|13)\b|winerror\s*5\b"), "errors.permission_denied"),
    (re.compile(r"(?i)no such file or directory|cannot find the path|\berrno\s*2\b|winerror\s*[23]\b"), "errors.file_not_found"),
    (re.compile(r"(?i)no space left on device|\berrno\s*28\b|winerror\s*112\b"), "errors.disk_full"),
    (re.compile(r"(?i)timed out|timeout(?:error)?|\berrno\s*(?:60|110)\b|winerror\s*10060"), "errors.timeout"),
    (
        re.compile(r"(?i)connection refused|connection reset|network is unreachable|\berrno\s*(?:61|111)\b|winerror\s*10061"),
        "errors.connection_failed",
    ),
)


def _iter_exception_chain(exc: BaseException):
    """Обходит цепочку исключений (__cause__, __context__, URLError.reason) без зацикливания."""
    seen: set[int] = set()
    queue: list[BaseException] = [exc]
    while queue:
        cur = queue.pop(0)
        obj_id = id(cur)
        if obj_id in seen:
            continue
        seen.add(obj_id)
        yield cur
        if isinstance(cur, urllib.error.URLError) and isinstance(cur.reason, BaseException):
            queue.append(cur.reason)
        if cur.__cause__ is not None:
            queue.append(cur.__cause__)
        if cur.__context__ is not None:
            queue.append(cur.__context__)


def _classify_exception(exc: BaseException) -> str | None:
    """Определяет ключ локализации errors.* по типу исключения или errno."""
    for item in _iter_exception_chain(exc):
        if isinstance(item, smtplib.SMTPAuthenticationError):
            return "errors.smtp_auth"
        if isinstance(item, (ssl.SSLCertVerificationError, ssl.SSLError)):
            return "errors.ssl_verify"
        if isinstance(item, (sqlite3.OperationalError, sqlite3.DatabaseError)):
            return "errors.database_error"
        if isinstance(item, PermissionError):
            return "errors.permission_denied"
        if isinstance(item, FileNotFoundError):
            return "errors.file_not_found"
        if isinstance(item, (TimeoutError, socket.timeout)):
            return "errors.timeout"
        if isinstance(item, ConnectionError):
            return "errors.connection_failed"
        if isinstance(item, OSError):
            err_no = getattr(item, "errno", None)
            if err_no == _ERRNO_EADDRINUSE:
                return "errors.port_in_use"
            if err_no in (_ERRNO_EACCES, _ERRNO_EPERM):
                return "errors.permission_denied"
            if err_no == _ERRNO_ENOENT:
                return "errors.file_not_found"
            if err_no == _ERRNO_ENOSPC:
                return "errors.disk_full"
            if err_no == _ERRNO_ETIMEDOUT:
                return "errors.timeout"
            if err_no in _ERRNO_CONN:
                return "errors.connection_failed"
    return None


def _classify_text(text: str) -> str | None:
    """Резервная классификация для строковых сообщений ошибок от воркеров."""
    if not text:
        return None
    for pattern, key in _TEXT_RULES:
        if pattern.search(text):
            return key
    return None


def _sanitize_detail(raw: str) -> str:
    clean = redact_url_credentials(str(raw or "")).strip()
    if len(clean) > _MAX_DETAIL_LEN:
        clean = clean[: _MAX_DETAIL_LEN - 1].rstrip() + "…"
    return clean


def format_user_error(exc: BaseException | str, *, context: str = "") -> str:
    """Преобразует исключение или строку ошибки в понятное локализованное сообщение.

    Технические детали всегда пропускаются через redact_url_credentials().
    """
    if isinstance(exc, BaseException):
        raw_detail = str(exc) or type(exc).__name__
        key = _classify_exception(exc) or _classify_text(raw_detail)
    else:
        raw_detail = str(exc or "")
        key = _classify_text(raw_detail)

    detail = _sanitize_detail(raw_detail)
    prefix = f"{str(context).strip()}: " if str(context or "").strip() else ""

    if key:
        hint = tr(key)
        if detail:
            return f"{prefix}{hint}\n\n{tr('errors.details_label')}: {detail}"
        return f"{prefix}{hint}"

    if detail:
        return f"{prefix}{detail}"
    return f"{prefix}{tr('errors.generic')}"
