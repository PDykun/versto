"""Инициализация рабочей среды Versto, URL документации, AppRuntimePaths/AppContext и FbcApplication."""

from __future__ import annotations

import json
import os
import shutil
import stat
import sys
from dataclasses import dataclass, field
from typing import Any

from PyQt6.QtCore import QEvent, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import QApplication, QWidget

from core.app_identity import USER_DATA_DIR_NAME
from core.config import migrate_fbc_config_211
from core.fb2_processor import sync_bundled_cleaner_rules
from core.fb2cng_manager import FBC_TARGET_VERSION, resolve_local_fbc
from core.legacy_rebrand_migration import migrate_from_legacy_fbc_gui
from core.logger import get_logger
from core.migrations import run_startup_migrations
from core.updater import DEFAULT_RELEASES_URL
from core.version import __build__
from ui.pages.refs import WindowViews

logger = get_logger("app")

THIRD_PARTY_NAME = "fb2cng"
THIRD_PARTY_VERSION = FBC_TARGET_VERSION
THIRD_PARTY_URL = "https://github.com/rupor-github/fb2cng"

_RUNTIME_PATH_ATTRS = frozenset(
    {
        "base_dir",
        "fbc_config_path",
        "css_path",
        "bundled_css_path",
        "fonts_dir",
        "icons_dir",
        "settings_path",
        "locales_dir",
        "bundled_locales_dir",
        "themes_dir",
        "bundled_themes_dir",
        "presets_dir",
        "bundled_presets_dir",
        "log_path",
    }
)
_CTX_META_ATTRS = frozenset({"app_name", "app_version", "build_number", "third_party_version"})


@dataclass
class AppRuntimePaths:
    """Инкапсулированные рабочие пути и метаданные среды запуска Versto."""

    base_dir: str = ""
    fbc_cmd: str = ""
    fbc_detected_version: str = ""
    fbc_config_path: str = ""
    css_path: str = ""
    bundled_css_path: str = ""
    fonts_dir: str = ""
    icons_dir: str = ""
    settings_path: str = ""
    locales_dir: str = ""
    bundled_locales_dir: str = ""
    themes_dir: str = ""
    bundled_themes_dir: str = ""
    presets_dir: str = ""
    bundled_presets_dir: str = ""
    log_path: str = ""
    migration_report: Any = None

    def as_env_tuple(self) -> tuple[str, ...]:
        """Возвращает legacy-кортеж из 15 путей для обратной совместимости."""
        return (
            self.base_dir,
            self.fbc_cmd,
            self.fbc_detected_version,
            self.fbc_config_path,
            self.css_path,
            self.bundled_css_path,
            self.fonts_dir,
            self.icons_dir,
            self.settings_path,
            self.locales_dir,
            self.bundled_locales_dir,
            self.themes_dir,
            self.bundled_themes_dir,
            self.presets_dir,
            self.bundled_presets_dir,
        )

    @classmethod
    def from_env_tuple(
        cls,
        env_paths: tuple[str, ...],
        *,
        log_path: str = "",
        migration_report: Any = None,
    ) -> AppRuntimePaths:
        """Создаёт AppRuntimePaths из кортежа, возвращаемого setup_app_environment()."""
        return cls(
            base_dir=env_paths[0],
            fbc_cmd=env_paths[1],
            fbc_detected_version=env_paths[2],
            fbc_config_path=env_paths[3],
            css_path=env_paths[4],
            bundled_css_path=env_paths[5],
            fonts_dir=env_paths[6],
            icons_dir=env_paths[7],
            settings_path=env_paths[8],
            locales_dir=env_paths[9],
            bundled_locales_dir=env_paths[10],
            themes_dir=env_paths[11],
            bundled_themes_dir=env_paths[12],
            presets_dir=env_paths[13],
            bundled_presets_dir=env_paths[14],
            log_path=log_path,
            migration_report=migration_report,
        )


class DesktopService:
    """Тонкая обёртка над QDesktopServices.openUrl и системным открытием файлов для инъекции в тестах."""

    def open_url(self, url: str | QUrl) -> bool:
        qurl = url if isinstance(url, QUrl) else QUrl(str(url))
        return bool(QDesktopServices.openUrl(qurl))

    def open_local_file(self, path: str) -> bool:
        if not path:
            return False
        return bool(QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.abspath(path))))


@dataclass
class AppContext:
    """Контекст приложения для композиции автономных UI-контроллеров без привязки к MainWindow."""

    runtime: AppRuntimePaths
    settings_store: dict[str, Any] = field(default_factory=dict)
    dialog_service: Any = None
    desktop_service: Any = field(default_factory=DesktopService)
    host: Any = None
    views: WindowViews = field(default_factory=WindowViews)
    signals: dict[str, Any] = field(default_factory=dict)
    controllers: dict[str, Any] = field(default_factory=dict)
    app_name: str = ""
    app_version: str = ""
    build_number: int = 0
    third_party_version: str = THIRD_PARTY_VERSION
    save_settings_cb: Any = None

    @property
    def parent_widget(self) -> QWidget | None:
        """Возвращает QWidget-родителя для Qt-диалогов и QThread (или None в unit-тестах)."""
        if isinstance(self.host, QWidget):
            return self.host
        return None

    def save_settings(self) -> None:
        if callable(self.save_settings_cb):
            self.save_settings_cb()
        elif self.host is not None and hasattr(self.host, "save_app_settings"):
            self.host.save_app_settings()


class ContextAwareController:
    """Базовый класс контроллеров, поддерживающий композицию через AppContext и legacy-миксин режим."""

    _HOST_SYNC_ATTRS: frozenset[str] = frozenset()

    def __init__(self, ctx: AppContext | None = None, *args, **kwargs):
        object.__setattr__(self, "_ctx", ctx)
        if ctx is None:
            super().__init__(*args, **kwargs)

    @property
    def views(self) -> WindowViews:
        """Возвращает актуальный контейнер типизированных View-объектов страниц."""
        ctx = self.__dict__.get("_ctx")
        if ctx is not None:
            return ctx.views
        local_views = self.__dict__.get("_views")
        if local_views is None:
            local_views = WindowViews()
            object.__setattr__(self, "_views", local_views)
        return local_views

    @views.setter
    def views(self, value: WindowViews) -> None:
        ctx = self.__dict__.get("_ctx")
        if ctx is not None:
            ctx.views = value
        else:
            object.__setattr__(self, "_views", value)

    def _qt_parent(self) -> Any:
        ctx = object.__getattribute__(self, "_ctx") if "_ctx" in self.__dict__ else None
        if ctx is not None:
            return ctx.parent_widget
        return self if isinstance(self, QWidget) else None

    def _host_or_self(self) -> Any:
        """Возвращает host-объект (MainWindow) в режиме композиции или self в legacy/standalone-режиме."""
        ctx = self.__dict__.get("_ctx")
        if ctx is not None and ctx.host is not None:
            return ctx.host
        return self

    def _call_host_or_self(self, method_name: str, *args, **kwargs) -> Any:
        """Вызывает метод на host, если он переопределён/замокан на экземпляре host, иначе на self."""
        ctx = self.__dict__.get("_ctx")
        if ctx is not None and ctx.host is not None and method_name in getattr(ctx.host, "__dict__", {}):
            return getattr(ctx.host, method_name)(*args, **kwargs)
        return getattr(self, method_name)(*args, **kwargs)

    def __getattr__(self, name: str) -> Any:
        ctx = self.__dict__.get("_ctx")
        if ctx is None:
            raise AttributeError(f"{type(self).__name__!r} object has no attribute {name!r}")
        if name == "app_settings":
            if ctx.host is not None and hasattr(ctx.host, "app_settings"):
                return ctx.host.app_settings
            return ctx.settings_store
        if name == "save_app_settings":
            return ctx.save_settings
        if name in _RUNTIME_PATH_ATTRS:
            if ctx.host is not None and name in getattr(ctx.host, "__dict__", {}):
                return ctx.host.__dict__[name]
            return getattr(ctx.runtime, name)
        if name in _CTX_META_ATTRS:
            val = getattr(ctx, name, None)
            if val:
                return val
            if ctx.host is not None and hasattr(ctx.host, name):
                return getattr(ctx.host, name)
            return val
        if ctx.host is not None and hasattr(ctx.host, name):
            return getattr(ctx.host, name)
        raise AttributeError(f"{type(self).__name__!r} object has no attribute {name!r}")

    def __setattr__(self, name: str, value: Any) -> None:
        ctx = self.__dict__.get("_ctx")
        if ctx is not None and ctx.host is not None and name in self._HOST_SYNC_ATTRS:
            setattr(ctx.host, name, value)
            return
        object.__setattr__(self, name, value)


_DISPATCH_SKIP_NAMES: frozenset[str] = frozenset({"_notify_message", "_setv"})


def build_controller_dispatch_map(
    controller_specs: tuple[tuple[str, type], ...] | list[tuple[str, type]],
    *,
    skip_names: frozenset[str] = _DISPATCH_SKIP_NAMES,
) -> dict[str, str]:
    """Строит O(1)-карту ``method_name -> controller_attr`` для композиции контроллеров в MainWindow."""
    dispatch: dict[str, str] = {}
    for attr_name, ctrl_cls in controller_specs:
        for base in ctrl_cls.__mro__:
            if base in (ContextAwareController, object):
                continue
            for member_name, member_val in base.__dict__.items():
                if member_name.startswith("__") or member_name in skip_names:
                    continue
                if not (callable(member_val) or isinstance(member_val, (staticmethod, classmethod, property))):
                    continue
                prev = dispatch.get(member_name)
                if prev is not None and prev != attr_name:
                    raise ValueError(
                        f"Controller dispatch collision for {member_name!r}: {prev!r} vs {attr_name!r}"
                    )
                dispatch[member_name] = attr_name
    return dispatch


def _copy_bundle_asset_writable(src_path: str, dst_path: str) -> None:
    """Копирует файл ресурса из frozen-бандла без переноса read-only атрибутов."""
    if os.path.exists(dst_path):
        try:
            os.chmod(dst_path, stat.S_IWRITE | stat.S_IREAD | 0o644)
        except OSError:
            pass
    shutil.copyfile(src_path, dst_path)
    try:
        os.chmod(dst_path, 0o644)
    except OSError:
        pass


def resolve_runtime_dirs(root_dir: str | None = None) -> tuple[str, str]:
    """Вычисляет ``(user_data_dir, bundle_dir)`` без создания файлов и каталогов."""
    if getattr(sys, "frozen", False):
        bundle_dir = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
        if sys.platform == "darwin":
            user_data_dir = os.path.expanduser(f"~/Library/Application Support/{USER_DATA_DIR_NAME}")
        elif os.name == "nt":
            user_data_dir = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), USER_DATA_DIR_NAME)
        else:
            user_data_dir = os.path.expanduser(f"~/.config/{USER_DATA_DIR_NAME}")
    else:
        bundle_dir = root_dir or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        user_data_dir = bundle_dir
    return user_data_dir, bundle_dir


def setup_app_environment(root_dir: str | None = None, *, build_number: int = __build__):
    """Настраивает пути к ресурсам, рабочей папке пользователя и ищет локальный fb2cng.

    Возвращает кортеж ``(env_paths_tuple, migration_report)``.
    """
    user_data_dir, bundle_dir = resolve_runtime_dirs(root_dir)

    if getattr(sys, "frozen", False) and bundle_dir != user_data_dir:
        migrate_from_legacy_fbc_gui(user_data_dir)

    try:
        from core.fb2.cleaner_io import cleanup_stale_session_clean_dirs

        cleanup_stale_session_clean_dirs()
    except (OSError, ImportError, RuntimeError) as exc:
        logger.debug("Не удалось очистить устаревшие временные каталоги Чистильщика: %s", exc)

    os.makedirs(user_data_dir, mode=0o700, exist_ok=True)
    if os.name == "posix" and bundle_dir != user_data_dir:
        try:
            os.chmod(user_data_dir, 0o700)
        except OSError:
            pass
    presets_dir = os.path.join(user_data_dir, "presets")
    bundled_presets_dir = os.path.join(bundle_dir, "presets_defaults")
    os.makedirs(presets_dir, exist_ok=True)
    cleaner_rules_dir = os.path.join(user_data_dir, "cleaner_rules")
    bundled_cleaner_dir = os.path.join(bundle_dir, "cleaner_rules_defaults")
    sync_bundled_cleaner_rules(bundled_cleaner_dir, cleaner_rules_dir)

    if bundle_dir != user_data_dir:
        for fname in ("config.yaml", "ebook_styles.css"):
            src_f = os.path.join(bundle_dir, fname)
            dst_f = os.path.join(user_data_dir, fname)
            if os.path.exists(src_f) and not os.path.exists(dst_f):
                try:
                    _copy_bundle_asset_writable(src_f, dst_f)
                except OSError as exc:
                    logger.warning("Не удалось скопировать ресурс %s: %s", fname, exc)

        for sub_dir in ("fonts", "locales", "themes", "icons", "vignettes"):
            src_sub = os.path.join(bundle_dir, sub_dir)
            dst_sub = os.path.join(user_data_dir, sub_dir)
            if os.path.exists(src_sub):
                os.makedirs(dst_sub, exist_ok=True)
                overwrite_always = sub_dir in ("themes", "locales", "icons")
                for f in os.listdir(src_sub):
                    s_fp = os.path.join(src_sub, f)
                    d_fp = os.path.join(dst_sub, f)
                    if os.path.isfile(s_fp) and (not os.path.exists(d_fp) or overwrite_always):
                        try:
                            _copy_bundle_asset_writable(s_fp, d_fp)
                        except OSError as exc:
                            logger.warning("Не удалось обновить ресурс %s/%s: %s", sub_dir, f, exc)
                    elif sub_dir == "themes" and f == "qss" and os.path.isdir(s_fp):
                        os.makedirs(d_fp, exist_ok=True)
                        for qf in os.listdir(s_fp):
                            qs_fp = os.path.join(s_fp, qf)
                            qd_fp = os.path.join(d_fp, qf)
                            if os.path.isfile(qs_fp):
                                try:
                                    _copy_bundle_asset_writable(qs_fp, qd_fp)
                                except OSError as exc:
                                    logger.warning("Не удалось обновить ресурс themes/qss/%s: %s", qf, exc)
                has_modular_qss = os.path.isdir(os.path.join(dst_sub, "qss")) and any(
                    fname.endswith(".qss") for fname in os.listdir(os.path.join(dst_sub, "qss"))
                )
                has_base_qss = os.path.isfile(os.path.join(dst_sub, "base.qss"))
                if sub_dir == "themes" and (has_modular_qss or has_base_qss):
                    legacy_files = [
                        "modern_light.qss",
                        "modern_dark.qss",
                        "golden_light.qss",
                        "golden_dark.qss",
                        "light.qss",
                        "dark.qss",
                    ]
                    if has_modular_qss:
                        legacy_files.append("base.qss")
                    for legacy_qss in legacy_files:
                        legacy_fp = os.path.join(dst_sub, legacy_qss)
                        if os.path.isfile(legacy_fp):
                            try:
                                os.remove(legacy_fp)
                            except OSError:
                                pass

    cfg_path = os.path.join(user_data_dir, "config.yaml")
    css_path = os.path.join(user_data_dir, "ebook_styles.css")
    bundled_css_path = os.path.join(bundle_dir, "ebook_styles.css")
    settings_path = os.path.join(user_data_dir, "settings.json")
    custom_fbc_path = _read_startup_setting_str(settings_path, "fbc_custom_path")

    # Дистрибутив не включает сторонний бинарник fbc: ищем локально только криптографически подтверждённый бинарник
    local_fbc = resolve_local_fbc(user_data_dir=user_data_dir, custom_fbc_path=custom_fbc_path or None)
    fbc_cmd = local_fbc["path"] if local_fbc else ""
    fbc_ver = local_fbc["version"] if local_fbc else ""
    migrate_fbc_config_211(cfg_path, css_path)
    migration_report = run_startup_migrations(
        user_data_dir,
        bundled_presets_dir,
        presets_dir,
        settings_path=settings_path,
        fbc_config_path=cfg_path,
        css_path=css_path,
        current_build=build_number,
    )

    env_paths = (
        user_data_dir,
        fbc_cmd,
        fbc_ver,
        cfg_path,
        css_path,
        bundled_css_path,
        os.path.join(user_data_dir, "fonts"),
        os.path.join(user_data_dir, "icons"),
        os.path.join(user_data_dir, "settings.json"),
        os.path.join(user_data_dir, "locales"),
        os.path.join(bundle_dir, "locales"),
        os.path.join(user_data_dir, "themes"),
        os.path.join(bundle_dir, "themes"),
        presets_dir,
        bundled_presets_dir,
    )
    return env_paths, migration_report


def _read_startup_setting_str(settings_path_or_dir: str, key: str, default: str = "") -> str:
    if not settings_path_or_dir:
        return default
    settings_path = (
        os.path.join(settings_path_or_dir, "settings.json")
        if os.path.isdir(settings_path_or_dir)
        else settings_path_or_dir
    )
    if not os.path.isfile(settings_path):
        return default
    try:
        with open(settings_path, encoding="utf-8-sig") as f:
            data = json.load(f)
        if isinstance(data, dict):
            val = data.get(key, default)
            return str(val).strip() if isinstance(val, str) else default
    except (OSError, ValueError, TypeError):
        pass
    return default


def _read_startup_debug_flag(settings_path_or_dir: str) -> bool:
    return _read_startup_setting_str(settings_path_or_dir, "debug_logging", "false").lower() == "true"


def get_user_guide_url(lang_code=None) -> str:
    """Возвращает HTTPS-ссылку на пользовательскую документацию на GitHub под текущий язык интерфейса."""
    repo_base = DEFAULT_RELEASES_URL.rsplit("/releases", 1)[0]
    code = str(lang_code or "").strip().lower()
    fname = "USER_GUIDE_RU.md" if code.startswith("ru") else "USER_GUIDE_EN.md"
    return f"{repo_base}/blob/main/docs/{fname}"


class FbcApplication(QApplication):
    """Подкласс QApplication с перехватом QFileOpenEvent (macOS «Открыть с помощью» / перетаскивание на иконку)."""

    files_opened = pyqtSignal(list)

    def __init__(self, argv):
        super().__init__(argv)
        self._pending_open_files = []
        self._flush_timer = QTimer(self)
        self._flush_timer.setSingleShot(True)
        self._flush_timer.timeout.connect(self._flush_pending_files)

    def event(self, ev):
        if ev.type() == QEvent.Type.FileOpen:
            fp = ""
            if hasattr(ev, "file"):
                fp = ev.file() or ""
            if not fp and hasattr(ev, "url"):
                fp = ev.url().toLocalFile() or ""
            if fp and os.path.exists(fp):
                self._pending_open_files.append(fp)
                self._flush_timer.start(120)
                ev.accept()
                return True
        return super().event(ev)

    def _flush_pending_files(self):
        if not self._pending_open_files:
            return
        batch = list(self._pending_open_files)
        self._pending_open_files.clear()
        self.files_opened.emit(batch)
