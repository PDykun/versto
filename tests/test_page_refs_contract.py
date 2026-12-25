"""Контрактные и unit-тесты типизированных View-объектов страниц (WindowViews / *PageRefs)."""

from __future__ import annotations

import ast
import os
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT_DIR = Path(__file__).resolve().parent.parent
UI_PAGES_DIR = ROOT_DIR / "ui" / "pages"


def _find_win_attr_writes(py_path: Path) -> list[tuple[int, str]]:
    """Возвращает список (line, target) записей вида `win.<attr> = ...` или `setattr(win, ...)`."""
    tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))
    writes: list[tuple[int, str]] = []

    def _check_target(node: ast.AST, lineno: int) -> None:
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "win":
            writes.append((lineno, f"win.{node.attr}"))
        elif isinstance(node, (ast.Tuple, ast.List)):
            for elt in node.elts:
                _check_target(elt, lineno)

    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                _check_target(target, node.lineno)
        elif isinstance(node, ast.AnnAssign):
            _check_target(node.target, node.lineno)
        elif isinstance(node, ast.AugAssign):
            _check_target(node.target, node.lineno)
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "setattr"
            and node.args
            and isinstance(node.args[0], ast.Name)
            and node.args[0].id == "win"
        ):
            attr_repr = ast.unparse(node.args[1]) if len(node.args) > 1 else "?"
            writes.append((node.lineno, f"setattr(win, {attr_repr}, ...)"))
    return writes


class TestPageRefsContract(unittest.TestCase):
    def test_all_ui_pages_do_not_write_widgets_onto_win(self):
        all_page_files = sorted(
            p.relative_to(ROOT_DIR).as_posix()
            for p in UI_PAGES_DIR.rglob("*.py")
            if p.name != "__pycache__"
        )
        self.assertGreater(len(all_page_files), 0)
        violations: list[str] = []
        for rel_path in all_page_files:
            writes = _find_win_attr_writes(ROOT_DIR / rel_path)
            if writes:
                sample = ", ".join(f"L{ln}:{tgt}" for ln, tgt in writes[:5])
                violations.append(f"{rel_path} ({len(writes)} writes: {sample})")

        self.assertEqual(
            violations,
            [],
            "All ui/pages/ modules must return *PageRefs instead of writing to win.<attr>:\n"
            + "\n".join(violations),
        )

    def test_window_views_declares_all_page_ref_slots(self):
        from dataclasses import fields

        from ui.pages.refs import WindowViews

        slot_names = {f.name for f in fields(WindowViews)}
        self.assertEqual(
            slot_names,
            {"about", "converter", "css", "feeds", "library", "preview", "reader", "settings"},
        )

    def test_build_about_page_returns_typed_refs_without_mutating_win(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication, QLabel, QPushButton, QWidget

        from ui.pages.about_page import build_about_page
        from ui.pages.refs import AboutPageRefs

        app = QApplication.instance() or QApplication([])

        class _StubWin:
            def __init__(self):
                self.calls: list[str] = []

            def is_debug_logging_enabled(self) -> bool:
                return False

            def on_debug_logging_toggled(self, checked: bool) -> None:
                self.calls.append(f"debug:{checked}")

            def open_user_guide(self) -> None:
                self.calls.append("docs")

            def open_log_file(self) -> None:
                self.calls.append("log")

            def check_for_updates(self, manual: bool = False) -> None:
                self.calls.append(f"updates:{manual}")

            def install_recommended_fbc(self) -> None:
                self.calls.append("install_fbc")

            def choose_custom_fbc_binary(self) -> None:
                self.calls.append("choose_fbc")

        win = _StubWin()
        before_attrs = set(win.__dict__.keys())
        parent = QWidget()
        try:
            refs = build_about_page(
                win,
                parent,
                "Versto",
                "3.1.0",
                "Author",
                "a@example.com",
                "example.com",
                "fb2cng",
                "2.1.1",
                "https://github.com/rupor-github/fb2cng",
                build_number=530,
            )
            self.assertIsInstance(refs, AboutPageRefs)
            self.assertIsInstance(refs.lbl_app_version, QLabel)
            self.assertIsInstance(refs.btn_check_updates, QPushButton)
            self.assertIsInstance(refs.lbl_third_party_ver, QLabel)
            self.assertIsInstance(refs.btn_manage_fbc, QPushButton)
            self.assertEqual(set(win.__dict__.keys()), before_attrs)
            self.assertIn("3.1.0", refs.lbl_app_version.text())
            self.assertIn("530", refs.lbl_app_version.text())
            self.assertFalse(refs.btn_manage_fbc.isVisible())
        finally:
            parent.deleteLater()
            app.processEvents()

    def test_updates_controller_uses_views_about_refs(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication, QLabel, QPushButton

        from ui.app_runtime import AppContext, AppRuntimePaths
        from ui.controllers.updates_controller import UpdatesController
        from ui.pages.refs import AboutPageRefs, WindowViews

        app = QApplication.instance() or QApplication([])
        about_refs = AboutPageRefs(
            lbl_app_version=QLabel("Versto 3.1.0"),
            btn_check_updates=QPushButton("Check"),
            lbl_third_party_ver=QLabel("fb2cng 2.1.1"),
            btn_manage_fbc=QPushButton("Install"),
        )
        about_refs.btn_manage_fbc.setVisible(False)
        ctx = AppContext(
            runtime=AppRuntimePaths(fbc_detected_version="2.1.1"),
            views=WindowViews(about=about_refs),
            app_name="Versto",
            app_version="3.1.0",
            build_number=530,
        )
        ctrl = UpdatesController(ctx)
        try:
            # 1. _update_fbc_ui_status обновляет lbl_third_party_ver и показывает btn_manage_fbc при mismatch
            ctrl._update_fbc_ui_status(version="2.2.0", mismatch=True, path="/custom/fbc")
            self.assertIn("2.2.0", about_refs.lbl_third_party_ver.text())
            self.assertEqual(about_refs.lbl_third_party_ver.toolTip(), "/custom/fbc")
            self.assertFalse(about_refs.btn_manage_fbc.isHidden())

            ctrl._update_fbc_ui_status(version="2.1.1", mismatch=False)
            self.assertTrue(about_refs.btn_manage_fbc.isHidden())

            # 2. check_for_updates(manual=True) блокирует кнопку, а _on_update_check_finished восстанавливает её
            with patch("ui.controllers.updates_controller.UpdateCheckWorker") as worker_cls:
                worker_cls.return_value.isRunning.return_value = False
                ctrl.check_for_updates(manual=True)
            self.assertFalse(about_refs.btn_check_updates.isEnabled())

            ctrl._on_update_check_finished({"error": None, "has_update": False}, manual=False)
            self.assertTrue(about_refs.btn_check_updates.isEnabled())
        finally:
            about_refs.lbl_app_version.deleteLater()
            about_refs.btn_check_updates.deleteLater()
            about_refs.lbl_third_party_ver.deleteLater()
            about_refs.btn_manage_fbc.deleteLater()
            app.processEvents()

    def test_apply_language_rebuilds_views_about_refs(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtCore import QEvent
        from PyQt6.QtWidgets import QApplication

        import versto

        app = QApplication.instance() or QApplication([])
        with (
            patch.object(versto.SettingsController, "load_app_settings", lambda self: None),
            patch.object(versto.UpdatesController, "_ensure_fbc_on_startup", lambda self, *a, **kw: None),
            patch.object(versto.UpdatesController, "_schedule_startup_update_check", lambda self, *a, **kw: None),
        ):
            win = versto.MainWindow()
            try:
                first_about = win.views.about
                self.assertIsNotNone(first_about)
                self.assertIs(win.views, win.app_context.views)
                self.assertFalse(hasattr(win, "lbl_app_version"))
                self.assertFalse(hasattr(win, "btn_check_updates"))
                self.assertFalse(hasattr(win, "lbl_third_party_ver"))
                self.assertFalse(hasattr(win, "btn_manage_fbc"))

                win.apply_language("en", save=False)
                second_about = win.views.about
                self.assertIsNotNone(second_about)
                self.assertIsNot(second_about, first_about)
                self.assertIs(win.updates_controller.views.about, second_about)
            finally:
                win._force_quit = True
                win.close()
                win.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()


    def test_build_preview_pane_returns_typed_refs_without_mutating_win(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication, QLabel, QPushButton, QSlider, QStackedWidget, QWidget

        from ui.pages.preview_page import build_preview_pane
        from ui.pages.refs import PreviewPageRefs

        app = QApplication.instance() or QApplication([])

        class _StubPreviewWin:
            def __init__(self):
                self.app_settings = {}

            def __getattr__(self, _name):
                return lambda *a, **kw: None

        win = _StubPreviewWin()
        before_attrs = set(win.__dict__.keys())
        parent = QWidget()
        try:
            pane, refs = build_preview_pane(win, parent)
            self.assertIsInstance(pane, QWidget)
            self.assertIsInstance(refs, PreviewPageRefs)
            self.assertIsInstance(refs.lbl_preview_active_device, QLabel)
            self.assertIsInstance(refs.btn_preview_fullscreen, QPushButton)
            self.assertIsInstance(refs.preview_stage_stack, QStackedWidget)
            self.assertIsInstance(refs.preview_font_scale_slider, QSlider)
            self.assertEqual(len(refs.preview_anchor_buttons), 7)
            self.assertEqual(set(win.__dict__.keys()), before_attrs)
        finally:
            parent.deleteLater()
            app.processEvents()

    def test_build_reader_page_returns_typed_refs_without_mutating_win(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication, QComboBox, QLabel, QLineEdit, QSplitter, QTableWidget, QWidget

        from ui.pages.reader_page import build_reader_page
        from ui.pages.refs import ReaderPageRefs

        app = QApplication.instance() or QApplication([])

        class _StubReaderWin:
            def is_reader_highlight_enabled(self) -> bool:
                return True

            def __getattr__(self, _name):
                return lambda *a, **kw: None

        win = _StubReaderWin()
        before_attrs = set(win.__dict__.keys())
        parent = QWidget()
        try:
            refs = build_reader_page(win, parent)
            self.assertIsInstance(refs, ReaderPageRefs)
            self.assertIsInstance(refs.lbl_reader_title, QLabel)
            self.assertIsInstance(refs.reader_device_combo, QComboBox)
            self.assertIsInstance(refs.reader_splitter, QSplitter)
            self.assertIsInstance(refs.reader_search_edit, QLineEdit)
            self.assertIsInstance(refs.reader_table, QTableWidget)
            self.assertEqual(set(win.__dict__.keys()), before_attrs)
        finally:
            parent.deleteLater()
            app.processEvents()

    def test_build_converter_page_returns_typed_refs_without_mutating_win(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtCore import QObject
        from PyQt6.QtWidgets import (
            QApplication,
            QComboBox,
            QLineEdit,
            QPushButton,
            QStackedWidget,
            QTableWidget,
            QWidget,
        )

        from ui.pages.converter_page import build_converter_page
        from ui.pages.refs import ConverterPageRefs

        app = QApplication.instance() or QApplication([])

        class _StubConverterWin(QObject):
            def __init__(self):
                super().__init__()
                self.app_settings = {}
                self.files_data = {}

            def __getattr__(self, _name):
                return lambda *a, **kw: None

        win = _StubConverterWin()
        before_attrs = set(win.__dict__.keys())
        parent = QWidget()
        try:
            refs = build_converter_page(win, parent)
            self.assertIsInstance(refs, ConverterPageRefs)
            self.assertIsInstance(refs.table, QTableWidget)
            self.assertIsInstance(refs.search_edit, QLineEdit)
            self.assertIsInstance(refs.status_filter_combo, QComboBox)
            self.assertIsInstance(refs.converter_inspector.cb_batch_format, QComboBox)
            self.assertIsInstance(refs.btn_convert, QPushButton)
            self.assertIsInstance(refs.converter_queue_stack, QStackedWidget)
            self.assertEqual(set(win.__dict__.keys()), before_attrs)
        finally:
            parent.deleteLater()
            win.deleteLater()
            app.processEvents()

    def test_build_visual_css_page_returns_typed_refs_without_mutating_win(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import (
            QApplication,
            QCheckBox,
            QComboBox,
            QScrollArea,
            QSplitter,
            QTextEdit,
            QWidget,
        )

        from ui.pages.css_page import build_visual_css_page
        from ui.pages.refs import CssPageRefs

        app = QApplication.instance() or QApplication([])

        class _StubCssWin:
            def __init__(self):
                self.app_settings = {}
                self.is_dark_theme = True

            def get_available_fonts(self):
                return []

            def _populate_data_combo(self, cb, options, default_val):
                cb.clear()
                for label, val in options:
                    cb.addItem(label, val)

            def __getattr__(self, _name):
                return lambda *a, **kw: None

        win = _StubCssWin()
        before_attrs = set(win.__dict__.keys())
        parent = QWidget()
        try:
            refs = build_visual_css_page(win, parent)
            self.assertIsInstance(refs, CssPageRefs)
            self.assertIsInstance(refs.styles_preview_splitter, QSplitter)
            self.assertIsInstance(refs.styles_scroll_area, QScrollArea)
            self.assertIsInstance(refs.font_para_cb, QComboBox)
            self.assertIsInstance(refs.custom_css_edit, QTextEdit)
            self.assertIsInstance(refs.vignettes_enabled_cb, QCheckBox)
            self.assertEqual(len(refs.vignette_slot_combos), 8)
            self.assertEqual(set(win.__dict__.keys()), before_attrs)
        finally:
            parent.deleteLater()
            app.processEvents()

    def test_build_library_page_returns_typed_refs_without_mutating_win(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import (
            QApplication,
            QComboBox,
            QLineEdit,
            QListWidget,
            QSplitter,
            QStackedWidget,
            QTreeWidget,
            QWidget,
        )

        from ui.pages.library_page import build_library_page
        from ui.pages.refs import LibraryPageRefs

        app = QApplication.instance() or QApplication([])

        class _StubLibraryWin:
            def __init__(self):
                self.app_settings = {}

            def __getattr__(self, _name):
                return lambda *a, **kw: None

        win = _StubLibraryWin()
        before_attrs = set(win.__dict__.keys())
        parent = QWidget()
        try:
            refs = build_library_page(win, parent)
            self.assertIsInstance(refs, LibraryPageRefs)
            self.assertIsInstance(refs.lib_source_stack, QStackedWidget)
            self.assertIsInstance(refs.lib_main_splitter, QSplitter)
            self.assertIsInstance(refs.lib_entity_list, QListWidget)
            self.assertIsInstance(refs.lib_book_tree, QTreeWidget)
            self.assertIsInstance(refs.lib_adv_title_edit, QLineEdit)
            self.assertIsInstance(refs.lib_source_combo, QComboBox)
            self.assertIsInstance(refs.online_lib_tree, QTreeWidget)
            self.assertIsInstance(refs.online_lib_search_edit, QLineEdit)
            self.assertEqual(set(win.__dict__.keys()), before_attrs)
        finally:
            parent.deleteLater()
            app.processEvents()

    def test_build_settings_page_returns_typed_refs_without_mutating_win(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import (
            QApplication,
            QComboBox,
            QLineEdit,
            QScrollArea,
            QTableWidget,
            QWidget,
        )

        from ui.pages.refs import SettingsPageRefs
        from ui.pages.settings import build_settings_page

        app = QApplication.instance() or QApplication([])

        class _StubSettingsWin:
            def __init__(self):
                self.app_settings = {}
                self.files_data = {}
                self.base_dir = "."
                self.is_dark_theme = True
                self.current_lang = "ru"

            def is_autostart_enabled(self) -> bool:
                return False

            def is_debug_logging_enabled(self) -> bool:
                return False

            def get_available_fonts(self):
                return []

            def _get_user_state_db_path_text(self) -> str:
                return "/tmp/state.db"

            def _populate_data_combo(self, cb, options, default_val):
                cb.clear()
                for label, val in options:
                    cb.addItem(label, val)

            def __getattr__(self, _name):
                return lambda *a, **kw: None

        win = _StubSettingsWin()
        before_attrs = set(win.__dict__.keys())
        parent = QWidget()
        try:
            refs = build_settings_page(win, parent)
            self.assertIsInstance(refs, SettingsPageRefs)
            self.assertIsInstance(refs.settings_search_edit, QLineEdit)
            self.assertIsInstance(refs.settings_scroll, QScrollArea)
            self.assertIsInstance(refs.device_profile_combo, QComboBox)
            self.assertIsInstance(refs.watch_table, QTableWidget)
            self.assertIsInstance(refs.plugins_table, QTableWidget)
            self.assertGreater(len(refs.settings_cards), 0)
            self.assertGreater(len(refs.settings_cat_buttons), 0)
            self.assertEqual(set(win.__dict__.keys()), before_attrs)
        finally:
            parent.deleteLater()
            app.processEvents()

    def test_build_feeds_page_returns_typed_refs_without_mutating_win(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication, QLineEdit, QListWidget, QPushButton, QSplitter, QWidget

        from ui.pages.feeds_page import build_feeds_page
        from ui.pages.refs import FeedsPageRefs

        app = QApplication.instance() or QApplication([])

        class _StubFeedsWin:
            def __init__(self):
                self.app_settings = {}

            def __getattr__(self, _name):
                return lambda *a, **kw: None

        win = _StubFeedsWin()
        before_attrs = set(win.__dict__.keys())
        parent = QWidget()
        try:
            refs = build_feeds_page(win, parent)
            self.assertIsInstance(refs, FeedsPageRefs)
            self.assertIsInstance(refs.feeds_splitter, QSplitter)
            self.assertIsInstance(refs.feeds_left_panel, QWidget)
            self.assertIsInstance(refs.feeds_stream_panel, QWidget)
            self.assertIsInstance(refs.feeds_right_panel, QWidget)
            self.assertIsInstance(refs.btn_feeds_hide_stream, QPushButton)
            self.assertIsInstance(refs.btn_feeds_show_stream, QPushButton)
            self.assertIsInstance(refs.feeds_search_edit, QLineEdit)
            self.assertIsInstance(refs.feeds_items_list, QListWidget)
            self.assertEqual(set(win.__dict__.keys()), before_attrs)
        finally:
            parent.deleteLater()
            app.processEvents()


if __name__ == "__main__":
    unittest.main()
