"""Регрессионные тесты BLK4-03: excepthook UI-callback с rate-limit и CLI traceback в versto.log."""

from __future__ import annotations

import argparse
import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import core.logger as logger_mod
import versto_cli


class TestUnhandledUiCallback(unittest.TestCase):
    def setUp(self):
        self._prev_active = logger_mod._QT_EVENT_LOOP_ACTIVE
        self._prev_cb = logger_mod._UNHANDLED_UI_CALLBACK
        self._prev_interval = logger_mod._UNHANDLED_UI_MIN_INTERVAL_SEC
        self._prev_last = logger_mod._UNHANDLED_UI_LAST_NOTIFIED_AT
        self._prev_orig = logger_mod._ORIG_SYS_EXCEPTHOOK

    def tearDown(self):
        logger_mod._QT_EVENT_LOOP_ACTIVE = self._prev_active
        logger_mod._UNHANDLED_UI_CALLBACK = self._prev_cb
        logger_mod._UNHANDLED_UI_MIN_INTERVAL_SEC = self._prev_interval
        logger_mod._UNHANDLED_UI_LAST_NOTIFIED_AT = self._prev_last
        logger_mod._ORIG_SYS_EXCEPTHOOK = self._prev_orig
        logger_mod._IN_EXCEPTHOOK = False

    def test_callback_invoked_and_rate_limited(self):
        calls = []

        def _cb(exc_type, exc_val, exc_tb):
            calls.append((exc_type, str(exc_val)))

        logger_mod.set_qt_event_loop_active(True)
        logger_mod.register_unhandled_ui_callback(_cb, min_interval_sec=5.0)
        logger_mod._ORIG_SYS_EXCEPTHOOK = MagicMock()

        with patch.object(logger_mod.time, "monotonic", side_effect=[100.0, 102.0, 104.9, 105.1]):
            for idx in range(4):
                try:
                    raise RuntimeError(f"boom-{idx}")
                except RuntimeError as exc:
                    logger_mod._debug_sys_excepthook(type(exc), exc, exc.__traceback__)

        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][1], "boom-0")
        self.assertEqual(calls[1][1], "boom-3")
        logger_mod._ORIG_SYS_EXCEPTHOOK.assert_not_called()

    def test_callback_reentrancy_and_exception_safety(self):
        invocations = 0

        def _faulty_cb(exc_type, exc_val, exc_tb):
            nonlocal invocations
            invocations += 1
            # Попытка рекурсивного вызова excepthook не должна приводить к зацикливанию
            logger_mod._debug_sys_excepthook(exc_type, exc_val, exc_tb)
            raise ValueError("toast widget exploded")

        logger_mod.set_qt_event_loop_active(True)
        logger_mod.register_unhandled_ui_callback(_faulty_cb, min_interval_sec=0.0)
        try:
            raise RuntimeError("outer-err")
        except RuntimeError as exc:
            logger_mod._debug_sys_excepthook(type(exc), exc, exc.__traceback__)

        self.assertEqual(invocations, 1)
        self.assertFalse(logger_mod._IN_EXCEPTHOOK)

    def test_callback_skipped_when_qt_loop_inactive(self):
        cb = MagicMock()
        orig = MagicMock()
        logger_mod.set_qt_event_loop_active(False)
        logger_mod.register_unhandled_ui_callback(cb, min_interval_sec=5.0)
        logger_mod._ORIG_SYS_EXCEPTHOOK = orig

        try:
            raise RuntimeError("startup-err")
        except RuntimeError as exc:
            logger_mod._debug_sys_excepthook(type(exc), exc, exc.__traceback__)

        cb.assert_not_called()
        orig.assert_called_once()


class TestCliConvertLogsTraceback(unittest.TestCase):
    def test_cmd_convert_corrupt_cbz_writes_traceback_to_versto_log(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            data_dir = os.path.join(tmpdir, "data")
            os.makedirs(data_dir, exist_ok=True)
            corrupt_cbz = os.path.join(tmpdir, "broken.cbz")
            with open(corrupt_cbz, "wb") as f:
                f.write(b"not-a-valid-zip-archive")

            # Сбрасываем инициализацию логгера, чтобы гарантированно записать в data_dir/versto.log
            root_logger = logger_mod.logging.getLogger("versto")
            saved_handlers = list(root_logger.handlers)
            saved_filters = list(root_logger.filters)
            saved_init = logger_mod._LOGGING_INITIALIZED
            saved_path = logger_mod._LOG_FILE_PATH
            saved_fh = logger_mod._FILE_HANDLER
            try:
                for h in list(root_logger.handlers):
                    root_logger.removeHandler(h)
                logger_mod._LOGGING_INITIALIZED = False
                logger_mod._FILE_HANDLER = None

                args = argparse.Namespace(
                    data_dir=data_dir,
                    fbc="",
                    debug_log=False,
                    inputs=[corrupt_cbz],
                    to="epub",
                    out=tmpdir,
                    profile="",
                    preset="",
                    no_cover=False,
                    skip_existing=False,
                    pdf_mode="auto",
                    debug=False,
                )
                with patch.dict(os.environ, {"VERSTO_DISABLE_FILE_LOG": "0"}, clear=False):
                    rc = versto_cli.cmd_convert(args)

                self.assertEqual(rc, 1)
                logger_mod._flush_all_handlers()
                log_path = os.path.join(data_dir, "versto.log")
                self.assertTrue(os.path.isfile(log_path))
                with open(log_path, encoding="utf-8") as lf:
                    log_text = lf.read()
                self.assertIn("CLI convert failed for", log_text)
                self.assertIn("Traceback (most recent call last):", log_text)
            finally:
                for h in list(root_logger.handlers):
                    root_logger.removeHandler(h)
                    try:
                        h.close()
                    except (OSError, ValueError):
                        pass
                for h in saved_handlers:
                    root_logger.addHandler(h)
                root_logger.filters[:] = saved_filters
                logger_mod._LOGGING_INITIALIZED = saved_init
                logger_mod._LOG_FILE_PATH = saved_path
                logger_mod._FILE_HANDLER = saved_fh


if __name__ == "__main__":
    unittest.main()
