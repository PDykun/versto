"""Регрессионные тесты для BLK2-05 (fbc windows-arm64 fallback и CBR extra_dirs)."""

from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from core import comic_rar
from core.fb2cng_local import KNOWN_FBC_HASHES, _match_trusted_binary_hash


class TestBlk205CrossPlatformHelpers(unittest.TestCase):
    def test_match_trusted_binary_hash_windows_arm64_falls_back_to_amd64(self):
        known = KNOWN_FBC_HASHES[("2.1.1", "windows-amd64")]
        matched = _match_trusted_binary_hash(
            known["md5"],
            known["sha256"],
            normalize_platform_fn=lambda: ("windows", "arm64"),
        )
        self.assertIsNotNone(matched)
        self.assertEqual(matched["version"], "2.1.1")
        self.assertEqual(matched["source"], "known_md5")

    def test_find_cbr_extractor_passes_platform_extra_dirs(self):
        captured: list[tuple[str, tuple[str, ...]]] = []

        def _fake_which(name, extra_dirs=()):
            captured.append((name, tuple(extra_dirs or ())))
            if name == "7z" and "/opt/homebrew/bin" in (extra_dirs or ()):
                return "/opt/homebrew/bin/7z"
            return None

        with (
            patch.dict(os.environ, {"PATH": "/usr/bin"}, clear=False),
            patch.object(comic_rar.sys, "platform", "darwin"),
            patch.object(comic_rar, "safe_which", side_effect=_fake_which),
        ):
            found = comic_rar.find_cbr_extractor()

        self.assertEqual(found, ("7z", "/opt/homebrew/bin/7z"))
        self.assertTrue(any(name == "7z" and "/opt/homebrew/bin" in dirs for name, dirs in captured))


if __name__ == "__main__":
    unittest.main()
