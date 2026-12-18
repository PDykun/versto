import copy
import time
import unittest
from unittest.mock import patch

import core.fb2.cleaner_engine as cleaner_engine
import core.fb2.converter as fb2_converter
import core.web_article as web_article


def _make_url(scheme: str, host: str, path: str = "/") -> str:
    return f"{scheme}://{host}{path}"


class TestBlk307HotpathPerf(unittest.TestCase):
    def test_patch_html_title_elements_uses_module_level_regexes_and_preserves_output(self):
        self.assertTrue(hasattr(fb2_converter, "_BODY_TITLE_HEADER_RE"))
        self.assertTrue(hasattr(fb2_converter, "_HTML_TAG_STRIP_RE"))
        self.assertTrue(hasattr(fb2_converter, "_HTML_LINE_BREAK_TAG_RE"))

        html_two = (
            '<p class="body-title-header">Author Name</p>'
            '<p class="body-title-header">Book Title</p>'
        )
        out_two = fb2_converter.patch_html_title_elements(html_two, "color: gray;", "color: black;")
        self.assertIn('class="body-title-header book-author"', out_two)
        self.assertIn('class="body-title-header book-title"', out_two)

        html_one = '<h1 class="body-title-header">Author Line<br/>Title Line</h1>'
        out_one = fb2_converter.patch_html_title_elements(html_one, "color: gray;", "color: black;")
        self.assertIn('<span class="book-author" style="display: block; color: gray;">Author Line</span>', out_one)
        self.assertIn('<span class="book-title" style="display: block; color: black;">Title Line</span>', out_one)

    def test_filter_effective_paths_equivalence_and_speed_on_2000_paths(self):
        paths = []
        for sec in range(400):
            if sec % 5 == 0:
                paths.append((1, sec))
                for para in range(4):
                    paths.append((1, sec, para))
            else:
                for para in range(5):
                    paths.append((1, sec, para))
        self.assertGreaterEqual(len(paths), 2000)

        # Reference O(M^2) on a representative subset
        subset = paths[:250]
        expected_subset = sorted(
            p for p in subset if not any(cleaner_engine._is_prefix_path(o, p) for o in subset)
        )
        self.assertEqual(cleaner_engine._filter_effective_paths(subset), expected_subset)

        t0 = time.perf_counter()
        result = cleaner_engine._filter_effective_paths(paths)
        elapsed = time.perf_counter() - t0
        self.assertLess(elapsed, 0.5)
        # Every parent (1, sec) where sec % 5 == 0 must exclude its children (1, sec, para)
        result_set = set(result)
        self.assertIn((1, 0), result_set)
        self.assertNotIn((1, 0, 0), result_set)
        self.assertIn((1, 1, 0), result_set)

    def test_extract_web_article_deepcopy_at_most_once_and_metadata_preserves_dom(self):
        article_html = (
            "<!doctype html><html lang='ru'><head>"
            "<title>Test Article — Example Site</title>"
            "<meta name='author' content='Ivan Ivanov'/>"
            "<meta property='og:site_name' content='Example Site'/>"
            "<meta name='description' content='Short article summary for testing.'/>"
            "</head><body><article>"
            "<h1>Test Article</h1>"
            "<p>" + ("Это достаточно длинный абзац статьи для корректного извлечения trafilatura. " * 6) + "</p>"
            "<p>" + ("Второй содержательный абзац с дополнительными подробностями о теме материала. " * 6) + "</p>"
            "</article></body></html>"
        )
        url = _make_url("https", "example.com", "/post/1")

        # Verify trafilatura.extract_metadata does not mutate the lxml DOM
        tree = web_article._parse_html_tree(article_html)
        self.assertIsNotNone(tree)
        import trafilatura
        from lxml import html as lxml_html

        before_bytes = lxml_html.tostring(tree, encoding="utf-8")
        meta = trafilatura.extract_metadata(tree, default_url=url)
        after_bytes = lxml_html.tostring(tree, encoding="utf-8")
        self.assertEqual(before_bytes, after_bytes)
        self.assertIsNotNone(meta)

        # Verify typical successful extract_web_article calls deepcopy at most once
        calls = 0
        real_deepcopy = copy.deepcopy

        def counting_deepcopy(obj, memo=None):
            nonlocal calls
            calls += 1
            return real_deepcopy(obj, memo)

        with patch.object(web_article, "deepcopy", side_effect=counting_deepcopy):
            art = web_article.extract_web_article(article_html, url)

        self.assertLessEqual(calls, 1)
        self.assertEqual(art.title, "Test Article")
        self.assertGreater(art.word_count, 20)


if __name__ == "__main__":
    unittest.main()
