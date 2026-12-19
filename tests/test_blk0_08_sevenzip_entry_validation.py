"""Регрессионные тесты валидации имён записей 7z (BLK0-08 / SEC-004)."""

from __future__ import annotations

import os
import tempfile
import unittest
from unittest.mock import patch

from core.flibrary.sevenzip import _validate_7z_entry_name, extract_entry_from_7z


class TestBlk008SevenZipEntryValidation(unittest.TestCase):
    def test_rejects_dangerous_entry_names(self):
        bad_names = [
            "@list.txt",
            "@/etc/passwd",
            "-i!x",
            "-o/tmp",
            "*.fb2",
            "dir/*.fb2",
            "book?.fb2",
            "sub/book?.fb2",
            "a\nb.fb2",
            "a\rb.fb2",
            "a\tb.fb2",
            "a\x1fb.fb2",
            "a\x7fb.fb2",
            "../evil.fb2",
            "/abs/path.fb2",
            "C:\\Windows\\win.ini",
        ]
        for name in bad_names:
            with self.subTest(entry_name=name):
                with self.assertRaises(ValueError):
                    _validate_7z_entry_name(name)

    def test_accepts_valid_cyrillic_and_nested_paths(self):
        valid_cases = [
            ("12345.fb2", "12345.fb2"),
            ("Книги/Фантастика/Роман 2026.fb2", "Книги/Фантастика/Роман 2026.fb2"),
            ("folder\\sub\\book_name (1).fb2", "folder/sub/book_name (1).fb2"),
            ("author-name/book@2.fb2", "author-name/book@2.fb2"),
        ]
        for raw, expected in valid_cases:
            with self.subTest(entry_name=raw):
                self.assertEqual(_validate_7z_entry_name(raw), expected)

    def test_extract_entry_rejects_before_spawning_7z(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            archive = os.path.join(tmpdir, "books.7z")
            with open(archive, "wb") as fh:
                fh.write(b"7z\xbc\xaf\x27\x1c")
            with patch("core.flibrary.sevenzip.subprocess.Popen") as mock_popen:
                for bad in ("@list.txt", "-i!x", "*.fb2", "book?.fb2", "a\nb.fb2"):
                    with self.subTest(bad=bad):
                        with self.assertRaises(ValueError):
                            extract_entry_from_7z(archive, bad, seven_zip_path="/usr/bin/7z")
                mock_popen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
