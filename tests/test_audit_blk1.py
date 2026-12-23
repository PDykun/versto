"""Регрессионные тесты для блока исправлений BLK-1 (core/xml_security.py и core/yaml_security.py)."""

from __future__ import annotations

import os
import tempfile
import unittest

from core.fb2cng_yaml_config import migrate_fbc_config_211
from core.metadata_models import _safe_parse_xml
from core.xml_security import XmlSecurityError, check_xml_prolog_safe
from core.yaml_security import YamlSecurityError, safe_load_yaml_text


class TestAuditBlk1(unittest.TestCase):
    def test_xml_security_rejects_utf8_utf16_utf32_doctype_and_entity(self) -> None:
        samples = [
            b'<!DOCTYPE foo [<!ENTITY x "y">]><root>&x;</root>',
            '<!DOCTYPE foo><root/>'.encode("utf-16-le"),
            '<!DOCTYPE foo><root/>'.encode("utf-16-be"),
            '<!DOCTYPE foo><root/>'.encode("utf-32-le"),
            '<!ENTITY lol "ha"><root/>'.encode("utf-16-le"),
        ]
        for raw in samples:
            with self.assertRaises(XmlSecurityError):
                check_xml_prolog_safe(raw)

    def test_xml_security_allows_simple_doctype_when_enabled(self) -> None:
        raw = b'<?xml version="1.0" encoding="utf-8"?><!DOCTYPE html><html/>'
        check_xml_prolog_safe(raw, allow_doctype_without_subset=True, stop_at_root=True)
        with self.assertRaises(XmlSecurityError):
            check_xml_prolog_safe(
                b'<!DOCTYPE html [<!ENTITY a "b">]><html>&a;</html>',
                allow_doctype_without_subset=True,
                stop_at_root=True,
            )

    def test_xml_security_enforces_max_bytes(self) -> None:
        with self.assertRaises(XmlSecurityError):
            check_xml_prolog_safe(b"<root>" + b"a" * 100 + b"</root>", max_bytes=32)

    def test_metadata_safe_parse_xml_rejects_utf16_doctype(self) -> None:
        with self.assertRaises(ValueError):
            _safe_parse_xml('<?xml version="1.0"?><!DOCTYPE x><feed/>'.encode("utf-16-le"))

    def test_yaml_security_rejects_aliases_anchors_and_oversized(self) -> None:
        with self.assertRaises(YamlSecurityError):
            safe_load_yaml_text("a: &x [1, 2]\nb: *x\n")
        with self.assertRaises(YamlSecurityError):
            safe_load_yaml_text("k: " + "v" * 200, max_bytes=50)
        with self.assertRaises(YamlSecurityError):
            safe_load_yaml_text("items: [1, 2, 3, 4, 5, 6]\n", max_events=5)
        self.assertEqual(safe_load_yaml_text("title: Demo\n"), {"title": "Demo"})

    def test_fb2cng_yaml_config_recovers_from_yaml_alias_bomb(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = os.path.join(tmp, "config.yaml")
            css = os.path.join(tmp, "ebook_styles.css")
            with open(cfg, "w", encoding="utf-8") as fh:
                fh.write("a: &a ['x', 'x']\nb: *a\n")
            self.assertTrue(migrate_fbc_config_211(cfg, css))
            with open(cfg, encoding="utf-8") as fh:
                content = fh.read()
            self.assertNotIn("&a", content)
            self.assertIn("document:", content)


if __name__ == "__main__":
    unittest.main()
