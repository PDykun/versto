"""Модели и миксин хранилища подписок RSS/Substack, потока веб-статей и автодайджестов для UserStateStore."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass

VALID_FEED_KINDS: frozenset[str] = frozenset({"rss", "atom", "substack"})
VALID_FEED_ITEM_SOURCES: frozenset[str] = frozenset({"rss", "atom", "substack", "clipper", "manual"})
VALID_FEED_ITEM_STATES: frozenset[str] = frozenset({"inbox", "digest_queue", "delivered", "archived"})
VALID_SCHEDULE_KINDS: frozenset[str] = frozenset({"manual", "daily", "weekly", "interval_hours", "on_count"})
VALID_DELIVERY_CHANNELS: frozenset[str] = frozenset(
    {"none", "usb_pending", "email", "webdav", "koreader", "sftp", "remarkable", "opds_only"}
)
VALID_MARK_DELIVERED_STATES: frozenset[str] = frozenset({"delivered", "archived", "keep"})
VALID_DIGEST_RUN_STATUSES: frozenset[str] = frozenset({"created", "pending_usb", "sent", "failed"})

DEFAULT_DIGEST_MAX_ARTICLES = 10
MAX_DIGEST_ARTICLES_LIMIT = 50


def normalize_json_object(raw: str | dict | None, *, default: str = "{}") -> str:
    """Нормализует JSON-объект (dict или JSON-строку) к валидной JSON-строке."""
    if raw is None:
        return default
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return default
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON object: {exc}") from exc
    elif isinstance(raw, dict):
        parsed = raw
    else:
        raise ValueError("Expected JSON string or dict")
    if not isinstance(parsed, dict):
        raise ValueError("JSON root must be an object")
    return json.dumps(parsed, ensure_ascii=False)


def normalize_int_list_json(raw: str | Iterable[int] | None) -> str:
    """Нормализует список целых ID к JSON-массиву."""
    if raw is None:
        return "[]"
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return "[]"
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON list: {exc}") from exc
        if not isinstance(parsed, list):
            raise ValueError("JSON root must be a list")
        items = parsed
    else:
        items = list(raw)
    clean: list[int] = []
    for entry in items:
        try:
            val = int(entry)
        except (TypeError, ValueError):
            continue
        if val not in clean:
            clean.append(val)
    return json.dumps(clean, ensure_ascii=False)


def normalize_digest_max_articles(value: int | None) -> int:
    if value is None:
        return DEFAULT_DIGEST_MAX_ARTICLES
    try:
        num = int(value)
    except (TypeError, ValueError):
        return DEFAULT_DIGEST_MAX_ARTICLES
    return max(1, min(MAX_DIGEST_ARTICLES_LIMIT, num))


@dataclass(frozen=True)
class WebFeed:
    id: int
    url: str
    title: str
    site_url: str = ""
    folder: str = ""
    feed_kind: str = "rss"
    enabled: bool = True
    etag: str = ""
    last_modified: str = ""
    last_fetched_at: str | None = None
    last_error: str = ""
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "url": self.url,
            "site_url": self.site_url,
            "title": self.title,
            "folder": self.folder,
            "feed_kind": self.feed_kind,
            "enabled": self.enabled,
            "etag": self.etag,
            "last_modified": self.last_modified,
            "last_fetched_at": self.last_fetched_at,
            "last_error": self.last_error,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True)
class WebFeedItem:
    id: int
    feed_id: int | None
    source_kind: str
    guid: str
    url: str
    norm_url: str
    title: str
    author: str = ""
    domain: str = ""
    site_name: str = ""
    excerpt: str = ""
    content_html: str = ""
    word_count: int = 0
    reading_minutes: int = 1
    state: str = "inbox"
    local_fb2_path: str = ""
    published_at: str = ""
    fetched_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "feed_id": self.feed_id,
            "source_kind": self.source_kind,
            "guid": self.guid,
            "url": self.url,
            "norm_url": self.norm_url,
            "title": self.title,
            "author": self.author,
            "domain": self.domain,
            "site_name": self.site_name,
            "excerpt": self.excerpt,
            "content_html": self.content_html,
            "word_count": self.word_count,
            "reading_minutes": self.reading_minutes,
            "state": self.state,
            "local_fb2_path": self.local_fb2_path,
            "published_at": self.published_at,
            "fetched_at": self.fetched_at,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True)
class DigestRecipe:
    id: int
    name: str
    enabled: bool = True
    schedule_kind: str = "daily"
    schedule_config_json: str = "{}"
    source_filter_json: str = "{}"
    max_articles: int = DEFAULT_DIGEST_MAX_ARTICLES
    include_images: bool = True
    footnotes_for_links: bool = False
    output_format: str = ""
    delivery_channel: str = "usb_pending"
    mark_delivered_state: str = "delivered"
    last_run_at: str | None = None
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "enabled": self.enabled,
            "schedule_kind": self.schedule_kind,
            "schedule_config_json": self.schedule_config_json,
            "source_filter_json": self.source_filter_json,
            "max_articles": self.max_articles,
            "include_images": self.include_images,
            "footnotes_for_links": self.footnotes_for_links,
            "output_format": self.output_format,
            "delivery_channel": self.delivery_channel,
            "mark_delivered_state": self.mark_delivered_state,
            "last_run_at": self.last_run_at,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True)
class DigestRun:
    id: int
    recipe_id: int | None
    title: str
    articles_count: int = 0
    reading_minutes: int = 0
    item_ids_json: str = "[]"
    fb2_path: str = ""
    converted_path: str = ""
    output_format: str = ""
    delivery_channel: str = ""
    delivery_status: str = "created"
    error_text: str = ""
    created_at: str = ""
    delivered_at: str | None = None

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "recipe_id": self.recipe_id,
            "title": self.title,
            "articles_count": self.articles_count,
            "reading_minutes": self.reading_minutes,
            "item_ids_json": self.item_ids_json,
            "fb2_path": self.fb2_path,
            "converted_path": self.converted_path,
            "output_format": self.output_format,
            "delivery_channel": self.delivery_channel,
            "delivery_status": self.delivery_status,
            "error_text": self.error_text,
            "created_at": self.created_at,
            "delivered_at": self.delivered_at,
        }


def _row_to_web_feed(row: sqlite3.Row) -> WebFeed:
    kind = str(row["feed_kind"] or "rss").strip().lower()
    if kind not in VALID_FEED_KINDS:
        kind = "rss"
    return WebFeed(
        id=int(row["id"]),
        url=str(row["url"]),
        site_url=str(row["site_url"] or ""),
        title=str(row["title"]),
        folder=str(row["folder"] or ""),
        feed_kind=kind,
        enabled=bool(int(row["enabled"] or 0)),
        etag=str(row["etag"] or ""),
        last_modified=str(row["last_modified"] or ""),
        last_fetched_at=row["last_fetched_at"],
        last_error=str(row["last_error"] or ""),
        created_at=str(row["created_at"] or ""),
        updated_at=str(row["updated_at"] or ""),
    )


def _row_to_web_feed_item(row: sqlite3.Row) -> WebFeedItem:
    src = str(row["source_kind"] or "rss").strip().lower()
    if src not in VALID_FEED_ITEM_SOURCES:
        src = "rss"
    st = str(row["state"] or "inbox").strip().lower()
    if st not in VALID_FEED_ITEM_STATES:
        st = "inbox"
    return WebFeedItem(
        id=int(row["id"]),
        feed_id=int(row["feed_id"]) if row["feed_id"] is not None else None,
        source_kind=src,
        guid=str(row["guid"] or ""),
        url=str(row["url"]),
        norm_url=str(row["norm_url"] or ""),
        title=str(row["title"]),
        author=str(row["author"] or ""),
        domain=str(row["domain"] or ""),
        site_name=str(row["site_name"] or ""),
        excerpt=str(row["excerpt"] or ""),
        content_html=str(row["content_html"] or ""),
        word_count=max(0, int(row["word_count"] or 0)),
        reading_minutes=max(1, int(row["reading_minutes"] or 1)),
        state=st,
        local_fb2_path=str(row["local_fb2_path"] or ""),
        published_at=str(row["published_at"] or ""),
        fetched_at=str(row["fetched_at"] or ""),
        updated_at=str(row["updated_at"] or ""),
    )


def _row_to_digest_recipe(row: sqlite3.Row) -> DigestRecipe:
    sk = str(row["schedule_kind"] or "daily").strip().lower()
    if sk not in VALID_SCHEDULE_KINDS:
        sk = "daily"
    dc = str(row["delivery_channel"] or "usb_pending").strip().lower()
    if dc not in VALID_DELIVERY_CHANNELS:
        dc = "usb_pending"
    md = str(row["mark_delivered_state"] or "delivered").strip().lower()
    if md not in VALID_MARK_DELIVERED_STATES:
        md = "delivered"
    return DigestRecipe(
        id=int(row["id"]),
        name=str(row["name"]),
        enabled=bool(int(row["enabled"] or 0)),
        schedule_kind=sk,
        schedule_config_json=str(row["schedule_config_json"] or "{}"),
        source_filter_json=str(row["source_filter_json"] or "{}"),
        max_articles=normalize_digest_max_articles(row["max_articles"]),
        include_images=bool(int(row["include_images"] if row["include_images"] is not None else 1)),
        footnotes_for_links=bool(int(row["footnotes_for_links"] or 0)),
        output_format=str(row["output_format"] or ""),
        delivery_channel=dc,
        mark_delivered_state=md,
        last_run_at=row["last_run_at"],
        created_at=str(row["created_at"] or ""),
        updated_at=str(row["updated_at"] or ""),
    )


def _row_to_digest_run(row: sqlite3.Row) -> DigestRun:
    ds = str(row["delivery_status"] or "created").strip().lower()
    if ds not in VALID_DIGEST_RUN_STATUSES:
        ds = "created"
    return DigestRun(
        id=int(row["id"]),
        recipe_id=int(row["recipe_id"]) if row["recipe_id"] is not None else None,
        title=str(row["title"]),
        articles_count=max(0, int(row["articles_count"] or 0)),
        reading_minutes=max(0, int(row["reading_minutes"] or 0)),
        item_ids_json=str(row["item_ids_json"] or "[]"),
        fb2_path=str(row["fb2_path"] or ""),
        converted_path=str(row["converted_path"] or ""),
        output_format=str(row["output_format"] or ""),
        delivery_channel=str(row["delivery_channel"] or ""),
        delivery_status=ds,
        error_text=str(row["error_text"] or ""),
        created_at=str(row["created_at"] or ""),
        delivered_at=row["delivered_at"],
    )


class UserStateFeedsMixin:
    """Миксин CRUD-операций подписок RSS/Substack, статей потока чтения и автодайджестов."""

    # --- Подписки (web_feeds) ---

    def list_web_feeds(self, *, enabled_only: bool = False) -> list[WebFeed]:
        with self._lock:
            conn = self._ensure_open_and_loaded()
            if enabled_only:
                rows = conn.execute(
                    "SELECT * FROM web_feeds WHERE enabled = 1 ORDER BY LOWER(folder), LOWER(title), id"
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM web_feeds ORDER BY LOWER(folder), LOWER(title), id"
                ).fetchall()
            return [_row_to_web_feed(r) for r in rows]

    def get_web_feed(self, feed_id: int) -> WebFeed | None:
        with self._lock:
            conn = self._ensure_open_and_loaded()
            row = conn.execute("SELECT * FROM web_feeds WHERE id = ?", (int(feed_id),)).fetchone()
            return _row_to_web_feed(row) if row is not None else None

    def get_web_feed_by_url(self, url: str) -> WebFeed | None:
        clean_url = str(url or "").strip()
        if not clean_url:
            return None
        with self._lock:
            conn = self._ensure_open_and_loaded()
            row = conn.execute("SELECT * FROM web_feeds WHERE url = ?", (clean_url,)).fetchone()
            return _row_to_web_feed(row) if row is not None else None

    def create_web_feed(
        self,
        url: str,
        title: str,
        *,
        site_url: str = "",
        folder: str = "",
        feed_kind: str = "rss",
        enabled: bool = True,
        now_iso: str | None = None,
    ) -> WebFeed:
        from core.user_state import utc_now_iso

        clean_url = str(url or "").strip()
        if not clean_url:
            raise ValueError("Feed URL must not be empty")
        clean_title = str(title or "").strip() or clean_url
        kind = str(feed_kind or "rss").strip().lower()
        if kind not in VALID_FEED_KINDS:
            raise ValueError(f"Unsupported feed_kind: {feed_kind!r}")
        ts = now_iso or utc_now_iso()

        with self._lock:
            conn = self._ensure_open_and_loaded()
            with conn:
                cur = conn.execute(
                    """
                    INSERT INTO web_feeds (
                        url, site_url, title, folder, feed_kind, enabled,
                        etag, last_modified, last_fetched_at, last_error, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, '', '', NULL, '', ?, ?)
                    """,
                    (
                        clean_url,
                        str(site_url or "").strip(),
                        clean_title,
                        str(folder or "").strip(),
                        kind,
                        1 if enabled else 0,
                        ts,
                        ts,
                    ),
                )
                fid = int(cur.lastrowid)
            row = conn.execute("SELECT * FROM web_feeds WHERE id = ?", (fid,)).fetchone()
            return _row_to_web_feed(row)

    def update_web_feed(
        self,
        feed_id: int,
        *,
        title: str | None = None,
        site_url: str | None = None,
        folder: str | None = None,
        feed_kind: str | None = None,
        enabled: bool | None = None,
        etag: str | None = None,
        last_modified: str | None = None,
        last_fetched_at: str | None = None,
        last_error: str | None = None,
        now_iso: str | None = None,
    ) -> WebFeed:
        from core.user_state import utc_now_iso

        fid = int(feed_id)
        ts = now_iso or utc_now_iso()
        with self._lock:
            conn = self._ensure_open_and_loaded()
            old_row = conn.execute("SELECT * FROM web_feeds WHERE id = ?", (fid,)).fetchone()
            if old_row is None:
                raise KeyError(f"Web feed not found: {fid}")
            old = _row_to_web_feed(old_row)
            eff_title = old.title if title is None else (str(title).strip() or old.url)
            eff_site = old.site_url if site_url is None else str(site_url).strip()
            eff_folder = old.folder if folder is None else str(folder).strip()
            eff_kind = old.feed_kind if feed_kind is None else str(feed_kind).strip().lower()
            if eff_kind not in VALID_FEED_KINDS:
                raise ValueError(f"Unsupported feed_kind: {feed_kind!r}")
            eff_enabled = old.enabled if enabled is None else bool(enabled)
            eff_etag = old.etag if etag is None else str(etag)
            eff_lm = old.last_modified if last_modified is None else str(last_modified)
            eff_fetched = old.last_fetched_at if last_fetched_at is None else last_fetched_at
            eff_err = old.last_error if last_error is None else str(last_error)

            with conn:
                conn.execute(
                    """
                    UPDATE web_feeds SET
                        site_url = ?, title = ?, folder = ?, feed_kind = ?, enabled = ?,
                        etag = ?, last_modified = ?, last_fetched_at = ?, last_error = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        eff_site,
                        eff_title,
                        eff_folder,
                        eff_kind,
                        1 if eff_enabled else 0,
                        eff_etag,
                        eff_lm,
                        eff_fetched,
                        eff_err,
                        ts,
                        fid,
                    ),
                )
            row = conn.execute("SELECT * FROM web_feeds WHERE id = ?", (fid,)).fetchone()
            return _row_to_web_feed(row)

    def delete_web_feed(self, feed_id: int) -> bool:
        with self._lock:
            conn = self._ensure_open_and_loaded()
            with conn:
                cur = conn.execute("DELETE FROM web_feeds WHERE id = ?", (int(feed_id),))
            return cur.rowcount > 0

    # --- Статьи потока чтения (web_feed_items) ---

    def upsert_web_feed_item(
        self,
        *,
        url: str,
        title: str,
        norm_url: str = "",
        feed_id: int | None = None,
        source_kind: str = "rss",
        guid: str = "",
        author: str = "",
        domain: str = "",
        site_name: str = "",
        excerpt: str = "",
        content_html: str = "",
        word_count: int = 0,
        reading_minutes: int = 1,
        state: str = "inbox",
        local_fb2_path: str = "",
        published_at: str = "",
        now_iso: str | None = None,
    ) -> tuple[WebFeedItem, bool]:
        """Добавляет статью или обновляет существующую по ``(feed_id, guid)`` / ``norm_url``.

        Возвращает ``(item, created_new)``. У существующей статьи не сбрасывает пользовательский ``state``.
        """
        from core.user_state import utc_now_iso
        from core.web_articles.library_store import _normalize_url_for_dedup

        clean_url = str(url or "").strip()
        if not clean_url:
            raise ValueError("Item URL must not be empty")
        eff_norm = str(norm_url or "").strip() or _normalize_url_for_dedup(clean_url) or clean_url.lower()
        clean_title = str(title or "").strip() or clean_url
        src = str(source_kind or "rss").strip().lower()
        if src not in VALID_FEED_ITEM_SOURCES:
            raise ValueError(f"Unsupported source_kind: {source_kind!r}")
        st = str(state or "inbox").strip().lower()
        if st not in VALID_FEED_ITEM_STATES:
            raise ValueError(f"Unsupported item state: {state!r}")
        clean_guid = str(guid or "").strip()
        ts = now_iso or utc_now_iso()

        with self._lock:
            conn = self._ensure_open_and_loaded()
            existing = None
            if feed_id is not None and clean_guid:
                existing = conn.execute(
                    "SELECT * FROM web_feed_items WHERE feed_id = ? AND guid = ? LIMIT 1",
                    (int(feed_id), clean_guid),
                ).fetchone()
            if existing is None and eff_norm:
                existing = conn.execute(
                    "SELECT * FROM web_feed_items WHERE norm_url = ? LIMIT 1",
                    (eff_norm,),
                ).fetchone()

            if existing is not None:
                eid = int(existing["id"])
                eff_content = str(content_html or "") or str(existing["content_html"] or "")
                eff_excerpt = str(excerpt or "") or str(existing["excerpt"] or "")
                eff_fb2 = str(local_fb2_path or "") or str(existing["local_fb2_path"] or "")
                eff_wc = max(0, int(word_count or 0)) or int(existing["word_count"] or 0)
                eff_rm = max(1, int(reading_minutes or 1)) if word_count or reading_minutes > 1 else max(
                    1, int(existing["reading_minutes"] or 1)
                )
                with conn:
                    conn.execute(
                        """
                        UPDATE web_feed_items SET
                            title = ?, author = ?, domain = ?, site_name = ?,
                            excerpt = ?, content_html = ?, word_count = ?, reading_minutes = ?,
                            local_fb2_path = ?, published_at = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            clean_title,
                            str(author or "").strip() or str(existing["author"] or ""),
                            str(domain or "").strip() or str(existing["domain"] or ""),
                            str(site_name or "").strip() or str(existing["site_name"] or ""),
                            eff_excerpt,
                            eff_content,
                            eff_wc,
                            eff_rm,
                            eff_fb2,
                            str(published_at or "").strip() or str(existing["published_at"] or ""),
                            ts,
                            eid,
                        ),
                    )
                row = conn.execute("SELECT * FROM web_feed_items WHERE id = ?", (eid,)).fetchone()
                return _row_to_web_feed_item(row), False

            with conn:
                cur = conn.execute(
                    """
                    INSERT INTO web_feed_items (
                        feed_id, source_kind, guid, url, norm_url, title, author,
                        domain, site_name, excerpt, content_html, word_count,
                        reading_minutes, state, local_fb2_path, published_at, fetched_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        int(feed_id) if feed_id is not None else None,
                        src,
                        clean_guid,
                        clean_url,
                        eff_norm,
                        clean_title,
                        str(author or "").strip(),
                        str(domain or "").strip(),
                        str(site_name or "").strip(),
                        str(excerpt or ""),
                        str(content_html or ""),
                        max(0, int(word_count or 0)),
                        max(1, int(reading_minutes or 1)),
                        st,
                        str(local_fb2_path or "").strip(),
                        str(published_at or "").strip(),
                        ts,
                        ts,
                    ),
                )
                iid = int(cur.lastrowid)
            row = conn.execute("SELECT * FROM web_feed_items WHERE id = ?", (iid,)).fetchone()
            return _row_to_web_feed_item(row), True

    def get_web_feed_item(self, item_id: int) -> WebFeedItem | None:
        with self._lock:
            conn = self._ensure_open_and_loaded()
            row = conn.execute("SELECT * FROM web_feed_items WHERE id = ?", (int(item_id),)).fetchone()
            return _row_to_web_feed_item(row) if row is not None else None

    def list_web_feed_items(
        self,
        *,
        feed_id: int | None = None,
        source_kinds: Iterable[str] | None = None,
        states: Iterable[str] | None = None,
        search: str = "",
        limit: int = 200,
        offset: int = 0,
    ) -> list[WebFeedItem]:
        clauses: list[str] = []
        params: list[object] = []
        if feed_id is not None:
            clauses.append("feed_id = ?")
            params.append(int(feed_id))
        if source_kinds is not None:
            valid_srcs = [s.strip().lower() for s in source_kinds if str(s or "").strip().lower() in VALID_FEED_ITEM_SOURCES]
            if not valid_srcs:
                return []
            placeholders = ",".join("?" for _ in valid_srcs)
            clauses.append(f"source_kind IN ({placeholders})")
            params.extend(valid_srcs)
        if states is not None:
            valid_sts = [s.strip().lower() for s in states if str(s or "").strip().lower() in VALID_FEED_ITEM_STATES]
            if not valid_sts:
                return []
            placeholders = ",".join("?" for _ in valid_sts)
            clauses.append(f"state IN ({placeholders})")
            params.extend(valid_sts)
        q = str(search or "").strip().lower()
        if q:
            like = f"%{q}%"
            clauses.append("(LOWER(title) LIKE ? OR LOWER(author) LIKE ? OR LOWER(domain) LIKE ? OR LOWER(excerpt) LIKE ?)")
            params.extend([like, like, like, like])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        lim = max(1, min(2000, int(limit or 200)))
        off = max(0, int(offset or 0))
        params.extend([lim, off])

        with self._lock:
            conn = self._ensure_open_and_loaded()
            rows = conn.execute(
                f"""
                SELECT * FROM web_feed_items
                {where_sql}
                ORDER BY COALESCE(NULLIF(published_at, ''), fetched_at) DESC, id DESC
                LIMIT ? OFFSET ?
                """,
                params,
            ).fetchall()
            return [_row_to_web_feed_item(r) for r in rows]

    def set_web_feed_items_state(
        self,
        item_ids: Iterable[int],
        state: str,
        *,
        now_iso: str | None = None,
    ) -> int:
        from core.user_state import utc_now_iso

        st = str(state or "").strip().lower()
        if st not in VALID_FEED_ITEM_STATES:
            raise ValueError(f"Unsupported item state: {state!r}")
        ids = sorted({int(i) for i in item_ids})
        if not ids:
            return 0
        ts = now_iso or utc_now_iso()
        placeholders = ",".join("?" for _ in ids)
        with self._lock:
            conn = self._ensure_open_and_loaded()
            with conn:
                cur = conn.execute(
                    f"UPDATE web_feed_items SET state = ?, updated_at = ? WHERE id IN ({placeholders})",
                    [st, ts, *ids],
                )
            return cur.rowcount

    def count_web_feed_items_by_state(self) -> dict[str, int]:
        with self._lock:
            conn = self._ensure_open_and_loaded()
            rows = conn.execute("SELECT state, COUNT(*) AS cnt FROM web_feed_items GROUP BY state").fetchall()
            return {str(r["state"]): int(r["cnt"] or 0) for r in rows}

    def delete_web_feed_item(self, item_id: int) -> bool:
        with self._lock:
            conn = self._ensure_open_and_loaded()
            with conn:
                cur = conn.execute("DELETE FROM web_feed_items WHERE id = ?", (int(item_id),))
            return cur.rowcount > 0

    # --- Рецепты автодайджестов (digest_recipes) ---

    def list_digest_recipes(self, *, enabled_only: bool = False) -> list[DigestRecipe]:
        with self._lock:
            conn = self._ensure_open_and_loaded()
            if enabled_only:
                rows = conn.execute(
                    "SELECT * FROM digest_recipes WHERE enabled = 1 ORDER BY LOWER(name), id"
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM digest_recipes ORDER BY LOWER(name), id").fetchall()
            return [_row_to_digest_recipe(r) for r in rows]

    def get_digest_recipe(self, recipe_id: int) -> DigestRecipe | None:
        with self._lock:
            conn = self._ensure_open_and_loaded()
            row = conn.execute("SELECT * FROM digest_recipes WHERE id = ?", (int(recipe_id),)).fetchone()
            return _row_to_digest_recipe(row) if row is not None else None

    def create_digest_recipe(
        self,
        name: str,
        *,
        enabled: bool = True,
        schedule_kind: str = "daily",
        schedule_config: str | dict | None = None,
        source_filter: str | dict | None = None,
        max_articles: int = DEFAULT_DIGEST_MAX_ARTICLES,
        include_images: bool = True,
        footnotes_for_links: bool = False,
        output_format: str = "",
        delivery_channel: str = "usb_pending",
        mark_delivered_state: str = "delivered",
        now_iso: str | None = None,
    ) -> DigestRecipe:
        from core.user_state import utc_now_iso

        clean_name = str(name or "").strip()
        if not clean_name:
            raise ValueError("Digest recipe name must not be empty")
        sk = str(schedule_kind or "daily").strip().lower()
        if sk not in VALID_SCHEDULE_KINDS:
            raise ValueError(f"Unsupported schedule_kind: {schedule_kind!r}")
        dc = str(delivery_channel or "usb_pending").strip().lower()
        if dc not in VALID_DELIVERY_CHANNELS:
            raise ValueError(f"Unsupported delivery_channel: {delivery_channel!r}")
        md = str(mark_delivered_state or "delivered").strip().lower()
        if md not in VALID_MARK_DELIVERED_STATES:
            raise ValueError(f"Unsupported mark_delivered_state: {mark_delivered_state!r}")
        sched_json = normalize_json_object(schedule_config)
        filter_json = normalize_json_object(source_filter)
        eff_max = normalize_digest_max_articles(max_articles)
        ts = now_iso or utc_now_iso()

        with self._lock:
            conn = self._ensure_open_and_loaded()
            with conn:
                cur = conn.execute(
                    """
                    INSERT INTO digest_recipes (
                        name, enabled, schedule_kind, schedule_config_json, source_filter_json,
                        max_articles, include_images, footnotes_for_links, output_format,
                        delivery_channel, mark_delivered_state, last_run_at, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)
                    """,
                    (
                        clean_name,
                        1 if enabled else 0,
                        sk,
                        sched_json,
                        filter_json,
                        eff_max,
                        1 if include_images else 0,
                        1 if footnotes_for_links else 0,
                        str(output_format or "").strip().lower(),
                        dc,
                        md,
                        ts,
                        ts,
                    ),
                )
                rid = int(cur.lastrowid)
            row = conn.execute("SELECT * FROM digest_recipes WHERE id = ?", (rid,)).fetchone()
            return _row_to_digest_recipe(row)

    def update_digest_recipe(
        self,
        recipe_id: int,
        *,
        name: str | None = None,
        enabled: bool | None = None,
        schedule_kind: str | None = None,
        schedule_config: str | dict | None = None,
        source_filter: str | dict | None = None,
        max_articles: int | None = None,
        include_images: bool | None = None,
        footnotes_for_links: bool | None = None,
        output_format: str | None = None,
        delivery_channel: str | None = None,
        mark_delivered_state: str | None = None,
        last_run_at: str | None = None,
        now_iso: str | None = None,
    ) -> DigestRecipe:
        from core.user_state import utc_now_iso

        rid = int(recipe_id)
        ts = now_iso or utc_now_iso()
        with self._lock:
            conn = self._ensure_open_and_loaded()
            old_row = conn.execute("SELECT * FROM digest_recipes WHERE id = ?", (rid,)).fetchone()
            if old_row is None:
                raise KeyError(f"Digest recipe not found: {rid}")
            old = _row_to_digest_recipe(old_row)
            eff_name = old.name if name is None else str(name).strip()
            if not eff_name:
                raise ValueError("Digest recipe name must not be empty")
            eff_sk = old.schedule_kind if schedule_kind is None else str(schedule_kind).strip().lower()
            if eff_sk not in VALID_SCHEDULE_KINDS:
                raise ValueError(f"Unsupported schedule_kind: {schedule_kind!r}")
            eff_dc = old.delivery_channel if delivery_channel is None else str(delivery_channel).strip().lower()
            if eff_dc not in VALID_DELIVERY_CHANNELS:
                raise ValueError(f"Unsupported delivery_channel: {delivery_channel!r}")
            eff_md = (
                old.mark_delivered_state if mark_delivered_state is None else str(mark_delivered_state).strip().lower()
            )
            if eff_md not in VALID_MARK_DELIVERED_STATES:
                raise ValueError(f"Unsupported mark_delivered_state: {mark_delivered_state!r}")

            with conn:
                conn.execute(
                    """
                    UPDATE digest_recipes SET
                        name = ?, enabled = ?, schedule_kind = ?, schedule_config_json = ?,
                        source_filter_json = ?, max_articles = ?, include_images = ?,
                        footnotes_for_links = ?, output_format = ?, delivery_channel = ?,
                        mark_delivered_state = ?, last_run_at = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        eff_name,
                        1 if (old.enabled if enabled is None else bool(enabled)) else 0,
                        eff_sk,
                        old.schedule_config_json if schedule_config is None else normalize_json_object(schedule_config),
                        old.source_filter_json if source_filter is None else normalize_json_object(source_filter),
                        old.max_articles if max_articles is None else normalize_digest_max_articles(max_articles),
                        1 if (old.include_images if include_images is None else bool(include_images)) else 0,
                        1 if (old.footnotes_for_links if footnotes_for_links is None else bool(footnotes_for_links)) else 0,
                        old.output_format if output_format is None else str(output_format).strip().lower(),
                        eff_dc,
                        eff_md,
                        old.last_run_at if last_run_at is None else last_run_at,
                        ts,
                        rid,
                    ),
                )
            row = conn.execute("SELECT * FROM digest_recipes WHERE id = ?", (rid,)).fetchone()
            return _row_to_digest_recipe(row)

    def delete_digest_recipe(self, recipe_id: int) -> bool:
        with self._lock:
            conn = self._ensure_open_and_loaded()
            with conn:
                cur = conn.execute("DELETE FROM digest_recipes WHERE id = ?", (int(recipe_id),))
            return cur.rowcount > 0

    # --- История выпусков (digest_runs) ---

    def record_digest_run(
        self,
        title: str,
        *,
        recipe_id: int | None = None,
        articles_count: int = 0,
        reading_minutes: int = 0,
        item_ids: str | Iterable[int] | None = None,
        fb2_path: str = "",
        converted_path: str = "",
        output_format: str = "",
        delivery_channel: str = "",
        delivery_status: str = "created",
        error_text: str = "",
        now_iso: str | None = None,
    ) -> DigestRun:
        from core.user_state import utc_now_iso

        clean_title = str(title or "").strip() or "Digest"
        ds = str(delivery_status or "created").strip().lower()
        if ds not in VALID_DIGEST_RUN_STATUSES:
            raise ValueError(f"Unsupported delivery_status: {delivery_status!r}")
        ids_json = normalize_int_list_json(item_ids)
        ts = now_iso or utc_now_iso()
        delivered_at = ts if ds == "sent" else None

        with self._lock:
            conn = self._ensure_open_and_loaded()
            with conn:
                cur = conn.execute(
                    """
                    INSERT INTO digest_runs (
                        recipe_id, title, articles_count, reading_minutes, item_ids_json,
                        fb2_path, converted_path, output_format, delivery_channel,
                        delivery_status, error_text, created_at, delivered_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        int(recipe_id) if recipe_id is not None else None,
                        clean_title,
                        max(0, int(articles_count or 0)),
                        max(0, int(reading_minutes or 0)),
                        ids_json,
                        str(fb2_path or "").strip(),
                        str(converted_path or "").strip(),
                        str(output_format or "").strip().lower(),
                        str(delivery_channel or "").strip().lower(),
                        ds,
                        str(error_text or ""),
                        ts,
                        delivered_at,
                    ),
                )
                run_id = int(cur.lastrowid)
                if recipe_id is not None:
                    conn.execute(
                        "UPDATE digest_recipes SET last_run_at = ?, updated_at = ? WHERE id = ?",
                        (ts, ts, int(recipe_id)),
                    )
            row = conn.execute("SELECT * FROM digest_runs WHERE id = ?", (run_id,)).fetchone()
            return _row_to_digest_run(row)

    def update_digest_run_status(
        self,
        run_id: int,
        delivery_status: str,
        *,
        converted_path: str | None = None,
        error_text: str | None = None,
        now_iso: str | None = None,
    ) -> DigestRun:
        from core.user_state import utc_now_iso

        ds = str(delivery_status or "").strip().lower()
        if ds not in VALID_DIGEST_RUN_STATUSES:
            raise ValueError(f"Unsupported delivery_status: {delivery_status!r}")
        ts = now_iso or utc_now_iso()
        with self._lock:
            conn = self._ensure_open_and_loaded()
            old_row = conn.execute("SELECT * FROM digest_runs WHERE id = ?", (int(run_id),)).fetchone()
            if old_row is None:
                raise KeyError(f"Digest run not found: {run_id}")
            old = _row_to_digest_run(old_row)
            eff_conv = old.converted_path if converted_path is None else str(converted_path).strip()
            eff_err = old.error_text if error_text is None else str(error_text)
            eff_deliv = ts if ds == "sent" else old.delivered_at
            with conn:
                conn.execute(
                    """
                    UPDATE digest_runs SET
                        delivery_status = ?, converted_path = ?, error_text = ?, delivered_at = ?
                    WHERE id = ?
                    """,
                    (ds, eff_conv, eff_err, eff_deliv, int(run_id)),
                )
            row = conn.execute("SELECT * FROM digest_runs WHERE id = ?", (int(run_id),)).fetchone()
            return _row_to_digest_run(row)

    def list_digest_runs(
        self,
        *,
        recipe_id: int | None = None,
        delivery_status: str | None = None,
        limit: int = 100,
    ) -> list[DigestRun]:
        clauses: list[str] = []
        params: list[object] = []
        if recipe_id is not None:
            clauses.append("recipe_id = ?")
            params.append(int(recipe_id))
        if delivery_status is not None:
            ds = str(delivery_status).strip().lower()
            if ds not in VALID_DIGEST_RUN_STATUSES:
                return []
            clauses.append("delivery_status = ?")
            params.append(ds)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(1000, int(limit or 100))))
        with self._lock:
            conn = self._ensure_open_and_loaded()
            rows = conn.execute(
                f"SELECT * FROM digest_runs {where_sql} ORDER BY created_at DESC, id DESC LIMIT ?",
                params,
            ).fetchall()
            return [_row_to_digest_run(r) for r in rows]
