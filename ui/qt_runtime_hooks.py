"""Qt-хуки среды выполнения, подключаемые к чистому core/ при запуске GUI."""

from __future__ import annotations

from PyQt6.QtCore import PYQT_VERSION_STR, QT_VERSION_STR, QLocale, QtMsgType, qInstallMessageHandler
from PyQt6.QtWidgets import QSystemTrayIcon

from core.i18n import register_system_locale_provider
from core.logger import (
    _flush_all_handlers,
    format_all_threads_dump,
    get_logger,
    register_qt_message_hooks,
    register_qt_versions_provider,
)
from core.notifier import register_tray_notification_provider

_QT_HANDLER_INSTALLED = False
_PREV_QT_MSG_HANDLER = None


def _qt_system_locale_name() -> str:
    return QLocale.system().name() or ""


def _qt_tray_notify(tray_icon, title: str, message: str, level: str, timeout_ms: int) -> bool:
    if tray_icon is None or not (tray_icon.isVisible() and tray_icon.supportsMessages()):
        return False
    icon_map = {
        "info": QSystemTrayIcon.MessageIcon.Information,
        "warning": QSystemTrayIcon.MessageIcon.Warning,
        "error": QSystemTrayIcon.MessageIcon.Critical,
    }
    qicon = icon_map.get(str(level).lower(), QSystemTrayIcon.MessageIcon.Information)
    tray_icon.showMessage(title, message, qicon, int(timeout_ms))
    return True


def _qt_versions() -> tuple[str, str]:
    return (PYQT_VERSION_STR, QT_VERSION_STR)


def _qt_message_handler(msg_type, context, message) -> None:
    try:
        log = get_logger("qt")
        loc = ""
        if context is not None and (context.file or context.function):
            loc = f" [{context.file or '?'}:{context.line} {context.function or ''}]"
        if msg_type == QtMsgType.QtFatalMsg:
            log.critical("QtFatal%s: %s\n%s", loc, message, format_all_threads_dump())
            _flush_all_handlers()
        elif msg_type == QtMsgType.QtCriticalMsg:
            log.error("QtCritical%s: %s", loc, message)
        elif msg_type == QtMsgType.QtWarningMsg:
            log.warning("QtWarning%s: %s", loc, message)
        elif msg_type == QtMsgType.QtInfoMsg:
            log.info("QtInfo%s: %s", loc, message)
        else:
            log.debug("QtDebug%s: %s", loc, message)
    except Exception:  # noqa: S110
        pass


def install_qt_message_handler() -> None:
    global _QT_HANDLER_INSTALLED, _PREV_QT_MSG_HANDLER
    if not _QT_HANDLER_INSTALLED:
        _PREV_QT_MSG_HANDLER = qInstallMessageHandler(_qt_message_handler)
        _QT_HANDLER_INSTALLED = True


def uninstall_qt_message_handler() -> None:
    global _QT_HANDLER_INSTALLED, _PREV_QT_MSG_HANDLER
    if _QT_HANDLER_INSTALLED:
        qInstallMessageHandler(_PREV_QT_MSG_HANDLER)
        _PREV_QT_MSG_HANDLER = None
        _QT_HANDLER_INSTALLED = False


def install_qt_runtime_hooks() -> None:
    """Регистрирует все Qt-провайдеры в чистых инфраструктурных модулях core/."""
    register_system_locale_provider(_qt_system_locale_name)
    register_tray_notification_provider(_qt_tray_notify)
    register_qt_versions_provider(_qt_versions)
    register_qt_message_hooks(install_qt_message_handler, uninstall_qt_message_handler)


install_qt_runtime_hooks()
