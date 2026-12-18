import os
import smtplib
import tempfile
import unittest
from unittest.mock import patch

from core import comic_converter, email_sender


class TestEmailRetryAndPartialDelivery(unittest.TestCase):
    def _make_settings(self):
        return {
            "smtp_host": "smtp.example.com",
            "smtp_port": "465",
            "smtp_security": "ssl",
            "smtp_user": "user@example.com",
            "smtp_password": "secret",
            "email_from": "user@example.com",
            "email_to": "kindle@example.com",
        }

    def test_transient_disconnect_on_second_batch_recovers_without_duplicating_first(self):
        with tempfile.TemporaryDirectory() as td:
            f1 = os.path.join(td, "b1.epub")
            f2 = os.path.join(td, "b2.epub")
            with open(f1, "wb") as fh:
                fh.write(b"A" * 16)
            with open(f2, "wb") as fh:
                fh.write(b"B" * 16)

            sent_subjects = []
            send_calls = {"count": 0}
            connect_calls = {"count": 0}
            sleeps = []

            class _FakeSMTP:
                def __init__(self, *args, **kwargs):
                    connect_calls["count"] += 1

                def __enter__(self):
                    return self

                def __exit__(self, exc_type, exc, tb):
                    return False

                def login(self, user, pwd):
                    pass

                def send_message(self, msg):
                    send_calls["count"] += 1
                    if send_calls["count"] == 2:
                        raise smtplib.SMTPServerDisconnected("connection dropped")
                    sent_subjects.append(msg["Subject"])

            with (
                patch.object(email_sender, "split_files_into_email_batches", return_value=[[f1], [f2]]),
                patch.object(email_sender.smtplib, "SMTP_SSL", _FakeSMTP),
                patch.object(email_sender.time, "sleep", side_effect=sleeps.append),
            ):
                email_sender.send_converted_files_via_email(
                    self._make_settings(),
                    [f1, f2],
                    "Versto",
                    "3.0.0",
                )

            self.assertEqual(len(sent_subjects), 2)
            self.assertEqual(connect_calls["count"], 2)
            self.assertEqual(sleeps, [1.5])

    def test_persistent_failure_on_second_batch_raises_partial_delivery_error(self):
        with tempfile.TemporaryDirectory() as td:
            f1 = os.path.join(td, "b1.epub")
            f2 = os.path.join(td, "b2.epub")
            with open(f1, "wb") as fh:
                fh.write(b"A" * 16)
            with open(f2, "wb") as fh:
                fh.write(b"B" * 16)

            sleeps = []
            batch_attempts = {"count": 0}

            class _FakeSMTP:
                def __init__(self, *args, **kwargs):
                    pass

                def __enter__(self):
                    return self

                def __exit__(self, exc_type, exc, tb):
                    return False

                def login(self, user, pwd):
                    pass

                def send_message(self, msg):
                    batch_attempts["count"] += 1
                    if batch_attempts["count"] == 1:
                        return
                    raise smtplib.SMTPServerDisconnected("still down")

            with (
                patch.object(email_sender, "split_files_into_email_batches", return_value=[[f1], [f2]]),
                patch.object(email_sender.smtplib, "SMTP_SSL", _FakeSMTP),
                patch.object(email_sender.time, "sleep", side_effect=sleeps.append),
            ):
                with self.assertRaises(email_sender.EmailPartialDeliveryError) as ctx:
                    email_sender.send_converted_files_via_email(
                        self._make_settings(),
                        [f1, f2],
                        "Versto",
                        "3.0.0",
                    )

            self.assertEqual(ctx.exception.sent_files, [f1])
            self.assertEqual(ctx.exception.remaining_files, [f2])
            self.assertEqual(sleeps, [1.5, 3.0])

    def test_auth_error_is_not_retried(self):
        with tempfile.TemporaryDirectory() as td:
            f1 = os.path.join(td, "b1.epub")
            with open(f1, "wb") as fh:
                fh.write(b"A" * 16)

            attempts = {"count": 0}
            sleeps = []

            class _FakeSMTP:
                def __init__(self, *args, **kwargs):
                    attempts["count"] += 1

                def __enter__(self):
                    return self

                def __exit__(self, exc_type, exc, tb):
                    return False

                def login(self, user, pwd):
                    raise smtplib.SMTPAuthenticationError(535, b"Invalid credentials")

            with (
                patch.object(email_sender.smtplib, "SMTP_SSL", _FakeSMTP),
                patch.object(email_sender.time, "sleep", side_effect=sleeps.append),
            ):
                with self.assertRaises(smtplib.SMTPAuthenticationError):
                    email_sender.send_converted_files_via_email(
                        self._make_settings(),
                        [f1],
                        "Versto",
                        "3.0.0",
                    )

            self.assertEqual(attempts["count"], 1)
            self.assertEqual(sleeps, [])


class TestAtomicComicPdfBuild(unittest.TestCase):
    def test_failure_on_second_page_preserves_existing_file_and_cleans_tmp(self):
        with tempfile.TemporaryDirectory() as td:
            out_path = os.path.join(td, "comic.pdf")
            with open(out_path, "wb") as fh:
                fh.write(b"ORIGINAL-PDF-CONTENT")

            calls = {"count": 0}

            def _fake_load(img_src, mime):
                calls["count"] += 1
                if calls["count"] == 1:
                    return (b"\xff\xd8\xff\xd9", 100, 100, "/DeviceRGB")
                raise RuntimeError("corrupt page 2")

            pages = [
                (b"p1", "image/jpeg", 100, 100),
                (b"p2", "image/jpeg", 100, 100),
            ]
            with patch.object(comic_converter, "_load_page_as_pdf_jpeg", side_effect=_fake_load):
                with self.assertRaises(RuntimeError):
                    comic_converter._build_comic_pdf(pages, {"title": "Test"}, out_path)

            with open(out_path, "rb") as fh:
                self.assertEqual(fh.read(), b"ORIGINAL-PDF-CONTENT")
            leftovers = [name for name in os.listdir(td) if name.endswith(".tmp")]
            self.assertEqual(leftovers, [])


if __name__ == "__main__":
    unittest.main()
