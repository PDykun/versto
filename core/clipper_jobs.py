"""Асинхронная очередь задач веб-клиппера «Send to Versto» (headless, без PyQt6)."""

from __future__ import annotations

import secrets
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

from core.logger import get_logger
from core.updater import is_safe_http_url
from core.web_article import (
    WebArticle,
    WebArticleDuplicateError,
    WebArticleError,
    WebDigest,
    build_web_article_fb2,
    build_web_digest_fb2,
    download_article_images,
    extract_web_article_from_html,
    extract_web_selection,
    fetch_and_extract_web_article,
    find_web_article_by_url,
    normalize_article_url,
    render_web_article_preview_cover,
    render_web_digest_preview_cover,
    save_web_article_to_library,
    save_web_digest_to_library,
)

logger = get_logger("clipper")

CLIPPER_MAX_WORKERS = 2
CLIPPER_MAX_QUEUE_DEPTH = 32
CLIPPER_JOB_TTL_SEC = 600.0
CLIPPER_MAX_DIGEST_ITEMS = 30
CLIPPER_VALID_ACTIONS = ("library", "library_and_queue")
CLIPPER_VALID_DUPLICATE_MODES = ("copy", "overwrite", "skip")


def _sanitize_index_entry(entry: dict[str, Any] | None) -> dict[str, Any]:
    """Возвращает безопасное публичное представление записи из articles_index.json."""
    if not isinstance(entry, dict):
        return {}
    return {
        "filename": str(entry.get("filename") or ""),
        "title": str(entry.get("title") or ""),
        "author": str(entry.get("author") or ""),
        "url": str(entry.get("url") or ""),
        "canonical_url": str(entry.get("canonical_url") or ""),
        "domain": str(entry.get("domain") or ""),
        "saved_ts": entry.get("saved_ts"),
        "word_count": int(entry.get("word_count") or 0),
        "reading_minutes": int(entry.get("reading_minutes") or 1),
    }


def _to_bool_flag(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    raw = str(value).strip().lower()
    if raw in ("true", "1", "yes", "on"):
        return True
    if raw in ("false", "0", "no", "off"):
        return False
    return default


@dataclass
class ClipperJob:
    """Состояние одной фоновой задачи веб-клиппера."""

    job_id: str
    kind: str  # "clip" | "digest"
    status: str = "queued"  # queued | running | done | duplicate | error | cancelled
    stage: str = "queued"
    progress_done: int = 0
    progress_total: int = 0
    created_ts: float = field(default_factory=time.time)
    updated_ts: float = field(default_factory=time.time)
    action: str = "library_and_queue"
    result: dict[str, Any] = field(default_factory=dict)
    existing: dict[str, Any] = field(default_factory=dict)
    error: str = ""

    def to_public_dict(self) -> dict[str, Any]:
        """Возвращает JSON-сериализуемый снимок статуса без раскрытия абсолютных локальных путей."""
        pub_result = {k: v for k, v in self.result.items() if k != "saved_path"} if self.result else {}
        out: dict[str, Any] = {
            "job_id": self.job_id,
            "kind": self.kind,
            "status": self.status,
            "stage": self.stage,
            "progress": {
                "done": int(self.progress_done),
                "total": int(self.progress_total),
            },
            "action": self.action,
            "created_ts": round(self.created_ts, 3),
            "updated_ts": round(self.updated_ts, 3),
        }
        if pub_result:
            out["result"] = pub_result
        if self.existing:
            out["existing"] = dict(self.existing)
        if self.error:
            out["error"] = self.error
        return out


class ClipperJobManager:
    """Потокобезопасная фоновая очередь обработки запросов /clipper/v1/clip и /clipper/v1/digest."""

    def __init__(
        self,
        *,
        library_dir_provider: Callable[[], str],
        on_saved: Callable[[dict[str, Any]], None] | None = None,
        default_action: str = "library_and_queue",
        default_include_images: bool = True,
        max_workers: int = CLIPPER_MAX_WORKERS,
        max_queue_depth: int = CLIPPER_MAX_QUEUE_DEPTH,
        job_ttl_sec: float = CLIPPER_JOB_TTL_SEC,
    ) -> None:
        self._library_dir_provider = library_dir_provider
        self._on_saved = on_saved
        self._default_action = (
            default_action if default_action in CLIPPER_VALID_ACTIONS else "library_and_queue"
        )
        self._default_include_images = bool(default_include_images)
        self._max_queue_depth = max(1, int(max_queue_depth))
        self._job_ttl_sec = max(10.0, float(job_ttl_sec))
        self._lock = threading.RLock()
        self._jobs: dict[str, ClipperJob] = {}
        self._cancel_event = threading.Event()
        self._closed = False
        self._executor = ThreadPoolExecutor(
            max_workers=max(1, int(max_workers)),
            thread_name_prefix="VerstoClipper",
        )

    def _get_library_dir(self) -> str:
        raw = str(self._library_dir_provider() or "").strip()
        if not raw:
            raise WebArticleError("Каталог Библиотеки URL не настроен")
        return raw

    def _prune_expired_locked(self) -> None:
        cutoff = time.time() - self._job_ttl_sec
        expired = [
            jid
            for jid, job in self._jobs.items()
            if job.status in ("done", "duplicate", "error", "cancelled") and job.updated_ts < cutoff
        ]
        for jid in expired:
            self._jobs.pop(jid, None)

    def _active_count_locked(self) -> int:
        return sum(1 for j in self._jobs.values() if j.status in ("queued", "running"))

    def check_url(self, url: str) -> dict[str, Any]:
        """Проверяет, сохранена ли статья с таким URL в Библиотеке URL."""
        norm = normalize_article_url(url)
        if not norm or not is_safe_http_url(norm, allow_relative=False, require_https=False):
            return {"exists": False, "entry": None}
        try:
            lib_dir = self._get_library_dir()
        except WebArticleError:
            return {"exists": False, "entry": None}
        found = find_web_article_by_url(lib_dir, norm)
        if found is None:
            return {"exists": False, "entry": None}
        entry, _path = found
        return {"exists": True, "entry": _sanitize_index_entry(entry)}

    def submit_clip(self, payload: dict[str, Any]) -> tuple[ClipperJob | None, int, dict[str, Any] | None]:
        """Валидирует и ставит в очередь задачу сохранения статьи или выделенного фрагмента."""
        if not isinstance(payload, dict):
            return None, 400, {"error": "JSON object expected"}

        raw_url = str(payload.get("url") or "").strip()
        url = normalize_article_url(raw_url)
        if not url or not is_safe_http_url(url, allow_relative=False, require_https=False):
            return None, 400, {"error": "Valid http(s) url is required"}

        raw_action = str(payload.get("action") or self._default_action).strip().lower()
        if raw_action not in CLIPPER_VALID_ACTIONS:
            return None, 400, {"error": f"Unsupported action: {raw_action}"}

        on_duplicate = str(payload.get("on_duplicate") or "copy").strip().lower()
        if on_duplicate not in CLIPPER_VALID_DUPLICATE_MODES:
            return None, 400, {"error": f"Unsupported on_duplicate: {on_duplicate}"}

        selection_html = payload.get("selection_html")
        if selection_html is not None and not isinstance(selection_html, str):
            return None, 400, {"error": "selection_html must be a string"}
        html_text = payload.get("html")
        if html_text is not None and not isinstance(html_text, str):
            return None, 400, {"error": "html must be a string"}
        inline_images = payload.get("inline_images")
        if inline_images is not None and not isinstance(inline_images, dict):
            return None, 400, {"error": "inline_images must be an object"}

        try:
            lib_dir = self._get_library_dir()
        except WebArticleError as exc:
            return None, 503, {"error": str(exc)}

        if on_duplicate == "skip":
            found = find_web_article_by_url(lib_dir, url)
            if found is not None:
                entry, _fp = found
                return None, 409, {
                    "error": "Article already exists",
                    "code": "duplicate",
                    "existing": _sanitize_index_entry(entry),
                }

        norm_payload = {
            "url": url,
            "html": html_text if html_text else "",
            "selection_html": selection_html if selection_html else "",
            "inline_images": dict(inline_images) if isinstance(inline_images, dict) else None,
            "title": str(payload.get("title") or "").strip(),
            "author": str(payload.get("author") or "").strip(),
            "site_name": str(payload.get("site_name") or "").strip(),
            "series": str(payload.get("series") or "").strip(),
            "lang": str(payload.get("lang") or "").strip(),
            "action": raw_action,
            "on_duplicate": on_duplicate,
            "include_images": _to_bool_flag(payload.get("include_images"), self._default_include_images),
            "footnotes_for_links": _to_bool_flag(payload.get("footnotes_for_links"), True),
        }

        with self._lock:
            if self._closed or self._cancel_event.is_set():
                return None, 503, {"error": "Clipper is shutting down"}
            self._prune_expired_locked()
            if self._active_count_locked() >= self._max_queue_depth:
                return None, 429, {"error": "Clipper queue is full"}
            job = ClipperJob(
                job_id=secrets.token_urlsafe(12),
                kind="clip",
                status="queued",
                stage="queued",
                action=raw_action,
            )
            self._jobs[job.job_id] = job
            self._executor.submit(self._run_clip_job, job.job_id, norm_payload)
            return job, 202, None

    def submit_digest(self, payload: dict[str, Any]) -> tuple[ClipperJob | None, int, dict[str, Any] | None]:
        """Валидирует и ставит в очередь задачу сборки дайджеста из нескольких вкладок/URL."""
        if not isinstance(payload, dict):
            return None, 400, {"error": "JSON object expected"}

        raw_items = payload.get("items")
        if not isinstance(raw_items, list) or not raw_items:
            return None, 400, {"error": "Non-empty items list is required"}
        if len(raw_items) > CLIPPER_MAX_DIGEST_ITEMS:
            return None, 400, {"error": f"Too many items (max {CLIPPER_MAX_DIGEST_ITEMS})"}

        norm_items: list[dict[str, Any]] = []
        seen_urls: set[str] = set()
        for raw_it in raw_items:
            if isinstance(raw_it, str):
                it_url = normalize_article_url(raw_it)
                it_obj: dict[str, Any] = {"url": it_url}
            elif isinstance(raw_it, dict):
                it_url = normalize_article_url(str(raw_it.get("url") or ""))
                it_obj = {
                    "url": it_url,
                    "html": raw_it.get("html") if isinstance(raw_it.get("html"), str) else "",
                    "inline_images": dict(raw_it["inline_images"]) if isinstance(raw_it.get("inline_images"), dict) else None,
                    "title": str(raw_it.get("title") or "").strip(),
                    "author": str(raw_it.get("author") or "").strip(),
                    "site_name": str(raw_it.get("site_name") or "").strip(),
                }
            else:
                continue
            if not it_url or not is_safe_http_url(it_url, allow_relative=False, require_https=False):
                continue
            if it_url in seen_urls:
                continue
            seen_urls.add(it_url)
            norm_items.append(it_obj)

        if not norm_items:
            return None, 400, {"error": "No valid http(s) URLs in items"}

        raw_action = str(payload.get("action") or self._default_action).strip().lower()
        if raw_action not in CLIPPER_VALID_ACTIONS:
            return None, 400, {"error": f"Unsupported action: {raw_action}"}

        try:
            self._get_library_dir()
        except WebArticleError as exc:
            return None, 503, {"error": str(exc)}

        norm_payload = {
            "title": str(payload.get("title") or "").strip(),
            "author": str(payload.get("author") or "").strip(),
            "series": str(payload.get("series") or "").strip(),
            "lang": str(payload.get("lang") or "").strip(),
            "items": norm_items,
            "action": raw_action,
            "include_images": _to_bool_flag(payload.get("include_images"), self._default_include_images),
            "footnotes_for_links": _to_bool_flag(payload.get("footnotes_for_links"), True),
        }

        with self._lock:
            if self._closed or self._cancel_event.is_set():
                return None, 503, {"error": "Clipper is shutting down"}
            self._prune_expired_locked()
            if self._active_count_locked() >= self._max_queue_depth:
                return None, 429, {"error": "Clipper queue is full"}
            job = ClipperJob(
                job_id=secrets.token_urlsafe(12),
                kind="digest",
                status="queued",
                stage="queued",
                progress_total=len(norm_items),
                action=raw_action,
            )
            self._jobs[job.job_id] = job
            self._executor.submit(self._run_digest_job, job.job_id, norm_payload)
            return job, 202, None

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            self._prune_expired_locked()
            job = self._jobs.get(str(job_id or ""))
            return job.to_public_dict() if job is not None else None

    def _update_job(
        self,
        job_id: str,
        *,
        status: str | None = None,
        stage: str | None = None,
        progress_done: int | None = None,
        progress_total: int | None = None,
        result: dict[str, Any] | None = None,
        existing: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            if status is not None:
                job.status = status
            if stage is not None:
                job.stage = stage
            if progress_done is not None:
                job.progress_done = int(progress_done)
            if progress_total is not None:
                job.progress_total = int(progress_total)
            if result is not None:
                job.result = dict(result)
            if existing is not None:
                job.existing = dict(existing)
            if error is not None:
                job.error = str(error)
            job.updated_ts = time.time()

    def _emit_saved(self, event: dict[str, Any]) -> None:
        cb = self._on_saved
        if cb is None:
            return
        try:
            cb(dict(event))
        except Exception as exc:
            logger.debug("Ошибка callback on_saved клиппера: %s", exc)

    def _run_clip_job(self, job_id: str, payload: dict[str, Any]) -> None:
        if self._cancel_event.is_set():
            self._update_job(job_id, status="cancelled", stage="cancelled")
            return

        self._update_job(job_id, status="running", stage="extract")

        def _prog(stage: str, done: int, total: int) -> None:
            self._update_job(job_id, stage=stage, progress_done=done, progress_total=total)

        try:
            url = payload["url"]
            include_images = bool(payload["include_images"])
            inline_images = payload.get("inline_images")

            if payload.get("selection_html"):
                article = extract_web_selection(
                    payload["selection_html"],
                    url,
                    title=payload.get("title") or "",
                    author=payload.get("author") or "",
                    site_name=payload.get("site_name") or "",
                    lang=payload.get("lang") or "",
                )
                if include_images:
                    download_article_images(
                        article,
                        include_body_images=True,
                        inline_images=inline_images,
                        cancel_event=self._cancel_event,
                        progress_cb=_prog,
                    )
            elif payload.get("html"):
                article = extract_web_article_from_html(
                    payload["html"],
                    url,
                    include_images=include_images,
                    inline_images=inline_images,
                    cancel_event=self._cancel_event,
                    progress_cb=_prog,
                )
            else:
                article = fetch_and_extract_web_article(
                    url,
                    include_images=include_images,
                    cancel_event=self._cancel_event,
                    progress_cb=_prog,
                )

            if self._cancel_event.is_set():
                self._update_job(job_id, status="cancelled", stage="cancelled")
                return

            if payload.get("title"):
                article.title = payload["title"]
            if payload.get("author"):
                article.author = payload["author"]
            if payload.get("site_name"):
                article.site_name = payload["site_name"]
            if payload.get("series"):
                article.series = payload["series"]
            if payload.get("lang"):
                article.lang = payload["lang"]

            self._update_job(job_id, stage="fb2")
            cov_bytes, cov_mime = render_web_article_preview_cover(article)
            fb2_bytes = build_web_article_fb2(
                article,
                include_images=include_images,
                footnotes_for_links=bool(payload.get("footnotes_for_links", True)),
                cover_bytes=cov_bytes,
                cover_mime=cov_mime,
            )

            self._update_job(job_id, stage="save")
            lib_dir = self._get_library_dir()
            saved_path = save_web_article_to_library(
                article,
                fb2_bytes,
                lib_dir,
                on_duplicate=payload["on_duplicate"],
            )

            import os

            event = {
                "kind": "clip",
                "action": payload["action"],
                "saved_path": saved_path,
                "filename": os.path.basename(saved_path),
                "title": article.title,
                "author": article.author,
                "url": article.url,
                "canonical_url": article.canonical_url or article.url,
                "word_count": article.word_count,
                "reading_minutes": article.reading_minutes,
                "images_count": len(article.images),
                "low_content_warning": bool(article.low_content_warning),
            }
            self._update_job(job_id, status="done", stage="done", result=event)
            self._emit_saved(event)
        except WebArticleDuplicateError as dup_exc:
            self._update_job(
                job_id,
                status="duplicate",
                stage="done",
                existing=_sanitize_index_entry(dup_exc.existing_entry),
                error=str(dup_exc),
            )
        except Exception as exc:
            logger.warning("Ошибка задачи веб-клиппера %s: %s", job_id, exc)
            self._update_job(job_id, status="error", stage="error", error=str(exc))

    def _run_digest_job(self, job_id: str, payload: dict[str, Any]) -> None:
        if self._cancel_event.is_set():
            self._update_job(job_id, status="cancelled", stage="cancelled")
            return

        items: list[dict[str, Any]] = payload["items"]
        total_items = len(items)
        include_images = bool(payload["include_images"])
        self._update_job(job_id, status="running", stage="extract", progress_done=0, progress_total=total_items)

        articles: list[WebArticle] = []
        errors: list[dict[str, str]] = []

        for idx, item in enumerate(items, start=1):
            if self._cancel_event.is_set():
                self._update_job(job_id, status="cancelled", stage="cancelled")
                return
            it_url = item["url"]
            try:
                if item.get("html"):
                    art = extract_web_article_from_html(
                        item["html"],
                        it_url,
                        include_images=include_images,
                        inline_images=item.get("inline_images"),
                        cancel_event=self._cancel_event,
                    )
                else:
                    art = fetch_and_extract_web_article(
                        it_url,
                        include_images=include_images,
                        cancel_event=self._cancel_event,
                    )
                if item.get("title"):
                    art.title = item["title"]
                if item.get("author"):
                    art.author = item["author"]
                if item.get("site_name"):
                    art.site_name = item["site_name"]
                articles.append(art)
            except Exception as exc:
                logger.warning("Дайджест клиппера %s: ошибка %s: %s", job_id, it_url, exc)
                errors.append({"url": it_url, "error": str(exc)})
            self._update_job(job_id, progress_done=idx, progress_total=total_items)

        if self._cancel_event.is_set():
            self._update_job(job_id, status="cancelled", stage="cancelled")
            return

        if not articles:
            err_msg = errors[0]["error"] if errors else "Не удалось извлечь ни одной статьи"
            self._update_job(job_id, status="error", stage="error", error=err_msg)
            return

        try:
            self._update_job(job_id, stage="fb2")
            digest_title = payload.get("title") or f"Web Digest ({len(articles)})"
            digest_author = payload.get("author") or ", ".join(
                dict.fromkeys((a.site_name or a.domain or "").strip() for a in articles if (a.site_name or a.domain))
            )[:120]
            digest_lang = payload.get("lang") or articles[0].lang or "ru"
            digest = WebDigest(
                title=digest_title,
                author=digest_author,
                series=payload.get("series") or "Web Digest",
                lang=digest_lang,
                articles=articles,
            )
            cov_bytes, cov_mime = render_web_digest_preview_cover(digest)
            fb2_bytes = build_web_digest_fb2(
                digest,
                include_images=include_images,
                footnotes_for_links=bool(payload.get("footnotes_for_links", True)),
                cover_bytes=cov_bytes,
                cover_mime=cov_mime,
            )

            self._update_job(job_id, stage="save")
            lib_dir = self._get_library_dir()
            saved_path = save_web_digest_to_library(digest, fb2_bytes, lib_dir)

            import os

            event = {
                "kind": "digest",
                "action": payload["action"],
                "saved_path": saved_path,
                "filename": os.path.basename(saved_path),
                "title": digest.title,
                "author": digest.author,
                "articles_count": len(articles),
                "failed_count": len(errors),
                "errors": errors,
                "word_count": digest.total_words,
                "reading_minutes": digest.total_reading_minutes,
                "images_count": digest.total_images,
            }
            self._update_job(job_id, status="done", stage="done", result=event)
            self._emit_saved(event)
        except Exception as exc:
            logger.warning("Ошибка сборки дайджеста клиппера %s: %s", job_id, exc)
            self._update_job(job_id, status="error", stage="error", error=str(exc))

    def shutdown(self, *, wait: bool = False) -> None:
        self._cancel_event.set()
        with self._lock:
            self._closed = True
            for job in self._jobs.values():
                if job.status == "queued":
                    job.status = "cancelled"
                    job.stage = "cancelled"
                    job.updated_ts = time.time()
        try:
            self._executor.shutdown(wait=wait, cancel_futures=True)
        except TypeError:
            self._executor.shutdown(wait=wait)
