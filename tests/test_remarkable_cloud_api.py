import io
import os
import tempfile
import threading
import unittest
import urllib.error
from unittest.mock import patch

import core.remarkable.cloud_api as rm_cloud
import core.remarkable_driver as rm_facade
from core.fb2_processor import ConversionCancelledError
from core.mtp import MtpCancelledError

_HTTPS_EXAMPLE = "https://example.com"
_HTTP_EXAMPLE = "http://example.com"


def _patch_safe_urlopen(**kwargs):
    return patch.object(rm_facade, "safe_urlopen", **kwargs)


class _FakeResponse:
    def __init__(self, body: bytes = b"ok", status: int = 200):
        self._buf = io.BytesIO(body)
        self.status = status

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


class TestRemarkableUsbWebAndCloud(unittest.TestCase):
    def test_sync_usb_web_dry_run_and_live_upload(self):
        with tempfile.TemporaryDirectory() as td:
            book = os.path.join(td, "book.epub")
            with open(book, "wb") as fh:
                fh.write(b"EPUB-DATA")

            res_dry = rm_cloud.sync_to_remarkable_usb_web([book], dry_run=True)
            self.assertTrue(res_dry["dry_run"])
            self.assertEqual(res_dry["copied"], ["book.epub"])

            seen_urls = []

            def _fake_open(req, **_kwargs):
                seen_urls.append(req.full_url)
                return _FakeResponse(b"uploaded", status=200)

            with _patch_safe_urlopen(side_effect=_fake_open):
                res = rm_cloud.sync_to_remarkable_usb_web([book], host=rm_cloud.REMARKABLE_DEFAULT_HOST, port=80)
            self.assertEqual(res["copied"], ["book.epub"])
            self.assertEqual(seen_urls, [f"http://{rm_cloud.REMARKABLE_DEFAULT_HOST}/upload"])

    def test_sync_usb_web_errors_and_cancellation(self):
        with tempfile.TemporaryDirectory() as td:
            book = os.path.join(td, "book.pdf")
            with open(book, "wb") as fh:
                fh.write(b"%PDF-1.4")

            with self.assertRaises(ValueError):
                rm_cloud.sync_to_remarkable_usb_web([book], port=70000)

            ev = threading.Event()
            ev.set()
            with self.assertRaises(ConversionCancelledError):
                rm_cloud.sync_to_remarkable_usb_web([book], cancel_event=ev)

            with _patch_safe_urlopen(return_value=_FakeResponse(b"err", status=500)):
                with self.assertRaises(RuntimeError):
                    rm_cloud.sync_to_remarkable_usb_web([book])

            with _patch_safe_urlopen(side_effect=urllib.error.URLError("refused")):
                with self.assertRaises(RuntimeError):
                    rm_cloud.sync_to_remarkable_usb_web([book])

    def test_register_cloud_device_validation_and_success(self):
        with self.assertRaises(ValueError):
            rm_cloud.register_remarkable_cloud_device("abcd1234", auth_url=_HTTP_EXAMPLE)
        with self.assertRaises(ValueError):
            rm_cloud.register_remarkable_cloud_device("bad!", auth_url=_HTTPS_EXAMPLE)

        with _patch_safe_urlopen(return_value=_FakeResponse(b"dev-token-123")):
            tok = rm_cloud.register_remarkable_cloud_device("abcd1234", auth_url=_HTTPS_EXAMPLE)
        self.assertEqual(tok, "dev-token-123")

        with _patch_safe_urlopen(return_value=_FakeResponse(b"")):
            with self.assertRaises(RuntimeError):
                rm_cloud.register_remarkable_cloud_device("abcd1234", auth_url=_HTTPS_EXAMPLE)

    def test_sync_to_remarkable_cloud_upload_and_errors(self):
        with tempfile.TemporaryDirectory() as td:
            book = os.path.join(td, "novel.epub")
            with open(book, "wb") as fh:
                fh.write(b"EPUB-CONTENT")

            with self.assertRaises(RuntimeError):
                rm_cloud.sync_to_remarkable_cloud([book], device_token="", auth_url=_HTTPS_EXAMPLE)

            res_dry = rm_cloud.sync_to_remarkable_cloud([book], device_token="tok", dry_run=True)
            self.assertEqual(res_dry["copied"], ["novel.epub"])

            calls = []

            def _fake_open(req, **_kwargs):
                calls.append((req.full_url, dict(req.header_items())))
                if req.full_url.endswith("/token/json/2/user/new"):
                    return _FakeResponse(b"user-jwt-xyz", status=200)
                return _FakeResponse(b"ok", status=200)

            with _patch_safe_urlopen(side_effect=_fake_open):
                res = rm_cloud.sync_to_remarkable_cloud(
                    [book],
                    device_token="dev-tok",
                    auth_url=_HTTPS_EXAMPLE,
                    sync_url=_HTTPS_EXAMPLE,
                )
            self.assertEqual(res["copied"], ["novel.epub"])
            self.assertEqual(len(calls), 2)
            self.assertEqual(calls[1][0], f"{_HTTPS_EXAMPLE}/doc/v2/files")
            headers_low = {k.lower(): v for k, v in calls[1][1].items()}
            self.assertEqual(headers_low["authorization"], "Bearer user-jwt-xyz")
            self.assertIn("rm-meta", headers_low)
            self.assertIn("x-fbc-sha256", headers_low)

    def test_sync_books_dispatcher_and_connection_test(self):
        with tempfile.TemporaryDirectory() as td:
            res_empty = rm_cloud.sync_books_to_remarkable(td, {})
            self.assertTrue(res_empty["no_books"])

            ok_missing, _msg = rm_cloud.test_remarkable_connection({"remarkable_transport": "cloud"})
            self.assertFalse(ok_missing)

            with _patch_safe_urlopen(return_value=_FakeResponse(b"[]", status=200)):
                ok_usb, msg_usb = rm_cloud.test_remarkable_connection({"remarkable_transport": "usb_web"})
            self.assertTrue(ok_usb)
            self.assertIn("HTTP 200", msg_usb)

    def test_download_usb_web_book_success_and_cancel(self):
        with tempfile.TemporaryDirectory() as td:
            dest = os.path.join(td, "downloaded.pdf")
            with _patch_safe_urlopen(return_value=_FakeResponse(b"%PDF-1.7\nBODY", status=200)):
                out = rm_cloud.download_remarkable_usb_web_book("doc-123", dest)
            self.assertEqual(out, os.path.abspath(dest))
            with open(dest, "rb") as fh:
                self.assertEqual(fh.read(), b"%PDF-1.7\nBODY")

            with self.assertRaises(ValueError):
                rm_cloud.download_remarkable_usb_web_book("", dest)

            ev = threading.Event()
            ev.set()
            cancel_dest = os.path.join(td, "cancelled.pdf")
            with _patch_safe_urlopen(return_value=_FakeResponse(b"data", status=200)):
                with self.assertRaises(MtpCancelledError):
                    rm_cloud.download_remarkable_usb_web_book("doc-123", cancel_dest, cancel_event=ev)
            self.assertFalse(os.path.exists(cancel_dest))


if __name__ == "__main__":
    unittest.main()
