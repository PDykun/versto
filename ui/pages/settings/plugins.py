"""Секция настроек внешних плагинов (категория «AI и плагины», только режим «Студия»)."""

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QWidget,
)

from core.i18n import tr
from ui.pages.settings.common import _register_card, _register_row
from ui.theme import PillSelector, RoundedRowDelegate, create_section_card


def _build_plugins_section(win, s_layout):
    title = tr("plugins.sec_plugins")
    card, lay = create_section_card(title)
    _register_card(win, card, "ai", title, studio_only=True)

    win.plugins_enabled_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("plugins_enabled", "false")),
        callback=win.on_plugins_enabled_changed,
    )
    _register_row(
        win,
        card,
        "ai",
        lay,
        tr("plugins.lbl_plugins_enabled"),
        tr("plugins.desc_plugins_enabled"),
        win.plugins_enabled_selector,
    )

    btn_row = QWidget()
    btn_lay = QHBoxLayout(btn_row)
    btn_lay.setContentsMargins(0, 0, 0, 0)
    btn_lay.setSpacing(8)

    win.btn_plugin_install = QPushButton(tr("plugins.btn_install_zip"))
    win.btn_plugin_install.setObjectName("AccentButton")
    win.btn_plugin_install.setProperty("variant", "primary")
    win.btn_plugin_install.setCursor(Qt.CursorShape.PointingHandCursor)
    win.btn_plugin_install.clicked.connect(win.install_plugin_zip_clicked)
    btn_lay.addWidget(win.btn_plugin_install)

    win.btn_plugin_reload = QPushButton(tr("plugins.btn_reload"))
    win.btn_plugin_reload.setObjectName("SecondaryButton")
    win.btn_plugin_reload.setProperty("variant", "secondary")
    win.btn_plugin_reload.setCursor(Qt.CursorShape.PointingHandCursor)
    win.btn_plugin_reload.clicked.connect(win.reload_plugins_clicked)
    btn_lay.addWidget(win.btn_plugin_reload)

    win.btn_plugin_open_folder = QPushButton(tr("plugins.btn_open_folder"))
    win.btn_plugin_open_folder.setObjectName("SecondaryButton")
    win.btn_plugin_open_folder.setProperty("variant", "secondary")
    win.btn_plugin_open_folder.setCursor(Qt.CursorShape.PointingHandCursor)
    win.btn_plugin_open_folder.clicked.connect(win.open_plugins_folder_clicked)
    btn_lay.addWidget(win.btn_plugin_open_folder)

    win.btn_plugin_remove = QPushButton(tr("plugins.btn_remove"))
    win.btn_plugin_remove.setCursor(Qt.CursorShape.PointingHandCursor)
    win.btn_plugin_remove.setEnabled(False)
    win.btn_plugin_remove.clicked.connect(win.remove_plugin_clicked)
    btn_lay.addWidget(win.btn_plugin_remove)

    win.plugins_table = QTableWidget(0, 5)
    win.plugins_table.setAlternatingRowColors(False)
    win.plugins_table.setShowGrid(False)
    win.plugins_table.setHorizontalHeaderLabels(
        [
            tr("plugins.col_enabled"),
            tr("plugins.col_name"),
            tr("plugins.col_version"),
            tr("plugins.col_capabilities"),
            tr("plugins.col_status"),
        ]
    )
    win.plugins_table.verticalHeader().setVisible(False)
    win.plugins_table.verticalHeader().setDefaultSectionSize(32)
    win.plugins_table_row_delegate = RoundedRowDelegate(win.plugins_table)
    win.plugins_table.setItemDelegate(win.plugins_table_row_delegate)
    win.plugins_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    win.plugins_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    win.plugins_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    win.plugins_table.setMinimumHeight(130)
    win.plugins_table.setMaximumHeight(240)
    if hasattr(win, "on_plugins_selection_changed"):
        win.plugins_table.itemSelectionChanged.connect(win.on_plugins_selection_changed)

    win.lbl_plugins_empty = QLabel(tr("plugins.empty_hint"))
    win.lbl_plugins_empty.setObjectName("RowDesc")
    win.lbl_plugins_empty.setWordWrap(True)

    _register_row(
        win,
        card,
        "ai",
        lay,
        tr("plugins.lbl_installed"),
        tr("plugins.desc_installed"),
        btn_row,
        extra_widgets=[
            (win.plugins_table, lambda: True),
            (win.lbl_plugins_empty, lambda: win.plugins_table.rowCount() == 0),
        ],
    )
    lay.addWidget(win.plugins_table)
    lay.addWidget(win.lbl_plugins_empty)

    win.lbl_plugins_security_warn = QLabel(tr("plugins.security_warning"))
    win.lbl_plugins_security_warn.setObjectName("RowDesc")
    win.lbl_plugins_security_warn.setWordWrap(True)
    win.lbl_plugins_security_warn.setProperty("status", "warn")
    lay.addWidget(win.lbl_plugins_security_warn)

    s_layout.addWidget(card)
    if hasattr(win, "refresh_plugins_table"):
        win.refresh_plugins_table()
