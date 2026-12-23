"""Unit tests for BLK3-07: core/subprocess_utils.py, core/http_transport.py, and LanDeliveryServer._convert_snapshot_on_the_fly."""

from __future__ import annotations

import http.client
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.parse
from unittest import mock

from core.http_transport import (
    HttpTransportError,
    PinnedHttpSession,
    PinnedKeepAlivePool,
    pooled_http_request,
)
from core.lan_http_utils import _LanConversionCache
from core.lan_server import LanDeliveryServer
from core.subprocess_utils import run_cancellable_process


class _CustomCancelError(RuntimeError):
    pass


class _CustomPollAbortError(RuntimeError):
    pass


class _FakeSock:
    def __init__(self) -> None:
        self.timeout = None

    def settimeout(self, t: float) -> None:
        self.timeout = t


class _FakeResp:
    def __init__(
        self,
        *,
        status: int = 200,
        reason: str = "OK",
        headers: dict[str, str] | None = None,
        body: bytes = b"ok",
        will_close: bool = False,
    ) -> None:
        self.status = status
        self.reason = reason
        self._headers = list((headers or {}).items())
        self._body = body
        self._pos = 0
        self.will_close = will_close

    def getheaders(self):
        return list(self._headers)

    def read(self, n: int = -1) -> bytes:
        if n < 0:
            chunk = self._body[self._pos :]
            self._pos = len(self._body)
            return chunk
        chunk = self._body[self._pos : self._pos + n]
        self._pos += len(chunk)
        return chunk


class TestSubprocessUtils(unittest.TestCase):
    def test_stdin_stdout_cp866_decode_and_raw_bytes(self):
        sample = "Привет из subprocess"
        py_code = (
            "import sys; data = sys.stdin.buffer.read(); "
            f"sys.stdout.buffer.write(data + b'|' + {sample!r}.encode('cp866'))"
        )
        res_txt = run_cancellable_process(
            [sys.executable, "-c", py_code],
            stdin_bytes=b"hello",
            decode_output=True,
            timeout=10,
        )
        self.assertEqual(res_txt.returncode, 0)
        self.assertIn("hello|", res_txt.stdout)
        self.assertIn(sample, res_txt.stdout)
        self.assertNotIn("\ufffd", res_txt.stdout)

        res_raw = run_cancellable_process(
            [sys.executable, "-c", py_code],
            stdin_bytes=b"raw",
            decode_output=False,
            timeout=10,
        )
        self.assertIsInstance(res_raw.stdout, bytes)
        self.assertTrue(res_raw.stdout.startswith(b"raw|"))

    def test_on_output_line_streams_lines(self):
        lines: list[str] = []
        res = run_cancellable_process(
            [sys.executable, "-c", "print('line1'); print('line2')"],
            on_output_line=lines.append,
            timeout=10,
        )
        self.assertEqual(res.returncode, 0)
        self.assertEqual(lines, ["line1", "line2"])

    def test_cancel_event_raises_custom_exception(self):
        cancel_ev = threading.Event()
        timer = threading.Timer(0.1, cancel_ev.set)
        timer.start()
        try:
            with self.assertRaises(_CustomCancelError):
                run_cancellable_process(
                    [sys.executable, "-c", "import time; time.sleep(10)"],
                    cancel_event=cancel_ev,
                    cancel_exc=_CustomCancelError,
                    cancel_message="stopped",
                    timeout=10,
                )
        finally:
            timer.cancel()

    def test_timeout_raises_timeout_expired(self):
        with self.assertRaises(subprocess.TimeoutExpired):
            run_cancellable_process(
                [sys.executable, "-c", "import time; time.sleep(10)"],
                timeout=0.15,
            )

    def test_on_poll_abort_terminates_process(self):
        calls = [0]

        def _poll():
            calls[0] += 1
            if calls[0] >= 2:
                raise _CustomPollAbortError("limit exceeded")

        with self.assertRaises(_CustomPollAbortError):
            run_cancellable_process(
                [sys.executable, "-c", "import time; time.sleep(10)"],
                on_poll=_poll,
                poll_interval=0.02,
                timeout=10,
            )


class TestHttpTransport(unittest.TestCase):
    def test_pool_reuses_connection_and_retries_on_remote_disconnected(self):
        created: list[object] = []
        fail_first_reused = [True]

        class _FakeConn:
            def __init__(self, host, port=80, timeout=30.0, allow_private=False):
                self.host = host
                self.port = port
                self.timeout = timeout
                self.allow_private = allow_private
                self.sock = _FakeSock()
                self.closed = False
                self.call_count = 0
                created.append(self)

            def request(self, method, target, body=None, headers=None):
                self.call_count += 1
                if self.call_count == 2 and fail_first_reused[0]:
                    fail_first_reused[0] = False
                    raise http.client.RemoteDisconnected("stale keep-alive")

            def getresponse(self):
                return _FakeResp(status=200, body=b"pong")

            def close(self):
                self.closed = True
                self.sock = None

        url1 = urllib.parse.urlunsplit(("http", "127.0.0.1:8080", "/ping", "", ""))
        url2 = urllib.parse.urlunsplit(("http", "127.0.0.1:8080", "/ping2", "", ""))
        pool = PinnedKeepAlivePool(http_conn_cls_getter=lambda: _FakeConn)
        try:
            st1, _h1, b1 = pooled_http_request(
                pool,
                url1,
                allow_private=True,
                require_https=False,
                max_redirects=0,
            )
            self.assertEqual((st1, b1), (200, b"pong"))
            self.assertEqual(len(created), 1)

            st2, _h2, b2 = pooled_http_request(
                pool,
                url2,
                allow_private=True,
                require_https=False,
                max_redirects=0,
            )
            self.assertEqual((st2, b2), (200, b"pong"))
            self.assertEqual(len(created), 2)
        finally:
            pool.close_all()

    def test_redirect_policy_and_sensitive_header_stripping(self):
        sent_headers_by_host: list[tuple[str, dict[str, str]]] = []
        start_url = urllib.parse.urlunsplit(("https", "a.example", "/start", "", ""))
        final_url = urllib.parse.urlunsplit(("https", "b.example", "/final", "", ""))

        class _RedirectConn:
            def __init__(self, host, port=443, timeout=30.0, context=None, allow_private=False):
                self.host = host
                self.port = port
                self.timeout = timeout
                self.sock = _FakeSock()

            def request(self, method, target, body=None, headers=None):
                sent_headers_by_host.append((self.host, dict(headers or {})))

            def getresponse(self):
                if self.host == "a.example":
                    return _FakeResp(
                        status=302,
                        headers={"Location": final_url},
                        body=b"",
                    )
                return _FakeResp(status=200, body=b"done")

            def close(self):
                self.sock = None

        pool = PinnedKeepAlivePool(https_conn_cls_getter=lambda: _RedirectConn)
        try:
            with mock.patch("core.http_transport.is_allowed_network_target", return_value=True):
                with self.assertRaises(HttpTransportError) as ctx:
                    pooled_http_request(
                        pool,
                        start_url,
                        headers={"Authorization": "Bearer secret"},
                        require_https=True,
                        max_redirects=0,
                        allow_private=False,
                    )
                self.assertEqual(ctx.exception.status_code, 302)

                sent_headers_by_host.clear()
                st, _hdrs, body = pooled_http_request(
                    pool,
                    start_url,
                    headers={"Authorization": "Bearer secret", "X-Trace": "1"},
                    require_https=True,
                    max_redirects=2,
                    allow_private=False,
                )
                self.assertEqual((st, body), (200, b"done"))
                self.assertEqual(len(sent_headers_by_host), 2)
                self.assertIn("Authorization", sent_headers_by_host[0][1])
                self.assertNotIn("Authorization", sent_headers_by_host[1][1])
                self.assertEqual(sent_headers_by_host[1][1].get("X-Trace"), "1")
        finally:
            pool.close_all()

    def test_pinned_http_session_stream_file_and_cancel(self):
        sent_bytes = bytearray()

        class _StreamConn:
            def __init__(self, host, port=80, timeout=30.0, allow_private=False):
                self.sock = _FakeSock()

            def putrequest(self, method, target):
                pass

            def putheader(self, k, v):
                pass

            def endheaders(self):
                pass

            def send(self, data: bytes):
                sent_bytes.extend(data)

            def getresponse(self):
                return _FakeResp(status=201, reason="Created", body=b"")

            def close(self):
                self.sock = None

        base_url = urllib.parse.urlunsplit(("http", "127.0.0.1:8080", "/dav", "", ""))
        file_url = urllib.parse.urlunsplit(("http", "127.0.0.1:8080", "/dav/sample.bin", "", ""))
        with tempfile.TemporaryDirectory() as td:
            fp = os.path.join(td, "sample.bin")
            with open(fp, "wb") as fh:
                fh.write(b"BODYDATA")

            with PinnedHttpSession(
                base_url,
                http_conn_cls_getter=lambda: _StreamConn,
                cancel_exc=_CustomCancelError,
            ) as sess:
                status, _reason, _hdrs = sess.stream_file(
                    "PUT",
                    file_url,
                    headers={},
                    filepath=fp,
                    file_size=8,
                    prefix=b"PRE-",
                    suffix=b"-SUF",
                )
                self.assertEqual(status, 201)
                self.assertEqual(bytes(sent_bytes), b"PRE-BODYDATA-SUF")

                cancel_ev = threading.Event()
                cancel_ev.set()
                with self.assertRaises(_CustomCancelError):
                    sess.stream_file(
                        "PUT",
                        file_url,
                        headers={},
                        filepath=fp,
                        file_size=8,
                        cancel_event=cancel_ev,
                    )


class TestLanServerConvertSnapshot(unittest.TestCase):
    def test_convert_snapshot_on_the_fly_caches_result(self):
        with tempfile.TemporaryDirectory() as td:
            fake_bin = os.path.join(td, "fb2cng")
            with open(fake_bin, "wb") as fh:
                fh.write(b"bin")
            calls: list[str] = []

            def _fake_convert(_cmd, _cfg, _base, _snap, dest_dir, fmt, _style, **_kw):
                import zipfile

                calls.append(fmt)
                out_fp = os.path.join(dest_dir, "book.epub")
                with zipfile.ZipFile(out_fp, "w") as zf:
                    zf.writestr("mimetype", b"application/epub+zip")
                    zf.writestr("META-INF/container.xml", b"<container/>")
                return [out_fp]

            srv = LanDeliveryServer(
                convert_context_provider=lambda: {
                    "fbc_cmd": fake_bin,
                    "fbc_config": "",
                    "base_dir": td,
                    "title_style_params": {},
                }
            )
            srv._cache = _LanConversionCache()
            try:
                with mock.patch("core.lan_server.convert_book_file", side_effect=_fake_convert):
                    p1 = srv._convert_snapshot_on_the_fly({"path": "a.fb2"}, "k1", "epub3")
                    p2 = srv._convert_snapshot_on_the_fly({"path": "a.fb2"}, "k1", "epub3")
                self.assertEqual(p1, p2)
                self.assertTrue(os.path.isfile(p1))
                self.assertEqual(calls, ["epub3"])
            finally:
                srv._cache.cleanup()


if __name__ == "__main__":
    unittest.main()
