"""Регрессионный тест мгновенной отмены SMTP-отправки (BLK1-01 / STAB-002)."""

from __future__ import annotations

import os
import socket
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from core.email_sender import EmailCancelledError, send_converted_files_via_email


class TestBlk101EmailCancel(unittest.TestCase):
    def test_cancel_interrupts_blackhole_smtp_send_fast(self) -> None:
        # Используем блокирующий socketpair как blackhole-канал (без settimeout, чтобы на macOS
        # shutdown(SHUT_RDWR) немедленно пробуждал recv(), а не ждал poll()-таймаута ядра Darwin).
        client_sock, server_sock = socket.socketpair()
        client_sock.settimeout(None)

        class _BlackholeSMTP:
            def __init__(self, *_args, **_kwargs):
                self.sock = client_sock

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                try:
                    self.sock.close()
                except OSError:
                    pass
                return False

            def ehlo(self):
                return (250, b"OK")

            def login(self, *_args):
                return (235, b"OK")

            def send_message(self, _msg):
                # Блокирующее чтение на blackhole-сокете (сервер не отвечает)
                data = self.sock.recv(1024)
                if not data:
                    raise OSError("socket closed")

        cancel_ev = threading.Event()
        timer = threading.Timer(0.1, cancel_ev.set)
        timer.daemon = True

        try:
            with tempfile.TemporaryDirectory() as td:
                book = os.path.join(td, "book.epub")
                with open(book, "wb") as fh:
                    fh.write(b"fake-epub")
                settings = {
                    "smtp_host": "127.0.0.1",
                    "smtp_port": "2525",
                    "smtp_security": "none",
                    "smtp_user": "",
                    "smtp_password": "",
                    "email_from": "sender@example.com",
                    "email_to": "reader@example.com",
                }
                t0 = time.monotonic()
                timer.start()
                with patch("core.email_sender.smtplib.SMTP", _BlackholeSMTP):
                    with self.assertRaises(EmailCancelledError):
                        send_converted_files_via_email(
                            settings,
                            [book],
                            "Versto",
                            "3.0",
                            cancel_event=cancel_ev,
                        )
                elapsed = time.monotonic() - t0
                self.assertLess(elapsed, 1.0)
        finally:
            timer.cancel()
            for s in (client_sock, server_sock):
                try:
                    s.close()
                except OSError:
                    pass


if __name__ == "__main__":
    unittest.main()
