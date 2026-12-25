"""Миграция записей Библиотеки URL (articles_index.json) и событий Веб-клиппера в user_state.db."""

from __future__ import annotations

import json
import os
import urllib.parse
from datetime import UTC, datetime
from typing import Any

from core.logger import get_logger
from core.user_state import UserStateStore
from core.user_state_feeds import DigestRun, WebFeedItem
from core.web_articles.library_store import _normalize_url_for_dedup
from core.web_articles.models import WEB_ARTICLES_INDEX_FILE

logger = get_logger("feeds.migration")


def _ts_to_iso(raw_ts: Any) -> str:
    if raw_ts is None or raw_ts == "":
        return ""
    if isinstance(raw_ts, str):
        text = raw_ts.strip()
        if not text:
            return ""
        try:
            float_val = float(text)
        except ValueError:
            return text
        return datetime.fromtimestamp(float_val, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        return datetime.fromtimestamp(float(raw_ts), tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError, OSError, OverflowError):
        return ""


def _extract_domain(url: str) -> str:
    try:
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
        return host[4:] if host.startswith("www.") else host
    except ValueError:
        return ""


def migrate_web_articles_index_to_feed_items(
    store: UserStateStore,
    library_dir: str,
    *,
    default_state: str = "inbox",
) -> dict[str, int]:
    """Идемпотентно переносит записи из ``articles_index.json`` в таблицы ``web_feed_items`` и ``digest_runs``.

    Повторный запуск безопасен: существующие статьи не дублируются и их пользовательский ``state`` не сбрасывается;
    уже перенесённые выпуски дайджестов (совпадение ``title`` + ``fb2_path``) пропускаются.
    """
    stats = {"imported_items": 0, "existing_items": 0, "imported_runs": 0, "skipped": 0}
    if not library_dir:
        return stats
    index_path = os.path.join(os.path.abspath(library_dir), WEB_ARTICLES_INDEX_FILE)
    if not os.path.isfile(index_path):
        return stats

    try:
        with open(index_path, encoding="utf-8") as fh:
            entries = json.load(fh)
    except (OSError, json.JSONDecodeError, ValueError, UnicodeDecodeError) as exc:
        logger.warning("Не удалось прочитать %s при миграции в поток чтения: %s", index_path, exc)
        return stats

    if not isinstance(entries, list):
        return stats

    existing_runs = {(r.title, r.fb2_path) for r in store.list_digest_runs(limit=1000)}

    for entry in entries:
        if not isinstance(entry, dict):
            stats["skipped"] += 1
            continue

        filename = str(entry.get("filename") or "").strip()
        full_path = os.path.join(os.path.abspath(library_dir), filename) if filename else ""
        local_fb2_path = full_path if (full_path and os.path.isfile(full_path)) else ""
        kind = str(entry.get("kind") or "").strip().lower()

        if kind == "digest":
            title = str(entry.get("title") or filename or "Web Digest").strip()
            if (title, local_fb2_path) in existing_runs:
                stats["skipped"] += 1
                continue
            created_iso = _ts_to_iso(entry.get("saved_ts")) or str(entry.get("created_at") or "").strip() or None
            store.record_digest_run(
                title=title,
                recipe_id=None,
                articles_count=int(entry.get("articles_count") or len(entry.get("articles") or ())),
                reading_minutes=int(entry.get("reading_minutes") or 0),
                item_ids=[],
                fb2_path=local_fb2_path,
                output_format="fb2",
                delivery_channel="none",
                delivery_status="created",
                now_iso=created_iso,
            )
            existing_runs.add((title, local_fb2_path))
            stats["imported_runs"] += 1
            continue

        raw_url = str(entry.get("canonical_url") or entry.get("url") or "").strip()
        if not raw_url:
            stats["skipped"] += 1
            continue
        norm_url = _normalize_url_for_dedup(raw_url) or raw_url.lower()
        title = str(entry.get("title") or filename or raw_url).strip()
        domain = str(entry.get("domain") or "").strip() or _extract_domain(raw_url)
        published_at = str(entry.get("published_at") or "").strip()
        saved_iso = _ts_to_iso(entry.get("saved_ts")) or str(entry.get("fetched_at") or "").strip() or None

        _item, created = store.upsert_web_feed_item(
            feed_id=None,
            source_kind="clipper",
            guid="",
            url=raw_url,
            norm_url=norm_url,
            title=title,
            author=str(entry.get("author") or "").strip(),
            domain=domain,
            site_name=str(entry.get("site_name") or "").strip(),
            word_count=int(entry.get("word_count") or 0),
            reading_minutes=int(entry.get("reading_minutes") or 1),
            state=default_state,
            local_fb2_path=local_fb2_path,
            published_at=published_at,
            now_iso=saved_iso,
        )
        if created:
            stats["imported_items"] += 1
        else:
            stats["existing_items"] += 1

    return stats


def record_clipper_event_in_feed_store(
    store: UserStateStore,
    event: dict[str, Any],
    *,
    state: str = "inbox",
    now_iso: str | None = None,
) -> WebFeedItem | DigestRun | None:
    """Регистрирует результат задачи ``ClipperJobManager`` (``on_saved``) в ``user_state.db``."""
    if not isinstance(event, dict):
        return None
    kind = str(event.get("kind") or "clip").strip().lower()
    saved_path = str(event.get("saved_path") or "").strip()

    if kind == "digest":
        title = str(event.get("title") or event.get("filename") or "Web Digest").strip()
        return store.record_digest_run(
            title=title,
            recipe_id=None,
            articles_count=int(event.get("articles_count") or 0),
            reading_minutes=int(event.get("reading_minutes") or 0),
            item_ids=[],
            fb2_path=saved_path,
            output_format="fb2",
            delivery_channel="none",
            delivery_status="created",
            now_iso=now_iso,
        )

    raw_url = str(event.get("canonical_url") or event.get("url") or "").strip()
    if not raw_url:
        return None
    norm_url = _normalize_url_for_dedup(raw_url) or raw_url.lower()
    domain = _extract_domain(raw_url)
    item, _created = store.upsert_web_feed_item(
        feed_id=None,
        source_kind="clipper",
        guid="",
        url=raw_url,
        norm_url=norm_url,
        title=str(event.get("title") or event.get("filename") or raw_url).strip(),
        author=str(event.get("author") or "").strip(),
        domain=domain,
        site_name=str(event.get("site_name") or "").strip(),
        word_count=int(event.get("word_count") or 0),
        reading_minutes=int(event.get("reading_minutes") or 1),
        state=state,
        local_fb2_path=saved_path,
        now_iso=now_iso,
    )
    return item
