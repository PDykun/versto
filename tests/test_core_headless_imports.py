"""Автоматическая проверка headless-границы core/: полный запрет PyQt6 вне core/workers/."""

from __future__ import annotations

import ast
import os
import subprocess
import sys
import textwrap
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE_DIR = os.path.join(REPO_ROOT, "core")


def _discover_core_python_files() -> list[tuple[str, str]]:
    """Собирает пары (mod_name, abs_path) для всех .py-модулей core/, исключая core/workers/."""
    discovered: list[tuple[str, str]] = []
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
            abs_path = os.path.join(root, fname)
            if fname == "__init__.py":
                mod_name = ".".join(parts)
            else:
                mod_name = ".".join((*parts, fname[:-3]))
            discovered.append((mod_name, abs_path))
    return discovered


def _discover_core_modules() -> list[str]:
    """Собирает все модули пакета core/ (кроме корневого core и core/workers/)."""
    return [mod_name for mod_name, _ in _discover_core_python_files() if mod_name != "core"]


class TestCoreHeadlessImports(unittest.TestCase):
    def test_core_modules_have_zero_pyqt6_ast_imports(self):
        """AST-страж: ни одного импорта PyQt6 (даже условного/вложенного) в core/ вне core/workers/."""
        files = _discover_core_python_files()
        self.assertGreater(len(files), 50, "Ожидалось найти .py-файлы пакета core/")

        violations: list[str] = []
        for _mod_name, abs_path in files:
            with open(abs_path, encoding="utf-8") as fh:
                tree = ast.parse(fh.read(), filename=abs_path)
            rel_path = os.path.relpath(abs_path, REPO_ROOT)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name == "PyQt6" or alias.name.startswith("PyQt6."):
                            violations.append(f"{rel_path}:{node.lineno}: import {alias.name}")
                elif isinstance(node, ast.ImportFrom):
                    mod = node.module or ""
                    if mod == "PyQt6" or mod.startswith("PyQt6."):
                        violations.append(f"{rel_path}:{node.lineno}: from {mod} import ...")

        self.assertEqual(
            violations,
            [],
            "Обнаружены запрещённые импорты PyQt6 в core/ вне core/workers/:\n" + "\n".join(violations),
        )

    def test_core_modules_import_without_pyqt6(self):
        modules = _discover_core_modules()
        self.assertGreater(len(modules), 50, "Ожидалось найти модули пакета core/")

        # Блокируем любые импорты PyQt6 в изолированном подпроцессе Python (без allowlist).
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

            modules = sys.argv[1].split(",") if sys.argv[1] else []
            failures = []
            for mod_name in modules:
                try:
                    importlib.import_module(mod_name)
                except ImportError as exc:
                    msg = str(exc)
                    if "Blocked PyQt6 import" in msg or "PyQt6" in msg:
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
            f"Нарушена headless-граница core/ (импорт PyQt6 вне core/workers/):\n"
            f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}",
        )


if __name__ == "__main__":
    unittest.main()
