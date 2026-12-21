"""Виджет отображения реальных постраничных рендеров fb2cng (PDF -> pypdfium2) внутри рамки ридера."""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPixmap
from PyQt6.QtWidgets import QSizePolicy, QWidget

from core.i18n import tr


class RealBookPreviewWidget(QWidget):
    """Отображает отрендеренные страницы PDF (100% WYSIWYG) с поддержкой листания и статуса загрузки."""

    pageChanged = pyqtSignal(int, int)  # (current_index_0based, total_pages)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._pages_png: list[bytes] = []
        self._pixmaps: list[QPixmap | None] = []
        self._current_index: int = 0
        self._display_mode: str = "eink"
        self._loading: bool = False
        self._status_text: str = ""
        self._error_text: str = ""
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_display_mode(self, mode: str) -> None:
        self._display_mode = str(mode or "eink").strip().lower()
        self.update()

    def set_loading(self, loading: bool, text: str = "") -> None:
        self._loading = bool(loading)
        self._status_text = str(text or "")
        if loading:
            self._error_text = ""
        self.update()

    def set_error(self, message: str) -> None:
        self._loading = False
        self._error_text = str(message or "").strip()
        self.update()

    def set_pages(self, pages_png: list[bytes] | tuple[bytes, ...], *, keep_page: bool = True) -> None:
        self._pages_png = list(pages_png or [])
        self._pixmaps = [None] * len(self._pages_png)
        self._loading = False
        self._error_text = ""
        if not self._pages_png:
            self._current_index = 0
        elif keep_page:
            self._current_index = max(0, min(self._current_index, len(self._pages_png) - 1))
        else:
            self._current_index = 0
        self.pageChanged.emit(self._current_index, len(self._pages_png))
        self.update()

    def page_count(self) -> int:
        return len(self._pages_png)

    def current_page_index(self) -> int:
        return self._current_index

    def go_to_page(self, index: int) -> None:
        if not self._pages_png:
            return
        clamped = max(0, min(int(index), len(self._pages_png) - 1))
        if clamped != self._current_index:
            self._current_index = clamped
            self.pageChanged.emit(self._current_index, len(self._pages_png))
            self.update()

    def prev_page(self) -> None:
        self.go_to_page(self._current_index - 1)

    def next_page(self) -> None:
        self.go_to_page(self._current_index + 1)

    def _get_pixmap(self, idx: int) -> QPixmap | None:
        if idx < 0 or idx >= len(self._pages_png):
            return None
        pm = self._pixmaps[idx]
        if pm is None:
            pm = QPixmap()
            if pm.loadFromData(self._pages_png[idx], "PNG"):
                self._pixmaps[idx] = pm
            else:
                return None
        return pm

    def wheelEvent(self, event) -> None:
        delta = event.angleDelta().y()
        if delta < 0:
            self.next_page()
            event.accept()
            return
        if delta > 0:
            self.prev_page()
            event.accept()
            return
        super().wheelEvent(event)

    def keyPressEvent(self, event) -> None:
        key = event.key()
        if key in (Qt.Key.Key_Right, Qt.Key.Key_PageDown, Qt.Key.Key_Down, Qt.Key.Key_Space):
            self.next_page()
            event.accept()
            return
        if key in (Qt.Key.Key_Left, Qt.Key.Key_PageUp, Qt.Key.Key_Up):
            self.prev_page()
            event.accept()
            return
        if key == Qt.Key.Key_Home:
            self.go_to_page(0)
            event.accept()
            return
        if key == Qt.Key.Key_End and self._pages_png:
            self.go_to_page(len(self._pages_png) - 1)
            event.accept()
            return
        super().keyPressEvent(event)

    def _bg_color(self) -> QColor:
        if self._display_mode == "dark":
            return QColor("#1B1E24")
        if self._display_mode == "paper":
            return QColor("#FDFBF7")
        return QColor("#ECEAE2")

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        bg = self._bg_color()
        painter.fillRect(self.rect(), bg)

        if self._error_text:
            painter.setPen(QColor("#EF4444") if self._display_mode == "dark" else QColor("#B91C1C"))
            font = QFont()
            font.setPointSize(11)
            painter.setFont(font)
            painter.drawText(
                self.rect().adjusted(20, 20, -20, -20),
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                self._error_text,
            )
            painter.end()
            return

        pm = self._get_pixmap(self._current_index)
        if pm is not None and not pm.isNull():
            dpr = max(1.0, float(self.devicePixelRatioF() or 1.0))
            target_w = max(1, int(round(self.width() * dpr)))
            target_h = max(1, int(round(self.height() * dpr)))
            scaled = pm.scaled(
                target_w,
                target_h,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            scaled.setDevicePixelRatio(dpr)
            draw_w = scaled.width() / dpr
            draw_h = scaled.height() / dpr
            x = int(round((self.width() - draw_w) / 2.0))
            y = int(round((self.height() - draw_h) / 2.0))
            painter.drawPixmap(x, y, scaled)
        elif not self._loading:
            painter.setPen(QColor("#8B93A3") if self._display_mode == "dark" else QColor("#6B7280"))
            font = QFont()
            font.setPointSize(11)
            painter.setFont(font)
            painter.drawText(
                self.rect().adjusted(20, 20, -20, -20),
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                tr("preview.real_empty"),
            )

        if self._loading:
            # Полупрозрачная компактная плашка статуса сверху, не закрывая текущую страницу
            pill_h = 26
            pill_w = min(max(160, self.width() - 32), 260)
            px = (self.width() - pill_w) // 2
            py = 12
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(20, 24, 32, 205))
            painter.drawRoundedRect(px, py, pill_w, pill_h, 13, 13)
            painter.setPen(QColor("#F3F4F6"))
            font = QFont()
            font.setPointSize(10)
            painter.setFont(font)
            label = self._status_text or tr("preview.real_rendering")
            painter.drawText(px + 10, py, pill_w - 20, pill_h, Qt.AlignmentFlag.AlignCenter, label)

        painter.end()
