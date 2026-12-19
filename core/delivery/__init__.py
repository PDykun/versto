"""Пакет сетевых драйверов доставки книг: WebDAV, SFTP и KOReader Wireless Push."""

from __future__ import annotations

import os
import socket
import subprocess
import urllib.error
import urllib.request

from core.delivery.common import (
    _MAX_PROPFIND_BYTES,
    _OP_GET_DEVICE_INFORMATION,
    _OP_GET_INITIALIZATION_INFO,
    _OP_NOOP,
    _OP_OK,
    _OP_SEND_BOOK,
    _ORIG_SAFE_URLOPEN,
    _RETRIABLE_HTTP_ERRORS,
    _SAFE_HOST_RE,
    _SAFE_USER_RE,
    _STREAM_CHUNK_BYTES,
    KOREADER_DISCOVERY_PORTS,
    MAX_NETWORK_UPLOAD_BYTES,
    _basic_auth_header,
    _build_multipart_body,
    _build_multipart_envelope,
    _clean_remote_segments,
    _guess_mime,
    _is_local_http_auth_host,
    _KeepAliveHttpSession,
    _nd_attr,
    _warn_if_insecure_basic_auth,
    logger,
)
from core.delivery.koreader import (
    _recv_calibre_packet,
    _recv_exact,
    _send_calibre_packet,
    _start_koreader_udp_beacon,
    _sync_koreader_http_push,
    sync_books_to_koreader,
)
from core.delivery.sftp import (
    _build_sftp_batch_script,
    _quote_sftp_arg,
    _validate_sftp_host,
    _validate_sftp_user,
    sync_books_to_sftp,
)
from core.delivery.webdav import (
    _join_url_path,
    _parse_webdav_propfind_sizes,
    _url_allowed_hosts,
    _validate_webdav_url,
    _webdav_ensure_dirs,
    _webdav_propfind_dir,
    sync_books_to_webdav,
)
from core.fs_utils import decode_cli_output, safe_which
from core.logger import redact_url_credentials
from core.updater import _build_ssl_context, safe_urlopen


def test_network_delivery_connection(mode: str, settings: dict | None = None, timeout: int = 10) -> tuple[bool, str]:
    """Проверяет соединение для WebDAV, SFTP, reMarkable или KOReader HTTP."""
    cfg = settings if isinstance(settings, dict) else {}
    norm_mode = str(mode or "").strip().lower()
    if norm_mode == "remarkable":
        from core.remarkable_driver import test_remarkable_connection

        return test_remarkable_connection(cfg, timeout=timeout)

    try:
        if norm_mode == "webdav":
            base_url = _validate_webdav_url(str(cfg.get("webdav_url") or ""))
            headers = {"User-Agent": "Versto", "Depth": "0"}
            user = str(cfg.get("webdav_username") or "")
            pwd = str(cfg.get("webdav_password") or "")
            if user or pwd:
                _warn_if_insecure_basic_auth(base_url, "WebDAV")
                headers["Authorization"] = _basic_auth_header(user, pwd)
            ctx = _build_ssl_context()
            req = urllib.request.Request(base_url + "/", method="OPTIONS", headers=headers)
            with _nd_attr("safe_urlopen", safe_urlopen)(
                req,
                timeout=timeout,
                context=ctx,
                require_https=False,
                max_redirects=0,
                allowed_hosts=_url_allowed_hosts(base_url),
                allow_private_ips=True,
            ) as resp:
                return True, f"WebDAV ({redact_url_credentials(base_url)}) — HTTP {getattr(resp, 'status', 200)}"

        if norm_mode == "sftp":
            host = _validate_sftp_host(str(cfg.get("sftp_host") or ""))
            user = _validate_sftp_user(str(cfg.get("sftp_username") or ""))
            port = int(cfg.get("sftp_port") or 22)
            key_path = str(cfg.get("sftp_key_path") or "")
            sftp_bin = _nd_attr("safe_which", safe_which)("sftp")
            if not sftp_bin:
                return False, "OpenSSH (sftp) не найден в системе."
            target_spec = f"{user}@{host}" if user else host
            cmd = [
                sftp_bin,
                "-P", str(port),
                "-b", "-",
                "-o", f"ConnectTimeout={timeout}",
                "-o", "StrictHostKeyChecking=accept-new",
                "-o", "BatchMode=yes",
            ]
            if key_path and os.path.isfile(key_path):
                cmd.extend(["-i", os.path.abspath(key_path)])
            cmd.append(target_spec)
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
            proc = subprocess.run(
                cmd,
                input=b"pwd\n",
                capture_output=True,
                creationflags=creationflags,
                timeout=timeout + 5,
            )
            if proc.returncode == 0:
                return True, f"SFTP {target_spec}:{port} — OK"
            stderr_txt = decode_cli_output(proc.stderr)
            stdout_txt = decode_cli_output(proc.stdout)
            return False, (stderr_txt or stdout_txt or f"sftp exit {proc.returncode}").strip()

        if norm_mode == "koreader":
            host = str(cfg.get("koreader_host") or "").strip()
            if host.lower().startswith(("http://", "https://")):
                clean = _validate_webdav_url(host)
                req = urllib.request.Request(clean, method="GET", headers={"User-Agent": "Versto"})
                with _nd_attr("safe_urlopen", safe_urlopen)(
                    req,
                    timeout=timeout,
                    context=_build_ssl_context(),
                    require_https=False,
                    max_redirects=0,
                    allowed_hosts=_url_allowed_hosts(clean),
                    allow_private_ips=True,
                ) as resp:
                    return True, f"KOReader HTTP ({redact_url_credentials(clean)}) — HTTP {getattr(resp, 'status', 200)}"
            port = int(cfg.get("koreader_port") or 9090)
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                s.bind(("0.0.0.0", port))
            finally:
                s.close()
            return True, f"KOReader Wireless Server — порт {port} свободен и готов к приёму"
    except Exception as e:
        return False, redact_url_credentials(str(e))

    return False, f"Неизвестный режим доставки: {mode}"


__all__ = [
    "KOREADER_DISCOVERY_PORTS",
    "MAX_NETWORK_UPLOAD_BYTES",
    "_KeepAliveHttpSession",
    "_MAX_PROPFIND_BYTES",
    "_OP_GET_DEVICE_INFORMATION",
    "_OP_GET_INITIALIZATION_INFO",
    "_OP_NOOP",
    "_OP_OK",
    "_OP_SEND_BOOK",
    "_ORIG_SAFE_URLOPEN",
    "_RETRIABLE_HTTP_ERRORS",
    "_SAFE_HOST_RE",
    "_SAFE_USER_RE",
    "_STREAM_CHUNK_BYTES",
    "_basic_auth_header",
    "_build_multipart_body",
    "_build_multipart_envelope",
    "_build_sftp_batch_script",
    "_clean_remote_segments",
    "_guess_mime",
    "_is_local_http_auth_host",
    "_join_url_path",
    "_parse_webdav_propfind_sizes",
    "_quote_sftp_arg",
    "_recv_calibre_packet",
    "_recv_exact",
    "_send_calibre_packet",
    "_start_koreader_udp_beacon",
    "_sync_koreader_http_push",
    "_url_allowed_hosts",
    "_validate_sftp_host",
    "_validate_sftp_user",
    "_validate_webdav_url",
    "_warn_if_insecure_basic_auth",
    "_webdav_ensure_dirs",
    "_webdav_propfind_dir",
    "logger",
    "sync_books_to_koreader",
    "sync_books_to_sftp",
    "sync_books_to_webdav",
    "test_network_delivery_connection",
]
