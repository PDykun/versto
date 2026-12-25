"""Экспорт и импорт пользовательского состояния (JSON-бэкап и CSV) для UserStateStore."""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Callable
from typing import TYPE_CHECKING

from core.config import atomic_write_text
from core.logger import get_logger

if TYPE_CHECKING:
    from core.user_state import UserStateStore

logger = get_logger("user_state")


def _safe_int(value: object, default: int | None = 0) -> int | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _safe_csv_cell(value: object) -> str:
    """Нейтрализует ведущие формульные символы CSV (=, +, -, @, TAB, CR)."""
    txt = "" if value is None else str(value)
    stripped = txt.lstrip(" \t")
    if stripped and stripped[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + txt
    return txt


def export_state_to_dict(store: UserStateStore) -> dict:
    """Сериализует полное состояние БД в переносимый словарь для JSON-бэкапа."""
    from core.user_state import USER_STATE_BACKUP_VERSION, USER_STATE_SCHEMA_VERSION, utc_now_iso

    with store._lock:
        shelves_list = store.list_shelves()
        shelf_name_by_id = {s.id: s.name for s in shelves_list}
        links = []
        for bk, sids in sorted(store._book_shelves.items()):
            for sid in sorted(sids):
                sname = shelf_name_by_id.get(sid)
                if sname:
                    links.append({"book_key": bk, "shelf_name": sname})
        highlights = [h.to_dict() for h in store.get_highlights(include_deleted=True)]
        device_links = [dl.to_dict() for dl in store.list_device_book_links()]
        smart_shelves = [s.to_dict() for s in store.list_smart_shelves()]
        web_feeds = [f.to_dict() for f in store.list_web_feeds()]
        web_feed_items = [it.to_dict() for it in store.list_web_feed_items(limit=2000)]
        digest_recipes = [r.to_dict() for r in store.list_digest_recipes()]
        digest_runs = [r.to_dict() for r in store.list_digest_runs(limit=1000)]
        return {
            "backup_version": USER_STATE_BACKUP_VERSION,
            "schema_version": USER_STATE_SCHEMA_VERSION,
            "exported_at": utc_now_iso(),
            "reading_items": [it.to_dict() for it in sorted(store._items_by_key.values(), key=lambda x: x.book_key)],
            "shelves": [s.to_dict() for s in shelves_list],
            "book_shelves": links,
            "book_highlights": highlights,
            "device_book_links": device_links,
            "smart_shelves": smart_shelves,
            "web_feeds": web_feeds,
            "web_feed_items": web_feed_items,
            "digest_recipes": digest_recipes,
            "digest_runs": digest_runs,
        }


def export_state_json(store: UserStateStore, filepath: str) -> dict:
    """Атомарно экспортирует полное состояние в JSON-файл."""
    payload = export_state_to_dict(store)
    atomic_write_text(filepath, json.dumps(payload, ensure_ascii=False, indent=2))
    return {
        "items": len(payload["reading_items"]),
        "shelves": len(payload["shelves"]),
        "links": len(payload["book_shelves"]),
        "highlights": len(payload["book_highlights"]),
        "smart_shelves": len(payload["smart_shelves"]),
        "web_feeds": len(payload["web_feeds"]),
        "web_feed_items": len(payload["web_feed_items"]),
        "digest_recipes": len(payload["digest_recipes"]),
        "digest_runs": len(payload["digest_runs"]),
    }


def import_state_from_dict(store: UserStateStore, payload: dict, *, mode: str = "merge") -> dict:
    """Импортирует состояние из словаря JSON в режиме ``merge`` (по ``updated_at``) или ``overwrite``."""
    from core.user_state import (
        VALID_DELIVERY_CHANNELS,
        VALID_DIGEST_RUN_STATUSES,
        VALID_FEED_ITEM_SOURCES,
        VALID_FEED_ITEM_STATES,
        VALID_FEED_KINDS,
        VALID_HIGHLIGHT_KINDS,
        VALID_LINK_CONFIDENCES,
        VALID_MARK_DELIVERED_STATES,
        VALID_READING_STATUSES,
        VALID_SCHEDULE_KINDS,
        BookHighlight,
        ReadingItem,
        Shelf,
        SmartShelf,
        normalize_digest_max_articles,
        normalize_int_list_json,
        normalize_json_object,
        normalize_smart_shelf_max_items,
        normalize_smart_shelf_rules_json,
        normalize_smart_shelf_scope_json,
        normalize_smart_shelf_sort,
        sanitize_shelf_color,
        utc_now_iso,
    )
    from core.web_articles.library_store import _normalize_url_for_dedup

    if not isinstance(payload, dict):
        raise ValueError("Backup JSON root must be an object")
    if mode not in ("merge", "overwrite"):
        raise ValueError(f"Unsupported import mode: {mode!r}")

    raw_items = payload.get("reading_items")
    raw_shelves = payload.get("shelves")
    raw_links = payload.get("book_shelves")
    raw_highlights = payload.get("book_highlights")
    raw_dev_links = payload.get("device_book_links")
    raw_smart_shelves = payload.get("smart_shelves")
    raw_web_feeds = payload.get("web_feeds")
    raw_web_feed_items = payload.get("web_feed_items")
    raw_digest_recipes = payload.get("digest_recipes")
    raw_digest_runs = payload.get("digest_runs")
    if raw_items is not None and not isinstance(raw_items, list):
        raise ValueError("Invalid reading_items list in backup")
    if raw_shelves is not None and not isinstance(raw_shelves, list):
        raise ValueError("Invalid shelves list in backup")
    if raw_links is not None and not isinstance(raw_links, list):
        raise ValueError("Invalid book_shelves list in backup")
    if raw_highlights is not None and not isinstance(raw_highlights, list):
        raise ValueError("Invalid book_highlights list in backup")
    if raw_dev_links is not None and not isinstance(raw_dev_links, list):
        raise ValueError("Invalid device_book_links list in backup")
    if raw_smart_shelves is not None and not isinstance(raw_smart_shelves, list):
        raise ValueError("Invalid smart_shelves list in backup")
    if raw_web_feeds is not None and not isinstance(raw_web_feeds, list):
        raise ValueError("Invalid web_feeds list in backup")
    if raw_web_feed_items is not None and not isinstance(raw_web_feed_items, list):
        raise ValueError("Invalid web_feed_items list in backup")
    if raw_digest_recipes is not None and not isinstance(raw_digest_recipes, list):
        raise ValueError("Invalid digest_recipes list in backup")
    if raw_digest_runs is not None and not isinstance(raw_digest_runs, list):
        raise ValueError("Invalid digest_runs list in backup")

    # Предварительная валидация всех полей до изменения БД и кэша
    parsed_shelves: list[tuple[int | None, str, str, int]] = []
    for sh in (raw_shelves or []):
        if not isinstance(sh, dict):
            continue
        sname = str(sh.get("name") or "").strip()
        if not sname:
            continue
        old_sid: int | None = None
        if sh.get("id") is not None:
            try:
                old_sid = int(sh["id"])
            except (TypeError, ValueError):
                old_sid = None
        color = sanitize_shelf_color(sh.get("color_hex"))
        sort_order = _safe_int(sh.get("sort_order"), 0) or 0
        parsed_shelves.append((old_sid, sname, color, sort_order))

    parsed_items: list[ReadingItem] = []
    for raw in (raw_items or []):
        if not isinstance(raw, dict):
            continue
        bk = str(raw.get("book_key") or "").strip()
        st = str(raw.get("status") or "").strip()
        if not bk or st not in VALID_READING_STATUSES:
            continue
        inc_updated = str(raw.get("updated_at") or "").strip() or utc_now_iso()
        raw_rating = raw.get("rating")
        rating = None
        r_int = _safe_int(raw_rating, None)
        if r_int is not None and 1 <= r_int <= 5:
            rating = r_int
        pct = max(0, min(100, _safe_int(raw.get("progress_pct"), 0) or 0))
        parsed_items.append(
            ReadingItem(
                book_key=bk,
                fallback_fp=str(raw.get("fallback_fp") or "").strip(),
                status=st,
                rating=rating,
                progress_pct=pct,
                started_at=raw.get("started_at") or None,
                finished_at=raw.get("finished_at") or None,
                user_note=str(raw.get("user_note") or ""),
                source_device=raw.get("source_device") or None,
                updated_at=inc_updated,
            )
        )

    parsed_highlights: list[BookHighlight] = []
    for raw_hl in (raw_highlights or []):
        if not isinstance(raw_hl, dict):
            continue
        bk = str(raw_hl.get("book_key") or "").strip()
        src_dev = str(raw_hl.get("source_device") or "").strip()
        ext_uid = str(raw_hl.get("external_uid") or "").strip()
        if not bk or not src_dev or not ext_uid:
            continue
        kind = str(raw_hl.get("kind") or "highlight").strip()
        if kind not in VALID_HIGHLIGHT_KINDS:
            kind = "highlight"
        raw_pct = _safe_int(raw_hl.get("progress_pct"), None)
        pct = max(0, min(100, raw_pct)) if raw_pct is not None else None
        parsed_highlights.append(
            BookHighlight(
                id=None,
                book_key=bk,
                source_device=src_dev,
                external_uid=ext_uid,
                kind=kind,
                quote_text=str(raw_hl.get("quote_text") or ""),
                note_text=str(raw_hl.get("note_text") or ""),
                chapter=str(raw_hl.get("chapter") or ""),
                location=str(raw_hl.get("location") or ""),
                progress_pct=pct,
                color=str(raw_hl.get("color") or ""),
                created_at=raw_hl.get("created_at") or None,
                updated_at=str(raw_hl.get("updated_at") or "").strip() or utc_now_iso(),
                deleted=bool(raw_hl.get("deleted", False)),
            )
        )

    parsed_dev_links: list[tuple[str, str, str, str, str]] = []
    for raw_dl in (raw_dev_links or []):
        if not isinstance(raw_dl, dict):
            continue
        fam = str(raw_dl.get("device_family") or "").strip().lower()
        ext_id = str(raw_dl.get("external_id") or "").strip()
        bk = str(raw_dl.get("book_key") or "").strip()
        if not fam or not ext_id or not bk:
            continue
        conf = str(raw_dl.get("confidence") or "exact").strip().lower()
        if conf not in VALID_LINK_CONFIDENCES:
            conf = "exact"
        upd = str(raw_dl.get("updated_at") or "").strip() or utc_now_iso()
        parsed_dev_links.append((fam, ext_id, bk, conf, upd))

    parsed_smart_shelves: list[tuple[str, str, int, str, str, str, int, str]] = []
    for raw_ss in (raw_smart_shelves or []):
        if not isinstance(raw_ss, dict):
            continue
        ss_name = str(raw_ss.get("name") or "").strip()
        if not ss_name:
            continue
        try:
            rules_str = normalize_smart_shelf_rules_json(raw_ss.get("rules_json"))
            scope_str = normalize_smart_shelf_scope_json(raw_ss.get("scope_json"))
        except ValueError:
            continue
        ss_color = sanitize_shelf_color(raw_ss.get("color_hex"))
        ss_order = _safe_int(raw_ss.get("sort_order"), 0) or 0
        ss_sort = normalize_smart_shelf_sort(raw_ss.get("sort_by"))
        ss_max = normalize_smart_shelf_max_items(_safe_int(raw_ss.get("max_items"), None))
        ss_upd = str(raw_ss.get("updated_at") or "").strip() or utc_now_iso()
        parsed_smart_shelves.append((ss_name, ss_color, ss_order, rules_str, scope_str, ss_sort, ss_max, ss_upd))

    parsed_web_feeds: list[tuple[int | None, str, str, str, str, str, int, str, str, str | None, str, str, str]] = []
    for raw_wf in (raw_web_feeds or []):
        if not isinstance(raw_wf, dict):
            continue
        wf_url = str(raw_wf.get("url") or "").strip()
        if not wf_url:
            continue
        wf_title = str(raw_wf.get("title") or "").strip() or wf_url
        wf_kind = str(raw_wf.get("feed_kind") or "rss").strip().lower()
        if wf_kind not in VALID_FEED_KINDS:
            wf_kind = "rss"
        old_fid = _safe_int(raw_wf.get("id"), None)
        wf_created = str(raw_wf.get("created_at") or "").strip() or utc_now_iso()
        wf_updated = str(raw_wf.get("updated_at") or "").strip() or wf_created
        parsed_web_feeds.append((
            old_fid,
            wf_url,
            str(raw_wf.get("site_url") or "").strip(),
            wf_title,
            str(raw_wf.get("folder") or "").strip(),
            wf_kind,
            1 if raw_wf.get("enabled", True) else 0,
            str(raw_wf.get("etag") or ""),
            str(raw_wf.get("last_modified") or ""),
            raw_wf.get("last_fetched_at") or None,
            str(raw_wf.get("last_error") or ""),
            wf_created,
            wf_updated,
        ))

    parsed_web_feed_items: list[dict] = []
    for raw_wfi in (raw_web_feed_items or []):
        if not isinstance(raw_wfi, dict):
            continue
        item_url = str(raw_wfi.get("url") or "").strip()
        if not item_url:
            continue
        norm_u = str(raw_wfi.get("norm_url") or "").strip() or _normalize_url_for_dedup(item_url) or item_url.lower()
        src_kind = str(raw_wfi.get("source_kind") or "rss").strip().lower()
        if src_kind not in VALID_FEED_ITEM_SOURCES:
            src_kind = "rss"
        item_state = str(raw_wfi.get("state") or "inbox").strip().lower()
        if item_state not in VALID_FEED_ITEM_STATES:
            item_state = "inbox"
        fetched_at = str(raw_wfi.get("fetched_at") or "").strip() or utc_now_iso()
        updated_at = str(raw_wfi.get("updated_at") or "").strip() or fetched_at
        parsed_web_feed_items.append({
            "old_feed_id": _safe_int(raw_wfi.get("feed_id"), None),
            "source_kind": src_kind,
            "guid": str(raw_wfi.get("guid") or "").strip(),
            "url": item_url,
            "norm_url": norm_u,
            "title": str(raw_wfi.get("title") or "").strip() or item_url,
            "author": str(raw_wfi.get("author") or "").strip(),
            "domain": str(raw_wfi.get("domain") or "").strip(),
            "site_name": str(raw_wfi.get("site_name") or "").strip(),
            "excerpt": str(raw_wfi.get("excerpt") or ""),
            "content_html": str(raw_wfi.get("content_html") or ""),
            "word_count": max(0, _safe_int(raw_wfi.get("word_count"), 0) or 0),
            "reading_minutes": max(1, _safe_int(raw_wfi.get("reading_minutes"), 1) or 1),
            "state": item_state,
            "local_fb2_path": str(raw_wfi.get("local_fb2_path") or "").strip(),
            "published_at": str(raw_wfi.get("published_at") or "").strip(),
            "fetched_at": fetched_at,
            "updated_at": updated_at,
        })

    parsed_digest_recipes: list[dict] = []
    for raw_dr in (raw_digest_recipes or []):
        if not isinstance(raw_dr, dict):
            continue
        dr_name = str(raw_dr.get("name") or "").strip()
        if not dr_name:
            continue
        sk = str(raw_dr.get("schedule_kind") or "daily").strip().lower()
        if sk not in VALID_SCHEDULE_KINDS:
            sk = "daily"
        dc = str(raw_dr.get("delivery_channel") or "usb_pending").strip().lower()
        if dc not in VALID_DELIVERY_CHANNELS:
            dc = "usb_pending"
        md = str(raw_dr.get("mark_delivered_state") or "delivered").strip().lower()
        if md not in VALID_MARK_DELIVERED_STATES:
            md = "delivered"
        try:
            sched_json = normalize_json_object(raw_dr.get("schedule_config_json"))
            filter_json = normalize_json_object(raw_dr.get("source_filter_json"))
        except ValueError:
            continue
        dr_created = str(raw_dr.get("created_at") or "").strip() or utc_now_iso()
        dr_updated = str(raw_dr.get("updated_at") or "").strip() or dr_created
        parsed_digest_recipes.append({
            "old_id": _safe_int(raw_dr.get("id"), None),
            "name": dr_name,
            "enabled": 1 if raw_dr.get("enabled", True) else 0,
            "schedule_kind": sk,
            "schedule_config_json": sched_json,
            "source_filter_json": filter_json,
            "max_articles": normalize_digest_max_articles(_safe_int(raw_dr.get("max_articles"), None)),
            "include_images": 1 if raw_dr.get("include_images", True) else 0,
            "footnotes_for_links": 1 if raw_dr.get("footnotes_for_links", False) else 0,
            "output_format": str(raw_dr.get("output_format") or "").strip().lower(),
            "delivery_channel": dc,
            "mark_delivered_state": md,
            "last_run_at": raw_dr.get("last_run_at") or None,
            "created_at": dr_created,
            "updated_at": dr_updated,
        })

    parsed_digest_runs: list[dict] = []
    for raw_run in (raw_digest_runs or []):
        if not isinstance(raw_run, dict):
            continue
        run_title = str(raw_run.get("title") or "").strip()
        if not run_title:
            continue
        ds = str(raw_run.get("delivery_status") or "created").strip().lower()
        if ds not in VALID_DIGEST_RUN_STATUSES:
            ds = "created"
        try:
            ids_json = normalize_int_list_json(raw_run.get("item_ids_json"))
        except ValueError:
            ids_json = "[]"
        parsed_digest_runs.append({
            "old_recipe_id": _safe_int(raw_run.get("recipe_id"), None),
            "title": run_title,
            "articles_count": max(0, _safe_int(raw_run.get("articles_count"), 0) or 0),
            "reading_minutes": max(0, _safe_int(raw_run.get("reading_minutes"), 0) or 0),
            "item_ids_json": ids_json,
            "fb2_path": str(raw_run.get("fb2_path") or "").strip(),
            "converted_path": str(raw_run.get("converted_path") or "").strip(),
            "output_format": str(raw_run.get("output_format") or "").strip().lower(),
            "delivery_channel": str(raw_run.get("delivery_channel") or "").strip().lower(),
            "delivery_status": ds,
            "error_text": str(raw_run.get("error_text") or ""),
            "created_at": str(raw_run.get("created_at") or "").strip() or utc_now_iso(),
            "delivered_at": raw_run.get("delivered_at") or None,
        })

    imported_items = 0
    skipped_older = 0
    imported_shelves = 0
    imported_links = 0
    imported_highlights = 0
    imported_smart_shelves = 0
    imported_web_feeds = 0
    imported_web_feed_items = 0
    imported_digest_recipes = 0
    imported_digest_runs = 0

    with store._lock:
        conn = store._ensure_open_and_loaded()
        try:
            with conn:
                if mode == "overwrite":
                    conn.execute("DELETE FROM book_shelves")
                    conn.execute("DELETE FROM shelves")
                    conn.execute("DELETE FROM reading_items")
                    conn.execute("DELETE FROM book_highlights")
                    conn.execute("DELETE FROM device_book_links")
                    conn.execute("DELETE FROM smart_shelves")
                    conn.execute("DELETE FROM digest_runs")
                    conn.execute("DELETE FROM digest_recipes")
                    conn.execute("DELETE FROM web_feed_items")
                    conn.execute("DELETE FROM web_feeds")
                    store._items_by_key.clear()
                    store._keys_by_fp.clear()
                    store._shelves.clear()
                    store._book_shelves.clear()
                    store._smart_shelves.clear()

                # 1. Полки (сопоставление по имени)
                name_to_id = {s.name: s.id for s in store._shelves.values()}
                old_id_to_name: dict[int, str] = {}
                for old_sid, sname, color, sort_order in parsed_shelves:
                    if old_sid is not None:
                        old_id_to_name[old_sid] = sname
                    if sname not in name_to_id:
                        cur = conn.execute(
                            "INSERT INTO shelves (name, color_hex, sort_order) VALUES (?, ?, ?)",
                            (sname, color, sort_order),
                        )
                        sid = int(cur.lastrowid)
                        name_to_id[sname] = sid
                        store._shelves[sid] = Shelf(id=sid, name=sname, color_hex=color, sort_order=sort_order)
                        imported_shelves += 1

                # 2. Записи чтения
                for item in parsed_items:
                    existing = store._items_by_key.get(item.book_key)
                    if mode == "merge" and existing is not None:
                        if existing.updated_at and item.updated_at <= existing.updated_at:
                            skipped_older += 1
                            continue
                    store._upsert_item_locked(conn, item)
                    imported_items += 1

                # 3. Привязки книг к полкам
                for lnk in (raw_links or []):
                    if not isinstance(lnk, dict):
                        continue
                    bk = str(lnk.get("book_key") or "").strip()
                    if not bk:
                        continue
                    sname = str(lnk.get("shelf_name") or "").strip()
                    if not sname and lnk.get("shelf_id") is not None:
                        try:
                            sname = old_id_to_name.get(int(lnk["shelf_id"]), "")
                        except (TypeError, ValueError):
                            sname = ""
                    sid = name_to_id.get(sname)
                    if sid is None:
                        continue
                    cur = conn.execute(
                        "INSERT OR IGNORE INTO book_shelves (book_key, shelf_id) VALUES (?, ?)",
                        (bk, sid),
                    )
                    if cur.rowcount > 0:
                        imported_links += 1
                    store._book_shelves.setdefault(bk, set()).add(sid)

                # 4. Цитаты и заметки
                for hl in parsed_highlights:
                    existing_hl = conn.execute(
                        "SELECT id, updated_at FROM book_highlights WHERE source_device = ? AND external_uid = ? LIMIT 1",
                        (hl.source_device, hl.external_uid),
                    ).fetchone()
                    if existing_hl is None:
                        conn.execute(
                            """
                            INSERT INTO book_highlights (
                                book_key, source_device, external_uid, kind,
                                quote_text, note_text, chapter, location,
                                progress_pct, color, created_at, updated_at, deleted
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                hl.book_key,
                                hl.source_device,
                                hl.external_uid,
                                hl.kind,
                                hl.quote_text,
                                hl.note_text,
                                hl.chapter,
                                hl.location,
                                hl.progress_pct,
                                hl.color,
                                hl.created_at,
                                hl.updated_at,
                                1 if hl.deleted else 0,
                            ),
                        )
                        imported_highlights += 1
                    elif mode == "overwrite" or not existing_hl["updated_at"] or hl.updated_at > str(existing_hl["updated_at"]):
                        conn.execute(
                            """
                            UPDATE book_highlights SET
                                book_key = ?, kind = ?, quote_text = ?, note_text = ?,
                                chapter = ?, location = ?, progress_pct = ?, color = ?,
                                created_at = ?, updated_at = ?, deleted = ?
                            WHERE id = ?
                            """,
                            (
                                hl.book_key,
                                hl.kind,
                                hl.quote_text,
                                hl.note_text,
                                hl.chapter,
                                hl.location,
                                hl.progress_pct,
                                hl.color,
                                hl.created_at,
                                hl.updated_at,
                                1 if hl.deleted else 0,
                                int(existing_hl["id"]),
                            ),
                        )
                        imported_highlights += 1

                # 5. Привязки устройств
                for fam, ext_id, bk, conf, upd in parsed_dev_links:
                    conn.execute(
                        """
                        INSERT INTO device_book_links (device_family, external_id, book_key, confidence, updated_at)
                        VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT(device_family, external_id) DO UPDATE SET
                            book_key = excluded.book_key,
                            confidence = excluded.confidence,
                            updated_at = excluded.updated_at
                        WHERE excluded.updated_at > device_book_links.updated_at
                        """,
                        (fam, ext_id, bk, conf, upd),
                    )

                # 6. Умные полки (сопоставление по имени и updated_at)
                ss_by_name = {s.name: s for s in store._smart_shelves.values()}
                for ss_name, ss_color, ss_order, rules_str, scope_str, ss_sort, ss_max, ss_upd in parsed_smart_shelves:
                    existing_ss = ss_by_name.get(ss_name)
                    if existing_ss is None:
                        cur = conn.execute(
                            """
                            INSERT INTO smart_shelves (
                                name, color_hex, sort_order, rules_json,
                                scope_json, sort_by, max_items, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (ss_name, ss_color, ss_order, rules_str, scope_str, ss_sort, ss_max, ss_upd),
                        )
                        new_sid = int(cur.lastrowid)
                        created_ss = SmartShelf(
                            id=new_sid,
                            name=ss_name,
                            color_hex=ss_color,
                            sort_order=ss_order,
                            rules_json=rules_str,
                            scope_json=scope_str,
                            sort_by=ss_sort,
                            max_items=ss_max,
                            updated_at=ss_upd,
                        )
                        store._smart_shelves[new_sid] = created_ss
                        ss_by_name[ss_name] = created_ss
                        imported_smart_shelves += 1
                    elif mode == "overwrite" or not existing_ss.updated_at or ss_upd > existing_ss.updated_at:
                        conn.execute(
                            """
                            UPDATE smart_shelves SET
                                color_hex = ?, sort_order = ?, rules_json = ?,
                                scope_json = ?, sort_by = ?, max_items = ?, updated_at = ?
                            WHERE id = ?
                            """,
                            (ss_color, ss_order, rules_str, scope_str, ss_sort, ss_max, ss_upd, existing_ss.id),
                        )
                        updated_ss = SmartShelf(
                            id=existing_ss.id,
                            name=ss_name,
                            color_hex=ss_color,
                            sort_order=ss_order,
                            rules_json=rules_str,
                            scope_json=scope_str,
                            sort_by=ss_sort,
                            max_items=ss_max,
                            updated_at=ss_upd,
                        )
                        store._smart_shelves[existing_ss.id] = updated_ss
                        ss_by_name[ss_name] = updated_ss
                        imported_smart_shelves += 1

                # 7. Подписки RSS/Substack (сопоставление по url и updated_at)
                old_feed_id_map: dict[int, int] = {}
                for (
                    old_fid,
                    wf_url,
                    wf_site,
                    wf_title,
                    wf_folder,
                    wf_kind,
                    wf_enabled,
                    wf_etag,
                    wf_lm,
                    wf_fetched,
                    wf_err,
                    wf_created,
                    wf_updated,
                ) in parsed_web_feeds:
                    existing_wf = conn.execute(
                        "SELECT id, updated_at FROM web_feeds WHERE url = ? LIMIT 1",
                        (wf_url,),
                    ).fetchone()
                    if existing_wf is None:
                        cur = conn.execute(
                            """
                            INSERT INTO web_feeds (
                                url, site_url, title, folder, feed_kind, enabled,
                                etag, last_modified, last_fetched_at, last_error, created_at, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                wf_url,
                                wf_site,
                                wf_title,
                                wf_folder,
                                wf_kind,
                                wf_enabled,
                                wf_etag,
                                wf_lm,
                                wf_fetched,
                                wf_err,
                                wf_created,
                                wf_updated,
                            ),
                        )
                        new_fid = int(cur.lastrowid)
                        imported_web_feeds += 1
                    else:
                        new_fid = int(existing_wf["id"])
                        if mode == "overwrite" or not existing_wf["updated_at"] or wf_updated > str(existing_wf["updated_at"]):
                            conn.execute(
                                """
                                UPDATE web_feeds SET
                                    site_url = ?, title = ?, folder = ?, feed_kind = ?, enabled = ?,
                                    etag = ?, last_modified = ?, last_fetched_at = ?, last_error = ?, updated_at = ?
                                WHERE id = ?
                                """,
                                (
                                    wf_site,
                                    wf_title,
                                    wf_folder,
                                    wf_kind,
                                    wf_enabled,
                                    wf_etag,
                                    wf_lm,
                                    wf_fetched,
                                    wf_err,
                                    wf_updated,
                                    new_fid,
                                ),
                            )
                            imported_web_feeds += 1
                    if old_fid is not None:
                        old_feed_id_map[old_fid] = new_fid

                # 8. Статьи потока чтения (сопоставление по norm_url и updated_at)
                for wfi in parsed_web_feed_items:
                    mapped_fid = (
                        old_feed_id_map.get(wfi["old_feed_id"]) if wfi["old_feed_id"] is not None else None
                    )
                    existing_wfi = conn.execute(
                        "SELECT id, updated_at FROM web_feed_items WHERE norm_url = ? LIMIT 1",
                        (wfi["norm_url"],),
                    ).fetchone()
                    if existing_wfi is None:
                        conn.execute(
                            """
                            INSERT INTO web_feed_items (
                                feed_id, source_kind, guid, url, norm_url, title, author,
                                domain, site_name, excerpt, content_html, word_count,
                                reading_minutes, state, local_fb2_path, published_at, fetched_at, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                mapped_fid,
                                wfi["source_kind"],
                                wfi["guid"],
                                wfi["url"],
                                wfi["norm_url"],
                                wfi["title"],
                                wfi["author"],
                                wfi["domain"],
                                wfi["site_name"],
                                wfi["excerpt"],
                                wfi["content_html"],
                                wfi["word_count"],
                                wfi["reading_minutes"],
                                wfi["state"],
                                wfi["local_fb2_path"],
                                wfi["published_at"],
                                wfi["fetched_at"],
                                wfi["updated_at"],
                            ),
                        )
                        imported_web_feed_items += 1
                    elif (
                        mode == "overwrite"
                        or not existing_wfi["updated_at"]
                        or wfi["updated_at"] > str(existing_wfi["updated_at"])
                    ):
                        conn.execute(
                            """
                            UPDATE web_feed_items SET
                                feed_id = ?, source_kind = ?, guid = ?, url = ?, title = ?, author = ?,
                                domain = ?, site_name = ?, excerpt = ?, content_html = ?, word_count = ?,
                                reading_minutes = ?, state = ?, local_fb2_path = ?, published_at = ?, updated_at = ?
                            WHERE id = ?
                            """,
                            (
                                mapped_fid,
                                wfi["source_kind"],
                                wfi["guid"],
                                wfi["url"],
                                wfi["title"],
                                wfi["author"],
                                wfi["domain"],
                                wfi["site_name"],
                                wfi["excerpt"],
                                wfi["content_html"],
                                wfi["word_count"],
                                wfi["reading_minutes"],
                                wfi["state"],
                                wfi["local_fb2_path"],
                                wfi["published_at"],
                                wfi["updated_at"],
                                int(existing_wfi["id"]),
                            ),
                        )
                        imported_web_feed_items += 1

                # 9. Рецепты автодайджестов (сопоставление по name и updated_at)
                old_recipe_id_map: dict[int, int] = {}
                for dr in parsed_digest_recipes:
                    existing_dr = conn.execute(
                        "SELECT id, updated_at FROM digest_recipes WHERE name = ? LIMIT 1",
                        (dr["name"],),
                    ).fetchone()
                    if existing_dr is None:
                        cur = conn.execute(
                            """
                            INSERT INTO digest_recipes (
                                name, enabled, schedule_kind, schedule_config_json, source_filter_json,
                                max_articles, include_images, footnotes_for_links, output_format,
                                delivery_channel, mark_delivered_state, last_run_at, created_at, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                dr["name"],
                                dr["enabled"],
                                dr["schedule_kind"],
                                dr["schedule_config_json"],
                                dr["source_filter_json"],
                                dr["max_articles"],
                                dr["include_images"],
                                dr["footnotes_for_links"],
                                dr["output_format"],
                                dr["delivery_channel"],
                                dr["mark_delivered_state"],
                                dr["last_run_at"],
                                dr["created_at"],
                                dr["updated_at"],
                            ),
                        )
                        new_rid = int(cur.lastrowid)
                        imported_digest_recipes += 1
                    else:
                        new_rid = int(existing_dr["id"])
                        if (
                            mode == "overwrite"
                            or not existing_dr["updated_at"]
                            or dr["updated_at"] > str(existing_dr["updated_at"])
                        ):
                            conn.execute(
                                """
                                UPDATE digest_recipes SET
                                    enabled = ?, schedule_kind = ?, schedule_config_json = ?,
                                    source_filter_json = ?, max_articles = ?, include_images = ?,
                                    footnotes_for_links = ?, output_format = ?, delivery_channel = ?,
                                    mark_delivered_state = ?, last_run_at = ?, updated_at = ?
                                WHERE id = ?
                                """,
                                (
                                    dr["enabled"],
                                    dr["schedule_kind"],
                                    dr["schedule_config_json"],
                                    dr["source_filter_json"],
                                    dr["max_articles"],
                                    dr["include_images"],
                                    dr["footnotes_for_links"],
                                    dr["output_format"],
                                    dr["delivery_channel"],
                                    dr["mark_delivered_state"],
                                    dr["last_run_at"],
                                    dr["updated_at"],
                                    new_rid,
                                ),
                            )
                            imported_digest_recipes += 1
                    if dr["old_id"] is not None:
                        old_recipe_id_map[dr["old_id"]] = new_rid

                # 10. История выпусков дайджестов
                for run in parsed_digest_runs:
                    mapped_rid = (
                        old_recipe_id_map.get(run["old_recipe_id"]) if run["old_recipe_id"] is not None else None
                    )
                    if mode == "merge":
                        dup = conn.execute(
                            "SELECT 1 FROM digest_runs WHERE title = ? AND created_at = ? LIMIT 1",
                            (run["title"], run["created_at"]),
                        ).fetchone()
                        if dup is not None:
                            continue
                    conn.execute(
                        """
                        INSERT INTO digest_runs (
                            recipe_id, title, articles_count, reading_minutes, item_ids_json,
                            fb2_path, converted_path, output_format, delivery_channel,
                            delivery_status, error_text, created_at, delivered_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            mapped_rid,
                            run["title"],
                            run["articles_count"],
                            run["reading_minutes"],
                            run["item_ids_json"],
                            run["fb2_path"],
                            run["converted_path"],
                            run["output_format"],
                            run["delivery_channel"],
                            run["delivery_status"],
                            run["error_text"],
                            run["created_at"],
                            run["delivered_at"],
                        ),
                    )
                    imported_digest_runs += 1

                store._refresh_highlight_keys_locked(conn)
        except Exception:
            store._reload_cache_locked()
            raise

    return {
        "items": imported_items,
        "skipped_older": skipped_older,
        "shelves": imported_shelves,
        "links": imported_links,
        "highlights": imported_highlights,
        "smart_shelves": imported_smart_shelves,
        "web_feeds": imported_web_feeds,
        "web_feed_items": imported_web_feed_items,
        "digest_recipes": imported_digest_recipes,
        "digest_runs": imported_digest_runs,
    }


def import_state_json(store: UserStateStore, filepath: str, *, mode: str = "merge") -> dict:
    """Импортирует состояние из JSON-файла в режиме ``merge`` или ``overwrite``."""
    with open(filepath, encoding="utf-8-sig") as f:
        payload = json.load(f)
    return import_state_from_dict(store, payload, mode=mode)


def export_state_csv(
    store: UserStateStore,
    filepath: str,
    *,
    metadata_resolver: Callable[[list[str]], dict[str, dict]] | None = None,
) -> int:
    """Экспортирует отмеченные книги в UTF-8 CSV (совместимо с Goodreads / LiveLib / таблицами)."""
    from core.user_state import CSV_EXPORT_COLUMNS

    with store._lock:
        items = sorted(store._items_by_key.values(), key=lambda x: x.book_key)
        shelf_name_by_id = {s.id: s.name for s in store._shelves.values()}
        shelves_map = {
            it.book_key: ", ".join(
                sorted(
                    shelf_name_by_id[sid]
                    for sid in store._book_shelves.get(it.book_key, ())
                    if sid in shelf_name_by_id
                )
            )
            for it in items
        }

    meta_by_key: dict[str, dict] = {}
    if metadata_resolver is not None and items:
        try:
            resolved = metadata_resolver([it.book_key for it in items])
            if isinstance(resolved, dict):
                meta_by_key = resolved
        except Exception as e:
            logger.warning("Не удалось обогатить метаданные при экспорте CSV: %s", e)

    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(CSV_EXPORT_COLUMNS)
    for it in items:
        meta = meta_by_key.get(it.book_key) or {}
        date_read = (it.finished_at or "")[:10] if it.finished_at else ""
        writer.writerow([
            _safe_csv_cell(meta.get("title") or it.book_key),
            _safe_csv_cell(meta.get("author") or ""),
            _safe_csv_cell(meta.get("series") or ""),
            _safe_csv_cell(meta.get("serno") or ""),
            _safe_csv_cell(it.status),
            "" if it.rating is None else str(it.rating),
            date_read,
            _safe_csv_cell(shelves_map.get(it.book_key, "")),
            _safe_csv_cell(it.user_note or ""),
        ])
    atomic_write_text(filepath, buf.getvalue(), encoding="utf-8")
    return len(items)
