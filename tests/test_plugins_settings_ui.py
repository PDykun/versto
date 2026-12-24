"""UI- и контроллерные тесты секции «Внешние плагины» в Настройках."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
import zipfile
from types import SimpleNamespace
from unittest.mock import patch

from PyQt6.QtWidgets import QApplication, QCheckBox, QVBoxLayout, QWidget

from core.metadata_providers import list_metadata_provider_ids
from core.online_libraries.base import list_provider_descriptors
from core.plugins.manager import (
    PLUGIN_STATUS_DISABLED,
    PLUGIN_STATUS_ERROR,
    PLUGIN_STATUS_INCOMPATIBLE,
    PLUGIN_STATUS_LOADED,
    PluginManager,
    PluginRecord,
)
from core.plugins.manifest import PluginManifest
from ui.controllers.plugins_settings_controller import PluginsSettingsControllerMixin
from ui.pages.settings.automation import _build_metadata_lookup_section
from ui.pages.settings.common import SettingsBuildRegistry, apply_settings_filter_and_visibility
from ui.pages.settings.plugins import _build_plugins_section

_APP = QApplication.instance() or QApplication([])


def _make_plugin_zip(
    zip_path: str,
    *,
    plugin_id: str = "demo_meta_plug",
    name: str = "Demo Meta Plugin",
    version: str = "1.0.0",
    provider_id: str = "plugin_demo_meta",
) -> str:
    manifest = {
        "id": plugin_id,
        "name": name,
        "version": version,
        "api_version": 1,
        "entry": "plugin.py",
        "capabilities": ["metadata"],
        "permissions": [],
        "allowed_hosts": [],
        "author": "Test Author",
        "description": "Demo metadata plugin for UI tests",
    }
    entry_code = (
        "from core.metadata_providers import MetadataProvider\n\n"
        "class _MetaProv(MetadataProvider):\n"
        f"    provider_id = {provider_id!r}\n"
        f"    display_name = {name!r}\n"
        "    def search(self, query, *, cancel_check=None, ctx=None):\n"
        "        return []\n\n"
        "def register(ctx):\n"
        "    ctx.register_metadata_provider(_MetaProv)\n"
    )
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr(f"{plugin_id}/plugin.json", json.dumps(manifest))
        zf.writestr(f"{plugin_id}/plugin.py", entry_code)
    return zip_path


class _DummySettingsHost(PluginsSettingsControllerMixin, QWidget):
    """Минимальный хост настроек для изолированного тестирования PluginsSettingsControllerMixin."""

    def __init__(self, plugins_dir: str, app_settings: dict):
        super().__init__()
        self.base_dir = os.path.dirname(plugins_dir)
        self.app_settings = app_settings
        self.saved_count = 0
        self.rail_rebuilt_count = 0
        self.toasts: list[str] = []
        self._settings_active_category = "ai"
        self.plugin_manager = PluginManager(
            plugins_dir=plugins_dir,
            app_settings=self.app_settings,
        )

        lay = QVBoxLayout(self)
        registry = SettingsBuildRegistry()
        meta_refs = _build_metadata_lookup_section(self, lay, registry)
        plug_refs = _build_plugins_section(self, lay, registry)
        from dataclasses import fields as dc_fields

        self.views = SimpleNamespace(
            settings=SimpleNamespace(
                **{f.name: getattr(meta_refs, f.name) for f in dc_fields(meta_refs)},
                **{f.name: getattr(plug_refs, f.name) for f in dc_fields(plug_refs)},
                settings_cards=registry.cards,
                settings_rows=registry.rows,
                settings_sub_conditions=registry.sub_conditions,
                settings_search_edit=None,
                settings_cat_buttons={},
                lbl_settings_search_empty=None,
                btn_settings_switch_studio=None,
                settings_scroll=None,
                active_category="ai",
            )
        )
        self.refresh_plugins_table()

    def save_app_settings(self):
        self.saved_count += 1

    def _rebuild_library_source_rail(self):
        self.rail_rebuilt_count += 1

    def on_metadata_provider_toggled(self, provider_id: str, checked: bool):
        pass

    def on_google_books_key_changed(self, _v):
        pass

    def on_opds_field_changed(self, _k, _v):
        pass

    def on_comicvine_key_changed(self, _v):
        pass

    def on_metron_field_changed(self, _k, _v):
        pass

    def refresh_settings_visibility(self):
        apply_settings_filter_and_visibility(self, reset_scroll=False)

    def show_toast(self, msg: str):
        self.toasts.append(msg)


class TestPluginsSettingsUI(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.plugins_dir = os.path.join(self._tmp.name, "plugins")
        os.makedirs(self.plugins_dir, exist_ok=True)
        self.app_settings = {
            "ui_mode": "studio",
            "plugins_enabled": "true",
            "plugins_disabled": [],
            "plugin_settings": {},
            "metadata_lookup_providers": "fantlab,litres",
        }
        self.host = _DummySettingsHost(self.plugins_dir, self.app_settings)

    def tearDown(self):
        try:
            self.host.plugin_manager.unload_all()
        finally:
            self.host.close()
            self.host.deleteLater()
            self._tmp.cleanup()

    def test_studio_only_visibility(self):
        srefs = self.host.views.settings
        plugins_card = next(
            c["card"] for c in srefs.settings_cards if c["category"] == "ai"
        )
        self.host.app_settings["ui_mode"] = "studio"
        self.host._settings_active_category = "ai"
        apply_settings_filter_and_visibility(self.host, reset_scroll=False)
        self.assertFalse(plugins_card.isHidden())

        self.host.app_settings["ui_mode"] = "basic"
        apply_settings_filter_and_visibility(self.host, reset_scroll=False)
        self.assertTrue(plugins_card.isHidden())

    def test_table_rendering_all_statuses_and_empty_hint(self):
        srefs = self.host.views.settings
        self.assertEqual(srefs.plugins_table.rowCount(), 0)
        self.assertFalse(srefs.lbl_plugins_empty.isHidden())

        m_ok = PluginManifest(
            plugin_id="plug_ok",
            name="Loaded Plug",
            version="1.2.3",
            api_version=1,
            entry="plugin.py",
            capabilities=("catalog", "metadata"),
            plugin_dir=os.path.join(self.plugins_dir, "plug_ok"),
        )
        m_dis = PluginManifest(
            plugin_id="plug_dis",
            name="Disabled Plug",
            version="0.9.0",
            api_version=1,
            entry="plugin.py",
            capabilities=("catalog",),
            plugin_dir=os.path.join(self.plugins_dir, "plug_dis"),
        )
        fake_records = [
            PluginRecord("plug_ok", m_ok, m_ok.plugin_dir, True, PLUGIN_STATUS_LOADED),
            PluginRecord("plug_dis", m_dis, m_dis.plugin_dir, False, PLUGIN_STATUS_DISABLED),
            PluginRecord("plug_err", None, os.path.join(self.plugins_dir, "plug_err"), True, PLUGIN_STATUS_ERROR, error="boom"),
            PluginRecord("plug_inc", None, os.path.join(self.plugins_dir, "plug_inc"), True, PLUGIN_STATUS_INCOMPATIBLE, error="api=99"),
        ]

        with patch.object(self.host.plugin_manager, "list_plugins", return_value=fake_records):
            self.host.refresh_plugins_table()

        self.assertEqual(srefs.plugins_table.rowCount(), 4)
        self.assertTrue(srefs.lbl_plugins_empty.isHidden())
        self.assertEqual(srefs.plugins_table.item(0, 1).text(), "Loaded Plug")
        self.assertEqual(srefs.plugins_table.item(0, 2).text(), "1.2.3")
        self.assertIn("boom", srefs.plugins_table.item(2, 4).toolTip())
        self.assertIn("api=99", srefs.plugins_table.item(3, 4).toolTip())

        chk0 = srefs.plugins_table.cellWidget(0, 0).findChild(QCheckBox)
        chk1 = srefs.plugins_table.cellWidget(1, 0).findChild(QCheckBox)
        self.assertIsNotNone(chk0)
        self.assertIsNotNone(chk1)
        self.assertTrue(chk0.isChecked())
        self.assertFalse(chk1.isChecked())

    def test_install_toggle_global_toggle_and_remove_flow(self):
        srefs = self.host.views.settings
        zpath = _make_plugin_zip(os.path.join(self._tmp.name, "demo_meta_plug.zip"))

        with (
            patch(
                "ui.controllers.plugins_settings_controller.QFileDialog.getOpenFileName",
                return_value=(zpath, ""),
            ),
            patch("ui.controllers.plugins_settings_controller.show_themed_message") as mock_msg,
        ):
            self.host.install_plugin_zip_clicked()

        self.assertEqual(srefs.plugins_table.rowCount(), 1)
        self.assertIn("plugin_demo_meta", list_metadata_provider_ids(include_plugins=True))
        self.assertIn("plugin_demo_meta", srefs.lookup_provider_checks)
        self.assertTrue(mock_msg.called)

        # Повторная установка того же ZIP запрашивает перезапись
        with (
            patch(
                "ui.controllers.plugins_settings_controller.QFileDialog.getOpenFileName",
                return_value=(zpath, ""),
            ),
            patch(
                "ui.controllers.plugins_settings_controller.show_themed_confirm",
                return_value=True,
            ) as mock_confirm,
            patch("ui.controllers.plugins_settings_controller.show_themed_message"),
        ):
            self.host.install_plugin_zip_clicked()
        self.assertTrue(mock_confirm.called)

        # Отключение конкретного плагина
        self.host.on_plugin_row_toggled("demo_meta_plug", False)
        self.assertIn("demo_meta_plug", self.host.app_settings["plugins_disabled"])
        self.assertNotIn("plugin_demo_meta", list_metadata_provider_ids(include_plugins=True))
        self.assertNotIn("plugin_demo_meta", srefs.lookup_provider_checks)

        # Включение обратно
        self.host.on_plugin_row_toggled("demo_meta_plug", True)
        self.assertNotIn("demo_meta_plug", self.host.app_settings["plugins_disabled"])
        self.assertIn("plugin_demo_meta", list_metadata_provider_ids(include_plugins=True))
        self.assertIn("plugin_demo_meta", srefs.lookup_provider_checks)

        # Глобальное отключение плагинов
        self.host.on_plugins_enabled_changed("false")
        self.assertEqual(self.host.app_settings["plugins_enabled"], "false")
        self.assertNotIn("plugin_demo_meta", list_metadata_provider_ids(include_plugins=True))
        chk0 = srefs.plugins_table.cellWidget(0, 0).findChild(QCheckBox)
        self.assertFalse(chk0.isEnabled())

        # Глобальное включение обратно
        self.host.on_plugins_enabled_changed("true")
        self.assertEqual(self.host.app_settings["plugins_enabled"], "true")
        self.assertIn("plugin_demo_meta", list_metadata_provider_ids(include_plugins=True))

        # Перезагрузка
        self.host.reload_plugins_clicked()
        self.assertEqual(len(self.host.toasts), 1)

        # Удаление выбранного плагина
        srefs.plugins_table.selectRow(0)
        srefs.plugins_table.setCurrentCell(0, 1)
        self.assertTrue(srefs.btn_plugin_remove.isEnabled())
        with (
            patch(
                "ui.controllers.plugins_settings_controller.show_themed_confirm",
                return_value=True,
            ),
            patch("ui.controllers.plugins_settings_controller.show_themed_message"),
        ):
            self.host.remove_plugin_clicked()

        self.assertEqual(srefs.plugins_table.rowCount(), 0)
        self.assertFalse(srefs.btn_plugin_remove.isEnabled())
        self.assertNotIn("plugin_demo_meta", list_metadata_provider_ids(include_plugins=True))
        self.assertNotIn("plugin_demo_meta", srefs.lookup_provider_checks)
        # Убедимся, что реестр каталогов не пострадал
        self.assertTrue(len(list_provider_descriptors()) >= 4)

    def test_open_plugins_folder_uses_desktop_services(self):
        with patch(
            "ui.controllers.plugins_settings_controller.QDesktopServices.openUrl"
        ) as mock_open:
            self.host.open_plugins_folder_clicked()
        self.assertTrue(mock_open.called)
        opened_url = mock_open.call_args[0][0]
        self.assertEqual(os.path.normpath(opened_url.toLocalFile()), os.path.abspath(self.plugins_dir))

    def test_plugins_i18n_ru_en_key_parity(self):
        repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(repo_root, "locales", "ru.json"), encoding="utf-8") as f:
            ru = json.load(f)
        with open(os.path.join(repo_root, "locales", "en.json"), encoding="utf-8") as f:
            en = json.load(f)
        self.assertIn("plugins", ru)
        self.assertIn("plugins", en)
        self.assertEqual(set(ru["plugins"].keys()), set(en["plugins"].keys()))
        for key, val in ru["plugins"].items():
            self.assertTrue(str(val).strip(), f"Empty ru value for plugins.{key}")
            self.assertTrue(str(en["plugins"][key]).strip(), f"Empty en value for plugins.{key}")


if __name__ == "__main__":
    unittest.main()
