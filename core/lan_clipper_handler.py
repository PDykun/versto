"""HTTP-обработчик API веб-клиппера (/clipper/v1/*) для встроенного LAN-сервера Versto."""

from __future__ import annotations

import hmac
import ipaddress
import json
import re
import urllib.parse
from http import HTTPStatus

from core.lan_http_utils import is_allowed_lan_client
from core.logger import get_logger
from core.version import __build__, __version__

logger = get_logger("clipper")

MAX_CLIPPER_BODY_BYTES = 8 * 1024 * 1024  # 8 MB (DOM + inline_images)
_ALLOWED_EXTENSION_ORIGIN_PREFIXES = (
    "chrome-extension://",
    "moz-extension://",
    "safari-web-extension://",
)
_SAFE_JOB_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,64}$")


def is_loopback_client(client_ip: str) -> bool:
    """Возвращает True только для loopback-адресов (127.0.0.1, ::1, ::ffff:127.0.0.1)."""
    clean = str(client_ip or "").strip()
    if not clean:
        return False
    try:
        addr = ipaddress.ip_address(clean)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return bool(addr.is_loopback)


def is_allowed_clipper_origin(origin: str) -> bool:
    """Разрешает только пустой Origin (небраузерный локальный клиент) или браузерные расширения."""
    raw = str(origin or "").strip()
    if not raw:
        return True
    if any(ch in raw for ch in ("\r", "\n", " ", "\t")):
        return False
    low = raw.lower()
    return any(low.startswith(pref) and len(low) > len(pref) for pref in _ALLOWED_EXTENSION_ORIGIN_PREFIXES)


def is_allowed_clipper_host(host_header: str, *, allow_lan: bool = False) -> bool:
    """Защита от DNS Rebinding: разрешает только localhost / 127.0.0.1 / ::1 (или приватный IP при allow_lan)."""
    raw = str(host_header or "").strip()
    if not raw:
        return False
    host = raw
    if host.startswith("["):
        end_bracket = host.find("]")
        if end_bracket <= 1:
            return False
        host = host[1:end_bracket]
    elif ":" in host:
        host = host.rsplit(":", 1)[0]
    host_low = host.strip().lower()
    if host_low in ("localhost", "127.0.0.1", "::1"):
        return True
    if allow_lan:
        try:
            addr = ipaddress.ip_address(host_low)
            if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
                addr = addr.ipv4_mapped
            return bool(addr.is_private or addr.is_loopback)
        except ValueError:
            return False
    return False


class _LanClipperHandlerMixin:
    """Обработчик эндпоинтов /clipper/v1/* для _LanRequestHandler."""

    def _clipper_cors_headers(self, origin: str) -> dict[str, str]:
        hdrs = {"Cache-Control": "no-store", "Vary": "Origin"}
        clean = str(origin or "").strip()
        if clean and is_allowed_clipper_origin(clean):
            hdrs["Access-Control-Allow-Origin"] = clean
            hdrs["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
            hdrs["Access-Control-Allow-Headers"] = "Content-Type, X-Versto-Clipper-Token"
            hdrs["Access-Control-Max-Age"] = "600"
        return hdrs

    def _send_clipper_json(
        self,
        status: int,
        payload: dict,
        *,
        origin: str = "",
        head_only: bool = False,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        hdrs = self._clipper_cors_headers(origin)
        if extra_headers:
            hdrs.update(extra_headers)
        self._send_bytes(
            status,
            raw,
            "application/json; charset=utf-8",
            extra_headers=hdrs,
            head_only=head_only,
        )

    def _read_clipper_json_body(self) -> tuple[dict | None, int | None, str]:
        raw_len = self.headers.get("Content-Length")
        if raw_len is None:
            return None, HTTPStatus.LENGTH_REQUIRED, "Content-Length required"
        try:
            length = int(str(raw_len).strip())
        except ValueError:
            return None, HTTPStatus.BAD_REQUEST, "Invalid Content-Length"
        if length < 0 or length > MAX_CLIPPER_BODY_BYTES:
            return None, HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Payload too large"
        if length == 0:
            return {}, None, ""
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None, HTTPStatus.BAD_REQUEST, "Invalid JSON payload"
        if not isinstance(data, dict):
            return None, HTTPStatus.BAD_REQUEST, "JSON object expected"
        return data, None, ""

    def _handle_clipper_request(
        self,
        segments: list[str],
        query: str,
        *,
        method: str = "GET",
        head_only: bool = False,
    ) -> None:
        owner = self._owner()
        origin = str(self.headers.get("Origin") or "").strip()
        client_ip = self.client_address[0] if self.client_address else ""

        if not getattr(owner, "clipper_enabled", False):
            self._send_clipper_json(
                HTTPStatus.NOT_FOUND,
                {"error": "Clipper disabled"},
                head_only=head_only,
            )
            return

        # 1. Проверка IP-адреса клиента (по умолчанию только loopback 127.0.0.1 / ::1)
        allow_lan = bool(getattr(owner, "clipper_allow_lan", False))
        if allow_lan:
            ip_ok = is_allowed_lan_client(client_ip, lan_only=owner.lan_only)
        else:
            ip_ok = is_loopback_client(client_ip)
        if not ip_ok:
            self._send_clipper_json(
                HTTPStatus.FORBIDDEN,
                {"error": "Forbidden: local client required"},
                head_only=head_only,
            )
            return

        # 2. Защита от DNS Rebinding по заголовку Host
        host_hdr = str(self.headers.get("Host") or "").strip()
        if not is_allowed_clipper_host(host_hdr, allow_lan=allow_lan):
            self._send_clipper_json(
                HTTPStatus.FORBIDDEN,
                {"error": "Forbidden: invalid Host header"},
                head_only=head_only,
            )
            return

        # 3. Строгая проверка Origin (только chrome-extension://, moz-extension://, safari-web-extension://)
        if origin and not is_allowed_clipper_origin(origin):
            self._send_clipper_json(
                HTTPStatus.FORBIDDEN,
                {"error": "Forbidden: origin not allowed"},
                head_only=head_only,
            )
            return

        # 4. CORS preflight OPTIONS (без проверки токена, но после проверок IP/Host/Origin)
        if method == "OPTIONS":
            hdrs = self._clipper_cors_headers(origin)
            self._send_bytes(
                HTTPStatus.NO_CONTENT,
                b"",
                "text/plain; charset=utf-8",
                extra_headers=hdrs,
                head_only=True,
            )
            return

        # 5. Rate-limit и проверка X-Versto-Clipper-Token (независимо от lan_server_auth_mode)
        retry_after = owner._is_auth_rate_limited(client_ip)
        if retry_after > 0:
            self._send_clipper_json(
                HTTPStatus.TOO_MANY_REQUESTS,
                {"error": "Too Many Requests"},
                origin=origin,
                head_only=head_only,
                extra_headers={"Retry-After": str(retry_after)},
            )
            return

        expected_token = str(getattr(owner, "clipper_token", "") or "").strip()
        if not expected_token:
            self._send_clipper_json(
                HTTPStatus.SERVICE_UNAVAILABLE,
                {"error": "Clipper token not configured"},
                origin=origin,
                head_only=head_only,
            )
            return

        provided_token = str(self.headers.get("X-Versto-Clipper-Token") or "").strip()
        if not provided_token or not hmac.compare_digest(provided_token, expected_token):
            blocked_sec = owner._record_auth_failure(client_ip)
            if blocked_sec > 0:
                self._send_clipper_json(
                    HTTPStatus.TOO_MANY_REQUESTS,
                    {"error": "Too Many Requests"},
                    origin=origin,
                    head_only=head_only,
                    extra_headers={"Retry-After": str(blocked_sec)},
                )
                return
            self._send_clipper_json(
                HTTPStatus.UNAUTHORIZED,
                {"error": "Invalid clipper token"},
                origin=origin,
                head_only=head_only,
            )
            return
        owner._clear_auth_failures(client_ip)

        job_mgr = getattr(owner, "clipper_job_manager", None)

        # GET /clipper/v1/health
        if segments == ["health"]:
            if method not in ("GET", "HEAD"):
                self._send_clipper_json(
                    HTTPStatus.METHOD_NOT_ALLOWED,
                    {"error": "Method Not Allowed"},
                    origin=origin,
                    head_only=head_only,
                )
                return
            self._send_clipper_json(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "app": owner.app_name,
                    "version": owner.app_version or __version__,
                    "build": __build__,
                    "bind_mode": getattr(owner, "bind_mode", "lan_full"),
                    "default_action": getattr(owner, "clipper_default_action", "library_and_queue"),
                    "include_images": bool(getattr(owner, "clipper_include_images", True)),
                },
                origin=origin,
                head_only=head_only,
            )
            return

        if job_mgr is None:
            self._send_clipper_json(
                HTTPStatus.SERVICE_UNAVAILABLE,
                {"error": "Clipper worker unavailable"},
                origin=origin,
                head_only=head_only,
            )
            return

        # GET /clipper/v1/check?url=...
        if segments == ["check"]:
            if method not in ("GET", "HEAD"):
                self._send_clipper_json(
                    HTTPStatus.METHOD_NOT_ALLOWED,
                    {"error": "Method Not Allowed"},
                    origin=origin,
                    head_only=head_only,
                )
                return
            qs = urllib.parse.parse_qs(query)
            target_url = str((qs.get("url") or [""])[0]).strip()
            if not target_url:
                self._send_clipper_json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": "Query parameter url is required"},
                    origin=origin,
                    head_only=head_only,
                )
                return
            info = job_mgr.check_url(target_url)
            self._send_clipper_json(HTTPStatus.OK, info, origin=origin, head_only=head_only)
            return

        # POST /clipper/v1/clip
        if segments == ["clip"]:
            if method != "POST":
                self._send_clipper_json(
                    HTTPStatus.METHOD_NOT_ALLOWED,
                    {"error": "Method Not Allowed"},
                    origin=origin,
                    head_only=head_only,
                )
                return
            data, err_status, err_msg = self._read_clipper_json_body()
            if err_status is not None or data is None:
                self._send_clipper_json(
                    err_status or HTTPStatus.BAD_REQUEST,
                    {"error": err_msg},
                    origin=origin,
                )
                return
            job, status_code, err_payload = job_mgr.submit_clip(data)
            if job is None:
                self._send_clipper_json(
                    status_code,
                    err_payload or {"error": "Rejected"},
                    origin=origin,
                )
                return
            self._send_clipper_json(status_code, job.to_public_dict(), origin=origin)
            return

        # POST /clipper/v1/digest
        if segments == ["digest"]:
            if method != "POST":
                self._send_clipper_json(
                    HTTPStatus.METHOD_NOT_ALLOWED,
                    {"error": "Method Not Allowed"},
                    origin=origin,
                    head_only=head_only,
                )
                return
            data, err_status, err_msg = self._read_clipper_json_body()
            if err_status is not None or data is None:
                self._send_clipper_json(
                    err_status or HTTPStatus.BAD_REQUEST,
                    {"error": err_msg},
                    origin=origin,
                )
                return
            job, status_code, err_payload = job_mgr.submit_digest(data)
            if job is None:
                self._send_clipper_json(
                    status_code,
                    err_payload or {"error": "Rejected"},
                    origin=origin,
                )
                return
            self._send_clipper_json(status_code, job.to_public_dict(), origin=origin)
            return

        # GET /clipper/v1/jobs/<job_id>
        if len(segments) == 2 and segments[0] == "jobs":
            if method not in ("GET", "HEAD"):
                self._send_clipper_json(
                    HTTPStatus.METHOD_NOT_ALLOWED,
                    {"error": "Method Not Allowed"},
                    origin=origin,
                    head_only=head_only,
                )
                return
            job_id = str(segments[1] or "").strip()
            if not _SAFE_JOB_ID_RE.fullmatch(job_id):
                self._send_clipper_json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": "Invalid job_id"},
                    origin=origin,
                    head_only=head_only,
                )
                return
            snap = job_mgr.get_job(job_id)
            if snap is None:
                self._send_clipper_json(
                    HTTPStatus.NOT_FOUND,
                    {"error": "Job not found"},
                    origin=origin,
                    head_only=head_only,
                )
                return
            self._send_clipper_json(HTTPStatus.OK, snap, origin=origin, head_only=head_only)
            return

        self._send_clipper_json(
            HTTPStatus.NOT_FOUND,
            {"error": "Not found"},
            origin=origin,
            head_only=head_only,
        )
