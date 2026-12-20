"""Нативная интеграция безрамочного окна (macOS Full-Size Content View, Windows DWM / Snap Layouts)."""

from __future__ import annotations

import os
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


def start_native_macos_window_drag(window) -> bool:
    """Запускает нативное перетаскивание окна macOS через -[NSWindow performWindowDragWithEvent:].

    AppKit требует строго NSEventTypeLeftMouseDown (1); при NSEventTypeLeftMouseDragged (6)
    метод performWindowDragWithEvent: игнорируется системой.
    """
    if sys.platform != "darwin" or is_offscreen_platform() or window is None:
        return False
    try:
        import ctypes

        objc = ctypes.cdll.LoadLibrary("/usr/lib/libobjc.A.dylib")
        objc_get_class = objc.objc_getClass
        objc_get_class.restype = ctypes.c_void_p
        objc_get_class.argtypes = [ctypes.c_char_p]

        sel_register = objc.sel_registerName
        sel_register.restype = ctypes.c_void_p
        sel_register.argtypes = [ctypes.c_char_p]

        msg_id = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(
            ("objc_msgSend", objc)
        )
        msg_ulong = ctypes.CFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p, ctypes.c_void_p)(
            ("objc_msgSend", objc)
        )
        msg_void_id = ctypes.CFUNCTYPE(
            None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p
        )(("objc_msgSend", objc))

        ns_view_ptr = int(window.winId())
        if not ns_view_ptr:
            return False

        ns_window = msg_id(ctypes.c_void_p(ns_view_ptr), sel_register(b"window"))
        if not ns_window:
            return False

        ns_app_cls = objc_get_class(b"NSApplication")
        if not ns_app_cls:
            return False
        ns_app = msg_id(ctypes.c_void_p(ns_app_cls), sel_register(b"sharedApplication"))
        if not ns_app:
            return False
        ns_event = msg_id(ctypes.c_void_p(ns_app), sel_register(b"currentEvent"))
        if not ns_event:
            return False

        # AppKit performWindowDragWithEvent: принимает только NSEventTypeLeftMouseDown (1)
        event_type = msg_ulong(ctypes.c_void_p(ns_event), sel_register(b"type"))
        if event_type != 1:
            return False

        msg_void_id(
            ctypes.c_void_p(ns_window),
            sel_register(b"performWindowDragWithEvent:"),
            ctypes.c_void_p(ns_event),
        )
        return True
    except Exception as exc:
        logger.debug("Не удалось запустить нативное перетаскивание окна macOS: %s", exc)
        return False


def _configure_windows_dwm_frame(window) -> bool:
    """Расширяет DWM-рамку на клиентскую область для сохранения тени и Aero Snap в Windows."""
    if sys.platform != "win32" or is_offscreen_platform():
        return False
    try:
        import ctypes
        from ctypes import wintypes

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

        gwl_style = -16
        ws_thickframe = 0x00040000
        ws_maximizebox = 0x00010000
        ws_minimizebox = 0x00020000
        ws_caption = 0x00C00000

        style = user32.GetWindowLongW(wintypes.HWND(hwnd), gwl_style)
        new_style = style | ws_thickframe | ws_maximizebox | ws_minimizebox | ws_caption
        if new_style != style:
            user32.SetWindowLongW(wintypes.HWND(hwnd), gwl_style, new_style)

        margins = _MARGINS(1, 1, 1, 1)
        dwmapi.DwmExtendFrameIntoClientArea(wintypes.HWND(hwnd), ctypes.byref(margins))

        swp_flags = 0x0001 | 0x0002 | 0x0004 | 0x0020  # NOSIZE | NOMOVE | NOZORDER | FRAMECHANGED
        user32.SetWindowPos(wintypes.HWND(hwnd), 0, 0, 0, 0, 0, swp_flags)
        return True
    except Exception as exc:
        logger.debug("Не удалось настроить DWM-рамку Windows: %s", exc)
        return False


class FramelessWindowMixin:
    """Миксин нативного безрамочного окна для MainWindow.

    На macOS использует NSWindowStyleMaskFullSizeContentView + titlebarAppearsTransparent
    (сохраняются системные traffic lights, тень и Mission Control).
    На Windows использует WM_NCCALCSIZE + WM_NCHITTEST + DwmExtendFrameIntoClientArea
    (сохраняются Aero Snap, Snap Layouts на кнопке Maximize и системная тень).
    В offscreen/Linux безопасно работает как no-op со стандартным окном.
    """

    def _init_frameless_state(self) -> None:
        self._native_chrome_applied = False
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
            elif sys.platform == "win32":
                _configure_windows_dwm_frame(self)
        titlebar = getattr(self, "unified_titlebar", None)
        if titlebar is not None and hasattr(titlebar, "sync_window_state"):
            titlebar.sync_window_state()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            titlebar = getattr(self, "unified_titlebar", None)
            if titlebar is not None and hasattr(titlebar, "sync_window_state"):
                titlebar.sync_window_state()

    def nativeEvent(self, eventType, message):
        if sys.platform == "win32" and not is_offscreen_platform():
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
