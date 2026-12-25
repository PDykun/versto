"""Категории «Профиль и формат» и «Текст и структура»."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QVBoxLayout, QWidget

from core.config import DEFAULT_OUTPUT_FORMAT
from core.fb2_processor import FORMAT_EXT_MAP
from core.i18n import tr
from ui.pages.settings.common import (
    SettingsBuildRegistry,
    _cur_format,
    _is_true,
    _register_card,
    _register_row,
    _register_sub_cond,
)
from ui.theme import FilenameTemplateBuilder, FormatComboBox, PillSelector, create_section_card


@dataclass(slots=True)
class _FormatRefs:
    device_profile_combo: FormatComboBox
    format_selector: PillSelector
    screen_w_edit: QLineEdit
    screen_h_edit: QLineEdit
    screen_dpi_edit: QLineEdit
    filename_mode_selector: PillSelector
    filename_builder: FilenameTemplateBuilder
    fn_translit_selector: PillSelector


@dataclass(slots=True)
class _AdvConvertRefs:
    azw3_comp_selector: PillSelector
    azw3_apnx_selector: PillSelector
    kfx_comp_selector: PillSelector
    md_images_selector: PillSelector
    workers_selector: PillSelector
    fix_zip_selector: PillSelector


@dataclass(slots=True)
class _TypographyRefs:
    footnotes_mode_selector: PillSelector
    soft_hyphen_selector: PillSelector
    dropcaps_enable_selector: PillSelector
    tt_speech_selector: PillSelector
    tt_dashes_selector: PillSelector
    tt_dialogue_selector: PillSelector


@dataclass(slots=True)
class _TocStructureRefs:
    annotation_enable_selector: PillSelector
    annotation_in_toc_selector: PillSelector
    toc_type_selector: PillSelector
    toc_placement_selector: PillSelector
    toc_untitled_selector: PillSelector
    open_from_cover_selector: PillSelector


@dataclass(slots=True)
class _TitlePageMapRefs:
    meta_translit_selector: PillSelector
    title_mode_selector: PillSelector
    title_template_builder: FilenameTemplateBuilder
    page_map_enable_selector: PillSelector
    page_map_size_edit: QLineEdit
    page_map_adobe_selector: PillSelector


def _build_format_section(
    win: Any,
    s_layout: QVBoxLayout,
    registry: SettingsBuildRegistry,
) -> _FormatRefs:
    title = tr("settings.sec_format")
    card_fmt, l_fmt = create_section_card(title)
    _register_card(registry, card_fmt, "format", title)

    device_profile_combo = FormatComboBox()
    device_profile_combo.setMinimumWidth(220)
    profile_options = [
        (tr("settings.opt_profile_custom"), "custom"),
        (tr("settings.opt_profile_kindle"), "kindle"),
        (tr("settings.opt_profile_kindle_scribe_2024"), "kindle_scribe_2024"),
        (tr("settings.opt_profile_kindle_scribe_2025"), "kindle_scribe_2025"),
        (tr("settings.opt_profile_kindle_scribe_colorsoft"), "kindle_scribe_colorsoft"),
        (tr("settings.opt_profile_kobo"), "kobo"),
        (tr("settings.opt_profile_pocketbook"), "pocketbook"),
        (tr("settings.opt_profile_onyx_boox"), "onyx_boox"),
        (tr("settings.opt_profile_remarkable"), "remarkable"),
        (tr("settings.opt_profile_pdf"), "pdf"),
    ]
    for label, val in profile_options:
        device_profile_combo.addItem(label, val)
    cur_profile = win.app_settings.get("device_profile", "custom")
    prof_idx = device_profile_combo.findData(cur_profile)
    device_profile_combo.setCurrentIndex(prof_idx if prof_idx >= 0 else 0)
    device_profile_combo.currentIndexChanged.connect(
        lambda idx: win.on_device_profile_changed(device_profile_combo.itemData(idx))
        if idx >= 0 and device_profile_combo.itemData(idx)
        else None
    )
    _register_row(
        registry, card_fmt, "format", l_fmt,
        tr("settings.lbl_device_profile"),
        tr("settings.desc_device_profile"),
        device_profile_combo,
    )

    fmt_options = [(k.upper(), k) for k in FORMAT_EXT_MAP.keys()]
    format_selector = PillSelector(
        fmt_options,
        default=win.app_settings.get("output_format", DEFAULT_OUTPUT_FORMAT),
        callback=win.on_format_changed,
        max_cols=5,
    )
    _register_row(
        registry, card_fmt, "format", l_fmt,
        tr("settings.lbl_format"),
        tr("settings.desc_format"),
        format_selector,
    )

    scr_widget = QWidget()
    scr_layout = QHBoxLayout(scr_widget)
    scr_layout.setContentsMargins(0, 0, 0, 0)
    scr_layout.setSpacing(6)

    screen_w_edit = QLineEdit(str(win.app_settings.get("screen_width", "1264")))
    screen_w_edit.setProperty("mono", True)
    screen_w_edit.setFixedWidth(68)
    screen_w_edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
    screen_w_edit.textEdited.connect(lambda v: win.on_screen_param_changed("screen_width", v))
    scr_layout.addWidget(screen_w_edit)

    scr_layout.addWidget(QLabel("×"))

    screen_h_edit = QLineEdit(str(win.app_settings.get("screen_height", "1680")))
    screen_h_edit.setProperty("mono", True)
    screen_h_edit.setFixedWidth(68)
    screen_h_edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
    screen_h_edit.textEdited.connect(lambda v: win.on_screen_param_changed("screen_height", v))
    scr_layout.addWidget(screen_h_edit)

    scr_layout.addWidget(QLabel(tr("settings.lbl_screen_px_dpi")))

    screen_dpi_edit = QLineEdit(str(win.app_settings.get("screen_dpi", "300")))
    screen_dpi_edit.setProperty("mono", True)
    screen_dpi_edit.setFixedWidth(56)
    screen_dpi_edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
    screen_dpi_edit.textEdited.connect(lambda v: win.on_screen_param_changed("screen_dpi", v))
    scr_layout.addWidget(screen_dpi_edit)

    _register_row(
        registry, card_fmt, "format", l_fmt,
        tr("settings.lbl_screen_size"),
        tr("settings.desc_screen_size"),
        scr_widget,
    )

    fn_mode = win.app_settings.get("filename_mode", "default")
    filename_mode_selector = PillSelector(
        [
            (tr("settings.opt_fn_default"), "default"),
            (tr("settings.opt_fn_custom"), "custom"),
            (tr("settings.opt_fn_keep"), "keep"),
        ],
        default=fn_mode,
        callback=win.on_filename_mode_changed,
    )

    sample_meta = next(iter(win.files_data.values()))["meta"] if getattr(win, "files_data", None) else None
    filename_builder = FilenameTemplateBuilder(
        initial_tokens=win.app_settings.get("filename_tokens"),
        output_format=win.app_settings.get("output_format", DEFAULT_OUTPUT_FORMAT),
        sample_meta=sample_meta,
    )
    filename_builder.tokens_changed.connect(win.on_filename_tokens_changed)
    filename_builder.setVisible(fn_mode == "custom")

    _register_row(
        registry, card_fmt, "format", l_fmt,
        tr("settings.lbl_filename_mode"),
        tr("settings.desc_filename_mode"),
        filename_mode_selector,
        extra_widgets=[(filename_builder, lambda: win.app_settings.get("filename_mode", "default") == "custom")],
    )
    l_fmt.addWidget(filename_builder)

    fn_translit_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("file_name_transliterate", "false")),
        callback=win.on_fn_translit_changed,
    )
    _register_row(
        registry, card_fmt, "format", l_fmt,
        tr("settings.lbl_fn_translit"),
        tr("settings.desc_fn_translit"),
        fn_translit_selector,
    )
    s_layout.addWidget(card_fmt)
    return _FormatRefs(
        device_profile_combo=device_profile_combo,
        format_selector=format_selector,
        screen_w_edit=screen_w_edit,
        screen_h_edit=screen_h_edit,
        screen_dpi_edit=screen_dpi_edit,
        filename_mode_selector=filename_mode_selector,
        filename_builder=filename_builder,
        fn_translit_selector=fn_translit_selector,
    )


def _build_adv_convert_section(
    win: Any,
    s_layout: QVBoxLayout,
    registry: SettingsBuildRegistry,
) -> _AdvConvertRefs:
    title = tr("settings.sec_adv_convert")
    card_adv, l_adv = create_section_card(title)
    _register_card(registry, card_adv, "format", title, studio_only=True)

    azw3_comp_selector = PillSelector(
        [
            (tr("settings.opt_comp_none"), "none"),
            (tr("settings.opt_comp_standard"), "standard"),
            (tr("settings.opt_comp_huffdic"), "huffdic"),
        ],
        default=win.app_settings.get("azw3_compression", "standard"),
        callback=win.on_azw3_compression_changed,
    )
    _register_row(
        registry, card_adv, "format", l_adv,
        tr("settings.lbl_azw3_comp"),
        tr("settings.desc_azw3_comp"),
        azw3_comp_selector,
        cond=lambda: _cur_format(win) == "azw3",
    )

    azw3_apnx_selector = PillSelector(
        [
            (tr("settings.opt_off"), "none"),
            (tr("settings.opt_apnx_eink"), "eink"),
            (tr("settings.opt_apnx_app"), "app"),
        ],
        default=win.app_settings.get("azw3_apnx", "none"),
        callback=win.on_azw3_apnx_changed,
    )
    _register_row(
        registry, card_adv, "format", l_adv,
        tr("settings.lbl_azw3_apnx"),
        tr("settings.desc_azw3_apnx"),
        azw3_apnx_selector,
        cond=lambda: _cur_format(win) == "azw3",
    )

    kfx_comp_selector = PillSelector(
        [
            (tr("settings.opt_comp_none"), "none"),
            (tr("settings.opt_comp_lzma"), "lzma"),
        ],
        default=win.app_settings.get("kfx_compression", "none"),
        callback=win.on_kfx_compression_changed,
    )
    _register_row(
        registry, card_adv, "format", l_adv,
        tr("settings.lbl_kfx_comp"),
        tr("settings.desc_kfx_comp"),
        kfx_comp_selector,
        cond=lambda: _cur_format(win) == "kfx",
    )

    md_images_selector = PillSelector(
        [
            (tr("settings.opt_md_placeholder"), "placeholder"),
            (tr("settings.opt_md_external"), "external"),
            (tr("settings.opt_md_embedded"), "embedded"),
        ],
        default=win.app_settings.get("markdown_images", "placeholder"),
        callback=win.on_markdown_images_changed,
    )
    _register_row(
        registry, card_adv, "format", l_adv,
        tr("settings.lbl_md_images"),
        tr("settings.desc_md_images"),
        md_images_selector,
        cond=lambda: _cur_format(win) == "md",
    )

    workers_selector = PillSelector(
        [
            (tr("settings.opt_workers_auto"), "auto"),
            ("1", "1"),
            ("2", "2"),
            ("4", "4"),
        ],
        default=str(win.app_settings.get("convert_workers", "auto")),
        callback=win.on_convert_workers_changed,
    )
    _register_row(
        registry, card_adv, "format", l_adv,
        tr("settings.lbl_workers"),
        tr("settings.desc_workers"),
        workers_selector,
    )

    fix_zip_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("fix_zip", "false")),
        callback=lambda v: win.on_fbc_bool_setting_changed("fix_zip", v),
    )
    _register_row(
        registry, card_adv, "format", l_adv,
        tr("settings.lbl_fix_zip"),
        tr("settings.desc_fix_zip"),
        fix_zip_selector,
    )
    s_layout.addWidget(card_adv)
    return _AdvConvertRefs(
        azw3_comp_selector=azw3_comp_selector,
        azw3_apnx_selector=azw3_apnx_selector,
        kfx_comp_selector=kfx_comp_selector,
        md_images_selector=md_images_selector,
        workers_selector=workers_selector,
        fix_zip_selector=fix_zip_selector,
    )


def _build_typography_section(
    win: Any,
    s_layout: QVBoxLayout,
    registry: SettingsBuildRegistry,
) -> _TypographyRefs:
    title = tr("settings.sec_typography")
    card_typo, l_typo = create_section_card(title)
    _register_card(registry, card_typo, "text", title)

    footnotes_mode_selector = PillSelector(
        [
            (tr("settings.opt_fn_mode_default"), "default"),
            (tr("settings.opt_fn_mode_float"), "float"),
            (tr("settings.opt_fn_mode_renum"), "floatRenumbered"),
        ],
        default=str(win.app_settings.get("footnotes_mode", "float")),
        callback=win.on_footnotes_mode_changed,
    )
    _register_row(
        registry, card_typo, "text", l_typo,
        tr("settings.lbl_footnotes_mode"),
        tr("settings.desc_footnotes_mode"),
        footnotes_mode_selector,
    )

    soft_hyphen_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("insert_soft_hyphen", "false")),
        callback=win.on_soft_hyphen_changed,
    )
    _register_row(
        registry, card_typo, "text", l_typo,
        tr("settings.lbl_soft_hyphen"),
        tr("settings.desc_soft_hyphen"),
        soft_hyphen_selector,
    )

    dropcaps_enable_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("dropcaps_enable", "true")),
        callback=win.on_dropcaps_enable_changed,
    )
    _register_row(
        registry, card_typo, "text", l_typo,
        tr("settings.lbl_dropcaps"),
        tr("settings.desc_dropcaps"),
        dropcaps_enable_selector,
    )

    tt_speech_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("text_transform_speech", "false")),
        callback=lambda v: win.on_fbc_bool_setting_changed("text_transform_speech", v),
    )
    _register_row(
        registry, card_typo, "text", l_typo,
        tr("settings.lbl_tt_speech"),
        tr("settings.desc_tt_speech"),
        tt_speech_selector,
    )

    tt_dashes_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("text_transform_dashes", "false")),
        callback=lambda v: win.on_fbc_bool_setting_changed("text_transform_dashes", v),
    )
    _register_row(
        registry, card_typo, "text", l_typo,
        tr("settings.lbl_tt_dashes"),
        tr("settings.desc_tt_dashes"),
        tt_dashes_selector,
    )

    tt_dialogue_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("text_transform_dialogue", "false")),
        callback=lambda v: win.on_fbc_bool_setting_changed("text_transform_dialogue", v),
    )
    _register_row(
        registry, card_typo, "text", l_typo,
        tr("settings.lbl_tt_dialogue"),
        tr("settings.desc_tt_dialogue"),
        tt_dialogue_selector,
    )
    s_layout.addWidget(card_typo)
    return _TypographyRefs(
        footnotes_mode_selector=footnotes_mode_selector,
        soft_hyphen_selector=soft_hyphen_selector,
        dropcaps_enable_selector=dropcaps_enable_selector,
        tt_speech_selector=tt_speech_selector,
        tt_dashes_selector=tt_dashes_selector,
        tt_dialogue_selector=tt_dialogue_selector,
    )


def _build_toc_structure_section(
    win: Any,
    s_layout: QVBoxLayout,
    registry: SettingsBuildRegistry,
) -> _TocStructureRefs:
    title = tr("settings.sec_toc_structure")
    card_toc, l_toc = create_section_card(title)
    _register_card(registry, card_toc, "text", title)

    annotation_enable_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("annotation_enable", "true")),
        callback=lambda v: win.on_fbc_bool_setting_changed("annotation_enable", v),
    )
    _register_row(
        registry, card_toc, "text", l_toc,
        tr("settings.lbl_annotation_enable"),
        tr("settings.desc_annotation_enable"),
        annotation_enable_selector,
    )

    annotation_in_toc_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("annotation_in_toc", "false")),
        callback=lambda v: win.on_fbc_bool_setting_changed("annotation_in_toc", v),
    )
    _register_row(
        registry, card_toc, "text", l_toc,
        tr("settings.lbl_annotation_in_toc"),
        tr("settings.desc_annotation_in_toc"),
        annotation_in_toc_selector,
        cond=lambda: _is_true(win, "annotation_enable", "true"),
    )

    toc_type_selector = PillSelector(
        [
            (tr("settings.opt_toc_type_normal"), "normal"),
            (tr("settings.opt_toc_type_old_kindle"), "old_kindle"),
            (tr("settings.opt_toc_type_flat"), "flat"),
        ],
        default=str(win.app_settings.get("toc_type", "normal")),
        callback=win.on_toc_type_changed,
    )
    _register_row(
        registry, card_toc, "text", l_toc,
        tr("settings.lbl_toc_type"),
        tr("settings.desc_toc_type"),
        toc_type_selector,
    )

    toc_placement_selector = PillSelector(
        [
            (tr("settings.opt_toc_none"), "none"),
            (tr("settings.opt_toc_before"), "before"),
            (tr("settings.opt_toc_after"), "after"),
        ],
        default=str(win.app_settings.get("toc_page_placement", "after")),
        callback=win.on_toc_placement_changed,
    )
    _register_row(
        registry, card_toc, "text", l_toc,
        tr("settings.lbl_toc_placement"),
        tr("settings.desc_toc_placement"),
        toc_placement_selector,
    )

    toc_untitled_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("toc_include_untitled", "false")),
        callback=lambda v: win.on_fbc_bool_setting_changed("toc_include_untitled", v),
    )
    _register_row(
        registry, card_toc, "text", l_toc,
        tr("settings.lbl_toc_untitled"),
        tr("settings.desc_toc_untitled"),
        toc_untitled_selector,
    )

    open_from_cover_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("open_from_cover", "true")),
        callback=lambda v: win.on_fbc_bool_setting_changed("open_from_cover", v),
    )
    _register_row(
        registry, card_toc, "text", l_toc,
        tr("settings.lbl_open_from_cover"),
        tr("settings.desc_open_from_cover"),
        open_from_cover_selector,
    )
    s_layout.addWidget(card_toc)
    return _TocStructureRefs(
        annotation_enable_selector=annotation_enable_selector,
        annotation_in_toc_selector=annotation_in_toc_selector,
        toc_type_selector=toc_type_selector,
        toc_placement_selector=toc_placement_selector,
        toc_untitled_selector=toc_untitled_selector,
        open_from_cover_selector=open_from_cover_selector,
    )


def _build_title_pagemap_section(
    win: Any,
    s_layout: QVBoxLayout,
    registry: SettingsBuildRegistry,
) -> _TitlePageMapRefs:
    title = tr("settings.sec_title_pagemap")
    card_meta, l_meta = create_section_card(title)
    _register_card(registry, card_meta, "text", title)

    meta_translit_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("meta_transliterate", "false")),
        callback=win.on_meta_translit_changed,
    )
    _register_row(
        registry, card_meta, "text", l_meta,
        tr("settings.lbl_meta_translit"),
        tr("settings.desc_meta_translit"),
        meta_translit_selector,
    )

    title_mode = win.app_settings.get("title_template_mode", "filename")
    if title_mode not in ("filename", "custom"):
        title_mode = "filename"
    title_mode_selector = PillSelector(
        [
            (tr("settings.opt_title_filename"), "filename"),
            (tr("settings.opt_fn_custom"), "custom"),
        ],
        default=title_mode,
        callback=win.on_title_template_mode_changed,
    )

    sample_meta = next(iter(win.files_data.values()))["meta"] if getattr(win, "files_data", None) else None
    title_template_builder = FilenameTemplateBuilder(
        initial_tokens=win.app_settings.get("title_template_tokens"),
        output_format=win.app_settings.get("output_format", DEFAULT_OUTPUT_FORMAT),
        sample_meta=sample_meta,
        mode="title",
    )
    title_template_builder.tokens_changed.connect(win.on_title_template_tokens_changed)
    title_template_builder.setVisible(title_mode == "custom")

    _register_row(
        registry, card_meta, "text", l_meta,
        tr("settings.lbl_title_mode"),
        tr("settings.desc_title_mode"),
        title_mode_selector,
        extra_widgets=[
            (title_template_builder, lambda: win.app_settings.get("title_template_mode", "filename") == "custom")
        ],
    )
    l_meta.addWidget(title_template_builder)

    pm_widget = QWidget()
    pm_layout = QHBoxLayout(pm_widget)
    pm_layout.setContentsMargins(0, 0, 0, 0)
    pm_layout.setSpacing(8)
    page_map_enable_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("page_map_enable", "true")),
        callback=lambda v: win.on_fbc_bool_setting_changed("page_map_enable", v),
    )
    pm_layout.addWidget(page_map_enable_selector)

    lbl_pm_size = QLabel(tr("settings.lbl_page_map_size"))
    pm_layout.addWidget(lbl_pm_size)
    page_map_size_edit = QLineEdit(str(win.app_settings.get("page_map_size", "2300")))
    page_map_size_edit.setProperty("mono", True)
    page_map_size_edit.setFixedWidth(64)
    page_map_size_edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
    page_map_size_edit.textEdited.connect(lambda v: win.on_page_map_size_changed(v))
    pm_layout.addWidget(page_map_size_edit)

    lbl_pm_adobe = QLabel(tr("settings.lbl_page_map_adobe_de"))
    pm_layout.addWidget(lbl_pm_adobe)
    page_map_adobe_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("page_map_adobe_de", "false")),
        callback=lambda v: win.on_fbc_bool_setting_changed("page_map_adobe_de", v),
    )
    pm_layout.addWidget(page_map_adobe_selector)

    pm_cond = lambda: _is_true(win, "page_map_enable", "true")  # noqa: E731
    for w in (lbl_pm_size, page_map_size_edit, lbl_pm_adobe, page_map_adobe_selector):
        _register_sub_cond(registry, w, pm_cond)

    _register_row(
        registry, card_meta, "text", l_meta,
        tr("settings.lbl_page_map"),
        tr("settings.desc_page_map"),
        pm_widget,
        stacked=True,
    )
    s_layout.addWidget(card_meta)
    return _TitlePageMapRefs(
        meta_translit_selector=meta_translit_selector,
        title_mode_selector=title_mode_selector,
        title_template_builder=title_template_builder,
        page_map_enable_selector=page_map_enable_selector,
        page_map_size_edit=page_map_size_edit,
        page_map_adobe_selector=page_map_adobe_selector,
    )
