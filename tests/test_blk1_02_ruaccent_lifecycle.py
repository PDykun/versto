"""Regression tests for BLK1-02 (LEAK-001): RUAccent idle release and cleanup."""

from __future__ import annotations

import sys
import time
import types
import unittest
from unittest import mock

import core.ai.tts as tts_mod
import core.ai.tts_text as tts_text


class _FakeRUAccent:
    load_calls = 0

    def __init__(self) -> None:
        self.loaded = False

    def load(self, **_kwargs) -> None:
        type(self).load_calls += 1
        self.loaded = True

    def process_all(self, text: str) -> str:
        return text


class TestRuAccentLifecycle(unittest.TestCase):
    def setUp(self) -> None:
        _FakeRUAccent.load_calls = 0
        tts_text.release_ruaccent_instance()
        self._fake_mod = types.ModuleType("ruaccent")
        self._fake_mod.RUAccent = _FakeRUAccent  # type: ignore[attr-defined]
        self._prev_mod = sys.modules.get("ruaccent")
        sys.modules["ruaccent"] = self._fake_mod

    def tearDown(self) -> None:
        tts_text.release_ruaccent_instance()
        if self._prev_mod is None:
            sys.modules.pop("ruaccent", None)
        else:
            sys.modules["ruaccent"] = self._prev_mod

    def test_schedule_release_frees_instance_and_reloads_on_demand(self) -> None:
        inst1 = tts_text._get_ruaccent_instance()
        self.assertIsInstance(inst1, _FakeRUAccent)
        self.assertIs(tts_text._RUACCENT_INSTANCE, inst1)
        self.assertEqual(_FakeRUAccent.load_calls, 1)

        tts_text.schedule_ruaccent_release(0.05)
        time.sleep(0.15)

        self.assertIsNone(tts_text._RUACCENT_INSTANCE)
        self.assertFalse(tts_text._RUACCENT_CHECKED)

        inst2 = tts_text._get_ruaccent_instance()
        self.assertIsInstance(inst2, _FakeRUAccent)
        self.assertIsNot(inst1, inst2)
        self.assertEqual(_FakeRUAccent.load_calls, 2)

    def test_get_instance_cancels_pending_release_timer(self) -> None:
        inst1 = tts_text._get_ruaccent_instance()
        self.assertIsNotNone(inst1)

        tts_text.schedule_ruaccent_release(0.12)
        # Re-acquiring before timer fires must cancel the pending release.
        inst2 = tts_text._get_ruaccent_instance()
        self.assertIs(inst1, inst2)
        self.assertIsNone(tts_text._RUACCENT_RELEASE_TIMER)

        time.sleep(0.18)
        self.assertIs(tts_text._RUACCENT_INSTANCE, inst1)
        self.assertEqual(_FakeRUAccent.load_calls, 1)

    def test_export_book_to_m4b_schedules_release_even_on_error(self) -> None:
        with (
            mock.patch.object(tts_mod, "find_ffmpeg_binary", return_value=None),
            mock.patch.object(tts_mod, "schedule_ruaccent_release") as sched_mock,
        ):
            with self.assertRaises(tts_mod.TtsError):
                tts_mod.export_book_to_m4b(b"<FictionBook/>", "/tmp/out.m4b")
            sched_mock.assert_called_once_with(120.0)

    def test_disabling_ai_tts_ruaccent_setting_releases_immediately(self) -> None:
        from ui.controllers.ai_settings_controller import AiSettingsControllerMixin

        class _DummyCtrl(AiSettingsControllerMixin):
            def __init__(self) -> None:
                self.app_settings = {"ai_tts_ruaccent": "true"}

            def save_app_settings(self) -> None:
                pass

            def _schedule_settings_save(self, update_fbc_config: bool = False) -> None:
                pass

            def refresh_settings_visibility(self) -> None:
                pass

            def refresh_ai_ollama_controls(self) -> None:
                pass

            def refresh_ai_status_badges(self) -> None:
                pass

        self.assertIsNotNone(tts_text._get_ruaccent_instance())
        ctrl = _DummyCtrl()
        ctrl.on_ai_setting_changed("ai_tts_ruaccent", False)
        self.assertIsNone(tts_text._RUACCENT_INSTANCE)


if __name__ == "__main__":
    unittest.main()
