"""Категория «Автоконвертация и поиск»: трей, Watch Folders и поиск метаданных."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from core.autostart import is_autostart_supported
from core.config import is_secure_password_storage_available
from core.i18n import tr
from core.metadata_lookup import DEFAULT_PROVIDER_ORDER
from core.metadata_providers import (
    get_metadata_provider_labels,
    list_metadata_provider_ids,
)
from ui.pages.settings.common import (
    SettingsBuildRegistry,
    _active_metadata_providers,
    _get_settings_refs,
    _is_true,
    _register_card,
    _register_row,
)
from ui.theme import PillSelector, RoundedRowDelegate, create_section_card

if TYPE_CHECKING:
    from ui.pages.refs import SettingsPageRefs


@dataclass(slots=True)
class _WatchFolderRefs:
    tray_enabled_selector: PillSelector
    tray_minimize_selector: PillSelector
    tray_hide_dock_selector: PillSelector | None
    autostart_selector: PillSelector | None
    watch_notify_selector: PillSelector
    btn_watch_add: QPushButton
    btn_watch_edit: QPushButton
    btn_watch_delete: QPushButton
    watch_table: QTableWidget
    watch_table_row_delegate: RoundedRowDelegate


@dataclass(slots=True)
class _MetadataLookupRefs:
    lookup_providers_layout: QGridLayout
    lookup_provider_checks: dict[str, QCheckBox]
    google_books_key_edit: QLineEdit
    opds_url_edit: QLineEdit
    opds_user_edit: QLineEdit
    opds_pass_edit: QLineEdit
    comicvine_key_edit: QLineEdit
    metron_user_edit: QLineEdit
    metron_pass_edit: QLineEdit


def _build_watch_folder_section(
    win: Any,
    s_layout: QVBoxLayout,
    registry: SettingsBuildRegistry,
) -> _WatchFolderRefs:
    title = tr("watch.sec_watch_tray")
    card_watch, l_watch = create_section_card(title)
    _register_card(registry, card_watch, "automation", title, studio_only=True)

    tray_enabled_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("tray_enabled", "false")),
        callback=win.on_tray_enabled_changed,
    )
    _register_row(
        registry, card_watch, "automation", l_watch,
        tr("watch.lbl_tray_enabled"),
        tr("watch.desc_tray_enabled"),
        tray_enabled_selector,
    )

    tray_cond = lambda: _is_true(win, "tray_enabled", "false")  # noqa: E731

    tray_minimize_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("tray_minimize_on_close", "false")),
        callback=win.on_tray_minimize_on_close_changed,
    )
    _register_row(
        registry, card_watch, "automation", l_watch,
        tr("watch.lbl_tray_minimize"),
        tr("watch.desc_tray_minimize"),
        tray_minimize_selector,
        cond=tray_cond,
    )

    tray_hide_dock_selector: PillSelector | None = None
    if sys.platform == "darwin":
        tray_hide_dock_selector = PillSelector(
            [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
            default=str(win.app_settings.get("tray_hide_dock_macos", "false")),
            callback=win.on_tray_hide_dock_changed,
        )
        _register_row(
            registry, card_watch, "automation", l_watch,
            tr("watch.lbl_hide_dock"),
            tr("watch.desc_hide_dock"),
            tray_hide_dock_selector,
            cond=tray_cond,
        )

    autostart_selector: PillSelector | None = None
    if is_autostart_supported():
        autostart_selector = PillSelector(
            [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
            default=str(win.app_settings.get("autostart_enabled", "false")),
            callback=win.on_autostart_changed,
        )
        _register_row(
            registry, card_watch, "automation", l_watch,
            tr("watch.lbl_autostart"),
            tr("watch.desc_autostart"),
            autostart_selector,
            cond=tray_cond,
        )

    watch_notify_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("watch_notifications_enabled", "true")),
        callback=win.on_watch_notifications_changed,
    )
    _register_row(
        registry, card_watch, "automation", l_watch,
        tr("watch.lbl_notifications"),
        tr("watch.desc_notifications"),
        watch_notify_selector,
    )

    watch_btn_row = QWidget()
    watch_btn_lay = QHBoxLayout(watch_btn_row)
    watch_btn_lay.setContentsMargins(0, 0, 0, 0)
    watch_btn_lay.setSpacing(8)

    btn_watch_add = QPushButton(tr("watch.btn_add"))
    btn_watch_add.setObjectName("AccentButton")
    btn_watch_add.setProperty("variant", "primary")
    btn_watch_add.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_watch_add.clicked.connect(win.add_watch_folder_clicked)
    watch_btn_lay.addWidget(btn_watch_add)

    btn_watch_edit = QPushButton(tr("watch.btn_edit"))
    btn_watch_edit.setObjectName("SecondaryButton")
    btn_watch_edit.setProperty("variant", "secondary")
    btn_watch_edit.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_watch_edit.clicked.connect(win.edit_watch_folder_clicked)
    watch_btn_lay.addWidget(btn_watch_edit)

    btn_watch_delete = QPushButton(tr("watch.btn_delete"))
    btn_watch_delete.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_watch_delete.clicked.connect(win.delete_watch_folder_clicked)
    watch_btn_lay.addWidget(btn_watch_delete)

    watch_table = QTableWidget(0, 6)
    watch_table.setAlternatingRowColors(False)
    watch_table.setShowGrid(False)
    watch_table.setHorizontalHeaderLabels([
        tr("watch.col_enabled"),
        tr("watch.col_name"),
        tr("watch.col_folder"),
        tr("watch.col_preset"),
        tr("watch.col_delivery"),
        tr("watch.col_status"),
    ])
    vheader = watch_table.verticalHeader()
    if vheader is not None:
        vheader.setVisible(False)
        vheader.setDefaultSectionSize(32)
    watch_table_row_delegate = RoundedRowDelegate(watch_table)
    watch_table.setItemDelegate(watch_table_row_delegate)
    watch_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    watch_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    watch_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    watch_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    watch_table.customContextMenuRequested.connect(win.on_watch_table_context_menu)
    watch_table.setMinimumHeight(130)
    watch_table.setMaximumHeight(220)
    watch_table.doubleClicked.connect(lambda _idx: win.edit_watch_folder_clicked())

    _register_row(
        registry, card_watch, "automation", l_watch,
        tr("watch.lbl_folders_list"),
        tr("watch.desc_folders_list"),
        watch_btn_row,
        extra_widgets=[(watch_table, lambda: True)],
    )
    l_watch.addWidget(watch_table)

    s_layout.addWidget(card_watch)
    return _WatchFolderRefs(
        tray_enabled_selector=tray_enabled_selector,
        tray_minimize_selector=tray_minimize_selector,
        tray_hide_dock_selector=tray_hide_dock_selector,
        autostart_selector=autostart_selector,
        watch_notify_selector=watch_notify_selector,
        btn_watch_add=btn_watch_add,
        btn_watch_edit=btn_watch_edit,
        btn_watch_delete=btn_watch_delete,
        watch_table=watch_table,
        watch_table_row_delegate=watch_table_row_delegate,
    )


def refresh_metadata_provider_checks(
    win: Any,
    *,
    refs: SettingsPageRefs | None = None,
    layout: QGridLayout | None = None,
    checks_out: dict[str, QCheckBox] | None = None,
) -> None:
    """Перестраивает сетку чекбоксов провайдеров метаданных (включая плагины)."""
    srefs = _get_settings_refs(win, refs)
    prov_layout = layout if layout is not None else (srefs.lookup_providers_layout if srefs is not None else None)
    if prov_layout is None:
        return
    while prov_layout.count():
        item = prov_layout.takeAt(0)
        w = item.widget() if item is not None else None
        if w is not None:
            w.setParent(None)
            w.deleteLater()

    active_provs = _active_metadata_providers(win)
    prov_labels = get_metadata_provider_labels()
    ordered_provs = list(DEFAULT_PROVIDER_ORDER) + [
        pid for pid in list_metadata_provider_ids(include_plugins=True)
        if pid not in DEFAULT_PROVIDER_ORDER
    ]
    target_checks = checks_out if checks_out is not None else (
        srefs.lookup_provider_checks if srefs is not None else {}
    )
    target_checks.clear()
    cols_per_row = 5
    for idx, pid in enumerate(ordered_provs):
        label = prov_labels.get(pid, pid)
        chk = QCheckBox(label)
        chk.setChecked(pid in active_provs)
        chk.setCursor(Qt.CursorShape.PointingHandCursor)
        chk.toggled.connect(lambda checked, p=pid: win.on_metadata_provider_toggled(p, checked))
        prov_layout.addWidget(chk, idx // cols_per_row, idx % cols_per_row)
        target_checks[pid] = chk


def _build_metadata_lookup_section(
    win: Any,
    s_layout: QVBoxLayout,
    registry: SettingsBuildRegistry,
) -> _MetadataLookupRefs:
    title = tr("settings.sec_metadata_lookup")
    card_lookup, l_lookup = create_section_card(title)
    _register_card(registry, card_lookup, "automation", title)

    prov_widget = QWidget()
    prov_layout = QGridLayout(prov_widget)
    prov_layout.setContentsMargins(0, 0, 0, 0)
    prov_layout.setHorizontalSpacing(14)
    prov_layout.setVerticalSpacing(4)
    lookup_provider_checks: dict[str, QCheckBox] = {}
    refresh_metadata_provider_checks(win, layout=prov_layout, checks_out=lookup_provider_checks)

    _register_row(
        registry, card_lookup, "automation", l_lookup,
        tr("settings.lbl_lookup_providers"),
        tr("settings.desc_lookup_providers"),
        prov_widget,
        stacked=True,
    )

    google_books_key_edit = QLineEdit(str(win.app_settings.get("google_books_api_key", "")))
    google_books_key_edit.setPlaceholderText(tr("settings.ph_google_books_key"))
    google_books_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
    google_books_key_edit.setMinimumWidth(260)
    google_books_key_edit.textChanged.connect(win.on_google_books_key_changed)
    _register_row(
        registry, card_lookup, "automation", l_lookup,
        tr("settings.lbl_google_books_key"),
        tr("settings.desc_google_books_key"),
        google_books_key_edit,
        cond=lambda: "googlebooks" in _active_metadata_providers(win),
    )

    opds_cond = lambda: "opds" in _active_metadata_providers(win)  # noqa: E731

    opds_url_edit = QLineEdit(str(win.app_settings.get("opds_url", "")))
    opds_url_edit.setPlaceholderText(tr("settings.ph_opds_url"))
    opds_url_edit.setMinimumWidth(280)
    opds_url_edit.textChanged.connect(lambda v: win.on_opds_field_changed("opds_url", v))
    _register_row(
        registry, card_lookup, "automation", l_lookup,
        tr("settings.lbl_opds_url"),
        tr("settings.desc_opds_url"),
        opds_url_edit,
        cond=opds_cond,
    )

    opds_auth_widget = QWidget()
    opds_auth_layout = QHBoxLayout(opds_auth_widget)
    opds_auth_layout.setContentsMargins(0, 0, 0, 0)
    opds_auth_layout.setSpacing(8)

    opds_user_edit = QLineEdit(str(win.app_settings.get("opds_username", "")))
    opds_user_edit.setPlaceholderText(tr("settings.ph_opds_user"))
    opds_user_edit.setFixedWidth(160)
    opds_user_edit.textChanged.connect(lambda v: win.on_opds_field_changed("opds_username", v))
    opds_auth_layout.addWidget(opds_user_edit)

    opds_pass_edit = QLineEdit(str(win.app_settings.get("opds_password", "")))
    opds_pass_edit.setPlaceholderText(tr("settings.ph_opds_pass"))
    opds_pass_edit.setEchoMode(QLineEdit.EchoMode.Password)
    opds_pass_edit.setFixedWidth(160)
    opds_pass_edit.textChanged.connect(lambda v: win.on_opds_field_changed("opds_password", v))
    opds_auth_layout.addWidget(opds_pass_edit)

    _register_row(
        registry, card_lookup, "automation", l_lookup,
        tr("settings.lbl_opds_auth"),
        tr("settings.desc_opds_auth"),
        opds_auth_widget,
        cond=opds_cond,
    )

    comicvine_key_edit = QLineEdit(str(win.app_settings.get("comicvine_api_key", "")))
    comicvine_key_edit.setPlaceholderText(tr("settings.ph_comicvine_key"))
    comicvine_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
    comicvine_key_edit.setMinimumWidth(260)
    comicvine_key_edit.textChanged.connect(win.on_comicvine_key_changed)
    _register_row(
        registry, card_lookup, "automation", l_lookup,
        tr("settings.lbl_comicvine_key"),
        tr("settings.desc_comicvine_key"),
        comicvine_key_edit,
        cond=lambda: "comicvine" in _active_metadata_providers(win),
    )

    metron_auth_widget = QWidget()
    metron_auth_layout = QHBoxLayout(metron_auth_widget)
    metron_auth_layout.setContentsMargins(0, 0, 0, 0)
    metron_auth_layout.setSpacing(8)

    metron_user_edit = QLineEdit(str(win.app_settings.get("metron_username", "")))
    metron_user_edit.setPlaceholderText(tr("settings.ph_metron_user"))
    metron_user_edit.setFixedWidth(160)
    metron_user_edit.textChanged.connect(lambda v: win.on_metron_field_changed("metron_username", v))
    metron_auth_layout.addWidget(metron_user_edit)

    metron_pass_edit = QLineEdit(str(win.app_settings.get("metron_password", "")))
    metron_pass_edit.setPlaceholderText(tr("settings.ph_metron_pass"))
    metron_pass_edit.setEchoMode(QLineEdit.EchoMode.Password)
    metron_pass_edit.setFixedWidth(160)
    metron_pass_edit.textChanged.connect(lambda v: win.on_metron_field_changed("metron_password", v))
    metron_auth_layout.addWidget(metron_pass_edit)

    _register_row(
        registry, card_lookup, "automation", l_lookup,
        tr("settings.lbl_metron_auth"),
        tr("settings.desc_metron_auth"),
        metron_auth_widget,
        cond=lambda: "metron" in _active_metadata_providers(win),
    )

    if not is_secure_password_storage_available():
        lbl_lookup_kr_warn = QLabel(tr("settings.lookup_keyring_warning"))
        lbl_lookup_kr_warn.setObjectName("RowDesc")
        lbl_lookup_kr_warn.setWordWrap(True)
        lbl_lookup_kr_warn.setProperty("status", "warn")
        l_lookup.addWidget(lbl_lookup_kr_warn)

    s_layout.addWidget(card_lookup)
    return _MetadataLookupRefs(
        lookup_providers_layout=prov_layout,
        lookup_provider_checks=lookup_provider_checks,
        google_books_key_edit=google_books_key_edit,
        opds_url_edit=opds_url_edit,
        opds_user_edit=opds_user_edit,
        opds_pass_edit=opds_pass_edit,
        comicvine_key_edit=comicvine_key_edit,
        metron_user_edit=metron_user_edit,
        metron_pass_edit=metron_pass_edit,
    )
