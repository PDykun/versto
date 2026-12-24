"""Правый контекстный инспектор страницы «Конвертер» (3 состояния: Пакет / Книга / Массовые правки)."""

from __future__ import annotations

import os
from collections.abc import Sequence

from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtGui import QDragEnterEvent, QDragLeaveEvent, QDropEvent, QMouseEvent
from PyQt6.QtWidgets import (
    QCheckBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core.config import DEFAULT_OUTPUT_FORMAT, DEVICE_PROFILES, is_basic_ui_mode
from core.fb2_genres import COMMON_LANG_CODES
from core.fb2_processor import COVER_PREVIEW_SIZE, FORMAT_EXT_MAP
from core.i18n import tr
from core.presets import list_presets
from core.queue_models import normalize_book_overrides
from core.queue_services import format_author_display, has_book_overrides, parse_author_display
from ui.svg_icons import SvgTextButton
from ui.widgets.common_ui import FormatComboBox

INSPECTOR_MIN_WIDTH = 280
INSPECTOR_WIDTH = 320
INSPECTOR_MAX_WIDTH = 340
_COVER_IMAGE_EXTS = frozenset({".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"})
_BULK_KEEP_SENTINEL = "__keep__"


def _device_profile_label(profile_key: str) -> str:
    key = str(profile_key or "custom").strip().lower()
    i18n_key = f"settings.opt_profile_{key}"
    lbl = tr(i18n_key)
    return lbl if lbl != i18n_key else key


class _FocusOutPlainTextEdit(QPlainTextEdit):
    """QPlainTextEdit с сигналом editingFinished при потере фокуса."""

    editingFinished = pyqtSignal()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.editingFinished.emit()


class InspectorCoverDropLabel(QLabel):
    """Кликабельное превью обложки с поддержкой drag-and-drop изображений."""

    clicked = pyqtSignal()
    image_dropped = pyqtSignal(str)

    def __init__(self, text: str = "", parent: QWidget | None = None):
        super().__init__(text, parent)
        self.setObjectName("CoverPanel")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setWordWrap(True)
        self.setAcceptDrops(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(COVER_PREVIEW_SIZE[0], COVER_PREVIEW_SIZE[1])

    def _set_drag_active(self, active: bool) -> None:
        if bool(self.property("dragActive")) == active:
            return
        self.setProperty("dragActive", active)
        st = self.style()
        if st is not None:
            st.unpolish(self)
            st.polish(self)
        self.update()

    @staticmethod
    def _extract_image_path(mime) -> str:
        if mime is None or not mime.hasUrls():
            return ""
        for url in mime.urls():
            path = url.toLocalFile()
            if path and os.path.isfile(path) and os.path.splitext(path)[1].lower() in _COVER_IMAGE_EXTS:
                return path
        return ""

    def mousePressEvent(self, event: QMouseEvent):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)

    def dragEnterEvent(self, event: QDragEnterEvent):
        if self._extract_image_path(event.mimeData()):
            self._set_drag_active(True)
            event.acceptProposedAction()
            return
        event.ignore()

    def dragLeaveEvent(self, event: QDragLeaveEvent):
        self._set_drag_active(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent):
        self._set_drag_active(False)
        img_path = self._extract_image_path(event.mimeData())
        if img_path:
            event.acceptProposedAction()
            self.image_dropped.emit(img_path)
            return
        event.ignore()


class ConverterInspectorPanel(QFrame):
    """Контекстный правый инспектор Конвертера (280–340 px, 3 состояния)."""

    STATE_BATCH = 0
    STATE_SINGLE = 1
    STATE_BULK = 2

    def __init__(self, win, parent: QWidget | None = None):
        super().__init__(parent)
        self._win = win
        self._syncing = False
        self._active_rows: list[int] = []
        self._current_item_id: str | None = None
        self._overrides_expanded = False
        self._bulk_author_dirty = False
        self._bulk_series_dirty = False

        self.setObjectName("ConverterInspectorPanel")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setMinimumWidth(INSPECTOR_MIN_WIDTH)
        self.setMaximumWidth(INSPECTOR_MAX_WIDTH)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        header = QFrame(self)
        header.setObjectName("InspectorHeader")
        h_lay = QVBoxLayout(header)
        h_lay.setContentsMargins(14, 12, 14, 10)
        h_lay.setSpacing(2)

        self.lbl_header_title = QLabel(tr("inspector_panel.batch_title"), header)
        self.lbl_header_title.setObjectName("InspectorTitle")
        h_lay.addWidget(self.lbl_header_title)

        self.lbl_header_subtitle = QLabel(tr("inspector_panel.batch_subtitle"), header)
        self.lbl_header_subtitle.setObjectName("InspectorSubtitle")
        h_lay.addWidget(self.lbl_header_subtitle)
        root.addWidget(header, 0)

        self.stack = QStackedWidget(self)
        root.addWidget(self.stack, 1)

        self._build_batch_page()
        self._build_single_page()
        self._build_bulk_page()

        self.sync_batch_settings()
        self.sync_selection([])

    def sizeHint(self) -> QSize:
        base = super().sizeHint()
        return QSize(INSPECTOR_WIDTH, base.height())

    # ------------------------------------------------------------------
    # Вспомогательные строители
    # ------------------------------------------------------------------
    def _wrap_scroll(self, content: QWidget) -> QScrollArea:
        scroll = QScrollArea(self)
        scroll.setObjectName("InspectorScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(content)
        return scroll

    @staticmethod
    def _make_field_label(text: str, parent: QWidget) -> QLabel:
        lbl = QLabel(text, parent)
        lbl.setObjectName("InspectorFieldLabel")
        return lbl

    @staticmethod
    def _make_section_label(text: str, parent: QWidget) -> QLabel:
        lbl = QLabel(text, parent)
        lbl.setObjectName("SectionHeader")
        return lbl

    def _get_preset_names(self) -> list[str]:
        presets_dir = getattr(self._win, "presets_dir", "")
        if not isinstance(presets_dir, (str, os.PathLike)) or not presets_dir or not os.path.isdir(presets_dir):
            return []
        try:
            return [str(p.get("name") or "") for p in list_presets(presets_dir) if p.get("name")]
        except Exception:
            return []

    def _populate_device_combo(self, cb: FormatComboBox, *, include_inherit: bool = False, include_keep: bool = False) -> None:
        cb.clear()
        if include_keep:
            cb.addItem(tr("inspector_panel.bulk_keep"), _BULK_KEEP_SENTINEL)
        if include_inherit:
            cb.addItem(tr("inspector_panel.ovr_inherit"), None)
        cb.addItem(_device_profile_label("custom"), "custom")
        for key in DEVICE_PROFILES.keys():
            cb.addItem(_device_profile_label(key), key)

    def _populate_format_combo(self, cb: FormatComboBox, *, include_inherit: bool = False, include_keep: bool = False) -> None:
        cb.clear()
        if include_keep:
            cb.addItem(tr("inspector_panel.bulk_keep"), _BULK_KEEP_SENTINEL)
        if include_inherit:
            cb.addItem(tr("inspector_panel.ovr_inherit"), None)
        for key in FORMAT_EXT_MAP.keys():
            cb.addItem(key.upper(), key)

    def _populate_preset_combo(self, cb: FormatComboBox, *, include_inherit: bool = False, include_keep: bool = False) -> None:
        cb.clear()
        if include_keep:
            cb.addItem(tr("inspector_panel.bulk_keep"), _BULK_KEEP_SENTINEL)
        if include_inherit:
            cb.addItem(tr("inspector_panel.ovr_inherit"), None)
        else:
            cb.addItem(tr("settings.preset_option_none"), "")
        for name in self._get_preset_names():
            cb.addItem(name, name)

    @staticmethod
    def _select_combo_data(cb: FormatComboBox, value) -> None:
        idx = cb.findData(value)
        if idx >= 0:
            cb.setCurrentIndex(idx)
        elif value is None:
            for i in range(cb.count()):
                if cb.itemData(i) is None:
                    cb.setCurrentIndex(i)
                    return

    # ------------------------------------------------------------------
    # Состояние 0: Параметры пакета (0 книг выбрано)
    # ------------------------------------------------------------------
    def _build_batch_page(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(14, 12, 14, 14)
        lay.setSpacing(10)

        lay.addWidget(self._make_section_label(tr("inspector_panel.sec_profile_format"), page))

        lay.addWidget(self._make_field_label(tr("inspector_panel.lbl_device_profile"), page))
        self.cb_batch_device = FormatComboBox(page)
        self._populate_device_combo(self.cb_batch_device)
        self.cb_batch_device.currentIndexChanged.connect(self._on_batch_device_changed)
        lay.addWidget(self.cb_batch_device)

        lay.addWidget(self._make_field_label(tr("inspector_panel.lbl_style_preset"), page))
        self.cb_batch_preset = FormatComboBox(page)
        self._populate_preset_combo(self.cb_batch_preset)
        self.cb_batch_preset.activated.connect(self._on_batch_preset_activated)
        lay.addWidget(self.cb_batch_preset)

        lay.addWidget(self._make_field_label(tr("inspector_panel.lbl_output_format"), page))
        self.cb_batch_format = FormatComboBox(page)
        self._populate_format_combo(self.cb_batch_format)
        self.cb_batch_format.currentIndexChanged.connect(self._on_batch_format_changed)
        lay.addWidget(self.cb_batch_format)

        lay.addWidget(self._make_section_label(tr("inspector_panel.sec_output"), page))

        lay.addWidget(self._make_field_label(tr("inspector_panel.lbl_save_mode"), page))
        self.cb_batch_save_mode = FormatComboBox(page)
        self.cb_batch_save_mode.addItem(tr("settings.opt_save_source"), "source")
        self.cb_batch_save_mode.addItem(tr("settings.opt_save_custom"), "custom")
        self.cb_batch_save_mode.currentIndexChanged.connect(self._on_batch_save_mode_changed)
        lay.addWidget(self.cb_batch_save_mode)

        dir_row = QHBoxLayout()
        dir_row.setContentsMargins(0, 0, 0, 0)
        dir_row.setSpacing(6)
        self.lbl_batch_output_dir = QLabel("", page)
        self.lbl_batch_output_dir.setObjectName("RowDesc")
        self.lbl_batch_output_dir.setWordWrap(True)
        dir_row.addWidget(self.lbl_batch_output_dir, 1)

        self.btn_batch_browse_dir = QPushButton(tr("inspector_panel.btn_browse"), page)
        self.btn_batch_browse_dir.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_batch_browse_dir.clicked.connect(self._on_batch_browse_dir)
        dir_row.addWidget(self.btn_batch_browse_dir, 0)
        lay.addLayout(dir_row)

        tpl_row = QHBoxLayout()
        tpl_row.setContentsMargins(0, 0, 0, 0)
        tpl_row.setSpacing(6)
        self.lbl_batch_filename_summary = QLabel("", page)
        self.lbl_batch_filename_summary.setObjectName("RowDesc")
        self.lbl_batch_filename_summary.setWordWrap(True)
        tpl_row.addWidget(self.lbl_batch_filename_summary, 1)

        self.btn_batch_open_template = QPushButton(tr("inspector_panel.btn_configure"), page)
        self.btn_batch_open_template.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_batch_open_template.clicked.connect(self._on_open_template_settings)
        tpl_row.addWidget(self.btn_batch_open_template, 0)
        lay.addLayout(tpl_row)

        lay.addWidget(self._make_section_label(tr("inspector_panel.sec_postprocess"), page))

        self.chk_batch_email_auto = QCheckBox(tr("inspector_panel.chk_email_auto"), page)
        self.chk_batch_email_auto.setCursor(Qt.CursorShape.PointingHandCursor)
        self.chk_batch_email_auto.toggled.connect(self._on_batch_email_auto_toggled)
        lay.addWidget(self.chk_batch_email_auto)

        self.chk_batch_skip_existing = QCheckBox(tr("converter.chk_skip_existing"), page)
        self.chk_batch_skip_existing.setToolTip(tr("converter.chk_skip_existing_tip"))
        self.chk_batch_skip_existing.setCursor(Qt.CursorShape.PointingHandCursor)
        self.chk_batch_skip_existing.toggled.connect(self._on_batch_skip_existing_toggled)
        lay.addWidget(self.chk_batch_skip_existing)

        lay.addStretch(1)

        self.btn_batch_send_reader = QPushButton(tr("inspector_panel.btn_send_reader"), page)
        self.btn_batch_send_reader.setObjectName("SecondaryButton")
        self.btn_batch_send_reader.setProperty("variant", "secondary")
        self.btn_batch_send_reader.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_batch_send_reader.clicked.connect(
            lambda: self._win.send_to_reader_clicked() if hasattr(self._win, "send_to_reader_clicked") else None
        )
        lay.addWidget(self.btn_batch_send_reader)

        self.btn_batch_clear_completed = QPushButton(tr("inspector_panel.btn_clear_completed"), page)
        self.btn_batch_clear_completed.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_batch_clear_completed.setEnabled(False)
        self.btn_batch_clear_completed.clicked.connect(
            lambda: self._win.clear_completed_books() if hasattr(self._win, "clear_completed_books") else None
        )
        lay.addWidget(self.btn_batch_clear_completed)

        self.stack.addWidget(self._wrap_scroll(page))

    # ------------------------------------------------------------------
    # Состояние 1: Инспектор книги (1 книга выбрана)
    # ------------------------------------------------------------------
    def _build_single_page(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(14, 12, 14, 14)
        lay.setSpacing(8)

        # Обложка (кликабельна + drag-and-drop)
        self.cover_preview_lbl = InspectorCoverDropLabel(tr("converter.cover_select_prompt"), page)
        self.cover_preview_lbl.setToolTip(tr("inspector_panel.cover_drop_tip"))
        self.cover_preview_lbl.clicked.connect(
            lambda: self._win.replace_selected_cover() if hasattr(self._win, "replace_selected_cover") else None
        )
        self.cover_preview_lbl.image_dropped.connect(self._on_cover_image_dropped)
        lay.addWidget(self.cover_preview_lbl, 0, Qt.AlignmentFlag.AlignHCenter)

        self.cover_info_label = QLabel(tr("converter.cover_size_empty"), page)
        self.cover_info_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cover_info_label.setObjectName("RowDesc")
        self.cover_info_label.setProperty("mono", True)
        lay.addWidget(self.cover_info_label)

        # Компактные действия с обложкой (динамическая 2-колоночная сетка без пустых ячеек)
        self._cover_btn_grid = QGridLayout()
        self._cover_btn_grid.setContentsMargins(0, 0, 0, 0)
        self._cover_btn_grid.setSpacing(6)
        self._cover_btn_grid.setColumnStretch(0, 1)
        self._cover_btn_grid.setColumnStretch(1, 1)

        self.btn_replace_cover = QPushButton(tr("inspector_panel.btn_replace_cover_short"), page)
        self.btn_replace_cover.setObjectName("SecondaryButton")
        self.btn_replace_cover.setProperty("variant", "secondary")
        self.btn_replace_cover.setToolTip(tr("converter.btn_replace_cover"))
        self.btn_replace_cover.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_replace_cover.setEnabled(False)
        self.btn_replace_cover.clicked.connect(self._win.replace_selected_cover)

        self.btn_reset_cover = QPushButton(tr("inspector_panel.btn_reset_cover_short"), page)
        self.btn_reset_cover.setToolTip(tr("converter.btn_reset_cover"))
        self.btn_reset_cover.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_reset_cover.setEnabled(False)
        self.btn_reset_cover.clicked.connect(self._win.reset_selected_cover)

        self.btn_cover_studio = QPushButton(tr("inspector_panel.btn_cover_studio_short"), page)
        self.btn_cover_studio.setObjectName("SecondaryButton")
        self.btn_cover_studio.setProperty("variant", "secondary")
        self.btn_cover_studio.setToolTip(tr("converter.btn_cover_studio"))
        self.btn_cover_studio.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_cover_studio.setEnabled(False)
        self.btn_cover_studio.clicked.connect(self._win.open_cover_studio_for_selected)

        self.btn_lookup_online = QPushButton(tr("inspector_panel.btn_lookup_short"), page)
        self.btn_lookup_online.setObjectName("SecondaryButton")
        self.btn_lookup_online.setProperty("variant", "secondary")
        self.btn_lookup_online.setToolTip(tr("converter.btn_lookup_online"))
        self.btn_lookup_online.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_lookup_online.setEnabled(False)
        self.btn_lookup_online.clicked.connect(self._win.lookup_selected_book_metadata)

        self._cover_buttons = (
            self.btn_replace_cover,
            self.btn_reset_cover,
            self.btn_cover_studio,
            self.btn_lookup_online,
        )
        self.relayout_cover_buttons()
        lay.addLayout(self._cover_btn_grid)

        # Метаданные книги
        lay.addWidget(self._make_field_label(tr("inspector_panel.lbl_title"), page))
        self.edit_single_title = QLineEdit(page)
        self.edit_single_title.editingFinished.connect(self._commit_single_meta)
        lay.addWidget(self.edit_single_title)

        lay.addWidget(self._make_field_label(tr("inspector_panel.lbl_author"), page))
        self.edit_single_author = QLineEdit(page)
        self.edit_single_author.editingFinished.connect(self._commit_single_meta)
        lay.addWidget(self.edit_single_author)

        ser_row = QHBoxLayout()
        ser_row.setContentsMargins(0, 0, 0, 0)
        ser_row.setSpacing(6)

        ser_col = QVBoxLayout()
        ser_col.setContentsMargins(0, 0, 0, 0)
        ser_col.setSpacing(3)
        ser_col.addWidget(self._make_field_label(tr("inspector_panel.lbl_series"), page))
        self.edit_single_series = QLineEdit(page)
        self.edit_single_series.editingFinished.connect(self._commit_single_meta)
        ser_col.addWidget(self.edit_single_series)
        ser_row.addLayout(ser_col, 1)

        num_col = QVBoxLayout()
        num_col.setContentsMargins(0, 0, 0, 0)
        num_col.setSpacing(3)
        num_col.addWidget(self._make_field_label(tr("inspector_panel.lbl_num"), page))
        self.edit_single_num = QLineEdit(page)
        self.edit_single_num.setFixedWidth(58)
        self.edit_single_num.editingFinished.connect(self._commit_single_meta)
        num_col.addWidget(self.edit_single_num)
        ser_row.addLayout(num_col, 0)
        lay.addLayout(ser_row)

        lay.addWidget(self._make_field_label(tr("inspector_panel.lbl_lang"), page))
        self.cb_single_lang = FormatComboBox(page)
        self.cb_single_lang.setEditable(True)
        self.cb_single_lang.addItem("", "")
        for code in COMMON_LANG_CODES:
            self.cb_single_lang.addItem(code, code)
        self.cb_single_lang.currentIndexChanged.connect(self._commit_single_meta)
        if self.cb_single_lang.lineEdit() is not None:
            self.cb_single_lang.lineEdit().editingFinished.connect(self._commit_single_meta)
        lay.addWidget(self.cb_single_lang)

        lay.addWidget(self._make_field_label(tr("inspector_panel.lbl_annotation"), page))
        self.edit_single_annotation = _FocusOutPlainTextEdit(page)
        self.edit_single_annotation.setObjectName("InspectorAnnotationEdit")
        self.edit_single_annotation.setFixedHeight(74)
        self.edit_single_annotation.setPlaceholderText(tr("inspector_panel.ph_annotation"))
        self.edit_single_annotation.editingFinished.connect(self._commit_single_meta)
        lay.addWidget(self.edit_single_annotation)

        # Сворачиваемая секция «Переопределения»
        self.overrides_section = QFrame(page)
        self.overrides_section.setObjectName("AccordionSection")
        ovr_root = QVBoxLayout(self.overrides_section)
        ovr_root.setContentsMargins(0, 0, 0, 0)
        ovr_root.setSpacing(0)

        self.btn_overrides_toggle = QPushButton(tr("inspector_panel.sec_overrides"), self.overrides_section)
        self.btn_overrides_toggle.setObjectName("AccordionHeaderBtn")
        self.btn_overrides_toggle.setCheckable(True)
        self.btn_overrides_toggle.setChecked(False)
        self.btn_overrides_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_overrides_toggle.toggled.connect(self._on_overrides_toggled)
        ovr_root.addWidget(self.btn_overrides_toggle)

        self.overrides_body = QWidget(self.overrides_section)
        ovr_lay = QVBoxLayout(self.overrides_body)
        ovr_lay.setContentsMargins(10, 4, 10, 10)
        ovr_lay.setSpacing(6)

        ovr_lay.addWidget(self._make_field_label(tr("inspector_panel.lbl_device_profile"), self.overrides_body))
        self.cb_ovr_device = FormatComboBox(self.overrides_body)
        self._populate_device_combo(self.cb_ovr_device, include_inherit=True)
        self.cb_ovr_device.currentIndexChanged.connect(self._on_single_override_changed)
        ovr_lay.addWidget(self.cb_ovr_device)

        ovr_lay.addWidget(self._make_field_label(tr("inspector_panel.lbl_output_format"), self.overrides_body))
        self.cb_ovr_format = FormatComboBox(self.overrides_body)
        self._populate_format_combo(self.cb_ovr_format, include_inherit=True)
        self.cb_ovr_format.currentIndexChanged.connect(self._on_single_override_changed)
        ovr_lay.addWidget(self.cb_ovr_format)

        ovr_lay.addWidget(self._make_field_label(tr("inspector_panel.lbl_style_preset"), self.overrides_body))
        self.cb_ovr_preset = FormatComboBox(self.overrides_body)
        self._populate_preset_combo(self.cb_ovr_preset, include_inherit=True)
        self.cb_ovr_preset.currentIndexChanged.connect(self._on_single_override_changed)
        ovr_lay.addWidget(self.cb_ovr_preset)

        self.btn_ovr_reset = QPushButton(tr("inspector_panel.btn_reset_overrides"), self.overrides_body)
        self.btn_ovr_reset.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_ovr_reset.setEnabled(False)
        self.btn_ovr_reset.clicked.connect(self._on_single_overrides_reset)
        ovr_lay.addWidget(self.btn_ovr_reset)

        self.overrides_body.setVisible(False)
        ovr_root.addWidget(self.overrides_body)
        lay.addWidget(self.overrides_section)

        lay.addStretch(1)

        # CTA внизу: Проверить в E-Ink превью
        self.btn_eink_preview = SvgTextButton(
            "eink_mode", tr("inspector_panel.btn_eink_preview"), icon_size=14, parent=page
        )
        self.btn_eink_preview.setObjectName("SecondaryButton")
        self.btn_eink_preview.setProperty("variant", "secondary")
        self.btn_eink_preview.clicked.connect(
            lambda: self._win.open_selected_book_in_eink_preview()
            if hasattr(self._win, "open_selected_book_in_eink_preview")
            else None
        )
        lay.addWidget(self.btn_eink_preview)

        self.stack.addWidget(self._wrap_scroll(page))

    # ------------------------------------------------------------------
    # Состояние 2: Массовые правки (2+ книг выбрано)
    # ------------------------------------------------------------------
    def _build_bulk_page(self) -> None:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(14, 12, 14, 14)
        lay.setSpacing(10)

        self.lbl_bulk_count = QLabel(tr("inspector_panel.bulk_selected_count", count=0), page)
        self.lbl_bulk_count.setObjectName("RowTitle")
        lay.addWidget(self.lbl_bulk_count)

        lay.addWidget(self._make_section_label(tr("inspector_panel.sec_bulk_meta"), page))

        lay.addWidget(self._make_field_label(tr("inspector_panel.lbl_author"), page))
        self.edit_bulk_author = QLineEdit(page)
        self.edit_bulk_author.textEdited.connect(self._on_bulk_author_edited)
        lay.addWidget(self.edit_bulk_author)

        lay.addWidget(self._make_field_label(tr("inspector_panel.lbl_series"), page))
        self.edit_bulk_series = QLineEdit(page)
        self.edit_bulk_series.textEdited.connect(self._on_bulk_series_edited)
        lay.addWidget(self.edit_bulk_series)

        lay.addWidget(self._make_section_label(tr("inspector_panel.sec_overrides"), page))

        lay.addWidget(self._make_field_label(tr("inspector_panel.lbl_device_profile"), page))
        self.cb_bulk_device = FormatComboBox(page)
        self._populate_device_combo(self.cb_bulk_device, include_inherit=True, include_keep=True)
        lay.addWidget(self.cb_bulk_device)

        lay.addWidget(self._make_field_label(tr("inspector_panel.lbl_output_format"), page))
        self.cb_bulk_format = FormatComboBox(page)
        self._populate_format_combo(self.cb_bulk_format, include_inherit=True, include_keep=True)
        lay.addWidget(self.cb_bulk_format)

        lay.addWidget(self._make_field_label(tr("inspector_panel.lbl_style_preset"), page))
        self.cb_bulk_preset = FormatComboBox(page)
        self._populate_preset_combo(self.cb_bulk_preset, include_inherit=True, include_keep=True)
        lay.addWidget(self.cb_bulk_preset)

        self.btn_bulk_apply = QPushButton(tr("inspector_panel.btn_bulk_apply"), page)
        self.btn_bulk_apply.setObjectName("AccentButton")
        self.btn_bulk_apply.setProperty("variant", "primary")
        self.btn_bulk_apply.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_bulk_apply.clicked.connect(self._on_bulk_apply_clicked)
        lay.addWidget(self.btn_bulk_apply)

        self.btn_bulk_reset_overrides = QPushButton(tr("inspector_panel.btn_reset_overrides"), page)
        self.btn_bulk_reset_overrides.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_bulk_reset_overrides.clicked.connect(self._on_bulk_reset_overrides_clicked)
        lay.addWidget(self.btn_bulk_reset_overrides)

        lay.addWidget(self._make_section_label(tr("inspector_panel.sec_bulk_actions"), page))

        self.btn_bulk_clean = QPushButton(tr("inspector_panel.btn_bulk_clean"), page)
        self.btn_bulk_clean.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_bulk_clean.clicked.connect(self._on_bulk_clean_clicked)
        lay.addWidget(self.btn_bulk_clean)

        self.btn_bulk_omnibus = QPushButton(tr("inspector_panel.btn_bulk_omnibus"), page)
        self.btn_bulk_omnibus.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_bulk_omnibus.clicked.connect(self._on_bulk_omnibus_clicked)
        lay.addWidget(self.btn_bulk_omnibus)

        self.btn_bulk_autonumber = QPushButton(tr("inspector_panel.btn_bulk_autonumber"), page)
        self.btn_bulk_autonumber.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_bulk_autonumber.clicked.connect(self._on_bulk_autonumber_clicked)
        lay.addWidget(self.btn_bulk_autonumber)

        lay.addStretch(1)

        self.btn_bulk_remove = QPushButton(tr("inspector_panel.btn_bulk_remove"), page)
        self.btn_bulk_remove.setObjectName("DangerBtn")
        self.btn_bulk_remove.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_bulk_remove.clicked.connect(self._on_bulk_remove_clicked)
        lay.addWidget(self.btn_bulk_remove)

        self.stack.addWidget(self._wrap_scroll(page))

    # ------------------------------------------------------------------
    # Синхронизация состояния с MainWindow и очередью
    # ------------------------------------------------------------------
    def _conv_view(self):
        views = getattr(self._win, "views", None)
        if views is None or callable(views):
            return None
        return getattr(views, "converter", None)

    def _row_ids(self, rows: Sequence[int]) -> list[str]:
        conv_view = self._conv_view()
        table = conv_view.table if conv_view is not None else None
        files_data = getattr(self._win, "files_data", None)
        if table is None or not isinstance(files_data, dict) or not hasattr(table, "rowCount"):
            return []
        ids: list[str] = []
        for r in rows:
            if 0 <= r < table.rowCount():
                it0 = table.item(r, 0)
                if it0 is not None:
                    iid = it0.data(Qt.ItemDataRole.UserRole)
                    if iid is not None and iid in files_data:
                        ids.append(iid)
        return ids

    def relayout_cover_buttons(self) -> None:
        """Переупаковывает видимые кнопки действий с обложкой в 2 колонки без пустых «дыр»."""
        grid = getattr(self, "_cover_btn_grid", None)
        buttons = getattr(self, "_cover_buttons", ())
        if grid is None or not buttons:
            return
        for btn in buttons:
            grid.removeWidget(btn)

        visible = [btn for btn in buttons if not btn.isHidden()]
        if not visible:
            return

        if len(visible) == 4:
            grid.addWidget(self.btn_replace_cover, 0, 0)
            grid.addWidget(self.btn_reset_cover, 0, 1)
            grid.addWidget(self.btn_cover_studio, 1, 0)
            grid.addWidget(self.btn_lookup_online, 1, 1)
        elif visible == [self.btn_replace_cover, self.btn_reset_cover, self.btn_lookup_online]:
            # Базовый режим с изменённой обложкой: верхний ряд стабилен, «Сбросить» во всю ширину ниже
            grid.addWidget(self.btn_replace_cover, 0, 0)
            grid.addWidget(self.btn_lookup_online, 0, 1)
            grid.addWidget(self.btn_reset_cover, 1, 0, 1, 2)
        else:
            for idx, btn in enumerate(visible):
                row = idx // 2
                col = idx % 2
                is_last_odd = (idx == len(visible) - 1) and (len(visible) % 2 == 1)
                if is_last_odd:
                    grid.addWidget(btn, row, 0, 1, 2)
                else:
                    grid.addWidget(btn, row, col)

    def _update_overrides_header(self, has_ovr: bool) -> None:
        arrow = "▾" if self.overrides_body.isVisible() else "▸"
        base = tr("inspector_panel.sec_overrides")
        suffix = f"  •  {tr('inspector_panel.ovr_active_badge')}" if has_ovr else ""
        self.btn_overrides_toggle.setText(f"{arrow}  {base}{suffix}")

    def sync_batch_settings(self) -> None:
        """Синхронизирует State 0 (Параметры пакета) и списки пресетов с app_settings."""
        raw_settings = getattr(self._win, "app_settings", None)
        settings = raw_settings if isinstance(raw_settings, dict) else {}
        basic = is_basic_ui_mode(settings)
        self._syncing = True
        try:
            # Обновляем списки пресетов во всех 3 состояниях
            self._populate_preset_combo(self.cb_batch_preset)
            self._populate_preset_combo(self.cb_ovr_preset, include_inherit=True)
            self._populate_preset_combo(self.cb_bulk_preset, include_inherit=True, include_keep=True)

            prof = str(settings.get("device_profile", "custom") or "custom").strip().lower()
            self._select_combo_data(self.cb_batch_device, prof if prof in DEVICE_PROFILES else "custom")

            active_preset = str(settings.get("active_user_preset", "") or "").strip()
            self._select_combo_data(self.cb_batch_preset, active_preset if active_preset else "")

            out_fmt = str(settings.get("output_format", DEFAULT_OUTPUT_FORMAT) or DEFAULT_OUTPUT_FORMAT).strip().lower()
            self._select_combo_data(self.cb_batch_format, out_fmt)

            save_mode = "custom" if str(settings.get("save_mode", "source")).strip().lower() == "custom" else "source"
            self._select_combo_data(self.cb_batch_save_mode, save_mode)
            custom_dir = str(settings.get("custom_output_dir", "") or "").strip()
            if save_mode == "custom":
                self.lbl_batch_output_dir.setText(custom_dir or tr("inspector_panel.output_dir_not_set"))
                self.lbl_batch_output_dir.setToolTip(custom_dir)
                self.btn_batch_browse_dir.setVisible(True)
            else:
                self.lbl_batch_output_dir.setText(tr("inspector_panel.output_dir_source_hint"))
                self.lbl_batch_output_dir.setToolTip("")
                self.btn_batch_browse_dir.setVisible(False)

            fn_mode = str(settings.get("filename_mode", "default") or "default").strip().lower()
            if fn_mode == "keep":
                fn_label = tr("settings.opt_fn_keep")
            elif fn_mode == "custom":
                fn_label = tr("settings.opt_fn_custom")
            else:
                fn_label = tr("settings.opt_fn_default")
            self.lbl_batch_filename_summary.setText(tr("inspector_panel.filename_summary", mode=fn_label))

            self.chk_batch_email_auto.setChecked(str(settings.get("email_auto_send", "false")).lower() == "true")
            self.chk_batch_skip_existing.setChecked(str(settings.get("skip_existing", "false")).lower() == "true")

            # Счётчик готовых книг
            raw_files_data = getattr(self._win, "files_data", None)
            files_data = raw_files_data if isinstance(raw_files_data, dict) else {}
            completed = sum(1 for d in files_data.values() if isinstance(d, dict) and d.get("status") == "ok")
            if completed > 0:
                self.btn_batch_clear_completed.setText(
                    tr("inspector_panel.btn_clear_completed_count", count=completed)
                )
                self.btn_batch_clear_completed.setEnabled(True)
            else:
                self.btn_batch_clear_completed.setText(tr("inspector_panel.btn_clear_completed"))
                self.btn_batch_clear_completed.setEnabled(False)

            # Базовый режим скрывает расширенные инструменты
            self.overrides_section.setVisible(not basic)
            self.btn_bulk_clean.setVisible(not basic)
            self.btn_bulk_omnibus.setVisible(not basic)
            self.relayout_cover_buttons()
        finally:
            self._syncing = False

    def sync_selection(self, rows: Sequence[int]) -> None:
        """Переключает стек инспектора (0 / 1 / 2+) и заполняет поля выбранных книг."""
        self._active_rows = list(rows or [])
        item_ids = self._row_ids(self._active_rows)
        cnt = len(item_ids)

        if cnt == 0:
            self._current_item_id = None
            self.stack.setCurrentIndex(self.STATE_BATCH)
            self.lbl_header_title.setText(tr("inspector_panel.batch_title"))
            self.lbl_header_subtitle.setText(tr("inspector_panel.batch_subtitle"))
            self.sync_batch_settings()
            return

        if cnt == 1:
            item_id = item_ids[0]
            self._current_item_id = item_id
            data = self._win.files_data.get(item_id)
            self.stack.setCurrentIndex(self.STATE_SINGLE)
            self.lbl_header_title.setText(tr("inspector_panel.single_title"))
            self.lbl_header_subtitle.setText(tr("inspector_panel.single_subtitle"))
            if data is not None:
                self._populate_single_fields(data)
            return

        self._current_item_id = None
        self.stack.setCurrentIndex(self.STATE_BULK)
        self.lbl_header_title.setText(tr("inspector_panel.bulk_title"))
        self.lbl_header_subtitle.setText(tr("inspector_panel.bulk_selected_count", count=cnt))
        self._populate_bulk_fields(item_ids)

    def _populate_single_fields(self, data: dict) -> None:
        meta = data.get("meta") or {}
        ovr = normalize_book_overrides(data.get("overrides"))
        has_ovr = has_book_overrides(data)
        self._syncing = True
        try:
            self.edit_single_title.setText(str(meta.get("title") or ""))
            self.edit_single_author.setText(format_author_display(meta))
            self.edit_single_series.setText(str(meta.get("series") or ""))
            self.edit_single_num.setText(str(meta.get("num") or ""))

            lang_val = str(meta.get("lang") or "").strip().lower()
            l_idx = self.cb_single_lang.findData(lang_val)
            if l_idx >= 0:
                self.cb_single_lang.setCurrentIndex(l_idx)
            else:
                self.cb_single_lang.setEditText(lang_val)

            anno_val = str(meta.get("annotation") or "")
            if self.edit_single_annotation.toPlainText() != anno_val:
                self.edit_single_annotation.setPlainText(anno_val)

            self._populate_preset_combo(self.cb_ovr_preset, include_inherit=True)
            self._select_combo_data(self.cb_ovr_device, ovr["device_profile"])
            self._select_combo_data(self.cb_ovr_format, ovr["output_format"])
            self._select_combo_data(self.cb_ovr_preset, ovr["style_preset"])
            self.btn_ovr_reset.setEnabled(has_ovr)

            should_expand = self._overrides_expanded or has_ovr
            self.btn_overrides_toggle.setChecked(should_expand)
            self.overrides_body.setVisible(should_expand)
            self._update_overrides_header(has_ovr)
            self.relayout_cover_buttons()
        finally:
            self._syncing = False

    def _populate_bulk_fields(self, item_ids: Sequence[str]) -> None:
        items = [self._win.files_data[iid] for iid in item_ids if iid in self._win.files_data]
        self._syncing = True
        self._bulk_author_dirty = False
        self._bulk_series_dirty = False
        try:
            self.lbl_bulk_count.setText(tr("inspector_panel.bulk_selected_count", count=len(items)))

            authors = {format_author_display(d.get("meta") or {}) for d in items}
            series_set = {str((d.get("meta") or {}).get("series") or "").strip() for d in items}

            if len(authors) == 1:
                self.edit_bulk_author.setText(next(iter(authors)))
                self.edit_bulk_author.setPlaceholderText("")
            else:
                self.edit_bulk_author.setText("")
                self.edit_bulk_author.setPlaceholderText(tr("inspector_panel.bulk_mixed_placeholder"))

            if len(series_set) == 1:
                self.edit_bulk_series.setText(next(iter(series_set)))
                self.edit_bulk_series.setPlaceholderText("")
            else:
                self.edit_bulk_series.setText("")
                self.edit_bulk_series.setPlaceholderText(tr("inspector_panel.bulk_mixed_placeholder"))

            self._populate_preset_combo(self.cb_bulk_preset, include_inherit=True, include_keep=True)
            self._select_combo_data(self.cb_bulk_device, _BULK_KEEP_SENTINEL)
            self._select_combo_data(self.cb_bulk_format, _BULK_KEEP_SENTINEL)
            self._select_combo_data(self.cb_bulk_preset, _BULK_KEEP_SENTINEL)

            any_ovr = any(has_book_overrides(d) for d in items)
            self.btn_bulk_reset_overrides.setEnabled(any_ovr)
        finally:
            self._syncing = False

    # ------------------------------------------------------------------
    # Обработчики State 0 (Batch)
    # ------------------------------------------------------------------
    def _on_batch_device_changed(self, idx: int) -> None:
        if self._syncing or idx < 0:
            return
        val = self.cb_batch_device.itemData(idx)
        if val and hasattr(self._win, "on_device_profile_changed"):
            self._win.on_device_profile_changed(val)
            self.sync_batch_settings()

    def _on_batch_preset_activated(self, idx: int) -> None:
        if self._syncing or idx < 0:
            return
        val = self.cb_batch_preset.itemData(idx)
        if hasattr(self._win, "on_quick_preset_selected"):
            self._win.on_quick_preset_selected(val or "")
            self.sync_batch_settings()

    def _on_batch_format_changed(self, idx: int) -> None:
        if self._syncing or idx < 0:
            return
        val = self.cb_batch_format.itemData(idx)
        if val and hasattr(self._win, "on_format_changed"):
            self._win.on_format_changed(val)
            self.sync_batch_settings()

    def _on_batch_save_mode_changed(self, idx: int) -> None:
        if self._syncing or idx < 0:
            return
        val = self.cb_batch_save_mode.itemData(idx)
        if val and hasattr(self._win, "on_save_mode_changed"):
            self._win.on_save_mode_changed(val)
            self.sync_batch_settings()

    def _on_batch_browse_dir(self) -> None:
        if hasattr(self._win, "choose_custom_output_dir"):
            self._win.choose_custom_output_dir()
            self.sync_batch_settings()

    def _on_open_template_settings(self) -> None:
        from ui.pages import PAGE_SETTINGS_INDEX

        if hasattr(self._win, "select_settings_category"):
            self._win.select_settings_category("format")
        if hasattr(self._win, "switch_page"):
            self._win.switch_page(PAGE_SETTINGS_INDEX)

    def _on_batch_email_auto_toggled(self, checked: bool) -> None:
        if self._syncing:
            return
        self._win.app_settings["email_auto_send"] = "true" if checked else "false"
        chk_settings = getattr(self._win, "chk_email_auto", None)
        if chk_settings is not None:
            chk_settings.blockSignals(True)
            chk_settings.setChecked(checked)
            chk_settings.blockSignals(False)
        if hasattr(self._win, "save_app_settings"):
            self._win.save_app_settings()
        if hasattr(self._win, "update_convert_button_text"):
            self._win.update_convert_button_text()

    def _on_batch_skip_existing_toggled(self, checked: bool) -> None:
        if self._syncing:
            return
        conv_view = self._conv_view()
        chk_bar = conv_view.chk_skip_existing if conv_view is not None else None
        if chk_bar is not None and chk_bar.isChecked() != checked:
            chk_bar.setChecked(checked)
        elif hasattr(self._win, "on_skip_existing_toggled"):
            self._win.on_skip_existing_toggled(checked)

    # ------------------------------------------------------------------
    # Обработчики State 1 (Single Book)
    # ------------------------------------------------------------------
    def _on_cover_image_dropped(self, img_path: str) -> None:
        if not self._current_item_id:
            return
        if hasattr(self._win, "apply_cover_file_to_item"):
            self._win.apply_cover_file_to_item(self._current_item_id, img_path)

    def _commit_single_meta(self) -> None:
        if self._syncing or not self._current_item_id:
            return
        if self.stack.currentIndex() != self.STATE_SINGLE:
            return
        item_id = self._current_item_id
        data = self._win.files_data.get(item_id)
        if not data:
            return
        meta = data.get("meta") or {}
        first, mid, last = parse_author_display(self.edit_single_author.text())
        lang_text = (self.cb_single_lang.currentData() or self.cb_single_lang.currentText() or "").strip().lower()
        updates = {
            "title": self.edit_single_title.text().strip(),
            "first": first,
            "mid": mid,
            "last": last,
            "series": self.edit_single_series.text().strip(),
            "num": self.edit_single_num.text().strip(),
            "lang": lang_text,
            "annotation": self.edit_single_annotation.toPlainText().strip(),
        }
        changed = {k: v for k, v in updates.items() if str(meta.get(k) or "") != v}
        if changed and hasattr(self._win, "apply_inspector_meta_edit"):
            self._win.apply_inspector_meta_edit(item_id, changed)

    def _on_overrides_toggled(self, checked: bool) -> None:
        if not self._syncing:
            self._overrides_expanded = bool(checked)
        self.overrides_body.setVisible(bool(checked))
        data = self._win.files_data.get(self._current_item_id) if self._current_item_id else None
        self._update_overrides_header(has_book_overrides(data))

    def _on_single_override_changed(self, _idx: int) -> None:
        if self._syncing or not self._current_item_id:
            return
        ovr_updates = {
            "device_profile": self.cb_ovr_device.currentData(),
            "output_format": self.cb_ovr_format.currentData(),
            "style_preset": self.cb_ovr_preset.currentData(),
        }
        if hasattr(self._win, "apply_inspector_overrides"):
            self._win.apply_inspector_overrides([self._current_item_id], ovr_updates)

    def _on_single_overrides_reset(self) -> None:
        if self._syncing or not self._current_item_id:
            return
        if hasattr(self._win, "apply_inspector_overrides"):
            self._win.apply_inspector_overrides(
                [self._current_item_id],
                {"device_profile": None, "output_format": None, "style_preset": None},
            )

    # ------------------------------------------------------------------
    # Обработчики State 2 (Bulk Edit)
    # ------------------------------------------------------------------
    def _on_bulk_author_edited(self, _text: str) -> None:
        if not self._syncing:
            self._bulk_author_dirty = True

    def _on_bulk_series_edited(self, _text: str) -> None:
        if not self._syncing:
            self._bulk_series_dirty = True

    def _on_bulk_apply_clicked(self) -> None:
        item_ids = self._row_ids(self._active_rows)
        if not item_ids:
            return
        meta_updates: dict[str, str] = {}
        if self._bulk_author_dirty:
            first, mid, last = parse_author_display(self.edit_bulk_author.text())
            meta_updates["first"] = first
            meta_updates["mid"] = mid
            meta_updates["last"] = last
        if self._bulk_series_dirty:
            meta_updates["series"] = self.edit_bulk_series.text().strip()

        ovr_updates: dict[str, str | None] = {}
        for key, cb in (
            ("device_profile", self.cb_bulk_device),
            ("output_format", self.cb_bulk_format),
            ("style_preset", self.cb_bulk_preset),
        ):
            val = cb.currentData()
            if val != _BULK_KEEP_SENTINEL:
                ovr_updates[key] = val

        if (meta_updates or ovr_updates) and hasattr(self._win, "apply_bulk_inspector_updates"):
            self._win.apply_bulk_inspector_updates(item_ids, meta_updates, ovr_updates)

    def _on_bulk_reset_overrides_clicked(self) -> None:
        item_ids = self._row_ids(self._active_rows)
        if item_ids and hasattr(self._win, "apply_inspector_overrides"):
            self._win.apply_inspector_overrides(
                item_ids,
                {"device_profile": None, "output_format": None, "style_preset": None},
            )

    def _on_bulk_clean_clicked(self) -> None:
        if self._active_rows and hasattr(self._win, "clean_books_rows"):
            self._win.clean_books_rows(list(self._active_rows), mode="review")

    def _on_bulk_omnibus_clicked(self) -> None:
        if len(self._active_rows) >= 2 and hasattr(self._win, "merge_omnibus_rows"):
            self._win.merge_omnibus_rows(list(self._active_rows))

    def _on_bulk_autonumber_clicked(self) -> None:
        if self._active_rows and hasattr(self._win, "autonumber_series_rows"):
            self._win.autonumber_series_rows(list(self._active_rows))

    def _on_bulk_remove_clicked(self) -> None:
        if self._active_rows and hasattr(self._win, "remove_book_rows"):
            self._win.remove_book_rows(list(self._active_rows))
