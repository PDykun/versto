"""Прямые unit-тесты миксинов reMarkable и обратной синхронизации ридера."""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from core.mtp import MtpBookItem, MtpCancelledError, MtpEntry
from core.reader_catalog import READER_FOLDER_TRASH
from ui.controllers.reader_remarkable_mixin import ReaderRemarkableMixin
from ui.controllers.reader_reverse_sync_mixin import ReaderReverseSyncMixin


class _SyncSignal:
    def __init__(self):
        self._callbacks = []

    def connect(self, cb):
        self._callbacks.append(cb)

    def emit(self, *args):
        for cb in list(self._callbacks):
            cb(*args)


class _SyncWorker:
    """Детерминированный синхронный заменитель BackgroundTaskWorker для unit-тестов."""

    def __init__(self, fn, parent=None):
        self._fn = fn
        self.parent = parent
        self.finished_task = _SyncSignal()
        self.finished = _SyncSignal()

    def start(self):
        try:
            res = self._fn()
            err = None
        except Exception as exc:
            res = None
            err = exc
        self.finished_task.emit(res, err)
        self.finished.emit()

    def deleteLater(self):
        pass


class _FakeRemarkableHost(ReaderRemarkableMixin):
    def __init__(self, *, reader=None, caps=None, books=None, folders=None, selected_books=None, folder_key=""):
        self._reader = reader
        self._caps = caps or SimpleNamespace(requires_ui_reload=True, has_trash=True, can_delete_books=True)
        self._reader_books = list(books or [])
        self._reader_folders = list(folders or [])
        self._selected_books = list(selected_books or [])
        self._reader_selected_folder_key = folder_key
        self._reader_op_worker = None
        self._reader_op_cancel = None
        self._closing = False
        self.app_settings = {"remarkable_ssh_host": "10.11.99.1"}
        self.views = SimpleNamespace(reader=SimpleNamespace(lbl_reader_status=MagicMock()))
        self.busy_calls: list[bool] = []
        self.toasts: list[tuple[str, str]] = []
        self.filter_calls = 0
        self.refresh_calls = 0
        self.tree_populated = 0
        self.table_populated = 0
        self.highlights_refreshed = 0
        self._reader_book_match_keys: set[str] = set()

    def _is_reader_op_running(self):
        return self._reader_op_worker is not None

    def _get_active_reader(self):
        return self._reader

    def _get_active_reader_capabilities(self):
        return self._caps

    def _get_selected_reader_books(self):
        return self._selected_books

    def _set_reader_busy(self, flag: bool):
        self.busy_calls.append(flag)

    def apply_reader_filter(self):
        self.filter_calls += 1

    def refresh_reader_books(self, force=False):
        self.refresh_calls += 1

    def show_toast(self, msg, kind="info"):
        self.toasts.append((msg, kind))

    def _populate_reader_folder_tree(self, _books, _folders):
        self.tree_populated += 1

    def _populate_reader_table(self, _books):
        self.table_populated += 1

    def _refresh_reader_highlights_everywhere(self):
        self.highlights_refreshed += 1


class _FakeReverseSyncHost(ReaderReverseSyncMixin):
    def __init__(self, *, reader=None, caps=None):
        self._reader = reader
        self._caps = caps or SimpleNamespace(can_pull_reading_state=True)
        self._reader_op_worker = None
        self._reader_op_cancel = None
        self._closing = False
        self.app_settings = {"reverse_sync_conflict_policy": "newest"}
        self.views = SimpleNamespace(reader=SimpleNamespace(lbl_reader_status=MagicMock()))
        self._store = MagicMock()
        self._lib_index = MagicMock()
        self.busy_calls: list[bool] = []
        self.toasts: list[tuple[str, str]] = []
        self.filter_calls = 0
        self.lib_refreshed = 0
        self.online_refreshed = 0

    def _is_reader_op_running(self):
        return self._reader_op_worker is not None

    def _get_active_reader(self):
        return self._reader

    def _get_active_reader_capabilities(self):
        return self._caps

    def _get_user_state_store(self):
        return self._store

    def _set_reader_busy(self, flag: bool):
        self.busy_calls.append(flag)

    def apply_reader_filter(self):
        self.filter_calls += 1

    def show_toast(self, msg, kind="info"):
        self.toasts.append((msg, kind))

    def _refresh_library_reader_highlights(self):
        self.lib_refreshed += 1

    def _refresh_online_library_reader_highlights(self):
        self.online_refreshed += 1


def _make_book(oid: str, parent_id: str = "trash", name: str = "book.epub") -> MtpBookItem:
    entry = MtpEntry(object_id=oid, parent_id=parent_id, storage_id="s1", name=name, path=name, is_dir=False)
    return MtpBookItem(entry=entry, match_key=f"mk:{oid}")


def _pass_default(_name, default):
    return default


class TestReaderRemarkableMixin(unittest.TestCase):
    def test_restart_remarkable_ui_guards_success_and_error(self):
        reader = SimpleNamespace(kind="remarkable", name="reMarkable 2")
        host = _FakeRemarkableHost(reader=reader)

        with patch("ui.controllers.reader_remarkable_mixin._rc_attr", side_effect=_pass_default):
            # User declines confirmation -> False
            with patch("ui.controllers.reader_remarkable_mixin.show_themed_confirm", return_value=False):
                self.assertFalse(host.restart_remarkable_ui())

            # Success path
            with (
                patch("ui.controllers.reader_remarkable_mixin.show_themed_confirm", return_value=True),
                patch("ui.controllers.reader_remarkable_mixin.BackgroundTaskWorker", _SyncWorker),
                patch("ui.controllers.reader_remarkable_mixin.restart_remarkable_xochitl_ssh", return_value=True) as mock_ssh,
            ):
                self.assertTrue(host.restart_remarkable_ui())
            mock_ssh.assert_called_once()
            self.assertEqual(host.busy_calls, [True, False])
            self.assertEqual(host.toasts[-1][1], "success")

            # Error path
            with (
                patch("ui.controllers.reader_remarkable_mixin.show_themed_confirm", return_value=True),
                patch("ui.controllers.reader_remarkable_mixin.BackgroundTaskWorker", _SyncWorker),
                patch("ui.controllers.reader_remarkable_mixin.restart_remarkable_xochitl_ssh", side_effect=RuntimeError("ssh down")),
                patch("ui.controllers.reader_remarkable_mixin.show_themed_message") as mock_msg,
            ):
                self.assertTrue(host.restart_remarkable_ui())
            mock_msg.assert_called_once()

    def test_collect_and_empty_reader_trash(self):
        reader = SimpleNamespace(kind="remarkable", name="reMarkable 2")
        b_trash = _make_book("id1", parent_id="trash")
        b_root = _make_book("id2", parent_id="")
        f_trash = MtpEntry(object_id="fld1", parent_id="trash", storage_id="s1", name="Old", path="Old", is_dir=True)
        host = _FakeRemarkableHost(reader=reader, books=[b_trash, b_root], folders=[f_trash])

        self.assertEqual(host._collect_reader_trash_item_ids(), ["id1", "fld1"])

        with patch("ui.controllers.reader_remarkable_mixin._rc_attr", side_effect=_pass_default):
            with (
                patch("ui.controllers.reader_remarkable_mixin.show_themed_confirm", return_value=True),
                patch("ui.controllers.reader_remarkable_mixin.BackgroundTaskWorker", _SyncWorker),
                patch("ui.controllers.reader_remarkable_mixin.delete_remarkable_items_ssh", return_value=["id1", "fld1"]) as mock_del,
            ):
                self.assertTrue(host.empty_reader_trash())
            mock_del.assert_called_once()
            self.assertEqual(host.refresh_calls, 1)
            self.assertEqual(host.toasts[-1][1], "success")

            # Cancellation path
            with (
                patch("ui.controllers.reader_remarkable_mixin.show_themed_confirm", return_value=True),
                patch("ui.controllers.reader_remarkable_mixin.BackgroundTaskWorker", _SyncWorker),
                patch("ui.controllers.reader_remarkable_mixin.delete_remarkable_items_ssh", side_effect=MtpCancelledError("stop")),
            ):
                self.assertTrue(host.empty_reader_trash())
            self.assertEqual(host.refresh_calls, 1)

    def test_restore_selected_reader_books(self):
        reader = SimpleNamespace(kind="remarkable", name="reMarkable 2")
        b1 = _make_book("id1", parent_id="trash", name="A.epub")
        b2 = _make_book("id2", parent_id="trash", name="B.epub")
        host = _FakeRemarkableHost(
            reader=reader,
            books=[b1, b2],
            selected_books=[b1],
            folder_key=READER_FOLDER_TRASH,
        )

        with (
            patch("ui.controllers.reader_remarkable_mixin._rc_attr", side_effect=_pass_default),
            patch("ui.controllers.reader_remarkable_mixin.BackgroundTaskWorker", _SyncWorker),
            patch("ui.controllers.reader_remarkable_mixin.restore_remarkable_items_ssh", return_value=["id1"]),
        ):
            host.restore_selected_reader_books()

        self.assertEqual(host._reader_books[0].entry.parent_id, "")
        self.assertEqual(host._reader_books[1].entry.parent_id, "trash")
        self.assertEqual(host.tree_populated, 1)
        self.assertEqual(host.table_populated, 1)
        self.assertEqual(host.highlights_refreshed, 1)
        self.assertEqual(host.toasts[-1][1], "success")


class TestReaderReverseSyncMixin(unittest.TestCase):
    def test_pull_reader_reading_state_usb_and_apply_plan(self):
        reader = SimpleNamespace(kind="usb", name="Kobo Clara", path="/mnt/kobo", mount_path="/mnt/kobo", device_id="k1")
        host = _FakeReverseSyncHost(reader=reader)
        fake_plan = SimpleNamespace(updates=[SimpleNamespace(external_id="ext1")])
        fake_res = SimpleNamespace(books_updated=1, highlights_inserted=3)

        with (
            patch("ui.controllers.reader_reverse_sync_mixin._rc_attr", side_effect=_pass_default),
            patch("ui.controllers.reader_reverse_sync_mixin.BackgroundTaskWorker", _SyncWorker),
            patch("ui.controllers.reader_reverse_sync_mixin.read_folder_reading_state", return_value=["snap"]) as mock_read,
            patch("ui.controllers.reader_reverse_sync_mixin.build_combined_reverse_sync_plan", return_value=fake_plan),
            patch("ui.controllers.reader_reverse_sync_mixin.ReverseSyncDialog.open_modal", return_value=["ext1"]),
            patch("ui.controllers.reader_reverse_sync_mixin.apply_reverse_sync_plan", return_value=fake_res) as mock_apply,
        ):
            self.assertTrue(host.pull_reader_reading_state())

        mock_read.assert_called_once()
        mock_apply.assert_called_once()
        self.assertEqual(host.lib_refreshed, 1)
        self.assertEqual(host.online_refreshed, 1)
        self.assertEqual(host.toasts[-1][1], "success")

    def test_pull_reader_reading_state_remarkable_up_to_date_and_errors(self):
        reader = SimpleNamespace(kind="remarkable", name="reMarkable 2", path="", mount_path="", device_id="rm1")
        host = _FakeReverseSyncHost(reader=reader)
        empty_plan = SimpleNamespace(updates=[])

        with patch("ui.controllers.reader_reverse_sync_mixin._rc_attr", side_effect=_pass_default):
            with (
                patch("ui.controllers.reader_reverse_sync_mixin.BackgroundTaskWorker", _SyncWorker),
                patch("ui.controllers.reader_reverse_sync_mixin.read_remarkable_ssh_reading_state", return_value="snap") as mock_rm,
                patch("ui.controllers.reader_reverse_sync_mixin.build_reverse_sync_plan", return_value=empty_plan),
            ):
                self.assertTrue(host.pull_reader_reading_state())
            mock_rm.assert_called_once()
            self.assertEqual(host.toasts[-1][1], "info")

            # FileNotFoundError -> unsupported info dialog
            with (
                patch("ui.controllers.reader_reverse_sync_mixin.BackgroundTaskWorker", _SyncWorker),
                patch("ui.controllers.reader_reverse_sync_mixin.read_remarkable_ssh_reading_state", side_effect=FileNotFoundError("no db")),
                patch("ui.controllers.reader_reverse_sync_mixin.show_themed_message") as mock_msg,
            ):
                self.assertTrue(host.pull_reader_reading_state())
            self.assertEqual(mock_msg.call_args.args[3], "info")

    def test_open_book_highlights_dialog(self):
        host = _FakeReverseSyncHost()
        with patch("ui.controllers.reader_reverse_sync_mixin.BookHighlightsDialog.open_modal") as mock_dlg:
            host.open_book_highlights_dialog("", title="Empty")
            mock_dlg.assert_not_called()

            host.open_book_highlights_dialog("book_key_1", title="Dune", author="Herbert")
            mock_dlg.assert_called_once_with(
                host._store,
                "book_key_1",
                title="Dune",
                author="Herbert",
                parent=None,
            )


if __name__ == "__main__":
    unittest.main()
