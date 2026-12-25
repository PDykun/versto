"""Секция настроек внешних плагинов (категория «AI и плагины», только режим «Студия»)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from core.i18n import tr
from ui.pages.settings.common import SettingsBuildRegistry, _register_card, _register_row
from ui.theme import PillSelector, RoundedRowDelegate, create_section_card


@dataclass(slots=True)
class _PluginsRefs:
    plugins_enabled_selector: PillSelector
    btn_plugin_install: QPushButton
    btn_plugin_reload: QPushButton
    btn_plugin_open_folder: QPushButton
    btn_plugin_remove: QPushButton
    plugins_table: QTableWidget
    plugins_table_row_delegate: RoundedRowDelegate
    lbl_plugins_empty: QLabel
    lbl_plugins_security_warn: QLabel


def _build_plugins_section(
    win: Any,
    s_layout: QVBoxLayout,
    registry: SettingsBuildRegistry,
) -> _PluginsRefs:
    title = tr("plugins.sec_plugins")
    card, lay = create_section_card(title)
    _register_card(registry, card, "ai", title, studio_only=True)

    plugins_enabled_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("plugins_enabled", "false")),
        callback=win.on_plugins_enabled_changed,
    )
    _register_row(
        registry,
        card,
        "ai",
        lay,
        tr("plugins.lbl_plugins_enabled"),
        tr("plugins.desc_plugins_enabled"),
        plugins_enabled_selector,
    )

    btn_row = QWidget()
    btn_lay = QHBoxLayout(btn_row)
    btn_lay.setContentsMargins(0, 0, 0, 0)
    btn_lay.setSpacing(8)

    btn_plugin_install = QPushButton(tr("plugins.btn_install_zip"))
    btn_plugin_install.setObjectName("AccentButton")
    btn_plugin_install.setProperty("variant", "primary")
    btn_plugin_install.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_plugin_install.clicked.connect(win.install_plugin_zip_clicked)
    btn_lay.addWidget(btn_plugin_install)

    btn_plugin_reload = QPushButton(tr("plugins.btn_reload"))
    btn_plugin_reload.setObjectName("SecondaryButton")
    btn_plugin_reload.setProperty("variant", "secondary")
    btn_plugin_reload.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_plugin_reload.clicked.connect(win.reload_plugins_clicked)
    btn_lay.addWidget(btn_plugin_reload)

    btn_plugin_open_folder = QPushButton(tr("plugins.btn_open_folder"))
    btn_plugin_open_folder.setObjectName("SecondaryButton")
    btn_plugin_open_folder.setProperty("variant", "secondary")
    btn_plugin_open_folder.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_plugin_open_folder.clicked.connect(win.open_plugins_folder_clicked)
    btn_lay.addWidget(btn_plugin_open_folder)

    btn_plugin_remove = QPushButton(tr("plugins.btn_remove"))
    btn_plugin_remove.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_plugin_remove.setEnabled(False)
    btn_plugin_remove.clicked.connect(win.remove_plugin_clicked)
    btn_lay.addWidget(btn_plugin_remove)

    plugins_table = QTableWidget(0, 5)
    plugins_table.setAlternatingRowColors(False)
    plugins_table.setShowGrid(False)
    plugins_table.setHorizontalHeaderLabels(
        [
            tr("plugins.col_enabled"),
            tr("plugins.col_name"),
            tr("plugins.col_version"),
            tr("plugins.col_capabilities"),
            tr("plugins.col_status"),
        ]
    )
    vheader = plugins_table.verticalHeader()
    if vheader is not None:
        vheader.setVisible(False)
        vheader.setDefaultSectionSize(32)
    plugins_table_row_delegate = RoundedRowDelegate(plugins_table)
    plugins_table.setItemDelegate(plugins_table_row_delegate)
    plugins_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    plugins_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    plugins_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    plugins_table.setMinimumHeight(130)
    plugins_table.setMaximumHeight(240)
    if hasattr(win, "on_plugins_selection_changed"):
        plugins_table.itemSelectionChanged.connect(win.on_plugins_selection_changed)

    lbl_plugins_empty = QLabel(tr("plugins.empty_hint"))
    lbl_plugins_empty.setObjectName("RowDesc")
    lbl_plugins_empty.setWordWrap(True)

    _register_row(
        registry,
        card,
        "ai",
        lay,
        tr("plugins.lbl_installed"),
        tr("plugins.desc_installed"),
        btn_row,
        extra_widgets=[
            (plugins_table, lambda: True),
            (lbl_plugins_empty, lambda: plugins_table.rowCount() == 0),
        ],
        stacked=True,
    )
    lay.addWidget(plugins_table)
    lay.addWidget(lbl_plugins_empty)

    lbl_plugins_security_warn = QLabel(tr("plugins.security_warning"))
    lbl_plugins_security_warn.setObjectName("RowDesc")
    lbl_plugins_security_warn.setWordWrap(True)
    lbl_plugins_security_warn.setProperty("status", "warn")
    lay.addWidget(lbl_plugins_security_warn)

    s_layout.addWidget(card)
    return _PluginsRefs(
        plugins_enabled_selector=plugins_enabled_selector,
        btn_plugin_install=btn_plugin_install,
        btn_plugin_reload=btn_plugin_reload,
        btn_plugin_open_folder=btn_plugin_open_folder,
        btn_plugin_remove=btn_plugin_remove,
        plugins_table=plugins_table,
        plugins_table_row_delegate=plugins_table_row_delegate,
        lbl_plugins_empty=lbl_plugins_empty,
        lbl_plugins_security_warn=lbl_plugins_security_warn,
    )
