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


if __name__ == "__main__":
    unittest.main()
