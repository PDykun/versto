"""Вкладка «Стили» в трёхпанельной компоновке (эталон Vellum):
- Левая колонка: только лёгкие стили оформления + источник образца;
- Центральная колонка: сегментные вкладки «Базовые | Элементы | CSS» с визуальными мини-карточками;
- Правая сцена: реалистичная E-Ink рамка устройства с живым предпросмотром.
"""

from __future__ import annotations

import os

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSplitter,
    QStackedWidget,
    QStyle,
    QStyleOptionButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.config import UI_MODE_STUDIO
from core.css_preview import BASE_FONT_SIZE_OPTIONS, VALID_FONT_EXTENSIONS
from core.i18n import get_align_options, get_note_bg_options, get_note_border_options, get_style_options, tr
from core.style_presets import CHAPTER_STYLE_PRESETS, DROPCAP_STYLE_PRESETS, VIGNETTE_CARD_PRESETS
from ui.pages.preview_page import build_preview_pane
from ui.theme import ColorPickerWidget, FontPreviewDelegate, FormatComboBox, PillSelector, create_section_card
from ui.widgets.style_preset_cards import (
    AccordionSectionWidget,
    CssSyntaxHighlighter,
    PageMarginDiagramWidget,
    ToggleSwitchRow,
    VisualPresetGrid,
)


class FontDropZone(QFrame):
    """Карточка drag-and-drop для установки пользовательских шрифтов с подсветкой при наведении."""

    def __init__(self, win, parent=None):
        super().__init__(parent)
        self._win = win
        self.setObjectName("FontDropZone")
        self.setProperty("dragActive", False)
        self.setAcceptDrops(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def _set_drag_active(self, active):
        if bool(self.property("dragActive")) != bool(active):
            self.setProperty("dragActive", bool(active))
            self.style().unpolish(self)
            self.style().polish(self)
            self.update()

    def _extract_font_paths(self, mime_data):
        if not mime_data or not mime_data.hasUrls():
            return []
        out = []
        for url in mime_data.urls():
            p = url.toLocalFile()
            if p and os.path.isfile(p) and p.lower().endswith(VALID_FONT_EXTENSIONS):
                out.append(p)
        return out

    def dragEnterEvent(self, event):
        if self._extract_font_paths(event.mimeData()):
            self._set_drag_active(True)
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event):
        self._set_drag_active(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        self._set_drag_active(False)
        paths = self._extract_font_paths(event.mimeData())
        if paths:
            event.acceptProposedAction()
            self._win._install_font_files(paths)
        else:
            event.ignore()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._win.add_user_fonts_clicked()
            event.accept()
            return
        super().mousePressEvent(event)


class VignettesToggleCheckBox(QCheckBox):
    """Заметный чекбокс-капсула с чётким контрастным индикатором для включения виньеток."""

    def __init__(self, text: str, parent=None):
        super().__init__(text, parent)
        self.setObjectName("VignettesToggle")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, event):
        super().paintEvent(event)
        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        ind_rect = self.style().subElementRect(QStyle.SubElement.SE_CheckBoxIndicator, opt, self)
        if not ind_rect.isValid():
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pal = self.palette()
        accent = pal.color(pal.ColorRole.Highlight)
        on_accent = pal.color(pal.ColorRole.HighlightedText)
        base = pal.color(pal.ColorRole.Base)
        text_col = pal.color(pal.ColorRole.Text)

        box = QRectF(ind_rect).adjusted(1.0, 1.0, -1.0, -1.0)
        if self.isChecked():
            painter.setPen(QPen(accent, 1.5))
            painter.setBrush(accent)
            painter.drawRoundedRect(box, 4.0, 4.0)

            check_path = QPainterPath()
            cx, cy = box.x(), box.y()
            bw, bh = box.width(), box.height()
            check_path.moveTo(cx + bw * 0.24, cy + bh * 0.52)
            check_path.lineTo(cx + bw * 0.44, cy + bh * 0.72)
            check_path.lineTo(cx + bw * 0.77, cy + bh * 0.30)
            pen = QPen(on_accent, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(check_path)
        else:
            border_col = accent if self.underMouse() else QColor(text_col.red(), text_col.green(), text_col.blue(), 130)
            painter.setPen(QPen(border_col, 1.5))
            painter.setBrush(base)
            painter.drawRoundedRect(box, 4.0, 4.0)
        painter.end()


def _col_header(text: str) -> QLabel:
    lbl = QLabel(text.rstrip(":"))
    lbl.setObjectName("MicroMutedLabel")
    return lbl


def _sec_title(text: str) -> QLabel:
    lbl = QLabel(text.rstrip(":").upper())
    lbl.setObjectName("MicroSectionTitle")
    return lbl


def _make_size_combo(sizes_list, default_val: str, on_change) -> QComboBox:
    cb = QComboBox()
    cb.setObjectName("CssSizeCombo")
    cb.setProperty("compact", True)
    cb.addItems(sizes_list)
    cb.setCurrentText(default_val)
    cb.setFixedWidth(78)
    cb.currentTextChanged.connect(on_change)
    return cb


def _make_compact_combo(win, options, default_val: str, *, min_chars: int = 5) -> QComboBox:
    cb = QComboBox()
    cb.setProperty("compact", True)
    cb.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    cb.setMinimumContentsLength(min_chars)
    win._populate_data_combo(cb, options, default_val)
    cb.currentIndexChanged.connect(win.on_style_param_changed)
    return cb


def _make_scroll_tab(parent=None) -> tuple[QScrollArea, QVBoxLayout]:
    scroll = QScrollArea(parent)
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    content = QWidget()
    content.setObjectName("StylesScrollContent")
    content.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    lay = QVBoxLayout(content)
    lay.setContentsMargins(10, 10, 10, 10)
    lay.setSpacing(10)
    scroll.setWidget(content)
    return scroll, lay


def _build_left_styles_pane(win, parent) -> QWidget:
    """Строит сворачиваемую левую колонку: только лёгкие стили оформления + источник образца."""
    pane = QFrame(parent)
    pane.setObjectName("StylesLeftPane")
    pane.setMinimumWidth(196)
    pane.setMaximumWidth(360)
    win.styles_left_pane = pane

    lay = QVBoxLayout(pane)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(0)

    hdr_frame = QFrame(pane)
    hdr_frame.setObjectName("StylesPaneHeader")
    hdr = QHBoxLayout(hdr_frame)
    hdr.setContentsMargins(10, 7, 8, 7)
    hdr.setSpacing(6)
    lbl_title = _sec_title(tr("styles.left_panel_title"))
    lbl_title.setWordWrap(True)
    hdr.addWidget(lbl_title, 1)

    win.btn_new_style_preset = QPushButton(tr("styles.btn_new_preset"))
    win.btn_new_style_preset.setObjectName("MicroSecondaryBtn")
    win.btn_new_style_preset.setProperty("compact", True)
    win.btn_new_style_preset.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    win.btn_new_style_preset.setCursor(Qt.CursorShape.PointingHandCursor)
    win.btn_new_style_preset.setToolTip(tr("styles.tooltip_new_preset"))
    win.btn_new_style_preset.clicked.connect(win.save_new_user_style_preset)
    hdr.addWidget(win.btn_new_style_preset)
    lay.addWidget(hdr_frame)

    scroll = QScrollArea(pane)
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    cards_host = QWidget()
    cards_host.setObjectName("StylesScrollContent")
    cards_host.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    win.styles_preset_cards_layout = QVBoxLayout(cards_host)
    win.styles_preset_cards_layout.setContentsMargins(8, 8, 8, 8)
    win.styles_preset_cards_layout.setSpacing(6)
    scroll.setWidget(cards_host)
    lay.addWidget(scroll, 1)

    # Закреплённый блок «Источник образца» внизу левой колонки
    src_box = QFrame(pane)
    src_box.setObjectName("StylesSourceFooter")
    src_lay = QVBoxLayout(src_box)
    src_lay.setContentsMargins(10, 8, 10, 8)
    src_lay.setSpacing(6)

    lbl_src = _sec_title(tr("styles.lbl_preview_source"))
    src_lay.addWidget(lbl_src)

    win.preview_mode_selector = PillSelector(
        [
            (tr("preview.mode_book_short"), "book"),
            (tr("preview.mode_sample_short"), "sample"),
        ],
        default=getattr(win, "preview_source_mode", "book"),
        callback=win.on_preview_mode_changed,
        segmented=True,
        compact=True,
        expand=True,
    )
    win.preview_mode_selector.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    src_lay.addWidget(win.preview_mode_selector)

    win.preview_book_combo = FormatComboBox()
    win.preview_book_combo.setProperty("compact", True)
    win.preview_book_combo.setMinimumWidth(84)
    win.preview_book_combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    win.preview_book_combo.setToolTip(tr("preview.book_selector_tip"))
    win.preview_book_combo.setVisible(False)
    win.preview_book_combo.activated.connect(win.on_preview_book_selected)
    src_lay.addWidget(win.preview_book_combo)

    lay.addWidget(src_box)
    return pane


def _init_font_and_margin_widgets(win, available_fonts):
    """Создаёт основные виджеты шрифтов, размера и полей страницы (распределяются между Базовыми и Элементами)."""
    font_options = [(tr("styles.font_none"), "__none__")] + [(f, f) for f in available_fonts]
    default_para = "PT-Astra-Serif_Regular.ttf" if "PT-Astra-Serif_Regular.ttf" in available_fonts else "__none__"
    default_drop = "PomorskyUnicode.otf" if "PomorskyUnicode.otf" in available_fonts else "__none__"
    font_resolver = getattr(win, "resolve_font_preview_info", None)

    for attr, def_val in (
        ("font_para_cb", default_para),
        ("font_drop_cb", default_drop),
        ("font_title_cb", default_para),
        ("font_author_cb", default_para),
    ):
        cb = QComboBox()
        cb.setProperty("compact", True)
        cb.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        cb.setMinimumContentsLength(6)
        cb.setMinimumWidth(0)
        if callable(font_resolver):
            cb.setItemDelegate(FontPreviewDelegate(lambda key, _txt, fn=font_resolver: fn(key), parent=cb))
            cb.view().setMinimumWidth(290)
        win._populate_data_combo(cb, font_options, def_val)
        cb.currentIndexChanged.connect(win.on_style_param_changed)
        setattr(win, attr, cb)

    base_fs_options = [
        (tr("styles.base_font_default"), "default")
    ] + [(sz, sz) for sz in BASE_FONT_SIZE_OPTIONS if sz != "default"]
    win.base_font_size_cb = QComboBox()
    win.base_font_size_cb.setProperty("compact", True)
    win.base_font_size_cb.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    win.base_font_size_cb.setMinimumContentsLength(6)
    win.base_font_size_cb.setMinimumWidth(0)
    win._populate_data_combo(win.base_font_size_cb, base_fs_options, "default")
    win.base_font_size_cb.setToolTip(tr("styles.tooltip_base_font_size"))
    win.base_font_size_cb.currentIndexChanged.connect(win.on_style_param_changed)

    win.pdf_frame_cb = QComboBox()
    win.pdf_frame_cb.setProperty("compact", True)
    win._populate_data_combo(
        win.pdf_frame_cb,
        [(tr("styles.pdf_frame_off"), "0"), ("0.5pt", "0.5pt"), ("1pt", "1pt"), ("1px", "1px"), ("2px", "2px")],
        "0",
    )
    win.pdf_frame_cb.setToolTip(tr("styles.tooltip_pdf_frame"))
    win.pdf_frame_cb.currentIndexChanged.connect(win.on_style_param_changed)

    page_margin_presets = ["0", "5px", "10px", "15px", "20px", "-5pt", "-10pt", "-15pt"]
    page_margin_tip = tr("styles.tooltip_page_margins")
    for attr, def_val in (
        ("page_margin_top_cb", "10px"),
        ("page_margin_bottom_cb", "5px"),
        ("page_margin_left_cb", "10px"),
        ("page_margin_right_cb", "10px"),
    ):
        cb = QComboBox()
        cb.setEditable(True)
        cb.setProperty("compact", True)
        cb.addItems(page_margin_presets)
        cb.setCurrentText(def_val)
        cb.setToolTip(page_margin_tip)
        cb.currentTextChanged.connect(win.on_style_param_changed)
        setattr(win, attr, cb)


def _build_basic_tab(win) -> QWidget:
    """Строит вкладку «Базовые» по эталонному макету: 2×2 мини-карточки, 2-колоночный шрифт, схема полей и свитч-строки."""
    scroll, lay = _make_scroll_tab()
    win.styles_scroll_area = scroll

    # 1. Стиль главы (2×2 миниатюры бумажной страницы)
    sec_chap = QVBoxLayout()
    sec_chap.setContentsMargins(0, 0, 0, 0)
    sec_chap.setSpacing(6)
    sec_chap.addWidget(_sec_title(tr("styles.sec_chapter_style")))
    win.chapter_style_grid = VisualPresetGrid(columns=2)
    for item in CHAPTER_STYLE_PRESETS:
        win.chapter_style_grid.add_card(
            item["id"], item["glyph"], tr(item["label_key"]), tooltip=tr(item["label_key"]), kind="chapter"
        )
    win.chapter_style_grid.selectionChanged.connect(win.on_chapter_style_card_selected)
    sec_chap.addWidget(win.chapter_style_grid)
    lay.addLayout(sec_chap)

    # 2. Буквица (2×2 миниатюры бумажной страницы)
    sec_drop = QVBoxLayout()
    sec_drop.setContentsMargins(0, 2, 0, 0)
    sec_drop.setSpacing(6)
    sec_drop.addWidget(_sec_title(tr("styles.sec_dropcap_style")))
    win.dropcap_style_grid = VisualPresetGrid(columns=2)
    for item in DROPCAP_STYLE_PRESETS:
        win.dropcap_style_grid.add_card(
            item["id"], item["glyph"], tr(item["label_key"]), tooltip=tr(item["label_key"]), kind="dropcap"
        )
    win.dropcap_style_grid.selectionChanged.connect(win.on_dropcap_style_card_selected)
    sec_drop.addWidget(win.dropcap_style_grid)
    lay.addLayout(sec_drop)

    # 3. Основной шрифт: 2-колоночная сетка (Гарнитура | Базовый кегль) + Межстрочный интервал
    sec_font = QVBoxLayout()
    sec_font.setContentsMargins(0, 2, 0, 0)
    sec_font.setSpacing(6)
    sec_font.addWidget(_sec_title(tr("styles.sec_main_font")))

    win.font_para_cb.setObjectName("MicroComboBox")
    win.base_font_size_cb.setObjectName("MicroComboBox")
    g_font = QGridLayout()
    g_font.setContentsMargins(0, 0, 0, 0)
    g_font.setHorizontalSpacing(8)
    g_font.setVerticalSpacing(4)
    g_font.setColumnStretch(0, 1)
    g_font.setColumnStretch(1, 1)
    g_font.addWidget(_col_header(tr("styles.lbl_font_family_short")), 0, 0)
    g_font.addWidget(_col_header(tr("styles.lbl_base_size_short")), 0, 1)
    g_font.addWidget(win.font_para_cb, 1, 0)
    g_font.addWidget(win.base_font_size_cb, 1, 1)
    sec_font.addLayout(g_font)

    sec_font.addWidget(_col_header(tr("styles.lbl_line_height")))
    lh_row = QHBoxLayout()
    lh_row.setContentsMargins(0, 0, 0, 0)
    lh_row.setSpacing(8)
    win.line_height_slider = QSlider(Qt.Orientation.Horizontal)
    win.line_height_slider.setObjectName("MicroSlider")
    win.line_height_slider.setRange(100, 200)
    win.line_height_slider.setSingleStep(5)
    win.line_height_slider.setValue(100)
    win.line_height_slider.valueChanged.connect(win.on_line_height_slider_changed)
    win.lbl_line_height_val = QLabel(tr("styles.line_height_auto"))
    win.lbl_line_height_val.setObjectName("MicroMutedLabel")
    win.lbl_line_height_val.setProperty("mono", True)
    win.lbl_line_height_val.setFixedWidth(40)
    win.lbl_line_height_val.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    lh_row.addWidget(win.line_height_slider, 1)
    lh_row.addWidget(win.lbl_line_height_val)
    sec_font.addLayout(lh_row)
    lay.addLayout(sec_font)

    # 4. Поля страницы (интерактивная схема + подсказка справа)
    sec_margins = QVBoxLayout()
    sec_margins.setContentsMargins(0, 2, 0, 0)
    sec_margins.setSpacing(6)
    m_hdr = QHBoxLayout()
    m_hdr.setContentsMargins(0, 0, 0, 0)
    m_hdr.setSpacing(6)
    m_hdr.addWidget(_sec_title(tr("styles.lbl_page_margins")))
    m_hdr.addStretch(1)
    lbl_m_hint = QLabel(tr("styles.margin_hover_hint"))
    lbl_m_hint.setObjectName("MicroMutedLabel")
    m_hdr.addWidget(lbl_m_hint)
    sec_margins.addLayout(m_hdr)

    win.page_margin_diagram = PageMarginDiagramWidget(
        win.page_margin_top_cb,
        win.page_margin_bottom_cb,
        win.page_margin_left_cb,
        win.page_margin_right_cb,
    )
    win.page_margin_diagram.marginFocusChanged.connect(win.on_margin_diagram_focus_changed)
    sec_margins.addWidget(win.page_margin_diagram)
    lay.addLayout(sec_margins)

    # 5. Типографика (3 компактные строки с iOS-тумблерами)
    sec_typo = QVBoxLayout()
    sec_typo.setContentsMargins(0, 2, 0, 0)
    sec_typo.setSpacing(5)
    sec_typo.addWidget(_sec_title(tr("styles.sec_typography_basic")))
    win.chk_basic_justify = ToggleSwitchRow(tr("styles.chk_justify"))
    win.chk_basic_justify.toggled.connect(win.on_basic_justify_toggled)
    win.chk_basic_indent = ToggleSwitchRow(tr("styles.chk_indent"))
    win.chk_basic_indent.toggled.connect(win.on_basic_indent_toggled)
    win.chk_basic_hyphens = ToggleSwitchRow(tr("styles.chk_hyphens"))
    win.chk_basic_hyphens.toggled.connect(win.on_basic_hyphens_toggled)
    sec_typo.addWidget(win.chk_basic_justify)
    sec_typo.addWidget(win.chk_basic_indent)
    sec_typo.addWidget(win.chk_basic_hyphens)
    lay.addLayout(sec_typo)

    lay.addWidget(_build_basic_studio_hint_card(win))
    lay.addStretch(1)
    return scroll


def _build_fonts_extra_card(win, available_fonts):
    """Карточка дополнительных шрифтов и drag-and-drop зоны (хранится в win.css_fonts_card)."""
    c_fonts, l_fonts = create_section_card(tr("styles.sec_fonts"))
    l_fonts.setSpacing(6)
    g_fonts = QGridLayout()
    g_fonts.setContentsMargins(0, 0, 0, 0)
    g_fonts.setHorizontalSpacing(8)
    g_fonts.setVerticalSpacing(6)
    g_fonts.setColumnStretch(1, 1)

    g_fonts.addWidget(_col_header(tr("styles.lbl_font_drop")), 0, 0)
    g_fonts.addWidget(win.font_drop_cb, 0, 1)
    g_fonts.addWidget(_col_header(tr("styles.lbl_font_title")), 1, 0)
    g_fonts.addWidget(win.font_title_cb, 1, 1)
    g_fonts.addWidget(_col_header(tr("styles.lbl_font_author")), 2, 0)
    g_fonts.addWidget(win.font_author_cb, 2, 1)
    g_fonts.addWidget(_col_header(tr("styles.lbl_pdf_frame")), 3, 0)
    g_fonts.addWidget(win.pdf_frame_cb, 3, 1)
    l_fonts.addLayout(g_fonts)

    win.font_drop_zone = FontDropZone(win)
    dz_layout = QVBoxLayout(win.font_drop_zone)
    dz_layout.setContentsMargins(10, 7, 10, 7)
    dz_layout.setSpacing(4)

    lbl_dz_title = QLabel(tr("styles.drop_fonts_title"))
    lbl_dz_title.setObjectName("FontDropTitle")
    dz_layout.addWidget(lbl_dz_title)

    win.lbl_fonts_drop_hint = QLabel(tr("styles.drop_fonts_hint", count=len(available_fonts)))
    win.lbl_fonts_drop_hint.setObjectName("FontDropHint")
    dz_layout.addWidget(win.lbl_fonts_drop_hint)

    btn_row = QHBoxLayout()
    btn_row.setContentsMargins(0, 2, 0, 0)
    btn_row.setSpacing(6)
    win.btn_add_fonts = QPushButton(tr("styles.btn_add_fonts"))
    win.btn_add_fonts.setObjectName("MicroSecondaryBtn")
    win.btn_add_fonts.setProperty("compact", True)
    win.btn_add_fonts.setCursor(Qt.CursorShape.PointingHandCursor)
    win.btn_add_fonts.clicked.connect(win.add_user_fonts_clicked)
    btn_row.addWidget(win.btn_add_fonts)

    win.btn_open_fonts_dir = QPushButton(tr("styles.btn_open_fonts_dir"))
    win.btn_open_fonts_dir.setObjectName("MicroSecondaryBtn")
    win.btn_open_fonts_dir.setProperty("compact", True)
    win.btn_open_fonts_dir.setCursor(Qt.CursorShape.PointingHandCursor)
    win.btn_open_fonts_dir.clicked.connect(win.open_fonts_folder_clicked)
    btn_row.addWidget(win.btn_open_fonts_dir)
    btn_row.addStretch(1)
    dz_layout.addLayout(btn_row)

    l_fonts.addWidget(win.font_drop_zone)
    return c_fonts


def _build_headings_section(win, colors_list, sizes_list, align_options, style_options):
    c_hdr, l_hdr = create_section_card(tr("styles.sec_headings"))
    l_hdr.setSpacing(6)
    g_hdr = QGridLayout()
    g_hdr.setHorizontalSpacing(4)
    g_hdr.setVerticalSpacing(5)
    g_hdr.setColumnStretch(0, 1)

    g_hdr.addWidget(_col_header(tr("styles.lbl_size")), 0, 1)
    g_hdr.addWidget(_col_header(tr("styles.lbl_color")), 0, 2)
    g_hdr.addWidget(_col_header(tr("styles.lbl_align")), 0, 3)

    win.h1_sz_cb = _make_size_combo(sizes_list, "150%", win.on_style_param_changed)
    win.h1_cl_cb = ColorPickerWidget(values=colors_list, default_color="red", width=106)
    win.h1_cl_cb.bind("<<ComboboxSelected>>", win.on_style_param_changed)
    win.h1_al_cb = _make_compact_combo(win, align_options, "center", min_chars=6)

    g_hdr.addWidget(QLabel(tr("styles.lbl_book_title")), 1, 0)
    g_hdr.addWidget(win.h1_sz_cb, 1, 1)
    g_hdr.addWidget(win.h1_cl_cb, 1, 2)
    g_hdr.addWidget(win.h1_al_cb, 1, 3)

    win.auth_sz_cb = _make_size_combo(sizes_list, "110%", win.on_style_param_changed)
    win.auth_cl_cb = ColorPickerWidget(values=colors_list, default_color="green", width=106)
    win.auth_cl_cb.bind("<<ComboboxSelected>>", win.on_style_param_changed)
    win.auth_al_cb = _make_compact_combo(win, align_options, "center", min_chars=6)
    win.auth_style_cb = _make_compact_combo(win, style_options, "italic", min_chars=5)

    g_hdr.addWidget(QLabel(tr("styles.lbl_book_author")), 2, 0)
    g_hdr.addWidget(win.auth_sz_cb, 2, 1)
    g_hdr.addWidget(win.auth_cl_cb, 2, 2)
    g_hdr.addWidget(win.auth_al_cb, 2, 3)

    g_hdr.addWidget(_col_header(tr("styles.lbl_style")), 3, 0)
    g_hdr.addWidget(win.auth_style_cb, 3, 1, 1, 3)

    win.header_vars = {"h1": {"size": win.h1_sz_cb, "color": win.h1_cl_cb, "align": win.h1_al_cb}}
    h_configs = [
        (tr("styles.lbl_h2"), "h2", "130%", "blue", "center"),
        (tr("styles.lbl_h3"), "h3", "120%", "purple", "center"),
        (tr("styles.lbl_h4"), "h4", "120%", "green", "center"),
        (tr("styles.lbl_h5"), "h5", "120%", "magenta", "center"),
    ]
    for idx, (lbl_text, key, def_sz, def_cl, def_al) in enumerate(h_configs, start=4):
        sz_cb = _make_size_combo(sizes_list, def_sz, win.on_style_param_changed)
        cl_cb = ColorPickerWidget(values=colors_list, default_color=def_cl, width=106)
        cl_cb.bind("<<ComboboxSelected>>", win.on_style_param_changed)
        al_cb = _make_compact_combo(win, align_options, def_al, min_chars=6)

        g_hdr.addWidget(QLabel(lbl_text), idx, 0)
        g_hdr.addWidget(sz_cb, idx, 1)
        g_hdr.addWidget(cl_cb, idx, 2)
        g_hdr.addWidget(al_cb, idx, 3)
        win.header_vars[key] = {"size": sz_cb, "color": cl_cb, "align": al_cb}

    l_hdr.addLayout(g_hdr)
    return c_hdr


def _build_body_section(win, colors_list, align_options):
    c_body, l_body = create_section_card(tr("styles.sec_body"))
    l_body.setSpacing(6)
    g_body = QGridLayout()
    g_body.setHorizontalSpacing(8)
    g_body.setVerticalSpacing(6)
    g_body.setColumnStretch(1, 1)

    win.p_align_cb = QComboBox()
    win.p_align_cb.setProperty("compact", True)
    win._populate_data_combo(win.p_align_cb, align_options, "justify")
    win.p_align_cb.currentIndexChanged.connect(win.on_style_param_changed)

    win.text_indent_cb = QComboBox()
    win.text_indent_cb.setProperty("compact", True)
    win.text_indent_cb.addItems(["0", "0.5em", "1em", "1.5em", "2em"])
    win.text_indent_cb.setCurrentText("1em")
    win.text_indent_cb.currentTextChanged.connect(win.on_style_param_changed)

    win.sub_align_cb = QComboBox()
    win.sub_align_cb.setProperty("compact", True)
    win._populate_data_combo(win.sub_align_cb, align_options, "center")
    win.sub_align_cb.currentIndexChanged.connect(win.on_style_param_changed)

    win.drop_color_cb = ColorPickerWidget(values=colors_list, default_color="red", width=106)
    win.drop_color_cb.bind("<<ComboboxSelected>>", win.on_style_param_changed)

    win.drop_size_cb = QComboBox()
    win.drop_size_cb.setProperty("compact", True)
    win.drop_size_cb.addItems(["2em", "2.5em", "3em", "3.5em", "4em"])
    win.drop_size_cb.setCurrentText("3em")
    win.drop_size_cb.currentTextChanged.connect(win.on_style_param_changed)

    g_body.addWidget(QLabel(tr("styles.lbl_p_align")), 0, 0)
    g_body.addWidget(win.p_align_cb, 0, 1)
    g_body.addWidget(QLabel(tr("styles.lbl_indent")), 1, 0)
    g_body.addWidget(win.text_indent_cb, 1, 1)
    g_body.addWidget(QLabel(tr("styles.lbl_drop_color")), 2, 0)
    g_body.addWidget(win.drop_color_cb, 2, 1)
    g_body.addWidget(QLabel(tr("styles.lbl_drop_size")), 3, 0)
    g_body.addWidget(win.drop_size_cb, 3, 1)
    g_body.addWidget(QLabel(tr("styles.lbl_sub_align")), 4, 0)
    g_body.addWidget(win.sub_align_cb, 4, 1)

    p_margin_presets = ["0pt", "-5pt", "-10pt", "-15pt", "-20pt", "5pt", "10pt"]
    p_margin_tip = tr("styles.tooltip_p_margins")
    p_m_grid = QGridLayout()
    p_m_grid.setContentsMargins(0, 0, 0, 0)
    p_m_grid.setHorizontalSpacing(6)
    p_m_grid.setVerticalSpacing(4)
    for idx, (attr, lbl_key) in enumerate((
        ("p_margin_top_cb", "styles.lbl_p_margin_top"),
        ("p_margin_bottom_cb", "styles.lbl_p_margin_bottom"),
        ("p_margin_left_cb", "styles.lbl_p_margin_left"),
        ("p_margin_right_cb", "styles.lbl_p_margin_right"),
    )):
        cb = QComboBox()
        cb.setEditable(True)
        cb.setProperty("compact", True)
        cb.addItems(p_margin_presets)
        cb.setCurrentText("0pt")
        cb.setToolTip(p_margin_tip)
        cb.currentTextChanged.connect(win.on_style_param_changed)
        setattr(win, attr, cb)
        lbl_side = QLabel(tr(lbl_key))
        lbl_side.setObjectName("RowDesc")
        r, c = divmod(idx, 2)
        p_m_grid.addWidget(lbl_side, r, c * 2)
        p_m_grid.addWidget(cb, r, c * 2 + 1)
    lbl_p_margins = QLabel(tr("styles.lbl_p_margins"))
    lbl_p_margins.setToolTip(p_margin_tip)
    g_body.addWidget(lbl_p_margins, 5, 0, Qt.AlignmentFlag.AlignTop)
    g_body.addLayout(p_m_grid, 5, 1)

    l_body.addLayout(g_body)
    return c_body


def _build_extra_elements_section(win, colors_list, sizes_list, align_options, style_options):
    c_extra, l_extra = create_section_card(tr("styles.sec_extra"))
    l_extra.setSpacing(6)
    g_extra = QGridLayout()
    g_extra.setHorizontalSpacing(4)
    g_extra.setVerticalSpacing(5)
    g_extra.setColumnStretch(0, 1)

    g_extra.addWidget(_col_header(tr("styles.lbl_size")), 0, 1)
    g_extra.addWidget(_col_header(tr("styles.lbl_color")), 0, 2)
    g_extra.addWidget(_col_header(tr("styles.lbl_align")), 0, 3)

    block_rows = (
        ("anno", "styles.lbl_anno", "80%", "blue", align_options, "justify", "normal"),
        ("epi", "styles.lbl_epi", "100%", "dimgray", get_align_options(("right", "center", "left")), "right", "italic"),
        ("poem", "styles.lbl_poem", "100%", "purple", get_align_options(("left", "center", "justify")), "left", "italic"),
    )
    row_cursor = 1
    for prefix, lbl_key, def_sz, def_cl, al_opts, def_al, def_st in block_rows:
        sz_cb = _make_size_combo(sizes_list, def_sz, win.on_style_param_changed)
        cl_cb = ColorPickerWidget(values=colors_list, default_color=def_cl, width=106)
        cl_cb.bind("<<ComboboxSelected>>", win.on_style_param_changed)
        al_cb = _make_compact_combo(win, al_opts, def_al, min_chars=6)
        st_cb = _make_compact_combo(win, style_options, def_st, min_chars=5)

        setattr(win, f"{prefix}_size_cb", sz_cb)
        setattr(win, f"{prefix}_color_cb", cl_cb)
        setattr(win, f"{prefix}_align_cb", al_cb)
        setattr(win, f"{prefix}_style_cb", st_cb)

        g_extra.addWidget(QLabel(tr(lbl_key)), row_cursor, 0)
        g_extra.addWidget(sz_cb, row_cursor, 1)
        g_extra.addWidget(cl_cb, row_cursor, 2)
        g_extra.addWidget(al_cb, row_cursor, 3)
        g_extra.addWidget(st_cb, row_cursor + 1, 1, 1, 3)
        row_cursor += 2

    win.note_size_cb = _make_size_combo(sizes_list, "80%", win.on_style_param_changed)
    win.note_color_cb = ColorPickerWidget(values=colors_list, default_color="black", width=106)
    win.note_color_cb.bind("<<ComboboxSelected>>", win.on_style_param_changed)
    win.note_bg_cb = _make_compact_combo(win, get_note_bg_options(), "#e6e6fa", min_chars=8)
    win.note_border_cb = _make_compact_combo(win, get_note_border_options(), "1px #505050 solid", min_chars=8)
    win.note_style_cb = _make_compact_combo(win, style_options, "italic", min_chars=5)

    g_extra.addWidget(QLabel(tr("styles.lbl_note")), row_cursor, 0)
    g_extra.addWidget(win.note_size_cb, row_cursor, 1)
    g_extra.addWidget(win.note_color_cb, row_cursor, 2)
    g_extra.addWidget(win.note_style_cb, row_cursor, 3)

    note_extra_row = QHBoxLayout()
    note_extra_row.setContentsMargins(0, 0, 0, 0)
    note_extra_row.setSpacing(6)
    note_extra_row.addWidget(win.note_bg_cb, 1)
    note_extra_row.addWidget(win.note_border_cb, 1)
    g_extra.addLayout(note_extra_row, row_cursor + 1, 1, 1, 3)

    l_extra.addLayout(g_extra)
    return c_extra


def _build_images_section(win, colors_list, sizes_list, style_options):
    c_img, l_img = create_section_card(tr("styles.sec_images"))
    l_img.setSpacing(6)
    g_img = QGridLayout()
    g_img.setHorizontalSpacing(8)
    g_img.setVerticalSpacing(6)
    g_img.setColumnStretch(1, 1)

    win.img_align_cb = QComboBox()
    win.img_align_cb.setProperty("compact", True)
    win._populate_data_combo(win.img_align_cb, get_align_options(("center", "left", "right")), "center")
    win.img_align_cb.currentIndexChanged.connect(win.on_style_param_changed)

    win.img_width_cb = QComboBox()
    win.img_width_cb.setProperty("compact", True)
    win.img_width_cb.addItems(["100%", "95%", "90%", "85%", "80%", "75%", "70%", "60%", "50%"])
    win.img_width_cb.setCurrentText("100%")
    win.img_width_cb.currentTextChanged.connect(win.on_style_param_changed)

    win.img_cap_sz_cb = _make_size_combo(sizes_list, "85%", win.on_style_param_changed)
    win.img_cap_cl_cb = ColorPickerWidget(values=colors_list, default_color="dimgray", width=106)
    win.img_cap_cl_cb.bind("<<ComboboxSelected>>", win.on_style_param_changed)
    win.img_cap_st_cb = _make_compact_combo(win, style_options, "italic", min_chars=5)

    g_img.addWidget(QLabel(tr("styles.lbl_img_block")), 0, 0)
    g_img.addWidget(win.img_align_cb, 0, 1)
    g_img.addWidget(QLabel(tr("styles.lbl_max_width")), 1, 0)
    g_img.addWidget(win.img_width_cb, 1, 1)

    cap_row = QHBoxLayout()
    cap_row.setContentsMargins(0, 0, 0, 0)
    cap_row.setSpacing(6)
    cap_row.addWidget(win.img_cap_sz_cb)
    cap_row.addWidget(win.img_cap_cl_cb)
    cap_row.addWidget(win.img_cap_st_cb, 1)
    g_img.addWidget(QLabel(tr("styles.lbl_img_cap")), 2, 0)
    g_img.addLayout(cap_row, 2, 1)

    win.grayscale_cb = QComboBox()
    win.grayscale_cb.setProperty("compact", True)
    win._populate_data_combo(
        win.grayscale_cb,
        [(tr("styles.grayscale.none"), "none"), (tr("styles.grayscale.luma"), "luma")],
        win.app_settings.get("grayscale", "none"),
    )
    win.grayscale_cb.currentIndexChanged.connect(win.on_grayscale_changed)

    win.fit_to_screen_cb = QComboBox()
    win.fit_to_screen_cb.setProperty("compact", True)
    win._populate_data_combo(
        win.fit_to_screen_cb,
        [(tr("styles.fit_to_screen.false"), "false"), (tr("styles.fit_to_screen.true"), "true")],
        win.app_settings.get("fit_to_screen", "false"),
    )
    win.fit_to_screen_cb.currentIndexChanged.connect(win.on_fit_to_screen_changed)

    win.cover_resize_cb = QComboBox()
    win.cover_resize_cb.setProperty("compact", True)
    win._populate_data_combo(
        win.cover_resize_cb,
        [
            (tr("styles.cover_resize.keepAR"), "keepAR"),
            (tr("styles.cover_resize.fill"), "fill"),
            (tr("styles.cover_resize.fit"), "fit"),
            (tr("styles.cover_resize.stretch"), "stretch"),
            (tr("styles.cover_resize.none"), "none"),
        ],
        win.app_settings.get("cover_resize", "keepAR"),
    )
    win.cover_resize_cb.currentIndexChanged.connect(win.on_cover_resize_changed)

    from core.image_optimizer import get_image_display_profile_choices

    win.image_color_profile_cb = QComboBox()
    win.image_color_profile_cb.setProperty("compact", True)
    win._populate_data_combo(
        win.image_color_profile_cb,
        get_image_display_profile_choices(translator=tr),
        win.app_settings.get("image_color_profile", "none"),
    )
    win.image_color_profile_cb.setToolTip(tr("styles.tooltip_img_profile"))
    win.image_color_profile_cb.currentIndexChanged.connect(win.on_image_color_profile_changed)

    g_img.addWidget(QLabel(tr("styles.lbl_grayscale")), 3, 0)
    g_img.addWidget(win.grayscale_cb, 3, 1)
    g_img.addWidget(QLabel(tr("styles.lbl_fit_to_screen")), 4, 0)
    g_img.addWidget(win.fit_to_screen_cb, 4, 1)
    g_img.addWidget(QLabel(tr("styles.lbl_cover_resize")), 5, 0)
    g_img.addWidget(win.cover_resize_cb, 5, 1)
    g_img.addWidget(QLabel(tr("styles.lbl_img_profile")), 6, 0)
    g_img.addWidget(win.image_color_profile_cb, 6, 1)

    l_img.addLayout(g_img)
    return c_img


def _build_vignettes_section(win):
    from core.vignettes import VIGNETTE_PACK_ORDER, VIGNETTE_SLOTS

    c_vig, l_vig = create_section_card(tr("styles.sec_vignettes"))
    l_vig.setSpacing(6)

    # Визуальная сетка 6 миниатюр-карточек виньеток
    win.vignette_card_grid = VisualPresetGrid(columns=3)
    for item in VIGNETTE_CARD_PRESETS:
        win.vignette_card_grid.add_card(
            item["id"], item["glyph"], tr(item["label_key"]), tooltip=tr(item["label_key"]), kind="vignette"
        )
    win.vignette_card_grid.selectionChanged.connect(win.on_vignette_card_selected)
    l_vig.addWidget(win.vignette_card_grid)

    top_row = QHBoxLayout()
    top_row.setContentsMargins(0, 2, 0, 0)
    top_row.setSpacing(6)

    win.vignettes_enabled_cb = VignettesToggleCheckBox(tr("styles.chk_vignettes_enable"))
    win.vignettes_enabled_cb.toggled.connect(win.on_vignettes_enabled_changed)
    top_row.addWidget(win.vignettes_enabled_cb)

    win.vignettes_pack_cb = QComboBox()
    win.vignettes_pack_cb.setProperty("compact", True)
    pack_options = [(tr(f"styles.vignette_pack.{p}"), p) for p in VIGNETTE_PACK_ORDER]
    win._populate_data_combo(win.vignettes_pack_cb, pack_options, "classic")
    win.vignettes_pack_cb.currentIndexChanged.connect(win.on_vignettes_pack_changed)
    top_row.addWidget(win.vignettes_pack_cb, 1)
    l_vig.addLayout(top_row)

    actions_row = QHBoxLayout()
    actions_row.setContentsMargins(0, 0, 0, 0)
    actions_row.setSpacing(6)
    win.btn_add_vignettes = QPushButton(tr("styles.btn_add_vignettes"))
    win.btn_add_vignettes.setObjectName("MicroSecondaryBtn")
    win.btn_add_vignettes.setProperty("compact", True)
    win.btn_add_vignettes.setCursor(Qt.CursorShape.PointingHandCursor)
    win.btn_add_vignettes.clicked.connect(win.add_user_vignettes_clicked)
    actions_row.addWidget(win.btn_add_vignettes)

    win.btn_open_vignettes_dir = QPushButton(tr("styles.btn_open_vignettes_dir"))
    win.btn_open_vignettes_dir.setObjectName("MicroSecondaryBtn")
    win.btn_open_vignettes_dir.setProperty("compact", True)
    win.btn_open_vignettes_dir.setCursor(Qt.CursorShape.PointingHandCursor)
    win.btn_open_vignettes_dir.clicked.connect(win.open_vignettes_folder_clicked)
    actions_row.addWidget(win.btn_open_vignettes_dir)
    actions_row.addStretch(1)
    l_vig.addLayout(actions_row)

    slots_title = tr("styles.btn_toggle_vignette_slots")
    win.btn_toggle_vignette_slots = QPushButton(f"▸  {slots_title}")
    win.btn_toggle_vignette_slots.setObjectName("CssCodeToggleBtn")
    win.btn_toggle_vignette_slots.setCheckable(True)
    win.btn_toggle_vignette_slots.setChecked(False)
    win.btn_toggle_vignette_slots.setCursor(Qt.CursorShape.PointingHandCursor)
    l_vig.addWidget(win.btn_toggle_vignette_slots, 0, Qt.AlignmentFlag.AlignLeft)

    win.vignette_slots_container = QWidget()
    g_slots = QGridLayout(win.vignette_slots_container)
    g_slots.setContentsMargins(0, 2, 0, 2)
    g_slots.setHorizontalSpacing(6)
    g_slots.setVerticalSpacing(5)
    g_slots.setColumnStretch(1, 1)

    win.vignette_slot_combos = {}
    for idx, slot in enumerate(VIGNETTE_SLOTS):
        tr_key = f"styles.vignette_slot.{slot.replace('.', '_')}"
        lbl = QLabel(tr(tr_key))
        cb = QComboBox()
        cb.setProperty("compact", True)
        cb.currentIndexChanged.connect(win.on_vignette_slot_changed)
        win.vignette_slot_combos[slot] = cb
        g_slots.addWidget(lbl, idx, 0)
        g_slots.addWidget(cb, idx, 1)

    win.vignette_slots_container.setVisible(False)
    l_vig.addWidget(win.vignette_slots_container)

    def _on_toggle_slots(checked):
        win.btn_toggle_vignette_slots.setText(f"{'▾' if checked else '▸'}  {slots_title}")
        win.vignette_slots_container.setVisible(bool(checked))

    win.btn_toggle_vignette_slots.toggled.connect(_on_toggle_slots)

    lbl_hint = QLabel(tr("styles.hint_vignettes_formats"))
    lbl_hint.setProperty("muted", True)
    lbl_hint.setWordWrap(True)
    l_vig.addWidget(lbl_hint)

    if hasattr(win, "sync_vignettes_ui_from_settings"):
        win.sync_vignettes_ui_from_settings()
    return c_vig


def _build_css_code_section(win):
    c_code = QFrame()
    c_code.setObjectName("SectionCard")
    l_code = QVBoxLayout(c_code)
    l_code.setContentsMargins(12, 10, 12, 10)
    l_code.setSpacing(8)

    top_row = QHBoxLayout()
    top_row.setContentsMargins(0, 0, 0, 0)
    top_row.setSpacing(8)

    win.chk_custom_css_enabled = QCheckBox(tr("styles.chk_custom_css_enable"))
    win.chk_custom_css_enabled.setProperty("compact", True)
    win.chk_custom_css_enabled.setChecked(
        str(win.app_settings.get("custom_css_enabled", "true")).lower() != "false"
    )
    win.chk_custom_css_enabled.toggled.connect(win.on_custom_css_enabled_toggled)
    top_row.addWidget(win.chk_custom_css_enabled, 1)

    win.lbl_css_validation_badge = QLabel(tr("styles.css_valid_empty"))
    win.lbl_css_validation_badge.setObjectName("CssValidationBadge")
    win.lbl_css_validation_badge.setProperty("state", "neutral")
    top_row.addWidget(win.lbl_css_validation_badge)
    l_code.addLayout(top_row)

    lbl_custom_css = _col_header(tr("styles.lbl_custom_css"))
    lbl_custom_css.setToolTip(tr("styles.tooltip_custom_css"))
    l_code.addWidget(lbl_custom_css)

    win.custom_css_edit = QTextEdit()
    win.custom_css_edit.setProperty("mono", True)
    win.custom_css_edit.setMinimumHeight(140)
    win.custom_css_edit.setPlaceholderText(tr("styles.ph_custom_css"))
    win.custom_css_edit.setToolTip(tr("styles.tooltip_custom_css"))
    win.custom_css_edit.textChanged.connect(win.on_custom_css_changed)
    win._custom_css_highlighter = CssSyntaxHighlighter(win.custom_css_edit.document())
    l_code.addWidget(win.custom_css_edit, 1)

    hdr_row = QHBoxLayout()
    hdr_row.setContentsMargins(0, 4, 0, 0)
    hdr_row.setSpacing(6)

    sec_title = tr("styles.sec_css_code").upper()
    win.btn_toggle_css_code = QPushButton(f"▸  {sec_title}")
    win.btn_toggle_css_code.setObjectName("CssCodeToggleBtn")
    win.btn_toggle_css_code.setCheckable(True)
    win.btn_toggle_css_code.setChecked(False)
    win.btn_toggle_css_code.setCursor(Qt.CursorShape.PointingHandCursor)
    hdr_row.addWidget(win.btn_toggle_css_code)
    hdr_row.addStretch()

    win.btn_copy_css = QPushButton(tr("styles.btn_copy_css"))
    win.btn_copy_css.setObjectName("MicroSecondaryBtn")
    win.btn_copy_css.setProperty("compact", True)
    win.btn_copy_css.setCursor(Qt.CursorShape.PointingHandCursor)
    win.btn_copy_css.clicked.connect(win.copy_css_to_clipboard)
    hdr_row.addWidget(win.btn_copy_css)
    l_code.addLayout(hdr_row)

    win.css_preview_text = QTextEdit()
    win.css_preview_text.setProperty("mono", True)
    win.css_preview_text.setFixedHeight(140)
    win.css_preview_text.setReadOnly(True)
    win.css_preview_text.setVisible(False)
    win._generated_css_highlighter = CssSyntaxHighlighter(win.css_preview_text.document())
    l_code.addWidget(win.css_preview_text)

    def _on_toggle(checked):
        win.btn_toggle_css_code.setText(f"{'▾' if checked else '▸'}  {sec_title}")
        win.css_preview_text.setVisible(bool(checked))

    win.btn_toggle_css_code.toggled.connect(_on_toggle)

    win.css_code_card = c_code
    return c_code


def _build_basic_studio_hint_card(win):
    card = QFrame()
    card.setObjectName("SectionCard")
    lay = QVBoxLayout(card)
    lay.setContentsMargins(12, 10, 12, 10)
    lay.setSpacing(6)

    lbl_title = QLabel(tr("styles.basic_studio_hint_title"))
    lbl_title.setObjectName("RowTitle")
    lbl_desc = QLabel(tr("styles.basic_studio_hint_desc"))
    lbl_desc.setObjectName("RowDesc")
    lbl_desc.setWordWrap(True)
    lay.addWidget(lbl_title)
    lay.addWidget(lbl_desc)

    btn_studio = QPushButton(tr("styles.btn_switch_to_studio"))
    btn_studio.setObjectName("MicroSecondaryBtn")
    btn_studio.setProperty("variant", "secondary")
    btn_studio.setProperty("compact", True)
    btn_studio.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_studio.clicked.connect(
        lambda: win.apply_ui_mode(UI_MODE_STUDIO, save=True)
        if hasattr(win, "apply_ui_mode") else None
    )
    win.btn_css_switch_studio = btn_studio
    lay.addWidget(btn_studio, 0, Qt.AlignmentFlag.AlignLeft)

    card.setVisible(False)
    win.css_basic_studio_hint_card = card
    return card


def _build_elements_tab(win, available_fonts, colors_list, sizes_list, align_options, style_options) -> QWidget:
    """Строит вкладку «Элементы» с аккордеоном (1 активная секция открыта)."""
    scroll, lay = _make_scroll_tab()
    win.styles_accordion_sections = {}

    win.css_headings_card = _build_headings_section(win, colors_list, sizes_list, align_options, style_options)
    win.css_body_card = _build_body_section(win, colors_list, align_options)
    win.css_vignettes_card = _build_vignettes_section(win)
    win.css_extra_card = _build_extra_elements_section(win, colors_list, sizes_list, align_options, style_options)
    win.css_images_card = _build_images_section(win, colors_list, sizes_list, style_options)
    win.css_fonts_card = _build_fonts_extra_card(win, available_fonts)

    section_defs = (
        ("headings", tr("styles.sec_headings"), win.css_headings_card, True),
        ("dropcap", tr("styles.sec_body"), win.css_body_card, False),
        ("vignettes", tr("styles.sec_vignettes"), win.css_vignettes_card, False),
        ("extra", tr("styles.sec_extra"), win.css_extra_card, False),
        ("images", tr("styles.sec_images"), win.css_images_card, False),
        ("fonts", tr("styles.sec_fonts"), win.css_fonts_card, False),
    )
    for sid, title, card, expanded in section_defs:
        acc = AccordionSectionWidget(sid, title, expanded=expanded)
        acc.add_widget(card)
        acc.toggled.connect(win.on_accordion_section_toggled)
        lay.addWidget(acc)
        win.styles_accordion_sections[sid] = acc

    lay.addStretch(1)
    return scroll


def _build_css_pro_tab(win) -> QWidget:
    scroll, lay = _make_scroll_tab()
    lay.addWidget(_build_css_code_section(win))
    lay.addStretch(1)
    return scroll


def _build_center_editor_pane(win, parent) -> QWidget:
    """Строит центральную колонку редактора с 3 сегментными вкладками и компактным футером."""
    pane = QFrame(parent)
    pane.setObjectName("StylesCenterPane")
    pane.setMinimumWidth(320)
    win.styles_center_pane = pane

    lay = QVBoxLayout(pane)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(0)

    # Верхние сегментные вкладки: Базовые | Элементы | CSS
    tabs_hdr = QFrame(pane)
    tabs_hdr.setObjectName("StylesPaneHeader")
    tabs_row = QHBoxLayout(tabs_hdr)
    tabs_row.setContentsMargins(10, 7, 10, 7)
    tabs_row.setSpacing(0)
    win.styles_center_tabs = PillSelector(
        [
            (tr("styles.tab_basic"), "basic"),
            (tr("styles.tab_elements"), "elements"),
            (tr("styles.tab_css"), "css"),
        ],
        default="basic",
        callback=win.on_styles_center_tab_changed,
        segmented=True,
        compact=True,
        expand=True,
    )
    win.styles_center_tabs.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    tabs_row.addWidget(win.styles_center_tabs, 1)
    lay.addWidget(tabs_hdr)

    colors_list = ["red", "blue", "purple", "green", "magenta", "fuchsia", "black", "navy", "darkred", "dimgray"]
    sizes_list = ["70%", "80%", "85%", "90%", "100%", "110%", "120%", "130%", "140%", "150%", "160%", "180%", "200%"]
    align_options = get_align_options()
    style_options = get_style_options()
    available_fonts = win.get_available_fonts()

    _init_font_and_margin_widgets(win, available_fonts)

    win.styles_center_stack = QStackedWidget(pane)
    win.styles_center_stack.addWidget(_build_basic_tab(win))
    win.styles_center_stack.addWidget(
        _build_elements_tab(win, available_fonts, colors_list, sizes_list, align_options, style_options)
    )
    win.styles_center_stack.addWidget(_build_css_pro_tab(win))
    lay.addWidget(win.styles_center_stack, 1)

    # Закреплённый компактный нижний бар: Сбросить | Сохранить стиль
    footer = QFrame(pane)
    footer.setObjectName("StylesEditorFooter")
    f_lay = QHBoxLayout(footer)
    f_lay.setContentsMargins(10, 7, 10, 7)
    f_lay.setSpacing(6)

    win.btn_reset_css = QPushButton(tr("styles.btn_reset"))
    win.btn_reset_css.setObjectName("MicroSecondaryBtn")
    win.btn_reset_css.setProperty("compact", True)
    win.btn_reset_css.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    win.btn_reset_css.setCursor(Qt.CursorShape.PointingHandCursor)
    win.btn_reset_css.clicked.connect(lambda: win.reset_visual_css(show_alert=True))
    f_lay.addWidget(win.btn_reset_css)

    f_lay.addStretch(1)

    win.btn_save_css = QPushButton(tr("styles.btn_save"))
    win.btn_save_css.setObjectName("MicroSecondaryBtn")
    win.btn_save_css.setProperty("compact", True)
    win.btn_save_css.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    win.btn_save_css.setCursor(Qt.CursorShape.PointingHandCursor)
    win.btn_save_css.clicked.connect(lambda: win.save_visual_css(show_alert=True))
    f_lay.addWidget(win.btn_save_css)

    lay.addWidget(footer)
    return pane


def build_visual_css_page(win, parent):
    """Строит вкладку «Стили» в 3-панельной компоновке Vellum.

    Внешний сплиттер (styles_preview_splitter) сохраняет 2 слота:
    [0] styles_editor_pane (внутренний QSplitter: левая колонка стилей + центр), [1] page_preview.
    """
    root_layout = QVBoxLayout(parent)
    root_layout.setContentsMargins(0, 0, 0, 0)
    root_layout.setSpacing(0)

    splitter = QSplitter(Qt.Orientation.Horizontal, parent)
    splitter.setChildrenCollapsible(False)
    splitter.setHandleWidth(5)
    win.styles_preview_splitter = splitter

    editor_splitter = QSplitter(Qt.Orientation.Horizontal, splitter)
    editor_splitter.setChildrenCollapsible(False)
    editor_splitter.setHandleWidth(5)
    win.styles_editor_pane = editor_splitter

    left_pane = _build_left_styles_pane(win, editor_splitter)
    center_pane = _build_center_editor_pane(win, editor_splitter)
    editor_splitter.addWidget(left_pane)
    editor_splitter.addWidget(center_pane)
    editor_splitter.setStretchFactor(0, 38)
    editor_splitter.setStretchFactor(1, 62)
    editor_splitter.setSizes([230, 370])

    win.page_preview, preview_refs = build_preview_pane(win, splitter)
    app_ctx = getattr(win, "app_context", None)
    views = getattr(app_ctx, "views", None) if app_ctx is not None else None
    if views is None or callable(views):
        views = getattr(win, "views", None)
    if views is not None and not callable(views):
        views.preview = preview_refs

    splitter.addWidget(editor_splitter)
    splitter.addWidget(win.page_preview)
    splitter.setStretchFactor(0, 48)
    splitter.setStretchFactor(1, 52)
    splitter.setSizes([600, 660])

    root_layout.addWidget(splitter, 1)

    if hasattr(win, "sync_style_color_palettes"):
        win.sync_style_color_palettes()
    if hasattr(win, "rebuild_style_preset_cards"):
        win.rebuild_style_preset_cards()
    if hasattr(win, "sync_preview_stage_from_settings"):
        win.sync_preview_stage_from_settings()
    if hasattr(win, "sync_styles_studio_controls_from_state"):
        win.sync_styles_studio_controls_from_state()
