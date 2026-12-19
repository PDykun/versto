"""Регрессионные тесты защиты от YAML frontmatter DoS (BLK0-07 / SEC-003)."""

from __future__ import annotations

import os
import tempfile
import time
import unittest

from core.doc_importer import (
    _MAX_FRONTMATTER_BYTES,
    _MAX_YAML_EVENTS,
    _parse_yaml_frontmatter,
    md_to_fb2_bytes,
)


class TestBlk007YamlFrontmatterDos(unittest.TestCase):
    def test_yaml_alias_bomb_rejected_fast_without_oom(self):
        # Классическая 9-уровневая YAML alias-бомба (Billion Laughs)
        bomb_md = (
            "---\n"
            "a: &a [\"lol\", \"lol\", \"lol\", \"lol\", \"lol\", \"lol\", \"lol\", \"lol\", \"lol\"]\n"
            "b: &b [*a, *a, *a, *a, *a, *a, *a, *a, *a]\n"
            "c: &c [*b, *b, *b, *b, *b, *b, *b, *b, *b]\n"
            "d: &d [*c, *c, *c, *c, *c, *c, *c, *c, *c]\n"
            "e: &e [*d, *d, *d, *d, *d, *d, *d, *d, *d]\n"
            "f: &f [*e, *e, *e, *e, *e, *e, *e, *e, *e]\n"
            "g: &g [*f, *f, *f, *f, *f, *f, *f, *f, *f]\n"
            "h: &h [*g, *g, *g, *g, *g, *g, *g, *g, *g]\n"
            "i: &i [*h, *h, *h, *h, *h, *h, *h, *h, *h]\n"
            "title: *i\n"
            "---\n"
            "# Safe Body\n\nHello world.\n"
        )
        t0 = time.monotonic()
        meta, body = _parse_yaml_frontmatter(bomb_md)
        elapsed = time.monotonic() - t0
        self.assertEqual(meta, {})
        self.assertIn("# Safe Body", body)
        self.assertLess(elapsed, 0.5)

    def test_oversized_frontmatter_rejected_without_parsing(self):
        huge_val = "A" * (_MAX_FRONTMATTER_BYTES + 36 * 1024)  # ~100 KiB
        huge_md = f"---\ntitle: {huge_val}\n---\n# Chapter 1\n\nText.\n"
        t0 = time.monotonic()
        meta, body = _parse_yaml_frontmatter(huge_md)
        elapsed = time.monotonic() - t0
        self.assertEqual(meta, {})
        self.assertIn("# Chapter 1", body)
        self.assertLess(elapsed, 0.5)

    def test_excessive_yaml_events_rejected(self):
        # > _MAX_YAML_EVENTS событий, но < 64 KiB
        lines = [f"k{i}: v{i}" for i in range(_MAX_YAML_EVENTS)]
        md = "---\n" + "\n".join(lines) + "\n---\nBody text.\n"
        self.assertLess(len(md.encode("utf-8")), _MAX_FRONTMATTER_BYTES)
        meta, body = _parse_yaml_frontmatter(md)
        self.assertEqual(meta, {})
        self.assertEqual(body, "Body text.\n")

    def test_normal_frontmatter_and_md_import_still_work(self):
        md = (
            "---\n"
            "title: Тестовая книга\n"
            "author: Иван Петров\n"
            "lang: ru\n"
            "---\n"
            "# Глава 1\n\nТекст главы.\n"
        )
        meta, body = _parse_yaml_frontmatter(md)
        self.assertEqual(meta.get("title"), "Тестовая книга")
        self.assertEqual(meta.get("author"), "Иван Петров")
        self.assertIn("Глава 1", body)

        with tempfile.TemporaryDirectory() as tmpdir:
            md_path = os.path.join(tmpdir, "sample.md")
            with open(md_path, "w", encoding="utf-8") as fh:
                fh.write(md)
            fb2_bytes = md_to_fb2_bytes(md_path)
            self.assertIn("Тестовая книга".encode(), fb2_bytes)


if __name__ == "__main__":
    unittest.main()
