"""Регрессионные тесты BLK1-05: устранение циклических ссылок и утечки памяти в MetadataLookupDialog."""

from __future__ import annotations

import gc
import io
import os
import unittest
import weakref

from PIL import Image

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QDialog

_APP = QApplication.instance() or QApplication([])


def _make_jpeg_bytes(color=(120, 80, 200)) -> bytes:
    img = Image.new("RGB", (120, 180), color=color)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


class TestBlk105MetadataLookupLeak(unittest.TestCase):
    def _sample_covers(self) -> list[dict]:
        raw = _make_jpeg_bytes()
        return [
            {"provider": "fantlab", "bytes": raw, "mime": "image/jpeg", "width": 120, "height": 180},
            {"provider": "litres", "bytes": raw, "mime": "image/jpeg", "width": 120, "height": 180},
        ]

    def test_cover_cards_use_signal_and_dialog_is_garbage_collected(self) -> None:
        from ui.dialogs.metadata_lookup import MetadataLookupDialog, _CoverChoiceCard

        dlg = MetadataLookupDialog(None, current_meta={}, app_settings={})
        dlg._on_covers_loaded(self._sample_covers())
        self.assertEqual(len(dlg._cover_cards), 2)
        self.assertTrue(all(isinstance(c, _CoverChoiceCard) for c in dlg._cover_cards))
        # Проверяем, что клик через сигнал выбирает карточку
        dlg._cover_cards[1].clicked.emit(1)
        self.assertEqual(dlg._selected_cover_idx, 1)

        dlg.reject()
        self.assertEqual(dlg._loaded_covers, [])
        self.assertEqual(dlg._cover_cards, [])
        self.assertIsNone(dlg.get_selected_cover())

        ref = weakref.ref(dlg)
        dlg.deleteLater()
        del dlg
        _APP.processEvents()
        gc.collect()
        _APP.processEvents()
        gc.collect()
        self.assertIsNone(ref(), "MetadataLookupDialog must not be retained by cyclic card closures")

    def test_selected_cover_is_preserved_after_accept_while_ui_is_cleared(self) -> None:
        from ui.dialogs.metadata_lookup import MetadataLookupDialog

        dlg = MetadataLookupDialog(None, current_meta={}, app_settings={})
        dlg._on_covers_loaded(self._sample_covers())
        dlg._cover_cards[0].clicked.emit(0)
        dlg.done(int(QDialog.DialogCode.Accepted))

        self.assertEqual(dlg._loaded_covers, [])
        self.assertEqual(dlg._cover_cards, [])
        res = dlg.get_selected_cover()
        self.assertIsNotNone(res)
        cov_bytes, cov_mime = res
        self.assertTrue(len(cov_bytes) > 0)
        self.assertTrue(cov_mime.startswith("image/"))
        dlg.deleteLater()
        _APP.processEvents()


if __name__ == "__main__":
    unittest.main()
