"""Драйвер доставки книг по WebDAV (Nextcloud, Synology NAS, PocketBook/Boox WebDAV)."""

from __future__ import annotations

import os
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from xml.parsers import expat as _xml_expat

from core.delivery.common import (
    _MAX_PROPFIND_BYTES,
    _ORIG_SAFE_URLOPEN,
    MAX_NETWORK_UPLOAD_BYTES,
    _basic_auth_header,
    _clean_remote_segments,
    _guess_mime,
    _KeepAliveHttpSession,
    _nd_attr,
    _warn_if_insecure_basic_auth,
)
from core.device_sync import EBOOK_SYNC_EXTENSIONS, collect_sync_book_files
from core.fb2_processor import ConversionCancelledError
from core.logger import redact_url_credentials
from core.updater import _ORIG_URLOPEN, _build_ssl_context, is_allowed_network_target, is_safe_http_url, safe_urlopen


def _parse_webdav_propfind_sizes(xml_bytes: bytes) -> dict[str, int]:
    """Разбирает ответ WebDAV PROPFIND (Depth: 1) в карту ``{filename: content_length}`` с защитой от XXE."""
    sizes: dict[str, int] = {}
    if not xml_bytes or len(xml_bytes) > _MAX_PROPFIND_BYTES:
        return sizes
    low_head = xml_bytes[:65536].lower()
    if b"<!doctype" in low_head or b"<!entity" in low_head:
        return sizes

    def _reject_xxe(*_args: object) -> None:
        raise ValueError("WebDAV XML DOCTYPE/ENTITY declarations are not allowed")

    expat_parser = _xml_expat.ParserCreate()
    expat_parser.StartDoctypeDeclHandler = _reject_xxe
    expat_parser.EntityDeclHandler = _reject_xxe
    try:
        expat_parser.Parse(xml_bytes, True)
    except (ValueError, _xml_expat.ExpatError):
        return sizes
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return sizes

    for elem in root.iter():
        tag = elem.tag.rsplit("}", 1)[-1].lower()
        if tag != "response":
            continue
        href_val = ""
        size_val: int | None = None
        for child in elem.iter():
            ctag = child.tag.rsplit("}", 1)[-1].lower()
            if ctag == "href" and not href_val and child.text:
                href_val = child.text.strip()
            elif ctag == "getcontentlength" and size_val is None and child.text:
                raw_len = child.text.strip()
                if raw_len.isdigit():
                    size_val = int(raw_len)
        if not href_val or size_val is None:
            continue
        path = urllib.parse.urlsplit(href_val).path
        if path.endswith("/"):
            continue
        fname = urllib.parse.unquote(os.path.basename(path))
        if fname:
            sizes[fname] = size_val
    return sizes


# =============================================================================
# 1. WebDAV (Nextcloud / Synology / NAS / PocketBook / Boox)
# =============================================================================

def _validate_webdav_url(url: str) -> str:
    clean = str(url or "").strip()
    if not clean:
        raise ValueError("Не указан адрес WebDAV-сервера.")
    safe_clean = redact_url_credentials(clean)
    if not is_safe_http_url(clean, allow_relative=False, require_https=False):
        raise ValueError(f"Некорректный WebDAV URL (ожидается http:// или https://): {safe_clean}")
    if not _nd_attr("is_allowed_network_target", is_allowed_network_target)(clean, allow_private=True):
        raise ValueError(f"Запрещённый сетевой адрес WebDAV (link-local/multicast): {safe_clean}")
    return clean.rstrip("/")


def _url_allowed_hosts(url: str) -> tuple[str, ...] | None:
    host = (urllib.parse.urlparse(str(url or "")).hostname or "").strip().lower()
    return (host,) if host else None


def _join_url_path(base_url: str, segments: list[str]) -> str:
    if not segments:
        return base_url
    encoded = "/".join(urllib.parse.quote(seg, safe="") for seg in segments)
    return f"{base_url}/{encoded}"


def _webdav_ensure_dirs(
    base_url: str,
    segments: list[str],
    headers: dict[str, str],
    *,
    ctx,
    timeout: int,
    session: _KeepAliveHttpSession | None = None,
) -> None:
    allowed = _url_allowed_hosts(base_url)
    cur_segments: list[str] = []
    for seg in segments:
        cur_segments.append(seg)
        dir_url = _join_url_path(base_url, cur_segments) + "/"
        if session is not None:
            status, reason, _hdrs, _raw = session.request_bytes("MKCOL", dir_url, headers=headers)
            if status >= 400 and status not in (301, 302, 405, 409):
                raise RuntimeError(f"WebDAV MKCOL '{seg}' вернул HTTP {status}: {reason}")
            continue
        req = urllib.request.Request(dir_url, method="MKCOL", headers=dict(headers))
        try:
            with _nd_attr("safe_urlopen", safe_urlopen)(
                req,
                timeout=timeout,
                context=ctx,
                require_https=False,
                max_redirects=0,
                allowed_hosts=allowed,
                allow_private_ips=True,
            ):
                pass
        except urllib.error.HTTPError as e:
            # 405 Method Not Allowed / 301 / 409 обычно означают, что каталог уже существует
            if e.code not in (301, 302, 405, 409):
                raise RuntimeError(f"WebDAV MKCOL '{seg}' вернул HTTP {e.code}: {e.reason}") from e


def _webdav_propfind_dir(
    dir_url: str,
    headers: dict[str, str],
    *,
    ctx,
    timeout: int,
    allowed: tuple[str, ...] | None,
    session: _KeepAliveHttpSession | None = None,
) -> dict[str, int] | None:
    """Делает один PROPFIND (Depth: 1) целевого каталога; возвращает None при 405/501 для fallback на HEAD."""
    propfind_headers = dict(headers)
    propfind_headers["Depth"] = "1"
    propfind_headers["Content-Type"] = "application/xml; charset=utf-8"
    propfind_body = (
        b'<?xml version="1.0" encoding="utf-8"?>'
        b'<D:propfind xmlns:D="DAV:"><D:prop><D:getcontentlength/></D:prop></D:propfind>'
    )
    if session is not None:
        try:
            status, _reason, _hdrs, raw = session.request_bytes(
                "PROPFIND",
                dir_url,
                headers=propfind_headers,
                body=propfind_body,
                max_response_bytes=_MAX_PROPFIND_BYTES,
            )
            if status == 207 and len(raw) <= _MAX_PROPFIND_BYTES:
                return _parse_webdav_propfind_sizes(raw)
            if status in (405, 501):
                return None
            return None
        except Exception:
            return None

    req = urllib.request.Request(dir_url, data=propfind_body, method="PROPFIND", headers=propfind_headers)
    try:
        with _nd_attr("safe_urlopen", safe_urlopen)(
            req,
            timeout=min(15, timeout),
            context=ctx,
            require_https=False,
            max_redirects=0,
            allowed_hosts=allowed,
            allow_private_ips=True,
        ) as resp:
            status = int(getattr(resp, "status", 200) or 200)
            if status != 207:
                return None
            raw = resp.read(_MAX_PROPFIND_BYTES + 1)
            if len(raw) > _MAX_PROPFIND_BYTES:
                return None
            return _parse_webdav_propfind_sizes(raw)
    except Exception:
        return None


def sync_books_to_webdav(
    source_dir: str,
    url: str,
    *,
    username: str = "",
    password: str = "",
    remote_dir: str = "",
    dry_run: bool = False,
    explicit_files: list[str] | None = None,
    progress_callback=None,
    cancel_event=None,
    timeout: int = 30,
) -> dict:
    """Отправляет книги на WebDAV-сервер (Nextcloud, Synology NAS и др.) с пропуском совпадений по размеру."""
    base_url = _validate_webdav_url(url)
    files = collect_sync_book_files(source_dir, explicit_files=explicit_files, extensions=EBOOK_SYNC_EXTENSIONS)
    if not files:
        return {"copied": [], "skipped": [], "dry_run": bool(dry_run), "no_books": True}

    dir_segments = _clean_remote_segments(remote_dir)
    headers = {"User-Agent": "Versto"}
    if username or password:
        _warn_if_insecure_basic_auth(base_url, "WebDAV")
        headers["Authorization"] = _basic_auth_header(username, password)
    ctx = _build_ssl_context()
    allowed = _url_allowed_hosts(base_url)
    use_keepalive = _nd_attr("safe_urlopen", safe_urlopen) is _ORIG_SAFE_URLOPEN and urllib.request.urlopen is _ORIG_URLOPEN

    copied: list[str] = []
    skipped: list[str] = []
    total = len(files)

    session = _KeepAliveHttpSession(base_url, ctx=ctx, timeout=timeout) if use_keepalive else None
    try:
        if not dry_run and dir_segments:
            _webdav_ensure_dirs(base_url, dir_segments, headers, ctx=ctx, timeout=timeout, session=session)

        target_dir_url = _join_url_path(base_url, dir_segments) + "/"
        remote_sizes = _webdav_propfind_dir(
            target_dir_url,
            headers,
            ctx=ctx,
            timeout=timeout,
            allowed=allowed,
            session=session,
        )

        for idx, fp in enumerate(files, start=1):
            if cancel_event is not None and cancel_event.is_set():
                raise ConversionCancelledError("Отправка по WebDAV отменена.")
            fname = os.path.basename(fp)
            file_url = _join_url_path(base_url, [*dir_segments, fname])
            try:
                local_size = os.path.getsize(fp)
            except OSError:
                local_size = -1

            # Проверяем существование файла на сервере: из PROPFIND-карты или fallback на HEAD
            same_on_server = False
            if local_size >= 0:
                if remote_sizes is not None:
                    same_on_server = remote_sizes.get(fname) == local_size
                elif session is not None:
                    try:
                        h_status, _h_reason, h_hdrs, _h_raw = session.request_bytes(
                            "HEAD",
                            file_url,
                            headers=headers,
                        )
                        if 200 <= h_status < 300:
                            cl = h_hdrs.get("content-length")
                            if cl is not None and str(cl).strip().isdigit() and int(cl) == local_size:
                                same_on_server = True
                    except Exception:
                        if dry_run:
                            raise
                else:
                    head_req = urllib.request.Request(file_url, method="HEAD", headers=dict(headers))
                    try:
                        with _nd_attr("safe_urlopen", safe_urlopen)(
                            head_req,
                            timeout=min(15, timeout),
                            context=ctx,
                            require_https=False,
                            max_redirects=0,
                            allowed_hosts=allowed,
                            allow_private_ips=True,
                        ) as hresp:
                            cl = hresp.headers.get("Content-Length")
                            if cl is not None and str(cl).strip().isdigit() and int(cl) == local_size:
                                same_on_server = True
                    except urllib.error.HTTPError:
                        pass
                    except urllib.error.URLError:
                        if dry_run:
                            raise

            if same_on_server:
                skipped.append(fname)
                if progress_callback is not None:
                    progress_callback(idx, total, fname)
                continue

            if not dry_run:
                if local_size < 0:
                    local_size = os.path.getsize(fp)
                if local_size > _nd_attr('MAX_NETWORK_UPLOAD_BYTES', MAX_NETWORK_UPLOAD_BYTES):
                    raise ValueError(
                        f"Файл '{fname}' превышает лимит сетевой отправки ({_nd_attr('MAX_NETWORK_UPLOAD_BYTES', MAX_NETWORK_UPLOAD_BYTES)} байт)."
                    )
                put_headers = dict(headers)
                put_headers["Content-Type"] = _guess_mime(fp)
                if session is not None:
                    try:
                        status, reason, _phdrs = session.stream_file(
                            "PUT",
                            file_url,
                            headers=put_headers,
                            filepath=fp,
                            file_size=local_size,
                            cancel_event=cancel_event,
                        )
                    except ConversionCancelledError:
                        raise
                    except Exception as e:
                        raise RuntimeError(
                            f"Ошибка соединения с WebDAV ({redact_url_credentials(base_url)}): "
                            f"{redact_url_credentials(str(e))}"
                        ) from e
                    if status >= 400:
                        raise RuntimeError(f"WebDAV отклонил загрузку '{fname}' (HTTP {status}): {reason}")
                else:
                    with open(fp, "rb") as fh:
                        payload = fh.read(_nd_attr('MAX_NETWORK_UPLOAD_BYTES', MAX_NETWORK_UPLOAD_BYTES) + 1)
                    if len(payload) > _nd_attr('MAX_NETWORK_UPLOAD_BYTES', MAX_NETWORK_UPLOAD_BYTES):
                        raise ValueError(
                            f"Файл '{fname}' превышает лимит сетевой отправки ({_nd_attr('MAX_NETWORK_UPLOAD_BYTES', MAX_NETWORK_UPLOAD_BYTES)} байт)."
                        )
                    put_headers["Content-Length"] = str(len(payload))
                    put_req = urllib.request.Request(file_url, data=payload, method="PUT", headers=put_headers)
                    try:
                        with _nd_attr("safe_urlopen", safe_urlopen)(
                            put_req,
                            timeout=timeout,
                            context=ctx,
                            require_https=False,
                            max_redirects=0,
                            allowed_hosts=allowed,
                            allow_private_ips=True,
                        ) as presp:
                            status = int(getattr(presp, "status", 200) or 200)
                            if status >= 400:
                                raise RuntimeError(f"WebDAV PUT вернул HTTP {status}")
                    except urllib.error.HTTPError as e:
                        raise RuntimeError(f"WebDAV отклонил загрузку '{fname}' (HTTP {e.code}): {e.reason}") from e
                    except urllib.error.URLError as e:
                        raise RuntimeError(
                            f"Ошибка соединения с WebDAV ({redact_url_credentials(base_url)}): {redact_url_credentials(str(e))}"
                        ) from e

            copied.append(fname)
            if progress_callback is not None:
                progress_callback(idx, total, fname)
    finally:
        if session is not None:
            session.close()

    return {"copied": copied, "skipped": skipped, "dry_run": bool(dry_run), "no_books": False}


# =============================================================================
# 2. SFTP (системный OpenSSH sftp -b -)
# =============================================================================

