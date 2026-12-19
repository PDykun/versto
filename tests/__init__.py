import os
import socket
import subprocess
import warnings

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("VERSTO_DISABLE_FILE_LOG", "1")

# Всегда подсвечивать незакрытые файлы и SQLite-соединения (на Windows это ведёт к WinError 32)
warnings.simplefilter("default", ResourceWarning)

_BLOCKED_LIVE_BINARIES = frozenset({"ssh", "ssh.exe", "sftp", "sftp.exe"})
_ALLOWED_LOOPBACK_HOSTS = frozenset({"", "127.0.0.1", "::1", "localhost", "0.0.0.0", "::"})
_GUARDS_INSTALLED = False


def _install_offline_test_guards() -> None:
    """Блокирует незамоканные вызовы ssh/sftp и внешние сокеты в unit-тестах.

    Бросает AssertionError (а не RuntimeError/OSError), чтобы тесты с assertRaises(RuntimeError)
    не могли случайно пройти за счёт сетевой ошибки.
    """
    global _GUARDS_INSTALLED
    if _GUARDS_INSTALLED:
        return
    _GUARDS_INSTALLED = True

    if os.environ.get("FBC_TEST_ALLOW_REAL_SSH") != "1":
        _orig_popen_init = subprocess.Popen.__init__

        def _guarded_popen_init(self, args, *pargs, **kwargs):
            first = ""
            if isinstance(args, (list, tuple)) and args:
                first = os.path.basename(str(args[0])).strip().lower()
            elif isinstance(args, str) and args.strip():
                first = os.path.basename(args.strip().split()[0].strip("\"'")).lower()
            if first in _BLOCKED_LIVE_BINARIES:
                raise AssertionError(
                    f"Blocked live {first!r} subprocess in unit tests (args={args!r}). "
                    "Mock subprocess or ssh_client instead."
                )
            return _orig_popen_init(self, args, *pargs, **kwargs)

        subprocess.Popen.__init__ = _guarded_popen_init

    if os.environ.get("FBC_TEST_ALLOW_NETWORK") != "1":
        _orig_connect = socket.socket.connect
        _orig_connect_ex = socket.socket.connect_ex

        def _check_addr(sock, address) -> None:
            if sock.family not in (socket.AF_INET, socket.AF_INET6) or sock.type == socket.SOCK_DGRAM:
                return
            if isinstance(address, tuple) and address:
                host = str(address[0]).strip().lower()
                if host not in _ALLOWED_LOOPBACK_HOSTS:
                    try:
                        sock.close()
                    except OSError:
                        pass
                    raise AssertionError(
                        f"Blocked outbound network connection to {address!r} in unit tests. "
                        "Mock safe_urlopen/socket instead."
                    )

        def _guarded_connect(self, address):
            _check_addr(self, address)
            return _orig_connect(self, address)

        def _guarded_connect_ex(self, address):
            _check_addr(self, address)
            return _orig_connect_ex(self, address)

        socket.socket.connect = _guarded_connect
        socket.socket.connect_ex = _guarded_connect_ex


_install_offline_test_guards()


def snapshot_test_global_state() -> dict:
    """Снимает снимок глобального состояния core.i18n.LOCALE, core.logger и ui.theme.THEME_REGISTRY."""
    import logging
    import sys

    import core.logger as logger_mod
    from core.i18n import LOCALE

    base_logger = logging.getLogger("versto")
    theme_state = None
    theme_mod = sys.modules.get("ui.theme")
    if theme_mod is not None and hasattr(theme_mod, "THEME_REGISTRY"):
        reg = theme_mod.THEME_REGISTRY
        theme_state = {
            "themes_dir": reg.themes_dir,
            "bundled_dir": reg.bundled_dir,
        }
    return {
        "locale": {
            "locales_dir": LOCALE.locales_dir,
            "bundled_dir": LOCALE.bundled_dir,
            "lang_code": LOCALE.lang_code,
            "strings": dict(LOCALE.strings),
            "fallback": dict(LOCALE.fallback),
        },
        "logger": {
            "debug_enabled": logger_mod._DEBUG_LOGGING_ENABLED,
            "qt_event_loop_active": logger_mod._QT_EVENT_LOOP_ACTIVE,
            "base_level": base_logger.level,
            "handlers": list(base_logger.handlers),
        },
        "theme_registry": theme_state,
    }


def restore_test_global_state(snapshot: dict) -> None:
    """Восстанавливает глобальное состояние core.i18n.LOCALE, core.logger и ui.theme.THEME_REGISTRY из снимка."""
    import logging
    import sys

    import core.logger as logger_mod
    from core.i18n import LOCALE

    loc_state = snapshot.get("locale") or {}
    LOCALE.locales_dir = loc_state.get("locales_dir", "")
    LOCALE.bundled_dir = loc_state.get("bundled_dir", "")
    LOCALE.lang_code = loc_state.get("lang_code", "ru")
    LOCALE.strings = dict(loc_state.get("strings") or {})
    LOCALE.fallback = dict(loc_state.get("fallback") or {})

    log_state = snapshot.get("logger") or {}
    logger_mod._DEBUG_LOGGING_ENABLED = bool(log_state.get("debug_enabled", False))
    logger_mod._QT_EVENT_LOOP_ACTIVE = bool(log_state.get("qt_event_loop_active", False))
    base_logger = logging.getLogger("versto")
    base_logger.setLevel(int(log_state.get("base_level", logging.INFO)))
    base_logger.handlers[:] = list(log_state.get("handlers") or [])

    theme_state = snapshot.get("theme_registry")
    if theme_state is not None:
        theme_mod = sys.modules.get("ui.theme")
        if theme_mod is not None and hasattr(theme_mod, "THEME_REGISTRY"):
            reg = theme_mod.THEME_REGISTRY
            reg.themes_dir = theme_state.get("themes_dir", "")
            reg.bundled_dir = theme_state.get("bundled_dir", "")


def reset_test_global_state() -> None:
    """Сбрасывает глобальное состояние LOCALE и core.logger в чистое состояние по умолчанию."""
    import logging

    import core.logger as logger_mod
    from core.i18n import LOCALE

    if LOCALE.locales_dir or LOCALE.bundled_dir:
        LOCALE.set_language("ru")
    else:
        LOCALE.lang_code = "ru"
        LOCALE.strings = {}
        LOCALE.fallback = {}

    logger_mod._DEBUG_LOGGING_ENABLED = False
    logger_mod._QT_EVENT_LOOP_ACTIVE = False
    base_logger = logging.getLogger("versto")
    base_logger.setLevel(logging.INFO)


def isolated_global_state():
    """Контекст-менеджер для изоляции глобального состояния LOCALE и core.logger в тестах."""
    from contextlib import contextmanager

    @contextmanager
    def _ctx():
        snap = snapshot_test_global_state()
        try:
            yield snap
        finally:
            restore_test_global_state(snap)

    return _ctx()
