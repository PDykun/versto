"""Автоматическая проверка headless-границы core/: запрет неожиданных импортов PyQt6."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE_DIR = os.path.join(REPO_ROOT, "core")

# Допустимый legacy-список Qt-адаптеров с обязательным headless-fallback
# (зафиксирован в .gemini/ARCHITECTURE.md, раздел 2.5).
ALLOWED_QT_ADAPTERS = frozenset({
    "core.undo_commands",
    "core.notifier",
    "core.logger",
    "core.i18n",
    "core.updater",
    "core.fb2cng_manager",
    "core.reader_monitor",
    "core.watch_folder",
    "core.watch_rules",
    "core.watch_workers",
})


def _discover_core_modules() -> list[str]:
    """Собирает все модули пакета core/, исключая core/workers/."""
    modules: list[str] = []
    for root, dirs, files in os.walk(CORE_DIR):
        rel_root = os.path.relpath(root, REPO_ROOT)
        parts = rel_root.split(os.sep)
        if "__pycache__" in parts:
            continue
        if len(parts) >= 2 and parts[0] == "core" and parts[1] == "workers":
            dirs[:] = []
            continue
        dirs[:] = sorted(d for d in dirs if d != "__pycache__" and d != "workers")
        for fname in sorted(files):
            if not fname.endswith(".py"):
                continue
            if fname == "__init__.py":
                mod_name = ".".join(parts)
            else:
                mod_name = ".".join((*parts, fname[:-3]))
            if mod_name == "core":
                continue
            modules.append(mod_name)
    return modules


class TestCoreHeadlessImports(unittest.TestCase):
    def test_core_modules_import_without_pyqt6(self):
        modules = _discover_core_modules()
        self.assertGreater(len(modules), 50, "Ожидалось найти модули пакета core/")

        # Блокируем любые импорты PyQt6 в изолированном подпроцессе Python.
        driver = textwrap.dedent(
            """
            import importlib
            import importlib.abc
            import sys

            class _BlockPyQt6(importlib.abc.MetaPathFinder):
                def find_spec(self, fullname, path=None, target=None):
                    if fullname == "PyQt6" or fullname.startswith("PyQt6."):
                        raise ImportError(f"Blocked PyQt6 import in headless test: {fullname}")
                    return None

            sys.meta_path.insert(0, _BlockPyQt6())

            allowed_adapters = set(sys.argv[1].split(",")) if sys.argv[1] else set()
            modules = sys.argv[2].split(",") if sys.argv[2] else []
            failures = []
            for mod_name in modules:
                try:
                    importlib.import_module(mod_name)
                except ImportError as exc:
                    msg = str(exc)
                    if "Blocked PyQt6 import" in msg or "PyQt6" in msg:
                        if mod_name in allowed_adapters:
                            continue
                        failures.append(f"{mod_name}: {msg}")
                    else:
                        # Прочие опциональные зависимости (напр. keyring, lxml) вне рамок проверки PyQt6.
                        continue
            if failures:
                print("\\n".join(failures))
                sys.exit(1)
            """
        )

        env = os.environ.copy()
        env["VERSTO_DISABLE_FILE_LOG"] = "1"
        env["PYTHONPATH"] = REPO_ROOT + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        res = subprocess.run(
            [
                sys.executable,
                "-c",
                driver,
                ",".join(sorted(ALLOWED_QT_ADAPTERS)),
                ",".join(modules),
            ],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(
            res.returncode,
            0,
            f"Нарушена headless-граница core/ (импорт PyQt6 вне core/workers/ и allowlist):\n"
            f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}",
        )


if __name__ == "__main__":
    unittest.main()
