"""Регрессионные тесты безопасности генерации AI-обложек (F-15, F-21)."""

from __future__ import annotations

import io
import unittest
from unittest import mock

from PIL import Image

from core.cover_ai import (
    DEFAULT_COVER_AI_TTL_SEC,
    MAX_AI_IMAGE_PIXELS,
    CoverAiError,
    _validate_and_normalize_png,
)


def _make_png_bytes(width: int, height: int) -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", (width, height), color=(12, 34, 56))
    img.save(buf, format="PNG")
    return buf.getvalue()


class TestCoverAiSecurity(unittest.TestCase):
    def test_rejects_oversized_image_without_mutating_global_max_image_pixels(self):
        raw_png = _make_png_bytes(100, 100)  # 10 000 px
        sentinel = 123_456_789
        prev = Image.MAX_IMAGE_PIXELS
        Image.MAX_IMAGE_PIXELS = sentinel
        try:
            with mock.patch("core.cover_ai.backends.MAX_AI_IMAGE_PIXELS", 5000):
                with self.assertRaises(CoverAiError):
                    _validate_and_normalize_png(raw_png)
            self.assertEqual(Image.MAX_IMAGE_PIXELS, sentinel)

            # Нормальное изображение проходит и тоже не меняет глобальный лимит
            normalized = _validate_and_normalize_png(raw_png)
            self.assertTrue(normalized.startswith(b"\x89PNG\r\n\x1a\n"))
            self.assertEqual(Image.MAX_IMAGE_PIXELS, sentinel)
        finally:
            Image.MAX_IMAGE_PIXELS = prev

    def test_cover_ai_has_finite_default_ttl(self):
        self.assertGreater(DEFAULT_COVER_AI_TTL_SEC, 0)
        self.assertEqual(DEFAULT_COVER_AI_TTL_SEC, 30 * 24 * 3600)
        self.assertGreater(MAX_AI_IMAGE_PIXELS, 0)

    def test_comfyui_ws_pins_validated_ip_and_verifies_accept_header(self):
        import base64
        import hashlib

        from core.cover_ai.comfyui import _ComfyUiWsClient

        class _FakeWsSocket:
            def __init__(self, *, valid_accept: bool):
                self._valid_accept = valid_accept
                self._sent = b""
                self._resp = b""
                self.closed = False

            def settimeout(self, _t):
                pass

            def sendall(self, data: bytes):
                self._sent += data
                ws_key = ""
                for line in self._sent.decode("ascii", errors="replace").split("\r\n"):
                    if line.lower().startswith("sec-websocket-key:"):
                        ws_key = line.split(":", 1)[1].strip()
                accept = base64.b64encode(
                    hashlib.sha1((ws_key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()
                ).decode("ascii")
                if not self._valid_accept:
                    accept = "INVALID_ACCEPT_TOKEN=="
                self._resp = (
                    f"HTTP/1.1 101 Switching Protocols\r\n"
                    f"Upgrade: websocket\r\n"
                    f"Connection: Upgrade\r\n"
                    f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
                ).encode("ascii")

            def recv(self, n: int) -> bytes:
                out, self._resp = self._resp[:n], self._resp[n:]
                return out

            def close(self):
                self.closed = True

        # 1. Валидный handshake: сокет подключается по pinned IP, а не по имени хоста
        good_sock = _FakeWsSocket(valid_accept=True)
        with (
            mock.patch("core.cover_ai.comfyui.is_allowed_network_target", return_value=True),
            mock.patch("core.cover_ai.comfyui._resolve_and_validate_ip", return_value="127.0.0.1"),
            mock.patch("core.cover_ai.comfyui.socket.create_connection", return_value=good_sock) as mock_conn,
        ):
            ws = _ComfyUiWsClient.connect("http://comfy.local:8188", "cid1", allow_local=True)
            self.assertIsNotNone(ws)
            self.assertEqual(mock_conn.call_args.args[0], ("127.0.0.1", 8188))
            self.assertIn(b"Host: comfy.local:8188\r\n", good_sock._sent)
            ws.close()

        # 2. Неверный Sec-WebSocket-Accept отклоняется, сокет закрывается
        bad_sock = _FakeWsSocket(valid_accept=False)
        with (
            mock.patch("core.cover_ai.comfyui.is_allowed_network_target", return_value=True),
            mock.patch("core.cover_ai.comfyui._resolve_and_validate_ip", return_value="127.0.0.1"),
            mock.patch("core.cover_ai.comfyui.socket.create_connection", return_value=bad_sock),
        ):
            ws_bad = _ComfyUiWsClient.connect("http://comfy.local:8188", "cid2", allow_local=True)
            self.assertIsNone(ws_bad)
            self.assertTrue(bad_sock.closed)


if __name__ == "__main__":
    unittest.main()
