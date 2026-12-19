"""Unit-тесты core/fb2/converter.py: argv, ошибки fbc, BatchResourceContext и патч EPUB."""

import os
import subprocess
import tempfile
import unittest
import zipfile
from unittest.mock import patch

import core.fb2.converter as conv_mod
import core.fb2_processor as fp_mod


class TestConverterArgvPathNormalization(unittest.TestCase):
    def test_convert_book_file_normalizes_leading_dash_source_path_to_abspath(self):
        recorded_cmds: list[list[str]] = []

        def _fake_run_proc(cmd, cwd=None, cancel_event=None, **_kwargs):
            recorded_cmds.append(list(cmd))
            out_dir = cmd[-1]
            with open(os.path.join(out_dir, "out.epub"), "wb") as fh:
                fh.write(b"FAKE-EPUB")
            return "", ""

        with tempfile.TemporaryDirectory() as td:
            cfg_path = os.path.join(td, "config.yaml")
            with open(cfg_path, "w", encoding="utf-8") as fh:
                fh.write("document: {}\n")
            dest_dir = os.path.join(td, "out")
            os.makedirs(dest_dir, exist_ok=True)

            dash_name = "-leading-dash-book.fb2"
            dash_abs = os.path.join(td, dash_name)
            with open(dash_abs, "wb") as fh:
                fh.write(b"<FictionBook/>")

            orig_cwd = os.getcwd()
            try:
                os.chdir(td)
                meta = {"title": "Book", "last": "Author"}
                data = {
                    "path": dash_name,  # относительный путь с ведущим '-'
                    "archive_entry": None,
                    "display_name": dash_name,
                    "meta": dict(meta),
                    "orig_meta": dict(meta),
                    "cover_modified": False,
                }
                with (
                    patch.object(fp_mod, "_run_cancellable_process", side_effect=_fake_run_proc),
                    patch.object(conv_mod, "patch_epub_title_classes", return_value=True),
                ):
                    produced = conv_mod.convert_book_file(
                        fbc_cmd="fbc",
                        fbc_config="config.yaml",
                        base_dir=td,
                        data=data,
                        dest_dir=dest_dir,
                        selected_format="epub3",
                        title_style_params={},
                    )
            finally:
                os.chdir(orig_cwd)

            self.assertEqual(len(produced), 1)
            self.assertEqual(len(recorded_cmds), 1)
            cmd = recorded_cmds[0]
            cfg_arg = cmd[cmd.index("--config") + 1]
            src_arg = cmd[-2]
            out_arg = cmd[-1]

            self.assertTrue(os.path.isabs(cfg_arg))
            self.assertTrue(os.path.isabs(src_arg))
            self.assertTrue(os.path.isabs(out_arg))
            self.assertFalse(src_arg.startswith("-"))
            self.assertFalse(out_arg.startswith("-"))
            self.assertEqual(os.path.basename(src_arg), dash_name)


class TestConverterErrorsAndResources(unittest.TestCase):
    def _make_sample_book(self, td: str) -> tuple[str, str, dict]:
        cfg_path = os.path.join(td, "config.yaml")
        with open(cfg_path, "w", encoding="utf-8") as fh:
            fh.write("document: {}\n")
        src_path = os.path.join(td, "sample.fb2")
        with open(src_path, "wb") as fh:
            fh.write(b"<FictionBook/>")
        meta = {"title": "Sample", "last": "Author"}
        data = {
            "path": src_path,
            "archive_entry": None,
            "display_name": "sample.fb2",
            "meta": dict(meta),
            "orig_meta": dict(meta),
            "cover_modified": False,
        }
        return cfg_path, os.path.join(td, "dest"), data

    def test_timeout_expired_propagates(self):
        with tempfile.TemporaryDirectory() as td:
            cfg_path, dest_dir, data = self._make_sample_book(td)
            with patch.object(
                fp_mod,
                "_run_cancellable_process",
                side_effect=subprocess.TimeoutExpired(cmd=["fbc"], timeout=600),
            ):
                with self.assertRaises(subprocess.TimeoutExpired):
                    conv_mod.convert_book_file(
                        fbc_cmd="fbc",
                        fbc_config=cfg_path,
                        base_dir=td,
                        data=data,
                        dest_dir=dest_dir,
                        selected_format="epub3",
                        title_style_params={},
                    )

    def test_called_process_error_reads_fbc_log_tail(self):
        def _fail_with_log(cmd, cwd=None, cancel_event=None, **_kwargs):
            with open(os.path.join(cwd, "fbc.log"), "w", encoding="utf-8") as lf:
                lf.write("line 1\nFATAL: malformed XML in section 3\n")
            raise subprocess.CalledProcessError(returncode=2, cmd=cmd, output="", stderr="")

        with tempfile.TemporaryDirectory() as td:
            cfg_path, dest_dir, data = self._make_sample_book(td)
            with patch.object(fp_mod, "_run_cancellable_process", side_effect=_fail_with_log):
                with self.assertRaises(RuntimeError) as ctx:
                    conv_mod.convert_book_file(
                        fbc_cmd="fbc",
                        fbc_config=cfg_path,
                        base_dir=td,
                        data=data,
                        dest_dir=dest_dir,
                        selected_format="epub3",
                        title_style_params={},
                    )
            self.assertIn("fbc exit code 2", str(ctx.exception))
            self.assertIn("malformed XML in section 3", str(ctx.exception))

    def test_batch_resource_context_attaches_and_cleans_up(self):
        with tempfile.TemporaryDirectory() as td:
            fonts_dir = os.path.join(td, "fonts")
            os.makedirs(fonts_dir)
            with open(os.path.join(fonts_dir, "A.ttf"), "wb") as fh:
                fh.write(b"\x00\x01\x00\x00")
            with open(os.path.join(td, "ebook_styles.css"), "w", encoding="utf-8") as fh:
                fh.write(".dropcap, span.dropcaps, span.dropcap { float: left; }\n")
            cfg_path = os.path.join(td, "config.yaml")
            with open(cfg_path, "w", encoding="utf-8") as fh:
                fh.write("document: {}\n")

            with conv_mod.prepare_batch_resources(td, cfg_path) as ctx:
                tmp_root = ctx.tmp_root
                self.assertTrue(os.path.isdir(tmp_root))
                work_dir = os.path.join(td, "work_book")
                os.makedirs(work_dir)
                ctx.attach_to_work_dir(work_dir)
                self.assertTrue(os.path.exists(os.path.join(work_dir, "fonts")))
                self.assertTrue(os.path.exists(os.path.join(work_dir, "ebook_styles.css")))
                with open(os.path.join(work_dir, "ebook_styles.css"), encoding="utf-8") as fh:
                    self.assertIn("p.has-dropcap .dropcap", fh.read())

            self.assertFalse(os.path.exists(tmp_root))

    def test_patch_epub_title_classes_patches_xhtml_and_keeps_mimetype_stored(self):
        with tempfile.TemporaryDirectory() as td:
            epub_path = os.path.join(td, "book.epub")
            xhtml = (
                '<html><body>'
                '<p class="body-title-header">Author Name</p>'
                '<p class="body-title-header">Book Title</p>'
                '</body></html>'
            )
            with zipfile.ZipFile(epub_path, "w") as zf:
                zf.writestr("mimetype", b"application/epub+zip", compress_type=zipfile.ZIP_STORED)
                zf.writestr("OEBPS/title.xhtml", xhtml.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)

            ok = conv_mod.patch_epub_title_classes(
                epub_path,
                {"h1_sz": "160%", "h1_cl": "navy", "auth_cl": "gray; evil"},
            )
            self.assertTrue(ok)
            with zipfile.ZipFile(epub_path, "r") as zf:
                mime_info = zf.getinfo("mimetype")
                self.assertEqual(mime_info.compress_type, zipfile.ZIP_STORED)
                patched = zf.read("OEBPS/title.xhtml").decode("utf-8")
            self.assertIn("body-title-header book-author", patched)
            self.assertIn("body-title-header book-title", patched)
            self.assertIn("color: navy !important", patched)
            self.assertNotIn("evil", patched)

    def test_dedup_key_and_find_duplicates(self):
        files_data = {
            "id1": {"meta": {"title": "Dune", "last": "Herbert", "series": "Dune", "num": "01"}},
            "id2": {"meta": {"title": "  dune ", "last": "herbert", "series": "Dune", "num": "1"}},
            "id3": {"meta": {"title": "Dune Messiah", "last": "Herbert", "series": "Dune", "num": "2"}},
        }
        self.assertEqual(conv_mod.compute_book_dedup_key(files_data["id1"]["meta"]), "herbert|dune|1|dune")
        self.assertEqual(conv_mod.find_duplicate_item_ids(files_data), {"id2"})


if __name__ == "__main__":
    unittest.main()
