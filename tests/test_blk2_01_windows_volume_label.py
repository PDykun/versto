"""Регрессионные тесты BLK2-01: определение метки тома Windows и ONYX BOOX в detect_mounted_readers."""

import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import core.device_sync as ds


class TestBlk201WindowsVolumeLabel(unittest.TestCase):
    def test_detect_mounted_readers_windows_uses_volume_label_for_boox(self):
        with tempfile.TemporaryDirectory() as home_dir:
            fake_drive = "E:\\"

            def _fake_isdir(path):
                norm = str(path)
                if norm == fake_drive:
                    return True
                if norm == os.path.join(fake_drive, "Books"):
                    return True
                return False

            with (
                patch.object(ds.os.path, "isdir", side_effect=_fake_isdir),
                patch.object(ds, "_get_windows_drive_type", return_value=2),
                patch.object(ds, "_get_windows_volume_label", return_value="BOOX Note Air"),
            ):
                found = ds.detect_mounted_readers(
                    platform_name="win32",
                    volumes_roots=[fake_drive],
                    home_dir=home_dir,
                )

            self.assertEqual(len(found), 1)
            self.assertEqual(found[0]["kind"], "onyx_boox")
            self.assertEqual(found[0]["name"], "ONYX BOOX (BOOX Note Air)")

    def test_classify_mounted_volume_boox_fallback_heuristic_when_label_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "Books"))
            os.makedirs(os.path.join(tmp, "note"))
            res = ds._classify_mounted_volume(tmp, "E:")
            self.assertIsNotNone(res)
            self.assertEqual(res["kind"], "onyx_boox")
            self.assertEqual(res["path"], os.path.join(tmp, "Books"))

    def test_get_windows_volume_label_filters_drive_type_and_reads_label(self):
        class _FakeKernel32:
            def __init__(self, drive_type, label):
                self._drive_type = drive_type
                self._label = label
                self.vol_info_called = False

            def GetDriveTypeW(self, _root):
                return self._drive_type

            def GetVolumeInformationW(self, _root, buf, _size, *_rest):
                self.vol_info_called = True
                buf.value = self._label
                return 1

        k32_rem = _FakeKernel32(2, "BOOX Palma")
        with patch.object(ds.ctypes, "windll", SimpleNamespace(kernel32=k32_rem), create=True):
            self.assertEqual(ds._get_windows_volume_label("E:\\"), "BOOX Palma")
            self.assertTrue(k32_rem.vol_info_called)

        k32_net = _FakeKernel32(4, "NetworkShare")
        with patch.object(ds.ctypes, "windll", SimpleNamespace(kernel32=k32_net), create=True):
            self.assertEqual(ds._get_windows_volume_label("Z:\\"), "")
            self.assertFalse(k32_net.vol_info_called)


if __name__ == "__main__":
    unittest.main()
