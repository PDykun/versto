"""Компактные визуальные виджеты для студии стилей Versto.

Содержит:
- StyleThemeCard — карточка лёгкого стиля оформления для левой колонки (мини-превью + название);
- VisualMiniCard / VisualPresetGrid — сетка миниатюр-карточек (главы, буквица, виньетки);
- PageMarginDiagramWidget — интерактивная схема 4 полей страницы (подсвечивает поля в превью);
- AccordionSectionWidget — компактная сворачиваемая секция для вкладки «Элементы»;
- CssSyntaxHighlighter — лёгкая подсветка синтаксиса CSS для вкладки «CSS (Pro)».
"""

from __future__ import annotations

import re

from PyQt6.QtCore import QEvent, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPen, QSyntaxHighlighter, QTextCharFormat
from PyQt6.QtWidgets import (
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
    """Миниатюра типографики (34×42 px) для карточки лёгкого стиля."""

    def __init__(self, thumb_cfg: dict | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self._cfg = dict(thumb_cfg or {})
        self.setFixedSize(34, 42)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        bg = QColor(self._cfg.get("bg", "#FDFBF7"))
        accent = QColor(self._cfg.get("accent", "#1E1E1E"))
        painter.setBrush(bg)
        painter.setPen(QPen(QColor("#CBD5E1"), 1.0))
        painter.drawRoundedRect(rect, 4.0, 4.0)

        # Заголовок
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(accent)
        title_align = self._cfg.get("title_align", "center")
        tw = 18.0
        tx = 8.0 if title_align == "center" else 5.0
        painter.drawRoundedRect(QRectF(tx, 6.0, tw, 2.5), 1.0, 1.0)

        # Буквица + строки текста
        has_dropcap = bool(self._cfg.get("dropcap", True))
        line_color = QColor("#64748B")
        line_color.setAlpha(175)
        if has_dropcap:
            f = QFont("Georgia", 10, QFont.Weight.Bold)
            painter.setFont(f)
            painter.setPen(accent)
            painter.drawText(QRectF(4.0, 11.0, 11.0, 13.0), Qt.AlignmentFlag.AlignCenter, "В")
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(line_color)
            painter.drawRect(QRectF(15.5, 13.0, 13.5, 1.6))
            painter.drawRect(QRectF(15.5, 17.0, 12.5, 1.6))
            painter.drawRect(QRectF(15.5, 21.0, 13.5, 1.6))
            y_start = 25.0
        else:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(line_color)
            y_start = 13.0

        y = y_start
        while y < 37.0:
            lw = 24.0 if y < 33.0 else 17.0
            painter.drawRect(QRectF(5.0, y, lw, 1.5))
            y += 3.8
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


class VisualMiniCard(QPushButton):
    """Узкая визуальная карточка-миниатюра для выбора стиля главы, буквицы или виньетки."""

    def __init__(
        self,
        item_id: str,
        glyph: str,
        label: str,
        tooltip: str = "",
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.item_id = str(item_id)
        self.setObjectName("VisualMiniCard")
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(52)
        if tooltip:
            self.setToolTip(tooltip)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(2)

        self._glyph_lbl = QLabel(glyph, self)
        self._glyph_lbl.setObjectName("VisualMiniCardGlyph")
        self._glyph_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._glyph_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        self._text_lbl = QLabel(label, self)
        self._text_lbl.setObjectName("VisualMiniCardLabel")
        self._text_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._text_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        lay.addWidget(self._glyph_lbl)
        lay.addWidget(self._text_lbl)


class VisualPresetGrid(QWidget):
    """Сетка визуальных мини-карточек (например, 4 в ряд или 3×2)."""

    selectionChanged = pyqtSignal(str)

    def __init__(self, columns: int = 4, parent: QWidget | None = None):
        super().__init__(parent)
        self._columns = max(1, int(columns))
        self._cards: dict[str, VisualMiniCard] = {}
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(5)
        self._grid.setVerticalSpacing(5)

    def add_card(self, item_id: str, glyph: str, label: str, tooltip: str = "") -> VisualMiniCard:
        idx = len(self._cards)
        row = idx // self._columns
        col = idx % self._columns
        card = VisualMiniCard(item_id, glyph, label, tooltip=tooltip, parent=self)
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
        grid.setContentsMargins(8, 6, 8, 6)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(4)

        for w in self._inputs:
            w.setFixedWidth(74)
            w.setProperty("compact", True)
            w.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
            w.installEventFilter(self)
            le = w.lineEdit() if hasattr(w, "lineEdit") and callable(w.lineEdit) else None
            if le is not None:
                le.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
                le.installEventFilter(self)

        center_box = QFrame(self)
        center_box.setObjectName("PageMarginInnerSheet")
        center_box.setFixedSize(76, 36)
        c_lay = QVBoxLayout(center_box)
        c_lay.setContentsMargins(4, 2, 4, 2)
        lbl = QLabel(tr("styles.margin_diagram_page"), center_box)
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setObjectName("PageMarginInnerLabel")
        c_lay.addWidget(lbl)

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
