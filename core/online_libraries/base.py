"""Базовый интерфейс провайдеров сетевых библиотек и реестр реализаций."""

from __future__ import annotations

import os
import threading
import urllib.error
import urllib.parse
import urllib.request
from abc import ABC, abstractmethod
from collections.abc import Callable, Sequence

from core.logger import get_logger
from core.online_libraries.credentials import OnlineLibraryCredentials
from core.online_libraries.models import (
    DEFAULT_FORMAT_PRIORITY,
    LibrarySourceConfig,
    RemoteBook,
    SyncResult,
)
from core.updater import _build_ssl_context, is_safe_http_url, safe_urlopen

logger = get_logger("online_libraries.base")

MAX_REMOTE_COVER_BYTES = 5 * 1024 * 1024
DEFAULT_REMOTE_COVER_TIMEOUT_SEC = 10.0


def _looks_like_image_bytes(raw: bytes, content_type: str = "") -> bool:
    if not raw or len(raw) < 12:
        return False
    if raw.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"GIF87a", b"GIF89a")):
        return True
    if raw.startswith(b"RIFF") and raw[8:12] == b"WEBP":
        return True
    return "image/" in str(content_type or "").lower()


class OnlineLibraryError(RuntimeError):
    """Базовая ошибка работы с сетевой библиотекой."""


class AuthRequiredError(OnlineLibraryError):
    """Требуется авторизация или сессия истекла."""


class DrmRestrictedError(OnlineLibraryError):
    """Книга защищена DRM или доступна только для онлайн-чтения."""


class ProviderNotFoundError(OnlineLibraryError):
    """Для указанного типа источника не зарегистрирован провайдер."""


class OnlineLibraryProvider(ABC):
    """Абстрактный провайдер сетевой библиотеки (Литрес, OPDS и будущие источники)."""

    provider_type: str = ""
    supports_lazy_formats: bool = False

    def __init__(
        self,
        source: LibrarySourceConfig,
        credentials: OnlineLibraryCredentials | None = None,
    ) -> None:
        self.source = source
        self.credentials = credentials or OnlineLibraryCredentials()
        self._dl_filenames_lock = threading.Lock()
        self._dl_filenames: dict[str, str] = {}

    def _record_download_filename(self, dest_path: str, filename: str) -> None:
        """Запоминает исходное имя файла от сервера для конкретной временной загрузки."""
        clean = str(filename or "").strip()
        if not dest_path or not clean:
            return
        key = os.path.abspath(dest_path)
        with self._dl_filenames_lock:
            self._dl_filenames[key] = clean

    def pop_download_filename(self, dest_path: str) -> str:
        """Извлекает и удаляет запомненное сервером исходное имя файла для dest_path."""
        if not dest_path:
            return ""
        key = os.path.abspath(dest_path)
        with self._dl_filenames_lock:
            return self._dl_filenames.pop(key, "")

    @abstractmethod
    def check_session(self) -> tuple[bool, str]:
        """Проверяет доступность источника и валидность текущей сессии/авторизации."""

    @abstractmethod
    def sync_catalog(
        self,
        progress_callback: Callable[[int, int, str], None] | None = None,
        cancel_event=None,
    ) -> tuple[list[RemoteBook], SyncResult]:
        """Загружает актуальный каталог книг источника."""

    @abstractmethod
    def download_book(
        self,
        book: RemoteBook,
        dest_path: str,
        *,
        preferred_formats: Sequence[str] | None = None,
        progress_callback: Callable[[int, int], None] | None = None,
        cancel_event=None,
    ) -> tuple[str, str]:
        """Скачивает книгу в dest_path и возвращает (итоговый_путь, скачанный_формат)."""

    def search_remote(self, query: str, *, limit: int = 100) -> list[RemoteBook]:
        """Опциональный удалённый поиск по каталогу провайдера (для OPDS и др.)."""
        return []

    def fetch_book_details(self, book: RemoteBook) -> RemoteBook | None:
        """Опциональная ленивая догрузка полной карточки книги (аннотация, жанры, серия)."""
        return None

    def fetch_cover_bytes(
        self,
        cover_url: str,
        *,
        headers: dict[str, str] | None = None,
        allowed_hosts: Sequence[str] | None = None,
        allow_private_ips: bool = False,
        timeout: float = DEFAULT_REMOTE_COVER_TIMEOUT_SEC,
    ) -> bytes | None:
        """Безопасно загружает байты обложки по URL с проверкой схемы, размера и сигнатуры изображения."""
        url = str(cover_url or "").strip()
        if not url or not is_safe_http_url(url, allow_relative=False, require_https=False):
            return None
        parsed = urllib.parse.urlsplit(url)
        is_https = parsed.scheme.lower() == "https"
        req_headers = {"Accept": "image/*,*/*;q=0.8"}
        if headers:
            req_headers.update(headers)
        req = urllib.request.Request(url, headers=req_headers, method="GET")
        ctx = _build_ssl_context() if is_https else None
        try:
            with safe_urlopen(
                req,
                timeout=max(2.0, float(timeout or DEFAULT_REMOTE_COVER_TIMEOUT_SEC)),
                context=ctx,
                require_https=is_https,
                allowed_hosts=tuple(allowed_hosts) if allowed_hosts else None,
                allow_private_ips=bool(allow_private_ips),
            ) as resp:
                ctype = str(resp.headers.get("Content-Type") or "")
                raw = resp.read(MAX_REMOTE_COVER_BYTES + 1)
        except (ValueError, urllib.error.HTTPError, urllib.error.URLError, OSError) as exc:
            logger.debug("Не удалось загрузить обложку %s: %s", url, exc)
            return None
        if len(raw) > MAX_REMOTE_COVER_BYTES:
            return None
        return raw if _looks_like_image_bytes(raw, ctype) else None

    def select_best_format(
        self,
        book: RemoteBook,
        preferred_formats: Sequence[str] | None = None,
    ) -> str | None:
        """Выбирает лучший доступный формат книги согласно приоритету пользователя."""
        if book.is_drm_only:
            return None
        available = [f.lower().lstrip(".") for f in (book.available_formats or ()) if f]
        if not available and book.download_urls:
            available = [k.lower().lstrip(".") for k in book.download_urls if k]
        if not available:
            return None
        priority = tuple(
            str(f or "").strip().lower().lstrip(".")
            for f in (preferred_formats or self.source.format_priority or DEFAULT_FORMAT_PRIORITY)
            if str(f or "").strip()
        )
        if not priority:
            priority = DEFAULT_FORMAT_PRIORITY
        avail_set = set(available)
        for norm in priority:
            if norm in avail_set:
                return norm
        if priority == DEFAULT_FORMAT_PRIORITY:
            return available[0]
        return None


_PROVIDER_REGISTRY: dict[str, type[OnlineLibraryProvider]] = {}


def register_provider(provider_cls: type[OnlineLibraryProvider]) -> type[OnlineLibraryProvider]:
    """Регистрирует класс провайдера по его provider_type."""
    ptype = str(getattr(provider_cls, "provider_type", "") or "").strip().lower()
    if not ptype:
        raise ValueError("Provider class must define a non-empty provider_type")
    _PROVIDER_REGISTRY[ptype] = provider_cls
    return provider_cls


def get_provider_class(provider_type: str) -> type[OnlineLibraryProvider]:
    """Возвращает зарегистрированный класс провайдера или поднимает ProviderNotFoundError."""
    ptype = str(provider_type or "").strip().lower()
    cls = _PROVIDER_REGISTRY.get(ptype)
    if cls is None:
        raise ProviderNotFoundError(f"No provider registered for type: {ptype!r}")
    return cls


def list_registered_providers() -> tuple[str, ...]:
    """Возвращает кортеж зарегистрированных типов провайдеров."""
    return tuple(sorted(_PROVIDER_REGISTRY.keys()))


def create_provider(
    source: LibrarySourceConfig,
    credentials: OnlineLibraryCredentials | None = None,
) -> OnlineLibraryProvider:
    """Создаёт экземпляр провайдера для переданной конфигурации источника."""
    cls = get_provider_class(source.provider_type)
    return cls(source=source, credentials=credentials)
