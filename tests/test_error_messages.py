"""Тесты централизованного форматирования ошибок core/error_messages.py и паритета локализаций."""

import errno
import json
import os
import smtplib
import sqlite3
import ssl
import unittest
import urllib.error

from core.error_messages import format_user_error
from core.i18n import LOCALE, init_locale, tr

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOCALES_DIR = os.path.join(REPO_ROOT, "locales")


def _flatten_keys(obj, prefix=""):
    keys = set()
    for k, v in obj.items():
        if k.startswith("_"):
            continue
        full = f"{prefix}.{k}" if prefix else k
        if isinstance(v, dict):
            keys.update(_flatten_keys(v, full))
        else:
            keys.add(full)
    return keys


class TestErrorMessages(unittest.TestCase):
    def setUp(self):
        self._orig_locales_dir = LOCALE.locales_dir
        self._orig_bundled_dir = LOCALE.bundled_dir
        self._orig_lang = LOCALE.lang_code
        init_locale(LOCALES_DIR, LOCALES_DIR)
        LOCALE.set_language("en")

    def tearDown(self):
        init_locale(self._orig_locales_dir, self._orig_bundled_dir)
        LOCALE.set_language(self._orig_lang or "ru")

    def test_eaddrinuse_mapped(self):
        exc = OSError(errno.EADDRINUSE, "Address already in use")
        msg = format_user_error(exc)
        self.assertIn(tr("errors.port_in_use"), msg)
        self.assertIn("Address already in use", msg)

    def test_permission_error_mapped(self):
        exc = PermissionError(errno.EACCES, "Permission denied", "/tmp/secret.db")
        msg = format_user_error(exc)
        self.assertIn(tr("errors.permission_denied"), msg)

    def test_file_not_found_mapped(self):
        exc = FileNotFoundError(errno.ENOENT, "No such file or directory", "/tmp/missing.fb2")
        msg = format_user_error(exc)
        self.assertIn(tr("errors.file_not_found"), msg)

    def test_sqlite_operational_error_mapped(self):
        exc = sqlite3.OperationalError("database is locked")
        msg = format_user_error(exc)
        self.assertIn(tr("errors.database_error"), msg)

    def test_smtp_auth_error_mapped(self):
        exc = smtplib.SMTPAuthenticationError(535, b"5.7.8 Username and Password not accepted")
        msg = format_user_error(exc)
        self.assertIn(tr("errors.smtp_auth"), msg)

    def test_ssl_cert_verification_error_mapped_including_urlerror_wrapper(self):
        ssl_err = ssl.SSLCertVerificationError(1, "CERTIFICATE_VERIFY_FAILED")
        wrapped = urllib.error.URLError(ssl_err)
        msg = format_user_error(wrapped)
        self.assertIn(tr("errors.ssl_verify"), msg)

    def test_timeout_error_mapped(self):
        exc = TimeoutError("timed out")
        msg = format_user_error(exc)
        self.assertIn(tr("errors.timeout"), msg)

    def test_connection_and_disk_full_mapped(self):
        conn_msg = format_user_error(ConnectionRefusedError(errno.ECONNREFUSED, "Connection refused"))
        self.assertIn(tr("errors.connection_failed"), conn_msg)
        disk_msg = format_user_error(OSError(errno.ENOSPC, "No space left on device"))
        self.assertIn(tr("errors.disk_full"), disk_msg)

    def test_string_error_classification_for_workers(self):
        msg = format_user_error("(535, b'5.7.8 Authentication failed')")
        self.assertIn(tr("errors.smtp_auth"), msg)

    def test_url_credentials_and_lan_token_redacted(self):
        webdav_target = "https" + "://alice:s3cr3tPass@localhost:5006/books"
        lan_target = "http" + "://127.0.0.1:8787/s/AbCdEf123456/opds"
        exc = RuntimeError(f"Request failed for {webdav_target} and {lan_target}")
        msg = format_user_error(exc, context="WebDAV")
        self.assertTrue(msg.startswith("WebDAV: "))
        self.assertNotIn("s3cr3tPass", msg)
        self.assertNotIn("AbCdEf123456", msg)
        self.assertIn("[REDACTED]", msg)

    def test_localization_switches_to_russian(self):
        LOCALE.set_language("ru")
        msg = format_user_error(smtplib.SMTPAuthenticationError(535, b"Bad credentials"))
        self.assertIn(tr("errors.smtp_auth"), msg)
        self.assertIn("пароль приложения", msg)

    def test_locales_ru_en_key_parity_including_errors(self):
        with open(os.path.join(REPO_ROOT, "locales", "ru.json"), encoding="utf-8") as f:
            ru_data = json.load(f)
        with open(os.path.join(REPO_ROOT, "locales", "en.json"), encoding="utf-8") as f:
            en_data = json.load(f)

        ru_keys = _flatten_keys(ru_data)
        en_keys = _flatten_keys(en_data)
        self.assertEqual(ru_keys, en_keys)
        self.assertIn("errors.port_in_use", ru_keys)
        self.assertIn("errors.smtp_auth", ru_keys)
        self.assertIn("errors.ssl_verify", ru_keys)
        self.assertIn("errors.empty_fb2", ru_keys)

    def test_format_user_error_masks_api_key_bearer_and_user_path(self):
        exc = RuntimeError("Bearer sk-1234567890abcdef /Users/alice/book.fb2")
        msg = format_user_error(exc)
        self.assertNotIn("sk-1234567890abcdef", msg)
        self.assertNotIn("alice", msg)
        self.assertIn("[REDACTED]", msg)
        self.assertIn("~/book.fb2", msg)

    def test_no_raw_str_error_in_ui_show_themed_message(self):
        import ast

        offenders: list[str] = []
        ui_root = os.path.join(REPO_ROOT, "ui")
        for root, dirs, files in os.walk(ui_root):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for fname in sorted(files):
                if not fname.endswith(".py"):
                    continue
                path = os.path.join(root, fname)
                with open(path, encoding="utf-8") as fh:
                    src = fh.read()
                tree = ast.parse(src, path)
                for node in ast.walk(tree):
                    if not isinstance(node, ast.Call):
                        continue
                    fn_name = ""
                    if isinstance(node.func, ast.Name):
                        fn_name = node.func.id
                    elif isinstance(node.func, ast.Attribute):
                        fn_name = node.func.attr
                    if fn_name != "show_themed_message":
                        continue
                    seg = ast.get_source_segment(src, node) or ""
                    if '"error"' not in seg and "'error'" not in seg:
                        continue
                    for sub in ast.walk(node):
                        if (
                            isinstance(sub, ast.Call)
                            and isinstance(sub.func, ast.Name)
                            and sub.func.id == "str"
                        ):
                            offenders.append(f"{os.path.relpath(path, REPO_ROOT)}:{node.lineno}")
                            break
        self.assertEqual(offenders, [], f"Raw str() in error show_themed_message: {offenders}")


if __name__ == "__main__":
    unittest.main()
