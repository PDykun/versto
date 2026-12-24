from __future__ import annotations

import webbrowser
from typing import Any

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QCheckBox, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from core.app_identity import APP_FORMER_NAME
from core.i18n import tr
from ui.pages.refs import AboutPageRefs
from ui.theme import add_setting_row, create_section_card


def build_about_page(
    win: Any,
    parent: QWidget,
    app_name: str,
    app_version: str,
    app_author: str,
    app_email: str,
    app_url: str,
    third_party_name: str,
    third_party_version: str,
    third_party_url: str,
    build_number: int | None = None,
    app_former_name: str | None = APP_FORMER_NAME,
) -> AboutPageRefs:
    layout = QVBoxLayout(parent)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(14)

    grid = QGridLayout()
    grid.setContentsMargins(0, 0, 0, 0)
    grid.setSpacing(14)
    grid.setColumnStretch(0, 1)
    grid.setColumnStretch(1, 1)

    # 1. Карточка «Информация о программе» (левый верх: название, версия, обновления)
    card_app, l_app = create_section_card(tr("about.sec_about"))
    if app_former_name and str(app_former_name).strip() and str(app_former_name).strip() != str(app_name).strip():
        name_html = tr("about.name_with_former", app=app_name, former=app_former_name)
    else:
        name_html = f"<b>{app_name}</b>"
    add_setting_row(l_app, tr("about.lbl_name"), tr("about.desc_name"), QLabel(name_html))
    version_text = (
        tr("about.version_with_build", ver=app_version, build=build_number)
        if build_number is not None
        else str(app_version)
    )
    lbl_app_version = QLabel(f"<b>{version_text}</b>")
    lbl_app_version.setProperty("mono", True)
    add_setting_row(l_app, tr("about.lbl_version"), tr("about.desc_version"), lbl_app_version)

    btn_check_updates = QPushButton(tr("about.btn_check_updates"))
    btn_check_updates.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_check_updates.clicked.connect(lambda: win.check_for_updates(manual=True))
    add_setting_row(l_app, tr("about.lbl_updates"), tr("about.desc_updates"), btn_check_updates)
    l_app.addStretch()
    grid.addWidget(card_app, 0, 0)

    # 2. Карточка «Документация и журнал» (левый низ)
    card_docs, l_docs = create_section_card(tr("about.sec_docs_logs"))
    btn_open_docs = QPushButton(tr("about.btn_open_docs"))
    btn_open_docs.setObjectName("SecondaryButton")
    btn_open_docs.setProperty("variant", "secondary")
    btn_open_docs.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_open_docs.clicked.connect(win.open_user_guide)
    add_setting_row(l_docs, tr("about.lbl_docs"), tr("about.desc_docs"), btn_open_docs)

    log_widget = QWidget()
    log_layout = QHBoxLayout(log_widget)
    log_layout.setContentsMargins(0, 0, 0, 0)
    log_layout.setSpacing(12)

    chk_debug_log = QCheckBox(tr("about.chk_debug_log"))
    chk_debug_log.setChecked(win.is_debug_logging_enabled())
    chk_debug_log.setToolTip(tr("about.chk_debug_log_tip"))
    chk_debug_log.setCursor(Qt.CursorShape.PointingHandCursor)
    chk_debug_log.toggled.connect(win.on_debug_logging_toggled)
    log_layout.addWidget(chk_debug_log)

    btn_open_log = QPushButton(tr("about.btn_open_log"))
    btn_open_log.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_open_log.clicked.connect(win.open_log_file)
    log_layout.addWidget(btn_open_log)

    add_setting_row(l_docs, tr("about.lbl_log"), tr("about.desc_log"), log_widget)
    l_docs.addStretch()
    grid.addWidget(card_docs, 1, 0)

    # 3. Карточка «Автор и контакты» (правая колонка на всю высоту: автор, почта, сайт, сторонние решения)
    card_author, l_author = create_section_card(tr("about.sec_author"))
    add_setting_row(l_author, tr("about.lbl_author"), tr("about.desc_author"), QLabel(f"<b>{app_author}</b>"))

    btn_mail = QPushButton(app_email)
    btn_mail.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_mail.clicked.connect(lambda: webbrowser.open(f"mailto:{app_email}"))
    add_setting_row(l_author, tr("about.lbl_email"), tr("about.desc_email"), btn_mail)

    btn_web = QPushButton(app_url)
    btn_web.setObjectName("AccentButton")
    btn_web.setProperty("variant", "primary")
    btn_web.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_web.clicked.connect(lambda: webbrowser.open(f"https://{app_url}"))
    add_setting_row(l_author, tr("about.lbl_url"), tr("about.desc_url"), btn_web)

    tp_widget = QWidget()
    tp_col = QVBoxLayout(tp_widget)
    tp_col.setContentsMargins(0, 0, 0, 0)
    tp_col.setSpacing(8)

    tp_top = QHBoxLayout()
    tp_top.setContentsMargins(0, 0, 0, 0)
    tp_top.setSpacing(10)

    lbl_third_party_ver = QLabel(f"<b>{tr('about.third_party_ver', ver=third_party_version)}</b>")
    lbl_third_party_ver.setProperty("mono", True)
    tp_top.addWidget(lbl_third_party_ver)

    tp_label = third_party_url.replace("https://", "").replace("http://", "")
    btn_tp_url = QPushButton(tp_label)
    btn_tp_url.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_tp_url.clicked.connect(lambda: webbrowser.open(third_party_url))
    tp_top.addWidget(btn_tp_url)
    tp_top.addStretch()
    tp_col.addLayout(tp_top)

    tp_actions = QHBoxLayout()
    tp_actions.setContentsMargins(0, 0, 0, 0)
    tp_actions.setSpacing(8)

    btn_manage_fbc = QPushButton(tr("about.btn_install_recommended_fbc", ver=third_party_version))
    btn_manage_fbc.setObjectName("SecondaryButton")
    btn_manage_fbc.setProperty("variant", "secondary")
    btn_manage_fbc.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_manage_fbc.setVisible(False)
    btn_manage_fbc.clicked.connect(lambda: win.install_recommended_fbc())
    tp_actions.addWidget(btn_manage_fbc)

    btn_choose_fbc = QPushButton(tr("about.btn_choose_fbc"))
    btn_choose_fbc.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_choose_fbc.clicked.connect(lambda: win.choose_custom_fbc_binary())
    tp_actions.addWidget(btn_choose_fbc)
    tp_actions.addStretch()
    tp_col.addLayout(tp_actions)

    add_setting_row(l_author, tr("about.lbl_third_party"), third_party_name, tp_widget)
    l_author.addStretch()
    grid.addWidget(card_author, 0, 1, 2, 1)

    layout.addLayout(grid)
    layout.addStretch()

    return AboutPageRefs(
        lbl_app_version=lbl_app_version,
        btn_check_updates=btn_check_updates,
        lbl_third_party_ver=lbl_third_party_ver,
        btn_manage_fbc=btn_manage_fbc,
    )
