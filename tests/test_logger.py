import json
import logging
import os
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from core import logger as log_mod


class TestDebugLogging(unittest.TestCase):
    def tearDown(self):
        log_mod.set_debug_logging(False)

    def test_collect_system_diagnostics_contains_env_and_app_info(self):
        text = log_mod.collect_system_diagnostics({"App": "Versto v3.0.0", "Format": "epub3"})
        self.assertIn("Versto Debug Diagnostics", text)
        self.assertIn("OS / Platform:", text)
        self.assertIn("Python:", text)
        self.assertIn("SQLite:", text)
        self.assertIn("App: Versto v3.0.0", text)
        self.assertIn("Format: epub3", text)

    def test_format_all_threads_dump_includes_current_thread(self):
        dump = log_mod.format_all_threads_dump()
        self.assertIn("Active Python Threads Stack Dump", dump)
        self.assertIn(threading.current_thread().name, dump)
        self.assertIn("test_format_all_threads_dump_includes_current_thread", dump)

    def test_set_debug_logging_toggles_level_and_keeps_crash_hooks(self):
        orig_thread_hook = getattr(threading, "excepthook", None)
        root = logging.getLogger("versto")

        with patch.dict(os.environ, {"VERSTO_DISABLE_FILE_LOG": "1", "FBC_GUI_DISABLE_FILE_LOG": ""}):
            log_mod.set_debug_logging(True, app_info={"App": "TestApp"})
            self.assertTrue(log_mod.is_debug_logging_enabled())
            self.assertEqual(root.level, logging.DEBUG)
            self.assertIs(sys.excepthook, log_mod._debug_sys_excepthook)
            if orig_thread_hook is not None:
                self.assertIs(threading.excepthook, log_mod._debug_threading_excepthook)

            log_mod.set_debug_logging(False)
            self.assertFalse(log_mod.is_debug_logging_enabled())
            self.assertEqual(root.level, logging.INFO)
            # Базовые crash-хуки остаются активными и при debug=False
            self.assertIs(sys.excepthook, log_mod._debug_sys_excepthook)
            if orig_thread_hook is not None:
                self.assertIs(threading.excepthook, log_mod._debug_threading_excepthook)

    def test_init_logging_debug_false_installs_crash_hooks_and_logs_critical(self):
        captured = []

        class _ListHandler(logging.Handler):
            def emit(self, record):
                captured.append((record.levelno, self.format(record)))

        handler = _ListHandler()
        root = logging.getLogger("versto")
        root.addHandler(handler)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                with patch.dict(os.environ, {"VERSTO_DISABLE_FILE_LOG": "1", "FBC_GUI_DISABLE_FILE_LOG": ""}):
                    log_mod.init_logging(tmp, debug=False)
                    self.assertIs(sys.excepthook, log_mod._debug_sys_excepthook)
                    if hasattr(threading, "excepthook"):
                        self.assertIs(threading.excepthook, log_mod._debug_threading_excepthook)
                    with patch.object(log_mod, "_ORIG_SYS_EXCEPTHOOK", None):
                        try:
                            raise ValueError("prod-crash-test")
                        except ValueError as exc:
                            log_mod._debug_sys_excepthook(type(exc), exc, exc.__traceback__)
        finally:
            root.removeHandler(handler)

        self.assertTrue(any(lvl == logging.CRITICAL and "ValueError: prod-crash-test" in msg for lvl, msg in captured))

    def test_qt_event_loop_active_prevents_abort_on_runtime_error(self):
        called = []

        def _fake_orig(exc_type, exc_value, exc_tb):
            called.append(exc_type)

        with patch.object(log_mod, "_ORIG_SYS_EXCEPTHOOK", _fake_orig):
            log_mod.set_qt_event_loop_active(True)
            try:
                try:
                    raise RuntimeError("qt-slot-error")
                except RuntimeError as exc:
                    log_mod._debug_sys_excepthook(type(exc), exc, exc.__traceback__)
                self.assertEqual(called, [])
                try:
                    raise KeyboardInterrupt()
                except KeyboardInterrupt as exc:
                    log_mod._debug_sys_excepthook(type(exc), exc, exc.__traceback__)
                self.assertEqual(called, [KeyboardInterrupt])
            finally:
                log_mod.set_qt_event_loop_active(False)

    def test_debug_excepthook_logs_traceback_and_thread_dump(self):
        captured = []

        class _ListHandler(logging.Handler):
            def emit(self, record):
                captured.append(self.format(record))

        handler = _ListHandler()
        root = logging.getLogger("versto")
        root.addHandler(handler)
        try:
            with patch.dict(os.environ, {"VERSTO_DISABLE_FILE_LOG": "1", "FBC_GUI_DISABLE_FILE_LOG": ""}):
                log_mod.set_debug_logging(True)
                with patch.object(log_mod, "_ORIG_SYS_EXCEPTHOOK", None):
                    try:
                        raise RuntimeError("boom-debug-test")
                    except RuntimeError as exc:
                        log_mod._debug_sys_excepthook(type(exc), exc, exc.__traceback__)
        finally:
            root.removeHandler(handler)

        joined = "\n".join(captured)
        self.assertIn("UNHANDLED EXCEPTION in main thread", joined)
        self.assertIn("RuntimeError: boom-debug-test", joined)
        self.assertIn("Active Python Threads Stack Dump", joined)

    def test_read_startup_debug_flag(self):
        import versto

        with tempfile.TemporaryDirectory() as tmp:
            sp = os.path.join(tmp, "settings.json")
            self.assertFalse(versto._read_startup_debug_flag(sp))
            with open(sp, "w", encoding="utf-8") as f:
                json.dump({"debug_logging": "true"}, f)
            self.assertTrue(versto._read_startup_debug_flag(sp))
            with open(sp, "w", encoding="utf-8") as f:
                json.dump({"debug_logging": "false"}, f)
            self.assertFalse(versto._read_startup_debug_flag(sp))

    def test_faulthandler_uses_dedicated_crash_log_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            main_log = os.path.join(tmp, "versto.log")
            expected_crash = os.path.join(tmp, "versto_crash.log")
            orig_log_path = log_mod._LOG_FILE_PATH
            try:
                log_mod._LOG_FILE_PATH = main_log
                self.assertEqual(log_mod.get_crash_log_file_path(), expected_crash)
                with patch.dict(os.environ, {"VERSTO_DISABLE_FILE_LOG": "0", "FBC_GUI_DISABLE_FILE_LOG": "0"}):
                    log_mod._enable_faulthandler()
                    self.assertIsNotNone(log_mod._FAULTHANDLER_FILE)
                    self.assertEqual(os.path.abspath(log_mod._FAULTHANDLER_FILE.name), os.path.abspath(expected_crash))
                    self.assertTrue(os.path.isfile(expected_crash))
                    log_mod._disable_faulthandler()
                    self.assertIsNone(log_mod._FAULTHANDLER_FILE)
            finally:
                log_mod._disable_faulthandler()
                log_mod._LOG_FILE_PATH = orig_log_path

    def test_home_path_mask_filter_masks_child_logger_records_on_handler(self):
        home = os.path.expanduser("~")
        if not home or len(home) <= 3:
            self.skipTest("Home path too short to mask")
        captured = []

        class _ListHandler(logging.Handler):
            def emit(self, record):
                captured.append(self.format(record))

        handler = _ListHandler()
        handler.addFilter(log_mod._HomePathMaskFilter())
        root = logging.getLogger("versto")
        root.addHandler(handler)
        try:
            log_mod.get_logger("app").info("Opening %s/Books/demo.fb2", home)
            log_mod.get_logger("crash").error("Crash at %s/secret.fb2", home)
        finally:
            root.removeHandler(handler)

        self.assertEqual(len(captured), 2)
        for line in captured:
            self.assertNotIn(home, line)
            self.assertIn("~/", line)


    def test_home_path_mask_formatter_masks_paths_in_exc_info_traceback(self):
        import logging

        home = os.path.expanduser("~")
        secret_fp = os.path.join(home, "private_books", "secret.fb2")
        fmt = log_mod._HomePathMaskFormatter("%(levelname)s: %(message)s")

        try:
            raise FileNotFoundError(f"Missing file at {secret_fp}")
        except FileNotFoundError:
            exc_info = sys.exc_info()

        record = logging.LogRecord(
            name="versto.test",
            level=logging.ERROR,
            pathname=__file__,
            lineno=1,
            msg="Operation failed",
            args=(),
            exc_info=exc_info,
        )
        rendered = fmt.format(record)
        self.assertNotIn(home, rendered)
        self.assertIn("~/private_books/secret.fb2".replace("/", os.sep), rendered)

    def test_crash_log_masking_for_diagnostic_export(self):
        home = os.path.expanduser("~")
        if not home or len(home) <= 3:
            self.skipTest("Home path too short to mask")
        with tempfile.TemporaryDirectory() as tmp:
            crash_path = os.path.join(tmp, "versto_crash.log")
            raw_content = f"Fatal error in {os.path.join(home, 'Books', 'test.fb2')}\n"
            with open(crash_path, "w", encoding="utf-8") as fh:
                fh.write(raw_content)

            exported = log_mod.read_masked_crash_log(crash_path)
            self.assertNotIn(home, exported)
            self.assertIn("~", exported)

            self.assertTrue(log_mod.mask_crash_log_file(crash_path))
            with open(crash_path, encoding="utf-8") as fh:
                on_disk = fh.read()
            self.assertNotIn(home, on_disk)
            self.assertIn("~", on_disk)
            if os.name == "posix":
                self.assertEqual(os.stat(crash_path).st_mode & 0o777, 0o600)
            leftovers = [f for f in os.listdir(tmp) if f.endswith(".tmp")]
            self.assertEqual(leftovers, [])

    def test_enable_faulthandler_rotates_oversized_crash_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            main_log = os.path.join(tmp, "versto.log")
            crash_path = os.path.join(tmp, "versto_crash.log")
            backup_path = f"{crash_path}.1"
            oversized = b"X" * (2_600_000)
            with open(crash_path, "wb") as fh:
                fh.write(oversized)

            orig_log_path = log_mod._LOG_FILE_PATH
            try:
                log_mod._LOG_FILE_PATH = main_log
                with patch.dict(os.environ, {"VERSTO_DISABLE_FILE_LOG": "0", "FBC_GUI_DISABLE_FILE_LOG": "0"}):
                    log_mod._enable_faulthandler()
                    self.assertTrue(os.path.isfile(backup_path))
                    self.assertEqual(os.path.getsize(backup_path), len(oversized))
                    self.assertTrue(os.path.isfile(crash_path))
                    self.assertLess(os.path.getsize(crash_path), log_mod._CRASH_LOG_MAX_BYTES)
            finally:
                log_mod._disable_faulthandler()
                log_mod._LOG_FILE_PATH = orig_log_path

    def test_mask_crash_log_file_rotates_before_reading_oversized(self):
        with tempfile.TemporaryDirectory() as tmp:
            crash_path = os.path.join(tmp, "versto_crash.log")
            backup_path = f"{crash_path}.1"
            with open(crash_path, "wb") as fh:
                fh.write(b"Y" * (2_600_000))

            self.assertFalse(log_mod.mask_crash_log_file(crash_path))
            self.assertFalse(os.path.exists(crash_path))
            self.assertTrue(os.path.isfile(backup_path))
            self.assertEqual(os.path.getsize(backup_path), 2_600_000)

    def test_conversion_worker_logs_traceback_on_unexpected_exception(self):
        from core.workers.conversion_worker import ConversionWorker

        captured = []

        class _FmtHandler(logging.Handler):
            def emit(self, record):
                captured.append(self.format(record))

        handler = _FmtHandler()
        handler.setFormatter(log_mod._HomePathMaskFormatter("%(levelname)s: %(message)s"))
        workers_logger = logging.getLogger("versto.workers")
        workers_logger.addHandler(handler)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                src_path = os.path.join(tmp, "broken.fb2")
                with open(src_path, "w", encoding="utf-8") as fh:
                    fh.write("<FictionBook/>")
                item = {
                    "item_id": "id1",
                    "path": src_path,
                    "display_name": "broken.fb2",
                    "meta": {"title": "Broken", "first": "", "mid": "", "last": ""},
                }
                worker = ConversionWorker(
                    items=[item],
                    selected_format="epub",
                    save_mode="custom",
                    custom_dir=tmp,
                    title_style_params={},
                    compression=None,
                    email_enabled=False,
                    app_settings={},
                )
                worker._claimed_outputs = set()
                worker._batch_resources = None

                def _boom(*_args, **_kwargs):
                    raise RuntimeError("unexpected-converter-crash")

                with patch("core.workers.conversion_worker._resolve_convert_book_file", return_value=_boom):
                    worker._convert_single_item(0, item)
        finally:
            workers_logger.removeHandler(handler)

        joined = "\n".join(captured)
        self.assertIn("Traceback (most recent call last):", joined)
        self.assertIn("RuntimeError: unexpected-converter-crash", joined)

    def test_redact_sensitive_text_masks_clipper_token_header(self):
        raw = "Headers: X-Versto-Clipper-Token: secret_tok_987654; x-versto-clipper-token=another-tok-123"
        masked = log_mod.redact_sensitive_text(raw)
        self.assertNotIn("secret_tok_987654", masked)
        self.assertNotIn("another-tok-123", masked)
        self.assertIn("X-Versto-Clipper-Token: [REDACTED]", masked)
        self.assertIn("x-versto-clipper-token=[REDACTED]", masked)


if __name__ == "__main__":
    unittest.main()
