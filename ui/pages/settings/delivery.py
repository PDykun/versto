"""Категория «Доставка»: синхронизация с ридером, LAN/OPDS-сервер и отправка по Email."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from core.config import is_secure_password_storage_available
from core.i18n import tr
from ui.pages.settings.common import (
    SettingsBuildRegistry,
    _is_true,
    _register_card,
    _register_row,
    _register_sub_cond,
)
from ui.theme import FormatComboBox, PillSelector, create_section_card


@dataclass(slots=True)
class _DeviceSyncRefs:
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


@dataclass(slots=True)
class _LanServerRefs:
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


@dataclass(slots=True)
class _ClipperRefs:
    clipper_enabled_selector: PillSelector
    lbl_clipper_settings_status: QLabel
    clipper_action_selector: PillSelector
    clipper_images_selector: PillSelector
    clipper_token_edit: QLineEdit
    btn_clipper_copy_token: QPushButton
    btn_clipper_regen_token: QPushButton
    clipper_allow_lan_selector: PillSelector


@dataclass(slots=True)
class _FeedsSettingsRefs:
    feeds_auto_refresh_selector: PillSelector
    feeds_refresh_interval_combo: FormatComboBox
    feeds_reader_font_scale_combo: FormatComboBox


@dataclass(slots=True)
class _EmailRefs:
    email_auto_selector: PillSelector
    smtp_host_edit: QLineEdit
    smtp_port_edit: QLineEdit
    smtp_sec_selector: PillSelector
    smtp_user_edit: QLineEdit
    smtp_pass_edit: QLineEdit
    email_from_edit: QLineEdit
    email_to_edit: QLineEdit
    btn_test_email: QPushButton


def _add_sync_local_and_kobo_rows(
    win: Any,
    card_sync: QWidget,
    l_sync: QVBoxLayout,
    registry: SettingsBuildRegistry,
    sync_mode: str,
    cur_sync_mode: Any,
) -> tuple[QLineEdit, QPushButton, QPushButton, PillSelector, PillSelector, PillSelector]:
    """Добавляет строки пути назначения (MTP/USB/Folder) и Kobo DB (KoboReader.sqlite)."""
    sync_tgt_widget = QWidget()
    sync_tgt_layout = QHBoxLayout(sync_tgt_widget)
    sync_tgt_layout.setContentsMargins(0, 0, 0, 0)
    sync_tgt_layout.setSpacing(8)
    device_sync_target_edit = QLineEdit(str(win.app_settings.get("device_sync_target", "documents/books")))
    device_sync_target_edit.setProperty("mono", True)
    device_sync_target_edit.setMinimumWidth(180)
    device_sync_target_edit.textChanged.connect(win.on_device_sync_target_changed)
    sync_tgt_layout.addWidget(device_sync_target_edit, 1)

    btn_choose_sync_target = QPushButton(tr("settings.btn_choose_dir"))
    btn_choose_sync_target.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_choose_sync_target.setAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips, True)
    btn_choose_sync_target.setEnabled(sync_mode == "folder")
    btn_choose_sync_target.setToolTip(
        tr("settings.dlg_choose_sync_dir") if sync_mode == "folder" else tr("settings.tip_choose_sync_dir_mtp")
    )
    btn_choose_sync_target.clicked.connect(win.choose_device_sync_target_dir)
    sync_tgt_layout.addWidget(btn_choose_sync_target)

    btn_detect_sync_target = QPushButton(tr("settings.btn_detect_reader"))
    btn_detect_sync_target.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_detect_sync_target.clicked.connect(win.detect_device_sync_target_clicked)
    sync_tgt_layout.addWidget(btn_detect_sync_target)

    _register_row(
        registry, card_sync, "delivery", l_sync,
        tr("settings.lbl_sync_target"),
        tr("settings.desc_sync_target"),
        sync_tgt_widget,
        cond=lambda: cur_sync_mode() in ("mtp", "usb", "folder"),
        stacked=True,
    )

    kobo_mode_cond = lambda: cur_sync_mode() in ("usb", "folder")  # noqa: E731
    kobo_on_cond = lambda: kobo_mode_cond() and _is_true(win, "kobo_db_sync_enabled", "true")  # noqa: E731

    kobo_db_enabled_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("kobo_db_sync_enabled", "true")),
        callback=lambda v: win.on_kobo_db_field_changed("kobo_db_sync_enabled", v),
    )
    _register_row(
        registry, card_sync, "delivery", l_sync,
        tr("settings.lbl_kobo_db_enable"),
        tr("settings.desc_kobo_db_enable"),
        kobo_db_enabled_selector,
        cond=kobo_mode_cond,
    )

    kobo_shelf_mode_selector = PillSelector(
        [
            (tr("settings.opt_kobo_shelf_off"), "off"),
            (tr("settings.opt_kobo_shelf_series"), "series"),
            (tr("settings.opt_kobo_shelf_genre"), "genre"),
            (tr("settings.opt_kobo_shelf_both"), "series_and_genre"),
        ],
        default=str(win.app_settings.get("kobo_shelf_mode", "series")),
        callback=lambda v: win.on_kobo_db_field_changed("kobo_shelf_mode", v),
    )
    _register_row(
        registry, card_sync, "delivery", l_sync,
        tr("settings.lbl_kobo_shelf_mode"),
        tr("settings.desc_kobo_shelf_mode"),
        kobo_shelf_mode_selector,
        cond=kobo_on_cond,
    )

    kobo_first_plug_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("kobo_write_series_first_plug", "true")),
        callback=lambda v: win.on_kobo_db_field_changed("kobo_write_series_first_plug", v),
    )
    _register_row(
        registry, card_sync, "delivery", l_sync,
        tr("settings.lbl_kobo_first_plug"),
        tr("settings.desc_kobo_first_plug"),
        kobo_first_plug_selector,
        cond=kobo_on_cond,
    )
    return (
        device_sync_target_edit,
        btn_choose_sync_target,
        btn_detect_sync_target,
        kobo_db_enabled_selector,
        kobo_shelf_mode_selector,
        kobo_first_plug_selector,
    )


def _add_sync_remarkable_rows(
    win: Any,
    card_sync: QWidget,
    l_sync: QVBoxLayout,
    registry: SettingsBuildRegistry,
    cur_sync_mode: Any,
    cur_rm_transport: Any,
) -> tuple[
    PillSelector,
    QLineEdit,
    QLineEdit,
    QLineEdit,
    QLineEdit,
    QLineEdit,
    QPushButton,
    PillSelector,
    QLineEdit,
    QLineEdit,
    QPushButton,
]:
    """Добавляет строки настроек reMarkable (USB Web / SSH / Cloud API)."""
    rm_cond = lambda: cur_sync_mode() == "remarkable"  # noqa: E731
    remarkable_transport_selector = PillSelector(
        [
            (tr("settings.opt_rm_usb_web"), "usb_web"),
            (tr("settings.opt_rm_ssh"), "ssh"),
            (tr("settings.opt_rm_cloud"), "cloud"),
        ],
        default=cur_rm_transport(),
        callback=lambda v: win.on_remarkable_field_changed("remarkable_transport", v),
    )
    _register_row(
        registry, card_sync, "delivery", l_sync,
        tr("settings.lbl_rm_transport"),
        tr("settings.desc_rm_transport"),
        remarkable_transport_selector,
        cond=rm_cond,
    )

    rm_host_widget = QWidget()
    rm_host_layout = QHBoxLayout(rm_host_widget)
    rm_host_layout.setContentsMargins(0, 0, 0, 0)
    rm_host_layout.setSpacing(8)
    remarkable_host_edit = QLineEdit(str(win.app_settings.get("remarkable_host", "10.11.99.1")))
    remarkable_host_edit.setPlaceholderText("10.11.99.1")
    remarkable_host_edit.setMinimumWidth(200)
    remarkable_host_edit.textChanged.connect(lambda v: win.on_remarkable_field_changed("remarkable_host", v))
    rm_host_layout.addWidget(remarkable_host_edit)
    lbl_rm_ssh_port = QLabel(tr("settings.lbl_port"))
    rm_host_layout.addWidget(lbl_rm_ssh_port)
    remarkable_ssh_port_edit = QLineEdit(str(win.app_settings.get("remarkable_ssh_port", "22")))
    remarkable_ssh_port_edit.setProperty("mono", True)
    remarkable_ssh_port_edit.setPlaceholderText("22")
    remarkable_ssh_port_edit.setFixedWidth(64)
    remarkable_ssh_port_edit.textChanged.connect(lambda v: win.on_remarkable_field_changed("remarkable_ssh_port", v))
    rm_host_layout.addWidget(remarkable_ssh_port_edit)
    rm_ssh_port_cond = lambda: rm_cond() and cur_rm_transport() == "ssh"  # noqa: E731
    _register_sub_cond(registry, lbl_rm_ssh_port, rm_ssh_port_cond)
    _register_sub_cond(registry, remarkable_ssh_port_edit, rm_ssh_port_cond)
    _register_row(
        registry, card_sync, "delivery", l_sync,
        tr("settings.lbl_rm_host"),
        tr("settings.desc_rm_host"),
        rm_host_widget,
        cond=lambda: rm_cond() and cur_rm_transport() in ("usb_web", "ssh"),
    )

    rm_ssh_widget = QWidget()
    rm_ssh_layout = QHBoxLayout(rm_ssh_widget)
    rm_ssh_layout.setContentsMargins(0, 0, 0, 0)
    rm_ssh_layout.setSpacing(8)
    remarkable_ssh_user_edit = QLineEdit(str(win.app_settings.get("remarkable_ssh_user", "root")))
    remarkable_ssh_user_edit.setPlaceholderText("root")
    remarkable_ssh_user_edit.setFixedWidth(96)
    remarkable_ssh_user_edit.textChanged.connect(lambda v: win.on_remarkable_field_changed("remarkable_ssh_user", v))
    rm_ssh_layout.addWidget(remarkable_ssh_user_edit)
    remarkable_ssh_key_edit = QLineEdit(str(win.app_settings.get("remarkable_ssh_key", "")))
    remarkable_ssh_key_edit.setPlaceholderText(tr("settings.ph_ssh_key"))
    remarkable_ssh_key_edit.setMinimumWidth(160)
    remarkable_ssh_key_edit.textChanged.connect(lambda v: win.on_remarkable_field_changed("remarkable_ssh_key", v))
    rm_ssh_layout.addWidget(remarkable_ssh_key_edit, 1)
    btn_rm_key = QPushButton(tr("settings.btn_choose_dir"))
    btn_rm_key.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_rm_key.clicked.connect(win.choose_remarkable_ssh_key_clicked)
    rm_ssh_layout.addWidget(btn_rm_key)
    _register_row(
        registry, card_sync, "delivery", l_sync,
        tr("settings.lbl_rm_ssh_auth"),
        tr("settings.desc_rm_ssh_auth"),
        rm_ssh_widget,
        cond=lambda: rm_cond() and cur_rm_transport() == "ssh",
        stacked=True,
    )

    rm_target_widget = QWidget()
    rm_target_layout = QHBoxLayout(rm_target_widget)
    rm_target_layout.setContentsMargins(0, 0, 0, 0)
    rm_target_layout.setSpacing(8)
    _rm_target_path = str(win.app_settings.get("remarkable_target_folder_path") or "").strip()
    _rm_target_id = str(win.app_settings.get("remarkable_target_folder_id") or "").strip()
    remarkable_target_folder_edit = QLineEdit(_rm_target_path or "/")
    remarkable_target_folder_edit.setReadOnly(True)
    remarkable_target_folder_edit.setProperty("mono", True)
    remarkable_target_folder_edit.setMinimumWidth(200)
    rm_target_layout.addWidget(remarkable_target_folder_edit)
    btn_rm_reset_target = QPushButton(tr("settings.btn_rm_reset_target"))
    btn_rm_reset_target.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_rm_reset_target.setEnabled(bool(_rm_target_id))
    btn_rm_reset_target.clicked.connect(win.reset_remarkable_target_folder_clicked)
    rm_target_layout.addWidget(btn_rm_reset_target)
    _register_row(
        registry, card_sync, "delivery", l_sync,
        tr("settings.lbl_rm_target_folder"),
        tr("settings.desc_rm_target_folder"),
        rm_target_widget,
        cond=lambda: rm_cond() and cur_rm_transport() == "ssh",
    )

    remarkable_auto_restart_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("remarkable_auto_restart_xochitl", "false")),
        callback=lambda v: win.on_remarkable_field_changed("remarkable_auto_restart_xochitl", v),
    )
    _register_row(
        registry, card_sync, "delivery", l_sync,
        tr("settings.lbl_rm_auto_restart"),
        tr("settings.desc_rm_auto_restart"),
        remarkable_auto_restart_selector,
        cond=lambda: rm_cond() and cur_rm_transport() == "ssh",
    )

    remarkable_cloud_url_edit = QLineEdit(str(win.app_settings.get("remarkable_cloud_url", "")))
    remarkable_cloud_url_edit.setPlaceholderText("https://...")
    remarkable_cloud_url_edit.setMinimumWidth(260)
    remarkable_cloud_url_edit.textChanged.connect(lambda v: win.on_remarkable_field_changed("remarkable_cloud_url", v))
    _register_row(
        registry, card_sync, "delivery", l_sync,
        tr("settings.lbl_rm_cloud_url"),
        tr("settings.desc_rm_cloud_url"),
        remarkable_cloud_url_edit,
        cond=lambda: rm_cond() and cur_rm_transport() == "cloud",
    )

    rm_cloud_tok_widget = QWidget()
    rm_cloud_tok_lay = QHBoxLayout(rm_cloud_tok_widget)
    rm_cloud_tok_lay.setContentsMargins(0, 0, 0, 0)
    rm_cloud_tok_lay.setSpacing(8)
    remarkable_cloud_token_edit = QLineEdit(str(win.app_settings.get("remarkable_cloud_token", "")))
    remarkable_cloud_token_edit.setPlaceholderText(tr("settings.ph_rm_cloud_token"))
    remarkable_cloud_token_edit.setEchoMode(QLineEdit.EchoMode.Password)
    remarkable_cloud_token_edit.setMinimumWidth(200)
    remarkable_cloud_token_edit.textChanged.connect(
        lambda v: win.on_remarkable_field_changed("remarkable_cloud_token", v)
    )
    rm_cloud_tok_lay.addWidget(remarkable_cloud_token_edit)
    btn_rm_pair_cloud = QPushButton(tr("settings.btn_rm_pair"))
    btn_rm_pair_cloud.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_rm_pair_cloud.clicked.connect(win.pair_remarkable_cloud_clicked)
    rm_cloud_tok_lay.addWidget(btn_rm_pair_cloud)
    _register_row(
        registry, card_sync, "delivery", l_sync,
        tr("settings.lbl_rm_cloud_token"),
        tr("settings.desc_rm_cloud_token"),
        rm_cloud_tok_widget,
        cond=lambda: rm_cond() and cur_rm_transport() == "cloud",
    )
    return (
        remarkable_transport_selector,
        remarkable_host_edit,
        remarkable_ssh_port_edit,
        remarkable_ssh_user_edit,
        remarkable_ssh_key_edit,
        remarkable_target_folder_edit,
        btn_rm_reset_target,
        remarkable_auto_restart_selector,
        remarkable_cloud_url_edit,
        remarkable_cloud_token_edit,
        btn_rm_pair_cloud,
    )


def _add_sync_webdav_rows(
    win: Any,
    card_sync: QWidget,
    l_sync: QVBoxLayout,
    registry: SettingsBuildRegistry,
    cur_sync_mode: Any,
) -> tuple[QLineEdit, QLineEdit, QLineEdit, QLineEdit]:
    """Добавляет строки настроек WebDAV (Nextcloud / Synology / NAS)."""
    wd_cond = lambda: cur_sync_mode() == "webdav"  # noqa: E731
    webdav_url_edit = QLineEdit(str(win.app_settings.get("webdav_url", "")))
    webdav_url_edit.setPlaceholderText("https://nas.local:5006/Books")
    webdav_url_edit.setMinimumWidth(280)
    webdav_url_edit.textChanged.connect(lambda v: win.on_network_delivery_field_changed("webdav_url", v))
    _register_row(
        registry, card_sync, "delivery", l_sync,
        tr("settings.lbl_webdav_url"),
        tr("settings.desc_webdav_url"),
        webdav_url_edit,
        cond=wd_cond,
    )

    wd_auth_widget = QWidget()
    wd_auth_lay = QHBoxLayout(wd_auth_widget)
    wd_auth_lay.setContentsMargins(0, 0, 0, 0)
    wd_auth_lay.setSpacing(8)
    webdav_user_edit = QLineEdit(str(win.app_settings.get("webdav_username", "")))
    webdav_user_edit.setPlaceholderText(tr("settings.ph_opds_user"))
    webdav_user_edit.setFixedWidth(160)
    webdav_user_edit.textChanged.connect(lambda v: win.on_network_delivery_field_changed("webdav_username", v))
    wd_auth_lay.addWidget(webdav_user_edit)
    webdav_pass_edit = QLineEdit(str(win.app_settings.get("webdav_password", "")))
    webdav_pass_edit.setPlaceholderText(tr("settings.ph_password"))
    webdav_pass_edit.setEchoMode(QLineEdit.EchoMode.Password)
    webdav_pass_edit.setFixedWidth(160)
    webdav_pass_edit.textChanged.connect(lambda v: win.on_network_delivery_field_changed("webdav_password", v))
    wd_auth_lay.addWidget(webdav_pass_edit)
    _register_row(
        registry, card_sync, "delivery", l_sync,
        tr("settings.lbl_webdav_auth"),
        tr("settings.desc_webdav_auth"),
        wd_auth_widget,
        cond=wd_cond,
    )

    webdav_remote_dir_edit = QLineEdit(str(win.app_settings.get("webdav_remote_dir", "")))
    webdav_remote_dir_edit.setPlaceholderText("Books/Inbox")
    webdav_remote_dir_edit.setMinimumWidth(220)
    webdav_remote_dir_edit.textChanged.connect(lambda v: win.on_network_delivery_field_changed("webdav_remote_dir", v))
    _register_row(
        registry, card_sync, "delivery", l_sync,
        tr("settings.lbl_remote_dir"),
        tr("settings.desc_remote_dir"),
        webdav_remote_dir_edit,
        cond=wd_cond,
    )
    return webdav_url_edit, webdav_user_edit, webdav_pass_edit, webdav_remote_dir_edit


def _add_sync_sftp_rows(
    win: Any,
    card_sync: QWidget,
    l_sync: QVBoxLayout,
    registry: SettingsBuildRegistry,
    cur_sync_mode: Any,
) -> tuple[QLineEdit, QLineEdit, QLineEdit, QLineEdit, QLineEdit]:
    """Добавляет строки настроек SFTP (SSH / NAS)."""
    sftp_cond = lambda: cur_sync_mode() == "sftp"  # noqa: E731
    sftp_srv_widget = QWidget()
    sftp_srv_lay = QHBoxLayout(sftp_srv_widget)
    sftp_srv_lay.setContentsMargins(0, 0, 0, 0)
    sftp_srv_lay.setSpacing(8)
    sftp_host_edit = QLineEdit(str(win.app_settings.get("sftp_host", "")))
    sftp_host_edit.setPlaceholderText("nas.local")
    sftp_host_edit.setFixedWidth(200)
    sftp_host_edit.textChanged.connect(lambda v: win.on_network_delivery_field_changed("sftp_host", v))
    sftp_srv_lay.addWidget(sftp_host_edit)
    sftp_srv_lay.addWidget(QLabel(tr("settings.lbl_port")))
    sftp_port_edit = QLineEdit(str(win.app_settings.get("sftp_port", "22")))
    sftp_port_edit.setProperty("mono", True)
    sftp_port_edit.setPlaceholderText("22")
    sftp_port_edit.setFixedWidth(64)
    sftp_port_edit.textChanged.connect(lambda v: win.on_network_delivery_field_changed("sftp_port", v))
    sftp_srv_lay.addWidget(sftp_port_edit)
    _register_row(
        registry, card_sync, "delivery", l_sync,
        tr("settings.lbl_sftp_server"),
        tr("settings.desc_sftp_server"),
        sftp_srv_widget,
        cond=sftp_cond,
    )

    sftp_auth_widget = QWidget()
    sftp_auth_lay = QHBoxLayout(sftp_auth_widget)
    sftp_auth_lay.setContentsMargins(0, 0, 0, 0)
    sftp_auth_lay.setSpacing(8)
    sftp_user_edit = QLineEdit(str(win.app_settings.get("sftp_username", "")))
    sftp_user_edit.setPlaceholderText(tr("settings.ph_opds_user"))
    sftp_user_edit.setFixedWidth(120)
    sftp_user_edit.textChanged.connect(lambda v: win.on_network_delivery_field_changed("sftp_username", v))
    sftp_auth_lay.addWidget(sftp_user_edit)
    sftp_key_edit = QLineEdit(str(win.app_settings.get("sftp_key_path", "")))
    sftp_key_edit.setPlaceholderText(tr("settings.ph_ssh_key"))
    sftp_key_edit.setMinimumWidth(140)
    sftp_key_edit.textChanged.connect(lambda v: win.on_network_delivery_field_changed("sftp_key_path", v))
    sftp_auth_lay.addWidget(sftp_key_edit, 1)
    btn_sftp_key = QPushButton(tr("settings.btn_choose_dir"))
    btn_sftp_key.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_sftp_key.clicked.connect(win.choose_sftp_key_clicked)
    sftp_auth_lay.addWidget(btn_sftp_key)
    _register_row(
        registry, card_sync, "delivery", l_sync,
        tr("settings.lbl_sftp_auth"),
        tr("settings.desc_sftp_auth"),
        sftp_auth_widget,
        cond=sftp_cond,
        stacked=True,
    )

    sftp_remote_dir_edit = QLineEdit(str(win.app_settings.get("sftp_remote_dir", "")))
    sftp_remote_dir_edit.setPlaceholderText("/volume1/Books")
    sftp_remote_dir_edit.setMinimumWidth(220)
    sftp_remote_dir_edit.textChanged.connect(lambda v: win.on_network_delivery_field_changed("sftp_remote_dir", v))
    _register_row(
        registry, card_sync, "delivery", l_sync,
        tr("settings.lbl_remote_dir"),
        tr("settings.desc_remote_dir"),
        sftp_remote_dir_edit,
        cond=sftp_cond,
    )
    return sftp_host_edit, sftp_port_edit, sftp_user_edit, sftp_key_edit, sftp_remote_dir_edit


def _add_sync_koreader_rows(
    win: Any,
    card_sync: QWidget,
    l_sync: QVBoxLayout,
    registry: SettingsBuildRegistry,
    cur_sync_mode: Any,
) -> tuple[QLineEdit, QLineEdit, QLineEdit, QLineEdit]:
    """Добавляет строки настроек KOReader Wireless Push."""
    kr_cond = lambda: cur_sync_mode() == "koreader"  # noqa: E731
    kr_srv_widget = QWidget()
    kr_srv_lay = QHBoxLayout(kr_srv_widget)
    kr_srv_lay.setContentsMargins(0, 0, 0, 0)
    kr_srv_lay.setSpacing(8)
    koreader_host_edit = QLineEdit(str(win.app_settings.get("koreader_host", "")))
    koreader_host_edit.setPlaceholderText(tr("settings.ph_koreader_host"))
    koreader_host_edit.setMinimumWidth(200)
    koreader_host_edit.textChanged.connect(lambda v: win.on_network_delivery_field_changed("koreader_host", v))
    kr_srv_lay.addWidget(koreader_host_edit)
    kr_srv_lay.addWidget(QLabel(tr("settings.lbl_port")))
    koreader_port_edit = QLineEdit(str(win.app_settings.get("koreader_port", "9090")))
    koreader_port_edit.setProperty("mono", True)
    koreader_port_edit.setPlaceholderText("9090")
    koreader_port_edit.setFixedWidth(68)
    koreader_port_edit.textChanged.connect(lambda v: win.on_network_delivery_field_changed("koreader_port", v))
    kr_srv_lay.addWidget(koreader_port_edit)
    _register_row(
        registry, card_sync, "delivery", l_sync,
        tr("settings.lbl_koreader_server"),
        tr("settings.desc_koreader_server"),
        kr_srv_widget,
        cond=kr_cond,
    )

    kr_opt_widget = QWidget()
    kr_opt_lay = QHBoxLayout(kr_opt_widget)
    kr_opt_lay.setContentsMargins(0, 0, 0, 0)
    kr_opt_lay.setSpacing(8)
    koreader_pass_edit = QLineEdit(str(win.app_settings.get("koreader_password", "")))
    koreader_pass_edit.setPlaceholderText(tr("settings.ph_password"))
    koreader_pass_edit.setEchoMode(QLineEdit.EchoMode.Password)
    koreader_pass_edit.setFixedWidth(150)
    koreader_pass_edit.textChanged.connect(lambda v: win.on_network_delivery_field_changed("koreader_password", v))
    kr_opt_lay.addWidget(koreader_pass_edit)
    koreader_remote_dir_edit = QLineEdit(str(win.app_settings.get("koreader_remote_dir", "")))
    koreader_remote_dir_edit.setPlaceholderText(tr("settings.ph_koreader_dir"))
    koreader_remote_dir_edit.setFixedWidth(160)
    koreader_remote_dir_edit.textChanged.connect(
        lambda v: win.on_network_delivery_field_changed("koreader_remote_dir", v)
    )
    kr_opt_lay.addWidget(koreader_remote_dir_edit)
    _register_row(
        registry, card_sync, "delivery", l_sync,
        tr("settings.lbl_koreader_opts"),
        tr("settings.desc_koreader_opts"),
        kr_opt_widget,
        cond=kr_cond,
    )
    return koreader_host_edit, koreader_port_edit, koreader_pass_edit, koreader_remote_dir_edit


def _build_device_sync_section(
    win: Any,
    s_layout: QVBoxLayout,
    registry: SettingsBuildRegistry,
) -> _DeviceSyncRefs:
    title = tr("settings.sec_device_sync")
    card_sync, l_sync = create_section_card(title)
    _register_card(registry, card_sync, "delivery", title)

    def _cur_sync_mode() -> str:
        return str(win.app_settings.get("device_sync_mode", "mtp")).strip().lower()

    def _cur_rm_transport() -> str:
        return str(win.app_settings.get("remarkable_transport", "usb_web")).strip().lower()

    sync_mode = _cur_sync_mode()
    device_sync_mode_combo = FormatComboBox()
    device_sync_mode_combo.setMinimumWidth(240)
    for label, val in (
        (tr("settings.opt_sync_mtp"), "mtp"),
        (tr("settings.opt_sync_usb"), "usb"),
        (tr("settings.opt_sync_folder"), "folder"),
        (tr("settings.opt_sync_remarkable"), "remarkable"),
        (tr("settings.opt_sync_webdav"), "webdav"),
        (tr("settings.opt_sync_sftp"), "sftp"),
        (tr("settings.opt_sync_koreader"), "koreader"),
    ):
        device_sync_mode_combo.addItem(label, val)
    sm_idx = device_sync_mode_combo.findData(sync_mode)
    device_sync_mode_combo.setCurrentIndex(sm_idx if sm_idx >= 0 else 0)
    device_sync_mode_combo.currentIndexChanged.connect(
        lambda idx: win.on_device_sync_mode_changed(device_sync_mode_combo.itemData(idx))
        if idx >= 0 and device_sync_mode_combo.itemData(idx)
        else None
    )
    _register_row(
        registry, card_sync, "delivery", l_sync,
        tr("settings.lbl_sync_mode"),
        tr("settings.desc_sync_mode"),
        device_sync_mode_combo,
    )

    (
        device_sync_target_edit,
        btn_choose_sync_target,
        btn_detect_sync_target,
        kobo_db_enabled_selector,
        kobo_shelf_mode_selector,
        kobo_first_plug_selector,
    ) = _add_sync_local_and_kobo_rows(win, card_sync, l_sync, registry, sync_mode, _cur_sync_mode)

    (
        remarkable_transport_selector,
        remarkable_host_edit,
        remarkable_ssh_port_edit,
        remarkable_ssh_user_edit,
        remarkable_ssh_key_edit,
        remarkable_target_folder_edit,
        btn_rm_reset_target,
        remarkable_auto_restart_selector,
        remarkable_cloud_url_edit,
        remarkable_cloud_token_edit,
        btn_rm_pair_cloud,
    ) = _add_sync_remarkable_rows(win, card_sync, l_sync, registry, _cur_sync_mode, _cur_rm_transport)

    (
        webdav_url_edit,
        webdav_user_edit,
        webdav_pass_edit,
        webdav_remote_dir_edit,
    ) = _add_sync_webdav_rows(win, card_sync, l_sync, registry, _cur_sync_mode)

    (
        sftp_host_edit,
        sftp_port_edit,
        sftp_user_edit,
        sftp_key_edit,
        sftp_remote_dir_edit,
    ) = _add_sync_sftp_rows(win, card_sync, l_sync, registry, _cur_sync_mode)

    (
        koreader_host_edit,
        koreader_port_edit,
        koreader_pass_edit,
        koreader_remote_dir_edit,
    ) = _add_sync_koreader_rows(win, card_sync, l_sync, registry, _cur_sync_mode)

    device_sync_delete_after_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("device_sync_delete_after_send", "false")),
        callback=win.on_device_sync_delete_after_changed,
    )
    _register_row(
        registry, card_sync, "delivery", l_sync,
        tr("settings.lbl_sync_delete_after"),
        tr("settings.desc_sync_delete_after"),
        device_sync_delete_after_selector,
    )

    sync_act_widget = QWidget()
    sync_act_layout = QHBoxLayout(sync_act_widget)
    sync_act_layout.setContentsMargins(0, 0, 0, 0)
    sync_act_layout.setSpacing(8)

    btn_sync_test_conn = QPushButton(tr("settings.btn_sync_test_conn"))
    btn_sync_test_conn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_sync_test_conn.clicked.connect(win.test_device_sync_connection_clicked)
    sync_act_layout.addWidget(btn_sync_test_conn)
    _register_sub_cond(
        registry,
        btn_sync_test_conn,
        lambda: _cur_sync_mode() in ("remarkable", "webdav", "sftp", "koreader"),
    )

    btn_sync_dry_run = QPushButton(tr("settings.btn_sync_dry_run"))
    btn_sync_dry_run.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_sync_dry_run.clicked.connect(lambda: win.run_device_sync(dry_run=True))
    sync_act_layout.addWidget(btn_sync_dry_run)

    btn_sync_now = QPushButton(tr("settings.btn_sync_now"))
    btn_sync_now.setObjectName("SecondaryButton")
    btn_sync_now.setProperty("variant", "secondary")
    btn_sync_now.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_sync_now.clicked.connect(lambda: win.run_device_sync(dry_run=False))
    sync_act_layout.addWidget(btn_sync_now)

    _register_row(
        registry, card_sync, "delivery", l_sync,
        tr("settings.lbl_sync_action"),
        tr("settings.desc_sync_action"),
        sync_act_widget,
    )
    s_layout.addWidget(card_sync)
    return _DeviceSyncRefs(
        device_sync_mode_combo=device_sync_mode_combo,
        device_sync_target_edit=device_sync_target_edit,
        btn_choose_sync_target=btn_choose_sync_target,
        btn_detect_sync_target=btn_detect_sync_target,
        kobo_db_enabled_selector=kobo_db_enabled_selector,
        kobo_shelf_mode_selector=kobo_shelf_mode_selector,
        kobo_first_plug_selector=kobo_first_plug_selector,
        remarkable_transport_selector=remarkable_transport_selector,
        remarkable_host_edit=remarkable_host_edit,
        remarkable_ssh_port_edit=remarkable_ssh_port_edit,
        remarkable_ssh_user_edit=remarkable_ssh_user_edit,
        remarkable_ssh_key_edit=remarkable_ssh_key_edit,
        remarkable_target_folder_edit=remarkable_target_folder_edit,
        btn_rm_reset_target=btn_rm_reset_target,
        remarkable_auto_restart_selector=remarkable_auto_restart_selector,
        remarkable_cloud_url_edit=remarkable_cloud_url_edit,
        remarkable_cloud_token_edit=remarkable_cloud_token_edit,
        btn_rm_pair_cloud=btn_rm_pair_cloud,
        webdav_url_edit=webdav_url_edit,
        webdav_user_edit=webdav_user_edit,
        webdav_pass_edit=webdav_pass_edit,
        webdav_remote_dir_edit=webdav_remote_dir_edit,
        sftp_host_edit=sftp_host_edit,
        sftp_port_edit=sftp_port_edit,
        sftp_user_edit=sftp_user_edit,
        sftp_key_edit=sftp_key_edit,
        sftp_remote_dir_edit=sftp_remote_dir_edit,
        koreader_host_edit=koreader_host_edit,
        koreader_port_edit=koreader_port_edit,
        koreader_pass_edit=koreader_pass_edit,
        koreader_remote_dir_edit=koreader_remote_dir_edit,
        device_sync_delete_after_selector=device_sync_delete_after_selector,
        btn_sync_test_conn=btn_sync_test_conn,
        btn_sync_dry_run=btn_sync_dry_run,
        btn_sync_now=btn_sync_now,
    )


def _build_lan_server_section(
    win: Any,
    s_layout: QVBoxLayout,
    registry: SettingsBuildRegistry,
) -> _LanServerRefs:
    title = tr("settings.sec_lan_server")
    card_lan, l_lan = create_section_card(title)
    _register_card(registry, card_lan, "delivery", title, studio_only=True)

    def _cur_lan_auth() -> str:
        return str(win.app_settings.get("lan_server_auth_mode", "none") or "none").strip().lower()

    ctrl_widget = QWidget()
    ctrl_lay = QHBoxLayout(ctrl_widget)
    ctrl_lay.setContentsMargins(0, 0, 0, 0)
    ctrl_lay.setSpacing(8)

    lbl_lan_settings_status = QLabel(tr("settings.lan_status_stopped"))
    lbl_lan_settings_status.setObjectName("RowDesc")
    ctrl_lay.addWidget(lbl_lan_settings_status)

    btn_lan_settings_toggle = QPushButton(tr("settings.btn_lan_start"))
    btn_lan_settings_toggle.setObjectName("AccentButton")
    btn_lan_settings_toggle.setProperty("variant", "primary")
    btn_lan_settings_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_lan_settings_toggle.clicked.connect(win.toggle_lan_server_background)
    ctrl_lay.addWidget(btn_lan_settings_toggle)

    btn_lan_settings_qr = QPushButton(tr("settings.btn_lan_show_qr"))
    btn_lan_settings_qr.setObjectName("SecondaryButton")
    btn_lan_settings_qr.setProperty("variant", "secondary")
    btn_lan_settings_qr.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_lan_settings_qr.clicked.connect(lambda: win.open_lan_server_dialog(initial_mode="web"))
    ctrl_lay.addWidget(btn_lan_settings_qr)

    _register_row(
        registry, card_lan, "delivery", l_lan,
        tr("settings.lbl_lan_status"),
        tr("settings.desc_lan_status"),
        ctrl_widget,
    )

    lan_port_edit = QLineEdit(str(win.app_settings.get("lan_server_port", "8787")))
    lan_port_edit.setProperty("mono", True)
    lan_port_edit.setPlaceholderText("8787")
    lan_port_edit.setFixedWidth(96)
    lan_port_edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
    lan_port_edit.textEdited.connect(
        lambda v: win.on_lan_server_setting_changed("lan_server_port", v.strip())
        if v.strip().isdigit()
        else None
    )
    _register_row(
        registry, card_lan, "delivery", l_lan,
        tr("settings.lbl_lan_port"),
        tr("settings.desc_lan_port"),
        lan_port_edit,
    )

    lan_opds_enabled_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("lan_server_opds_enabled", "true")),
        callback=lambda v: win.on_lan_server_setting_changed("lan_server_opds_enabled", v),
    )
    _register_row(
        registry, card_lan, "delivery", l_lan,
        tr("settings.lbl_lan_opds_enable"),
        tr("settings.desc_lan_opds_enable"),
        lan_opds_enabled_selector,
    )

    lan_opds_on_demand_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("lan_server_opds_on_demand", "true")),
        callback=lambda v: win.on_lan_server_setting_changed("lan_server_opds_on_demand", v),
    )
    _register_row(
        registry, card_lan, "delivery", l_lan,
        tr("settings.lbl_lan_opds_on_demand"),
        tr("settings.desc_lan_opds_on_demand"),
        lan_opds_on_demand_selector,
    )

    lan_bg_mode_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("lan_server_background_mode", "false")),
        callback=lambda v: win.on_lan_server_setting_changed("lan_server_background_mode", v),
    )
    _register_row(
        registry, card_lan, "delivery", l_lan,
        tr("settings.lbl_lan_bg_mode"),
        tr("settings.desc_lan_bg_mode"),
        lan_bg_mode_selector,
    )

    lan_autostart_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("lan_server_autostart", "false")),
        callback=lambda v: win.on_lan_server_setting_changed("lan_server_autostart", v),
    )
    _register_row(
        registry, card_lan, "delivery", l_lan,
        tr("settings.lbl_lan_autostart"),
        tr("settings.desc_lan_autostart"),
        lan_autostart_selector,
    )

    lan_auth_mode_combo = FormatComboBox()
    lan_auth_mode_combo.setMinimumWidth(220)
    for lbl_k, val in (
        ("lan_server.auth_none", "none"),
        ("lan_server.auth_token", "token"),
        ("lan_server.auth_basic", "basic"),
    ):
        lan_auth_mode_combo.addItem(tr(lbl_k), val)
    a_idx = lan_auth_mode_combo.findData(_cur_lan_auth())
    lan_auth_mode_combo.setCurrentIndex(a_idx if a_idx >= 0 else 0)
    lan_auth_mode_combo.currentIndexChanged.connect(
        lambda idx: win.on_lan_server_setting_changed("lan_server_auth_mode", lan_auth_mode_combo.itemData(idx))
        if idx >= 0 and lan_auth_mode_combo.itemData(idx)
        else None
    )
    _register_row(
        registry, card_lan, "delivery", l_lan,
        tr("settings.lbl_lan_auth_mode"),
        tr("settings.desc_lan_auth_mode"),
        lan_auth_mode_combo,
    )

    lan_creds_widget = QWidget()
    lan_creds_lay = QHBoxLayout(lan_creds_widget)
    lan_creds_lay.setContentsMargins(0, 0, 0, 0)
    lan_creds_lay.setSpacing(8)
    lan_user_edit = QLineEdit(str(win.app_settings.get("lan_server_username", "fbc")))
    lan_user_edit.setPlaceholderText(tr("lan_server.ph_username"))
    lan_user_edit.setFixedWidth(150)
    lan_user_edit.textChanged.connect(
        lambda v: win.on_lan_server_setting_changed("lan_server_username", v.strip() or "fbc")
    )
    lan_creds_lay.addWidget(lan_user_edit)
    lan_pass_edit = QLineEdit(str(win.app_settings.get("lan_server_password", "")))
    lan_pass_edit.setPlaceholderText(tr("lan_server.ph_password"))
    lan_pass_edit.setEchoMode(QLineEdit.EchoMode.Password)
    lan_pass_edit.setFixedWidth(160)
    lan_pass_edit.textChanged.connect(
        lambda v: win.on_lan_server_setting_changed("lan_server_password", v)
    )
    lan_creds_lay.addWidget(lan_pass_edit)
    _register_row(
        registry, card_lan, "delivery", l_lan,
        tr("settings.lbl_lan_creds"),
        tr("settings.desc_lan_creds"),
        lan_creds_widget,
        cond=lambda: _cur_lan_auth() == "basic",
    )

    lan_only_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("lan_server_lan_only", "true")),
        callback=lambda v: win.on_lan_server_setting_changed("lan_server_lan_only", v),
    )
    _register_row(
        registry, card_lan, "delivery", l_lan,
        tr("settings.lbl_lan_only"),
        tr("settings.desc_lan_only"),
        lan_only_selector,
    )

    s_layout.addWidget(card_lan)
    return _LanServerRefs(
        lbl_lan_settings_status=lbl_lan_settings_status,
        btn_lan_settings_toggle=btn_lan_settings_toggle,
        btn_lan_settings_qr=btn_lan_settings_qr,
        lan_port_edit=lan_port_edit,
        lan_opds_enabled_selector=lan_opds_enabled_selector,
        lan_opds_on_demand_selector=lan_opds_on_demand_selector,
        lan_bg_mode_selector=lan_bg_mode_selector,
        lan_autostart_selector=lan_autostart_selector,
        lan_auth_mode_combo=lan_auth_mode_combo,
        lan_user_edit=lan_user_edit,
        lan_pass_edit=lan_pass_edit,
        lan_only_selector=lan_only_selector,
    )


def _build_clipper_section(
    win: Any,
    s_layout: QVBoxLayout,
    registry: SettingsBuildRegistry,
) -> _ClipperRefs:
    title = tr("settings.sec_clipper")
    card_clipper, l_clipper = create_section_card(title)
    _register_card(registry, card_clipper, "clipper", title)

    clipper_on = lambda: _is_true(win, "clipper_enabled", "false")  # noqa: E731

    enable_widget = QWidget()
    enable_lay = QHBoxLayout(enable_widget)
    enable_lay.setContentsMargins(0, 0, 0, 0)
    enable_lay.setSpacing(10)

    clipper_enabled_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("clipper_enabled", "false")),
        callback=lambda v: win.on_lan_server_setting_changed("clipper_enabled", v),
    )
    enable_lay.addWidget(clipper_enabled_selector)

    lbl_clipper_settings_status = QLabel(tr("settings.clipper_status_stopped"))
    lbl_clipper_settings_status.setObjectName("RowDesc")
    enable_lay.addWidget(lbl_clipper_settings_status)

    _register_row(
        registry, card_clipper, "clipper", l_clipper,
        tr("settings.lbl_clipper_enable"),
        tr("settings.desc_clipper_enable"),
        enable_widget,
    )

    clipper_action_selector = PillSelector(
        [
            (tr("settings.opt_clipper_library_and_queue"), "library_and_queue"),
            (tr("settings.opt_clipper_library"), "library"),
        ],
        default=str(win.app_settings.get("clipper_default_action", "library_and_queue")),
        callback=lambda v: win.on_lan_server_setting_changed("clipper_default_action", v),
    )
    _register_row(
        registry, card_clipper, "clipper", l_clipper,
        tr("settings.lbl_clipper_action"),
        tr("settings.desc_clipper_action"),
        clipper_action_selector,
        cond=clipper_on,
    )

    clipper_images_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("clipper_include_images", "true")),
        callback=lambda v: win.on_lan_server_setting_changed("clipper_include_images", v),
    )
    _register_row(
        registry, card_clipper, "clipper", l_clipper,
        tr("settings.lbl_clipper_images"),
        tr("settings.desc_clipper_images"),
        clipper_images_selector,
        cond=clipper_on,
    )

    tok_widget = QWidget()
    tok_lay = QHBoxLayout(tok_widget)
    tok_lay.setContentsMargins(0, 0, 0, 0)
    tok_lay.setSpacing(8)

    clipper_token_edit = QLineEdit(str(win.app_settings.get("clipper_token", "")))
    clipper_token_edit.setReadOnly(True)
    clipper_token_edit.setProperty("mono", True)
    clipper_token_edit.setEchoMode(QLineEdit.EchoMode.Password)
    clipper_token_edit.setPlaceholderText(tr("settings.ph_clipper_token"))
    clipper_token_edit.setMinimumWidth(160)
    tok_lay.addWidget(clipper_token_edit, 1)

    btn_clipper_copy_token = QPushButton(tr("settings.btn_clipper_copy_token"))
    btn_clipper_copy_token.setObjectName("SecondaryButton")
    btn_clipper_copy_token.setProperty("variant", "secondary")
    btn_clipper_copy_token.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_clipper_copy_token.clicked.connect(win.copy_clipper_token_to_clipboard)
    tok_lay.addWidget(btn_clipper_copy_token)

    btn_clipper_regen_token = QPushButton(tr("settings.btn_clipper_regen_token"))
    btn_clipper_regen_token.setObjectName("SecondaryButton")
    btn_clipper_regen_token.setProperty("variant", "secondary")
    btn_clipper_regen_token.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_clipper_regen_token.clicked.connect(win.regenerate_clipper_token_clicked)
    tok_lay.addWidget(btn_clipper_regen_token)

    _register_row(
        registry, card_clipper, "clipper", l_clipper,
        tr("settings.lbl_clipper_token"),
        tr("settings.desc_clipper_token"),
        tok_widget,
        cond=clipper_on,
        stacked=True,
    )

    if not is_secure_password_storage_available():
        lbl_clipper_kr_warn = QLabel(tr("settings.clipper_keyring_warning"))
        lbl_clipper_kr_warn.setObjectName("RowDesc")
        lbl_clipper_kr_warn.setWordWrap(True)
        lbl_clipper_kr_warn.setProperty("status", "warn")
        l_clipper.addWidget(lbl_clipper_kr_warn)
        _register_sub_cond(registry, lbl_clipper_kr_warn, clipper_on)

    clipper_allow_lan_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("clipper_allow_lan", "false")),
        callback=lambda v: win.on_lan_server_setting_changed("clipper_allow_lan", v),
    )
    _register_row(
        registry, card_clipper, "clipper", l_clipper,
        tr("settings.lbl_clipper_allow_lan"),
        tr("settings.desc_clipper_allow_lan"),
        clipper_allow_lan_selector,
        cond=clipper_on,
    )

    s_layout.addWidget(card_clipper)
    return _ClipperRefs(
        clipper_enabled_selector=clipper_enabled_selector,
        lbl_clipper_settings_status=lbl_clipper_settings_status,
        clipper_action_selector=clipper_action_selector,
        clipper_images_selector=clipper_images_selector,
        clipper_token_edit=clipper_token_edit,
        btn_clipper_copy_token=btn_clipper_copy_token,
        btn_clipper_regen_token=btn_clipper_regen_token,
        clipper_allow_lan_selector=clipper_allow_lan_selector,
    )


def _build_feeds_section(
    win: Any,
    s_layout: QVBoxLayout,
    registry: SettingsBuildRegistry,
) -> _FeedsSettingsRefs:
    title = tr("settings.sec_feeds")
    card_feeds, l_feeds = create_section_card(title)
    _register_card(registry, card_feeds, "clipper", title)

    feeds_auto_refresh_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("feeds_auto_refresh_enabled", "true")),
        callback=lambda v: win.on_feeds_setting_changed("feeds_auto_refresh_enabled", v)
        if hasattr(win, "on_feeds_setting_changed")
        else None,
    )
    _register_row(
        registry, card_feeds, "clipper", l_feeds,
        tr("settings.lbl_feeds_auto_refresh"),
        tr("settings.desc_feeds_auto_refresh"),
        feeds_auto_refresh_selector,
    )

    feeds_refresh_interval_combo = FormatComboBox()
    feeds_refresh_interval_combo.setMinimumWidth(180)
    for minutes in (15, 30, 60, 120, 240):
        feeds_refresh_interval_combo.addItem(tr("settings.opt_feeds_interval_min", minutes=minutes), str(minutes))
    cur_interval = str(win.app_settings.get("feeds_refresh_interval_min", "60")).strip()
    iv_idx = feeds_refresh_interval_combo.findData(cur_interval)
    feeds_refresh_interval_combo.setCurrentIndex(iv_idx if iv_idx >= 0 else 2)
    feeds_refresh_interval_combo.currentIndexChanged.connect(
        lambda idx: win.on_feeds_setting_changed(
            "feeds_refresh_interval_min",
            feeds_refresh_interval_combo.itemData(idx),
        )
        if idx >= 0 and feeds_refresh_interval_combo.itemData(idx) and hasattr(win, "on_feeds_setting_changed")
        else None
    )
    _register_row(
        registry, card_feeds, "clipper", l_feeds,
        tr("settings.lbl_feeds_refresh_interval"),
        tr("settings.desc_feeds_refresh_interval"),
        feeds_refresh_interval_combo,
        cond=lambda: _is_true(win, "feeds_auto_refresh_enabled", "true"),
    )

    feeds_reader_font_scale_combo = FormatComboBox()
    feeds_reader_font_scale_combo.setMinimumWidth(140)
    for pct in range(80, 170, 10):
        feeds_reader_font_scale_combo.addItem(f"{pct}%", str(pct))
    cur_scale = str(win.app_settings.get("feeds_reader_font_scale", "100")).strip().rstrip("%")
    sc_idx = feeds_reader_font_scale_combo.findData(cur_scale)
    feeds_reader_font_scale_combo.setCurrentIndex(sc_idx if sc_idx >= 0 else 2)
    feeds_reader_font_scale_combo.currentIndexChanged.connect(
        lambda idx: win.on_feeds_setting_changed(
            "feeds_reader_font_scale",
            feeds_reader_font_scale_combo.itemData(idx),
        )
        if idx >= 0 and feeds_reader_font_scale_combo.itemData(idx) and hasattr(win, "on_feeds_setting_changed")
        else None
    )
    _register_row(
        registry, card_feeds, "clipper", l_feeds,
        tr("settings.lbl_feeds_reader_font_scale"),
        tr("settings.desc_feeds_reader_font_scale"),
        feeds_reader_font_scale_combo,
    )

    s_layout.addWidget(card_feeds)
    return _FeedsSettingsRefs(
        feeds_auto_refresh_selector=feeds_auto_refresh_selector,
        feeds_refresh_interval_combo=feeds_refresh_interval_combo,
        feeds_reader_font_scale_combo=feeds_reader_font_scale_combo,
    )


def _build_email_section(
    win: Any,
    s_layout: QVBoxLayout,
    registry: SettingsBuildRegistry,
) -> _EmailRefs:
    title = tr("settings.sec_email")
    card_email, l_email = create_section_card(title)
    _register_card(registry, card_email, "delivery", title)

    email_auto_selector = PillSelector(
        [(tr("settings.opt_off"), "false"), (tr("settings.opt_on"), "true")],
        default=str(win.app_settings.get("email_auto_send", "false")),
        callback=win.on_email_auto_changed,
    )
    _register_row(
        registry, card_email, "delivery", l_email,
        tr("settings.lbl_email_auto"),
        tr("settings.desc_email_auto"),
        email_auto_selector,
    )

    smtp_srv_widget = QWidget()
    smtp_srv_layout = QHBoxLayout(smtp_srv_widget)
    smtp_srv_layout.setContentsMargins(0, 0, 0, 0)
    smtp_srv_layout.setSpacing(8)

    smtp_host_edit = QLineEdit(win.app_settings.get("smtp_host", ""))
    smtp_host_edit.setPlaceholderText("smtp.example.com")
    smtp_host_edit.setFixedWidth(200)
    smtp_host_edit.textChanged.connect(lambda v: win.on_email_field_changed("smtp_host", v))
    smtp_srv_layout.addWidget(smtp_host_edit)

    smtp_srv_layout.addWidget(QLabel(tr("settings.lbl_port")))
    smtp_port_edit = QLineEdit(str(win.app_settings.get("smtp_port", "465")))
    smtp_port_edit.setProperty("mono", True)
    smtp_port_edit.setPlaceholderText("465")
    smtp_port_edit.setFixedWidth(68)
    smtp_port_edit.textChanged.connect(lambda v: win.on_email_field_changed("smtp_port", v))
    smtp_srv_layout.addWidget(smtp_port_edit)

    smtp_sec_selector = PillSelector(
        [("SSL", "ssl"), ("STARTTLS", "starttls"), (tr("settings.opt_none"), "none")],
        default=win.app_settings.get("smtp_security", "ssl"),
        callback=lambda v: win.on_email_field_changed("smtp_security", v),
    )
    smtp_srv_layout.addWidget(smtp_sec_selector)

    _register_row(
        registry, card_email, "delivery", l_email,
        tr("settings.lbl_smtp"),
        tr("settings.desc_smtp"),
        smtp_srv_widget,
        stacked=True,
    )

    smtp_auth_widget = QWidget()
    smtp_auth_layout = QHBoxLayout(smtp_auth_widget)
    smtp_auth_layout.setContentsMargins(0, 0, 0, 0)
    smtp_auth_layout.setSpacing(8)

    smtp_user_edit = QLineEdit(win.app_settings.get("smtp_user", ""))
    smtp_user_edit.setPlaceholderText("user@example.com")
    smtp_user_edit.setFixedWidth(185)
    smtp_user_edit.textChanged.connect(lambda v: win.on_email_field_changed("smtp_user", v))
    smtp_auth_layout.addWidget(smtp_user_edit)

    smtp_pass_edit = QLineEdit(win.app_settings.get("smtp_password", ""))
    smtp_pass_edit.setPlaceholderText(tr("settings.ph_password"))
    smtp_pass_edit.setEchoMode(QLineEdit.EchoMode.Password)
    smtp_pass_edit.setFixedWidth(185)
    smtp_pass_edit.textChanged.connect(lambda v: win.on_email_field_changed("smtp_password", v))
    smtp_auth_layout.addWidget(smtp_pass_edit)

    _register_row(
        registry, card_email, "delivery", l_email,
        tr("settings.lbl_creds"),
        tr("settings.desc_creds"),
        smtp_auth_widget,
    )

    if not is_secure_password_storage_available():
        lbl_kr_warn = QLabel(tr("settings.email_keyring_warning"))
        lbl_kr_warn.setObjectName("RowDesc")
        lbl_kr_warn.setWordWrap(True)
        lbl_kr_warn.setProperty("status", "warn")
        l_email.addWidget(lbl_kr_warn)

    email_addr_widget = QWidget()
    email_addr_layout = QHBoxLayout(email_addr_widget)
    email_addr_layout.setContentsMargins(0, 0, 0, 0)
    email_addr_layout.setSpacing(8)

    email_from_edit = QLineEdit(win.app_settings.get("email_from", ""))
    email_from_edit.setPlaceholderText(tr("settings.ph_sender"))
    email_from_edit.setFixedWidth(185)
    email_from_edit.textChanged.connect(lambda v: win.on_email_field_changed("email_from", v))
    email_addr_layout.addWidget(email_from_edit)

    email_addr_layout.addWidget(QLabel(tr("settings.lbl_to")))
    email_to_edit = QLineEdit(win.app_settings.get("email_to", ""))
    email_to_edit.setPlaceholderText("reader@kindle.com")
    email_to_edit.setFixedWidth(185)
    email_to_edit.textChanged.connect(lambda v: win.on_email_field_changed("email_to", v))
    email_addr_layout.addWidget(email_to_edit)

    _register_row(
        registry, card_email, "delivery", l_email,
        tr("settings.lbl_addrs"),
        tr("settings.desc_addrs"),
        email_addr_widget,
        stacked=True,
    )

    btn_test_email = QPushButton(tr("settings.btn_test_email"))
    btn_test_email.setObjectName("SecondaryButton")
    btn_test_email.setProperty("variant", "secondary")
    btn_test_email.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_test_email.clicked.connect(win.send_test_email_clicked)
    _register_row(
        registry, card_email, "delivery", l_email,
        tr("settings.lbl_email_test"),
        tr("settings.desc_email_test"),
        btn_test_email,
    )
    s_layout.addWidget(card_email)
    return _EmailRefs(
        email_auto_selector=email_auto_selector,
        smtp_host_edit=smtp_host_edit,
        smtp_port_edit=smtp_port_edit,
        smtp_sec_selector=smtp_sec_selector,
        smtp_user_edit=smtp_user_edit,
        smtp_pass_edit=smtp_pass_edit,
        email_from_edit=email_from_edit,
        email_to_edit=email_to_edit,
        btn_test_email=btn_test_email,
    )
