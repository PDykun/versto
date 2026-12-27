"""Типизированные View-объекты (Refs) страниц главного окна Versto."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMenu,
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
        BadgeButton,
        ColorPickerWidget,
        CountBadge,
        FilenameTemplateBuilder,
        FormatComboBox,
        NavTabButton,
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
    converter_splitter: QSplitter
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
    smart_shelf_source_combo: FormatComboBox
    smart_shelf_banner_add_btn: SvgIconButton
    smart_shelf_banner_io_btn: SvgIconButton
    smart_shelf_refresh_btn: QPushButton
    smart_shelf_edit_btn: SvgIconButton
    smart_shelf_manage_btn: SvgIconButton
    smart_shelf_status_lbl: QLabel
    smart_shelf_search_edit: QLineEdit
    smart_shelf_count_lbl: QLabel
    smart_shelf_action_bar: QFrame
    lbl_smart_sel_count: QLabel
    smart_shelf_send_reader_btn: BadgeButton
    smart_shelf_add_conv_btn: BadgeButton
    smart_shelf_clear_checks_btn: BadgeButton
    smart_shelf_tree: QTreeWidget
    smart_shelf_tree_style: ItemViewCheckboxProxyStyle


@dataclass(slots=True)
class SettingsPageRefs:
    """Ссылки на виджеты страницы «Настройки» (все категории и реестр фильтрации)."""

    settings_search_edit: QLineEdit
    settings_cat_buttons: dict[str, NavTabButton]
    btn_settings_switch_studio: QPushButton
    settings_scroll: QScrollArea
    lbl_settings_search_empty: QLabel
    settings_cards: list[dict[str, Any]]
    settings_rows: list[dict[str, Any]]
    settings_sub_conditions: list[tuple[QWidget, Callable[[], bool]]]
    # Основные (general.py)
    ui_mode_selector: PillSelector
    theme_selector: PillSelector
    lang_selector: PillSelector
    btn_run_setup_wizard: QPushButton
    user_preset_combo: FormatComboBox
    btn_preset_apply: QPushButton
    btn_preset_save: QPushButton
    preset_more_menu: QMenu
    btn_preset_delete: QAction | None
    btn_preset_restore: QAction | None
    btn_preset_export: QAction | None
    btn_preset_import: QAction | None
    btn_preset_more: QPushButton
    save_mode_selector: PillSelector
    lbl_custom_dir: QLabel
    btn_choose_dir: QPushButton
    # Профиль, формат и текст (format_text.py)
    device_profile_combo: FormatComboBox
    format_selector: PillSelector
    screen_w_edit: QLineEdit
    screen_h_edit: QLineEdit
    screen_dpi_edit: QLineEdit
    filename_mode_selector: PillSelector
    filename_builder: FilenameTemplateBuilder
    fn_translit_selector: PillSelector
    azw3_comp_selector: PillSelector
    azw3_apnx_selector: PillSelector
    kfx_comp_selector: PillSelector
    md_images_selector: PillSelector
    workers_selector: PillSelector
    fix_zip_selector: PillSelector
    footnotes_mode_selector: PillSelector
    soft_hyphen_selector: PillSelector
    dropcaps_enable_selector: PillSelector
    tt_speech_selector: PillSelector
    tt_dashes_selector: PillSelector
    tt_dialogue_selector: PillSelector
    annotation_enable_selector: PillSelector
    annotation_in_toc_selector: PillSelector
    toc_type_selector: PillSelector
    toc_placement_selector: PillSelector
    toc_untitled_selector: PillSelector
    open_from_cover_selector: PillSelector
    meta_translit_selector: PillSelector
    title_mode_selector: PillSelector
    title_template_builder: FilenameTemplateBuilder
    page_map_enable_selector: PillSelector
    page_map_size_edit: QLineEdit
    page_map_adobe_selector: PillSelector
    # Изображения и обложки (images.py)
    raster_fmt_selector: PillSelector
    rasterize_svg_selector: PillSelector
    rem_trans_selector: PillSelector
    optimize_img_selector: PillSelector
    jpeg_qual_cb: QComboBox
    image_scale_cb: QComboBox
    baseline_jpeg_selector: PillSelector
    cover_generate_selector: PillSelector
    no_cover_selector: PillSelector
    comic_fit_screen_selector: PillSelector
    comic_crop_margins_selector: PillSelector
    comic_manga_rtl_selector: PillSelector
    comic_spread_mode_cb: QComboBox
    comic_webtoon_mode_selector: PillSelector
    comic_kaleido_anti_moire_selector: PillSelector
    comic_4bit_dither_selector: PillSelector
    pdf_import_mode_selector: PillSelector
    # Доставка и клиппер (delivery.py)
    device_sync_mode_combo: FormatComboBox
    device_sync_target_edit: QLineEdit
    btn_choose_sync_target: QPushButton
    btn_detect_sync_target: QPushButton
    kobo_db_enabled_selector: PillSelector
    kobo_shelf_mode_selector: PillSelector
    kobo_first_plug_selector: PillSelector
    remarkable_transport_selector: PillSelector
    remarkable_host_edit: QLineEdit
    remarkable_ssh_port_edit: QLineEdit
    remarkable_ssh_user_edit: QLineEdit
    remarkable_ssh_key_edit: QLineEdit
    remarkable_target_folder_edit: QLineEdit
    btn_rm_reset_target: QPushButton
    remarkable_auto_restart_selector: PillSelector
    remarkable_cloud_url_edit: QLineEdit
    remarkable_cloud_token_edit: QLineEdit
    btn_rm_pair_cloud: QPushButton
    webdav_url_edit: QLineEdit
    webdav_user_edit: QLineEdit
    webdav_pass_edit: QLineEdit
    webdav_remote_dir_edit: QLineEdit
    sftp_host_edit: QLineEdit
    sftp_port_edit: QLineEdit
    sftp_user_edit: QLineEdit
    sftp_key_edit: QLineEdit
    sftp_remote_dir_edit: QLineEdit
    koreader_host_edit: QLineEdit
    koreader_port_edit: QLineEdit
    koreader_pass_edit: QLineEdit
    koreader_remote_dir_edit: QLineEdit
    device_sync_delete_after_selector: PillSelector
    btn_sync_test_conn: QPushButton
    btn_sync_dry_run: QPushButton
    btn_sync_now: QPushButton
    lbl_lan_settings_status: QLabel
    btn_lan_settings_toggle: QPushButton
    btn_lan_settings_qr: QPushButton
    lan_port_edit: QLineEdit
    lan_opds_enabled_selector: PillSelector
    lan_opds_on_demand_selector: PillSelector
    lan_bg_mode_selector: PillSelector
    lan_autostart_selector: PillSelector
    lan_auth_mode_combo: FormatComboBox
    lan_user_edit: QLineEdit
    lan_pass_edit: QLineEdit
    lan_only_selector: PillSelector
    clipper_enabled_selector: PillSelector
    lbl_clipper_settings_status: QLabel
    clipper_action_selector: PillSelector
    clipper_images_selector: PillSelector
    clipper_token_edit: QLineEdit
    btn_clipper_copy_token: QPushButton
    btn_clipper_regen_token: QPushButton
    clipper_allow_lan_selector: PillSelector
    email_auto_selector: PillSelector
    smtp_host_edit: QLineEdit
    smtp_port_edit: QLineEdit
    smtp_sec_selector: PillSelector
    smtp_user_edit: QLineEdit
    smtp_pass_edit: QLineEdit
    email_from_edit: QLineEdit
    email_to_edit: QLineEdit
    btn_test_email: QPushButton
    # Автоматизация и метаданные (automation.py)
    tray_enabled_selector: PillSelector
    tray_minimize_selector: PillSelector
    watch_notify_selector: PillSelector
    btn_watch_add: QPushButton
    btn_watch_edit: QPushButton
    btn_watch_delete: QPushButton
    watch_table: QTableWidget
    watch_table_row_delegate: RoundedRowDelegate
    lookup_providers_layout: QGridLayout
    lookup_provider_checks: dict[str, QCheckBox]
    google_books_key_edit: QLineEdit
    opds_url_edit: QLineEdit
    opds_user_edit: QLineEdit
    opds_pass_edit: QLineEdit
    comicvine_key_edit: QLineEdit
    metron_user_edit: QLineEdit
    metron_pass_edit: QLineEdit
    # Библиотека (library.py)
    library_enabled_selector: PillSelector
    lbl_library_output_dir: QLabel
    btn_choose_library_output_dir: QPushButton
    library_metadata_policy_selector: PillSelector
    lbl_user_state_db_path: QLabel
    btn_choose_user_state_db: QPushButton
    btn_default_user_state_db: QPushButton
    btn_user_state_export_json: QPushButton
    btn_user_state_import_json: QPushButton
    btn_user_state_export_csv: QPushButton
    btn_user_state_export_md: QPushButton
    btn_manage_shelves: QPushButton
    # AI (ai.py)
    ai_enabled_selector: PillSelector
    ai_allow_local_selector: PillSelector
    lbl_ai_cache_stats: QLabel
    btn_ai_clear_cache: QPushButton
    ai_llm_enabled_selector: PillSelector
    lbl_ai_llm_status: QLabel
    ai_llm_provider_combo: FormatComboBox
    ai_llm_url_edit: QLineEdit
    ai_llm_model_edit: QLineEdit
    btn_ai_llm_fetch_models: QPushButton
    btn_ai_llm_pull_model: QPushButton
    ai_llm_num_ctx_selector: PillSelector
    ai_llm_key_edit: QLineEdit
    btn_ai_test_llm: QPushButton
    ai_image_enabled_selector: PillSelector
    lbl_ai_image_status: QLabel
    ai_image_provider_combo: FormatComboBox
    ai_image_url_edit: QLineEdit
    ai_image_model_edit: QLineEdit
    btn_ai_image_fetch_models: QPushButton
    ai_image_timeout_edit: QLineEdit
    ai_image_key_edit: QLineEdit
    btn_ai_test_image: QPushButton
    ai_tts_enabled_selector: PillSelector
    lbl_ai_tts_status: QLabel
    ai_tts_engine_combo: FormatComboBox
    lbl_ai_tts_ollama_note: QLabel
    ai_tts_url_edit: QLineEdit
    ai_tts_voice_edit: QLineEdit
    btn_ai_tts_fetch_voices: QPushButton
    lbl_ai_tts_voice_profile: QLabel
    btn_ai_tts_voice_profiles: QPushButton
    ai_tts_instruct_edit: QLineEdit
    ai_tts_exag_edit: QLineEdit
    ai_tts_cfg_edit: QLineEdit
    ai_tts_model_edit: QLineEdit
    btn_ai_tts_fetch_models: QPushButton
    btn_ai_tts_pull_model: QPushButton
    ai_tts_bitrate_selector: PillSelector
    ai_tts_mode_selector: PillSelector
    ai_tts_norm_ru_selector: PillSelector
    ai_tts_ruaccent_selector: PillSelector
    ai_tts_loudnorm_selector: PillSelector
    ai_tts_resume_selector: PillSelector
    btn_ai_tts_setup: QPushButton
    btn_ai_test_tts: QPushButton
    # Плагины (plugins.py)
    plugins_enabled_selector: PillSelector
    btn_plugin_install: QPushButton
    btn_plugin_reload: QPushButton
    btn_plugin_open_folder: QPushButton
    btn_plugin_remove: QPushButton
    plugins_table: QTableWidget
    plugins_table_row_delegate: RoundedRowDelegate
    lbl_plugins_empty: QLabel
    lbl_plugins_security_warn: QLabel
    # Платформозависимые и динамические поля
    tray_hide_dock_selector: PillSelector | None = None
    autostart_selector: PillSelector | None = None
    feeds_auto_refresh_selector: PillSelector | None = None
    feeds_refresh_interval_combo: FormatComboBox | None = None
    feeds_reader_font_scale_combo: FormatComboBox | None = None
    active_category: str = "general"


@dataclass(slots=True)
class FeedsPageRefs:
    """Ссылки на виджеты вкладки «Периодика» (Источники | Поток чтения | Ридер статей)."""

    feeds_splitter: QSplitter
    feeds_left_panel: QFrame
    feeds_stream_panel: QFrame
    feeds_right_panel: QFrame
    feeds_buckets_list: QListWidget
    feeds_subscriptions_list: QListWidget
    btn_feeds_add: QPushButton
    btn_feeds_add_url: QPushButton
    btn_feeds_refresh: QPushButton
    btn_feeds_opml: QPushButton
    btn_feeds_delete_feed: QPushButton
    btn_feeds_toggle_left: SvgIconButton
    feeds_stream_count_badge: CountBadge
    btn_feeds_digests: BadgeButton
    feeds_search_edit: QLineEdit
    feeds_state_filter: PillSelector
    feeds_items_list: QListWidget
    lbl_feeds_stream_status: QLabel
    btn_feeds_focus: QPushButton
    btn_feeds_prev_item: SvgIconButton
    btn_feeds_next_item: SvgIconButton
    btn_feeds_font_dec: QPushButton
    btn_feeds_font_reset: QPushButton
    btn_feeds_font_inc: QPushButton
    btn_feeds_fetch_full: QPushButton
    feeds_reader_host: QWidget
    feeds_reader_browser: QTextBrowser
    btn_feeds_item_queue: QPushButton
    btn_feeds_item_read: QPushButton
    btn_feeds_item_archive: QPushButton
    btn_feeds_item_converter: SvgIconButton
    btn_feeds_item_open: SvgIconButton


@dataclass
class WindowViews:
    """Корневой контейнер типизированных ссылок на виджеты страниц главного окна."""

    about: AboutPageRefs | None = None
    converter: ConverterPageRefs | None = None
    css: CssPageRefs | None = None
    feeds: FeedsPageRefs | None = None
    library: LibraryPageRefs | None = None
    preview: PreviewPageRefs | None = None
    reader: ReaderPageRefs | None = None
    settings: SettingsPageRefs | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "_settings_factory", None)

    def set_settings_factory(self, factory: Callable[[], SettingsPageRefs | None] | None) -> None:
        """Регистрирует ленивый конструктор страницы настроек (не является полем dataclass)."""
        object.__setattr__(self, "_settings_factory", factory)

    def __getattribute__(self, name: str) -> Any:
        val = object.__getattribute__(self, name)
        if name == "settings" and val is None:
            factory = object.__getattribute__(self, "__dict__").get("_settings_factory")
            if factory is not None:
                return factory()
        return val

    @property
    def settings_if_built(self) -> SettingsPageRefs | None:
        return object.__getattribute__(self, "__dict__").get("settings")


def get_settings_view_if_built(obj: Any) -> SettingsPageRefs | None:
    """Возвращает SettingsPageRefs только если страница настроек уже построена (без ленивой сборки)."""
    views = getattr(obj, "views", None)
    if views is None:
        return None
    if hasattr(views, "settings_if_built"):
        return views.settings_if_built
    return getattr(views, "settings", None)


__all__ = [
    "AboutPageRefs",
    "ConverterPageRefs",
    "CssPageRefs",
    "FeedsPageRefs",
    "LibraryPageRefs",
    "PreviewPageRefs",
    "ReaderPageRefs",
    "SettingsPageRefs",
    "WindowViews",
    "get_settings_view_if_built",
]
