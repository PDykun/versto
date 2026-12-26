"""Unit-тесты Qt-независимого рендерера статей и фонового воркера загрузки полного текста."""

from __future__ import annotations

import os
import threading
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent
from PyQt6.QtWidgets import QApplication

from core.feeds.reader_html import (
    article_to_reader_html,
    build_empty_reader_html,
    build_multi_selection_html,
    build_reader_document_html,
    clamp_reader_font_scale,
    is_excerpt_only_item,
    sanitize_feed_html,
)
from core.user_state_feeds import WebFeedItem
from core.web_articles.models import WebArticle, WebArticleBlock
from core.workers.feed_workers import FeedArticleFetchWorker

_DARK_COLORS = {
    "text": "#E6E8EE",
    "text_secondary": "#9AA2B1",
    "accent": "#5E9BFF",
    "border": "#3A404D",
    "code_bg": "#252932",
    "banner_bg": "#222732",
}


def _u(host: str, path: str = "/") -> str:
    return "https" + "://" + host + path


def _get_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication(["test_feeds_reader_html"])
    assert isinstance(app, QApplication)
    return app


def _pump(iterations: int = 10) -> None:
    app = _get_app()
    for _ in range(iterations):
        app.processEvents()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)


class TestReaderHtml(unittest.TestCase):
    def test_clamp_reader_font_scale(self) -> None:
        self.assertEqual(clamp_reader_font_scale(100), 100)
        self.assertEqual(clamp_reader_font_scale("120%"), 120)
        self.assertEqual(clamp_reader_font_scale(50), 80)
        self.assertEqual(clamp_reader_font_scale(250), 160)
        self.assertEqual(clamp_reader_font_scale("invalid"), 100)
        self.assertEqual(clamp_reader_font_scale(None), 100)

    def test_sanitize_feed_html_strips_dangerous_tags_and_unsafe_links(self) -> None:
        evil_url = _u("evil.example", "")
        pixel_url = _u("tracker.example", "/pixel.gif")
        good_url = _u("example.org", "/post?a=1&b=2")
        good_escaped = good_url.replace("&", "&amp;")
        raw = (
            "<p>Привет <strong>мир</strong></p>"
            "<script>alert(1)</script>"
            "<style>body{color:red}</style>"
            f'<iframe src="{evil_url}">frame</iframe>'
            f'<img src="{pixel_url}" />'
            '<a href="javascript:alert(1)">Bad link</a> '
            f'<a href="{good_url}">Good link</a>'
        )
        cleaned = sanitize_feed_html(raw)
        self.assertIn("<p>Привет <strong>мир</strong></p>", cleaned)
        self.assertNotIn("<script", cleaned)
        self.assertNotIn("alert(1)", cleaned)
        self.assertNotIn("<style", cleaned)
        self.assertNotIn("<iframe", cleaned)
        self.assertNotIn("<img", cleaned)
        self.assertNotIn("javascript:", cleaned)
        self.assertIn("<span>Bad link</span>", cleaned)
        self.assertIn(f'<a href="{good_escaped}">Good link</a>', cleaned)

    def test_article_to_reader_html_renders_blocks(self) -> None:
        ref_url = _u("example.org", "/ref")
        article = WebArticle(
            url=_u("example.org", "/article"),
            title="Test Article",
            blocks=[
                WebArticleBlock(kind="heading", level=2, text="Раздел 1"),
                WebArticleBlock(
                    kind="paragraph",
                    runs=[
                        ("text", "Текст с ", ""),
                        ("strong", "жирным", ""),
                        ("text", " и ", ""),
                        ("link", "ссылкой", ref_url),
                        ("text", " и ", ""),
                        ("link", "плохой", "javascript:void(0)"),
                    ],
                ),
                WebArticleBlock(kind="quote", text="Цитата дня"),
                WebArticleBlock(kind="code", text="print('hi')"),
                WebArticleBlock(kind="list", ordered=True, items=["Шаг 1", "Шаг 2"]),
                WebArticleBlock(kind="table", items=["Колонка\tЗначение", "A\t1"]),
                WebArticleBlock(kind="hr"),
            ],
        )
        html_out = article_to_reader_html(article)
        self.assertIn("<h2>Раздел 1</h2>", html_out)
        self.assertIn("<strong>жирным</strong>", html_out)
        self.assertIn(f'<a href="{ref_url}">ссылкой</a>', html_out)
        self.assertNotIn("javascript:", html_out)
        self.assertIn("<blockquote><p>Цитата дня</p></blockquote>", html_out)
        self.assertIn("<pre><code>print(&#x27;hi&#x27;)</code></pre>", html_out)
        self.assertIn("<ol><li>Шаг 1</li><li>Шаг 2</li></ol>", html_out)
        self.assertIn("<table><tr><th>Колонка</th><th>Значение</th></tr><tr><td>A</td><td>1</td></tr></table>", html_out)
        self.assertIn("<hr/>", html_out)

    def test_duplicate_leading_heading_stripped(self) -> None:
        article = WebArticle(
            url=_u("example.org", "/dup"),
            title="Заголовок выпуска",
            blocks=[
                WebArticleBlock(kind="heading", level=1, text="Заголовок выпуска"),
                WebArticleBlock(kind="paragraph", text="Короткий текст выпуска."),
            ],
        )
        html_out = article_to_reader_html(article, skip_title="Заголовок выпуска")
        self.assertNotIn("<h2>Заголовок выпуска</h2>", html_out)
        self.assertIn("<p>Короткий текст выпуска.</p>", html_out)

        cached_item = WebFeedItem(
            id=99,
            feed_id=None,
            source_kind="rss",
            guid="g99",
            url=_u("example.org", "/dup"),
            norm_url=_u("example.org", "/dup"),
            title="Заголовок выпуска",
            content_html="<h2>Заголовок выпуска</h2><p>Короткий текст выпуска.</p>",
            word_count=5,
        )
        doc = build_reader_document_html(cached_item, colors=_DARK_COLORS)
        self.assertEqual(doc.count("Заголовок выпуска"), 1)

    def test_build_reader_document_and_helpers(self) -> None:
        post_url = _u("example.org", "/post")
        item = WebFeedItem(
            id=1,
            feed_id=None,
            source_kind="rss",
            guid="g1",
            url=post_url,
            norm_url=post_url,
            title="Заголовок <тест>",
            author="Алиса",
            site_name="Example Blog",
            published_at="2026-12-20T10:00:00Z",
            reading_minutes=5,
            content_html="",
            excerpt="Первый абзац.\nВторой абзац.",
            word_count=20,
        )
        self.assertTrue(is_excerpt_only_item(item))

        doc = build_reader_document_html(
            item,
            colors=_DARK_COLORS,
            font_scale=120,
            notice="Краткий фрагмент",
        )
        self.assertIn("Заголовок &lt;тест&gt;", doc)
        self.assertIn("Example Blog · Алиса · 2026-12-20 · ~5 min", doc)
        self.assertIn("Краткий фрагмент", doc)
        self.assertIn("<p>Первый абзац.</p><p>Второй абзац.</p>", doc)
        self.assertIn("font-size: 13.2pt;", doc)
        self.assertIn("line-height: 118%;", doc)
        self.assertIn("line-height: 132%;", doc)

        full_url = _u("example.org", "/full")
        full_item = WebFeedItem(
            id=2,
            feed_id=None,
            source_kind="rss",
            guid="g2",
            url=full_url,
            norm_url=full_url,
            title="Полная статья",
            content_html="<p>" + ("Слово " * 150) + "</p>",
            word_count=150,
        )
        self.assertFalse(is_excerpt_only_item(full_item))

        multi = build_multi_selection_html(
            [item, full_item],
            colors=_DARK_COLORS,
            title_text="Выбрано: 2",
            meta_text="Всего ~5 мин",
            hint_text="Массовые действия",
        )
        self.assertIn("Выбрано: 2", multi)
        self.assertIn("Массовые действия", multi)
        self.assertIn("Полная статья", multi)

        empty = build_empty_reader_html(title="Пусто", hint="Выберите статью", colors=_DARK_COLORS)
        self.assertIn("Пусто", empty)
        self.assertIn("Выберите статью", empty)


class TestFeedArticleFetchWorker(unittest.TestCase):
    def setUp(self) -> None:
        _get_app()

    def test_worker_success(self) -> None:
        target_url = _u("example.org", "/a")
        expected = WebArticle(
            url=target_url,
            title="Loaded Title",
            blocks=[WebArticleBlock(kind="paragraph", text="Full text")],
        )
        results: list[tuple[int, int, object, str]] = []

        def _fake_fetch(url: str, *, cancel_event=None):
            self.assertEqual(url, target_url)
            return expected

        worker = FeedArticleFetchWorker(42, target_url, request_id=7, fetcher=_fake_fetch)
        worker.finished_fetch.connect(lambda req, iid, art, err: results.append((req, iid, art, err)))
        worker.start()
        worker.wait(3000)
        _pump()

        self.assertEqual(len(results), 1)
        req_id, item_id, art, err = results[0]
        self.assertEqual(req_id, 7)
        self.assertEqual(item_id, 42)
        self.assertIs(art, expected)
        self.assertEqual(err, "")

    def test_worker_error(self) -> None:
        results: list[tuple[int, int, object, str]] = []

        def _failing_fetch(_url: str, *, cancel_event=None):
            raise RuntimeError("network boom")

        worker = FeedArticleFetchWorker(11, _u("example.org", "/fail"), request_id=3, fetcher=_failing_fetch)
        worker.finished_fetch.connect(lambda req, iid, art, err: results.append((req, iid, art, err)))
        worker.start()
        worker.wait(3000)
        _pump()

        self.assertEqual(len(results), 1)
        req_id, item_id, art, err = results[0]
        self.assertEqual(req_id, 3)
        self.assertEqual(item_id, 11)
        self.assertIsNone(art)
        self.assertIn("network boom", err)

    def test_worker_cancel_suppresses_signal(self) -> None:
        started = threading.Event()
        results: list[tuple[int, int, object, str]] = []

        def _slow_fetch(_url: str, *, cancel_event=None):
            started.set()
            for _ in range(50):
                if cancel_event is not None and cancel_event.is_set():
                    return None
                time.sleep(0.01)
            return WebArticle(url=_u("example.org", "/slow"), title="Late")

        worker = FeedArticleFetchWorker(9, _u("example.org", "/slow"), request_id=5, fetcher=_slow_fetch)
        worker.finished_fetch.connect(lambda req, iid, art, err: results.append((req, iid, art, err)))
        worker.start()
        started.wait(1.0)
        worker.cancel()
        worker.wait(3000)
        _pump()

        self.assertEqual(results, [])


if __name__ == "__main__":
    unittest.main()
