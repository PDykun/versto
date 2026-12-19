"""Регрессионные тесты BLK1-06: явное закрытие PIL.Image._ai_bg_image в CoverStudioDialog."""

from __future__ import annotations

import io
import os
import unittest
from unittest.mock import MagicMock

from PIL import Image

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QDialog

_APP = QApplication.instance() or QApplication([])


def _make_png_bytes(color=(30, 90, 140)) -> bytes:
    img = Image.new("RGB", (64, 96), color=color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    img.close()
    return buf.getvalue()


class _TrackedImage:
    """Обёртка-шпион для проверки вызова .close() на PIL Image."""

    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


class TestBlk106CoverStudioPilClose(unittest.TestCase):
    def test_on_ai_generated_closes_previous_image(self) -> None:
        from ui.dialogs.cover_studio import CoverStudioDialog

        dlg = CoverStudioDialog(None, book_data={"title": "Test"})
        old_img = _TrackedImage()
        dlg._ai_bg_image = old_img  # type: ignore[assignment]

        dlg._on_ai_generated(_make_png_bytes((200, 100, 50)), "cache_key_1", False, "")

        self.assertTrue(old_img.closed, "Previous _ai_bg_image must be closed on replacement")
        self.assertIsNotNone(dlg._ai_bg_image)

        dlg.reject()
        self.assertIsNone(dlg._ai_bg_image)
        dlg.deleteLater()
        _APP.processEvents()

    def test_on_clear_ai_background_closes_image(self) -> None:
        from ui.dialogs.cover_studio import CoverStudioDialog

        dlg = CoverStudioDialog(None, book_data={"title": "Test"})
        tracked = _TrackedImage()
        dlg._ai_bg_image = tracked  # type: ignore[assignment]

        dlg._on_clear_ai_background()

        self.assertTrue(tracked.closed, "_on_clear_ai_background must close _ai_bg_image")
        self.assertIsNone(dlg._ai_bg_image)
        dlg.reject()
        dlg.deleteLater()
        _APP.processEvents()

    def test_done_accepted_renders_before_closing_ai_bg_image(self) -> None:
        from ui.dialogs.cover_studio import CoverStudioDialog

        dlg = CoverStudioDialog(None, book_data={"title": "Test"})
        real_img = Image.new("RGB", (64, 96), color=(10, 40, 80))
        close_spy = MagicMock(wraps=real_img.close)
        real_img.close = close_spy  # type: ignore[method-assign]
        dlg._ai_bg_image = real_img
        dlg._rendered_bytes = b""
        dlg._rendered_spec = None

        dlg.done(int(QDialog.DialogCode.Accepted))

        close_spy.assert_called_once()
        self.assertIsNone(dlg._ai_bg_image)
        raw, mime = dlg.get_rendered_cover()
        self.assertTrue(len(raw) > 0)
        self.assertTrue(mime.startswith("image/"))
        dlg.deleteLater()
        _APP.processEvents()


if __name__ == "__main__":
    unittest.main()
