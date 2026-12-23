"""Регрессионные тесты для блока исправлений BLK-2 (SHA-256 пиннинг плагинов)."""

from __future__ import annotations

import json
import os
import tempfile
import unittest

from core.plugins.manager import PLUGIN_STATUS_ERROR, PLUGIN_STATUS_LOADED, PluginManager
from core.plugins.manifest import PLUGIN_API_VERSION


def _write_plugin(root: str, pid: str, code: str) -> str:
    pdir = os.path.join(root, pid)
    os.makedirs(pdir, exist_ok=True)
    with open(os.path.join(pdir, "plugin.json"), "w", encoding="utf-8") as fh:
        json.dump(
            {
                "id": pid,
                "name": pid,
                "version": "1.0.0",
                "api_version": PLUGIN_API_VERSION,
                "entry": "plugin.py",
                "capabilities": ["catalog"],
            },
            fh,
        )
    entry = os.path.join(pdir, "plugin.py")
    with open(entry, "w", encoding="utf-8") as fh:
        fh.write(code)
    return entry


class TestAuditBlk2(unittest.TestCase):
    def test_approved_plugin_hash_pinned_blocks_tamper_and_reapproves(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            entry = _write_plugin(tmp, "pin_demo", "def register(ctx):\n    pass\n")
            settings: dict = {
                "plugins_enabled": "true",
                "plugins_approved": ["pin_demo"],
            }
            mgr = PluginManager(tmp, app_settings=settings)
            recs = mgr.discover_and_load()
            self.assertEqual(recs[0].status, PLUGIN_STATUS_LOADED)
            self.assertIn("pin_demo", settings.get("plugins_approved_hashes", {}))
            old_hash = settings["plugins_approved_hashes"]["pin_demo"]

            # Подмена 1 байта в entry-point после одобрения должна блокировать загрузку
            with open(entry, "w", encoding="utf-8") as fh:
                fh.write("def register(ctx):\n    pass  # modified\n")
            recs2 = mgr.discover_and_load()
            self.assertEqual(recs2[0].status, PLUGIN_STATUS_ERROR)
            self.assertFalse(recs2[0].enabled)

            # Повторное явное подтверждение обновляет хеш и загружает плагин
            rec3 = mgr.set_plugin_enabled("pin_demo", True)
            self.assertIsNotNone(rec3)
            self.assertEqual(rec3.status, PLUGIN_STATUS_LOADED)
            self.assertNotEqual(settings["plugins_approved_hashes"]["pin_demo"], old_hash)

            # Удаление плагина очищает хеш из настроек
            self.assertTrue(mgr.remove_plugin("pin_demo"))
            self.assertNotIn("pin_demo", settings.get("plugins_approved_hashes", {}))


if __name__ == "__main__":
    unittest.main()
