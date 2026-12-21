"""Тесты встроенного импортёра RTF -> FB2 2.1 XML и его интеграции в Versto."""

import base64
import os
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile

from core.doc_common import DocImportError
from core.fb2.metadata import parse_metadata
from core.fb2.xml_io import (
    SUPPORTED_BOOK_EXTENSIONS,
    detect_source_format,
    iter_fb2_from_file,
    load_book_xml,
)
from core.online_libraries.downloader import _unwrap_zipped_book_if_needed
from core.online_libraries.local_folder_provider import (
    LOCAL_WRITABLE_FORMATS,
    classify_local_file_format,
    extract_local_file_metadata,
)
from core.online_libraries.models import FBC_SUPPORTED_ONLINE_FORMATS
from core.rtf_importer import extract_rtf_metadata, rtf_to_fb2_bytes
from core.watch_rules import WATCH_SUPPORTED_EXTS

_MIN_PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def _cp1251_hex(text: str) -> str:
    return "".join(f"\\'{b:02x}" for b in text.encode("cp1251"))


class TestRtfImporter(unittest.TestCase):
    def test_cyrillic_ansicpg_fcharset_and_unicode_escapes(self):
        rtf = (
            r"{\rtf1\ansi\ansicpg1251\deff0"
            r"{\fonttbl{\f0\fcharset204 Times New Roman;}{\f1\fcharset0 Arial;}}"
            r"{\colortbl;\red0\green0\blue0;}"
            r"{\*\generator TestGenerator;}"
            r"{\info{\title " + _cp1251_hex("Тестовая книга") + r"}"
            r"{\author " + _cp1251_hex("Иван Петров") + r"}"
            r"{\subject " + _cp1251_hex("sci-fi") + r"}"
            r"{\doccomm " + _cp1251_hex("Краткая аннотация.") + r"}"
            r"{\company " + _cp1251_hex("Издательство") + r"}}"
            r"\pard\f0 " + _cp1251_hex("Привет, мир!") + r" \uc1\u1052?" + _cp1251_hex("ир") + r" "
            r"\uc2\u-262??\par"  # -262 + 65536 = 0xFEFA (валидный BMP-символ)
            r"\pard\f1 Caf\'e9\par"
            r"}"
        )
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "sample.rtf")
            with open(p, "wb") as fh:
                fh.write(rtf.encode("ascii"))

            fb2_bytes = rtf_to_fb2_bytes(p)
            meta = parse_metadata(fb2_bytes)
            self.assertEqual(meta["title"], "Тестовая книга")
            self.assertEqual(meta["first"], "Иван")
            self.assertEqual(meta["last"], "Петров")
            self.assertIn("Краткая аннотация.", meta["annotation"])
            self.assertEqual(meta["publisher"], "Издательство")

            xml_text = fb2_bytes.decode("utf-8")
            self.assertIn("Привет, мир!", xml_text)
            self.assertIn("Мир", xml_text)
            self.assertIn("Café", xml_text)
            self.assertNotIn("TestGenerator", xml_text)
            self.assertNotIn("Times New Roman", xml_text)

            fast_meta = extract_rtf_metadata(p)
            self.assertEqual(fast_meta["title"], "Тестовая книга")
            self.assertEqual(fast_meta["authors"][0][0], "Иван")
            self.assertEqual(fast_meta["authors"][0][2], "Петров")

    def test_formatting_headings_footnotes_tables_and_images(self):
        png_hex = _MIN_PNG_BYTES.hex()
        rtf = (
            r"{\rtf1\ansi\ansicpg1251"
            r"{\stylesheet{\s1 Heading 1;}{\s3 Heading 3;}}"
            r"{\header Header text should be skipped}"
            r"{\footer Footer text should be skipped}"
            r"\pard\s1 " + _cp1251_hex("Первая глава") + r"\par"
            r"\pard\s3 " + _cp1251_hex("Подзаголовок") + r"\par"
            r"\pard "
            r"Normal {\b bold} {\i italic} {\strike struck} {\super 2} {\sub x} "
            r"dash\emdash endash\endash\~space\_hyph"
            r"{\footnote\pard " + _cp1251_hex("Текст сноски.") + r"}\par"
            r"\trowd\pard\intbl Cell A\cell Cell B\cell\row"
            r"\trowd\pard\intbl Cell C\cell Cell D\cell\row"
            r"\pard{\pict\pngblip " + png_hex + r"}\par"
            r"\pard{\pict\wmetafile8 01020304}\par"
            r"}"
        )
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "Author Name - Fallback Title.rtf")
            with open(p, "wb") as fh:
                fh.write(rtf.encode("ascii"))

            fb2_bytes = rtf_to_fb2_bytes(p)
            root = ET.fromstring(fb2_bytes)
            xml_text = fb2_bytes.decode("utf-8")

            # Fallback на имя файла при отсутствии \info
            meta = parse_metadata(fb2_bytes)
            self.assertEqual(meta["title"], "Fallback Title")
            self.assertEqual(meta["first"], "Author")
            self.assertEqual(meta["last"], "Name")

            # Заголовки, стили, спецсимволы
            self.assertIn("<title><p>Первая глава</p></title>", xml_text)
            self.assertIn("<subtitle>Подзаголовок</subtitle>", xml_text)
            self.assertIn("<strong>bold</strong>", xml_text)
            self.assertIn("<emphasis>italic</emphasis>", xml_text)
            self.assertIn("<strikethrough>struck</strikethrough>", xml_text)
            self.assertIn("<sup>2</sup>", xml_text)
            self.assertIn("<sub>x</sub>", xml_text)
            self.assertIn("—", xml_text)
            self.assertIn("–", xml_text)
            self.assertNotIn("Header text should be skipped", xml_text)
            self.assertNotIn("Footer text should be skipped", xml_text)

            # Сноски
            self.assertIn('name="notes"', xml_text)
            self.assertIn("Текст сноски.", xml_text)
            self.assertIn('href="#rtf_fn_1"', xml_text)

            # Таблица
            self.assertIn("<table>", xml_text)
            self.assertIn("<td>Cell A</td>", xml_text)
            self.assertIn("<td>Cell D</td>", xml_text)

            # Картинка PNG (и пропуск wmetafile)
            binaries = [el for el in root.iter() if el.tag.endswith("binary")]
            self.assertEqual(len(binaries), 1)
            self.assertEqual(binaries[0].attrib.get("id"), "rtf_img_1.png")
            self.assertIn('href="#rtf_img_1.png"', xml_text)

    def test_error_cases_and_nesting_limit(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(DocImportError):
                rtf_to_fb2_bytes(os.path.join(td, "missing.rtf"))

            bad = os.path.join(td, "bad.rtf")
            with open(bad, "wb") as fh:
                fh.write(b"plain text without rtf header")
            with self.assertRaises(DocImportError):
                rtf_to_fb2_bytes(bad)

            deep = os.path.join(td, "deep.rtf")
            with open(deep, "wb") as fh:
                fh.write(b"{\\rtf1" + b"{" * 150 + b"x" + b"}" * 150 + b"}")
            with self.assertRaises(DocImportError):
                rtf_to_fb2_bytes(deep)

    def test_pipeline_integration_and_zip_unwrap(self):
        self.assertIn(".rtf", SUPPORTED_BOOK_EXTENSIONS)
        self.assertIn("rtf", FBC_SUPPORTED_ONLINE_FORMATS)
        self.assertIn(".rtf", WATCH_SUPPORTED_EXTS)
        self.assertEqual(detect_source_format("/tmp/book.rtf"), "RTF")
        self.assertEqual(classify_local_file_format("book.rtf"), ("rtf", "text"))
        self.assertNotIn("rtf", LOCAL_WRITABLE_FORMATS)

        rtf = r"{\rtf1\ansi\ansicpg1251{\info{\title ZipBook}}\pard Hello RTF!\par}"
        with tempfile.TemporaryDirectory() as td:
            rtf_path = os.path.join(td, "book.rtf")
            with open(rtf_path, "wb") as fh:
                fh.write(rtf.encode("ascii"))

            items = list(iter_fb2_from_file(rtf_path))
            self.assertEqual(len(items), 1)
            self.assertIn(b"Hello RTF!", items[0][3])

            loaded = load_book_xml(rtf_path)
            self.assertIsNotNone(loaded)
            self.assertIn(b"Hello RTF!", loaded)

            loc_meta = extract_local_file_metadata(rtf_path, "rtf")
            self.assertEqual(loc_meta["title"], "ZipBook")

            # Проверка распаковки rtf.zip в downloader
            zip_path = os.path.join(td, "download.tmp")
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr("book.rtf", rtf.encode("ascii"))
            actual_fmt = _unwrap_zipped_book_if_needed(zip_path, "rtf")
            self.assertEqual(actual_fmt, "rtf")
            with open(zip_path, "rb") as fh:
                self.assertTrue(fh.read(5).startswith(b"{\\rtf"))


if __name__ == "__main__":
    unittest.main()
