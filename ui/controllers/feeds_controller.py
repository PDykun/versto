"""Контроллер вкладки «Периодика» (RSS / Substack / Веб-клиппер / Ридер статей / Дайджесты)."""

from __future__ import annotations

import copy
import os
import shutil
import threading
import webbrowser
from collections.abc import Callable
from datetime import datetime
from typing import Any

from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import QFileDialog, QListWidgetItem, QMenu

from core.config import DEFAULT_OUTPUT_FORMAT
from core.email_sender import is_email_auto_send_ready
from core.feeds.delivery import convert_digest_fb2, deliver_digest_file, resolve_digest_output_format
from core.feeds.migration import migrate_web_articles_index_to_feed_items
from core.feeds.models import OpmlFeedEntry
from core.feeds.opml import export_opml_bytes, parse_opml_bytes
from core.feeds.reader_html import (
    READER_FONT_SCALE_DEFAULT,
    READER_FONT_SCALE_MAX,
    READER_FONT_SCALE_MIN,
    article_to_reader_html,
    build_empty_reader_html,
    build_multi_selection_html,
    build_reader_document_html,
    clamp_reader_font_scale,
    is_excerpt_only_item,
)
from core.feeds.usb_queue import prepare_pending_usb_runs
from core.i18n import tr
from core.logger import get_logger
from core.updater_assets import is_safe_http_url
from core.user_state_feeds import DigestRecipe, DigestRun, WebFeedItem
from core.web_articles.library_store import get_web_articles_dir
from core.workers import BackgroundTaskWorker, stop_qthread_safely
from core.workers.feed_workers import (
    DigestBuildWorker,
    FeedArticleFetchWorker,
    FeedDiscoverWorker,
    FeedRefreshWorker,
    FeedSchedulerManager,
)
from ui.app_runtime import AppContext, ContextAwareController
from ui.dialogs import AddFeedDialog, DigestManagerDialog, DigestRecipeDialog, show_themed_message
from ui.pages import PAGE_FEEDS_INDEX
from ui.pages.refs import FeedsPageRefs

logger = get_logger("app.feeds")

_FOCUS_READER_MAX_WIDTH = 760
_QT_WIDGETSIZE_MAX = 16777215


class FeedsController(ContextAwareController):
    """Управляет подписками RSS/Substack, потоком чтения, встроенным ридером и дайджестами."""

    _HOST_SYNC_ATTRS = frozenset(
        {
            "_feed_scheduler",
            "_feed_discover_worker",
            "_feed_refresh_worker",
            "_feed_digest_worker",
            "_feed_article_fetch_worker",
            "_feed_usb_flush_worker",
            "_feeds_fetch_req_id",
            "_feeds_fetching_item_id",
            "_feeds_fetched_item_ids",
            "_feeds_active_bucket",
            "_feeds_active_feed_id",
            "_feeds_migrated",
            "_feeds_stream_items_by_id",
            "_feeds_last_rendered_item_id",
            "_feeds_focus_mode",
            "_feeds_pre_focus_panels",
            "_feeds_digest_dialog",
        }
    )

    def __init__(self, ctx: AppContext | None = None, *args, **kwargs):
        super().__init__(ctx, *args, **kwargs)
        self._feed_scheduler: FeedSchedulerManager | None = None
        self._feed_discover_worker: FeedDiscoverWorker | None = None
        self._feed_refresh_worker: FeedRefreshWorker | None = None
        self._feed_digest_worker: DigestBuildWorker | None = None
        self._feed_article_fetch_worker: FeedArticleFetchWorker | None = None
        self._feed_usb_flush_worker: BackgroundTaskWorker | None = None
        self._feeds_fetch_req_id: int = 0
        self._feeds_fetching_item_id: int | None = None
        self._feeds_fetched_item_ids: set[int] = set()
        self._feeds_active_bucket: str = "all"
        self._feeds_active_feed_id: int | None = None
        self._feeds_migrated: bool = False
        self._feeds_stream_items_by_id: dict[int, WebFeedItem] = {}
        self._feeds_last_rendered_item_id: int | None = None
        self._feeds_focus_mode: bool = False
        self._feeds_pre_focus_panels: tuple[bool, bool, bool] | None = None
        self._feeds_digest_dialog: DigestManagerDialog | None = None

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
        self._sync_reader_font_controls(self._get_reader_font_scale())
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
                deliver_cb_factory=self._make_digest_deliver_cb,
                parent=self._qt_parent(),
            )
            sched.feeds_refreshed.connect(self._on_scheduler_feeds_refreshed)
            sched.digest_built.connect(self._on_scheduler_digest_built)
            sched.error_occurred.connect(lambda err: logger.warning("Ошибка планировщика Периодики: %s", err))
            self._feed_scheduler = sched
            if auto_enabled:
                sched.start()

    def stop_feeds_subsystem(self) -> None:
        """Корректно останавливает планировщик, окно дайджестов и все фоновые воркеры Периодики."""
        dlg = self._feeds_digest_dialog
        self._feeds_digest_dialog = None
        if dlg is not None:
            try:
                dlg.close()
            except RuntimeError:
                pass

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
            ("_feed_article_fetch_worker", "FeedArticleFetchWorker"),
            ("_feed_usb_flush_worker", "PendingUsbFlushWorker"),
        ):
            worker = getattr(self, attr, None)
            setattr(self, attr, None)
            if worker is not None:
                if hasattr(worker, "cancel"):
                    try:
                        worker.cancel()
                    except RuntimeError:
                        pass
                stop_qthread_safely(worker, timeout_ms=2000, label=label)

    def on_feeds_page_opened(self) -> None:
        """Вызывается при переключении на вкладку «Периодика»."""
        self._apply_feeds_panel_states()
        self._sync_reader_font_controls(self._get_reader_font_scale())
        self.refresh_feeds_view()

    # ── Управление панелями, Фокус чтения, масштаб шрифта, настройки ───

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
        if key == "feeds_reader_font_scale":
            self._apply_reader_font_scale(clamp_reader_font_scale(value), save=True)
            return
        self.app_settings[key] = str(value)
        if hasattr(self, "save_app_settings"):
            self.save_app_settings()
        self.apply_feeds_scheduler_settings()
        if hasattr(self, "refresh_settings_visibility"):
            self.refresh_settings_visibility()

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

    def _apply_feeds_panel_states(self) -> None:
        fv = self._feeds_view()
        if fv is None:
            return
        if self._feeds_focus_mode:
            fv.feeds_left_panel.setVisible(False)
            fv.feeds_stream_panel.setVisible(False)
            fv.feeds_right_panel.setVisible(True)
            return
        left_collapsed = str(self.app_settings.get("feeds_left_panel_collapsed", "false")).strip().lower() == "true"
        right_collapsed = str(self.app_settings.get("feeds_right_panel_collapsed", "false")).strip().lower() == "true"
        fv.feeds_left_panel.setVisible(not left_collapsed)
        fv.feeds_stream_panel.setVisible(True)
        fv.feeds_right_panel.setVisible(not right_collapsed)
        self._sync_feeds_left_toggle_button()

    # ── Фокус чтения ────────────────────────────────────────────────────

    def _update_focus_nav_buttons(self) -> None:
        fv = self._feeds_view()
        if fv is None:
            return
        total = fv.feeds_items_list.count()
        row = fv.feeds_items_list.currentRow()
        fv.btn_feeds_prev_item.setEnabled(total > 0 and row > 0)
        fv.btn_feeds_next_item.setEnabled(total > 0 and 0 <= row < total - 1)

    def feeds_toggle_focus_mode(self) -> None:
        """Включает или выключает режим «Фокус чтения» (сворачивает левую и центральную панели)."""
        if self._feeds_focus_mode:
            self.feeds_exit_focus_mode()
            return
        fv = self._feeds_view()
        if fv is None:
            return
        self._feeds_pre_focus_panels = (
            not fv.feeds_left_panel.isHidden(),
            not fv.feeds_stream_panel.isHidden(),
            not fv.feeds_right_panel.isHidden(),
        )
        self._feeds_focus_mode = True
        fv.feeds_left_panel.setVisible(False)
        fv.feeds_stream_panel.setVisible(False)
        fv.feeds_right_panel.setVisible(True)

        fv.btn_feeds_focus.blockSignals(True)
        fv.btn_feeds_focus.setChecked(True)
        fv.btn_feeds_focus.blockSignals(False)
        fv.btn_feeds_focus.setText(tr("feeds.btn_focus_exit"))

        fv.btn_feeds_prev_item.setVisible(True)
        fv.btn_feeds_next_item.setVisible(True)
        self._update_focus_nav_buttons()

        fv.feeds_reader_browser.setMaximumWidth(_FOCUS_READER_MAX_WIDTH)
        host_lay = fv.feeds_reader_host.layout()
        if host_lay is not None:
            host_lay.setAlignment(Qt.AlignmentFlag.AlignHCenter)

        if hasattr(self, "_sync_titlebar_panel_toggles"):
            self._sync_titlebar_panel_toggles()

    def feeds_exit_focus_mode(self) -> None:
        """Выходит из режима «Фокус чтения» и восстанавливает прежнее состояние панелей."""
        if not self._feeds_focus_mode:
            return
        self._feeds_focus_mode = False
        fv = self._feeds_view()
        if fv is None:
            return

        fv.btn_feeds_focus.blockSignals(True)
        fv.btn_feeds_focus.setChecked(False)
        fv.btn_feeds_focus.blockSignals(False)
        fv.btn_feeds_focus.setText(tr("feeds.btn_focus_enter"))

        fv.btn_feeds_prev_item.setVisible(False)
        fv.btn_feeds_next_item.setVisible(False)

        fv.feeds_reader_browser.setMaximumWidth(_QT_WIDGETSIZE_MAX)
        host_lay = fv.feeds_reader_host.layout()
        if host_lay is not None:
            host_lay.setAlignment(Qt.AlignmentFlag(0))

        prev = self._feeds_pre_focus_panels
        self._feeds_pre_focus_panels = None
        if prev is not None:
            left_vis, stream_vis, right_vis = prev
            fv.feeds_left_panel.setVisible(left_vis)
            fv.feeds_stream_panel.setVisible(stream_vis)
            fv.feeds_right_panel.setVisible(right_vis)
            self._sync_feeds_left_toggle_button()
        else:
            self._apply_feeds_panel_states()

        if hasattr(self, "_sync_titlebar_panel_toggles"):
            self._sync_titlebar_panel_toggles()

    def feeds_select_prev_item(self) -> None:
        """Выбирает предыдущую статью в потоке (используется в режиме «Фокус чтения»)."""
        fv = self._feeds_view()
        if fv is None:
            return
        row = fv.feeds_items_list.currentRow()
        if row > 0:
            fv.feeds_items_list.clearSelection()
            fv.feeds_items_list.setCurrentRow(row - 1)
            it = fv.feeds_items_list.item(row - 1)
            if it is not None:
                it.setSelected(True)
            self.feeds_update_item_actions()

    def feeds_select_next_item(self) -> None:
        """Выбирает следующую статью в потоке (используется в режиме «Фокус чтения»)."""
        fv = self._feeds_view()
        if fv is None:
            return
        row = fv.feeds_items_list.currentRow()
        if 0 <= row < fv.feeds_items_list.count() - 1:
            fv.feeds_items_list.clearSelection()
            fv.feeds_items_list.setCurrentRow(row + 1)
            it = fv.feeds_items_list.item(row + 1)
            if it is not None:
                it.setSelected(True)
            self.feeds_update_item_actions()

    # ── Масштаб шрифта ридера ───────────────────────────────────────────

    def _get_reader_font_scale(self) -> int:
        return clamp_reader_font_scale(
            self.app_settings.get("feeds_reader_font_scale", READER_FONT_SCALE_DEFAULT)
        )

    def _sync_reader_font_controls(self, scale: int) -> None:
        fv = self._feeds_view()
        if fv is not None:
            fv.btn_feeds_font_reset.setText(f"{scale}%")
            fv.btn_feeds_font_dec.setEnabled(scale > READER_FONT_SCALE_MIN)
            fv.btn_feeds_font_inc.setEnabled(scale < READER_FONT_SCALE_MAX)
        from ui.pages.refs import get_settings_view_if_built

        sv = get_settings_view_if_built(self)
        combo = getattr(sv, "feeds_reader_font_scale_combo", None) if sv is not None else None
        if combo is not None:
            target = str(scale)
            idx = combo.findData(target)
            if idx >= 0 and combo.currentIndex() != idx:
                combo.blockSignals(True)
                combo.setCurrentIndex(idx)
                combo.blockSignals(False)

    def _apply_reader_font_scale(self, scale: int, *, save: bool = True) -> None:
        clamped = clamp_reader_font_scale(scale)
        self.app_settings["feeds_reader_font_scale"] = str(clamped)
        if save and hasattr(self, "save_app_settings"):
            self.save_app_settings()
        self._sync_reader_font_controls(clamped)
        self._rerender_feeds_reader()

    def feeds_adjust_reader_font_scale(self, delta: int) -> None:
        """Изменяет масштаб шрифта ридера статей на заданный шаг (±10%)."""
        cur = self._get_reader_font_scale()
        self._apply_reader_font_scale(cur + int(delta), save=True)

    def feeds_reset_reader_font_scale(self) -> None:
        """Сбрасывает масштаб шрифта ридера статей на 100%."""
        self._apply_reader_font_scale(READER_FONT_SCALE_DEFAULT, save=True)

    # ── HTML-ридер статей ───────────────────────────────────────────────

    def _reader_theme_colors(self) -> dict[str, str]:
        tokens = getattr(self, "_current_theme_tokens", None) or {}
        is_dark = getattr(self, "_current_eff_mode", "dark") == "dark"
        return {
            "text": tokens.get("text") or ("#E6E8EE" if is_dark else "#1F2328"),
            "text_secondary": tokens.get("text_secondary") or ("#9AA2B1" if is_dark else "#57606A"),
            "accent": tokens.get("accent") or ("#5E9BFF" if is_dark else "#0969DA"),
            "border": tokens.get("border") or ("#3A404D" if is_dark else "#D0D7DE"),
            "code_bg": tokens.get("surface_alt") or ("#252932" if is_dark else "#F6F8FA"),
            "banner_bg": tokens.get("surface_alt") or ("#222732" if is_dark else "#EEF3F9"),
        }

    def _render_feeds_reader(self, selected: list[WebFeedItem]) -> None:
        fv = self._feeds_view()
        if fv is None:
            return
        colors = self._reader_theme_colors()
        scale = self._get_reader_font_scale()
        count = len(selected)

        vbar = fv.feeds_reader_browser.verticalScrollBar()
        prev_scroll = vbar.value() if vbar is not None else 0
        prev_item_id = self._feeds_last_rendered_item_id

        if count == 0:
            self._feeds_last_rendered_item_id = None
            doc_html = build_empty_reader_html(
                title=tr("feeds.reader_empty_title"),
                hint=tr("feeds.reader_empty_hint"),
                colors=colors,
                font_scale=scale,
            )
            fv.feeds_reader_browser.setHtml(doc_html)
            return

        if count == 1:
            item = selected[0]
            self._feeds_last_rendered_item_id = item.id
            is_fetching = self._feeds_fetching_item_id == item.id
            if is_fetching:
                notice = tr("feeds.notice_fetching_full_text")
            elif item.id in self._feeds_fetched_item_ids:
                notice = tr("feeds.notice_full_text_short") if is_excerpt_only_item(item) else ""
            elif is_excerpt_only_item(item) and item.url:
                notice = tr("feeds.notice_excerpt_only")
            else:
                notice = ""
            doc_html = build_reader_document_html(
                item,
                colors=colors,
                font_scale=scale,
                notice=notice,
                empty_body_text=tr("feeds.preview_no_text"),
            )
            fv.feeds_reader_browser.setHtml(doc_html)
            if vbar is not None and prev_item_id == item.id:
                vbar.setValue(min(prev_scroll, vbar.maximum()))
            return

        self._feeds_last_rendered_item_id = None
        total_mins = sum(max(1, it.reading_minutes or 3) for it in selected)
        doc_html = build_multi_selection_html(
            selected,
            colors=colors,
            font_scale=scale,
            title_text=tr("feeds.preview_multi_title", count=count),
            meta_text=tr("feeds.preview_multi_meta", minutes=total_mins),
            hint_text=tr("feeds.reader_multi_hint"),
        )
        fv.feeds_reader_browser.setHtml(doc_html)

    def _rerender_feeds_reader(self) -> None:
        """Перерисовывает HTML-ридер текущей статьи (при смене темы или масштаба шрифта)."""
        if self._feeds_view() is None:
            return
        self._render_feeds_reader(self._selected_stream_items())

    def feeds_on_reader_link_clicked(self, url: QUrl) -> None:
        """Открывает только безопасные http/https ссылки из встроенного ридера."""
        raw = url.toString().strip()
        if is_safe_http_url(raw):
            webbrowser.open(raw)

    # ── Загрузка полного текста статьи ──────────────────────────────────

    def feeds_fetch_selected_article_full_text(self) -> None:
        """Запускает фоновую загрузку полного текста выбранной статьи через core/web_article.py."""
        item = self._current_stream_item()
        if item is None or not item.url or not is_safe_http_url(item.url):
            return

        prev_worker = self._feed_article_fetch_worker
        self._feed_article_fetch_worker = None
        if prev_worker is not None:
            if hasattr(prev_worker, "cancel"):
                try:
                    prev_worker.cancel()
                except RuntimeError:
                    pass
            stop_qthread_safely(prev_worker, timeout_ms=500, label="FeedArticleFetchWorker")

        self._feeds_fetch_req_id += 1
        req_id = self._feeds_fetch_req_id
        self._feeds_fetching_item_id = item.id

        fv = self._feeds_view()
        if fv is not None:
            fv.btn_feeds_fetch_full.setEnabled(False)
            fv.btn_feeds_fetch_full.setText(tr("feeds.btn_fetching_full_text"))
        self._render_feeds_reader([item])

        worker = FeedArticleFetchWorker(
            item.id,
            item.url,
            request_id=req_id,
            parent=self._qt_parent(),
        )
        self._feed_article_fetch_worker = worker
        worker.finished_fetch.connect(self._on_article_full_text_fetched)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _on_article_full_text_fetched(self, req_id: int, item_id: int, article: Any, err: str) -> None:
        if getattr(self, "_closing", False):
            return
        if req_id != self._feeds_fetch_req_id:
            return
        self._feed_article_fetch_worker = None
        self._feeds_fetching_item_id = None

        if err or article is None:
            self._show_toast(tr("feeds.err_fetch_full_text", e=err or "empty"), kind="warning")
            self.feeds_update_item_actions()
            return

        store = self._get_store()
        existing = (
            (store.get_web_feed_item(item_id) if store is not None else None)
            or self._feeds_stream_items_by_id.get(item_id)
        )
        skip_title = existing.title if existing is not None else ""
        html_body = article_to_reader_html(article, skip_title=skip_title)
        if not html_body.strip():
            self._show_toast(tr("feeds.err_fetch_full_text_empty"), kind="warning")
            self.feeds_update_item_actions()
            return

        self._feeds_fetched_item_ids.add(item_id)
        if store is not None:
            if existing is not None:
                words = len(html_body.split())
                est_mins = max(1, round(words / 220))
                updated, _ = store.upsert_web_feed_item(
                    url=existing.url,
                    title=existing.title or getattr(article, "title", "") or existing.url,
                    norm_url=existing.norm_url,
                    feed_id=existing.feed_id,
                    source_kind=existing.source_kind,
                    guid=existing.guid,
                    author=existing.author or getattr(article, "author", "") or "",
                    domain=existing.domain,
                    site_name=existing.site_name or getattr(article, "site_name", "") or "",
                    excerpt=existing.excerpt,
                    content_html=html_body,
                    word_count=max(existing.word_count, words),
                    reading_minutes=max(existing.reading_minutes, est_mins),
                    state=existing.state,
                    local_fb2_path=existing.local_fb2_path,
                    published_at=existing.published_at,
                )
                self._feeds_stream_items_by_id[updated.id] = updated

        self._show_toast(tr("feeds.toast_full_text_loaded"), kind="success")
        self.feeds_update_item_actions()

    # ── Окно «Дайджесты» ────────────────────────────────────────────────

    def feeds_open_digest_manager(self, initial_tab: str = "queue") -> DigestManagerDialog:
        """Открывает (или поднимает на передний план) окно управления дайджестами."""
        dlg = self._feeds_digest_dialog
        if dlg is not None:
            try:
                dlg.refresh()
                if initial_tab:
                    dlg.select_tab(initial_tab)
                dlg.show()
                dlg.raise_()
                dlg.activateWindow()
                return dlg
            except RuntimeError:
                self._feeds_digest_dialog = None

        dlg = DigestManagerDialog(
            self,
            parent=self._qt_parent(),
            initial_tab=initial_tab if isinstance(initial_tab, str) and initial_tab else "queue",
        )
        dlg.destroyed.connect(lambda _obj=None: setattr(self, "_feeds_digest_dialog", None))
        self._feeds_digest_dialog = dlg
        dlg.show()
        return dlg

    def _refresh_digest_badge(self) -> None:
        fv = self._feeds_view()
        store = self._get_store()
        if fv is None or store is None:
            return
        counts = store.count_web_feed_items_by_state()
        queued_cnt = int(counts.get("digest_queue", 0) or 0)
        fv.btn_feeds_digests.set_badge_count(queued_cnt)

    def _refresh_digest_dialog_if_open(self) -> None:
        dlg = self._feeds_digest_dialog
        if dlg is None:
            return
        try:
            dlg.refresh()
        except RuntimeError:
            self._feeds_digest_dialog = None

    # ── Отрисовка и обновление UI ───────────────────────────────────────

    def refresh_feeds_view(self) -> None:
        """Полностью обновляет подписки, поток чтения, ридер и бейдж/окно дайджестов."""
        fv = self._feeds_view()
        if fv is None:
            return
        self._refresh_buckets_counts()
        self._refresh_subscriptions_list()
        self.refresh_feeds_stream()
        self._refresh_digest_badge()
        self._refresh_digest_dialog_if_open()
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
            found_selected = False
            for feed in store.list_web_feeds():
                badge = " ⚠" if feed.last_error else ""
                item = QListWidgetItem(f"{feed.title}{badge}")
                item.setData(Qt.ItemDataRole.UserRole, feed.id)
                item.setToolTip(feed.url)
                fv.feeds_subscriptions_list.addItem(item)
                if selected_id is not None and feed.id == selected_id:
                    fv.feeds_subscriptions_list.setCurrentItem(item)
                    found_selected = True
            fv.btn_feeds_delete_feed.setEnabled(found_selected)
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
        fv.btn_feeds_delete_feed.setEnabled(False)
        self.refresh_feeds_stream()

    def feeds_on_subscription_selected(self) -> None:
        fv = self._feeds_view()
        if fv is None:
            return
        cur = fv.feeds_subscriptions_list.currentItem()
        if cur is None:
            fv.btn_feeds_delete_feed.setEnabled(False)
            return
        feed_id = cur.data(Qt.ItemDataRole.UserRole)
        if feed_id is None:
            fv.btn_feeds_delete_feed.setEnabled(False)
            return
        self._feeds_active_feed_id = int(feed_id)
        self._feeds_active_bucket = ""
        fv.feeds_buckets_list.blockSignals(True)
        try:
            fv.feeds_buckets_list.clearSelection()
            fv.feeds_buckets_list.setCurrentRow(-1)
        finally:
            fv.feeds_buckets_list.blockSignals(False)
        fv.btn_feeds_delete_feed.setEnabled(True)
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

        is_fetching = single is not None and self._feeds_fetching_item_id == single.id
        can_fetch = bool(single is not None and single.url and is_safe_http_url(single.url) and not is_fetching)
        fv.btn_feeds_fetch_full.setEnabled(can_fetch)
        fv.btn_feeds_fetch_full.setText(
            tr("feeds.btn_fetching_full_text") if is_fetching else tr("feeds.btn_fetch_full_text")
        )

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

        if self._feeds_focus_mode:
            self._update_focus_nav_buttons()
        self._render_feeds_reader(selected)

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
        try:
            chosen = menu.exec(fv.btn_feeds_opml.mapToGlobal(fv.btn_feeds_opml.rect().bottomLeft()))
        finally:
            menu.deleteLater()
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
        if item is None or not item.url or not is_safe_http_url(item.url):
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

    def _make_digest_deliver_cb(self) -> Callable[..., str | None]:
        """Снимает снимок настроек в UI-потоке и возвращает потокобезопасный колбэк доставки."""
        snap = self._build_digest_delivery_snapshot()

        def _deliver(
            fb2_path: str,
            recipe: Any = None,
            build_res: Any = None,
            *,
            cancel_event: Any = None,
        ) -> str | None:
            _ = build_res
            return deliver_digest_file(
                fb2_path,
                recipe,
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

        return _deliver

    def _deliver_digest_path(
        self,
        fb2_path: str,
        _recipe: Any = None,
        _build_res: Any = None,
        *,
        cancel_event: Any = None,
    ) -> str | None:
        """Изолированно конвертирует дайджест в формат рецепта и доставляет по его каналу."""
        return self._make_digest_deliver_cb()(
            fb2_path,
            _recipe,
            _build_res,
            cancel_event=cancel_event,
        )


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
        delivery_channel = "none"
        output_format = ""
        if send_to_reader:
            sync_mode = str(self.app_settings.get("device_sync_mode") or "").strip().lower()
            if sync_mode in ("webdav", "sftp", "koreader", "remarkable"):
                delivery_channel = sync_mode
            else:
                get_reader = getattr(self, "_get_active_reader", None)
                active_reader = get_reader() if callable(get_reader) else None
                email_ready_fn = getattr(self, "is_email_auto_send_ready", None)
                email_ready = (
                    bool(email_ready_fn())
                    if callable(email_ready_fn)
                    else is_email_auto_send_ready(self.app_settings)
                )
                delivery_channel = "email" if (active_reader is None and email_ready) else "usb_pending"
            output_format = str(self.app_settings.get("output_format") or DEFAULT_OUTPUT_FORMAT).strip().lower()
        recipe = DigestRecipe(
            id=0,
            name=title,
            enabled=True,
            schedule_kind="manual",
            output_format=output_format,
            delivery_channel=delivery_channel,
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
            deliver_cb=self._make_digest_deliver_cb() if send_to_reader else None,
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
        should_flush_usb = False
        if run.delivery_status == "failed":
            self._notify_message(
                tr("common.error"),
                tr("feeds.err_digest_build", e=run.error_text or "delivery failed"),
                "error",
            )
        elif run.delivery_status == "pending_usb":
            get_reader = getattr(self, "_get_active_reader", None)
            if callable(get_reader) and get_reader() is not None:
                should_flush_usb = True
            else:
                self._show_toast(tr("feeds.toast_digest_pending_usb", title=run.title), kind="info")
        else:
            self._show_toast(tr("feeds.toast_digest_built", title=run.title, count=run.articles_count), kind="success")
        self.refresh_feeds_view()
        if should_flush_usb:
            self.on_reader_connected_for_feeds()

    def _resolve_recipe_id(self, recipe_id: int | None) -> int | None:
        if recipe_id is not None:
            return int(recipe_id)
        dlg = self._feeds_digest_dialog
        if dlg is not None:
            try:
                return dlg.selected_recipe_id()
            except RuntimeError:
                self._feeds_digest_dialog = None
        return None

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

    def feeds_edit_selected_recipe(self, *, recipe_id: int | None = None) -> None:
        store = self._get_store()
        if store is None:
            return
        rec_id = self._resolve_recipe_id(recipe_id)
        if rec_id is None:
            return
        rec = store.get_digest_recipe(rec_id)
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

    def feeds_run_selected_recipe(self, *, recipe_id: int | None = None) -> None:
        store = self._get_store()
        if store is None:
            return
        if self._feed_digest_worker is not None and self._feed_digest_worker.isRunning():
            return
        rec_id = self._resolve_recipe_id(recipe_id)
        if rec_id is None:
            return
        rec = store.get_digest_recipe(rec_id)
        if rec is None:
            return
        worker = DigestBuildWorker(
            store,
            rec,
            output_dir=self._get_digests_output_dir(),
            deliver_cb=self._make_digest_deliver_cb(),
            parent=self._qt_parent(),
        )
        self._feed_digest_worker = worker
        worker.finished_digest.connect(self._on_digest_built)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def feeds_delete_selected_recipe(self, *, recipe_id: int | None = None) -> None:
        store = self._get_store()
        if store is None:
            return
        rec_id = self._resolve_recipe_id(recipe_id)
        if rec_id is None:
            return
        store.delete_digest_recipe(rec_id)
        self.refresh_feeds_view()

    def feeds_open_selected_run_in_converter(self, *, run_path: str | None = None) -> None:
        out_path = str(run_path or "").strip()
        if not out_path and self._feeds_digest_dialog is not None:
            try:
                out_path = self._feeds_digest_dialog.selected_run_path()
            except RuntimeError:
                self._feeds_digest_dialog = None
        if out_path and os.path.isfile(out_path) and hasattr(self, "enqueue_import_paths"):
            self.enqueue_import_paths([out_path])

    def feeds_open_digests_folder(self) -> None:
        out_dir = self._get_digests_output_dir()
        QDesktopServices.openUrl(QUrl.fromLocalFile(out_dir))

    # ── Отложенная доставка pending_usb при подключении ридера ──────────

    def _is_pending_usb_flush_blocked(self) -> bool:
        for attr in ("_device_sync_worker", "_convert_worker", "_feed_usb_flush_worker"):
            worker = getattr(self, attr, None)
            if worker is not None:
                try:
                    if worker.isRunning():
                        return True
                except RuntimeError:
                    continue
        return False

    @staticmethod
    def _resolve_pending_usb_sync_params(reader: Any, app_settings: dict[str, Any]) -> dict[str, str]:
        kind = str(getattr(reader, "kind", "") or "").strip().lower()
        device_id = str(getattr(reader, "device_id", "") or "").strip()
        path = str(getattr(reader, "path", "") or "").strip()
        family = str(getattr(reader, "device_family", "") or "").strip().lower()

        if kind == "mtp":
            mode = "mtp"
            target_dir = str(app_settings.get("device_sync_target", "documents/books") or "").strip() or "documents/books"
        elif kind == "remarkable":
            mode = "remarkable"
            target_dir = ""
        else:
            mode = "folder"
            target_dir = path or str(app_settings.get("device_sync_usb_path", "") or "").strip()

        default_fmt = resolve_digest_output_format("", app_settings)
        if mode == "remarkable":
            output_format = default_fmt if default_fmt in ("pdf", "epub", "epub2", "epub3") else "epub3"
        elif family == "kobo" and default_fmt == "fb2":
            output_format = "kepub"
        elif family == "kindle" and default_fmt == "fb2":
            output_format = "epub3"
        else:
            output_format = default_fmt

        return {
            "mode": mode,
            "target_dir": target_dir,
            "device_id": device_id,
            "output_format": output_format,
        }

    @staticmethod
    def _deliver_pending_usb_file(
        run: DigestRun,
        filepath: str,
        snap: dict[str, Any],
        sync_params: dict[str, str],
        cancel_event: threading.Event,
    ) -> str:
        from core.device_sync import sync_books_to_mtp_device, sync_folder_to_mounted_device
        from core.remarkable_driver import sync_books_to_remarkable

        app_settings = snap["app_settings"]
        target_path = filepath
        if not (run.converted_path and os.path.isfile(run.converted_path)):
            desired_fmt = (
                resolve_digest_output_format(run.output_format, app_settings)
                if str(run.output_format or "").strip()
                else sync_params["output_format"]
            )
            if desired_fmt != "fb2" and filepath.lower().endswith(".fb2"):
                target_path = convert_digest_fb2(
                    filepath,
                    desired_fmt,
                    fbc_cmd=snap["fbc_cmd"],
                    base_config_path=snap["base_config_path"],
                    base_css_path=snap["base_css_path"],
                    fonts_dir=snap["fonts_dir"],
                    presets_dir=snap["presets_dir"],
                    base_dir=snap["base_dir"],
                    app_settings=app_settings,
                    cancel_event=cancel_event,
                )

        source_dir = os.path.dirname(os.path.abspath(target_path))
        mode = sync_params["mode"]
        if mode == "mtp":
            res = sync_books_to_mtp_device(
                source_dir,
                target_dir=sync_params["target_dir"] or "documents/books",
                dry_run=False,
                explicit_files=[target_path],
                device_id=sync_params["device_id"] or None,
                cancel_event=cancel_event,
            )
            if res.get("no_books"):
                raise RuntimeError(f"Файл дайджеста не подходит для MTP-доставки: {os.path.basename(target_path)}")
            return target_path

        if mode == "remarkable":
            res = sync_books_to_remarkable(
                source_dir,
                app_settings,
                dry_run=False,
                explicit_files=[target_path],
                cancel_event=cancel_event,
            )
            if res.get("no_books"):
                raise RuntimeError(f"Файл дайджеста не подходит для reMarkable: {os.path.basename(target_path)}")
            return target_path

        target_dir = sync_params["target_dir"]
        if not target_dir or not os.path.isdir(target_dir):
            raise FileNotFoundError(f"Папка подключённого ридера недоступна: {target_dir!r}")

        if target_path.lower().endswith(".fb2"):
            shutil.copy2(target_path, os.path.join(target_dir, os.path.basename(target_path)))
            return target_path

        kobo_enabled = str(app_settings.get("kobo_db_sync_enabled", "true")).strip().lower() != "false"
        kobo_shelf_mode = str(app_settings.get("kobo_shelf_mode", "series") or "series").strip().lower()
        kobo_first_plug = str(app_settings.get("kobo_write_series_first_plug", "true")).strip().lower() != "false"
        res = sync_folder_to_mounted_device(
            source_dir,
            target_dir,
            dry_run=False,
            explicit_files=[target_path],
            cancel_event=cancel_event,
            kobo_db_enabled=kobo_enabled,
            kobo_shelf_mode=kobo_shelf_mode,
            kobo_write_series_first_plug=kobo_first_plug,
        )
        if res.get("no_books") or not (res.get("copied") or res.get("skipped")):
            raise RuntimeError(f"Не удалось скопировать файл дайджеста на ридер: {os.path.basename(target_path)}")
        return target_path

    def on_reader_connected_for_feeds(self, *_args) -> None:
        """Асинхронно отправляет накопленные дайджесты со статусом pending_usb на подключённый ридер."""
        if getattr(self, "_closing", False):
            return
        store = self._get_store()
        if store is None:
            return
        if self._is_pending_usb_flush_blocked():
            return
        get_reader = getattr(self, "_get_active_reader", None)
        reader = get_reader() if callable(get_reader) else None
        if reader is None:
            return

        ready_runs, missing_count = prepare_pending_usb_runs(store)
        if not ready_runs:
            if missing_count > 0:
                self.refresh_feeds_view()
            return

        snap = self._build_digest_delivery_snapshot()
        sync_params = self._resolve_pending_usb_sync_params(reader, snap["app_settings"])
        cancel_event = threading.Event()
        deliver_fn = self._deliver_pending_usb_file

        def _run_flush() -> list[dict[str, Any]]:
            outcomes: list[dict[str, Any]] = []
            for run, filepath in ready_runs:
                if cancel_event.is_set():
                    break
                try:
                    delivered_path = deliver_fn(run, filepath, snap, sync_params, cancel_event)
                    outcomes.append(
                        {
                            "run_id": run.id,
                            "ok": True,
                            "converted_path": delivered_path,
                            "error": "",
                        }
                    )
                except Exception as exc:
                    err_text = str(exc)
                    logger.warning(
                        "Не удалось доставить pending_usb выпуск #%d («%s»): %s",
                        run.id,
                        run.title,
                        err_text,
                    )
                    outcomes.append(
                        {
                            "run_id": run.id,
                            "ok": False,
                            "converted_path": run.converted_path or "",
                            "error": err_text,
                        }
                    )
            return outcomes

        worker = BackgroundTaskWorker(_run_flush, parent=self._qt_parent(), cancel_event=cancel_event)
        self._feed_usb_flush_worker = worker
        worker.finished_task.connect(self._on_pending_usb_flush_finished)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _on_pending_usb_flush_finished(self, outcomes: Any, err: Any) -> None:
        self._feed_usb_flush_worker = None
        if getattr(self, "_closing", False):
            return
        store = self._get_store()
        if store is None:
            return
        if err is not None or not isinstance(outcomes, list):
            self._show_toast(
                tr("feeds.toast_pending_usb_failed", count=1, e=str(err or "unknown")),
                kind="warning",
            )
            self.refresh_feeds_view()
            return

        sent_count = 0
        failed_count = 0
        first_error = ""
        for item in outcomes:
            run_id = int(item["run_id"])
            if item.get("ok") is True:
                store.update_digest_run_status(
                    run_id,
                    "sent",
                    converted_path=str(item.get("converted_path") or ""),
                    error_text="",
                )
                sent_count += 1
            else:
                err_msg = str(item.get("error") or "delivery failed")
                store.update_digest_run_status(
                    run_id,
                    "pending_usb",
                    error_text=err_msg,
                )
                failed_count += 1
                if not first_error:
                    first_error = err_msg

        if sent_count > 0:
            self._show_toast(tr("feeds.toast_pending_usb_flushed", count=sent_count), kind="success")
        if failed_count > 0:
            self._show_toast(
                tr("feeds.toast_pending_usb_failed", count=failed_count, e=first_error),
                kind="warning",
            )
        if sent_count > 0 or failed_count > 0:
            self.refresh_feeds_view()
