"""Виджет-рамка реального E-Ink ридера вокруг встроенного WebView предпросмотра.

Поддерживает реалистичные отключаемые силуэты устройств (Kindle Paperwhite, Kindle Scribe,
Kobo Libra Colour, PocketBook InkPad 4, reMarkable Paper Pro, Apple Books) с сохранением
соотношения сторон экрана и аккуратной отрисовкой через QPainter.
"""

from __future__ import annotations

from PyQt6.QtCore import QRect, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPen
from PyQt6.QtWidgets import QSizePolicy, QWidget

from core.style_presets import get_preview_device_frame


class ReaderDeviceFrameWidget(QWidget):
    """Оборачивает виджет предпросмотра в реалистичный отключаемый силуэт электронного ридера."""

    screenSizeChanged = pyqtSignal(int, int)

    def __init__(self, inner_widget: QWidget, parent: QWidget | None = None):
        super().__init__(parent)
        self._inner = inner_widget
        self._inner.setParent(self)
        self._device_id = "kindle"
        self._frame_enabled = True
        self._display_mode = "eink"
        self._spec = get_preview_device_frame(self._device_id)
        self._last_screen_size: tuple[int, int] = (0, 0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(280, 320)
        self._layout_inner()

    def screen_size(self) -> tuple[int, int]:
        """Возвращает текущие логические размеры области экрана (width, height)."""
        _bezel, screen_rect = self._compute_geometries()
        return max(1, screen_rect.width()), max(1, screen_rect.height())

    def set_device_frame(self, device_id: str):
        """Устанавливает модель устройства для рамки предпросмотра по ID."""
        self.set_device_spec(get_preview_device_frame(device_id))

    def set_device_spec(self, spec: dict):
        """Устанавливает полную спецификацию рамки и экрана из текущего профиля устройства."""
        self._spec = dict(spec) if isinstance(spec, dict) else get_preview_device_frame("kindle")
        self._device_id = str(self._spec.get("profile_id") or self._spec.get("id") or "kindle")
        self._layout_inner()
        self.update()

    def set_frame_enabled(self, enabled: bool):
        """Включает или выключает отображение силуэта устройства (без рамки -> разворот)."""
        self._frame_enabled = bool(enabled)
        self._layout_inner()
        self.update()

    def set_display_mode(self, mode: str):
        """Устанавливает режим экрана ('eink', 'paper', 'dark') для подстройки внутренней рамки."""
        self._display_mode = str(mode or "eink").strip().lower()
        self.update()

    def is_frame_enabled(self) -> bool:
        return self._frame_enabled

    def device_id(self) -> str:
        return self._device_id

    def _compute_geometries(self) -> tuple[QRect, QRect]:
        """Возвращает (bezel_rect, screen_rect) с учётом пропорций выбранного ридера."""
        w = max(1, self.width())
        h = max(1, self.height())
        if not self._frame_enabled:
            pad = 4
            rect = QRect(pad, pad, max(1, w - 2 * pad), max(1, h - 2 * pad))
            return rect, rect

        spec = self._spec
        bt = int(spec.get("top_px", 14))
        bb = int(spec.get("chin_px", 34))
        side = int(spec.get("side_px", 14))
        bl = int(spec.get("left_grip_px", side))
        br = int(spec.get("right_grip_px", side))
        ratio = float(spec.get("aspect", 0.75))

        outer_pad_x = 18
        outer_pad_y = 12
        avail_w = max(180, w - 2 * outer_pad_x)
        avail_h = max(220, h - 2 * outer_pad_y)

        # Рассчитываем максимальный прямоугольник экрана, сохраняя aspect = screen_w / screen_h
        max_sw = max(140, avail_w - bl - br)
        max_sh = max(180, avail_h - bt - bb)
        if max_sw / max_sh > ratio:
            screen_h = max_sh
            screen_w = int(round(screen_h * ratio))
        else:
            screen_w = max_sw
            screen_h = int(round(screen_w / ratio))

        bezel_w = screen_w + bl + br
        bezel_h = screen_h + bt + bb
        bx = (w - bezel_w) // 2
        by = (h - bezel_h) // 2
        bezel_rect = QRect(bx, by, bezel_w, bezel_h)
        screen_rect = QRect(bx + bl, by + bt, screen_w, screen_h)
        return bezel_rect, screen_rect

    def _layout_inner(self):
        if self._inner is None:
            return
        _bezel, screen_rect = self._compute_geometries()
        self._inner.setGeometry(screen_rect)
        new_sz = (max(1, screen_rect.width()), max(1, screen_rect.height()))
        if new_sz != self._last_screen_size:
            self._last_screen_size = new_sz
            self.screenSizeChanged.emit(new_sz[0], new_sz[1])

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._layout_inner()

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self._frame_enabled:
            return

        bezel_rect, screen_rect = self._compute_geometries()
        spec = self._spec
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        radius = float(spec.get("outer_radius", 20))
        bezel_color = QColor(spec.get("bezel_color", "#202226"))
        bezel_border = QColor(spec.get("bezel_border", "#3A3E46"))
        brand_text = str(spec.get("logo", "") or "")
        has_side_buttons = bool(spec.get("side_buttons", False))
        has_bottom_buttons = bool(spec.get("bottom_buttons", False))

        # Мягкая внешняя тень под корпусом ридера
        for step, alpha in ((8, 12), (5, 22), (2, 34)):
            shadow_rect = QRectF(bezel_rect).adjusted(-step * 0.5, step * 0.8, step * 0.5, step * 1.4)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, alpha))
            painter.drawRoundedRect(shadow_rect, radius + step * 0.4, radius + step * 0.4)

        # Корпус устройства с лёгким градиентом блика
        grad = QLinearGradient(
            float(bezel_rect.left()),
            float(bezel_rect.top()),
            float(bezel_rect.right()),
            float(bezel_rect.bottom()),
        )
        grad.setColorAt(0.0, bezel_color.lighter(112))
        grad.setColorAt(0.5, bezel_color)
        grad.setColorAt(1.0, bezel_color.darker(115))
        painter.setBrush(grad)
        painter.setPen(QPen(bezel_border, 1.3))
        painter.drawRoundedRect(QRectF(bezel_rect), radius, radius)

        # Внутренняя тонкая канавка вокруг E-Ink матрицы
        recess_rect = QRectF(screen_rect).adjusted(-1.5, -1.5, 1.5, 1.5)
        recess_color = QColor("#101215") if self._display_mode == "dark" else QColor("#000000")
        recess_color.setAlpha(90)
        painter.setPen(QPen(recess_color, 1.5))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(recess_rect, 3.0, 3.0)

        # Аппаратные кнопки листания для Kobo / PocketBook
        btn_color = bezel_border.lighter(115)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(btn_color)
        if has_side_buttons:
            cx = screen_rect.right() + (bezel_rect.right() - screen_rect.right()) // 2
            mid_y = screen_rect.center().y()
            painter.drawRoundedRect(QRectF(cx - 3.5, mid_y - 36, 7, 26), 3.5, 3.5)
            painter.drawRoundedRect(QRectF(cx - 3.5, mid_y + 10, 7, 26), 3.5, 3.5)
        elif has_bottom_buttons:
            cy = screen_rect.bottom() + (bezel_rect.bottom() - screen_rect.bottom()) // 2
            cx = bezel_rect.center().x()
            for dx in (-44, -18, 18, 44):
                painter.drawRoundedRect(QRectF(cx + dx - 8, cy - 3, 16, 6), 3.0, 3.0)

        # Сдержанный шильдик бренда на нижнем поле
        if brand_text and not has_bottom_buttons:
            bb_rect = QRectF(
                bezel_rect.left(),
                screen_rect.bottom() + 2,
                bezel_rect.width(),
                max(14, bezel_rect.bottom() - screen_rect.bottom() - 4),
            )
            font = QFont()
            font.setPointSize(9)
            font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.4)
            painter.setFont(font)
            text_color = QColor("#6E7480") if bezel_color.lightness() > 140 else QColor("#9AA0AB")
            text_color.setAlpha(185)
            painter.setPen(text_color)
            painter.drawText(bb_rect, Qt.AlignmentFlag.AlignCenter, brand_text)

        painter.end()
