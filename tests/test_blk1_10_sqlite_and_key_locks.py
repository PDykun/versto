"""Регрессионные тесты BLK1-10: утечки SQLite-соединений и _LanConversionCache._key_locks."""

import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import core.ai.cache as ai_cache_mod
import core.reader_sync.kobo_reader as kobo_reader
from core.lan_http_utils import _LanConversionCache


class _FakeConn:
    def __init__(self, *, fail_on_execute: bool = False):
        self.row_factory = None
        self.closed = False
        self._fail_on_execute = fail_on_execute

    def execute(self, _sql, *_args):
        if self._fail_on_execute:
            raise sqlite3.OperationalError("simulated failure")
        return self

    def fetchone(self):
        return (1,)

    def fetchall(self):
        return []

    def commit(self):
        pass

    def close(self):
        self.closed = True


class TestBlk110SqliteAndKeyLocks(unittest.TestCase):
    def test_open_kobo_readonly_closes_first_conn_on_fallback(self):
        first = _FakeConn(fail_on_execute=True)
        second = _FakeConn(fail_on_execute=False)
        conns = iter([first, second])

        with patch.object(kobo_reader.sqlite3, "connect", side_effect=lambda *_a, **_kw: next(conns)):
            res = kobo_reader._open_kobo_readonly("/tmp/KoboReader.sqlite")

        self.assertIs(res, second)
        self.assertTrue(first.closed)
        self.assertFalse(second.closed)

    def test_ai_cache_ensure_open_closes_conn_on_pragma_error(self):
        fake = _FakeConn(fail_on_execute=True)
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "ai_cache.sqlite"
            with (
                patch.object(ai_cache_mod.sqlite3, "connect", return_value=fake),
                self.assertRaises(sqlite3.OperationalError),
            ):
                ai_cache_mod.AiCache(str(db_path))
        self.assertTrue(fake.closed)

    def test_lan_conversion_cache_clears_key_lock_on_converter_error(self):
        cache = _LanConversionCache(max_files=2)
        try:
            def _boom(_out_dir, _cancel_ev):
                raise RuntimeError("conversion failed")

            with self.assertRaises(RuntimeError):
                cache.get_or_convert("bad-key-1", _boom)

            self.assertEqual(len(cache._key_locks), 0)
            self.assertEqual(len(cache._entries), 0)
        finally:
            cache.cleanup()


if __name__ == "__main__":
    unittest.main()
