"""Регрессионные тесты усиления безопасности BLK0-07 (SEC-004, SEC-005, SEC-006, SEC-007)."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
import urllib.parse
from unittest.mock import MagicMock, patch

from core import comic_rar
from core.css_preview import (
    _build_book_mode_preview_parts,
    _prepare_preview_style_context,
    get_default_css_ui_state,
)
from core.email_sender import send_converted_files_via_email, send_test_email
from core.logger import _redact_sensitive_text
from core.network_delivery import _warn_if_insecure_basic_auth


class TestBlk007Sec004LitresAndLogger(unittest.TestCase):
    def test_litres_nav_url_filter_allows_only_https_and_about_blank(self):
        from ui.dialogs.litres_login_dialog import LITRES_LOGIN_START_URL, _is_allowed_litres_nav_url

        self.assertTrue(_is_allowed_litres_nav_url(LITRES_LOGIN_START_URL))
        self.assertTrue(_is_allowed_litres_nav_url("about:blank"))
        self.assertTrue(_is_allowed_litres_nav_url("  ABOUT:BLANK  "))

        for bad in (
            "",
            urllib.parse.urlunsplit(("http", "www.litres.ru", "/", "", "")),
            urllib.parse.urlunsplit(("file", "", "/etc/passwd", "", "")),
            "javascript:alert(1)",
            "data:text/html,<script>alert(1)</script>",
            urllib.parse.urlunsplit(("https", "", "", "", "")),
        ):
            self.assertFalse(_is_allowed_litres_nav_url(bad), f"Must reject {bad!r}")

    def test_litres_record_captured_api_does_not_log_query_params(self):
        from ui.dialogs.litres_login_dialog import LitresLoginDialog

        dummy = MagicMock()
        dummy._seen_api_urls = set()
        dummy._captured_requests = []
        api_url = urllib.parse.urlunsplit(
            ("https", "api.litres.ru", "/foundation/api/users/me", "sid=SUPER_SECRET_SID&foo=bar", "")
        )

        with patch("ui.dialogs.litres_login_dialog.logger.info") as mock_info:
            LitresLoginDialog._record_captured_api(
                dummy,
                [{"method": "GET", "url": api_url}],
            )

        mock_info.assert_called_once()
        logged = mock_info.call_args[0][0] % mock_info.call_args[0][1:]
        self.assertIn("GET", logged)
        self.assertIn("/foundation/api/users/me", logged)
        self.assertNotIn("SUPER_SECRET_SID", logged)
        self.assertNotIn("foo=bar", logged)

    def test_logger_redacts_sid_secret_without_false_positive(self):
        masked = _redact_sensitive_text("GET /api?sid=my_secret_sid_123&ok=1")
        self.assertIn("sid=[REDACTED]", masked)
        self.assertNotIn("my_secret_sid_123", masked)

        masked_colon = _redact_sensitive_text("Header SID: abc987xyz")
        self.assertIn("SID: [REDACTED]", masked_colon)
        self.assertNotIn("abc987xyz", masked_colon)

        benign = _redact_sensitive_text("beside=123")
        self.assertEqual(benign, "beside=123")


class TestBlk007Sec005CleartextAuth(unittest.TestCase):
    def _smtp_settings(self, **overrides):
        base = {
            "smtp_host": "smtp.example.com",
            "smtp_port": "25",
            "smtp_security": "none",
            "smtp_user": "user@example.com",
            "smtp_password": "secret",
            "email_from": "user@example.com",
            "email_to": "reader@example.com",
        }
        base.update(overrides)
        return base

    def test_smtp_none_with_auth_blocked_by_default_and_allowed_with_opt_in(self):
        with tempfile.TemporaryDirectory() as td:
            fp = os.path.join(td, "book.epub")
            with open(fp, "wb") as fh:
                fh.write(b"data")

            with patch("core.email_sender.smtplib.SMTP") as mock_smtp:
                with self.assertRaises(ValueError):
                    send_converted_files_via_email(self._smtp_settings(), [fp], "Versto", "3.0")
                with self.assertRaises(ValueError):
                    send_test_email(self._smtp_settings(), "Versto", "3.0")
                mock_smtp.assert_not_called()

            mock_srv = MagicMock()
            with patch("core.email_sender.smtplib.SMTP") as mock_smtp, patch(
                "core.email_sender.logger.warning"
            ) as mock_warn:
                mock_smtp.return_value.__enter__.return_value = mock_srv
                send_converted_files_via_email(
                    self._smtp_settings(allow_insecure_smtp_auth=True),
                    [fp],
                    "Versto",
                    "3.0",
                )
            mock_srv.login.assert_called_once_with("user@example.com", "secret")
            mock_warn.assert_called_once()

    def test_http_basic_auth_blocks_public_hosts_and_allows_lan(self):
        pub_host_url = urllib.parse.urlunsplit(("http", "alice:pass@public.example.invalid", "/dav/", "", ""))
        pub_ip_url = urllib.parse.urlunsplit(("http", "93.184.216.34", "/dav/", "", ""))
        with self.assertRaises(ValueError):
            _warn_if_insecure_basic_auth(pub_host_url, "WebDAV")
        with self.assertRaises(ValueError):
            _warn_if_insecure_basic_auth(pub_ip_url, "WebDAV")

        for local_netloc in (
            "192.168.1.50:5005",
            "10.0.0.5",
            "127.0.0.1:8080",
            "localhost:8080",
            "nas.local",
            "nas.lan",
        ):
            local_url = urllib.parse.urlunsplit(("http", local_netloc, "/dav/", "", ""))
            with patch("core.network_delivery.logger.warning") as mock_warn:
                _warn_if_insecure_basic_auth(local_url, "WebDAV")
            mock_warn.assert_called_once()

        https_url = urllib.parse.urlunsplit(("https", "public.example.invalid", "/dav/", "", ""))
        with patch("core.network_delivery.logger.warning") as mock_warn:
            _warn_if_insecure_basic_auth(https_url, "WebDAV")
        mock_warn.assert_not_called()


class TestBlk007Sec006CbrSecurity(unittest.TestCase):
    def test_7z_slt_hard_link_detected_and_rejected(self):
        slt_output = (
            "----------\n"
            "Path = page01.jpg\n"
            "Size = 1024\n"
            "Folder = -\n"
            "Hard Link = /etc/passwd\n\n"
        )
        entries = comic_rar._parse_7z_slt_entries(slt_output)
        self.assertEqual(len(entries), 1)
        self.assertTrue(entries[0][2])

        with self.assertRaises(comic_rar.CbrSecurityError):
            comic_rar._validate_parsed_rar_entries(
                entries,
                max_entries=100,
                max_entry_bytes=1024 * 1024,
                max_total_bytes=10 * 1024 * 1024,
            )

    def test_subprocess_aborts_immediately_when_extract_dir_exceeds_limit(self):
        with tempfile.TemporaryDirectory() as td:
            script = (
                "import os, time; "
                "p = os.path.join(os.sys.argv[1], 'bomb.bin'); "
                "f = open(p, 'wb'); "
                "f.write(b'A' * 65536); f.flush(); "
                "time.sleep(10)"
            )
            with self.assertRaises(comic_rar.CbrSecurityError):
                comic_rar._run_subprocess_cancellable(
                    [sys.executable, "-c", script, td],
                    timeout=10,
                    monitor_dir=td,
                    max_dir_bytes=1024,
                    monitor_interval=0.05,
                )


class TestBlk007Sec007PreviewCoverDataUri(unittest.TestCase):
    def _ctx(self):
        return _prepare_preview_style_context(
            get_default_css_ui_state(),
            {},
            "",
            rich_html=True,
            grayscale=False,
        )

    def test_svg_and_remote_cover_uri_fallback_to_placeholder(self):
        ctx = self._ctx()
        remote_url = urllib.parse.urlunsplit(("https", "tracker.example.invalid", "/cover.png", "", ""))
        for bad_uri in (
            "data:image/svg+xml;base64,PHN2ZyBvbmxvYWQ9YWxlcnQoMSk+PC9zdmc+",
            remote_url,
            "javascript:alert(1)",
            "data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg==",
        ):
            _rt, cover_html, _rp, _bp, _ex = _build_book_mode_preview_parts(
                {"title": "Book", "author": "Author", "cover_data_uri": bad_uri, "blocks": []},
                ctx,
                dropcaps_enable=False,
            )
            self.assertNotIn("book-cover-img", cover_html, f"Must reject {bad_uri!r}")
            self.assertIn("cover-placeholder", cover_html)

    def test_valid_raster_cover_data_uri_renders_img(self):
        ctx = self._ctx()
        png_uri = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
        _rt, cover_html, _rp, _bp, _ex = _build_book_mode_preview_parts(
            {"title": "Book", "author": "Author", "cover_data_uri": png_uri, "blocks": []},
            ctx,
            dropcaps_enable=False,
        )
        self.assertIn('class="book-cover-img"', cover_html)
        self.assertIn("data:image/png;base64,", cover_html)


if __name__ == "__main__":
    unittest.main()
