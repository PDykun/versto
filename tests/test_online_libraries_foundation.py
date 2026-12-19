"""Тесты фундамента сетевых библиотек (Этап 1: модели, провайдеры, keyring, пути, SQLite FTS5, конфиг)."""

from __future__ import annotations

import json
import os
import tempfile
import unittest

from core.config import (
    _KEYCHAIN_ACCOUNT_RE,
    get_default_app_settings,
    load_app_settings,
    save_app_settings,
)
from core.fb2.common import DEFAULT_FILENAME_TOKENS
from core.online_libraries import (
    AUTH_BASIC,
    AUTH_BEARER,
    AUTH_NONE,
    AUTH_WEB_SESSION,
    DEFAULT_PATH_TEMPLATE,
    FILENAME_MODE_SETTINGS,
    MEDIA_TYPE_AUDIO,
    MEDIA_TYPE_COMIC,
    MEDIA_TYPE_TEXT,
    PROVIDER_AUTHOR_TODAY,
    PROVIDER_LITRES,
    PROVIDER_LOCAL_FOLDER,
    PROVIDER_OPDS,
    STORAGE_MODE_APP,
    STORAGE_MODE_CUSTOM,
    LibraryProviderDescriptor,
    LibrarySourceConfig,
    OnlineLibraryCatalogIndex,
    OnlineLibraryCredentials,
    OnlineLibraryProvider,
    ProviderConfigField,
    ProviderNotFoundError,
    RemoteBook,
    SyncResult,
    build_book_target_path,
    create_provider,
    get_provider_class,
    get_provider_descriptor,
    is_plugin_provider_type,
    is_valid_provider_type,
    list_provider_descriptors,
    list_registered_providers,
    make_credential_account,
    register_provider,
    render_book_relative_path,
    resolve_non_colliding_path,
    resolve_source_storage_dir,
    sanitize_source_id,
    unregister_provider,
    validate_path_template,
)


class _DummyProvider(OnlineLibraryProvider):
    provider_type = "dummy_test_provider"

    def check_session(self):
        return True, "ok"

    def sync_catalog(self, progress_callback=None, cancel_event=None):
        return [], SyncResult(source_id=self.source.source_id)

    def download_book(self, book, dest_path, *, preferred_formats=None, progress_callback=None, cancel_event=None):
        return dest_path, "fb2"


class TestOnlineLibrariesModels(unittest.TestCase):
    def test_sanitize_source_id(self):
        self.assertEqual(sanitize_source_id("My LitRes #1!"), "my_litres_1")
        self.assertEqual(sanitize_source_id("   "), "source")
        self.assertTrue(_KEYCHAIN_ACCOUNT_RE.fullmatch(make_credential_account("My OPDS Server (NAS)", "secret")))

    def test_source_config_roundtrip_and_field_filtering(self):
        raw = {
            "source_id": "LitRes Main",
            "provider_type": PROVIDER_LITRES,
            "name": "Мой Литрес",
            "username": "reader@example.com",
            "allow_private_ips": True,
            "include_media_types": [MEDIA_TYPE_TEXT, "invalid_type"],
        }
        for key in ("password", "token", "cookie"):
            raw[key] = "x"
        cfg = LibrarySourceConfig.from_dict(raw)
        self.assertEqual(cfg.source_id, "litres_main")
        self.assertEqual(cfg.provider_type, PROVIDER_LITRES)
        self.assertEqual(cfg.auth_type, AUTH_WEB_SESSION)
        self.assertFalse(cfg.allow_private_ips)
        self.assertEqual(cfg.include_media_types, (MEDIA_TYPE_TEXT,))

        dumped = cfg.to_dict()
        for forbidden in ("password", "token", "cookie", "session"):
            self.assertNotIn(forbidden, dumped)
        restored = LibrarySourceConfig.from_dict(dumped)
        self.assertEqual(restored, cfg)

    def test_opds_allows_private_ips_and_remote_book_meta(self):
        cfg = LibrarySourceConfig(
            source_id="calibre_nas",
            provider_type=PROVIDER_OPDS,
            name="Домашний Calibre",
            url="http://calibre.local:8080/opds",
            auth_type=AUTH_BASIC,
            allow_private_ips=True,
        )
        self.assertTrue(cfg.allow_private_ips)

        book = RemoteBook(
            source_id="calibre_nas",
            remote_id="b-42",
            title="Трудно быть богом",
            authors=("Аркадий Стругацкий", "Борис Стругацкий"),
            series="Мир Полудня",
            series_index="3",
            available_formats=("EPUB", ".FB2.ZIP"),
        )
        self.assertEqual(book.serno_num, 3)
        self.assertEqual(book.available_formats, ("epub", "fb2.zip"))
        meta = book.to_organizer_meta()
        self.assertEqual(meta["first"], "Аркадий")
        self.assertEqual(meta["last"], "Стругацкий")
        self.assertEqual(meta["series"], "Мир Полудня")
        self.assertEqual(meta["num"], "3")


class TestOnlineLibrariesProviderAndCredentials(unittest.TestCase):
    def test_credentials_memory_backend_and_session_json(self):
        store: dict[str, str] = {}

        def _save(acc, val):
            if val:
                store[acc] = val
            else:
                store.pop(acc, None)
            return True

        def _load(acc):
            return store.get(acc, "")

        creds = OnlineLibraryCredentials(saver_fn=_save, loader_fn=_load, availability_fn=lambda: True)
        self.assertTrue(creds.is_available())
        self.assertFalse(creds.has_credentials("litres_1"))

        creds.save_secret("litres_1", "val_a")
        self.assertTrue(creds.has_credentials("litres_1"))
        self.assertEqual(creds.load_secret("litres_1"), "val_a")

        creds.save_session_json("litres_1", {"sid": "abc", "expires": 12345})
        self.assertEqual(creds.load_session_json("litres_1"), {"sid": "abc", "expires": 12345})

        creds.save_secret("litres_1", "{not-json", kind="session")
        self.assertEqual(creds.load_session_json("litres_1"), {})

        creds.clear_source_credentials("litres_1")
        self.assertEqual(store, {})

    def test_credentials_session_memory_fallback_when_keyring_fails(self):
        creds = OnlineLibraryCredentials(
            saver_fn=lambda _acc, _val: False,
            loader_fn=lambda _acc: None,
            availability_fn=lambda: False,
        )
        self.assertFalse(creds.save_secret("litres_mem", "tok_mem"))
        self.assertTrue(creds.has_credentials("litres_mem"))
        self.assertEqual(creds.load_secret("litres_mem"), "tok_mem")

        self.assertFalse(creds.save_session_json("litres_mem", {"sid": "sid_mem_1"}))
        self.assertEqual(creds.load_session_json("litres_mem"), {"sid": "sid_mem_1"})

        creds.clear_source_credentials("litres_mem")
        self.assertFalse(creds.has_credentials("litres_mem"))
        self.assertEqual(creds.load_session_json("litres_mem"), {})

    def test_provider_registry_and_format_selection(self):
        register_provider(_DummyProvider)
        with self.assertRaises(ProviderNotFoundError):
            get_provider_class("unregistered_provider")
        src = LibrarySourceConfig(source_id="opds_1", provider_type=PROVIDER_OPDS, name="Test")
        self.assertIsNotNone(create_provider(src))
        litres_src = LibrarySourceConfig(source_id="litres_1", provider_type=PROVIDER_LITRES, name="LitRes")
        self.assertIsNotNone(create_provider(litres_src))

        prov = _DummyProvider(src)
        book_ok = RemoteBook(
            source_id="opds_1",
            remote_id="1",
            title="Книга",
            available_formats=("pdf", "epub", "fb2"),
        )
        self.assertEqual(prov.select_best_format(book_ok), "fb2")
        self.assertEqual(prov.select_best_format(book_ok, preferred_formats=("epub", "pdf")), "epub")
        self.assertIsNone(prov.select_best_format(book_ok, preferred_formats=("fb3",)))

        book_exotic = RemoteBook(
            source_id="opds_1",
            remote_id="1b",
            title="Редкий формат",
            available_formats=("djvu",),
        )
        # В режиме Авто (DEFAULT_FORMAT_PRIORITY) допускается фолбэк на первый доступный формат
        self.assertEqual(prov.select_best_format(book_exotic), "djvu")
        # При указании конкретного формата фолбэк запрещён
        self.assertIsNone(prov.select_best_format(book_exotic, preferred_formats=("fb2", "fb2.zip")))

        book_drm = RemoteBook(
            source_id="opds_1",
            remote_id="2",
            title="DRM книга",
            available_formats=("epub",),
            is_drm_only=True,
        )
        self.assertIsNone(prov.select_best_format(book_drm))


class TestOnlineLibrariesPaths(unittest.TestCase):
    def test_validate_path_template(self):
        self.assertEqual(
            DEFAULT_PATH_TEMPLATE,
            "{author_last} {author_first} {author_middle}/{series}/{serno} - {title}",
        )
        self.assertEqual(validate_path_template(DEFAULT_PATH_TEMPLATE), (True, ""))
        self.assertEqual(validate_path_template("{author}/{series}/{serno} - {title}"), (True, ""))
        self.assertEqual(validate_path_template("{author_last}/{title}"), (True, ""))
        self.assertEqual(
            validate_path_template("{author_last} {author_first} {author_middle}/{year}/{serno_raw} - {title} [{format}] ({remote_id})"),
            (True, ""),
        )
        self.assertFalse(validate_path_template("")[0])
        self.assertFalse(validate_path_template("/abs/{title}")[0])
        self.assertFalse(validate_path_template("../{title}")[0])
        self.assertFalse(validate_path_template("{author}/{unknown_tag}")[0])
        self.assertFalse(validate_path_template("{author}/{title")[0])

    def test_default_template_with_and_without_series_and_middle_name(self):
        # Автор с именем, отчеством и фамилией + серия и номер
        book_full_name = RemoteBook(
            source_id="litres",
            remote_id="100",
            title="Война и мир",
            authors=("Лев Николаевич Толстой",),
            series="Русская классика",
            series_index="1",
            year="1869",
        )
        sub_parts, stem, ext = render_book_relative_path(book_full_name, "fb2.zip")
        self.assertEqual(sub_parts, ["Толстой Лев Николаевич", "Русская классика"])
        self.assertEqual(stem, "01 - Война и мир")
        self.assertEqual(ext, ".fb2.zip")

        # Автор без отчества и без серии (лишний пробел после имени убирается, пустая серия пропускается)
        book_two_part = RemoteBook(
            source_id="litres",
            remote_id="101",
            title="Пикник на обочине",
            authors=("Аркадий Стругацкий",),
            series="",
            series_index="",
        )
        sub_parts2, stem2, ext2 = render_book_relative_path(book_two_part, "epub")
        self.assertEqual(sub_parts2, ["Стругацкий Аркадий"])
        self.assertEqual(stem2, "Пикник на обочине")
        self.assertEqual(ext2, ".epub")

        # Автор из одного слова и серия без номера
        book_single_word = RemoteBook(
            source_id="litres",
            remote_id="102",
            title="Государство",
            authors=("Платон",),
            series="Античная философия",
            series_index="",
        )
        sub_parts3, stem3, _ = render_book_relative_path(book_single_word, "fb2")
        self.assertEqual(sub_parts3, ["Платон", "Античная философия"])
        self.assertEqual(stem3, "Государство")

        # Пустой автор -> Unknown Author
        book_no_author = RemoteBook(
            source_id="litres",
            remote_id="103",
            title="Безымянная рукопись",
            authors=(),
        )
        sub_parts4, stem4, _ = render_book_relative_path(book_no_author, "fb2")
        self.assertEqual(sub_parts4, ["Unknown Author"])
        self.assertEqual(stem4, "Безымянная рукопись")

        # Обратная совместимость: плейсхолдер {author} продолжает работать как раньше
        book_coauthors = RemoteBook(
            source_id="litres",
            remote_id="104",
            title="Трудно быть богом",
            authors=("Аркадий и Борис Стругацкие",),
            series="Мир Полудня",
            series_index="1",
        )
        sub_legacy, stem_legacy, ext_legacy = render_book_relative_path(
            book_coauthors,
            "fb2.zip",
            path_template="{author}/{series}/{serno} - {title}",
        )
        self.assertEqual(sub_legacy, ["Аркадий и Борис Стругацкие", "Мир Полудня"])
        self.assertEqual(stem_legacy, "01 - Трудно быть богом")
        self.assertEqual(ext_legacy, ".fb2.zip")

    def test_settings_filename_mode_and_windows_max_path_and_collisions(self):
        with tempfile.TemporaryDirectory() as tmp:
            book = RemoteBook(
                source_id="litres",
                remote_id="200",
                title="Очень " + ("длинное название книги " * 12),
                authors=("CON",),
                series="Серия " + ("с очень длинным именем " * 8),
                series_index="4",
            )
            _, stem_cfg, _ = render_book_relative_path(
                book,
                "fb2",
                filename_mode=FILENAME_MODE_SETTINGS,
                filename_tokens=DEFAULT_FILENAME_TOKENS,
            )
            self.assertTrue(stem_cfg)

            sub_parts, _, _ = render_book_relative_path(book, "fb2.zip")
            self.assertEqual(sub_parts[0], "CON_")

            max_p = max(len(os.path.abspath(tmp)) + 60, 140)
            target = build_book_target_path(
                book,
                tmp,
                "fb2.zip",
                platform_name="win32",
                max_path=max_p,
            )
            self.assertTrue(target.endswith(".fb2.zip"))
            self.assertLessEqual(len(target), max_p)

            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "wb") as fh:
                fh.write(b"data")
            alt = resolve_non_colliding_path(target, tmp)
            self.assertNotEqual(alt, target)
            self.assertTrue(alt.endswith(" (2).fb2.zip"))

            src_app = LibrarySourceConfig(
                source_id="litres",
                provider_type=PROVIDER_LITRES,
                name="L",
                storage_mode=STORAGE_MODE_APP,
            )
            self.assertEqual(
                resolve_source_storage_dir(src_app, tmp),
                os.path.join(os.path.abspath(tmp), "online_libraries", "litres"),
            )
            custom_dir = os.path.join(tmp, "my_books")
            src_custom = LibrarySourceConfig(
                source_id="litres",
                provider_type=PROVIDER_LITRES,
                name="L",
                storage_mode=STORAGE_MODE_CUSTOM,
                custom_dir=custom_dir,
            )
            self.assertEqual(resolve_source_storage_dir(src_custom, tmp), os.path.abspath(custom_dir))


class TestOnlineLibraryCatalogIndex(unittest.TestCase):
    def test_upsert_search_filters_media_types_and_local_verification(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "online_libraries_cache.sqlite")
            idx = OnlineLibraryCatalogIndex(db_path)

            books = [
                RemoteBook(
                    source_id="litres",
                    remote_id="1",
                    title="Трудно быть богом",
                    authors=("Аркадий и Борис Стругацкие",),
                    series="Мир Полудня",
                    series_index="1",
                    available_formats=("fb2", "epub"),
                ),
                RemoteBook(
                    source_id="litres",
                    remote_id="2",
                    title="Задача трёх тел 100%_special",
                    authors=("Лю Цысинь",),
                    series="Воспоминания о прошлом Земли",
                    series_index="1",
                    is_drm_only=True,
                ),
                RemoteBook(
                    source_id="litres",
                    remote_id="3",
                    title="Аудиокнига тест",
                    authors=("Диктор",),
                    media_type=MEDIA_TYPE_AUDIO,
                ),
                RemoteBook(
                    source_id="litres",
                    remote_id="4",
                    title="Комикс тест",
                    authors=("Художник",),
                    media_type=MEDIA_TYPE_COMIC,
                ),
            ]
            res = idx.upsert_books("litres", books, prune_missing=True)
            self.assertEqual(res, {"added": 4, "updated": 0, "removed": 0})

            counts = idx.get_counts("litres")
            self.assertEqual(counts, {"total": 2, "downloaded": 0, "cloud": 1, "drm": 1, "skipped_media": 2})

            book_file = os.path.join(tmp, "book1.fb2")
            with open(book_file, "wb") as fh:
                fh.write(b"<FictionBook/>")
            self.assertTrue(idx.mark_downloaded("litres", "1", book_file, "fb2"))

            res2 = idx.upsert_books("litres", books[:2], prune_missing=True)
            self.assertEqual(res2, {"added": 0, "updated": 2, "removed": 2})
            b1 = idx.get_book("litres", "1")
            self.assertIsNotNone(b1)
            self.assertEqual(b1.local_path, os.path.abspath(book_file))
            self.assertEqual(b1.local_format, "fb2")

            self.assertEqual(idx.search("litres", "Стругацкие")["total"], 1)
            self.assertEqual(idx.search("litres", status_filter="downloaded")["total"], 1)
            self.assertEqual(idx.search("litres", status_filter="drm")["total"], 1)
            self.assertEqual(idx.search("litres", status_filter="cloud")["total"], 0)
            self.assertEqual(idx.search("litres", "100%_special")["total"], 1)

            self.assertEqual(idx.verify_local_files("litres"), {"present": 1, "cleared": 0})
            os.remove(book_file)
            self.assertEqual(idx.verify_local_files("litres"), {"present": 0, "cleared": 1})
            self.assertEqual(idx.get_book("litres", "1").local_path, "")

            self.assertEqual(idx.delete_source("litres"), 2)
            self.assertEqual(idx.get_counts("litres")["total"], 0)


class TestOnlineLibrariesConfigIntegration(unittest.TestCase):
    def test_config_defaults_and_field_cleanup(self):
        defaults = get_default_app_settings()
        self.assertEqual(defaults["online_libraries"], [])
        self.assertEqual(defaults["online_libraries_path_template"], DEFAULT_PATH_TEMPLATE)
        self.assertEqual(defaults["online_libraries_sidebar_collapsed"], "false")
        self.assertEqual(defaults["online_libraries_active_source"], "")

        with tempfile.TemporaryDirectory() as tmp:
            settings_path = os.path.join(tmp, "settings.json")
            app_settings = get_default_app_settings()
            entry = {
                "source_id": "litres_main",
                "provider_type": PROVIDER_LITRES,
                "name": "Литрес",
            }
            entry["password"] = "x"
            entry["token"] = "y"
            app_settings["online_libraries"] = [entry]
            save_app_settings(settings_path, app_settings)
            with open(settings_path, encoding="utf-8") as fh:
                saved = json.load(fh)
            self.assertEqual(len(saved["online_libraries"]), 1)
            self.assertNotIn("password", saved["online_libraries"][0])
            self.assertNotIn("token", saved["online_libraries"][0])

            saved["online_libraries_sidebar_collapsed"] = "invalid_val"
            saved["online_libraries_active_source"] = "   "
            saved["online_libraries_path_template"] = "{author}/{series}/{serno} - {title}"
            with open(settings_path, "w", encoding="utf-8") as fh:
                json.dump(saved, fh)
            reloaded = get_default_app_settings()
            load_app_settings(settings_path, reloaded)
            self.assertEqual(len(reloaded["online_libraries"]), 1)
            self.assertEqual(reloaded["online_libraries"][0]["source_id"], "litres_main")
            self.assertEqual(reloaded["online_libraries_sidebar_collapsed"], "false")
            self.assertEqual(reloaded["online_libraries_active_source"], "")
            self.assertEqual(reloaded["online_libraries_path_template"], DEFAULT_PATH_TEMPLATE)

            # Пользовательский глобальный шаблон (не legacy) и активный источник сохраняются при загрузке
            saved["online_libraries_path_template"] = "{author}/{title}"
            saved["online_libraries_active_source"] = " litres_main "
            with open(settings_path, "w", encoding="utf-8") as fh:
                json.dump(saved, fh)
            reloaded_custom = get_default_app_settings()
            load_app_settings(settings_path, reloaded_custom)
            self.assertEqual(reloaded_custom["online_libraries_path_template"], "{author}/{title}")
            self.assertEqual(reloaded_custom["online_libraries_active_source"], "litres_main")

    def test_remove_online_source_from_settings_clears_source_and_path_template(self):
        from core.online_libraries.services import remove_online_source_from_settings

        with tempfile.TemporaryDirectory() as tmp:
            settings_path = os.path.join(tmp, "settings.json")
            app_settings = get_default_app_settings()
            app_settings["online_libraries_path_template"] = "{author}/{title}"
            app_settings["online_libraries_active_source"] = "litres_main"
            app_settings["online_libraries"] = [
                LibrarySourceConfig(
                    source_id="local_books",
                    provider_type=PROVIDER_OPDS,
                    name="Books",
                    url="https://example.test/opds",
                    path_template="{author}/{title}",
                ).to_dict(),
                LibrarySourceConfig(
                    source_id="litres_main",
                    provider_type=PROVIDER_LITRES,
                    name="Литрес",
                    path_template="{author_last}/{title}",
                ).to_dict(),
            ]

            # Удаляем первую библиотеку — её настройки (включая path_template) исчезают, вторая остаётся активной
            rem = remove_online_source_from_settings(app_settings, "local_books")
            self.assertEqual([s.source_id for s in rem], ["litres_main"])
            self.assertEqual(len(app_settings["online_libraries"]), 1)
            self.assertEqual(app_settings["online_libraries"][0]["source_id"], "litres_main")
            self.assertEqual(app_settings["online_libraries_path_template"], "{author}/{title}")
            self.assertEqual(app_settings["online_libraries_active_source"], "litres_main")

            # Удаляем активную последнюю библиотеку — активный источник и шаблон сбрасываются
            rem_empty = remove_online_source_from_settings(app_settings, "litres_main")
            self.assertEqual(rem_empty, [])
            self.assertEqual(app_settings["online_libraries"], [])
            self.assertEqual(app_settings["online_libraries_path_template"], DEFAULT_PATH_TEMPLATE)
            self.assertEqual(app_settings["online_libraries_active_source"], "")

            save_app_settings(settings_path, app_settings)
            with open(settings_path, encoding="utf-8") as fh:
                persisted = json.load(fh)
            self.assertEqual(persisted["online_libraries"], [])
            self.assertEqual(persisted["online_libraries_path_template"], DEFAULT_PATH_TEMPLATE)
            self.assertEqual(persisted["online_libraries_active_source"], "")

    def test_presets_exclude_online_libraries_and_core_is_qt_free(self):
        import ast
        from pathlib import Path

        from core.presets import build_preset_payload, extract_preset_settings

        app_settings = get_default_app_settings()
        app_settings["online_libraries"] = [
            {
                "source_id": "litres_main",
                "provider_type": PROVIDER_LITRES,
                "name": "Private Source",
                "username": "user@example.test",
            }
        ]
        app_settings["online_libraries_path_template"] = "{author}/{title}"
        app_settings["online_libraries_sidebar_collapsed"] = "true"
        app_settings["online_libraries_active_source"] = "litres_main"

        extracted = extract_preset_settings(app_settings)
        for key in (
            "online_libraries",
            "online_libraries_path_template",
            "online_libraries_sidebar_collapsed",
            "online_libraries_active_source",
        ):
            self.assertNotIn(key, extracted)

        payload = build_preset_payload("Portable", app_settings, "")
        self.assertNotIn("online_libraries", payload["settings"])

        pkg_dir = Path(__file__).resolve().parent.parent / "core" / "online_libraries"
        for py_file in sorted(pkg_dir.glob("*.py")):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertFalse(alias.name.startswith("PyQt6"), f"PyQt6 import in {py_file}")
                elif isinstance(node, ast.ImportFrom) and node.module:
                    self.assertFalse(node.module.startswith("PyQt6"), f"PyQt6 import in {py_file}")


class TestOnlineLibrariesPluginExtensibility(unittest.TestCase):
    def test_plugin_provider_type_validation(self):
        self.assertTrue(is_plugin_provider_type("plugin_royalroad"))
        self.assertTrue(is_plugin_provider_type("plugin_opds_v2_custom"))
        self.assertFalse(is_plugin_provider_type("plugin_"))
        self.assertFalse(is_plugin_provider_type("plugin_a"))
        self.assertFalse(is_plugin_provider_type("plugin_" + "a" * 41))
        self.assertFalse(is_plugin_provider_type("plugin_bad-dash"))
        self.assertFalse(is_plugin_provider_type("litres"))
        self.assertFalse(is_plugin_provider_type("unknown_catalog"))

        self.assertTrue(is_valid_provider_type(PROVIDER_LITRES))
        self.assertTrue(is_valid_provider_type("plugin_royalroad"))
        self.assertFalse(is_valid_provider_type("unknown_catalog"))
        self.assertFalse(is_valid_provider_type(""))

        with self.assertRaises(ValueError):
            LibrarySourceConfig(source_id="bad", provider_type="unknown_catalog", name="Bad")

    def test_plugin_source_config_roundtrip_and_nested_secret_stripping(self):
        raw = {
            "source_id": "rr_main",
            "provider_type": "plugin_royalroad",
            "name": "RoyalRoad",
            "url": "https://www.royalroad.com",
            "auth_type": AUTH_BEARER,
            "allow_private_ips": True,
            "plugin_options": {
                "shelf": "follow_list",
                "include_stubs": False,
                "max_pages": 5,
                "api_key": "secret_should_be_stripped",
                "token": "secret_tok",
                "password": "secret_pwd",
                "auth_token": "secret_auth",
                "bearer": "secret_bearer",
                "private_key": "secret_pk",
            },
        }
        cfg = LibrarySourceConfig.from_dict(raw)
        self.assertEqual(cfg.provider_type, "plugin_royalroad")
        self.assertTrue(cfg.allow_private_ips)
        self.assertEqual(cfg.plugin_options, {"shelf": "follow_list", "include_stubs": False, "max_pages": 5})

        dumped = cfg.to_dict()
        self.assertEqual(dumped["plugin_options"], {"shelf": "follow_list", "include_stubs": False, "max_pages": 5})
        self.assertEqual(LibrarySourceConfig.from_dict(dumped), cfg)

        with tempfile.TemporaryDirectory() as tmp:
            settings_path = os.path.join(tmp, "settings.json")
            app_settings = get_default_app_settings()
            app_settings["online_libraries"] = [raw]
            save_app_settings(settings_path, app_settings)
            with open(settings_path, encoding="utf-8") as fh:
                saved = json.load(fh)
            opts = saved["online_libraries"][0]["plugin_options"]
            self.assertEqual(opts, {"shelf": "follow_list", "include_stubs": False, "max_pages": 5})

    def test_builtin_provider_descriptors(self):
        import core.online_libraries.author_today_provider  # noqa: F401
        import core.online_libraries.litres_provider  # noqa: F401
        import core.online_libraries.local_folder_provider  # noqa: F401
        import core.online_libraries.opds_provider  # noqa: F401

        litres_desc = get_provider_descriptor(PROVIDER_LITRES)
        self.assertIsNotNone(litres_desc)
        self.assertTrue(litres_desc.is_builtin)
        self.assertEqual(litres_desc.supported_auth_types, (AUTH_WEB_SESSION,))
        self.assertTrue(litres_desc.supports_remote_search)

        at_desc = get_provider_descriptor(PROVIDER_AUTHOR_TODAY)
        self.assertIsNotNone(at_desc)
        self.assertTrue(at_desc.is_builtin)
        self.assertEqual(at_desc.supported_auth_types, (AUTH_BEARER,))
        self.assertFalse(at_desc.supports_remote_search)

        opds_desc = get_provider_descriptor(PROVIDER_OPDS)
        self.assertIsNotNone(opds_desc)
        self.assertTrue(opds_desc.is_builtin)
        self.assertTrue(opds_desc.supports_private_ips)
        self.assertEqual(opds_desc.supported_auth_types, (AUTH_NONE, AUTH_BASIC, AUTH_BEARER))

        local_desc = get_provider_descriptor(PROVIDER_LOCAL_FOLDER)
        self.assertIsNotNone(local_desc)
        self.assertTrue(local_desc.is_builtin)
        self.assertFalse(local_desc.supports_url)
        self.assertEqual(local_desc.supported_auth_types, (AUTH_NONE,))

    def test_plugin_registration_unregistration_descriptors_and_context(self):
        class _BadPluginNameProvider(_DummyProvider):
            provider_type = "custom_without_prefix"

        class _OverrideBuiltinProvider(_DummyProvider):
            provider_type = PROVIDER_LITRES

        class _RoyalRoadPluginProvider(OnlineLibraryProvider):
            provider_type = "plugin_royalroad"
            display_name = "RoyalRoad"
            default_url = "https://www.royalroad.com"
            supported_auth_types = (AUTH_NONE, AUTH_BEARER)
            supports_url = True
            supports_private_ips = False
            supports_remote_search = True
            config_fields = (
                ProviderConfigField(
                    key="shelf",
                    label="Shelf",
                    field_type="select",
                    default="follow_list",
                    options=(("follow_list", "Follow List"), ("read_later", "Read Later")),
                ),
            )

            def check_session(self):
                return True, "ok"

            def sync_catalog(self, progress_callback=None, cancel_event=None):
                return [], SyncResult(source_id=self.source.source_id)

            def download_book(self, book, dest_path, *, preferred_formats=None, progress_callback=None, cancel_event=None):
                return dest_path, "epub"

        with self.assertRaises(ValueError):
            register_provider(_BadPluginNameProvider, is_builtin=False)
        with self.assertRaises(ValueError):
            register_provider(_OverrideBuiltinProvider, is_builtin=False)
        with self.assertRaises(ValueError):
            unregister_provider(PROVIDER_LITRES)

        register_provider(_RoyalRoadPluginProvider, is_builtin=False, plugin_id="royalroad")
        try:
            self.assertIn("plugin_royalroad", list_registered_providers(include_plugins=True))
            self.assertNotIn("plugin_royalroad", list_registered_providers(include_plugins=False))

            desc = get_provider_descriptor("plugin_royalroad")
            self.assertIsInstance(desc, LibraryProviderDescriptor)
            self.assertFalse(desc.is_builtin)
            self.assertEqual(desc.plugin_id, "royalroad")
            self.assertEqual(desc.display_name, "RoyalRoad")
            self.assertEqual(len(desc.config_fields), 1)
            self.assertEqual(desc.config_fields[0].key, "shelf")

            all_descs = {d.provider_type for d in list_provider_descriptors(include_plugins=True)}
            builtin_descs = {d.provider_type for d in list_provider_descriptors(include_plugins=False)}
            self.assertIn("plugin_royalroad", all_descs)
            self.assertNotIn("plugin_royalroad", builtin_descs)

            sentinel_ctx = object()
            src = LibrarySourceConfig(source_id="rr_1", provider_type="plugin_royalroad", name="RR")
            prov = create_provider(src, plugin_context=sentinel_ctx)
            self.assertIs(prov.plugin_context, sentinel_ctx)

            opds_src = LibrarySourceConfig(source_id="opds_legacy", provider_type=PROVIDER_OPDS, name="OPDS")
            opds_prov = create_provider(opds_src, plugin_context=sentinel_ctx)
            self.assertIsNotNone(opds_prov)
        finally:
            self.assertTrue(unregister_provider("plugin_royalroad"))

        self.assertFalse(unregister_provider("plugin_royalroad"))
        self.assertIsNone(get_provider_descriptor("plugin_royalroad"))

    def test_credentials_clear_extra_kinds(self):
        store: dict[str, str] = {}

        def _save(acc, val):
            if val:
                store[acc] = val
            else:
                store.pop(acc, None)
            return True

        creds = OnlineLibraryCredentials(
            saver_fn=_save,
            loader_fn=lambda acc: store.get(acc, ""),
            availability_fn=lambda: True,
        )
        creds.save_secret("rr_1", "tok_1", kind="token")
        creds.save_secret("rr_1", "key_1", kind="api_key")
        self.assertEqual(creds.load_secret("rr_1", kind="api_key"), "key_1")
        creds.clear_source_credentials("rr_1", extra_kinds=("api_key",))
        self.assertEqual(store, {})

    def test_export_import_roundtrip_for_plugin_source(self):
        from core.online_libraries.export_import import (
            apply_libraries_import,
            export_libraries_config,
            parse_libraries_import_file,
        )

        with tempfile.TemporaryDirectory() as tmp:
            export_path = os.path.join(tmp, "libs_export.json")
            src = LibrarySourceConfig(
                source_id="rr_1",
                provider_type="plugin_royalroad",
                name="RoyalRoad",
                url="https://www.royalroad.com",
                auth_type=AUTH_BEARER,
                plugin_options={"shelf": "follow_list", "api_key": "must_strip"},
            )
            app_settings = get_default_app_settings()
            app_settings["online_libraries"] = [src.to_dict()]
            count = export_libraries_config(export_path, app_settings)
            self.assertEqual(count, 1)

            preview = parse_libraries_import_file(export_path)
            self.assertEqual(preview.skipped_invalid, 0)
            self.assertEqual(len(preview.sources), 1)
            self.assertEqual(preview.sources[0].provider_type, "plugin_royalroad")
            self.assertEqual(preview.sources[0].plugin_options, {"shelf": "follow_list"})
            self.assertEqual(preview.reauth_sources, ("RoyalRoad",))

            target_settings = get_default_app_settings()
            summary = apply_libraries_import(target_settings, preview, mode="merge")
            self.assertEqual(summary.added, 1)
            self.assertEqual(target_settings["online_libraries"][0]["plugin_options"], {"shelf": "follow_list"})


if __name__ == "__main__":
    unittest.main()
