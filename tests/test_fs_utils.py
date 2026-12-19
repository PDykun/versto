"""Тесты core/fs_utils.py, core/config.py и core/migrations.py (Wave 2: F-26, F-28)."""

import errno
import glob
import os
import stat
import tempfile
import unittest
from unittest.mock import patch

from core.config import get_default_app_settings, load_app_settings, save_app_settings
from core.fb2cng_yaml_config import migrate_fbc_config_211, update_fbc_config_file
from core.fs_utils import _strip_win_extended_prefix, atomic_replace, ensure_within_dir, to_win_extended_path
from core.migrations import (
    _MIGRATION_REGISTRY,
    load_migration_state,
    run_startup_migrations,
    save_migration_state,
)


class TestWinExtendedPathNormalization(unittest.TestCase):
    def test_normalizes_dotdot_and_repeated_slashes_drive_path(self):
        out = to_win_extended_path(r"C:\Books\..\Library///Author\.\book.epub", platform_name="win32")
        self.assertEqual(out, r"\\?\C:\Library\Author\book.epub")

    def test_normalizes_dotdot_and_repeated_slashes_unc_path(self):
        out = to_win_extended_path(r"\\server\share\dir\..\sub///book.epub", platform_name="win32")
        self.assertEqual(out, r"\\?\UNC\server\share\sub\book.epub")

    def test_non_windows_unchanged(self):
        p = "/tmp/a/../b///c.epub"
        self.assertEqual(to_win_extended_path(p, platform_name="darwin"), p)

    def test_already_extended_unchanged(self):
        p = r"\\?\C:\Books\book.epub"
        self.assertEqual(to_win_extended_path(p, platform_name="win32"), p)

    def test_ensure_within_dir_normalizes_win_extended_prefix(self):
        from pathlib import Path, PureWindowsPath

        self.assertEqual(str(_strip_win_extended_prefix(Path(r"\\?\C:\Books\a.fb2"))), r"C:\Books\a.fb2")
        self.assertEqual(str(_strip_win_extended_prefix(Path(r"\\?\UNC\srv\share\a.fb2"))), r"\\srv\share\a.fb2")

        class _FakeWinPath(PureWindowsPath):
            def resolve(self):
                return self

        with patch("core.fs_utils.Path", _FakeWinPath):
            resolved = ensure_within_dir(
                r"C:\Temp\lib_files",
                r"\\?\C:\Temp\lib_files\Author\book.fb2",
            )
            self.assertEqual(str(resolved), r"C:\Temp\lib_files\Author\book.fb2")
            with self.assertRaises(ValueError):
                ensure_within_dir(
                    r"C:\Temp\lib_files",
                    r"\\?\C:\Other\book.fb2",
                )

        with tempfile.TemporaryDirectory() as tmp:
            inner = os.path.join(tmp, "sub", "book.fb2")
            res = ensure_within_dir(tmp, inner)
            self.assertEqual(res, Path(inner).resolve())
            with self.assertRaises(ValueError):
                ensure_within_dir(tmp, os.path.join(tmp, "..", "escape.fb2"))

    def test_cross_device_atomic_replace_on_exdev(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "src.bin")
            dst = os.path.join(tmp, "dst.bin")
            with open(src, "wb") as fh:
                fh.write(b"payload-123")
            real_replace = os.replace
            calls = {"n": 0}

            def _flaky_replace(s, d):
                calls["n"] += 1
                if calls["n"] == 1:
                    raise OSError(errno.EXDEV, "Invalid cross-device link")
                return real_replace(s, d)

            with patch("core.fs_utils.os.replace", side_effect=_flaky_replace):
                atomic_replace(src, dst, allow_cross_device=True)

            self.assertTrue(os.path.isfile(dst))
            with open(dst, "rb") as fh:
                self.assertEqual(fh.read(), b"payload-123")


class TestConfigAndMigrationResilience(unittest.TestCase):
    def test_save_functions_return_bool(self):
        with tempfile.TemporaryDirectory() as tmp:
            st_path = os.path.join(tmp, "settings.json")
            self.assertTrue(save_app_settings(st_path, get_default_app_settings()))
            with patch("core.config.atomic_write_text", side_effect=OSError("disk full")):
                self.assertFalse(save_app_settings(st_path, get_default_app_settings()))

            self.assertFalse(update_fbc_config_file(os.path.join(tmp, "missing.yaml"), "", {}))
            self.assertFalse(migrate_fbc_config_211(os.path.join(tmp, "missing.yaml"), ""))

            self.assertTrue(save_migration_state(tmp, {"schema_version": 1, "last_migrated_build": 100}))
            self.assertFalse(save_migration_state("", {"schema_version": 1}))

    def test_corrupt_settings_backup_is_timestamped_0600_and_redacted(self):
        with tempfile.TemporaryDirectory() as tmp:
            st_path = os.path.join(tmp, "settings.json")
            with open(st_path, "w", encoding="utf-8") as fh:
                fh.write('{"smtp_password": "super-secret-value", "ai_llm_api_key": "sk-12345", BROKEN')

            app_settings = get_default_app_settings()
            load_app_settings(st_path, app_settings)

            backups = glob.glob(os.path.join(tmp, "settings.json.corrupt.*.bak"))
            self.assertEqual(len(backups), 1)
            bak = backups[0]
            with open(bak, encoding="utf-8") as fh:
                content = fh.read()
            self.assertNotIn("super-secret-value", content)
            self.assertNotIn("sk-12345", content)
            self.assertIn("[REDACTED]", content)
            if os.name != "nt":
                mode = stat.S_IMODE(os.stat(bak).st_mode)
                self.assertEqual(mode, 0o600)

    def test_failed_migration_does_not_bump_last_migrated_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            presets_dir = os.path.join(tmp, "presets")
            bundled_dir = os.path.join(tmp, "bundled")
            os.makedirs(presets_dir, exist_ok=True)
            os.makedirs(bundled_dir, exist_ok=True)
            save_migration_state(
                tmp,
                {
                    "schema_version": 1,
                    "last_migrated_build": 390,
                    "applied_migrations": [],
                    "builtin_preset_baselines": {},
                },
            )

            def _boom(_ctx):
                raise RuntimeError("simulated migration failure")

            with patch.object(
                __import__("core.migrations", fromlist=["_MIGRATION_REGISTRY"]),
                "_MIGRATION_REGISTRY",
                [("999_failing_test_mig", _boom)],
            ):
                report = run_startup_migrations(
                    tmp,
                    bundled_dir,
                    presets_dir,
                    current_build=398,
                )

            self.assertEqual(report.failed_migrations, ["999_failing_test_mig"])
            state = load_migration_state(tmp)
            self.assertEqual(state["last_migrated_build"], 390)
            self.assertNotIn("999_failing_test_mig", state["applied_migrations"])
            self.assertTrue(len(_MIGRATION_REGISTRY) >= 1)


class TestSafeWhichCwdHijacking(unittest.TestCase):
    def test_safe_which_ignores_cwd_binary_on_windows(self):
        from core.fs_utils import safe_which

        with tempfile.TemporaryDirectory() as cwd_tmp, tempfile.TemporaryDirectory() as bin_tmp:
            fake_cwd_7z = os.path.join(cwd_tmp, "7z.exe")
            with open(fake_cwd_7z, "wb") as fh:
                fh.write(b"fake")
            os.chmod(fake_cwd_7z, 0o755)

            real_7z = os.path.join(bin_tmp, "7z.exe")
            with open(real_7z, "wb") as fh:
                fh.write(b"real")
            os.chmod(real_7z, 0o755)

            with (
                patch("core.fs_utils.os.name", "nt"),
                patch("core.fs_utils.os.getcwd", return_value=cwd_tmp),
                patch.dict(os.environ, {"PATH": f".{os.pathsep}{cwd_tmp}"}, clear=False),
                patch("core.fs_utils.shutil.which", side_effect=lambda n, path="": fake_cwd_7z if cwd_tmp in path else None),
            ):
                self.assertIsNone(safe_which("7z"))

            with (
                patch("core.fs_utils.os.name", "nt"),
                patch("core.fs_utils.os.getcwd", return_value=cwd_tmp),
                patch.dict(os.environ, {"PATH": bin_tmp}, clear=False),
                patch("core.fs_utils.shutil.which", return_value=fake_cwd_7z),
            ):
                self.assertIsNone(safe_which("7z"))

            with (
                patch("core.fs_utils.os.name", "nt"),
                patch("core.fs_utils.os.getcwd", return_value=cwd_tmp),
                patch.dict(os.environ, {"PATH": f".{os.pathsep}{cwd_tmp}{os.pathsep}{bin_tmp}"}, clear=False),
                patch("core.fs_utils.shutil.which", side_effect=lambda n, path="": real_7z if bin_tmp in path else None),
            ):
                self.assertEqual(safe_which("7z"), real_7z)


class TestWindowsLongPathFb2Io(unittest.TestCase):
    def test_strip_windows_extended_prefix_drive_and_unc(self):
        from core.fs_utils import strip_windows_extended_prefix

        self.assertEqual(strip_windows_extended_prefix(r"\\?\C:\Books\a.fb2"), r"C:\Books\a.fb2")
        self.assertEqual(strip_windows_extended_prefix(r"\\?\UNC\srv\share\a.fb2"), r"\\srv\share\a.fb2")
        self.assertEqual(strip_windows_extended_prefix(r"\\?\unc\srv\share\a.fb2"), r"\\srv\share\a.fb2")
        self.assertEqual(strip_windows_extended_prefix("/Users/demo/a.fb2"), "/Users/demo/a.fb2")

    def test_xml_io_and_collect_book_paths_use_prepare_windows_io_path(self):
        import io as _io

        from core.fb2.xml_io import _read_plain_file_limited, collect_book_paths, fit_image_to_cover_size

        long_dir = "C:\\" + ("very_long_folder_segment\\" * 11) + "books"
        long_file = long_dir + "\\novel.fb2"
        extended_dir = "\\\\?\\" + long_dir.rstrip("\\")
        extended_file = "\\\\?\\" + long_file

        seen_getsize: list[str] = []
        seen_open: list[str] = []

        def _fake_getsize(p):
            seen_getsize.append(p)
            return 16

        def _fake_open(p, mode="r", *args, **kwargs):
            seen_open.append(p)
            return _io.BytesIO(b"<FictionBook/>")

        with (
            patch("core.fb2.xml_io.os.name", "nt"),
            patch("core.fb2.xml_io.os.path.getsize", side_effect=_fake_getsize),
            patch("builtins.open", side_effect=_fake_open),
        ):
            data = _read_plain_file_limited(long_file)
            self.assertEqual(data, b"<FictionBook/>")
            self.assertEqual(seen_getsize[-1], extended_file)
            self.assertEqual(seen_open[-1], extended_file)

            with patch("core.fb2.xml_io.get_facade_attr", return_value=False):
                raw_cov, mime = fit_image_to_cover_size(long_dir + "\\cover.jpg")
            self.assertEqual(raw_cov, b"<FictionBook/>")
            self.assertEqual(mime, "image/jpeg")
            self.assertTrue(seen_getsize[-1].startswith("\\\\?\\C:\\"))

        walk_inputs: list[str] = []

        def _fake_walk(p):
            walk_inputs.append(p)
            yield (extended_dir, [], ["novel.fb2"])

        with (
            patch("core.fb2.xml_io.os.name", "nt"),
            patch("core.fb2.xml_io.os.path.isdir", side_effect=lambda p: p == extended_dir),
            patch("core.fb2.xml_io.os.walk", side_effect=_fake_walk),
        ):
            collected = collect_book_paths([long_dir])

        self.assertEqual(walk_inputs, [extended_dir])
        self.assertEqual(len(collected), 1)
        self.assertFalse(collected[0].startswith("\\\\?\\"))
        self.assertTrue(collected[0].endswith("novel.fb2"))

    def test_convert_book_file_disables_direct_source_for_long_windows_path(self):
        from core.fb2.converter import convert_book_file

        long_src = "C:\\" + ("very_long_folder_segment\\" * 11) + "novel.fb2"
        captured_cmds: list[list[str]] = []

        def _fake_run(cmd, cwd, cancel_event=None, timeout_sec=None):
            captured_cmds.append(list(cmd))
            out_dir = cmd[-1]
            with open(os.path.join(out_dir, "novel.epub"), "wb") as fh:
                fh.write(b"EPUB")
            return "", ""

        with tempfile.TemporaryDirectory() as tmp:
            cfg = os.path.join(tmp, "config.yaml")
            with open(cfg, "w", encoding="utf-8") as fh:
                fh.write("version: 1\n")
            dest = os.path.join(tmp, "out")
            os.makedirs(dest, exist_ok=True)
            data = {
                "path": long_src,
                "display_name": "novel.fb2",
                "meta": {"title": "Novel"},
                "orig_meta": {"title": "Novel"},
                "cover_modified": False,
                "archive_entry": None,
            }

            with (
                patch("core.fb2.converter.os.name", "nt"),
                patch("core.fb2.converter.os.path.abspath", side_effect=lambda p: p if str(p).startswith("C:\\") else os.path.normpath(p)),
                patch("core.fb2.converter.os.path.isfile", side_effect=lambda p: str(p).startswith("\\\\?\\C:\\") or os.path.exists(p)),
                patch("core.fb2.converter.get_book_xml", return_value=b"<FictionBook/>"),
                patch("core.fb2.converter.get_facade_attr", return_value=_fake_run),
                patch("core.fb2.converter.prepare_windows_io_path", side_effect=lambda p, **_kw: p),
                patch("core.fb2.converter.fit_windows_path", side_effect=lambda root, parts, stem, ext, **_kw: (list(parts), stem, False)),
            ):
                created = convert_book_file(
                    "fbc",
                    cfg,
                    tmp,
                    data,
                    dest,
                    "epub3",
                    {},
                )

        self.assertEqual(len(created), 1)
        self.assertEqual(len(captured_cmds), 1)
        passed_src = captured_cmds[0][-2]
        self.assertNotEqual(passed_src, long_src)
        self.assertIn("fbc_src_", passed_src)


class TestFbcConfigCorruptRecovery(unittest.TestCase):
    def test_migrate_and_update_recover_corrupt_and_empty_config_yaml(self):
        from core.fb2cng_yaml_config import _create_yaml

        with tempfile.TemporaryDirectory() as tmp:
            cfg = os.path.join(tmp, "config.yaml")
            css = os.path.join(tmp, "ebook_styles.css")

            # 1. Битый YAML -> migrate_fbc_config_211 восстанавливает, создаёт .bak и возвращает True
            with open(cfg, "w", encoding="utf-8") as fh:
                fh.write("document: [broken")
            self.assertTrue(migrate_fbc_config_211(cfg, css))
            baks = glob.glob(os.path.join(tmp, "config.yaml.corrupt.*.bak"))
            self.assertEqual(len(baks), 1)
            with open(cfg, encoding="utf-8") as fh:
                parsed = _create_yaml().load(fh)
            self.assertIsInstance(parsed, dict)
            self.assertIn("document", parsed)

            # 2. Пустой файл -> update_fbc_config_file восстанавливает и применяет app_settings
            with open(cfg, "w", encoding="utf-8") as fh:
                fh.write("")
            settings = get_default_app_settings()
            settings["kfx_compression"] = "fast"
            settings["jpeg_quality_level"] = "88"
            self.assertTrue(update_fbc_config_file(cfg, css, settings))
            baks = glob.glob(os.path.join(tmp, "config.yaml.corrupt.*.bak"))
            self.assertEqual(len(baks), 2)
            with open(cfg, encoding="utf-8") as fh:
                parsed2 = _create_yaml().load(fh)
            self.assertEqual(parsed2["document"]["kfx"]["compression"], "fast")
            self.assertEqual(parsed2["document"]["images"]["jpeg_quality_level"], 88)

            # 3. Восстановление из bundle_dir/config.yaml и ротация до 5 бэкапов
            bundle = os.path.join(tmp, "bundle")
            os.makedirs(bundle, exist_ok=True)
            with open(os.path.join(bundle, "config.yaml"), "w", encoding="utf-8") as fh:
                fh.write("version: 2\ndocument:\n  custom_marker: bundled_ok\n")
            for _ in range(6):
                with open(cfg, "w", encoding="utf-8") as fh:
                    fh.write("document: [broken")
                self.assertTrue(migrate_fbc_config_211(cfg, css, bundle_dir=bundle))
            baks = glob.glob(os.path.join(tmp, "config.yaml.corrupt.*.bak"))
            self.assertLessEqual(len(baks), 5)
            with open(cfg, encoding="utf-8") as fh:
                parsed3 = _create_yaml().load(fh)
            self.assertEqual(parsed3["document"].get("custom_marker"), "bundled_ok")


if __name__ == "__main__":
    unittest.main()
