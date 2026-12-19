import os
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile

from core.doc_common import DocImportError
from core.docx_importer import docx_to_fb2_bytes, save_docx_metadata_to_source

_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_DC_NS = "http://purl.org/dc/elements/1.1/"
_CP_NS = "http://schemas.openxmlformats.org/package/2006/metadata/core-properties"


def _create_sample_docx(path: str) -> None:
    core_xml = (
        f'<?xml version="1.0" encoding="UTF-8"?>'
        f'<cp:coreProperties xmlns:cp="{_CP_NS}" xmlns:dc="{_DC_NS}">'
        "<dc:title>Test Novel</dc:title>"
        "<dc:creator>Ivan Petrov</dc:creator>"
        "<dc:description>Short summary.</dc:description>"
        "<dc:subject>sf</dc:subject>"
        "<dc:language>ru</dc:language>"
        "</cp:coreProperties>"
    )
    styles_xml = (
        f'<?xml version="1.0" encoding="UTF-8"?>'
        f'<w:styles xmlns:w="{_W_NS}">'
        '<w:style w:type="paragraph" w:styleId="H1"><w:name w:val="Heading 1"/></w:style>'
        "</w:styles>"
    )
    footnotes_xml = (
        f'<?xml version="1.0" encoding="UTF-8"?>'
        f'<w:footnotes xmlns:w="{_W_NS}">'
        '<w:footnote w:id="1"><w:p><w:r><w:t>Note body text.</w:t></w:r></w:p></w:footnote>'
        "</w:footnotes>"
    )
    doc_xml = (
        f'<?xml version="1.0" encoding="UTF-8"?>'
        f'<w:document xmlns:w="{_W_NS}"><w:body>'
        '<w:p><w:pPr><w:pStyle w:val="H1"/></w:pPr><w:r><w:t>Chapter One</w:t></w:r></w:p>'
        "<w:p>"
        '<w:r><w:rPr><w:b/></w:rPr><w:t>Bold </w:t></w:r>'
        '<w:r><w:rPr><w:i/></w:rPr><w:t>Italic</w:t></w:r>'
        '<w:r><w:footnoteReference w:id="1"/></w:r>'
        "</w:p>"
        "<w:p><w:pPr><w:numPr/></w:pPr><w:r><w:t>List item</w:t></w:r></w:p>"
        "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Cell A</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
        "</w:body></w:document>"
    )
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("docProps/core.xml", core_xml.encode("utf-8"))
        zf.writestr("word/styles.xml", styles_xml.encode("utf-8"))
        zf.writestr("word/footnotes.xml", footnotes_xml.encode("utf-8"))
        zf.writestr("word/document.xml", doc_xml.encode("utf-8"))


class TestDocxImporter(unittest.TestCase):
    def test_docx_to_fb2_bytes_parses_metadata_structure_notes_and_tables(self):
        with tempfile.TemporaryDirectory() as td:
            docx_path = os.path.join(td, "sample.docx")
            _create_sample_docx(docx_path)

            fb2_bytes = docx_to_fb2_bytes(docx_path)
            root = ET.fromstring(fb2_bytes)
            xml_text = fb2_bytes.decode("utf-8")

            self.assertIn("Test Novel", xml_text)
            self.assertIn("Petrov", xml_text)
            self.assertIn("Short summary.", xml_text)
            self.assertIn("Chapter One", xml_text)
            self.assertIn("<strong>Bold </strong>", xml_text)
            self.assertIn("<emphasis>Italic</emphasis>", xml_text)
            self.assertIn("• List item", xml_text)
            self.assertIn("<td>Cell A</td>", xml_text)
            self.assertIn("Note body text.", xml_text)
            self.assertTrue(any(el.attrib.get("name") == "notes" for el in root.iter()))

    def test_docx_to_fb2_bytes_error_cases(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(DocImportError):
                docx_to_fb2_bytes(os.path.join(td, "missing.docx"))

            bad_zip = os.path.join(td, "corrupt.docx")
            with open(bad_zip, "wb") as fh:
                fh.write(b"not a zip file")
            with self.assertRaises(DocImportError):
                docx_to_fb2_bytes(bad_zip)

            no_doc = os.path.join(td, "empty.docx")
            with zipfile.ZipFile(no_doc, "w") as zf:
                zf.writestr("docProps/core.xml", b"<cp:coreProperties/>")
            with self.assertRaises(DocImportError):
                docx_to_fb2_bytes(no_doc)

    def test_save_docx_metadata_to_source_round_trip(self):
        with tempfile.TemporaryDirectory() as td:
            docx_path = os.path.join(td, "editable.docx")
            _create_sample_docx(docx_path)

            save_docx_metadata_to_source(
                docx_path,
                {
                    "title": "Updated Title",
                    "first": "Anna",
                    "mid": "",
                    "last": "Sidorova",
                    "annotation": "New description",
                    "genres": ["detective"],
                    "lang": "en",
                },
            )
            fb2_xml = docx_to_fb2_bytes(docx_path).decode("utf-8")
            self.assertIn("Updated Title", fb2_xml)
            self.assertIn("Sidorova", fb2_xml)
            self.assertIn("New description", fb2_xml)

            with self.assertRaises(FileNotFoundError):
                save_docx_metadata_to_source(os.path.join(td, "no_such.docx"), {"title": "X"})


if __name__ == "__main__":
    unittest.main()
