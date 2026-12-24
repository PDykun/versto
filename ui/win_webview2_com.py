"""Нативный Windows Microsoft Edge WebView2 через прямой COM/ctypes-мост к EmbeddedBrowserWebView.dll.

Работает на Windows x64 и Windows ARM64 без сторонних pip-пакетов (без pythonnet/.NET и WebView2Loader.dll),
используя встроенный в Windows 10/11 Microsoft Edge WebView2 Runtime.
"""

from __future__ import annotations

import ctypes
import os
import platform
import re
import sys
import tempfile
import weakref
from pathlib import Path

from PyQt6.QtCore import Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtWidgets import QApplication, QVBoxLayout, QWidget

from core.logger import get_logger

logger = get_logger("native_webview")

# GUID клиента Evergreen Microsoft Edge WebView2 Runtime в реестре Windows
WEBVIEW2_RUNTIME_CLIENT_GUID = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"

# Проверенные индексы слотов COM vtable из WebView2.idl (слоты 0..2 — IUnknown: QueryInterface, AddRef, Release)
VTBL_IUNKNOWN_RELEASE = 2
VTBL_ENV_CREATE_CONTROLLER = 3

VTBL_CTRL_PUT_IS_VISIBLE = 4
VTBL_CTRL_PUT_BOUNDS = 6
VTBL_CTRL_NOTIFY_POS_CHANGED = 23
VTBL_CTRL_CLOSE = 24
VTBL_CTRL_GET_CORE_WEBVIEW2 = 25

VTBL_WV2_GET_SETTINGS = 3
VTBL_WV2_NAVIGATE = 5
VTBL_WV2_ADD_NAV_STARTING = 7
VTBL_WV2_REMOVE_NAV_STARTING = 8

VTBL_SETTINGS_PUT_IS_SCRIPT_ENABLED = 4
VTBL_SETTINGS_PUT_IS_WEB_MESSAGE_ENABLED = 6
VTBL_SETTINGS_PUT_ARE_DEFAULT_SCRIPT_DIALOGS_ENABLED = 8
VTBL_SETTINGS_PUT_IS_STATUS_BAR_ENABLED = 10
VTBL_SETTINGS_PUT_ARE_DEV_TOOLS_ENABLED = 12
VTBL_SETTINGS_PUT_ARE_DEFAULT_CONTEXT_MENUS_ENABLED = 14

VTBL_NAV_ARGS_GET_URI = 3
VTBL_NAV_ARGS_PUT_CANCEL = 8

_S_OK = 0
_E_POINTER = -2147467261  # 0x80004003
_COINIT_APARTMENTTHREADED = 0x2
_VERSION_DIR_RE = re.compile(r"^\d+(?:\.\d+)+$")

# Удерживаем Python-объекты COM-колбэков живыми, пока их COM refcount > 0,
# чтобы EmbeddedBrowserWebView.dll никогда не вызывал Release() по освобождённому trampoline.
_LIVE_COM_CALLBACKS: set[_ComCallbackObject] = set()


class _WinRect(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


def _detect_webview2_arch(machine: str | None = None, ptr_bits: int | None = None) -> str:
    """Возвращает подкаталог архитектуры EBWebView ('arm64', 'x64' или 'x86')."""
    mach = str(machine if machine is not None else platform.machine() or "").strip().lower()
    if mach in ("arm64", "aarch64"):
        return "arm64"
    if mach in ("x86", "i386", "i686"):
        return "x86"
    bits = ptr_bits if ptr_bits is not None else (ctypes.sizeof(ctypes.c_void_p) * 8)
    if bits <= 32:
        return "x86"
    return "x64"


def _parse_version_tuple(name: str) -> tuple[int, ...]:
    if not _VERSION_DIR_RE.match(name or ""):
        return ()
    try:
        return tuple(int(part) for part in name.split("."))
    except ValueError:
        return ()


def _iter_webview2_search_roots(env: dict[str, str] | None = None) -> list[str]:
    """Возвращает стандартные каталоги установки Evergreen Edge WebView2 Runtime."""
    env_map = env if env is not None else os.environ
    roots: list[str] = []
    for var in ("ProgramFiles(x86)", "ProgramFiles", "LocalAppData"):
        base = str(env_map.get(var) or "").strip()
        if not base:
            continue
        cand = os.path.join(base, "Microsoft", "EdgeWebView", "Application")
        if cand not in roots:
            roots.append(cand)
    return roots


def _read_registry_webview2_dll(arch: str) -> str | None:
    """Ищет EmbeddedBrowserWebView.dll через ключи реестра EdgeUpdate (только на Windows)."""
    if sys.platform != "win32":
        return None
    try:
        import winreg
    except ImportError:
        return None

    subkeys = (
        (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_RUNTIME_CLIENT_GUID}"),
        (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_RUNTIME_CLIENT_GUID}"),
        (winreg.HKEY_CURRENT_USER, rf"Software\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_RUNTIME_CLIENT_GUID}"),
    )
    for hive, subkey in subkeys:
        try:
            with winreg.OpenKey(hive, subkey) as key:
                try:
                    eb_val, _ = winreg.QueryValueEx(key, "ebwebview")
                    if eb_val:
                        dll = os.path.join(str(eb_val), arch, "EmbeddedBrowserWebView.dll")
                        if os.path.isfile(dll):
                            return dll
                except OSError:
                    pass
                try:
                    pv_val, _ = winreg.QueryValueEx(key, "pv")
                except OSError:
                    pv_val = ""
                try:
                    loc_val, _ = winreg.QueryValueEx(key, "location")
                except OSError:
                    loc_val = ""
                if pv_val:
                    bases = [str(loc_val)] if loc_val else _iter_webview2_search_roots()
                    for base in bases:
                        dll = os.path.join(base, str(pv_val), "EBWebView", arch, "EmbeddedBrowserWebView.dll")
                        if os.path.isfile(dll):
                            return dll
        except OSError:
            continue
    return None


def find_embedded_webview2_dll(
    *,
    arch: str | None = None,
    search_roots: list[str] | None = None,
) -> str | None:
    """Находит путь к EmbeddedBrowserWebView.dll нужной архитектуры (arm64/x64/x86)."""
    target_arch = arch or _detect_webview2_arch()

    if search_roots is None:
        reg_dll = _read_registry_webview2_dll(target_arch)
        if reg_dll:
            return reg_dll
        roots = _iter_webview2_search_roots()
    else:
        roots = list(search_roots)

    best_ver: tuple[int, ...] = ()
    best_path: str | None = None
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        try:
            entries = os.listdir(root)
        except OSError:
            continue
        for entry in entries:
            ver = _parse_version_tuple(entry)
            if not ver:
                continue
            dll_path = os.path.join(root, entry, "EBWebView", target_arch, "EmbeddedBrowserWebView.dll")
            if os.path.isfile(dll_path) and ver > best_ver:
                best_ver = ver
                best_path = dll_path
    return best_path


def _com_vtable_fn(com_ptr: int, slot: int, restype, *argtypes):
    """Извлекает функцию из COM vtable по индексу слота."""
    vtable_ptr = ctypes.cast(com_ptr, ctypes.POINTER(ctypes.c_void_p)).contents.value
    fn_addr = ctypes.cast(vtable_ptr, ctypes.POINTER(ctypes.c_void_p))[slot]
    functype = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
    return functype(restype, ctypes.c_void_p, *argtypes)(fn_addr)


def _com_release(com_ptr: int | None) -> None:
    if not com_ptr:
        return
    try:
        release_fn = _com_vtable_fn(com_ptr, VTBL_IUNKNOWN_RELEASE, ctypes.c_ulong)
        release_fn(com_ptr)
    except Exception as e:
        logger.debug("Ошибка COM Release для указателя %s: %s", com_ptr, e)


class _ComCallbackObject:
    """Минимальная реализация COM-объекта с IUnknown + 1 методом Invoke(this, arg1, arg2) и честным refcounting."""

    def __init__(self, invoke_argtypes: tuple, invoke_py_cb):
        functype = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
        self._refcount = 1
        self._owner_released = False
        _LIVE_COM_CALLBACKS.add(self)

        def _qi(this_ptr, _riid, ppv_obj):
            if not ppv_obj:
                return _E_POINTER
            ctypes.cast(ppv_obj, ctypes.POINTER(ctypes.c_void_p))[0] = this_ptr
            _addref(this_ptr)
            return _S_OK

        def _addref(_this_ptr):
            self._refcount += 1
            _LIVE_COM_CALLBACKS.add(self)
            return self._refcount

        def _release(_this_ptr):
            self._refcount -= 1
            if self._refcount <= 0:
                self._refcount = 0
                _LIVE_COM_CALLBACKS.discard(self)
            return self._refcount

        def _invoke(this_ptr, arg1, arg2):
            _addref(this_ptr)
            try:
                res = invoke_py_cb(arg1, arg2)
                return _S_OK if res is None else int(res)
            except Exception as e:
                logger.warning("Ошибка в COM-обработчике WebView2: %s", e)
                return _S_OK
            finally:
                _release(this_ptr)

        qi_type = functype(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
        ref_type = functype(ctypes.c_ulong, ctypes.c_void_p)
        inv_type = functype(ctypes.c_long, ctypes.c_void_p, *invoke_argtypes)

        self._cb_qi = qi_type(_qi)
        self._cb_addref = ref_type(_addref)
        self._cb_release = ref_type(_release)
        self._cb_invoke = inv_type(_invoke)
        self._py_release = _release

        self._vtbl = (ctypes.c_void_p * 4)(
            ctypes.cast(self._cb_qi, ctypes.c_void_p).value,
            ctypes.cast(self._cb_addref, ctypes.c_void_p).value,
            ctypes.cast(self._cb_release, ctypes.c_void_p).value,
            ctypes.cast(self._cb_invoke, ctypes.c_void_p).value,
        )
        self._obj = (ctypes.c_void_p * 1)(ctypes.addressof(self._vtbl))

    def release_owner(self) -> None:
        """Отпускает Python-ссылку владельца; объект доживёт до финального COM Release() от WebView2."""
        if self._owner_released:
            return
        self._owner_released = True
        self._py_release(0)

    @property
    def ptr(self) -> int:
        return ctypes.addressof(self._obj)


class WindowsNativeWebView2Widget(QWidget):
    """Нативный Windows Edge WebView2 через прямой ctypes/COM-мост (поддерживает x64 и ARM64)."""

    inspect_element_clicked = pyqtSignal(str)

    def __init__(self, parent=None):
        if sys.platform != "win32":
            raise RuntimeError("WindowsNativeWebView2Widget поддерживается только на Windows")

        app = QApplication.instance()
        if app is None or app.platformName().lower() != "windows":
            raise RuntimeError(
                f"Native WebView2 требует Qt platform 'windows', текущий: {app.platformName() if app else None}"
            )

        dll_path = find_embedded_webview2_dll()
        if not dll_path:
            raise FileNotFoundError(
                f"Microsoft Edge WebView2 Runtime ({_detect_webview2_arch()}) не найден"
            )

        dll = ctypes.WinDLL(dll_path)
        create_fn = getattr(dll, "CreateWebViewEnvironmentWithOptionsInternal", None)
        if create_fn is None:
            raise RuntimeError("В EmbeddedBrowserWebView.dll отсутствует CreateWebViewEnvironmentWithOptionsInternal")
        create_fn.argtypes = [
            ctypes.c_bool,
            ctypes.c_int,
            ctypes.c_wchar_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
        ]
        create_fn.restype = ctypes.c_long

        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow, True)

        from ui.native_webview import _register_preview_temp_dir

        self._dll = dll
        self._create_env_fn = create_fn
        self._dll_path = dll_path
        self._ole32 = ctypes.windll.ole32
        self._ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        self._ole32.CoTaskMemFree.restype = None
        self._ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        self._ole32.CoInitializeEx.restype = ctypes.c_long

        self._env_ptr: int | None = None
        self._controller_ptr: int | None = None
        self._webview_ptr: int | None = None
        self._nav_token: int | None = None
        self._com_keepalive: list[_ComCallbackObject] = []

        self._init_started = False
        self._ready = False
        self._detached = False
        self.using_fallback = False
        self._fallback_view = None

        self._pending_html: str | None = None
        self._pending_base_dir = ""
        self._render_path: str | None = None
        self._preview_temp_dir: str | None = None
        self._webview_profile_dir: str | None = tempfile.mkdtemp(prefix="fbc_webview2_profile_")
        _register_preview_temp_dir(self._webview_profile_dir)

        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(0)

    def _activate_fallback(self, reason: str = "") -> None:
        if reason:
            logger.warning("Native WebView2 fallback (QTextBrowser): %s", reason)
        self._release_com_objects()
        if self._fallback_view is None:
            from ui.native_webview import FallbackTextPreviewWidget

            self._fallback_view = FallbackTextPreviewWidget(self)
            self._fallback_view.inspect_element_clicked.connect(self.inspect_element_clicked.emit)
            self._layout.addWidget(self._fallback_view)
        self.using_fallback = True
        if self._pending_html is not None:
            html_text, base_dir = self._pending_html, self._pending_base_dir
            self._pending_html = None
            self._fallback_view.set_preview_html(html_text, base_dir)

    def _schedule_fallback(self, reason: str) -> None:
        wref = weakref.ref(self)

        def _run():
            obj = wref()
            if obj is not None and not obj._detached:
                obj._activate_fallback(reason)

        QTimer.singleShot(0, _run)

    def _start_initialization(self) -> None:
        if self._init_started or self._detached or self.using_fallback:
            return
        hwnd = int(self.winId())
        if not hwnd:
            return
        self._init_started = True
        self._host_hwnd = hwnd

        # WebView2 требует инициализированный COM STA (иначе 0x800401F0 CO_E_NOTINITIALIZED).
        try:
            self._ole32.CoInitializeEx(None, _COINIT_APARTMENTTHREADED)
        except Exception as e:
            logger.debug("CoInitializeEx warning: %s", e)

        env_cb = _ComCallbackObject(
            (ctypes.c_long, ctypes.c_void_p),
            self._on_environment_created,
        )
        self._com_keepalive.append(env_cb)
        try:
            hr = self._create_env_fn(
                False,
                0,
                self._webview_profile_dir,
                None,
                env_cb.ptr,
            )
        except Exception as e:
            self._activate_fallback(f"CreateWebViewEnvironmentWithOptionsInternal exception: {e}")
            return
        if hr < 0:
            self._activate_fallback(f"CreateWebViewEnvironmentWithOptionsInternal failed: HRESULT=0x{hr & 0xFFFFFFFF:08X}")

    def _on_environment_created(self, hr: int, env_ptr: int) -> int:
        if self._detached or self.using_fallback:
            return _S_OK
        if hr < 0 or not env_ptr:
            self._schedule_fallback(f"Environment creation failed: 0x{hr & 0xFFFFFFFF:08X}")
            return _S_OK

        self._env_ptr = int(env_ptr)
        # Удерживаем AddRef на environment до teardown
        try:
            addref = _com_vtable_fn(self._env_ptr, 1, ctypes.c_ulong)
            addref(self._env_ptr)
        except (OSError, ctypes.ArgumentError, ValueError) as exc:
            logger.debug("Ошибка COM AddRef для WebView2 environment: %s", exc)

        ctrl_cb = _ComCallbackObject(
            (ctypes.c_long, ctypes.c_void_p),
            self._on_controller_created,
        )
        self._com_keepalive.append(ctrl_cb)
        try:
            create_ctrl = _com_vtable_fn(
                self._env_ptr,
                VTBL_ENV_CREATE_CONTROLLER,
                ctypes.c_long,
                ctypes.c_void_p,
                ctypes.c_void_p,
            )
            res = create_ctrl(self._env_ptr, ctypes.c_void_p(self._host_hwnd), ctrl_cb.ptr)
            if res < 0:
                self._schedule_fallback(f"CreateCoreWebView2Controller failed: 0x{res & 0xFFFFFFFF:08X}")
        except Exception as e:
            self._schedule_fallback(f"CreateCoreWebView2Controller error: {e}")
        return _S_OK

    def _on_controller_created(self, hr: int, controller_ptr: int) -> int:
        if self._detached or self.using_fallback:
            return _S_OK
        if hr < 0 or not controller_ptr:
            self._schedule_fallback(f"Controller creation failed: 0x{hr & 0xFFFFFFFF:08X}")
            return _S_OK

        self._controller_ptr = int(controller_ptr)
        try:
            addref = _com_vtable_fn(self._controller_ptr, 1, ctypes.c_ulong)
            addref(self._controller_ptr)

            wv_out = ctypes.c_void_p(0)
            get_wv = _com_vtable_fn(
                self._controller_ptr,
                VTBL_CTRL_GET_CORE_WEBVIEW2,
                ctypes.c_long,
                ctypes.POINTER(ctypes.c_void_p),
            )
            if get_wv(self._controller_ptr, ctypes.byref(wv_out)) < 0 or not wv_out.value:
                raise RuntimeError("get_CoreWebView2 failed")
            self._webview_ptr = int(wv_out.value)

            # Fail-closed: отключаем JS и интерактивные браузерные функции
            if not self._configure_security_settings():
                raise RuntimeError("Failed to disable JavaScript in WebView2 settings")

            # Fail-closed: устанавливаем перехватчик NavigationStarting
            if not self._install_navigation_starting_guard():
                raise RuntimeError("Failed to install WebView2 NavigationStarting guard")

            put_vis = _com_vtable_fn(self._controller_ptr, VTBL_CTRL_PUT_IS_VISIBLE, ctypes.c_long, ctypes.c_int)
            put_vis(self._controller_ptr, 1)
            self._ready = True
            self._sync_bounds()
            if self._pending_html is not None:
                html_text, base_dir = self._pending_html, self._pending_base_dir
                self._pending_html = None
                wref = weakref.ref(self)

                def _load_pending(h=html_text, b=base_dir):
                    obj = wref()
                    if obj is not None and not obj._detached:
                        obj.set_preview_html(h, b)

                QTimer.singleShot(0, _load_pending)
        except Exception as e:
            self._schedule_fallback(str(e))
        return _S_OK

    def _configure_security_settings(self) -> bool:
        if not self._webview_ptr:
            return False
        settings_out = ctypes.c_void_p(0)
        get_settings = _com_vtable_fn(
            self._webview_ptr,
            VTBL_WV2_GET_SETTINGS,
            ctypes.c_long,
            ctypes.POINTER(ctypes.c_void_p),
        )
        if get_settings(self._webview_ptr, ctypes.byref(settings_out)) < 0 or not settings_out.value:
            return False
        settings_ptr = int(settings_out.value)
        try:
            # Обязательное отключение JS (fail-closed)
            put_js = _com_vtable_fn(settings_ptr, VTBL_SETTINGS_PUT_IS_SCRIPT_ENABLED, ctypes.c_long, ctypes.c_int)
            if put_js(settings_ptr, 0) < 0:
                return False
            # Дополнительное ужесточение (best-effort)
            for slot in (
                VTBL_SETTINGS_PUT_IS_WEB_MESSAGE_ENABLED,
                VTBL_SETTINGS_PUT_ARE_DEFAULT_SCRIPT_DIALOGS_ENABLED,
                VTBL_SETTINGS_PUT_IS_STATUS_BAR_ENABLED,
                VTBL_SETTINGS_PUT_ARE_DEV_TOOLS_ENABLED,
                VTBL_SETTINGS_PUT_ARE_DEFAULT_CONTEXT_MENUS_ENABLED,
            ):
                try:
                    setter = _com_vtable_fn(settings_ptr, slot, ctypes.c_long, ctypes.c_int)
                    setter(settings_ptr, 0)
                except (OSError, ctypes.ArgumentError, ValueError) as exc:
                    logger.debug("Не удалось применить настройку безопасности WebView2 (slot=%s): %s", slot, exc)
            return True
        finally:
            _com_release(settings_ptr)

    def _install_navigation_starting_guard(self) -> bool:
        if not self._webview_ptr:
            return False
        nav_cb = _ComCallbackObject(
            (ctypes.c_void_p, ctypes.c_void_p),
            self._on_navigation_starting,
        )
        self._com_keepalive.append(nav_cb)
        token = ctypes.c_int64(0)
        add_nav = _com_vtable_fn(
            self._webview_ptr,
            VTBL_WV2_ADD_NAV_STARTING,
            ctypes.c_long,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_int64),
        )
        if add_nav(self._webview_ptr, nav_cb.ptr, ctypes.byref(token)) < 0:
            return False
        self._nav_token = int(token.value)
        return True

    def _evaluate_navigation_url(self, raw_url: str) -> bool:
        """Проверяет допустимость URL навигации и перехватывает versto-inspect://<section>."""
        from ui.native_webview import _extract_inspect_section, _is_preview_url_allowed

        inspect_sec = _extract_inspect_section(raw_url)
        if inspect_sec:
            QTimer.singleShot(0, lambda s=inspect_sec: self.inspect_element_clicked.emit(s))
            return False
        if str(raw_url or "").strip().lower() == "about:blank":
            return True
        return _is_preview_url_allowed(raw_url, self._preview_temp_dir)

    def _on_navigation_starting(self, _sender_ptr: int, args_ptr: int) -> int:
        if not args_ptr:
            return _S_OK
        uri_ptr = ctypes.c_void_p(0)
        raw_url = ""
        try:
            get_uri = _com_vtable_fn(args_ptr, VTBL_NAV_ARGS_GET_URI, ctypes.c_long, ctypes.POINTER(ctypes.c_void_p))
            if get_uri(args_ptr, ctypes.byref(uri_ptr)) >= 0 and uri_ptr.value:
                raw_url = ctypes.wstring_at(uri_ptr.value)
        finally:
            if uri_ptr.value:
                self._ole32.CoTaskMemFree(uri_ptr.value)

        allowed = self._evaluate_navigation_url(raw_url)
        if not allowed:
            try:
                put_cancel = _com_vtable_fn(args_ptr, VTBL_NAV_ARGS_PUT_CANCEL, ctypes.c_long, ctypes.c_int)
                put_cancel(args_ptr, 1)
            except Exception as e:
                logger.debug("Не удалось отменить навигацию WebView2: %s", e)
        return _S_OK

    def _sync_bounds(self) -> None:
        if not self._ready or not self._controller_ptr or self._detached:
            return
        try:
            dpr = float(self.devicePixelRatioF() or 1.0)
            w = max(1, int(round(self.width() * dpr)))
            h = max(1, int(round(self.height() * dpr)))
            rect = _WinRect(0, 0, w, h)
            put_bounds = _com_vtable_fn(self._controller_ptr, VTBL_CTRL_PUT_BOUNDS, ctypes.c_long, _WinRect)
            put_bounds(self._controller_ptr, rect)
        except Exception as e:
            logger.debug("Ошибка синхронизации размеров native WebView2: %s", e)

    def showEvent(self, event):
        super().showEvent(event)
        if not self._init_started and not self.using_fallback and not self._detached:
            self._start_initialization()
        self._sync_bounds()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_bounds()

    def moveEvent(self, event):
        super().moveEvent(event)
        if self._ready and self._controller_ptr and not self._detached:
            try:
                notify = _com_vtable_fn(self._controller_ptr, VTBL_CTRL_NOTIFY_POS_CHANGED, ctypes.c_long)
                notify(self._controller_ptr)
            except (OSError, ctypes.ArgumentError, ValueError) as exc:
                logger.debug("Ошибка NotifyParentWindowPositionChanged WebView2: %s", exc)

    def _navigate_uri(self, uri: str) -> None:
        if not self._webview_ptr or self._detached:
            return
        nav_fn = _com_vtable_fn(self._webview_ptr, VTBL_WV2_NAVIGATE, ctypes.c_long, ctypes.c_wchar_p)
        hr = nav_fn(self._webview_ptr, uri)
        if hr < 0:
            raise OSError(f"WebView2 Navigate failed: HRESULT=0x{hr & 0xFFFFFFFF:08X}")

    def set_preview_html(self, html_text, base_dir=""):
        if self.using_fallback and self._fallback_view is not None:
            self._fallback_view.set_preview_html(html_text, base_dir)
            return
        if self._detached:
            return
        if not self._ready:
            self._pending_html = html_text
            self._pending_base_dir = base_dir
            if self.isVisible() and not self._init_started:
                self._start_initialization()
            return
        try:
            from ui.native_webview import _register_preview_temp_dir, _stage_isolated_preview

            if not self._preview_temp_dir or not os.path.isdir(self._preview_temp_dir):
                self._preview_temp_dir = tempfile.mkdtemp(prefix="fbc_preview_")
                _register_preview_temp_dir(self._preview_temp_dir)
            render_path, _read_root = _stage_isolated_preview(self._preview_temp_dir, html_text, base_dir)
            self._render_path = render_path
            file_uri = Path(os.path.abspath(render_path)).as_uri()
            self._navigate_uri(file_uri)
        except Exception as e:
            self._activate_fallback(f"staging/navigation failed: {e}")
            if self._fallback_view is not None:
                self._fallback_view.set_preview_html(html_text, base_dir)

    def scroll_to_anchor(self, anchor_id: str):
        clean = str(anchor_id or "").lstrip("#")
        if not clean:
            return
        if self.using_fallback and self._fallback_view is not None:
            self._fallback_view.scroll_to_anchor(clean)
            return
        if not self._ready or not self._webview_ptr or not self._render_path:
            return
        try:
            qurl = QUrl.fromLocalFile(os.path.abspath(self._render_path))
            qurl.setFragment(clean)
            self._navigate_uri(qurl.toString())
        except Exception as e:
            logger.debug("Ошибка прокрутки native WebView2 к якорю #%s: %s", clean, e)

    def _release_com_objects(self) -> None:
        self._ready = False
        if self._webview_ptr and self._nav_token is not None:
            try:
                rem_nav = _com_vtable_fn(self._webview_ptr, VTBL_WV2_REMOVE_NAV_STARTING, ctypes.c_long, ctypes.c_int64)
                rem_nav(self._webview_ptr, self._nav_token)
            except (OSError, ctypes.ArgumentError, ValueError) as exc:
                logger.debug("Ошибка снятия NavigationStarting в WebView2: %s", exc)
            self._nav_token = None
        if self._controller_ptr:
            try:
                close_fn = _com_vtable_fn(self._controller_ptr, VTBL_CTRL_CLOSE, ctypes.c_long)
                close_fn(self._controller_ptr)
            except Exception as e:
                logger.debug("Ошибка Close native WebView2 controller: %s", e)
        _com_release(self._webview_ptr)
        self._webview_ptr = None
        _com_release(self._controller_ptr)
        self._controller_ptr = None
        _com_release(self._env_ptr)
        self._env_ptr = None
        for cb in self._com_keepalive:
            cb.release_owner()
        self._com_keepalive.clear()

    def _detach_native_view(self, *args):
        if self._detached:
            return
        self._detached = True
        self._release_com_objects()
        self._render_path = None
        from ui.native_webview import _cleanup_preview_temp_dir

        _cleanup_preview_temp_dir(self._preview_temp_dir)
        self._preview_temp_dir = None
        _cleanup_preview_temp_dir(self._webview_profile_dir)
        self._webview_profile_dir = None

    def closeEvent(self, event):
        self._detach_native_view()
        super().closeEvent(event)
