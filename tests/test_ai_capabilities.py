"""Unit tests for modular AI service toggles, capability resolver, migration 285, and UI gating."""

from __future__ import annotations

import json
import os
import tempfile
import unittest

from core.ai.capabilities import (
    get_all_ai_statuses,
    get_image_status,
    get_llm_status,
    get_tts_status,
)
from core.config import get_default_app_settings
from core.migrations import run_startup_migrations


class TestAiCapabilities(unittest.TestCase):
    def test_defaults_all_services_disabled(self):
        cfg = get_default_app_settings()
        self.assertEqual(cfg["ai_enabled"], "false")
        self.assertEqual(cfg["ai_llm_enabled"], "false")
        self.assertEqual(cfg["ai_image_enabled"], "false")
        self.assertEqual(cfg["ai_tts_enabled"], "false")

        statuses = get_all_ai_statuses(cfg, lang="ru")
        for svc, st in statuses.items():
            self.assertFalse(st.enabled, svc)
            self.assertFalse(st.ready, svc)
            self.assertEqual(st.reason_code, "master_disabled", svc)
            self.assertTrue(st.message, svc)

    def test_master_on_but_service_toggles_off(self):
        cfg = get_default_app_settings()
        cfg["ai_enabled"] = "true"
        statuses = get_all_ai_statuses(cfg, lang="en")
        for svc, st in statuses.items():
            self.assertFalse(st.enabled, svc)
            self.assertFalse(st.ready, svc)
            self.assertEqual(st.reason_code, "service_disabled", svc)
            self.assertIn("Settings", st.message)

    def test_llm_status_transitions(self):
        cfg = get_default_app_settings()
        cfg["ai_enabled"] = "true"
        cfg["ai_llm_enabled"] = "true"

        # Empty model -> missing_model
        st = get_llm_status(cfg, lang="ru")
        self.assertTrue(st.enabled)
        self.assertFalse(st.ready)
        self.assertEqual(st.reason_code, "missing_model")

        # Local endpoints blocked -> local_disabled
        cfg["ai_llm_model"] = "qwen2.5:7b"
        cfg["ai_allow_local_endpoints"] = "false"
        st = get_llm_status(cfg, lang="ru")
        self.assertFalse(st.ready)
        self.assertEqual(st.reason_code, "local_disabled")

        # Local endpoints allowed + model set -> ready
        cfg["ai_allow_local_endpoints"] = "true"
        st = get_llm_status(cfg, lang="ru")
        self.assertTrue(st.ready)
        self.assertEqual(st.reason_code, "ready")

        # Cloud provider without API key -> missing_api_key
        cfg["ai_llm_provider"] = "openai"
        cfg["ai_llm_api_key"] = ""
        st = get_llm_status(cfg, lang="en")
        self.assertFalse(st.ready)
        self.assertEqual(st.reason_code, "missing_api_key")

        # Cloud provider with API key -> ready
        cfg["ai_llm_api_key"] = "sk-test-token"
        st = get_llm_status(cfg, lang="en")
        self.assertTrue(st.ready)
        self.assertEqual(st.reason_code, "ready")

    def test_image_status_transitions(self):
        cfg = get_default_app_settings()
        cfg["ai_enabled"] = "true"
        cfg["ai_image_enabled"] = "true"

        # Default comfyui + local allowed -> ready
        st = get_image_status(cfg, lang="ru")
        self.assertTrue(st.ready)
        self.assertEqual(st.reason_code, "ready")

        # Local endpoints disabled -> local_disabled
        cfg["ai_allow_local_endpoints"] = "false"
        st = get_image_status(cfg, lang="ru")
        self.assertFalse(st.ready)
        self.assertEqual(st.reason_code, "local_disabled")

        # OpenAI Images without key -> missing_api_key
        cfg["ai_image_provider"] = "openai_images"
        cfg["ai_image_api_key"] = ""
        st = get_image_status(cfg, lang="en")
        self.assertFalse(st.ready)
        self.assertEqual(st.reason_code, "missing_api_key")

        cfg["ai_image_api_key"] = "sk-img"
        st = get_image_status(cfg, lang="en")
        self.assertTrue(st.ready)

    def test_tts_status_transitions(self):
        cfg = get_default_app_settings()
        cfg["ai_enabled"] = "true"
        cfg["ai_tts_enabled"] = "true"

        # Kokoro local ready
        st = get_tts_status(cfg, lang="ru")
        self.assertTrue(st.ready)

        # Local endpoints disabled blocks localhost kokoro
        cfg["ai_allow_local_endpoints"] = "false"
        st = get_tts_status(cfg, lang="ru")
        self.assertFalse(st.ready)
        self.assertEqual(st.reason_code, "local_disabled")

        # Piper requires .onnx model path
        cfg["ai_tts_engine"] = "piper"
        cfg["ai_tts_model"] = ""
        st = get_tts_status(cfg, lang="ru")
        self.assertFalse(st.ready)
        self.assertEqual(st.reason_code, "missing_model")

        cfg["ai_tts_model"] = "/tmp/ru_RU-dmitri-medium.onnx"
        st = get_tts_status(cfg, lang="ru")
        self.assertTrue(st.ready)

        # Edge-TTS and system TTS ready when enabled
        cfg["ai_tts_engine"] = "edge_tts"
        self.assertTrue(get_tts_status(cfg, lang="en").ready)
        cfg["ai_tts_engine"] = "system"
        self.assertTrue(get_tts_status(cfg, lang="en").ready)

    def test_legacy_minimal_dict_inherits_ai_enabled(self):
        minimal = {
            "ai_enabled": "true",
            "ai_allow_local_endpoints": "true",
            "ai_llm_provider": "ollama",
            "ai_llm_model": "qwen2.5:7b",
            "ai_image_provider": "comfyui",
            "ai_tts_engine": "system",
        }
        self.assertTrue(get_llm_status(minimal).ready)
        self.assertTrue(get_image_status(minimal).ready)
        self.assertTrue(get_tts_status(minimal).ready)


class TestAiToggleMigration285(unittest.TestCase):
    def test_migration_enables_only_configured_services_for_legacy_ai_users(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundled = os.path.join(tmp, "bundled")
            presets = os.path.join(tmp, "presets")
            os.makedirs(bundled)
            os.makedirs(presets)
            settings_path = os.path.join(tmp, "settings.json")

            # Legacy user had AI enabled and configured Ollama LLM, but never configured Image AI or TTS
            legacy = {
                "ai_enabled": "true",
                "ai_allow_local_endpoints": "true",
                "ai_llm_provider": "ollama",
                "ai_llm_base_url": "http://localhost:11434",
                "ai_llm_model": "qwen2.5:7b",
                "ai_image_provider": "comfyui",
                "ai_image_base_url": "http://localhost:8188",
                "ai_image_model": "",
                "ai_tts_engine": "kokoro",
                "ai_tts_base_url": "http://localhost:8880",
                "ai_tts_voice": "",
                "ai_tts_model": "",
            }
            with open(settings_path, "w", encoding="utf-8") as fh:
                json.dump(legacy, fh)

            report = run_startup_migrations(
                tmp,
                bundled,
                presets,
                settings_path=settings_path,
                current_build=285,
            )
            self.assertIn("285_split_ai_service_toggles", report.applied_migrations)

            with open(settings_path, encoding="utf-8") as fh:
                migrated = json.load(fh)
            self.assertEqual(migrated["ai_llm_enabled"], "true")
            self.assertEqual(migrated["ai_image_enabled"], "false")
            self.assertEqual(migrated["ai_tts_enabled"], "false")

    def test_migration_skips_when_ai_disabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundled = os.path.join(tmp, "bundled")
            presets = os.path.join(tmp, "presets")
            os.makedirs(bundled)
            os.makedirs(presets)
            settings_path = os.path.join(tmp, "settings.json")
            with open(settings_path, "w", encoding="utf-8") as fh:
                json.dump({"ai_enabled": "false", "ai_llm_model": "qwen2.5:7b"}, fh)

            run_startup_migrations(
                tmp,
                bundled,
                presets,
                settings_path=settings_path,
                current_build=285,
            )
            with open(settings_path, encoding="utf-8") as fh:
                migrated = json.load(fh)
            self.assertNotIn("ai_llm_enabled", migrated)


class TestAiUiGatingSmoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def test_menu_gating_xray_active_and_tts_disabled_with_tooltips(self):
        from PyQt6.QtWidgets import QMenu

        from ui.controllers.queue_controller import QueueController

        class _DummyWin(QueueController):
            def __init__(self, settings):
                self.app_settings = settings

        cfg = get_default_app_settings()
        cfg["ai_enabled"] = "true"
        cfg["ai_llm_enabled"] = "true"
        cfg["ai_llm_model"] = ""  # LLM not configured
        cfg["ai_tts_enabled"] = "false"  # TTS off

        win = _DummyWin(cfg)
        menu = QMenu()
        act_xray = menu.addAction("X-Ray")
        act_audio = menu.addAction("TTS")
        win._configure_ai_menu_actions(menu, act_xray, act_audio)

        self.assertTrue(menu.toolTipsVisible())
        self.assertTrue(act_xray.isEnabled())
        self.assertNotEqual(act_xray.toolTip(), act_xray.text())
        self.assertFalse(act_audio.isEnabled())
        self.assertNotEqual(act_audio.toolTip(), act_audio.text())

        # Enable TTS -> act_audio becomes enabled with default (no warning) tooltip
        cfg["ai_tts_enabled"] = "true"
        cfg["ai_tts_engine"] = "system"
        cfg["ai_llm_model"] = "qwen2.5:7b"
        win._configure_ai_menu_actions(menu, act_xray, act_audio)
        self.assertTrue(act_xray.isEnabled())
        self.assertEqual(act_xray.toolTip(), act_xray.text())
        self.assertTrue(act_audio.isEnabled())
        self.assertEqual(act_audio.toolTip(), act_audio.text())

    def test_cover_studio_disables_generate_when_image_ai_off(self):
        from ui.dialogs.cover_studio import CoverStudioDialog

        cfg = get_default_app_settings()
        cfg["ai_enabled"] = "true"
        cfg["ai_llm_enabled"] = "true"
        cfg["ai_llm_model"] = "qwen2.5:7b"
        cfg["ai_image_enabled"] = "false"

        dlg = CoverStudioDialog(None, book_data={"meta": {"title": "Test"}}, app_settings=cfg)
        try:
            self.assertFalse(dlg.btn_ai_generate.isEnabled())
            self.assertTrue(dlg.btn_ai_generate.toolTip())
            self.assertTrue(dlg.btn_ai_prompt.isEnabled())
            self.assertEqual(dlg.btn_ai_prompt.toolTip(), "")
        finally:
            dlg.close()
            dlg.deleteLater()

    def test_xray_dialog_disables_llm_checkbox_when_llm_not_ready(self):
        from ui.dialogs.xray_dialog import XRayDialog

        cfg = get_default_app_settings()
        cfg["ai_enabled"] = "true"
        cfg["ai_llm_enabled"] = "true"
        cfg["ai_llm_model"] = ""

        sample_fb2 = b'<?xml version="1.0" encoding="utf-8"?><FictionBook><body><section><p>Test</p></section></body></FictionBook>'
        dlg = XRayDialog(None, "Test Book", sample_fb2, app_settings=cfg)
        try:
            self.assertFalse(dlg.chk_xray_llm.isEnabled())
            self.assertFalse(dlg.chk_xray_llm.isChecked())
            self.assertTrue(dlg.chk_xray_llm.toolTip())
        finally:
            dlg.close()
            dlg.deleteLater()

    def test_ai_settings_combos_hide_local_providers_when_local_disabled(self):
        from types import SimpleNamespace

        from PyQt6.QtWidgets import QVBoxLayout, QWidget

        from ui.controllers.ai_settings_controller import AiSettingsControllerMixin
        from ui.pages.settings.ai import _build_ai_section
        from ui.pages.settings.common import SettingsBuildRegistry

        class _DummySettingsWin(AiSettingsControllerMixin, QWidget):
            def __init__(self, settings):
                super().__init__()
                self.app_settings = settings
                self.base_dir = tempfile.gettempdir()
                self.saved_count = 0
                self.visibility_refreshed = 0

            def save_app_settings(self):
                self.saved_count += 1

            def _schedule_settings_save(self, update_fbc_config=False):
                self.saved_count += 1

            def refresh_settings_visibility(self):
                self.visibility_refreshed += 1

        cfg = get_default_app_settings()
        cfg["ai_enabled"] = "true"
        cfg["ai_allow_local_endpoints"] = "true"
        cfg["ai_llm_provider"] = "ollama"
        cfg["ai_image_provider"] = "comfyui"
        cfg["ai_tts_engine"] = "kokoro"

        win = _DummySettingsWin(cfg)
        try:
            lay = QVBoxLayout(win)
            registry = SettingsBuildRegistry()
            ai_refs = _build_ai_section(win, lay, registry)
            win.views = SimpleNamespace(settings=ai_refs)

            llm_items_all = [ai_refs.ai_llm_provider_combo.itemData(i) for i in range(ai_refs.ai_llm_provider_combo.count())]
            img_items_all = [ai_refs.ai_image_provider_combo.itemData(i) for i in range(ai_refs.ai_image_provider_combo.count())]
            tts_items_all = [ai_refs.ai_tts_engine_combo.itemData(i) for i in range(ai_refs.ai_tts_engine_combo.count())]
            self.assertIn("ollama", llm_items_all)
            self.assertIn("comfyui", img_items_all)
            self.assertIn("kokoro", tts_items_all)

            # Отключаем локальные серверы AI -> в комбобоксах только облачные сервисы
            win.on_ai_setting_changed("ai_allow_local_endpoints", "false")
            llm_items_cloud = [ai_refs.ai_llm_provider_combo.itemData(i) for i in range(ai_refs.ai_llm_provider_combo.count())]
            img_items_cloud = [ai_refs.ai_image_provider_combo.itemData(i) for i in range(ai_refs.ai_image_provider_combo.count())]
            tts_items_cloud = [ai_refs.ai_tts_engine_combo.itemData(i) for i in range(ai_refs.ai_tts_engine_combo.count())]
            self.assertEqual(llm_items_cloud, ["openai", "openrouter", "gemini"])
            self.assertEqual(img_items_cloud, ["openai_images"])
            self.assertEqual(tts_items_cloud, ["edge_tts"])
            self.assertEqual(ai_refs.ai_llm_provider_combo.currentData(), "openai")
            self.assertEqual(ai_refs.ai_image_provider_combo.currentData(), "openai_images")
            self.assertEqual(ai_refs.ai_tts_engine_combo.currentData(), "edge_tts")
            self.assertEqual(ai_refs.ai_llm_url_edit.text(), "https://api.openai.com/v1")
            self.assertEqual(ai_refs.ai_image_url_edit.text(), "https://api.openai.com/v1")

            # Включаем обратно -> локальные провайдеры возвращаются, текущий облачный выбор сохраняется
            win.on_ai_setting_changed("ai_allow_local_endpoints", "true")
            llm_items_restored = [ai_refs.ai_llm_provider_combo.itemData(i) for i in range(ai_refs.ai_llm_provider_combo.count())]
            self.assertIn("ollama", llm_items_restored)
            self.assertIn("openai", llm_items_restored)
            self.assertEqual(ai_refs.ai_llm_provider_combo.currentData(), "openai")
        finally:
            win.close()
            win.deleteLater()

    def test_audiobook_dialog_hides_local_tts_engines_when_local_disabled(self):
        from ui.dialogs.audiobook_dialog import AudiobookDialog

        cfg = get_default_app_settings()
        cfg["ai_enabled"] = "true"
        cfg["ai_tts_enabled"] = "true"
        cfg["ai_allow_local_endpoints"] = "false"
        cfg["ai_tts_engine"] = "kokoro"

        sample_fb2 = b'<?xml version="1.0" encoding="utf-8"?><FictionBook><body><section><p>Test</p></section></body></FictionBook>'
        dlg = AudiobookDialog(None, "Test Book", sample_fb2, app_settings=cfg, chapters=[])
        try:
            engines = [dlg.combo_engine.itemData(i) for i in range(dlg.combo_engine.count())]
            self.assertEqual(engines, ["edge_tts"])
            self.assertEqual(dlg.combo_engine.currentData(), "edge_tts")
        finally:
            dlg.close()
            dlg.deleteLater()


if __name__ == "__main__":
    unittest.main()
