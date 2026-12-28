"""Headless-обновление подписок, планировщик рецептов и конвейер сборки автодайджестов."""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from core.feeds.digest_builder import build_digest_from_feed_items
from core.feeds.discovery import fetch_and_parse_feed
from core.feeds.models import DigestBuildResult, FeedError
from core.logger import get_logger
from core.user_state import UserStateStore, utc_now_iso
from core.user_state_feeds import DigestRecipe, DigestRun, WebFeed, WebFeedItem
from core.web_articles.library_store import save_web_digest_to_library

logger = get_logger("feeds.scheduler")


@dataclass(frozen=True)
class FeedRefreshResult:
    """Результат обновления одной RSS/Atom/Substack подписки."""

    feed_id: int
    title: str
    ok: bool
    new_items: int = 0
    updated_items: int = 0
    error: str = ""
    not_modified: bool = False


def _parse_iso_utc(raw: str | None) -> datetime | None:
    text = str(raw or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _parse_hhmm(raw: Any, default_hour: int = 7, default_minute: int = 30) -> tuple[int, int]:
    text = str(raw or "").strip()
    if ":" in text:
        parts = text.split(":", 1)
        try:
            hh = max(0, min(23, int(parts[0].strip())))
            mm = max(0, min(59, int(parts[1].strip())))
            return hh, mm
        except ValueError:
            pass
    return default_hour, default_minute


def _load_json_dict(raw: str) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except (json.JSONDecodeError, TypeError, ValueError):
        return {}


def refresh_feed(
    store: UserStateStore,
    feed: WebFeed,
    *,
    cancel_event=None,
    fetcher=None,
    now_iso: str | None = None,
) -> FeedRefreshResult:
    """Загружает свежие записи подписки, сохраняет их в ``web_feed_items`` и обновляет метаданные ленты."""
    ts = now_iso or utc_now_iso()
    try:
        parsed = fetch_and_parse_feed(
            feed.url,
            etag=feed.etag,
            last_modified=feed.last_modified,
            cancel_event=cancel_event,
            fetcher=fetcher,
        )
    except Exception as exc:
        err_msg = str(exc)
        logger.debug("Ошибка обновления ленты #%d (%s): %s", feed.id, feed.title, err_msg)
        store.update_web_feed(feed.id, last_error=err_msg, now_iso=ts)
        return FeedRefreshResult(feed_id=feed.id, title=feed.title, ok=False, error=err_msg)

    if parsed.not_modified:
        store.update_web_feed(
            feed.id,
            etag=parsed.etag or feed.etag,
            last_modified=parsed.last_modified or feed.last_modified,
            last_fetched_at=ts,
            last_error="",
            now_iso=ts,
        )
        return FeedRefreshResult(
            feed_id=feed.id,
            title=feed.title,
            ok=True,
            new_items=0,
            updated_items=0,
            not_modified=True,
        )

    new_cnt = 0
    upd_cnt = 0
    for entry in parsed.entries:
        if cancel_event is not None and cancel_event.is_set():
            break
        _item, created = store.upsert_web_feed_item(
            feed_id=feed.id,
            source_kind=parsed.feed_kind,
            guid=entry.guid,
            url=entry.url,
            norm_url=entry.norm_url,
            title=entry.title,
            author=entry.author,
            domain=entry.domain,
            site_name=parsed.title or feed.title,
            excerpt=entry.excerpt,
            content_html=entry.content_html,
            word_count=entry.word_count,
            reading_minutes=entry.reading_minutes,
            state="inbox",
            published_at=entry.published_at,
            now_iso=ts,
        )
        if created:
            new_cnt += 1
        else:
            upd_cnt += 1

    store.update_web_feed(
        feed.id,
        site_url=parsed.site_url or feed.site_url,
        feed_kind=parsed.feed_kind or feed.feed_kind,
        etag=parsed.etag,
        last_modified=parsed.last_modified,
        last_fetched_at=ts,
        last_error="",
        now_iso=ts,
    )
    return FeedRefreshResult(
        feed_id=feed.id,
        title=feed.title,
        ok=True,
        new_items=new_cnt,
        updated_items=upd_cnt,
    )


def refresh_all_enabled_feeds(
    store: UserStateStore,
    *,
    cancel_event=None,
    fetcher=None,
    progress_cb: Callable[[int, int, str], None] | None = None,
    now_iso: str | None = None,
) -> list[FeedRefreshResult]:
    """Последовательно обновляет все активные подписки из ``user_state.db``."""
    feeds = store.list_web_feeds(enabled_only=True)
    total = len(feeds)
    results: list[FeedRefreshResult] = []
    for idx, feed in enumerate(feeds, start=1):
        if cancel_event is not None and cancel_event.is_set():
            break
        if callable(progress_cb):
            progress_cb(idx, total, feed.title)
        results.append(
            refresh_feed(
                store,
                feed,
                cancel_event=cancel_event,
                fetcher=fetcher,
                now_iso=now_iso,
            )
        )
    return results


def is_recipe_due(
    recipe: DigestRecipe,
    *,
    now: datetime | None = None,
    pending_items_count: int = 0,
) -> bool:
    """Проверяет, пора ли запускать рецепт автодайджеста по расписанию или порогу накопления."""
    if not recipe.enabled:
        return False
    kind = recipe.schedule_kind
    if kind == "manual":
        return False

    if now is None:
        local_now = datetime.now().astimezone()
    elif now.tzinfo is None:
        local_now = now.astimezone()
    else:
        local_now = now

    tz = local_now.tzinfo
    cfg = _load_json_dict(recipe.schedule_config_json)
    last_dt = _parse_iso_utc(recipe.last_run_at)

    if kind == "on_count":
        try:
            threshold = max(1, min(50, int(cfg.get("threshold", 5))))
        except (TypeError, ValueError):
            threshold = 5
        return pending_items_count >= threshold

    if kind == "interval_hours":
        try:
            hours = max(1, min(168, int(cfg.get("hours", 12))))
        except (TypeError, ValueError):
            hours = 12
        if last_dt is None:
            return True
        return (local_now.astimezone(UTC) - last_dt) >= timedelta(hours=hours)

    if kind == "daily":
        hh, mm = _parse_hhmm(cfg.get("time"), 7, 30)
        today_slot = local_now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if local_now < today_slot:
            return False
        if last_dt is None:
            return True
        last_local = last_dt.astimezone(tz)
        return last_local < today_slot

    if kind == "weekly":
        try:
            weekday = max(0, min(6, int(cfg.get("weekday", 6))))
        except (TypeError, ValueError):
            weekday = 6
        hh, mm = _parse_hhmm(cfg.get("time"), 9, 0)
        days_since = (local_now.weekday() - weekday) % 7
        slot = (local_now - timedelta(days=days_since)).replace(hour=hh, minute=mm, second=0, microsecond=0)
        if local_now < slot:
            slot -= timedelta(days=7)
        if last_dt is None:
            return True
        last_local = last_dt.astimezone(tz)
        return last_local < slot

    return False


def select_items_for_recipe(
    store: UserStateStore,
    recipe: DigestRecipe,
    *,
    now: datetime | None = None,
) -> list[WebFeedItem]:
    """Подбирает статьи для рецепта с учётом фильтра источников, приоритета ``digest_queue`` и лимита."""
    flt = _load_json_dict(recipe.source_filter_json)
    raw_states = flt.get("states")
    states = (
        [str(s).strip().lower() for s in raw_states if str(s or "").strip()]
        if isinstance(raw_states, list) and raw_states
        else ["digest_queue", "inbox"]
    )

    allowed_feed_ids: set[int] | None = None
    if isinstance(flt.get("feed_ids"), list) and flt["feed_ids"]:
        allowed_feed_ids = set()
        for entry in flt["feed_ids"]:
            try:
                allowed_feed_ids.add(int(entry))
            except (TypeError, ValueError):
                continue

    if isinstance(flt.get("folders"), list) and flt["folders"]:
        target_folders = {str(f or "").strip().lower() for f in flt["folders"] if str(f or "").strip()}
        folder_feed_ids = {f.id for f in store.list_web_feeds() if f.folder.strip().lower() in target_folders}
        if allowed_feed_ids is None:
            allowed_feed_ids = folder_feed_ids
        else:
            allowed_feed_ids |= folder_feed_ids

    include_clipper = bool(flt.get("include_clipper", allowed_feed_ids is None))

    try:
        min_words = max(0, int(flt.get("min_words") or 0))
    except (TypeError, ValueError):
        min_words = 0

    cutoff_dt: datetime | None = None
    if flt.get("max_age_days") is not None:
        try:
            days = max(1, int(flt["max_age_days"]))
            cutoff_dt = (now or datetime.now(UTC)).astimezone(UTC) - timedelta(days=days)
        except (TypeError, ValueError):
            cutoff_dt = None

    candidates = store.list_web_feed_items(states=states, limit=500)
    filtered: list[WebFeedItem] = []
    for item in candidates:
        if item.source_kind in ("clipper", "manual") and item.feed_id is None:
            if not include_clipper:
                continue
        elif allowed_feed_ids is not None:
            if item.feed_id not in allowed_feed_ids:
                continue

        if min_words > 0 and item.word_count > 0 and item.word_count < min_words:
            continue

        if cutoff_dt is not None:
            item_dt = _parse_iso_utc(item.published_at) or _parse_iso_utc(item.fetched_at)
            if item_dt is not None and item_dt < cutoff_dt:
                continue

        filtered.append(item)

    # Приоритет: сначала статьи из явной очереди «В дайджест» (digest_queue), затем свежие из inbox
    filtered.sort(
        key=lambda it: (
            0 if it.state == "digest_queue" else 1,
            -(int((_parse_iso_utc(it.published_at) or _parse_iso_utc(it.fetched_at) or datetime(1970, 1, 1, tzinfo=UTC)).timestamp())),
            -it.id,
        )
    )
    return filtered[: recipe.max_articles]


def execute_digest_recipe(
    store: UserStateStore,
    recipe: DigestRecipe,
    *,
    output_dir: str,
    items: Sequence[WebFeedItem] | None = None,
    title: str = "",
    cancel_event=None,
    article_fetcher=None,
    deliver_cb: Callable[[str, DigestRecipe, DigestBuildResult], str | None] | None = None,
    fonts_dir: Path | str | None = None,
    now_iso: str | None = None,
) -> DigestRun:
    """Выполняет рецепт: подбирает статьи, собирает FB2, сохраняет на диск, фиксирует ``DigestRun`` и обновляет статусы."""
    ts = now_iso or utc_now_iso()
    selected = list(items) if items is not None else select_items_for_recipe(store, recipe)
    if not selected:
        raise FeedError(f"Нет подходящих статей для рецепта «{recipe.name}»")

    date_tag = ts[:10]
    eff_title = str(title or "").strip() or f"{recipe.name} — {date_tag}"
    build_res = build_digest_from_feed_items(
        selected,
        title=eff_title,
        include_images=recipe.include_images,
        footnotes_for_links=recipe.footnotes_for_links,
        fonts_dir=fonts_dir,
        cancel_event=cancel_event,
        article_fetcher=article_fetcher,
    )

    fb2_path = save_web_digest_to_library(build_res.digest, build_res.fb2_bytes, output_dir)
    converted_path = ""
    delivery_status = "created"
    error_text = ""

    def _invoke_deliver_cb() -> str | None:
        assert callable(deliver_cb)
        try:
            return deliver_cb(fb2_path, recipe, build_res, cancel_event=cancel_event)
        except TypeError as exc:
            if "cancel_event" in str(exc):
                return deliver_cb(fb2_path, recipe, build_res)
            raise

    if recipe.delivery_channel == "usb_pending":
        delivery_status = "pending_usb"
        if callable(deliver_cb):
            try:
                out_path = _invoke_deliver_cb()
                out_clean = str(out_path or "").strip()
                if out_clean and os.path.normcase(os.path.abspath(out_clean)) != os.path.normcase(
                    os.path.abspath(fb2_path)
                ):
                    converted_path = out_clean
            except Exception as exc:
                delivery_status = "failed"
                error_text = str(exc)
                logger.warning("Ошибка подготовки дайджеста «%s»: %s", eff_title, exc)
    elif recipe.delivery_channel in ("none", "opds_only"):
        delivery_status = "created"
        if callable(deliver_cb):
            try:
                out_path = _invoke_deliver_cb()
                out_clean = str(out_path or "").strip()
                if out_clean and os.path.normcase(os.path.abspath(out_clean)) != os.path.normcase(
                    os.path.abspath(fb2_path)
                ):
                    converted_path = out_clean
            except Exception as exc:
                delivery_status = "failed"
                error_text = str(exc)
                logger.warning("Ошибка конвертации дайджеста «%s»: %s", eff_title, exc)
    elif callable(deliver_cb):
        try:
            out_path = _invoke_deliver_cb()
            converted_path = str(out_path or "").strip()
            delivery_status = "sent"
        except Exception as exc:
            delivery_status = "failed"
            error_text = str(exc)
            logger.warning("Ошибка доставки дайджеста «%s»: %s", eff_title, exc)

    run = store.record_digest_run(
        title=eff_title,
        recipe_id=recipe.id if recipe.id > 0 else None,
        articles_count=len(build_res.included_item_ids),
        reading_minutes=build_res.digest.total_reading_minutes,
        item_ids=build_res.included_item_ids,
        fb2_path=fb2_path,
        converted_path=converted_path,
        output_format=recipe.output_format or "fb2",
        delivery_channel=recipe.delivery_channel,
        delivery_status=delivery_status,
        error_text=error_text,
        now_iso=ts,
    )

    if delivery_status != "failed" and recipe.mark_delivered_state in ("delivered", "archived"):
        store.set_web_feed_items_state(build_res.included_item_ids, recipe.mark_delivered_state, now_iso=ts)

    return run
