"""Безопасный загрузчик и менеджер жизненного цикла локальных плагинов Versto."""

from __future__ import annotations

import hashlib
import importlib.util
import os
import shutil
import sys
import tempfile
import threading
import zipfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from core.fs_utils import ensure_within_dir
from core.logger import get_logger
from core.metadata_providers import unregister_metadata_provider
from core.online_libraries.base import unregister_provider
from core.plugins.context import PluginContext
from core.plugins.manifest import (
    PLUGIN_MANIFEST_FILENAME,
    PluginManifest,
    PluginManifestError,
    discover_plugin_manifests,
    parse_plugin_manifest,
)
from core.zip_security import (
    ZipReadBudget,
    is_zip_symlink,
    normalize_safe_zip_path,
    read_zip_entry_streaming,
    validate_zip_entries_count,
)

logger = get_logger("plugins.manager")

PLUGIN_STATUS_LOADED = "loaded"
PLUGIN_STATUS_DISABLED = "disabled"
PLUGIN_STATUS_ERROR = "error"
PLUGIN_STATUS_INCOMPATIBLE = "incompatible"

MAX_PLUGIN_ZIP_TOTAL_BYTES = 20 * 1024 * 1024  # 20 МБ
MAX_PLUGIN_ZIP_ENTRY_BYTES = 5 * 1024 * 1024  # 5 МБ


def _compute_plugin_hash(manifest: PluginManifest) -> str:
    """Вычисляет детерминированный SHA-256 дайджест plugin.json и entry-point файла плагина."""
    h = hashlib.sha256()
    manifest_path = os.path.join(manifest.plugin_dir, PLUGIN_MANIFEST_FILENAME)
    for label, fp in ((PLUGIN_MANIFEST_FILENAME, manifest_path), ("entry", manifest.entry_path)):
        try:
            with open(fp, "rb") as fh:
                data = fh.read()
        except OSError:
            return ""
        h.update(label.encode("utf-8"))
        h.update(b"\0")
        h.update(str(len(data)).encode("ascii"))
        h.update(b"\0")
        h.update(data)
        h.update(b"\0")
    return h.hexdigest()


@dataclass(frozen=True)
class PluginRecord:
    """Снимок состояния обнаруженного или загруженного локального плагина."""

    plugin_id: str
    manifest: PluginManifest | None
    plugin_dir: str
    enabled: bool
    status: str
    error: str = ""
    catalog_providers: tuple[str, ...] = ()
    metadata_providers: tuple[str, ...] = ()


class PluginManager:
    """Управляет обнаружением, безопасной загрузкой, выгрузкой и установкой локальных плагинов."""

    def __init__(
        self,
        plugins_dir: str,
        *,
        data_root_dir: str = "",
        app_settings: dict[str, Any] | None = None,
        secret_saver: Callable[[str, str], bool] | None = None,
        secret_loader: Callable[[str], str | None] | None = None,
    ) -> None:
        self.plugins_dir = os.path.abspath(os.path.expanduser(plugins_dir))
        self.data_root_dir = (
            os.path.abspath(os.path.expanduser(data_root_dir))
            if data_root_dir
            else os.path.join(os.path.dirname(self.plugins_dir), "plugin_data")
        )
        self._app_settings = app_settings
        self._secret_saver = secret_saver
        self._secret_loader = secret_loader
        self._lock = threading.RLock()
        self._records: dict[str, PluginRecord] = {}
        self._contexts: dict[str, PluginContext] = {}
        self._modules: dict[str, Any] = {}
        self._module_names: dict[str, str] = {}

    def _get_disabled_set(self, enabled_map: Mapping[str, bool] | None = None) -> set[str]:
        disabled: set[str] = set()
        if isinstance(self._app_settings, dict):
            raw = self._app_settings.get("plugins_disabled")
            if isinstance(raw, (list, tuple, set)):
                disabled.update(str(p or "").strip().lower() for p in raw if str(p or "").strip())
        if enabled_map is not None:
            for pid, flag in enabled_map.items():
                norm = str(pid or "").strip().lower()
                if not norm:
                    continue
                if flag:
                    disabled.discard(norm)
                else:
                    disabled.add(norm)
        return disabled

    def _get_approved_set(self, enabled_map: Mapping[str, bool] | None = None) -> set[str]:
        approved: set[str] = set()
        if isinstance(self._app_settings, dict):
            raw = self._app_settings.get("plugins_approved")
            if isinstance(raw, (list, tuple, set)):
                approved.update(str(p or "").strip().lower() for p in raw if str(p or "").strip())
        if enabled_map is not None:
            for pid, flag in enabled_map.items():
                norm = str(pid or "").strip().lower()
                if norm and flag:
                    approved.add(norm)
        return approved

    def _get_approved_hashes(self) -> dict[str, str]:
        hashes: dict[str, str] = {}
        if isinstance(self._app_settings, dict):
            raw = self._app_settings.get("plugins_approved_hashes")
            if isinstance(raw, Mapping):
                for pid, digest in raw.items():
                    norm_pid = str(pid or "").strip().lower()
                    norm_hash = str(digest or "").strip().lower()
                    if norm_pid and norm_hash:
                        hashes[norm_pid] = norm_hash
        return hashes

    def _is_globally_enabled(self) -> bool:
        if not isinstance(self._app_settings, dict):
            return False
        raw = str(self._app_settings.get("plugins_enabled", "false")).strip().lower()
        return raw in ("true", "1", "yes")

    def discover_and_load(
        self,
        *,
        enabled_map: Mapping[str, bool] | None = None,
    ) -> list[PluginRecord]:
        """Пересканирует папку плагинов и загружает все явно разрешённые (opt-in) валидные плагины."""
        with self._lock:
            self.unload_all()
            self._records.clear()

            manifests, manifest_errors = discover_plugin_manifests(self.plugins_dir)
            for folder_name, err_msg, is_incompat in manifest_errors:
                rec_key = f"__invalid__:{folder_name}"
                self._records[rec_key] = PluginRecord(
                    plugin_id=folder_name,
                    manifest=None,
                    plugin_dir=os.path.join(self.plugins_dir, folder_name),
                    enabled=False,
                    status=PLUGIN_STATUS_INCOMPATIBLE if is_incompat else PLUGIN_STATUS_ERROR,
                    error=err_msg,
                )

            globally_on = self._is_globally_enabled()
            disabled_ids = self._get_disabled_set(enabled_map)
            require_approval = isinstance(self._app_settings, dict)
            approved_ids = self._get_approved_set(enabled_map) if require_approval else set()
            approved_hashes = self._get_approved_hashes() if require_approval else {}

            for manifest in manifests:
                is_approved = (not require_approval) or (manifest.plugin_id in approved_ids)
                is_enabled = globally_on and is_approved and (manifest.plugin_id not in disabled_ids)
                if not is_enabled:
                    self._records[manifest.plugin_id] = PluginRecord(
                        plugin_id=manifest.plugin_id,
                        manifest=manifest,
                        plugin_dir=manifest.plugin_dir,
                        enabled=False,
                        status=PLUGIN_STATUS_DISABLED,
                    )
                    continue
                if require_approval and manifest.plugin_id in approved_ids:
                    current_hash = _compute_plugin_hash(manifest)
                    pinned_hash = approved_hashes.get(manifest.plugin_id, "")
                    if pinned_hash and current_hash != pinned_hash:
                        logger.warning(
                            "Плагин '%s' не загружен: SHA-256 изменился после одобрения",
                            manifest.plugin_id,
                        )
                        self._records[manifest.plugin_id] = PluginRecord(
                            plugin_id=manifest.plugin_id,
                            manifest=manifest,
                            plugin_dir=manifest.plugin_dir,
                            enabled=False,
                            status=PLUGIN_STATUS_ERROR,
                            error="Контрольная сумма плагина изменилась после одобрения — требуется повторное подтверждение",
                        )
                        continue
                    if not pinned_hash and current_hash and isinstance(self._app_settings, dict):
                        approved_hashes[manifest.plugin_id] = current_hash
                        self._app_settings["plugins_approved_hashes"] = dict(sorted(approved_hashes.items()))
                self._load_single_manifest_locked(manifest)

            return self.list_plugins()

    def _load_single_manifest_locked(self, manifest: PluginManifest) -> PluginRecord:
        pid = manifest.plugin_id
        mod_name = f"versto_plugin_{pid}"
        reg_catalogs: list[str] = []
        reg_metadata: list[str] = []

        ctx = PluginContext(
            manifest,
            data_dir=os.path.join(self.data_root_dir, pid),
            app_settings=self._app_settings,
            secret_saver=self._secret_saver,
            secret_loader=self._secret_loader,
            on_register_catalog=lambda ptype: reg_catalogs.append(ptype) if ptype not in reg_catalogs else None,
            on_register_metadata=lambda mpid: reg_metadata.append(mpid) if mpid not in reg_metadata else None,
        )

        try:
            spec = importlib.util.spec_from_file_location(mod_name, manifest.entry_path)
            if spec is None or spec.loader is None:
                raise ImportError(f"Не удалось создать спецификацию модуля для {manifest.entry}")
            module = importlib.util.module_from_spec(spec)
            sys.modules[mod_name] = module
            spec.loader.exec_module(module)

            register_fn = getattr(module, "register", None)
            if not callable(register_fn):
                raise AttributeError("Модуль плагина должен определять вызываемую функцию register(ctx)")

            register_fn(ctx)
        except Exception as exc:
            logger.exception("Ошибка загрузки плагина '%s': %s", pid, exc)
            for ptype in reg_catalogs:
                try:
                    unregister_provider(ptype)
                except (KeyError, ValueError, RuntimeError) as unreg_exc:
                    logger.debug("Не удалось откатить регистрацию провайдера каталога %r: %s", ptype, unreg_exc)
            for mpid in reg_metadata:
                try:
                    unregister_metadata_provider(mpid)
                except (KeyError, ValueError, RuntimeError) as unreg_exc:
                    logger.debug("Не удалось откатить регистрацию провайдера метаданных %r: %s", mpid, unreg_exc)
            sys.modules.pop(mod_name, None)
            rec = PluginRecord(
                plugin_id=pid,
                manifest=manifest,
                plugin_dir=manifest.plugin_dir,
                enabled=True,
                status=PLUGIN_STATUS_ERROR,
                error=str(exc),
            )
            self._records[pid] = rec
            return rec

        self._contexts[pid] = ctx
        self._modules[pid] = module
        self._module_names[pid] = mod_name
        rec = PluginRecord(
            plugin_id=pid,
            manifest=manifest,
            plugin_dir=manifest.plugin_dir,
            enabled=True,
            status=PLUGIN_STATUS_LOADED,
            catalog_providers=tuple(reg_catalogs),
            metadata_providers=tuple(reg_metadata),
        )
        self._records[pid] = rec
        logger.info(
            "Загружен плагин '%s' v%s (каталоги=%s, метаданные=%s)",
            pid,
            manifest.version,
            reg_catalogs,
            reg_metadata,
        )
        return rec

    def unload_plugin(self, plugin_id: str) -> bool:
        """Выгружает конкретный плагин и удаляет все зарегистрированные им провайдеры."""
        pid = str(plugin_id or "").strip().lower()
        with self._lock:
            rec = self._records.get(pid)
            mod = self._modules.pop(pid, None)
            mod_name = self._module_names.pop(pid, "")
            self._contexts.pop(pid, None)
            if rec is None and mod is None:
                return False

            if mod is not None:
                unreg_fn = getattr(mod, "unregister", None)
                if callable(unreg_fn):
                    try:
                        unreg_fn()
                    except Exception as exc:
                        logger.warning("Ошибка в unregister() плагина '%s': %s", pid, exc)

            if rec is not None:
                for ptype in rec.catalog_providers:
                    try:
                        unregister_provider(ptype)
                    except Exception as exc:
                        logger.warning("Не удалось выгрузить провайдер каталога %r: %s", ptype, exc)
                for mpid in rec.metadata_providers:
                    try:
                        unregister_metadata_provider(mpid)
                    except Exception as exc:
                        logger.warning("Не удалось выгрузить провайдер метаданных %r: %s", mpid, exc)

            if mod_name:
                sys.modules.pop(mod_name, None)

            if rec is not None and rec.manifest is not None:
                self._records[pid] = PluginRecord(
                    plugin_id=pid,
                    manifest=rec.manifest,
                    plugin_dir=rec.plugin_dir,
                    enabled=False,
                    status=PLUGIN_STATUS_DISABLED,
                )
            return True

    def unload_all(self) -> None:
        """Выгружает все активные плагины."""
        with self._lock:
            for pid in list(self._modules.keys()):
                self.unload_plugin(pid)

    def set_plugin_enabled(self, plugin_id: str, enabled: bool) -> PluginRecord | None:
        """Включает или выключает плагин на лету и синхронизирует app_settings['plugins_approved'/'plugins_disabled']."""
        pid = str(plugin_id or "").strip().lower()
        with self._lock:
            rec = self._records.get(pid)
            if rec is None or rec.manifest is None:
                return None

            if isinstance(self._app_settings, dict):
                disabled = self._get_disabled_set()
                approved = self._get_approved_set()
                if enabled:
                    disabled.discard(pid)
                    approved.add(pid)
                    current_hash = _compute_plugin_hash(rec.manifest)
                    if current_hash:
                        hashes = self._get_approved_hashes()
                        hashes[pid] = current_hash
                        self._app_settings["plugins_approved_hashes"] = dict(sorted(hashes.items()))
                else:
                    disabled.add(pid)
                self._app_settings["plugins_disabled"] = sorted(disabled)
                self._app_settings["plugins_approved"] = sorted(approved)

            if enabled:
                if not self._is_globally_enabled():
                    return self._records.get(pid)
                if rec.status == PLUGIN_STATUS_LOADED:
                    return rec
                return self._load_single_manifest_locked(rec.manifest)

            self.unload_plugin(pid)
            return self._records.get(pid)

    def list_plugins(self) -> list[PluginRecord]:
        """Возвращает отсортированный список всех обнаруженных плагинов и их статусов."""
        with self._lock:
            return sorted(self._records.values(), key=lambda r: r.plugin_id.lower())

    def get_plugin(self, plugin_id: str) -> PluginRecord | None:
        """Возвращает запись плагина по его plugin_id или None."""
        pid = str(plugin_id or "").strip().lower()
        with self._lock:
            return self._records.get(pid)

    def get_plugin_context(self, plugin_id: str) -> PluginContext | None:
        """Возвращает активный PluginContext загруженного плагина или None."""
        pid = str(plugin_id or "").strip().lower()
        with self._lock:
            return self._contexts.get(pid)

    def get_context_for_catalog_provider(self, provider_type: str) -> PluginContext | None:
        """Находит PluginContext плагина, зарегистрировавшего указанный provider_type."""
        ptype = str(provider_type or "").strip().lower()
        with self._lock:
            for pid, rec in self._records.items():
                if rec.status == PLUGIN_STATUS_LOADED and ptype in rec.catalog_providers:
                    return self._contexts.get(pid)
        return None

    def get_context_for_metadata_provider(self, provider_id: str) -> PluginContext | None:
        """Находит PluginContext плагина, зарегистрировавшего указанный provider_id метаданных."""
        mpid = str(provider_id or "").strip().lower()
        with self._lock:
            for pid, rec in self._records.items():
                if rec.status == PLUGIN_STATUS_LOADED and mpid in rec.metadata_providers:
                    return self._contexts.get(pid)
        return None

    def get_plugin_settings_map(self) -> dict[str, Any]:
        """Возвращает словарь настроек плагинов из app_settings['plugin_settings']."""
        if isinstance(self._app_settings, dict):
            raw = self._app_settings.get("plugin_settings")
            if isinstance(raw, dict):
                return raw
        return {}

    def install_from_zip(self, zip_path: str, *, overwrite: bool = False) -> PluginManifest:
        """Безопасно распаковывает и валидирует плагин из ZIP-архива в папку plugins_dir."""
        if not zip_path or not os.path.isfile(zip_path):
            raise FileNotFoundError(f"ZIP-архив плагина не найден: {zip_path}")

        os.makedirs(self.plugins_dir, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="versto_plugin_install_") as tmp_dir:
            budget = ZipReadBudget(
                max_total_bytes=MAX_PLUGIN_ZIP_TOTAL_BYTES,
                max_entry_bytes=MAX_PLUGIN_ZIP_ENTRY_BYTES,
            )
            with zipfile.ZipFile(zip_path, "r") as zf:
                infos = validate_zip_entries_count(zf)
                for info in infos:
                    if info.is_dir():
                        continue
                    if is_zip_symlink(info):
                        raise PluginManifestError(f"ZIP-архив плагина содержит запрещённый symlink: {info.filename}")
                    rel = normalize_safe_zip_path(info.filename)
                    if not rel:
                        raise PluginManifestError(f"Небезопасный путь в ZIP-архиве плагина: {info.filename}")
                    out_path = os.path.abspath(os.path.join(tmp_dir, *rel.split("/")))
                    ensure_within_dir(tmp_dir, out_path)
                    raw = read_zip_entry_streaming(zf, info, budget=budget)
                    os.makedirs(os.path.dirname(out_path), exist_ok=True)
                    with open(out_path, "wb") as out_fh:
                        out_fh.write(raw)

            # Ищем plugin.json в корне или в единственной вложенной папке архива
            root_manifest = os.path.join(tmp_dir, PLUGIN_MANIFEST_FILENAME)
            if os.path.isfile(root_manifest):
                source_root = tmp_dir
            else:
                subdirs = [
                    d
                    for d in os.listdir(tmp_dir)
                    if not d.startswith(".")
                    and d != "__MACOSX"
                    and os.path.isdir(os.path.join(tmp_dir, d))
                ]
                if len(subdirs) == 1 and os.path.isfile(
                    os.path.join(tmp_dir, subdirs[0], PLUGIN_MANIFEST_FILENAME)
                ):
                    source_root = os.path.join(tmp_dir, subdirs[0])
                else:
                    raise PluginManifestError("В ZIP-архиве не найден plugin.json (в корне или в единой папке)")

            manifest = parse_plugin_manifest(os.path.join(source_root, PLUGIN_MANIFEST_FILENAME))
            dest_dir = os.path.abspath(os.path.join(self.plugins_dir, manifest.plugin_id))
            ensure_within_dir(self.plugins_dir, dest_dir)

            with self._lock:
                if os.path.exists(dest_dir):
                    if not overwrite:
                        raise FileExistsError(f"Плагин '{manifest.plugin_id}' уже установлен")
                    self.unload_plugin(manifest.plugin_id)
                    shutil.rmtree(dest_dir)
                shutil.copytree(source_root, dest_dir)
                installed_manifest = parse_plugin_manifest(os.path.join(dest_dir, PLUGIN_MANIFEST_FILENAME))
                return installed_manifest

    def remove_plugin(self, plugin_id: str) -> bool:
        """Выгружает и удаляет папку установленного плагина из plugins_dir."""
        pid = str(plugin_id or "").strip().lower()
        with self._lock:
            rec = self._records.get(pid)
            target_dir = rec.plugin_dir if rec is not None else os.path.join(self.plugins_dir, pid)
            abs_target = os.path.abspath(target_dir)
            try:
                ensure_within_dir(self.plugins_dir, abs_target)
            except ValueError:
                return False
            if abs_target == os.path.abspath(self.plugins_dir):
                return False

            self.unload_plugin(pid)
            self._records.pop(pid, None)
            if isinstance(self._app_settings, dict):
                approved = self._get_approved_set()
                if pid in approved:
                    approved.discard(pid)
                    self._app_settings["plugins_approved"] = sorted(approved)
                disabled = self._get_disabled_set()
                if pid in disabled:
                    disabled.discard(pid)
                    self._app_settings["plugins_disabled"] = sorted(disabled)
                hashes = self._get_approved_hashes()
                if pid in hashes:
                    hashes.pop(pid, None)
                    self._app_settings["plugins_approved_hashes"] = dict(sorted(hashes.items()))
            if os.path.isdir(abs_target):
                shutil.rmtree(abs_target)
                return True
            return False


_GLOBAL_MANAGER_LOCK = threading.Lock()
_GLOBAL_PLUGIN_MANAGER: PluginManager | None = None


def get_plugin_manager() -> PluginManager | None:
    """Возвращает активный глобальный экземпляр PluginManager (или None, если ещё не инициализирован)."""
    with _GLOBAL_MANAGER_LOCK:
        return _GLOBAL_PLUGIN_MANAGER


def set_plugin_manager(manager: PluginManager | None) -> None:
    """Устанавливает глобальный экземпляр PluginManager."""
    global _GLOBAL_PLUGIN_MANAGER
    with _GLOBAL_MANAGER_LOCK:
        _GLOBAL_PLUGIN_MANAGER = manager
