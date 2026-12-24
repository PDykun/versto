import atexit
import faulthandler
import logging
import os
import platform
import re
import sqlite3
import sys
import tempfile
import threading
import time
import traceback
from logging.handlers import RotatingFileHandler

_LOG_FILE_PATH = ""
_LOGGING_INITIALIZED = False
_DEBUG_LOGGING_ENABLED = False
_FILE_HANDLER = None
_FAULTHANDLER_FILE = None
_HOOKS_INSTALLED = False
_ORIG_SYS_EXCEPTHOOK = None
_ORIG_THREADING_EXCEPTHOOK = None
_ORIG_UNRAISABLEHOOK = None
_QT_HANDLER_INSTALLED = False
_PREV_QT_MSG_HANDLER = None
_IN_EXCEPTHOOK = False
_QT_EVENT_LOOP_ACTIVE = False
_UNHANDLED_UI_CALLBACK = None
_UNHANDLED_UI_MIN_INTERVAL_SEC = 5.0
_UNHANDLED_UI_LAST_NOTIFIED_AT = 0.0

_STD_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
_STD_DATEFMT = "%Y-%m-%d %H:%M:%S"
_DEBUG_FORMAT = (
    "%(asctime)s.%(msecs)03d [%(levelname)s] "
    "[pid=%(process)d tid=%(thread)d %(threadName)s] "
    "%(name)s (%(filename)s:%(lineno)d in %(funcName)s): %(message)s"
)
_STD_MAX_BYTES = 2 * 1024 * 1024
_STD_BACKUP_COUNT = 3
_DEBUG_MAX_BYTES = 10 * 1024 * 1024
_DEBUG_BACKUP_COUNT = 5


def _get_home_path_variants():
    home = os.path.expanduser("~")
    return tuple(
        v for v in dict.fromkeys((home, home.replace("\\", "/"), home.replace("/", "\\")))
        if v and len(v) > 3
    )


_URL_USERINFO_RE = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://[^:/@\s]+:)[^@\s]+(@)")
_LAN_TOKEN_PATH_RE = re.compile(r"(/s/)[A-Za-z0-9_-]{4,}(?=/|\s|$|[?&#'\"])")

_GENERIC_HOME_PATH_PATTERNS = (
    (re.compile(r"(?<![A-Za-z0-9_])(?:/Users|/home)/[^/\s'\"\\]+"), "~"),
    (re.compile(r"(?i)(?<![A-Za-z0-9_])[A-Z]:\\Users\\[^\\\s'\"/]+"), "~"),
)

_SECRET_PATTERNS = (
    (re.compile(r"(?i)(Authorization\s*[:=]\s*(?:Bearer|Basic)\s+)[^\s,;\"']+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(Proxy-Authorization\s*[:=]\s*(?:Bearer|Basic)\s+)[^\s,;\"']+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(\bBearer\s+)[^\s,;\"']+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(Cookie\s*[:=]\s*)[^\r\n]+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(X-Versto-Clipper-Token\s*[:=]\s*)[^\s,;\"']+"), r"\1[REDACTED]"),
    (_URL_USERINFO_RE, r"\1[REDACTED]\2"),
    (_LAN_TOKEN_PATH_RE, r"\1[REDACTED]"),
    (re.compile(r"(?i)(\b(?:api[_-]?key|access[_-]?token|refresh[_-]?token|auth[_-]?token|session[_-]?id|sid|password|passwd|secret|token|key)\s*[=:]\s*[\"']?)[^\s&;,\"'\}\]\)]+"), r"\1[REDACTED]"),
    (re.compile(r"\b(?:sk-(?:proj-|live-|test-)?[A-Za-z0-9_-]{16,}|AIza[0-9A-Za-z_-]{20,})"), "[REDACTED]"),
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "[REDACTED_EMAIL]"),
)


def redact_url_credentials(text: str) -> str:
    """Маскирует user:password@ и LAN-токены /s/<token> в URL и строках ошибок."""
    if not text:
        return text
    masked = _URL_USERINFO_RE.sub(r"\1[REDACTED]\2", str(text))
    return _LAN_TOKEN_PATH_RE.sub(r"\1[REDACTED]", masked)


def _restrict_file_permissions(path):
    if os.name != "posix" or not path:
        return
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def redact_sensitive_text(text, home_variants=None):
    """Маскирует пути домашних каталогов, API-ключи, токены, куки, URL-креды и email."""
    if not text:
        return text
    masked = _mask_home_paths(str(text), home_variants=home_variants)
    for pattern, repl in _SECRET_PATTERNS:
        masked = pattern.sub(repl, masked)
    return masked


_redact_sensitive_text = redact_sensitive_text


def _mask_home_paths(text, home_variants=None):
    if not text:
        return text
    variants = _get_home_path_variants() if home_variants is None else home_variants
    masked = text
    for hv in variants:
        if hv in masked:
            masked = masked.replace(hv, "~")
    for pattern, repl in _GENERIC_HOME_PATH_PATTERNS:
        masked = pattern.sub(repl, masked)
    return masked


class _HomePathMaskFilter(logging.Filter):
    """Маскирует домашний каталог, секреты и PII в сообщениях журнала для защиты приватности."""

    def __init__(self):
        super().__init__()
        self._home_variants = _get_home_path_variants()

    def filter(self, record):
        try:
            msg = record.getMessage()
            masked = _redact_sensitive_text(msg, self._home_variants)
            if masked != msg:
                record.msg = masked
                record.args = None
        except Exception:  # noqa: S110
            pass
        return True


class _HomePathMaskFormatter(logging.Formatter):
    """Форматтер журнала, маскирующий домашний путь, секреты и PII в тексте сообщения и в traceback."""

    def __init__(self, fmt=None, datefmt=None, style="%", validate=True):
        super().__init__(fmt=fmt, datefmt=datefmt, style=style, validate=validate)
        self._home_variants = _get_home_path_variants()

    def format(self, record):
        formatted = super().format(record)
        try:
            return _redact_sensitive_text(formatted, self._home_variants)
        except Exception:
            return formatted


def _is_file_log_disabled():
    for var in ("VERSTO_DISABLE_FILE_LOG", "FBC_GUI_DISABLE_FILE_LOG"):
        if os.environ.get(var, "").strip().lower() in ("1", "true", "yes"):
            return True
    return False


def _flush_all_handlers():
    root_logger = logging.getLogger("versto")
    for h in list(root_logger.handlers):
        try:
            h.flush()
        except Exception:  # noqa: S110
            pass


def format_all_threads_dump():
    """Возвращает снимок стеков вызовов всех активных Python-потоков (аналог Thread Stacks в отчёте ОС)."""
    frames = sys._current_frames()
    threads_by_id = {t.ident: t for t in threading.enumerate()}
    lines = ["=== Active Python Threads Stack Dump ==="]
    for tid, frame in frames.items():
        t = threads_by_id.get(tid)
        t_name = t.name if t is not None else "Unknown"
        is_daemon = getattr(t, "daemon", False) if t is not None else False
        lines.append(f"--- Thread {tid} ({t_name}, daemon={is_daemon}) ---")
        lines.append("".join(traceback.format_stack(frame)).rstrip())
    return "\n".join(lines)


def collect_system_diagnostics(app_info=None):
    """Собирает системную сводку среды выполнения для диагностического заголовка в логе."""
    qt_ver = "N/A"
    pyqt_ver = "N/A"
    try:
        from PyQt6.QtCore import PYQT_VERSION_STR, QT_VERSION_STR

        qt_ver = QT_VERSION_STR
        pyqt_ver = PYQT_VERSION_STR
    except (ImportError, RuntimeError):
        pass

    lines = [
        "=== Versto Debug Diagnostics ===",
        f"OS / Platform: {platform.platform()} ({sys.platform}, arch={platform.machine()})",
        f"Python: {sys.version.splitlines()[0]} (frozen={getattr(sys, 'frozen', False)})",
        f"PyQt6 / Qt: PyQt6={pyqt_ver}, Qt={qt_ver}",
        f"SQLite: {sqlite3.sqlite_version}",
        f"Process: pid={os.getpid()}, cpu_count={os.cpu_count()}",
    ]
    if isinstance(app_info, dict):
        for key, val in app_info.items():
            if val is not None and str(val).strip() != "":
                lines.append(f"{key}: {val}")
    return "\n".join(lines)


def set_qt_event_loop_active(active: bool) -> None:
    """Помечает, что цикл событий QApplication.exec() активен (защита Qt-слотов от молчаливого SIGABRT)."""
    global _QT_EVENT_LOOP_ACTIVE
    _QT_EVENT_LOOP_ACTIVE = bool(active)


def register_unhandled_ui_callback(fn, min_interval_sec: float = 5.0) -> None:
    """Регистрирует UI-колбэк уведомления об необработанном исключении с rate-limit."""
    global _UNHANDLED_UI_CALLBACK, _UNHANDLED_UI_MIN_INTERVAL_SEC, _UNHANDLED_UI_LAST_NOTIFIED_AT
    _UNHANDLED_UI_CALLBACK = fn if callable(fn) else None
    try:
        _UNHANDLED_UI_MIN_INTERVAL_SEC = max(0.0, float(min_interval_sec))
    except (TypeError, ValueError):
        _UNHANDLED_UI_MIN_INTERVAL_SEC = 5.0
    _UNHANDLED_UI_LAST_NOTIFIED_AT = 0.0


def _debug_sys_excepthook(exc_type, exc_value, exc_tb):
    global _IN_EXCEPTHOOK, _UNHANDLED_UI_LAST_NOTIFIED_AT
    if _IN_EXCEPTHOOK:
        return
    _IN_EXCEPTHOOK = True
    try:
        try:
            log = get_logger("crash")
            tb_str = "".join(traceback.format_exception(exc_type, exc_value, exc_tb)).rstrip()
            if _DEBUG_LOGGING_ENABLED:
                log.critical("UNHANDLED EXCEPTION in main thread:\n%s\n\n%s", tb_str, format_all_threads_dump())
            else:
                log.critical("UNHANDLED EXCEPTION in main thread:\n%s", tb_str)
            _flush_all_handlers()
        except Exception:  # noqa: S110
            pass
        if _QT_EVENT_LOOP_ACTIVE and not issubclass(exc_type, (KeyboardInterrupt, SystemExit)):
            cb = _UNHANDLED_UI_CALLBACK
            if cb is not None:
                now = time.monotonic()
                if (
                    _UNHANDLED_UI_LAST_NOTIFIED_AT <= 0.0
                    or (now - _UNHANDLED_UI_LAST_NOTIFIED_AT) >= _UNHANDLED_UI_MIN_INTERVAL_SEC
                ):
                    _UNHANDLED_UI_LAST_NOTIFIED_AT = now
                    try:
                        cb(exc_type, exc_value, exc_tb)
                    except Exception:  # noqa: S110
                        pass
            return
        if _ORIG_SYS_EXCEPTHOOK is not None:
            _ORIG_SYS_EXCEPTHOOK(exc_type, exc_value, exc_tb)
    finally:
        _IN_EXCEPTHOOK = False


def _debug_threading_excepthook(args):
    try:
        log = get_logger("crash")
        t_name = getattr(args.thread, "name", "Unknown") if args.thread else "Unknown"
        t_ident = getattr(args.thread, "ident", None) if args.thread else None
        tb_str = "".join(
            traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)
        ).rstrip()
        if _DEBUG_LOGGING_ENABLED:
            log.critical(
                "UNHANDLED EXCEPTION in thread %s (tid=%s):\n%s\n\n%s",
                t_name,
                t_ident,
                tb_str,
                format_all_threads_dump(),
            )
        else:
            log.critical(
                "UNHANDLED EXCEPTION in thread %s (tid=%s):\n%s",
                t_name,
                t_ident,
                tb_str,
            )
        _flush_all_handlers()
    except Exception:  # noqa: S110
        pass
    if _ORIG_THREADING_EXCEPTHOOK is not None:
        _ORIG_THREADING_EXCEPTHOOK(args)


def _debug_unraisablehook(unraisable):
    try:
        log = get_logger("crash")
        tb_str = "".join(
            traceback.format_exception(
                unraisable.exc_type, unraisable.exc_value, unraisable.exc_traceback
            )
        ).rstrip()
        obj_type = type(unraisable.object).__name__ if unraisable.object is not None else "None"
        log.error(
            "UNRAISABLE EXCEPTION (%s; obj_type=%s):\n%s",
            unraisable.err_msg or "unraisable",
            obj_type,
            tb_str,
        )
        _flush_all_handlers()
    except Exception:  # noqa: S110
        pass
    if _ORIG_UNRAISABLEHOOK is not None:
        _ORIG_UNRAISABLEHOOK(unraisable)


def _qt_message_handler(msg_type, context, message):
    try:
        from PyQt6.QtCore import QtMsgType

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


def _install_crash_hooks():
    """Устанавливает базовые перехватчики необработанных исключений (активны всегда после init_logging)."""
    global _HOOKS_INSTALLED, _ORIG_SYS_EXCEPTHOOK, _ORIG_THREADING_EXCEPTHOOK, _ORIG_UNRAISABLEHOOK
    global _QT_HANDLER_INSTALLED, _PREV_QT_MSG_HANDLER

    if not _HOOKS_INSTALLED:
        _ORIG_SYS_EXCEPTHOOK = sys.excepthook
        sys.excepthook = _debug_sys_excepthook
        if hasattr(threading, "excepthook"):
            _ORIG_THREADING_EXCEPTHOOK = threading.excepthook
            threading.excepthook = _debug_threading_excepthook
        if hasattr(sys, "unraisablehook"):
            _ORIG_UNRAISABLEHOOK = sys.unraisablehook
            sys.unraisablehook = _debug_unraisablehook
        _HOOKS_INSTALLED = True

    if not _QT_HANDLER_INSTALLED:
        try:
            from PyQt6.QtCore import qInstallMessageHandler

            _PREV_QT_MSG_HANDLER = qInstallMessageHandler(_qt_message_handler)
            _QT_HANDLER_INSTALLED = True
        except (ImportError, RuntimeError):
            pass


_install_debug_hooks = _install_crash_hooks


def _uninstall_debug_hooks():
    global _HOOKS_INSTALLED, _ORIG_SYS_EXCEPTHOOK, _ORIG_THREADING_EXCEPTHOOK, _ORIG_UNRAISABLEHOOK
    global _QT_HANDLER_INSTALLED, _PREV_QT_MSG_HANDLER

    if _HOOKS_INSTALLED:
        if _ORIG_SYS_EXCEPTHOOK is not None:
            sys.excepthook = _ORIG_SYS_EXCEPTHOOK
        if hasattr(threading, "excepthook") and _ORIG_THREADING_EXCEPTHOOK is not None:
            threading.excepthook = _ORIG_THREADING_EXCEPTHOOK
        if hasattr(sys, "unraisablehook") and _ORIG_UNRAISABLEHOOK is not None:
            sys.unraisablehook = _ORIG_UNRAISABLEHOOK
        _ORIG_SYS_EXCEPTHOOK = None
        _ORIG_THREADING_EXCEPTHOOK = None
        _ORIG_UNRAISABLEHOOK = None
        _HOOKS_INSTALLED = False

    if _QT_HANDLER_INSTALLED:
        try:
            from PyQt6.QtCore import qInstallMessageHandler

            qInstallMessageHandler(_PREV_QT_MSG_HANDLER)
        except (ImportError, RuntimeError):
            pass
        _PREV_QT_MSG_HANDLER = None
        _QT_HANDLER_INSTALLED = False


_CRASH_LOG_FILENAME = "versto_crash.log"
_CRASH_LOG_MAX_BYTES = 2 * 1024 * 1024


def get_crash_log_file_path():
    """Возвращает путь к отдельному файлу аварийного дампа faulthandler.

    Примечание о приватности: faulthandler пишет низкоуровневые стеки напрямую в файл в обход
    logging.Formatter, поэтому versto_crash.log может содержать немаскированные пути домашнего каталога.
    """
    if not _LOG_FILE_PATH:
        return ""
    return os.path.join(os.path.dirname(os.path.abspath(_LOG_FILE_PATH)), _CRASH_LOG_FILENAME)


def _rotate_crash_log_if_needed(path, max_bytes=_CRASH_LOG_MAX_BYTES):
    """Ротирует versto_crash.log -> versto_crash.log.1, если размер файла превышает max_bytes."""
    if not path or not os.path.isfile(path):
        return False
    try:
        if os.path.getsize(path) <= max_bytes:
            return False
        backup_path = f"{path}.1"
        os.replace(path, backup_path)
        _restrict_file_permissions(backup_path)
        return True
    except OSError:
        return False


def _open_private_0600(path, flags):
    return os.open(path, flags, 0o600)


class _PrivateRotatingFileHandler(RotatingFileHandler):
    """RotatingFileHandler, создающий и ротирующий лог-файлы с правами 0o600 на POSIX."""

    def _open(self):
        if os.name == "posix":
            stream = open(
                self.baseFilename,
                self.mode,
                encoding=self.encoding,
                errors=self.errors,
                opener=_open_private_0600,
            )
            _restrict_file_permissions(self.baseFilename)
            return stream
        return super()._open()


def _enable_faulthandler():
    global _FAULTHANDLER_FILE
    crash_log_path = get_crash_log_file_path()
    if _is_file_log_disabled() or not crash_log_path:
        return
    if _FAULTHANDLER_FILE is not None:
        return
    try:
        _rotate_crash_log_if_needed(crash_log_path)
        if os.name == "posix":
            fh = open(
                crash_log_path,
                "a",
                encoding="utf-8",
                buffering=1,
                opener=_open_private_0600,
            )
        else:
            fh = open(crash_log_path, "a", encoding="utf-8", buffering=1)
        _restrict_file_permissions(crash_log_path)
        faulthandler.enable(file=fh, all_threads=True)
        _FAULTHANDLER_FILE = fh
        get_logger("app").warning(
            "Аварийный дамп faulthandler активен (%s): файл может содержать немаскированные локальные пути",
            crash_log_path,
        )
    except Exception as e:
        get_logger("app").debug("Не удалось включить faulthandler: %s", e)


def read_masked_crash_log(crash_log_path=None, max_bytes=_CRASH_LOG_MAX_BYTES):
    """Читает versto_crash.log (не более max_bytes с конца) и маскирует домашние пути, секреты и PII."""
    path = crash_log_path or get_crash_log_file_path()
    if not path or not os.path.isfile(path):
        return ""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as fh:
            if max_bytes and size > max_bytes:
                fh.seek(size - max_bytes)
            raw = fh.read().decode("utf-8", errors="replace")
        return _redact_sensitive_text(raw)
    except OSError:
        return ""


def mask_crash_log_file(crash_log_path=None, max_bytes=_CRASH_LOG_MAX_BYTES):
    """Ротирует при превышении max_bytes и атомарно перезаписывает versto_crash.log с маскированием PII/секретов."""
    path = crash_log_path or get_crash_log_file_path()
    if not path or not os.path.isfile(path):
        return False
    _rotate_crash_log_if_needed(path, max_bytes=max_bytes)
    if not os.path.isfile(path):
        return False
    tmp_path = ""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            raw = fh.read()
        masked = _redact_sensitive_text(raw)
        if masked != raw:
            parent_dir = os.path.dirname(os.path.abspath(path)) or "."
            fd, tmp_path = tempfile.mkstemp(prefix=".versto_crash_", suffix=".tmp", dir=parent_dir)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as tmp_fh:
                    tmp_fh.write(masked)
                _restrict_file_permissions(tmp_path)
                os.replace(tmp_path, path)
                tmp_path = ""
            finally:
                if tmp_path and os.path.exists(tmp_path):
                    try:
                        os.unlink(tmp_path)
                    except OSError:
                        pass
            _restrict_file_permissions(path)
            return True
        _restrict_file_permissions(path)
    except OSError:
        pass
    return False


def _disable_faulthandler():
    global _FAULTHANDLER_FILE
    try:
        if faulthandler.is_enabled():
            faulthandler.disable()
    except (OSError, ValueError, RuntimeError):
        pass
    fh = _FAULTHANDLER_FILE
    _FAULTHANDLER_FILE = None
    if fh is not None:
        try:
            fh.flush()
            fh.close()
        except (OSError, ValueError):
            pass
    mask_crash_log_file()


def shutdown_debug_logging():
    """Корректно отключает faulthandler и закрывает его файловый дескриптор при выходе."""
    _disable_faulthandler()
    _flush_all_handlers()


atexit.register(shutdown_debug_logging)


def is_debug_logging_enabled():
    """Возвращает True, если активен подробный диагностический режим Debug."""
    return _DEBUG_LOGGING_ENABLED


def set_debug_logging(enabled, *, app_info=None):
    """Переключает режим расширенного диагностического логирования (DEBUG, стек потоков, Qt и faulthandler)."""
    global _DEBUG_LOGGING_ENABLED
    flag = bool(enabled)
    was_enabled = _DEBUG_LOGGING_ENABLED
    _DEBUG_LOGGING_ENABLED = flag

    root_logger = logging.getLogger("versto")
    target_level = logging.DEBUG if flag else logging.INFO
    root_logger.setLevel(target_level)

    fmt = _HomePathMaskFormatter(_DEBUG_FORMAT if flag else _STD_FORMAT, datefmt=_STD_DATEFMT)
    if _FILE_HANDLER is not None:
        _FILE_HANDLER.setLevel(target_level)
        _FILE_HANDLER.setFormatter(fmt)
        _FILE_HANDLER.maxBytes = _DEBUG_MAX_BYTES if flag else _STD_MAX_BYTES
        _FILE_HANDLER.backupCount = _DEBUG_BACKUP_COUNT if flag else _STD_BACKUP_COUNT

    if flag:
        _install_crash_hooks()
        _enable_faulthandler()
        if not was_enabled or app_info:
            get_logger("app").info("Режим Debug-логирования включён\n%s", collect_system_diagnostics(app_info))
            _flush_all_handlers()
    else:
        if was_enabled:
            get_logger("app").info("Режим Debug-логирования выключен")
            _flush_all_handlers()
        _disable_faulthandler()

    return _DEBUG_LOGGING_ENABLED


def init_logging(base_dir, log_filename="versto.log", max_bytes=_STD_MAX_BYTES, backup_count=_STD_BACKUP_COUNT, debug=False):
    """Настраивает централизованное логирование с ротацией файла."""
    global _LOG_FILE_PATH, _LOGGING_INITIALIZED, _FILE_HANDLER
    os.makedirs(base_dir, exist_ok=True)
    log_path = os.path.join(base_dir, log_filename)
    _LOG_FILE_PATH = log_path

    root_logger = logging.getLogger("versto")
    root_logger.setLevel(logging.DEBUG if debug else logging.INFO)
    root_logger.propagate = False

    if _LOGGING_INITIALIZED:
        _install_crash_hooks()
        if debug != _DEBUG_LOGGING_ENABLED:
            set_debug_logging(debug)
        return log_path

    formatter = _HomePathMaskFormatter(_DEBUG_FORMAT if debug else _STD_FORMAT, datefmt=_STD_DATEFMT)
    home_filter = _HomePathMaskFilter()
    root_logger.addFilter(home_filter)

    if not _is_file_log_disabled():
        try:
            file_handler = _PrivateRotatingFileHandler(
                log_path,
                maxBytes=_DEBUG_MAX_BYTES if debug else max_bytes,
                backupCount=_DEBUG_BACKUP_COUNT if debug else backup_count,
                encoding="utf-8",
            )
            _restrict_file_permissions(log_path)
            file_handler.setLevel(logging.DEBUG if debug else logging.INFO)
            file_handler.setFormatter(formatter)
            file_handler.addFilter(home_filter)
            root_logger.addHandler(file_handler)
            _FILE_HANDLER = file_handler
        except Exception as e:
            try:
                sys.stderr.write(f"versto: failed to initialize file logger at {log_path}: {e}\n")
            except (OSError, ValueError):
                # stderr недоступен при отказе инициализации самого логгера
                pass
        mask_crash_log_file()

    if not getattr(sys, "frozen", False):
        console_handler = logging.StreamHandler(sys.stderr)
        console_handler.setLevel(logging.WARNING)
        console_handler.setFormatter(formatter)
        console_handler.addFilter(home_filter)
        root_logger.addHandler(console_handler)

    _LOGGING_INITIALIZED = True
    _install_crash_hooks()
    if debug:
        set_debug_logging(True)
    return log_path


def get_logger(name="app"):
    """Возвращает именованный логгер в пространстве имён versto."""
    if not name or name == "versto":
        return logging.getLogger("versto")
    if name.startswith("versto."):
        return logging.getLogger(name)
    return logging.getLogger(f"versto.{name}")


def get_log_file_path():
    """Возвращает путь к текущему файлу журнала."""
    return _LOG_FILE_PATH
