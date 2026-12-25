import sys
import unittest

from lxml import etree

from core.feeds import (
    FeedError,
    OpmlFeedEntry,
    build_digest_from_feed_items,
    discover_feeds_for_url,
    export_opml_bytes,
    extract_feed_links_from_html,
    is_substack_url,
    normalize_substack_feed_url,
    parse_feed_bytes,
    parse_opml_bytes,
)
from core.feeds.parser import _ATOM_NS, _CONTENT_NS, _DC_NS
from core.user_state_feeds import WebFeedItem
from core.web_articles.models import WebArticle, WebArticleBlock


def _u(host: str, path: str = "/") -> str:
    return "https" + "://" + host + path


_SUBSTACK_HOST = "demo." + "substack" + ".com"
_SUBSTACK_FEED_URL = _u(_SUBSTACK_HOST, "/feed")
_SUBSTACK_SITE_URL = _u(_SUBSTACK_HOST, "/")
_SUBSTACK_POST_URL = _u(_SUBSTACK_HOST, "/p/first-deep-dive?utm_source=rss")
_SUBSTACK_POST2_URL = _u(_SUBSTACK_HOST, "/p/second-note")

SAMPLE_RSS_XML = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"
     xmlns:content="{_CONTENT_NS}"
     xmlns:dc="{_DC_NS}">
  <channel>
    <title>Example Newsletter</title>
    <link>{_SUBSTACK_SITE_URL}</link>
    <description>Tech essays</description>
    <item>
      <title>First Deep Dive</title>
      <link>{_SUBSTACK_POST_URL}</link>
      <guid isPermaLink="false">sub-post-1</guid>
      <dc:creator>Alice Writer</dc:creator>
      <pubDate>Mon, 03 Aug 2026 08:30:00 GMT</pubDate>
      <description>Short summary of the essay.</description>
      <content:encoded><![CDATA[<p>This is a full-length newsletter article body with plenty of useful words to make sure extraction works smoothly even when the web page itself is behind a paywall or temporarily unavailable.</p><p>Second paragraph adds more substance and technical context about e-ink readers and typography.</p>]]></content:encoded>
    </item>
    <item>
      <title>Second Note</title>
      <link>{_SUBSTACK_POST2_URL}</link>
      <guid>sub-post-2</guid>
      <pubDate>Tue, 04 Aug 2026 10:00:00 +0000</pubDate>
      <description>Brief note.</description>
    </item>
  </channel>
</rss>
""".encode()

SAMPLE_ATOM_XML = f"""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="{_ATOM_NS}">
  <title>Atom Engineering Blog</title>
  <link href="{_u('eng.example.org', '/')}" rel="alternate" />
  <link href="{_u('eng.example.org', '/atom.xml')}" rel="self" />
  <entry>
    <id>tag:eng.example.org,2026:post-42</id>
    <title>Zero-Copy Parsers</title>
    <link rel="alternate" type="text/html" href="{_u('eng.example.org', '/posts/zero-copy')}" />
    <author><name>Bob Dev</name></author>
    <published>2026-08-05T12:00:00Z</published>
    <summary>How zero-copy parsers reduce latency.</summary>
    <content type="html">&lt;p&gt;Detailed content about zero-copy parsing.&lt;/p&gt;</content>
  </entry>
</feed>
""".encode()

SAMPLE_OPML_XML = f"""<?xml version="1.0" encoding="UTF-8"?>
<opml version="2.0">
  <head><title>Subscriptions</title></head>
  <body>
    <outline text="Tech" title="Tech">
      <outline type="rss" text="Alpha Blog" title="Alpha Blog"
               xmlUrl="{_u('alpha.example.com', '/feed/')}" htmlUrl="{_u('alpha.example.com', '/')}" />
      <outline text="Newsletters">
        <outline type="rss" text="Beta Notes" xmlUrl="{_u('beta.example.org', '/feed')}" />
      </outline>
    </outline>
    <outline type="rss" text="Root Feed" xmlUrl="{_u('root.example.com', '/rss.xml')}" />
  </body>
</opml>
""".encode()


class TestFeedsCore(unittest.TestCase):
    def test_parse_rss2_with_content_encoded_and_substack_detection(self):
        parsed = parse_feed_bytes(SAMPLE_RSS_XML, feed_url=_SUBSTACK_FEED_URL)
        self.assertEqual(parsed.feed_kind, "substack")
        self.assertEqual(parsed.title, "Example Newsletter")
        self.assertEqual(parsed.site_url, _SUBSTACK_SITE_URL)
        self.assertEqual(len(parsed.entries), 2)

        e1 = parsed.entries[0]
        self.assertEqual(e1.guid, "sub-post-1")
        self.assertEqual(e1.author, "Alice Writer")
        self.assertEqual(e1.published_at, "2026-08-03T08:30:00Z")
        self.assertIn("full-length newsletter article body", e1.content_html)
        self.assertNotIn("utm_source", e1.norm_url)
        self.assertGreater(e1.word_count, 20)
        self.assertGreaterEqual(e1.reading_minutes, 1)

    def test_parse_atom1(self):
        parsed = parse_feed_bytes(SAMPLE_ATOM_XML, feed_url=_u("eng.example.org", "/atom.xml"))
        self.assertEqual(parsed.feed_kind, "atom")
        self.assertEqual(parsed.title, "Atom Engineering Blog")
        self.assertEqual(len(parsed.entries), 1)
        e = parsed.entries[0]
        self.assertEqual(e.guid, "tag:eng.example.org,2026:post-42")
        self.assertEqual(e.url, _u("eng.example.org", "/posts/zero-copy"))
        self.assertEqual(e.author, "Bob Dev")
        self.assertEqual(e.published_at, "2026-08-05T12:00:00Z")
        self.assertIn("zero-copy parsing", e.content_html)

    def test_xml_security_rejects_doctype_xxe_in_feed_and_opml(self):
        xxe_feed = (
            '<?xml version="1.0"?>'
            '<!DOCTYPE rss [<!ENTITY xxe SYSTEM "file' + ':///etc/passwd">]>'
            '<rss version="2.0"><channel><title>&xxe;</title></channel></rss>'
        ).encode()
        with self.assertRaises(FeedError):
            parse_feed_bytes(xxe_feed, feed_url=_u("evil.example.com", "/rss"))

        xxe_opml = (
            '<?xml version="1.0"?>'
            '<!DOCTYPE opml [<!ENTITY bomb "lol">]>'
            f'<opml version="2.0"><body><outline xmlUrl="{_u("a.example.com", "/rss")}" /></body></opml>'
        ).encode()
        with self.assertRaises(FeedError):
            parse_opml_bytes(xxe_opml)

    def test_substack_helpers_and_html_discovery(self):
        self.assertTrue(is_substack_url(_u(_SUBSTACK_HOST, "/p/hello")))
        self.assertFalse(is_substack_url(_u("example.com", "/blog")))
        self.assertEqual(
            normalize_substack_feed_url(_u(_SUBSTACK_HOST, "/p/hello")),
            _SUBSTACK_FEED_URL,
        )
        self.assertEqual(normalize_substack_feed_url(_u("example.com", "/blog")), "")

        atom_url = _u("site.example.com", "/atom.xml")
        rss_url = _u("site.example.com", "/rss.xml")
        site_root = _u("site.example.com", "/")
        html = (
            "<html><head>"
            '<link rel="alternate" type="application/rss+xml" title="Main RSS" href="/rss.xml" />'
            f'<link rel="alternate" type="application/atom+xml" title="Atom" href="{atom_url}" />'
            '<link rel="stylesheet" href="/app.css" />'
            "</head><body></body></html>"
        )
        links = extract_feed_links_from_html(html, _u("site.example.com", "/blog/post"))
        self.assertEqual(len(links), 2)
        self.assertEqual(links[0].url, rss_url)
        self.assertEqual(links[0].feed_kind, "rss")
        self.assertEqual(links[1].url, atom_url)
        self.assertEqual(links[1].feed_kind, "atom")

        def fake_fetcher(url: str, **_kw):
            if url == site_root:
                return html.encode("utf-8"), url, "text/html; charset=utf-8"
            if url == rss_url:
                return SAMPLE_RSS_XML, url, "application/rss+xml"
            raise RuntimeError("not found")

        found = discover_feeds_for_url(site_root, fetcher=fake_fetcher)
        self.assertEqual(len(found), 2)
        self.assertEqual(found[0].url, rss_url)
        self.assertEqual(found[1].url, atom_url)

    def test_opml_roundtrip_nested_folders(self):
        entries = parse_opml_bytes(SAMPLE_OPML_XML)
        self.assertEqual(len(entries), 3)
        self.assertEqual(entries[0].folder, "Tech")
        self.assertEqual(entries[1].folder, "Tech/Newsletters")
        self.assertEqual(entries[2].folder, "")

        exported = export_opml_bytes(
            [
                OpmlFeedEntry(url=e.url, title=e.title, site_url=e.site_url, folder=e.folder)
                for e in entries
            ],
            title="Versto Export",
        )
        reparsed = parse_opml_bytes(exported)
        self.assertEqual([(e.url, e.folder) for e in reparsed], [(e.url, e.folder) for e in entries])

    def test_build_digest_from_feed_items_live_and_paywall_fallback(self):
        long_html = (
            "<p>"
            + " ".join(f"Параграф {i} аналитического обзора технологий электронных книг и типографики." for i in range(40))
            + "</p>"
        )
        paywall_url = _u(_SUBSTACK_HOST, "/p/paywalled")
        live_url = _u("eng.example.org", "/posts/live")

        item_fallback = WebFeedItem(
            id=10,
            feed_id=1,
            source_kind="substack",
            guid="g1",
            url=paywall_url,
            norm_url=paywall_url,
            title="Paywalled Essay",
            author="Alice Writer",
            domain=_SUBSTACK_HOST,
            site_name="Demo Newsletter",
            content_html=long_html,
            published_at="2026-08-03T08:00:00Z",
        )
        item_live = WebFeedItem(
            id=11,
            feed_id=1,
            source_kind="rss",
            guid="g2",
            url=live_url,
            norm_url=live_url,
            title="Live Fetched Post",
            author="Bob Dev",
            domain="eng.example.org",
            site_name="Eng Blog",
            content_html="",
        )

        def fake_article_fetcher(url: str, **_kw) -> WebArticle:
            if "paywalled" in url:
                raise RuntimeError("HTTP 403 Paywall")
            return WebArticle(
                url=url,
                title="Live Fetched Post",
                author="Bob Dev",
                site_name="Eng Blog",
                domain="eng.example.org",
                lang="en",
                blocks=[
                    WebArticleBlock(
                        kind="paragraph",
                        text="Full live article body extracted directly from the webpage.",
                    )
                ],
                word_count=90,
                reading_minutes=1,
                low_content_warning=False,
            )

        result = build_digest_from_feed_items(
            [item_fallback, item_live],
            title="Утренний дайджест",
            include_images=False,
            article_fetcher=fake_article_fetcher,
        )
        self.assertEqual(result.included_item_ids, [10, 11])
        self.assertEqual(result.errors, [])
        self.assertEqual(len(result.digest.articles), 2)
        self.assertTrue(result.cover_bytes)
        self.assertTrue(result.fb2_bytes)

        root = etree.fromstring(result.fb2_bytes)
        self.assertEqual(etree.QName(root.tag).localname, "FictionBook")
        fb2_text = result.fb2_bytes.decode("utf-8")
        self.assertIn("Утренний дайджест", fb2_text)
        self.assertIn("Paywalled Essay", fb2_text)
        self.assertIn("Live Fetched Post", fb2_text)

    def test_core_feeds_is_headless_no_pyqt6(self):
        for mod_name in (
            "core.feeds",
            "core.feeds.models",
            "core.feeds.parser",
            "core.feeds.discovery",
            "core.feeds.opml",
            "core.feeds.digest_builder",
            "core.user_state_feeds",
        ):
            mod = sys.modules.get(mod_name)
            self.assertIsNotNone(mod, f"Module not loaded: {mod_name}")
            src_path = getattr(mod, "__file__", "")
            with open(src_path, encoding="utf-8") as fh:
                content = fh.read()
            self.assertNotIn("PyQt6", content, f"Forbidden PyQt6 import in {mod_name}")


if __name__ == "__main__":
    unittest.main()
