"""Прямые unit-тесты шаблонов и вёрстки Cover Studio (core/cover_studio_templates.py)."""

from __future__ import annotations

import unittest

from PIL import Image, ImageDraw

from core.cover_studio_models import (
    _CANVAS_H,
    _CANVAS_W,
    CoverMetadata,
    CoverPalette,
    CoverSpec,
)
from core.cover_studio_templates import (
    _TEMPLATE_RENDERERS,
    _break_long_word,
    _format_series_label,
    _load_font,
    _truncate_last_line,
    fit_text_block,
    wrap_text,
)


class TestCoverStudioTemplates(unittest.TestCase):
    def setUp(self):
        self.img = Image.new("RGB", (_CANVAS_W, _CANVAS_H), "#F7F3EA")
        self.draw = ImageDraw.Draw(self.img)
        self.font = _load_font(None, 32)

    def test_wrap_text_avoids_orphan_prepositions_and_breaks_long_words(self):
        self.assertEqual(wrap_text(self.draw, "   ", self.font, 300), [])
        long_chunks = _break_long_word(self.draw, "А" * 40, self.font, 100)
        self.assertGreater(len(long_chunks), 1)

        # Short Russian preposition 'в' should not hang alone at end of a line when avoidable
        lines = wrap_text(self.draw, "Путешествие в таинственный мир", self.font, 220)
        self.assertGreaterEqual(len(lines), 1)
        for line in lines[:-1]:
            self.assertNotEqual(line.split()[-1].lower(), "в")

    def test_fit_text_block_scales_and_truncates_overflow(self):
        _f, empty_lines, _step = fit_text_block(
            self.draw, "", None, max_width=400, max_height=200, max_size=48, min_size=24
        )
        self.assertEqual(empty_lines, [])

        very_long = "Очень длинное название книги " * 25
        _f2, lines, _step2 = fit_text_block(
            self.draw, very_long, None, max_width=320, max_height=120, max_size=44, min_size=24, max_lines=3
        )
        self.assertLessEqual(len(lines), 3)
        self.assertTrue(lines[-1].endswith("…"))

        trunc = _truncate_last_line(self.draw, "Сверхдлинная строка для обрезки", self.font, 120)
        self.assertTrue(trunc.endswith("…"))

    def test_format_series_label(self):
        meta = CoverMetadata(title="Книга", author="Автор", series="Хроники", series_number="3")
        self.assertEqual(_format_series_label(meta, CoverSpec(show_series=True, show_series_number=True)), "Хроники · № 3")
        self.assertEqual(_format_series_label(meta, CoverSpec(show_series=True, show_series_number=False)), "Хроники")
        self.assertEqual(_format_series_label(meta, CoverSpec(show_series=False, show_series_number=True)), "")

    def test_all_builtin_template_renderers_produce_non_blank_canvas(self):
        meta = CoverMetadata(
            title="Трудно быть богом",
            author="Аркадий и Борис Стругацкие",
            series="Мир Полудня",
            series_number="4",
            genre="Научная фантастика",
            subtitle="Полное издание",
        )
        pal = CoverPalette(
            id="test",
            name_ru="Тест",
            name_en="Test",
            bg="#F5F0E6",
            fg="#1D1A16",
            accent="#8C3B2B",
            badge_bg="#8C3B2B",
            badge_fg="#FFFFFF",
        )
        spec = CoverSpec(
            show_author=True,
            show_series=True,
            show_series_number=True,
            show_genre_badge=True,
            custom_subtitle="Юбилейная серия",
        )

        self.assertEqual(
            set(_TEMPLATE_RENDERERS.keys()),
            {"classic_serif", "eink_minimal", "series_edition", "modern_band", "chronicle", "illustrated_poster"},
        )
        for name, renderer in _TEMPLATE_RENDERERS.items():
            with self.subTest(template=name):
                canvas = Image.new("RGB", (_CANVAS_W, _CANVAS_H), pal.bg)
                draw = ImageDraw.Draw(canvas)
                renderer(canvas, draw, meta, spec, pal, None, None)
                # Ensure renderer actually drew pixels differing from background
                colors = canvas.getcolors(maxcolors=256)
                self.assertTrue(colors is None or len(colors) > 1, f"Template {name} left canvas blank")


if __name__ == "__main__":
    unittest.main()
