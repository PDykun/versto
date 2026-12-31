"""Тесты HTTP API веб-клиппера (/clipper/v1/*), ClipperJobManager и режима loopback_only."""

from __future__ import annotations

import base64
import io
import json
import os
import tempfile
import time
import unittest
import urllib.parse
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from core.lan_clipper_handler import (
    MAX_CLIPPER_BODY_BYTES,
    is_allowed_clipper_host,
    is_allowed_clipper_origin,
    is_loopback_client,
)
from core.lan_server import AUTH_RATE_LIMIT_MAX_FAILS, LanDeliveryServer, _LanRequestHandler


def _u(scheme: str, host_parts: tuple[str, ...], path_parts: tuple[str, ...] = (), port: str = "") -> str:
    host = ".".join(host_parts)
    if port:
        host = f"{host}:{port}"
    path = "/" + "/".join(path_parts) if path_parts else ""
    return f"{scheme}://{host}{path}"


def _ext_origin(prefix: str, ident: str = "") -> str:
    return prefix + ":" + "//" + ident


_COVER_IMG_URL = _u("https", ("example", "com"), ("img", "cover.jpg"))
_ARTICLE_URL = _u("https", ("example", "com"), ("articles", "eink-guide"))
_NOTE_URL = _u("https", ("example", "com"), ("notes", "1"))
_TAB1_URL = _u("https", ("example", "com"), ("tab", "1"))
_TAB2_URL = _u("https", ("example", "org"), ("tab", "2"))
_EVIL_HOST = ".".join(("evil", "example"))
_EVIL_ORIGIN = _u("https", ("evil", "example"))
_LOCAL_ORIGIN = _u("http", ("127", "0", "0", "1"), port="8787")

SAMPLE_HTML = f"""<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <title>Тестовая статья для клиппера — Blog</title>
  <meta property="og:site_name" content="Blog">
  <meta name="author" content="Анна Иванова">
</head>
<body>
  <article>
    <h1>Тестовая статья для клиппера</h1>
    <p>Первый содержательный абзац статьи о технологии E Ink и чтении книг с экрана.</p>
    <p>Второй содержательный абзац с дополнительными подробностями для уверенного извлечения текста.</p>
    <figure><img src="{_COVER_IMG_URL}" alt="Обложка"></figure>
  </article>
</body>
</html>
"""


def _make_jpeg_b64() -> str:
    buf = io.BytesIO()
    Image.new("RGB", (200, 120), (30, 110, 170)).save(buf, format="JPEG", quality=85)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


class _FakeSocket:
    """In-memory сокет для sandbox-безопасного тестирования BaseHTTPRequestHandler."""

    def __init__(self, raw_request: bytes):
        self._rfile = io.BytesIO(raw_request)
        self._wfile = io.BytesIO()

    def makefile(self, mode: str, *_args, **_kwargs):
        return self._rfile if "r" in mode else self._wfile

    def sendall(self, data: bytes) -> None:
        self._wfile.write(data)

    def settimeout(self, _timeout: float) -> None:
        pass

    def close(self) -> None:
        pass

    @property
    def response_bytes(self) -> bytes:
        return self._wfile.getvalue()


def _dispatch_http(
    owner: LanDeliveryServer,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    client_ip: str = "127.0.0.1",
    body: bytes = b"",
) -> tuple[int, dict[str, str], bytes]:
    hdrs = dict(headers or {})
    if not any(k.lower() == "host" for k in hdrs):
        hdrs["Host"] = "127.0.0.1:8787"
    if body and not any(k.lower() == "content-length" for k in hdrs):
        hdrs["Content-Length"] = str(len(body))
    lines = [f"{method} {path} HTTP/1.1"]
    for k, v in hdrs.items():
        lines.append(f"{k}: {v}")
    raw_req = ("\r\n".join(lines) + "\r\n\r\n").encode("utf-8") + body

    fake_sock = _FakeSocket(raw_req)
    fake_server = SimpleNamespace(owner=owner)
    _LanRequestHandler(fake_sock, (client_ip, 54321), fake_server)

    raw_resp = fake_sock.response_bytes
    head_bytes, _, resp_body = raw_resp.partition(b"\r\n\r\n")
    head_lines = head_bytes.decode("iso-8859-1").split("\r\n")
    status_code = int(head_lines[0].split(" ", 2)[1])
    resp_headers: dict[str, str] = {}
    for ln in head_lines[1:]:
        if ":" in ln:
            hk, hv = ln.split(":", 1)
            resp_headers[hk.strip().lower()] = hv.strip()
    return status_code, resp_headers, resp_body


def _wait_job_done(srv: LanDeliveryServer, job_id: str, token: str, timeout_sec: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout_sec
    last: dict = {}
    while time.monotonic() < deadline:
        status, _hdrs, raw = _dispatch_http(
            srv,
            "GET",
            f"/clipper/v1/jobs/{job_id}",
            headers={"X-Versto-Clipper-Token": token},
        )
        assert status == 200, f"Unexpected job status {status}: {raw!r}"
        last = json.loads(raw.decode("utf-8"))
        if last.get("status") in ("done", "duplicate", "error", "cancelled"):
            return last
        time.sleep(0.03)
    return last


class TestClipperSecurityHelpers(unittest.TestCase):
    def test_origin_host_and_loopback_validators(self):
        self.assertTrue(is_loopback_client("127.0.0.1"))
        self.assertTrue(is_loopback_client("::1"))
        self.assertTrue(is_loopback_client("::ffff:127.0.0.1"))
        self.assertFalse(is_loopback_client("192.168.1.10"))

        self.assertTrue(is_allowed_clipper_origin(""))
        self.assertTrue(is_allowed_clipper_origin(_ext_origin("chrome-extension", "abcdefghijklmnop")))
        self.assertTrue(is_allowed_clipper_origin(_ext_origin("moz-extension", "1234-5678")))
        self.assertTrue(is_allowed_clipper_origin(_ext_origin("safari-web-extension", "uuid-1")))
        self.assertFalse(is_allowed_clipper_origin(_EVIL_ORIGIN))
        self.assertFalse(is_allowed_clipper_origin(_LOCAL_ORIGIN))
        self.assertFalse(is_allowed_clipper_origin(_ext_origin("chrome-extension", "")))
        self.assertFalse(is_allowed_clipper_origin(_ext_origin("chrome-extension", "abc\r\nX-Injected: 1")))

        self.assertTrue(is_allowed_clipper_host("127.0.0.1:8787"))
        self.assertTrue(is_allowed_clipper_host("localhost:8787"))
        self.assertTrue(is_allowed_clipper_host("[::1]:8787"))
        self.assertFalse(is_allowed_clipper_host(f"{_EVIL_HOST}:8787"))
        self.assertFalse(is_allowed_clipper_host("192.168.1.5:8787", allow_lan=False))
        self.assertTrue(is_allowed_clipper_host("192.168.1.5:8787", allow_lan=True))


class TestClipperHttpApi(unittest.TestCase):
    def test_loopback_only_mode_blocks_lan_routes_and_enables_clipper(self):
        token = "clipper-tok-loopback-123"
        chrome_orig = _ext_origin("chrome-extension", "verstoid123")
        with tempfile.TemporaryDirectory() as td:
            srv = LanDeliveryServer(
                bind_mode="loopback_only",
                auth_mode="token",
                clipper_enabled=True,
                clipper_token=token,
                clipper_library_dir=td,
                clipper_default_action="library",
            )
            srv._init_clipper_jobs()
            try:
                self.assertEqual(srv.bind_host, "127.0.0.1")

                # В loopback_only веб-полка, OPDS и KOSync отключены (404)
                for blocked_path in ("/", "/opds", "/kosync/healthcheck", f"/s/{srv.token}/"):
                    st, _h, _b = _dispatch_http(srv, "GET", blocked_path)
                    self.assertEqual(st, 404, f"{blocked_path} must return 404 in loopback_only")

                # /clipper/v1/health с корректным токеном отвечает 200
                st, hdrs, body = _dispatch_http(
                    srv,
                    "GET",
                    "/clipper/v1/health",
                    headers={
                        "X-Versto-Clipper-Token": token,
                        "Origin": chrome_orig,
                    },
                )
                self.assertEqual(st, 200)
                self.assertEqual(hdrs.get("access-control-allow-origin"), chrome_orig)
                data = json.loads(body.decode("utf-8"))
                self.assertTrue(data["ok"])
                self.assertEqual(data["bind_mode"], "loopback_only")
                self.assertEqual(data["default_action"], "library")
            finally:
                srv.stop()
                self.assertIsNone(srv.clipper_job_manager)

    def test_clipper_disabled_returns_404(self):
        srv = LanDeliveryServer(bind_mode="lan_full", auth_mode="none", clipper_enabled=False)
        try:
            st, _h, _b = _dispatch_http(srv, "GET", "/clipper/v1/health")
            self.assertEqual(st, 404)
        finally:
            srv.stop()

    def test_security_origin_host_options_token_rate_limit_and_body_cap(self):
        token = "super-secret-clipper-token"
        moz_orig = _ext_origin("moz-extension", "my-ext-id")
        with tempfile.TemporaryDirectory() as td:
            srv = LanDeliveryServer(
                bind_mode="loopback_only",
                clipper_enabled=True,
                clipper_token=token,
                clipper_library_dir=td,
            )
            srv._init_clipper_jobs()
            try:
                # 1. DNS Rebinding Host -> 403
                st, _h, _b = _dispatch_http(
                    srv,
                    "GET",
                    "/clipper/v1/health",
                    headers={"Host": f"{_EVIL_HOST}:8787", "X-Versto-Clipper-Token": token},
                )
                self.assertEqual(st, 403)

                # 2. Веб-сайт Origin -> 403
                st, _h, _b = _dispatch_http(
                    srv,
                    "GET",
                    "/clipper/v1/health",
                    headers={"Origin": _EVIL_ORIGIN, "X-Versto-Clipper-Token": token},
                )
                self.assertEqual(st, 403)

                # 3. Не-loopback клиент при clipper_allow_lan=False -> 403
                st, _h, _b = _dispatch_http(
                    srv,
                    "GET",
                    "/clipper/v1/health",
                    client_ip="192.168.1.25",
                    headers={"X-Versto-Clipper-Token": token},
                )
                self.assertEqual(st, 403)

                # 4. OPTIONS preflight для extension Origin -> 204 без токена
                st, hdrs, _b = _dispatch_http(
                    srv,
                    "OPTIONS",
                    "/clipper/v1/clip",
                    headers={"Origin": moz_orig},
                )
                self.assertEqual(st, 204)
                self.assertEqual(hdrs.get("access-control-allow-origin"), moz_orig)
                self.assertIn("X-Versto-Clipper-Token", hdrs.get("access-control-allow-headers", ""))

                # 5. Oversized Content-Length -> 413
                st, _h, _b = _dispatch_http(
                    srv,
                    "POST",
                    "/clipper/v1/clip",
                    headers={
                        "X-Versto-Clipper-Token": token,
                        "Content-Type": "application/json",
                        "Content-Length": str(MAX_CLIPPER_BODY_BYTES + 100),
                    },
                    body=b"",
                )
                self.assertEqual(st, 413)

                # 6. Неверный токен -> 401, затем после лимита -> 429 + Retry-After
                statuses = []
                for _ in range(AUTH_RATE_LIMIT_MAX_FAILS):
                    st, hdrs, _b = _dispatch_http(
                        srv,
                        "GET",
                        "/clipper/v1/health",
                        headers={"X-Versto-Clipper-Token": "wrong-token"},
                    )
                    statuses.append((st, hdrs.get("retry-after")))
                self.assertEqual(statuses[0][0], 401)
                self.assertEqual(statuses[-1][0], 429)
                self.assertIsNotNone(statuses[-1][1])
            finally:
                srv.stop()

    def test_clip_html_inline_images_check_dedup_selection_and_digest(self):
        token = "clipper-e2e-token-999"
        saved_events: list[dict] = []
        with tempfile.TemporaryDirectory() as td:
            srv = LanDeliveryServer(
                bind_mode="lan_full",
                auth_mode="basic",
                username="reader",
                password="secret",
                clipper_enabled=True,
                clipper_token=token,
                clipper_library_dir=td,
                on_clipper_saved=saved_events.append,
            )
            srv._init_clipper_jobs()
            try:
                # 1. /check до сохранения -> exists: false
                q = urllib.parse.urlencode({"url": _ARTICLE_URL})
                st, _h, body = _dispatch_http(
                    srv,
                    "GET",
                    f"/clipper/v1/check?{q}",
                    headers={"X-Versto-Clipper-Token": token},
                )
                self.assertEqual(st, 200)
                self.assertFalse(json.loads(body.decode("utf-8"))["exists"])

                # 2. POST /clip с HTML и inline_images (сеть не должна вызываться)
                clip_payload = json.dumps({
                    "url": _ARTICLE_URL,
                    "html": SAMPLE_HTML,
                    "inline_images": {_COVER_IMG_URL: _make_jpeg_b64()},
                    "action": "library_and_queue",
                    "on_duplicate": "copy",
                }).encode("utf-8")
                with patch("core.web_article.fetch_url_bytes", side_effect=AssertionError("network must not be called")):
                    st, _h, body = _dispatch_http(
                        srv,
                        "POST",
                        "/clipper/v1/clip",
                        headers={"X-Versto-Clipper-Token": token, "Content-Type": "application/json"},
                        body=clip_payload,
                    )
                    self.assertEqual(st, 202)
                    job_id = json.loads(body.decode("utf-8"))["job_id"]
                    job_snap = _wait_job_done(srv, job_id, token)

                self.assertEqual(job_snap["status"], "done")
                self.assertEqual(job_snap["result"]["title"], "Тестовая статья для клиппера")
                self.assertEqual(job_snap["result"]["images_count"], 1)
                self.assertNotIn("saved_path", job_snap["result"])
                self.assertEqual(len(saved_events), 1)
                self.assertTrue(os.path.isfile(saved_events[0]["saved_path"]))

                # 3. /check с utm-метками -> exists: true
                q2 = urllib.parse.urlencode({"url": f"{_ARTICLE_URL}/?utm_source=browser#top"})
                st, _h, body = _dispatch_http(
                    srv,
                    "GET",
                    f"/clipper/v1/check?{q2}",
                    headers={"X-Versto-Clipper-Token": token},
                )
                self.assertEqual(st, 200)
                chk = json.loads(body.decode("utf-8"))
                self.assertTrue(chk["exists"])
                self.assertEqual(chk["entry"]["title"], "Тестовая статья для клиппера")

                # 4. POST /clip с on_duplicate="skip" -> мгновенно 409 Conflict
                skip_payload = json.dumps({
                    "url": _ARTICLE_URL,
                    "html": SAMPLE_HTML,
                    "on_duplicate": "skip",
                }).encode("utf-8")
                st, _h, body = _dispatch_http(
                    srv,
                    "POST",
                    "/clipper/v1/clip",
                    headers={"X-Versto-Clipper-Token": token, "Content-Type": "application/json"},
                    body=skip_payload,
                )
                self.assertEqual(st, 409)
                dup_data = json.loads(body.decode("utf-8"))
                self.assertEqual(dup_data["code"], "duplicate")
                self.assertEqual(dup_data["existing"]["title"], "Тестовая статья для клиппера")

                # 5. POST /clip с on_duplicate="overwrite" -> перезаписывает существующий файл
                over_payload = json.dumps({
                    "url": _ARTICLE_URL,
                    "html": SAMPLE_HTML,
                    "title": "Обновлённый заголовок",
                    "include_images": False,
                    "on_duplicate": "overwrite",
                }).encode("utf-8")
                st, _h, body = _dispatch_http(
                    srv,
                    "POST",
                    "/clipper/v1/clip",
                    headers={"X-Versto-Clipper-Token": token, "Content-Type": "application/json"},
                    body=over_payload,
                )
                self.assertEqual(st, 202)
                over_snap = _wait_job_done(srv, json.loads(body.decode("utf-8"))["job_id"], token)
                self.assertEqual(over_snap["status"], "done")
                self.assertEqual(over_snap["result"]["title"], "Обновлённый заголовок")
                with open(os.path.join(td, "articles_index.json"), encoding="utf-8") as fh:
                    idx_after_over = json.load(fh)
                self.assertEqual(len(idx_after_over), 1)

                # 6. POST /clip с selection_html
                sel_payload = json.dumps({
                    "url": _NOTE_URL,
                    "selection_html": "<p>Важная <strong>выделенная</strong> цитата.</p>",
                    "title": "Выделение",
                    "include_images": False,
                }).encode("utf-8")
                st, _h, body = _dispatch_http(
                    srv,
                    "POST",
                    "/clipper/v1/clip",
                    headers={"X-Versto-Clipper-Token": token, "Content-Type": "application/json"},
                    body=sel_payload,
                )
                self.assertEqual(st, 202)
                sel_snap = _wait_job_done(srv, json.loads(body.decode("utf-8"))["job_id"], token)
                self.assertEqual(sel_snap["status"], "done")
                self.assertEqual(sel_snap["result"]["title"], "Выделение")

                # 7. POST /digest с двумя вкладками
                dig_payload = json.dumps({
                    "title": "Утренние вкладки",
                    "include_images": False,
                    "items": [
                        {"url": _TAB1_URL, "html": SAMPLE_HTML, "title": "Вкладка 1"},
                        {"url": _TAB2_URL, "html": SAMPLE_HTML, "title": "Вкладка 2"},
                    ],
                }).encode("utf-8")
                st, _h, body = _dispatch_http(
                    srv,
                    "POST",
                    "/clipper/v1/digest",
                    headers={"X-Versto-Clipper-Token": token, "Content-Type": "application/json"},
                    body=dig_payload,
                )
                self.assertEqual(st, 202)
                dig_snap = _wait_job_done(srv, json.loads(body.decode("utf-8"))["job_id"], token)
                self.assertEqual(dig_snap["status"], "done")
                self.assertEqual(dig_snap["result"]["kind"], "digest")
                self.assertEqual(dig_snap["result"]["articles_count"], 2)
            finally:
                srv.stop()


class TestLanServerControllerClipper(unittest.TestCase):
    """Тесты hot-switch loopback_only ↔ lan_full и потокобезопасного Qt-моста в LanServerController."""

    def test_hot_switch_autostart_token_and_thread_safe_delivery(self):
        import threading

        from PyQt6.QtWidgets import QApplication

        from core.config import get_default_app_settings
        from core.user_state import UserStateStore
        from ui.controllers.lan_server_controller import LanServerController

        app = QApplication.instance() or QApplication([])

        class _FakeRunningLanServer(LanDeliveryServer):
            def __init__(self, **kwargs):
                super().__init__(**kwargs)
                self._fake_running = False

            @property
            def is_running(self) -> bool:
                return self._fake_running

            def start(self, *, bind_host=None, port=8787, fallback_random_port=True) -> int:
                self._bind_host = str(bind_host or self._bind_host)
                self._port = int(port or 8787)
                self._fake_running = True
                return self._port

            def stop(self, timeout=3.0) -> None:
                self._fake_running = False
                self._port = 0

        with tempfile.TemporaryDirectory(prefix="versto_clipper_ctrl_") as tmp_dir:
            user_state_db = os.path.join(tmp_dir, "user_state.db")
            user_state = UserStateStore(user_state_db)

            class _DummyHost(LanServerController):
                def __init__(self):
                    self.app_name = "Versto"
                    self.app_version = "3.0.0"
                    self.base_dir = tmp_dir
                    self.app_settings = get_default_app_settings()
                    self.files_data = {}
                    self._lan_server = None
                    self._closing = False
                    self.saved_count = 0
                    self.enqueued_paths: list[str] = []
                    self.toasts: list[tuple[str, str]] = []
                    self._ensure_lan_state()

                def save_app_settings(self):
                    self.saved_count += 1

                def _get_user_state_store(self):
                    return user_state

                def enqueue_import_paths(self, paths):
                    self.enqueued_paths.extend(paths)

                def show_toast(self, text, kind="info", **_kwargs):
                    self.toasts.append((text, kind))

            host = _DummyHost()
            try:
                with patch("ui.controllers.lan_server_controller.LanDeliveryServer", _FakeRunningLanServer):
                    # 1. При clipper_enabled=true и lan_server_autostart=false стартует loopback_only
                    host.app_settings["clipper_enabled"] = "true"
                    host.app_settings["lan_server_autostart"] = "false"
                    host.init_lan_server_autostart()

                    self.assertTrue(host.is_clipper_server_running())
                    self.assertFalse(host.is_lan_server_running())
                    self.assertEqual(host.get_lan_server_urls(), ("", ""))
                    self.assertEqual(host._lan_server.bind_mode, "loopback_only")
                    self.assertEqual(host._lan_server.bind_host, "127.0.0.1")
                    self.assertTrue(bool(host.app_settings["clipper_token"]))
                    status = host.get_clipper_status()
                    self.assertTrue(status["running"])
                    self.assertEqual(status["bind_mode"], "loopback_only")
                    self.assertEqual(status["port"], 8787)

                    # 2. Hot-switch loopback_only -> lan_full на том же порту 8787
                    self.assertTrue(host.start_lan_server_background(quiet=True))
                    self.assertTrue(host.is_lan_server_running())
                    self.assertTrue(host.is_clipper_server_running())
                    self.assertEqual(host._lan_server.bind_mode, "lan_full")
                    self.assertEqual(host._lan_server.bind_host, "0.0.0.0")
                    web_url, opds_url = host.get_lan_server_urls()
                    self.assertTrue(web_url.endswith(":8787/"))
                    self.assertTrue(opds_url.endswith(":8787/opds"))

                    # 3. Перегенерация токена обновляет и настройки, и работающий сервер
                    old_tok = host.app_settings["clipper_token"]
                    new_tok = host.regenerate_clipper_token()
                    self.assertNotEqual(new_tok, old_tok)
                    self.assertEqual(host._lan_server.clipper_token, new_tok)

                    # 4. Остановка LAN-сервера (без force_shutdown) возвращает сервер в loopback_only
                    host.stop_lan_server()
                    self.assertFalse(host.is_lan_server_running())
                    self.assertTrue(host.is_clipper_server_running())
                    self.assertEqual(host._lan_server.bind_mode, "loopback_only")
                    self.assertEqual(host._lan_server.bind_host, "127.0.0.1")

                    # 5. Выключение clipper_enabled полностью гасит loopback_only
                    host.on_lan_server_setting_changed("clipper_enabled", "false")
                    self.assertFalse(host.is_clipper_server_running())
                    self.assertIsNone(host._lan_server)

                    # 6. Повторное включение clipper_enabled запускает loopback_only, а force_shutdown гасит всё
                    host.on_lan_server_setting_changed("clipper_enabled", "true")
                    self.assertTrue(host.is_clipper_server_running())
                    host.stop_lan_server(force_shutdown=True)
                    self.assertFalse(host.is_clipper_server_running())
                    self.assertIsNone(host._lan_server)

                    # 7. Потокобезопасная доставка on_clipper_saved из фонового потока в UI-поток
                    lib_dir = host._ensure_clipper_library_dir()
                    fb2_path = os.path.join(lib_dir, "clipped_test.fb2")
                    with open(fb2_path, "wb") as fh:
                        fh.write(
                            b'<?xml version="1.0" encoding="utf-8"?>'
                            b'<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0">'
                            b"<description><title-info><book-title>Clipped Test</book-title></title-info></description>"
                            b"<body><section><p>Body</p></section></body></FictionBook>"
                        )

                    with patch("ui.controllers.lan_server_controller.send_system_notification"):
                        th = threading.Thread(
                            target=host._on_clipper_saved_from_worker,
                            args=(
                                {
                                    "saved_path": fb2_path,
                                    "action": "library_and_queue",
                                    "title": "Clipped Test",
                                    "url": _ARTICLE_URL,
                                    "kind": "article",
                                    "articles_count": 1,
                                },
                            ),
                        )
                        th.start()
                        th.join(timeout=5.0)
                        app.processEvents()

                        self.assertEqual(host.enqueued_paths, [fb2_path])
                        self.assertEqual(len(host.toasts), 1)
                        clipped = user_state.list_web_feed_items(source_kinds=("clipper",))
                        self.assertEqual(len(clipped), 1)
                        self.assertEqual(clipped[0].title, "Clipped Test")

                        # action="library" не добавляет в очередь конвертера
                        host.enqueued_paths.clear()
                        host._on_clipper_saved_from_worker(
                            {
                                "saved_path": fb2_path,
                                "action": "library",
                                "title": "Clipped Library Only",
                                "kind": "article",
                                "articles_count": 1,
                            }
                        )
                        app.processEvents()
                        self.assertEqual(host.enqueued_paths, [])

                        # При _closing=True события безопасно игнорируются
                        host._closing = True
                        host._on_clipper_saved_from_worker(
                            {
                                "saved_path": fb2_path,
                                "action": "library_and_queue",
                                "title": "Ignored",
                                "kind": "article",
                                "articles_count": 1,
                            }
                        )
                        app.processEvents()
                        self.assertEqual(host.enqueued_paths, [])
            finally:
                host.stop_lan_server(force_shutdown=True)
                user_state.close()


class TestClipperSettingsUiAndTray(unittest.TestCase):
    """Тесты карточки настроек веб-клиппера (Basic + Studio), кнопок токена и статуса в трее."""

    def test_clipper_settings_card_visibility_token_actions_and_tray_status(self):
        from PyQt6.QtGui import QGuiApplication
        from PyQt6.QtWidgets import QApplication, QLineEdit, QMenu, QVBoxLayout, QWidget

        from core.config import get_default_app_settings
        from ui.controllers.lan_server_controller import LanServerController
        from ui.controllers.tray_controller import TrayWatchController
        from ui.pages.settings.common import (
            SETTINGS_CATEGORIES,
            STUDIO_ONLY_SETTINGS_CATEGORIES,
            SettingsBuildRegistry,
            apply_settings_filter_and_visibility,
        )
        from ui.pages.settings.delivery import _build_clipper_section

        QApplication.instance() or QApplication([])

        self.assertIn("clipper", [k for k, _ in SETTINGS_CATEGORIES])
        self.assertNotIn("clipper", STUDIO_ONLY_SETTINGS_CATEGORIES)

        class _FakeRunningLanServer(LanDeliveryServer):
            def __init__(self, **kwargs):
                super().__init__(**kwargs)
                self._fake_running = False

            @property
            def is_running(self) -> bool:
                return self._fake_running

            def start(self, *, bind_host=None, port=8787, fallback_random_port=True) -> int:
                self._bind_host = str(bind_host or self._bind_host)
                self._port = int(port or 8787)
                self._fake_running = True
                return self._port

            def stop(self, timeout=3.0) -> None:
                self._fake_running = False
                self._port = 0

        class _FakeTrayIcon:
            def __init__(self):
                self.tooltip = ""

            def setToolTip(self, text: str) -> None:
                self.tooltip = text

        with tempfile.TemporaryDirectory(prefix="versto_clipper_ui_") as tmp_dir:
            class _DummySettingsHost(LanServerController, TrayWatchController):
                def __init__(self):
                    self.app_name = "Versto"
                    self.app_version = "3.0.0"
                    self.base_dir = tmp_dir
                    self.app_settings = get_default_app_settings()
                    self.app_settings["ui_mode"] = "basic"
                    self.files_data = {}
                    self._lan_server = None
                    self._closing = False
                    self._settings_active_category = "clipper"
                    self._watch_busy = False
                    self._watch_busy_label = ""
                    self.watch_manager = None
                    self._tray_icon = _FakeTrayIcon()
                    self._tray_menu = QMenu()
                    self.toasts: list[tuple[str, str]] = []
                    self._ensure_lan_state()

                def save_app_settings(self):
                    pass

                def show_toast(self, text, kind="info", **_kwargs):
                    self.toasts.append((text, kind))

                def refresh_settings_visibility(self):
                    apply_settings_filter_and_visibility(self, reset_scroll=False)

            host = _DummySettingsHost()
            container = QWidget()
            layout = QVBoxLayout(container)
            try:
                with patch("ui.controllers.lan_server_controller.LanDeliveryServer", _FakeRunningLanServer):
                    registry = SettingsBuildRegistry()
                    clip_refs = _build_clipper_section(host, layout, registry)
                    from dataclasses import fields as dc_fields

                    srefs = SimpleNamespace(
                        **{f.name: getattr(clip_refs, f.name) for f in dc_fields(clip_refs)},
                        settings_cards=registry.cards,
                        settings_rows=registry.rows,
                        settings_sub_conditions=registry.sub_conditions,
                        settings_search_edit=None,
                        settings_cat_buttons={},
                        lbl_settings_search_empty=None,
                        btn_settings_switch_studio=None,
                        settings_scroll=None,
                        active_category="clipper",
                    )
                    host.views = SimpleNamespace(settings=srefs)
                    apply_settings_filter_and_visibility(host, reset_scroll=False)

                    # Карточка находится в отдельной вкладке «clipper», доступна в Basic и Studio
                    self.assertEqual(len(srefs.settings_cards), 1)
                    self.assertEqual(srefs.settings_cards[0]["category"], "clipper")
                    self.assertFalse(srefs.settings_cards[0].get("studio_only", False))
                    self.assertFalse(srefs.settings_cards[0]["card"].isHidden())
                    self.assertEqual(srefs.clipper_token_edit.echoMode(), QLineEdit.EchoMode.Password)

                    # Во вкладке «delivery» карточка клиппера скрыта
                    host._settings_active_category = "delivery"
                    apply_settings_filter_and_visibility(host, reset_scroll=False)
                    self.assertTrue(srefs.settings_cards[0]["card"].isHidden())
                    host._settings_active_category = "clipper"
                    apply_settings_filter_and_visibility(host, reset_scroll=False)
                    self.assertFalse(srefs.settings_cards[0]["card"].isHidden())

                    # При clipper_enabled=false зависимые строки скрыты
                    self.assertTrue(srefs.settings_rows[1]["widget"].isHidden())
                    self.assertTrue(srefs.settings_rows[3]["widget"].isHidden())

                    # Включаем клиппер: стартует loopback_only, строки раскрываются, токен генерируется
                    host.on_lan_server_setting_changed("clipper_enabled", "true")
                    self.assertTrue(host.is_clipper_server_running())
                    self.assertFalse(srefs.settings_rows[1]["widget"].isHidden())
                    self.assertFalse(srefs.settings_rows[3]["widget"].isHidden())
                    self.assertIn("8787", srefs.lbl_clipper_settings_status.text())
                    tok1 = srefs.clipper_token_edit.text()
                    self.assertTrue(len(tok1) >= 20)

                    # Копирование токена в буфер обмена
                    host.copy_clipper_token_to_clipboard()
                    cb = QGuiApplication.clipboard()
                    if cb is not None:
                        self.assertEqual(cb.text(), tok1)
                    self.assertTrue(any(kind == "success" for _txt, kind in host.toasts))

                    # Перегенерация токена обновляет поле и работающий сервер
                    host.regenerate_clipper_token_clicked()
                    tok2 = srefs.clipper_token_edit.text()
                    self.assertNotEqual(tok2, tok1)
                    self.assertEqual(host._lan_server.clipper_token, tok2)

                    # Статус активного клиппера отображается в меню трея и tooltip даже в Basic mode
                    host.refresh_tray_menu()
                    menu_texts = [act.text() for act in host._tray_menu.actions() if act.text()]
                    self.assertTrue(any("8787" in t for t in menu_texts), f"Clipper status missing in tray: {menu_texts}")
                    self.assertIn("8787", host._tray_icon.tooltip)
            finally:
                host.stop_lan_server(force_shutdown=True)
                container.deleteLater()


class TestBrowserExtensionBundle(unittest.TestCase):
    """Тесты структуры, манифестов MV3, API-контракта и сборщика расширения Send to Versto."""

    def test_manifests_assets_client_contract_and_packager(self):
        import importlib.util
        import zipfile
        from pathlib import Path

        repo_root = Path(__file__).resolve().parent.parent
        ext_dir = repo_root / "extensions" / "send-to-versto"
        self.assertTrue(ext_dir.is_dir(), f"Extension directory missing: {ext_dir}")

        chrome_manifest = json.loads((ext_dir / "manifest.json").read_text(encoding="utf-8"))
        firefox_manifest = json.loads((ext_dir / "manifest.firefox.json").read_text(encoding="utf-8"))

        for name, manifest in (("chrome", chrome_manifest), ("firefox", firefox_manifest)):
            self.assertEqual(manifest.get("manifest_version"), 3, name)
            self.assertEqual(manifest.get("name"), "Send to Versto", name)
            self.assertTrue(bool(manifest.get("version")), name)
            self.assertEqual(manifest.get("optional_permissions"), ["tabs"], name)
            perms = set(manifest.get("permissions") or [])
            self.assertTrue({"activeTab", "scripting", "storage", "contextMenus", "alarms"}.issubset(perms), name)
            host_perms = manifest.get("host_permissions") or []
            self.assertEqual(len(host_perms), 2, name)
            self.assertTrue(any("127.0.0.1" in h for h in host_perms), name)
            self.assertTrue(any("localhost" in h for h in host_perms), name)

            for icon_rel in (manifest.get("icons") or {}).values():
                self.assertTrue((ext_dir / icon_rel).is_file(), f"{name} missing icon {icon_rel}")
            self.assertTrue((ext_dir / manifest["action"]["default_popup"]).is_file(), name)
            self.assertTrue((ext_dir / manifest["options_ui"]["page"]).is_file(), name)

        self.assertEqual(chrome_manifest["version"], firefox_manifest["version"])
        self.assertTrue((ext_dir / chrome_manifest["background"]["service_worker"]).is_file())
        for script_rel in firefox_manifest["background"]["scripts"]:
            self.assertTrue((ext_dir / script_rel).is_file())
        self.assertIn("gecko", firefox_manifest.get("browser_specific_settings", {}))

        # Проверка API-контракта клиента
        client_src = (ext_dir / "src" / "client.js").read_text(encoding="utf-8")
        for token in (
            '"/clipper/v1"',
            '"/health"',
            '"/check"',
            '"/clip"',
            '"/digest"',
            '"/jobs/"',
            "X-Versto-Clipper-Token",
        ):
            self.assertIn(token, client_src)

        # Проверка сборщика scripts/package.py в изолированной временной директории
        pkg_path = ext_dir / "scripts" / "package.py"
        spec = importlib.util.spec_from_file_location("versto_ext_package", str(pkg_path))
        self.assertIsNotNone(spec)
        assert spec is not None and spec.loader is not None
        pkg_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pkg_mod)

        with tempfile.TemporaryDirectory(prefix="versto_ext_dist_") as tmp_out:
            chrome_zip = pkg_mod._build_zip("chrome", "manifest.json", Path(tmp_out) / "chrome.zip")
            firefox_zip = pkg_mod._build_zip("firefox", "manifest.firefox.json", Path(tmp_out) / "firefox.zip")
            self.assertTrue(chrome_zip.is_file())
            self.assertTrue(firefox_zip.is_file())

            with zipfile.ZipFile(chrome_zip, "r") as zc:
                c_names = set(zc.namelist())
                self.assertIn("manifest.json", c_names)
                self.assertIn("src/popup.html", c_names)
                self.assertIn("src/background.js", c_names)
                self.assertIn("icons/icon-128.png", c_names)
                c_m = json.loads(zc.read("manifest.json").decode("utf-8"))
                self.assertIn("service_worker", c_m["background"])

            with zipfile.ZipFile(firefox_zip, "r") as zf:
                f_names = set(zf.namelist())
                self.assertIn("manifest.json", f_names)
                self.assertNotIn("manifest.firefox.json", f_names)
                f_m = json.loads(zf.read("manifest.json").decode("utf-8"))
                self.assertIn("scripts", f_m["background"])


if __name__ == "__main__":
    unittest.main()
