"""Кнопки навигации, переключатель темы, кнопки с бейджами и PillSelector."""

from __future__ import annotations

import math

from PyQt6.QtCore import QPointF, QRectF, QSize, Qt
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter, QPainterPath, QPalette, QPen
from PyQt6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QPushButton,
    QSizePolicy,
    QStyle,
    QStyleOptionButton,
    QWidget,
)

from core.i18n import tr
from ui.theme import parse_qcolor


class ThemeModeButton(QPushButton):
    """Кнопка сегмента переключателя режима темы с векторной отрисовкой иконок (Авто / Светлая / Тёмная)."""

    def __init__(self, kind: str, parent=None):
        super().__init__("", parent)
        self.kind = kind
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, event):
        super().paintEvent(event)

        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        col = opt.palette.color(QPalette.ColorRole.ButtonText)

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        cx = self.width() / 2.0
        cy = self.height() / 2.0

        if self.kind == "auto":
            # Комбинированная иконка «Авто»: круг день/ночь (левая половина заполнена, справа лучи солнца)
            scx = cx - 0.8
            r = 5.0
            rect = QRectF(scx - r, cy - r, r * 2.0, r * 2.0)

            pen = QPen(col, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(rect)

            half_path = QPainterPath()
            half_path.moveTo(scx, cy - r)
            half_path.arcTo(rect, 90.0, 180.0)
            half_path.closeSubpath()
            painter.fillPath(half_path, col)

            r_in = r + 1.8
            r_out = r + 3.4
            for deg in (-48, 0, 48):
                rad = math.radians(deg)
                p1 = QPointF(scx + r_in * math.cos(rad), cy + r_in * math.sin(rad))
                p2 = QPointF(scx + r_out * math.cos(rad), cy + r_out * math.sin(rad))
                painter.drawLine(p1, p2)

        elif self.kind == "light":
            # Векторная иконка Солнца (центральный диск и 8 лучей)
            r_core = 3.2
            pen = QPen(col, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.setBrush(col)
            painter.drawEllipse(QPointF(cx, cy), r_core, r_core)

            r_in = 5.3
            r_out = 7.3
            for deg in range(0, 360, 45):
                rad = math.radians(deg)
                p1 = QPointF(cx + r_in * math.cos(rad), cy + r_in * math.sin(rad))
                p2 = QPointF(cx + r_out * math.cos(rad), cy + r_out * math.sin(rad))
                painter.drawLine(p1, p2)

        elif self.kind == "dark":
            # Векторная иконка Полумесяца
            r_outer = 5.8
            r_cut = 4.7
            outer_path = QPainterPath()
            outer_path.addEllipse(QPointF(cx + 0.5, cy), r_outer, r_outer)
            cut_path = QPainterPath()
            cut_path.addEllipse(QPointF(cx + 3.1, cy - 2.0), r_cut, r_cut)
            crescent = outer_path.subtracted(cut_path)

            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(col)
            painter.drawPath(crescent)

        painter.end()


class ThemeToggleWidget(QFrame):
    """Трёхпозиционный переключатель режима темы (Авто / Светлая / Тёмная) в верхней части главного окна."""

    def __init__(self, callback=None, parent=None):
        super().__init__(parent)
        self.setObjectName("ThemeTogglePill")
        self._callback = callback
        self._mode = "auto"

        layout = QHBoxLayout(self)
        layout.setContentsMargins(3, 3, 3, 3)
        layout.setSpacing(3)

        self.btn_auto = ThemeModeButton("auto", self)
        self.btn_auto.setObjectName("ThemeAutoBtn")

        self.btn_light = ThemeModeButton("light", self)
        self.btn_light.setObjectName("ThemeLightBtn")

        self.btn_dark = ThemeModeButton("dark", self)
        self.btn_dark.setObjectName("ThemeDarkBtn")

        self._buttons = {
            "auto": self.btn_auto,
            "light": self.btn_light,
            "dark": self.btn_dark,
        }

        layout.addWidget(self.btn_auto, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.btn_light, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.btn_dark, 0, Qt.AlignmentFlag.AlignVCenter)

        self.btn_auto.clicked.connect(lambda: self._on_clicked("auto"))
        self.btn_light.clicked.connect(lambda: self._on_clicked("light"))
        self.btn_dark.clicked.connect(lambda: self._on_clicked("dark"))
        self.update_tooltips()
        self.set_mode("auto")

    def update_tooltips(self):
        self.btn_auto.setToolTip(tr("settings.theme_auto_tooltip"))
        self.btn_light.setToolTip(tr("settings.theme_day_tooltip"))
        self.btn_dark.setToolTip(tr("settings.theme_night_tooltip"))

    def set_mode(self, mode):
        m = str(mode).lower()
        self._mode = m if m in ("auto", "light", "dark") else "auto"
        for key, btn in self._buttons.items():
            is_act = key == self._mode
            btn.setProperty("active", is_act)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
            btn.update()

    def _on_clicked(self, mode):
        if mode != self._mode:
            self.set_mode(mode)
            if self._callback:
                self._callback(mode)
        else:
            self.set_mode(mode)


class AboutIconButton(QPushButton):
    """Компактная векторная кнопка «О программе» (i в кружке) для верхней панели."""

    def __init__(self, parent=None):
        super().__init__("", parent)
        self.setProperty("nav", True)
        self.setProperty("about_icon", True)
        self.setProperty("active", False)
        self.setObjectName("NavPill")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(24, 24)

    def paintEvent(self, event):
        super().paintEvent(event)
        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        col = opt.palette.color(QPalette.ColorRole.ButtonText)

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cx = self.width() / 2.0
        cy = self.height() / 2.0
        r = 6.5
        pen = QPen(col, 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(QRectF(cx - r, cy - r, r * 2.0, r * 2.0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(col)
        painter.drawEllipse(QPointF(cx, cy - 3.1), 0.95, 0.95)
        painter.setPen(pen)
        painter.drawLine(QPointF(cx, cy - 0.6), QPointF(cx, cy + 3.4))
        painter.end()


COUNT_BADGE_HEIGHT = 16
COUNT_BADGE_MIN_WIDTH = 16
COUNT_BADGE_RADIUS = 4.0
COUNT_BADGE_FONT_PX = 10
COUNT_BADGE_PAD_X = 8

COUNT_BADGE_MICRO_HEIGHT = 14
COUNT_BADGE_MICRO_MIN_WIDTH = 14
COUNT_BADGE_MICRO_RADIUS = 3.5
COUNT_BADGE_MICRO_FONT_PX = 9
COUNT_BADGE_MICRO_PAD_X = 7

COUNT_BADGE_MAX_COUNT = 99


def format_count_badge_label(count: int) -> str:
    """Форматирует числовой счётчик для единого бейджа на кнопках (с лимитом 99+)."""
    val = max(0, int(count or 0))
    if val <= 0:
        return ""
    return f"{COUNT_BADGE_MAX_COUNT}+" if val > COUNT_BADGE_MAX_COUNT else str(val)


def count_badge_font(base_font: QFont, *, micro: bool = False) -> QFont:
    """Возвращает единый шрифт для всех кнопочных счётчиков."""
    f = QFont(base_font)
    f.setPixelSize(COUNT_BADGE_MICRO_FONT_PX if micro else COUNT_BADGE_FONT_PX)
    f.setWeight(QFont.Weight.Bold)
    return f


def count_badge_size(count: int, base_font: QFont, *, micro: bool = False) -> QSize:
    """Вычисляет размер скруглённого квадратного бейджа (16×16 тулбар, 14×14 Activity Rail)."""
    label = format_count_badge_label(count)
    if not label:
        return QSize(0, 0)
    fm = QFontMetrics(count_badge_font(base_font, micro=micro))
    min_w = COUNT_BADGE_MICRO_MIN_WIDTH if micro else COUNT_BADGE_MIN_WIDTH
    height = COUNT_BADGE_MICRO_HEIGHT if micro else COUNT_BADGE_HEIGHT
    pad_x = COUNT_BADGE_MICRO_PAD_X if micro else COUNT_BADGE_PAD_X
    width = max(min_w, fm.horizontalAdvance(label) + pad_x)
    return QSize(width, height)


def resolve_widget_accent_color(widget: QWidget | None) -> QColor:
    """Возвращает акцентный цвет текущей темы для виджета."""
    if widget is not None:
        win = widget.window()
        tokens = getattr(win, "_current_theme_tokens", None) if win is not None else None
        if isinstance(tokens, dict):
            acc = QColor(str(tokens.get("accent", "")))
            if acc.isValid():
                return acc
        pal_acc = QColor(widget.palette().color(QPalette.ColorRole.Highlight))
        if pal_acc.isValid():
            return pal_acc
    return QColor(QGuiApplication.palette().color(QPalette.ColorRole.Highlight))


def is_primary_accent_button(widget: QWidget | None) -> bool:
    """Определяет, имеет ли кнопка сплошную акцентную заливку (Primary / AccentButton)."""
    if widget is None:
        return False
    variant = str(widget.property("variant") or "").strip().lower()
    return widget.objectName() == "AccentButton" or variant == "primary"


def draw_count_badge(
    painter: QPainter,
    rect: QRectF,
    count: int,
    widget: QWidget | None = None,
    *,
    on_primary: bool | None = None,
    micro: bool = False,
    backdrop_color: QColor | None = None,
    cutout_width: float = 0.0,
) -> None:
    """Рисует единый тонированный акцентный квадратный бейдж счётчика (Variant C)."""
    label = format_count_badge_label(count)
    if not label:
        return

    app_pal = QGuiApplication.palette()
    is_dark = app_pal.color(QPalette.ColorRole.Window).lightness() < 128
    accent = resolve_widget_accent_color(widget)
    primary = is_primary_accent_button(widget) if on_primary is None else bool(on_primary)

    if primary:
        lum = 0.299 * accent.red() + 0.587 * accent.green() + 0.114 * accent.blue()
        if lum > 140:
            bg_col = QColor(10, 18, 30, 62)
            border_col = QColor(10, 18, 30, 48)
            fg_col = QColor("#0B1118")
        else:
            bg_col = QColor(255, 255, 255, 56)
            border_col = QColor(255, 255, 255, 76)
            fg_col = QColor("#FFFFFF")
    else:
        bg_col = QColor(accent)
        bg_col.setAlpha(48 if is_dark else 32)
        border_col = QColor(accent)
        border_col.setAlpha(118 if is_dark else 96)
        fg_col = accent.lighter(122) if is_dark else accent.darker(115)

    radius = COUNT_BADGE_MICRO_RADIUS if micro else COUNT_BADGE_RADIUS

    painter.save()
    if widget is not None and not widget.isEnabled():
        painter.setOpacity(painter.opacity() * 0.55)

    if backdrop_color is not None and backdrop_color.isValid():
        if cutout_width > 0.0:
            cut_path = QPainterPath()
            cut_rect = rect.adjusted(-cutout_width, -cutout_width, cutout_width, cutout_width)
            cut_path.addRoundedRect(cut_rect, radius + cutout_width, radius + cutout_width)
            painter.fillPath(cut_path, backdrop_color)

    path = QPainterPath()
    path.addRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)

    if backdrop_color is not None and backdrop_color.isValid() and cutout_width <= 0.0:
        painter.fillPath(path, backdrop_color)

    painter.fillPath(path, bg_col)
    painter.setPen(QPen(border_col, 1.0))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(path)

    base_font = widget.font() if widget is not None else painter.font()
    painter.setFont(count_badge_font(base_font, micro=micro))
    painter.setPen(fg_col)
    painter.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), label)
    painter.restore()


class CountBadge(QWidget):
    """Самостоятельный квадратный тонированный бейдж счётчика (Variant C) для заголовков и панелей."""

    def __init__(self, count: int = 0, parent=None, *, micro: bool = False):
        super().__init__(parent)
        self._count = 0
        self._micro = bool(micro)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.set_count(count)

    @property
    def count(self) -> int:
        return self._count

    def set_count(self, count: int) -> None:
        new_val = max(0, int(count or 0))
        changed = new_val != self._count
        self._count = new_val
        self.setVisible(new_val > 0)
        if changed:
            self.updateGeometry()
            self.update()

    def sizeHint(self) -> QSize:
        return count_badge_size(self._count, self.font(), micro=self._micro)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def paintEvent(self, event) -> None:
        if self._count <= 0:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        draw_count_badge(
            painter,
            QRectF(0.0, 0.0, float(self.width()), float(self.height())),
            self._count,
            self,
            on_primary=False,
            micro=self._micro,
        )
        painter.end()


class BadgeButton(QPushButton):
    """Кнопка с единым квадратным тонированным бейджем счётчика справа."""

    _LEFT_PAD = 12
    _GAP = 6
    _RIGHT_PAD = 7
    _BADGE_H = COUNT_BADGE_HEIGHT
    _PIN_BADGE_RIGHT = False

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self._badge_count = 0

    @property
    def badge_count(self) -> int:
        return self._badge_count

    def set_badge_count(self, count: int):
        new_val = max(0, int(count or 0))
        if new_val != self._badge_count:
            self._badge_count = new_val
            self.updateGeometry()
            parent = self.parentWidget()
            if parent is not None:
                parent.updateGeometry()
                lay = parent.layout()
                if lay is not None:
                    lay.invalidate()
                    lay.activate()
            self.update()

    def _metrics(self) -> tuple[int, int, int, int]:
        if bool(self.property("compact")):
            return (10, 5, 7, COUNT_BADGE_HEIGHT)
        return (self._LEFT_PAD, self._GAP, self._RIGHT_PAD, self._BADGE_H)

    def _badge_font(self) -> QFont:
        return count_badge_font(self.font())

    def _badge_width(self) -> int:
        return count_badge_size(self._badge_count, self.font()).width()

    def sizeHint(self) -> QSize:
        base = super().sizeHint()
        if self._badge_count <= 0:
            return base
        left_pad, gap, right_pad, _ = self._metrics()
        f = QFont(self.font())
        if f.weight() < QFont.Weight.DemiBold:
            f.setWeight(QFont.Weight.DemiBold)
        fm = QFontMetrics(f)
        text_w = max(fm.horizontalAdvance(self.text()), fm.boundingRect(self.text()).width())
        extra = 4 if bool(self.property("compact")) else 8
        needed_w = left_pad + text_w + gap + self._badge_width() + right_pad + extra
        return QSize(max(base.width(), needed_w), base.height())

    def minimumSizeHint(self) -> QSize:
        base = super().minimumSizeHint()
        sh = self.sizeHint()
        return QSize(max(base.width(), sh.width()), max(base.height(), sh.height()))

    def paintEvent(self, event):
        if self._badge_count <= 0:
            super().paintEvent(event)
            return

        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        text = opt.text
        opt.text = ""

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.style().drawControl(QStyle.ControlElement.CE_PushButtonBevel, opt, painter, self)

        left_pad, gap, right_pad, badge_h = self._metrics()
        badge_w = self._badge_width()
        fm = QFontMetrics(self.font())
        avail_text_w = max(0.0, self.width() - left_pad - gap - badge_w - right_pad)
        elided = fm.elidedText(text, Qt.TextElideMode.ElideRight, max(10, int(avail_text_w)))
        drawn_text_w = min(avail_text_w, float(fm.horizontalAdvance(elided)))

        if self._PIN_BADGE_RIGHT:
            text_x = float(left_pad)
            text_w = avail_text_w
            bx = float(self.width() - right_pad - badge_w)
        else:
            group_w = drawn_text_w + gap + badge_w
            start_x = max(float(left_pad), (self.width() - group_w) / 2.0)
            text_x = start_x
            text_w = drawn_text_w + 2.0
            bx = start_x + drawn_text_w + gap

        text_rect = QRectF(text_x, 0.0, max(0.0, text_w), float(self.height()))
        painter.setFont(self.font())
        painter.setPen(opt.palette.color(QPalette.ColorRole.ButtonText))
        painter.drawText(text_rect, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), elided)

        by = (self.height() - badge_h) / 2.0
        badge_rect = QRectF(bx, by, float(badge_w), float(badge_h))
        draw_count_badge(painter, badge_rect, self._badge_count, self)
        painter.end()


class NavTabButton(BadgeButton):
    """Кнопка вкладки верхней навигации и бокового меню с чип-бейджем справа."""

    _LEFT_PAD = 12
    _RIGHT_PAD = 6
    _PIN_BADGE_RIGHT = True


class PillSelector(QWidget):
    """Горизонтальный (или сеточный при max_cols) переключатель-пилюля."""

    def __init__(
        self,
        options,
        default=None,
        callback=None,
        parent=None,
        segmented=False,
        compact: bool = False,
        expand: bool = False,
        icon_map: dict[str, str] | None = None,
        tooltip_map: dict[str, str] | None = None,
        max_cols: int | None = None,
    ):
        super().__init__(parent)
        self._callbacks = [callback] if callback else []
        self._buttons = {}
        self._current_val = None
        self._compact = bool(compact)
        self._expand = bool(expand)
        self._max_cols = int(max_cols) if max_cols and int(max_cols) > 0 else None
        icon_map = icon_map or {}
        tooltip_map = tooltip_map or {}

        use_grid = (self._max_cols is not None) and (not segmented)

        h_pol = QSizePolicy.Policy.Expanding if self._expand else QSizePolicy.Policy.Fixed
        self.setSizePolicy(h_pol, QSizePolicy.Policy.Fixed)

        if use_grid:
            layout: QHBoxLayout | QGridLayout = QGridLayout(self)
            layout.setContentsMargins(0, 0, 0, 0)
            sp = 4 if self._compact else 6
            layout.setHorizontalSpacing(sp)
            layout.setVerticalSpacing(sp)
        else:
            outer_layout = QHBoxLayout(self)
            outer_layout.setContentsMargins(0, 0, 0, 0)
            outer_layout.setSpacing(0)
            if segmented:
                container = QFrame(self)
                container.setObjectName("SegmentedSwitch")
                if self._compact:
                    container.setProperty("compact", True)
                container.setSizePolicy(h_pol, QSizePolicy.Policy.Fixed)
                layout = QHBoxLayout(container)
                pad = 2 if self._compact else 3
                layout.setContentsMargins(pad, pad, pad, pad)
                layout.setSpacing(2)
                outer_layout.addWidget(container, 1 if self._expand else 0)
            else:
                layout = outer_layout
                layout.setSpacing(4 if self._compact else 6)

        from ui.svg_icons import SvgIconButton

        for idx, opt in enumerate(options):
            label, val = opt if isinstance(opt, tuple) else (str(opt), str(opt))
            icon_name = icon_map.get(val)
            if icon_name:
                btn = SvgIconButton(icon_name, icon_size=13 if self._compact else 14)
                btn.setProperty("icon_only", True)
                btn.setFixedSize(26 if self._compact else 30, 22 if self._compact else 24)
                btn.setToolTip(tooltip_map.get(val, label))
            else:
                btn = QPushButton(label)
                if val in tooltip_map:
                    btn.setToolTip(tooltip_map[val])
            btn.setProperty("pill", True)
            if segmented:
                btn.setProperty("segmented", True)
            if self._compact:
                btn.setProperty("compact", True)
            if (self._expand or use_grid) and not icon_name:
                btn.setSizePolicy(QSizePolicy.Policy.MinimumExpanding, QSizePolicy.Policy.Fixed)
            elif not icon_name:
                btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self._buttons[val] = btn
            if isinstance(layout, QGridLayout) and self._max_cols is not None:
                row, col = divmod(idx, self._max_cols)
                layout.addWidget(btn, row, col)
            elif self._expand:
                layout.addWidget(btn, 0)
            else:
                layout.addWidget(btn, 0, Qt.AlignmentFlag.AlignVCenter)
            btn.clicked.connect(lambda checked=False, v=val: self._on_clicked(v))

        initial = default if default in self._buttons else (next(iter(self._buttons)) if self._buttons else None)
        if initial is not None:
            self.set(initial)

    def _apply_button_styles(self):
        win = self.window()
        halos_active = bool(getattr(win, "_halos_active", False)) if win is not None else False
        c_pill = None
        if halos_active:
            from ui.theme import parse_theme_tokens_from_qss

            tokens = getattr(win, "_current_theme_tokens", None)
            if not isinstance(tokens, dict):
                tokens = parse_theme_tokens_from_qss(
                    getattr(win, "_current_qss", ""),
                    getattr(win, "_current_eff_mode", "dark"),
                )
            c_pill = parse_qcolor(tokens.get("halo_pill", "rgba(0, 0, 0, 0)"))
            if c_pill.alpha() == 0:
                c_pill = None

        for val, btn in self._buttons.items():
            is_sel = val == self._current_val
            btn.blockSignals(True)
            btn.setChecked(is_sel)
            btn.blockSignals(False)
            btn.setObjectName("OptionPillActive" if is_sel else "OptionPill")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
            if c_pill is not None and is_sel:
                from ui.theme import _apply_halo_effect

                _apply_halo_effect(btn, c_pill, blur_radius=16)
            elif btn.graphicsEffect() is not None:
                btn.setGraphicsEffect(None)
            btn.update()

    def _on_clicked(self, val):
        if val != self._current_val:
            self.set(val)
            for cb in self._callbacks:
                cb(val)
        else:
            self._apply_button_styles()

    def get(self):
        return self._current_val or ""

    def set(self, val):
        if val in self._buttons:
            self._current_val = val
            self._apply_button_styles()

    def set_option_visible(self, val, visible: bool):
        btn = self._buttons.get(val)
        if btn is None:
            return
        btn.setVisible(bool(visible))
        if not visible and self._current_val == val:
            fallback = next((k for k, b in self._buttons.items() if k != val and not b.isHidden()), None)
            if fallback is not None:
                self.set(fallback)
