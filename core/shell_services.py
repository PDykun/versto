"""Headless shell services: Command Palette search/ranking and Background Tasks registry.

Pure Python (no PyQt6 imports) so search, ranking, and task lifecycle state
can be tested and reused independently of the GUI layer.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field

from core.logger import get_logger

logger = get_logger("shell_services")


@dataclass(frozen=True)
class CommandEntry:
    """A single executable item surfaced in the Command Palette."""

    id: str
    title: str
    category: str
    subtitle: str = ""
    keywords: tuple[str, ...] = ()
    shortcut: str = ""
    icon: str = ""
    priority: int = 0
    action: Callable[[], None] | None = field(default=None, repr=False, compare=False)


def _normalize(text: str) -> str:
    return " ".join((text or "").lower().split())


def _is_subsequence(needle: str, haystack: str) -> bool:
    if not needle:
        return True
    it = iter(haystack)
    return all(ch in it for ch in needle)


def score_command_match(query: str, entry: CommandEntry) -> int:
    """Return a positive relevance score for *query* against *entry*, or 0 if no match.

    Higher scores rank higher. Empty query matches everything using ``entry.priority``.
    """
    q = _normalize(query)
    if not q:
        return 1000 + entry.priority

    title = _normalize(entry.title)
    subtitle = _normalize(entry.subtitle)
    category = _normalize(entry.category)
    keywords_str = _normalize(" ".join(entry.keywords))
    combined = f"{title} {subtitle} {category} {keywords_str}".strip()

    # Exact / prefix / substring matches on title get highest priority
    if title == q:
        return 10000 + entry.priority
    if title.startswith(q):
        return 8000 + entry.priority
    if q in title:
        # Bonus if query starts on a word boundary
        idx = title.find(q)
        boundary_bonus = 400 if idx > 0 and title[idx - 1] in (" ", "-", "_", "/", ":", "(") else 0
        return 6000 + boundary_bonus + entry.priority

    # Substring match in keywords or subtitle
    if keywords_str and q in keywords_str:
        return 4800 + entry.priority
    if subtitle and q in subtitle:
        return 4200 + entry.priority
    if category and q in category:
        return 3600 + entry.priority

    # Multi-token match: every token must appear somewhere in combined fields
    tokens = q.split()
    if len(tokens) > 1:
        matched_in_title = 0
        for tok in tokens:
            if tok in title:
                matched_in_title += 1
            elif tok not in combined:
                return 0
        return 3000 + matched_in_title * 300 + entry.priority

    # Single-token subsequence fuzzy match on title (e.g. "cva" -> "Convert All")
    if len(q) >= 2 and _is_subsequence(q, title):
        return 2200 + entry.priority
    if len(q) >= 2 and keywords_str and _is_subsequence(q, keywords_str):
        return 1800 + entry.priority

    return 0


def filter_and_rank_commands(
    entries: Sequence[CommandEntry],
    query: str,
    limit: int = 40,
) -> list[CommandEntry]:
    """Filter *entries* by *query* and return up to *limit* best matches."""
    q = _normalize(query)
    if not q:
        return list(entries[:limit])

    scored: list[tuple[int, int, CommandEntry]] = []
    for idx, entry in enumerate(entries):
        s = score_command_match(q, entry)
        if s > 0:
            scored.append((s, -idx, entry))

    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [entry for _, _, entry in scored[:limit]]


TASK_STATUS_RUNNING = "running"
TASK_STATUS_DONE = "done"
TASK_STATUS_ERROR = "error"
TASK_STATUS_CANCELLED = "cancelled"


@dataclass
class BackgroundTaskRecord:
    """State record for a single active or recently completed background task."""

    task_id: str
    title: str
    detail: str = ""
    progress: float = -1.0  # < 0 means indeterminate, 0.0..1.0 means determinate
    status: str = TASK_STATUS_RUNNING
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    cancellable: bool = False
    cancel_callback: Callable[[], None] | None = field(default=None, repr=False, compare=False)

    @property
    def is_active(self) -> bool:
        return self.status == TASK_STATUS_RUNNING

    @property
    def clamped_progress(self) -> float:
        if self.progress < 0:
            return -1.0
        return max(0.0, min(1.0, float(self.progress)))


class BackgroundTaskRegistry:
    """Thread-safe in-memory tracker for active background tasks and recent task history."""

    def __init__(self, max_history: int = 12) -> None:
        self._max_history = max(1, int(max_history))
        self._lock = threading.RLock()
        self._active: dict[str, BackgroundTaskRecord] = {}
        self._history: list[BackgroundTaskRecord] = []
        self._listeners: list[Callable[[], None]] = []

    def subscribe(self, callback: Callable[[], None]) -> None:
        with self._lock:
            if callback not in self._listeners:
                self._listeners.append(callback)

    def unsubscribe(self, callback: Callable[[], None]) -> None:
        with self._lock:
            if callback in self._listeners:
                self._listeners.remove(callback)

    def _notify(self) -> None:
        with self._lock:
            listeners = list(self._listeners)
        for cb in listeners:
            try:
                cb()
            except Exception as exc:
                logger.debug("Ошибка в слушателе BackgroundTaskRegistry: %s", exc)

    def start_task(
        self,
        task_id: str,
        title: str,
        *,
        detail: str = "",
        progress: float = -1.0,
        cancel_callback: Callable[[], None] | None = None,
    ) -> BackgroundTaskRecord:
        """Register or restart an active background task."""
        rec = BackgroundTaskRecord(
            task_id=task_id,
            title=title,
            detail=detail,
            progress=progress,
            status=TASK_STATUS_RUNNING,
            started_at=time.time(),
            finished_at=None,
            cancellable=cancel_callback is not None,
            cancel_callback=cancel_callback,
        )
        with self._lock:
            self._active[task_id] = rec
        self._notify()
        return rec

    def update_task(
        self,
        task_id: str,
        *,
        title: str | None = None,
        detail: str | None = None,
        progress: float | None = None,
    ) -> BackgroundTaskRecord | None:
        """Update progress/detail on an active task. No-op if task is not active."""
        with self._lock:
            rec = self._active.get(task_id)
            if rec is None:
                return None
            if title is not None:
                rec.title = title
            if detail is not None:
                rec.detail = detail
            if progress is not None:
                rec.progress = float(progress)
        self._notify()
        return rec

    def finish_task(
        self,
        task_id: str,
        *,
        status: str = TASK_STATUS_DONE,
        detail: str | None = None,
    ) -> BackgroundTaskRecord | None:
        """Move an active task into the completed history list."""
        with self._lock:
            rec = self._active.pop(task_id, None)
            if rec is None:
                return None
            if status not in (TASK_STATUS_DONE, TASK_STATUS_ERROR, TASK_STATUS_CANCELLED):
                status = TASK_STATUS_DONE
            rec.status = status
            rec.finished_at = time.time()
            rec.cancel_callback = None
            rec.cancellable = False
            if detail is not None:
                rec.detail = detail
            if status == TASK_STATUS_DONE:
                rec.progress = 1.0
            self._history.insert(0, rec)
            if len(self._history) > self._max_history:
                del self._history[self._max_history :]
        self._notify()
        return rec

    def cancel_task(self, task_id: str) -> bool:
        """Invoke the cancel callback of an active cancellable task."""
        with self._lock:
            rec = self._active.get(task_id)
            if rec is None or not rec.cancellable or rec.cancel_callback is None:
                return False
            cb = rec.cancel_callback
        try:
            cb()
        except Exception as exc:
            logger.debug("Ошибка при отмене задачи %s: %s", task_id, exc)
            return False
        return True

    def clear_history(self) -> None:
        with self._lock:
            if not self._history:
                return
            self._history.clear()
        self._notify()

    @property
    def active_tasks(self) -> list[BackgroundTaskRecord]:
        with self._lock:
            return list(self._active.values())

    @property
    def history_tasks(self) -> list[BackgroundTaskRecord]:
        with self._lock:
            return list(self._history)

    @property
    def active_count(self) -> int:
        with self._lock:
            return len(self._active)

    def aggregate_progress(self) -> float:
        """Return average progress across active tasks (0.0..1.0).

        Indeterminate tasks contribute 0.15 so the rail ring remains visibly active.
        """
        with self._lock:
            if not self._active:
                return 0.0
            total = 0.0
            for rec in self._active.values():
                p = rec.clamped_progress
                total += p if p >= 0.0 else 0.15
            return max(0.0, min(1.0, total / len(self._active)))

    def summary_lines(self) -> Iterable[str]:
        with self._lock:
            records = list(self._active.values())
        for rec in records:
            if rec.clamped_progress >= 0.0:
                pct = int(round(rec.clamped_progress * 100))
                yield f"{rec.title} ({pct}%)"
            else:
                yield rec.title
