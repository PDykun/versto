"""Вертикальная навигационная панель (Activity Rail, 80 px) в левой части окна."""

from __future__ import annotations

from PyQt6.QtCore import QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPalette, QPen
from PyQt6.QtWidgets import (
    QFrame,
    QPushButton,
    QStyleOptionButton,
    QVBoxLayout,
)

from core.i18n import tr
from ui.pages import (
    PAGE_ABOUT_INDEX,
    PAGE_CONVERTER_INDEX,
    PAGE_FEEDS_INDEX,
    PAGE_LIBRARY_INDEX,
    PAGE_READER_INDEX,
    PAGE_SETTINGS_INDEX,
    PAGE_STYLES_INDEX,
)
from ui.svg_icons import render_svg_pixmap, resolve_svg_icon_name
from ui.widgets.buttons_nav import count_badge_size, draw_count_badge

ACTIVITY_RAIL_WIDTH = 80
RAIL_BUTTON_WIDTH = 68
RAIL_BUTTON_HEIGHT = 56
RAIL_ICON_SIZE = 24
RAIL_BG_TASKS_ICON_SIZE = 22

_NAV_PREFIX_GLYPHS = "◫▯▢∿⚙✦●• "


def _clean_rail_caption(text: str) -> str:
    """Убирает устаревшие декоративные символы и маркеры статуса из подписи кнопки."""
    cleaned = str(text or "").replace("●", "").strip()
    return cleaned.lstrip(_NAV_PREFIX_GLYPHS).strip()


class ActivityRailButton(QPushButton):
    """Кнопка в Activity Rail с крупной SVG-иконкой, подписью и бейджем."""

    def __init__(
        self,
        icon_name: str,
        label: str = "",
        *,
        icon_size: int = RAIL_ICON_SIZE,
        show_caption: bool = True,
        parent=None,
    ):
        super().__init__(label, parent)
        self._icon_name = resolve_svg_icon_name(icon_name)
        self._icon_size = max(16, int(icon_size or RAIL_ICON_SIZE))
        self._show_caption = bool(show_caption)
        self._badge_count = 0
        self._connected_dot = "●" in str(label or "")
        self.setFixedSize(RAIL_BUTTON_WIDTH, RAIL_BUTTON_HEIGHT)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setProperty("rail", True)
        self.setProperty("nav", True)
        self.setProperty("active", False)
        self.setObjectName("NavPill")
        clean_label = _clean_rail_caption(label)
        if clean_label:
            self.setAccessibleName(clean_label)
            self.setToolTip(clean_label)

    @property
    def icon_name(self) -> str:
        return self._icon_name

    @property
    def icon_size(self) -> int:
        return self._icon_size

    @property
    def show_caption(self) -> bool:
        return self._show_caption

    @property
    def caption_text(self) -> str:
        return _clean_rail_caption(self.text()) if self._show_caption else ""

    def set_icon_name(self, icon_name: str) -> None:
        resolved = resolve_svg_icon_name(icon_name)
        if resolved != self._icon_name:
            self._icon_name = resolved
            self.update()

    @property
    def badge_count(self) -> int:
        return self._badge_count

    def set_badge_count(self, count: int) -> None:
        new_val = max(0, int(count or 0))
        if new_val != self._badge_count:
            self._badge_count = new_val
            self.update()

    @property
    def connected_dot(self) -> bool:
        return self._connected_dot

    def set_connected_dot(self, connected: bool) -> None:
        val = bool(connected)
        if val != self._connected_dot:
            self._connected_dot = val
            self.update()

    def setText(self, text: str) -> None:
        super().setText(text)
        self._connected_dot = "●" in str(text or "")
        clean_label = _clean_rail_caption(text)
        if clean_label:
            self.setAccessibleName(clean_label)
            if not self.toolTip():
                self.setToolTip(clean_label)
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(RAIL_BUTTON_WIDTH, RAIL_BUTTON_HEIGHT)

    def _icon_origin(self) -> tuple[int, int]:
        icon_x = int(round((self.width() - self._icon_size) / 2.0))
        if not self._show_caption:
            icon_y = int(round((self.height() - self._icon_size) / 2.0))
        else:
            icon_y = int(round(9.0 + (RAIL_ICON_SIZE - self._icon_size) / 2.0))
        return icon_x, icon_y

    def _resolve_accent_color(self) -> QColor:
        win = self.window()
        tokens = getattr(win, "_current_theme_tokens", None) if win is not None else None
        if isinstance(tokens, dict):
            acc = QColor(str(tokens.get("accent", "")))
            if acc.isValid():
                return acc
        return QColor(self.palette().color(QPalette.ColorRole.Highlight))

    def _resolve_status_ok_color(self) -> QColor:
        win = self.window()
        tokens = getattr(win, "_current_theme_tokens", None) if win is not None else None
        if isinstance(tokens, dict):
            col = QColor(str(tokens.get("status_ok", "")))
            if col.isValid():
                return col
        return QColor("#30D158")

    def paintEvent(self, event) -> None:
        # Рисуем стилизованный фон/рамку кнопки через QStyle, а иконку и подпись — вручную
        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        opt.text = ""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        self.style().drawControl(self.style().ControlElement.CE_PushButton, opt, painter, self)

        is_active = bool(self.property("active"))

        # Монохромная SVG-иконка в верхней части кнопки
        fg = QColor(opt.palette.color(QPalette.ColorRole.ButtonText))
        if not self.isEnabled():
            fg.setAlpha(int(fg.alpha() * 0.5))
        dpr = float(self.devicePixelRatioF() or 1.0)
        icon_x, icon_y = self._icon_origin()
        pix = render_svg_pixmap(self._icon_name, fg, size=self._icon_size, dpr=dpr)
        if not pix.isNull():
            painter.drawPixmap(icon_x, icon_y, pix)

        # Компактная подпись под иконкой
        caption = self.caption_text
        if caption:
            cap_font = QFont(self.font())
            cap_font.setPixelSize(10)
            cap_font.setWeight(QFont.Weight.DemiBold if is_active else QFont.Weight.Medium)
            painter.setFont(cap_font)
            fm = painter.fontMetrics()
            max_w = max(12, self.width() - 2)
            elided = fm.elidedText(caption, Qt.TextElideMode.ElideRight, max_w)
            painter.setPen(fg)
            text_rect = QRectF(1.0, 35.0, float(self.width() - 2), float(self.height() - 37))
            painter.drawText(
                text_rect,
                Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
                elided,
            )

        # Компактный квадратный тонированный бейдж в правом верхнем углу плитки (без наезда на иконку)
        if self._badge_count > 0:
            badge_sz = count_badge_size(self._badge_count, self.font(), micro=True)
            bw = badge_sz.width()
            bh = badge_sz.height()
            bx = float(self.width() - bw - 3)
            by = 3.0
            badge_rect = QRectF(bx, by, float(bw), float(bh))
            backdrop = opt.palette.color(
                QPalette.ColorRole.Button if is_active else QPalette.ColorRole.AlternateBase
            )
            draw_count_badge(
                painter,
                badge_rect,
                self._badge_count,
                self,
                on_primary=False,
                micro=True,
                backdrop_color=backdrop,
                cutout_width=1.5,
            )

        # Зелёная точка подключения (правый нижний угол иконки — для подключённого Ридера)
        if self._connected_dot:
            dot_col = self._resolve_status_ok_color()
            dot_r = 4.0
            cx = float(icon_x + self._icon_size + 1)
            cy = float(icon_y + self._icon_size - 2)
            bg_col = self.palette().color(QPalette.ColorRole.Window)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(bg_col)
            painter.drawEllipse(QRectF(cx - dot_r - 1.5, cy - dot_r - 1.5, (dot_r + 1.5) * 2, (dot_r + 1.5) * 2))
            painter.setBrush(dot_col)
            painter.drawEllipse(QRectF(cx - dot_r, cy - dot_r, dot_r * 2, dot_r * 2))

        painter.end()


class BackgroundTasksRailButton(ActivityRailButton):
    """Индикатор фоновых задач в нижней части Activity Rail с круговым прогрессом."""

    def __init__(self, parent=None):
        super().__init__(
            "tasks_activity",
            tr("shell.bg_tasks_label"),
            icon_size=RAIL_BG_TASKS_ICON_SIZE,
            parent=parent,
        )
        self.setObjectName("BgTasksRailBtn")
        self.setToolTip(tr("shell.bg_tasks_idle"))
        self._progress: float = 0.0  # 0.0 .. 1.0
        self._active_tasks: int = 0

    @property
    def active_tasks(self) -> int:
        return self._active_tasks

    def set_tasks_state(self, active_count: int, progress: float = 0.0, tooltip: str = "") -> None:
        self._active_tasks = max(0, int(active_count or 0))
        self._progress = max(0.0, min(1.0, float(progress or 0.0)))
        self.set_badge_count(self._active_tasks)
        if tooltip:
            self.setToolTip(tooltip)
        elif self._active_tasks > 0:
            self.setToolTip(tr("shell.bg_tasks_active", count=self._active_tasks))
        else:
            self.setToolTip(tr("shell.bg_tasks_idle"))
        self.update()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self._active_tasks <= 0:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        accent = self._resolve_accent_color()
        icon_x, icon_y = self._icon_origin()
        cx = icon_x + self._icon_size / 2.0
        cy = icon_y + self._icon_size / 2.0
        ring_d = float(self._icon_size + 8)
        ring_rect = QRectF(cx - ring_d / 2.0, cy - ring_d / 2.0, ring_d, ring_d)
        track = QColor(accent)
        track.setAlpha(45)
        painter.setPen(QPen(track, 2.0))
        painter.drawEllipse(ring_rect)

        span_deg = max(35.0, 360.0 * (self._progress if self._progress > 0.0 else 0.35))
        painter.setPen(QPen(accent, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawArc(ring_rect, 90 * 16, -int(round(span_deg * 16)))
        painter.end()


class ActivityRail(QFrame):
    """Фиксированная левая панель навигации (80 px) с верхней и нижней секциями."""

    page_requested = pyqtSignal(int)
    bg_tasks_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ActivityRail")
        self.setFixedWidth(ACTIVITY_RAIL_WIDTH)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 10, 6, 10)
        layout.setSpacing(6)
        layout.setAlignment(Qt.AlignmentFlag.AlignHCenter)

        self.nav_buttons: dict[int, ActivityRailButton] = {}

        # Верхняя группа: рабочие разделы (Ридер скрыт по умолчанию и появляется при подключении)
        top_items = [
            (PAGE_CONVERTER_INDEX, "converter_rail", tr("nav.converter")),
            (PAGE_STYLES_INDEX, "palette", tr("nav.styles")),
            (PAGE_LIBRARY_INDEX, "books", tr("nav.library")),
            (PAGE_FEEDS_INDEX, "rss", tr("nav.feeds")),
            (PAGE_READER_INDEX, "device_frame", tr("nav.reader")),
        ]
        for idx, icon_name, label in top_items:
            btn = ActivityRailButton(icon_name, label, icon_size=RAIL_ICON_SIZE, parent=self)
            btn.clicked.connect(lambda checked=False, i=idx: self.page_requested.emit(i))
            layout.addWidget(btn, 0, Qt.AlignmentFlag.AlignHCenter)
            self.nav_buttons[idx] = btn

        # Иконка «Ридер» скрыта до подключения устройства
        self.nav_buttons[PAGE_READER_INDEX].setVisible(False)

        layout.addStretch(1)

        # Разделитель перед нижней системной группой
        divider = QFrame(self)
        divider.setObjectName("RailDivider")
        divider.setFixedSize(44, 1)
        layout.addWidget(divider, 0, Qt.AlignmentFlag.AlignHCenter)

        # Нижняя группа: фоновые задачи, Настройки, О программе
        self.btn_bg_tasks = BackgroundTasksRailButton(self)
        self.btn_bg_tasks.clicked.connect(self.bg_tasks_requested.emit)
        layout.addWidget(self.btn_bg_tasks, 0, Qt.AlignmentFlag.AlignHCenter)

        bottom_items = [
            (PAGE_SETTINGS_INDEX, "gear", tr("nav.settings"), True),
            (PAGE_ABOUT_INDEX, "info", tr("nav.about"), False),
        ]
        for idx, icon_name, label, show_caption in bottom_items:
            btn = ActivityRailButton(
                icon_name,
                label,
                icon_size=RAIL_ICON_SIZE,
                show_caption=show_caption,
                parent=self,
            )
            btn.clicked.connect(lambda checked=False, i=idx: self.page_requested.emit(i))
            layout.addWidget(btn, 0, Qt.AlignmentFlag.AlignHCenter)
            self.nav_buttons[idx] = btn

        self.btn_about_icon = self.nav_buttons[PAGE_ABOUT_INDEX]
        self.set_active_page(PAGE_CONVERTER_INDEX)

    def set_active_page(self, idx: int) -> None:
        for i, btn in self.nav_buttons.items():
            is_active = i == idx
            btn.setProperty("active", is_active)
            btn.setObjectName("NavPillActive" if is_active else "NavPill")
            st = btn.style()
            if st is not None:
                st.unpolish(btn)
                st.polish(btn)
            btn.updateGeometry()
            btn.update()
