"""Точка входа Versto — тонкий координатор MainWindow и запуск приложения."""

import os
import sys

if os.name == "nt":
    os.environ.setdefault("NoDefaultCurrentDirectoryInExePath", "1")

from PyQt6.QtCore import QTimer, pyqtSignal
from PyQt6.QtGui import QIcon, QUndoStack
from PyQt6.QtWidgets import QApplication, QMainWindow

from core.config import cleanup_stale_temp_dirs, get_default_app_settings
from core.fb2_processor import collect_startup_paths
from core.i18n import LOCALE, init_locale, tr
from core.logger import (
    get_logger,
    init_logging,
    register_unhandled_ui_callback,
    set_debug_logging,
    set_qt_event_loop_active,
)
from core.migration_meta import write_migration_meta
from core.notifier import set_windows_app_user_model_id
from core.version import (
    __app_name__,
    __author__,
    __build__,
    __email__,
    __url__,
    __version__,
)
from core.workers import SingleInstanceManager, wait_orphaned_threads
from ui.app_runtime import (
    THIRD_PARTY_NAME,
    THIRD_PARTY_URL,
    THIRD_PARTY_VERSION,
    AppContext,
    AppRuntimePaths,
    FbcApplication,
    _read_startup_debug_flag,
    get_user_guide_url,
    resolve_runtime_dirs,
)
from ui.app_runtime import (
    setup_app_environment as _setup_app_environment,
)
from ui.controllers import (
    ConversionController,
    LanServerController,
    LibraryController,
    PresetsController,
    PreviewController,
    QueueController,
    ReaderController,
    SettingsController,
    TrayWatchController,
    UpdatesController,
)
from ui.dialogs import show_themed_message as show_themed_message
from ui.shell import FramelessWindowMixin
from ui.theme import apply_base_app_font, init_themes, install_rounded_popup_filter
from ui.window_lifecycle_mixin import MainWindowLifecycleMixin
from ui.window_shell_mixin import MainWindowShellMixin

APP_NAME = __app_name__
BUILD_NUMBER = __build__
APP_VERSION = __version__
APP_AUTHOR = __author__
APP_EMAIL = __email__
APP_URL = __url__

logger = get_logger("app")
_RUNTIME_INITIALIZED = False
RUNTIME_PATHS: AppRuntimePaths | None = None
LAST_MIGRATION_REPORT = None
BASE_DIR = FBC_CMD = FBC_DETECTED_VERSION = FBC_CONFIG = CSS_PATH = BUNDLED_CSS_PATH = ""
FONTS_DIR = ICONS_DIR = SETTINGS_PATH = LOCALES_DIR = BUNDLED_LOCALES_DIR = ""
THEMES_DIR = BUNDLED_THEMES_DIR = PRESETS_DIR = BUNDLED_PRESETS_DIR = LOG_PATH = ""


def setup_app_environment():
    """Настраивает пути к ресурсам, рабочей папке пользователя и ищет локальный fb2cng."""
    global LAST_MIGRATION_REPORT
    env_paths, migration_report = _setup_app_environment(
        root_dir=os.path.dirname(os.path.abspath(__file__)),
        build_number=BUILD_NUMBER,
    )
    LAST_MIGRATION_REPORT = migration_report
    return env_paths


def init_app_runtime() -> AppRuntimePaths:
    """Инициализирует рабочую среду, логирование, локали и темы один раз при запуске приложения."""
    global _RUNTIME_INITIALIZED, RUNTIME_PATHS, BASE_DIR, FBC_CMD, FBC_DETECTED_VERSION, FBC_CONFIG
    global CSS_PATH, BUNDLED_CSS_PATH, FONTS_DIR, ICONS_DIR, SETTINGS_PATH, LOCALES_DIR, BUNDLED_LOCALES_DIR
    global THEMES_DIR, BUNDLED_THEMES_DIR, PRESETS_DIR, BUNDLED_PRESETS_DIR, LOG_PATH
    if _RUNTIME_INITIALIZED and RUNTIME_PATHS is not None:
        return RUNTIME_PATHS
    early_user_dir, _early_bundle_dir = resolve_runtime_dirs(root_dir=os.path.dirname(os.path.abspath(__file__)))
    early_debug = _read_startup_debug_flag(early_user_dir)
    LOG_PATH = init_logging(early_user_dir, debug=early_debug)
    env_paths = setup_app_environment()
    (
        BASE_DIR,
        FBC_CMD,
        FBC_DETECTED_VERSION,
        FBC_CONFIG,
        CSS_PATH,
        BUNDLED_CSS_PATH,
        FONTS_DIR,
        ICONS_DIR,
        SETTINGS_PATH,
        LOCALES_DIR,
        BUNDLED_LOCALES_DIR,
        THEMES_DIR,
        BUNDLED_THEMES_DIR,
        PRESETS_DIR,
        BUNDLED_PRESETS_DIR,
    ) = env_paths
    startup_debug = early_debug or _read_startup_debug_flag(SETTINGS_PATH)
    if os.path.normcase(os.path.abspath(BASE_DIR)) != os.path.normcase(os.path.abspath(early_user_dir)):
        LOG_PATH = init_logging(BASE_DIR, debug=startup_debug)
    if startup_debug:
        set_debug_logging(
            True,
            app_info={
                "App": f"{APP_NAME} v{APP_VERSION} (build {BUILD_NUMBER})",
                "fb2cng": FBC_DETECTED_VERSION or THIRD_PARTY_VERSION,
                "base_dir": BASE_DIR,
            },
        )
    logger.info("%s v%s (build %s) started; base_dir=%s", APP_NAME, APP_VERSION, BUILD_NUMBER, BASE_DIR)
    cleaned_tmp = cleanup_stale_temp_dirs()
    if cleaned_tmp:
        logger.debug("Очищено устаревших временных каталогов: %d", cleaned_tmp)
    init_locale(LOCALES_DIR, BUNDLED_LOCALES_DIR)
    init_themes(THEMES_DIR, BUNDLED_THEMES_DIR)
    RUNTIME_PATHS = AppRuntimePaths.from_env_tuple(
        env_paths,
        log_path=LOG_PATH,
        migration_report=LAST_MIGRATION_REPORT,
    )
    _RUNTIME_INITIALIZED = True
    return RUNTIME_PATHS


def _load_app_window_icon(icons_dir: str = "", base_dir: str = "") -> QIcon:
    """Загружает иконку приложения для заголовка окна, диалогов и панели задач."""
    root_dir = os.path.dirname(os.path.abspath(__file__))
    bundle_dir = getattr(sys, "_MEIPASS", "")
    candidates: list[str] = []
    if sys.platform == "win32":
        for folder in (bundle_dir, root_dir, base_dir):
            if folder:
                candidates.append(os.path.join(folder, "icon.ico"))
    for folder in (icons_dir, os.path.join(root_dir, "icons")):
        if folder:
            candidates.append(os.path.join(folder, "app_logo.png"))
    for path in candidates:
        if path and os.path.isfile(path):
            icon = QIcon(path)
            if not icon.isNull():
                return icon
    return QIcon()


class MainWindow(
    FramelessWindowMixin,
    MainWindowShellMixin,
    MainWindowLifecycleMixin,
    SettingsController,
    PresetsController,
    PreviewController,
    QueueController,
    LibraryController,
    ReaderController,
    ConversionController,
    QMainWindow,
):
    """Главное окно Versto — тонкий координатор страниц, тем, жизненного цикла и контроллеров."""

    queue_changed = pyqtSignal(int)
    settings_changed = pyqtSignal(str, object)
    reader_connected = pyqtSignal(list)

    def __init__(self, runtime: AppRuntimePaths | None = None):
        runtime_paths = runtime if runtime is not None else init_app_runtime()
        if runtime is not None:
            if not LOCALE.strings:
                init_locale(runtime_paths.locales_dir, runtime_paths.bundled_locales_dir)
            init_themes(runtime_paths.themes_dir, runtime_paths.bundled_themes_dir)
        super().__init__()
        self._init_frameless_state()
        install_rounded_popup_filter(QApplication.instance())
        app_icon = _load_app_window_icon(runtime_paths.icons_dir, runtime_paths.base_dir)
        if not app_icon.isNull():
            self.setWindowIcon(app_icon)
        self.setWindowTitle(f"{APP_NAME} v{APP_VERSION}")
        self.setMinimumSize(1120, 700)
        self.resize(1440, 900)

        # Рабочие пути и метаданные, инкапсулированные в AppRuntimePaths
        self.runtime = runtime_paths
        self.base_dir = runtime_paths.base_dir
        self.fbc_config_path = runtime_paths.fbc_config_path
        self.css_path = runtime_paths.css_path
        self.bundled_css_path = runtime_paths.bundled_css_path
        self.fonts_dir = runtime_paths.fonts_dir
        self.icons_dir = runtime_paths.icons_dir
        self.settings_path = runtime_paths.settings_path
        self.presets_dir = runtime_paths.presets_dir
        self.bundled_presets_dir = runtime_paths.bundled_presets_dir
        self.log_path = runtime_paths.log_path
        self.app_name = APP_NAME
        self.app_version = APP_VERSION
        self.build_number = BUILD_NUMBER
        self.third_party_version = THIRD_PARTY_VERSION

        self.files_data = {}
        self._next_item_id = 0
        self._last_emitted_queue_count = None
        self.font_map = {}
        self._loading_css = False
        self._applying_theme = False
        self._update_worker = None
        self._update_dl_worker = None
        self._update_dl_dlg = None
        self._fbc_worker = None
        self._import_worker = None
        self._inpx_index_worker = None
        self._inpx_progress_dlg = None
        self._test_email_worker = None
        self._ai_test_worker = None
        self._convert_worker = None
        self._device_sync_worker = None
        self._bg_task_worker = None
        self._lan_server = None
        self._toast_widget = None
        self._drop_overlay = None
        self._closing = False
        self._pending_settings_save = False
        self._pending_fbc_config_save = False
        self._settings_save_timer = QTimer(self)
        self._settings_save_timer.setSingleShot(True)
        self._settings_save_timer.setInterval(400)
        self._settings_save_timer.timeout.connect(self._flush_pending_settings)
        self._fbc_setup_dlg = None
        self._device_sync_dlg = None
        self._fbc_ready_callback = None
        self.fbc_cmd = runtime_paths.fbc_cmd
        self.fbc_version = runtime_paths.fbc_detected_version or THIRD_PARTY_VERSION
        self._table_status_filter = "all"
        self.undo_stack = QUndoStack(self)
        self.undo_stack.setUndoLimit(50)
        self.undo_stack.canUndoChanged.connect(self._update_undo_redo_ui)
        self.undo_stack.canRedoChanged.connect(self._update_undo_redo_ui)
        self.undo_stack.undoTextChanged.connect(self._update_undo_redo_ui)
        self.undo_stack.redoTextChanged.connect(self._update_undo_redo_ui)
        self.undo_stack.indexChanged.connect(self._prune_unused_clean_revisions)

        self.app_settings = get_default_app_settings()
        self.app_context = AppContext(
            runtime=self.runtime,
            settings_store=self.app_settings,
            host=self,
            signals={
                "queue_changed": self.queue_changed,
                "settings_changed": self.settings_changed,
                "reader_connected": self.reader_connected,
            },
            app_name=self.app_name,
            app_version=self.app_version,
            build_number=self.build_number,
            third_party_version=self.third_party_version,
        )
        self.updates_controller = UpdatesController(self.app_context)
        self.lan_server_controller = LanServerController(self.app_context)
        self.tray_watch_controller = TrayWatchController(self.app_context)

        self.load_app_settings()
        LOCALE.set_language(self.app_settings.get("language", ""))
        self._init_plugins_manager()
        self.sync_settings_from_fbc_config()
        write_migration_meta(
            base_dir=self.base_dir,
            app_version=self.app_version,
            app_settings=self.app_settings,
            fbc_config_path=self.fbc_config_path,
            css_path=self.css_path,
            fonts_dir=self.fonts_dir,
            settings_path=self.settings_path,
            presets_dir=self.presets_dir,
            fbc_cmd=self.fbc_cmd,
        )

        self.setup_menubar()
        self.register_all_fonts()
        self.create_widgets()
        self._update_undo_redo_ui()

        if os.path.exists(self.css_path):
            self.load_and_parse_css_to_gui()
        else:
            self.save_visual_css(show_alert=False)

        self.apply_theme(self.app_settings["theme"])
        self._restore_window_geometry()

        # Подписка на смену системной темы ОС (для режима "Авто")
        app_inst = QApplication.instance()
        if app_inst and hasattr(app_inst.styleHints(), "colorSchemeChanged"):
            try:
                app_inst.styleHints().colorSchemeChanged.connect(self._on_system_appearance_changed)
            except Exception as e:
                logger.debug("Не удалось подписаться на смену системной темы ОС: %s", e)

        self.setAcceptDrops(True)
        self._setup_shortcuts()
        self.refresh_preview()
        self.init_tray_and_watch()
        if hasattr(self, "init_lan_server_autostart"):
            self.init_lan_server_autostart()
        self.init_reader_monitor()
        self._startup_fbc_timer = QTimer(self)
        self._startup_fbc_timer.setSingleShot(True)
        self._startup_fbc_timer.setInterval(150)
        self._startup_fbc_timer.timeout.connect(self._ensure_fbc_on_startup)
        self._startup_fbc_timer.start()

        self._startup_update_timer = QTimer(self)
        self._startup_update_timer.setSingleShot(True)
        self._startup_update_timer.setInterval(2500)
        self._startup_update_timer.timeout.connect(self._schedule_startup_update_check)
        self._startup_update_timer.start()

        self._startup_migration_report = runtime_paths.migration_report
        self._startup_migration_timer = None
        if self._startup_migration_report is not None and self._startup_migration_report.has_user_visible_changes():
            self._startup_migration_timer = QTimer(self)
            self._startup_migration_timer.setSingleShot(True)
            self._startup_migration_timer.setInterval(650)
            self._startup_migration_timer.timeout.connect(self._show_startup_migration_toast)
            self._startup_migration_timer.start()

    def _init_plugins_manager(self):
        """Инициализирует локальный PluginManager и загружает включённые пользовательские плагины."""
        try:
            from core.plugins.manager import PluginManager, set_plugin_manager

            plugins_dir = os.path.join(self.base_dir, "plugins")
            data_dir = os.path.join(self.base_dir, "plugin_data")
            self.plugin_manager = PluginManager(
                plugins_dir,
                data_root_dir=data_dir,
                app_settings=self.app_settings,
            )
            set_plugin_manager(self.plugin_manager)
            self.plugin_manager.discover_and_load()
        except Exception as exc:
            logger.exception("Ошибка инициализации менеджера плагинов: %s", exc)
            self.plugin_manager = None

    # --- Тонкие делегирующие методы композиции контроллеров (Updates, LAN/OPDS, Tray/Watch) ---

    def open_first_run_wizard(self, *, is_first_run=False):
        return self.updates_controller.open_first_run_wizard(is_first_run=is_first_run)

    def _ensure_fbc_on_startup(self, interactive=False, on_ready=None):
        return self.updates_controller._ensure_fbc_on_startup(interactive=interactive, on_ready=on_ready)

    def _schedule_startup_update_check(self):
        return self.updates_controller._schedule_startup_update_check()

    def check_for_updates(self, manual=False):
        return self.updates_controller.check_for_updates(manual=manual)

    def _cancel_fbc_worker(self):
        return self.updates_controller._cancel_fbc_worker()

    def _cancel_update_dl_worker(self):
        return self.updates_controller._cancel_update_dl_worker()

    def install_recommended_fbc(self, on_ready=None):
        return self.updates_controller.install_recommended_fbc(on_ready=on_ready)

    def choose_custom_fbc_binary(self, on_ready=None):
        return self.updates_controller.choose_custom_fbc_binary(on_ready=on_ready)

    def is_lan_server_running(self) -> bool:
        return self.lan_server_controller.is_lan_server_running()

    def is_clipper_enabled(self) -> bool:
        return self.lan_server_controller.is_clipper_enabled()

    def is_clipper_server_running(self) -> bool:
        return self.lan_server_controller.is_clipper_server_running()

    def get_clipper_status(self) -> dict:
        return self.lan_server_controller.get_clipper_status()

    def ensure_clipper_token(self) -> str:
        return self.lan_server_controller.ensure_clipper_token()

    def regenerate_clipper_token(self) -> str:
        return self.lan_server_controller.regenerate_clipper_token()

    def sync_clipper_server_state(self, *, quiet: bool = True) -> None:
        return self.lan_server_controller.sync_clipper_server_state(quiet=quiet)

    def get_lan_server_urls(self) -> tuple[str, str]:
        return self.lan_server_controller.get_lan_server_urls()

    def sync_lan_server_queue_snapshot(self) -> tuple[int, int]:
        return self.lan_server_controller.sync_lan_server_queue_snapshot()

    def refresh_lan_server_ui_state(self) -> None:
        return self.lan_server_controller.refresh_lan_server_ui_state()

    def refresh_clipper_ui_state(self) -> None:
        return self.lan_server_controller.refresh_clipper_ui_state()

    def copy_clipper_token_to_clipboard(self) -> None:
        return self.lan_server_controller.copy_clipper_token_to_clipboard()

    def regenerate_clipper_token_clicked(self) -> None:
        return self.lan_server_controller.regenerate_clipper_token_clicked()

    def start_lan_server_background(self, *, quiet: bool = False) -> bool:
        return self.lan_server_controller.start_lan_server_background(quiet=quiet)

    def stop_lan_server(self, *, refresh_ui: bool = True, force_shutdown: bool = False) -> None:
        return self.lan_server_controller.stop_lan_server(
            refresh_ui=refresh_ui,
            force_shutdown=force_shutdown,
        )

    def toggle_lan_server_background(self) -> None:
        return self.lan_server_controller.toggle_lan_server_background()

    def copy_lan_opds_url_to_clipboard(self) -> None:
        return self.lan_server_controller.copy_lan_opds_url_to_clipboard()

    def init_lan_server_autostart(self) -> None:
        return self.lan_server_controller.init_lan_server_autostart()

    def on_lan_server_setting_changed(self, key: str, value) -> None:
        return self.lan_server_controller.on_lan_server_setting_changed(key, value)

    def open_lan_server_dialog(self, initial_mode: str = "web") -> None:
        return self.lan_server_controller.open_lan_server_dialog(initial_mode=initial_mode)

    def init_tray_and_watch(self):
        return self.tray_watch_controller.init_tray_and_watch()

    def _sync_tray_icon_state(self):
        return self.tray_watch_controller._sync_tray_icon_state()

    def is_tray_active(self):
        return self.tray_watch_controller.is_tray_active()

    def should_minimize_to_tray_on_close(self):
        return self.tray_watch_controller.should_minimize_to_tray_on_close()

    def refresh_tray_menu(self):
        return self.tray_watch_controller.refresh_tray_menu()

    def hide_to_tray(self):
        return self.tray_watch_controller.hide_to_tray()

    def restore_from_tray(self):
        return self.tray_watch_controller.restore_from_tray()

    def toggle_watch_pause(self):
        return self.tray_watch_controller.toggle_watch_pause()

    def quit_application(self):
        return self.tray_watch_controller.quit_application()

    def on_tray_enabled_changed(self, val):
        return self.tray_watch_controller.on_tray_enabled_changed(val)

    def on_tray_minimize_on_close_changed(self, val):
        return self.tray_watch_controller.on_tray_minimize_on_close_changed(val)

    def on_tray_hide_dock_changed(self, val):
        return self.tray_watch_controller.on_tray_hide_dock_changed(val)

    def on_watch_notifications_changed(self, val):
        return self.tray_watch_controller.on_watch_notifications_changed(val)

    def on_autostart_changed(self, val):
        return self.tray_watch_controller.on_autostart_changed(val)

    def add_watch_folder_clicked(self):
        return self.tray_watch_controller.add_watch_folder_clicked()

    def on_watch_table_context_menu(self, pos):
        return self.tray_watch_controller.on_watch_table_context_menu(pos)

    def edit_watch_folder_clicked(self):
        return self.tray_watch_controller.edit_watch_folder_clicked()

    def delete_watch_folder_clicked(self):
        return self.tray_watch_controller.delete_watch_folder_clicked()

    def refresh_watch_folders_table(self):
        return self.tray_watch_controller.refresh_watch_folders_table()


def main():
    if len(sys.argv) > 1 and sys.argv[1] in ("--version", "-V"):
        print(APP_VERSION)
        sys.exit(0)
    start_minimized = any(a in ("--minimized", "--background") for a in sys.argv[1:])
    set_windows_app_user_model_id()
    runtime = init_app_runtime()
    app = FbcApplication(sys.argv)
    startup_paths = collect_startup_paths(sys.argv)

    single_instance = SingleInstanceManager(parent=app)
    if single_instance.try_send_to_running(startup_paths):
        logger.info("Передано файлов в активный экземпляр Versto: %d", len(startup_paths))
        sys.exit(0)
    single_instance.start_server()
    app.aboutToQuit.connect(single_instance.close)
    app.aboutToQuit.connect(lambda: wait_orphaned_threads(3000))

    app.setStyle("Fusion")
    app_icon = _load_app_window_icon(runtime.icons_dir, runtime.base_dir)
    if not app_icon.isNull():
        app.setWindowIcon(app_icon)
    apply_base_app_font(app)
    window = MainWindow(runtime=runtime)
    if os.environ.get("QT_QPA_PLATFORM", "").strip().lower() != "offscreen":
        def _notify_unhandled_error(_exc_type, _exc_value, _exc_tb):
            if getattr(window, "_closing", False):
                return
            QTimer.singleShot(
                0,
                lambda: window.show_toast(tr("errors.unhandled_toast"), kind="error", timeout_ms=6000)
                if not getattr(window, "_closing", False)
                else None,
            )

        register_unhandled_ui_callback(_notify_unhandled_error, min_interval_sec=5.0)
    app.files_opened.connect(window.activate_and_import)
    single_instance.activation_requested.connect(window.activate_and_import)
    if start_minimized and window.is_tray_active() and not startup_paths:
        window.hide_to_tray()
    else:
        window.show()
    if startup_paths:
        QTimer.singleShot(0, lambda p=startup_paths: window.enqueue_import_paths(p))
    if app._pending_open_files:
        QTimer.singleShot(150, app._flush_pending_files)
    set_qt_event_loop_active(True)
    try:
        exit_code = app.exec()
    finally:
        register_unhandled_ui_callback(None)
        set_qt_event_loop_active(False)
    sys.exit(exit_code)


__all__ = [
    "APP_AUTHOR",
    "APP_EMAIL",
    "APP_NAME",
    "APP_URL",
    "APP_VERSION",
    "BUILD_NUMBER",
    "RUNTIME_PATHS",
    "THIRD_PARTY_NAME",
    "THIRD_PARTY_URL",
    "THIRD_PARTY_VERSION",
    "AppContext",
    "AppRuntimePaths",
    "FbcApplication",
    "MainWindow",
    "get_user_guide_url",
    "init_app_runtime",
    "main",
    "setup_app_environment",
    "show_themed_message",
]


if __name__ == "__main__":
    main()
