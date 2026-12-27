"""Регрессионные тесты Фазы 1 (визуальная полировка, QSS, раскладка и локализация)."""

import ast
import json
import os
import re
import unittest
from pathlib import Path

from PyQt6.QtWidgets import QApplication

from core.i18n import LOCALE, init_locale
from ui.app_runtime import THIRD_PARTY_NAME
from ui.dialogs.first_run_wizard import FirstRunWizardDialog
from ui.theme import build_theme_qss, init_themes

REPO_ROOT = Path(__file__).resolve().parent.parent


def _ensure_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


class TestUiPhase1Polish(unittest.TestCase):
    """Проверки всех исправлений Фазы 1."""

    @classmethod
    def setUpClass(cls):
        cls._app = _ensure_qapp()
        loc_dir = str(REPO_ROOT / "locales")
        init_locale(loc_dir, loc_dir)
        LOCALE.set_language("ru")
        themes_dir = str(REPO_ROOT / "themes")
        init_themes(themes_dir, themes_dir)

    def test_compiled_qss_contains_phase1_rules_and_svg_icons(self):
        from PyQt6.QtWidgets import QCheckBox, QStyle, QStyleOptionButton

        prev_qss = self._app.styleSheet()
        try:
            for mode in ("dark", "light"):
                qss = build_theme_qss(mode, theme_family="Modern", theme_mode=mode)
                self.assertIn("QPushButton#AccentButton:disabled", qss)
                self.assertIn("QCheckBox::indicator:checked", qss)
                self.assertIn("QRadioButton::indicator:checked", qss)
                self.assertIn('QPushButton[wizardCard="true"]', qss)
                self.assertIn("QCheckBox#VignettesToggle::indicator", qss)
                self.assertIn("image: none;", qss)
                for placeholder in (
                    "{{checkbox_unchecked_icon}}",
                    "{{checkbox_hover_icon}}",
                    "{{checkbox_check_icon}}",
                    "{{checkbox_checked_hover_icon}}",
                    "{{checkbox_indeterminate_icon}}",
                    "{{checkbox_disabled_icon}}",
                    "{{checkbox_checked_disabled_icon}}",
                    "{{radio_dot_icon}}",
                ):
                    self.assertNotIn(placeholder, qss)

                matches = re.findall(r'image:\s*url\("([^"]+\.svg)"\)', qss)
                self.assertGreaterEqual(len(matches), 8, f"Expected SVG indicator icons in {mode} QSS")
                for svg_path in matches:
                    self.assertTrue(os.path.isfile(svg_path), f"Missing generated SVG icon: {svg_path}")

                self._app.setStyleSheet(qss)
                cb = QCheckBox("Пропускать готовые")
                try:
                    cb.show()
                    QApplication.processEvents()
                    opt = QStyleOptionButton()
                    cb.initStyleOption(opt)
                    ind_rect = cb.style().subElementRect(QStyle.SubElement.SE_CheckBoxIndicator, opt, cb)
                    self.assertEqual(
                        (ind_rect.width(), ind_rect.height()),
                        (16, 16),
                        f"QCheckBox indicator must be exact 16x16 in {mode}, got {ind_rect}",
                    )
                finally:
                    cb.close()
                    cb.deleteLater()
        finally:
            self._app.setStyleSheet(prev_qss)

    def test_no_reversed_boolean_pill_selectors_in_settings(self):
        settings_dir = REPO_ROOT / "ui" / "pages" / "settings"
        offenders = []
        for py_file in sorted(settings_dir.glob("*.py")):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                func_name = ""
                if isinstance(node.func, ast.Name):
                    func_name = node.func.id
                elif isinstance(node.func, ast.Attribute):
                    func_name = node.func.attr
                if func_name != "PillSelector" or not node.args:
                    continue
                options_arg = node.args[0]
                if not isinstance(options_arg, (ast.List, ast.Tuple)) or len(options_arg.elts) != 2:
                    continue
                first_src = ast.unparse(options_arg.elts[0])
                second_src = ast.unparse(options_arg.elts[1])
                if "opt_on" in first_src and "opt_off" in second_src:
                    offenders.append(f"{py_file.name}:{node.lineno}: {first_src} before {second_src}")
        self.assertEqual(offenders, [], f"Found reversed On/Off PillSelector(s): {offenders}")

    def test_first_run_wizard_steps_and_reader_cards(self):
        LOCALE.set_language("ru")
        prev_qss = self._app.styleSheet()
        self._app.setStyleSheet(build_theme_qss("dark", theme_family="Modern", theme_mode="dark"))
        dlg = FirstRunWizardDialog(parent=None)
        try:
            dlg.show()
            QApplication.processEvents()
            for lbl in dlg._step_labels:
                txt = lbl.text()
                self.assertNotRegex(txt, r"^\d+\.\s*\d+\.", f"Duplicate step numbering in: {txt}")
            self.assertGreaterEqual(len(dlg._reader_buttons), 4)
            for card in dlg._reader_buttons.values():
                self.assertTrue(bool(card.property("wizardCard")))
                self.assertTrue(card.isCheckable())
                self.assertGreaterEqual(card.height(), 68, f"Wizard card clipped vertically: h={card.height()}")
            dlg._select_family("kobo")
            self.assertEqual(dlg._selected_family, "kobo")
            self.assertTrue(dlg._reader_buttons["kobo"].isChecked())
        finally:
            dlg.close()
            dlg.deleteLater()
            self._app.setStyleSheet(prev_qss)

    def test_third_party_name_and_locale_fixes(self):
        self.assertEqual(THIRD_PARTY_NAME, "fb2cng")
        ru = json.loads((REPO_ROOT / "locales" / "ru.json").read_text(encoding="utf-8"))
        en = json.loads((REPO_ROOT / "locales" / "en.json").read_text(encoding="utf-8"))
        self.assertEqual(ru["about"]["lbl_url"], "Сайт проекта")
        self.assertIn("add_files", ru["menu"])
        self.assertIn("clear_queue", ru["menu"])
        self.assertIn("add_files", en["menu"])
        self.assertIn("clear_queue", en["menu"])

    def test_file_menu_contains_add_files_and_clear_queue(self):
        src = (REPO_ROOT / "ui" / "window_shell_mixin.py").read_text(encoding="utf-8")
        self.assertIn('tr("menu.add_files")', src)
        self.assertIn('tr("menu.clear_queue")', src)
        self.assertIn("self.load_files", src)
        self.assertIn("self.clear_list", src)

    def test_css_page_has_no_horizontal_overflow_at_1380x880(self):
        from PyQt6.QtWidgets import QWidget

        from ui.pages.css_page import build_visual_css_page

        LOCALE.set_language("ru")

        class _DummyWin:
            app_settings = {}
            is_dark_theme = True

            def get_available_fonts(self):
                return ["PT-Astra-Serif_Regular.ttf", "PomorskyUnicode.otf"]

            def _populate_data_combo(self, cb, options, default_val):
                cb.clear()
                sel_idx = 0
                for idx, (label, val) in enumerate(options):
                    cb.addItem(label, val)
                    if val == default_val:
                        sel_idx = idx
                cb.setCurrentIndex(sel_idx)

            def __getattr__(self, _name):
                return lambda *args, **kwargs: None

        win = _DummyWin()
        container = QWidget()
        container.resize(1340, 780)
        css_refs = build_visual_css_page(win, container)
        container.show()
        QApplication.processEvents()
        try:
            scroll = css_refs.styles_scroll_area
            self.assertEqual(
                scroll.horizontalScrollBar().maximum(),
                0,
                f"Expected no horizontal overflow on Styles tab, got max={scroll.horizontalScrollBar().maximum()}",
            )
        finally:
            container.close()
            container.deleteLater()


if __name__ == "__main__":
    unittest.main()
