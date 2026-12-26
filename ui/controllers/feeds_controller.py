"""Контроллер вкладки «Периодика» (RSS / Substack / Веб-клиппер / Автодайджесты)."""

from __future__ import annotations

import copy
import os
import re
import webbrowser
from datetime import datetime
from typing import Any

from lxml import html as lxml_html
from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import QFileDialog, QListWidgetItem, QMenu

from core.feeds.delivery import deliver_digest_file
from core.feeds.migration import migrate_web_articles_index_to_feed_items
from core.feeds.models import OpmlFeedEntry
from core.feeds.opml import export_opml_bytes, parse_opml_bytes
from core.feeds.usb_queue import flush_pending_usb_runs
from core.i18n import tr
from core.logger import get_logger
from core.user_state_feeds import DigestRecipe, WebFeedItem
from core.web_articles.library_store import get_web_articles_dir
from core.workers import stop_qthread_safely
from core.workers.feed_workers import (
    DigestBuildWorker,
    FeedDiscoverWorker,
    FeedRefreshWorker,
    FeedSchedulerManager,
)
from ui.app_runtime import AppContext, ContextAwareController
from ui.dialogs import AddFeedDialog, DigestRecipeDialog, show_themed_message
from ui.pages import PAGE_FEEDS_INDEX
from ui.pages.refs import FeedsPageRefs

logger = get_logger("app.feeds")

_PREVIEW_MAX_CHARS = 4000
_PREVIEW_MULTI_LIST_LIMIT = 8
_BLOCK_END_RE = re.compile(r"</(?:p|div|li|h[1-6]|blockquote|tr|section|article)\s*>|<br\s*/?>", re.IGNORECASE)
_SPACE_RE = re.compile(r"[ \t\r\f\v]+")
_MULTI_NL_RE = re.compile(r"\n{3,}")


def _extract_preview_plain_text(item: WebFeedItem, *, max_chars: int = _PREVIEW_MAX_CHARS) -> str:
    """Извлекает компактный plain-text предпросмотр статьи без сетевых и файловых запросов."""
    text = ""
    raw_html = (item.content_html or "").strip()
    if raw_html:
        try:
            with_breaks = _BLOCK_END_RE.sub("\n\n", raw_html)
            doc = lxml_html.fromstring(f"<div>{with_breaks}</div>")
            for bad in doc.xpath(".//script|.//style|.//noscript"):
                bad.drop_tree()
            text = doc.text_content()
        except Exception:
            text = ""
    if not text.strip():
        text = (item.excerpt or "").strip()
    if not text:
        return ""
    lines = [_SPACE_RE.sub(" ", ln).strip() for ln in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    normalized = _MULTI_NL_RE.sub("\n\n", "\n".join(lines)).strip()
    if len(normalized) > max_chars:
        return normalized[: max_chars - 1].rstrip() + "…"
    return normalized


class FeedsController(ContextAwareController):
    """Управляет подписками RSS/Substack, потоком чтения, очередью дайджеста и расписанием."""

    _HOST_SYNC_ATTRS = frozenset(
        {
            "_feed_scheduler",
            "_feed_discover_worker",
            "_feed_refresh_worker",
            "_feed_digest_worker",
            "_feeds_active_bucket",
            "_feeds_active_feed_id",
            "_feeds_migrated",
            "_feeds_stream_items_by_id",
        }
    )

    def __init__(self, ctx: AppContext | None = None, *args, **kwargs):
        super().__init__(ctx, *args, **kwargs)
        self._feed_scheduler: FeedSchedulerManager | None = None
        self._feed_discover_worker: FeedDiscoverWorker | None = None
        self._feed_refresh_worker: FeedRefreshWorker | None = None
        self._feed_digest_worker: DigestBuildWorker | None = None
        self._feeds_active_bucket: str = "all"
        self._feeds_active_feed_id: int | None = None
        self._feeds_migrated: bool = False
        self._feeds_stream_items_by_id: dict[int, WebFeedItem] = {}

    def _feeds_view(self) -> FeedsPageRefs | None:
        return self.views.feeds

    def _get_digests_output_dir(self) -> str:
        base = str(getattr(self, "base_dir", ".") or ".")
        out_dir = os.path.join(base, "digests")
        os.makedirs(out_dir, exist_ok=True)
        return out_dir

    def _get_store(self):
        getter = getattr(self, "_get_user_state_store", None)
        if callable(getter):
            return getter()
        return getattr(self, "_user_state_store", None)

    def _show_toast(self, text: str, kind: str = "info") -> None:
        fn = getattr(self, "show_toast", None)
        if callable(fn):
            try:
                fn(text, kind=kind)
            except RuntimeError:
                pass

    def _notify_message(self, title: str, text: str, kind: str = "info") -> None:
        ctx = self.__dict__.get("_ctx")
        if ctx is not None and ctx.dialog_service is not None and hasattr(ctx.dialog_service, "show_message"):
            ctx.dialog_service.show_message(self._qt_parent(), title, text, kind)
            return
        show_themed_message(self._qt_parent(), title, text, kind)

    # ── Жизненный цикл ──────────────────────────────────────────────────

    def init_feeds_subsystem(self) -> None:
        """Запускает идемпотентную миграцию статей клиппера, применяет состояние панелей и планировщик."""
        store = self._get_store()
        if store is not None and not self._feeds_migrated:
            self._feeds_migrated = True
            try:
                articles_dir = get_web_articles_dir(str(getattr(self, "base_dir", ".") or "."))
                res = migrate_web_articles_index_to_feed_items(store, articles_dir)
                imported = int(res.get("imported_items", 0) or 0)
                if imported:
                    logger.info("Мигрировано статей веб-клиппера в Периодику: %d", imported)
            except Exception as exc:
                logger.warning("Ошибка миграции статей веб-клиппера в Периодику: %s", exc)

        self._apply_feeds_panel_states()
        self.update_feeds_nav_badge()

        if self._feed_scheduler is None:
            raw_interval = self.app_settings.get("feeds_refresh_interval_min", 60)
            try:
                interval_min = max(5, int(raw_interval))
            except (TypeError, ValueError):
                interval_min = 60
            auto_enabled = str(self.app_settings.get("feeds_auto_refresh_enabled", "true")).strip().lower() == "true"
            sched = FeedSchedulerManager(
                store_provider=self._get_store,
                output_dir_provider=self._get_digests_output_dir,
                poll_interval_ms=interval_min * 60 * 1000,
                auto_refresh_feeds=auto_enabled,
                auto_build_due_recipes=auto_enabled,
                deliver_cb=self._deliver_digest_path,
                parent=self._qt_parent(),
            )
            sched.feeds_refreshed.connect(self._on_scheduler_feeds_refreshed)
            sched.digest_built.connect(self._on_scheduler_digest_built)
            sched.error_occurred.connect(lambda err: logger.warning("Ошибка планировщика Периодики: %s", err))
            self._feed_scheduler = sched
            if auto_enabled:
                sched.start()

    def stop_feeds_subsystem(self) -> None:
        """Корректно останавливает планировщик и все фоновые воркеры Периодики."""
        sched = self._feed_scheduler
        self._feed_scheduler = None
        if sched is not None:
            try:
                sched.stop(timeout_ms=2000)
            except Exception as exc:
                logger.debug("Ошибка остановки FeedSchedulerManager: %s", exc)

        for attr, label in (
            ("_feed_discover_worker", "FeedDiscoverWorker"),
            ("_feed_refresh_worker", "FeedRefreshWorker"),
            ("_feed_digest_worker", "DigestBuildWorker"),
        ):
            worker = getattr(self, attr, None)
            setattr(self, attr, None)
            if worker is not None:
                stop_qthread_safely(worker, timeout_ms=2000, label=label)

    def on_feeds_page_opened(self) -> None:
        """Вызывается при переключении на вкладку «Периодика»."""
        self._apply_feeds_panel_states()
        self.refresh_feeds_view()

    # ── Управление боковыми панелями, настройками и бейджем ────────────

    def apply_feeds_scheduler_settings(self) -> None:
        """Применяет актуальные настройки автообновления и интервала к FeedSchedulerManager."""
        sched = self._feed_scheduler
        if sched is None:
            return
        raw_interval = self.app_settings.get("feeds_refresh_interval_min", 60)
        try:
            interval_min = max(5, int(raw_interval))
        except (TypeError, ValueError):
            interval_min = 60
        auto_enabled = str(self.app_settings.get("feeds_auto_refresh_enabled", "true")).strip().lower() == "true"
        sched.reconfigure(
            poll_interval_ms=interval_min * 60 * 1000,
            auto_refresh_feeds=auto_enabled,
            auto_build_due_recipes=auto_enabled,
        )
        if auto_enabled:
            sched.start()
        else:
            sched.stop(timeout_ms=1000)

    def on_feeds_setting_changed(self, key: str, value: Any) -> None:
        """Обработчик изменений настроек Периодики на странице «Настройки»."""
        self.app_settings[key] = str(value)
        if hasattr(self, "save_app_settings"):
            self.save_app_settings()
        if key == "feeds_stream_visible":
            self._apply_feeds_panel_states()
        else:
            self.apply_feeds_scheduler_settings()
        if hasattr(self, "apply_settings_filter_and_visibility"):
            self.apply_settings_filter_and_visibility()

    def _sync_feeds_left_toggle_button(self) -> None:
        fv = self._feeds_view()
        if fv is None:
            return
        left_collapsed = str(self.app_settings.get("feeds_left_panel_collapsed", "false")).strip().lower() == "true"
        fv.btn_feeds_toggle_left.set_icon_name("sidebar_expand" if left_collapsed else "sidebar_collapse")
        fv.btn_feeds_toggle_left.setToolTip(
            tr("feeds.tip_expand_sources") if left_collapsed else tr("feeds.tip_collapse_sources")
        )

    def update_feeds_nav_badge(self) -> None:
        """Обновляет счётчик непрочитанных/активных статей на кнопке «Периодика» в боковой панели."""
        nav_btns = getattr(self, "nav_buttons", None)
        if not isinstance(nav_btns, dict):
            return
        btn = nav_btns.get(PAGE_FEEDS_INDEX)
        if btn is None or not hasattr(btn, "set_badge_count"):
            return
        store = self._get_store()
        if store is None:
            btn.set_badge_count(0)
            return
        try:
            counts = store.count_web_feed_items_by_state()
            active_count = int(counts.get("inbox", 0)) + int(counts.get("digest_queue", 0))
        except Exception:
            active_count = 0
        btn.set_badge_count(active_count)

    def feeds_toggle_stream_visible(self) -> None:
        """Переключает видимость центральной колонки «Поток чтения» и сохраняет выбор."""
        cur = str(self.app_settings.get("feeds_stream_visible", "true")).strip().lower() != "false"
        self.app_settings["feeds_stream_visible"] = "false" if cur else "true"
        if hasattr(self, "save_app_settings"):
            self.save_app_settings()
        self._apply_feeds_panel_states()

    def _apply_feeds_panel_states(self) -> None:
        fv = self._feeds_view()
        if fv is None:
            return
        left_collapsed = str(self.app_settings.get("feeds_left_panel_collapsed", "false")).strip().lower() == "true"
        right_collapsed = str(self.app_settings.get("feeds_right_panel_collapsed", "false")).strip().lower() == "true"
        stream_visible = str(self.app_settings.get("feeds_stream_visible", "true")).strip().lower() != "false"
        if not stream_visible and left_collapsed and right_collapsed:
            left_collapsed = False
            self.app_settings["feeds_left_panel_collapsed"] = "false"
        fv.feeds_left_panel.setVisible(not left_collapsed)
        fv.feeds_stream_panel.setVisible(stream_visible)
        fv.feeds_right_panel.setVisible(not right_collapsed)
        fv.btn_feeds_toggle_stream.setText(
            tr("feeds.btn_hide_stream") if stream_visible else tr("feeds.btn_show_stream")
        )
        fv.btn_feeds_toggle_stream.setToolTip(
            tr("feeds.tip_hide_stream") if stream_visible else tr("feeds.tip_show_stream")
        )
        sv = self.views.settings
        if sv is not None and getattr(sv, "feeds_stream_visible_selector", None) is not None:
            sv.feeds_stream_visible_selector.set("true" if stream_visible else "false")
        self._sync_feeds_left_toggle_button()

    # ── Отрисовка и обновление UI ───────────────────────────────────────

    def refresh_feeds_view(self) -> None:
        """Полностью обновляет все 3 колонки вкладки «Периодика» из UserStateStore."""
        fv = self._feeds_view()
        if fv is None:
            return
        self._refresh_buckets_counts()
        self._refresh_subscriptions_list()
        self.refresh_feeds_stream()
        self._refresh_digest_queue()
        self._refresh_recipes_list()
        self._refresh_runs_list()
        self.update_feeds_nav_badge()

    def _refresh_buckets_counts(self) -> None:
        fv = self._feeds_view()
        store = self._get_store()
        if fv is None or store is None:
            return
        counts = store.count_web_feed_items_by_state()
        clipper_items = store.list_web_feed_items(source_kinds=("clipper",), limit=1000)
        all_count = sum(v for k, v in counts.items() if k != "archived")
        labels = {
            "all": f"{tr('feeds.bucket_all')} ({all_count})",
            "clipper": f"{tr('feeds.bucket_clipper')} ({len(clipper_items)})",
            "digest_queue": f"{tr('feeds.bucket_queued')} ({counts.get('digest_queue', 0)})",
            "delivered": f"{tr('feeds.filter_read')} ({counts.get('delivered', 0)})",
            "archive": f"{tr('feeds.bucket_archive')} ({counts.get('archived', 0)})",
        }
        for row in range(fv.feeds_buckets_list.count()):
            it = fv.feeds_buckets_list.item(row)
            if it is None:
                continue
            bid = str(it.data(Qt.ItemDataRole.UserRole) or "")
            if bid in labels:
                it.setText(labels[bid])

    def _refresh_subscriptions_list(self) -> None:
        fv = self._feeds_view()
        store = self._get_store()
        if fv is None or store is None:
            return
        selected_id = self._feeds_active_feed_id
        fv.feeds_subscriptions_list.blockSignals(True)
        try:
            fv.feeds_subscriptions_list.clear()
            for feed in store.list_web_feeds():
                badge = " ⚠" if feed.last_error else ""
                item = QListWidgetItem(f"{feed.title}{badge}")
                item.setData(Qt.ItemDataRole.UserRole, feed.id)
                item.setToolTip(feed.url)
                fv.feeds_subscriptions_list.addItem(item)
                if selected_id is not None and feed.id == selected_id:
                    fv.feeds_subscriptions_list.setCurrentItem(item)
        finally:
            fv.feeds_subscriptions_list.blockSignals(False)

    def feeds_on_bucket_selected(self) -> None:
        fv = self._feeds_view()
        if fv is None:
            return
        cur = fv.feeds_buckets_list.currentItem()
        if cur is None:
            return
        self._feeds_active_bucket = str(cur.data(Qt.ItemDataRole.UserRole) or "all")
        self._feeds_active_feed_id = None
        fv.feeds_subscriptions_list.blockSignals(True)
        try:
            fv.feeds_subscriptions_list.clearSelection()
            fv.feeds_subscriptions_list.setCurrentRow(-1)
        finally:
            fv.feeds_subscriptions_list.blockSignals(False)
        self.refresh_feeds_stream()

    def feeds_on_subscription_selected(self) -> None:
        fv = self._feeds_view()
        if fv is None:
            return
        cur = fv.feeds_subscriptions_list.currentItem()
        if cur is None:
            return
        feed_id = cur.data(Qt.ItemDataRole.UserRole)
        if feed_id is None:
            return
        self._feeds_active_feed_id = int(feed_id)
        self._feeds_active_bucket = ""
        fv.feeds_buckets_list.blockSignals(True)
        try:
            fv.feeds_buckets_list.clearSelection()
            fv.feeds_buckets_list.setCurrentRow(-1)
        finally:
            fv.feeds_buckets_list.blockSignals(False)
        self.refresh_feeds_stream()

    def refresh_feeds_stream(self) -> None:
        fv = self._feeds_view()
        store = self._get_store()
        if fv is None or store is None:
            return

        state_pill = str(fv.feeds_state_filter.get() or "all")
        search = fv.feeds_search_edit.text().strip()

        kwargs: dict[str, Any] = {"search": search, "limit": 300}
        if self._feeds_active_feed_id is not None:
            kwargs["feed_id"] = self._feeds_active_feed_id
        elif self._feeds_active_bucket == "clipper":
            kwargs["source_kinds"] = ("clipper",)
        elif self._feeds_active_bucket == "digest_queue":
            kwargs["states"] = ("digest_queue",)
        elif self._feeds_active_bucket == "delivered":
            kwargs["states"] = ("delivered",)
        elif self._feeds_active_bucket == "archive":
            kwargs["states"] = ("archived",)

        if "states" not in kwargs and state_pill != "all":
            kwargs["states"] = (state_pill,)

        items = store.list_web_feed_items(**kwargs)
        if self._feeds_active_bucket == "all" and state_pill == "all":
            items = [it for it in items if it.state != "archived"]

        self._feeds_stream_items_by_id = {it.id: it for it in items}

        fv.feeds_items_list.blockSignals(True)
        try:
            fv.feeds_items_list.clear()
            for it in items:
                prefix = "☑ " if it.state == "digest_queue" else ("✓ " if it.state == "delivered" else "")
                src = tr("feeds.clipper_badge") if it.source_kind == "clipper" else (it.domain or "RSS")
                mins = tr("feeds.min_read_short", minutes=max(1, it.reading_minutes)) if it.reading_minutes else ""
                meta = "  •  ".join(p for p in (src, it.author, mins) if p)
                row_text = f"{prefix}{it.title}\n{meta}" if meta else f"{prefix}{it.title}"
                lw_item = QListWidgetItem(row_text)
                lw_item.setData(Qt.ItemDataRole.UserRole, it.id)
                lw_item.setToolTip(it.url or it.local_fb2_path)
                fv.feeds_items_list.addItem(lw_item)
        finally:
            fv.feeds_items_list.blockSignals(False)

        fv.feeds_stream_count_badge.set_count(len(items))
        if not items:
            fv.lbl_feeds_stream_status.setText(tr("feeds.stream_empty"))
            fv.lbl_feeds_stream_status.setVisible(True)
        else:
            fv.lbl_feeds_stream_status.setText("")
            fv.lbl_feeds_stream_status.setVisible(False)
        self.feeds_update_item_actions()
        self.update_feeds_nav_badge()

    def _current_stream_item(self) -> WebFeedItem | None:
        selected = self._selected_stream_items()
        if len(selected) == 1:
            return selected[0]
        return None

    def _selected_stream_items(self) -> list[WebFeedItem]:
        fv = self._feeds_view()
        store = self._get_store()
        if fv is None or store is None:
            return []
        result: list[WebFeedItem] = []
        seen: set[int] = set()
        for lw_item in fv.feeds_items_list.selectedItems():
            raw_id = lw_item.data(Qt.ItemDataRole.UserRole)
            if raw_id is None:
                continue
            item_id = int(raw_id)
            if item_id in seen:
                continue
            seen.add(item_id)
            cached = self._feeds_stream_items_by_id.get(item_id)
            if cached is None:
                cached = store.get_web_feed_item(item_id)
            if cached is not None:
                result.append(cached)
        return result

    def _update_stream_preview(self, selected: list[WebFeedItem]) -> None:
        fv = self._feeds_view()
        if fv is None:
            return
        count = len(selected)
        if count == 0:
            fv.lbl_feeds_preview_title.setText(tr("feeds.preview_empty"))
            fv.lbl_feeds_preview_meta.setText("")
            fv.lbl_feeds_preview_meta.setVisible(False)
            fv.feeds_preview_text.setPlainText("")
            return
        if count == 1:
            item = selected[0]
            fv.lbl_feeds_preview_title.setText(item.title or tr("feeds.preview_empty"))
            src = (
                tr("feeds.clipper_badge")
                if item.source_kind == "clipper"
                else (item.domain or item.site_name or "RSS")
            )
            mins = tr("feeds.min_read_short", minutes=max(1, item.reading_minutes)) if item.reading_minutes else ""
            date_part = (item.published_at or item.fetched_at or "")[:10]
            meta = "  •  ".join(p for p in (src, item.author, mins, date_part) if p)
            fv.lbl_feeds_preview_meta.setText(meta)
            fv.lbl_feeds_preview_meta.setVisible(bool(meta))
            preview = _extract_preview_plain_text(item)
            fv.feeds_preview_text.setPlainText(preview or tr("feeds.preview_no_text"))
            return
        fv.lbl_feeds_preview_title.setText(tr("feeds.preview_multi_title", count=count))
        total_mins = sum(max(1, it.reading_minutes or 3) for it in selected)
        fv.lbl_feeds_preview_meta.setText(tr("feeds.preview_multi_meta", minutes=total_mins))
        fv.lbl_feeds_preview_meta.setVisible(True)
        lines = [f"• {it.title}" for it in selected[:_PREVIEW_MULTI_LIST_LIMIT]]
        remaining = count - _PREVIEW_MULTI_LIST_LIMIT
        if remaining > 0:
            lines.append(tr("feeds.preview_more_items", count=remaining))
        fv.feeds_preview_text.setPlainText("\n".join(lines))

    def feeds_update_item_actions(self) -> None:
        fv = self._feeds_view()
        if fv is None:
            return
        selected = self._selected_stream_items()
        count = len(selected)
        has_any = count > 0
        single = selected[0] if count == 1 else None
        fv.btn_feeds_item_queue.setEnabled(has_any)
        fv.btn_feeds_item_read.setEnabled(has_any)
        fv.btn_feeds_item_archive.setEnabled(has_any)
        fv.btn_feeds_item_converter.setEnabled(
            bool(single is not None and single.local_fb2_path and os.path.isfile(single.local_fb2_path))
        )
        fv.btn_feeds_item_open.setEnabled(bool(single is not None and single.url))
        if count == 0:
            fv.btn_feeds_item_queue.setText(tr("feeds.btn_queue_item"))
            fv.btn_feeds_item_read.setText(tr("feeds.btn_mark_read"))
            fv.btn_feeds_item_archive.setText(tr("feeds.btn_archive"))
        elif count == 1 and single is not None:
            fv.btn_feeds_item_queue.setText(
                tr("feeds.btn_unqueue_item") if single.state == "digest_queue" else tr("feeds.btn_queue_item")
            )
            fv.btn_feeds_item_read.setText(tr("feeds.btn_mark_read"))
            fv.btn_feeds_item_archive.setText(tr("feeds.btn_archive"))
        else:
            all_queued = all(it.state == "digest_queue" for it in selected)
            queue_label = tr("feeds.btn_unqueue_item") if all_queued else tr("feeds.btn_queue_item")
            fv.btn_feeds_item_queue.setText(f"{queue_label} ({count})")
            fv.btn_feeds_item_read.setText(f"{tr('feeds.btn_mark_read')} ({count})")
            fv.btn_feeds_item_archive.setText(f"{tr('feeds.btn_archive')} ({count})")
        self._update_stream_preview(selected)

    def _refresh_digest_queue(self) -> None:
        fv = self._feeds_view()
        store = self._get_store()
        if fv is None or store is None:
            return
        queued = store.list_web_feed_items(states=("digest_queue",), limit=200)
        total_mins = sum(max(1, it.reading_minutes or 3) for it in queued)
        fv.lbl_feeds_queue_summary.setText(tr("feeds.queue_summary", count=len(queued), minutes=total_mins))
        fv.feeds_queue_list.clear()
        for it in queued:
            lw = QListWidgetItem(it.title)
            lw.setData(Qt.ItemDataRole.UserRole, it.id)
            fv.feeds_queue_list.addItem(lw)
        queued_cnt = len(queued)
        has_queued = bool(queued)
        fv.btn_feeds_build_digest.set_badge_count(queued_cnt)
        fv.btn_feeds_build_send.set_badge_count(queued_cnt)
        fv.btn_feeds_clear_queue.set_badge_count(queued_cnt)
        fv.btn_feeds_build_digest.setEnabled(has_queued)
        fv.btn_feeds_build_send.setEnabled(has_queued)
        fv.btn_feeds_clear_queue.setEnabled(has_queued)

    def _refresh_recipes_list(self) -> None:
        fv = self._feeds_view()
        store = self._get_store()
        if fv is None or store is None:
            return
        fv.feeds_recipes_list.clear()
        recipes = store.list_digest_recipes()
        for rec in recipes:
            lw = QListWidgetItem(f"{rec.name} ({rec.schedule_kind})")
            lw.setData(Qt.ItemDataRole.UserRole, rec.id)
            fv.feeds_recipes_list.addItem(lw)
        has_recipes = bool(recipes)
        fv.btn_feeds_run_recipe.setEnabled(has_recipes)
        fv.btn_feeds_edit_recipe.setEnabled(has_recipes)
        fv.btn_feeds_delete_recipe.setEnabled(has_recipes)

    def _refresh_runs_list(self) -> None:
        fv = self._feeds_view()
        store = self._get_store()
        if fv is None or store is None:
            return
        fv.feeds_runs_list.clear()
        status_map = {
            "pending_usb": tr("feeds.run_status_pending_usb"),
            "sent": tr("feeds.run_status_delivered"),
            "created": tr("feeds.run_status_built"),
            "failed": tr("feeds.run_status_failed"),
        }
        for run in store.list_digest_runs(limit=30):
            st_lbl = status_map.get(run.delivery_status, run.delivery_status)
            out_path = run.converted_path or run.fb2_path
            lw = QListWidgetItem(f"{run.title}  •  {run.articles_count} ст.  •  {st_lbl}")
            lw.setData(Qt.ItemDataRole.UserRole, out_path)
            lw.setToolTip(out_path or run.error_text)
            fv.feeds_runs_list.addItem(lw)

    # ── Подписки и OPML ─────────────────────────────────────────────────

    def _collect_existing_feed_folders(self) -> list[str]:
        store = self._get_store()
        if store is None:
            return []
        return sorted({f.folder.strip() for f in store.list_web_feeds() if f.folder and f.folder.strip()})

    def feeds_add_subscription(self) -> None:
        store = self._get_store()
        if store is None:
            return
        dlg = AddFeedDialog(
            self._qt_parent(),
            existing_folders=self._collect_existing_feed_folders(),
        )
        try:
            if dlg.exec() != AddFeedDialog.DialogCode.Accepted:
                return
            data = dlg.result_data()
        finally:
            dlg.deleteLater()
        created = store.create_web_feed(
            data["url"],
            title=data["title"],
            site_url=data.get("site_url", ""),
            folder=data.get("folder", ""),
            feed_kind=data.get("feed_kind", "rss"),
        )
        self._show_toast(tr("feeds.toast_feed_added", title=created.title), kind="success")
        self.refresh_feeds_view()
        self.feeds_refresh_all(feed_id=created.id)

    def feeds_delete_selected_subscription(self) -> None:
        fv = self._feeds_view()
        store = self._get_store()
        if fv is None or store is None:
            return
        cur = fv.feeds_subscriptions_list.currentItem()
        if cur is None:
            return
        feed_id = cur.data(Qt.ItemDataRole.UserRole)
        if feed_id is None:
            return
        feed = store.get_web_feed(int(feed_id))
        if feed is None:
            return
        store.delete_web_feed(feed.id)
        if self._feeds_active_feed_id == feed.id:
            self._feeds_active_feed_id = None
            self._feeds_active_bucket = "all"
        self._show_toast(tr("feeds.toast_feed_deleted", title=feed.title), kind="info")
        self.refresh_feeds_view()

    def feeds_refresh_all(self, *, feed_id: int | None = None) -> None:
        store = self._get_store()
        if store is None:
            return
        if self._feed_refresh_worker is not None and self._feed_refresh_worker.isRunning():
            return
        fv = self._feeds_view()
        if fv is not None:
            fv.lbl_feeds_stream_status.setVisible(True)
            fv.lbl_feeds_stream_status.setText(tr("feeds.status_refreshing"))
        worker = FeedRefreshWorker(store, feed_id=feed_id, parent=self._qt_parent())
        self._feed_refresh_worker = worker
        worker.finished_refresh.connect(self._on_feeds_refreshed)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _on_feeds_refreshed(self, results: list, err: str) -> None:
        self._feed_refresh_worker = None
        if err:
            self._notify_message(tr("common.error"), tr("feeds.err_feed_refresh", e=err), "error")
        else:
            added = sum(int(getattr(r, "new_items", 0) or 0) for r in results)
            self._show_toast(tr("feeds.toast_refresh_done", feeds=len(results), added=added), kind="success")
        self.refresh_feeds_view()

    def _on_scheduler_feeds_refreshed(self, results: list) -> None:
        added = sum(int(getattr(r, "new_items", 0) or 0) for r in results)
        if added > 0:
            self.refresh_feeds_view()

    def _on_scheduler_digest_built(self, run: Any) -> None:
        if run is not None:
            self.refresh_feeds_view()

    def feeds_open_opml_menu(self) -> None:
        fv = self._feeds_view()
        if fv is None:
            return
        menu = QMenu(fv.btn_feeds_opml)
        act_import = menu.addAction(tr("feeds.dlg_opml_import"))
        act_export = menu.addAction(tr("feeds.dlg_opml_export"))
        chosen = menu.exec(fv.btn_feeds_opml.mapToGlobal(fv.btn_feeds_opml.rect().bottomLeft()))
        if chosen == act_import:
            path, _ = QFileDialog.getOpenFileName(
                self._qt_parent(),
                tr("feeds.dlg_opml_import"),
                "",
                tr("feeds.filter_opml"),
            )
            if path:
                self.feeds_import_opml_file(path)
        elif chosen == act_export:
            path, _ = QFileDialog.getSaveFileName(
                self._qt_parent(),
                tr("feeds.dlg_opml_export"),
                "versto_feeds.opml",
                tr("feeds.filter_opml"),
            )
            if path:
                self.feeds_export_opml_file(path)

    def feeds_import_opml_file(self, path: str) -> tuple[int, int]:
        store = self._get_store()
        if store is None:
            return (0, 0)
        try:
            with open(path, "rb") as fh:
                entries = parse_opml_bytes(fh.read())
            added = 0
            skipped = 0
            for entry in entries:
                if store.get_web_feed_by_url(entry.url) is not None:
                    skipped += 1
                    continue
                store.create_web_feed(
                    entry.url,
                    title=entry.title,
                    site_url=entry.site_url,
                    folder=entry.folder,
                    feed_kind=entry.feed_kind,
                )
                added += 1
            self._show_toast(tr("feeds.toast_opml_imported", added=added, skipped=skipped), kind="success")
            self.refresh_feeds_view()
            return (added, skipped)
        except Exception as exc:
            self._notify_message(tr("common.error"), tr("feeds.err_opml", e=exc), "error")
            return (0, 0)

    def feeds_export_opml_file(self, path: str) -> int:
        store = self._get_store()
        if store is None:
            return 0
        try:
            feeds = store.list_web_feeds()
            opml_entries = [
                OpmlFeedEntry(
                    url=f.url,
                    title=f.title,
                    site_url=f.site_url,
                    folder=f.folder,
                    feed_kind=f.feed_kind,
                )
                for f in feeds
            ]
            xml_bytes = export_opml_bytes(opml_entries)
            with open(path, "wb") as fh:
                fh.write(xml_bytes)
            self._show_toast(tr("feeds.toast_opml_exported", count=len(feeds)), kind="success")
            return len(feeds)
        except Exception as exc:
            self._notify_message(tr("common.error"), tr("feeds.err_opml", e=exc), "error")
            return 0

    # ── Действия над статьями ───────────────────────────────────────────

    def feeds_toggle_selected_item_queued(self) -> None:
        store = self._get_store()
        selected = self._selected_stream_items()
        if store is None or not selected:
            return
        new_state = "inbox" if all(it.state == "digest_queue" for it in selected) else "digest_queue"
        store.set_web_feed_items_state([it.id for it in selected], new_state)
        self.refresh_feeds_view()

    def feeds_mark_selected_item_read(self) -> None:
        store = self._get_store()
        selected = self._selected_stream_items()
        if store is None or not selected:
            return
        store.set_web_feed_items_state([it.id for it in selected], "delivered")
        self.refresh_feeds_view()

    def feeds_archive_selected_item(self) -> None:
        store = self._get_store()
        selected = self._selected_stream_items()
        if store is None or not selected:
            return
        store.set_web_feed_items_state([it.id for it in selected], "archived")
        self.refresh_feeds_view()

    def feeds_send_selected_item_to_converter(self) -> None:
        item = self._current_stream_item()
        if item is None or not item.local_fb2_path or not os.path.isfile(item.local_fb2_path):
            return
        if hasattr(self, "enqueue_import_paths"):
            self.enqueue_import_paths([item.local_fb2_path])

    def feeds_open_selected_item_in_browser(self) -> None:
        item = self._current_stream_item()
        if item is None or not item.url:
            return
        webbrowser.open(item.url)

    def feeds_clear_digest_queue(self) -> None:
        store = self._get_store()
        if store is None:
            return
        queued = store.list_web_feed_items(states=("digest_queue",), limit=500)
        if not queued:
            return
        store.set_web_feed_items_state([it.id for it in queued], "inbox")
        self.refresh_feeds_view()

    # ── Сборка дайджестов и рецепты ─────────────────────────────────────

    def _build_digest_delivery_snapshot(self) -> dict[str, Any]:
        ctx = self.__dict__.get("_ctx")
        runtime = ctx.runtime if ctx is not None else None

        def _path(attr: str) -> str:
            val = getattr(self, attr, "")
            if not val and runtime is not None:
                val = getattr(runtime, attr, "")
            return str(val or "")

        return {
            "fbc_cmd": _path("fbc_cmd"),
            "base_config_path": _path("fbc_config_path"),
            "base_css_path": _path("css_path"),
            "fonts_dir": _path("fonts_dir"),
            "presets_dir": _path("presets_dir"),
            "base_dir": _path("base_dir") or ".",
            "app_settings": copy.deepcopy(getattr(self, "app_settings", None) or {}),
            "app_name": str(getattr(self, "app_name", "") or "Versto"),
            "app_version": str(getattr(self, "app_version", "") or ""),
        }

    def _deliver_digest_path(
        self,
        fb2_path: str,
        _recipe: Any = None,
        _build_res: Any = None,
        *,
        cancel_event: Any = None,
    ) -> str | None:
        """Изолированно конвертирует дайджест в формат рецепта и доставляет по его каналу."""
        snap = self._build_digest_delivery_snapshot()
        return deliver_digest_file(
            fb2_path,
            _recipe,
            fbc_cmd=snap["fbc_cmd"],
            base_config_path=snap["base_config_path"],
            base_css_path=snap["base_css_path"],
            fonts_dir=snap["fonts_dir"],
            presets_dir=snap["presets_dir"],
            base_dir=snap["base_dir"],
            app_settings=snap["app_settings"],
            app_name=snap["app_name"],
            app_version=snap["app_version"],
            cancel_event=cancel_event,
        )

    def _deliver_pending_usb_run(self, _run: Any, filepath: str) -> str | None:
        if hasattr(self, "enqueue_import_paths"):
            self.enqueue_import_paths([filepath])
        if hasattr(self, "sync_to_device"):
            self.sync_to_device()
        return filepath

    def feeds_build_manual_digest(self, *, send_to_reader: bool = False) -> None:
        store = self._get_store()
        if store is None:
            return
        if self._feed_digest_worker is not None and self._feed_digest_worker.isRunning():
            return
        queued = store.list_web_feed_items(states=("digest_queue",), limit=200)
        if not queued:
            return
        date_str = datetime.now().strftime("%Y-%m-%d")
        title = tr("feeds.default_digest_title", date=date_str)
        recipe = DigestRecipe(
            id=0,
            name=title,
            enabled=True,
            schedule_kind="manual",
            delivery_channel="usb_pending" if send_to_reader else "none",
            mark_delivered_state="delivered",
        )
        fv = self._feeds_view()
        if fv is not None:
            fv.lbl_feeds_stream_status.setVisible(True)
            fv.lbl_feeds_stream_status.setText(tr("feeds.status_building"))
        worker = DigestBuildWorker(
            store,
            recipe,
            output_dir=self._get_digests_output_dir(),
            items=queued,
            title=title,
            deliver_cb=self._deliver_digest_path if send_to_reader else None,
            parent=self._qt_parent(),
        )
        self._feed_digest_worker = worker
        worker.finished_digest.connect(self._on_digest_built)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _on_digest_built(self, run: Any, err: str) -> None:
        self._feed_digest_worker = None
        if err or run is None:
            self._notify_message(tr("common.error"), tr("feeds.err_digest_build", e=err or "empty"), "error")
            self.refresh_feeds_view()
            return
        if run.delivery_status == "failed":
            self._notify_message(
                tr("common.error"),
                tr("feeds.err_digest_build", e=run.error_text or "delivery failed"),
                "error",
            )
        elif run.delivery_status == "pending_usb":
            self._show_toast(tr("feeds.toast_digest_pending_usb", title=run.title), kind="info")
        else:
            self._show_toast(tr("feeds.toast_digest_built", title=run.title, count=run.articles_count), kind="success")
        self.refresh_feeds_view()

    def feeds_add_recipe(self) -> None:
        store = self._get_store()
        if store is None:
            return
        dlg = DigestRecipeDialog(
            self._qt_parent(),
            feeds=store.list_web_feeds(),
            existing_folders=self._collect_existing_feed_folders(),
        )
        try:
            if dlg.exec() != DigestRecipeDialog.DialogCode.Accepted:
                return
            payload = dlg.result_payload()
        finally:
            dlg.deleteLater()
        rec = store.create_digest_recipe(**payload)
        self._show_toast(tr("feeds.toast_recipe_added", name=rec.name), kind="success")
        self.refresh_feeds_view()

    def feeds_edit_selected_recipe(self) -> None:
        fv = self._feeds_view()
        store = self._get_store()
        if fv is None or store is None:
            return
        cur = fv.feeds_recipes_list.currentItem()
        if cur is None:
            return
        rec_id = cur.data(Qt.ItemDataRole.UserRole)
        if rec_id is None:
            return
        rec = store.get_digest_recipe(int(rec_id))
        if rec is None:
            return
        dlg = DigestRecipeDialog(
            self._qt_parent(),
            recipe=rec,
            feeds=store.list_web_feeds(),
            existing_folders=self._collect_existing_feed_folders(),
        )
        try:
            if dlg.exec() != DigestRecipeDialog.DialogCode.Accepted:
                return
            payload = dlg.result_payload()
        finally:
            dlg.deleteLater()
        updated = store.update_digest_recipe(rec.id, **payload)
        if updated is not None:
            self._show_toast(tr("feeds.toast_recipe_updated", name=updated.name), kind="success")
        self.refresh_feeds_view()

    def feeds_run_selected_recipe(self) -> None:
        fv = self._feeds_view()
        store = self._get_store()
        if fv is None or store is None:
            return
        if self._feed_digest_worker is not None and self._feed_digest_worker.isRunning():
            return
        cur = fv.feeds_recipes_list.currentItem()
        if cur is None:
            return
        rec_id = cur.data(Qt.ItemDataRole.UserRole)
        if rec_id is None:
            return
        rec = store.get_digest_recipe(int(rec_id))
        if rec is None:
            return
        worker = DigestBuildWorker(
            store,
            rec,
            output_dir=self._get_digests_output_dir(),
            deliver_cb=self._deliver_digest_path,
            parent=self._qt_parent(),
        )
        self._feed_digest_worker = worker
        worker.finished_digest.connect(self._on_digest_built)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def feeds_delete_selected_recipe(self) -> None:
        fv = self._feeds_view()
        store = self._get_store()
        if fv is None or store is None:
            return
        cur = fv.feeds_recipes_list.currentItem()
        if cur is None:
            return
        rec_id = cur.data(Qt.ItemDataRole.UserRole)
        if rec_id is None:
            return
        store.delete_digest_recipe(int(rec_id))
        self.refresh_feeds_view()

    def feeds_open_selected_run_in_converter(self) -> None:
        fv = self._feeds_view()
        if fv is None:
            return
        cur = fv.feeds_runs_list.currentItem()
        if cur is None:
            return
        out_path = str(cur.data(Qt.ItemDataRole.UserRole) or "")
        if out_path and os.path.isfile(out_path) and hasattr(self, "enqueue_import_paths"):
            self.enqueue_import_paths([out_path])

    def feeds_open_digests_folder(self) -> None:
        out_dir = self._get_digests_output_dir()
        QDesktopServices.openUrl(QUrl.fromLocalFile(out_dir))

    # ── Отложенная доставка pending_usb при подключении ридера ──────────

    def on_reader_connected_for_feeds(self, *_args) -> None:
        """Отправляет накопленные дайджесты со статусом pending_usb при подключении ридера."""
        store = self._get_store()
        if store is None:
            return
        res = flush_pending_usb_runs(store, self._deliver_pending_usb_run)
        sent = int(res.get("sent", 0) or 0)
        if sent > 0:
            self._show_toast(tr("feeds.toast_pending_usb_flushed", count=sent), kind="success")
            self.refresh_feeds_view()
