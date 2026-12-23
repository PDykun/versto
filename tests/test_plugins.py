"""Тесты подсистемы локальных плагинов (core/plugins/): манифест, контекст, менеджер, ZIP-установка и конфиг."""

from __future__ import annotations

import ast
import io
import json
import os
import stat
import sys
import tempfile
import unittest
import urllib.parse
import zipfile
from unittest import mock

from core.config import (
    _KEYCHAIN_ACCOUNT_RE,
    get_default_app_settings,
    load_app_settings,
    save_app_settings,
)
from core.metadata_providers import (
    MetadataProvider,
    get_metadata_provider_class,
    unregister_metadata_provider,
)
from core.online_libraries.base import (
    get_provider_descriptor,
    unregister_provider,
)
from core.plugins import (
    PLUGIN_API_VERSION,
    PLUGIN_STATUS_DISABLED,
    PLUGIN_STATUS_ERROR,
    PLUGIN_STATUS_INCOMPATIBLE,
    PLUGIN_STATUS_LOADED,
    PluginContext,
    PluginIncompatibleError,
    PluginManager,
    PluginManifestError,
    PluginPermissionError,
    discover_plugin_manifests,
    make_plugin_secret_account,
    parse_plugin_manifest,
)
from core.presets import extract_preset_settings


def _make_url(scheme: str, netloc: str, path: str = "") -> str:
    return urllib.parse.urlunsplit((scheme, netloc, path, "", ""))


def _write_plugin_dir(
    root: str,
    folder_name: str,
    manifest_data: dict,
    plugin_code: str,
    entry_name: str = "plugin.py",
) -> str:
    pdir = os.path.join(root, folder_name)
    os.makedirs(pdir, exist_ok=True)
    with open(os.path.join(pdir, "plugin.json"), "w", encoding="utf-8") as fh:
        json.dump(manifest_data, fh, ensure_ascii=False, indent=2)
    entry_path = os.path.join(pdir, entry_name)
    os.makedirs(os.path.dirname(entry_path), exist_ok=True)
    with open(entry_path, "w", encoding="utf-8") as fh:
        fh.write(plugin_code)
    return pdir


_DUAL_PLUGIN_CODE = """
from core.plugins.sdk import (
    BookMetadataCandidate,
    MetadataProvider,
    OnlineLibraryProvider,
    RemoteBook,
)

UNREGISTER_CALLS = []


class DemoCatalogProvider(OnlineLibraryProvider):
    provider_type = "plugin_demo_cat"
    display_name = "Demo Catalog"
    auth_mode = "none"

    def test_connection(self):
        return True, "ok"

    def list_books(self, progress_cb=None):
        return [RemoteBook(remote_id="1", title="Demo", authors=["Author"])]

    def download_book(self, book, dest_dir, progress_cb=None):
        return ""


class DemoMetadataProvider(MetadataProvider):
    provider_id = "plugin_demo_meta"
    display_name = "Demo Metadata"

    def search(self, *, title="", author="", isbn="", language="", app_settings=None, timeout=10.0):
        return [BookMetadataCandidate(source=self.provider_id, title=title or "Demo")]


def register(ctx):
    ctx.register_catalog_provider(DemoCatalogProvider)
    ctx.register_metadata_provider(DemoMetadataProvider)


def unregister():
    UNREGISTER_CALLS.append("called")
"""


_BROKEN_PARTIAL_PLUGIN_CODE = """
from core.plugins.sdk import OnlineLibraryProvider


class PartialProvider(OnlineLibraryProvider):
    provider_type = "plugin_broken_partial"
    display_name = "Broken Partial"
    auth_mode = "none"

    def test_connection(self):
        return False, "broken"

    def list_books(self, progress_cb=None):
        return []

    def download_book(self, book, dest_dir, progress_cb=None):
        return ""


def register(ctx):
    ctx.register_catalog_provider(PartialProvider)
    raise RuntimeError("boom after partial registration")
"""


class TestPluginManifest(unittest.TestCase):
    def test_valid_manifest_parsing(self):
        with tempfile.TemporaryDirectory() as tmp:
            host = "catalog.invalid"
            pdir = _write_plugin_dir(
                tmp,
                "demo_adapter",
                {
                    "id": "demo_adapter",
                    "name": "Demo Adapter",
                    "version": "1.2.0",
                    "api_version": PLUGIN_API_VERSION,
                    "min_versto_version": "3.0.0",
                    "entry": "plugin.py",
                    "capabilities": ["catalog", "metadata"],
                    "permissions": ["network", "secrets"],
                    "allowed_hosts": [host, "api." + host],
                    "author": "Community",
                    "description": "Demo catalog",
                    "homepage": _make_url("https", host, "/demo-adapter"),
                },
                "def register(ctx): pass\n",
            )
            m = parse_plugin_manifest(os.path.join(pdir, "plugin.json"))
            self.assertEqual(m.plugin_id, "demo_adapter")
            self.assertEqual(m.name, "Demo Adapter")
            self.assertEqual(m.version, "1.2.0")
            self.assertEqual(m.capabilities, ("catalog", "metadata"))
            self.assertEqual(m.permissions, ("network", "secrets"))
            self.assertEqual(m.allowed_hosts, (host, "api." + host))
            self.assertTrue(os.path.isfile(m.entry_path))

    def test_invalid_id_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdir = _write_plugin_dir(
                tmp,
                "bad",
                {
                    "id": "Bad-Plugin!",
                    "name": "Bad",
                    "version": "1.0.0",
                    "api_version": PLUGIN_API_VERSION,
                    "entry": "plugin.py",
                    "capabilities": ["catalog"],
                },
                "def register(ctx): pass\n",
            )
            with self.assertRaises(PluginManifestError):
                parse_plugin_manifest(os.path.join(pdir, "plugin.json"))

    def test_incompatible_api_version_and_min_versto_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdir1 = _write_plugin_dir(
                tmp,
                "future_api",
                {
                    "id": "future_api",
                    "name": "Future API",
                    "version": "1.0.0",
                    "api_version": PLUGIN_API_VERSION + 99,
                    "entry": "plugin.py",
                    "capabilities": ["catalog"],
                },
                "def register(ctx): pass\n",
            )
            with self.assertRaises(PluginIncompatibleError):
                parse_plugin_manifest(os.path.join(pdir1, "plugin.json"))

            pdir2 = _write_plugin_dir(
                tmp,
                "future_versto",
                {
                    "id": "future_versto",
                    "name": "Future Versto",
                    "version": "1.0.0",
                    "api_version": PLUGIN_API_VERSION,
                    "min_versto_version": "99.0.0",
                    "entry": "plugin.py",
                    "capabilities": ["catalog"],
                },
                "def register(ctx): pass\n",
            )
            with self.assertRaises(PluginIncompatibleError):
                parse_plugin_manifest(os.path.join(pdir2, "plugin.json"))

    def test_entry_traversal_non_py_and_symlink_escape_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            outside = os.path.join(tmp, "outside.py")
            with open(outside, "w", encoding="utf-8") as fh:
                fh.write("def register(ctx): pass\n")

            pdir_trav = _write_plugin_dir(
                tmp,
                "trav",
                {
                    "id": "trav",
                    "name": "Trav",
                    "version": "1.0.0",
                    "api_version": PLUGIN_API_VERSION,
                    "entry": "../outside.py",
                    "capabilities": ["catalog"],
                },
                "def register(ctx): pass\n",
            )
            with self.assertRaises(PluginManifestError):
                parse_plugin_manifest(os.path.join(pdir_trav, "plugin.json"))

            pdir_ext = _write_plugin_dir(
                tmp,
                "nonpy",
                {
                    "id": "nonpy",
                    "name": "NonPy",
                    "version": "1.0.0",
                    "api_version": PLUGIN_API_VERSION,
                    "entry": "plugin.txt",
                    "capabilities": ["catalog"],
                },
                "hello",
                entry_name="plugin.txt",
            )
            with self.assertRaises(PluginManifestError):
                parse_plugin_manifest(os.path.join(pdir_ext, "plugin.json"))

            pdir_sym = os.path.join(tmp, "sym")
            os.makedirs(pdir_sym, exist_ok=True)
            with open(os.path.join(pdir_sym, "plugin.json"), "w", encoding="utf-8") as fh:
                json.dump(
                    {
                        "id": "symplug",
                        "name": "Sym",
                        "version": "1.0.0",
                        "api_version": PLUGIN_API_VERSION,
                        "entry": "escape.py",
                        "capabilities": ["catalog"],
                    },
                    fh,
                )
            os.symlink(outside, os.path.join(pdir_sym, "escape.py"))
            with self.assertRaises(PluginManifestError):
                parse_plugin_manifest(os.path.join(pdir_sym, "plugin.json"))

    def test_invalid_capabilities_permissions_hosts_and_homepage(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = {
                "id": "valid_id",
                "name": "Valid",
                "version": "1.0.0",
                "api_version": PLUGIN_API_VERSION,
                "entry": "plugin.py",
                "capabilities": ["catalog"],
            }
            for bad_patch in (
                {"capabilities": ["unknown_cap"]},
                {"capabilities": []},
                {"permissions": ["root_shell"]},
                {"allowed_hosts": ["not a host/path"]},
                {"homepage": _make_url("ftp", "catalog.invalid", "/x")},
            ):
                data = dict(base, **bad_patch)
                pdir = _write_plugin_dir(tmp, f"case_{next(iter(bad_patch))}", data, "def register(ctx): pass\n")
                with self.assertRaises(PluginManifestError):
                    parse_plugin_manifest(os.path.join(pdir, "plugin.json"))

    def test_discover_plugin_manifests_detects_duplicate_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = {
                "id": "dup_plugin",
                "name": "Dup",
                "version": "1.0.0",
                "api_version": PLUGIN_API_VERSION,
                "entry": "plugin.py",
                "capabilities": ["catalog"],
            }
            _write_plugin_dir(tmp, "a_first", manifest, "def register(ctx): pass\n")
            _write_plugin_dir(tmp, "b_second", manifest, "def register(ctx): pass\n")
            manifests, errors = discover_plugin_manifests(tmp)
            self.assertEqual(len(manifests), 1)
            self.assertEqual(len(errors), 1)
            self.assertEqual(errors[0][0], "b_second")
            self.assertIn("dup_plugin", errors[0][1])


class TestPluginContext(unittest.TestCase):
    def _make_manifest(self, tmp: str, *, capabilities=("catalog",), permissions=(), allowed_hosts=()):
        pdir = _write_plugin_dir(
            tmp,
            "ctx_plug",
            {
                "id": "ctx_plug",
                "name": "Ctx Plug",
                "version": "1.0.0",
                "api_version": PLUGIN_API_VERSION,
                "entry": "plugin.py",
                "capabilities": list(capabilities),
                "permissions": list(permissions),
                "allowed_hosts": list(allowed_hosts),
            },
            "def register(ctx): pass\n",
        )
        return parse_plugin_manifest(os.path.join(pdir, "plugin.json"))

    def test_capability_and_permission_enforcement(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = self._make_manifest(tmp, capabilities=("catalog",), permissions=())
            data_dir = os.path.join(tmp, "data", "ctx_plug")
            ctx = PluginContext(manifest, data_dir=data_dir)

            # data_dir создаётся лениво
            self.assertFalse(os.path.exists(data_dir))
            self.assertEqual(ctx.data_dir, os.path.abspath(data_dir))
            self.assertTrue(os.path.isdir(data_dir))

            class DummyMeta(MetadataProvider):
                provider_id = "plugin_ctx_meta"
                display_name = "Dummy Meta"

                def search(self, **kwargs):
                    return []

            with self.assertRaises(PluginPermissionError):
                ctx.register_metadata_provider(DummyMeta)

            with self.assertRaises(PluginPermissionError):
                ctx.http_get_bytes(_make_url("https", "api.catalog.invalid", "/books"))

            with self.assertRaises(PluginPermissionError):
                ctx.save_secret("api_key", "secret123")

            with self.assertRaises(PluginPermissionError):
                ctx.load_secret("api_key")

    def test_secrets_keyring_roundtrip_and_account_format(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = self._make_manifest(tmp, permissions=("secrets",))
            store: dict[str, str] = {}

            def fake_save(account: str, val: str) -> bool:
                self.assertIsNotNone(_KEYCHAIN_ACCOUNT_RE.fullmatch(account))
                if val:
                    store[account] = val
                else:
                    store.pop(account, None)
                return True

            def fake_load(account: str) -> str:
                return store.get(account, "")

            ctx = PluginContext(
                manifest,
                data_dir=os.path.join(tmp, "data"),
                secret_saver=fake_save,
                secret_loader=fake_load,
            )
            acc = make_plugin_secret_account("ctx_plug", "api_token")
            self.assertEqual(acc, "plugin_ctx_plug_api_token")
            self.assertIsNotNone(_KEYCHAIN_ACCOUNT_RE.fullmatch(acc))

            self.assertTrue(ctx.save_secret("api_token", "tok-999"))
            self.assertEqual(ctx.load_secret("api_token"), "tok-999")
            self.assertTrue(ctx.delete_secret("api_token"))
            self.assertEqual(ctx.load_secret("api_token"), "")

            with self.assertRaises(ValueError):
                make_plugin_secret_account("ctx_plug", "bad-key!")

    def test_http_allowed_hosts_private_network_and_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            api_host = "api.catalog.invalid"
            other_host = "other.catalog.invalid"
            manifest = self._make_manifest(
                tmp,
                permissions=("network",),
                allowed_hosts=(api_host,),
            )
            ctx = PluginContext(manifest, data_dir=os.path.join(tmp, "data"))

            with self.assertRaises(PluginPermissionError):
                ctx.http_get_bytes(_make_url("https", other_host, "/data"))

            with self.assertRaises(PluginPermissionError):
                ctx.http_get_bytes(
                    _make_url("http", "127.0.0.1:8080", "/opds"),
                    require_https=False,
                    allow_private_ips=True,
                )

            class _FakeResp:
                status = 200
                headers = {"Content-Type": "application/json"}

                def __init__(self, payload: bytes):
                    self._bio = io.BytesIO(payload)

                def read(self, n: int = -1) -> bytes:
                    return self._bio.read(n)

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

            with mock.patch(
                "core.plugins.context.safe_urlopen",
                return_value=_FakeResp(b'{"items": [1, 2, 3]}'),
            ) as mocked_open:
                data = ctx.http_get_json(_make_url("https", api_host, "/v1/books"))
                self.assertEqual(data, {"items": [1, 2, 3]})
                self.assertEqual(mocked_open.call_count, 1)
                kwargs = mocked_open.call_args.kwargs
                self.assertEqual(kwargs["allowed_hosts"], (api_host,))
                self.assertFalse(kwargs["allow_private_ips"])

            # Превышение max_bytes отклоняется
            with mock.patch(
                "core.plugins.context.safe_urlopen",
                return_value=_FakeResp(b"x" * 2048),
            ):
                with self.assertRaises(ValueError):
                    ctx.http_get_bytes(_make_url("https", api_host, "/big"), max_bytes=1024)

    def test_get_settings_strips_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = self._make_manifest(tmp)
            mirror_url = _make_url("https", "api.catalog.invalid", "")
            app_settings = {
                "plugin_settings": {
                    "ctx_plug": {
                        "base_url": mirror_url,
                        "password": "leak",
                        "api_key": "leak2",
                    }
                }
            }
            ctx = PluginContext(manifest, data_dir=os.path.join(tmp, "data"), app_settings=app_settings)
            self.assertEqual(ctx.get_all_settings(), {"base_url": mirror_url})
            self.assertEqual(ctx.get_setting("base_url"), mirror_url)
            self.assertIsNone(ctx.get_setting("password"))


class TestPluginManager(unittest.TestCase):
    def tearDown(self):
        # Страховка очистки глобальных реестров после каждого теста
        for ptype in ("plugin_demo_cat", "plugin_broken_partial"):
            unregister_provider(ptype)
        for mpid in ("plugin_demo_meta",):
            unregister_metadata_provider(mpid)

    def test_full_lifecycle_enable_disable_and_unregister_hook(self):
        with tempfile.TemporaryDirectory() as tmp:
            plugins_dir = os.path.join(tmp, "plugins")
            os.makedirs(plugins_dir)
            _write_plugin_dir(
                plugins_dir,
                "demo_dual",
                {
                    "id": "demo_dual",
                    "name": "Demo Dual",
                    "version": "1.0.0",
                    "api_version": PLUGIN_API_VERSION,
                    "entry": "plugin.py",
                    "capabilities": ["catalog", "metadata"],
                },
                _DUAL_PLUGIN_CODE,
            )
            app_settings = get_default_app_settings()
            self.assertEqual(app_settings["plugins_enabled"], "false")
            self.assertEqual(app_settings["plugins_approved"], [])
            app_settings["plugins_enabled"] = "true"
            app_settings["plugins_approved"] = ["demo_dual"]
            mgr = PluginManager(plugins_dir, app_settings=app_settings)
            records = mgr.discover_and_load()
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0].status, PLUGIN_STATUS_LOADED)
            self.assertEqual(records[0].catalog_providers, ("plugin_demo_cat",))
            self.assertEqual(records[0].metadata_providers, ("plugin_demo_meta",))

            self.assertIsNotNone(get_provider_descriptor("plugin_demo_cat"))
            self.assertIsNotNone(get_metadata_provider_class("plugin_demo_meta"))
            self.assertIsNotNone(mgr.get_context_for_catalog_provider("plugin_demo_cat"))
            self.assertIn("versto_plugin_demo_dual", sys.modules)
            mod_ref = sys.modules["versto_plugin_demo_dual"]

            # Выключаем плагин
            rec_off = mgr.set_plugin_enabled("demo_dual", False)
            self.assertIsNotNone(rec_off)
            self.assertEqual(rec_off.status, PLUGIN_STATUS_DISABLED)
            self.assertIn("demo_dual", app_settings["plugins_disabled"])
            self.assertIsNone(get_provider_descriptor("plugin_demo_cat"))
            self.assertIsNone(get_metadata_provider_class("plugin_demo_meta"))
            self.assertNotIn("versto_plugin_demo_dual", sys.modules)
            self.assertEqual(mod_ref.UNREGISTER_CALLS, ["called"])

            # Включаем обратно
            rec_on = mgr.set_plugin_enabled("demo_dual", True)
            self.assertIsNotNone(rec_on)
            self.assertEqual(rec_on.status, PLUGIN_STATUS_LOADED)
            self.assertNotIn("demo_dual", app_settings["plugins_disabled"])
            self.assertIn("demo_dual", app_settings["plugins_approved"])
            self.assertIsNotNone(get_provider_descriptor("plugin_demo_cat"))
            self.assertIsNotNone(get_metadata_provider_class("plugin_demo_meta"))

            mgr.unload_all()

    def test_opt_in_blocks_unapproved_plugin_even_when_globally_enabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            plugins_dir = os.path.join(tmp, "plugins")
            os.makedirs(plugins_dir)
            _write_plugin_dir(
                plugins_dir,
                "demo_dual",
                {
                    "id": "demo_dual",
                    "name": "Demo Dual",
                    "version": "1.0.0",
                    "api_version": PLUGIN_API_VERSION,
                    "entry": "plugin.py",
                    "capabilities": ["catalog", "metadata"],
                },
                _DUAL_PLUGIN_CODE,
            )
            app_settings = get_default_app_settings()
            app_settings["plugins_enabled"] = "true"
            mgr = PluginManager(plugins_dir, app_settings=app_settings)
            records = mgr.discover_and_load()
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0].status, PLUGIN_STATUS_DISABLED)
            self.assertFalse(records[0].enabled)
            self.assertIsNone(get_provider_descriptor("plugin_demo_cat"))
            self.assertNotIn("versto_plugin_demo_dual", sys.modules)

            # После явного включения пользователем плагин одобряется и загружается
            rec = mgr.set_plugin_enabled("demo_dual", True)
            self.assertIsNotNone(rec)
            self.assertEqual(rec.status, PLUGIN_STATUS_LOADED)
            self.assertIn("demo_dual", app_settings["plugins_approved"])
            mgr.unload_all()

    def test_global_plugins_disabled_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            plugins_dir = os.path.join(tmp, "plugins")
            os.makedirs(plugins_dir)
            _write_plugin_dir(
                plugins_dir,
                "demo_dual",
                {
                    "id": "demo_dual",
                    "name": "Demo Dual",
                    "version": "1.0.0",
                    "api_version": PLUGIN_API_VERSION,
                    "entry": "plugin.py",
                    "capabilities": ["catalog", "metadata"],
                },
                _DUAL_PLUGIN_CODE,
            )
            app_settings = get_default_app_settings()
            app_settings["plugins_enabled"] = "false"
            app_settings["plugins_approved"] = ["demo_dual"]
            mgr = PluginManager(plugins_dir, app_settings=app_settings)
            records = mgr.discover_and_load()
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0].status, PLUGIN_STATUS_DISABLED)
            self.assertIsNone(get_provider_descriptor("plugin_demo_cat"))

            # Попытка включить плагин при выключенном plugins_enabled не должна исполнять его код
            rec_still_off = mgr.set_plugin_enabled("demo_dual", True)
            self.assertIsNotNone(rec_still_off)
            self.assertEqual(rec_still_off.status, PLUGIN_STATUS_DISABLED)
            self.assertIn("demo_dual", app_settings["plugins_approved"])
            self.assertIsNone(get_provider_descriptor("plugin_demo_cat"))
            self.assertNotIn("versto_plugin_demo_dual", sys.modules)

    def test_opt_in_fail_closed_when_plugins_approved_key_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            plugins_dir = os.path.join(tmp, "plugins")
            os.makedirs(plugins_dir)
            _write_plugin_dir(
                plugins_dir,
                "demo_dual",
                {
                    "id": "demo_dual",
                    "name": "Demo Dual",
                    "version": "1.0.0",
                    "api_version": PLUGIN_API_VERSION,
                    "entry": "plugin.py",
                    "capabilities": ["catalog", "metadata"],
                },
                _DUAL_PLUGIN_CODE,
            )
            app_settings = {"plugins_enabled": "true"}
            mgr = PluginManager(plugins_dir, app_settings=app_settings)
            records = mgr.discover_and_load()
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0].status, PLUGIN_STATUS_DISABLED)
            self.assertFalse(records[0].enabled)
            self.assertIsNone(get_provider_descriptor("plugin_demo_cat"))
            self.assertNotIn("versto_plugin_demo_dual", sys.modules)

    def test_fault_isolation_and_atomic_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            plugins_dir = os.path.join(tmp, "plugins")
            os.makedirs(plugins_dir)
            _write_plugin_dir(
                plugins_dir,
                "broken_partial",
                {
                    "id": "broken_partial",
                    "name": "Broken Partial",
                    "version": "1.0.0",
                    "api_version": PLUGIN_API_VERSION,
                    "entry": "plugin.py",
                    "capabilities": ["catalog"],
                },
                _BROKEN_PARTIAL_PLUGIN_CODE,
            )
            _write_plugin_dir(
                plugins_dir,
                "demo_dual",
                {
                    "id": "demo_dual",
                    "name": "Demo Dual",
                    "version": "1.0.0",
                    "api_version": PLUGIN_API_VERSION,
                    "entry": "plugin.py",
                    "capabilities": ["catalog", "metadata"],
                },
                _DUAL_PLUGIN_CODE,
            )
            _write_plugin_dir(
                plugins_dir,
                "incompat_plug",
                {
                    "id": "incompat_plug",
                    "name": "Incompat",
                    "version": "1.0.0",
                    "api_version": 999,
                    "entry": "plugin.py",
                    "capabilities": ["catalog"],
                },
                "def register(ctx): pass\n",
            )
            mgr = PluginManager(
                plugins_dir,
                app_settings={
                    "plugins_enabled": "true",
                    "plugins_approved": ["broken_partial", "demo_dual", "incompat_plug"],
                },
            )
            records = mgr.discover_and_load()
            by_id = {r.plugin_id: r for r in records}

            self.assertEqual(by_id["broken_partial"].status, PLUGIN_STATUS_ERROR)
            self.assertIn("boom after partial registration", by_id["broken_partial"].error)
            # Частично зарегистрированный провайдер должен быть откатан
            self.assertIsNone(get_provider_descriptor("plugin_broken_partial"))
            self.assertNotIn("versto_plugin_broken_partial", sys.modules)

            # Соседний валидный плагин успешно загрузился
            self.assertEqual(by_id["demo_dual"].status, PLUGIN_STATUS_LOADED)
            self.assertIsNotNone(get_provider_descriptor("plugin_demo_cat"))

            # Несовместимый плагин помечен как incompatible
            self.assertEqual(by_id["incompat_plug"].status, PLUGIN_STATUS_INCOMPATIBLE)
            mgr.unload_all()

    def test_install_from_zip_and_remove_plugin(self):
        with tempfile.TemporaryDirectory() as tmp:
            plugins_dir = os.path.join(tmp, "plugins")
            mgr = PluginManager(
                plugins_dir,
                app_settings={"plugins_enabled": "true", "plugins_approved": ["zip_demo"]},
            )

            manifest = {
                "id": "zip_demo",
                "name": "Zip Demo",
                "version": "1.0.0",
                "api_version": PLUGIN_API_VERSION,
                "entry": "plugin.py",
                "capabilities": ["catalog", "metadata"],
            }
            zip_sub = os.path.join(tmp, "demo_sub.zip")
            with zipfile.ZipFile(zip_sub, "w") as zf:
                zf.writestr("wrapper/plugin.json", json.dumps(manifest))
                zf.writestr("wrapper/plugin.py", _DUAL_PLUGIN_CODE)

            installed = mgr.install_from_zip(zip_sub)
            self.assertEqual(installed.plugin_id, "zip_demo")
            self.assertTrue(os.path.isfile(os.path.join(plugins_dir, "zip_demo", "plugin.json")))

            # Повторная установка без overwrite -> FileExistsError
            with self.assertRaises(FileExistsError):
                mgr.install_from_zip(zip_sub, overwrite=False)

            # С overwrite=True заменяет чисто
            installed2 = mgr.install_from_zip(zip_sub, overwrite=True)
            self.assertEqual(installed2.plugin_id, "zip_demo")

            mgr.discover_and_load()
            self.assertIsNotNone(get_provider_descriptor("plugin_demo_cat"))

            # Удаление выгружает и стирает папку
            self.assertTrue(mgr.remove_plugin("zip_demo"))
            self.assertFalse(os.path.exists(os.path.join(plugins_dir, "zip_demo")))
            self.assertIsNone(get_provider_descriptor("plugin_demo_cat"))

    def test_install_from_zip_rejects_traversal_and_symlinks(self):
        with tempfile.TemporaryDirectory() as tmp:
            plugins_dir = os.path.join(tmp, "plugins")
            mgr = PluginManager(plugins_dir)

            bad_trav = os.path.join(tmp, "trav.zip")
            with zipfile.ZipFile(bad_trav, "w") as zf:
                zf.writestr("../escape.py", "print('evil')")
            with self.assertRaises(PluginManifestError):
                mgr.install_from_zip(bad_trav)

            bad_sym = os.path.join(tmp, "sym.zip")
            with zipfile.ZipFile(bad_sym, "w") as zf:
                zi = zipfile.ZipInfo("link.py")
                zi.create_system = 3  # Unix
                zi.external_attr = (stat.S_IFLNK | 0o777) << 16
                zf.writestr(zi, "/etc/passwd")
            with self.assertRaises(PluginManifestError):
                mgr.install_from_zip(bad_sym)


class TestPluginConfigAndArchitecture(unittest.TestCase):
    def test_config_roundtrip_strips_plugin_secrets_and_excludes_from_presets(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings_path = os.path.join(tmp, "settings.json")
            mirror_url = _make_url("https", "catalog.invalid", "")
            app_settings = get_default_app_settings()
            app_settings["plugins_enabled"] = "true"
            app_settings["plugins_disabled"] = ["DemoAdapter", "demoadapter", "  "]
            app_settings["plugin_settings"] = {
                "DemoAdapter": {
                    "mirror": mirror_url,
                    "password": "secret-password",
                    "api_key": "secret-key",
                }
            }
            with mock.patch("core.config._save_secret_secure", return_value=True), mock.patch(
                "core.config._load_secret_secure", return_value=""
            ):
                self.assertTrue(save_app_settings(settings_path, app_settings))
                with open(settings_path, encoding="utf-8") as fh:
                    raw = json.load(fh)
                self.assertEqual(raw["plugin_settings"], {"demoadapter": {"mirror": mirror_url}})

                loaded = get_default_app_settings()
                load_app_settings(settings_path, loaded)
                self.assertEqual(loaded["plugins_enabled"], "true")
                self.assertEqual(loaded["plugins_disabled"], ["demoadapter"])
                self.assertEqual(loaded["plugin_settings"], {"demoadapter": {"mirror": mirror_url}})

            preset = extract_preset_settings(app_settings)
            self.assertNotIn("plugins_enabled", preset)
            self.assertNotIn("plugins_disabled", preset)
            self.assertNotIn("plugin_settings", preset)

    def test_core_plugins_package_is_strictly_qt_free(self):
        plugins_pkg_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "core", "plugins")
        py_files = [
            os.path.join(plugins_pkg_dir, fn)
            for fn in os.listdir(plugins_pkg_dir)
            if fn.endswith(".py")
        ]
        self.assertGreaterEqual(len(py_files), 4)
        for fp in py_files:
            with open(fp, encoding="utf-8") as fh:
                tree = ast.parse(fh.read(), filename=fp)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertFalse(alias.name.startswith("PyQt"), f"PyQt import found in {fp}")
                elif isinstance(node, ast.ImportFrom):
                    mod = node.module or ""
                    self.assertFalse(mod.startswith("PyQt"), f"PyQt from-import found in {fp}")


if __name__ == "__main__":
    unittest.main()
