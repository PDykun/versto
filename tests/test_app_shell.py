"""Unit- и UI-тесты глобальной оболочки App Shell (Unified Titlebar, Activity Rail, Frameless Mixin)."""

from __future__ import annotations

import os
import re
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtWidgets import QApplication, QVBoxLayout, QWidget

from core.i18n import LOCALE, init_locale
from ui.pages import (
    PAGE_ABOUT_INDEX,
    PAGE_CONVERTER_INDEX,
    PAGE_LIBRARY_INDEX,
    PAGE_READER_INDEX,
    PAGE_SETTINGS_INDEX,
    PAGE_STYLES_INDEX,
)
from ui.shell import (
    ActivityRail,
    ActivityRailButton,
    BackgroundTasksRailButton,
    FramelessWindowMixin,
    UnifiedTitlebar,
    is_offscreen_platform,
)
from ui.shell.activity_rail import ACTIVITY_RAIL_WIDTH
from ui.shell.unified_titlebar import TITLEBAR_COMPACT_HEIGHT, TITLEBAR_HEIGHT
from ui.theme import build_theme_qss, init_themes

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _ensure_qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication(["test_app_shell"])
    init_locale(os.path.join(_ROOT, "locales"), os.path.join(_ROOT, "locales"))
    init_themes(os.path.join(_ROOT, "themes"), os.path.join(_ROOT, "themes"))
    return app


class TestAppShellWidgets(unittest.TestCase):
    """Изолированные тесты компонентов UnifiedTitlebar и ActivityRail."""

    @classmethod
    def setUpClass(cls):
        cls.app = _ensure_qapp()

    def test_offscreen_detection(self):
        self.assertTrue(is_offscreen_platform())

    def test_windows_arm64_detection_and_custom_frame_guard(self):
        import ctypes

        import ui.shell.frameless_mixin as fm
        from ui.shell import (
            apply_windows_immersive_dark_mode,
            is_windows_arm64,
            supports_windows_custom_frame,
        )

        # 1. На macOS/Linux is_windows_arm64 и supports_windows_custom_frame всегда False
        with patch.object(fm.sys, "platform", "darwin"):
            self.assertFalse(is_windows_arm64())
            self.assertFalse(supports_windows_custom_frame())

        # 2. На Windows x64 и ARM64 кастомный DWM-фрейм (nativeEvent) отключён
        with (
            patch.object(fm.sys, "platform", "win32"),
            patch.object(fm.platform, "machine", return_value="AMD64"),
            patch.dict(os.environ, {"PROCESSOR_ARCHITECTURE": "AMD64", "PROCESSOR_ARCHITEW6432": ""}, clear=False),
            patch.object(fm, "is_offscreen_platform", return_value=False),
        ):
            self.assertFalse(is_windows_arm64())
            self.assertFalse(supports_windows_custom_frame())

        for machine, env_arch in (("ARM64", "ARM64"), ("aarch64", ""), ("", "ARM64")):
            with (
                patch.object(fm.sys, "platform", "win32"),
                patch.object(fm.platform, "machine", return_value=machine),
                patch.dict(
                    os.environ,
                    {"PROCESSOR_ARCHITECTURE": env_arch, "PROCESSOR_ARCHITEW6432": ""},
                    clear=False,
                ),
                patch.object(fm, "is_offscreen_platform", return_value=False),
            ):
                self.assertTrue(is_windows_arm64())
                self.assertFalse(supports_windows_custom_frame())

        # 3. UnifiedTitlebar по умолчанию не рисует дублирующие кнопки окна (используется нативный заголовок ОС)
        tb_default = UnifiedTitlebar(app_name="Versto")
        self.assertIsNone(tb_default.btn_win_min)
        self.assertIsNone(tb_default.btn_win_max)
        self.assertIsNone(tb_default.btn_win_close)
        tb_default.close()

        # 4. _bind_windows_dwm_signatures явно задаёт 64-битные argtypes/restype для DwmSetWindowAttribute
        class _FnStub:
            def __init__(self):
                self.argtypes = None
                self.restype = None

        fake_dwmapi = SimpleNamespace(DwmSetWindowAttribute=_FnStub())
        fm._bind_windows_dwm_signatures(fake_dwmapi)
        self.assertEqual(
            fake_dwmapi.DwmSetWindowAttribute.argtypes,
            [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32],
        )
        self.assertEqual(fake_dwmapi.DwmSetWindowAttribute.restype, ctypes.c_int32)

        # 5. apply_windows_immersive_dark_mode пробует attr=20 и падает обратно на attr=19
        called_attrs = []

        class _DwmSetAttrStub(_FnStub):
            def __call__(self, hwnd, attr, val_ptr, val_size):
                called_attrs.append((hwnd.value, attr, val_size))
                return 0 if attr == 19 else -2147024809

        fake_dwmapi_call = SimpleNamespace(DwmSetWindowAttribute=_DwmSetAttrStub())
        fake_win = SimpleNamespace(winId=lambda: 0x123456)
        with (
            patch.object(fm.sys, "platform", "win32"),
            patch.object(fm, "is_offscreen_platform", return_value=False),
            patch.object(ctypes, "windll", SimpleNamespace(dwmapi=fake_dwmapi_call), create=True),
        ):
            self.assertTrue(apply_windows_immersive_dark_mode(fake_win, True))
        self.assertEqual([a for _, a, _ in called_attrs], [20, 19])

        # 6. FramelessWindowMixin никогда не переопределяет nativeEvent
        self.assertNotIn("nativeEvent", FramelessWindowMixin.__dict__)

    def test_unified_titlebar_dimensions_and_controls(self):
        tb = UnifiedTitlebar(app_name="Versto", show_window_controls=False)
        expected_h = TITLEBAR_COMPACT_HEIGHT if sys.platform == "win32" else TITLEBAR_HEIGHT
        tb.resize(1200, expected_h)
        tb.show()
        self.app.processEvents()

        self.assertEqual(tb.height(), expected_h)
        self.assertEqual(TITLEBAR_HEIGHT, 40)
        self.assertTrue(34 <= TITLEBAR_COMPACT_HEIGHT <= 36)
        self.assertIsNone(tb.btn_win_min)
        self.assertIsNone(tb.btn_win_max)
        self.assertIsNone(tb.btn_win_close)

        triggered = []
        tb.command_palette_requested.connect(lambda: triggered.append("cmd"))
        tb.toggle_left_panel_requested.connect(lambda: triggered.append("left"))
        tb.toggle_right_panel_requested.connect(lambda: triggered.append("right"))

        tb.btn_command_palette.click()
        tb.btn_toggle_left_panel.click()
        tb.btn_toggle_right_panel.click()
        self.assertEqual(triggered, ["cmd", "left", "right"])

        expected_hint = "⌘K" if sys.platform == "darwin" else "Ctrl+K"
        self.assertEqual(tb.btn_command_palette.shortcut_hint, expected_hint)

        # Проверка hit-test: интерактивные кнопки не перетаскивают окно
        pill_center = tb.btn_command_palette.geometry().center()
        self.assertFalse(tb.is_draggable_at(pill_center))
        if not tb.is_compact_toolbar:
            # Пустая зона справа от заголовка — draggable
            empty_pt = QPoint(tb.lbl_app_title.geometry().right() + 30, expected_h // 2)
            if not tb.btn_command_palette.geometry().contains(empty_pt):
                self.assertTrue(tb.is_draggable_at(empty_pt))

        tb.close()

    def test_unified_titlebar_windows_compact_toolbar_mode(self):
        # 1. На Windows с отключённым supports_windows_custom_frame() включается компактная панель инструментов:
        # дублирующий логотип и название скрыты, высота 34–36 px, Command Palette + тогглы + тема работают.
        with patch("ui.shell.unified_titlebar.sys.platform", "win32"):
            tb = UnifiedTitlebar(
                app_name="Versto",
                icons_dir=os.path.join(_ROOT, "icons"),
                show_window_controls=None,
            )
            tb.resize(1200, TITLEBAR_COMPACT_HEIGHT)
            tb.show()
            self.app.processEvents()

            self.assertTrue(tb.is_compact_toolbar)
            self.assertTrue(tb.property("compact"))
            self.assertEqual(tb.height(), TITLEBAR_COMPACT_HEIGHT)
            self.assertTrue(34 <= tb.height() <= 36)
            self.assertTrue(tb.lbl_app_logo.isHidden())
            self.assertTrue(tb.lbl_app_title.isHidden())
            self.assertIsNone(tb.btn_win_min)
            self.assertIsNone(tb.btn_win_max)
            self.assertIsNone(tb.btn_win_close)

            self.assertFalse(tb.btn_command_palette.isHidden())
            self.assertFalse(tb.btn_toggle_left_panel.isHidden())
            self.assertFalse(tb.btn_toggle_right_panel.isHidden())
            self.assertFalse(tb.theme_toggle.isHidden())
            self.assertEqual(tb.btn_command_palette.height(), 26)
            self.assertEqual(tb.btn_toggle_left_panel.height(), 26)
            self.assertEqual(tb.btn_toggle_right_panel.height(), 26)
            self.assertLessEqual(tb.theme_toggle.sizeHint().height(), tb.height())

            # В компактном тулбаре пустая зона не перетаскивает окно и не разворачивает по двойному клику
            self.assertFalse(tb.is_draggable_at(QPoint(20, tb.height() // 2)))
            tb.close()

            # 2. Если кастомный фрейм Windows включён (show_window_controls=True), возвращается полный 40 px titlebar
            tb_custom = UnifiedTitlebar(
                app_name="Versto",
                icons_dir=os.path.join(_ROOT, "icons"),
                show_window_controls=True,
            )
            tb_custom.resize(1200, TITLEBAR_HEIGHT)
            tb_custom.show()
            self.app.processEvents()

            self.assertFalse(tb_custom.is_compact_toolbar)
            self.assertFalse(tb_custom.property("compact"))
            self.assertEqual(tb_custom.height(), TITLEBAR_HEIGHT)
            self.assertFalse(tb_custom.lbl_app_title.isHidden())
            self.assertIsNotNone(tb_custom.btn_win_max)
            tb_custom.close()

        # 3. На macOS и Linux компактный режим не активируется
        for plat in ("darwin", "linux"):
            with patch("ui.shell.unified_titlebar.sys.platform", plat):
                tb_other = UnifiedTitlebar(app_name="Versto", show_window_controls=False)
                tb_other.resize(1200, TITLEBAR_HEIGHT)
                tb_other.show()
                self.app.processEvents()
                self.assertFalse(tb_other.is_compact_toolbar)
                self.assertEqual(tb_other.height(), TITLEBAR_HEIGHT)
                self.assertFalse(tb_other.lbl_app_title.isHidden())
                tb_other.close()

    def test_unified_titlebar_drag_moves_window_and_clears_state(self):
        host = QWidget()
        lay = QVBoxLayout(host)
        lay.setContentsMargins(0, 0, 0, 0)
        with patch("ui.shell.unified_titlebar.sys.platform", "darwin"):
            tb = UnifiedTitlebar(app_name="Versto", show_window_controls=False, parent=host)
        lay.addWidget(tb)
        host.setGeometry(100, 120, 1000, 600)
        host.show()
        self.app.processEvents()

        from ui.shell.unified_titlebar import MACOS_TRAFFIC_LIGHTS_WIDTH

        start_origin = host.frameGeometry().topLeft()
        drag_x = max(tb.lbl_app_title.geometry().right() + 30, MACOS_TRAFFIC_LIGHTS_WIDTH + 20)
        drag_local = QPointF(float(drag_x), float(TITLEBAR_HEIGHT // 2))
        press_global = QPointF(start_origin.x() + drag_local.x(), start_origin.y() + drag_local.y())
        move_global = QPointF(press_global.x() + 85.0, press_global.y() + 45.0)

        def _make_press():
            return QMouseEvent(
                QEvent.Type.MouseButtonPress,
                drag_local,
                drag_local,
                press_global,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )

        def _make_move():
            return QMouseEvent(
                QEvent.Type.MouseMove,
                drag_local,
                drag_local,
                move_global,
                Qt.MouseButton.NoButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )

        def _make_release():
            return QMouseEvent(
                QEvent.Type.MouseButtonRelease,
                drag_local,
                drag_local,
                move_global,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
            )

        # На macOS startSystemMove() не вызывается (обход бага performWindowDragWithEvent: на macOS 27.2+),
        # и фолбэк-перетаскивание перемещает окно ровно на delta
        wh = host.windowHandle()
        with patch("ui.shell.unified_titlebar.sys.platform", "darwin"):
            if wh is not None:
                with patch.object(wh, "startSystemMove", return_value=True) as mock_sys_move:
                    tb.mousePressEvent(_make_press())
                    mock_sys_move.assert_not_called()
            else:
                tb.mousePressEvent(_make_press())
            self.assertTrue(tb._drag_active)
            tb.mouseMoveEvent(_make_move())
            self.app.processEvents()
            self.assertEqual(host.pos(), QPoint(start_origin.x() + 85, start_origin.y() + 45))
            tb.mouseReleaseEvent(_make_release())
            self.assertFalse(tb._drag_active)

        # На Linux/кастомном Windows при успешном startSystemMove() ручной drag не активируется
        with patch("ui.shell.unified_titlebar.sys.platform", "linux"):
            if wh is not None:
                with patch.object(wh, "startSystemMove", return_value=True) as mock_sys_move:
                    tb.mousePressEvent(_make_press())
                    mock_sys_move.assert_called_once_with()
                    self.assertFalse(tb._drag_active)

        host.close()

    def test_macos_titlebar_drag_monitor_moves_window_and_preserves_controls(self):
        from ui.shell.frameless_mixin import _MacOSTitlebarDragMonitor

        host = QWidget()
        lay = QVBoxLayout(host)
        lay.setContentsMargins(0, 0, 0, 0)
        with patch("ui.shell.unified_titlebar.sys.platform", "darwin"):
            tb = UnifiedTitlebar(app_name="Versto", show_window_controls=False, parent=host)
        host.unified_titlebar = tb
        lay.addWidget(tb)
        lay.addStretch(1)
        host.setGeometry(100, 120, 1000, 600)
        host.show()
        self.app.processEvents()

        moved_origins: list[tuple[float, float]] = []
        zoomed: list[bool] = []
        mouse_pos = SimpleNamespace(x=300.0, y=700.0)
        pressed_mask = [1]

        class _FakeNSWindow:
            def frame(self):
                return SimpleNamespace(
                    origin=SimpleNamespace(x=100.0, y=200.0),
                    size=SimpleNamespace(width=1000.0, height=600.0),
                )

            def isKeyWindow(self):
                return True

            def makeKeyAndOrderFront_(self, _sender):
                pass

            def setFrameOrigin_(self, pt):
                moved_origins.append(pt)

            def performZoom_(self, _sender):
                zoomed.append(True)

        class _FakeNSEvent:
            @staticmethod
            def mouseLocation():
                return mouse_pos

            @staticmethod
            def pressedMouseButtons():
                return pressed_mask[0]

        def _make_ev(ev_type: int, x: float, top_y: float, *, win_obj, clicks: int = 1):
            return SimpleNamespace(
                type=lambda: ev_type,
                window=lambda: win_obj,
                locationInWindow=lambda: SimpleNamespace(x=x, y=600.0 - top_y),
                clickCount=lambda: clicks,
            )

        ns_win = _FakeNSWindow()
        mon = _MacOSTitlebarDragMonitor(host)
        mon._ns_window = ns_win
        mon._NSEvent = _FakeNSEvent
        mon._NSMakePoint = lambda x, y: (x, y)

        with patch("ui.shell.unified_titlebar.sys.platform", "darwin"):
            # 1. Клик в зоне светофора (x=30, top_y=15) пропускается системе
            ev_traffic = _make_ev(1, 30.0, 15.0, win_obj=ns_win)
            self.assertIs(mon._handle_event(ev_traffic), ev_traffic)

            # 2. Клик по верхнему краю ресайза (top_y=2) пропускается системе
            ev_edge = _make_ev(1, 200.0, 2.0, win_obj=ns_win)
            self.assertIs(mon._handle_event(ev_edge), ev_edge)

            # 3. Клик по Command Palette pill пропускается системе
            pill_c = tb.btn_command_palette.geometry().center()
            ev_pill = _make_ev(1, float(pill_c.x()), float(pill_c.y()), win_obj=ns_win)
            self.assertIs(mon._handle_event(ev_pill), ev_pill)

            # 4. Клик по другому окну (диалогу) пропускается системе
            ev_other = _make_ev(1, 200.0, 15.0, win_obj=object())
            self.assertIs(mon._handle_event(ev_other), ev_other)

            # 5. Drag в пустой зоне правее светофора (x=180, top_y=15) перехватывается и двигает окно
            ev_down = _make_ev(1, 180.0, 15.0, win_obj=ns_win)
            self.assertIsNone(mon._handle_event(ev_down))
            self.assertTrue(mon._dragging)

            mouse_pos.x, mouse_pos.y = 375.0, 660.0
            ev_drag = _make_ev(6, 255.0, 55.0, win_obj=ns_win)
            self.assertIsNone(mon._handle_event(ev_drag))
            self.assertEqual(moved_origins, [(175.0, 160.0)])

            ev_up = _make_ev(2, 255.0, 55.0, win_obj=ns_win)
            self.assertIsNone(mon._handle_event(ev_up))
            self.assertFalse(mon._dragging)

            # 6. Двойной клик в пустой зоне вызывает performZoom_
            ev_dbl = _make_ev(1, 180.0, 15.0, win_obj=ns_win, clicks=2)
            self.assertIsNone(mon._handle_event(ev_dbl))
            self.assertEqual(zoomed, [True])

            # 7. Реальный кейс Qt 6.10 QMainWindow + ExpandedClientAreaHint:
            # UnifiedTitlebar смещён вниз на safe-area inset (32 pt), а верхняя полоса 0..32 pt
            # правее светофора (x >= 76) также должна перетаскивать окно, но не светофор (x < 76).
            lay.setContentsMargins(0, 32, 0, 0)
            self.app.processEvents()
            self.assertEqual(tb.mapTo(host, QPoint(0, 0)).y(), 32)

            ev_top_traffic = _make_ev(1, 18.0, 18.0, win_obj=ns_win)
            self.assertIs(mon._handle_event(ev_top_traffic), ev_top_traffic)

            ev_top_right = _make_ev(1, 200.0, 16.0, win_obj=ns_win)
            self.assertIsNone(mon._handle_event(ev_top_right))
            self.assertTrue(mon._dragging)
            ev_top_up = _make_ev(2, 200.0, 16.0, win_obj=ns_win)
            self.assertIsNone(mon._handle_event(ev_top_up))
            self.assertFalse(mon._dragging)

        host.close()

    def test_unified_titlebar_windows_caption_buttons(self):
        tb = UnifiedTitlebar(app_name="Versto", show_window_controls=True)
        tb.resize(1200, TITLEBAR_HEIGHT)
        tb.show()
        self.app.processEvents()

        self.assertIsNotNone(tb.btn_win_min)
        self.assertIsNotNone(tb.btn_win_max)
        self.assertIsNotNone(tb.btn_win_close)
        self.assertEqual(tb.btn_win_max.width(), 46)
        self.assertEqual(tb.btn_win_max.height(), TITLEBAR_HEIGHT)

        max_center = tb.btn_win_max.geometry().center()
        self.assertTrue(tb.is_max_button_at(max_center))
        self.assertFalse(tb.is_draggable_at(max_center))

        tb.set_panel_toggle_states(
            left_enabled=False,
            left_visible=False,
            right_enabled=True,
            right_visible=True,
        )
        self.assertFalse(tb.btn_toggle_left_panel.isEnabled())
        self.assertFalse(tb.btn_toggle_left_panel.isChecked())
        self.assertTrue(tb.btn_toggle_right_panel.isEnabled())
        self.assertTrue(tb.btn_toggle_right_panel.isChecked())
        tb.close()

    def test_activity_rail_layout_and_reader_hidden_by_default(self):
        rail = ActivityRail()
        rail.resize(ACTIVITY_RAIL_WIDTH, 700)
        rail.show()
        self.app.processEvents()

        self.assertEqual(rail.width(), ACTIVITY_RAIL_WIDTH)
        self.assertEqual(ACTIVITY_RAIL_WIDTH, 80)

        for idx in (
            PAGE_CONVERTER_INDEX,
            PAGE_STYLES_INDEX,
            PAGE_LIBRARY_INDEX,
            PAGE_READER_INDEX,
            PAGE_SETTINGS_INDEX,
            PAGE_ABOUT_INDEX,
        ):
            self.assertIn(idx, rail.nav_buttons)
            btn = rail.nav_buttons[idx]
            self.assertIsInstance(btn, ActivityRailButton)
            self.assertEqual(btn.width(), 68)
            self.assertEqual(btn.height(), 56)
            self.assertEqual(btn.icon_size, 24)
            if idx == PAGE_ABOUT_INDEX:
                self.assertFalse(btn.show_caption)
                self.assertEqual(btn.caption_text, "")
                self.assertTrue(btn.toolTip())
            else:
                self.assertTrue(btn.caption_text)
                self.assertFalse(btn.caption_text[0] in "◫▯▢∿⚙✦●")

        # Иконка «Ридер» скрыта до подключения устройства
        self.assertTrue(rail.nav_buttons[PAGE_READER_INDEX].isHidden())
        self.assertIs(rail.btn_about_icon, rail.nav_buttons[PAGE_ABOUT_INDEX])
        self.assertIsInstance(rail.btn_bg_tasks, BackgroundTasksRailButton)
        self.assertEqual(rail.btn_bg_tasks.width(), 68)
        self.assertEqual(rail.btn_bg_tasks.height(), 56)
        self.assertTrue(rail.btn_bg_tasks.caption_text)

        # Переключение активного раздела
        rail.set_active_page(PAGE_STYLES_INDEX)
        self.assertTrue(rail.nav_buttons[PAGE_STYLES_INDEX].property("active"))
        self.assertEqual(rail.nav_buttons[PAGE_STYLES_INDEX].objectName(), "NavPillActive")
        self.assertFalse(rail.nav_buttons[PAGE_CONVERTER_INDEX].property("active"))
        self.assertEqual(rail.nav_buttons[PAGE_CONVERTER_INDEX].objectName(), "NavPill")

        # Бейдж и точка подключения
        rail.nav_buttons[PAGE_CONVERTER_INDEX].set_badge_count(7)
        self.assertEqual(rail.nav_buttons[PAGE_CONVERTER_INDEX].badge_count, 7)
        rail.nav_buttons[PAGE_READER_INDEX].set_connected_dot(True)
        self.assertTrue(rail.nav_buttons[PAGE_READER_INDEX].connected_dot)

        # Индикатор фоновых задач
        rail.btn_bg_tasks.set_tasks_state(2, progress=0.5)
        self.assertEqual(rail.btn_bg_tasks.active_tasks, 2)
        self.assertEqual(rail.btn_bg_tasks.badge_count, 2)
        rail.close()

    def test_shell_qss_compiles_for_all_themes(self):
        for family in ("Modern", "Neutral"):
            for mode in ("light", "dark"):
                qss = build_theme_qss(family, family, mode)
                self.assertIn("#UnifiedTitlebar", qss)
                self.assertIn("#ActivityRail", qss)
                self.assertIn("#CommandPalettePill", qss)
                self.assertIn('QPushButton[rail="true"]', qss)
                self.assertIsNone(re.search(r"\{\{[a-zA-Z0-9_]+\}\}", qss))

    def test_unified_count_badge_geometry_and_painting(self):
        from ui.widgets.buttons_nav import (
            COUNT_BADGE_HEIGHT,
            COUNT_BADGE_MICRO_HEIGHT,
            COUNT_BADGE_MICRO_MIN_WIDTH,
            COUNT_BADGE_MIN_WIDTH,
            BadgeButton,
            count_badge_size,
            format_count_badge_label,
            is_primary_accent_button,
        )

        self.assertEqual(format_count_badge_label(0), "")
        self.assertEqual(format_count_badge_label(-3), "")
        self.assertEqual(format_count_badge_label(1), "1")
        self.assertEqual(format_count_badge_label(99), "99")
        self.assertEqual(format_count_badge_label(100), "99+")

        btn_primary = BadgeButton("Конвертировать")
        btn_primary.setObjectName("AccentButton")
        btn_primary.setProperty("variant", "primary")
        btn_secondary = BadgeButton("На ридер")
        btn_secondary.setProperty("variant", "secondary")
        btn_disabled = BadgeButton("Объединить")
        btn_disabled.setEnabled(False)
        rail_btn = ActivityRailButton("converter_rail", "Конвертер")

        self.assertTrue(is_primary_accent_button(btn_primary))
        self.assertFalse(is_primary_accent_button(btn_secondary))
        self.assertFalse(is_primary_accent_button(rail_btn))

        sz_single = count_badge_size(1, btn_primary.font())
        sz_overflow = count_badge_size(150, btn_primary.font())
        self.assertEqual(sz_single.height(), COUNT_BADGE_HEIGHT)
        self.assertGreaterEqual(sz_single.width(), COUNT_BADGE_MIN_WIDTH)
        self.assertLessEqual(sz_single.width(), COUNT_BADGE_MIN_WIDTH + 6)
        self.assertEqual(sz_overflow.height(), COUNT_BADGE_HEIGHT)
        self.assertGreaterEqual(sz_overflow.width(), COUNT_BADGE_MIN_WIDTH)

        sz_micro = count_badge_size(1, rail_btn.font(), micro=True)
        self.assertEqual(sz_micro.height(), COUNT_BADGE_MICRO_HEIGHT)
        self.assertGreaterEqual(sz_micro.width(), COUNT_BADGE_MICRO_MIN_WIDTH)
        self.assertLessEqual(sz_micro.width(), COUNT_BADGE_MICRO_MIN_WIDTH + 6)
        # На Activity Rail микро-бейдж в углу плитки не наезжает на иконку 24px
        icon_x, _ = rail_btn._icon_origin()
        badge_x = rail_btn.width() - sz_micro.width() - 3
        self.assertGreater(badge_x, icon_x + rail_btn.icon_size)

        for w, count in (
            (btn_primary, 1),
            (btn_secondary, 12),
            (btn_disabled, 125),
            (rail_btn, 125),
        ):
            w.set_badge_count(count)
            w.resize(w.sizeHint())
            w.show()
            w.repaint()
            self.app.processEvents()
            if isinstance(w, BadgeButton):
                self.assertEqual(w._badge_width(), count_badge_size(count, w.font()).width())
            w.close()


class TestAppShellMainWindowIntegration(unittest.TestCase):
    """Интеграционные тесты App Shell в полном MainWindow (offscreen)."""

    @classmethod
    def setUpClass(cls):
        cls.app = _ensure_qapp()

    def setUp(self):
        import versto
        from ui.app_runtime import AppRuntimePaths

        self._tmp = tempfile.TemporaryDirectory()
        base = self._tmp.name
        fonts_dir = os.path.join(base, "fonts")
        presets_dir = os.path.join(base, "presets")
        os.makedirs(fonts_dir, exist_ok=True)
        os.makedirs(presets_dir, exist_ok=True)

        self._runtime = AppRuntimePaths(
            base_dir=base,
            fbc_cmd="",
            fbc_detected_version="",
            fbc_config_path=os.path.join(base, "fbc.toml"),
            css_path=os.path.join(base, "default.css"),
            bundled_css_path=os.path.join(_ROOT, "default.css"),
            fonts_dir=fonts_dir,
            icons_dir=os.path.join(_ROOT, "icons"),
            settings_path=os.path.join(base, "settings.json"),
            locales_dir=os.path.join(_ROOT, "locales"),
            bundled_locales_dir=os.path.join(_ROOT, "locales"),
            themes_dir=os.path.join(_ROOT, "themes"),
            bundled_themes_dir=os.path.join(_ROOT, "themes"),
            presets_dir=presets_dir,
            bundled_presets_dir=os.path.join(_ROOT, "presets"),
            log_path=os.path.join(base, "versto.log"),
        )

        self._patches = [
            patch.object(versto.ReaderController, "init_reader_monitor", lambda self: None),
            patch.object(versto.TrayWatchController, "init_tray_and_watch", lambda self: None),
            patch.object(versto.UpdatesController, "_ensure_fbc_on_startup", lambda self, *a, **kw: None),
            patch.object(versto.UpdatesController, "_schedule_startup_update_check", lambda self: None),
        ]
        for p in self._patches:
            p.start()

        self.win = versto.MainWindow(runtime=self._runtime)
        self.win.show()
        self.app.processEvents()

    def tearDown(self):
        try:
            self.win._force_quit = True
            self.win.close()
            self.win.deleteLater()
            self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.app.processEvents()
        finally:
            for p in self._patches:
                p.stop()
            self._tmp.cleanup()

    def test_main_window_shell_geometry_and_inheritance(self):
        self.assertIsInstance(self.win, FramelessWindowMixin)
        self.assertFalse(self.win.windowIcon().isNull())
        self.assertEqual(self.win.minimumWidth(), 960)
        self.assertEqual(self.win.minimumHeight(), 640)
        expected_tb_h = TITLEBAR_COMPACT_HEIGHT if self.win.unified_titlebar.is_compact_toolbar else TITLEBAR_HEIGHT
        self.assertEqual(self.win.unified_titlebar.height(), expected_tb_h)
        self.assertEqual(self.win.activity_rail.width(), ACTIVITY_RAIL_WIDTH)

    def test_reader_rail_icon_appears_only_when_connected(self):
        reader_btn = self.win.nav_buttons[PAGE_READER_INDEX]
        # По умолчанию ридер не подключён — иконка скрыта
        self.assertTrue(reader_btn.isHidden())

        # Имитируем подключение ридера
        fake_reader = SimpleNamespace(
            device_id="usb:kobo_test",
            identity_key="usb:kobo_test",
            name="Kobo Libra Colour",
            kind="kobo",
            transport="usb",
            mount_path="/Volumes/KOBOeReader",
            profile_key="kobo",
        )
        self.win._connected_readers = [fake_reader]
        self.win._update_reader_nav_visibility()
        self.app.processEvents()

        self.assertFalse(reader_btn.isHidden())
        self.assertTrue(reader_btn.connected_dot)
        self.assertIn("Kobo Libra Colour", reader_btn.toolTip())

        # Переход на вкладку «Ридер»
        with patch.object(self.win.reader_controller, "refresh_reader_books", lambda *a, **kw: None):
            self.win.switch_page(PAGE_READER_INDEX)
        self.assertEqual(self.win.pages.currentIndex(), PAGE_READER_INDEX)

        # Отключение ридера: иконка скрывается, активная страница возвращается на Конвертер
        self.win._connected_readers = []
        self.win._update_reader_nav_visibility()
        self.app.processEvents()

        self.assertTrue(reader_btn.isHidden())
        self.assertEqual(self.win.pages.currentIndex(), PAGE_CONVERTER_INDEX)

    def test_sidebar_toggles_and_language_switch(self):
        # На Конвертере правая панель обложки доступна для переключения
        self.win.switch_page(PAGE_CONVERTER_INDEX)
        self.assertFalse(self.win.unified_titlebar.btn_toggle_left_panel.isEnabled())
        self.assertTrue(self.win.unified_titlebar.btn_toggle_right_panel.isEnabled())
        was_hidden = self.win.views.converter.converter_cover_panel.isHidden()
        self.win.toggle_active_right_panel()
        self.assertEqual(self.win.views.converter.converter_cover_panel.isHidden(), not was_hidden)

        # На Стилях доступны обе панели
        self.win.switch_page(PAGE_STYLES_INDEX)
        self.assertTrue(self.win.unified_titlebar.btn_toggle_left_panel.isEnabled())
        self.assertTrue(self.win.unified_titlebar.btn_toggle_right_panel.isEnabled())

        # Смена языка EN -> RU перестраивает оболочку без ошибок
        self.win.apply_language("en", save=False)
        self.assertEqual(LOCALE.lang_code, "en")
        self.assertIn("Search commands", self.win.unified_titlebar.btn_command_palette._placeholder)
        self.win.apply_language("ru", save=False)
        self.assertEqual(LOCALE.lang_code, "ru")
        self.assertIn("Поиск команд", self.win.unified_titlebar.btn_command_palette._placeholder)

    def test_library_stage1_inspector_and_contextual_selection_bar(self):
        from PyQt6.QtWidgets import QTreeWidgetItem

        from ui.pages.library_page import LIB_SOURCE_VIEW_LOCAL, LIB_SOURCE_VIEW_ONLINE, LibraryInspectorPanel

        self.win.switch_page(PAGE_LIBRARY_INDEX)
        self.win.views.library.lib_source_stack.setCurrentIndex(LIB_SOURCE_VIEW_ONLINE)
        self.win._sync_titlebar_panel_toggles()
        self.app.processEvents()

        # Боковая колонка источников скрыта (Вариант A: выбор источника перенесён в BannerCard)
        self.assertTrue(self.win.views.library.lib_source_rail.isHidden())

        # Инспектор книги оформлен в едином стиле с Конвертером (280 px, CoverPanel 160x214)
        for panel, cover in (
            (self.win.views.library.online_lib_inspector_panel, self.win.views.library.online_lib_book_cover),
            (self.win.views.library.lib_inspector_panel, self.win.views.library.lib_book_cover),
        ):
            self.assertIsInstance(panel, LibraryInspectorPanel)
            self.assertEqual(panel.objectName(), "ConverterInspectorPanel")
            self.assertEqual(panel.width(), 280)
            self.assertEqual(cover.objectName(), "CoverPanel")
            self.assertEqual(cover.width(), 160)
            self.assertEqual(cover.height(), 214)

        # На онлайн-библиотеке левая кнопка тайтлбара отключена (как в Конвертере), правая — активна
        self.assertFalse(self.win.unified_titlebar.btn_toggle_left_panel.isEnabled())
        self.assertTrue(self.win.unified_titlebar.btn_toggle_right_panel.isEnabled())

        # Переключение правого инспектора скрывает оба инспектора и сохраняет состояние
        self.assertFalse(self.win.views.library.online_lib_inspector_panel.isHidden())
        self.win.toggle_active_right_panel()
        self.assertTrue(self.win.views.library.online_lib_inspector_panel.isHidden())
        self.assertTrue(self.win.views.library.lib_inspector_panel.isHidden())
        self.assertEqual(self.win.app_settings.get("library_inspector_collapsed"), "true")

        # В локальном INPX-виде обе кнопки активны: левая скрывает/показывает панель навигации (Авторы/Серии/Жанры)
        self.win.views.library.lib_source_stack.setCurrentIndex(LIB_SOURCE_VIEW_LOCAL)
        self.win._sync_titlebar_panel_toggles()
        self.assertTrue(self.win.unified_titlebar.btn_toggle_left_panel.isEnabled())
        self.assertTrue(self.win.unified_titlebar.btn_toggle_left_panel.isChecked())
        self.assertFalse(self.win.views.library.lib_left_panel.isHidden())
        self.win.toggle_active_left_panel()
        self.assertTrue(self.win.views.library.lib_left_panel.isHidden())
        self.assertFalse(self.win.unified_titlebar.btn_toggle_left_panel.isChecked())
        self.win.toggle_active_left_panel()
        self.assertFalse(self.win.views.library.lib_left_panel.isHidden())
        self.assertTrue(self.win.unified_titlebar.btn_toggle_left_panel.isChecked())

        # Повторное переключение правого инспектора возвращает оба инспектора
        self.assertFalse(self.win.unified_titlebar.btn_toggle_right_panel.isChecked())
        self.win.toggle_active_right_panel()
        self.assertFalse(self.win.views.library.lib_inspector_panel.isHidden())
        self.assertFalse(self.win.views.library.online_lib_inspector_panel.isHidden())
        self.assertEqual(self.win.app_settings.get("library_inspector_collapsed"), "false")
        self.assertTrue(self.win.unified_titlebar.btn_toggle_right_panel.isChecked())

        # Контекстный SelectionBar скрыт при 0 выбранных и появляется при выборе книги
        self.assertEqual(self.win.views.library.online_lib_action_bar.objectName(), "SelectionBar")
        self.assertEqual(self.win.views.library.lib_action_bar.objectName(), "SelectionBar")
        self.assertTrue(self.win.views.library.online_lib_action_bar.isHidden())
        self.assertTrue(self.win.views.library.lib_action_bar.isHidden())

        from core.online_libraries import RemoteBook
        from ui.controllers.online_library_view import _ROLE_REMOTE_ID

        fake_book = RemoteBook(
            source_id="src_test",
            remote_id="book_1",
            title="Тестовая книга",
            authors=("Автор",),
        )
        self.win._online_books_by_rid["book_1"] = fake_book
        online_item = QTreeWidgetItem(["Тестовая книга", "Автор", "", "FB2", "Скачано"])
        online_item.setFlags(online_item.flags() | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsSelectable)
        online_item.setData(0, _ROLE_REMOTE_ID, "book_1")
        self.win.views.library.online_lib_tree.addTopLevelItem(online_item)
        online_item.setSelected(True)
        self.win._update_online_selection_buttons()
        self.assertFalse(self.win.views.library.online_lib_action_bar.isHidden())
        online_item.setSelected(False)
        self.win._update_online_selection_buttons()
        self.assertTrue(self.win.views.library.online_lib_action_bar.isHidden())


class TestBackgroundTaskRegistryThreadSafety(unittest.TestCase):
    def test_concurrent_updates_and_listener_exception_isolation(self):
        import threading

        from core.shell_services import BackgroundTaskRegistry

        reg = BackgroundTaskRegistry(max_history=20)
        good_calls = []

        def _bad_listener():
            raise RuntimeError("boom in listener")

        def _good_listener():
            good_calls.append(reg.active_count)

        reg.subscribe(_bad_listener)
        reg.subscribe(_good_listener)

        errors = []

        def _worker(idx: int):
            try:
                tid = f"t-{idx}"
                reg.start_task(tid, f"Task {idx}", progress=0.1)
                reg.update_task(tid, progress=0.5, detail="half")
                reg.finish_task(tid)
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=_worker, args=(i,)) for i in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5.0)

        self.assertEqual(errors, [])
        self.assertEqual(reg.active_count, 0)
        self.assertEqual(len(reg.history_tasks), 10)
        self.assertEqual(len(good_calls), 30)


if __name__ == "__main__":
    unittest.main()
