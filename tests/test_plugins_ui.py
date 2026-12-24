"""UI- и интеграционные тесты Этапа 4: динамическое подключение плагинов в диалоги и контроллеры."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
import urllib.parse
from types import SimpleNamespace

from PyQt6.QtWidgets import QApplication, QLabel, QTreeWidget, QVBoxLayout, QWidget

from core.i18n import LOCALE, init_locale, tr
from core.metadata_lookup import build_providers
from core.metadata_models import BookMetadataCandidate
from core.metadata_providers import (
    MetadataProvider,
    register_metadata_provider,
    unregister_metadata_provider,
)
from core.online_libraries import (
    AUTH_NONE,
    LibrarySourceConfig,
    OnlineLibraryCredentials,
    OnlineLibraryProvider,
    ProviderConfigField,
    RemoteBook,
    SyncResult,
    create_provider,
    register_provider,
    unregister_provider,
)
from core.plugins import PluginManager, get_plugin_manager, set_plugin_manager
from ui.controllers.delivery_settings_controller import DeliverySettingsControllerMixin
from ui.controllers.online_library_controller import OnlineLibraryControllerMixin
from ui.dialogs.metadata_lookup import MetadataLookupDialog
from ui.dialogs.online_library_dialog import OnlineLibrarySourceDialog
from ui.dialogs.watch_folder import WatchFolderRuleDialog

_APP = QApplication.instance() or QApplication([])
_LOCALES_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "locales")
init_locale(_LOCALES_DIR, _LOCALES_DIR)
LOCALE.set_language("en")


def _dummy_url(host: str = "catalog.invalid", path: str = "/feed") -> str:
    return urllib.parse.urlunsplit(("https", host, path, "", ""))


class _DemoCatalogPluginProvider(OnlineLibraryProvider):
    provider_type = "plugin_ui_demo_cat"
    display_name = "Demo Catalog Plugin"
    supported_auth_types = (AUTH_NONE,)
    supports_url = True
    supports_private_ips = False
    supports_media_types = ("text",)
    supports_format_priority = True
    config_fields = (
        ProviderConfigField(
            key="shelf_slug",
            label="Shelf Slug",
            field_type="text",
            required=True,
            placeholder="my-shelf",
        ),
        ProviderConfigField(
            key="page_limit",
            label="Page Limit",
            field_type="int",
            default=25,
        ),
        ProviderConfigField(
            key="include_drafts",
            label="Include Drafts",
            field_type="bool",
            default=False,
        ),
        ProviderConfigField(
            key="sort_mode",
            label="Sort Mode",
            field_type="select",
            default="recent",
            options=(("recent", "Recent"), ("title", "Title")),
        ),
    )

    def check_session(self, cancel_event=None):
        return True, "OK"

    def sync_catalog(self, progress_cb=None, cancel_event=None):
        return SyncResult(books=[], total_seen=0)

    def download_book(self, book, dest_path, preferred_format="", progress_cb=None, cancel_event=None):
        return dest_path, "epub"


class _DemoMetadataPluginProvider(MetadataProvider):
    provider_id = "plugin_ui_demo_meta"
    label = "Demo Meta Plugin"
    media_kinds = ("book",)

    def search(self, title="", author="", isbn="", limit=4, timeout=10.0, cancel_event=None):
        return [BookMetadataCandidate(provider=self.provider_id, title=title or "Demo")]


class _DummyDeliveryHost(DeliverySettingsControllerMixin):
    def __init__(self, settings: dict):
        self.app_settings = settings
        self.saved = 0
        self.refreshed = 0

    def save_app_settings(self):
        self.saved += 1

    def refresh_settings_visibility(self):
        self.refreshed += 1


class _DummyOnlineLibHost(QWidget, OnlineLibraryControllerMixin):
    def __init__(self, base_dir: str, sources: list[LibrarySourceConfig]):
        super().__init__()
        self.base_dir = base_dir
        self.app_settings = {
            "online_libraries": [s.to_dict() for s in sources],
            "online_libraries_active_source": sources[0].source_id if sources else "",
        }
        self._toasts: list[tuple[str, str]] = []
        self._closing = False

        self.lib_source_rail = QWidget(self)
        self.lib_rail_sources_layout = QVBoxLayout(self.lib_source_rail)
        self.online_lib_title_lbl = QLabel(self)
        self.online_lib_status_lbl = QLabel(self)
        self.online_lib_count_lbl = QLabel(self)
        self.online_lib_tree = QTreeWidget(self)
        self.online_lib_tree.setColumnCount(5)
        self.views = SimpleNamespace(
            library=SimpleNamespace(
                lib_source_rail=self.lib_source_rail,
                lib_rail_sources_layout=self.lib_rail_sources_layout,
                online_lib_title_lbl=self.online_lib_title_lbl,
                online_lib_status_lbl=self.online_lib_status_lbl,
                online_lib_count_lbl=self.online_lib_count_lbl,
                online_lib_tree=self.online_lib_tree,
            )
        )

    def save_app_settings(self):
        pass

    def show_toast(self, text: str, kind: str = "info"):
        self._toasts.append((text, kind))


class TestPluginAutoContextWiring(unittest.TestCase):
    def setUp(self):
        self._prev_mgr = get_plugin_manager()
        self._tmp = tempfile.TemporaryDirectory()
        self._plugins_dir = os.path.join(self._tmp.name, "plugins")
        os.makedirs(self._plugins_dir, exist_ok=True)

    def tearDown(self):
        mgr = get_plugin_manager()
        if mgr is not None and mgr is not self._prev_mgr:
            mgr.unload_all()
        set_plugin_manager(self._prev_mgr)
        self._tmp.cleanup()

    def _install_plugin(self, folder_name: str, manifest: dict, code: str) -> None:
        pdir = os.path.join(self._plugins_dir, folder_name)
        os.makedirs(pdir, exist_ok=True)
        with open(os.path.join(pdir, "plugin.json"), "w", encoding="utf-8") as fh:
            json.dump(manifest, fh)
        with open(os.path.join(pdir, manifest["entry"]), "w", encoding="utf-8") as fh:
            fh.write(code)

    def test_create_provider_and_build_providers_auto_resolve_plugin_context(self):
        self._install_plugin(
            "auto_ctx_plugin",
            {
                "id": "auto_ctx_plugin",
                "name": "Auto Context Plugin",
                "version": "1.0.0",
                "api_version": 1,
                "entry": "plugin.py",
                "capabilities": ["catalog", "metadata"],
            },
            "\n".join([
                "from core.online_libraries.base import OnlineLibraryProvider",
                "from core.online_libraries.models import AUTH_NONE, SyncResult",
                "from core.metadata_providers import MetadataProvider",
                "",
                "class AutoCatProvider(OnlineLibraryProvider):",
                "    provider_type = 'plugin_auto_ctx_cat'",
                "    display_name = 'Auto Ctx Cat'",
                "    supported_auth_types = (AUTH_NONE,)",
                "    supports_url = False",
                "    def check_session(self, cancel_event=None): return True, 'ok'",
                "    def sync_catalog(self, progress_cb=None, cancel_event=None): return SyncResult()",
                "    def download_book(self, book, dest_path, preferred_format='', progress_cb=None, cancel_event=None):",
                "        return dest_path, 'epub'",
                "",
                "class AutoMetaProvider(MetadataProvider):",
                "    provider_id = 'plugin_auto_ctx_meta'",
                "    label = 'Auto Ctx Meta'",
                "    def __init__(self, plugin_context=None, plugin_settings=None):",
                "        self.plugin_context = plugin_context",
                "        self.plugin_settings = plugin_settings",
                "    @classmethod",
                "    def from_lookup_context(cls, ctx):",
                "        return cls(plugin_context=ctx.get('plugin_context'), plugin_settings=ctx.get('plugin_settings'))",
                "    def search(self, title='', author='', isbn='', limit=4, timeout=10.0, cancel_event=None):",
                "        return []",
                "",
                "def register(context):",
                "    context.register_catalog_provider(AutoCatProvider)",
                "    context.register_metadata_provider(AutoMetaProvider)",
            ]),
        )
        settings = {
            "plugins_enabled": "true",
            "plugins_approved": ["auto_ctx_plugin"],
            "plugins_disabled": [],
            "plugin_settings": {"auto_ctx_plugin": {"token_mode": "readonly"}},
        }
        mgr = PluginManager(self._plugins_dir, app_settings=settings)
        mgr.discover_and_load()
        set_plugin_manager(mgr)

        src = LibrarySourceConfig(
            source_id="src_auto",
            name="Auto Source",
            provider_type="plugin_auto_ctx_cat",
            auth_type=AUTH_NONE,
        )
        cat_prov = create_provider(src, OnlineLibraryCredentials())
        self.assertIsNotNone(cat_prov.plugin_context)
        self.assertEqual(cat_prov.plugin_context.plugin_id, "auto_ctx_plugin")

        meta_provs = build_providers(enabled_providers=["plugin_auto_ctx_meta"])
        self.assertEqual(len(meta_provs), 1)
        self.assertIsNotNone(meta_provs[0].plugin_context)
        self.assertEqual(meta_provs[0].plugin_context.plugin_id, "auto_ctx_plugin")
        self.assertEqual(meta_provs[0].plugin_settings, {"token_mode": "readonly"})


class TestOnlineLibrarySourceDialogPlugins(unittest.TestCase):
    def setUp(self):
        register_provider(_DemoCatalogPluginProvider)

    def tearDown(self):
        unregister_provider(_DemoCatalogPluginProvider.provider_type)

    def test_dialog_renders_and_validates_plugin_options(self):
        dlg = OnlineLibrarySourceDialog(None, credentials=OnlineLibraryCredentials())
        try:
            idx = dlg.provider_combo.findData("plugin_ui_demo_cat")
            self.assertGreaterEqual(idx, 0)
            self.assertIn("Demo Catalog Plugin", dlg.provider_combo.itemText(idx))

            dlg.provider_combo.setCurrentIndex(idx)
            self.assertEqual(set(dlg._plugin_option_widgets.keys()), {
                "shelf_slug",
                "page_limit",
                "include_drafts",
                "sort_mode",
            })

            dlg.name_edit.setText("My Plugin Lib")
            dlg.url_edit.setText(_dummy_url())

            # Обязательное поле shelf_slug пустое -> валидация должна отказать
            bad_cfg, _bad_secret = dlg._collect_and_validate()
            self.assertIsNone(bad_cfg)
            self.assertIn("Shelf Slug", dlg.status_lbl.text())

            # Заполняем поля плагина и проверяем результат
            dlg._plugin_option_widgets["shelf_slug"][1].setText("favorites")
            dlg._plugin_option_widgets["page_limit"][1].setValue(42)
            dlg._plugin_option_widgets["include_drafts"][1].setChecked(True)
            sort_cb = dlg._plugin_option_widgets["sort_mode"][1]
            sort_cb.setCurrentIndex(sort_cb.findData("title"))

            res = dlg._collect_and_validate()
            self.assertIsNotNone(res)
            cfg, _secret = res
            self.assertEqual(cfg.provider_type, "plugin_ui_demo_cat")
            self.assertEqual(
                cfg.plugin_options,
                {
                    "shelf_slug": "favorites",
                    "page_limit": 42,
                    "include_drafts": True,
                    "sort_mode": "title",
                },
            )
        finally:
            dlg.deleteLater()

    def test_dialog_edits_unloaded_plugin_source_gracefully(self):
        src = LibrarySourceConfig(
            source_id="src_missing",
            name="Ghost Source",
            provider_type="plugin_missing_xyz",
            url=_dummy_url("ghost.invalid", "/opds"),
            auth_type=AUTH_NONE,
            plugin_options={"api_region": "eu", "depth": 3},
        )
        dlg = OnlineLibrarySourceDialog(None, source=src, credentials=OnlineLibraryCredentials())
        try:
            self.assertEqual(dlg.provider_combo.currentData(), "plugin_missing_xyz")
            self.assertIn(tr("online_lib.plugin_unavailable_short"), dlg.provider_combo.currentText())

            dlg.name_edit.setText("Ghost Source Renamed")
            res = dlg._collect_and_validate()
            self.assertIsNotNone(res)
            cfg, _secret = res
            self.assertEqual(cfg.name, "Ghost Source Renamed")
            self.assertEqual(cfg.provider_type, "plugin_missing_xyz")
            self.assertEqual(cfg.plugin_options, {"api_region": "eu", "depth": 3})
        finally:
            dlg.deleteLater()


class TestMetadataAndWatchUiPlugins(unittest.TestCase):
    def setUp(self):
        register_metadata_provider(_DemoMetadataPluginProvider)

    def tearDown(self):
        unregister_metadata_provider(_DemoMetadataPluginProvider.provider_id)

    def test_metadata_lookup_dialog_includes_plugin_provider(self):
        dlg = MetadataLookupDialog(
            None,
            current_meta={},
            app_settings={"metadata_providers": ["fantlab", "plugin_ui_demo_meta"]},
        )
        try:
            self.assertIn("plugin_ui_demo_meta", dlg._prov_checks)
            chk = dlg._prov_checks["plugin_ui_demo_meta"]
            self.assertEqual(chk.text(), "Demo Meta Plugin")
            self.assertTrue(chk.isChecked())
            self.assertEqual(dlg._provider_labels["plugin_ui_demo_meta"], "Demo Meta Plugin")
        finally:
            dlg.deleteLater()

    def test_watch_folder_dialog_includes_plugin_and_preserves_unloaded_plugin(self):
        rule = {
            "id": "r1",
            "enabled": True,
            "name": "Rule",
            "folder": tempfile.gettempdir(),
            "enrich_providers": ["fantlab", "plugin_ui_demo_meta", "plugin_temporarily_off"],
        }
        dlg = WatchFolderRuleDialog(None, rule=rule)
        try:
            self.assertIn("plugin_ui_demo_meta", dlg._provider_checks)
            self.assertEqual(dlg._provider_checks["plugin_ui_demo_meta"].text(), "Demo Meta Plugin")
            self.assertTrue(dlg._provider_checks["plugin_ui_demo_meta"].isChecked())
            self.assertNotIn("plugin_temporarily_off", dlg._provider_checks)

            saved = dlg.get_rule()
            self.assertIn("plugin_ui_demo_meta", saved["enrich_providers"])
            self.assertIn("plugin_temporarily_off", saved["enrich_providers"])
        finally:
            dlg.deleteLater()

    def test_delivery_settings_toggling_preserves_unloaded_plugin_provider(self):
        host = _DummyDeliveryHost(
            {"metadata_providers": ["fantlab", "plugin_ui_demo_meta", "plugin_temporarily_off"]}
        )
        host.on_metadata_provider_toggled("openlibrary", True)
        provs = host.app_settings["metadata_providers"]
        self.assertIn("fantlab", provs)
        self.assertIn("openlibrary", provs)
        self.assertIn("plugin_ui_demo_meta", provs)
        self.assertIn("plugin_temporarily_off", provs)

        host.on_metadata_provider_toggled("plugin_ui_demo_meta", False)
        provs2 = host.app_settings["metadata_providers"]
        self.assertNotIn("plugin_ui_demo_meta", provs2)
        self.assertIn("plugin_temporarily_off", provs2)


class TestMissingPluginControllerGracefulDegradation(unittest.TestCase):
    def test_missing_plugin_source_rail_status_and_sync_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = LibrarySourceConfig(
                source_id="src_unloaded",
                name="Offline Plugin Lib",
                provider_type="plugin_unloaded_demo",
                auth_type=AUTH_NONE,
            )
            host = _DummyOnlineLibHost(tmp, [src])
            try:
                host._rebuild_library_source_rail()
                self.assertIn("src_unloaded", host._online_rail_buttons)
                tip = host._online_rail_buttons["src_unloaded"].toolTip()
                self.assertIn(tr("online_lib.plugin_unavailable_short"), tip)

                self.assertFalse(host._can_auto_sync_source(src))

                host._apply_online_books_view_result(
                    {"counts": {"total": 1, "downloaded": 1, "cloud": 0, "drm": 0}, "search": {"items": [], "total": 0}},
                    source_id="src_unloaded",
                    is_local=False,
                    last_sync_ts=123.0,
                    allow_comics=False,
                    status_filter="all",
                )
                self.assertEqual(
                    host.online_lib_status_lbl.text(),
                    tr("online_lib.err_plugin_unavailable", provider="plugin_unloaded_demo"),
                )

                host._sync_active_online_source()
                self.assertEqual(len(host._toasts), 1)
                self.assertEqual(host._toasts[0][1], "warning")
                self.assertFalse(host._is_online_library_busy())

                dummy_book = RemoteBook(
                    source_id="src_unloaded",
                    remote_id="b1",
                    title="Cached Book",
                )
                host._start_online_download(src, [dummy_book])
                self.assertEqual(len(host._toasts), 2)
                self.assertEqual(host._toasts[1][1], "warning")
                self.assertFalse(host._is_online_library_busy())
            finally:
                host.deleteLater()


if __name__ == "__main__":
    unittest.main()
