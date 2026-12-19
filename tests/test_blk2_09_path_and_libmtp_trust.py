"""Регрессионные тесты фильтрации PATH/CWD в find_local_fbc_candidates и проверки libmtp (BLK2-09)."""

from __future__ import annotations

import os
import stat
import tempfile
import unittest
from unittest import mock

from core.fb2cng_local import find_local_fbc_candidates, get_fbc_binary_name
from core.mtp.macos_libmtp import _LibMtpBackend, _validate_libmtp_path, find_libmtp_library
from core.mtp.models import MtpUnavailableError


class TestBlk209PathAndLibmtpTrust(unittest.TestCase):
    def test_find_local_fbc_candidates_skips_dot_relative_and_cwd_in_path(self):
        bin_name = get_fbc_binary_name()
        with tempfile.TemporaryDirectory() as td:
            cwd_bin = os.path.join(td, bin_name)
            with open(cwd_bin, "wb") as fh:
                fh.write(b"fake-fbc")
            if os.name == "posix":
                os.chmod(cwd_bin, 0o755)

            orig_cwd = os.getcwd()
            try:
                os.chdir(td)
                fake_path = os.pathsep.join(["", ".", "relative/bin", td])
                with mock.patch.dict(os.environ, {"PATH": fake_path}):
                    cands = find_local_fbc_candidates(
                        user_data_dir=None,
                        extra_dirs=None,
                        include_system_path=True,
                    )
                real_cands = {os.path.realpath(c) for c in cands}
                self.assertNotIn(os.path.realpath(cwd_bin), real_cands)
            finally:
                os.chdir(orig_cwd)

    def test_libmtp_rejects_tmp_path_and_find_library_untrusted(self):
        with tempfile.TemporaryDirectory() as td:
            fake_lib = os.path.join(td, "libmtp.dylib")
            with open(fake_lib, "wb") as fh:
                fh.write(b"fake")

            backend = _LibMtpBackend(lib_path=fake_lib)
            with self.assertRaises(MtpUnavailableError):
                backend._ensure_loaded()

            with (
                mock.patch("core.mtp.macos_libmtp.os.path.isfile", return_value=False),
                mock.patch("core.mtp.macos_libmtp.ctypes.util.find_library", return_value=fake_lib),
            ):
                self.assertIsNone(find_libmtp_library())

    def test_libmtp_rejects_world_writable_library_even_in_trusted_prefix(self):
        fake_stat = mock.MagicMock()
        fake_stat.st_mode = stat.S_IFREG | 0o666
        with (
            mock.patch("core.mtp.macos_libmtp.os.path.realpath", return_value="/usr/local/lib/libmtp.dylib"),
            mock.patch("core.mtp.macos_libmtp.os.stat", return_value=fake_stat),
        ):
            with self.assertRaises(MtpUnavailableError):
                _validate_libmtp_path("/usr/local/lib/libmtp.dylib")

        safe_stat = mock.MagicMock()
        safe_stat.st_mode = stat.S_IFREG | 0o644
        with (
            mock.patch("core.mtp.macos_libmtp.os.path.realpath", return_value="/opt/local/lib/libmtp.dylib"),
            mock.patch("core.mtp.macos_libmtp.os.stat", return_value=safe_stat),
        ):
            self.assertEqual(_validate_libmtp_path("/opt/local/lib/libmtp.dylib"), "/opt/local/lib/libmtp.dylib")


if __name__ == "__main__":
    unittest.main()
