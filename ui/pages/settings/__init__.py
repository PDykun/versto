"""Модульная страница настроек Versto (разбита по категориям)."""

from __future__ import annotations

from typing import Any

from PyQt6.QtCore import QObject, Qt
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core.config import UI_MODE_STUDIO
from core.i18n import tr
from ui.pages.refs import SettingsPageRefs
from ui.pages.settings.ai import _build_ai_section
from ui.pages.settings.automation import (
    _build_metadata_lookup_section,
    _build_watch_folder_section,
)
from ui.pages.settings.common import (
    SETTINGS_CATEGORIES,
    SettingsBuildRegistry,
    _get_settings_refs,
    apply_settings_filter_and_visibility,
)
from ui.pages.settings.delivery import (
    _build_clipper_section,
    _build_device_sync_section,
    _build_email_section,
    _build_feeds_section,
    _build_lan_server_section,
)
from ui.pages.settings.format_text import (
    _build_adv_convert_section,
    _build_format_section,
    _build_title_pagemap_section,
    _build_toc_structure_section,
    _build_typography_section,
)
from ui.pages.settings.general import (
    _build_appearance_section,
    _build_presets_section,
    _build_save_section,
)
from ui.pages.settings.images import _build_images_section
from ui.pages.settings.library import _build_library_toggle_section
from ui.pages.settings.plugins import _build_plugins_section
from ui.theme import NavTabButton

__all__ = [
    "SETTINGS_CATEGORIES",
    "apply_settings_filter_and_visibility",
    "build_settings_page",
    "post_bind_settings_page",
]


def build_settings_page(win: Any, parent: QWidget) -> SettingsPageRefs:
    registry = SettingsBuildRegistry()
    active_category = str(getattr(win, "_settings_active_category", None) or "general")

    root_layout = QHBoxLayout(parent)
    root_layout.setContentsMargins(0, 0, 0, 0)
    root_layout.setSpacing(16)

    # Левая боковая панель категорий + живой поиск
    sidebar = QFrame()
    sidebar.setObjectName("SectionCard")
    sidebar.setFixedWidth(232)
    sb_layout = QVBoxLayout(sidebar)
    sb_layout.setContentsMargins(12, 14, 12, 14)
    sb_layout.setSpacing(6)

    settings_search_edit = QLineEdit()
    settings_search_edit.setPlaceholderText(tr("settings.ph_search"))
    settings_search_edit.setClearButtonEnabled(True)
    if isinstance(win, QObject):
        settings_search_edit.installEventFilter(win)
    settings_search_edit.textChanged.connect(
        lambda text: win.on_settings_search_changed(text)
        if hasattr(win, "on_settings_search_changed")
        else apply_settings_filter_and_visibility(win, reset_scroll=True)
    )
    sb_layout.addWidget(settings_search_edit)
    sb_layout.addSpacing(6)

    settings_cat_buttons: dict[str, NavTabButton] = {}
    for cat_key, i18n_key in SETTINGS_CATEGORIES:
        btn = NavTabButton(tr(i18n_key))
        btn.setProperty("nav", True)
        btn.setProperty("sidebar", True)
        btn.setProperty("active", cat_key == active_category)
        btn.setObjectName("NavPillActive" if cat_key == active_category else "NavPill")
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.clicked.connect(
            lambda checked=False, k=cat_key: win.select_settings_category(k)
            if hasattr(win, "select_settings_category")
            else _fallback_select_category(win, k)
        )
        sb_layout.addWidget(btn)
        settings_cat_buttons[cat_key] = btn

    sb_layout.addStretch(1)

    btn_settings_switch_studio = QPushButton(tr("settings.btn_show_all_studio"))
    btn_settings_switch_studio.setObjectName("SecondaryButton")
    btn_settings_switch_studio.setProperty("variant", "secondary")
    btn_settings_switch_studio.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_settings_switch_studio.clicked.connect(
        lambda: win.apply_ui_mode(UI_MODE_STUDIO, save=True)
        if hasattr(win, "apply_ui_mode") else None
    )
    sb_layout.addWidget(btn_settings_switch_studio)

    root_layout.addWidget(sidebar, 0)

    # Правая область содержимого
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)

    scroll_content = QWidget()
    scroll_content.setObjectName("ScrollContent")
    scroll_content.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    s_layout = QVBoxLayout(scroll_content)
    s_layout.setContentsMargins(0, 0, 8, 0)
    s_layout.setSpacing(16)

    lbl_settings_search_empty = QLabel(tr("settings.search_empty"))
    lbl_settings_search_empty.setObjectName("RowDesc")
    lbl_settings_search_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
    lbl_settings_search_empty.setContentsMargins(16, 40, 16, 40)
    lbl_settings_search_empty.setVisible(False)
    s_layout.addWidget(lbl_settings_search_empty)

    # Основные
    app_refs = _build_appearance_section(win, s_layout, registry)
    presets_refs = _build_presets_section(win, s_layout, registry)
    save_refs = _build_save_section(win, s_layout, registry)

    # Профиль и формат
    fmt_refs = _build_format_section(win, s_layout, registry)
    adv_refs = _build_adv_convert_section(win, s_layout, registry)

    # Текст и структура
    typo_refs = _build_typography_section(win, s_layout, registry)
    toc_refs = _build_toc_structure_section(win, s_layout, registry)
    title_refs = _build_title_pagemap_section(win, s_layout, registry)

    # Изображения и обложки
    img_refs = _build_images_section(win, s_layout, registry)

    # Доставка
    sync_refs = _build_device_sync_section(win, s_layout, registry)
    lan_refs = _build_lan_server_section(win, s_layout, registry)
    email_refs = _build_email_section(win, s_layout, registry)

    # Расширение браузера и Периодика
    clipper_refs = _build_clipper_section(win, s_layout, registry)
    feeds_refs = _build_feeds_section(win, s_layout, registry)

    # Автоконвертация и поиск
    watch_refs = _build_watch_folder_section(win, s_layout, registry)
    lookup_refs = _build_metadata_lookup_section(win, s_layout, registry)

    # Библиотека
    lib_refs = _build_library_toggle_section(win, s_layout, registry)

    # AI и плагины
    ai_refs = _build_ai_section(win, s_layout, registry)
    plugins_refs = _build_plugins_section(win, s_layout, registry)

    s_layout.addStretch()
    scroll.setWidget(scroll_content)
    root_layout.addWidget(scroll, 1)

    refs = SettingsPageRefs(
        settings_search_edit=settings_search_edit,
        settings_cat_buttons=settings_cat_buttons,
        btn_settings_switch_studio=btn_settings_switch_studio,
        settings_scroll=scroll,
        lbl_settings_search_empty=lbl_settings_search_empty,
        settings_cards=registry.cards,
        settings_rows=registry.rows,
        settings_sub_conditions=registry.sub_conditions,
        # Основные
        ui_mode_selector=app_refs.ui_mode_selector,
        theme_selector=app_refs.theme_selector,
        lang_selector=app_refs.lang_selector,
        btn_run_setup_wizard=app_refs.btn_run_setup_wizard,
        user_preset_combo=presets_refs.user_preset_combo,
        btn_preset_apply=presets_refs.btn_preset_apply,
        btn_preset_save=presets_refs.btn_preset_save,
        preset_more_menu=presets_refs.preset_more_menu,
        btn_preset_delete=presets_refs.btn_preset_delete,
        btn_preset_restore=presets_refs.btn_preset_restore,
        btn_preset_export=presets_refs.btn_preset_export,
        btn_preset_import=presets_refs.btn_preset_import,
        btn_preset_more=presets_refs.btn_preset_more,
        save_mode_selector=save_refs.save_mode_selector,
        lbl_custom_dir=save_refs.lbl_custom_dir,
        btn_choose_dir=save_refs.btn_choose_dir,
        # Профиль, формат и текст
        device_profile_combo=fmt_refs.device_profile_combo,
        format_selector=fmt_refs.format_selector,
        screen_w_edit=fmt_refs.screen_w_edit,
        screen_h_edit=fmt_refs.screen_h_edit,
        screen_dpi_edit=fmt_refs.screen_dpi_edit,
        filename_mode_selector=fmt_refs.filename_mode_selector,
        filename_builder=fmt_refs.filename_builder,
        fn_translit_selector=fmt_refs.fn_translit_selector,
        azw3_comp_selector=adv_refs.azw3_comp_selector,
        azw3_apnx_selector=adv_refs.azw3_apnx_selector,
        kfx_comp_selector=adv_refs.kfx_comp_selector,
        md_images_selector=adv_refs.md_images_selector,
        workers_selector=adv_refs.workers_selector,
        fix_zip_selector=adv_refs.fix_zip_selector,
        footnotes_mode_selector=typo_refs.footnotes_mode_selector,
        soft_hyphen_selector=typo_refs.soft_hyphen_selector,
        dropcaps_enable_selector=typo_refs.dropcaps_enable_selector,
        tt_speech_selector=typo_refs.tt_speech_selector,
        tt_dashes_selector=typo_refs.tt_dashes_selector,
        tt_dialogue_selector=typo_refs.tt_dialogue_selector,
        annotation_enable_selector=toc_refs.annotation_enable_selector,
        annotation_in_toc_selector=toc_refs.annotation_in_toc_selector,
        toc_type_selector=toc_refs.toc_type_selector,
        toc_placement_selector=toc_refs.toc_placement_selector,
        toc_untitled_selector=toc_refs.toc_untitled_selector,
        open_from_cover_selector=toc_refs.open_from_cover_selector,
        meta_translit_selector=title_refs.meta_translit_selector,
        title_mode_selector=title_refs.title_mode_selector,
        title_template_builder=title_refs.title_template_builder,
        page_map_enable_selector=title_refs.page_map_enable_selector,
        page_map_size_edit=title_refs.page_map_size_edit,
        page_map_adobe_selector=title_refs.page_map_adobe_selector,
        # Изображения и обложки
        raster_fmt_selector=img_refs.raster_fmt_selector,
        rasterize_svg_selector=img_refs.rasterize_svg_selector,
        rem_trans_selector=img_refs.rem_trans_selector,
        optimize_img_selector=img_refs.optimize_img_selector,
        jpeg_qual_cb=img_refs.jpeg_qual_cb,
        image_scale_cb=img_refs.image_scale_cb,
        baseline_jpeg_selector=img_refs.baseline_jpeg_selector,
        cover_generate_selector=img_refs.cover_generate_selector,
        no_cover_selector=img_refs.no_cover_selector,
        comic_fit_screen_selector=img_refs.comic_fit_screen_selector,
        comic_crop_margins_selector=img_refs.comic_crop_margins_selector,
        comic_manga_rtl_selector=img_refs.comic_manga_rtl_selector,
        comic_spread_mode_cb=img_refs.comic_spread_mode_cb,
        comic_webtoon_mode_selector=img_refs.comic_webtoon_mode_selector,
        comic_kaleido_anti_moire_selector=img_refs.comic_kaleido_anti_moire_selector,
        comic_4bit_dither_selector=img_refs.comic_4bit_dither_selector,
        pdf_import_mode_selector=img_refs.pdf_import_mode_selector,
        # Доставка и клиппер
        device_sync_mode_combo=sync_refs.device_sync_mode_combo,
        device_sync_target_edit=sync_refs.device_sync_target_edit,
        btn_choose_sync_target=sync_refs.btn_choose_sync_target,
        btn_detect_sync_target=sync_refs.btn_detect_sync_target,
        kobo_db_enabled_selector=sync_refs.kobo_db_enabled_selector,
        kobo_shelf_mode_selector=sync_refs.kobo_shelf_mode_selector,
        kobo_first_plug_selector=sync_refs.kobo_first_plug_selector,
        remarkable_transport_selector=sync_refs.remarkable_transport_selector,
        remarkable_host_edit=sync_refs.remarkable_host_edit,
        remarkable_ssh_port_edit=sync_refs.remarkable_ssh_port_edit,
        remarkable_ssh_user_edit=sync_refs.remarkable_ssh_user_edit,
        remarkable_ssh_key_edit=sync_refs.remarkable_ssh_key_edit,
        remarkable_target_folder_edit=sync_refs.remarkable_target_folder_edit,
        btn_rm_reset_target=sync_refs.btn_rm_reset_target,
        remarkable_auto_restart_selector=sync_refs.remarkable_auto_restart_selector,
        remarkable_cloud_url_edit=sync_refs.remarkable_cloud_url_edit,
        remarkable_cloud_token_edit=sync_refs.remarkable_cloud_token_edit,
        btn_rm_pair_cloud=sync_refs.btn_rm_pair_cloud,
        webdav_url_edit=sync_refs.webdav_url_edit,
        webdav_user_edit=sync_refs.webdav_user_edit,
        webdav_pass_edit=sync_refs.webdav_pass_edit,
        webdav_remote_dir_edit=sync_refs.webdav_remote_dir_edit,
        sftp_host_edit=sync_refs.sftp_host_edit,
        sftp_port_edit=sync_refs.sftp_port_edit,
        sftp_user_edit=sync_refs.sftp_user_edit,
        sftp_key_edit=sync_refs.sftp_key_edit,
        sftp_remote_dir_edit=sync_refs.sftp_remote_dir_edit,
        koreader_host_edit=sync_refs.koreader_host_edit,
        koreader_port_edit=sync_refs.koreader_port_edit,
        koreader_pass_edit=sync_refs.koreader_pass_edit,
        koreader_remote_dir_edit=sync_refs.koreader_remote_dir_edit,
        device_sync_delete_after_selector=sync_refs.device_sync_delete_after_selector,
        btn_sync_test_conn=sync_refs.btn_sync_test_conn,
        btn_sync_dry_run=sync_refs.btn_sync_dry_run,
        btn_sync_now=sync_refs.btn_sync_now,
        lbl_lan_settings_status=lan_refs.lbl_lan_settings_status,
        btn_lan_settings_toggle=lan_refs.btn_lan_settings_toggle,
        btn_lan_settings_qr=lan_refs.btn_lan_settings_qr,
        lan_port_edit=lan_refs.lan_port_edit,
        lan_opds_enabled_selector=lan_refs.lan_opds_enabled_selector,
        lan_opds_on_demand_selector=lan_refs.lan_opds_on_demand_selector,
        lan_bg_mode_selector=lan_refs.lan_bg_mode_selector,
        lan_autostart_selector=lan_refs.lan_autostart_selector,
        lan_auth_mode_combo=lan_refs.lan_auth_mode_combo,
        lan_user_edit=lan_refs.lan_user_edit,
        lan_pass_edit=lan_refs.lan_pass_edit,
        lan_only_selector=lan_refs.lan_only_selector,
        clipper_enabled_selector=clipper_refs.clipper_enabled_selector,
        lbl_clipper_settings_status=clipper_refs.lbl_clipper_settings_status,
        clipper_action_selector=clipper_refs.clipper_action_selector,
        clipper_images_selector=clipper_refs.clipper_images_selector,
        clipper_token_edit=clipper_refs.clipper_token_edit,
        btn_clipper_copy_token=clipper_refs.btn_clipper_copy_token,
        btn_clipper_regen_token=clipper_refs.btn_clipper_regen_token,
        clipper_allow_lan_selector=clipper_refs.clipper_allow_lan_selector,
        email_auto_selector=email_refs.email_auto_selector,
        smtp_host_edit=email_refs.smtp_host_edit,
        smtp_port_edit=email_refs.smtp_port_edit,
        smtp_sec_selector=email_refs.smtp_sec_selector,
        smtp_user_edit=email_refs.smtp_user_edit,
        smtp_pass_edit=email_refs.smtp_pass_edit,
        email_from_edit=email_refs.email_from_edit,
        email_to_edit=email_refs.email_to_edit,
        btn_test_email=email_refs.btn_test_email,
        # Автоматизация и метаданные
        tray_enabled_selector=watch_refs.tray_enabled_selector,
        tray_minimize_selector=watch_refs.tray_minimize_selector,
        watch_notify_selector=watch_refs.watch_notify_selector,
        btn_watch_add=watch_refs.btn_watch_add,
        btn_watch_edit=watch_refs.btn_watch_edit,
        btn_watch_delete=watch_refs.btn_watch_delete,
        watch_table=watch_refs.watch_table,
        watch_table_row_delegate=watch_refs.watch_table_row_delegate,
        lookup_providers_layout=lookup_refs.lookup_providers_layout,
        lookup_provider_checks=lookup_refs.lookup_provider_checks,
        google_books_key_edit=lookup_refs.google_books_key_edit,
        opds_url_edit=lookup_refs.opds_url_edit,
        opds_user_edit=lookup_refs.opds_user_edit,
        opds_pass_edit=lookup_refs.opds_pass_edit,
        comicvine_key_edit=lookup_refs.comicvine_key_edit,
        metron_user_edit=lookup_refs.metron_user_edit,
        metron_pass_edit=lookup_refs.metron_pass_edit,
        # Библиотека
        library_enabled_selector=lib_refs.library_enabled_selector,
        lbl_library_output_dir=lib_refs.lbl_library_output_dir,
        btn_choose_library_output_dir=lib_refs.btn_choose_library_output_dir,
        library_metadata_policy_selector=lib_refs.library_metadata_policy_selector,
        lbl_user_state_db_path=lib_refs.lbl_user_state_db_path,
        btn_choose_user_state_db=lib_refs.btn_choose_user_state_db,
        btn_default_user_state_db=lib_refs.btn_default_user_state_db,
        btn_user_state_export_json=lib_refs.btn_user_state_export_json,
        btn_user_state_import_json=lib_refs.btn_user_state_import_json,
        btn_user_state_export_csv=lib_refs.btn_user_state_export_csv,
        btn_user_state_export_md=lib_refs.btn_user_state_export_md,
        btn_manage_shelves=lib_refs.btn_manage_shelves,
        # AI
        ai_enabled_selector=ai_refs.ai_enabled_selector,
        ai_allow_local_selector=ai_refs.ai_allow_local_selector,
        lbl_ai_cache_stats=ai_refs.lbl_ai_cache_stats,
        btn_ai_clear_cache=ai_refs.btn_ai_clear_cache,
        ai_llm_enabled_selector=ai_refs.ai_llm_enabled_selector,
        lbl_ai_llm_status=ai_refs.lbl_ai_llm_status,
        ai_llm_provider_combo=ai_refs.ai_llm_provider_combo,
        ai_llm_url_edit=ai_refs.ai_llm_url_edit,
        ai_llm_model_edit=ai_refs.ai_llm_model_edit,
        btn_ai_llm_fetch_models=ai_refs.btn_ai_llm_fetch_models,
        btn_ai_llm_pull_model=ai_refs.btn_ai_llm_pull_model,
        ai_llm_num_ctx_selector=ai_refs.ai_llm_num_ctx_selector,
        ai_llm_key_edit=ai_refs.ai_llm_key_edit,
        btn_ai_test_llm=ai_refs.btn_ai_test_llm,
        ai_image_enabled_selector=ai_refs.ai_image_enabled_selector,
        lbl_ai_image_status=ai_refs.lbl_ai_image_status,
        ai_image_provider_combo=ai_refs.ai_image_provider_combo,
        ai_image_url_edit=ai_refs.ai_image_url_edit,
        ai_image_model_edit=ai_refs.ai_image_model_edit,
        btn_ai_image_fetch_models=ai_refs.btn_ai_image_fetch_models,
        ai_image_timeout_edit=ai_refs.ai_image_timeout_edit,
        ai_image_key_edit=ai_refs.ai_image_key_edit,
        btn_ai_test_image=ai_refs.btn_ai_test_image,
        ai_tts_enabled_selector=ai_refs.ai_tts_enabled_selector,
        lbl_ai_tts_status=ai_refs.lbl_ai_tts_status,
        ai_tts_engine_combo=ai_refs.ai_tts_engine_combo,
        lbl_ai_tts_ollama_note=ai_refs.lbl_ai_tts_ollama_note,
        ai_tts_url_edit=ai_refs.ai_tts_url_edit,
        ai_tts_voice_edit=ai_refs.ai_tts_voice_edit,
        btn_ai_tts_fetch_voices=ai_refs.btn_ai_tts_fetch_voices,
        lbl_ai_tts_voice_profile=ai_refs.lbl_ai_tts_voice_profile,
        btn_ai_tts_voice_profiles=ai_refs.btn_ai_tts_voice_profiles,
        ai_tts_instruct_edit=ai_refs.ai_tts_instruct_edit,
        ai_tts_exag_edit=ai_refs.ai_tts_exag_edit,
        ai_tts_cfg_edit=ai_refs.ai_tts_cfg_edit,
        ai_tts_model_edit=ai_refs.ai_tts_model_edit,
        btn_ai_tts_fetch_models=ai_refs.btn_ai_tts_fetch_models,
        btn_ai_tts_pull_model=ai_refs.btn_ai_tts_pull_model,
        ai_tts_bitrate_selector=ai_refs.ai_tts_bitrate_selector,
        ai_tts_mode_selector=ai_refs.ai_tts_mode_selector,
        ai_tts_norm_ru_selector=ai_refs.ai_tts_norm_ru_selector,
        ai_tts_ruaccent_selector=ai_refs.ai_tts_ruaccent_selector,
        ai_tts_loudnorm_selector=ai_refs.ai_tts_loudnorm_selector,
        ai_tts_resume_selector=ai_refs.ai_tts_resume_selector,
        btn_ai_tts_setup=ai_refs.btn_ai_tts_setup,
        btn_ai_test_tts=ai_refs.btn_ai_test_tts,
        # Плагины
        plugins_enabled_selector=plugins_refs.plugins_enabled_selector,
        btn_plugin_install=plugins_refs.btn_plugin_install,
        btn_plugin_reload=plugins_refs.btn_plugin_reload,
        btn_plugin_open_folder=plugins_refs.btn_plugin_open_folder,
        btn_plugin_remove=plugins_refs.btn_plugin_remove,
        plugins_table=plugins_refs.plugins_table,
        plugins_table_row_delegate=plugins_refs.plugins_table_row_delegate,
        lbl_plugins_empty=plugins_refs.lbl_plugins_empty,
        lbl_plugins_security_warn=plugins_refs.lbl_plugins_security_warn,
        # Платформозависимые и динамические поля
        tray_hide_dock_selector=watch_refs.tray_hide_dock_selector,
        autostart_selector=watch_refs.autostart_selector,
        feeds_auto_refresh_selector=feeds_refs.feeds_auto_refresh_selector,
        feeds_refresh_interval_combo=feeds_refs.feeds_refresh_interval_combo,
        feeds_reader_font_scale_combo=feeds_refs.feeds_reader_font_scale_combo,
        active_category=active_category,
    )

    apply_settings_filter_and_visibility(win, reset_scroll=False, refs=refs)
    return refs


def post_bind_settings_page(win: Any) -> None:
    """Выполняет первичное заполнение динамических виджетов настроек после привязки views.settings."""
    for method_name in (
        "refresh_user_presets_combo",
        "refresh_lan_server_ui_state",
        "refresh_clipper_ui_state",
        "refresh_watch_folders_table",
        "refresh_ai_cache_stats_label",
        "refresh_ai_status_badges",
        "refresh_ai_ollama_controls",
        "refresh_plugins_table",
    ):
        method = getattr(win, method_name, None)
        if callable(method):
            method()


def _fallback_select_category(win: Any, cat_key: str) -> None:
    srefs = _get_settings_refs(win)
    if srefs is not None:
        srefs.active_category = cat_key
        if srefs.settings_search_edit.text():
            srefs.settings_search_edit.blockSignals(True)
            srefs.settings_search_edit.clear()
            srefs.settings_search_edit.blockSignals(False)
    apply_settings_filter_and_visibility(win, reset_scroll=True)
