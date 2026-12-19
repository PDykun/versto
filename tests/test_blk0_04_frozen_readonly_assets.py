"""Регрессионные тесты BLK0-04 (XPLAT-001): перезапись read-only ассетов при повторном запуске frozen-приложения."""

from __future__ import annotations

import os
import stat
import sys
import tempfile
import unittest
from unittest import mock

from ui.app_runtime import _copy_bundle_asset_writable, setup_app_environment


class TestBlk004FrozenReadonlyAssets(unittest.TestCase):
    def test_setup_app_environment_succeeds_twice_with_readonly_bundle_files(self):
        with tempfile.TemporaryDirectory() as root:
            bundle_dir = os.path.join(root, "bundle")
            user_home = os.path.join(root, "home")
            os.makedirs(user_home, exist_ok=True)
            for rel, content in (
                ("config.yaml", "version: 1\n"),
                ("ebook_styles.css", "body { color: black; }\n"),
                (os.path.join("themes", "base.qss"), "QWidget { color: #111; }\n"),
                (os.path.join("locales", "ru.json"), '{"common": {"ok": "OK"}}\n'),
                (os.path.join("icons", "app.svg"), "<svg/>\n"),
            ):
                fp = os.path.join(bundle_dir, rel)
                os.makedirs(os.path.dirname(fp), exist_ok=True)
                with open(fp, "w", encoding="utf-8") as fh:
                    fh.write(content)
                os.chmod(fp, 0o444)

            def _fake_expanduser(p: str) -> str:
                if p.startswith("~/"):
                    return os.path.join(user_home, p[2:])
                return user_home if p == "~" else p

            env_patch = {"APPDATA": user_home}
            try:
                with (
                    mock.patch.object(sys, "frozen", True, create=True),
                    mock.patch.object(sys, "_MEIPASS", bundle_dir, create=True),
                    mock.patch("ui.app_runtime.os.path.expanduser", side_effect=_fake_expanduser),
                    mock.patch.dict(os.environ, env_patch),
                    mock.patch("ui.app_runtime.migrate_from_legacy_fbc_gui"),
                    mock.patch("ui.app_runtime.resolve_local_fbc", return_value=None),
                    mock.patch("ui.app_runtime.migrate_fbc_config_211"),
                    mock.patch("ui.app_runtime.run_startup_migrations", return_value=None),
                ):
                    env1, _ = setup_app_environment()
                    env2, _ = setup_app_environment()

                user_data_dir = env1[0]
                self.assertEqual(env1[0], env2[0])
                for rel in (
                    "config.yaml",
                    "ebook_styles.css",
                    os.path.join("themes", "base.qss"),
                    os.path.join("locales", "ru.json"),
                    os.path.join("icons", "app.svg"),
                ):
                    dst = os.path.join(user_data_dir, rel)
                    self.assertTrue(os.path.isfile(dst), f"Отсутствует скопированный файл: {dst}")
                    self.assertTrue(os.access(dst, os.W_OK), f"Файл должен быть доступен для записи: {dst}")
                    if os.name != "nt":
                        self.assertEqual(stat.S_IMODE(os.stat(dst).st_mode), 0o644)
            finally:
                # Возвращаем права записи на bundle_dir, чтобы TemporaryDirectory мог чисто удалиться на Windows
                for dirpath, _, filenames in os.walk(bundle_dir):
                    for fn in filenames:
                        try:
                            os.chmod(os.path.join(dirpath, fn), 0o644)
                        except OSError:
                            pass

    def test_copy_bundle_asset_writable_overwrites_existing_readonly_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "src.txt")
            dst = os.path.join(tmp, "dst.txt")
            with open(src, "w", encoding="utf-8") as fh:
                fh.write("new-content")
            with open(dst, "w", encoding="utf-8") as fh:
                fh.write("old-content")
            os.chmod(src, 0o444)
            os.chmod(dst, 0o444)
            try:
                _copy_bundle_asset_writable(src, dst)
                with open(dst, encoding="utf-8") as fh:
                    self.assertEqual(fh.read(), "new-content")
                self.assertTrue(os.access(dst, os.W_OK))
            finally:
                for p in (src, dst):
                    try:
                        os.chmod(p, 0o644)
                    except OSError:
                        pass


if __name__ == "__main__":
    unittest.main()
