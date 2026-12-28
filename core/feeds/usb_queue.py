"""Очередь отложенной USB-доставки автодайджестов (pending_usb) при подключении ридера."""

from __future__ import annotations

import os
from collections.abc import Callable

from core.logger import get_logger
from core.user_state import UserStateStore, utc_now_iso
from core.user_state_feeds import DigestRun

logger = get_logger("feeds.usb_queue")


def resolve_pending_usb_file(run: DigestRun) -> str:
    """Возвращает существующий путь файла дайджеста (``converted_path`` приоритетнее ``fb2_path``) или пустую строку."""
    if run.converted_path and os.path.isfile(run.converted_path):
        return run.converted_path
    if run.fb2_path and os.path.isfile(run.fb2_path):
        return run.fb2_path
    return ""


_resolve_run_file = resolve_pending_usb_file


def list_pending_usb_runs(store: UserStateStore, *, existing_only: bool = True) -> list[DigestRun]:
    """Возвращает выпуски дайджестов в статусе ``pending_usb`` (от старых к новым)."""
    runs = store.list_digest_runs(delivery_status="pending_usb", limit=200)
    ordered = list(reversed(runs))
    if not existing_only:
        return ordered
    return [r for r in ordered if resolve_pending_usb_file(r)]


def prepare_pending_usb_runs(
    store: UserStateStore,
    *,
    now_iso: str | None = None,
) -> tuple[list[tuple[DigestRun, str]], int]:
    """Готовит очередь ``pending_usb`` к отправке: помечает пропавшие файлы ``failed`` и возвращает готовые пары ``(run, filepath)``."""
    ts = now_iso or utc_now_iso()
    ready: list[tuple[DigestRun, str]] = []
    missing = 0
    for run in list_pending_usb_runs(store, existing_only=False):
        filepath = resolve_pending_usb_file(run)
        if not filepath:
            store.update_digest_run_status(
                run.id,
                "failed",
                error_text="Файл дайджеста не найден на диске",
                now_iso=ts,
            )
            missing += 1
            continue
        ready.append((run, filepath))
    return ready, missing


def flush_pending_usb_runs(
    store: UserStateStore,
    deliver_fn: Callable[[DigestRun, str], str | None],
    *,
    now_iso: str | None = None,
) -> dict[str, int]:
    """Отправляет все накопленные ``pending_usb`` дайджесты через ``deliver_fn(run, filepath)``.

    Если файл выпуска отсутствует на диске, выпуск помечается как ``failed``.
    При временной ошибке доставки выпуск остаётся в ``pending_usb`` с записанным ``error_text``.
    """
    ts = now_iso or utc_now_iso()
    ready, missing = prepare_pending_usb_runs(store, now_iso=ts)
    stats = {"sent": 0, "failed": 0, "missing": missing}

    for run, filepath in ready:
        try:
            converted = deliver_fn(run, filepath)
            store.update_digest_run_status(
                run.id,
                "sent",
                converted_path=str(converted or run.converted_path or ""),
                error_text="",
                now_iso=ts,
            )
            stats["sent"] += 1
        except Exception as exc:
            err = str(exc)
            logger.warning("Не удалось доставить pending_usb выпуск #%d («%s»): %s", run.id, run.title, err)
            store.update_digest_run_status(
                run.id,
                "pending_usb",
                error_text=err,
                now_iso=ts,
            )
            stats["failed"] += 1

    return stats
