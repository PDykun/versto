"""Драйвер доставки книг в KOReader Wireless (протокол Calibre Wireless Device и HTTP push)."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import select
import socket
import threading
import time
import urllib.error
import urllib.request
import uuid

from core.delivery.common import (
    _OP_GET_DEVICE_INFORMATION,
    _OP_GET_INITIALIZATION_INFO,
    _OP_NOOP,
    _OP_OK,
    _OP_SEND_BOOK,
    _ORIG_SAFE_URLOPEN,
    KOREADER_DISCOVERY_PORTS,
    MAX_NETWORK_UPLOAD_BYTES,
    _basic_auth_header,
    _build_multipart_envelope,
    _clean_remote_segments,
    _guess_mime,
    _KeepAliveHttpSession,
    _nd_attr,
    _warn_if_insecure_basic_auth,
    logger,
)
from core.delivery.webdav import _url_allowed_hosts, _validate_webdav_url
from core.device_sync import EBOOK_SYNC_EXTENSIONS, collect_sync_book_files
from core.fb2_processor import ConversionCancelledError
from core.updater import _ORIG_URLOPEN, _build_ssl_context, safe_urlopen


def _send_calibre_packet(sock: socket.socket, opcode: int, payload: dict) -> None:
    raw = json.dumps([int(opcode), payload], ensure_ascii=False).encode("utf-8")
    frame = f"{len(raw)}".encode("ascii") + raw
    sock.sendall(frame)


def _recv_exact(
    sock: socket.socket,
    n: int,
    cancel_event=None,
    *,
    deadline: float | None = None,
) -> bytes:
    buf = bytearray()
    eff_deadline = deadline if deadline is not None else (time.monotonic() + 30.0)
    while len(buf) < n:
        if cancel_event is not None and cancel_event.is_set():
            raise ConversionCancelledError("Передача KOReader отменена.")
        if time.monotonic() > eff_deadline:
            raise TimeoutError("Превышен таймаут ожидания данных от KOReader.")
        try:
            chunk = sock.recv(n - len(buf))
        except TimeoutError:
            if time.monotonic() > eff_deadline:
                raise TimeoutError("Превышен таймаут ожидания данных от KOReader.") from None
            continue
        if not chunk:
            raise ConnectionError("KOReader разорвал соединение.")
        buf.extend(chunk)
    return bytes(buf)


def _recv_calibre_packet(
    sock: socket.socket,
    cancel_event=None,
    max_bytes: int = 2 * 1024 * 1024,
    *,
    deadline: float | None = None,
) -> tuple[int, dict]:
    digits = bytearray()
    eff_deadline = deadline if deadline is not None else (time.monotonic() + 30.0)
    while True:
        if cancel_event is not None and cancel_event.is_set():
            raise ConversionCancelledError("Передача KOReader отменена.")
        if time.monotonic() > eff_deadline:
            raise TimeoutError("Превышен таймаут ожидания ответа от KOReader.")
        try:
            b = sock.recv(1)
        except TimeoutError:
            if time.monotonic() > eff_deadline:
                raise TimeoutError("Превышен таймаут ожидания ответа от KOReader.") from None
            continue
        if not b:
            raise ConnectionError("KOReader разорвал соединение.")
        if b.isdigit():
            digits.extend(b)
            if len(digits) > 10:
                raise ValueError("Некорректный заголовок длины пакета KOReader.")
            continue
        # Первый нецифровой байт — это '[' начала JSON-массива
        first_json_byte = b
        break

    if not digits:
        raise ValueError("Пустой заголовок длины пакета KOReader.")
    length = int(digits.decode("ascii"))
    if length <= 0 or length > max_bytes:
        raise ValueError(f"Недопустимый размер пакета KOReader: {length}")
    rest = _recv_exact(sock, length - 1, cancel_event=cancel_event, deadline=eff_deadline)
    data = json.loads((first_json_byte + rest).decode("utf-8", errors="replace"))
    if not isinstance(data, list) or len(data) < 2:
        raise ValueError("Некорректный формат ответа KOReader.")
    return int(data[0]), data[1] if isinstance(data[1], dict) else {}


def _start_koreader_udp_beacon(tcp_port: int, stop_event: threading.Event) -> list[socket.socket]:
    """Запускает фоновый UDP-ответчик на широковещательные запросы обнаружения KOReader."""
    sockets: list[socket.socket] = []
    hostname = socket.gethostname() or "Versto"
    reply_msg = f"calibre wireless device client (on {hostname});{tcp_port},{tcp_port}".encode()

    for uport in KOREADER_DISCOVERY_PORTS:
        usock = None
        try:
            usock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            usock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            usock.bind(("", uport))
            usock.setblocking(False)
            sockets.append(usock)
        except OSError:
            if usock is not None:
                try:
                    usock.close()
                except OSError:
                    pass
            continue

    if not sockets:
        return []

    def _serve():
        while not stop_event.is_set():
            try:
                readable, _, _ = select.select(sockets, [], [], 0.25)
            except (OSError, ValueError):
                break
            for s in readable:
                try:
                    data, addr = s.recvfrom(1024)
                    if b"hello" in data.lower():
                        s.sendto(reply_msg, addr)
                except OSError:
                    continue

    th = threading.Thread(target=_serve, name="KOReaderUdpDiscovery", daemon=True)
    th.start()
    return sockets


def _sync_koreader_http_push(
    files: list[str],
    url: str,
    *,
    password: str = "",
    dry_run: bool = False,
    progress_callback=None,
    cancel_event=None,
    timeout: int = 30,
) -> dict:
    """Прямая потоковая HTTP multipart-отправка книг на HTTP-приёмник (KOReader HTTP / BooxDrop)."""
    clean_url = _validate_webdav_url(url)
    copied: list[str] = []
    total = len(files)
    ctx = _build_ssl_context()
    cur_urlopen = _nd_attr("safe_urlopen", safe_urlopen)
    use_keepalive = cur_urlopen is _ORIG_SAFE_URLOPEN and urllib.request.urlopen is _ORIG_URLOPEN

    base_headers: dict[str, str] = {"User-Agent": "Versto"}
    if password and not dry_run:
        _warn_if_insecure_basic_auth(clean_url, "KOReader HTTP")
        base_headers["Authorization"] = _basic_auth_header("koreader", password)

    session = _KeepAliveHttpSession(clean_url, ctx=ctx, timeout=timeout) if (use_keepalive and not dry_run) else None
    try:
        for idx, fp in enumerate(files, start=1):
            if cancel_event is not None and cancel_event.is_set():
                raise ConversionCancelledError("Отправка KOReader отменена.")
            fname = os.path.basename(fp)
            if not dry_run:
                file_size = os.path.getsize(fp)
                if file_size > _nd_attr('MAX_NETWORK_UPLOAD_BYTES', MAX_NETWORK_UPLOAD_BYTES):
                    raise ValueError(
                        f"Файл '{fname}' превышает лимит сетевой отправки ({_nd_attr('MAX_NETWORK_UPLOAD_BYTES', MAX_NETWORK_UPLOAD_BYTES)} байт)."
                    )
                head, tail, ctype = _build_multipart_envelope("file", fname, _guess_mime(fp))
                headers = dict(base_headers)
                headers["Content-Type"] = ctype
                if session is not None:
                    status, _reason, _rhdrs = session.stream_file(
                        "POST",
                        clean_url,
                        headers=headers,
                        filepath=fp,
                        file_size=file_size,
                        prefix=head,
                        suffix=tail,
                        cancel_event=cancel_event,
                    )
                    if status >= 400:
                        raise RuntimeError(f"HTTP-приёмник вернул код {status}")
                else:
                    with open(fp, "rb") as fh:
                        payload = fh.read(_nd_attr('MAX_NETWORK_UPLOAD_BYTES', MAX_NETWORK_UPLOAD_BYTES) + 1)
                    if len(payload) > _nd_attr('MAX_NETWORK_UPLOAD_BYTES', MAX_NETWORK_UPLOAD_BYTES):
                        raise ValueError(
                            f"Файл '{fname}' превышает лимит сетевой отправки ({_nd_attr('MAX_NETWORK_UPLOAD_BYTES', MAX_NETWORK_UPLOAD_BYTES)} байт)."
                        )
                    body = head + payload + tail
                    headers["Content-Length"] = str(len(body))
                    req = urllib.request.Request(clean_url, data=body, method="POST", headers=headers)
                    with cur_urlopen(
                        req,
                        timeout=timeout,
                        context=ctx,
                        require_https=False,
                        max_redirects=0,
                        allowed_hosts=_url_allowed_hosts(clean_url),
                        allow_private_ips=True,
                    ) as resp:
                        status = int(getattr(resp, "status", 200) or 200)
                        if status >= 400:
                            raise RuntimeError(f"HTTP-приёмник вернул код {status}")
            copied.append(fname)
            if progress_callback is not None:
                progress_callback(idx, total, fname)
    finally:
        if session is not None:
            session.close()

    return {"copied": copied, "skipped": [], "dry_run": bool(dry_run), "no_books": False, "transport": "http"}


def sync_books_to_koreader(
    source_dir: str,
    *,
    host: str = "",
    port: int = 9090,
    password: str = "",
    remote_dir: str = "",
    book_metadata_map: dict[str, dict] | None = None,
    dry_run: bool = False,
    explicit_files: list[str] | None = None,
    progress_callback=None,
    cancel_event=None,
    timeout: int = 60,
    bind_host: str = "0.0.0.0",
) -> dict:
    """Отправляет книги по Wi-Fi на KOReader (протокол Calibre Wireless Device или HTTP Push)."""
    files = collect_sync_book_files(source_dir, explicit_files=explicit_files, extensions=EBOOK_SYNC_EXTENSIONS)
    if not files:
        return {"copied": [], "skipped": [], "dry_run": bool(dry_run), "no_books": True}

    clean_host = str(host or "").strip()
    if clean_host.lower().startswith(("http://", "https://")):
        return _sync_koreader_http_push(
            files,
            clean_host,
            password=password,
            dry_run=dry_run,
            progress_callback=progress_callback,
            cancel_event=cancel_event,
            timeout=timeout,
        )

    port_num = int(port or 9090)
    if not (1 <= port_num <= 65535):
        raise ValueError(f"Некорректный порт KOReader: {port}")

    total = len(files)
    if dry_run:
        copied = [os.path.basename(fp) for fp in files]
        for idx, name in enumerate(copied, start=1):
            if progress_callback is not None:
                progress_callback(idx, total, name)
        return {"copied": copied, "skipped": [], "dry_run": True, "no_books": False, "transport": "wireless"}

    meta_map = book_metadata_map or {}
    dir_prefix = "/".join(_clean_remote_segments(remote_dir))
    stop_udp = threading.Event()
    udp_sockets: list[socket.socket] = []
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    client_sock = None
    copied: list[str] = []

    try:
        srv.bind((bind_host, port_num))
        actual_port = srv.getsockname()[1]
        srv.listen(1)
        srv.settimeout(0.25)

        if not password:
            _nd_attr("logger", logger).warning(
                "KOReader Wireless Server запущен без пароля на %s:%d — любое устройство в сети может подключиться.",
                bind_host,
                actual_port,
            )

        if bind_host == "0.0.0.0":
            udp_sockets = _start_koreader_udp_beacon(actual_port, stop_udp)

        if progress_callback is not None:
            progress_callback(0, total, f"KOReader :{actual_port}")

        deadline = time.monotonic() + max(5, int(timeout))
        while client_sock is None:
            if cancel_event is not None and cancel_event.is_set():
                raise ConversionCancelledError("Ожидание KOReader отменено.")
            if time.monotonic() > deadline:
                raise TimeoutError(
                    f"KOReader не подключился за {timeout} с (порт {actual_port}). "
                    "Откройте на ридере: Инструменты → Calibre → Подключиться."
                )
            try:
                client_sock, _addr = srv.accept()
            except TimeoutError:
                continue

        client_sock.settimeout(1.0)
        challenge = uuid.uuid4().hex
        _send_calibre_packet(
            client_sock,
            _OP_GET_INITIALIZATION_INFO,
            {
                "serverProtocolVersion": 1,
                "calibre_version": [7, 0, 0],
                "passwordChallenge": challenge if password else "",
                "canAcceptLibraryInfo": True,
                "canSendMetadata": True,
                "validExtensions": ["epub", "pdf", "azw3", "mobi", "fb2", "cbz", "cbr"],
            },
        )
        packet_timeout = max(15.0, float(timeout))
        op, init_resp = _recv_calibre_packet(
            client_sock, cancel_event=cancel_event, deadline=time.monotonic() + packet_timeout
        )
        if op != _OP_OK:
            raise RuntimeError(f"KOReader отклонил инициализацию (opcode={op}).")

        if password:
            expected_hash = hashlib.sha1((password + challenge).encode("utf-8")).hexdigest()
            got_hash = str(init_resp.get("passwordHash") or "").strip().lower()
            if not hmac.compare_digest(got_hash, expected_hash.lower()):
                raise RuntimeError("Неверный пароль KOReader Wireless Connection.")

        _send_calibre_packet(client_sock, _OP_GET_DEVICE_INFORMATION, {})
        _recv_calibre_packet(
            client_sock, cancel_event=cancel_event, deadline=time.monotonic() + packet_timeout
        )

        for idx, fp in enumerate(files, start=1):
            if cancel_event is not None and cancel_event.is_set():
                raise ConversionCancelledError("Передача KOReader отменена.")
            fname = os.path.basename(fp)
            lpath = f"{dir_prefix}/{fname}" if dir_prefix else fname
            fsize = os.path.getsize(fp)
            abs_p = os.path.abspath(fp)
            src_meta = (
                meta_map.get(abs_p)
                or meta_map.get(os.path.normcase(abs_p))
                or meta_map.get(fname)
                or {}
            )
            title = str(src_meta.get("title") or os.path.splitext(fname)[0]).strip()
            author_parts = [str(src_meta.get(k) or "").strip() for k in ("first", "mid", "last")]
            author_str = str(src_meta.get("author") or " ".join(p for p in author_parts if p)).strip()
            series = str(src_meta.get("series") or "").strip()
            try:
                series_idx = float(str(src_meta.get("num") or "0").replace(",", "."))
            except ValueError:
                series_idx = 0.0

            _send_calibre_packet(
                client_sock,
                _OP_SEND_BOOK,
                {
                    "lpath": lpath,
                    "length": fsize,
                    "thisBook": idx - 1,
                    "totalBooks": total,
                    "willStreamBooks": True,
                    "willStreamBinary": True,
                    "wantsSendOkToSendbook": False,
                    "metadata": {
                        "title": title,
                        "authors": [author_str] if author_str else ["Unknown"],
                        "series": series or None,
                        "series_index": series_idx if series else None,
                        "uuid": str(uuid.uuid4()),
                    },
                },
            )
            with open(fp, "rb") as fh:
                while True:
                    if cancel_event is not None and cancel_event.is_set():
                        raise ConversionCancelledError("Передача KOReader отменена.")
                    chunk = fh.read(65536)
                    if not chunk:
                        break
                    client_sock.sendall(chunk)

            ack_op, _ = _recv_calibre_packet(
                client_sock, cancel_event=cancel_event, deadline=time.monotonic() + packet_timeout
            )
            if ack_op != _OP_OK:
                raise RuntimeError(f"KOReader не подтвердил получение '{fname}' (opcode={ack_op}).")
            copied.append(fname)
            if progress_callback is not None:
                progress_callback(idx, total, fname)

        try:
            _send_calibre_packet(client_sock, _OP_NOOP, {"ejecting": True})
        except OSError:
            pass
    finally:
        stop_udp.set()
        for us in udp_sockets:
            try:
                us.close()
            except OSError:
                pass
        if client_sock is not None:
            try:
                client_sock.close()
            except OSError:
                pass
        try:
            srv.close()
        except OSError:
            pass

    return {"copied": copied, "skipped": [], "dry_run": False, "no_books": False, "transport": "wireless"}


# =============================================================================
# Проверка соединения для WebDAV / SFTP / KOReader
# =============================================================================

