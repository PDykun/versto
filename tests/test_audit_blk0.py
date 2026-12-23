"""Регрессионные тесты для блока исправлений BLK-0 из .work/FINAL_AUDIT_REPORT.md."""

from __future__ import annotations

import json
import os
import tempfile
import time
import types
import unittest
from unittest import mock

from core.comic_converter import _load_page_as_pdf_jpeg
from core.fb2cng_yaml_config import cleanup_stale_temp_dirs
from core.lan_kosync_handler import _LanKosyncHandlerMixin
from core.plugins.manager import PLUGIN_STATUS_DISABLED, PluginManager
from core.plugins.manifest import PLUGIN_API_VERSION


class _FakeKosyncHandler(_LanKosyncHandlerMixin):
    def __init__(self, body: dict):
        self._body = body
        self.responses: list[tuple[int, dict]] = []
        self.headers = {}
        self.client_address = ("127.0.0.1", 12345)

    def _owner(self):
        return self._owner_obj

    def _send_kosync_json(self, status, payload, *, head_only=False, extra_headers=None):
        self.responses.append((int(status), payload))

    def _read_kosync_json_body(self):
        return self._body, None, ""


class TestAuditBlk0(unittest.TestCase):
    def test_kosync_rejects_non_finite_percentage(self) -> None:
        store = mock.MagicMock()
        for bad_val in ("nan", "inf", "-inf", float("nan"), float("inf"), float("-inf")):
            handler = _FakeKosyncHandler({"document": "abc123", "progress": "p1", "percentage": bad_val})
            handler._owner_obj = types.SimpleNamespace(
                kosync_enabled=True,
                auth_mode="none",
                user_state_store=store,
                _clear_auth_failures=lambda _ip: None,
                _emit_transfer=lambda **_kw: None,
            )
            handler._handle_kosync_request(["syncs", "progress"], method="PUT")
            self.assertEqual(len(handler.responses), 1)
            self.assertEqual(handler.responses[0][0], 400, f"bad_val={bad_val!r}")
        store.upsert_kosync_progress.assert_not_called()

    def test_plugin_manager_fail_closed_when_app_settings_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pdir = os.path.join(tmp, "demo_plug")
            os.makedirs(pdir, exist_ok=True)
            with open(os.path.join(pdir, "plugin.json"), "w", encoding="utf-8") as fh:
                json.dump(
                    {
                        "id": "demo_plug",
                        "name": "Demo Plug",
                        "version": "1.0.0",
                        "api_version": PLUGIN_API_VERSION,
                        "entry": "plugin.py",
                        "capabilities": ["catalog"],
                    },
                    fh,
                )
            with open(os.path.join(pdir, "plugin.py"), "w", encoding="utf-8") as fh:
                fh.write("raise RuntimeError('must not execute without opt-in')\n")

            mgr = PluginManager(tmp, app_settings=None)
            records = mgr.discover_and_load()
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0].status, PLUGIN_STATUS_DISABLED)
            self.assertFalse(records[0].enabled)

    def test_plugin_manager_remove_cleans_disabled_and_approved(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pdir = os.path.join(tmp, "demo_plug")
            os.makedirs(pdir, exist_ok=True)
            with open(os.path.join(pdir, "plugin.json"), "w", encoding="utf-8") as fh:
                json.dump(
                    {
                        "id": "demo_plug",
                        "name": "Demo Plug",
                        "version": "1.0.0",
                        "api_version": PLUGIN_API_VERSION,
                        "entry": "plugin.py",
                        "capabilities": ["catalog"],
                    },
                    fh,
                )
            with open(os.path.join(pdir, "plugin.py"), "w", encoding="utf-8") as fh:
                fh.write("def register(ctx):\n    pass\n")

            settings = {
                "plugins_enabled": "false",
                "plugins_approved": ["demo_plug"],
                "plugins_disabled": ["demo_plug"],
            }
            mgr = PluginManager(tmp, app_settings=settings)
            self.assertTrue(mgr.remove_plugin("demo_plug"))
            self.assertNotIn("demo_plug", settings["plugins_approved"])
            self.assertNotIn("demo_plug", settings["plugins_disabled"])

    def test_load_page_as_pdf_jpeg_closes_image_on_load_error(self) -> None:
        fake_im = mock.MagicMock()
        fake_im.load.side_effect = OSError("truncated image")
        with mock.patch("core.comic_converter.Image.open", return_value=fake_im):
            with self.assertRaises(OSError):
                _load_page_as_pdf_jpeg("dummy.jpg", "image/jpeg")
        fake_im.close.assert_called_once()

    def test_cleanup_stale_temp_dirs_covers_all_active_prefixes(self) -> None:
        expected_prefixes = (
            "versto_update_",
            "fbc_preview_",
            "fbc_gui_update_",
            "fbc_lan_cache_",
            "fbc_clean_",
            "fbc_cbr_inspect_",
            "fbc_comic_omni_work_",
            "fbc_cbr_unpack_",
            "fbc_batch_res_",
            "fbc_src_",
            "versto_ovr_",
            "fbc_lib_sync_",
            "fbc_webview2_profile_",
        )
        old_ts = time.time() - 90000
        with tempfile.TemporaryDirectory() as root:
            for pref in expected_prefixes:
                d = os.path.join(root, f"{pref}stale")
                os.makedirs(d)
                os.utime(d, (old_ts, old_ts))
            removed = cleanup_stale_temp_dirs(max_age_sec=3600, temp_root=root)
            self.assertEqual(removed, len(expected_prefixes))
            self.assertEqual(os.listdir(root), [])


if __name__ == "__main__":
    unittest.main()
