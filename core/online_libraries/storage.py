"""Локальное хранилище, шаблонизатор раскладки и SQLite FTS5 кэш-индекс сетевых библиотек."""

from __future__ import annotations

import json
import os
import sqlite3
import time
from collections.abc import Sequence
from contextlib import contextmanager

from core.logger import get_logger
from core.online_libraries.catalog_local_sync import (
    CatalogLocalSyncMixin,
)
from core.online_libraries.catalog_local_sync import (
    _pick_primary_local_copy as _pick_primary_local_copy,
)
from core.online_libraries.catalog_search import (
    MAX_ONLINE_SEARCH_LIMIT as MAX_ONLINE_SEARCH_LIMIT,
)
from core.online_libraries.catalog_search import (
    CatalogSearchMixin,
)
from core.online_libraries.models import (
    RemoteBook,
    parse_series_index_int,
    sanitize_source_id,
)
from core.online_libraries.path_templates import (
    ALLOWED_PATH_PLACEHOLDERS as ALLOWED_PATH_PLACEHOLDERS,
)
from core.online_libraries.path_templates import (
    _parse_extra_dict,
)
from core.online_libraries.path_templates import (
    build_book_target_path as build_book_target_path,
)
from core.online_libraries.path_templates import (
    extract_filename_from_content_disposition as extract_filename_from_content_disposition,
)
from core.online_libraries.path_templates import (
    extract_filename_from_url as extract_filename_from_url,
)
from core.online_libraries.path_templates import (
    get_book_original_filename as get_book_original_filename,
)
from core.online_libraries.path_templates import (
    normalize_ebook_ext as normalize_ebook_ext,
)
from core.online_libraries.path_templates import (
    render_book_relative_path as render_book_relative_path,
)
from core.online_libraries.path_templates import (
    resolve_non_colliding_path as resolve_non_colliding_path,
)
from core.online_libraries.path_templates import (
    resolve_source_storage_dir as resolve_source_storage_dir,
)
from core.online_libraries.path_templates import (
    validate_path_template as validate_path_template,
)
from core.sqlite_utils import has_fts5_support

logger = get_logger("online_libraries.storage")

ONLINE_CATALOG_SCHEMA_VERSION = "1"


def _has_fts5_support(conn: sqlite3.Connection) -> bool:
    return has_fts5_support(conn, probe_table="_online_fts5_probe")


def _row_to_remote_book(row: sqlite3.Row) -> RemoteBook:
    def _loads_list(raw: str) -> tuple[str, ...]:
        try:
            parsed = json.loads(raw or "[]")
            return tuple(parsed) if isinstance(parsed, list) else ()
        except (ValueError, TypeError):
            return ()

    def _loads_dict(raw: str) -> dict[str, str]:
        try:
            parsed = json.loads(raw or "{}")
            return parsed if isinstance(parsed, dict) else {}
        except (ValueError, TypeError):
            return {}

    return RemoteBook(
        source_id=row["source_id"],
        remote_id=row["remote_id"],
        title=row["title"],
        authors=_loads_list(row["authors_json"]),
        series=row["series"],
        series_index=row["series_index"],
        genres=_loads_list(row["genres_json"]),
        lang=row["lang"],
        annotation=row["annotation"],
        cover_url=row["cover_url"],
        media_type=row["media_type"],
        available_formats=_loads_list(row["available_formats_json"]),
        download_urls=_loads_dict(row["download_urls_json"]),
        is_drm_only=bool(row["is_drm_only"]),
        size_bytes=int(row["size_bytes"] or 0),
        purchased_at=row["purchased_at"],
        year=row["year"],
        local_path=row["local_path"],
        local_format=row["local_format"],
        local_size=int(row["local_size"] or 0),
        local_mtime_ns=int(row["local_mtime_ns"] or 0),
        downloaded_at=float(row["downloaded_at"] or 0.0),
        extra_json=row["extra_json"] or "{}",
    )


class OnlineLibraryCatalogIndex(CatalogLocalSyncMixin, CatalogSearchMixin):
    """Пересобираемый SQLite FTS5 кэш-индекс каталогов сетевых библиотек."""

    _row_to_remote_book = staticmethod(_row_to_remote_book)

    def __init__(self, db_path: str) -> None:
        self.db_path = os.path.abspath(db_path)
        self._has_fts5: bool | None = None
        self._ensure_schema()

    @staticmethod
    def _restrict_db_permissions(db_path: str) -> None:
        if os.name != "posix" or not db_path:
            return
        for suffix in ("", "-wal", "-shm"):
            p = f"{db_path}{suffix}"
            if os.path.exists(p):
                try:
                    os.chmod(p, 0o600)
                except OSError:
                    pass

    @contextmanager
    def _connect(self):
        os.makedirs(os.path.dirname(self.db_path) or ".", exist_ok=True)
        if os.name == "posix" and not os.path.exists(self.db_path):
            try:
                fd = os.open(self.db_path, os.O_CREAT | os.O_RDWR, 0o600)
                os.close(fd)
            except OSError:
                pass
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout = 5000")
            yield conn
        finally:
            conn.close()
            self._restrict_db_permissions(self.db_path)

    def _ensure_schema(self) -> None:
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS remote_books (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_id TEXT NOT NULL,
                    remote_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    title_low TEXT NOT NULL,
                    author_display TEXT NOT NULL,
                    author_low TEXT NOT NULL,
                    authors_json TEXT NOT NULL,
                    series TEXT NOT NULL,
                    series_low TEXT NOT NULL,
                    series_index TEXT NOT NULL,
                    serno_num INTEGER NOT NULL,
                    genres_json TEXT NOT NULL,
                    genres_text TEXT NOT NULL,
                    lang TEXT NOT NULL,
                    annotation TEXT NOT NULL,
                    cover_url TEXT NOT NULL,
                    media_type TEXT NOT NULL,
                    available_formats_json TEXT NOT NULL,
                    download_urls_json TEXT NOT NULL,
                    is_drm_only INTEGER NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    purchased_at TEXT NOT NULL,
                    year TEXT NOT NULL,
                    local_path TEXT NOT NULL DEFAULT '',
                    local_format TEXT NOT NULL DEFAULT '',
                    local_size INTEGER NOT NULL DEFAULT 0,
                    local_mtime_ns INTEGER NOT NULL DEFAULT 0,
                    downloaded_at REAL NOT NULL DEFAULT 0.0,
                    extra_json TEXT NOT NULL DEFAULT '{}',
                    updated_at REAL NOT NULL DEFAULT 0.0,
                    UNIQUE(source_id, remote_id)
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_rb_source_media ON remote_books(source_id, media_type)")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_rb_source_sort "
                "ON remote_books(source_id, author_low, series_low, serno_num, title_low)"
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_rb_source_local ON remote_books(source_id, local_path)")

            use_fts5 = _has_fts5_support(conn)
            self._has_fts5 = use_fts5
            if use_fts5:
                conn.execute(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS remote_books_fts USING fts5(
                        author_display, title, series, genres_text,
                        content='remote_books', content_rowid='id',
                        tokenize='unicode61 remove_diacritics 2'
                    )
                    """
                )
            conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
                ("schema_version", ONLINE_CATALOG_SCHEMA_VERSION),
            )
            conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
                ("has_fts5", "1" if use_fts5 else "0"),
            )
            conn.commit()

    def _rebuild_fts(self, conn: sqlite3.Connection) -> None:
        if not self._has_fts5:
            return
        conn.execute("INSERT INTO remote_books_fts(remote_books_fts) VALUES('rebuild')")

    def upsert_books(
        self,
        source_id: str,
        books: Sequence[RemoteBook],
        *,
        prune_missing: bool = False,
    ) -> dict[str, int]:
        """Обновляет каталог источника, сохраняя отметки уже скачанных локальных файлов."""
        sid = sanitize_source_id(source_id)
        now = time.time()
        added = 0
        updated = 0
        removed = 0
        seen_ids: set[str] = set()

        with self._connect() as conn:
            existing_rows = conn.execute(
                "SELECT remote_id, local_path, local_format, local_size, local_mtime_ns, "
                "downloaded_at, extra_json, available_formats_json, "
                "annotation, genres_json, cover_url, year, lang, series, series_index "
                "FROM remote_books WHERE source_id = ?",
                (sid,),
            ).fetchall()
            existing_map = {r["remote_id"]: dict(r) for r in existing_rows}

            for book in books or ():
                seen_ids.add(book.remote_id)
                prev = existing_map.get(book.remote_id)
                local_path = book.local_path or (prev["local_path"] if prev else "")
                local_format = book.local_format or (prev["local_format"] if prev else "")
                local_size = book.local_size or (int(prev["local_size"]) if prev else 0)
                local_mtime_ns = book.local_mtime_ns or (int(prev["local_mtime_ns"]) if prev else 0)
                downloaded_at = book.downloaded_at or (float(prev["downloaded_at"]) if prev else 0.0)
                merged_extra_json = book.extra_json
                merged_avail_fmts = list(book.available_formats)
                merged_annotation = book.annotation
                merged_genres = list(book.genres)
                merged_cover_url = book.cover_url
                merged_year = book.year
                merged_lang = book.lang
                merged_series = book.series
                merged_series_index = book.series_index
                if prev is not None:
                    prev_extra = _parse_extra_dict(prev.get("extra_json"))
                    new_extra = _parse_extra_dict(book.extra_json)
                    extra_changed = False
                    prev_lf = prev_extra.get("local_files")
                    if isinstance(prev_lf, dict) and prev_lf:
                        new_lf = new_extra.get("local_files")
                        if isinstance(new_lf, dict) and new_lf:
                            combined_lf = dict(prev_lf)
                            combined_lf.update(new_lf)
                            new_extra["local_files"] = combined_lf
                        else:
                            new_extra["local_files"] = dict(prev_lf)
                        extra_changed = True
                    if not book.local_path:
                        if prev_extra.get("details_fetched") and not new_extra.get("details_fetched"):
                            new_extra["details_fetched"] = True
                            extra_changed = True
                        if not merged_annotation and prev.get("annotation"):
                            merged_annotation = str(prev["annotation"])
                        if not merged_genres:
                            try:
                                prev_genres = json.loads(prev.get("genres_json") or "[]")
                                if isinstance(prev_genres, list) and prev_genres:
                                    merged_genres = list(prev_genres)
                            except (ValueError, TypeError):
                                pass
                        if not merged_cover_url and prev.get("cover_url"):
                            merged_cover_url = str(prev["cover_url"])
                        if not merged_year and prev.get("year"):
                            merged_year = str(prev["year"])
                        if not merged_lang and prev.get("lang"):
                            merged_lang = str(prev["lang"])
                        if not merged_series_index and prev.get("series_index") and prev.get("series"):
                            merged_series = str(prev["series"])
                            merged_series_index = str(prev["series_index"])
                    if extra_changed:
                        merged_extra_json = json.dumps(new_extra, ensure_ascii=False)
                    if not merged_avail_fmts:
                        try:
                            prev_fmts = json.loads(prev.get("available_formats_json") or "[]")
                            if isinstance(prev_fmts, list) and prev_fmts:
                                merged_avail_fmts = list(prev_fmts)
                        except (ValueError, TypeError):
                            pass

                author_disp = book.author_display
                genres_text = ", ".join(merged_genres)
                params = (
                    sid,
                    book.remote_id,
                    book.title,
                    book.title.lower(),
                    author_disp,
                    author_disp.lower(),
                    json.dumps(list(book.authors), ensure_ascii=False),
                    merged_series,
                    merged_series.lower(),
                    merged_series_index,
                    parse_series_index_int(merged_series_index),
                    json.dumps(merged_genres, ensure_ascii=False),
                    genres_text,
                    merged_lang,
                    merged_annotation,
                    merged_cover_url,
                    book.media_type,
                    json.dumps(merged_avail_fmts, ensure_ascii=False),
                    json.dumps(book.download_urls, ensure_ascii=False),
                    1 if book.is_drm_only else 0,
                    int(book.size_bytes or 0),
                    book.purchased_at,
                    merged_year,
                    local_path,
                    local_format,
                    local_size,
                    local_mtime_ns,
                    downloaded_at,
                    merged_extra_json,
                    now,
                )
                if prev is None:
                    added += 1
                    conn.execute(
                        """
                        INSERT INTO remote_books (
                            source_id, remote_id, title, title_low, author_display, author_low,
                            authors_json, series, series_low, series_index, serno_num,
                            genres_json, genres_text, lang, annotation, cover_url, media_type,
                            available_formats_json, download_urls_json, is_drm_only, size_bytes,
                            purchased_at, year, local_path, local_format, local_size,
                            local_mtime_ns, downloaded_at, extra_json, updated_at
                        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                        """,
                        params,
                    )
                else:
                    updated += 1
                    conn.execute(
                        """
                        UPDATE remote_books SET
                            title = ?, title_low = ?, author_display = ?, author_low = ?,
                            authors_json = ?, series = ?, series_low = ?, series_index = ?, serno_num = ?,
                            genres_json = ?, genres_text = ?, lang = ?, annotation = ?, cover_url = ?,
                            media_type = ?, available_formats_json = ?, download_urls_json = ?,
                            is_drm_only = ?, size_bytes = ?, purchased_at = ?, year = ?,
                            local_path = ?, local_format = ?, local_size = ?, local_mtime_ns = ?,
                            downloaded_at = ?, extra_json = ?, updated_at = ?
                        WHERE source_id = ? AND remote_id = ?
                        """,
                        params[2:] + (sid, book.remote_id),
                    )

            if prune_missing:
                missing_ids = [rid for rid in existing_map if rid not in seen_ids]
                for start in range(0, len(missing_ids), 400):
                    chunk = missing_ids[start : start + 400]
                    placeholders = ",".join("?" for _ in chunk)
                    cur = conn.execute(
                        f"DELETE FROM remote_books WHERE source_id = ? AND remote_id IN ({placeholders})",
                        [sid] + chunk,
                    )
                    removed += cur.rowcount

            self._rebuild_fts(conn)
            conn.commit()
        return {"added": added, "updated": updated, "removed": removed}

    def get_book(self, source_id: str, remote_id: str) -> RemoteBook | None:
        sid = sanitize_source_id(source_id)
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM remote_books WHERE source_id = ? AND remote_id = ?",
                (sid, str(remote_id or "").strip()),
            ).fetchone()
            return _row_to_remote_book(row) if row is not None else None

    def get_books_map(self, source_id: str) -> dict[str, RemoteBook]:
        """Возвращает словарь ``{remote_id: RemoteBook}`` для инкрементального пересканирования."""
        sid = sanitize_source_id(source_id)
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM remote_books WHERE source_id = ?",
                (sid,),
            ).fetchall()
            return {row["remote_id"]: _row_to_remote_book(row) for row in rows}

    def delete_books(self, source_id: str, remote_ids: Sequence[str]) -> int:
        """Удаляет указанные записи книг источника из индекса и перестраивает FTS."""
        sid = sanitize_source_id(source_id)
        unique_ids = list(
            dict.fromkeys(str(r or "").strip() for r in (remote_ids or ()) if str(r or "").strip())
        )
        if not unique_ids:
            return 0
        removed = 0
        with self._connect() as conn:
            for start in range(0, len(unique_ids), 400):
                chunk = unique_ids[start : start + 400]
                placeholders = ",".join("?" for _ in chunk)
                cur = conn.execute(
                    f"DELETE FROM remote_books WHERE source_id = ? AND remote_id IN ({placeholders})",
                    [sid] + chunk,
                )
                removed += cur.rowcount
            if removed:
                self._rebuild_fts(conn)
                conn.commit()
        return removed

    def delete_source(self, source_id: str) -> int:
        sid = sanitize_source_id(source_id)
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM remote_books WHERE source_id = ?", (sid,))
            self._rebuild_fts(conn)
            conn.commit()
            return cur.rowcount
