"""Регрессионный тест автоосвобождения RUAccent после простоя (BLK1-02 / LEAK-001)."""

from __future__ import annotations

import time
import unittest
from unittest.mock import patch

from core.ai import tts_text


class _FakeRUAccent:
    def process_all(self, text: str) -> str:
        return f"акц+{text}"


class TestBlk102RuaccentIdleRelease(unittest.TestCase):
    def tearDown(self) -> None:
        tts_text.release_ruaccent_instance()

    def test_direct_normalize_schedules_idle_release(self) -> None:
        fake = _FakeRUAccent()
        tts_text.release_ruaccent_instance()
        tts_text._RUACCENT_INSTANCE = fake
        tts_text._RUACCENT_CHECKED = True
        with patch.object(tts_text, "_RUACCENT_IDLE_RELEASE_SEC", 0.08):
            out = tts_text.normalize_russian_text_for_tts("тест", apply_ruaccent=True)
            self.assertEqual(out, "акц+тест")
            self.assertIsNotNone(tts_text._RUACCENT_INSTANCE)
            deadline = time.monotonic() + 1.0
            while tts_text._RUACCENT_INSTANCE is not None and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertIsNone(tts_text._RUACCENT_INSTANCE)


if __name__ == "__main__":
    unittest.main()
