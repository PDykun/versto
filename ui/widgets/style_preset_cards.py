"""Компактные визуальные виджеты для студии стилей Versto.

Содержит:
- StyleThemeCard — карточка лёгкого стиля оформления для левой колонки (мини-превью + название);
- VisualMiniCard / VisualPresetGrid — сетка миниатюр-карточек (главы, буквица, виньетки) с кремовым бумажным превью;
- PageMarginDiagramWidget — интерактивная схема 4 полей страницы (подсвечивает поля в превью);
- ToggleSwitchRow — строка-переключатель (наследник QCheckBox) с iOS-тумблером справа;
- AccordionSectionWidget — компактная сворачиваемая секция для вкладки «Элементы»;
- CssSyntaxHighlighter — лёгкая подсветка синтаксиса CSS для вкладки «CSS (Pro)».
"""

from __future__ import annotations

import re

from PyQt6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPalette, QPen, QSyntaxHighlighter, QTextCharFormat
from PyQt6.QtWidgets import (
    QCheckBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from core.i18n import tr


class _StyleMiniThumb(QWidget):
    """Миниатюра типографики (32×40 px) для карточки лёгкого стиля."""

    def __init__(self, thumb_cfg: dict | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self._cfg = dict(thumb_cfg or {})
        self.setFixedSize(32, 40)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        bg = QColor(self._cfg.get("bg", "#F8F5EE"))
        accent = QColor(self._cfg.get("accent", "#1E1E1E"))
        painter.setBrush(bg)
        painter.setPen(QPen(QColor(0, 0, 0, 32), 1.0))
        painter.drawRoundedRect(rect, 4.0, 4.0)

        # Заголовок
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(accent)
        title_align = self._cfg.get("align", self._cfg.get("title_align", "center"))
        tw = 17.0
        tx = 7.5 if title_align == "center" else 4.5
        painter.drawRoundedRect(QRectF(tx, 6.0, tw, 2.2), 1.0, 1.0)

        # Буквица + строки текста
        has_dropcap = bool(self._cfg.get("dropcap", True))
        line_color = QColor("#64748B")
        line_color.setAlpha(175)
        if has_dropcap:
            f = QFont("Georgia", 9, QFont.Weight.Bold)
            painter.setFont(f)
            painter.setPen(accent)
            painter.drawText(QRectF(3.5, 10.5, 10.5, 12.5), Qt.AlignmentFlag.AlignCenter, "В")
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(line_color)
            painter.drawRect(QRectF(14.5, 12.5, 12.5, 1.5))
            painter.drawRect(QRectF(14.5, 16.0, 11.5, 1.5))
            painter.drawRect(QRectF(14.5, 19.5, 12.5, 1.5))
            y_start = 23.5
        else:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(line_color)
            y_start = 12.5

        y = y_start
        while y < 35.5:
            lw = 22.0 if y < 31.5 else 15.0
            painter.drawRect(QRectF(4.5, y, lw, 1.4))
            y += 3.6
        painter.end()


class StyleThemeCard(QFrame):
    """Компактная карточка лёгкого стиля оформления для левой колонки."""

    clicked = pyqtSignal(str)
    deleteRequested = pyqtSignal(str)

    def __init__(
        self,
        preset_id: str,
        title: str,
        subtitle: str = "",
        thumb_cfg: dict | None = None,
        removable: bool = False,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.preset_id = str(preset_id)
        self._active = False
        self.setObjectName("StyleThemeCard")
        self.setProperty("active", False)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        row = QHBoxLayout(self)
        row.setContentsMargins(7, 6, 7, 6)
        row.setSpacing(8)

        self._thumb = _StyleMiniThumb(thumb_cfg, self)
        row.addWidget(self._thumb, 0, Qt.AlignmentFlag.AlignTop)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(2)
        self._lbl_title = QLabel(title, self)
        self._lbl_title.setObjectName("StyleThemeCardTitle")
        self._lbl_title.setMinimumWidth(0)
        self._lbl_title.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._lbl_sub = QLabel(subtitle, self)
        self._lbl_sub.setObjectName("StyleThemeCardSub")
        self._lbl_sub.setWordWrap(True)
        self._lbl_sub.setMinimumWidth(0)
        self._lbl_sub.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self._lbl_sub.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._lbl_sub.setVisible(bool(subtitle))
        text_col.addWidget(self._lbl_title)
        text_col.addWidget(self._lbl_sub)
        row.addLayout(text_col, 1)

        if removable:
            self._btn_del = QToolButton(self)
            self._btn_del.setObjectName("StyleThemeDeleteBtn")
            self._btn_del.setText("×")
            self._btn_del.setFixedSize(18, 18)
            self._btn_del.setCursor(Qt.CursorShape.PointingHandCursor)
            self._btn_del.setToolTip(tr("styles.delete_user_preset_tooltip"))
            self._btn_del.clicked.connect(lambda: self.deleteRequested.emit(self.preset_id))
            row.addWidget(self._btn_del, 0, Qt.AlignmentFlag.AlignTop)

    def set_active(self, active: bool):
        active = bool(active)
        if self._active == active:
            return
        self._active = active
        self.setProperty("active", active)
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.preset_id)
            event.accept()
            return
        super().mousePressEvent(event)


class _MiniPaperPreview(QWidget):
    """Кремовое бумажное мини-превью книжной типографики внутри VisualMiniCard."""

    def __init__(self, kind: str, item_id: str, glyph: str = "", parent: QWidget | None = None):
        super().__init__(parent)
        self._kind = str(kind)
        self._item_id = str(item_id)
        self._glyph = str(glyph)
        self.setFixedHeight(32 if self._kind == "vignette" else 44)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = float(self.width())
        h = float(self.height())
        rect = QRectF(0.5, 0.5, w - 1.0, h - 1.0)

        # Бумажная подложка (#F8F5EE) с мягкой рамкой
        painter.setBrush(QColor("#F8F5EE"))
        painter.setPen(QPen(QColor(0, 0, 0, 26), 1.0))
        painter.drawRoundedRect(rect, 6.0, 6.0)

        ink = QColor("#1F2328")
        muted = QColor("#64748B")
        line_col = QColor(71, 85, 105, 130)
        crimson = QColor("#991B1B")
        navy = QColor("#1E3A8A")

        if self._kind == "chapter":
            self._paint_chapter(painter, w, h, ink, muted, line_col, crimson)
        elif self._kind == "dropcap":
            self._paint_dropcap(painter, w, h, ink, line_col, crimson, navy)
        elif self._kind == "vignette":
            self._paint_vignette(painter, w, h, ink, muted)
        painter.end()

    def _paint_chapter(self, painter: QPainter, w: float, h: float, ink, muted, line_col, crimson):
        f_serif = QFont("Georgia", 9, QFont.Weight.Bold)
        if self._item_id == "classic":
            painter.setFont(f_serif)
            painter.setPen(ink)
            painter.drawText(QRectF(6.0, 5.0, w - 12.0, 14.0), Qt.AlignmentFlag.AlignCenter, "Глава I")
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(line_col)
            painter.drawRoundedRect(QRectF(14.0, 23.0, w - 28.0, 1.8), 0.9, 0.9)
            painter.drawRoundedRect(QRectF(14.0, 28.5, w - 38.0, 1.8), 0.9, 0.9)
            painter.drawRoundedRect(QRectF(14.0, 34.0, w - 32.0, 1.8), 0.9, 0.9)
        elif self._item_id == "modern":
            painter.setFont(QFont("Georgia", 9, QFont.Weight.Bold))
            painter.setPen(ink)
            painter.drawText(
                QRectF(10.0, 5.0, w - 20.0, 14.0),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                "Глава I",
            )
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#3B82F6"))
            painter.drawRoundedRect(QRectF(10.0, 20.5, 24.0, 1.8), 0.9, 0.9)
            painter.setBrush(line_col)
            painter.drawRoundedRect(QRectF(10.0, 26.5, w - 22.0, 1.8), 0.9, 0.9)
            painter.drawRoundedRect(QRectF(10.0, 32.0, w - 34.0, 1.8), 0.9, 0.9)
        elif self._item_id == "ornamental":
            painter.setFont(f_serif)
            painter.setPen(crimson)
            painter.drawText(QRectF(6.0, 4.0, w - 12.0, 14.0), Qt.AlignmentFlag.AlignCenter, "Глава I")
            # Декоративная линия с ромбом
            cy = 21.5
            mid = w / 2.0
            painter.setPen(QPen(QColor(153, 27, 27, 140), 0.9))
            painter.drawLine(QPointF(mid - 26.0, cy), QPointF(mid - 6.0, cy))
            painter.drawLine(QPointF(mid + 6.0, cy), QPointF(mid + 26.0, cy))
            painter.setFont(QFont("Georgia", 7))
            painter.setPen(crimson)
            painter.drawText(QRectF(mid - 6.0, cy - 6.0, 12.0, 12.0), Qt.AlignmentFlag.AlignCenter, "◇")
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(line_col)
            painter.drawRoundedRect(QRectF(14.0, 28.0, w - 28.0, 1.8), 0.9, 0.9)
            painter.drawRoundedRect(QRectF(14.0, 33.5, w - 38.0, 1.8), 0.9, 0.9)
        else:  # minimal
            painter.setFont(QFont("Georgia", 8))
            painter.setPen(muted)
            painter.drawText(QRectF(6.0, 6.0, w - 12.0, 13.0), Qt.AlignmentFlag.AlignCenter, "— I —")
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(line_col)
            painter.drawRoundedRect(QRectF(14.0, 23.5, w - 28.0, 1.8), 0.9, 0.9)
            painter.drawRoundedRect(QRectF(14.0, 29.0, w - 36.0, 1.8), 0.9, 0.9)
            painter.drawRoundedRect(QRectF(14.0, 34.5, w - 28.0, 1.8), 0.9, 0.9)

    def _paint_dropcap(self, painter: QPainter, w: float, h: float, ink, line_col, crimson, navy):
        if self._item_id == "none":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(line_col)
            painter.drawRoundedRect(QRectF(18.0, 11.0, w - 28.0, 2.0), 1.0, 1.0)
            painter.drawRoundedRect(QRectF(10.0, 17.5, w - 20.0, 2.0), 1.0, 1.0)
            painter.drawRoundedRect(QRectF(10.0, 24.0, w - 20.0, 2.0), 1.0, 1.0)
            painter.drawRoundedRect(QRectF(10.0, 30.5, w - 34.0, 2.0), 1.0, 1.0)
            return

        if self._item_id == "classic":
            dc_col = ink
            framed = False
            sz = 17
        elif self._item_id == "ornate":
            dc_col = crimson
            framed = True
            sz = 16
        else:  # accent
            dc_col = navy
            framed = False
            sz = 19

        box = QRectF(10.0, 7.0, 22.0, 26.0)
        if framed:
            painter.setPen(QPen(QColor(153, 27, 27, 150), 1.0))
            painter.setBrush(QColor(153, 27, 27, 14))
            painter.drawRoundedRect(box.adjusted(0.5, 1.0, -0.5, -1.0), 3.0, 3.0)

        f = QFont("Georgia", sz, QFont.Weight.Bold)
        painter.setFont(f)
        painter.setPen(dc_col)
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, "В")

        rx = 36.0
        rw = max(16.0, w - rx - 10.0)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(line_col)
        painter.drawRoundedRect(QRectF(rx, 10.0, rw, 2.0), 1.0, 1.0)
        painter.drawRoundedRect(QRectF(rx, 16.5, rw * 0.92, 2.0), 1.0, 1.0)
        painter.drawRoundedRect(QRectF(rx, 23.0, rw * 0.96, 2.0), 1.0, 1.0)
        painter.drawRoundedRect(QRectF(10.0, 32.5, w - 24.0, 2.0), 1.0, 1.0)

    def _paint_vignette(self, painter: QPainter, w: float, h: float, ink, muted):
        cy = h / 2.0
        mid = w / 2.0
        if self._item_id == "none":
            painter.setPen(QPen(muted, 1.0))
            painter.drawLine(QPointF(mid - 10.0, cy), QPointF(mid + 10.0, cy))
            return
        if self._item_id == "minimal":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(ink)
            for dx in (-10.0, 0.0, 10.0):
                painter.drawEllipse(QPointF(mid + dx, cy), 1.7, 1.7)
            return
        painter.setPen(QPen(QColor(31, 35, 40, 110), 0.9))
        painter.drawLine(QPointF(10.0, cy), QPointF(mid - 9.0, cy))
        painter.drawLine(QPointF(mid + 9.0, cy), QPointF(w - 10.0, cy))
        painter.setFont(QFont("Georgia", 10))
        painter.setPen(ink)
        painter.drawText(QRectF(mid - 9.0, 0.0, 18.0, h), Qt.AlignmentFlag.AlignCenter, self._glyph or "❦")


class VisualMiniCard(QPushButton):
    """Визуальная карточка-миниатюра для выбора стиля главы, буквицы или виньетки."""

    def __init__(
        self,
        item_id: str,
        glyph: str,
        label: str,
        tooltip: str = "",
        kind: str = "glyph",
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.item_id = str(item_id)
        self._kind = str(kind)
        self.setObjectName("VisualMiniCard")
        self.setProperty("cardKind", self._kind)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        if self._kind in ("chapter", "dropcap"):
            self._target_height = 86
        elif self._kind == "vignette":
            self._target_height = 74
        else:
            self._target_height = 58
        self.setFixedHeight(self._target_height)
        if tooltip:
            self.setToolTip(tooltip)

        lay = QVBoxLayout(self)
        if self._kind != "glyph":
            lay.setContentsMargins(8, 8, 8, 7)
            lay.setSpacing(6)
        else:
            lay.setContentsMargins(6, 6, 6, 5)
            lay.setSpacing(3)

        if self._kind in ("chapter", "dropcap", "vignette"):
            self._paper_preview = _MiniPaperPreview(self._kind, self.item_id, glyph=glyph, parent=self)
            lay.addWidget(self._paper_preview)
        else:
            self._glyph_lbl = QLabel(glyph, self)
            self._glyph_lbl.setObjectName("VisualMiniCardGlyph")
            self._glyph_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._glyph_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            lay.addWidget(self._glyph_lbl)

        self._text_lbl = QLabel(label, self)
        self._text_lbl.setObjectName("VisualMiniCardLabel")
        self._text_lbl.setProperty("active", False)
        self._text_lbl.setFixedHeight(18)
        self._text_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._text_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        lay.addWidget(self._text_lbl)
        self.toggled.connect(self._sync_checked_style)

    def sizeHint(self) -> QSize:
        return QSize(max(120, super().sizeHint().width()), self._target_height)

    def _sync_checked_style(self, checked: bool) -> None:
        self._text_lbl.setProperty("active", bool(checked))
        st = self._text_lbl.style()
        if st is not None:
            st.unpolish(self._text_lbl)
            st.polish(self._text_lbl)
        self._text_lbl.update()


class VisualPresetGrid(QWidget):
    """Сетка визуальных мини-карточек (2×2 для глав/буквицы или 3×2 для виньеток)."""

    selectionChanged = pyqtSignal(str)

    def __init__(self, columns: int = 2, parent: QWidget | None = None):
        super().__init__(parent)
        self._columns = max(1, int(columns))
        self._cards: dict[str, VisualMiniCard] = {}
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(7)
        self._grid.setVerticalSpacing(7)

    def add_card(
        self,
        item_id: str,
        glyph: str,
        label: str,
        tooltip: str = "",
        kind: str = "glyph",
    ) -> VisualMiniCard:
        idx = len(self._cards)
        row = idx // self._columns
        col = idx % self._columns
        card = VisualMiniCard(item_id, glyph, label, tooltip=tooltip, kind=kind, parent=self)
        card.clicked.connect(lambda _checked=False, iid=item_id: self._on_card_clicked(iid))
        self._cards[item_id] = card
        self._grid.addWidget(card, row, col)
        return card

    def _on_card_clicked(self, item_id: str):
        self.set_current(item_id)
        self.selectionChanged.emit(item_id)

    def set_current(self, item_id: str | None):
        for iid, card in self._cards.items():
            card.setChecked(iid == item_id)

    def current_id(self) -> str | None:
        for iid, card in self._cards.items():
            if card.isChecked():
                return iid
        return None


class _MarginSheetPreview(QFrame):
    """Символический лист текста с 4 горизонтальными линиями в центре диаграммы полей."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("PageMarginInnerSheet")
        self.setFixedSize(108, 42)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        txt_col = self.palette().color(QPalette.ColorRole.WindowText)
        line_col = QColor(txt_col.red(), txt_col.green(), txt_col.blue(), 68)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(line_col)
        widths = (0.76, 0.84, 0.80, 0.56)
        inner_w = self.width() - 24.0
        for idx, ratio in enumerate(widths):
            y = 10.0 + idx * 6.5
            painter.drawRoundedRect(QRectF(12.0, y, inner_w * ratio, 2.0), 1.0, 1.0)
        painter.end()


class PageMarginDiagramWidget(QFrame):
    """Компактная визуальная схема 4 полей страницы вокруг символического листа."""

    marginFocusChanged = pyqtSignal(bool)

    def __init__(
        self,
        cb_top: QWidget,
        cb_bottom: QWidget,
        cb_left: QWidget,
        cb_right: QWidget,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("PageMarginDiagram")
        self._inputs = (cb_top, cb_bottom, cb_left, cb_right)
        self._active_focus: set[int] = set()
        self._active_hover: set[int] = set()
        self._highlight_emitted = False

        grid = QGridLayout(self)
        grid.setContentsMargins(10, 8, 10, 8)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(2, 1)

        for w in self._inputs:
            w.setFixedWidth(64)
            w.setProperty("compact", True)
            w.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
            w.installEventFilter(self)
            le = w.lineEdit() if hasattr(w, "lineEdit") and callable(w.lineEdit) else None
            if le is not None:
                le.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
                le.installEventFilter(self)

        center_box = _MarginSheetPreview(self)

        grid.addWidget(cb_top, 0, 1, Qt.AlignmentFlag.AlignCenter)
        grid.addWidget(cb_left, 1, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        grid.addWidget(center_box, 1, 1, Qt.AlignmentFlag.AlignCenter)
        grid.addWidget(cb_right, 1, 2, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        grid.addWidget(cb_bottom, 2, 1, Qt.AlignmentFlag.AlignCenter)

    def _sync_highlight_state(self):
        active = bool(self._active_focus or self._active_hover)
        if active != self._highlight_emitted:
            self._highlight_emitted = active
            self.marginFocusChanged.emit(active)

    def eventFilter(self, obj, event):
        etype = event.type()
        oid = id(obj)
        if etype == QEvent.Type.FocusIn:
            self._active_focus.add(oid)
            self._sync_highlight_state()
        elif etype == QEvent.Type.FocusOut:
            self._active_focus.discard(oid)
            self._sync_highlight_state()
        elif etype in (QEvent.Type.Enter, QEvent.Type.HoverEnter):
            self._active_hover.add(oid)
            self._sync_highlight_state()
        elif etype in (QEvent.Type.Leave, QEvent.Type.HoverLeave):
            self._active_hover.discard(oid)
            self._sync_highlight_state()
        return super().eventFilter(obj, event)


class ToggleSwitchRow(QCheckBox):
    """Строка-переключатель (подпись слева + iOS-тумблер справа), 100% совместимая с QCheckBox API."""

    def __init__(self, text: str = "", parent: QWidget | None = None):
        super().__init__(text, parent)
        self.setObjectName("ToggleSwitchRow")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(32)

    def sizeHint(self) -> QSize:
        fm = self.fontMetrics()
        w = fm.horizontalAdvance(self.text()) + 64
        return QSize(max(120, w), 32)

    def hitButton(self, pos) -> bool:
        return self.rect().contains(pos)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        pal = self.palette()
        win_col = pal.color(QPalette.ColorRole.Window)
        base_col = pal.color(QPalette.ColorRole.Base)
        alt_col = pal.color(QPalette.ColorRole.AlternateBase)
        txt_col = pal.color(QPalette.ColorRole.WindowText)
        accent_col = pal.color(QPalette.ColorRole.Highlight)
        is_dark = win_col.lightness() < 128

        # Фон строки
        bg = QColor(alt_col if alt_col.isValid() else base_col)
        if self.underMouse():
            bg = bg.lighter(110) if is_dark else bg.darker(103)
        border = QColor(txt_col.red(), txt_col.green(), txt_col.blue(), 26 if is_dark else 28)

        outer = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        painter.setBrush(bg)
        painter.setPen(QPen(border, 1.0))
        painter.drawRoundedRect(outer, 8.0, 8.0)

        # Подпись слева
        f = QFont(self.font())
        f.setPixelSize(12)
        f.setWeight(QFont.Weight.Normal)
        painter.setFont(f)
        painter.setPen(txt_col if self.isEnabled() else QColor(txt_col.red(), txt_col.green(), txt_col.blue(), 110))
        text_rect = QRectF(10.0, 0.0, max(0.0, self.width() - 54.0), float(self.height()))
        painter.drawText(
            text_rect,
            int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
            self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, int(text_rect.width())),
        )

        # Тумблер справа (30×17 px)
        sw_w, sw_h = 30.0, 17.0
        sx = float(self.width()) - sw_w - 10.0
        sy = (float(self.height()) - sw_h) / 2.0
        track_rect = QRectF(sx, sy, sw_w, sw_h)

        if self.isChecked():
            track_bg = QColor(accent_col)
        else:
            track_bg = QColor(txt_col.red(), txt_col.green(), txt_col.blue(), 58 if is_dark else 48)
        if not self.isEnabled():
            track_bg.setAlpha(int(track_bg.alpha() * 0.5))

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(track_bg)
        painter.drawRoundedRect(track_rect, sw_h / 2.0, sw_h / 2.0)

        thumb_d = 13.0
        tx = (sx + sw_w - thumb_d - 2.0) if self.isChecked() else (sx + 2.0)
        ty = sy + 2.0
        painter.setBrush(QColor("#FFFFFF"))
        painter.drawEllipse(QRectF(tx, ty, thumb_d, thumb_d))
        painter.end()


class AccordionSectionWidget(QFrame):
    """Компактная сворачиваемая секция аккордеона для вкладки «Элементы»."""

    toggled = pyqtSignal(str, bool)

    def __init__(self, section_id: str, title: str, expanded: bool = False, parent: QWidget | None = None):
        super().__init__(parent)
        self.section_id = str(section_id)
        self._expanded = bool(expanded)
        self.setObjectName("AccordionSection")

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.header_btn = QPushButton(self)
        self.header_btn.setObjectName("AccordionHeaderBtn")
        self.header_btn.setCheckable(True)
        self.header_btn.setChecked(self._expanded)
        self.header_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.header_btn.clicked.connect(self._on_header_clicked)
        self._title = title
        self._update_header_text()
        root.addWidget(self.header_btn)

        self.body_widget = QWidget(self)
        self.body_widget.setObjectName("AccordionBody")
        self.body_layout = QVBoxLayout(self.body_widget)
        self.body_layout.setContentsMargins(8, 6, 8, 8)
        self.body_layout.setSpacing(6)
        self.body_widget.setVisible(self._expanded)
        root.addWidget(self.body_widget)

    def _update_header_text(self):
        arrow = "▾" if self._expanded else "▸"
        self.header_btn.setText(f"{arrow}  {self._title}")

    def _on_header_clicked(self):
        self.set_expanded(self.header_btn.isChecked(), emit_signal=True)

    def set_expanded(self, expanded: bool, emit_signal: bool = False):
        expanded = bool(expanded)
        self._expanded = expanded
        self.header_btn.setChecked(expanded)
        self.body_widget.setVisible(expanded)
        self._update_header_text()
        if emit_signal:
            self.toggled.emit(self.section_id, expanded)

    def is_expanded(self) -> bool:
        return self._expanded

    def add_widget(self, widget: QWidget):
        self.body_layout.addWidget(widget)


class CssSyntaxHighlighter(QSyntaxHighlighter):
    """Лёгкая подсветка синтаксиса CSS (комментарии, селекторы, свойства, значения, цвета)."""

    def __init__(self, document):
        super().__init__(document)
        self._rules: list[tuple[re.Pattern, QTextCharFormat]] = []

        fmt_selector = QTextCharFormat()
        fmt_selector.setForeground(QColor("#2563EB"))
        fmt_selector.setFontWeight(QFont.Weight.DemiBold)
        self._rules.append((re.compile(r"(?:^|\s)([.#@]?[A-Za-z_-][A-Za-z0-9_.*#:\-\s,>+~]*)(?=\s*\{)"), fmt_selector))

        fmt_prop = QTextCharFormat()
        fmt_prop.setForeground(QColor("#0F766E"))
        self._rules.append((re.compile(r"\b([a-zA-Z-]+)(?=\s*:)"), fmt_prop))

        fmt_val = QTextCharFormat()
        fmt_val.setForeground(QColor("#B45309"))
        self._rules.append((re.compile(r":\s*([^;{}]+)"), fmt_val))

        fmt_imp = QTextCharFormat()
        fmt_imp.setForeground(QColor("#DC2626"))
        fmt_imp.setFontWeight(QFont.Weight.Bold)
        self._rules.append((re.compile(r"!important\b", re.IGNORECASE), fmt_imp))

        self._fmt_comment = QTextCharFormat()
        self._fmt_comment.setForeground(QColor("#64748B"))
        self._fmt_comment.setFontItalic(True)
        self._comment_re = re.compile(r"/\*.*?\*/")

    def highlightBlock(self, text: str):
        for pattern, fmt in self._rules:
            for match in pattern.finditer(text):
                start, end = match.span(1) if match.lastindex else match.span(0)
                if end > start:
                    self.setFormat(start, end - start, fmt)
        for match in self._comment_re.finditer(text):
            self.setFormat(match.start(), match.end() - match.start(), self._fmt_comment)
