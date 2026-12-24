import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QPushButton, QTreeWidget

from core.online_libraries import MEDIA_TYPE_TEXT, PROVIDER_LITRES, LibrarySourceConfig, RemoteBook
from ui.controllers.online_library_view import OnlineLibraryViewMixin


class _FakeOnlineHost(OnlineLibraryViewMixin):
    def __init__(self, books):
        self._closing = False
        self.app_settings = {}
        self._active_library_source_id = "src1"
        self._source = LibrarySourceConfig(
            source_id="src1",
            name="LitRes",
            provider_type=PROVIDER_LITRES,
            include_media_types=(MEDIA_TYPE_TEXT,),
        )
        self._online_books_by_rid = {b.remote_id: b for b in books}
        self._online_checked_rids = set()
        self.online_lib_tree = QTreeWidget()
        self.online_lib_select_undownloaded_btn = QPushButton()
        self.online_lib_export_html_btn = QPushButton()
        self.online_lib_download_sel_btn = QPushButton()
        self.online_lib_add_conv_btn = QPushButton()
        self.online_lib_send_reader_btn = QPushButton()
        self.online_lib_delete_books_btn = QPushButton()
        self.online_lib_clear_checks_btn = QPushButton()
        self.views = SimpleNamespace(
            library=SimpleNamespace(
                online_lib_tree=self.online_lib_tree,
                online_lib_select_undownloaded_btn=self.online_lib_select_undownloaded_btn,
                online_lib_export_html_btn=self.online_lib_export_html_btn,
                online_lib_download_sel_btn=self.online_lib_download_sel_btn,
                online_lib_add_conv_btn=self.online_lib_add_conv_btn,
                online_lib_send_reader_btn=self.online_lib_send_reader_btn,
                online_lib_delete_books_btn=self.online_lib_delete_books_btn,
                online_lib_clear_checks_btn=self.online_lib_clear_checks_btn,
            )
        )
        self.refresh_calls = 0

    def _ensure_online_library_state(self):
        pass

    def _is_online_library_busy(self):
        return False

    def _get_online_source_by_id(self, sid):
        return self._source if sid == "src1" else None

    def _refresh_online_books_view(self, *, select_remote_id=None):
        self.refresh_calls += 1


class TestOnlineLibraryPerformance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication([])

    def test_search_debounce_coalesces_rapid_keystrokes(self):
        host = _FakeOnlineHost([])
        for _ in range(10):
            host._schedule_online_books_search_refresh(220)
        self.assertEqual(host.refresh_calls, 0)
        self.assertTrue(host._online_search_debounce_timer.isActive())
        host._online_search_debounce_timer.stop()

    def test_update_selection_buttons_uses_cached_undownloaded_count(self):
        books = [
            RemoteBook(
                source_id="src1",
                remote_id=f"b{i}",
                title=f"Book {i}",
                authors=("Author",),
                media_type=MEDIA_TYPE_TEXT,
                available_formats=("fb2",),
            )
            for i in range(25)
        ]
        host = _FakeOnlineHost(books)
        with patch(
            "ui.controllers.online_library_view.filter_undownloaded_books",
            wraps=__import__("core.online_libraries.services", fromlist=["filter_undownloaded_books"]).filter_undownloaded_books,
        ) as mock_filter:
            # First call computes & caches
            host._update_online_selection_buttons()
            self.assertEqual(mock_filter.call_count, 1)
            self.assertTrue(host.online_lib_select_undownloaded_btn.isEnabled())
            self.assertTrue(host.online_lib_export_html_btn.isEnabled())

            # Repeated selection updates with no selection must reuse cache (0 extra scans)
            for _ in range(10):
                host._update_online_selection_buttons()
            self.assertEqual(mock_filter.call_count, 1)

            # Cache invalidation triggers recompute once
            host._invalidate_online_undownloaded_cache()
            host._update_online_selection_buttons()
            self.assertEqual(mock_filter.call_count, 2)


if __name__ == "__main__":
    unittest.main()
