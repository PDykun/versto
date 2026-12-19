"""Регрессионные тесты валидации ZIP-записей в _extract_fb2_head_bytes (BLK2-11)."""

from __future__ import annotations

import os
import stat
import tempfile
import unittest
import zipfile

from core.online_libraries.local_folder_provider import _extract_fb2_head_bytes
from core.zip_security import ZipSecurityError


class TestBlk211LocalFolderZipSecurity(unittest.TestCase):
    def test_rejects_symlink_fb2_entry_in_fb2_zip(self):
        with tempfile.TemporaryDirectory() as td:
            zp = os.path.join(td, "symlink.fb2.zip")
            with zipfile.ZipFile(zp, "w") as zf:
                info = zipfile.ZipInfo("book.fb2")
                info.create_system = 3  # Unix
                info.external_attr = (stat.S_IFLNK | 0o777) << 16
                zf.writestr(info, "/etc/passwd")
            with self.assertRaises(ZipSecurityError):
                _extract_fb2_head_bytes(zp, is_zip=True)

    def test_rejects_path_traversal_fb2_entry_in_fb2_zip(self):
        with tempfile.TemporaryDirectory() as td:
            zp = os.path.join(td, "traversal.fb2.zip")
            with zipfile.ZipFile(zp, "w") as zf:
                zf.writestr("../escape.fb2", b"<FictionBook/>")
            with self.assertRaises(ZipSecurityError):
                _extract_fb2_head_bytes(zp, is_zip=True)

    def test_rejects_excessive_compression_ratio_in_fb2_zip(self):
        with tempfile.TemporaryDirectory() as td:
            zp = os.path.join(td, "bomb.fb2.zip")
            with zipfile.ZipFile(zp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("bomb.fb2", b"A" * (256 * 1024))
            with self.assertRaises(ZipSecurityError):
                _extract_fb2_head_bytes(zp, is_zip=True)

    def test_accepts_regular_safe_fb2_zip(self):
        with tempfile.TemporaryDirectory() as td:
            zp = os.path.join(td, "safe.fb2.zip")
            payload = b'<?xml version="1.0"?><FictionBook><description/></FictionBook>'
            with zipfile.ZipFile(zp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("dir/book.fb2", payload)
            self.assertEqual(_extract_fb2_head_bytes(zp, is_zip=True), payload)


if __name__ == "__main__":
    unittest.main()
