"""Регрессионные тесты ширины вкладок «Настройки» и компактных виджетов (offscreen)."""

from __future__ import annotations

import os
import sys
import unittest
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QFrame, QGridLayout, QScrollArea, QVBoxLayout, QWidget  # noqa: E402

from core.i18n import LOCALE, init_locale  # noqa: E402
from ui.pages.settings import build_settings_page  # noqa: E402
from ui.pages.settings.common import SETTINGS_CATEGORIES  # noqa: E402
from ui.theme import apply_base_app_font, build_theme_qss  # noqa: E402
from ui.widgets.buttons_nav import PillSelector  # noqa: E402
from ui.widgets.common_ui import ElidedPathLabel, add_setting_row  # noqa: E402

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _ensure_qapp() -> QApplication:
    app = QApplication.instance()
    if isinstance(app, QApplication):
        return app
    return QApplication(sys.argv[:1])


def _make_stub_window() -> MagicMock:
    win = MagicMock()
    win.app_settings = {
        "ui_mode": "studio",
        "save_mode": "custom",
        "custom_output_dir": "/Users/pashka/Documents/Books/Converted/Kindle/VeryLongSubfolderPath",
        "library_enabled": "true",
        "library_output_dir": "/Users/pashka/Documents/Books/LibraryOutput/VeryLongFolderName",
        "user_state_db_path": "/Users/pashka/Library/Application Support/Versto/user_state.db",
        "page_map_enable": "true",
        "clipper_enabled": "true",
        "ai_enabled": "true",
        "ai_llm_enabled": "true",
        "ai_img_enabled": "true",
        "ai_tts_enabled": "true",
    }
    win.base_dir = "/Users/pashka/Library/Application Support/Versto"
    win.files_data = {}
    win.views = MagicMock()
    win.app_context = None
    return win


class TestSettingsLayoutWidth(unittest.TestCase):
    """Проверяет, что все вкладки Настроек умещаются без горизонтального скроллбара."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._app = _ensure_qapp()
        cls._orig_lang = LOCALE.lang_code
        locales_dir = os.path.join(_REPO_ROOT, "locales")
        init_locale(locales_dir, locales_dir)
        apply_base_app_font(cls._app)
        cls._qss = build_theme_qss("Modern", "Modern", "light")

    @classmethod
    def tearDownClass(cls) -> None:
        LOCALE.set_language(cls._orig_lang)

    def test_elided_path_label_preserves_text_and_compact_min_width(self) -> None:
        full_path = "/Users/pashka/Library/Application Support/Versto/user_state.db"
        lbl = ElidedPathLabel(full_path)
        self.assertEqual(lbl.text(), full_path)
        self.assertEqual(lbl.toolTip(), full_path)
        self.assertLessEqual(lbl.minimumSizeHint().width(), 80)

    def test_pill_selector_max_cols_uses_grid_and_switches_value(self) -> None:
        picked: list[str] = []
        opts = [(f"FMT{i}", f"fmt{i}") for i in range(10)]
        sel = PillSelector(opts, default="fmt0", callback=picked.append, max_cols=5)
        self.assertIsInstance(sel.layout(), QGridLayout)
        self.assertEqual(sel.get(), "fmt0")
        sel._buttons["fmt7"].click()
        self.assertEqual(sel.get(), "fmt7")
        self.assertEqual(picked, ["fmt7"])

    def test_add_setting_row_stacked_uses_vertical_layout(self) -> None:
        host = QWidget()
        lay = QVBoxLayout(host)
        ctrl = QWidget()
        row = add_setting_row(lay, "Очень длинный заголовок параметра", "Описание", ctrl, stacked=True)
        self.assertIsInstance(row.layout(), QVBoxLayout)

    def test_all_settings_categories_fit_styles_and_min_window_width(self) -> None:
        # При минимальной ширине окна «Стили» (~1144px) viewport Настроек ≈ 784px;
        # при абсолютном минимуме окна (960px) viewport Настроек ≈ 592px.
        min_window_viewport_w = 592

        for lang in ("ru", "en"):
            LOCALE.set_language(lang)
            win = _make_stub_window()
            page = QWidget()
            if self._qss:
                page.setStyleSheet(self._qss)
            page.resize(848, 760)
            refs = build_settings_page(win, page)
            page.show()
            self._app.processEvents()

            scroll = page.findChildren(QScrollArea)[0]
            content = scroll.widget()
            self.assertIsNotNone(content)
            assert content is not None

            for cat_key, _title_key in SETTINGS_CATEGORIES:
                for entry in refs.settings_cards:
                    card = entry["card"]
                    vis = entry.get("category") == cat_key
                    card.setVisible(vis)
                    if vis:
                        for row in card.findChildren(QFrame):
                            if row.objectName() == "SettingRow":
                                row.setVisible(True)
                content_layout = content.layout()
                if content_layout is not None:
                    content_layout.invalidate()
                    content_layout.activate()
                content_min_w = content.minimumSizeHint().width()
                self.assertLessEqual(
                    content_min_w,
                    min_window_viewport_w,
                    f"[{lang}] Категория '{cat_key}' шире минимального viewport ({content_min_w}px > {min_window_viewport_w}px)",
                )
            page.close()


if __name__ == "__main__":
    unittest.main()
