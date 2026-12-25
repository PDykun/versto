"""Headless-движок правил, пресетов и вычисления умных полок (Smart Shelves) поверх INPX, локальных и онлайн-библиотек."""

from __future__ import annotations

import json
import os
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from core.logger import get_logger
from core.online_libraries.models import (
    MEDIA_TYPE_AUDIO,
    MEDIA_TYPE_COMIC,
    MEDIA_TYPE_TEXT,
    PROVIDER_LOCAL_FOLDER,
    RemoteBook,
    get_book_local_files,
    parse_series_index_int,
    sanitize_source_id,
)
from core.reader_sync.matcher import _parse_filename_candidates, _strip_book_extension
from core.user_state import (
    DEFAULT_SMART_SHELF_COLOR,
    DEFAULT_SMART_SHELF_MAX_ITEMS,
    DEFAULT_SMART_SHELF_SCOPE,
    DEFAULT_SMART_SHELF_SORT,
    SmartShelf,
    UserStateStore,
    make_book_key,
    make_fallback_fp,
    normalize_book_text,
    normalize_smart_shelf_max_items,
    normalize_smart_shelf_rules_json,
    normalize_smart_shelf_scope_json,
    normalize_smart_shelf_sort,
)
from core.web_articles.models import WEB_ARTICLES_INDEX_FILE, WEB_ARTICLES_SOURCE_ID

logger = get_logger("smart_shelves")

VALID_RULE_FIELDS: frozenset[str] = frozenset(
    {
        "status",
        "rating",
        "progress_pct",
        "series",
        "author",
        "title",
        "genre",
        "lang",
        "format",
        "media_type",
        "source_kind",
        "source_id",
        "shelf",
        "has_highlights",
        "has_note",
        "on_reader",
        "downloaded",
        "reading_minutes",
        "size_kb",
        "is_web_article",
    }
)

VALID_RULE_OPS: frozenset[str] = frozenset(
    {
        "eq",
        "neq",
        "in",
        "not_in",
        "contains",
        "not_contains",
        "gt",
        "gte",
        "lt",
        "lte",
        "is_true",
        "is_false",
        "is_empty",
        "not_empty",
    }
)


@dataclass(frozen=True)
class SmartShelfCondition:
    """Одно атомарное условие правила умной полки."""

    field: str
    op: str
    value: Any = None


@dataclass(frozen=True)
class SmartShelfRuleSet:
    """Разобранный набор правил умной полки (``match`` + кортеж условий)."""

    match: str = "all"  # "all" | "any"
    conditions: tuple[SmartShelfCondition, ...] = ()


@dataclass(frozen=True)
class SmartShelfPreset:
    """Встроенный шаблон умной полки для быстрого создания в UI."""

    preset_id: str
    title_key: str
    default_name: str
    color_hex: str
    rules: dict[str, Any]
    scope: tuple[str, ...] = DEFAULT_SMART_SHELF_SCOPE
    sort_by: str = DEFAULT_SMART_SHELF_SORT
    max_items: int = DEFAULT_SMART_SHELF_MAX_ITEMS


SMART_SHELF_PRESETS: tuple[SmartShelfPreset, ...] = (
    SmartShelfPreset(
        preset_id="unread_in_series",
        title_key="smart_shelves.preset_unread_in_series",
        default_name="Непрочитанное в серии",
        color_hex="#4A90E2",
        rules={
            "match": "all",
            "conditions": [
                {"field": "series", "op": "not_empty"},
                {"field": "status", "op": "eq", "value": "unread"},
            ],
        },
        scope=("inpx", "local", "online"),
        sort_by="series",
        max_items=200,
    ),
    SmartShelfPreset(
        preset_id="comics_not_on_reader",
        title_key="smart_shelves.preset_comics_not_on_reader",
        default_name="Комиксы не на ридере",
        color_hex="#E67E22",
        rules={
            "match": "all",
            "conditions": [
                {"field": "media_type", "op": "eq", "value": MEDIA_TYPE_COMIC},
                {"field": "on_reader", "op": "is_false"},
            ],
        },
        scope=("local", "online"),
        sort_by="author_title",
        max_items=200,
    ),
    SmartShelfPreset(
        preset_id="short_articles",
        title_key="smart_shelves.preset_short_articles",
        default_name="Короткие статьи (< 15 мин)",
        color_hex="#16A085",
        rules={
            "match": "all",
            "conditions": [
                {"field": "is_web_article", "op": "is_true"},
                {"field": "reading_minutes", "op": "lte", "value": 15},
                {"field": "status", "op": "eq", "value": "unread"},
            ],
        },
        scope=("local",),
        sort_by="reading_minutes_asc",
        max_items=200,
    ),
    SmartShelfPreset(
        preset_id="with_highlights",
        title_key="smart_shelves.preset_with_highlights",
        default_name="С цитатами",
        color_hex="#9B59B6",
        rules={
            "match": "all",
            "conditions": [
                {"field": "has_highlights", "op": "is_true"},
            ],
        },
        scope=("inpx", "local", "online"),
        sort_by="updated_desc",
        max_items=200,
    ),
    SmartShelfPreset(
        preset_id="top_rated",
        title_key="smart_shelves.preset_top_rated",
        default_name="Высокий рейтинг (4–5★)",
        color_hex="#F1C40F",
        rules={
            "match": "all",
            "conditions": [
                {"field": "rating", "op": "gte", "value": 4},
            ],
        },
        scope=("inpx", "local", "online"),
        sort_by="rating_desc",
        max_items=200,
    ),
    SmartShelfPreset(
        preset_id="reading_not_on_reader",
        title_key="smart_shelves.preset_reading_not_on_reader",
        default_name="Читаю (не на ридере)",
        color_hex="#E74C3C",
        rules={
            "match": "all",
            "conditions": [
                {"field": "status", "op": "eq", "value": "reading"},
                {"field": "on_reader", "op": "is_false"},
            ],
        },
        scope=("inpx", "local", "online"),
        sort_by="updated_desc",
        max_items=200,
    ),
)


@dataclass(frozen=True)
class SmartShelfItem:
    """Нормализованная карточка книги/статьи, прошедшая правила умной полки."""

    book_key: str
    source_kind: str  # "inpx" | "local" | "online"
    source_id: str
    title: str
    author: str = ""
    series: str = ""
    series_index: str = ""
    serno_num: int = 999999
    genres: tuple[str, ...] = ()
    lang: str = ""
    formats: tuple[str, ...] = ()
    media_type: str = MEDIA_TYPE_TEXT
    size_bytes: int = 0
    reading_minutes: int | None = None
    is_web_article: bool = False
    downloaded: bool = True
    status: str = "unmarked"  # "want" | "reading" | "read" | "dropped" | "unmarked"
    rating: int | None = None
    progress_pct: int = 0
    shelf_ids: frozenset[int] = frozenset()
    shelf_names_low: frozenset[str] = frozenset()
    has_highlights: bool = False
    has_note: bool = False
    on_reader: bool = False
    updated_at: str = ""
    match_keys: frozenset[str] = frozenset()
    inpx_row: dict[str, Any] | None = field(default=None, repr=False, compare=False)
    local_rowid: int | None = field(default=None, repr=False, compare=False)
    remote_book: RemoteBook | None = field(default=None, repr=False, compare=False)

    def to_opds_book_dict(self) -> dict[str, Any]:
        """Возвращает словарь, совместимый с ``core.opds_feed.render_inpx_acquisition_feed``."""
        if self.remote_book is not None and self.local_rowid is not None:
            return {
                "_local_rowid": self.local_rowid,
                "_remote_book": self.remote_book,
                "author": self.author,
                "title": self.title,
            }
        if self.inpx_row is not None:
            return dict(self.inpx_row)
        return {
            "book_key": self.book_key,
            "author": self.author,
            "title": self.title,
            "series": self.series,
            "serno": self.series_index,
        }


@dataclass(frozen=True)
class SmartShelfResult:
    """Результат вычисления умной полки."""

    shelf: SmartShelf
    items: tuple[SmartShelfItem, ...]
    total_matched: int
    truncated: bool = False
    inventory_source: str = "none"  # "live" | "snapshot" | "none"


# --- Ключи сопоставления книг с инвентарём ридера ---


def build_book_match_keys(
    *,
    book_key: str = "",
    author: str = "",
    title: str = "",
    filename: str = "",
) -> frozenset[str]:
    """Строит множество ключей сопоставления книги с инвентарём ридера."""
    keys: set[str] = set()
    bk = str(book_key or "").strip()
    if bk:
        keys.add(bk)
    if title or author:
        keys.add(make_fallback_fp(author, title))
    stem = _strip_book_extension(os.path.basename(str(filename or "")))
    norm_stem = normalize_book_text(stem)
    if norm_stem:
        keys.add(f"fname:{norm_stem}")
    return frozenset(keys)


def build_reader_item_match_keys(
    *,
    filename: str = "",
    title: str = "",
    author: str = "",
    book_key: str = "",
) -> frozenset[str]:
    """Строит множество ключей для файла/книги на ридере (используется при сканировании и в ``device_inventory``)."""
    keys: set[str] = set()
    bk = str(book_key or "").strip()
    if bk:
        keys.add(bk)
    if title or author:
        keys.add(make_fallback_fp(author, title))
    base = os.path.basename(str(filename or ""))
    if base:
        stem = _strip_book_extension(base)
        norm_stem = normalize_book_text(stem)
        if norm_stem:
            keys.add(f"fname:{norm_stem}")
        for cand_title, cand_author in _parse_filename_candidates(base):
            eff_author = cand_author or author
            if cand_title or eff_author:
                keys.add(make_fallback_fp(eff_author, cand_title))
            norm_ct = normalize_book_text(cand_title)
            if norm_ct:
                keys.add(f"fname:{norm_ct}")
    return frozenset(keys)


# --- Парсинг правил и области ---


def parse_smart_shelf_rules(rules: str | dict[str, Any] | None) -> SmartShelfRuleSet:
    """Разбирает и валидирует JSON-правила умной полки в :class:`SmartShelfRuleSet`."""
    norm_str = normalize_smart_shelf_rules_json(rules)
    parsed = json.loads(norm_str)
    match_mode = str(parsed.get("match") or "all").strip().lower()
    if match_mode not in ("all", "any"):
        match_mode = "all"
    conds: list[SmartShelfCondition] = []
    for raw in parsed.get("conditions") or ():
        if not isinstance(raw, dict):
            continue
        fld = str(raw.get("field") or "").strip().lower()
        op = str(raw.get("op") or "").strip().lower()
        if fld not in VALID_RULE_FIELDS or op not in VALID_RULE_OPS:
            continue
        conds.append(SmartShelfCondition(field=fld, op=op, value=raw.get("value")))
    return SmartShelfRuleSet(match=match_mode, conditions=tuple(conds))


def parse_smart_shelf_scope(scope: str | Iterable[str] | None) -> tuple[str, ...]:
    """Возвращает кортеж допустимых областей источников (``inpx``, ``local``, ``online``)."""
    norm_str = normalize_smart_shelf_scope_json(scope)
    return tuple(json.loads(norm_str))


# --- Вычисление одного условия и набора правил ---


def _to_str_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [v.strip().lower() for v in value.split(",") if v.strip()]
    if isinstance(value, (list, tuple, set, frozenset)):
        return [str(v or "").strip().lower() for v in value if str(v or "").strip()]
    return [str(value).strip().lower()]


def _to_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _compare_numeric(actual: float | None, op: str, raw_target: Any) -> bool:
    if op == "is_empty":
        return actual is None
    if op == "not_empty":
        return actual is not None
    if actual is None:
        return False
    target = _to_float(raw_target)
    if target is None:
        return False
    if op == "eq":
        return actual == target
    if op == "neq":
        return actual != target
    if op == "gt":
        return actual > target
    if op == "gte":
        return actual >= target
    if op == "lt":
        return actual < target
    if op == "lte":
        return actual <= target
    return False


def _compare_bool(actual: bool, op: str, raw_target: Any) -> bool:
    if op == "is_true":
        return actual is True
    if op == "is_false":
        return actual is False
    if op == "eq":
        if isinstance(raw_target, bool):
            return actual is raw_target
        return actual is (str(raw_target or "").strip().lower() in ("1", "true", "yes"))
    if op == "neq":
        return not _compare_bool(actual, "eq", raw_target)
    return False


def _compare_string(actual: str, op: str, raw_target: Any) -> bool:
    norm = str(actual or "").strip().lower()
    if op == "is_empty":
        return norm == ""
    if op == "not_empty":
        return norm != ""
    if op in ("in", "not_in"):
        targets = set(_to_str_list(raw_target))
        hit = norm in targets
        return hit if op == "in" else (not hit)
    target = str(raw_target or "").strip().lower()
    if op == "eq":
        return norm == target
    if op == "neq":
        return norm != target
    if op == "contains":
        return bool(target) and target in norm
    if op == "not_contains":
        return (not target) or (target not in norm)
    return False


def _compare_collection(actual: Iterable[str], op: str, raw_target: Any) -> bool:
    norm_items = {str(x or "").strip().lower() for x in actual if str(x or "").strip()}
    if op == "is_empty":
        return len(norm_items) == 0
    if op == "not_empty":
        return len(norm_items) > 0
    targets = _to_str_list(raw_target)
    if op == "eq":
        return len(targets) == 1 and targets[0] in norm_items
    if op == "neq":
        return len(targets) == 1 and targets[0] not in norm_items
    if op == "in":
        return bool(norm_items & set(targets))
    if op == "not_in":
        return not bool(norm_items & set(targets))
    if op == "contains":
        return bool(targets) and any(any(t in item for item in norm_items) for t in targets)
    if op == "not_contains":
        return (not targets) or all(all(t not in item for item in norm_items) for t in targets)
    return False


def _compare_status(actual_status: str, op: str, raw_target: Any) -> bool:
    st = str(actual_status or "unmarked").strip().lower()
    is_unread = st not in ("read", "dropped")

    def _matches_token(tok: str) -> bool:
        if tok == "unread":
            return is_unread
        return st == tok

    if op == "eq":
        tok = str(raw_target or "").strip().lower()
        return _matches_token(tok)
    if op == "neq":
        tok = str(raw_target or "").strip().lower()
        return not _matches_token(tok)
    if op == "in":
        return any(_matches_token(tok) for tok in _to_str_list(raw_target))
    if op == "not_in":
        return not any(_matches_token(tok) for tok in _to_str_list(raw_target))
    return False


def _compare_shelf(item: SmartShelfItem, op: str, raw_target: Any) -> bool:
    if op == "is_empty":
        return len(item.shelf_ids) == 0
    if op == "not_empty":
        return len(item.shelf_ids) > 0
    raw_list = raw_target if isinstance(raw_target, (list, tuple, set, frozenset)) else [raw_target]
    hit = False
    for val in raw_list:
        if val is None:
            continue
        if isinstance(val, int) and val in item.shelf_ids:
            hit = True
            break
        s = str(val).strip()
        if s.isdigit() and int(s) in item.shelf_ids:
            hit = True
            break
        if s.lower() in item.shelf_names_low:
            hit = True
            break
    if op in ("eq", "in"):
        return hit
    if op in ("neq", "not_in"):
        return not hit
    return False


def evaluate_condition(item: SmartShelfItem, cond: SmartShelfCondition) -> bool:
    """Проверяет одно условие :class:`SmartShelfCondition` на кандидате :class:`SmartShelfItem`."""
    f = cond.field
    op = cond.op
    val = cond.value

    if f == "status":
        return _compare_status(item.status, op, val)
    if f == "rating":
        return _compare_numeric(float(item.rating) if item.rating is not None else None, op, val)
    if f == "progress_pct":
        return _compare_numeric(float(item.progress_pct), op, val)
    if f == "series":
        return _compare_string(item.series, op, val)
    if f == "author":
        return _compare_string(item.author, op, val)
    if f == "title":
        return _compare_string(item.title, op, val)
    if f == "genre":
        return _compare_collection(item.genres, op, val)
    if f == "lang":
        return _compare_string(item.lang, op, val)
    if f == "format":
        return _compare_collection(item.formats, op, val)
    if f == "media_type":
        return _compare_string(item.media_type, op, val)
    if f == "source_kind":
        return _compare_string(item.source_kind, op, val)
    if f == "source_id":
        return _compare_string(item.source_id, op, val)
    if f == "shelf":
        return _compare_shelf(item, op, val)
    if f == "has_highlights":
        return _compare_bool(item.has_highlights, op, val)
    if f == "has_note":
        return _compare_bool(item.has_note, op, val)
    if f == "on_reader":
        return _compare_bool(item.on_reader, op, val)
    if f == "downloaded":
        return _compare_bool(item.downloaded, op, val)
    if f == "reading_minutes":
        return _compare_numeric(float(item.reading_minutes) if item.reading_minutes is not None else None, op, val)
    if f == "size_kb":
        return _compare_numeric(item.size_bytes / 1024.0, op, val)
    if f == "is_web_article":
        return _compare_bool(item.is_web_article, op, val)
    return False


def matches_ruleset(item: SmartShelfItem, ruleset: SmartShelfRuleSet) -> bool:
    """Проверяет, удовлетворяет ли книга набору правил умной полки."""
    if not ruleset.conditions:
        return True
    if ruleset.match == "any":
        return any(evaluate_condition(item, c) for c in ruleset.conditions)
    return all(evaluate_condition(item, c) for c in ruleset.conditions)


# --- Загрузка метаданных статей Веб-клиппера (reading_minutes) ---


def load_web_articles_reading_minutes(source_configs: Sequence[Any] | None) -> dict[str, int]:
    """Читает ``articles_index.json`` из папки Веб-клиппера и возвращает ``{filename_low: reading_minutes}``."""
    out: dict[str, int] = {}
    for cfg in source_configs or ():
        sid = sanitize_source_id(str(getattr(cfg, "source_id", "") or ""))
        if sid != WEB_ARTICLES_SOURCE_ID:
            continue
        custom_dir = str(getattr(cfg, "custom_dir", "") or "").strip()
        if not custom_dir:
            continue
        index_path = os.path.join(custom_dir, WEB_ARTICLES_INDEX_FILE)
        if not os.path.isfile(index_path):
            continue
        try:
            with open(index_path, encoding="utf-8") as fh:
                parsed = json.load(fh)
        except (OSError, json.JSONDecodeError, ValueError, UnicodeDecodeError):
            continue
        if not isinstance(parsed, list):
            continue
        for entry in parsed:
            if not isinstance(entry, dict):
                continue
            fname = str(entry.get("filename") or "").strip().lower()
            if not fname:
                continue
            try:
                mins = int(entry.get("reading_minutes") or 0)
            except (TypeError, ValueError):
                mins = 0
            if mins > 0:
                out[fname] = mins
    return out


# --- Построение SmartShelfItem из INPX и RemoteBook ---


def _build_item_from_inpx_row(
    row: dict[str, Any],
    user_state: UserStateStore,
    shelf_name_by_id: Mapping[int, str],
    highlight_keys: frozenset[str],
    reader_keys: frozenset[str],
) -> SmartShelfItem:
    book_key = make_book_key(row)
    author = str(row.get("author") or "").strip()
    title = str(row.get("title") or "").strip()
    series = str(row.get("series") or "").strip()
    serno = str(row.get("serno") or "").strip()
    raw_genres = str(row.get("genres") or "").strip()
    genres = tuple(g.strip().lower() for g in raw_genres.split(":") if g.strip())
    ext = str(row.get("ext") or "fb2").strip().lstrip(".").lower() or "fb2"
    media_type = MEDIA_TYPE_COMIC if ext in ("cbz", "cbr") else MEDIA_TYPE_TEXT
    filename = f"{row.get('file', '')}.{ext}" if row.get("file") else ""

    st_item = user_state.get_item(book_row=row)
    shelf_ids = frozenset(user_state.get_book_shelf_ids(book_key=book_key))
    shelf_names_low = frozenset(
        shelf_name_by_id[sid].lower() for sid in shelf_ids if sid in shelf_name_by_id
    )
    fp = make_fallback_fp(author, title)
    has_hl = (book_key in highlight_keys) or (fp in highlight_keys)
    mkeys = build_book_match_keys(book_key=book_key, author=author, title=title, filename=filename)
    on_rdr = bool(mkeys & reader_keys) if reader_keys else False

    try:
        size_b = max(0, int(row.get("size") or 0))
    except (TypeError, ValueError):
        size_b = 0

    return SmartShelfItem(
        book_key=book_key,
        source_kind="inpx",
        source_id="inpx",
        title=title,
        author=author,
        series=series,
        series_index=serno,
        serno_num=parse_series_index_int(serno),
        genres=genres,
        lang=str(row.get("lang") or "").strip().lower(),
        formats=(ext,),
        media_type=media_type,
        size_bytes=size_b,
        reading_minutes=None,
        is_web_article=False,
        downloaded=True,
        status=st_item.status if st_item is not None else "unmarked",
        rating=st_item.rating if st_item is not None else None,
        progress_pct=st_item.progress_pct if st_item is not None else 0,
        shelf_ids=shelf_ids,
        shelf_names_low=shelf_names_low,
        has_highlights=has_hl,
        has_note=bool(st_item is not None and st_item.user_note.strip()),
        on_reader=on_rdr,
        updated_at=st_item.updated_at if st_item is not None else str(row.get("date") or ""),
        match_keys=mkeys,
        inpx_row=row,
    )


def _extract_reading_minutes_from_remote(
    book: RemoteBook,
    web_minutes_by_filename: Mapping[str, int],
) -> int | None:
    if book.local_path:
        fname = os.path.basename(book.local_path).strip().lower()
        if fname in web_minutes_by_filename:
            return web_minutes_by_filename[fname]
    if book.extra_json:
        try:
            extra = json.loads(book.extra_json)
            if isinstance(extra, dict) and extra.get("reading_minutes") is not None:
                val = int(extra["reading_minutes"])
                if val > 0:
                    return val
        except (ValueError, TypeError):
            pass
    return None


def _build_item_from_remote_book(
    rowid: int,
    book: RemoteBook,
    source_kind: str,
    user_state: UserStateStore,
    shelf_name_by_id: Mapping[int, str],
    highlight_keys: frozenset[str],
    reader_keys: frozenset[str],
    web_minutes_by_filename: Mapping[str, int],
) -> SmartShelfItem:
    book_key = f"lib:{book.source_id}:{book.remote_id}"
    author = book.author_display
    title = book.title
    fp = make_fallback_fp(author, title)
    st_item = user_state.get_item(book_key=book_key, fallback_fp=fp)
    shelf_ids = frozenset(user_state.get_book_shelf_ids(book_key=book_key))
    shelf_names_low = frozenset(
        shelf_name_by_id[sid].lower() for sid in shelf_ids if sid in shelf_name_by_id
    )
    has_hl = (book_key in highlight_keys) or (fp in highlight_keys)

    local_files = get_book_local_files(book, verify_exists=False)
    fmts_list: list[str] = []
    for f in list(local_files.keys()) + list(book.available_formats or ()):
        nf = str(f or "").strip().lower().lstrip(".")
        if nf and nf not in fmts_list:
            fmts_list.append(nf)
    if not fmts_list and book.local_format:
        fmts_list.append(book.local_format.lower())

    mkeys = build_book_match_keys(
        book_key=book_key,
        author=author,
        title=title,
        filename=book.local_path or "",
    )
    on_rdr = bool(mkeys & reader_keys) if reader_keys else False
    reading_mins = _extract_reading_minutes_from_remote(book, web_minutes_by_filename)
    is_web = (book.source_id == WEB_ARTICLES_SOURCE_ID) or (reading_mins is not None)
    size_b = int(book.local_size or book.size_bytes or 0)
    downloaded = bool(book.local_path or local_files)

    return SmartShelfItem(
        book_key=book_key,
        source_kind=source_kind,
        source_id=book.source_id,
        title=title,
        author=author,
        series=book.series,
        series_index=book.series_index,
        serno_num=book.serno_num,
        genres=tuple(book.genres or ()),
        lang=book.lang,
        formats=tuple(fmts_list),
        media_type=book.media_type,
        size_bytes=size_b,
        reading_minutes=reading_mins,
        is_web_article=is_web,
        downloaded=downloaded,
        status=st_item.status if st_item is not None else "unmarked",
        rating=st_item.rating if st_item is not None else None,
        progress_pct=st_item.progress_pct if st_item is not None else 0,
        shelf_ids=shelf_ids,
        shelf_names_low=shelf_names_low,
        has_highlights=has_hl,
        has_note=bool(st_item is not None and st_item.user_note.strip()),
        on_reader=on_rdr,
        updated_at=st_item.updated_at if st_item is not None else (book.purchased_at or book.year or ""),
        match_keys=mkeys,
        local_rowid=rowid,
        remote_book=book,
    )


# --- Узконаправленный пред-отбор кандидатов для больших INPX ---


def _can_skip_inpx_for_ruleset(ruleset: SmartShelfRuleSet) -> bool:
    if ruleset.match != "all":
        return False
    for c in ruleset.conditions:
        if c.field == "is_web_article" and c.op == "is_true":
            return True
        if c.field == "reading_minutes" and c.op in ("eq", "neq", "gt", "gte", "lt", "lte", "not_empty"):
            return True
        if c.field == "source_kind":
            if c.op == "eq" and str(c.value or "").strip().lower() != "inpx":
                return True
            if c.op == "in" and "inpx" not in _to_str_list(c.value):
                return True
            if c.op == "neq" and str(c.value or "").strip().lower() == "inpx":
                return True
            if c.op == "not_in" and "inpx" in _to_str_list(c.value):
                return True
        if c.field == "source_id":
            if c.op == "eq" and str(c.value or "").strip().lower() != "inpx":
                return True
            if c.op == "in" and "inpx" not in _to_str_list(c.value):
                return True
        if c.field == "downloaded" and c.op == "is_false":
            return True
    return False


def _narrow_inpx_keys_from_user_state(
    ruleset: SmartShelfRuleSet,
    user_state: UserStateStore,
    shelf_id_by_name_low: Mapping[str, int],
    highlight_keys: frozenset[str],
    reader_keys: frozenset[str],
) -> set[str] | None:
    """Возвращает ограниченное множество ``book_key`` из ``user_state``, если правила ``match=='all'`` это позволяют."""
    if ruleset.match != "all":
        return None
    narrowed: set[str] | None = None

    def _intersect(keys: Iterable[str]) -> None:
        nonlocal narrowed
        kset = set(keys)
        narrowed = kset if narrowed is None else (narrowed & kset)

    for c in ruleset.conditions:
        if c.field == "has_highlights" and c.op == "is_true":
            _intersect(highlight_keys)
        elif c.field == "has_note" and c.op == "is_true":
            _intersect(it.book_key for it in user_state.get_all_items() if it.user_note.strip())
        elif c.field == "status":
            if c.op == "eq":
                tok = str(c.value or "").strip().lower()
                if tok in ("want", "reading", "read", "dropped"):
                    _intersect(it.book_key for it in user_state.get_all_items() if it.status == tok)
            elif c.op == "in":
                toks = set(_to_str_list(c.value))
                if toks and toks.issubset({"want", "reading", "read", "dropped"}):
                    _intersect(it.book_key for it in user_state.get_all_items() if it.status in toks)
        elif c.field == "rating" and c.op in ("eq", "neq", "gt", "gte", "lt", "lte", "not_empty"):
            _intersect(it.book_key for it in user_state.get_all_items() if it.rating is not None)
        elif c.field == "progress_pct" and c.op in ("gt", "gte"):
            target = _to_float(c.value)
            if target is not None and (target > 0 or (c.op == "gt" and target >= 0)):
                _intersect(it.book_key for it in user_state.get_all_items() if it.progress_pct > 0)
        elif c.field == "shelf":
            if c.op == "not_empty":
                all_on_shelves: set[str] = set()
                for sh in user_state.list_shelves():
                    all_on_shelves.update(user_state.get_books_on_shelf(sh.id))
                _intersect(all_on_shelves)
            elif c.op in ("eq", "in"):
                raw_vals = c.value if isinstance(c.value, (list, tuple, set, frozenset)) else [c.value]
                matched_keys: set[str] = set()
                for v in raw_vals:
                    if isinstance(v, int):
                        matched_keys.update(user_state.get_books_on_shelf(v))
                    else:
                        s = str(v or "").strip()
                        if s.isdigit():
                            matched_keys.update(user_state.get_books_on_shelf(int(s)))
                        elif s.lower() in shelf_id_by_name_low:
                            matched_keys.update(user_state.get_books_on_shelf(shelf_id_by_name_low[s.lower()]))
                _intersect(matched_keys)
        elif c.field == "on_reader" and c.op == "is_true":
            inpx_rkeys = {k for k in reader_keys if k.startswith("inpx:")}
            if not reader_keys:
                _intersect(())
            elif inpx_rkeys and len(inpx_rkeys) == len(reader_keys):
                _intersect(inpx_rkeys)

    return narrowed


def _fetch_inpx_candidates(
    inpx_index: Any,
    ruleset: SmartShelfRuleSet,
    user_state: UserStateStore,
    shelf_id_by_name_low: Mapping[str, int],
    highlight_keys: frozenset[str],
    reader_keys: frozenset[str],
    max_items: int,
) -> tuple[list[dict[str, Any]], bool]:
    if inpx_index is None or _can_skip_inpx_for_ruleset(ruleset):
        return [], False

    # 1. Самый быстрый путь: узкий список book_key из user_state (например, has_highlights, status=reading, rating>=4)
    narrowed_keys = _narrow_inpx_keys_from_user_state(
        ruleset, user_state, shelf_id_by_name_low, highlight_keys, reader_keys
    )
    if narrowed_keys is not None:
        libids = [k[5:] for k in narrowed_keys if k.startswith("inpx:") and k[5:]]
        if not libids:
            return [], False
        by_lid = inpx_index.get_books_by_libids(libids)
        return list(by_lid.values()), False

    # 2. Pushdown текстовых/метаданных фильтров в SQLite INPX (series, author, title, genre, lang)
    fetch_lim = min(500, max(max_items * 3, 250))
    if ruleset.match == "all":
        q_title = ""
        q_author = ""
        q_series = ""
        q_genre = ""
        q_lang = "all"
        for c in ruleset.conditions:
            if c.field == "series" and c.op in ("eq", "contains") and not q_series:
                q_series = str(c.value or "").strip()
            elif c.field == "author" and c.op in ("eq", "contains") and not q_author:
                q_author = str(c.value or "").strip()
            elif c.field == "title" and c.op in ("eq", "contains") and not q_title:
                q_title = str(c.value or "").strip()
            elif c.field == "genre" and c.op in ("eq", "contains") and not q_genre:
                q_genre = str(c.value or "").strip()
            elif c.field == "lang" and c.op == "eq" and q_lang == "all":
                val = str(c.value or "").strip().lower()
                if val:
                    q_lang = val
        if q_title or q_author or q_series or q_genre:
            res = inpx_index.search_advanced(
                title=q_title,
                author=q_author,
                series=q_series,
                genre=q_genre,
                lang=q_lang,
                hide_deleted=True,
                limit=fetch_lim,
            )
            return list(res.get("items") or ()), bool(res.get("truncated", False))

    # 3. Общий ограниченный срез INPX (защита от сканирования 500k+ записей)
    q_lang = "all"
    if ruleset.match == "all":
        for c in ruleset.conditions:
            if c.field == "lang" and c.op == "eq":
                val = str(c.value or "").strip().lower()
                if val:
                    q_lang = val
                    break
    res = inpx_index.search(query="", lang=q_lang, hide_deleted=True, limit=fetch_lim, offset=0)
    return list(res.get("items") or ()), bool(res.get("truncated", False))


# --- Сортировка результатов ---


def _sort_smart_shelf_items(items: list[SmartShelfItem], sort_by: str) -> list[SmartShelfItem]:
    mode = normalize_smart_shelf_sort(sort_by)
    if mode == "title":
        return sorted(items, key=lambda it: (it.title.lower(), it.author.lower(), it.book_key))
    if mode == "series":
        return sorted(
            items,
            key=lambda it: (
                it.series == "",
                it.series.lower(),
                it.serno_num,
                it.title.lower(),
                it.book_key,
            ),
        )
    if mode == "updated_desc":
        return sorted(
            items,
            key=lambda it: (it.updated_at or "", it.title.lower()),
            reverse=True,
        )
    if mode == "rating_desc":
        return sorted(
            items,
            key=lambda it: (
                -(it.rating if it.rating is not None else -1),
                it.author.lower(),
                it.title.lower(),
                it.book_key,
            ),
        )
    if mode == "reading_minutes_asc":
        return sorted(
            items,
            key=lambda it: (
                it.reading_minutes is None,
                it.reading_minutes if it.reading_minutes is not None else 10**9,
                it.title.lower(),
                it.book_key,
            ),
        )
    # author_title (default)
    return sorted(
        items,
        key=lambda it: (it.author.lower(), it.series.lower(), it.serno_num, it.title.lower(), it.book_key),
    )


# --- Главная функция вычисления умной полки ---


def evaluate_smart_shelf(
    shelf: SmartShelf,
    user_state: UserStateStore,
    *,
    inpx_index: Any = None,
    online_catalog_index: Any = None,
    source_configs: Sequence[Any] | None = None,
    live_reader_keys: Iterable[str] | None = None,
    include_cloud_online: bool = True,
) -> SmartShelfResult:
    """Вычисляет состав умной полки по INPX, локальным папкам и онлайн-библиотекам.

    Для правила ``on_reader``:
    - если передан ``live_reader_keys`` (ридер подключён), используется живой набор ключей (``inventory_source='live'``);
    - если ``live_reader_keys is None`` (ридер отключён), используется последний сохранённый снимок
      ``user_state.get_device_inventory_keys()`` (``inventory_source='snapshot'`` или ``'none'``).
    """
    ruleset = parse_smart_shelf_rules(shelf.rules_json)
    scope = set(parse_smart_shelf_scope(shelf.scope_json))
    max_items = normalize_smart_shelf_max_items(shelf.max_items)

    # Определяем источник инвентаря ридера
    if live_reader_keys is not None:
        reader_keys = frozenset(str(k or "").strip() for k in live_reader_keys if str(k or "").strip())
        inventory_source = "live"
    else:
        snap_keys = user_state.get_device_inventory_keys()
        reader_keys = frozenset(snap_keys)
        inventory_source = "snapshot" if reader_keys else "none"

    highlight_keys = frozenset(user_state.get_books_with_highlights())
    all_shelves = user_state.list_shelves()
    shelf_name_by_id = {s.id: s.name for s in all_shelves}
    shelf_id_by_name_low = {s.name.lower(): s.id for s in all_shelves}

    matched: list[SmartShelfItem] = []
    seen_keys: set[str] = set()
    truncated = False

    # 1. INPX-библиотека
    if "inpx" in scope and inpx_index is not None:
        inpx_rows, inpx_trunc = _fetch_inpx_candidates(
            inpx_index,
            ruleset,
            user_state,
            shelf_id_by_name_low,
            highlight_keys,
            reader_keys,
            max_items,
        )
        if inpx_trunc:
            truncated = True
        for row in inpx_rows:
            item = _build_item_from_inpx_row(row, user_state, shelf_name_by_id, highlight_keys, reader_keys)
            if item.book_key in seen_keys:
                continue
            if matches_ruleset(item, ruleset):
                seen_keys.add(item.book_key)
                matched.append(item)

    # 2. Локальные папки и онлайн-библиотеки (online_catalog_index)
    want_local = "local" in scope
    want_online = "online" in scope
    if (want_local or want_online) and online_catalog_index is not None and source_configs:
        local_sids: list[str] = []
        online_sids: list[str] = []
        source_kind_by_id: dict[str, str] = {}
        for cfg in source_configs:
            if not getattr(cfg, "enabled", True):
                continue
            sid = sanitize_source_id(str(getattr(cfg, "source_id", "") or ""))
            ptype = str(getattr(cfg, "provider_type", "") or "").strip().lower()
            if not sid:
                continue
            if ptype == PROVIDER_LOCAL_FOLDER:
                if want_local:
                    local_sids.append(sid)
                    source_kind_by_id[sid] = "local"
            elif ptype not in ("inpx", "inpx_7z"):
                if want_online:
                    online_sids.append(sid)
                    source_kind_by_id[sid] = "online"

        web_minutes_by_filename = load_web_articles_reading_minutes(source_configs) if want_local else {}
        all_mtypes = (MEDIA_TYPE_TEXT, MEDIA_TYPE_COMIC, MEDIA_TYPE_AUDIO)

        def _scan_sources(sids: list[str], st_filter: str) -> None:
            nonlocal truncated
            if not sids:
                return
            offset = 0
            page_lim = 500
            while True:
                res = online_catalog_index.search_across_sources_with_rowids(
                    sids,
                    "",
                    media_types=all_mtypes,
                    status_filter=st_filter,
                    limit=page_lim,
                    offset=offset,
                )
                rows = list(res.get("items") or ())
                if not rows:
                    break
                for rowid, bk in rows:
                    skind = source_kind_by_id.get(bk.source_id, "local")
                    item = _build_item_from_remote_book(
                        rowid,
                        bk,
                        skind,
                        user_state,
                        shelf_name_by_id,
                        highlight_keys,
                        reader_keys,
                        web_minutes_by_filename,
                    )
                    if item.book_key in seen_keys:
                        continue
                    if matches_ruleset(item, ruleset):
                        seen_keys.add(item.book_key)
                        matched.append(item)
                if not res.get("truncated") or len(rows) < page_lim:
                    break
                offset += len(rows)
                if offset >= 5000:
                    truncated = True
                    break

        _scan_sources(local_sids, "all")
        _scan_sources(online_sids, "available" if include_cloud_online else "downloaded")

    sorted_items = _sort_smart_shelf_items(matched, shelf.sort_by)
    total_matched = len(sorted_items)
    if total_matched > max_items:
        truncated = True
        sorted_items = sorted_items[:max_items]

    return SmartShelfResult(
        shelf=shelf,
        items=tuple(sorted_items),
        total_matched=total_matched,
        truncated=truncated,
        inventory_source=inventory_source,
    )


def create_smart_shelf_from_preset(
    user_state: UserStateStore,
    preset_id: str,
    *,
    name: str | None = None,
    rules_override: dict[str, Any] | None = None,
) -> SmartShelf:
    """Создаёт умную полку в ``user_state.db`` по встроенному пресету."""
    preset = next((p for p in SMART_SHELF_PRESETS if p.preset_id == preset_id), None)
    if preset is None:
        raise KeyError(f"Unknown smart shelf preset: {preset_id!r}")
    return user_state.create_smart_shelf(
        name=name or preset.default_name,
        rules=rules_override if rules_override is not None else preset.rules,
        scope=preset.scope,
        color_hex=preset.color_hex or DEFAULT_SMART_SHELF_COLOR,
        sort_by=preset.sort_by,
        max_items=preset.max_items,
    )
