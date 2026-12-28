import json
import os
import tempfile
import unittest

from core.i18n import LocaleManager


class TestLocaleManager(unittest.TestCase):
    def test_read_json_logs_warning_on_malformed_json(self):
        with tempfile.TemporaryDirectory() as td:
            bad_path = os.path.join(td, "broken.json")
            with open(bad_path, "w", encoding="utf-8") as f:
                f.write("{invalid json")

            mgr = LocaleManager(locales_dir=td, bundled_dir=td)
            with self.assertLogs("versto.i18n", level="WARNING") as cm:
                data = mgr._read_json(bad_path)

            self.assertEqual(data, {})
            self.assertTrue(any("broken.json" in line for line in cm.output))

    def test_fallback_and_format_error_safety(self):
        with tempfile.TemporaryDirectory() as td:
            ru_data = {
                "_lang_code": "ru",
                "_lang_name": "Русский",
                "common": {"hello": "Привет, {name}", "only_ru": "Только RU"},
            }
            en_data = {
                "_lang_code": "en",
                "_lang_name": "English",
                "common": {"hello": "Hello, {name}"},
            }
            with open(os.path.join(td, "ru.json"), "w", encoding="utf-8") as f:
                json.dump(ru_data, f, ensure_ascii=False)
            with open(os.path.join(td, "en.json"), "w", encoding="utf-8") as f:
                json.dump(en_data, f, ensure_ascii=False)

            mgr = LocaleManager(locales_dir=td, bundled_dir=td)
            mgr.set_language("en")
            self.assertEqual(mgr.get("common.hello", name="World"), "Hello, World")
            self.assertEqual(mgr.get("common.only_ru"), "Только RU")
            self.assertEqual(mgr.get("common.missing_key"), "common.missing_key")
            # При несоответствии параметров форматирования не должно быть исключения
            self.assertEqual(mgr.get("common.hello", wrong_arg="X"), "Hello, {name}")

    def test_bundled_locales_ru_en_parity_and_placeholders(self):
        import re

        project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        ru_path = os.path.join(project_root, "locales", "ru.json")
        en_path = os.path.join(project_root, "locales", "en.json")

        def _flatten(node, prefix=""):
            out = {}
            for k, v in node.items():
                key = f"{prefix}.{k}" if prefix else k
                if isinstance(v, dict):
                    out.update(_flatten(v, key))
                else:
                    out[key] = v
            return out

        with open(ru_path, encoding="utf-8") as fh:
            ru_flat = _flatten(json.load(fh))
        with open(en_path, encoding="utf-8") as fh:
            en_flat = _flatten(json.load(fh))

        self.assertEqual(set(ru_flat.keys()), set(en_flat.keys()))
        for removed_key in (
            "status.custom_folder",
            "status.source_folder",
            "status.summary",
            "converter.btn_convert_selected_empty",
            "converter.lbl_format",
            "converter.progress_sync_prep",
        ):
            self.assertNotIn(removed_key, ru_flat)
            self.assertNotIn(removed_key, en_flat)
        ph_re = re.compile(r"\{([a-zA-Z0-9_]+)(?:![rsa])?(?::[^}]+)?\}")
        for key in sorted(ru_flat.keys()):
            ru_val, en_val = ru_flat[key], en_flat[key]
            self.assertEqual(type(ru_val), type(en_val), f"Type mismatch for {key}")
            if isinstance(ru_val, str):
                self.assertTrue(ru_val.strip(), f"Empty RU string for {key}")
                self.assertTrue(en_val.strip(), f"Empty EN string for {key}")
                self.assertEqual(
                    set(ph_re.findall(ru_val)),
                    set(ph_re.findall(en_val)),
                    f"Placeholder mismatch for {key}",
                )
            elif isinstance(ru_val, list):
                self.assertEqual(len(ru_val), len(en_val), f"List length mismatch for {key}")

    def test_all_fb2_genre_codes_and_groups_localized(self):
        from core.fb2_genres import FB2_GENRE_GROUPS

        project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for fname in ("ru.json", "en.json"):
            with open(os.path.join(project_root, "locales", fname), encoding="utf-8") as fh:
                data = json.load(fh)
            groups = data.get("genre_groups") or {}
            genres = data.get("genres") or {}
            for grp_id, codes in FB2_GENRE_GROUPS:
                self.assertTrue(groups.get(grp_id, "").strip(), f"Missing group {grp_id} in {fname}")
                for code in codes:
                    self.assertTrue(genres.get(code, "").strip(), f"Missing genre {code} in {fname}")

    def test_user_guide_url_resolution_and_https_safety(self):
        import versto
        from core.updater import is_safe_http_url

        ru_url = versto.get_user_guide_url("ru")
        en_url = versto.get_user_guide_url("en")
        fallback_url = versto.get_user_guide_url("de")

        self.assertTrue(ru_url.endswith("/blob/main/docs/USER_GUIDE_RU.md"))
        self.assertTrue(en_url.endswith("/blob/main/docs/USER_GUIDE_EN.md"))
        self.assertEqual(fallback_url, en_url)
        self.assertTrue(is_safe_http_url(ru_url, allow_relative=False, require_https=True))
        self.assertTrue(is_safe_http_url(en_url, allow_relative=False, require_https=True))

    def test_all_tr_string_literals_in_core_and_ui_exist_in_locales(self):
        import ast

        project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        ru_path = os.path.join(project_root, "locales", "ru.json")
        en_path = os.path.join(project_root, "locales", "en.json")

        def _flatten(node, prefix=""):
            out = {}
            for k, v in node.items():
                key = f"{prefix}.{k}" if prefix else k
                if isinstance(v, dict):
                    out.update(_flatten(v, key))
                else:
                    out[key] = v
            return out

        with open(ru_path, encoding="utf-8") as fh:
            ru_flat = _flatten(json.load(fh))
        with open(en_path, encoding="utf-8") as fh:
            en_flat = _flatten(json.load(fh))

        missing_ru: list[str] = []
        missing_en: list[str] = []
        checked_calls = 0

        for rel_dir in ("core", "ui"):
            scan_dir = os.path.join(project_root, rel_dir)
            for dirpath, dirnames, filenames in os.walk(scan_dir):
                dirnames[:] = sorted(d for d in dirnames if d != "__pycache__")
                for fname in sorted(filenames):
                    if not fname.endswith(".py"):
                        continue
                    fpath = os.path.join(dirpath, fname)
                    rel_path = os.path.relpath(fpath, project_root)
                    with open(fpath, encoding="utf-8") as fh:
                        tree = ast.parse(fh.read(), filename=rel_path)
                    for node in ast.walk(tree):
                        if not isinstance(node, ast.Call):
                            continue
                        func = node.func
                        is_tr = (isinstance(func, ast.Name) and func.id == "tr") or (
                            isinstance(func, ast.Attribute) and func.attr == "tr"
                        )
                        if not is_tr or not node.args:
                            continue
                        first_arg = node.args[0]
                        if isinstance(first_arg, ast.Constant) and isinstance(first_arg.value, str):
                            checked_calls += 1
                            key = first_arg.value
                            if key not in ru_flat:
                                missing_ru.append(f"{rel_path}:{node.lineno} -> {key}")
                            if key not in en_flat:
                                missing_en.append(f"{rel_path}:{node.lineno} -> {key}")

        self.assertGreater(checked_calls, 0)
        self.assertEqual(missing_ru, [], f"Missing keys in locales/ru.json: {missing_ru}")
        self.assertEqual(missing_en, [], f"Missing keys in locales/en.json: {missing_en}")


if __name__ == "__main__":
    unittest.main()
