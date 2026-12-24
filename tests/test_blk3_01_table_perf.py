"""Регрессионные тесты производительности таблицы очереди и диалогов (BLK3-01)."""

import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QCoreApplication, QObject
from PyQt6.QtWidgets import QApplication, QLineEdit, QTableWidget

from ui.controllers.queue_table_view import QueueTableViewMixin
from ui.dialogs.organizer import OrganizeBooksDialog


class _DummyQueueHost(QObject, QueueTableViewMixin):
    def __init__(self):
        super().__init__()
        self.app_settings = {}
        self.files_data = {}
        self._table_status_filter = "all"
        self._updating_table_items = False
        from types import SimpleNamespace

        self.search_edit = QLineEdit()
        self.table = QTableWidget(0, 9)
        self.views = SimpleNamespace(converter=SimpleNamespace(search_edit=self.search_edit, table=self.table))
        self.apply_filter_calls = 0

    def simulate_fbc_target(self, meta, _data=None):
        return f"{meta.get('title', 'book')}.epub"

    def _sync_select_all_header_state(self):
        pass

    def _update_convert_selected_button(self, *_args):
        pass

    def _update_selection_action_bar(self, *_args):
        pass

    def _get_active_visible_rows(self):
        return []

    def _refresh_duplicates_state(self):
        return []

    def on_table_selection_changed(self):
        pass

    def update_header_status(self):
        pass

    def _refresh_filename_builder_preview(self):
        pass

    def _sync_lan_server_if_running(self):
        pass

    def apply_table_filter(self):
        self.apply_filter_calls += 1
        super().apply_table_filter()


class TestBlk301TablePerformance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication([])

    def _make_host(self, count: int) -> _DummyQueueHost:
        host = _DummyQueueHost()
        for i in range(count):
            iid = f"book_{i:04d}"
            host.files_data[iid] = {
                "item_id": iid,
                "path": f"/tmp/{iid}.fb2",
                "display_name": f"{iid}.fb2",
                "meta": {"title": f"Book {i}", "last": "Author", "first": "Test", "mid": "", "series": "", "num": ""},
                "status": "",
                "status_error": "",
                "warnings": [],
            }
        host._repopulate_table_from_files_data()
        host.apply_filter_calls = 0
        return host

    def test_set_item_status_zero_full_rescans_when_filter_all(self):
        host = self._make_host(500)
        host._table_status_filter = "all"
        for i in range(500):
            host._set_item_status(f"book_{i:04d}", "running")
            host._set_item_status(f"book_{i:04d}", "ok")
        self.assertEqual(host.apply_filter_calls, 0)
        host.deleteLater()

    def test_set_item_status_coalesces_filter_refresh_when_filter_ok(self):
        host = self._make_host(500)
        host._table_status_filter = "ok"
        host.apply_table_filter()
        host.apply_filter_calls = 0

        for i in range(500):
            host._set_item_status(f"book_{i:04d}", "ok")
        # В процессе пакета видимость строк обновлена точечно, а полный пересчёт коалесцирован
        self.assertFalse(host.table.isRowHidden(0))
        self.assertFalse(host.table.isRowHidden(499))
        self.assertLessEqual(host.apply_filter_calls, 10)

        host._flush_table_filter_refresh()
        self.assertEqual(host.apply_filter_calls, 1)
        host.deleteLater()

    def test_search_edit_debounce_coalesces_typing(self):
        host = self._make_host(20)
        for ch in ("B", "Bo", "Boo", "Book", "Book 1"):
            host.search_edit.setText(ch)
            host.on_table_filter_changed(ch)
        self.assertEqual(host.apply_filter_calls, 0)
        self.assertTrue(host._table_search_debounce_timer.isActive())
        host._table_search_debounce_timer.stop()
        host.deleteLater()

    def test_apply_table_order_preserves_remaining_items(self):
        host = self._make_host(20)
        subset = [f"book_{i:04d}" for i in range(10, 20)]
        host._apply_table_order(subset, selected_ids=[subset[0]])
        keys = list(host.files_data.keys())
        self.assertEqual(len(keys), 20)
        self.assertEqual(keys[:10], subset)
        self.assertEqual(keys[10:], [f"book_{i:04d}" for i in range(10)])
        host.deleteLater()

    def test_organizer_dialog_hoists_isdir_and_debounces_dest_change(self):
        items = [
            {
                "path": f"/tmp/b{i}.fb2",
                "display_name": f"b{i}.fb2",
                "meta": {"last": "Иванов", "first": "Иван", "mid": "", "series": "", "num": "", "title": f"Книга {i}"},
            }
            for i in range(25)
        ]
        with patch("ui.dialogs.organizer.os.path.isdir", return_value=True) as mock_isdir:
            dlg = OrganizeBooksDialog(None, items, default_dest_dir="/tmp/out")
            # os.path.isdir должен вызываться 1 раз на обновление превью, а не 25 раз
            self.assertEqual(mock_isdir.call_count, 1)
            dlg.ed_dest.setText("/tmp/out2")
            dlg.ed_dest.setText("/tmp/out3")
            QCoreApplication.processEvents()
            self.assertTrue(dlg._dest_debounce_timer.isActive())
            self.assertEqual(mock_isdir.call_count, 1)
            dlg._dest_debounce_timer.stop()
            dlg.close()
            dlg.deleteLater()


if __name__ == "__main__":
    unittest.main()
