"""Tests for Stage 4: Command Palette (Cmd/Ctrl+K) and Background Tasks Center."""

from __future__ import annotations

import os
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import QApplication, QPushButton, QTableWidget, QTableWidgetItem

from core.i18n import LOCALE, init_locale
from core.presets import save_preset
from core.reader_monitor import ReaderConnectionInfo
from core.shell_services import (
    TASK_STATUS_CANCELLED,
    TASK_STATUS_DONE,
    TASK_STATUS_ERROR,
    BackgroundTaskRegistry,
    CommandEntry,
    filter_and_rank_commands,
    score_command_match,
)
from ui.pages import (
    PAGE_CONVERTER_INDEX,
    PAGE_LIBRARY_INDEX,
    PAGE_READER_INDEX,
)
from ui.shell import (
    BackgroundTasksPopover,
    CommandPaletteDialog,
    collect_window_commands,
)

_APP_REF: QApplication | None = None


def _get_app() -> QApplication:
    global _APP_REF
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
        _APP_REF = app
    return app


class TestShellServicesHeadless(unittest.TestCase):
    """Pure-Python tests for Command Palette ranking and BackgroundTaskRegistry."""

    def test_command_scoring_ranks_exact_and_prefix_above_fuzzy(self):
        entries = [
            CommandEntry(id="a", title="Convert All Books", category="Actions", keywords=("run",)),
            CommandEntry(id="b", title="Converter", category="Navigation"),
            CommandEntry(id="c", title="Open Settings", category="Navigation", keywords=("config",)),
            CommandEntry(id="d", title="Книга: Дюна", category="Books", subtitle="Фрэнк Герберт"),
        ]
        res = filter_and_rank_commands(entries, "converter")
        self.assertEqual(res[0].id, "b")

        res_multi = filter_and_rank_commands(entries, "дюна герберт")
        self.assertEqual([e.id for e in res_multi], ["d"])

        # Subsequence fuzzy match ("cab" -> "Convert All Books")
        self.assertGreater(score_command_match("cab", entries[0]), 0)
        self.assertEqual(score_command_match("zzzznotfound", entries[0]), 0)

    def test_background_task_registry_lifecycle_and_aggregation(self):
        reg = BackgroundTaskRegistry(max_history=3)
        events: list[int] = []
        reg.subscribe(lambda: events.append(reg.active_count))

        cancelled_flags: list[bool] = []
        reg.start_task(
            "t1",
            "Converting",
            detail="1/4",
            progress=0.25,
            cancel_callback=lambda: cancelled_flags.append(True),
        )
        reg.start_task("t2", "Importing", progress=-1.0)  # indeterminate contributes 0.15
        self.assertEqual(reg.active_count, 2)
        self.assertAlmostEqual(reg.aggregate_progress(), (0.25 + 0.15) / 2.0, places=3)

        reg.update_task("t1", detail="3/4", progress=0.75)
        self.assertAlmostEqual(reg.aggregate_progress(), (0.75 + 0.15) / 2.0, places=3)

        self.assertTrue(reg.cancel_task("t1"))
        self.assertEqual(cancelled_flags, [True])
        self.assertFalse(reg.cancel_task("t2"))

        reg.finish_task("t1", status=TASK_STATUS_CANCELLED, detail="Stopped")
        reg.finish_task("t2", status=TASK_STATUS_DONE, detail="+5")
        self.assertEqual(reg.active_count, 0)
        self.assertEqual(reg.aggregate_progress(), 0.0)
        self.assertEqual([h.task_id for h in reg.history_tasks], ["t2", "t1"])
        self.assertEqual(reg.history_tasks[0].status, TASK_STATUS_DONE)
        self.assertEqual(reg.history_tasks[1].status, TASK_STATUS_CANCELLED)

        # History cap enforcement
        for i in range(4):
            reg.start_task(f"h{i}", f"Task {i}")
            reg.finish_task(f"h{i}", status=TASK_STATUS_ERROR)
        self.assertEqual(len(reg.history_tasks), 3)

        reg.clear_history()
        self.assertEqual(reg.history_tasks, [])
        self.assertTrue(len(events) >= 5)


class _DummyWindow:
    """Minimal stand-in for MainWindow to test collect_window_commands."""

    def __init__(self, *, reader_connected: bool = False, presets_dir: str = ""):
        self.switched_pages: list[int] = []
        self.view_modes: list[str] = []
        self.themes: list[str] = []
        self.ui_modes: list[str] = []
        self.invoked: list[str] = []
        self.selected_presets: list[str] = []
        self.presets_dir = presets_dir
        self._btn_lib = QPushButton()
        self._btn_lib.show()
        self._btn_reader = QPushButton()
        if reader_connected:
            self._btn_reader.show()
        else:
            self._btn_reader.hide()
        self.nav_buttons = {
            PAGE_LIBRARY_INDEX: self._btn_lib,
            PAGE_READER_INDEX: self._btn_reader,
        }
        self._connected_readers = (
            [ReaderConnectionInfo(kind="mtp", name="Kindle Paperwhite", device_id="kindle-1")]
            if reader_connected
            else []
        )
        self.files_data = {
            "id_1": {
                "orig_name": "dune.fb2",
                "meta": {"title": "Дюна", "last": "Герберт", "first": "Фрэнк", "series": "Хроники Дюны"},
            }
        }
        self.table = QTableWidget(1, 1)
        it0 = QTableWidgetItem("dune.fb2")
        it0.setData(Qt.ItemDataRole.UserRole, "id_1")
        from types import SimpleNamespace

        self.table.setItem(0, 0, it0)
        self.converter_cover_panel = None
        self.views = SimpleNamespace(converter=self)

    def _get_active_reader(self) -> ReaderConnectionInfo | None:
        return self._connected_readers[0] if self._connected_readers else None

    def switch_page(self, idx: int) -> None:
        self.switched_pages.append(idx)

    def load_files(self) -> None:
        self.invoked.append("load_files")

    def open_web_article_dialog(self) -> None:
        self.invoked.append("open_web_article_dialog")

    def convert_all(self) -> None:
        self.invoked.append("convert_all")

    def send_to_reader_clicked(self) -> None:
        self.invoked.append("send_to_reader_clicked")

    def on_quick_preset_selected(self, name: str) -> None:
        self.selected_presets.append(name)

    def clear_list(self) -> None:
        self.invoked.append("clear_list")

    def on_converter_view_mode_changed(self, mode: str) -> None:
        self.view_modes.append(mode)

    def on_header_day_night_toggled(self, mode: str) -> None:
        self.themes.append(mode)

    def apply_ui_mode(self, mode: str, **kwargs) -> None:
        self.ui_modes.append(mode)

    def toggle_active_left_panel(self) -> None:
        self.invoked.append("toggle_left")

    def toggle_active_right_panel(self) -> None:
        self.invoked.append("toggle_right")


class TestCommandPaletteAndTasksUI(unittest.TestCase):
    """Offscreen Qt tests for CommandPaletteDialog and BackgroundTasksPopover."""

    @classmethod
    def setUpClass(cls) -> None:
        _get_app()
        cls._orig_locale_state = (
            LOCALE.locales_dir,
            LOCALE.bundled_dir,
            LOCALE.lang_code,
            dict(LOCALE.strings),
            dict(LOCALE.fallback),
        )
        locales_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "locales"))
        init_locale(locales_dir, locales_dir)
        LOCALE.set_language("en")

    @classmethod
    def tearDownClass(cls) -> None:
        locales_dir, bundled_dir, lang_code, strings, fallback = cls._orig_locale_state
        LOCALE.locales_dir = locales_dir
        LOCALE.bundled_dir = bundled_dir
        LOCALE.lang_code = lang_code
        LOCALE.strings = strings
        LOCALE.fallback = fallback

    def test_collect_commands_respects_reader_visibility_and_executes_book_jump(self):
        win_no_reader = _DummyWindow(reader_connected=False)
        cmds_no = collect_window_commands(win_no_reader)
        ids_no = {c.id for c in cmds_no}
        self.assertNotIn("nav:reader", ids_no)
        self.assertIn("nav:converter", ids_no)
        self.assertIn("book:id_1", ids_no)

        win_reader = _DummyWindow(reader_connected=True)
        cmds_yes = collect_window_commands(win_reader)
        ids_yes = {c.id for c in cmds_yes}
        self.assertIn("nav:reader", ids_yes)

        book_cmd = next(c for c in cmds_yes if c.id == "book:id_1")
        book_cmd.action()
        self.assertEqual(win_reader.switched_pages, [PAGE_CONVERTER_INDEX])
        self.assertEqual(win_reader.table.currentRow(), 0)

    def test_nav_reader_command_uses_active_reader_name(self):
        win = _DummyWindow(reader_connected=True)
        cmds = collect_window_commands(win)
        nav_reader = next(c for c in cmds if c.id == "nav:reader")
        self.assertIn("Kindle Paperwhite", nav_reader.title)
        self.assertIn("Kindle Paperwhite", nav_reader.keywords)

        # Fallback to _connected_readers when _get_active_reader returns None
        win._get_active_reader = lambda: None  # type: ignore[method-assign]
        win._connected_readers = [ReaderConnectionInfo(kind="folder", name="Kobo Libra", device_id="kobo-1")]
        cmds_fallback = collect_window_commands(win)
        nav_reader_fallback = next(c for c in cmds_fallback if c.id == "nav:reader")
        self.assertIn("Kobo Libra", nav_reader_fallback.title)

    def test_act_send_reader_invokes_send_to_reader_clicked(self):
        win = _DummyWindow(reader_connected=True)
        cmds = collect_window_commands(win)
        send_cmd = next((c for c in cmds if c.id == "act:send_reader"), None)
        self.assertIsNotNone(send_cmd)
        assert send_cmd is not None and send_cmd.action is not None
        send_cmd.action()
        self.assertEqual(win.invoked, ["send_to_reader_clicked"])

    def test_user_presets_loaded_from_presets_dir_and_applied(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            save_preset(
                tmpdir,
                "My E-Ink Preset",
                {"output_format": "epub", "device_profile": "kobo"},
            )
            win = _DummyWindow(presets_dir=tmpdir)
            cmds = collect_window_commands(win)
            preset_cmd = next((c for c in cmds if c.id == "preset:My E-Ink Preset"), None)
            self.assertIsNotNone(preset_cmd)
            assert preset_cmd is not None and preset_cmd.action is not None
            preset_cmd.action()
            self.assertEqual(win.selected_presets, ["My E-Ink Preset"])

    def test_command_palette_dialog_filter_keyboard_and_execute(self):
        ran: list[str] = []
        entries = [
            CommandEntry(id="one", title="First Command", category="Nav", action=lambda: ran.append("one")),
            CommandEntry(id="two", title="Second Command", category="Actions", action=lambda: ran.append("two")),
        ]
        dlg = CommandPaletteDialog(entries)
        self.assertEqual(dlg.list_results.count(), 2)
        self.assertEqual(dlg.list_results.currentRow(), 0)

        # Move down via key event
        down = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Down, Qt.KeyboardModifier.NoModifier)
        dlg.eventFilter(dlg.input_search, down)
        self.assertEqual(dlg.list_results.currentRow(), 1)

        # Filter to empty -> empty state label visible
        dlg.input_search.setText("nonexistent_xyz")
        self.assertEqual(dlg.list_results.count(), 0)
        self.assertFalse(dlg.lbl_empty.isHidden())

        # Filter to "second" and press Enter
        dlg.input_search.setText("second")
        self.assertEqual(dlg.list_results.count(), 1)
        enter = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier)
        dlg.eventFilter(dlg.input_search, enter)
        self.assertTrue(dlg.execute_selected())
        self.assertEqual(ran, ["two"])
        dlg.deleteLater()

    def test_background_tasks_popover_renders_idle_active_services_and_history(self):
        reg = BackgroundTaskRegistry()
        services = [("Wi-Fi / OPDS Server Running", "LAN :8787")]
        pop = BackgroundTasksPopover(reg, services_provider=lambda: services)
        self.assertTrue(pop.btn_clear_history.isHidden())

        reg.start_task("job1", "Converting books (3)", detail="1 / 3", progress=0.33, cancel_callback=lambda: None)
        pop.refresh()
        self.assertEqual(reg.active_count, 1)

        reg.finish_task("job1", status=TASK_STATUS_DONE, detail="3 / 3")
        pop.refresh()
        self.assertFalse(pop.btn_clear_history.isHidden())

        pop.btn_clear_history.click()
        self.assertEqual(reg.history_tasks, [])
        self.assertTrue(pop.btn_clear_history.isHidden())
        pop.deleteLater()


if __name__ == "__main__":
    unittest.main()
