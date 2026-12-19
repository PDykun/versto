"""Offscreen Qt regression tests for BLK3-03 (async XML/typography/cleaner workers & debounce)."""

from __future__ import annotations

import os
import time
import unittest
from unittest import mock

from core.ai.xray import ChapterChunk
from core.config import get_default_app_settings
from core.fb2_processor import FB2_NS


def _make_50_chapter_fb2() -> bytes:
    sections = []
    for i in range(1, 51):
        sections.append(
            f"<section><title><p>Глава {i}</p></title>"
            f"<p>Разорванный абзац главы {i} без точки</p>"
            f"<p>продолжается на следующей строке.</p>"
            f"<p>- Привет, мир {i}...</p></section>"
        )
    xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        f'<FictionBook xmlns="{FB2_NS}">'
        "<description><title-info>"
        "<author><first-name>Иван</first-name><last-name>Тестов</last-name></author>"
        "<book-title>Большая книга</book-title><lang>ru</lang>"
        "</title-info></description>"
        f"<body>{''.join(sections)}</body>"
        "</FictionBook>"
    )
    return xml.encode("utf-8")


def _wait_until(app, predicate, timeout_sec: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    app.processEvents()
    return bool(predicate())


class TestBlk303UiAsync(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])
        cls._fb2_50 = _make_50_chapter_fb2()

    def test_audiobook_dialog_loads_50_chapters_async_and_safe_close(self) -> None:
        from ui.dialogs.audiobook_dialog import AudiobookDialog

        cfg = get_default_app_settings()
        with mock.patch("ui.dialogs.audiobook_dialog.find_ffmpeg_binary", return_value="/usr/bin/ffmpeg"):
            dlg = AudiobookDialog(None, "50ch.fb2", self._fb2_50, app_settings=cfg)
            try:
                # Immediately after init, export button is disabled while chapters load
                self.assertFalse(dlg.btn_start.isEnabled())
                loaded = _wait_until(self._app, lambda: dlg._chapters_worker is None and len(dlg._chapters) == 50)
                self.assertTrue(loaded)
                self.assertEqual(dlg.chapters_list.count(), 50)
                self.assertTrue(dlg.btn_start.isEnabled())
            finally:
                dlg.close()
                dlg.deleteLater()
                self._app.processEvents()

            # Closing immediately while worker is still running must not raise RuntimeError
            dlg_early = AudiobookDialog(None, "50ch.fb2", self._fb2_50, app_settings=cfg)
            dlg_early.close()
            dlg_early.deleteLater()
            self._app.processEvents()

    def test_tts_script_dialog_loads_context_async_and_safe_close(self) -> None:
        from ui.dialogs.tts_script_dialog import TtsScriptDialog

        chapters = [ChapterChunk(index=1, title="Глава 1", text="Текст главы 1.", char_offset=0)]
        dlg = TtsScriptDialog(None, self._fb2_50, chapters, engine="kokoro", lang="ru")
        try:
            self.assertFalse(dlg.btn_analyze.isEnabled())
            loaded = _wait_until(self._app, lambda: dlg._init_worker is None and not dlg._context_loading)
            self.assertTrue(loaded)
            self.assertTrue(dlg.btn_analyze.isEnabled())
            self.assertEqual(len(dlg._fb2_blocks), 50)
        finally:
            dlg.close()
            dlg.deleteLater()
            self._app.processEvents()

        # Closing immediately mid-load must not raise RuntimeError
        dlg_early = TtsScriptDialog(None, self._fb2_50, chapters, engine="kokoro", lang="ru")
        dlg_early.close()
        dlg_early.deleteLater()
        self._app.processEvents()

    def test_inspector_typography_debounce_generation_and_safe_close(self) -> None:
        from ui.dialogs.inspector import BookInspectorDialog

        report = {
            "xml_valid_strict": True,
            "xml_recovered": False,
            "encoding": "utf-8",
            "warnings": [],
            "chapter_count": 50,
            "paragraph_count": 150,
            "footnotes_count": 0,
            "toc": [{"title": f"Глава {i}", "children": []} for i in range(1, 51)],
            "images": [],
        }
        call_count = 0
        from core.fb2.typography import preview_fb2_typography as real_preview

        def spy_preview(xml_bytes, *, options=None, max_samples=60):
            nonlocal call_count
            call_count += 1
            return real_preview(xml_bytes, options=options, max_samples=max_samples)

        with mock.patch("ui.dialogs.inspector_cleaner_typo.preview_fb2_typography", side_effect=spy_preview):
            dlg = BookInspectorDialog(None, "50ch.fb2", report, source_format="FB2", xml_bytes=self._fb2_50)
            try:
                dlg.tabs.setCurrentIndex(4)
                self.assertTrue(_wait_until(self._app, lambda: dlg._typo_worker is None and dlg._typo_preview_result is not None))
                initial_calls = call_count

                # Rapidly toggle checkboxes 3 times within < 200 ms -> debounce collapses into 1 run
                dlg.chk_typo_yo.setChecked(True)
                dlg.chk_typo_ocr.setChecked(False)
                dlg.chk_typo_punct.setChecked(False)
                self._app.processEvents()
                # Immediately after 3 toggles, timer is pending so no extra preview has fired yet
                self.assertEqual(call_count, initial_calls)
                self.assertTrue(
                    _wait_until(
                        self._app,
                        lambda: call_count == initial_calls + 1 and dlg._typo_worker is None,
                        timeout_sec=3.0,
                    )
                )
                self.assertEqual(call_count, initial_calls + 1)
            finally:
                dlg.close()
                dlg.deleteLater()
                self._app.processEvents()

            # Closing mid-preview must not raise RuntimeError
            dlg_early = BookInspectorDialog(None, "50ch.fb2", report, source_format="FB2", xml_bytes=self._fb2_50)
            dlg_early.tabs.setCurrentIndex(4)
            dlg_early.close()
            dlg_early.deleteLater()
            self._app.processEvents()


if __name__ == "__main__":
    unittest.main()
