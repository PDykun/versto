"""Регрессионные тесты производительности WebDAV и KOReader HTTP Push (BLK3-06 / PERF-008)."""

from __future__ import annotations

import hashlib
import http.client
import io
import os
import tempfile
import unittest
from unittest.mock import patch

from core import network_delivery as nd


def _make_url(scheme: str, netloc: str, path: str) -> str:
    return f"{scheme}://{netloc}{path}"


class _FakeHttpResp:
    def __init__(self, status: int, body: bytes = b"", headers: list[tuple[str, str]] | None = None):
        self.status = status
        self.reason = "OK" if status < 400 else "ERR"
        self._buf = io.BytesIO(body)
        self._headers = list(headers or [("Connection", "keep-alive")])
        self.will_close = False

    def getheaders(self) -> list[tuple[str, str]]:
        return list(self._headers)

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)


class TestBlk306NetworkDeliveryPerf(unittest.TestCase):
    def test_webdav_uses_single_propfind_keepalive_and_streams_5mb_in_64kb_chunks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            existing_path = os.path.join(tmp, "existing.epub")
            with open(existing_path, "wb") as fh:
                fh.write(b"E" * 1024)

            large_data = os.urandom(5 * 1024 * 1024)
            large_sha = hashlib.sha256(large_data).hexdigest()
            large_path = os.path.join(tmp, "large.epub")
            with open(large_path, "wb") as fh:
                fh.write(large_data)

            created_conns = 0
            methods_seen: list[str] = []
            put_chunks: list[int] = []
            put_received = bytearray()
            put_content_length: list[int] = []

            propfind_xml = (
                b'<?xml version="1.0" encoding="utf-8"?>'
                b'<d:multistatus xmlns:d="DAV:">'
                b"<d:response><d:href>/dav/Books/</d:href></d:response>"
                b"<d:response><d:href>/dav/Books/existing.epub</d:href>"
                b"<d:propstat><d:prop><d:getcontentlength>1024</d:getcontentlength></d:prop></d:propstat>"
                b"</d:response>"
                b"</d:multistatus>"
            )

            class _FakeConn:
                def __init__(self, host, port=None, timeout=None, allow_private=False):
                    nonlocal created_conns
                    created_conns += 1
                    self.sock = object()
                    self._last_method = ""
                    self._headers: dict[str, str] = {}

                def request(self, method, target, body=None, headers=None):
                    self._last_method = method
                    methods_seen.append(method)

                def putrequest(self, method, target):
                    self._last_method = method
                    self._headers = {}
                    methods_seen.append(method)

                def putheader(self, k, v):
                    self._headers[k.lower()] = v

                def endheaders(self):
                    if "content-length" in self._headers:
                        put_content_length.append(int(self._headers["content-length"]))

                def send(self, data: bytes):
                    put_chunks.append(len(data))
                    put_received.extend(data)

                def getresponse(self):
                    if self._last_method == "PROPFIND":
                        return _FakeHttpResp(207, propfind_xml)
                    if self._last_method == "PUT":
                        return _FakeHttpResp(201, b"")
                    return _FakeHttpResp(200, b"")

                def close(self):
                    self.sock = None

            dav_url = _make_url("http", "127.0.0.1:8080", "/dav/Books")
            with (
                patch.object(nd, "is_allowed_network_target", return_value=True),
                patch.object(nd, "_PinnedIPHTTPConnection", _FakeConn),
            ):
                res = nd.sync_books_to_webdav(tmp, dav_url)

        self.assertEqual(res["skipped"], ["existing.epub"])
        self.assertEqual(res["copied"], ["large.epub"])
        self.assertEqual(created_conns, 1)
        self.assertEqual(methods_seen.count("PROPFIND"), 1)
        self.assertEqual(methods_seen.count("HEAD"), 0)
        self.assertEqual(methods_seen.count("PUT"), 1)
        self.assertEqual(put_content_length, [len(large_data)])
        self.assertGreater(len(put_chunks), 10)
        self.assertTrue(all(sz <= nd._STREAM_CHUNK_BYTES for sz in put_chunks))
        self.assertEqual(hashlib.sha256(bytes(put_received)).hexdigest(), large_sha)

    def test_webdav_propfind_405_falls_back_to_head_and_reconnects_on_remote_disconnected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for name, content in (("a.epub", b"12345"), ("b.epub", b"abcdef")):
                with open(os.path.join(tmp, name), "wb") as fh:
                    fh.write(content)

            created_conns = 0
            methods_seen: list[str] = []
            dropped_once = False

            class _FallbackConn:
                def __init__(self, host, port=None, timeout=None, allow_private=False):
                    nonlocal created_conns
                    created_conns += 1
                    self.sock = object()
                    self._last_method = ""
                    self._last_target = ""

                def request(self, method, target, body=None, headers=None):
                    self._last_method = method
                    self._last_target = target
                    methods_seen.append(method)

                def putrequest(self, method, target):
                    self._last_method = method
                    self._last_target = target
                    methods_seen.append(method)

                def putheader(self, k, v):
                    return

                def endheaders(self):
                    return

                def send(self, data: bytes):
                    return

                def getresponse(self):
                    nonlocal dropped_once
                    if self._last_method == "PROPFIND":
                        return _FakeHttpResp(405, b"Method Not Allowed")
                    if self._last_method == "HEAD":
                        if self._last_target.endswith("/a.epub"):
                            return _FakeHttpResp(200, b"", headers=[("Content-Length", "5"), ("Connection", "keep-alive")])
                        return _FakeHttpResp(404, b"")
                    if self._last_method == "PUT" and not dropped_once:
                        dropped_once = True
                        raise http.client.RemoteDisconnected("peer closed socket")
                    return _FakeHttpResp(201, b"")

                def close(self):
                    self.sock = None

            dav_url = _make_url("http", "127.0.0.1:8080", "/dav/Books")
            with (
                patch.object(nd, "is_allowed_network_target", return_value=True),
                patch.object(nd, "_PinnedIPHTTPConnection", _FallbackConn),
            ):
                res = nd.sync_books_to_webdav(tmp, dav_url)

        self.assertEqual(res["skipped"], ["a.epub"])
        self.assertEqual(res["copied"], ["b.epub"])
        self.assertEqual(methods_seen.count("PROPFIND"), 1)
        self.assertEqual(methods_seen.count("HEAD"), 2)
        self.assertEqual(created_conns, 2)  # 1 исходное + 1 переподключение после RemoteDisconnected

    def test_koreader_http_push_streams_multipart_5mb_with_exact_content_length_and_sha256(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data = os.urandom(5 * 1024 * 1024)
            expected_sha = hashlib.sha256(data).hexdigest()
            book = os.path.join(tmp, "big.epub")
            with open(book, "wb") as fh:
                fh.write(data)

            sent_chunks: list[int] = []
            received = bytearray()
            content_lengths: list[int] = []
            content_types: list[str] = []

            class _FakePostConn:
                def __init__(self, host, port=None, timeout=None, allow_private=False):
                    self.sock = object()
                    self._headers: dict[str, str] = {}

                def putrequest(self, method, target):
                    self._headers = {}

                def putheader(self, k, v):
                    self._headers[k.lower()] = v

                def endheaders(self):
                    content_lengths.append(int(self._headers["content-length"]))
                    content_types.append(self._headers["content-type"])

                def send(self, chunk: bytes):
                    sent_chunks.append(len(chunk))
                    received.extend(chunk)

                def getresponse(self):
                    return _FakeHttpResp(200, b"OK")

                def close(self):
                    self.sock = None

            push_url = _make_url("http", "127.0.0.1:8085", "/upload")
            with (
                patch.object(nd, "is_allowed_network_target", return_value=True),
                patch.object(nd, "_PinnedIPHTTPConnection", _FakePostConn),
            ):
                res = nd._sync_koreader_http_push([book], push_url)

        self.assertEqual(res["copied"], ["big.epub"])
        self.assertEqual(content_lengths, [len(received)])
        self.assertTrue(all(sz <= nd._STREAM_CHUNK_BYTES for sz in sent_chunks))
        # Извлекаем тело файла между заголовком multipart (\r\n\r\n) и завершающим boundary
        raw = bytes(received)
        header_end = raw.index(b"\r\n\r\n") + 4
        boundary = content_types[0].split("boundary=", 1)[1].encode("ascii")
        tail_marker = b"\r\n--" + boundary + b"--\r\n"
        self.assertTrue(raw.endswith(tail_marker))
        extracted = raw[header_end : -len(tail_marker)]
        self.assertEqual(hashlib.sha256(extracted).hexdigest(), expected_sha)


if __name__ == "__main__":
    unittest.main()
