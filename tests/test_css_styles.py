import os
import tempfile
import unittest

from core.css_styles import (
    CUSTOM_CSS_MARKER,
    _base_font_size_to_px,
    _find_sibling_font_variants,
    _sanitize_css_value,
    _sanitize_font_filename,
    ensure_kfx_dropcap_css,
    generate_css_content,
    get_default_css_ui_state,
    get_monochrome_css_ui_state,
    install_user_fonts,
    is_valid_font_file,
    normalize_css_obfuscation,
    parse_css_file_to_state,
    sanitize_custom_css,
    sanitize_preset_css,
)


class TestCssStylesGenerationAndRoundTrip(unittest.TestCase):
    def test_generate_and_parse_round_trip(self):
        with tempfile.TemporaryDirectory() as td:
            fonts_dir = os.path.join(td, "fonts")
            os.makedirs(fonts_dir)
            state = get_default_css_ui_state()
            state.update(
                {
                    "base_font_size": "12pt",
                    "pdf_frame": "1px solid gray",
                    "page_margin_top": "12px",
                    "page_margin_right": "14px",
                    "page_margin_bottom": "8px",
                    "page_margin_left": "16px",
                    "h1_sz": "160%",
                    "h1_cl": "#223344",
                    "p_align": "left",
                    "text_indent": "1.5em",
                    "p_margin_top": "2pt",
                    "p_margin_bottom": "4pt",
                    "custom_css": "p.lead { letter-spacing: 0.05em; }",
                }
            )
            css = generate_css_content(state, fonts_dir)
            self.assertIn("font-size: 12pt;", css)
            self.assertIn("-fbc-page-frame: 1px solid gray;", css)
            self.assertIn(CUSTOM_CSS_MARKER, css)

            css_path = os.path.join(td, "ebook_styles.css")
            with open(css_path, "w", encoding="utf-8") as fh:
                fh.write(css)

            parsed = parse_css_file_to_state(css_path)
            self.assertEqual(parsed["base_font_size"], "12pt")
            self.assertEqual(parsed["pdf_frame"], "1px solid gray")
            self.assertEqual(parsed["page_margin_top"], "12px")
            self.assertEqual(parsed["page_margin_left"], "16px")
            self.assertEqual(parsed["h1_sz"], "160%")
            self.assertEqual(parsed["h1_cl"], "#223344")
            self.assertEqual(parsed["p_align"], "left")
            self.assertEqual(parsed["text_indent"], "1.5em")
            self.assertEqual(parsed["p_margin_bottom"], "4pt")
            self.assertIn("letter-spacing: 0.05em", parsed["custom_css"])

    def test_monochrome_state_has_neutral_colors(self):
        mono = get_monochrome_css_ui_state()
        self.assertEqual(mono["h1_cl"], "black")
        self.assertEqual(mono["drop_color"], "black")
        self.assertEqual(mono["note_bg"], "#f4f4f4")

    def test_base_font_size_to_px_units_and_bounds(self):
        self.assertAlmostEqual(_base_font_size_to_px("default", default_px=16.0), 16.0)
        self.assertAlmostEqual(_base_font_size_to_px("12pt"), 16.0)
        self.assertAlmostEqual(_base_font_size_to_px("200%", default_px=15.0), 30.0)
        self.assertEqual(_base_font_size_to_px("1px"), 6.0)
        self.assertEqual(_base_font_size_to_px("999px"), 72.0)

    def test_ensure_kfx_dropcap_css_adds_selector(self):
        legacy = ".dropcap, span.dropcaps, span.dropcap { float: left; }\n.has-dropcap, p.has-dropcap { text-indent: 0 !important; }"
        updated = ensure_kfx_dropcap_css(legacy)
        self.assertIn("p.has-dropcap .dropcap", updated)
        self.assertIn("p.has-dropcap, .has-dropcap { margin: 0; text-indent: 0;", updated)


class TestCssSanitizationSecurity(unittest.TestCase):
    def test_blocks_import_url_style_breakout_and_hex_escapes(self):
        attacks = [
            '@import url("https://evil.example/a.css"); p { color: red; }',
            r'@\69 mport "https://evil.example/hex.css";',
            'p { background: url("https://evil.example/track.png"); }',
            'p { background: url("fonts/../../etc/passwd"); }',
            'p { background: image-set(url("https://evil.example/a.png") 1x); }',
            'p { background: -webkit-image-set(url("https://evil.example/a.png") 1x); }',
            'p { width: e/**/xpression(alert(1)); }',
            r'p { width: \65 xpression(alert(1)); }',
            'p { behavior: url(xss.htc); }',
            '</style><script>alert(1)</script><style>',
        ]
        for payload in attacks:
            cleaned = sanitize_custom_css(payload)
            low = cleaned.lower()
            self.assertNotIn("@import", low, msg=f"Failed on {payload!r}: {cleaned!r}")
            self.assertNotIn("evil.example", low, msg=f"Failed on {payload!r}: {cleaned!r}")
            self.assertNotIn("etc/passwd", low, msg=f"Failed on {payload!r}: {cleaned!r}")
            self.assertNotIn("expression(", low, msg=f"Failed on {payload!r}: {cleaned!r}")
            self.assertNotIn("image-set", low, msg=f"Failed on {payload!r}: {cleaned!r}")
            self.assertNotIn("behavior", low, msg=f"Failed on {payload!r}: {cleaned!r}")
            self.assertNotIn("<", low, msg=f"Failed on {payload!r}: {cleaned!r}")
            self.assertNotIn(">", low, msg=f"Failed on {payload!r}: {cleaned!r}")

    def test_sanitize_preset_css_preserves_safe_local_font_url(self):
        preset = (
            '@font-face { font-family: "paragraph"; src: url("fonts/PT-Astra-Serif_Regular.ttf"); }\n'
            '@import "https://evil.example/x.css";\n'
            'body { background: url("https://evil.example/bg.png"); }\n'
        )
        cleaned = sanitize_preset_css(preset)
        self.assertIn('url("fonts/PT-Astra-Serif_Regular.ttf")', cleaned)
        self.assertNotIn("@import", cleaned.lower())
        self.assertNotIn("evil.example", cleaned.lower())

    def test_sanitize_css_value_and_font_filename(self):
        self.assertEqual(_sanitize_css_value("red; } body { color: blue", "black"), "red  body  color: blue")
        self.assertEqual(_sanitize_css_value(r"\75 rl(https://evil.example)", "none"), "none")
        self.assertEqual(_sanitize_font_filename("../../etc/passwd"), "passwd")
        self.assertEqual(_sanitize_font_filename(".."), "__none__")
        self.assertEqual(_sanitize_font_filename("bad(font).ttf", "fallback.ttf"), "fallback.ttf")
        self.assertEqual(normalize_css_obfuscation(r"/* c */\69 mport"), "import")


class TestFontValidationAndSiblings(unittest.TestCase):
    def test_is_valid_font_file_and_install_user_fonts(self):
        with tempfile.TemporaryDirectory() as td:
            good = os.path.join(td, "MyFont_Regular.ttf")
            bad_hdr = os.path.join(td, "Fake.ttf")
            bad_ext = os.path.join(td, "NotAFont.txt")
            with open(good, "wb") as fh:
                fh.write(b"\x00\x01\x00\x00" + b"\x00" * 32)
            with open(bad_hdr, "wb") as fh:
                fh.write(b"NOT_A_FONT_HEADER")
            with open(bad_ext, "wb") as fh:
                fh.write(b"\x00\x01\x00\x00")

            self.assertTrue(is_valid_font_file(good))
            self.assertFalse(is_valid_font_file(bad_hdr))
            self.assertFalse(is_valid_font_file(bad_ext))

            dst_dir = os.path.join(td, "installed")
            installed, errors = install_user_fonts([good, bad_hdr, bad_ext], dst_dir)
            self.assertEqual(installed, ["MyFont_Regular.ttf"])
            self.assertEqual(len(errors), 2)
            self.assertTrue(os.path.isfile(os.path.join(dst_dir, "MyFont_Regular.ttf")))

    def test_find_sibling_font_variants(self):
        with tempfile.TemporaryDirectory() as td:
            for name in (
                "Book_Regular.ttf",
                "Book_Italic.ttf",
                "Book_Bold.ttf",
                "Book_Bold-Italic.ttf",
            ):
                with open(os.path.join(td, name), "wb") as fh:
                    fh.write(b"\x00\x01\x00\x00")
            variants = _find_sibling_font_variants(td, "Book_Regular.ttf")
            self.assertEqual(variants[("normal", "italic")], "Book_Italic.ttf")
            self.assertEqual(variants[("bold", "normal")], "Book_Bold.ttf")
            self.assertEqual(variants[("bold", "italic")], "Book_Bold-Italic.ttf")


if __name__ == "__main__":
    unittest.main()
