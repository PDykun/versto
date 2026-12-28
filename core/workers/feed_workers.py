"""Qt-воркеры и планировщик подписок RSS/Substack и автодайджестов."""

from __future__ import annotations

import threading
from collections import deque
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import QObject, QThread, QTimer, pyqtSignal

from core.feeds.discovery import discover_feeds_for_url
from core.feeds.scheduler import (
    execute_digest_recipe,
    is_recipe_due,
    refresh_all_enabled_feeds,
    refresh_feed,
    select_items_for_recipe,
)
from core.logger import get_logger
from core.user_state import UserStateStore
from core.user_state_feeds import DigestRecipe, WebFeedItem

logger = get_logger("workers.feeds")


class FeedDiscoverWorker(QThread):
    """Фоновый поток автообнаружения RSS / Atom / Substack лент по URL сайта."""

    finished_discovery = pyqtSignal(list, str)  # (list[DiscoveredFeed], error_str)

    def __init__(self, raw_url: str, *, fetcher=None, parent=None) -> None:
        super().__init__(parent)
        self.raw_url = str(raw_url or "").strip()
        self._fetcher = fetcher
        self._cancel_event = threading.Event()

    def cancel(self) -> None:
        self._cancel_event.set()
        self.requestInterruption()

    def run(self) -> None:
        try:
            feeds = discover_feeds_for_url(
                self.raw_url,
                cancel_event=self._cancel_event,
                fetcher=self._fetcher,
            )
            self.finished_discovery.emit(feeds, "")
        except Exception as exc:
            self.finished_discovery.emit([], str(exc))


class FeedRefreshWorker(QThread):
    """Фоновый поток обновления одной или всех активных подписок."""

    progress = pyqtSignal(int, int, str)  # (done, total, feed_title)
    finished_refresh = pyqtSignal(list, str)  # (list[FeedRefreshResult], error_str)

    def __init__(
        self,
        store: UserStateStore,
        *,
        feed_id: int | None = None,
        fetcher=None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._store = store
        self._feed_id = feed_id
        self._fetcher = fetcher
        self._cancel_event = threading.Event()

    def cancel(self) -> None:
        self._cancel_event.set()
        self.requestInterruption()

    def run(self) -> None:
        try:
            if self._feed_id is not None:
                feed = self._store.get_web_feed(self._feed_id)
                if feed is None:
                    self.finished_refresh.emit([], f"Подписка #{self._feed_id} не найдена")
                    return
                self.progress.emit(1, 1, feed.title)
                res = refresh_feed(
                    self._store,
                    feed,
                    cancel_event=self._cancel_event,
                    fetcher=self._fetcher,
                )
                self.finished_refresh.emit([res], "")
                return

            results = refresh_all_enabled_feeds(
                self._store,
                cancel_event=self._cancel_event,
                fetcher=self._fetcher,
                progress_cb=lambda idx, total, title: self.progress.emit(idx, total, title),
            )
            self.finished_refresh.emit(results, "")
        except Exception as exc:
            logger.warning("Ошибка фонового обновления лент: %s", exc)
            self.finished_refresh.emit([], str(exc))


class DigestBuildWorker(QThread):
    """Фоновый поток сборки и сохранения автодайджеста по рецепту."""

    finished_digest = pyqtSignal(object, str)  # (DigestRun | None, error_str)

    def __init__(
        self,
        store: UserStateStore,
        recipe: DigestRecipe,
        *,
        output_dir: str,
        items: Sequence[WebFeedItem] | None = None,
        title: str = "",
        article_fetcher=None,
        deliver_cb=None,
        fonts_dir: Path | str | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._store = store
        self._recipe = recipe
        self._output_dir = output_dir
        self._items = list(items) if items is not None else None
        self._title = title
        self._article_fetcher = article_fetcher
        self._deliver_cb = deliver_cb
        self._fonts_dir = fonts_dir
        self._cancel_event = threading.Event()

    def cancel(self) -> None:
        self._cancel_event.set()
        self.requestInterruption()

    def run(self) -> None:
        try:
            run = execute_digest_recipe(
                self._store,
                self._recipe,
                output_dir=self._output_dir,
                items=self._items,
                title=self._title,
                cancel_event=self._cancel_event,
                article_fetcher=self._article_fetcher,
                deliver_cb=self._deliver_cb,
                fonts_dir=self._fonts_dir,
            )
            self.finished_digest.emit(run, "")
        except Exception as exc:
            logger.warning("Ошибка фоновой сборки дайджеста: %s", exc)
            self.finished_digest.emit(None, str(exc))


class FeedArticleFetchWorker(QThread):
    """Фоновый поток загрузки и извлечения полного текста веб-статьи для встроенного ридера."""

    finished_fetch = pyqtSignal(int, int, object, str)  # (request_id, item_id, WebArticle | None, error_str)

    def __init__(
        self,
        item_id: int,
        url: str,
        *,
        request_id: int = 0,
        fetcher=None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.item_id = int(item_id)
        self.url = str(url or "").strip()
        self.request_id = int(request_id)
        self._fetcher = fetcher
        self._cancel_event = threading.Event()

    def cancel(self) -> None:
        self._cancel_event.set()
        self.requestInterruption()

    def run(self) -> None:
        try:
            if self._fetcher is not None:
                article = self._fetcher(self.url, cancel_event=self._cancel_event)
            else:
                from core.web_article import fetch_and_extract_web_article

                article = fetch_and_extract_web_article(
                    self.url,
                    include_images=False,
                    cancel_event=self._cancel_event,
                )
            if self._cancel_event.is_set() or self.isInterruptionRequested():
                return
            self.finished_fetch.emit(self.request_id, self.item_id, article, "")
        except Exception as exc:
            if self._cancel_event.is_set() or self.isInterruptionRequested():
                return
            logger.warning("Ошибка загрузки полного текста статьи #%s (%s): %s", self.item_id, self.url, exc)
            self.finished_fetch.emit(self.request_id, self.item_id, None, str(exc))


class FeedSchedulerManager(QObject):
    """Таймерный координатор фонового опроса подписок и проверки расписания рецептов."""

    feeds_refreshed = pyqtSignal(list)
    recipe_due = pyqtSignal(int)  # recipe_id
    digest_built = pyqtSignal(object)  # DigestRun
    error_occurred = pyqtSignal(str)

    def __init__(
        self,
        *,
        store_provider: Callable[[], UserStateStore | None],
        output_dir_provider: Callable[[], str],
        poll_interval_ms: int = 15 * 60 * 1000,
        auto_refresh_feeds: bool = False,
        auto_build_due_recipes: bool = False,
        fetcher=None,
        article_fetcher=None,
        deliver_cb=None,
        deliver_cb_factory: Callable[[], Callable] | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._store_provider = store_provider
        self._output_dir_provider = output_dir_provider
        self._auto_refresh_feeds = bool(auto_refresh_feeds)
        self._auto_build_due_recipes = bool(auto_build_due_recipes)
        self._fetcher = fetcher
        self._article_fetcher = article_fetcher
        self._deliver_cb = deliver_cb
        self._deliver_cb_factory = deliver_cb_factory

        self._running = False
        self._stopping = False
        self._refresh_worker: FeedRefreshWorker | None = None
        self._digest_worker: DigestBuildWorker | None = None
        self._pending_recipe_queue: deque[int] = deque()
        self._active_recipe_id: int | None = None
        self._last_check_now: datetime | None = None

        self._timer = QTimer(self)
        self._timer.setInterval(max(1000, int(poll_interval_ms)))
        self._timer.timeout.connect(self.check_now)

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def poll_interval_ms(self) -> int:
        return int(self._timer.interval())

    def reconfigure(
        self,
        *,
        poll_interval_ms: int | None = None,
        auto_refresh_feeds: bool | None = None,
        auto_build_due_recipes: bool | None = None,
    ) -> None:
        """Обновляет параметры планировщика на лету без пересоздания объекта."""
        if poll_interval_ms is not None:
            self._timer.setInterval(max(1000, int(poll_interval_ms)))
        if auto_refresh_feeds is not None:
            self._auto_refresh_feeds = bool(auto_refresh_feeds)
        if auto_build_due_recipes is not None:
            self._auto_build_due_recipes = bool(auto_build_due_recipes)

    def start(self) -> None:
        self._stopping = False
        self._running = True
        if not self._timer.isActive():
            self._timer.start()

    def stop(self, timeout_ms: int = 2500) -> None:
        from core.workers import stop_qthread_safely

        self._stopping = True
        self._running = False
        self._timer.stop()
        self._pending_recipe_queue.clear()
        self._active_recipe_id = None
        rw = self._refresh_worker
        self._refresh_worker = None
        if rw is not None:
            stop_qthread_safely(rw, timeout_ms=timeout_ms, label="FeedRefreshWorker")
        dw = self._digest_worker
        self._digest_worker = None
        if dw is not None:
            stop_qthread_safely(dw, timeout_ms=timeout_ms, label="DigestBuildWorker")

    def _enqueue_recipe_for_build(self, recipe_id: int) -> None:
        rid = int(recipe_id)
        if rid == self._active_recipe_id or rid in self._pending_recipe_queue:
            return
        self._pending_recipe_queue.append(rid)

    def _start_next_queued_recipe(self) -> None:
        if self._stopping or not self._auto_build_due_recipes:
            return
        if self._digest_worker is not None and self._digest_worker.isRunning():
            return
        store = self._store_provider()
        out_dir = str(self._output_dir_provider() or "").strip()
        if store is None or not out_dir:
            return

        while self._pending_recipe_queue:
            recipe_id = self._pending_recipe_queue.popleft()
            recipe = store.get_digest_recipe(recipe_id)
            if recipe is None or not recipe.enabled:
                continue
            matching = select_items_for_recipe(store, recipe, now=self._last_check_now)
            if not matching:
                continue
            cb = self._deliver_cb_factory() if callable(self._deliver_cb_factory) else self._deliver_cb
            dw = DigestBuildWorker(
                store,
                recipe,
                output_dir=out_dir,
                items=matching,
                article_fetcher=self._article_fetcher,
                deliver_cb=cb,
                parent=self,
            )
            self._digest_worker = dw
            self._active_recipe_id = recipe.id
            dw.finished_digest.connect(self._on_digest_finished)
            dw.start()
            return

    def check_now(self, *, now: datetime | None = None) -> list[int]:
        """Проверяет расписание рецептов (и при включении — обновляет подписки). Возвращает список due recipe_id."""
        store = self._store_provider()
        if store is None:
            return []

        self._stopping = False
        if self._auto_refresh_feeds and (self._refresh_worker is None or not self._refresh_worker.isRunning()):
            rw = FeedRefreshWorker(store, fetcher=self._fetcher, parent=self)
            self._refresh_worker = rw
            rw.finished_refresh.connect(self._on_refresh_finished)
            rw.start()

        cur_now = datetime.now().astimezone() if now is None else (now.astimezone() if now.tzinfo is None else now)
        self._last_check_now = cur_now if now is not None else None
        due_ids: list[int] = []
        for recipe in store.list_digest_recipes(enabled_only=True):
            matching = select_items_for_recipe(store, recipe, now=cur_now)
            if not matching:
                continue
            if is_recipe_due(recipe, now=cur_now, pending_items_count=len(matching)):
                due_ids.append(recipe.id)
                self.recipe_due.emit(recipe.id)
                if self._auto_build_due_recipes:
                    self._enqueue_recipe_for_build(recipe.id)
        if self._auto_build_due_recipes:
            self._start_next_queued_recipe()
        return due_ids

    def _on_refresh_finished(self, results: list, err: str) -> None:
        w = self._refresh_worker
        self._refresh_worker = None
        if w is not None:
            try:
                w.wait(500)
                w.deleteLater()
            except RuntimeError:
                pass
        if err:
            self.error_occurred.emit(err)
        else:
            self.feeds_refreshed.emit(results)

    def _on_digest_finished(self, run, err: str) -> None:
        w = self._digest_worker
        self._digest_worker = None
        self._active_recipe_id = None
        if w is not None:
            try:
                w.wait(500)
                w.deleteLater()
            except RuntimeError:
                pass
        if err:
            self.error_occurred.emit(err)
        elif run is not None:
            self.digest_built.emit(run)
        if not self._stopping:
            self._start_next_queued_recipe()
