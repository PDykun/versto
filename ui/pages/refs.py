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
    QListWidget,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTextBrowser,
    QTextEdit,
    QTreeWidget,
    QVBoxLayout,
    QWidget,
)

if TYPE_CHECKING:
    from ui.dialogs.common import ItemViewCheckboxProxyStyle
    from ui.pages.css_page import FontDropZone, VignettesToggleCheckBox
    from ui.pages.library_page import LibraryInspectorPanel, StarRatingWidget
    from ui.pages.reader_page import ReaderBookTableWidget, ReaderFolderTreeWidget
    from ui.svg_icons import SvgIconButton, SvgIconLabel, SvgTextButton
    from ui.theme import (
        AdaptiveProfileInfoLabel,
        BadgeButton,
        ColorPickerWidget,
        FormatComboBox,
        PillSelector,
        RoundedRowDelegate,
    )
    from ui.widgets import FormatBadgesStrip
    from ui.widgets.converter_inspector import ConverterInspectorPanel, InspectorCoverDropLabel
    from ui.widgets.converter_queue_cards import (
        ConverterQueueCardDelegate,
        ConverterQueueCardsView,
        ConverterQueueModel,
    )
    from ui.widgets.device_preview_frame import ReaderDeviceFrameWidget
    from ui.widgets.real_preview_widget import RealBookPreviewWidget
    from ui.widgets.style_preset_cards import (
        AccordionSectionWidget,
        CssSyntaxHighlighter,
        PageMarginDiagramWidget,
        ToggleSwitchRow,
        VisualPresetGrid,
    )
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
class CssPageRefs:
    """Ссылки на виджеты вкладки «Стили» (левая колонка пресетов, центральный редактор и контейнер сцены)."""

    styles_preview_splitter: QSplitter
    styles_editor_pane: QSplitter
    styles_left_pane: QFrame
    styles_center_pane: QFrame
    page_preview: QWidget
    btn_new_style_preset: QPushButton
    styles_preset_cards_layout: QVBoxLayout
    preview_mode_selector: PillSelector
    preview_book_combo: FormatComboBox
    styles_center_tabs: PillSelector
    styles_center_stack: QStackedWidget
    styles_scroll_area: QScrollArea
    btn_reset_css: QPushButton
    btn_save_css: QPushButton
    font_para_cb: QComboBox
    font_drop_cb: QComboBox
    font_title_cb: QComboBox
    font_author_cb: QComboBox
    base_font_size_cb: QComboBox
    pdf_frame_cb: QComboBox
    page_margin_top_cb: QComboBox
    page_margin_bottom_cb: QComboBox
    page_margin_left_cb: QComboBox
    page_margin_right_cb: QComboBox
    chapter_style_grid: VisualPresetGrid
    dropcap_style_grid: VisualPresetGrid
    line_height_slider: QSlider
    lbl_line_height_val: QLabel
    page_margin_diagram: PageMarginDiagramWidget
    chk_basic_justify: ToggleSwitchRow
    chk_basic_indent: ToggleSwitchRow
    chk_basic_hyphens: ToggleSwitchRow
    css_basic_studio_hint_card: QFrame
    btn_css_switch_studio: QPushButton
    styles_accordion_sections: dict[str, AccordionSectionWidget]
    css_headings_card: QFrame
    css_body_card: QFrame
    css_vignettes_card: QFrame
    css_extra_card: QFrame
    css_images_card: QFrame
    css_fonts_card: QFrame
    css_code_card: QFrame
    h1_sz_cb: QComboBox
    h1_cl_cb: ColorPickerWidget
    h1_al_cb: QComboBox
    auth_sz_cb: QComboBox
    auth_cl_cb: ColorPickerWidget
    auth_al_cb: QComboBox
    auth_style_cb: QComboBox
    header_vars: dict[str, dict[str, QComboBox | ColorPickerWidget]]
    p_align_cb: QComboBox
    text_indent_cb: QComboBox
    sub_align_cb: QComboBox
    drop_color_cb: ColorPickerWidget
    drop_size_cb: QComboBox
    p_margin_top_cb: QComboBox
    p_margin_bottom_cb: QComboBox
    p_margin_left_cb: QComboBox
    p_margin_right_cb: QComboBox
    anno_size_cb: QComboBox
    anno_color_cb: ColorPickerWidget
    anno_align_cb: QComboBox
    anno_style_cb: QComboBox
    epi_size_cb: QComboBox
    epi_color_cb: ColorPickerWidget
    epi_align_cb: QComboBox
    epi_style_cb: QComboBox
    poem_size_cb: QComboBox
    poem_color_cb: ColorPickerWidget
    poem_align_cb: QComboBox
    poem_style_cb: QComboBox
    note_size_cb: QComboBox
    note_color_cb: ColorPickerWidget
    note_bg_cb: QComboBox
    note_border_cb: QComboBox
    note_style_cb: QComboBox
    img_align_cb: QComboBox
    img_width_cb: QComboBox
    img_cap_sz_cb: QComboBox
    img_cap_cl_cb: ColorPickerWidget
    img_cap_st_cb: QComboBox
    grayscale_cb: QComboBox
    fit_to_screen_cb: QComboBox
    cover_resize_cb: QComboBox
    image_color_profile_cb: QComboBox
    vignette_card_grid: VisualPresetGrid
    vignettes_enabled_cb: VignettesToggleCheckBox
    vignettes_pack_cb: QComboBox
    btn_add_vignettes: QPushButton
    btn_open_vignettes_dir: QPushButton
    btn_toggle_vignette_slots: QPushButton
    vignette_slots_container: QWidget
    vignette_slot_combos: dict[str, QComboBox]
    font_drop_zone: FontDropZone
    lbl_fonts_drop_hint: QLabel
    btn_add_fonts: QPushButton
    btn_open_fonts_dir: QPushButton
    chk_custom_css_enabled: QCheckBox
    lbl_css_validation_badge: QLabel
    custom_css_edit: QTextEdit
    custom_css_highlighter: CssSyntaxHighlighter
    btn_toggle_css_code: QPushButton
    btn_copy_css: QPushButton
    css_preview_text: QTextEdit
    generated_css_highlighter: CssSyntaxHighlighter


@dataclass(slots=True)
class LibraryPageRefs:
    """Ссылки на виджеты вкладки «Библиотека» (INPX/7z, сетевые/папки, пустое состояние и инспектор)."""

    lib_source_rail: QFrame
    lib_rail_title_lbl: QLabel
    lib_rail_toggle_btn: SvgIconButton
    lib_rail_sources_layout: QVBoxLayout
    lib_rail_add_btn: SvgTextButton
    lib_rail_io_btn: SvgTextButton
    lib_source_stack: QStackedWidget
    lib_empty_add_btn: QPushButton
    lib_empty_import_btn: QPushButton
    lib_source_combo: FormatComboBox
    lib_banner_add_btn: SvgIconButton
    lib_banner_io_btn: SvgIconButton
    btn_lib_reindex: QPushButton
    btn_lib_lan_opds: SvgIconButton
    btn_lib_edit_inpx: SvgIconButton
    btn_lib_delete_inpx: SvgIconButton
    lbl_lib_status: QLabel
    lbl_lib_source_title: QLabel
    lib_inpx_path_edit: QLineEdit
    lib_main_splitter: QSplitter
    lib_left_panel: QWidget
    lib_mode_selector: PillSelector
    lib_left_stack: QStackedWidget
    lib_left_filter_edit: QLineEdit
    lib_entity_list: QListWidget
    lib_adv_title_edit: QLineEdit
    lib_adv_author_edit: QLineEdit
    lib_adv_series_edit: QLineEdit
    lib_adv_genre_edit: QLineEdit
    btn_lib_adv_search: QPushButton
    btn_lib_adv_clear: QPushButton
    lbl_lib_search_hint: QLabel
    btn_lib_filters: BadgeButton
    lbl_lib_results_info: QLabel
    lib_filters_popover: QFrame
    btn_lib_filters_reset: QPushButton
    lib_lang_combo: FormatComboBox
    lib_status_filter_combo: FormatComboBox
    lbl_lib_shelf_filter: QLabel
    lib_shelf_filter_combo: FormatComboBox
    chk_lib_hide_deleted: QCheckBox
    lib_action_bar: QFrame
    lbl_lib_sel_count: QLabel
    btn_lib_send_to_reader: BadgeButton
    btn_lib_add_to_converter: BadgeButton
    btn_lib_clear_checks: BadgeButton
    lib_alpha_container: QWidget
    lib_alpha_buttons: dict[str, QPushButton]
    lib_book_tree: QTreeWidget
    lib_book_tree_style: ItemViewCheckboxProxyStyle
    lib_tracker_bar: QWidget
    lib_tracker_status_combo: FormatComboBox
    lib_tracker_rating: StarRatingWidget
    btn_lib_tracker_shelves: BadgeButton
    lib_tracker_note_edit: QLineEdit
    lib_book_details: QTextBrowser
    lib_book_cover: QLabel
    lib_inspector_panel: LibraryInspectorPanel
    lib_details_frame: LibraryInspectorPanel
    online_lib_source_combo: FormatComboBox
    online_lib_banner_add_btn: SvgIconButton
    online_lib_banner_io_btn: SvgIconButton
    online_lib_sync_btn: QPushButton
    online_lib_folder_btn: SvgIconButton
    online_lib_lan_opds_btn: SvgIconButton
    online_lib_edit_btn: SvgIconButton
    online_lib_delete_btn: SvgIconButton
    online_lib_status_lbl: QLabel
    online_lib_progress_bar: QProgressBar
    online_lib_cancel_btn: QPushButton
    online_lib_title_lbl: QLabel
    online_lib_search_edit: QLineEdit
    online_lib_status_filter: FormatComboBox
    online_lib_reading_filter: FormatComboBox
    online_lib_shelf_filter: FormatComboBox
    online_lib_download_all_btn: SvgIconButton
    online_lib_select_undownloaded_btn: SvgIconButton
    online_lib_export_html_btn: SvgIconButton
    online_lib_count_lbl: QLabel
    online_lib_action_bar: QFrame
    lbl_online_sel_count: QLabel
    online_lib_send_reader_btn: BadgeButton
    online_lib_add_conv_btn: BadgeButton
    online_lib_download_sel_btn: BadgeButton
    online_lib_delete_books_btn: BadgeButton
    online_lib_clear_checks_btn: BadgeButton
    online_lib_tree: QTreeWidget
    online_lib_tree_style: ItemViewCheckboxProxyStyle
    online_lib_tracker_bar: QWidget
    online_lib_tracker_status_combo: FormatComboBox
    online_lib_tracker_rating: StarRatingWidget
    online_lib_tracker_shelves_btn: BadgeButton
    online_lib_tracker_note_edit: QLineEdit
    online_lib_book_details: QTextBrowser
    online_lib_formats_strip: FormatBadgesStrip
    online_lib_book_cover: QLabel
    online_lib_inspector_panel: LibraryInspectorPanel
    online_lib_details_frame: LibraryInspectorPanel


@dataclass(slots=True)
class WindowViews:
    """Корневой контейнер типизированных ссылок на виджеты страниц главного окна."""

    about: AboutPageRefs | None = None
    converter: ConverterPageRefs | None = None
    css: CssPageRefs | None = None
    library: LibraryPageRefs | None = None
    preview: PreviewPageRefs | None = None
    reader: ReaderPageRefs | None = None


__all__ = [
    "AboutPageRefs",
    "ConverterPageRefs",
    "CssPageRefs",
    "LibraryPageRefs",
    "PreviewPageRefs",
    "ReaderPageRefs",
    "WindowViews",
]
