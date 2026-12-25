"""Категория «Библиотека»: локальная библиотека INPX, user_state.db и полки."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from core.config import get_default_library_output_dir
from core.i18n import tr
from ui.pages.settings.common import SettingsBuildRegistry, _is_true, _register_card, _register_row
from ui.theme import ElidedPathLabel, PillSelector, create_section_card


@dataclass(slots=True)
class _LibrarySettingsRefs:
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


def _build_library_toggle_section(
    win: Any,
    s_layout: QVBoxLayout,
    registry: SettingsBuildRegistry,
) -> _LibrarySettingsRefs:
    title = tr("library.sec_settings")
    card_lib, l_lib = create_section_card(title)
    _register_card(registry, card_lib, "library", title)

    library_enabled_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("library_enabled", "false")),
        callback=win.on_library_enabled_changed,
    )
    _register_row(
        registry, card_lib, "library", l_lib,
        tr("library.lbl_enable"),
        tr("library.desc_enable"),
        library_enabled_selector,
    )

    lib_cond = lambda: _is_true(win, "library_enabled", "false")  # noqa: E731

    lib_out_widget = QWidget()
    lib_out_layout = QHBoxLayout(lib_out_widget)
    lib_out_layout.setContentsMargins(0, 0, 0, 0)
    lib_out_layout.setSpacing(8)

    lib_out_path = str(win.app_settings.get("library_output_dir") or "").strip() or get_default_library_output_dir()
    lbl_library_output_dir = ElidedPathLabel(lib_out_path)
    lbl_library_output_dir.setObjectName("RowDesc")
    lbl_library_output_dir.setProperty("mono", True)
    lib_out_layout.addWidget(lbl_library_output_dir, 1)

    btn_choose_library_output_dir = QPushButton(tr("settings.btn_choose_dir"))
    btn_choose_library_output_dir.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_choose_library_output_dir.clicked.connect(win.choose_library_output_dir)
    lib_out_layout.addWidget(btn_choose_library_output_dir)

    _register_row(
        registry, card_lib, "library", l_lib,
        tr("library.lbl_output_dir"),
        tr("library.desc_output_dir"),
        lib_out_widget,
        cond=lib_cond,
        stacked=True,
    )

    library_metadata_policy_selector = PillSelector(
        [
            (tr("library.meta_policy_library"), "library_priority"),
            (tr("library.meta_policy_fill_missing"), "fill_missing"),
            (tr("library.meta_policy_file"), "file_priority"),
        ],
        default=str(win.app_settings.get("library_metadata_policy", "library_priority")),
        callback=win.on_library_metadata_policy_changed,
    )
    _register_row(
        registry, card_lib, "library", l_lib,
        tr("library.lbl_metadata_policy"),
        tr("library.desc_metadata_policy"),
        library_metadata_policy_selector,
        cond=lib_cond,
        stacked=True,
    )

    ustate_widget = QWidget()
    ustate_layout = QHBoxLayout(ustate_widget)
    ustate_layout.setContentsMargins(0, 0, 0, 0)
    ustate_layout.setSpacing(8)

    default_ustate = os.path.join(getattr(win, "base_dir", "."), "user_state.db")
    cur_ustate = str(win.app_settings.get("user_state_db_path") or "").strip() or default_ustate
    lbl_user_state_db_path = ElidedPathLabel(cur_ustate)
    lbl_user_state_db_path.setObjectName("RowDesc")
    lbl_user_state_db_path.setProperty("mono", True)
    ustate_layout.addWidget(lbl_user_state_db_path, 1)

    btn_choose_user_state_db = QPushButton(tr("library.btn_choose_db"))
    btn_choose_user_state_db.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_choose_user_state_db.clicked.connect(win.choose_user_state_db_clicked)
    ustate_layout.addWidget(btn_choose_user_state_db)

    btn_default_user_state_db = QPushButton(tr("library.btn_default_db"))
    btn_default_user_state_db.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_default_user_state_db.clicked.connect(win.reset_user_state_db_default_clicked)
    ustate_layout.addWidget(btn_default_user_state_db)

    _register_row(
        registry, card_lib, "library", l_lib,
        tr("library.lbl_user_state_db"),
        tr("library.desc_user_state_db"),
        ustate_widget,
        cond=lib_cond,
        stacked=True,
    )

    backup_widget = QWidget()
    backup_layout = QGridLayout(backup_widget)
    backup_layout.setContentsMargins(0, 0, 0, 0)
    backup_layout.setHorizontalSpacing(8)
    backup_layout.setVerticalSpacing(6)

    btn_user_state_export_json = QPushButton(tr("library.btn_export_json"))
    btn_user_state_export_json.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_user_state_export_json.clicked.connect(win.export_user_state_json_clicked)
    backup_layout.addWidget(btn_user_state_export_json, 0, 0)

    btn_user_state_import_json = QPushButton(tr("library.btn_import_json"))
    btn_user_state_import_json.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_user_state_import_json.clicked.connect(win.import_user_state_json_clicked)
    backup_layout.addWidget(btn_user_state_import_json, 0, 1)

    btn_user_state_export_csv = QPushButton(tr("library.btn_export_csv"))
    btn_user_state_export_csv.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_user_state_export_csv.clicked.connect(win.export_user_state_csv_clicked)
    backup_layout.addWidget(btn_user_state_export_csv, 1, 0)

    btn_user_state_export_md = QPushButton(tr("library.btn_export_highlights_md"))
    btn_user_state_export_md.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_user_state_export_md.clicked.connect(win.export_highlights_markdown_clicked)
    backup_layout.addWidget(btn_user_state_export_md, 1, 1)

    _register_row(
        registry, card_lib, "library", l_lib,
        tr("library.lbl_user_state_backup"),
        tr("library.desc_user_state_backup"),
        backup_widget,
        cond=lib_cond,
        stacked=True,
    )

    btn_manage_shelves = QPushButton(tr("library.btn_manage_shelves"))
    btn_manage_shelves.setObjectName("SecondaryButton")
    btn_manage_shelves.setProperty("variant", "secondary")
    btn_manage_shelves.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_manage_shelves.clicked.connect(win.manage_shelves_clicked)
    _register_row(
        registry, card_lib, "library", l_lib,
        tr("library.lbl_shelves_manage"),
        tr("library.desc_shelves_manage"),
        btn_manage_shelves,
        cond=lib_cond,
    )
    s_layout.addWidget(card_lib)
    return _LibrarySettingsRefs(
        library_enabled_selector=library_enabled_selector,
        lbl_library_output_dir=lbl_library_output_dir,
        btn_choose_library_output_dir=btn_choose_library_output_dir,
        library_metadata_policy_selector=library_metadata_policy_selector,
        lbl_user_state_db_path=lbl_user_state_db_path,
        btn_choose_user_state_db=btn_choose_user_state_db,
        btn_default_user_state_db=btn_default_user_state_db,
        btn_user_state_export_json=btn_user_state_export_json,
        btn_user_state_import_json=btn_user_state_import_json,
        btn_user_state_export_csv=btn_user_state_export_csv,
        btn_user_state_export_md=btn_user_state_export_md,
        btn_manage_shelves=btn_manage_shelves,
    )
