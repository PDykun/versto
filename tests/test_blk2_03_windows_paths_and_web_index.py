"""Регрессионные тесты для BLK2-03: Windows MAX_PATH и потокобезопасный articles_index.json."""

import json
import os
import tempfile
import threading
import unittest
from unittest.mock import patch

from core.fb2.converter import convert_book_file
from core.web_article import (
    WEB_ARTICLES_INDEX_FILE,
    WebArticle,
    save_web_article_to_library,
)


class TestBlk203WindowsPathsAndWebIndex(unittest.TestCase):
    def test_concurrent_save_web_article_preserves_all_entries_and_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            barrier = threading.Barrier(2)
            results: list[str] = []
            errors: list[BaseException] = []
            lock = threading.Lock()

            def _worker(idx: int) -> None:
                try:
                    art = WebArticle(
                        url=f"https://example.com/article-{idx}",
                        domain="example.com",
                        site_name="Example",
                        title="Same Article Title",
                        author=f"Author {idx}",
                        word_count=100 + idx,
                    )
                    barrier.wait(timeout=5)
                    saved_path = save_web_article_to_library(
                        art,
                        f"<FictionBook><body><p>Body {idx}</p></body></FictionBook>".encode(),
                        tmp,
                    )
                    with lock:
                        results.append(saved_path)
                except BaseException as exc:
                    with lock:
                        errors.append(exc)

            threads = [threading.Thread(target=_worker, args=(i,)) for i in (1, 2)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=10)

            self.assertEqual(errors, [])
            self.assertEqual(len(results), 2)
            self.assertEqual(len(set(results)), 2)
            for fp in results:
                self.assertTrue(os.path.isfile(fp))

            index_path = os.path.join(tmp, WEB_ARTICLES_INDEX_FILE)
            with open(index_path, encoding="utf-8") as fh:
                entries = json.load(fh)
            self.assertEqual(len(entries), 2)
            self.assertEqual(
                {e["url"] for e in entries},
                {"https://example.com/article-1", "https://example.com/article-2"},
            )
            self.assertEqual(
                {e["filename"] for e in entries},
                {os.path.basename(fp) for fp in results},
            )

    def test_save_web_article_truncates_long_windows_path_and_uses_atomic_replace(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Создаём вложенную директорию так, чтобы полный путь с 90-символьным заголовком превышал 248 симв.
            deep_dir = os.path.join(tmp, "a" * 60, "b" * 60, "c" * 60)
            os.makedirs(deep_dir, exist_ok=True)
            art = WebArticle(
                url="https://example.org/long",
                domain="example.org",
                title="VeryLongArticleTitle" * 5,
            )

            replaced_calls: list[tuple[str, str]] = []
            real_replace = os.replace

            def _spy_replace(src, dst, *args, **kwargs):
                replaced_calls.append((str(src), str(dst)))
                return real_replace(src, dst)

            with (
                patch("core.web_article.os.name", "nt"),
                patch("core.web_article.prepare_windows_io_path", side_effect=lambda p, **kw: str(p)),
                patch("core.web_article.atomic_replace", side_effect=_spy_replace),
            ):
                out_path = save_web_article_to_library(art, b"<FictionBook/>", deep_dir)

            self.assertTrue(os.path.isfile(out_path))
            self.assertGreaterEqual(len(replaced_calls), 1)
            # stem должен быть усечён относительно 90 символов на Windows
            stem = os.path.splitext(os.path.basename(out_path))[0]
            self.assertLess(len(stem), 80)

    def test_convert_book_file_truncates_long_windows_output_and_uses_atomic_replace(self):
        with tempfile.TemporaryDirectory() as tmp:
            deep_dest = os.path.join(tmp, "d" * 60, "e" * 60, "f" * 60)
            os.makedirs(deep_dest, exist_ok=True)
            src_fb2 = os.path.join(tmp, "source.fb2")
            with open(src_fb2, "wb") as fh:
                fh.write(b"<FictionBook/>")
            cfg_path = os.path.join(tmp, "config.yaml")
            with open(cfg_path, "w", encoding="utf-8") as fh:
                fh.write("version: 1\n")

            long_out_name = ("LongConvertedBookName" * 5) + ".epub"

            def _fake_run_proc(cmd, cwd, cancel_event=None, timeout_sec=None):
                out_dir = cmd[-1]
                with open(os.path.join(out_dir, long_out_name), "wb") as fh:
                    fh.write(b"EPUB_BYTES")
                return "", ""

            replaced_calls: list[tuple[str, str]] = []
            real_replace = os.replace

            def _spy_replace(src, dst, *args, **kwargs):
                replaced_calls.append((str(src), str(dst)))
                return real_replace(src, dst)

            data = {
                "path": src_fb2,
                "meta": {"title": "Test"},
                "orig_meta": {"title": "Test"},
            }
            with (
                patch("core.fb2_processor._run_cancellable_process", side_effect=_fake_run_proc),
                patch("core.fb2.converter._run_cancellable_process", side_effect=_fake_run_proc),
                patch("core.fb2.converter.patch_epub_title_classes", return_value=True),
                patch("core.fb2.converter.os.name", "nt"),
                patch("core.fb2.converter.prepare_windows_io_path", side_effect=lambda p, **kw: str(p)),
                patch("core.fb2.converter.atomic_replace", side_effect=_spy_replace),
            ):
                created = convert_book_file(
                    "fbc",
                    cfg_path,
                    tmp,
                    data,
                    deep_dest,
                    "epub3",
                    {},
                )

            self.assertEqual(len(created), 1)
            self.assertTrue(os.path.isfile(created[0]))
            self.assertEqual(len(replaced_calls), 1)
            self.assertLess(len(os.path.basename(created[0])), len(long_out_name))


if __name__ == "__main__":
    unittest.main()
