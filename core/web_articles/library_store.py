"""Веб-клиппер: автосоздание источника, потокобезопасное сохранение .fb2/индекса и разбор .webloc/.url."""

from __future__ import annotations

import configparser
import json
import os
import plistlib
import re
import tempfile
import time
import urllib.parse
from collections.abc import Callable
from typing import Any

from core.fs_utils import (
    WIN_RESERVED_NAMES,
    WIN_SAFE_PATH_LIMIT,
    atomic_replace,
    atomic_write_text,
    fit_windows_path,
    prepare_windows_io_path,
)
from core.online_libraries.models import (
    FILENAME_MODE_ORIGINAL,
    MEDIA_TYPE_TEXT,
    PROVIDER_LOCAL_FOLDER,
    LibrarySourceConfig,
)
from core.updater import is_safe_http_url
from core.web_articles.models import (
    _ARTICLES_INDEX_LOCK,
    WEB_ARTICLES_INDEX_FILE,
    WEB_ARTICLES_SOURCE_ID,
    WEB_ARTICLES_SUBDIR,
    WebArticle,
    WebArticleDuplicateError,
    WebDigest,
    _facade_attr,
    logger,
)

_DEDUP_TRACKING_PARAMS = frozenset({"fbclid", "gclid", "yclid", "mc_cid", "mc_eid", "ref_src", "igshid"})
LEGACY_WEB_ARTICLES_LIBRARY_NAMES = frozenset({"Статьи из веба", "Библиотека URL", "URL Library"})


def get_web_articles_dir(base_dir: str) -> str:
    """Возвращает путь к папке хранения статей Веб-клиппера."""
    return os.path.join(os.path.abspath(base_dir), WEB_ARTICLES_SUBDIR)


def migrate_web_articles_library_name(
    app_settings: dict,
    *,
    library_name: str = "Веб-клиппер",
) -> bool:
    """Переименовывает системное название источника веб-статей со старого значения по умолчанию.

    Пользовательское название, заданное вручную, сохраняется без изменений.
    """
    target_name = str(library_name or "").strip()
    if not target_name or not isinstance(app_settings, dict):
        return False
    raw_sources = app_settings.get("online_libraries")
    if not isinstance(raw_sources, list):
        return False
    changed = False
    for entry in raw_sources:
        if isinstance(entry, dict) and str(entry.get("source_id") or "").strip().lower() == WEB_ARTICLES_SOURCE_ID:
            current_name = str(entry.get("name") or "").strip()
            if current_name in LEGACY_WEB_ARTICLES_LIBRARY_NAMES and current_name != target_name:
                entry["name"] = target_name
                changed = True
    return changed


def ensure_web_articles_library_source(
    app_settings: dict,
    base_dir: str,
    *,
    library_name: str = "Веб-клиппер",
) -> tuple[str, bool]:
    """Создаёт (если ещё нет) отдельный локальный источник «Веб-клиппер» в app_settings['online_libraries'].

    Возвращает ``(articles_dir, created_new_source)``.
    """
    articles_dir = get_web_articles_dir(base_dir)
    os.makedirs(articles_dir, exist_ok=True)

    raw_sources = app_settings.get("online_libraries")
    if not isinstance(raw_sources, list):
        raw_sources = []
        app_settings["online_libraries"] = raw_sources

    for entry in raw_sources:
        if isinstance(entry, dict) and str(entry.get("source_id") or "").strip().lower() == WEB_ARTICLES_SOURCE_ID:
            if not str(entry.get("custom_dir") or "").strip():
                entry["custom_dir"] = articles_dir
            migrate_web_articles_library_name(app_settings, library_name=library_name)
            return str(entry["custom_dir"]), False

    cfg = LibrarySourceConfig(
        source_id=WEB_ARTICLES_SOURCE_ID,
        provider_type=PROVIDER_LOCAL_FOLDER,
        name=library_name,
        enabled=True,
        custom_dir=articles_dir,
        filename_mode=FILENAME_MODE_ORIGINAL,
        include_media_types=(MEDIA_TYPE_TEXT,),
    )
    raw_sources.append(cfg.to_dict())
    return articles_dir, True


def _write_fb2_and_append_index(
    library_dir: str,
    raw_title: str,
    fallback_stem: str,
    fb2_bytes: bytes,
    build_entry: Callable[[str], dict[str, Any]],
) -> str:
    """Потокобезопасно сохраняет .fb2 с защитой Windows MAX_PATH и обновляет articles_index.json."""
    os_mod = _facade_attr("os", os)
    prep_win = _facade_attr("prepare_windows_io_path", prepare_windows_io_path)
    atom_repl = _facade_attr("atomic_replace", atomic_replace)

    plat_override = "win32" if os_mod.name == "nt" else None
    abs_lib_dir = os.path.abspath(library_dir)
    io_lib_dir = prep_win(library_dir, platform_name=plat_override)
    raw_name = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", str(raw_title or fallback_stem))
    raw_name = re.sub(r"\s+", " ", raw_name).strip(" ._-\t\n\r")[:90].rstrip(" ._-\t")
    if not raw_name or raw_name.upper() in WIN_RESERVED_NAMES:
        raw_name = fallback_stem
    _, base_stem, _ = fit_windows_path(
        abs_lib_dir,
        (),
        raw_name,
        ".fb2",
        max_path=WIN_SAFE_PATH_LIMIT,
        platform_name=plat_override,
    )

    with _ARTICLES_INDEX_LOCK:
        os.makedirs(io_lib_dir, exist_ok=True)
        candidate = os.path.join(library_dir, f"{base_stem}.fb2")
        io_candidate = prep_win(candidate, platform_name=plat_override)
        idx = 2
        while os.path.exists(io_candidate):
            _, cand_stem, _ = fit_windows_path(
                abs_lib_dir,
                (),
                f"{base_stem} ({idx})",
                ".fb2",
                max_path=WIN_SAFE_PATH_LIMIT,
                platform_name=plat_override,
            )
            candidate = os.path.join(library_dir, f"{cand_stem}.fb2")
            io_candidate = prep_win(candidate, platform_name=plat_override)
            idx += 1

        fd_tmp, tmp_fb2 = tempfile.mkstemp(prefix=".versto_web_", suffix=".tmp", dir=io_lib_dir)
        io_tmp_fb2 = prep_win(tmp_fb2, platform_name=plat_override)
        try:
            with os.fdopen(fd_tmp, "wb") as fh:
                fh.write(fb2_bytes)
                fh.flush()
                try:
                    os.fsync(fh.fileno())
                except OSError:
                    pass
            atom_repl(io_tmp_fb2, io_candidate)
        except Exception:
            if os.path.exists(io_tmp_fb2):
                try:
                    os.remove(io_tmp_fb2)
                except OSError:
                    pass
            raise

        index_path = os.path.join(library_dir, WEB_ARTICLES_INDEX_FILE)
        io_index_path = prep_win(index_path, platform_name=plat_override)
        index_data: list[dict[str, Any]] = []
        if os.path.isfile(io_index_path):
            try:
                with open(io_index_path, encoding="utf-8") as fh:
                    parsed = json.load(fh)
                if isinstance(parsed, list):
                    index_data = parsed
            except Exception:
                index_data = []

        index_data.append(build_entry(os.path.basename(candidate)))
        atomic_write_text(io_index_path, json.dumps(index_data, ensure_ascii=False, indent=2))
        return candidate


_write_web_fb2_and_index = _write_fb2_and_append_index


def _normalize_url_for_dedup(url: str) -> str:
    """Нормализует URL для дедупликации (схема/хост в нижнем регистре, без якоря и utm-параметров)."""
    raw = str(url or "").strip()
    if not raw:
        return ""
    parts = urllib.parse.urlsplit(raw)
    scheme = (parts.scheme or "").lower()
    if scheme not in ("http", "https") or not parts.hostname:
        return ""
    host = parts.hostname.lower()
    port = parts.port
    if (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        port = None
    netloc = f"{host}:{port}" if port else host
    path = parts.path or "/"
    if path != "/":
        path = path.rstrip("/") or "/"
    query_pairs = [
        (k, v)
        for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in _DEDUP_TRACKING_PARAMS
    ]
    query_pairs.sort()
    query = urllib.parse.urlencode(query_pairs)
    return urllib.parse.urlunsplit((scheme, netloc, path, query, ""))


def _load_articles_index_unlocked(io_index_path: str) -> list[dict[str, Any]]:
    if not os.path.isfile(io_index_path):
        return []
    try:
        with open(io_index_path, encoding="utf-8") as fh:
            parsed = json.load(fh)
        if isinstance(parsed, list):
            return [e for e in parsed if isinstance(e, dict)]
    except (OSError, json.JSONDecodeError, ValueError, UnicodeDecodeError) as exc:
        logger.debug("Failed to load web articles index %s: %s", io_index_path, exc)
    return []


def _find_duplicate_entry_unlocked(
    index_data: list[dict[str, Any]],
    library_dir: str,
    target_norm_urls: set[str],
    *,
    plat_override: str | None,
    prep_win,
) -> tuple[int, dict[str, Any], str] | None:
    if not target_norm_urls:
        return None
    for idx in range(len(index_data) - 1, -1, -1):
        entry = index_data[idx]
        if str(entry.get("kind") or "").strip().lower() == "digest":
            continue
        entry_norms = {
            _normalize_url_for_dedup(str(entry.get("canonical_url") or "")),
            _normalize_url_for_dedup(str(entry.get("url") or "")),
        }
        entry_norms.discard("")
        if not (entry_norms & target_norm_urls):
            continue
        fname = str(entry.get("filename") or "").strip()
        if not fname:
            continue
        fp = os.path.join(library_dir, fname)
        io_fp = prep_win(fp, platform_name=plat_override)
        if os.path.isfile(io_fp):
            return idx, entry, fp
    return None


def find_web_article_by_url(library_dir: str, url: str) -> tuple[dict[str, Any], str] | None:
    """Ищет уже сохранённую статью по URL/canonical_url в articles_index.json (проверяя наличие файла на диске)."""
    norm_target = _normalize_url_for_dedup(url)
    if not norm_target:
        return None
    os_mod = _facade_attr("os", os)
    prep_win = _facade_attr("prepare_windows_io_path", prepare_windows_io_path)
    plat_override = "win32" if os_mod.name == "nt" else None
    index_path = os.path.join(library_dir, WEB_ARTICLES_INDEX_FILE)
    io_index_path = prep_win(index_path, platform_name=plat_override)

    with _ARTICLES_INDEX_LOCK:
        index_data = _load_articles_index_unlocked(io_index_path)
        found = _find_duplicate_entry_unlocked(
            index_data,
            library_dir,
            {norm_target},
            plat_override=plat_override,
            prep_win=prep_win,
        )
        if found is None:
            return None
        _, entry, fp = found
        return dict(entry), fp


def _build_article_index_entry(article: WebArticle, filename: str) -> dict[str, Any]:
    return {
        "filename": filename,
        "url": article.url,
        "canonical_url": article.canonical_url or article.url,
        "domain": article.domain,
        "site_name": article.site_name,
        "title": article.title,
        "author": article.author,
        "series": article.series,
        "published_at": article.published_at,
        "fetched_at": article.fetched_at,
        "saved_ts": round(time.time(), 3),
        "word_count": article.word_count,
        "reading_minutes": article.reading_minutes,
        "images_count": len(article.images),
    }


def save_web_article_to_library(
    article: WebArticle,
    fb2_bytes: bytes,
    library_dir: str,
    *,
    on_duplicate: str = "copy",
) -> str:
    """Сохраняет .fb2 в папку Веб-клиппера и обновляет articles_index.json.

    Параметр ``on_duplicate`` управляет поведением при совпадении ``canonical_url`` / ``url``:
    - ``"copy"`` (по умолчанию): всегда сохраняет новый файл с уникальным суффиксом;
    - ``"overwrite"``: атомарно перезаписывает существующий .fb2 и обновляет запись в индексе;
    - ``"skip"``: выбрасывает :class:`WebArticleDuplicateError` с данными существующей статьи.
    """
    mode = str(on_duplicate or "copy").strip().lower()
    if mode not in ("copy", "overwrite", "skip"):
        raise ValueError(f"Unsupported on_duplicate mode: {on_duplicate!r}")

    if mode == "copy":
        return _write_fb2_and_append_index(
            library_dir,
            article.title or article.domain or "article",
            "article",
            fb2_bytes,
            lambda filename: _build_article_index_entry(article, filename),
        )

    os_mod = _facade_attr("os", os)
    prep_win = _facade_attr("prepare_windows_io_path", prepare_windows_io_path)
    atom_repl = _facade_attr("atomic_replace", atomic_replace)
    plat_override = "win32" if os_mod.name == "nt" else None
    io_lib_dir = prep_win(library_dir, platform_name=plat_override)
    index_path = os.path.join(library_dir, WEB_ARTICLES_INDEX_FILE)
    io_index_path = prep_win(index_path, platform_name=plat_override)

    target_norms = {
        _normalize_url_for_dedup(article.canonical_url or ""),
        _normalize_url_for_dedup(article.url or ""),
    }
    target_norms.discard("")

    with _ARTICLES_INDEX_LOCK:
        os.makedirs(io_lib_dir, exist_ok=True)
        index_data = _load_articles_index_unlocked(io_index_path)
        found = _find_duplicate_entry_unlocked(
            index_data,
            library_dir,
            target_norms,
            plat_override=plat_override,
            prep_win=prep_win,
        )
        if found is not None:
            dup_idx, dup_entry, existing_path = found
            if mode == "skip":
                raise WebArticleDuplicateError(
                    f"Статья уже сохранена: {article.canonical_url or article.url}",
                    existing_entry=dup_entry,
                    existing_path=existing_path,
                )
            # mode == "overwrite": атомарно заменяем существующий .fb2 и обновляем запись индекса
            io_existing = prep_win(existing_path, platform_name=plat_override)
            fd_tmp, tmp_fb2 = tempfile.mkstemp(prefix=".versto_web_", suffix=".tmp", dir=io_lib_dir)
            io_tmp_fb2 = prep_win(tmp_fb2, platform_name=plat_override)
            try:
                with os.fdopen(fd_tmp, "wb") as fh:
                    fh.write(fb2_bytes)
                    fh.flush()
                    try:
                        os.fsync(fh.fileno())
                    except OSError:
                        pass
                atom_repl(io_tmp_fb2, io_existing)
            except Exception:
                if os.path.exists(io_tmp_fb2):
                    try:
                        os.remove(io_tmp_fb2)
                    except OSError:
                        pass
                raise
            index_data[dup_idx] = _build_article_index_entry(article, os.path.basename(existing_path))
            atomic_write_text(io_index_path, json.dumps(index_data, ensure_ascii=False, indent=2))
            return existing_path

    return _write_fb2_and_append_index(
        library_dir,
        article.title or article.domain or "article",
        "article",
        fb2_bytes,
        lambda filename: _build_article_index_entry(article, filename),
    )


def save_web_digest_to_library(
    digest: WebDigest,
    fb2_bytes: bytes,
    library_dir: str,
) -> str:
    """Сохраняет дайджест .fb2 в Веб-клиппер и записывает его состав в articles_index.json."""
    return _write_fb2_and_append_index(
        library_dir,
        digest.title or "web_digest",
        "web_digest",
        fb2_bytes,
        lambda filename: {
            "kind": "digest",
            "filename": filename,
            "title": digest.title,
            "author": digest.author,
            "series": digest.series,
            "created_at": digest.created_at,
            "saved_ts": round(time.time(), 3),
            "articles_count": len(digest.articles),
            "word_count": digest.total_words,
            "reading_minutes": digest.total_reading_minutes,
            "images_count": digest.total_images,
            "articles": [
                {
                    "url": a.url,
                    "canonical_url": a.canonical_url or a.url,
                    "domain": a.domain,
                    "title": a.title,
                    "author": a.author,
                    "word_count": a.word_count,
                }
                for a in digest.articles
            ],
        },
    )


def extract_url_from_drop_file(filepath: str) -> str:
    """Извлекает http(s) URL из ярлыка .webloc (macOS) или .url (Windows)."""
    if not filepath or not os.path.isfile(filepath):
        return ""
    low = filepath.lower()
    try:
        if low.endswith(".webloc"):
            with open(filepath, "rb") as fh:
                data = plistlib.load(fh)
            if isinstance(data, dict):
                cand = str(data.get("URL") or "").strip()
                if is_safe_http_url(cand, allow_relative=False, require_https=False):
                    return cand
        elif low.endswith(".url"):
            cp = configparser.ConfigParser(interpolation=None)
            with open(filepath, encoding="utf-8", errors="replace") as fh:
                cp.read_file(fh)
            for sec in cp.sections():
                if sec.lower() == "internetshortcut":
                    cand = cp.get(sec, "url", fallback="").strip()
                    if is_safe_http_url(cand, allow_relative=False, require_https=False):
                        return cand
    except Exception:
        return ""
    return ""
