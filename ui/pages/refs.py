"""Типизированные View-объекты (Refs) страниц главного окна Versto."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QSlider,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QWidget,
)

if TYPE_CHECKING:
    from ui.pages.reader_page import ReaderBookTableWidget, ReaderFolderTreeWidget
    from ui.svg_icons import SvgIconButton, SvgIconLabel
    from ui.theme import (
        AdaptiveProfileInfoLabel,
        BadgeButton,
        FormatComboBox,
        PillSelector,
        RoundedRowDelegate,
    )
    from ui.widgets.converter_inspector import ConverterInspectorPanel, InspectorCoverDropLabel
    from ui.widgets.converter_queue_cards import (
        ConverterQueueCardDelegate,
        ConverterQueueCardsView,
        ConverterQueueModel,
    )
    from ui.widgets.device_preview_frame import ReaderDeviceFrameWidget
    from ui.widgets.real_preview_widget import RealBookPreviewWidget
    from ui.widgets.table_delegates import CheckableHeaderView


@dataclass(slots=True)
class AboutPageRefs:
    """Ссылки на виджеты страницы «О программе», управляемые контроллерами и тестами."""

    lbl_app_version: QLabel
    btn_check_updates: QPushButton
    lbl_third_party_ver: QLabel
    btn_manage_fbc: QPushButton


@dataclass(slots=True)
class ConverterPageRefs:
    """Ссылки на виджеты главной вкладки «Конвертер»."""

    btn_add_url: SvgIconButton
    btn_clear: SvgIconButton
    lbl_banner_profile_info: AdaptiveProfileInfoLabel
    banner_basic_spacer: QWidget
    converter_preset_combo: FormatComboBox
    format_combo: FormatComboBox
    btn_convert: BadgeButton
    btn_sync_device: BadgeButton
    btn_lan_server: SvgIconButton
    converter_mismatch_bar: QFrame
    lbl_converter_mismatch: QLabel
    btn_converter_mismatch_switch: QPushButton
    search_edit: QLineEdit
    status_filter_combo: FormatComboBox
    chk_skip_existing: QCheckBox
    btn_remove_duplicates: BadgeButton
    lbl_filter_count: QLabel
    converter_view_switch: PillSelector
    btn_undo: SvgIconButton
    btn_redo: SvgIconButton
    selection_action_bar: QFrame
    lbl_sel_count: QLabel
    btn_sel_edit: BadgeButton
    btn_sel_inspect: BadgeButton
    btn_sel_ai: QPushButton
    btn_sel_omnibus: BadgeButton
    btn_sel_more: SvgIconButton
    btn_sel_remove: SvgIconButton
    converter_queue_stack: QStackedWidget
    converter_cards_view: ConverterQueueCardsView
    converter_cards_model: ConverterQueueModel
    converter_cards_delegate: ConverterQueueCardDelegate
    table: QTableWidget
    table_row_delegate: RoundedRowDelegate
    table_header: CheckableHeaderView
    table_empty_overlay: QFrame
    table_empty_icon: SvgIconLabel
    converter_inspector: ConverterInspectorPanel
    converter_cover_panel: ConverterInspectorPanel
    cover_preview_lbl: InspectorCoverDropLabel
    cover_info_label: QLabel
    btn_replace_cover: QPushButton
    btn_reset_cover: QPushButton
    btn_lookup_online: QPushButton
    btn_cover_studio: QPushButton


@dataclass(slots=True)
class PreviewPageRefs:
    """Ссылки на виджеты E-Ink сцены предпросмотра вкладки «Стили»."""

    btn_toggle_styles_left: SvgIconButton
    lbl_preview_active_device: QLabel
    preview_display_mode_selector: PillSelector
    btn_preview_inspect: SvgIconButton
    btn_preview_real_render: SvgIconButton
    btn_preview_more: SvgIconButton
    btn_preview_simulate_eink: QPushButton
    btn_preview_fullscreen: QPushButton
    btn_styles_convert: BadgeButton
    preview_stage_stack: QStackedWidget
    preview_browser: QWidget
    preview_is_webengine: bool
    real_preview_widget: RealBookPreviewWidget
    reader_device_frame: ReaderDeviceFrameWidget
    preview_anchors_bar: QWidget
    preview_anchor_buttons: dict[str, SvgIconButton]
    preview_real_nav_bar: QWidget
    btn_real_prev_page: SvgIconButton
    lbl_real_page_counter: QLabel
    btn_real_next_page: SvgIconButton
    lbl_preview_source: QLabel
    preview_scale_box: QWidget
    preview_font_scale_slider: QSlider
    lbl_preview_font_scale_val: QLabel


@dataclass(slots=True)
class ReaderPageRefs:
    """Ссылки на виджеты вкладки «Ридер»."""

    lbl_reader_title: QLabel
    reader_device_combo: QComboBox
    lbl_reader_storage: QLabel
    reader_storage_bar: QProgressBar
    lbl_reader_profile_info: QLabel
    reader_preset_combo: FormatComboBox
    lbl_reader_scope: QLabel
    reader_scope_combo: QComboBox
    btn_reader_refresh: QPushButton
    btn_reader_pull_sync: QPushButton
    btn_reader_reload_ui: QPushButton
    btn_reader_cancel: QPushButton
    reader_mismatch_bar: QFrame
    lbl_reader_mismatch: QLabel
    btn_reader_mismatch_switch: QPushButton
    reader_splitter: QSplitter
    btn_reader_new_folder: SvgIconButton
    reader_folder_tree: ReaderFolderTreeWidget
    chk_reader_subfolders: QCheckBox
    reader_search_edit: QLineEdit
    btn_reader_upload: SvgIconButton
    btn_reader_download: SvgIconButton
    btn_reader_restore: SvgIconButton
    btn_reader_delete: BadgeButton
    chk_reader_highlight: QCheckBox
    chk_reader_delete_sidecars: QCheckBox
    reader_table: ReaderBookTableWidget
    reader_table_row_delegate: RoundedRowDelegate
    lbl_reader_status: QLabel


@dataclass(slots=True)
class WindowViews:
    """Корневой контейнер типизированных ссылок на виджеты страниц главного окна."""

    about: AboutPageRefs | None = None
    converter: ConverterPageRefs | None = None
    preview: PreviewPageRefs | None = None
    reader: ReaderPageRefs | None = None


__all__ = [
    "AboutPageRefs",
    "ConverterPageRefs",
    "PreviewPageRefs",
    "ReaderPageRefs",
    "WindowViews",
]
