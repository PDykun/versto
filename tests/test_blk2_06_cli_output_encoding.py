"""Регрессионные тесты для BLK2-06: бинарный захват stdout/stderr и декодирование cp866/utf-8."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from core import comic_rar, network_delivery
from core.fb2.converter import _run_cancellable_process


class TestBlk206CliOutputEncoding(unittest.TestCase):
    def test_run_cancellable_process_decodes_cp866_and_utf8_without_replacement(self):
        sample_cp866 = "Ошибка доступа к файлу"
        sample_utf8 = "Успешная конвертация"
        py_code = (
            "import sys; "
            f"sys.stdout.buffer.write({sample_utf8!r}.encode('utf-8') + b'\\n'); "
            f"sys.stderr.buffer.write({sample_cp866!r}.encode('cp866') + b'\\n')"
        )
        with tempfile.TemporaryDirectory() as td:
            out, err = _run_cancellable_process([sys.executable, "-c", py_code], cwd=td, timeout_sec=10)
            self.assertIn(sample_utf8, out)
            self.assertIn(sample_cp866, err)
            self.assertNotIn("\ufffd", out)
            self.assertNotIn("\ufffd", err)

            seen_lines: list[str] = []
            out2, err2 = _run_cancellable_process(
                [sys.executable, "-c", py_code],
                cwd=td,
                on_output_line=seen_lines.append,
                timeout_sec=10,
            )
            self.assertIn(sample_utf8, out2)
            self.assertIn(sample_cp866, err2)
            self.assertTrue(any(sample_cp866 in line for line in seen_lines))
            self.assertFalse(any("\ufffd" in line for line in seen_lines))

    def test_sftp_connection_test_decodes_cp866_stderr(self):
        err_msg = "Отказано в доступе"
        fake_proc = subprocess.CompletedProcess(
            ["sftp"],
            returncode=255,
            stdout=b"",
            stderr=err_msg.encode("cp866"),
        )
        with (
            patch.object(network_delivery, "safe_which", return_value="/usr/bin/sftp"),
            patch.object(network_delivery.subprocess, "run", return_value=fake_proc),
        ):
            ok, msg = network_delivery.test_network_delivery_connection(
                "sftp", {"sftp_host": "nas.local", "sftp_username": "user", "sftp_port": 22}
            )
        self.assertFalse(ok)
        self.assertIn(err_msg, msg)
        self.assertNotIn("\ufffd", msg)

    def test_is_bsdtar_executable_decodes_binary_version_output(self):
        comic_rar._is_bsdtar_executable.cache_clear()
        fake_proc = subprocess.CompletedProcess(
            ["tar", "--version"],
            returncode=0,
            stdout="bsdtar 3.7.4 - libarchive (кириллица)\n".encode("cp866"),
            stderr=b"",
        )
        with patch.object(comic_rar.subprocess, "run", return_value=fake_proc):
            self.assertTrue(comic_rar._is_bsdtar_executable("/usr/bin/tar"))
        comic_rar._is_bsdtar_executable.cache_clear()

    def test_sync_books_to_sftp_decodes_cp866_error(self):
        err_msg = "Неверный путь каталога"
        with tempfile.TemporaryDirectory() as td:
            book = os.path.join(td, "sample.epub")
            with open(book, "wb") as fh:
                fh.write(b"PK\x03\x04test")
            py_script = (
                "import sys; sys.stdin.buffer.read(); "
                f"sys.stderr.buffer.write({err_msg!r}.encode('cp866')); sys.exit(1)"
            )
            orig_popen = subprocess.Popen

            def _fake_popen(cmd, **kwargs):
                return orig_popen([sys.executable, "-c", py_script], **kwargs)

            with (
                patch.object(network_delivery, "safe_which", return_value="/usr/bin/sftp"),
                patch.object(network_delivery.subprocess, "Popen", side_effect=_fake_popen),
            ):
                with self.assertRaises(RuntimeError) as ctx:
                    network_delivery.sync_books_to_sftp(td, "nas.local", explicit_files=[book])
            self.assertIn(err_msg, str(ctx.exception))
            self.assertNotIn("\ufffd", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
