"""Модели и миксин хранилища умных полок и снимка инвентаря ридера для UserStateStore."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass

DEFAULT_SMART_SHELF_COLOR = "#4A90E2"
DEFAULT_SMART_SHELF_SCOPE: tuple[str, ...] = ("inpx", "local", "online")
VALID_SMART_SHELF_SCOPES: frozenset[str] = frozenset(DEFAULT_SMART_SHELF_SCOPE)
DEFAULT_SMART_SHELF_SORT = "author_title"
VALID_SMART_SHELF_SORTS: tuple[str, ...] = (
    "author_title",
    "title",
    "series",
    "updated_desc",
    "rating_desc",
    "reading_minutes_asc",
)
DEFAULT_SMART_SHELF_MAX_ITEMS = 200
MAX_SMART_SHELF_ITEMS_LIMIT = 500
DEFAULT_SMART_SHELF_RULES_JSON = '{"match": "all", "conditions": []}'
DEFAULT_SMART_SHELF_SCOPE_JSON = '["inpx", "local", "online"]'


def normalize_smart_shelf_rules_json(rules: str | dict | None) -> str:
    """Валидирует и сериализует JSON-описание правил умной полки (структура ``{match, conditions}``)."""
    if rules is None:
        return DEFAULT_SMART_SHELF_RULES_JSON
    if isinstance(rules, str):
        raw = rules.strip()
        if not raw:
            return DEFAULT_SMART_SHELF_RULES_JSON
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid smart shelf rules JSON: {exc}") from exc
    elif isinstance(rules, dict):
        parsed = rules
    else:
        raise ValueError("Smart shelf rules must be a JSON string or dict")

    if not isinstance(parsed, dict):
        raise ValueError("Smart shelf rules root must be a JSON object")

    match_mode = str(parsed.get("match") or "all").strip().lower()
    if match_mode not in ("all", "any"):
        match_mode = "all"

    raw_conditions = parsed.get("conditions")
    if raw_conditions is None:
        clean_conditions: list[dict] = []
    elif isinstance(raw_conditions, list):
        clean_conditions = [dict(c) for c in raw_conditions if isinstance(c, dict)]
    else:
        raise ValueError("Smart shelf rules 'conditions' must be a list")

    return json.dumps({"match": match_mode, "conditions": clean_conditions}, ensure_ascii=False)


def normalize_smart_shelf_scope_json(scope: str | Iterable[str] | None) -> str:
    """Нормализует область источников умной полки к JSON-массиву допустимых значений."""
    if scope is None:
        return DEFAULT_SMART_SHELF_SCOPE_JSON
    if isinstance(scope, str):
        raw = scope.strip()
        if not raw:
            return DEFAULT_SMART_SHELF_SCOPE_JSON
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid smart shelf scope JSON: {exc}") from exc
        if not isinstance(parsed, list):
            raise ValueError("Smart shelf scope must be a JSON list")
        items = parsed
    else:
        items = list(scope)

    clean: list[str] = []
    for entry in items:
        val = str(entry or "").strip().lower()
        if val in VALID_SMART_SHELF_SCOPES and val not in clean:
            clean.append(val)
    if not clean:
        clean = list(DEFAULT_SMART_SHELF_SCOPE)
    return json.dumps(clean, ensure_ascii=False)


def normalize_smart_shelf_sort(sort_by: str | None) -> str:
    val = str(sort_by or "").strip().lower()
    return val if val in VALID_SMART_SHELF_SORTS else DEFAULT_SMART_SHELF_SORT


def normalize_smart_shelf_max_items(max_items: int | None) -> int:
    if max_items is None:
        return DEFAULT_SMART_SHELF_MAX_ITEMS
    try:
        num = int(max_items)
    except (TypeError, ValueError):
        return DEFAULT_SMART_SHELF_MAX_ITEMS
    return max(1, min(MAX_SMART_SHELF_ITEMS_LIMIT, num))


@dataclass(frozen=True)
class SmartShelf:
    id: int
    name: str
    color_hex: str = DEFAULT_SMART_SHELF_COLOR
    sort_order: int = 0
    rules_json: str = DEFAULT_SMART_SHELF_RULES_JSON
    scope_json: str = DEFAULT_SMART_SHELF_SCOPE_JSON
    sort_by: str = DEFAULT_SMART_SHELF_SORT
    max_items: int = DEFAULT_SMART_SHELF_MAX_ITEMS
    updated_at: str = ""

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "color_hex": self.color_hex,
            "sort_order": self.sort_order,
            "rules_json": self.rules_json,
            "scope_json": self.scope_json,
            "sort_by": self.sort_by,
            "max_items": self.max_items,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True)
class DeviceInventorySummary:
    device_id: str
    device_name: str
    keys_count: int
    updated_at: str = ""

    def to_dict(self) -> dict:
        return {
            "device_id": self.device_id,
            "device_name": self.device_name,
            "keys_count": self.keys_count,
            "updated_at": self.updated_at,
        }


def _row_to_smart_shelf(row: sqlite3.Row) -> SmartShelf:
    from core.user_state import sanitize_shelf_color

    return SmartShelf(
        id=int(row["id"]),
        name=str(row["name"]),
        color_hex=sanitize_shelf_color(row["color_hex"]),
        sort_order=int(row["sort_order"] or 0),
        rules_json=str(row["rules_json"] or DEFAULT_SMART_SHELF_RULES_JSON),
        scope_json=str(row["scope_json"] or DEFAULT_SMART_SHELF_SCOPE_JSON),
        sort_by=normalize_smart_shelf_sort(row["sort_by"]),
        max_items=normalize_smart_shelf_max_items(row["max_items"]),
        updated_at=str(row["updated_at"] or ""),
    )


class UserStateSmartShelvesMixin:
    """Миксин CRUD-операций умных полок, инвентаря ридера и кэша книг с цитатами."""

    def _refresh_highlight_keys_locked(self, conn: sqlite3.Connection) -> None:
        rows = conn.execute("SELECT DISTINCT book_key FROM book_highlights WHERE deleted = 0").fetchall()
        self._highlight_book_keys = {str(r["book_key"]) for r in rows if r["book_key"]}

    def _rebuild_device_inventory_union_locked(self) -> None:
        merged: set[str] = set()
        for keys in self._device_inventory_by_device.values():
            merged.update(keys)
        self._device_inventory_keys = merged

    # --- Кэш книг с цитатами (O(1)) ---

    def has_highlights(self, book_key_or_row: str | dict) -> bool:
        """Возвращает True, если у книги есть хотя бы одна активная (не удалённая) цитата/заметка."""
        key, fp = self._normalize_target(book_key_or_row)
        with self._lock:
            if key in self._highlight_book_keys:
                return True
            if fp and fp != key and fp in self._highlight_book_keys:
                return True
            return False

    def get_books_with_highlights(self) -> set[str]:
        """Возвращает множество ``book_key``, у которых есть активные цитаты/заметки."""
        with self._lock:
            return set(self._highlight_book_keys)

    # --- Умные полки (CRUD) ---

    def list_smart_shelves(self) -> list[SmartShelf]:
        with self._lock:
            return sorted(self._smart_shelves.values(), key=lambda s: (s.sort_order, s.name.lower(), s.id))

    def get_smart_shelf(self, shelf_id: int) -> SmartShelf | None:
        with self._lock:
            return self._smart_shelves.get(int(shelf_id))

    def create_smart_shelf(
        self,
        name: str,
        *,
        rules: str | dict | None = None,
        scope: str | Iterable[str] | None = None,
        color_hex: str = DEFAULT_SMART_SHELF_COLOR,
        sort_order: int | None = None,
        sort_by: str = DEFAULT_SMART_SHELF_SORT,
        max_items: int = DEFAULT_SMART_SHELF_MAX_ITEMS,
        now_iso: str | None = None,
    ) -> SmartShelf:
        from core.user_state import sanitize_shelf_color, utc_now_iso

        clean_name = str(name or "").strip()
        if not clean_name:
            raise ValueError("Smart shelf name must not be empty")
        color = sanitize_shelf_color(color_hex)
        rules_str = normalize_smart_shelf_rules_json(rules)
        scope_str = normalize_smart_shelf_scope_json(scope)
        eff_sort = normalize_smart_shelf_sort(sort_by)
        eff_max = normalize_smart_shelf_max_items(max_items)
        ts = now_iso or utc_now_iso()

        with self._lock:
            conn = self._ensure_open_and_loaded()
            if sort_order is None:
                sort_order = max((s.sort_order for s in self._smart_shelves.values()), default=-1) + 1
            eff_order = int(sort_order)
            with conn:
                cur = conn.execute(
                    """
                    INSERT INTO smart_shelves (
                        name, color_hex, sort_order, rules_json, scope_json, sort_by, max_items, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (clean_name, color, eff_order, rules_str, scope_str, eff_sort, eff_max, ts),
                )
                sid = int(cur.lastrowid)
            shelf = SmartShelf(
                id=sid,
                name=clean_name,
                color_hex=color,
                sort_order=eff_order,
                rules_json=rules_str,
                scope_json=scope_str,
                sort_by=eff_sort,
                max_items=eff_max,
                updated_at=ts,
            )
            self._smart_shelves[sid] = shelf
            return shelf

    def update_smart_shelf(
        self,
        shelf_id: int,
        *,
        name: str | None = None,
        rules: str | dict | None = None,
        scope: str | Iterable[str] | None = None,
        color_hex: str | None = None,
        sort_order: int | None = None,
        sort_by: str | None = None,
        max_items: int | None = None,
        now_iso: str | None = None,
    ) -> SmartShelf:
        from core.user_state import sanitize_shelf_color, utc_now_iso

        sid = int(shelf_id)
        ts = now_iso or utc_now_iso()
        with self._lock:
            conn = self._ensure_open_and_loaded()
            old = self._smart_shelves.get(sid)
            if old is None:
                raise KeyError(f"Smart shelf not found: {sid}")

            eff_name = old.name if name is None else str(name).strip()
            if not eff_name:
                raise ValueError("Smart shelf name must not be empty")
            eff_color = old.color_hex if color_hex is None else sanitize_shelf_color(color_hex)
            eff_order = old.sort_order if sort_order is None else int(sort_order)
            eff_rules = old.rules_json if rules is None else normalize_smart_shelf_rules_json(rules)
            eff_scope = old.scope_json if scope is None else normalize_smart_shelf_scope_json(scope)
            eff_sort = old.sort_by if sort_by is None else normalize_smart_shelf_sort(sort_by)
            eff_max = old.max_items if max_items is None else normalize_smart_shelf_max_items(max_items)

            with conn:
                conn.execute(
                    """
                    UPDATE smart_shelves SET
                        name = ?, color_hex = ?, sort_order = ?, rules_json = ?,
                        scope_json = ?, sort_by = ?, max_items = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (eff_name, eff_color, eff_order, eff_rules, eff_scope, eff_sort, eff_max, ts, sid),
                )
            updated = SmartShelf(
                id=sid,
                name=eff_name,
                color_hex=eff_color,
                sort_order=eff_order,
                rules_json=eff_rules,
                scope_json=eff_scope,
                sort_by=eff_sort,
                max_items=eff_max,
                updated_at=ts,
            )
            self._smart_shelves[sid] = updated
            return updated

    def delete_smart_shelf(self, shelf_id: int) -> bool:
        sid = int(shelf_id)
        with self._lock:
            conn = self._ensure_open_and_loaded()
            with conn:
                cur = conn.execute("DELETE FROM smart_shelves WHERE id = ?", (sid,))
            self._smart_shelves.pop(sid, None)
            return cur.rowcount > 0

    # --- Персистентный снимок инвентаря ридера (device_inventory) ---

    def replace_device_inventory(
        self,
        device_id: str,
        device_name: str,
        match_keys: Iterable[str],
        *,
        now_iso: str | None = None,
    ) -> int:
        """Атомарно заменяет снимок ключей книг на указанном устройстве и обновляет кэш."""
        from core.user_state import utc_now_iso

        did = str(device_id or "").strip()
        if not did:
            raise ValueError("device_id must not be empty")
        dname = str(device_name or "").strip()
        ts = now_iso or utc_now_iso()
        clean_keys = sorted({str(k or "").strip() for k in (match_keys or ()) if str(k or "").strip()})

        with self._lock:
            conn = self._ensure_open_and_loaded()
            try:
                with conn:
                    conn.execute("DELETE FROM device_inventory WHERE device_id = ?", (did,))
                    if clean_keys:
                        conn.executemany(
                            """
                            INSERT INTO device_inventory (device_id, device_name, match_key, updated_at)
                            VALUES (?, ?, ?, ?)
                            """,
                            [(did, dname, mk, ts) for mk in clean_keys],
                        )
                if clean_keys:
                    self._device_inventory_by_device[did] = set(clean_keys)
                else:
                    self._device_inventory_by_device.pop(did, None)
                self._rebuild_device_inventory_union_locked()
            except Exception:
                self._reload_cache_locked()
                raise
            return len(clean_keys)

    def clear_device_inventory(self, device_id: str | None = None) -> int:
        """Удаляет сохранённый снимок инвентаря для указанного устройства (или всех устройств)."""
        with self._lock:
            conn = self._ensure_open_and_loaded()
            try:
                with conn:
                    if device_id is None:
                        cur = conn.execute("DELETE FROM device_inventory")
                        self._device_inventory_by_device.clear()
                    else:
                        did = str(device_id or "").strip()
                        if not did:
                            return 0
                        cur = conn.execute("DELETE FROM device_inventory WHERE device_id = ?", (did,))
                        self._device_inventory_by_device.pop(did, None)
                self._rebuild_device_inventory_union_locked()
                return cur.rowcount
            except Exception:
                self._reload_cache_locked()
                raise

    def get_device_inventory_keys(self, device_id: str | None = None) -> set[str]:
        """Возвращает сохранённые ключи сопоставления книг на ридере (O(1) из in-memory кэша)."""
        with self._lock:
            if device_id is None:
                return set(self._device_inventory_keys)
            did = str(device_id or "").strip()
            return set(self._device_inventory_by_device.get(did, ()))

    def list_device_inventory_devices(self) -> list[DeviceInventorySummary]:
        """Возвращает сводку по всем устройствам, для которых сохранён снимок инвентаря."""
        with self._lock:
            conn = self._ensure_open_and_loaded()
            rows = conn.execute(
                """
                SELECT
                    device_id,
                    MAX(device_name) AS device_name,
                    COUNT(*) AS keys_count,
                    MAX(updated_at) AS updated_at
                FROM device_inventory
                GROUP BY device_id
                ORDER BY updated_at DESC, device_id
                """
            ).fetchall()
            return [
                DeviceInventorySummary(
                    device_id=str(r["device_id"]),
                    device_name=str(r["device_name"] or ""),
                    keys_count=int(r["keys_count"] or 0),
                    updated_at=str(r["updated_at"] or ""),
                )
                for r in rows
            ]
