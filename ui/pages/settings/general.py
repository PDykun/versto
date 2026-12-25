"""Категория «Основные»: внешний вид, язык, пресеты и сохранение файлов."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QMenu, QPushButton, QVBoxLayout, QWidget

from core.config import UI_MODE_BASIC, UI_MODE_STUDIO, normalize_ui_mode
from core.i18n import LOCALE, get_theme_choices, tr
from ui.pages.settings.common import SettingsBuildRegistry, _register_card, _register_row
from ui.theme import ElidedPathLabel, FormatComboBox, PillSelector, create_section_card


@dataclass(slots=True)
class _AppearanceRefs:
    ui_mode_selector: PillSelector
    theme_selector: PillSelector
    lang_selector: PillSelector
    btn_run_setup_wizard: QPushButton


@dataclass(slots=True)
class _PresetsRefs:
    user_preset_combo: FormatComboBox
    btn_preset_apply: QPushButton
    btn_preset_save: QPushButton
    preset_more_menu: QMenu
    btn_preset_delete: QAction | None
    btn_preset_restore: QAction | None
    btn_preset_export: QAction | None
    btn_preset_import: QAction | None
    btn_preset_more: QPushButton


@dataclass(slots=True)
class _SaveRefs:
    save_mode_selector: PillSelector
    lbl_custom_dir: QLabel
    btn_choose_dir: QPushButton


def _build_appearance_section(
    win: Any,
    s_layout: QVBoxLayout,
    registry: SettingsBuildRegistry,
) -> _AppearanceRefs:
    title = tr("settings.sec_appearance")
    card_theme, l_theme = create_section_card(title)
    _register_card(registry, card_theme, "general", title)

    ui_mode_selector = PillSelector(
        [
            (tr("settings.opt_ui_mode_basic"), UI_MODE_BASIC),
            (tr("settings.opt_ui_mode_studio"), UI_MODE_STUDIO),
        ],
        default=normalize_ui_mode(win.app_settings.get("ui_mode"), default=UI_MODE_STUDIO),
        callback=lambda val: win.apply_ui_mode(val, save=True, notify_watch=True),
    )
    _register_row(
        registry, card_theme, "general", l_theme,
        tr("settings.lbl_ui_mode"),
        tr("settings.desc_ui_mode"),
        ui_mode_selector,
    )

    theme_selector = PillSelector(
        get_theme_choices(),
        default=win.app_settings.get("theme", "Modern"),
        callback=win.apply_theme,
    )
    _register_row(
        registry, card_theme, "general", l_theme,
        tr("settings.lbl_theme"),
        tr("settings.desc_theme"),
        theme_selector,
    )

    lang_selector = PillSelector(
        LOCALE.discover_locales(),
        default=win.app_settings.get("language", LOCALE.lang_code),
        callback=win.apply_language,
    )
    _register_row(
        registry, card_theme, "general", l_theme,
        tr("settings.lbl_language"),
        tr("settings.desc_language"),
        lang_selector,
    )

    btn_run_setup_wizard = QPushButton(tr("settings.btn_run_wizard"))
    btn_run_setup_wizard.setObjectName("SecondaryButton")
    btn_run_setup_wizard.setProperty("variant", "secondary")
    btn_run_setup_wizard.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_run_setup_wizard.clicked.connect(lambda: win.open_first_run_wizard(is_first_run=False))
    _register_row(
        registry, card_theme, "general", l_theme,
        tr("settings.lbl_setup_wizard"),
        tr("settings.desc_setup_wizard"),
        btn_run_setup_wizard,
    )
    s_layout.addWidget(card_theme)
    return _AppearanceRefs(
        ui_mode_selector=ui_mode_selector,
        theme_selector=theme_selector,
        lang_selector=lang_selector,
        btn_run_setup_wizard=btn_run_setup_wizard,
    )


def _build_presets_section(
    win: Any,
    s_layout: QVBoxLayout,
    registry: SettingsBuildRegistry,
) -> _PresetsRefs:
    title = tr("settings.sec_presets")
    card_presets, l_presets = create_section_card(title)
    _register_card(registry, card_presets, "general", title)

    preset_ctrl = QWidget()
    preset_ctrl_layout = QHBoxLayout(preset_ctrl)
    preset_ctrl_layout.setContentsMargins(0, 0, 0, 0)
    preset_ctrl_layout.setSpacing(8)

    user_preset_combo = FormatComboBox()
    user_preset_combo.setMinimumWidth(160)
    preset_ctrl_layout.addWidget(user_preset_combo, 1)

    btn_preset_apply = QPushButton(tr("settings.btn_preset_apply"))
    btn_preset_apply.setObjectName("AccentButton")
    btn_preset_apply.setProperty("variant", "primary")
    btn_preset_apply.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_preset_apply.clicked.connect(win.apply_user_preset_clicked)
    preset_ctrl_layout.addWidget(btn_preset_apply)

    btn_preset_save = QPushButton(tr("settings.btn_preset_save"))
    btn_preset_save.setObjectName("SecondaryButton")
    btn_preset_save.setProperty("variant", "secondary")
    btn_preset_save.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_preset_save.clicked.connect(win.save_user_preset_clicked)
    preset_ctrl_layout.addWidget(btn_preset_save)

    preset_more_menu = QMenu(preset_ctrl)
    btn_preset_delete = preset_more_menu.addAction(tr("settings.btn_preset_delete"))
    if btn_preset_delete is not None:
        btn_preset_delete.triggered.connect(win.delete_user_preset_clicked)

    btn_preset_restore = preset_more_menu.addAction(tr("settings.btn_preset_restore"))
    if btn_preset_restore is not None:
        btn_preset_restore.triggered.connect(win.restore_user_preset_clicked)

    preset_more_menu.addSeparator()

    btn_preset_export = preset_more_menu.addAction(tr("settings.btn_preset_export"))
    if btn_preset_export is not None:
        btn_preset_export.triggered.connect(win.export_user_preset_clicked)

    btn_preset_import = preset_more_menu.addAction(tr("settings.btn_preset_import"))
    if btn_preset_import is not None:
        btn_preset_import.triggered.connect(win.import_user_preset_clicked)

    btn_preset_more = QPushButton("⋯")
    btn_preset_more.setFixedWidth(36)
    btn_preset_more.setStyleSheet("padding: 0px;")
    btn_preset_more.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_preset_more.setToolTip(tr("settings.btn_preset_more_tip"))
    btn_preset_more.clicked.connect(
        lambda: preset_more_menu.exec(
            btn_preset_more.mapToGlobal(btn_preset_more.rect().bottomLeft())
        )
    )
    preset_ctrl_layout.addWidget(btn_preset_more)

    _register_row(
        registry, card_presets, "general", l_presets,
        tr("settings.lbl_user_preset"),
        tr("settings.desc_user_preset"),
        preset_ctrl,
        stacked=True,
    )
    s_layout.addWidget(card_presets)
    if hasattr(win, "_update_preset_buttons_state"):
        user_preset_combo.currentIndexChanged.connect(lambda _idx: win._update_preset_buttons_state())
    if hasattr(win, "on_user_preset_activated"):
        user_preset_combo.activated.connect(win.on_user_preset_activated)
    return _PresetsRefs(
        user_preset_combo=user_preset_combo,
        btn_preset_apply=btn_preset_apply,
        btn_preset_save=btn_preset_save,
        preset_more_menu=preset_more_menu,
        btn_preset_delete=btn_preset_delete,
        btn_preset_restore=btn_preset_restore,
        btn_preset_export=btn_preset_export,
        btn_preset_import=btn_preset_import,
        btn_preset_more=btn_preset_more,
    )


def _build_save_section(
    win: Any,
    s_layout: QVBoxLayout,
    registry: SettingsBuildRegistry,
) -> _SaveRefs:
    title = tr("settings.sec_save")
    card_save, l_save = create_section_card(title)
    _register_card(registry, card_save, "general", title)

    save_options = [
        (tr("settings.opt_save_source"), "source"),
        (tr("settings.opt_save_custom"), "custom"),
    ]
    save_mode_selector = PillSelector(
        save_options,
        default=win.app_settings.get("save_mode", "source"),
        callback=win.on_save_mode_changed,
    )
    _register_row(
        registry, card_save, "general", l_save,
        tr("settings.lbl_save_mode"),
        tr("settings.desc_save_mode"),
        save_mode_selector,
    )

    dir_widget = QWidget()
    dir_layout = QHBoxLayout(dir_widget)
    dir_layout.setContentsMargins(0, 0, 0, 0)
    dir_layout.setSpacing(8)

    lbl_custom_dir = ElidedPathLabel(win.app_settings.get("custom_output_dir", os.path.expanduser("~")))
    lbl_custom_dir.setObjectName("RowDesc")
    lbl_custom_dir.setProperty("mono", True)
    dir_layout.addWidget(lbl_custom_dir, 1)

    btn_choose_dir = QPushButton(tr("settings.btn_choose_dir"))
    btn_choose_dir.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_choose_dir.clicked.connect(win.choose_custom_output_dir)
    btn_choose_dir.setEnabled(win.app_settings.get("save_mode") == "custom")
    dir_layout.addWidget(btn_choose_dir)

    _register_row(
        registry, card_save, "general", l_save,
        tr("settings.lbl_custom_dir"),
        tr("settings.desc_custom_dir"),
        dir_widget,
        cond=lambda: win.app_settings.get("save_mode", "source") == "custom",
        stacked=True,
    )
    s_layout.addWidget(card_save)
    return _SaveRefs(
        save_mode_selector=save_mode_selector,
        lbl_custom_dir=lbl_custom_dir,
        btn_choose_dir=btn_choose_dir,
    )
