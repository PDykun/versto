"""Регрессионные тесты безопасности распаковки CBR (BLK0-06 / SEC-002)."""

from __future__ import annotations

import os
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from core.comic_rar import (
    RAR5_MAGIC,
    CbrSecurityError,
    _parse_bsdtar_tvf_entries,
    _scan_and_validate_extracted_tree,
    extract_cbr_to_dir,
)


class TestBlk006ComicRarSecurity(unittest.TestCase):
    def test_bsdtar_rejects_hardlink_h_mode(self):
        out = "hrw-r--r--  0 user staff      0 Jan  1 12:00 page2.jpg link to /etc/passwd\n"
        with self.assertRaises(CbrSecurityError):
            _parse_bsdtar_tvf_entries(out)

    def test_bsdtar_rejects_hardlink_dash_mode_link_to(self):
        out = "-rw-r--r--  0 user staff      0 Jan  1 12:00 page2.jpg link to page1.jpg\n"
        with self.assertRaises(CbrSecurityError):
            _parse_bsdtar_tvf_entries(out)

    def test_bsdtar_rejects_special_file_modes(self):
        for mode in ("crw-rw-rw-", "brw-rw----", "prw-r--r--", "srwxr-xr-x"):
            with self.subTest(mode=mode):
                out = f"{mode}  0 root wheel      0 Jan  1 12:00 devnode\n"
                with self.assertRaises(CbrSecurityError):
                    _parse_bsdtar_tvf_entries(out)

    def test_scan_rejects_real_hardlink_nlink_gt_1(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            f1 = os.path.join(tmpdir, "page1.jpg")
            f2 = os.path.join(tmpdir, "page2.jpg")
            with open(f1, "wb") as fh:
                fh.write(b"fake-jpg-data")
            os.link(f1, f2)
            with self.assertRaises(CbrSecurityError):
                _scan_and_validate_extracted_tree(
                    tmpdir,
                    max_entries=100,
                    max_entry_bytes=10**6,
                    max_total_bytes=10**7,
                )

    def test_scan_rejects_non_regular_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            fifo_path = os.path.join(tmpdir, "evil.fifo")
            if hasattr(os, "mkfifo"):
                os.mkfifo(fifo_path)
                with self.assertRaises(CbrSecurityError):
                    _scan_and_validate_extracted_tree(
                        tmpdir,
                        max_entries=100,
                        max_entry_bytes=10**6,
                        max_total_bytes=10**7,
                    )
            else:
                fake_st = os.stat_result((stat.S_IFIFO | 0o600, 0, 0, 1, 0, 0, 0, 0, 0, 0))
                f1 = os.path.join(tmpdir, "page1.jpg")
                with open(f1, "wb") as fh:
                    fh.write(b"x")
                with patch("core.comic_rar.os.lstat", return_value=fake_st):
                    with self.assertRaises(CbrSecurityError):
                        _scan_and_validate_extracted_tree(
                            tmpdir,
                            max_entries=100,
                            max_entry_bytes=10**6,
                            max_total_bytes=10**7,
                        )

    def test_bsdtar_extract_passes_no_same_permissions_and_owner(self):
        captured_cmds: list[list[str]] = []

        def _fake_run(cmd, **_kwargs):
            captured_cmds.append(list(cmd))
            if "-tvf" in cmd:
                return subprocess.CompletedProcess(
                    cmd, 0, stdout="-rw-r--r--  0 u g 10 Jan  1 12:00 001.jpg\n", stderr=""
                )
            dest = cmd[cmd.index("-C") + 1]
            with open(os.path.join(dest, "001.jpg"), "wb") as fh:
                fh.write(b"0123456789")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        with tempfile.TemporaryDirectory() as tmpdir:
            cbr_path = os.path.join(tmpdir, "sample.cbr")
            out_dir = os.path.join(tmpdir, "out")
            with open(cbr_path, "wb") as fh:
                fh.write(RAR5_MAGIC + b"\x00" * 16)
            with patch("core.comic_rar._run_subprocess_cancellable", side_effect=_fake_run):
                files = extract_cbr_to_dir(cbr_path, out_dir, extractor=("bsdtar", "/usr/bin/tar"))

        self.assertEqual(files, ["001.jpg"])
        self.assertEqual(len(captured_cmds), 2)
        extract_cmd = captured_cmds[1]
        self.assertIn("--no-same-permissions", extract_cmd)
        if os.name != "nt":
            self.assertIn("--no-same-owner", extract_cmd)

    def test_7z_and_unrar_use_double_dash_separator(self):
        for backend, exe, list_flag in (("7z", "/usr/bin/7z", "-slt"), ("unrar", "/usr/bin/unrar", "lt")):
            captured_cmds: list[list[str]] = []

            def _fake_run(cmd, _cmds=captured_cmds, _flag=list_flag, _backend=backend, **_kwargs):
                _cmds.append(list(cmd))
                if _flag in cmd:
                    return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
                if _backend == "7z":
                    dest = next(c[2:] for c in cmd if c.startswith("-o") and len(c) > 2)
                else:
                    dest = cmd[-1]
                os.makedirs(dest, exist_ok=True)
                with open(os.path.join(dest, "001.jpg"), "wb") as fh:
                    fh.write(b"0123456789")
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

            with tempfile.TemporaryDirectory() as tmpdir:
                cbr_path = os.path.join(tmpdir, "-evil.cbr")
                out_dir = os.path.join(tmpdir, "out")
                with open(cbr_path, "wb") as fh:
                    fh.write(RAR5_MAGIC + b"\x00" * 16)
                with patch("core.comic_rar._run_subprocess_cancellable", side_effect=_fake_run):
                    files = extract_cbr_to_dir(cbr_path, out_dir, extractor=(backend, exe))

            self.assertEqual(files, ["001.jpg"])
            self.assertEqual(len(captured_cmds), 2)
            for cmd in captured_cmds:
                self.assertIn("--", cmd)
                self.assertGreater(cmd.index(os.path.abspath(cbr_path)), cmd.index("--"))


if __name__ == "__main__":
    unittest.main()
