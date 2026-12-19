"""Разбор, валидация и обнаружение манифестов локальных плагинов (plugin.json)."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass

from core.fs_utils import ensure_within_dir
from core.updater import is_safe_http_url, is_version_below
from core.version import __version__ as APP_VERSION

PLUGIN_API_VERSION = 1
PLUGIN_MANIFEST_FILENAME = "plugin.json"
MAX_MANIFEST_BYTES = 64 * 1024  # 64 КБ
PLUGIN_ID_RE = re.compile(r"^[a-z0-9_]{2,40}$")
_HOST_RE = re.compile(r"^[a-z0-9.-]{1,253}$")

CAPABILITY_CATALOG = "catalog"
CAPABILITY_METADATA = "metadata"
VALID_PLUGIN_CAPABILITIES = frozenset({CAPABILITY_CATALOG, CAPABILITY_METADATA})

PERMISSION_NETWORK = "network"
PERMISSION_PRIVATE_NETWORK = "private_network"
PERMISSION_SECRETS = "secrets"
VALID_PLUGIN_PERMISSIONS = frozenset(
    {PERMISSION_NETWORK, PERMISSION_PRIVATE_NETWORK, PERMISSION_SECRETS}
)


class PluginManifestError(ValueError):
    """Ошибка разбора или валидации манифеста plugin.json."""


class PluginIncompatibleError(PluginManifestError):
    """Плагин требует другую версию API или более новую версию Versto."""


@dataclass(frozen=True)
class PluginManifest:
    """Валидированный манифест локального плагина Versto."""

    plugin_id: str
    name: str
    version: str
    api_version: int
    entry: str
    capabilities: tuple[str, ...]
    permissions: tuple[str, ...] = ()
    allowed_hosts: tuple[str, ...] = ()
    author: str = ""
    description: str = ""
    homepage: str = ""
    min_versto_version: str = ""
    plugin_dir: str = ""

    @property
    def entry_path(self) -> str:
        if not self.plugin_dir:
            return self.entry
        return os.path.abspath(os.path.join(self.plugin_dir, self.entry))


def _normalize_entry_path(raw_entry: str, plugin_dir: str) -> str:
    entry = str(raw_entry or "").strip().replace("\\", "/")
    if not entry:
        raise PluginManifestError("Поле 'entry' в plugin.json не должно быть пустым")
    if entry.startswith("/") or os.path.isabs(entry):
        raise PluginManifestError("Поле 'entry' должно быть относительным путём внутри папки плагина")
    parts = [p for p in entry.split("/") if p]
    if any(p in (".", "..") for p in parts):
        raise PluginManifestError("Поле 'entry' не должно содержать '.' или '..'")
    if not entry.lower().endswith(".py"):
        raise PluginManifestError("Поле 'entry' должно указывать на Python-файл (.py)")

    norm_dir = os.path.abspath(plugin_dir)
    real_dir = os.path.realpath(norm_dir)
    candidate = os.path.abspath(os.path.join(norm_dir, *parts))
    try:
        ensure_within_dir(norm_dir, candidate)
    except ValueError as exc:
        raise PluginManifestError("Файл 'entry' выходит за пределы папки плагина") from exc

    if not os.path.isfile(candidate):
        raise PluginManifestError(f"Файл точки входа '{entry}' не найден")
    if os.path.islink(candidate):
        raise PluginManifestError("Символические ссылки не допускаются для 'entry'")
    real_candidate = os.path.realpath(candidate)
    try:
        ensure_within_dir(real_dir, real_candidate)
    except ValueError as exc:
        raise PluginManifestError("Реальный путь 'entry' выходит за пределы папки плагина") from exc
    return "/".join(parts)


def parse_plugin_manifest(
    manifest_path: str,
    *,
    current_app_version: str = APP_VERSION,
) -> PluginManifest:
    """Читает и строго валидирует файл plugin.json."""
    if not manifest_path or not os.path.isfile(manifest_path):
        raise PluginManifestError(f"Манифест плагина не найден: {manifest_path}")
    if os.path.islink(manifest_path):
        raise PluginManifestError("Символические ссылки не допускаются для plugin.json")

    size = os.path.getsize(manifest_path)
    if size > MAX_MANIFEST_BYTES:
        raise PluginManifestError(f"Размер plugin.json превышает лимит ({MAX_MANIFEST_BYTES} байт)")

    try:
        with open(manifest_path, encoding="utf-8-sig") as fh:
            data = json.load(fh)
    except Exception as exc:
        raise PluginManifestError(f"Некорректный JSON в plugin.json: {exc}") from exc

    if not isinstance(data, dict):
        raise PluginManifestError("Корневой элемент plugin.json должен быть JSON-объектом")

    raw_id = str(data.get("id") or "").strip().lower()
    if not PLUGIN_ID_RE.fullmatch(raw_id):
        raise PluginManifestError(
            f"Некорректный id плагина {raw_id!r}: допускаются [a-z0-9_] длиной от 2 до 40 символов"
        )

    name = str(data.get("name") or "").strip()
    if not name or len(name) > 80:
        raise PluginManifestError("Поле 'name' обязательно (1..80 символов)")

    version = str(data.get("version") or "").strip()
    if not version or len(version) > 32:
        raise PluginManifestError("Поле 'version' обязательно (1..32 символа)")

    raw_api = data.get("api_version")
    if isinstance(raw_api, bool) or not isinstance(raw_api, int):
        raise PluginManifestError("Поле 'api_version' должно быть целым числом")
    if raw_api != PLUGIN_API_VERSION:
        raise PluginIncompatibleError(
            f"Несовместимая версия API плагина: требуется {raw_api}, поддерживается {PLUGIN_API_VERSION}"
        )

    min_ver = str(data.get("min_versto_version") or "").strip()
    if min_ver and is_version_below(current_app_version, min_ver):
        raise PluginIncompatibleError(
            f"Плагин требует Versto >= {min_ver} (текущая версия: {current_app_version})"
        )

    raw_caps = data.get("capabilities")
    if not isinstance(raw_caps, list) or not raw_caps:
        raise PluginManifestError("Поле 'capabilities' должно быть непустым списком ('catalog', 'metadata')")
    caps: list[str] = []
    for cap in raw_caps:
        norm_cap = str(cap or "").strip().lower()
        if norm_cap not in VALID_PLUGIN_CAPABILITIES:
            raise PluginManifestError(f"Неподдерживаемая возможность (capability): {cap!r}")
        if norm_cap not in caps:
            caps.append(norm_cap)

    raw_perms = data.get("permissions", [])
    if not isinstance(raw_perms, list):
        raise PluginManifestError("Поле 'permissions' должно быть списком")
    perms: list[str] = []
    for perm in raw_perms:
        norm_perm = str(perm or "").strip().lower()
        if norm_perm not in VALID_PLUGIN_PERMISSIONS:
            raise PluginManifestError(f"Неподдерживаемое разрешение (permission): {perm!r}")
        if norm_perm not in perms:
            perms.append(norm_perm)

    raw_hosts = data.get("allowed_hosts", [])
    if not isinstance(raw_hosts, list):
        raise PluginManifestError("Поле 'allowed_hosts' должно быть списком доменов")
    hosts: list[str] = []
    for host in raw_hosts:
        clean_host = str(host or "").strip().lower().rstrip(".")
        if not clean_host or not _HOST_RE.fullmatch(clean_host):
            raise PluginManifestError(f"Некорректный домен в allowed_hosts: {host!r}")
        if clean_host not in hosts:
            hosts.append(clean_host)

    homepage = str(data.get("homepage") or "").strip()
    if homepage and not is_safe_http_url(homepage, allow_relative=False, require_https=False):
        raise PluginManifestError(f"Небезопасный URL в поле 'homepage': {homepage!r}")

    plugin_dir = os.path.abspath(os.path.dirname(os.path.abspath(manifest_path)))
    entry = _normalize_entry_path(str(data.get("entry") or ""), plugin_dir)

    return PluginManifest(
        plugin_id=raw_id,
        name=name,
        version=version,
        api_version=raw_api,
        entry=entry,
        capabilities=tuple(caps),
        permissions=tuple(perms),
        allowed_hosts=tuple(hosts),
        author=str(data.get("author") or "").strip()[:120],
        description=str(data.get("description") or "").strip()[:500],
        homepage=homepage,
        min_versto_version=min_ver,
        plugin_dir=plugin_dir,
    )


def discover_plugin_manifests(
    plugins_dir: str,
    *,
    current_app_version: str = APP_VERSION,
) -> tuple[list[PluginManifest], list[tuple[str, str, bool]]]:
    """Сканирует подпапки plugins_dir и возвращает (валидные_манифесты, ошибки[(folder_name, message, is_incompatible)])."""
    manifests: list[PluginManifest] = []
    errors: list[tuple[str, str, bool]] = []
    if not plugins_dir or not os.path.isdir(plugins_dir):
        return manifests, errors

    seen_ids: set[str] = set()
    for entry_name in sorted(os.listdir(plugins_dir)):
        if not entry_name or entry_name.startswith(".") or entry_name == "__pycache__":
            continue
        sub_dir = os.path.join(plugins_dir, entry_name)
        if os.path.islink(sub_dir) or not os.path.isdir(sub_dir):
            continue
        manifest_path = os.path.join(sub_dir, PLUGIN_MANIFEST_FILENAME)
        if not os.path.exists(manifest_path):
            continue
        try:
            manifest = parse_plugin_manifest(manifest_path, current_app_version=current_app_version)
        except PluginIncompatibleError as exc:
            errors.append((entry_name, str(exc), True))
            continue
        except PluginManifestError as exc:
            errors.append((entry_name, str(exc), False))
            continue
        if manifest.plugin_id in seen_ids:
            errors.append((entry_name, f"Дублирующийся id плагина: {manifest.plugin_id!r}", False))
            continue
        seen_ids.add(manifest.plugin_id)
        manifests.append(manifest)
    return manifests, errors
