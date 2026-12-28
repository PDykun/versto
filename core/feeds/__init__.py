"""Headless-подсистема RSS / Atom / Substack подписок, OPML, миграции и сборки автодайджестов."""

from __future__ import annotations

from core.feeds.delivery import (
    convert_digest_fb2,
    deliver_digest_file,
    resolve_digest_output_format,
)
from core.feeds.digest_builder import build_digest_from_feed_items
from core.feeds.discovery import (
    discover_feeds_for_url,
    extract_feed_links_from_html,
    fetch_and_parse_feed,
    normalize_substack_feed_url,
)
from core.feeds.migration import (
    migrate_web_articles_index_to_feed_items,
    record_clipper_event_in_feed_store,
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
from core.feeds.scheduler import (
    FeedRefreshResult,
    execute_digest_recipe,
    is_recipe_due,
    refresh_all_enabled_feeds,
    refresh_feed,
    select_items_for_recipe,
)
from core.feeds.usb_queue import (
    flush_pending_usb_runs,
    list_pending_usb_runs,
    prepare_pending_usb_runs,
    resolve_pending_usb_file,
)

__all__ = [
    "MAX_FEED_BYTES",
    "MAX_FEED_ENTRIES",
    "MAX_OPML_BYTES",
    "DigestBuildResult",
    "DiscoveredFeed",
    "FeedError",
    "FeedRefreshResult",
    "OpmlFeedEntry",
    "ParsedFeed",
    "ParsedFeedEntry",
    "build_digest_from_feed_items",
    "convert_digest_fb2",
    "deliver_digest_file",
    "discover_feeds_for_url",
    "execute_digest_recipe",
    "export_opml_bytes",
    "extract_feed_links_from_html",
    "fetch_and_parse_feed",
    "flush_pending_usb_runs",
    "is_recipe_due",
    "is_substack_url",
    "list_pending_usb_runs",
    "migrate_web_articles_index_to_feed_items",
    "normalize_substack_feed_url",
    "parse_feed_bytes",
    "parse_opml_bytes",
    "prepare_pending_usb_runs",
    "record_clipper_event_in_feed_store",
    "refresh_all_enabled_feeds",
    "refresh_feed",
    "resolve_digest_output_format",
    "resolve_pending_usb_file",
    "select_items_for_recipe",
]
