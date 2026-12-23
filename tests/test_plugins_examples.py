"""Валидационные тесты эталонных плагинов examples/plugins/ и документации docs/PLUGINS_*.md."""

from __future__ import annotations

import os
import tempfile
import unittest
import zipfile

from core.metadata_lookup import build_providers
from core.metadata_providers import (
    get_metadata_provider_descriptor,
    list_metadata_provider_ids,
)
from core.online_libraries.base import (
    create_provider,
    get_provider_descriptor,
    list_registered_providers,
)
from core.online_libraries.models import LibrarySourceConfig
from core.plugins.manager import PluginManager, set_plugin_manager

_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
_EXAMPLES_DIR = os.path.join(_REPO_ROOT, "examples", "plugins")


def _pack_plugin_dir_to_zip(src_dir: str, zip_path: str, *, wrap_root: bool = True) -> str:
    root_name = os.path.basename(os.path.normpath(src_dir))
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for walk_root, _dirs, files in os.walk(src_dir):
            for fname in files:
                if fname.endswith(".pyc") or "__pycache__" in walk_root:
                    continue
                full = os.path.join(walk_root, fname)
                rel = os.path.relpath(full, src_dir)
                arcname = os.path.join(root_name, rel) if wrap_root else rel
                zf.write(full, arcname)
    return zip_path


class TestExamplePlugins(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.plugins_dir = os.path.join(self._tmp.name, "plugins")
        self.data_dir = os.path.join(self._tmp.name, "plugin_data")
        os.makedirs(self.plugins_dir, exist_ok=True)
        os.makedirs(self.data_dir, exist_ok=True)
        self.manager: PluginManager | None = None

    def tearDown(self) -> None:
        if self.manager is not None:
            self.manager.unload_all()
        set_plugin_manager(None)
        self._tmp.cleanup()

    def test_load_examples_directly_and_exercise_providers(self) -> None:
        self.manager = PluginManager(
            plugins_dir=_EXAMPLES_DIR,
            data_root_dir=self.data_dir,
            app_settings={
                "plugins_enabled": "true",
                "plugins_approved": ["sample_catalog", "sample_metadata"],
                "plugin_settings": {"sample_metadata": {"lang_filter": "ru"}},
            },
        )
        set_plugin_manager(self.manager)
        records = self.manager.discover_and_load()
        by_id = {r.plugin_id: r for r in records}

        self.assertIn("sample_catalog", by_id)
        self.assertIn("sample_metadata", by_id)
        self.assertEqual(by_id["sample_catalog"].status, "loaded", by_id["sample_catalog"].error)
        self.assertEqual(by_id["sample_metadata"].status, "loaded", by_id["sample_metadata"].error)

        # Catalog provider checks
        self.assertIn("plugin_sample_catalog", list_registered_providers(include_plugins=True))
        cat_desc = get_provider_descriptor("plugin_sample_catalog")
        self.assertIsNotNone(cat_desc)
        assert cat_desc is not None
        self.assertFalse(cat_desc.is_builtin)
        self.assertEqual(cat_desc.plugin_id, "sample_catalog")

        src_cfg = LibrarySourceConfig(
            source_id="demo_cat",
            provider_type="plugin_sample_catalog",
            name="Demo Catalog",
            plugin_options={"shelf": "scifi"},
        )
        provider = create_provider(src_cfg)
        self.assertIsNotNone(provider.plugin_context)
        ok, msg = provider.check_session()
        self.assertTrue(ok)
        self.assertIn("scifi", msg)

        books, sync_res = provider.sync_catalog()
        self.assertEqual(len(books), 1)
        self.assertEqual(books[0].remote_id, "demo-001")
        self.assertEqual(sync_res.total_remote, 1)

        found = provider.search_remote("маяка")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].remote_id, "demo-002")

        out_path = os.path.join(self._tmp.name, "dl", "demo-001.fb2")
        final_path, fmt = provider.download_book(books[0], out_path)
        self.assertEqual(fmt, "fb2")
        self.assertTrue(os.path.isfile(final_path))
        with open(final_path, "rb") as fh:
            raw = fh.read()
        self.assertIn(b"<FictionBook", raw)
        self.assertIn(b"The Glass Observatory", raw)

        # Metadata provider checks (via build_providers with auto plugin_settings injection)
        self.assertIn("plugin_sample_metadata", list_metadata_provider_ids(include_plugins=True))
        meta_desc = get_metadata_provider_descriptor("plugin_sample_metadata")
        self.assertIsNotNone(meta_desc)
        assert meta_desc is not None
        self.assertFalse(meta_desc.is_builtin)

        built = build_providers(enabled_providers=("plugin_sample_metadata",))
        self.assertEqual(len(built), 1)
        # lang_filter="ru" from settings_getter filters out English record
        en_hits = built[0].search(title="Observatory")
        self.assertEqual(en_hits, [])
        ru_hits = built[0].search(title="Маяка")
        self.assertEqual(len(ru_hits), 1)
        self.assertEqual(ru_hits[0].provider, "plugin_sample_metadata")
        self.assertEqual(ru_hits[0].isbn, "9785000000002")

        # Clean unload removes both providers from registries
        self.manager.unload_all()
        self.assertNotIn("plugin_sample_catalog", list_registered_providers(include_plugins=True))
        self.assertNotIn("plugin_sample_metadata", list_metadata_provider_ids(include_plugins=True))

    def test_install_examples_from_zip_roundtrip(self) -> None:
        self.manager = PluginManager(
            plugins_dir=self.plugins_dir,
            data_root_dir=self.data_dir,
            app_settings={
                "plugins_enabled": "true",
                "plugins_approved": ["sample_catalog", "sample_metadata"],
            },
        )
        set_plugin_manager(self.manager)

        cat_zip = _pack_plugin_dir_to_zip(
            os.path.join(_EXAMPLES_DIR, "sample_catalog"),
            os.path.join(self._tmp.name, "sample_catalog.zip"),
            wrap_root=True,
        )
        meta_zip = _pack_plugin_dir_to_zip(
            os.path.join(_EXAMPLES_DIR, "sample_metadata"),
            os.path.join(self._tmp.name, "sample_metadata.zip"),
            wrap_root=False,
        )

        man_cat = self.manager.install_from_zip(cat_zip)
        man_meta = self.manager.install_from_zip(meta_zip)

        self.assertEqual(man_cat.plugin_id, "sample_catalog")
        self.assertEqual(man_meta.plugin_id, "sample_metadata")

        records = self.manager.discover_and_load()
        by_id = {r.plugin_id: r for r in records}
        self.assertEqual(by_id["sample_catalog"].status, "loaded", by_id["sample_catalog"].error)
        self.assertEqual(by_id["sample_metadata"].status, "loaded", by_id["sample_metadata"].error)
        self.assertIn("plugin_sample_catalog", list_registered_providers(include_plugins=True))
        self.assertIn("plugin_sample_metadata", list_metadata_provider_ids(include_plugins=True))

    def test_docs_exist_and_linked_in_readme(self) -> None:
        docs_dir = os.path.join(_REPO_ROOT, "docs")
        ru_doc = os.path.join(docs_dir, "PLUGINS_RU.md")
        en_doc = os.path.join(docs_dir, "PLUGINS_EN.md")
        readme = os.path.join(docs_dir, "README.md")

        self.assertTrue(os.path.isfile(ru_doc))
        self.assertTrue(os.path.isfile(en_doc))
        with open(readme, encoding="utf-8") as fh:
            readme_text = fh.read()
        self.assertIn("PLUGINS_RU.md", readme_text)
        self.assertIn("PLUGINS_EN.md", readme_text)


if __name__ == "__main__":
    unittest.main()
