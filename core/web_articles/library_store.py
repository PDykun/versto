"""Библиотека URL: автосоздание источника, потокобезопасное сохранение .fb2/индекса и разбор .webloc/.url."""

from __future__ import annotations

import configparser
import json
import os
import plistlib
import re
import tempfile
import time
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
    WebDigest,
    _facade_attr,
)


def get_web_articles_dir(base_dir: str) -> str:
    """Возвращает путь к папке хранения статей Библиотеки URL."""
    return os.path.join(os.path.abspath(base_dir), WEB_ARTICLES_SUBDIR)


def ensure_web_articles_library_source(
    app_settings: dict,
    base_dir: str,
    *,
    library_name: str = "Статьи из веба",
) -> tuple[str, bool]:
    """Создаёт (если ещё нет) отдельную локальную Библиотеку URL в app_settings['online_libraries'].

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


def save_web_article_to_library(
    article: WebArticle,
    fb2_bytes: bytes,
    library_dir: str,
) -> str:
    """Сохраняет .fb2 в папку Библиотеки URL и обновляет articles_index.json метаданными источника."""
    return _write_fb2_and_append_index(
        library_dir,
        article.title or article.domain or "article",
        "article",
        fb2_bytes,
        lambda filename: {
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
        },
    )


def save_web_digest_to_library(
    digest: WebDigest,
    fb2_bytes: bytes,
    library_dir: str,
) -> str:
    """Сохраняет дайджест .fb2 в Библиотеку URL и записывает его состав в articles_index.json."""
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
