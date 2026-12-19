"""Регрессионные тесты BLK1-07: ограничение буфера stderr в PiperSession и закрытие UDP-сокета при OSError."""

from __future__ import annotations

import collections
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from core.ai.tts_engines import PiperSession
from core.network_delivery import KOREADER_DISCOVERY_PORTS, _start_koreader_udp_beacon


class TestBlk107PiperDequeAndUdpSocket(unittest.TestCase):
    def test_piper_session_stderr_chunks_is_bounded_deque(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            model_path = Path(tmp) / "voice.onnx"
            model_path.write_bytes(b"fake-onnx")
            session = PiperSession(model_path, piper_bin="/usr/bin/true")
            self.assertIsInstance(session._stderr_chunks, collections.deque)
            self.assertEqual(session._stderr_chunks.maxlen, 64)

            for i in range(200):
                session._stderr_chunks.append(f"err-{i}\n".encode())

            self.assertEqual(len(session._stderr_chunks), 64)
            self.assertEqual(session._stderr_chunks[0], b"err-136\n")
            self.assertEqual(session._stderr_chunks[-1], b"err-199\n")

    def test_koreader_udp_beacon_closes_socket_on_bind_oserror(self) -> None:
        created_sockets: list[MagicMock] = []

        def _fake_socket(*_args, **_kwargs):
            sock = MagicMock()
            sock.bind.side_effect = OSError("Address already in use")
            created_sockets.append(sock)
            return sock

        stop_ev = threading.Event()
        with patch("core.network_delivery.socket.socket", side_effect=_fake_socket):
            result = _start_koreader_udp_beacon(9090, stop_ev)

        self.assertEqual(result, [])
        self.assertEqual(len(created_sockets), len(KOREADER_DISCOVERY_PORTS))
        for sock in created_sockets:
            sock.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
