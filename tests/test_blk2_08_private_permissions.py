"""Регрессионные тесты прав доступа 0o600/0o700 для логов, БД и приватных конфигов (BLK2-08)."""

from __future__ import annotations

import logging
import os
import stat
import sys
import tempfile
import unittest
from unittest import mock

from core.fb2cng_local import FBC_VERIFIED_CACHE_FILE, _save_verified_cache
from core.logger import _PrivateRotatingFileHandler
from core.online_libraries.storage import OnlineLibraryCatalogIndex
from core.user_state import UserStateStore


@unittest.skipUnless(os.name == "posix", "POSIX file mode checks apply on macOS/Linux only")
class TestBlk208PrivatePermissions(unittest.TestCase):
    def test_private_rotating_file_handler_keeps_0600_after_rollover(self):
        with tempfile.TemporaryDirectory() as td:
            log_path = os.path.join(td, "versto.log")
            handler = _PrivateRotatingFileHandler(
                log_path,
                maxBytes=64,
                backupCount=2,
                encoding="utf-8",
            )
            try:
                rec = logging.LogRecord(
                    name="versto.test",
                    level=logging.INFO,
                    pathname=__file__,
                    lineno=1,
                    msg="first line " + ("x" * 80),
                    args=(),
                    exc_info=None,
                )
                handler.emit(rec)
                self.assertEqual(stat.S_IMODE(os.stat(log_path).st_mode), 0o600)

                handler.doRollover()
                handler.emit(rec)
                self.assertEqual(stat.S_IMODE(os.stat(log_path).st_mode), 0o600)
                backup_path = f"{log_path}.1"
                self.assertTrue(os.path.isfile(backup_path))
                self.assertEqual(stat.S_IMODE(os.stat(backup_path).st_mode), 0o600)
            finally:
                handler.close()

    def test_sqlite_dbs_and_fbc_verified_json_have_0600(self):
        with tempfile.TemporaryDirectory() as td:
            user_db = os.path.join(td, "user_state.db")
            with UserStateStore(user_db) as store:
                store.set_status("inpx:1", "reading")
            self.assertEqual(stat.S_IMODE(os.stat(user_db).st_mode), 0o600)
            for suffix in ("-wal", "-shm"):
                side = f"{user_db}{suffix}"
                if os.path.exists(side):
                    self.assertEqual(stat.S_IMODE(os.stat(side).st_mode), 0o600)

            cat_db = os.path.join(td, "online_catalog.db")
            OnlineLibraryCatalogIndex(cat_db)
            self.assertEqual(stat.S_IMODE(os.stat(cat_db).st_mode), 0o600)
            for suffix in ("-wal", "-shm"):
                side = f"{cat_db}{suffix}"
                if os.path.exists(side):
                    self.assertEqual(stat.S_IMODE(os.stat(side).st_mode), 0o600)

            _save_verified_cache(
                td,
                {"version": "2.1.1", "md5": "a" * 32, "sha256": "b" * 64},
            )
            verified_path = os.path.join(td, FBC_VERIFIED_CACHE_FILE)
            self.assertEqual(stat.S_IMODE(os.stat(verified_path).st_mode), 0o600)

    def test_setup_app_environment_sets_0700_on_user_data_dir(self):
        from ui.app_runtime import setup_app_environment

        with tempfile.TemporaryDirectory() as td:
            bundle_dir = os.path.join(td, "bundle")
            home_dir = os.path.join(td, "home")
            os.makedirs(bundle_dir, exist_ok=True)
            os.makedirs(home_dir, exist_ok=True)
            with (
                mock.patch.object(sys, "frozen", True, create=True),
                mock.patch.object(sys, "_MEIPASS", bundle_dir, create=True),
                mock.patch.dict(os.environ, {"HOME": home_dir}),
                mock.patch("ui.app_runtime.resolve_local_fbc", return_value=None),
                mock.patch("ui.app_runtime.migrate_from_legacy_fbc_gui"),
                mock.patch("ui.app_runtime.migrate_fbc_config_211"),
                mock.patch("ui.app_runtime.run_startup_migrations", return_value=None),
            ):
                env_paths, _ = setup_app_environment()
                user_data_dir = env_paths[0]
                self.assertEqual(stat.S_IMODE(os.stat(user_data_dir).st_mode), 0o700)


if __name__ == "__main__":
    unittest.main()
