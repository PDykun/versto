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

    def test_standard_mode_constants_unchanged_and_debug_rotation_expanded(self):
        self.assertEqual(log_mod._STD_MAX_BYTES, 2 * 1024 * 1024)
        self.assertEqual(log_mod._STD_BACKUP_COUNT, 3)
        self.assertGreaterEqual(log_mod._DEBUG_MAX_BYTES, 25 * 1024 * 1024)
        self.assertGreaterEqual(log_mod._DEBUG_BACKUP_COUNT, 10)

    def test_trace_action_and_debug_event_noop_in_standard_info_mode(self):
        captured: list[logging.LogRecord] = []

        class _Cap(logging.Handler):
            def emit(self, record):
                captured.append(record)

        root = logging.getLogger("versto")
        root.setLevel(logging.INFO)
        handler = _Cap()
        root.addHandler(handler)
        try:
            test_logger = log_mod.get_logger("trace_test_info")
            with log_mod.trace_action(test_logger, "demo.op", count=5) as tr_act:
                self.assertIs(tr_act, log_mod._NOOP_TRACE)
                tr_act.step("inner", rows=10)
                tr_act.set(items=5)
            log_mod.debug_event(test_logger, "demo.ev", key="val")
        finally:
            root.removeHandler(handler)

        self.assertEqual(captured, [])

    def test_trace_action_emits_start_step_end_and_preserves_caller_in_debug_mode(self):
        records: list[tuple[logging.LogRecord, str]] = []

        class _Cap(logging.Handler):
            def emit(self, record):
                records.append((record, self.format(record)))

        root = logging.getLogger("versto")
        handler = _Cap()
        handler.setFormatter(log_mod._HomePathMaskFormatter(log_mod._DEBUG_FORMAT, datefmt=log_mod._STD_DATEFMT))
        root.addHandler(handler)
        try:
            with patch.dict(os.environ, {"VERSTO_DISABLE_FILE_LOG": "1", "FBC_GUI_DISABLE_FILE_LOG": ""}):
                log_mod.set_debug_logging(True)
                test_logger = log_mod.get_logger("trace_test_dbg")
                with log_mod.trace_action(test_logger, "demo.pipeline", count=3) as tr_act:
                    tr_act.step("load", rows=3)
                    tr_act.set(ok=3)
                with log_mod.trace_action(test_logger, "demo.skip") as tr_skip:
                    tr_skip.skip(reason="cached")
                with log_mod.trace_action(test_logger, "demo.cancel") as tr_cancel:
                    tr_cancel.cancel(reason="user")
                try:
                    with log_mod.trace_action(test_logger, "demo.err"):
                        raise ValueError("boom")
                except ValueError:
                    pass
        finally:
            root.removeHandler(handler)

        trace_lines = [txt for _rec, txt in records if "[TRACE:" in txt]
        self.assertTrue(any("[TRACE:START] demo.pipeline" in line for line in trace_lines))
        self.assertTrue(any("[TRACE:STEP] demo.pipeline.load" in line and "stage_ms=" in line for line in trace_lines))
        self.assertTrue(
            any(
                "[TRACE:END] demo.pipeline" in line and "status=ok" in line and "duration_ms=" in line
                for line in trace_lines
            )
        )
        self.assertTrue(any("[TRACE:END] demo.skip" in line and "status=skip" in line for line in trace_lines))
        self.assertTrue(any("[TRACE:END] demo.cancel" in line and "status=cancel" in line for line in trace_lines))
        self.assertTrue(
            any(
                "[TRACE:END] demo.err" in line and "status=error" in line and "error_type=ValueError" in line
                for line in trace_lines
            )
        )
        pipeline_recs = [rec for rec, txt in records if "[TRACE:START] demo.pipeline" in txt]
        self.assertEqual(len(pipeline_recs), 1)
        self.assertIn("test_logger.py", pipeline_recs[0].filename)

    def test_debug_masking_redacts_secrets_commands_and_home_paths(self):
        home = os.path.expanduser("~")
        self.assertEqual(log_mod.sanitize_debug_value("smtp_password", "my-secret-pass"), "[REDACTED]")
        self.assertEqual(log_mod.sanitize_debug_value("ai_api_key", "sk-1234567890"), "[REDACTED]")
        self.assertEqual(log_mod.sanitize_debug_value("auth_token", "tok-abcdef"), "[REDACTED]")
        pem = "-----BEGIN PRIVATE KEY-----\nABCDEF123456\n-----END PRIVATE KEY-----"
        self.assertNotIn("ABCDEF123456", log_mod.redact_sensitive_text(pem))

        cmd = [
            "/usr/local/bin/7z",
            "e",
            "-pTopSecret123",
            "--token=abc999",
            os.path.join(home, "Books", "archive.7z"),
        ]
        masked_cmd = log_mod.mask_command_for_debug(cmd)
        self.assertNotIn("TopSecret123", masked_cmd)
        self.assertNotIn("abc999", masked_cmd)
        if len(home) > 3:
            self.assertNotIn(home, masked_cmd)
            self.assertIn("~", masked_cmd)

    def test_end_to_end_debug_tracing_library_copy_cleanup_and_settings(self):
        import zipfile

        from core.device_sync import sync_folder_to_mounted_device
        from core.fb2.xml_io import load_book_xml
        from core.flibrary.books import prune_flibrary_cache
        from core.inpx_parser import resolve_book_sources
        from ui.controllers.settings_controller import SettingsController

        fb2_xml = (
            b'<?xml version="1.0" encoding="utf-8"?>'
            b'<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0">'
            b"<description><title-info><book-title>Trace Book</book-title>"
            b"<author><first-name>Ivan</first-name><last-name>Test</last-name></author>"
            b"</title-info></description><body><section><p>Hello</p></section></body></FictionBook>"
        )

        with tempfile.TemporaryDirectory() as tmp:
            zip_path = os.path.join(tmp, "fb2-001.zip")
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr("101.fb2", fb2_xml)
            inpx_path = os.path.join(tmp, "lib.inpx")
            with open(inpx_path, "wb") as f:
                f.write(b"stub")

            src_dir = os.path.join(tmp, "src_books")
            dst_dir = os.path.join(tmp, "reader_books")
            cache_dir = os.path.join(tmp, "flibrary_cache")
            os.makedirs(src_dir)
            os.makedirs(dst_dir)
            os.makedirs(cache_dir)
            epub_path = os.path.join(src_dir, "demo.epub")
            with open(epub_path, "wb") as f:
                f.write(b"PK\x03\x04demo-epub-content")
            old_cache_file = os.path.join(cache_dir, "old.fb2")
            with open(old_cache_file, "wb") as f:
                f.write(b"x" * 1024)

            class _FakeHost:
                def __init__(self):
                    self.host = self
                    self.settings_path = os.path.join(tmp, "settings.json")
                    self.app_settings = {"smtp_password": "", "output_format": "epub3"}
                    self.saved = 0

                def save_app_settings(self):
                    self.saved += 1

            captured: list[tuple[int, str]] = []

            class _Cap(logging.Handler):
                def emit(self, record):
                    captured.append((record.levelno, self.format(record)))

            root = logging.getLogger("versto")
            handler = _Cap()
            handler.setFormatter(log_mod._HomePathMaskFormatter("%(levelname)s %(name)s %(message)s"))
            root.addHandler(handler)
            try:
                # 1. В стандартном INFO-режиме нет ни одной [TRACE:*]-записи
                with patch.dict(os.environ, {"VERSTO_DISABLE_FILE_LOG": "1", "FBC_GUI_DISABLE_FILE_LOG": ""}):
                    log_mod.set_debug_logging(False)
                    captured.clear()
                    resolve_book_sources(inpx_path, [{"file": "101", "ext": "fb2", "folder": "fb2-001.zip"}])
                    load_book_xml(zip_path, "101.fb2")
                    sync_folder_to_mounted_device(src_dir, dst_dir, kobo_db_enabled=False)
                    prune_flibrary_cache(cache_dir, max_bytes=10)
                    host = _FakeHost()
                    ctrl = SettingsController(host)
                    ctrl._set_setting("smtp_password", "UltraSecretPassword123", update_fbc=False)
                    self.assertFalse(any("[TRACE:" in msg for _, msg in captured))

                # 2. В Debug-режиме фиксируются все ключевые этапы и маскируются секреты
                with patch.dict(os.environ, {"VERSTO_DISABLE_FILE_LOG": "1", "FBC_GUI_DISABLE_FILE_LOG": ""}):
                    log_mod.set_debug_logging(True)
                    captured.clear()
                    os.remove(os.path.join(dst_dir, "demo.epub"))
                    with open(old_cache_file, "wb") as f:
                        f.write(b"y" * 2048)

                    resolve_book_sources(inpx_path, [{"file": "101", "ext": "fb2", "folder": "fb2-001.zip"}])
                    load_book_xml(zip_path, "101.fb2")
                    sync_folder_to_mounted_device(src_dir, dst_dir, kobo_db_enabled=False)
                    prune_flibrary_cache(cache_dir, max_bytes=10)
                    ctrl._set_setting("smtp_password", "UltraSecretPassword123", update_fbc=False)
                    ctrl._set_setting("output_format", "kfx", update_fbc=False)
            finally:
                root.removeHandler(handler)

            joined = "\n".join(msg for _, msg in captured)
            self.assertIn("inpx.resolve_sources", joined)
            self.assertIn("file.read_book", joined)
            self.assertIn("sync.folder.start", joined)
            self.assertIn("copy.book", joined)
            self.assertIn("sync.folder.done", joined)
            self.assertIn("flibrary.cache.prune", joined)
            self.assertIn("settings.change", joined)
            self.assertIn("duration_ms=", joined)
            self.assertNotIn("UltraSecretPassword123", joined)


if __name__ == "__main__":
    unittest.main()
