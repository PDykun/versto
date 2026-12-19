"""Изолированный контекст плагина (PluginContext): безопасный HTTP, keyring-секреты, настройки и регистрация."""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from typing import Any

from core.config import _load_secret_secure, _save_secret_secure
from core.logger import get_logger
from core.metadata_providers import MetadataProvider, register_metadata_provider
from core.online_libraries.base import OnlineLibraryProvider, register_provider
from core.online_libraries.models import strip_secret_fields
from core.plugins.manifest import (
    CAPABILITY_CATALOG,
    CAPABILITY_METADATA,
    PERMISSION_NETWORK,
    PERMISSION_PRIVATE_NETWORK,
    PERMISSION_SECRETS,
    PLUGIN_API_VERSION,
    PluginManifest,
)
from core.updater import (
    _build_ssl_context,
    is_allowed_update_host,
    is_safe_http_url,
    safe_urlopen,
)
from core.version import __version__ as APP_VERSION

DEFAULT_PLUGIN_HTTP_TIMEOUT_SEC = 15.0
DEFAULT_PLUGIN_MAX_RESPONSE_BYTES = 8 * 1024 * 1024
_SECRET_KEY_RE = re.compile(r"^[a-z0-9_]{1,40}$")
_UNSAFE_HEADER_CHARS = frozenset("\r\n\x00")


class PluginPermissionError(PermissionError):
    """Плагин попытался выполнить действие без соответствующего разрешения в plugin.json."""


def make_plugin_secret_account(plugin_id: str, key: str) -> str:
    """Формирует валидный идентификатор аккаунта keyring вида plugin_<plugin_id>_<key>."""
    pid = str(plugin_id or "").strip().lower()
    clean_key = str(key or "").strip().lower()
    if not _SECRET_KEY_RE.fullmatch(clean_key):
        raise ValueError(f"Некорректное имя ключа секрета плагина: {key!r} (допустимы [a-z0-9_], 1..40 символов)")
    return f"plugin_{pid}_{clean_key}"


class PluginContext:
    """Публичный фасад, передаваемый плагину в register(ctx) и при создании провайдеров."""

    def __init__(
        self,
        manifest: PluginManifest,
        *,
        data_dir: str,
        app_settings: dict[str, Any] | None = None,
        secret_saver: Callable[[str, str], bool] | None = None,
        secret_loader: Callable[[str], str | None] | None = None,
        on_register_catalog: Callable[[str], None] | None = None,
        on_register_metadata: Callable[[str], None] | None = None,
    ) -> None:
        self._manifest = manifest
        self.plugin_id = manifest.plugin_id
        self.plugin_dir = manifest.plugin_dir
        self._data_dir = os.path.abspath(data_dir)
        self.versto_version = APP_VERSION
        self.api_version = PLUGIN_API_VERSION
        self.capabilities = frozenset(manifest.capabilities)
        self.permissions = frozenset(manifest.permissions)
        self.allowed_hosts = tuple(manifest.allowed_hosts)
        self.logger = get_logger(f"plugins.{manifest.plugin_id}")
        self._app_settings = app_settings
        self._secret_saver = secret_saver or _save_secret_secure
        self._secret_loader = secret_loader or _load_secret_secure
        self._on_register_catalog = on_register_catalog
        self._on_register_metadata = on_register_metadata

    @property
    def data_dir(self) -> str:
        """Возвращает изолированную папку данных плагина, создавая её при первом обращении."""
        os.makedirs(self._data_dir, exist_ok=True)
        return self._data_dir

    # --- Регистрация провайдеров ---

    def register_catalog_provider(self, provider_cls: type[OnlineLibraryProvider]) -> None:
        """Регистрирует внешний провайдер каталога (требует capability 'catalog' и префикс plugin_*)."""
        if CAPABILITY_CATALOG not in self.capabilities:
            raise PluginPermissionError(
                f"Плагин '{self.plugin_id}' не объявил capability '{CAPABILITY_CATALOG}' в plugin.json"
            )
        register_provider(provider_cls, is_builtin=False, plugin_id=self.plugin_id)
        ptype = str(getattr(provider_cls, "provider_type", "") or "").strip().lower()
        if self._on_register_catalog is not None:
            self._on_register_catalog(ptype)

    def register_metadata_provider(self, provider_cls: type[MetadataProvider]) -> None:
        """Регистрирует внешний провайдер метаданных (требует capability 'metadata' и префикс plugin_*)."""
        if CAPABILITY_METADATA not in self.capabilities:
            raise PluginPermissionError(
                f"Плагин '{self.plugin_id}' не объявил capability '{CAPABILITY_METADATA}' в plugin.json"
            )
        desc = register_metadata_provider(provider_cls, is_builtin=False)
        if self._on_register_metadata is not None:
            self._on_register_metadata(desc.provider_id)

    # --- Несекретные настройки плагина ---

    def get_all_settings(self) -> dict[str, Any]:
        """Возвращает копию несекретных настроек плагина из app_settings['plugin_settings']."""
        if not isinstance(self._app_settings, dict):
            return {}
        all_ps = self._app_settings.get("plugin_settings")
        if not isinstance(all_ps, dict):
            return {}
        raw = all_ps.get(self.plugin_id)
        if not isinstance(raw, dict):
            return {}
        return strip_secret_fields(dict(raw))

    def get_setting(self, key: str, default: Any = None) -> Any:
        """Возвращает значение несекретной настройки плагина по ключу."""
        return self.get_all_settings().get(str(key), default)

    # --- Защищённые секреты (keyring) ---

    def _require_secrets_permission(self) -> None:
        if PERMISSION_SECRETS not in self.permissions:
            raise PluginPermissionError(
                f"Плагин '{self.plugin_id}' не объявил разрешение '{PERMISSION_SECRETS}' в plugin.json"
            )

    def save_secret(self, key: str, value: str) -> bool:
        """Сохраняет секрет плагина в системный keyring (никогда не пишется в JSON)."""
        self._require_secrets_permission()
        account = make_plugin_secret_account(self.plugin_id, key)
        return bool(self._secret_saver(account, str(value or "")))

    def load_secret(self, key: str) -> str:
        """Загружает секрет плагина из системного keyring."""
        self._require_secrets_permission()
        account = make_plugin_secret_account(self.plugin_id, key)
        val = self._secret_loader(account)
        return str(val) if val else ""

    def delete_secret(self, key: str) -> bool:
        """Удаляет секрет плагина из системного keyring."""
        self._require_secrets_permission()
        account = make_plugin_secret_account(self.plugin_id, key)
        return bool(self._secret_saver(account, ""))

    # --- Безопасные HTTP-запросы (safe_urlopen + SSRF + allowed_hosts) ---

    def http_request(
        self,
        url: str,
        *,
        method: str = "GET",
        data: bytes | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float = DEFAULT_PLUGIN_HTTP_TIMEOUT_SEC,
        max_bytes: int = DEFAULT_PLUGIN_MAX_RESPONSE_BYTES,
        require_https: bool = True,
        allow_private_ips: bool = False,
    ) -> tuple[int, dict[str, str], bytes]:
        """Выполняет безопасный HTTP-запрос через safe_urlopen с проверкой разрешений и allowed_hosts."""
        if PERMISSION_NETWORK not in self.permissions:
            raise PluginPermissionError(
                f"Плагин '{self.plugin_id}' не объявил разрешение '{PERMISSION_NETWORK}' в plugin.json"
            )
        if allow_private_ips and PERMISSION_PRIVATE_NETWORK not in self.permissions:
            raise PluginPermissionError(
                f"Плагин '{self.plugin_id}' не объявил разрешение '{PERMISSION_PRIVATE_NETWORK}' в plugin.json"
            )

        clean_url = str(url or "").strip()
        if not is_safe_http_url(clean_url, allow_relative=False, require_https=require_https):
            raise ValueError(f"Небезопасный URL запроса плагина: {clean_url!r}")

        eff_hosts = self.allowed_hosts or None
        if eff_hosts is not None and not is_allowed_update_host(clean_url, eff_hosts):
            raise PluginPermissionError(
                f"Хост URL {clean_url!r} не входит в allowed_hosts плагина '{self.plugin_id}'"
            )

        req_headers: dict[str, str] = {
            "User-Agent": f"Versto/{self.versto_version} (Plugin/{self.plugin_id})",
        }
        if headers:
            for hk, hv in headers.items():
                sk = str(hk or "").strip()
                sv = str(hv or "").strip()
                if not sk or any(ch in sk or ch in sv for ch in _UNSAFE_HEADER_CHARS):
                    continue
                req_headers[sk] = sv

        clean_method = str(method or "GET").strip().upper()
        req = urllib.request.Request(clean_url, data=data, headers=req_headers, method=clean_method)
        parsed = urllib.parse.urlsplit(clean_url)
        ctx = _build_ssl_context() if parsed.scheme.lower() == "https" else None
        cap = max(1024, int(max_bytes or DEFAULT_PLUGIN_MAX_RESPONSE_BYTES))
        eff_timeout = max(1.0, min(120.0, float(timeout or DEFAULT_PLUGIN_HTTP_TIMEOUT_SEC)))

        with safe_urlopen(
            req,
            timeout=eff_timeout,
            context=ctx,
            require_https=require_https,
            allowed_hosts=eff_hosts,
            allow_private_ips=bool(allow_private_ips),
        ) as resp:
            status = int(getattr(resp, "status", 200) or 200)
            resp_headers = {str(k).lower(): str(v) for k, v in resp.headers.items()} if resp.headers else {}
            raw = resp.read(cap + 1)

        if len(raw) > cap:
            raise ValueError(f"Ответ сервера превышает допустимый размер ({cap} байт)")
        return status, resp_headers, raw

    def http_get_bytes(
        self,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        timeout: float = DEFAULT_PLUGIN_HTTP_TIMEOUT_SEC,
        max_bytes: int = DEFAULT_PLUGIN_MAX_RESPONSE_BYTES,
        require_https: bool = True,
        allow_private_ips: bool = False,
    ) -> bytes:
        """Безопасно скачивает байты по URL."""
        _status, _hdrs, raw = self.http_request(
            url,
            method="GET",
            headers=headers,
            timeout=timeout,
            max_bytes=max_bytes,
            require_https=require_https,
            allow_private_ips=allow_private_ips,
        )
        return raw

    def http_get_json(
        self,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        timeout: float = DEFAULT_PLUGIN_HTTP_TIMEOUT_SEC,
        max_bytes: int = DEFAULT_PLUGIN_MAX_RESPONSE_BYTES,
        require_https: bool = True,
        allow_private_ips: bool = False,
    ) -> Any:
        """Безопасно загружает и разбирает JSON по URL."""
        merged = {"Accept": "application/json"}
        if headers:
            merged.update(headers)
        raw = self.http_get_bytes(
            url,
            headers=merged,
            timeout=timeout,
            max_bytes=max_bytes,
            require_https=require_https,
            allow_private_ips=allow_private_ips,
        )
        return json.loads(raw.decode("utf-8"))
