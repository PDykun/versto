"""Единый заголовок окна (Unified Titlebar, 40 px) с Command Palette, переключением темы и панелей."""

from __future__ import annotations

import os
import sys

from PyQt6.QtCore import QPoint, QRect, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPalette, QPixmap
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStyleOptionButton,
    QWidget,
)

from core.i18n import tr
from ui.shell.frameless_mixin import supports_windows_custom_frame
from ui.svg_icons import SvgIconButton, render_svg_pixmap
from ui.theme import ThemeToggleWidget

TITLEBAR_HEIGHT = 40
TITLEBAR_COMPACT_HEIGHT = 36
MACOS_TRAFFIC_LIGHTS_WIDTH = 76


class CommandPalettePillButton(QPushButton):
    """Компактная кнопка-пилюля в центре Unified Titlebar для вызова Command Palette (⌘K / Ctrl+K)."""

    def __init__(self, parent=None, *, compact: bool = False):
        super().__init__("", parent)
        self.setObjectName("CommandPalettePill")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(26 if compact else 28)
        self.setMinimumWidth(220)
        self.setMaximumWidth(360)
        self._placeholder = tr("shell.cmd_palette_placeholder")
        self._shortcut_hint = "⌘K" if sys.platform == "darwin" else "Ctrl+K"
        self.setAccessibleName(self._placeholder)
        self.setToolTip(tr("shell.cmd_palette_tooltip", shortcut=self._shortcut_hint))

    def set_placeholder_text(self, text: str) -> None:
        self._placeholder = str(text or "")
        self.setAccessibleName(self._placeholder)
        self.setToolTip(tr("shell.cmd_palette_tooltip", shortcut=self._shortcut_hint))
        self.update()

    @property
    def shortcut_hint(self) -> str:
        return self._shortcut_hint

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        fg = QColor(opt.palette.color(QPalette.ColorRole.ButtonText))
        muted = QColor(fg)
        muted.setAlpha(int(fg.alpha() * 0.72))

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        # Иконка лупы слева
        dpr = float(self.devicePixelRatioF() or 1.0)
        icon_sz = 14
        pix = render_svg_pixmap("search", muted, size=icon_sz, dpr=dpr)
        icon_x = 10
        icon_y = int(round((self.height() - icon_sz) / 2.0))
        if not pix.isNull():
            painter.drawPixmap(icon_x, icon_y, pix)

        # Бейдж шортката справа
        kbd_font = QFont(self.font())
        kbd_font.setPointSize(max(9, kbd_font.pointSize() - 2))
        kbd_font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(kbd_font)
        fm_kbd = painter.fontMetrics()
        kbd_w = fm_kbd.horizontalAdvance(self._shortcut_hint) + 12
        kbd_h = 18
        kbd_x = self.width() - kbd_w - 6
        kbd_y = int(round((self.height() - kbd_h) / 2.0))
        kbd_rect = QRect(kbd_x, kbd_y, kbd_w, kbd_h)

        kbd_bg = QColor(fg)
        kbd_bg.setAlpha(22)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(kbd_bg)
        painter.drawRoundedRect(kbd_rect, 5, 5)

        painter.setPen(muted)
        painter.drawText(kbd_rect, Qt.AlignmentFlag.AlignCenter, self._shortcut_hint)

        # Текст-подсказка по центру/слева
        text_font = QFont(self.font())
        text_font.setPointSize(max(10, text_font.pointSize() - 1))
        painter.setFont(text_font)
        painter.setPen(muted)
        text_left = icon_x + icon_sz + 8
        text_right = max(text_left + 20, kbd_x - 8)
        text_rect = QRect(text_left, 0, text_right - text_left, self.height())
        elided = painter.fontMetrics().elidedText(
            self._placeholder, Qt.TextElideMode.ElideRight, text_rect.width()
        )
        painter.drawText(
            text_rect,
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            elided,
        )
        painter.end()


class UnifiedTitlebar(QFrame):
    """Единый заголовок окна (40 px): бренд, Command Palette pill, тогглы панелей и темы, кнопки окна."""

    command_palette_requested = pyqtSignal()
    toggle_left_panel_requested = pyqtSignal()
    toggle_right_panel_requested = pyqtSignal()

    def __init__(
        self,
        *,
        app_name: str,
        icons_dir: str = "",
        on_theme_toggled=None,
        show_window_controls: bool | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self.setObjectName("UnifiedTitlebar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._drag_active: bool = False
        self._drag_press_global: QPoint | None = None
        self._drag_window_origin: QPoint | None = None

        if show_window_controls is None:
            show_window_controls = supports_windows_custom_frame()
        self._show_window_controls = bool(show_window_controls)
        self._is_compact_toolbar = bool(sys.platform == "win32" and not self._show_window_controls)
        bar_height = TITLEBAR_COMPACT_HEIGHT if self._is_compact_toolbar else TITLEBAR_HEIGHT
        self.setProperty("compact", self._is_compact_toolbar)
        self.setFixedHeight(bar_height)

        layout = QHBoxLayout(self)
        left_pad = 0 if sys.platform == "darwin" else 12
        right_pad = 0 if self._show_window_controls else 12
        layout.setContentsMargins(left_pad, 0, right_pad, 0)
        layout.setSpacing(8)

        # Зарезервированная зона под системные кнопки светофора на macOS
        self._macos_traffic_spacer = QWidget(self)
        self._macos_traffic_spacer.setObjectName("TitlebarTrafficSpacer")
        self._macos_traffic_spacer.setFixedWidth(MACOS_TRAFFIC_LIGHTS_WIDTH)
        self._macos_traffic_spacer.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        if sys.platform == "darwin":
            layout.addWidget(self._macos_traffic_spacer)
        else:
            self._macos_traffic_spacer.hide()

        # Бренд: компактный логотип + название приложения
        # На Windows с нативным заголовком ОС скрываем дублирующийся бренд, превращая полосу в тулбар
        self.lbl_app_logo = QLabel(self)
        self.lbl_app_logo.setObjectName("AppLogo")
        self.lbl_app_logo.setFixedSize(20, 20)
        self.lbl_app_logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_app_logo.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        self.lbl_app_title = QLabel(app_name, self)
        self.lbl_app_title.setObjectName("TitlebarAppTitle")
        self.lbl_app_title.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        if self._is_compact_toolbar:
            self.lbl_app_logo.hide()
            self.lbl_app_title.hide()
        else:
            logo_path = os.path.join(icons_dir or "", "app_logo.png")
            if logo_path and os.path.isfile(logo_path):
                pm = QPixmap(logo_path)
                if not pm.isNull():
                    pm = pm.scaled(
                        40,
                        40,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                    pm.setDevicePixelRatio(2.0)
                    self.lbl_app_logo.setPixmap(pm)
                    layout.addWidget(self.lbl_app_logo, 0, Qt.AlignmentFlag.AlignVCenter)
                else:
                    self.lbl_app_logo.hide()
            else:
                self.lbl_app_logo.hide()
            layout.addWidget(self.lbl_app_title, 0, Qt.AlignmentFlag.AlignVCenter)

        layout.addStretch(1)

        # Центр: Command Palette Trigger Pill
        self.btn_command_palette = CommandPalettePillButton(self, compact=self._is_compact_toolbar)
        self.btn_command_palette.clicked.connect(self.command_palette_requested.emit)
        layout.addWidget(self.btn_command_palette, 0, Qt.AlignmentFlag.AlignVCenter)

        layout.addStretch(1)

        # Правая зона: переключатели боковых панелей + переключатель темы
        toggle_sz = 26 if self._is_compact_toolbar else 28
        self.btn_toggle_left_panel = SvgIconButton("panel_left", icon_size=15, parent=self)
        self.btn_toggle_left_panel.setObjectName("TitlebarToggleBtn")
        self.btn_toggle_left_panel.setFixedSize(toggle_sz, toggle_sz)
        self.btn_toggle_left_panel.setCheckable(True)
        self.btn_toggle_left_panel.setChecked(True)
        self.btn_toggle_left_panel.setToolTip(tr("shell.toggle_left_panel"))
        self.btn_toggle_left_panel.setAccessibleName(tr("shell.toggle_left_panel"))
        self.btn_toggle_left_panel.clicked.connect(self.toggle_left_panel_requested.emit)
        layout.addWidget(self.btn_toggle_left_panel, 0, Qt.AlignmentFlag.AlignVCenter)

        self.btn_toggle_right_panel = SvgIconButton("panel_right", icon_size=15, parent=self)
        self.btn_toggle_right_panel.setObjectName("TitlebarToggleBtn")
        self.btn_toggle_right_panel.setFixedSize(toggle_sz, toggle_sz)
        self.btn_toggle_right_panel.setCheckable(True)
        self.btn_toggle_right_panel.setChecked(True)
        self.btn_toggle_right_panel.setToolTip(tr("shell.toggle_right_panel"))
        self.btn_toggle_right_panel.setAccessibleName(tr("shell.toggle_right_panel"))
        self.btn_toggle_right_panel.clicked.connect(self.toggle_right_panel_requested.emit)
        layout.addWidget(self.btn_toggle_right_panel, 0, Qt.AlignmentFlag.AlignVCenter)

        self.theme_toggle = ThemeToggleWidget(callback=on_theme_toggled, parent=self)
        layout.addWidget(self.theme_toggle, 0, Qt.AlignmentFlag.AlignVCenter)

        # Системные кнопки окна (Windows frameless mode)
        self.btn_win_min: SvgIconButton | None = None
        self.btn_win_max: SvgIconButton | None = None
        self.btn_win_close: SvgIconButton | None = None
        if self._show_window_controls:
            win_box = QHBoxLayout()
            win_box.setContentsMargins(4, 0, 0, 0)
            win_box.setSpacing(0)

            self.btn_win_min = SvgIconButton("win_minimize", icon_size=12, parent=self)
            self.btn_win_min.setObjectName("WinCaptionBtn")
            self.btn_win_min.setFixedSize(46, TITLEBAR_HEIGHT)
            self.btn_win_min.setToolTip(tr("shell.win_minimize"))
            self.btn_win_min.clicked.connect(self._on_minimize_clicked)
            win_box.addWidget(self.btn_win_min)

            self.btn_win_max = SvgIconButton("win_maximize", icon_size=12, parent=self)
            self.btn_win_max.setObjectName("WinCaptionBtn")
            self.btn_win_max.setFixedSize(46, TITLEBAR_HEIGHT)
            self.btn_win_max.setToolTip(tr("shell.win_maximize"))
            self.btn_win_max.clicked.connect(self._on_maximize_clicked)
            win_box.addWidget(self.btn_win_max)

            self.btn_win_close = SvgIconButton("close", icon_size=12, parent=self)
            self.btn_win_close.setObjectName("WinCloseBtn")
            self.btn_win_close.setFixedSize(46, TITLEBAR_HEIGHT)
            self.btn_win_close.setToolTip(tr("shell.win_close"))
            self.btn_win_close.clicked.connect(self._on_close_clicked)
            win_box.addWidget(self.btn_win_close)

            layout.addLayout(win_box)

    @property
    def is_compact_toolbar(self) -> bool:
        """Возвращает True в режиме компактной панели инструментов (Windows с нативным заголовком ОС)."""
        return self._is_compact_toolbar

    def _interactive_children(self) -> tuple[QWidget, ...]:
        items = [
            self.btn_command_palette,
            self.btn_toggle_left_panel,
            self.btn_toggle_right_panel,
            self.theme_toggle,
        ]
        for btn in (self.btn_win_min, self.btn_win_max, self.btn_win_close):
            if btn is not None:
                items.append(btn)
        return tuple(items)

    def is_draggable_at(self, pos: QPoint) -> bool:
        """Возвращает True, если точка находится на пустой области titlebar (можно тащить окно)."""
        if self._is_compact_toolbar:
            return False
        if not self.rect().contains(pos):
            return False
        if sys.platform == "darwin" and pos.x() < MACOS_TRAFFIC_LIGHTS_WIDTH:
            return False
        for child in self._interactive_children():
            if child.isVisible() and child.geometry().contains(pos):
                return False
        return True

    def is_max_button_at(self, pos: QPoint) -> bool:
        """Возвращает True, если точка находится над кнопкой Maximize (для Windows 11 Snap Layouts)."""
        return (
            self.btn_win_max is not None
            and self.btn_win_max.isVisible()
            and self.btn_win_max.geometry().contains(pos)
        )

    def set_panel_toggle_states(
        self,
        *,
        left_enabled: bool,
        left_visible: bool,
        right_enabled: bool,
        right_visible: bool,
    ) -> None:
        """Синхронизирует доступность и состояние кнопок боковых панелей с активной страницей."""
        self.btn_toggle_left_panel.setEnabled(bool(left_enabled))
        self.btn_toggle_left_panel.blockSignals(True)
        self.btn_toggle_left_panel.setChecked(bool(left_enabled and left_visible))
        self.btn_toggle_left_panel.blockSignals(False)

        self.btn_toggle_right_panel.setEnabled(bool(right_enabled))
        self.btn_toggle_right_panel.blockSignals(True)
        self.btn_toggle_right_panel.setChecked(bool(right_enabled and right_visible))
        self.btn_toggle_right_panel.blockSignals(False)

    def sync_window_state(self) -> None:
        """Обновляет иконку кнопки Maximize/Restore в соответствии с состоянием окна."""
        if self.btn_win_max is None:
            return
        win = self.window()
        maximized = bool(win is not None and win.isMaximized())
        self.btn_win_max.set_icon_name("win_restore" if maximized else "win_maximize")
        self.btn_win_max.setToolTip(
            tr("shell.win_restore") if maximized else tr("shell.win_maximize")
        )

    def _on_minimize_clicked(self) -> None:
        win = self.window()
        if win is not None:
            win.showMinimized()

    def _on_maximize_clicked(self) -> None:
        win = self.window()
        if win is None:
            return
        if win.isMaximized():
            win.showNormal()
        else:
            win.showMaximized()
        self.sync_window_state()

    def _on_close_clicked(self) -> None:
        win = self.window()
        if win is not None:
            win.close()

    def _clear_drag_state(self) -> None:
        self._drag_active = False
        self._drag_press_global = None
        self._drag_window_origin = None

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            if self.is_draggable_at(pos):
                win = self.window()
                if win is not None:
                    # На Windows/Linux используем нативный startSystemMove() (Aero Snap / Wayland).
                    # На macOS 27.2+ QCocoaWindow::startSystemMove() вызывает -[NSWindow performWindowDragWithEvent:],
                    # который возвращает True, но может игнорироваться WindowServer; там перетаскивание
                    # перехватывает _MacOSTitlebarDragMonitor, а сюда попадает только резервный путь win.move().
                    wh = win.windowHandle()
                    if sys.platform != "darwin" and wh is not None and wh.startSystemMove():
                        self._clear_drag_state()
                        event.accept()
                        return
                    self._drag_active = True
                    self._drag_press_global = event.globalPosition().toPoint()
                    self._drag_window_origin = win.frameGeometry().topLeft()
                    event.accept()
                    return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_active and (event.buttons() & Qt.MouseButton.LeftButton):
            win = self.window()
            if win is None:
                self._clear_drag_state()
                return
            can_move = (
                not win.isFullScreen()
                if sys.platform == "darwin"
                else (not win.isMaximized() and not win.isFullScreen())
            )
            if (
                can_move
                and self._drag_press_global is not None
                and self._drag_window_origin is not None
            ):
                delta = event.globalPosition().toPoint() - self._drag_press_global
                win.move(self._drag_window_origin + delta)
                event.accept()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._drag_active:
            self._clear_drag_state()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            if self.is_draggable_at(pos):
                self._clear_drag_state()
                self._on_maximize_clicked()
                event.accept()
                return
        super().mouseDoubleClickEvent(event)
