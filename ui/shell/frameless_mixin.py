"""Нативная интеграция безрамочного окна (macOS Full-Size Content View, Windows DWM / Snap Layouts)."""

from __future__ import annotations

import os
import platform
import sys

from PyQt6.QtCore import QEvent, QPoint, Qt
from PyQt6.QtWidgets import QApplication

from core.logger import get_logger

logger = get_logger("app")

_RESIZE_BORDER_PX = 6


def is_offscreen_platform() -> bool:
    """Возвращает True, если Qt запущен в headless/offscreen-режиме (CI, unit-тесты)."""
    env_plat = os.environ.get("QT_QPA_PLATFORM", "").strip().lower()
    if env_plat in ("offscreen", "minimal", "minimalegl"):
        return True
    app = QApplication.instance()
    if app is not None:
        try:
            pname = str(app.platformName() or "").strip().lower()
            if pname in ("offscreen", "minimal", "minimalegl"):
                return True
        except Exception:
            pass
    return False


def is_windows_arm64() -> bool:
    """Возвращает True на Windows ARM64."""
    if sys.platform != "win32":
        return False
    arch_candidates = (
        platform.machine(),
        os.environ.get("PROCESSOR_ARCHITECTURE", ""),
        os.environ.get("PROCESSOR_ARCHITEW6432", ""),
    )
    return any(str(val or "").strip().lower() in ("arm64", "aarch64") for val in arch_candidates)


def supports_windows_custom_frame() -> bool:
    """Возвращает True, если на Windows безопасно включать кастомный DWM-titlebar (WM_NCCALCSIZE/nativeEvent).

    На Windows ARM64 переопределение QWidget.nativeEvent в PyQt6 приводит к access violation
    (0xC0000005 / 0xC000041D) внутри SIP-трамплина QtCore.pyd при обработке WndProc,
    поэтому на ARM64 используется стандартная системная рамка Windows с DWM dark mode.
    """
    return sys.platform == "win32" and not is_windows_arm64() and not is_offscreen_platform()


def _bind_windows_dwm_signatures(user32, dwmapi) -> None:
    """Явно задаёт argtypes/restype для Win32 API (исключает усечение 64-битных HWND/HMONITOR)."""
    import ctypes

    if user32 is not None:
        user32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.GetWindowLongW.restype = ctypes.c_int32
        user32.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int32]
        user32.SetWindowLongW.restype = ctypes.c_int32
        user32.SetWindowPos.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint32,
        ]
        user32.SetWindowPos.restype = ctypes.c_int
        user32.IsZoomed.argtypes = [ctypes.c_void_p]
        user32.IsZoomed.restype = ctypes.c_int
        user32.MonitorFromWindow.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        user32.MonitorFromWindow.restype = ctypes.c_void_p
        user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        user32.GetMonitorInfoW.restype = ctypes.c_int

    if dwmapi is not None:
        dwmapi.DwmExtendFrameIntoClientArea.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        dwmapi.DwmExtendFrameIntoClientArea.restype = ctypes.c_int32
        dwmapi.DwmSetWindowAttribute.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.c_uint32,
        ]
        dwmapi.DwmSetWindowAttribute.restype = ctypes.c_int32


def apply_windows_immersive_dark_mode(window, dark: bool) -> bool:
    """Синхронизирует тёмную системную рамку окна Windows (DWMWA_USE_IMMERSIVE_DARK_MODE)."""
    if sys.platform != "win32" or is_offscreen_platform():
        return False
    try:
        import ctypes

        hwnd = int(window.winId())
        if not hwnd:
            return False

        dwmapi = ctypes.windll.dwmapi
        _bind_windows_dwm_signatures(None, dwmapi)

        value = ctypes.c_int(1 if dark else 0)
        # DWMWA_USE_IMMERSIVE_DARK_MODE = 20 (Windows 10 2004+ / Windows 11), 19 (Windows 10 1809–1909)
        for attr in (20, 19):
            hr = dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd),
                attr,
                ctypes.byref(value),
                ctypes.sizeof(value),
            )
            if hr == 0:
                return True
        return False
    except Exception as exc:
        logger.debug("Не удалось применить DWM dark mode для окна Windows: %s", exc)
        return False


def _configure_macos_unified_titlebar(window) -> bool:
    """Включает нативный прозрачный titlebar macOS с сохранением кнопок светофора и тени окна."""
    if sys.platform != "darwin" or is_offscreen_platform():
        return False
    try:
        import ctypes

        objc = ctypes.cdll.LoadLibrary("/usr/lib/libobjc.A.dylib")
        sel_register = objc.sel_registerName
        sel_register.restype = ctypes.c_void_p
        sel_register.argtypes = [ctypes.c_char_p]

        msg_id = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(
            ("objc_msgSend", objc)
        )

        ns_view_ptr = int(window.winId())
        if not ns_view_ptr:
            return False

        ns_window = msg_id(ctypes.c_void_p(ns_view_ptr), sel_register(b"window"))
        if not ns_window:
            return False

        # styleMask |= NSWindowStyleMaskFullSizeContentView (1 << 15)
        msg_uint = ctypes.CFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p, ctypes.c_void_p)(
            ("objc_msgSend", objc)
        )
        cur_mask = msg_uint(ctypes.c_void_p(ns_window), sel_register(b"styleMask"))
        full_size_bit = 1 << 15
        if not (cur_mask & full_size_bit):
            msg_set_uint = ctypes.CFUNCTYPE(
                None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong
            )(("objc_msgSend", objc))
            msg_set_uint(
                ctypes.c_void_p(ns_window),
                sel_register(b"setStyleMask:"),
                cur_mask | full_size_bit,
            )

        # titlebarAppearsTransparent = YES
        msg_set_bool = ctypes.CFUNCTYPE(
            None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_bool
        )(("objc_msgSend", objc))
        msg_set_bool(
            ctypes.c_void_p(ns_window),
            sel_register(b"setTitlebarAppearsTransparent:"),
            True,
        )

        # titleVisibility = NSWindowTitleHidden (1)
        msg_set_long = ctypes.CFUNCTYPE(
            None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_long
        )(("objc_msgSend", objc))
        msg_set_long(
            ctypes.c_void_p(ns_window),
            sel_register(b"setTitleVisibility:"),
            1,
        )

        # Окно остаётся перемещаемым; drag за фон всего окна отключён (тащим строго за UnifiedTitlebar)
        msg_set_bool(
            ctypes.c_void_p(ns_window),
            sel_register(b"setMovable:"),
            True,
        )
        msg_set_bool(
            ctypes.c_void_p(ns_window),
            sel_register(b"setMovableByWindowBackground:"),
            False,
        )
        return True
    except Exception as exc:
        logger.debug("Не удалось настроить нативный titlebar macOS: %s", exc)
        return False


_MACOS_RESIZE_EDGE_PX = 4.0
_MACOS_TRAFFIC_LIGHTS_WIDTH = 76.0


class _MacOSTitlebarDragMonitor:
    """AppKit local event monitor для надёжного перетаскивания окна за UnifiedTitlebar на macOS.

    Перехватывает LeftMouseDown / LeftMouseDragged / LeftMouseUp на уровне NSApplication
    до того, как NSTitlebarContainerView (верхние ~28 pt справа от traffic lights) или
    сломанный на macOS 27.2/27.3 -[NSWindow performWindowDragWithEvent:] успеют проглотить жест,
    и перемещает окно напрямую через -[NSWindow setFrameOrigin:].
    """

    def __init__(self, window) -> None:
        import weakref

        self._window_ref = weakref.ref(window)
        self._monitor = None
        self._dragging = False
        self._start_mouse = None
        self._start_origin = None
        self._ns_window = None
        self._NSEvent = None
        self._NSMakePoint = None

    def install(self) -> bool:
        if sys.platform != "darwin" or is_offscreen_platform():
            return False
        if self._monitor is not None:
            return True
        win = self._window_ref()
        if win is None:
            return False
        try:
            import objc
            from AppKit import (
                NSEvent,
                NSEventMaskLeftMouseDown,
                NSEventMaskLeftMouseDragged,
                NSEventMaskLeftMouseUp,
            )
            from Foundation import NSMakePoint

            wid = int(win.winId())
            if not wid:
                return False
            ns_view = objc.objc_object(c_void_p=wid)
            ns_window = ns_view.window() if ns_view is not None else None
            if ns_window is None:
                return False

            self._ns_window = ns_window
            self._NSEvent = NSEvent
            self._NSMakePoint = NSMakePoint

            mask = (
                NSEventMaskLeftMouseDown
                | NSEventMaskLeftMouseDragged
                | NSEventMaskLeftMouseUp
            )
            self._monitor = NSEvent.addLocalMonitorForEventsMatchingMask_handler_(
                mask, self._handle_event
            )
            return self._monitor is not None
        except Exception as exc:
            logger.debug("Не удалось установить AppKit drag monitor macOS: %s", exc)
            self._monitor = None
            return False

    def uninstall(self) -> None:
        self._dragging = False
        self._start_mouse = None
        self._start_origin = None
        mon = self._monitor
        self._monitor = None
        if mon is not None and self._NSEvent is not None:
            try:
                self._NSEvent.removeMonitor_(mon)
            except Exception as exc:
                logger.debug("Ошибка снятия AppKit drag monitor macOS: %s", exc)
        self._ns_window = None

    def _is_point_in_draggable_titlebar(self, win, ns_window, loc) -> bool:
        if win.isFullScreen():
            return False
        if QApplication.activePopupWidget() is not None or QApplication.activeModalWidget() is not None:
            return False
        titlebar = getattr(win, "unified_titlebar", None)
        if titlebar is None or not titlebar.isVisible():
            return False

        frame = ns_window.frame()
        win_w = float(frame.size.width)
        win_h = float(frame.size.height)
        x = float(loc.x)
        top_y = win_h - float(loc.y)

        # Оставляем системный ресайз по верхнему и боковым краям окна
        if (
            top_y < _MACOS_RESIZE_EDGE_PX
            or x < _MACOS_RESIZE_EDGE_PX
            or x > win_w - _MACOS_RESIZE_EDGE_PX
        ):
            return False

        # В Qt 6.10 QMainWindow с ExpandedClientAreaHint смещает centralWidget/UnifiedTitlebar
        # вниз на высоту системного safe-area (обычно 32 pt), оставляя верхнюю полосу 0..tb_top
        # под кнопки светофора и пустую область заголовка справа от них.
        tb_top = float(titlebar.mapTo(win, QPoint(0, 0)).y())
        if top_y < tb_top:
            return x >= _MACOS_TRAFFIC_LIGHTS_WIDTH

        win_pt = QPoint(int(round(x)), int(round(top_y)))
        tb_pt = titlebar.mapFrom(win, win_pt)
        return bool(titlebar.is_draggable_at(tb_pt))

    def _handle_event(self, event):
        try:
            ev_type = int(event.type())
            # NSEventTypeLeftMouseDown = 1, NSEventTypeLeftMouseUp = 2, NSEventTypeLeftMouseDragged = 6
            if ev_type == 1:
                self._dragging = False
                win = self._window_ref()
                ns_window = self._ns_window
                if win is None or ns_window is None:
                    return event
                ev_win = event.window()
                if ev_win is None or ev_win != ns_window:
                    return event
                loc = event.locationInWindow()
                if not self._is_point_in_draggable_titlebar(win, ns_window, loc):
                    return event

                click_count = int(event.clickCount())
                if click_count == 2:
                    ns_window.performZoom_(None)
                    return None
                if click_count == 1:
                    if not ns_window.isKeyWindow():
                        ns_window.makeKeyAndOrderFront_(None)
                    m_loc = self._NSEvent.mouseLocation()
                    f_org = ns_window.frame().origin
                    self._start_mouse = (float(m_loc.x), float(m_loc.y))
                    self._start_origin = (float(f_org.x), float(f_org.y))
                    self._dragging = True
                    return None
                return event

            if ev_type == 6:
                if not self._dragging or self._start_mouse is None or self._start_origin is None:
                    return event
                ns_window = self._ns_window
                if ns_window is None or not (int(self._NSEvent.pressedMouseButtons()) & 1):
                    self._dragging = False
                    return event
                cur = self._NSEvent.mouseLocation()
                dx = float(cur.x) - self._start_mouse[0]
                dy = float(cur.y) - self._start_mouse[1]
                ns_window.setFrameOrigin_(
                    self._NSMakePoint(
                        self._start_origin[0] + dx,
                        self._start_origin[1] + dy,
                    )
                )
                return None

            if ev_type == 2:
                if self._dragging:
                    self._dragging = False
                    return None
                return event
        except Exception as exc:
            self._dragging = False
            logger.debug("Ошибка в AppKit drag monitor macOS: %s", exc)
        return event


def _configure_windows_dwm_frame(window) -> bool:
    """Расширяет DWM-рамку на клиентскую область для сохранения тени и Aero Snap в Windows."""
    if not supports_windows_custom_frame():
        return False
    try:
        import ctypes

        class _MARGINS(ctypes.Structure):
            _fields_ = [
                ("cxLeftWidth", ctypes.c_int),
                ("cxRightWidth", ctypes.c_int),
                ("cyTopHeight", ctypes.c_int),
                ("cyBottomHeight", ctypes.c_int),
            ]

        hwnd = int(window.winId())
        if not hwnd:
            return False

        user32 = ctypes.windll.user32
        dwmapi = ctypes.windll.dwmapi
        _bind_windows_dwm_signatures(user32, dwmapi)

        hwnd_arg = ctypes.c_void_p(hwnd)
        gwl_style = -16
        ws_thickframe = 0x00040000
        ws_maximizebox = 0x00010000
        ws_minimizebox = 0x00020000
        ws_caption = 0x00C00000

        style = user32.GetWindowLongW(hwnd_arg, gwl_style)
        new_style = style | ws_thickframe | ws_maximizebox | ws_minimizebox | ws_caption
        if new_style != style:
            user32.SetWindowLongW(hwnd_arg, gwl_style, new_style)

        margins = _MARGINS(1, 1, 1, 1)
        dwmapi.DwmExtendFrameIntoClientArea(hwnd_arg, ctypes.byref(margins))

        swp_flags = 0x0001 | 0x0002 | 0x0004 | 0x0020  # NOSIZE | NOMOVE | NOZORDER | FRAMECHANGED
        user32.SetWindowPos(hwnd_arg, None, 0, 0, 0, 0, swp_flags)
        return True
    except Exception as exc:
        logger.debug("Не удалось настроить DWM-рамку Windows: %s", exc)
        return False


class FramelessWindowMixin:
    """Миксин нативного безрамочного окна для MainWindow.

    На macOS использует NSWindowStyleMaskFullSizeContentView + titlebarAppearsTransparent
    (сохраняются системные traffic lights, тень и Mission Control).
    На Windows x64 использует WM_NCCALCSIZE + WM_NCHITTEST + DwmExtendFrameIntoClientArea
    (сохраняются Aero Snap, Snap Layouts на кнопке Maximize и системная тень).
    На Windows ARM64 не переопределяет nativeEvent (избегает краша SIP в QtCore.pyd)
    и использует стандартный заголовок Windows с DWMWA_USE_IMMERSIVE_DARK_MODE.
    В offscreen/Linux безопасно работает как no-op со стандартным окном.
    """

    def _init_frameless_state(self) -> None:
        self._native_chrome_applied = False
        self._macos_drag_monitor = None
        if sys.platform == "darwin" and not is_offscreen_platform():
            extra = Qt.WindowType(0)
            if hasattr(Qt.WindowType, "ExpandedClientAreaHint"):
                extra |= Qt.WindowType.ExpandedClientAreaHint
            if hasattr(Qt.WindowType, "NoTitleBarBackgroundHint"):
                extra |= Qt.WindowType.NoTitleBarBackgroundHint
            if extra:
                self.setWindowFlags(self.windowFlags() | extra)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not getattr(self, "_native_chrome_applied", False) and not is_offscreen_platform():
            self._native_chrome_applied = True
            if sys.platform == "darwin":
                _configure_macos_unified_titlebar(self)
                monitor = _MacOSTitlebarDragMonitor(self)
                if monitor.install():
                    self._macos_drag_monitor = monitor
            elif sys.platform == "win32":
                if supports_windows_custom_frame():
                    _configure_windows_dwm_frame(self)
                apply_windows_immersive_dark_mode(
                    self,
                    getattr(self, "_current_eff_mode", "dark") == "dark",
                )
        titlebar = getattr(self, "unified_titlebar", None)
        if titlebar is not None and hasattr(titlebar, "sync_window_state"):
            titlebar.sync_window_state()

    def closeEvent(self, event) -> None:
        super().closeEvent(event)
        if event.isAccepted():
            monitor = getattr(self, "_macos_drag_monitor", None)
            if monitor is not None:
                monitor.uninstall()
                self._macos_drag_monitor = None

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            titlebar = getattr(self, "unified_titlebar", None)
            if titlebar is not None and hasattr(titlebar, "sync_window_state"):
                titlebar.sync_window_state()

    if sys.platform == "win32" and not is_windows_arm64():
        def nativeEvent(self, eventType, message):
            if not is_offscreen_platform():
                handled, result = self._handle_windows_native_event(eventType, message)
                if handled:
                    return True, result
            return super().nativeEvent(eventType, message)

    def _handle_windows_native_event(self, eventType, message) -> tuple[bool, int]:
        """Обрабатывает WM_NCCALCSIZE и WM_NCHITTEST на Windows (включая Snap Layouts)."""
        try:
            et = bytes(eventType) if not isinstance(eventType, (bytes, bytearray)) else eventType
            if et != b"windows_generic_MSG":
                return False, 0

            import ctypes
            from ctypes import wintypes

            class _MSG(ctypes.Structure):
                _fields_ = [
                    ("hWnd", wintypes.HWND),
                    ("message", wintypes.UINT),
                    ("wParam", wintypes.WPARAM),
                    ("lParam", wintypes.LPARAM),
                    ("time", wintypes.DWORD),
                    ("pt", wintypes.POINT),
                ]

            class _NCCALCSIZE_PARAMS(ctypes.Structure):
                _fields_ = [("rgrc", wintypes.RECT * 3), ("lppos", ctypes.c_void_p)]

            class _MONITORINFO(ctypes.Structure):
                _fields_ = [
                    ("cbSize", wintypes.DWORD),
                    ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT),
                    ("dwFlags", wintypes.DWORD),
                ]

            msg = _MSG.from_address(int(message))
            wm_nccalcsize = 0x0083
            wm_nchittest = 0x0084

            if msg.message == wm_nccalcsize and msg.wParam:
                params = _NCCALCSIZE_PARAMS.from_address(msg.lParam)
                user32 = ctypes.windll.user32
                _bind_windows_dwm_signatures(user32, None)
                if user32.IsZoomed(msg.hWnd):
                    monitor = user32.MonitorFromWindow(msg.hWnd, 2)  # MONITOR_DEFAULTTONEAREST
                    if monitor:
                        mi = _MONITORINFO()
                        mi.cbSize = ctypes.sizeof(_MONITORINFO)
                        if user32.GetMonitorInfoW(monitor, ctypes.byref(mi)):
                            params.rgrc[0].left = mi.rcWork.left
                            params.rgrc[0].top = mi.rcWork.top
                            params.rgrc[0].right = mi.rcWork.right
                            params.rgrc[0].bottom = mi.rcWork.bottom
                return True, 0

            if msg.message == wm_nchittest:
                x = ctypes.c_short(msg.lParam & 0xFFFF).value
                y = ctypes.c_short((msg.lParam >> 16) & 0xFFFF).value
                dpr = float(self.devicePixelRatioF() or 1.0)
                local = self.mapFromGlobal(QPoint(int(round(x / dpr)), int(round(y / dpr))))
                w = self.width()
                h = self.height()
                b = _RESIZE_BORDER_PX

                if not self.isMaximized():
                    left = local.x() < b
                    right = local.x() >= w - b
                    top = local.y() < b
                    bottom = local.y() >= h - b
                    if top and left:
                        return True, 13  # HTTOPLEFT
                    if top and right:
                        return True, 14  # HTTOPRIGHT
                    if bottom and left:
                        return True, 16  # HTBOTTOMLEFT
                    if bottom and right:
                        return True, 17  # HTBOTTOMRIGHT
                    if left:
                        return True, 10  # HTLEFT
                    if right:
                        return True, 11  # HTRIGHT
                    if top:
                        return True, 12  # HTTOP
                    if bottom:
                        return True, 15  # HTBOTTOM

                titlebar = getattr(self, "unified_titlebar", None)
                if titlebar is not None and titlebar.isVisible():
                    tb_pos = titlebar.mapFrom(self, local)
                    if titlebar.rect().contains(tb_pos):
                        if titlebar.is_max_button_at(tb_pos):
                            return True, 9  # HTMAXBUTTON (Windows 11 Snap Layouts)
                        if titlebar.is_draggable_at(tb_pos):
                            return True, 2  # HTCAPTION
        except Exception as exc:
            logger.debug("Ошибка в Windows nativeEvent: %s", exc)
        return False, 0
