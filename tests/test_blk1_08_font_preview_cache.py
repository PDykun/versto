"""Регрессионные тесты BLK1-08: LRU-кеш шрифтов, pinned-пути и выгрузка из QFontDatabase."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PyQt6.QtCore import QStringListModel
from PyQt6.QtWidgets import QApplication

import ui.dialogs  # noqa: F401
import ui.widgets.font_preview as fp


class _DummyRawFont:
    def __init__(self, *_args, **_kwargs):
        pass

    def isValid(self) -> bool:
        return False


class TestBlk108FontPreviewCache(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        fp._FONT_PREVIEW_FILE_CACHE.clear()
        fp.set_pinned_font_paths(set())

    def tearDown(self):
        fp._FONT_PREVIEW_FILE_CACHE.clear()
        fp.set_pinned_font_paths(set())

    def test_lru_eviction_unloads_non_pinned_and_keeps_pinned_fonts(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = []
            for i in range(150):
                p = Path(tmp) / f"font_{i:03d}.ttf"
                p.write_bytes(b"fake-font-data")
                paths.append(str(p))

            pinned = {paths[0], paths[1]}
            fp.set_pinned_font_paths(pinned)

            next_id = {"v": 100}
            removed_ids: list[int] = []

            def _add_font(_path):
                val = next_id["v"]
                next_id["v"] += 1
                return val

            def _remove_font(fid):
                removed_ids.append(fid)
                return True

            with (
                patch.object(fp.QFontDatabase, "addApplicationFont", side_effect=_add_font),
                patch.object(fp.QFontDatabase, "applicationFontFamilies", return_value=["FakeFont"]),
                patch.object(fp.QFontDatabase, "removeApplicationFont", side_effect=_remove_font),
                patch.object(fp, "QRawFont", _DummyRawFont),
            ):
                loaded = [fp.load_font_preview_info(p) for p in paths]

            self.assertEqual(len(fp._FONT_PREVIEW_FILE_CACHE), fp.MAX_CACHED_FONTS)
            self.assertEqual(len(removed_ids), 150 - fp.MAX_CACHED_FONTS)

            pinned_ids = {loaded[0]["font_id"], loaded[1]["font_id"]}
            self.assertTrue(pinned_ids.isdisjoint(removed_ids))
            cached_paths = {k[0] for k in fp._FONT_PREVIEW_FILE_CACHE}
            for p in pinned:
                self.assertIn(os.path.abspath(p), cached_paths)

    def test_mtime_update_unloads_previous_font_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "mutable.ttf"
            p.write_bytes(b"v1")

            ids = iter([501, 502])
            removed_ids: list[int] = []

            with (
                patch.object(fp.QFontDatabase, "addApplicationFont", side_effect=lambda _p: next(ids)),
                patch.object(fp.QFontDatabase, "applicationFontFamilies", return_value=["Mutable"]),
                patch.object(fp.QFontDatabase, "removeApplicationFont", side_effect=removed_ids.append),
                patch.object(fp, "QRawFont", _DummyRawFont),
            ):
                first = fp.load_font_preview_info(str(p))
                p.write_bytes(b"v2-longer-content")
                second = fp.load_font_preview_info(str(p))

            self.assertEqual(first["font_id"], 501)
            self.assertEqual(second["font_id"], 502)
            self.assertEqual(removed_ids, [501])
            self.assertEqual(len(fp._FONT_PREVIEW_FILE_CACHE), 1)

    def test_delegate_font_cache_bounded_and_cleared_on_destroy(self):
        model = QStringListModel([f"Font_{i}" for i in range(300)])
        delegate = fp.FontPreviewDelegate(
            lambda key, _text: {"family": "Arial", "style_name": "", "weight": 400, "italic": False}
        )
        cache_ref = delegate._font_cache
        for row in range(300):
            delegate._resolve_entry(model.index(row, 0), 13)
        self.assertEqual(len(cache_ref), fp.MAX_DELEGATE_FONT_CACHE)

        delegate.deleteLater()
        self.app.sendPostedEvents(None, fp.QEvent.Type.DeferredDelete)
        self.app.processEvents()
        self.assertEqual(len(cache_ref), 0)


if __name__ == "__main__":
    unittest.main()
