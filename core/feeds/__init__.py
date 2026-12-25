"""Headless-подсистема RSS / Atom / Substack подписок, OPML и сборки автодайджестов."""

from __future__ import annotations

from core.feeds.digest_builder import build_digest_from_feed_items
from core.feeds.discovery import (
    discover_feeds_for_url,
    extract_feed_links_from_html,
    fetch_and_parse_feed,
    normalize_substack_feed_url,
)
from core.feeds.models import (
    MAX_FEED_BYTES,
    MAX_FEED_ENTRIES,
    MAX_OPML_BYTES,
    DigestBuildResult,
    DiscoveredFeed,
    FeedError,
    OpmlFeedEntry,
    ParsedFeed,
    ParsedFeedEntry,
)
from core.feeds.opml import export_opml_bytes, parse_opml_bytes
from core.feeds.parser import is_substack_url, parse_feed_bytes

__all__ = [
    "MAX_FEED_BYTES",
    "MAX_FEED_ENTRIES",
    "MAX_OPML_BYTES",
    "DigestBuildResult",
    "DiscoveredFeed",
    "FeedError",
    "OpmlFeedEntry",
    "ParsedFeed",
    "ParsedFeedEntry",
    "build_digest_from_feed_items",
    "discover_feeds_for_url",
    "export_opml_bytes",
    "extract_feed_links_from_html",
    "fetch_and_parse_feed",
    "is_substack_url",
    "normalize_substack_feed_url",
    "parse_feed_bytes",
    "parse_opml_bytes",
]
