import os
import tempfile
import unittest
import zipfile
from unittest.mock import patch

from core.fb2.converter import convert_book_file, patch_epub_title_classes, prepare_batch_resources


class TestBatchConvertPerf(unittest.TestCase):
    def test_patch_epub_skips_repack_when_no_title_matches(self):
        with tempfile.TemporaryDirectory() as td:
            epub_path = os.path.join(td, "no_match.epub")
            with zipfile.ZipFile(epub_path, "w") as zf:
                zf.writestr("mimetype", b"application/epub+zip", compress_type=zipfile.ZIP_STORED)
                zf.writestr("OEBPS/ch1.xhtml", b"<html><body><p>Plain paragraph</p></body></html>", compress_type=zipfile.ZIP_DEFLATED)
                zf.writestr("OEBPS/cover.jpg", b"\xff\xd8\xff\xe0FAKEJPEG", compress_type=zipfile.ZIP_STORED)

            st_before = os.stat(epub_path)
            with patch("core.fb2.converter.atomic_replace") as mock_replace:
                ok = patch_epub_title_classes(epub_path, {"h1_sz": "150%"}, meta={"title": "Test"})
            self.assertTrue(ok)
            mock_replace.assert_not_called()
            st_after = os.stat(epub_path)
            self.assertEqual(st_before.st_ino, st_after.st_ino)

    def test_patch_epub_preserves_compress_type_when_repacking(self):
        with tempfile.TemporaryDirectory() as td:
            epub_path = os.path.join(td, "match.epub")
            html_body = (
                b'<html><body>'
                b'<p class="body-title-header">Author Name</p>'
                b'<p class="body-title-header">Book Title</p>'
                b'</body></html>'
            )
            with zipfile.ZipFile(epub_path, "w") as zf:
                zf.writestr("mimetype", b"application/epub+zip", compress_type=zipfile.ZIP_STORED)
                zf.writestr("OEBPS/title.xhtml", html_body, compress_type=zipfile.ZIP_DEFLATED)
                zf.writestr("OEBPS/cover.jpg", b"\xff\xd8\xff\xe0FAKEJPEG", compress_type=zipfile.ZIP_STORED)

            ok = patch_epub_title_classes(epub_path, {"h1_sz": "160%", "h1_cl": "navy"}, meta={"title": "Book Title"})
            self.assertTrue(ok)

            with zipfile.ZipFile(epub_path, "r") as zf:
                self.assertEqual(zf.getinfo("mimetype").compress_type, zipfile.ZIP_STORED)
                self.assertEqual(zf.getinfo("OEBPS/cover.jpg").compress_type, zipfile.ZIP_STORED)
                self.assertEqual(zf.getinfo("OEBPS/title.xhtml").compress_type, zipfile.ZIP_DEFLATED)
                patched_html = zf.read("OEBPS/title.xhtml").decode("utf-8")
                self.assertIn("book-author", patched_html)
                self.assertIn("book-title", patched_html)

    def test_batch_resource_context_prepares_vignettes_once_across_books(self):
        sample_fb2 = (
            b'<?xml version="1.0" encoding="utf-8"?>'
            b'<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0">'
            b'<description><title-info><book-title>T</book-title></title-info></description>'
            b'<body><section><p>Hi</p></section></body></FictionBook>'
        )
        with tempfile.TemporaryDirectory() as td:
            vig_dir = os.path.join(td, "vignettes")
            fonts_dir = os.path.join(td, "fonts")
            os.makedirs(vig_dir)
            os.makedirs(fonts_dir)
            svg_path = os.path.join(vig_dir, "ornament.svg")
            with open(svg_path, "wb") as fh:
                fh.write(b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><path d="M0 0h10"/></svg>')
            css_path = os.path.join(td, "ebook_styles.css")
            with open(css_path, "w", encoding="utf-8") as fh:
                fh.write("body { margin: 0; }\n")
            cfg_path = os.path.join(td, "config.yaml")
            with open(cfg_path, "w", encoding="utf-8") as fh:
                fh.write("version: 1\n")
            src = os.path.join(td, "book.fb2")
            with open(src, "wb") as fh:
                fh.write(sample_fb2)

            seen_cwds = []

            def _fake_fbc(cmd, cwd, cancel_event=None, timeout_sec=None):
                seen_cwds.append(cwd)
                self.assertTrue(os.path.isdir(os.path.join(cwd, "vignettes")))
                self.assertTrue(os.path.isfile(os.path.join(cwd, "vignettes", "ornament.svg")))
                self.assertTrue(os.path.isfile(os.path.join(cwd, "ebook_styles.css")))
                out_dir = cmd[-1]
                with open(os.path.join(out_dir, f"out_{len(seen_cwds)}.kfx"), "wb") as fh:
                    fh.write(b"KFX")
                return "", ""

            import core.vignettes as vig_mod

            with patch("core.vignettes.copy_vignettes_dir_for_work", wraps=vig_mod.copy_vignettes_dir_for_work) as mock_copy, \
                 patch("core.fb2_processor._run_cancellable_process", side_effect=_fake_fbc):
                with prepare_batch_resources(td, cfg_path) as batch_res:
                    self.assertEqual(mock_copy.call_count, 1)
                    for i in range(3):
                        data = {"path": src, "display_name": f"book_{i}.fb2", "meta": {"title": f"T{i}"}, "xml": sample_fb2}
                        created = convert_book_file(
                            "fbc", cfg_path, td, data, td, "kfx", {}, batch_resources=batch_res
                        )
                        self.assertEqual(len(created), 1)
                    self.assertEqual(mock_copy.call_count, 1)
                    self.assertEqual(len(set(seen_cwds)), 3)
                self.assertFalse(os.path.exists(batch_res.tmp_root))


if __name__ == "__main__":
    unittest.main()
