"""Reference external metadata provider plugin for Versto (Plugin API v1).

Demonstrates how to register a custom ``MetadataProvider`` under the
``plugin_*`` namespace and consume per-plugin settings via
``from_lookup_context``.
"""

from __future__ import annotations

from core.metadata_models import (
    DEFAULT_TIMEOUT_SEC,
    BookMetadataCandidate,
    MetadataProviderConfigField,
)
from core.metadata_providers import MetadataProvider
from core.plugins.context import PluginContext

_DEMO_RECORDS = (
    {
        "id": "meta-001",
        "title": "The Glass Observatory",
        "first": "Elena",
        "last": "Vance",
        "series": "Northern Meridian",
        "num": "1",
        "genres": ["sf"],
        "lang": "en",
        "publisher": "Meridian Press",
        "isbn": "9780000000001",
        "year": "2024",
        "annotation": "Astronomer Mara Halvorsen uncovers an anomalous signal above the Arctic Circle.",
    },
    {
        "id": "meta-002",
        "title": "Хроники Старого Маяка",
        "first": "Алексей",
        "last": "Северцев",
        "series": "Берег Туманов",
        "num": "1",
        "genres": ["prose_contemporary"],
        "lang": "ru",
        "publisher": "Северная Книга",
        "isbn": "9785000000002",
        "year": "2025",
        "annotation": "История смотрителя маяка на краю северного архипелага.",
    },
)


class SampleMetadataProvider(MetadataProvider):
    """Offline demo metadata provider showcasing the Versto metadata plugin contract."""

    provider_id = "plugin_sample_metadata"
    label = "Sample Metadata (Demo)"
    media_kinds = ("book",)
    requires_config = False
    config_fields = (
        MetadataProviderConfigField(
            key="lang_filter",
            label="Preferred language (optional, e.g. ru or en)",
            field_type="text",
            required=False,
            default="",
            placeholder="en",
        ),
    )

    def __init__(self, *, lang_filter: str = "", plugin_context: PluginContext | None = None) -> None:
        self.lang_filter = str(lang_filter or "").strip().lower()
        self.plugin_context = plugin_context

    @classmethod
    def from_lookup_context(cls, ctx: dict) -> SampleMetadataProvider | None:
        src = ctx or {}
        plugin_settings = src.get("plugin_settings")
        lang_filter = ""
        if isinstance(plugin_settings, dict):
            lang_filter = str(plugin_settings.get("lang_filter") or "").strip().lower()
        plugin_ctx = src.get("plugin_context")
        if not lang_filter and plugin_ctx is not None:
            lang_filter = str(plugin_ctx.get_setting("lang_filter", "") or "").strip().lower()
        return cls(lang_filter=lang_filter, plugin_context=plugin_ctx)

    def search(
        self,
        title: str = "",
        author: str = "",
        isbn: str = "",
        limit: int = 4,
        timeout: float = DEFAULT_TIMEOUT_SEC,
        cancel_event=None,
    ) -> list[BookMetadataCandidate]:
        _ = timeout
        q_title = str(title or "").strip().lower()
        q_author = str(author or "").strip().lower()
        q_isbn = "".join(ch for ch in str(isbn or "") if ch.isdigit() or ch.upper() == "X")
        if not (q_title or q_author or q_isbn):
            return []

        results: list[BookMetadataCandidate] = []
        for rec in _DEMO_RECORDS:
            if cancel_event is not None and cancel_event.is_set():
                break
            if self.lang_filter and rec["lang"] != self.lang_filter:
                continue
            matched = False
            if q_isbn and rec["isbn"] == q_isbn:
                matched = True
            else:
                full_author = f"{rec['first']} {rec['last']}".lower()
                title_ok = (not q_title) or (q_title in rec["title"].lower())
                author_ok = (not q_author) or (q_author in full_author)
                matched = title_ok and author_ok
            if not matched:
                continue
            results.append(
                BookMetadataCandidate(
                    provider=self.provider_id,
                    provider_id=rec["id"],
                    title=rec["title"],
                    first=rec["first"],
                    last=rec["last"],
                    series=rec["series"],
                    num=rec["num"],
                    genres=list(rec["genres"]),
                    lang=rec["lang"],
                    annotation=rec["annotation"],
                    publisher=rec["publisher"],
                    isbn=rec["isbn"],
                    year=rec["year"],
                )
            )
            if len(results) >= max(1, int(limit or 4)):
                break
        return results


def register(ctx: PluginContext) -> None:
    """Entry point invoked by Versto's PluginManager when loading the plugin."""
    ctx.register_metadata_provider(SampleMetadataProvider)
    ctx.logger.info("SampleMetadataProvider registered")


def unregister() -> None:
    """Optional cleanup hook invoked before Versto unloads the plugin."""
