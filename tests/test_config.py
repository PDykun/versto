import json
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from core.config import (
    DEFAULT_OUTPUT_NAME_TEMPLATE,
    DEVICE_PROFILES,
    _save_smtp_password_secure,
    atomic_write_text,
    get_default_app_settings,
    is_secure_password_storage_available,
    load_app_settings,
    migrate_fbc_config_211,
    save_app_settings,
    sync_settings_from_fbc_config,
    update_fbc_config_file,
)
from core.fb2_processor import DEFAULT_FILENAME_TOKENS

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE_CONFIG_YAML = os.path.join(PROJECT_ROOT, "config.yaml")
BASE_CSS_PATH = os.path.join(PROJECT_ROOT, "ebook_styles.css")
FBC_BIN = os.path.join(PROJECT_ROOT, "fbc.exe" if os.name == "nt" else "fbc")


class TestConfig(unittest.TestCase):
    def test_default_output_name_template_backslash_escaping(self):
        from core.config import DEFAULT_TITLE_META_TEMPLATE

        self.assertIn('replace "\\\\" "\u2215" $out', DEFAULT_OUTPUT_NAME_TEMPLATE)
        self.assertIn('replace "/" "\u2215" $out', DEFAULT_OUTPUT_NAME_TEMPLATE)
        self.assertNotIn('replace "\\" ', DEFAULT_OUTPUT_NAME_TEMPLATE)
        self.assertIn("index .Series 0", DEFAULT_OUTPUT_NAME_TEMPLATE)
        self.assertNotIn('join "/" $seriesPath', DEFAULT_OUTPUT_NAME_TEMPLATE)
        self.assertIn("index .Series 0", DEFAULT_TITLE_META_TEMPLATE)
        self.assertNotIn('join "/" $seriesPath', DEFAULT_TITLE_META_TEMPLATE)

    def test_device_profiles_complete(self):
        for key in (
            "kindle",
            "kindle_scribe_2024",
            "kindle_scribe_2025",
            "kindle_scribe_colorsoft",
            "kobo",
            "pocketbook",
            "onyx_boox",
            "remarkable",
            "pdf",
        ):
            self.assertIn(key, DEVICE_PROFILES)
            prof = DEVICE_PROFILES[key]
            for field in ("output_format", "screen_width", "screen_height", "screen_dpi", "footnotes_mode"):
                self.assertIn(field, prof, f"{key} missing {field}")
        rm = DEVICE_PROFILES["remarkable"]
        self.assertEqual(rm["output_format"], "pdf")
        self.assertEqual((rm["screen_width"], rm["screen_height"], rm["screen_dpi"]), ("1620", "2160", "229"))

    def test_bw_device_profiles_and_bundled_presets_enable_grayscale(self):
        bw_profiles = ("kindle", "kindle_scribe_2024", "kindle_scribe_2025", "pocketbook", "onyx_boox")
        color_or_neutral_profiles = ("kindle_scribe_colorsoft", "kobo", "remarkable", "pdf")

        for key in bw_profiles:
            prof = DEVICE_PROFILES[key]
            self.assertEqual(prof.get("image_color_profile"), "eink_bw", f"{key} should use eink_bw")
            self.assertEqual(prof.get("grayscale"), "luma", f"{key} should enable grayscale='luma'")

        for key in color_or_neutral_profiles:
            prof = DEVICE_PROFILES[key]
            self.assertEqual(prof.get("grayscale"), "none", f"{key} should keep grayscale='none'")

        presets_dir = os.path.join(PROJECT_ROOT, "presets_defaults")
        preset_files = [f for f in sorted(os.listdir(presets_dir)) if f.endswith(".verstopreset.json")]
        self.assertGreaterEqual(len(preset_files), 8)
        for fname in preset_files:
            with open(os.path.join(presets_dir, fname), encoding="utf-8") as fh:
                payload = json.load(fh)
            st = payload.get("settings") or {}
            img_prof = st.get("image_color_profile", "none")
            if img_prof in ("eink_bw", "eink_bw_16_dither"):
                self.assertEqual(st.get("grayscale"), "luma", f"B&W preset {fname} should have grayscale='luma'")
            else:
                self.assertEqual(st.get("grayscale"), "none", f"Color preset {fname} should have grayscale='none'")

    def test_migrate_fbc_config_211_and_autoheal(self):
        legacy_yaml = (
            "version: 1\n"
            "document:\n"
            '  stylesheet_path: "/old/path.css"\n'
            "  output_name_template: |\n"
            '    {{- $title = replace "\\" "∕" $title -}}\n'
            "  images:\n"
            "    use_broken: false\n"
            "    remove_transparency: false\n"
            "    scale_factor: 1.0\n"
            "    markdown: external\n"
        )
        with tempfile.TemporaryDirectory() as td:
            cfg = os.path.join(td, "config.yaml")
            with open(cfg, "w", encoding="utf-8") as f:
                f.write(legacy_yaml)

            migrate_fbc_config_211(cfg, BASE_CSS_PATH)

            with open(cfg, encoding="utf-8") as f:
                text = f.read()
            self.assertIn('replace "\\\\" "∕"', text)
            self.assertIn("markdown:", text)
            self.assertIn("images: external", text)
            self.assertIn("kfx:", text)
            self.assertIn("azw3:", text)
            self.assertIn("fit_to_screen: false", text)
            self.assertIn("baseline_jpeg: false", text)
            self.assertIn("grayscale: none", text)

    def test_update_and_sync_config_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = os.path.join(td, "config.yaml")
            shutil.copy2(BASE_CONFIG_YAML, cfg)

            st = get_default_app_settings()
            st.update(
                {
                    "screen_width": "1404",
                    "screen_height": "1872",
                    "screen_dpi": "227",
                    "footnotes_mode": "floatRenumbered",
                    "insert_soft_hyphen": "true",
                    "dropcaps_enable": "false",
                    "file_name_transliterate": "true",
                    "meta_transliterate": "true",
                    "text_transform_speech": "true",
                    "text_transform_dashes": "true",
                    "text_transform_dialogue": "true",
                    "annotation_enable": "false",
                    "toc_page_placement": "before",
                    "open_from_cover": "false",
                    "cover_generate": "true",
                    "azw3_compression": "huffdic",
                    "azw3_apnx": "eink",
                    "kfx_compression": "lzma",
                    "markdown_images": "embedded",
                    "grayscale": "luma",
                    "fit_to_screen": "true",
                    "baseline_jpeg": "true",
                    "filename_mode": "custom",
                    "filename_tokens": DEFAULT_FILENAME_TOKENS,
                    "title_template_mode": "custom",
                    "title_template_tokens": [
                        {"type": "text", "value": "["},
                        {"type": "tag", "id": "series"},
                        {"type": "text", "value": " #"},
                        {"type": "tag", "id": "num"},
                        {"type": "text", "value": "] "},
                        {"type": "tag", "id": "title"},
                    ],
                }
            )

            update_fbc_config_file(cfg, BASE_CSS_PATH, st)

            loaded = get_default_app_settings()
            sync_settings_from_fbc_config(cfg, loaded)

            for key in (
                "screen_width",
                "screen_height",
                "screen_dpi",
                "footnotes_mode",
                "insert_soft_hyphen",
                "dropcaps_enable",
                "file_name_transliterate",
                "meta_transliterate",
                "text_transform_speech",
                "text_transform_dashes",
                "text_transform_dialogue",
                "annotation_enable",
                "toc_page_placement",
                "open_from_cover",
                "cover_generate",
                "azw3_compression",
                "azw3_apnx",
                "kfx_compression",
                "markdown_images",
                "grayscale",
                "fit_to_screen",
                "baseline_jpeg",
            ):
                self.assertEqual(loaded[key], st[key], f"Mismatch for {key}")

            if os.path.isfile(FBC_BIN):
                out_cfg = os.path.join(td, "active.yaml")
                res = subprocess.run(
                    [FBC_BIN, "-c", cfg, "dumpconfig", out_cfg],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(res.returncode, 0, res.stderr or res.stdout)

    def test_load_app_settings_migrates_legacy_themes(self):
        with tempfile.TemporaryDirectory() as td:
            sp = os.path.join(td, "settings.json")
            with open(sp, "w", encoding="utf-8") as f:
                json.dump({"theme": "Nordic Slate", "language": "ru"}, f)

            st = get_default_app_settings()
            with patch("core.config._load_smtp_password_secure", return_value=""), patch(
                "core.config._save_smtp_password_secure", return_value=True
            ):
                load_app_settings(sp, st)

            self.assertEqual(st["theme"], "Modern")
            self.assertEqual(st["theme_family"], "Modern")
            self.assertIn(st["theme_mode"], ("auto", "light", "dark"))

    def test_secure_password_storage_check_and_save_behavior(self):
        with tempfile.TemporaryDirectory() as td:
            sp = os.path.join(td, "settings.json")
            st = get_default_app_settings()
            st["smtp_password"] = "secret123"

            with patch("core.config._save_smtp_password_secure", return_value=True):
                save_app_settings(sp, st)
            with open(sp, encoding="utf-8") as f:
                saved_secure = json.load(f)
            self.assertEqual(saved_secure["smtp_password"], "")

            st["google_books_api_key"] = "AIzaSecret999"
            st["opds_password"] = "opds_secret_999"
            with patch("core.config._save_smtp_password_secure", return_value=False), \
                 patch("core.config._save_google_books_key_secure", return_value=False), \
                 patch("core.config._save_opds_password_secure", return_value=False), \
                 patch("core.config.logger.warning") as mock_warn:
                save_app_settings(sp, st)
                self.assertEqual(mock_warn.call_count, 3)

            with open(sp, encoding="utf-8") as f:
                raw_text = f.read()
                saved_fallback = json.loads(raw_text)
            self.assertEqual(saved_fallback["smtp_password"], "")
            self.assertEqual(saved_fallback["google_books_api_key"], "")
            self.assertEqual(saved_fallback["opds_password"], "")
            self.assertNotIn("secret123", raw_text)
            self.assertNotIn("AIzaSecret999", raw_text)
            self.assertNotIn("opds_secret_999", raw_text)
            # В памяти текущей сессии секреты сохраняются
            self.assertEqual(st["smtp_password"], "secret123")
            self.assertEqual(st["google_books_api_key"], "AIzaSecret999")
            self.assertEqual(st["opds_password"], "opds_secret_999")

        with patch("core.config.HAS_KEYRING", False), patch("core.config.sys.platform", "win32"):
            self.assertFalse(is_secure_password_storage_available())
        with patch("core.config.HAS_KEYRING", False), patch("core.config.sys.platform", "darwin"):
            self.assertTrue(is_secure_password_storage_available())

    def test_atomic_write_text_leaves_no_temp_files(self):
        with tempfile.TemporaryDirectory() as td:
            target = os.path.join(td, "sample.json")
            atomic_write_text(target, '{"ok": true}')
            with open(target, encoding="utf-8") as f:
                self.assertEqual(json.load(f), {"ok": True})
            self.assertEqual(os.listdir(td), ["sample.json"])

    def test_load_app_settings_backs_up_corrupted_json(self):
        with tempfile.TemporaryDirectory() as td:
            sp = os.path.join(td, "settings.json")
            raw_broken = "{not valid json"
            with open(sp, "w", encoding="utf-8") as f:
                f.write(raw_broken)

            st = get_default_app_settings()
            with patch("core.config._load_smtp_password_secure", return_value=""), patch(
                "core.config._save_smtp_password_secure", return_value=True
            ), self.assertLogs("versto.config", level="WARNING") as cm:
                load_app_settings(sp, st)
            self.assertTrue(any("Повреждённый settings.json" in line for line in cm.output))

            bak_files = [
                os.path.join(td, fn)
                for fn in os.listdir(td)
                if fn.startswith("settings.json.corrupt.") and fn.endswith(".bak")
            ]
            self.assertEqual(len(bak_files), 1)
            with open(bak_files[0], encoding="utf-8") as f:
                self.assertEqual(f.read(), raw_broken)

    def test_save_smtp_password_macos_uses_stdin_not_argv(self):
        import core.config as cfg

        secret = 'p@ss "word" \\ тест'
        fake_find = subprocess.CompletedProcess(["security", "find-generic-password"], 44, stdout="", stderr="")
        fake_add = subprocess.CompletedProcess(["security", "-i"], 0, stdout="", stderr="")
        cfg._reset_secret_vault_cache()
        with patch("core.config.HAS_KEYRING", False), patch(
            "core.config.sys.platform", "darwin"
        ), patch("core.config.subprocess.run", side_effect=[fake_find, fake_add]) as mock_run:
            ok = _save_smtp_password_secure(secret)
            self.assertTrue(ok)
            self.assertEqual(mock_run.call_count, 2)
            for call_args, _ in mock_run.call_args_list:
                self.assertNotIn(secret, call_args[0])
            args, kwargs = mock_run.call_args_list[1]
            self.assertEqual(args[0], ["security", "-i"])
            stdin_text = kwargs.get("input", "")
            self.assertIn(f'-a "{cfg.KEYRING_VAULT_ACCOUNT}"', stdin_text)
            self.assertIn("-X ", stdin_text)
            hex_payload = stdin_text.split("-X ", 1)[1].strip()
            decoded = json.loads(bytes.fromhex(hex_payload).decode("utf-8"))
            self.assertEqual(decoded.get("smtp_password"), secret)

    def test_atomic_write_text_preserves_permissions(self):
        if os.name == "nt":
            self.skipTest("POSIX file permissions are not applicable on Windows")
        import stat

        with tempfile.TemporaryDirectory() as td:
            regular = os.path.join(td, "config.yaml")
            with open(regular, "w", encoding="utf-8") as fh:
                fh.write("v: 1\n")
            os.chmod(regular, 0o644)
            atomic_write_text(regular, "v: 2\n")
            self.assertEqual(stat.S_IMODE(os.stat(regular).st_mode), 0o644)

            settings_path = os.path.join(td, "settings.json")
            atomic_write_text(settings_path, '{"ok": true}')
            self.assertEqual(stat.S_IMODE(os.stat(settings_path).st_mode), 0o600)

    def test_load_app_settings_preserves_custom_theme_family(self):
        with tempfile.TemporaryDirectory() as td:
            sp = os.path.join(td, "settings.json")
            with open(sp, "w", encoding="utf-8") as f:
                json.dump({"theme": "Sepia", "theme_family": "Sepia", "theme_mode": "dark", "language": "ru"}, f)

            st = get_default_app_settings()
            custom_choices = [("Modern", "Modern"), ("Golden", "Golden"), ("Sepia", "Sepia")]
            with patch("core.config.get_theme_choices", return_value=custom_choices), patch(
                "core.config._load_smtp_password_secure", return_value=""
            ), patch("core.config._save_smtp_password_secure", return_value=True):
                load_app_settings(sp, st)

            self.assertEqual(st["theme"], "Sepia")
            self.assertEqual(st["theme_family"], "Sepia")
            self.assertEqual(st["theme_mode"], "dark")

    def test_extended_fbc_config_v210_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = os.path.join(td, "config.yaml")
            shutil.copy2(BASE_CONFIG_YAML, cfg)

            st = get_default_app_settings()
            st.update(
                {
                    "annotation_in_toc": "true",
                    "toc_type": "flat",
                    "toc_include_untitled": "true",
                    "page_map_enable": "true",
                    "page_map_size": "1800",
                    "page_map_adobe_de": "true",
                    "fix_zip": "true",
                    "image_scale_factor": "0.75",
                }
            )
            update_fbc_config_file(cfg, BASE_CSS_PATH, st)

            loaded = get_default_app_settings()
            sync_settings_from_fbc_config(cfg, loaded)

            for key in (
                "annotation_in_toc",
                "toc_type",
                "toc_include_untitled",
                "page_map_enable",
                "page_map_size",
                "page_map_adobe_de",
                "fix_zip",
                "image_scale_factor",
            ):
                self.assertEqual(loaded[key], st[key], f"Mismatch for {key}")

            if os.path.isfile(FBC_BIN):
                out_cfg = os.path.join(td, "active.yaml")
                res = subprocess.run(
                    [FBC_BIN, "-c", cfg, "dumpconfig", out_cfg],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(res.returncode, 0, res.stderr or res.stdout)

    def test_google_books_api_key_secure_storage_and_providers_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            sp = os.path.join(td, "settings.json")
            st = get_default_app_settings()
            st["metadata_providers"] = ["fantlab", "openlibrary", "googlebooks"]
            st["google_books_api_key"] = "AIzaTestKey123"

            stored = {}

            def _fake_save_gb(key):
                stored["gb"] = key
                return True

            with patch("core.config._save_smtp_password_secure", return_value=True), \
                 patch("core.config._save_google_books_key_secure", side_effect=_fake_save_gb):
                save_app_settings(sp, st)

            with open(sp, encoding="utf-8") as f:
                raw_saved = json.load(f)
            self.assertEqual(raw_saved["google_books_api_key"], "")
            self.assertEqual(raw_saved["metadata_providers"], ["fantlab", "openlibrary", "googlebooks"])
            self.assertEqual(stored["gb"], "AIzaTestKey123")

            loaded = get_default_app_settings()
            with patch("core.config._load_smtp_password_secure", return_value=""), \
                 patch("core.config._save_smtp_password_secure", return_value=True), \
                 patch("core.config._load_google_books_key_secure", return_value=stored["gb"]), \
                 patch("core.config._save_google_books_key_secure", return_value=True):
                load_app_settings(sp, loaded)

            self.assertEqual(loaded["google_books_api_key"], "AIzaTestKey123")
            self.assertEqual(loaded["metadata_providers"], ["fantlab", "openlibrary", "googlebooks"])


    def test_keychain_account_validation_rejects_unsafe_names(self):
        from core.config import _load_secret_secure, _save_secret_secure

        self.assertFalse(_save_secret_secure('bad"account', "val"))
        self.assertFalse(_save_secret_secure("bad\naccount", "val"))
        self.assertIsNone(_load_secret_secure("../bad"))

    def test_keychain_macos_subprocess_uses_timeout_and_handles_expiry(self):
        from core.config import _load_secret_secure, _save_secret_secure

        with patch("core.config.HAS_KEYRING", False), patch(
            "core.config.sys.platform", "darwin"
        ), patch("core.config.subprocess.run", side_effect=subprocess.TimeoutExpired(["security"], 5)) as mock_run:
            self.assertFalse(_save_secret_secure("smtp_password", "secret"))
            self.assertEqual(mock_run.call_args.kwargs.get("timeout"), 5)
            self.assertIsNone(_load_secret_secure("smtp_password"))
            self.assertEqual(mock_run.call_args.kwargs.get("timeout"), 5)


    def test_load_app_settings_migrates_legacy_default_filename_tokens_and_preserves_custom(self):
        from core.fb2_processor import LEGACY_DEFAULT_FILENAME_TOKENS

        with tempfile.TemporaryDirectory() as td:
            # 1. Пользователь ещё не включал «Пользовательский» (filename_mode == "default") и имел старый дефолт -> обновляем
            sp_legacy = os.path.join(td, "legacy.json")
            with open(sp_legacy, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "language": "ru",
                        "filename_mode": "default",
                        "filename_tokens": LEGACY_DEFAULT_FILENAME_TOKENS,
                    },
                    f,
                )
            st_legacy = get_default_app_settings()
            with patch("core.config._load_smtp_password_secure", return_value=""), patch(
                "core.config._save_smtp_password_secure", return_value=True
            ):
                load_app_settings(sp_legacy, st_legacy)
            self.assertEqual(st_legacy["filename_tokens"], DEFAULT_FILENAME_TOKENS)

            # 2. Пользователь сам настроил свой вариант -> должен сохраниться без изменений
            custom_tokens = [
                {"type": "tag", "id": "title"},
                {"type": "text", "value": " - "},
                {"type": "tag", "id": "last"},
            ]
            for mode in ("custom", "default"):
                sp_custom = os.path.join(td, f"custom_{mode}.json")
                with open(sp_custom, "w", encoding="utf-8") as f:
                    json.dump(
                        {
                            "language": "ru",
                            "filename_mode": mode,
                            "filename_tokens": custom_tokens,
                        },
                        f,
                    )
                st_custom = get_default_app_settings()
                with patch("core.config._load_smtp_password_secure", return_value=""), patch(
                    "core.config._save_smtp_password_secure", return_value=True
                ):
                    load_app_settings(sp_custom, st_custom)
                self.assertEqual(st_custom["filename_tokens"], custom_tokens)

            # 3. Пользователь уже в режиме custom со старым вариантом -> не перезаписываем
            sp_old_custom = os.path.join(td, "old_custom.json")
            with open(sp_old_custom, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "language": "ru",
                        "filename_mode": "custom",
                        "filename_tokens": LEGACY_DEFAULT_FILENAME_TOKENS,
                    },
                    f,
                )
            st_old_custom = get_default_app_settings()
            with patch("core.config._load_smtp_password_secure", return_value=""), patch(
                "core.config._save_smtp_password_secure", return_value=True
            ):
                load_app_settings(sp_old_custom, st_old_custom)
            self.assertEqual(st_old_custom["filename_tokens"], LEGACY_DEFAULT_FILENAME_TOKENS)


    def test_title_template_filename_mode_mirrors_filename_template(self):
        from ruamel.yaml import YAML

        from core.fb2_processor import build_fbc_output_name_template

        with tempfile.TemporaryDirectory() as td:
            cfg = os.path.join(td, "config.yaml")
            shutil.copy2(BASE_CONFIG_YAML, cfg)

            st = get_default_app_settings()
            self.assertEqual(st["title_template_mode"], "filename")

            # 1. filename_mode == "default" -> title_template повторяет дефолтный шаблон имени файла (без замены слешей)
            st["filename_mode"] = "default"
            update_fbc_config_file(cfg, BASE_CSS_PATH, st)
            yaml = YAML()
            with open(cfg, encoding="utf-8") as fh:
                doc = yaml.load(fh)["document"]
            expected_default_title = build_fbc_output_name_template(DEFAULT_FILENAME_TOKENS, for_metadata_title=True).strip()
            self.assertEqual(doc["metainformation"]["title_template"].strip(), expected_default_title)

            # 2. Меняем filename_mode на "custom" и меняем токены имени файла -> title_template обновляется точно так же
            custom_fn_tokens = [
                {"type": "tag", "id": "title"},
                {"type": "text", "value": " — "},
                {"type": "tag", "id": "last"},
            ]
            st["filename_mode"] = "custom"
            st["filename_tokens"] = custom_fn_tokens
            update_fbc_config_file(cfg, BASE_CSS_PATH, st)
            with open(cfg, encoding="utf-8") as fh:
                doc2 = yaml.load(fh)["document"]
            expected_custom_title = build_fbc_output_name_template(custom_fn_tokens, for_metadata_title=True).strip()
            self.assertEqual(doc2["metainformation"]["title_template"].strip(), expected_custom_title)

            # 3. Старый settings.json с title_template_mode == "default" мигрируется в "filename"
            sp = os.path.join(td, "legacy_title_mode.json")
            with open(sp, "w", encoding="utf-8") as f:
                json.dump({"language": "ru", "title_template_mode": "default"}, f)
            loaded = get_default_app_settings()
            with patch("core.config._load_smtp_password_secure", return_value=""), patch(
                "core.config._save_smtp_password_secure", return_value=True
            ):
                load_app_settings(sp, loaded)
            self.assertEqual(loaded["title_template_mode"], "filename")

    def test_cleanup_stale_temp_dirs_removes_old_and_keeps_fresh(self):
        import time

        from core.config import cleanup_stale_temp_dirs

        with tempfile.TemporaryDirectory() as td:
            old_prev = os.path.join(td, "fbc_preview_old")
            old_upd = os.path.join(td, "fbc_gui_update_old")
            fresh_prev = os.path.join(td, "fbc_preview_fresh")
            other_dir = os.path.join(td, "unrelated_dir")
            for d in (old_prev, old_upd, fresh_prev, other_dir):
                os.makedirs(d, exist_ok=True)
            old_ts = time.time() - 90000
            os.utime(old_prev, (old_ts, old_ts))
            os.utime(old_upd, (old_ts, old_ts))
            os.utime(other_dir, (old_ts, old_ts))

            removed = cleanup_stale_temp_dirs(max_age_sec=86400, temp_root=td)
            self.assertEqual(removed, 2)
            self.assertFalse(os.path.exists(old_prev))
            self.assertFalse(os.path.exists(old_upd))
            self.assertTrue(os.path.isdir(fresh_prev))
            self.assertTrue(os.path.isdir(other_dir))

    def test_atomic_replace_retries_transient_permission_error_and_winerror_32(self):
        from core.fs_utils import atomic_replace

        real_replace = os.replace
        with tempfile.TemporaryDirectory() as td:
            # 1. Транзиентный PermissionError -> ретрай с backoff и успех
            src1 = os.path.join(td, "src1.tmp")
            dst1 = os.path.join(td, "dst1.txt")
            with open(src1, "w", encoding="utf-8") as fh:
                fh.write("v2")
            with open(dst1, "w", encoding="utf-8") as fh:
                fh.write("v1")

            calls = {"n": 0}
            sleeps = []

            def _flaky_perm(s, d):
                calls["n"] += 1
                if calls["n"] <= 2:
                    raise PermissionError(13, "Access is denied")
                return real_replace(s, d)

            with patch("core.fs_utils.os.replace", side_effect=_flaky_perm), patch(
                "core.fs_utils.time.sleep", side_effect=sleeps.append
            ):
                atomic_replace(src1, dst1, max_attempts=5, base_delay=0.01, max_delay=0.05)

            self.assertEqual(calls["n"], 3)
            self.assertEqual(sleeps, [0.01, 0.02])
            with open(dst1, encoding="utf-8") as fh:
                self.assertEqual(fh.read(), "v2")

            # 2. OSError с winerror=32 (sharing violation) -> ретрай и успех
            src2 = os.path.join(td, "src2.tmp")
            dst2 = os.path.join(td, "dst2.txt")
            with open(src2, "w", encoding="utf-8") as fh:
                fh.write("ok")
            calls2 = {"n": 0}

            def _flaky_win32(s, d):
                calls2["n"] += 1
                if calls2["n"] == 1:
                    err = OSError("sharing violation")
                    err.winerror = 32
                    raise err
                return real_replace(s, d)

            with patch("core.fs_utils.os.replace", side_effect=_flaky_win32), patch(
                "core.fs_utils.time.sleep"
            ) as mock_sleep2:
                atomic_replace(src2, dst2, max_attempts=3, base_delay=0.01)
            self.assertEqual(calls2["n"], 2)
            mock_sleep2.assert_called_once_with(0.01)

            # 3. Постоянный PermissionError -> проброс после исчерпания попыток
            with patch("core.fs_utils.os.replace", side_effect=PermissionError("locked")), patch(
                "core.fs_utils.time.sleep"
            ) as mock_sleep3:
                with self.assertRaises(PermissionError):
                    atomic_replace("a", "b", max_attempts=3, base_delay=0.01)
            self.assertEqual(mock_sleep3.call_count, 2)

            # 4. Не-PermissionError (FileNotFoundError) -> немедленный проброс без ретраев
            with patch("core.fs_utils.os.replace", side_effect=FileNotFoundError("missing")), patch(
                "core.fs_utils.time.sleep"
            ) as mock_sleep4:
                with self.assertRaises(FileNotFoundError):
                    atomic_replace("missing", "b", max_attempts=4, base_delay=0.01)
            mock_sleep4.assert_not_called()


    def test_load_app_settings_scrubs_legacy_plaintext_secrets_when_keyring_fails(self):
        import json
        from unittest.mock import patch

        import core.config as cfg

        with tempfile.TemporaryDirectory() as td:
            sp = os.path.join(td, "settings.json")
            with open(sp, "w", encoding="utf-8") as fh:
                json.dump(
                    {
                        "smtp_password": "legacy-smtp-secret",
                        "google_books_api_key": "legacy-gb-key",
                        "opds_password": "legacy-opds-secret",
                        "language": "ru",
                    },
                    fh,
                )

            app_settings = cfg.get_default_app_settings()
            with (
                patch.object(cfg, "_save_smtp_password_secure", return_value=False),
                patch.object(cfg, "_save_google_books_key_secure", return_value=False),
                patch.object(cfg, "_save_opds_password_secure", return_value=False),
                self.assertLogs("versto.config", level="WARNING") as cm,
            ):
                cfg.load_app_settings(sp, app_settings)

            # В памяти текущей сессии значения доступны, но на диске plaintext-секреты очищены
            self.assertEqual(app_settings["smtp_password"], "legacy-smtp-secret")
            self.assertEqual(app_settings["google_books_api_key"], "legacy-gb-key")
            self.assertEqual(app_settings["opds_password"], "legacy-opds-secret")
            with open(sp, encoding="utf-8") as fh:
                saved = json.load(fh)
            self.assertEqual(saved["smtp_password"], "")
            self.assertEqual(saved["google_books_api_key"], "")
            self.assertEqual(saved["opds_password"], "")
            self.assertTrue(any("legacy" in line.lower() for line in cm.output))
            self.assertEqual(
                set(cfg.get_last_plaintext_secret_fields()),
                {"smtp_password", "google_books_api_key", "opds_password"},
            )


    def test_comicvine_and_metron_secrets_secure_storage_roundtrip(self):
        import core.config as cfg

        with tempfile.TemporaryDirectory() as td:
            sp = os.path.join(td, "settings.json")
            st = get_default_app_settings()
            st["comicvine_api_key"] = "cv-secret-key-42"
            st["metron_username"] = "comic_reader"
            st["metron_password"] = "metron-secret-pw-99"

            vault = {}

            def _fake_save(account, secret):
                vault[account] = secret
                return True

            def _fake_load(account):
                return vault.get(account, "")

            with patch.object(cfg, "_save_secret_secure", side_effect=_fake_save):
                save_app_settings(sp, st)

            with open(sp, encoding="utf-8") as fh:
                raw_text = fh.read()
                saved = json.loads(raw_text)
            self.assertEqual(saved["comicvine_api_key"], "")
            self.assertEqual(saved["metron_password"], "")
            self.assertEqual(saved["metron_username"], "comic_reader")
            self.assertNotIn("cv-secret-key-42", raw_text)
            self.assertNotIn("metron-secret-pw-99", raw_text)
            self.assertEqual(vault[cfg.KEYRING_COMICVINE_ACCOUNT], "cv-secret-key-42")
            self.assertEqual(vault[cfg.KEYRING_METRON_ACCOUNT], "metron-secret-pw-99")

            loaded = get_default_app_settings()
            with (
                patch.object(cfg, "_save_secret_secure", side_effect=_fake_save),
                patch.object(cfg, "_load_secret_secure", side_effect=_fake_load),
            ):
                load_app_settings(sp, loaded)

            self.assertEqual(loaded["comicvine_api_key"], "cv-secret-key-42")
            self.assertEqual(loaded["metron_username"], "comic_reader")
            self.assertEqual(loaded["metron_password"], "metron-secret-pw-99")

    def test_locale_aware_default_metadata_providers_on_fresh_install_and_preservation(self):
        from core.metadata_lookup import (
            DEFAULT_ENABLED_PROVIDERS,
            DEFAULT_ENABLED_PROVIDERS_EN,
            get_default_enabled_providers,
        )

        self.assertEqual(get_default_enabled_providers("en"), DEFAULT_ENABLED_PROVIDERS_EN)
        self.assertEqual(get_default_enabled_providers("en"), ("openlibrary",))
        self.assertEqual(get_default_enabled_providers("ru"), DEFAULT_ENABLED_PROVIDERS)
        self.assertEqual(get_default_enabled_providers("ru"), ("fantlab", "litres", "openlibrary"))

        with tempfile.TemporaryDirectory() as td:
            # 1. Fresh EN install -> openlibrary only
            sp_en = os.path.join(td, "fresh_en.json")
            st_en = get_default_app_settings()
            with (
                patch("core.config.LOCALE.detect_system_language", return_value="en"),
                patch("core.config._save_secret_secure", return_value=True),
            ):
                load_app_settings(sp_en, st_en)
            self.assertEqual(st_en["language"], "en")
            self.assertEqual(st_en["metadata_providers"], ["openlibrary"])

            # 2. Fresh RU install -> fantlab, litres, openlibrary
            sp_ru = os.path.join(td, "fresh_ru.json")
            st_ru = get_default_app_settings()
            with (
                patch("core.config.LOCALE.detect_system_language", return_value="ru"),
                patch("core.config._save_secret_secure", return_value=True),
            ):
                load_app_settings(sp_ru, st_ru)
            self.assertEqual(st_ru["language"], "ru")
            self.assertEqual(st_ru["metadata_providers"], ["fantlab", "litres", "openlibrary"])

            # 3. Existing settings.json with custom metadata_providers is never overwritten
            sp_existing = os.path.join(td, "existing_en.json")
            with open(sp_existing, "w", encoding="utf-8") as fh:
                json.dump({"language": "en", "metadata_providers": ["fantlab", "openlibrary"]}, fh)
            st_existing = get_default_app_settings()
            with (
                patch("core.config._load_secret_secure", return_value=""),
                patch("core.config._save_secret_secure", return_value=True),
            ):
                load_app_settings(sp_existing, st_existing)
            self.assertEqual(st_existing["metadata_providers"], ["fantlab", "openlibrary"])

    def test_clipper_token_secure_storage_and_defaults(self):
        import core.config as cfg

        defaults = get_default_app_settings()
        self.assertEqual(defaults["clipper_enabled"], "false")
        self.assertEqual(defaults["clipper_token"], "")
        self.assertEqual(defaults["clipper_default_action"], "library_and_queue")
        self.assertEqual(defaults["clipper_include_images"], "true")
        self.assertEqual(defaults["clipper_allow_lan"], "false")
        self.assertIn(cfg.KEYRING_CLIPPER_TOKEN_ACCOUNT, cfg.ALL_STATIC_KEYRING_ACCOUNTS)

        with tempfile.TemporaryDirectory() as td:
            sp = os.path.join(td, "settings.json")
            st = get_default_app_settings()
            st["clipper_enabled"] = "true"
            st["clipper_token"] = "clipper-secret-tok-777"

            vault = {}

            def _fake_save(account, secret):
                vault[account] = secret
                return True

            def _fake_load(account):
                return vault.get(account, "")

            with patch.object(cfg, "_save_secret_secure", side_effect=_fake_save):
                save_app_settings(sp, st)

            with open(sp, encoding="utf-8") as fh:
                raw_text = fh.read()
                saved = json.loads(raw_text)
            self.assertEqual(saved["clipper_token"], "")
            self.assertEqual(saved["clipper_enabled"], "true")
            self.assertNotIn("clipper-secret-tok-777", raw_text)
            self.assertEqual(vault[cfg.KEYRING_CLIPPER_TOKEN_ACCOUNT], "clipper-secret-tok-777")

            loaded = get_default_app_settings()
            with (
                patch.object(cfg, "_save_secret_secure", side_effect=_fake_save),
                patch.object(cfg, "_load_secret_secure", side_effect=_fake_load),
            ):
                load_app_settings(sp, loaded)
            self.assertEqual(loaded["clipper_token"], "clipper-secret-tok-777")

            # Повреждённый бэкап маскирует clipper_token
            broken_sp = os.path.join(td, "broken.json")
            with open(broken_sp, "w", encoding="utf-8") as fh:
                fh.write('{"clipper_token": "leak-me-not", broken')
            bak = cfg._backup_corrupt_settings_file(broken_sp)
            with open(bak, encoding="utf-8") as fh:
                bak_text = fh.read()
            self.assertNotIn("leak-me-not", bak_text)
            self.assertIn("[REDACTED]", bak_text)

    def test_single_entry_keychain_vault_consolidates_and_avoids_redundant_writes(self):
        from unittest.mock import MagicMock

        import core.config as cfg

        store: dict[tuple[str, str], str] = {}
        get_calls: list[tuple[str, str]] = []
        set_calls: list[tuple[str, str]] = []
        del_calls: list[tuple[str, str]] = []

        def fake_get(service, account):
            get_calls.append((service, account))
            return store.get((service, account))

        def fake_set(service, account, secret):
            set_calls.append((service, account))
            store[(service, account)] = secret

        def fake_del(service, account):
            del_calls.append((service, account))
            store.pop((service, account), None)

        fake_kr = MagicMock()
        fake_kr.get_password.side_effect = fake_get
        fake_kr.set_password.side_effect = fake_set
        fake_kr.delete_password.side_effect = fake_del

        cfg._reset_secret_vault_cache()
        with patch.object(cfg, "HAS_KEYRING", True), patch.object(cfg, "keyring", fake_kr):
            self.assertTrue(cfg._save_secret_secure(cfg.KEYRING_SMTP_ACCOUNT, "smtp-pw"))
            self.assertTrue(cfg._save_secret_secure(cfg.KEYRING_AI_LLM_ACCOUNT, "sk-llm-123"))
            self.assertTrue(cfg._save_secret_secure("onlinelib_litres_session", "litres-tok"))

            # Все 3 секрета лежат в одной-единственной записи versto_secrets_vault
            self.assertEqual(list(store.keys()), [(cfg.KEYRING_SERVICE, cfg.KEYRING_VAULT_ACCOUNT)])
            vault_data = json.loads(store[(cfg.KEYRING_SERVICE, cfg.KEYRING_VAULT_ACCOUNT)])
            self.assertEqual(
                vault_data,
                {
                    cfg.KEYRING_SMTP_ACCOUNT: "smtp-pw",
                    cfg.KEYRING_AI_LLM_ACCOUNT: "sk-llm-123",
                    "onlinelib_litres_session": "litres-tok",
                },
            )

            # Перезапуск приложения (сброс кэша): чтение всех 3 секретов делает ровно 1 чтение из Keychain
            cfg._reset_secret_vault_cache()
            get_calls.clear()
            self.assertEqual(cfg._load_secret_secure(cfg.KEYRING_SMTP_ACCOUNT), "smtp-pw")
            self.assertEqual(cfg._load_secret_secure(cfg.KEYRING_AI_LLM_ACCOUNT), "sk-llm-123")
            self.assertEqual(cfg._load_secret_secure("onlinelib_litres_session"), "litres-tok")
            self.assertEqual(get_calls, [(cfg.KEYRING_SERVICE, cfg.KEYRING_VAULT_ACCOUNT)])

            # Повторное save_app_settings без изменения секретов не делает ни одной записи в Keychain
            with tempfile.TemporaryDirectory() as td:
                sp = os.path.join(td, "settings.json")
                st = get_default_app_settings()
                st["smtp_password"] = "smtp-pw"
                st["ai_llm_api_key"] = "sk-llm-123"
                set_calls.clear()
                del_calls.clear()
                self.assertTrue(save_app_settings(sp, st))
                self.assertEqual(set_calls, [])
                self.assertEqual(del_calls, [])

    def test_single_entry_keychain_vault_migrates_legacy_individual_entries(self):
        from unittest.mock import MagicMock

        import core.config as cfg

        store: dict[tuple[str, str], str] = {
            (cfg.KEYRING_SERVICE, cfg.KEYRING_SMTP_ACCOUNT): "old-smtp",
            (cfg.KEYRING_SERVICE, "onlinelib_litres_password"): "old-litres",
        }

        def fake_get(service, account):
            return store.get((service, account))

        def fake_set(service, account, secret):
            store[(service, account)] = secret

        def fake_del(service, account):
            store.pop((service, account), None)

        fake_kr = MagicMock()
        fake_kr.get_password.side_effect = fake_get
        fake_kr.set_password.side_effect = fake_set
        fake_kr.delete_password.side_effect = fake_del

        cfg._reset_secret_vault_cache()
        with patch.object(cfg, "HAS_KEYRING", True), patch.object(cfg, "keyring", fake_kr):
            self.assertEqual(cfg._load_secret_secure(cfg.KEYRING_SMTP_ACCOUNT), "old-smtp")
            self.assertEqual(cfg._load_secret_secure("onlinelib_litres_password"), "old-litres")

            # Индивидуальные записи перенесены в единый контейнер и удалены
            self.assertNotIn((cfg.KEYRING_SERVICE, cfg.KEYRING_SMTP_ACCOUNT), store)
            self.assertNotIn((cfg.KEYRING_SERVICE, "onlinelib_litres_password"), store)
            self.assertIn((cfg.KEYRING_SERVICE, cfg.KEYRING_VAULT_ACCOUNT), store)
            vault_data = json.loads(store[(cfg.KEYRING_SERVICE, cfg.KEYRING_VAULT_ACCOUNT)])
            self.assertEqual(
                vault_data,
                {
                    cfg.KEYRING_SMTP_ACCOUNT: "old-smtp",
                    "onlinelib_litres_password": "old-litres",
                },
            )


    def test_keyring_miss_on_macos_does_not_fallback_to_security_cli(self):
        from unittest.mock import MagicMock

        import core.config as cfg

        fake_kr = MagicMock()
        fake_kr.get_password.return_value = None

        cfg._reset_secret_vault_cache()
        with (
            patch.object(cfg, "HAS_KEYRING", True),
            patch.object(cfg, "keyring", fake_kr),
            patch.object(cfg.sys, "platform", "darwin"),
            patch.object(cfg.subprocess, "run", side_effect=AssertionError("security CLI must not be called")) as mock_run,
        ):
            self.assertEqual(cfg._load_secret_secure(cfg.KEYRING_SMTP_ACCOUNT), "")
            mock_run.assert_not_called()

        # При исключении бэкенда keyring фолбэк на security CLI на macOS сохраняется
        fake_kr_err = MagicMock()
        fake_kr_err.get_password.side_effect = RuntimeError("backend failed")
        fake_res = subprocess.CompletedProcess(["security"], 0, stdout="from-cli\n", stderr="")
        with (
            patch.object(cfg, "HAS_KEYRING", True),
            patch.object(cfg, "keyring", fake_kr_err),
            patch.object(cfg.sys, "platform", "darwin"),
            patch.object(cfg.subprocess, "run", return_value=fake_res) as mock_run_err,
        ):
            self.assertEqual(cfg._raw_load_secret_from_service(cfg.KEYRING_SMTP_ACCOUNT, cfg.KEYRING_SERVICE), "from-cli")
            mock_run_err.assert_called_once()
            self.assertEqual(mock_run_err.call_args.kwargs.get("encoding"), "utf-8")
            self.assertEqual(mock_run_err.call_args.kwargs.get("errors"), "replace")

    def test_raw_keychain_rejects_injection_chars_and_passes_utf8_encoding(self):
        import core.config as cfg

        with (
            patch.object(cfg, "HAS_KEYRING", False),
            patch.object(cfg.sys, "platform", "darwin"),
            patch.object(cfg.subprocess, "run") as mock_run,
        ):
            for bad_acc, bad_srv in (
                ('acc"inject', "Versto"),
                ("acc\ninject", "Versto"),
                ("acc\x00inject", "Versto"),
                ("acc\\inject", "Versto"),
                ("smtp_password", 'Versto" -X 00\n'),
                ("smtp_password", "Versto\nadd-generic-password"),
            ):
                self.assertFalse(cfg._raw_save_secret_to_service(bad_acc, "sec", bad_srv))
                self.assertIsNone(cfg._raw_load_secret_from_service(bad_acc, bad_srv))
            mock_run.assert_not_called()

            mock_run.return_value = subprocess.CompletedProcess(["security", "-i"], 0, stdout="", stderr="")
            self.assertTrue(cfg._raw_save_secret_to_service("smtp_password", "секрет", "Versto"))
            mock_run.assert_called_once()
            self.assertEqual(mock_run.call_args.kwargs.get("encoding"), "utf-8")
            self.assertEqual(mock_run.call_args.kwargs.get("errors"), "replace")

    def test_macos_in_place_secitem_update_preserves_acl_and_falls_back_on_not_found(self):
        import sys as _sys
        import types as _types
        from unittest.mock import MagicMock

        import core.config as cfg

        # 1. Когда SecItemUpdate обновляет существующую запись на месте, keyring.set_password не вызывается
        fake_kr = MagicMock()
        with (
            patch.object(cfg, "HAS_KEYRING", True),
            patch.object(cfg, "keyring", fake_kr),
            patch.object(cfg, "_macos_update_generic_password_in_place", return_value=True) as mock_upd,
        ):
            self.assertTrue(cfg._raw_save_secret_to_service(cfg.KEYRING_VAULT_ACCOUNT, '{"k":"v"}', cfg.KEYRING_SERVICE))
            mock_upd.assert_called_once_with(cfg.KEYRING_SERVICE, cfg.KEYRING_VAULT_ACCOUNT, '{"k":"v"}')
            fake_kr.set_password.assert_not_called()

        # 2. Когда записи ещё нет (errSecItemNotFound -> False), вызывается keyring.set_password для первичного создания
        fake_kr_create = MagicMock()
        with (
            patch.object(cfg, "HAS_KEYRING", True),
            patch.object(cfg, "keyring", fake_kr_create),
            patch.object(cfg, "_macos_update_generic_password_in_place", return_value=False) as mock_upd2,
        ):
            self.assertTrue(cfg._raw_save_secret_to_service(cfg.KEYRING_VAULT_ACCOUNT, '{"k":"v2"}', cfg.KEYRING_SERVICE))
            mock_upd2.assert_called_once_with(cfg.KEYRING_SERVICE, cfg.KEYRING_VAULT_ACCOUNT, '{"k":"v2"}')
            fake_kr_create.set_password.assert_called_once_with(
                cfg.KEYRING_SERVICE, cfg.KEYRING_VAULT_ACCOUNT, '{"k":"v2"}'
            )

        # 3. На не-macOS платформе или при ненативном бэкенде SecItemUpdate не активируется
        with patch.object(cfg.sys, "platform", "linux"):
            self.assertFalse(cfg._is_macos_native_keyring_active())
            self.assertIsNone(cfg._macos_update_generic_password_in_place("Versto", "versto_secrets_vault", "sec"))

        # 4. Проверка самого вызова SecItemUpdate через мокированный Security API (0 -> True, -25300 -> False, -128 -> None)
        class _FakeFn:
            def __init__(self, impl):
                self._impl = impl

            def __call__(self, *args):
                return self._impl(*args)

        class _FakeSec:
            def __init__(self, rc: int):
                self.rc = rc
                self.calls = []
                self.SecItemUpdate = _FakeFn(self._update)

            def _update(self, q, attrs):
                self.calls.append((q, attrs))
                return self.rc

        class _FakeFound:
            def __init__(self):
                self.released = []
                self.last_bytes = None
                self.CFDataCreate = _FakeFn(self._create_data)
                self.CFRelease = _FakeFn(self._release)

            def _create_data(self, alloc, data_bytes, length):
                self.last_bytes = (data_bytes, length)
                return 0x1001

            def _release(self, ref):
                self.released.append(ref)

        for status_code, expected in ((0, True), (-25300, False), (-128, None)):
            fake_sec = _FakeSec(status_code)
            fake_found = _FakeFound()
            fake_api = _types.SimpleNamespace(
                _sec=fake_sec,
                _found=fake_found,
                k_=lambda name: name,
                create_query=lambda **kw: 0x2000 + len(kw),
                error=_types.SimpleNamespace(item_not_found=-25300),
            )
            fake_pkg = _types.ModuleType("keyring.backends.macOS")
            fake_pkg.api = fake_api
            with (
                patch.object(cfg, "_is_macos_native_keyring_active", return_value=True),
                patch.dict(
                    _sys.modules,
                    {
                        "keyring.backends.macOS": fake_pkg,
                        "keyring.backends.macOS.api": fake_api,
                    },
                ),
            ):
                res = cfg._macos_update_generic_password_in_place("Versto", "versto_secrets_vault", "секрет")
                self.assertEqual(res, expected)
                self.assertEqual(len(fake_sec.calls), 1)
                expected_bytes = "секрет".encode()
                self.assertEqual(fake_found.last_bytes, (expected_bytes, len(expected_bytes)))
                self.assertEqual(len(fake_found.released), 3)


if __name__ == "__main__":
    unittest.main()
