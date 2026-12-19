"""Базовый интерфейс провайдеров сетевых библиотек и потокобезопасный реестр реализаций."""

from __future__ import annotations

import inspect
import os
import threading
import urllib.error
import urllib.parse
import urllib.request
from abc import ABC, abstractmethod
from collections.abc import Callable, Sequence
from typing import Any

from core.logger import get_logger
from core.online_libraries.credentials import OnlineLibraryCredentials
from core.online_libraries.models import (
    AUTH_NONE,
    DEFAULT_FORMAT_PRIORITY,
    VALID_PROVIDER_TYPES,
    LibraryProviderDescriptor,
    LibrarySourceConfig,
    ProviderConfigField,
    RemoteBook,
    SyncResult,
    is_plugin_provider_type,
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
    """Абстрактный провайдер сетевой библиотеки (Литрес, OPDS и внешние плагины)."""

    provider_type: str = ""
    display_name: str = ""
    default_url: str = ""
    supported_auth_types: tuple[str, ...] = (AUTH_NONE,)
    supports_url: bool = True
    supports_private_ips: bool = False
    supports_remote_search: bool = False
    supports_lazy_formats: bool = False
    config_fields: tuple[ProviderConfigField, ...] = ()

    def __init__(
        self,
        source: LibrarySourceConfig,
        credentials: OnlineLibraryCredentials | None = None,
        *,
        plugin_context: Any = None,
    ) -> None:
        self.source = source
        self.credentials = credentials or OnlineLibraryCredentials()
        self.plugin_context = plugin_context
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


_PROVIDER_REGISTRY_LOCK = threading.RLock()
_PROVIDER_REGISTRY: dict[str, type[OnlineLibraryProvider]] = {}
_PROVIDER_DESCRIPTORS: dict[str, LibraryProviderDescriptor] = {}


def _build_descriptor_for_provider(
    provider_cls: type[OnlineLibraryProvider],
    ptype: str,
    *,
    is_builtin: bool,
    plugin_id: str = "",
) -> LibraryProviderDescriptor:
    display = str(getattr(provider_cls, "display_name", "") or ptype).strip()
    auth_types = tuple(getattr(provider_cls, "supported_auth_types", (AUTH_NONE,)) or (AUTH_NONE,))
    cfg_fields = tuple(getattr(provider_cls, "config_fields", ()) or ())
    return LibraryProviderDescriptor(
        provider_type=ptype,
        display_name=display,
        is_builtin=bool(is_builtin),
        default_url=str(getattr(provider_cls, "default_url", "") or "").strip(),
        supported_auth_types=auth_types,
        supports_url=bool(getattr(provider_cls, "supports_url", True)),
        supports_private_ips=bool(getattr(provider_cls, "supports_private_ips", False)),
        supports_remote_search=bool(getattr(provider_cls, "supports_remote_search", False)),
        supports_lazy_formats=bool(getattr(provider_cls, "supports_lazy_formats", False)),
        config_fields=cfg_fields,
        plugin_id=str(plugin_id or "").strip(),
    )


def register_provider(
    provider_cls: type[OnlineLibraryProvider],
    *,
    is_builtin: bool | None = None,
    descriptor: LibraryProviderDescriptor | None = None,
    plugin_id: str = "",
) -> type[OnlineLibraryProvider]:
    """Регистрирует класс провайдера по его provider_type в потокобезопасном реестре."""
    if not (isinstance(provider_cls, type) and issubclass(provider_cls, OnlineLibraryProvider)):
        raise TypeError("provider_cls must be a subclass of OnlineLibraryProvider")
    ptype = str(getattr(provider_cls, "provider_type", "") or "").strip().lower()
    if not ptype:
        raise ValueError("Provider class must define a non-empty provider_type")
    if is_builtin is False and not is_plugin_provider_type(ptype):
        raise ValueError(
            f"External catalog provider_type must match plugin_[a-z0-9_]{{2,40}}, got: {ptype!r}"
        )
    resolved_builtin = (ptype in VALID_PROVIDER_TYPES) if is_builtin is None else bool(is_builtin)

    with _PROVIDER_REGISTRY_LOCK:
        existing = _PROVIDER_DESCRIPTORS.get(ptype)
        if existing is not None and existing.is_builtin and not resolved_builtin:
            raise ValueError(f"Cannot override built-in catalog provider: {ptype!r}")
        desc = descriptor or _build_descriptor_for_provider(
            provider_cls,
            ptype,
            is_builtin=resolved_builtin,
            plugin_id=plugin_id,
        )
        _PROVIDER_REGISTRY[ptype] = provider_cls
        _PROVIDER_DESCRIPTORS[ptype] = desc
    return provider_cls


def unregister_provider(provider_type: str) -> bool:
    """Удаляет внешний (не встроенный) провайдер каталога из реестра."""
    ptype = str(provider_type or "").strip().lower()
    with _PROVIDER_REGISTRY_LOCK:
        desc = _PROVIDER_DESCRIPTORS.get(ptype)
        if desc is None:
            return False
        if desc.is_builtin:
            raise ValueError(f"Cannot unregister built-in catalog provider: {ptype!r}")
        _PROVIDER_REGISTRY.pop(ptype, None)
        _PROVIDER_DESCRIPTORS.pop(ptype, None)
        return True


def get_provider_class(provider_type: str) -> type[OnlineLibraryProvider]:
    """Возвращает зарегистрированный класс провайдера или поднимает ProviderNotFoundError."""
    ptype = str(provider_type or "").strip().lower()
    with _PROVIDER_REGISTRY_LOCK:
        cls = _PROVIDER_REGISTRY.get(ptype)
    if cls is None:
        raise ProviderNotFoundError(f"No provider registered for type: {ptype!r}")
    return cls


def get_provider_descriptor(provider_type: str) -> LibraryProviderDescriptor | None:
    """Возвращает дескриптор зарегистрированного провайдера каталога или None."""
    ptype = str(provider_type or "").strip().lower()
    with _PROVIDER_REGISTRY_LOCK:
        return _PROVIDER_DESCRIPTORS.get(ptype)


def list_registered_providers(*, include_plugins: bool = True) -> tuple[str, ...]:
    """Возвращает отсортированный кортеж зарегистрированных типов провайдеров."""
    with _PROVIDER_REGISTRY_LOCK:
        if include_plugins:
            return tuple(sorted(_PROVIDER_REGISTRY.keys()))
        return tuple(
            sorted(
                ptype
                for ptype, desc in _PROVIDER_DESCRIPTORS.items()
                if desc.is_builtin
            )
        )


def list_provider_descriptors(*, include_plugins: bool = True) -> list[LibraryProviderDescriptor]:
    """Возвращает список дескрипторов зарегистрированных провайдеров каталога."""
    with _PROVIDER_REGISTRY_LOCK:
        descs = list(_PROVIDER_DESCRIPTORS.values())
    if not include_plugins:
        descs = [d for d in descs if d.is_builtin]
    return descs


def _init_accepts_plugin_context(cls: type[OnlineLibraryProvider]) -> bool:
    try:
        sig = inspect.signature(cls.__init__)
    except (TypeError, ValueError):
        return False
    for name, param in sig.parameters.items():
        if name == "plugin_context" or param.kind == inspect.Parameter.VAR_KEYWORD:
            return True
    return False


def create_provider(
    source: LibrarySourceConfig,
    credentials: OnlineLibraryCredentials | None = None,
    *,
    plugin_context: Any = None,
) -> OnlineLibraryProvider:
    """Создаёт экземпляр провайдера для переданной конфигурации источника."""
    cls = get_provider_class(source.provider_type)
    resolved_ctx = plugin_context
    if resolved_ctx is None and is_plugin_provider_type(source.provider_type):
        try:
            from core.plugins.manager import get_plugin_manager

            mgr = get_plugin_manager()
            if mgr is not None:
                resolved_ctx = mgr.get_context_for_catalog_provider(source.provider_type)
        except Exception as exc:
            logger.debug("Не удалось получить PluginContext для %s: %s", source.provider_type, exc)
    if resolved_ctx is not None and _init_accepts_plugin_context(cls):
        return cls(source=source, credentials=credentials, plugin_context=resolved_ctx)
    inst = cls(source=source, credentials=credentials)
    if resolved_ctx is not None:
        inst.plugin_context = resolved_ctx
    return inst
