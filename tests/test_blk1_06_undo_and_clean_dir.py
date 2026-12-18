"""Regression tests for BLK1-06 (LEAK-005, LEAK-010): QUndoStack limit and session clean dir pruning."""

from __future__ import annotations

import os
import tempfile
import unittest

from PyQt6.QtGui import QUndoStack
from PyQt6.QtWidgets import QApplication

import core.fb2.cleaner_io as cleaner_io
from core.undo_commands import UpdateBooksCommand, snapshot_book_state
from ui.controllers.queue_inspector_mixin import QueueInspectorCleanerMixin


def _ensure_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


class TestUndoAndCleanDirLifecycle(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = _ensure_qapp()

    def test_cleanup_stale_session_clean_dirs_removes_dead_pid_and_keeps_live(self) -> None:
        with tempfile.TemporaryDirectory(prefix="versto_clean_parent_") as tmp_root:
            dead_dir = os.path.join(tmp_root, "fbc_clean_999999_dead")
            live_dir = os.path.join(tmp_root, f"fbc_clean_{os.getpid()}_live")
            other_dir = os.path.join(tmp_root, "unrelated_dir")
            os.makedirs(dead_dir)
            os.makedirs(live_dir)
            os.makedirs(other_dir)

            removed = cleaner_io.cleanup_stale_session_clean_dirs(temp_root=tmp_root)
            self.assertEqual(removed, 1)
            self.assertFalse(os.path.exists(dead_dir))
            self.assertTrue(os.path.exists(live_dir))
            self.assertTrue(os.path.exists(other_dir))

    def test_prune_unreferenced_clean_revisions_respects_undo_stack_and_evicts_old(self) -> None:
        prev_dir = cleaner_io._SESSION_CLEAN_DIR
        with tempfile.TemporaryDirectory(prefix="versto_clean_session_") as session_dir:
            cleaner_io._SESSION_CLEAN_DIR = session_dir
            try:

                class _DummyHost(QueueInspectorCleanerMixin):
                    def __init__(self) -> None:
                        self.files_data = {
                            "1": {
                                "meta": {"title": "Book"},
                                "cleaned_xml_path": "",
                                "content_modified": False,
                            }
                        }
                        self.undo_stack = QUndoStack()
                        self.undo_stack.setUndoLimit(2)
                        self.undo_stack.indexChanged.connect(self._prune_unused_clean_revisions)

                    def _apply_book_snapshots(self, pairs) -> None:
                        for iid, snap in pairs:
                            self.files_data[iid]["cleaned_xml_path"] = str(snap.get("cleaned_xml_path") or "")
                            self.files_data[iid]["content_modified"] = bool(snap.get("content_modified", False))

                host = _DummyHost()

                # 3 consecutive cleans with undo limit 2:
                # cmd1: "" -> rev1
                # cmd2: rev1 -> rev2
                # cmd3: rev2 -> rev3 (evicts cmd1; cmd2 still references rev1 in 'before'!)
                # cmd4: rev3 -> rev4 (evicts cmd2; rev1 is no longer referenced anywhere -> pruned!)
                paths = []
                for rev in range(1, 5):
                    p = cleaner_io.write_session_cleaned_fb2(
                        f"<FictionBook><p>rev{rev}</p></FictionBook>".encode(),
                        item_id="1",
                        revision=rev,
                    )
                    paths.append(p)
                    before = snapshot_book_state(host.files_data["1"])
                    after = dict(before)
                    after["cleaned_xml_path"] = p
                    after["content_modified"] = True
                    host.undo_stack.push(
                        UpdateBooksCommand(host, [{"item_id": "1", "before": before, "after": after}], f"clean {rev}")
                    )

                # rev1 was evicted from undo_stack (limit=2 holds cmd3 [rev2->rev3] and cmd4 [rev3->rev4])
                self.assertFalse(os.path.exists(paths[0]))
                # rev2, rev3, rev4 are still referenced by active undo commands / files_data
                self.assertTrue(os.path.exists(paths[1]))
                self.assertTrue(os.path.exists(paths[2]))
                self.assertTrue(os.path.exists(paths[3]))

                # Undo 2 steps back to rev2 still works and file exists!
                host.undo_stack.undo()
                self.assertEqual(host.files_data["1"]["cleaned_xml_path"], paths[2])
                host.undo_stack.undo()
                self.assertEqual(host.files_data["1"]["cleaned_xml_path"], paths[1])
                self.assertTrue(os.path.isfile(host.files_data["1"]["cleaned_xml_path"]))
            finally:
                cleaner_io._SESSION_CLEAN_DIR = prev_dir

    def test_main_window_sets_undo_limit_50(self) -> None:
        with open("versto.py", encoding="utf-8") as fh:
            src = fh.read()
        self.assertIn("self.undo_stack.setUndoLimit(50)", src)


if __name__ == "__main__":
    unittest.main()
