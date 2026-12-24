"""Unit-тесты ReaderDeviceMonitor: защита от RuntimeError при teardown во время фонового сканирования."""

import os
import threading
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from core.reader_monitor import ReaderDeviceMonitor


class TestReaderDeviceMonitorTeardown(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication([])

    def test_passive_scan_handles_runtime_error_after_delete_later(self):
        scan_started = threading.Event()
        release_scan = threading.Event()
        unhandled: list[BaseException] = []

        orig_excepthook = threading.excepthook

        def _capture_excepthook(args):
            unhandled.append(args.exc_value)

        threading.excepthook = _capture_excepthook
        try:
            def _slow_detector():
                scan_started.set()
                release_scan.wait(timeout=2.0)
                return []

            monitor = ReaderDeviceMonitor(detector=_slow_detector)
            monitor._start_background_scan()
            self.assertTrue(scan_started.wait(timeout=2.0))

            # Уничтожаем Qt-объект без stop(), имитируя гонку при закрытии приложения
            monitor.deleteLater()
            self._app.processEvents()
            self._app.processEvents()

            release_scan.set()
            # Ждём завершения фонового потока ReaderPassiveScan
            for th in threading.enumerate():
                if th.name == "ReaderPassiveScan":
                    th.join(timeout=2.0)

            self.assertEqual(unhandled, [])
        finally:
            threading.excepthook = orig_excepthook

    def test_passive_scan_swallows_runtime_error_from_emit(self):
        done = threading.Event()
        unhandled: list[BaseException] = []

        orig_excepthook = threading.excepthook

        def _capture_excepthook(args):
            unhandled.append(args.exc_value)

        threading.excepthook = _capture_excepthook
        try:
            class _DeletedSignal:
                def emit(self, _payload):
                    done.set()
                    raise RuntimeError("wrapped C/C++ object of type ReaderDeviceMonitor has been deleted")

            monitor = ReaderDeviceMonitor(detector=lambda: [])
            monitor._scan_completed = _DeletedSignal()
            monitor._start_background_scan()
            self.assertTrue(done.wait(timeout=2.0))
            for th in threading.enumerate():
                if th.name == "ReaderPassiveScan":
                    th.join(timeout=2.0)
            self.assertEqual(unhandled, [])
        finally:
            threading.excepthook = orig_excepthook


class TestReaderUsbDetection(unittest.TestCase):
    def test_remarkable_detected_as_remarkable_not_mtp(self):
        from unittest import mock

        from core.reader_monitor import (
            _detect_macos_usb_readers_via_ioreg,
            _is_reader_usb_device,
            _is_remarkable_usb_device,
        )

        self.assertTrue(_is_remarkable_usb_device("reMarkable", "Paper Pro"))
        self.assertTrue(_is_remarkable_usb_device("reMarkable AS", "reMarkable 2"))
        self.assertFalse(_is_reader_usb_device("reMarkable", "Paper Pro", 0x04B3))
        self.assertTrue(_is_reader_usb_device("Amazon", "Kindle Paperwhite", 0x1949))
        self.assertTrue(_is_reader_usb_device("Kobo", "Kobo Libra Colour", 0x2237))

        fake_ioreg = (
            "+-o Paper Pro@01100000  <class IOUSBHostDevice>\n"
            '  "USB Product Name" = "Paper Pro"\n'
            '  "USB Vendor Name" = "reMarkable"\n'
            '  "idVendor" = 1203\n'
            '  "idProduct" = 16385\n'
            '  "kUSBSerialNumberString" = "RM-12345"\n'
            "+-o Kindle Paperwhite@01200000  <class IOUSBHostDevice>\n"
            '  "USB Product Name" = "Kindle Paperwhite"\n'
            '  "USB Vendor Name" = "Amazon"\n'
            '  "idVendor" = 6473\n'
            '  "idProduct" = 4\n'
            '  "kUSBSerialNumberString" = "G000-KINDLE"\n'
        )
        fake_res = mock.Mock(returncode=0, stdout=fake_ioreg)
        with mock.patch("core.reader_monitor.subprocess.run", return_value=fake_res):
            found = _detect_macos_usb_readers_via_ioreg()

        by_name = {r.name: r for r in found}
        self.assertIn("Paper Pro", by_name)
        self.assertEqual(by_name["Paper Pro"].kind, "remarkable")
        self.assertEqual(by_name["Paper Pro"].device_family, "remarkable")
        self.assertIn("Kindle Paperwhite", by_name)
        self.assertEqual(by_name["Kindle Paperwhite"].kind, "mtp")
        self.assertEqual(by_name["Kindle Paperwhite"].device_family, "kindle")

    def test_device_family_classification_and_windows_remarkable_probe(self):
        from unittest import mock

        from core.reader_monitor import (
            ReaderConnectionInfo,
            _detect_windows_remarkable_usb,
            _is_private_ipv4_host,
            classify_reader_family,
            detect_connected_readers_passive,
        )

        self.assertEqual(classify_reader_family("Kindle Scribe", kind="mtp"), "kindle")
        self.assertEqual(classify_reader_family("Paper Pro", kind="remarkable"), "remarkable")
        self.assertEqual(classify_reader_family("Kobo Libra Colour", kind="folder"), "kobo")
        self.assertEqual(classify_reader_family("PocketBook InkPad", kind="folder"), "pocketbook")
        self.assertEqual(classify_reader_family("ONYX BOOX Palma", kind="mtp"), "onyx_boox")
        self.assertEqual(classify_reader_family("Tolino Vision", kind="folder"), "tolino")
        self.assertEqual(classify_reader_family("Generic USB", kind="folder"), "unknown")

        info = ReaderConnectionInfo(kind="mtp", name="Kindle Paperwhite", device_id="usb:1")
        self.assertEqual(info.device_family, "kindle")

        self.assertTrue(_is_private_ipv4_host("10.11.99.1"))
        self.assertTrue(_is_private_ipv4_host("192.168.1.50"))
        self.assertFalse(_is_private_ipv4_host("8.8.8.8"))
        self.assertFalse(_is_private_ipv4_host("not-an-ip"))

        with mock.patch("core.reader_monitor.socket.create_connection") as m_conn:
            self.assertIsNone(_detect_windows_remarkable_usb("8.8.8.8"))
            m_conn.assert_not_called()

        fake_sock = mock.MagicMock()
        fake_sock.__enter__.return_value = fake_sock
        with (
            mock.patch("core.reader_monitor.detect_mounted_readers", return_value=[]),
            mock.patch("core.reader_monitor.list_mtp_devices", return_value=[]),
            mock.patch("core.reader_monitor.socket.create_connection", return_value=fake_sock),
        ):
            win_found = detect_connected_readers_passive(platform_name="win32", remarkable_host="10.11.99.1")
        self.assertEqual(len(win_found), 1)
        self.assertEqual(win_found[0].kind, "remarkable")
        self.assertEqual(win_found[0].device_family, "remarkable")
        self.assertEqual(win_found[0].path, "10.11.99.1")


class TestMultiDeviceMismatchUX(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication([])

    def test_mismatch_banners_one_click_switch_and_presend_guard(self):
        import tempfile
        from unittest import mock

        from PyQt6.QtWidgets import QFrame, QLabel, QPushButton, QWidget

        from core.config_defaults import get_default_app_settings
        from core.presets import save_preset
        from core.reader_monitor import ReaderConnectionInfo
        from ui.controllers.delivery_settings_controller import DeliverySettingsControllerMixin
        from ui.controllers.presets_controller import PresetsController
        from ui.controllers.reader_controller import ReaderController
        from ui.theme import FormatComboBox

        class _DummyWin(QWidget, ReaderController, PresetsController, DeliverySettingsControllerMixin):
            def __init__(self, presets_dir, css_path):
                super().__init__()
                self.app_settings = get_default_app_settings()
                self.app_settings["device_profile"] = "remarkable"
                self.app_settings["device_sync_mode"] = "remarkable"
                self.app_settings["output_format"] = "epub"
                self.app_settings["active_user_preset"] = "My reMarkable"
                self.presets_dir = presets_dir
                self.bundled_presets_dir = presets_dir
                self.css_path = css_path
                self.fonts_dir = ""
                self.files_data = {}
                self.saved_count = 0
                self.sync_called = 0
                from types import SimpleNamespace as _NS
                self.views = _NS(
                    converter=_NS(
                        converter_preset_combo=FormatComboBox(),
                        converter_mismatch_bar=QFrame(),
                        lbl_converter_mismatch=QLabel(),
                        btn_converter_mismatch_switch=QPushButton(),
                    ),
                    reader=_NS(
                        lbl_reader_profile_info=QLabel(),
                        reader_preset_combo=FormatComboBox(),
                        reader_device_combo=FormatComboBox(),
                        reader_mismatch_bar=QFrame(),
                        lbl_reader_mismatch=QLabel(),
                        btn_reader_mismatch_switch=QPushButton(),
                    ),
                )

            def _has_blocking_workers(self):
                return False

            def save_app_settings(self):
                self.saved_count += 1

            def update_fbc_config_file(self):
                pass

            def load_and_parse_css_to_gui(self):
                pass

            def save_visual_css(self, show_alert=False):
                pass

            def refresh_preview(self):
                pass

            def update_header_status(self):
                self._sync_quick_preset_combos(selected_name=self.app_settings.get("active_user_preset", ""))
                self._update_device_mismatch_banners()

            def run_device_sync(self, **_kwargs):
                self.sync_called += 1

        with tempfile.TemporaryDirectory() as tmp:
            css_path = os.path.join(tmp, "custom.css")
            with open(css_path, "w", encoding="utf-8") as fh:
                fh.write("body {}")
            kindle_settings = get_default_app_settings()
            kindle_settings["device_profile"] = "kindle"
            kindle_settings["device_sync_mode"] = "mtp"
            kindle_settings["output_format"] = "kfx"
            save_preset(tmp, "My Kindle", kindle_settings, "body {}")

            rm_settings = get_default_app_settings()
            rm_settings["device_profile"] = "remarkable"
            rm_settings["device_sync_mode"] = "remarkable"
            rm_settings["output_format"] = "epub"
            save_preset(tmp, "My reMarkable", rm_settings, "body {}")

            win = _DummyWin(tmp, css_path)
            try:
                win._connected_readers = [
                    ReaderConnectionInfo(kind="mtp", name="Kindle Paperwhite", device_id="usb:1949:0004:SER1")
                ]
                win.update_header_status()

                self.assertIn("My reMarkable", win.views.reader.lbl_reader_profile_info.text())
                self.assertFalse(win.views.converter.converter_mismatch_bar.isHidden())
                self.assertFalse(win.views.reader.reader_mismatch_bar.isHidden())
                self.assertIn("My Kindle", win.views.converter.btn_converter_mismatch_switch.text())
                self.assertIn("Kindle Paperwhite", win.get_reader_highlight_tooltip())

                with mock.patch("ui.controllers.delivery_settings_controller.show_themed_confirm", return_value=False):
                    win.send_to_reader_clicked()
                self.assertEqual(win.sync_called, 0)
                self.assertEqual(win.app_settings["device_profile"], "remarkable")

                with mock.patch("ui.controllers.delivery_settings_controller.show_themed_confirm", return_value=True):
                    win.send_to_reader_clicked()
                self.assertEqual(win.app_settings["device_profile"], "kindle")
                self.assertEqual(win.app_settings["active_user_preset"], "My Kindle")
                self.assertEqual(win.sync_called, 1)
                self.assertTrue(win.views.converter.converter_mismatch_bar.isHidden())
                self.assertTrue(win.views.reader.reader_mismatch_bar.isHidden())
                self.assertEqual(
                    win.app_settings["device_preset_bindings"].get("usb:1949:0004:SER1"),
                    "My Kindle",
                )
            finally:
                win.deleteLater()


class TestMountedFolderValidationAndCaseRename(unittest.TestCase):
    def test_validate_folder_segment_rejects_windows_invalid_and_reserved(self):
        from core.reader_monitor import _validate_folder_segment

        self.assertEqual(_validate_folder_segment("Sci-Fi Books"), "Sci-Fi Books")
        for bad in ("CON", "con.txt", "NUL", "COM1", "Глава: 1", "Что?.epub", "C:evil", "Books.", "Books ", "a\x01b"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    _validate_folder_segment(bad)

    def test_case_only_rename_folder_and_book_with_sidecar(self):
        import tempfile

        from core.reader_monitor import (
            ReaderConnectionInfo,
            _resolve_mounted_subpath,
            inspect_mounted_folder_catalog,
            rename_mounted_folder,
            rename_mounted_folder_book,
        )

        with tempfile.TemporaryDirectory() as root:
            reader = ReaderConnectionInfo(kind="folder", name="Kindle", device_id=root, path=root)
            os.makedirs(os.path.join(root, "books"))
            new_folder = rename_mounted_folder(reader, "books", "Books")
            self.assertEqual(os.path.basename(new_folder), "Books")
            self.assertIn("Books", os.listdir(root))

            book_path = os.path.join(new_folder, "dune.epub")
            sdr_path = os.path.join(new_folder, "dune.sdr")
            with open(book_path, "wb") as fh:
                fh.write(b"EPUB")
            os.makedirs(sdr_path)

            _, books, _ = inspect_mounted_folder_catalog(reader)
            self.assertEqual(len(books), 1)
            renamed = rename_mounted_folder_book(reader, books[0], "Dune.epub")
            self.assertEqual(os.path.basename(renamed), "Dune.epub")
            entries = os.listdir(new_folder)
            self.assertIn("Dune.epub", entries)
            self.assertIn("Dune.sdr", entries)

            # Относительный путь с ':' (например C:evil) отклоняется
            with self.assertRaises(ValueError):
                _resolve_mounted_subpath(reader, "C:evil")

    def test_cross_drive_sidecar_does_not_crash_move_or_rename(self):
        import tempfile

        from core.mtp import MtpBookItem, MtpEntry
        from core.reader_monitor import ReaderConnectionInfo, move_mounted_folder_book

        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as outside:
            reader = ReaderConnectionInfo(kind="folder", name="Kobo", device_id=root, path=root)
            dst_dir = os.path.join(root, "dest")
            os.makedirs(dst_dir)
            book_fp = os.path.join(root, "novel.epub")
            with open(book_fp, "wb") as fh:
                fh.write(b"EPUB")
            outside_sc = os.path.join(outside, "novel.apnx")
            with open(outside_sc, "wb") as fh:
                fh.write(b"APNX")

            book = MtpBookItem(
                entry=MtpEntry(
                    object_id=book_fp,
                    parent_id=root,
                    storage_id=root,
                    name="novel.epub",
                    path="novel.epub",
                    is_dir=False,
                    size=4,
                    modified_ts=None,
                    extension=".epub",
                ),
                sidecars=(
                    MtpEntry(
                        object_id=outside_sc,
                        parent_id=outside,
                        storage_id=outside,
                        name="novel.apnx",
                        path="novel.apnx",
                        is_dir=False,
                        size=4,
                        modified_ts=None,
                        extension=".apnx",
                    ),
                ),
                match_key="novel",
            )
            # Даже если ensure_within_dir бросает ValueError на кросс-дисковом sidecar, move не падает
            moved = move_mounted_folder_book(reader, book, "dest")
            self.assertTrue(os.path.isfile(moved))
            self.assertTrue(os.path.isfile(outside_sc))


if __name__ == "__main__":
    unittest.main()
