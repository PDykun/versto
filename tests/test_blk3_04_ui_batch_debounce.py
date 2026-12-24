"""Регрессионные тесты для BLK3-04: batch_widget_updates, делегаты TtsScriptDialog и debounce CleanerRulesDialog."""

from __future__ import annotations

import os
import tempfile
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QTableWidget, QTableWidgetItem

from core.ai.tts_director import DirectedSegment
from core.ai.xray import ChapterChunk
from core.i18n import LOCALE, init_locale
from ui.controllers.queue_table_view import QueueTableViewMixin
from ui.dialogs.cleaner_rules import CleanerRulesDialog
from ui.dialogs.common import batch_widget_updates
from ui.dialogs.tts_script_dialog import TtsScriptDialog

_LOCALES_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "locales")


class _MiniQueueHost(QueueTableViewMixin):
    def __init__(self, row_count: int = 500):
        self.app_settings = {"output_format": "epub2"}
        self.files_data = {}
        from types import SimpleNamespace

        self.table = QTableWidget(row_count, 9)
        self.views = SimpleNamespace(converter=SimpleNamespace(table=self.table))
        self.table.setSortingEnabled(False)
        for i in range(row_count):
            iid = f"id_{i:04d}"
            self.files_data[iid] = {
                "path": f"/tmp/book_{i:04d}.fb2",
                "display_name": f"book_{i:04d}.fb2",
                "meta": {
                    "last": f"Author{row_count - i:04d}",
                    "first": "A",
                    "mid": "",
                    "series": "",
                    "num": "",
                    "title": f"Book {i:04d}",
                },
                "status": "",
                "warnings": [],
            }
            it0 = QTableWidgetItem(self.files_data[iid]["display_name"])
            it0.setData(Qt.ItemDataRole.UserRole, iid)
            self.table.setItem(i, 0, it0)
            self.table.setItem(i, 1, QTableWidgetItem(self.files_data[iid]["meta"]["last"]))
            self.table.setItem(i, 7, QTableWidgetItem(""))
            self.table.setItem(i, 8, QTableWidgetItem(""))
        self.table.setSortingEnabled(True)
        self.table.sortItems(1, Qt.SortOrder.AscendingOrder)

    def simulate_fbc_target(self, meta, _data=None):
        return f"{meta.get('last', '')} - {meta.get('title', '')}.epub"


class TestBlk304UiBatchAndDebounce(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication([])
        init_locale(_LOCALES_DIR, _LOCALES_DIR)
        LOCALE.set_language("ru")

    def test_batch_widget_updates_restores_updates_and_sorting_on_exception(self):
        tbl = QTableWidget(5, 2)
        tbl.setSortingEnabled(True)
        self.assertTrue(tbl.updatesEnabled())
        self.assertTrue(tbl.isSortingEnabled())

        with self.assertRaises(RuntimeError):
            with batch_widget_updates(tbl, disable_sorting=True):
                self.assertFalse(tbl.updatesEnabled())
                self.assertFalse(tbl.isSortingEnabled())
                raise RuntimeError("boom")

        self.assertTrue(tbl.updatesEnabled())
        self.assertTrue(tbl.isSortingEnabled())

    def test_queue_table_500_rows_batch_update_preserves_sorting_without_mid_loop_resorts(self):
        host = _MiniQueueHost(row_count=500)
        sorting_during_target: list[bool] = []
        orig_fmt = host._format_target_cell_text

        def _spy_fmt(data):
            sorting_during_target.append(host.table.isSortingEnabled())
            return orig_fmt(data)

        host._format_target_cell_text = _spy_fmt
        host._refresh_all_target_filenames()
        self.assertEqual(len(sorting_during_target), 500)
        self.assertFalse(any(sorting_during_target), "Sorting must be disabled during bulk target refresh")
        self.assertTrue(host.table.isSortingEnabled(), "Sorting must be restored after bulk refresh")
        self.assertTrue(host.table.updatesEnabled())

        host._refresh_converter_reader_highlights()
        self.assertTrue(host.table.isSortingEnabled())
        self.assertTrue(host.table.updatesEnabled())

    def test_tts_script_dialog_500_rows_uses_delegates_not_cell_widgets(self):
        chapters = [ChapterChunk(index=1, title="Глава 1", text="Текст", char_offset=0)]
        segments = [
            DirectedSegment(
                text=f"Реплика {i}",
                kind="dialogue" if i % 2 else "narration",
                role="male" if i % 3 == 1 else ("female" if i % 3 == 2 else "narrator"),
                emotion="excited" if i % 2 else "calm",
                pace="fast" if i % 2 else "slow",
                pause_after_ms=300 + (i % 5) * 50,
            )
            for i in range(500)
        ]
        dlg = TtsScriptDialog(
            None,
            b"",
            chapters,
            engine="kokoro",
            lang="ru",
            existing_scripts={1: segments},
            fb2_blocks={1: []},
            known_characters=[],
        )
        try:
            self.assertEqual(dlg.table.rowCount(), 500)
            for col in (1, 2, 3):
                self.assertIsNone(dlg.table.cellWidget(0, col))
                self.assertIsNone(dlg.table.cellWidget(499, col))

            # Verify delegate round-trip on column 1 (role)
            delegate = dlg.table.itemDelegateForColumn(1)
            idx = dlg.table.model().index(0, 1)
            editor = delegate.createEditor(dlg.table, None, idx)
            delegate.setEditorData(editor, idx)
            editor.setCurrentIndex(editor.findData("female"))
            delegate.setModelData(editor, dlg.table.model(), idx)
            editor.deleteLater()

            collected = dlg._collect_table_segments()
            self.assertEqual(len(collected), 500)
            self.assertEqual(collected[0].role, "female")
            self.assertEqual(collected[1].role, "male")
            self.assertEqual(collected[1].emotion, "excited")
            self.assertEqual(collected[1].pace, "fast")
        finally:
            dlg.close()
            dlg.deleteLater()

    def test_cleaner_rules_dialog_20_keystrokes_debounced_to_single_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            user_fp = os.path.join(tmp, "user_rules.json")
            dlg = CleanerRulesDialog(None, user_rules_path=user_fp)
            try:
                dlg._on_add_rule()
                dlg._live_tester_timer.stop()
                self._app.processEvents()

                with mock.patch(
                    "ui.dialogs.cleaner_rules.test_cleaner_rule_pattern",
                    wraps=dlg._run_live_tester and __import__("core.fb2.cleaner_rules", fromlist=["test_cleaner_rule_pattern"]).test_cleaner_rule_pattern,
                ) as spy:
                    for i in range(20):
                        dlg.test_input.setPlainText("x" * (i + 1))
                    # Debounce should prevent immediate synchronous execution on each keystroke
                    self.assertEqual(spy.call_count, 0)
                    self.assertTrue(dlg._live_tester_timer.isActive())

                    deadline = time.monotonic() + 1.0
                    while spy.call_count == 0 and time.monotonic() < deadline:
                        self._app.processEvents()
                        time.sleep(0.01)

                    self.assertEqual(spy.call_count, 1)

                # Closing stops any pending timer
                dlg.test_input.setPlainText("pending after close")
                self.assertTrue(dlg._live_tester_timer.isActive())
                dlg.reject()
                self.assertFalse(dlg._live_tester_timer.isActive())
            finally:
                dlg.close()
                dlg.deleteLater()


if __name__ == "__main__":
    unittest.main()
