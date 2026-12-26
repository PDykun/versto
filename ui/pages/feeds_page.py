"""Страница «Периодика»: подписки RSS/Substack, поток чтения и встроенный ридер статей."""

from __future__ import annotations

from typing import Any

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from core.i18n import tr
from ui.pages.refs import FeedsPageRefs
from ui.svg_icons import SvgIconButton
from ui.theme import BadgeButton, CountBadge, PillSelector


def build_feeds_page(win: Any, parent: QWidget) -> FeedsPageRefs:
    """Строит 3-колоночную страницу «Периодика»: Источники | Поток чтения | Ридер статей."""
    root = QVBoxLayout(parent)
    root.setContentsMargins(0, 0, 0, 0)
    root.setSpacing(10)

    splitter = QSplitter(Qt.Orientation.Horizontal, parent)
    splitter.setObjectName("feeds_splitter")
    splitter.setChildrenCollapsible(False)

    # ── Левая колонка: корзины и подписки ────────────────────────────────────
    left_panel = QFrame(splitter)
    left_panel.setObjectName("SectionCard")
    left_panel.setMinimumWidth(200)
    left_lay = QVBoxLayout(left_panel)
    left_lay.setContentsMargins(10, 10, 10, 10)
    left_lay.setSpacing(8)

    left_hdr = QLabel(tr("feeds.sec_sources"), left_panel)
    left_hdr.setObjectName("RowTitle")
    left_lay.addWidget(left_hdr)

    left_btns_row1 = QHBoxLayout()
    left_btns_row1.setSpacing(6)

    btn_add = QPushButton(tr("feeds.btn_add_feed"), left_panel)
    btn_add.setObjectName("btn_feeds_add")
    btn_add.setProperty("variant", "primary")
    btn_add.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_add.clicked.connect(win.feeds_add_subscription)
    left_btns_row1.addWidget(btn_add, 1)

    btn_add_url = QPushButton(tr("feeds.btn_add_url"), left_panel)
    btn_add_url.setObjectName("btn_feeds_add_url")
    btn_add_url.setProperty("variant", "secondary")
    btn_add_url.setToolTip(tr("feeds.tip_add_url"))
    btn_add_url.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_add_url.clicked.connect(lambda: win.open_add_url_dialog() if hasattr(win, "open_add_url_dialog") else None)
    left_btns_row1.addWidget(btn_add_url)
    left_lay.addLayout(left_btns_row1)

    left_btns_row2 = QHBoxLayout()
    left_btns_row2.setSpacing(6)

    btn_refresh = QPushButton(tr("feeds.btn_refresh_all"), left_panel)
    btn_refresh.setObjectName("btn_feeds_refresh")
    btn_refresh.setProperty("variant", "secondary")
    btn_refresh.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_refresh.clicked.connect(win.feeds_refresh_all)
    left_btns_row2.addWidget(btn_refresh, 1)

    btn_opml = QPushButton(tr("feeds.btn_opml_menu"), left_panel)
    btn_opml.setObjectName("btn_feeds_opml")
    btn_opml.setProperty("variant", "secondary")
    btn_opml.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_opml.clicked.connect(win.feeds_open_opml_menu)
    left_btns_row2.addWidget(btn_opml)
    left_lay.addLayout(left_btns_row2)

    buckets_list = QListWidget(left_panel)
    buckets_list.setObjectName("feeds_buckets_list")
    buckets_list.setMaximumHeight(165)
    for bucket_id, i18n_key in (
        ("all", "feeds.bucket_all"),
        ("clipper", "feeds.bucket_clipper"),
        ("digest_queue", "feeds.bucket_queue"),
        ("delivered", "feeds.bucket_delivered"),
        ("archive", "feeds.bucket_archive"),
    ):
        item = QListWidgetItem(tr(i18n_key))
        item.setData(Qt.ItemDataRole.UserRole, bucket_id)
        buckets_list.addItem(item)
    buckets_list.setCurrentRow(0)
    buckets_list.currentRowChanged.connect(lambda _row: win.feeds_on_bucket_selected())
    left_lay.addWidget(buckets_list)

    subs_hdr_row = QHBoxLayout()
    subs_hdr_row.setSpacing(6)
    subs_hdr = QLabel(tr("feeds.sec_subscriptions"), left_panel)
    subs_hdr.setObjectName("RowDesc")
    subs_hdr_row.addWidget(subs_hdr)
    subs_hdr_row.addStretch()

    btn_del_feed = QPushButton("×", left_panel)
    btn_del_feed.setObjectName("btn_feeds_delete_feed")
    btn_del_feed.setProperty("variant", "secondary")
    btn_del_feed.setFixedSize(26, 24)
    btn_del_feed.setToolTip(tr("feeds.tip_delete_feed"))
    btn_del_feed.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_del_feed.setEnabled(False)
    btn_del_feed.clicked.connect(win.feeds_delete_selected_subscription)
    subs_hdr_row.addWidget(btn_del_feed)
    left_lay.addLayout(subs_hdr_row)

    subs_list = QListWidget(left_panel)
    subs_list.setObjectName("feeds_subscriptions_list")
    subs_list.currentRowChanged.connect(lambda _row: win.feeds_on_subscription_selected())
    left_lay.addWidget(subs_list, 1)

    splitter.addWidget(left_panel)

    # ── Центральная колонка: поток чтения (100% высоты) ──────────────────────
    stream_panel = QFrame(splitter)
    stream_panel.setObjectName("SectionCard")
    stream_panel.setMinimumWidth(280)
    stream_lay = QVBoxLayout(stream_panel)
    stream_lay.setContentsMargins(10, 10, 10, 10)
    stream_lay.setSpacing(8)

    stream_top = QHBoxLayout()
    stream_top.setSpacing(8)
    btn_toggle_left = SvgIconButton("sidebar_collapse", icon_size=15, parent=stream_panel)
    btn_toggle_left.setObjectName("btn_feeds_toggle_left")
    btn_toggle_left.setProperty("variant", "secondary")
    btn_toggle_left.setFixedSize(28, 28)
    btn_toggle_left.setToolTip(tr("feeds.tip_toggle_left_panel"))
    btn_toggle_left.clicked.connect(win.toggle_active_left_panel)
    stream_top.addWidget(btn_toggle_left)

    stream_hdr = QLabel(tr("feeds.sec_stream"), stream_panel)
    stream_hdr.setObjectName("RowTitle")
    stream_top.addWidget(stream_hdr)

    stream_count_badge = CountBadge(0, parent=stream_panel)
    stream_count_badge.setObjectName("feeds_stream_count_badge")
    stream_top.addWidget(stream_count_badge)
    stream_top.addStretch(1)

    btn_digests = BadgeButton(tr("feeds.btn_digests"), stream_panel)
    btn_digests.setObjectName("btn_feeds_digests")
    btn_digests.setProperty("variant", "secondary")
    btn_digests.setToolTip(tr("feeds.tip_open_digests"))
    btn_digests.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_digests.clicked.connect(win.feeds_open_digest_manager)
    stream_top.addWidget(btn_digests)
    stream_lay.addLayout(stream_top)

    search_edit = QLineEdit(stream_panel)
    search_edit.setObjectName("feeds_search_edit")
    search_edit.setPlaceholderText(tr("feeds.ph_search"))
    search_edit.setClearButtonEnabled(True)
    search_edit.textChanged.connect(lambda _t: win.refresh_feeds_stream())
    stream_lay.addWidget(search_edit)

    state_filter = PillSelector(
        [
            (tr("feeds.filter_all"), "all"),
            (tr("feeds.filter_inbox"), "inbox"),
            (tr("feeds.filter_queue"), "digest_queue"),
            (tr("feeds.filter_archive"), "archived"),
        ],
        default="all",
        callback=lambda _val: win.refresh_feeds_stream(),
        compact=True,
    )
    stream_lay.addWidget(state_filter)

    items_list = QListWidget(stream_panel)
    items_list.setObjectName("feeds_items_list")
    items_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
    items_list.setWordWrap(True)
    items_list.setUniformItemSizes(False)
    items_list.itemSelectionChanged.connect(win.feeds_update_item_actions)
    items_list.currentRowChanged.connect(lambda _row: win.feeds_update_item_actions())
    items_list.itemDoubleClicked.connect(lambda _it: win.feeds_open_selected_item_in_browser())
    stream_lay.addWidget(items_list, 1)

    lbl_stream_status = QLabel("", stream_panel)
    lbl_stream_status.setObjectName("RowDesc")
    lbl_stream_status.setWordWrap(True)
    lbl_stream_status.setVisible(False)
    stream_lay.addWidget(lbl_stream_status)

    splitter.addWidget(stream_panel)

    # ── Правая колонка: встроенный HTML-ридер статей ─────────────────────────
    right_panel = QFrame(splitter)
    right_panel.setObjectName("SectionCard")
    right_panel.setMinimumWidth(360)
    right_lay = QVBoxLayout(right_panel)
    right_lay.setContentsMargins(10, 10, 10, 10)
    right_lay.setSpacing(8)

    # Верхняя панель ридера: Фокус чтения, навигация Пред/След, шрифт A-/100%/A+, Полный текст
    reader_toolbar = QHBoxLayout()
    reader_toolbar.setSpacing(6)

    btn_focus = QPushButton(tr("feeds.btn_focus_enter"), right_panel)
    btn_focus.setObjectName("btn_feeds_focus")
    btn_focus.setProperty("variant", "secondary")
    btn_focus.setCheckable(True)
    btn_focus.setToolTip(tr("feeds.tip_focus_mode"))
    btn_focus.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_focus.clicked.connect(win.feeds_toggle_focus_mode)
    reader_toolbar.addWidget(btn_focus)

    btn_prev_item = SvgIconButton("chevron_left", icon_size=15, parent=right_panel)
    btn_prev_item.setObjectName("btn_feeds_prev_item")
    btn_prev_item.setProperty("variant", "secondary")
    btn_prev_item.setFixedSize(28, 28)
    btn_prev_item.setToolTip(tr("feeds.tip_prev_article"))
    btn_prev_item.setVisible(False)
    btn_prev_item.clicked.connect(win.feeds_select_prev_item)
    reader_toolbar.addWidget(btn_prev_item)

    btn_next_item = SvgIconButton("chevron_right", icon_size=15, parent=right_panel)
    btn_next_item.setObjectName("btn_feeds_next_item")
    btn_next_item.setProperty("variant", "secondary")
    btn_next_item.setFixedSize(28, 28)
    btn_next_item.setToolTip(tr("feeds.tip_next_article"))
    btn_next_item.setVisible(False)
    btn_next_item.clicked.connect(win.feeds_select_next_item)
    reader_toolbar.addWidget(btn_next_item)

    reader_toolbar.addSpacing(4)

    btn_font_dec = QPushButton("A−", right_panel)
    btn_font_dec.setObjectName("btn_feeds_font_dec")
    btn_font_dec.setProperty("variant", "secondary")
    btn_font_dec.setFixedSize(32, 28)
    btn_font_dec.setToolTip(tr("feeds.tip_font_dec"))
    btn_font_dec.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_font_dec.clicked.connect(lambda: win.feeds_adjust_reader_font_scale(-10))
    reader_toolbar.addWidget(btn_font_dec)

    btn_font_reset = QPushButton("100%", right_panel)
    btn_font_reset.setObjectName("btn_feeds_font_reset")
    btn_font_reset.setProperty("variant", "secondary")
    btn_font_reset.setFixedHeight(28)
    btn_font_reset.setMinimumWidth(48)
    btn_font_reset.setToolTip(tr("feeds.tip_font_reset"))
    btn_font_reset.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_font_reset.clicked.connect(win.feeds_reset_reader_font_scale)
    reader_toolbar.addWidget(btn_font_reset)

    btn_font_inc = QPushButton("A+", right_panel)
    btn_font_inc.setObjectName("btn_feeds_font_inc")
    btn_font_inc.setProperty("variant", "secondary")
    btn_font_inc.setFixedSize(32, 28)
    btn_font_inc.setToolTip(tr("feeds.tip_font_inc"))
    btn_font_inc.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_font_inc.clicked.connect(lambda: win.feeds_adjust_reader_font_scale(10))
    reader_toolbar.addWidget(btn_font_inc)

    reader_toolbar.addStretch(1)

    btn_fetch_full = QPushButton(tr("feeds.btn_fetch_full_text"), right_panel)
    btn_fetch_full.setObjectName("btn_feeds_fetch_full")
    btn_fetch_full.setProperty("variant", "secondary")
    btn_fetch_full.setToolTip(tr("feeds.tip_fetch_full_text"))
    btn_fetch_full.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_fetch_full.setEnabled(False)
    btn_fetch_full.clicked.connect(win.feeds_fetch_selected_article_full_text)
    reader_toolbar.addWidget(btn_fetch_full)

    right_lay.addLayout(reader_toolbar)

    # Область чтения (в фокусе центрируется по ширине до 760px)
    reader_host = QWidget(right_panel)
    reader_host.setObjectName("feeds_reader_host")
    reader_host_lay = QHBoxLayout(reader_host)
    reader_host_lay.setContentsMargins(0, 0, 0, 0)
    reader_host_lay.setSpacing(0)

    reader_browser = QTextBrowser(reader_host)
    reader_browser.setObjectName("feeds_reader_browser")
    reader_browser.setReadOnly(True)
    reader_browser.setOpenExternalLinks(False)
    reader_browser.setOpenLinks(False)
    reader_browser.setFrameShape(QFrame.Shape.NoFrame)
    reader_browser.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
    reader_browser.anchorClicked.connect(win.feeds_on_reader_link_clicked)
    reader_host_lay.addWidget(reader_browser)
    right_lay.addWidget(reader_host, 1)

    # Нижняя панель действий над выбранной статьёй (или мультивыбором)
    item_actions_row = QHBoxLayout()
    item_actions_row.setSpacing(6)

    btn_item_queue = QPushButton(tr("feeds.btn_item_queue"), right_panel)
    btn_item_queue.setObjectName("btn_feeds_item_queue")
    btn_item_queue.setProperty("variant", "secondary")
    btn_item_queue.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_item_queue.setEnabled(False)
    btn_item_queue.clicked.connect(win.feeds_toggle_selected_item_queued)
    item_actions_row.addWidget(btn_item_queue)

    btn_item_read = QPushButton(tr("feeds.btn_item_read"), right_panel)
    btn_item_read.setObjectName("btn_feeds_item_read")
    btn_item_read.setProperty("variant", "secondary")
    btn_item_read.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_item_read.setEnabled(False)
    btn_item_read.clicked.connect(win.feeds_mark_selected_item_read)
    item_actions_row.addWidget(btn_item_read)

    btn_item_archive = QPushButton(tr("feeds.btn_item_archive"), right_panel)
    btn_item_archive.setObjectName("btn_feeds_item_archive")
    btn_item_archive.setProperty("variant", "secondary")
    btn_item_archive.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_item_archive.setEnabled(False)
    btn_item_archive.clicked.connect(win.feeds_archive_selected_item)
    item_actions_row.addWidget(btn_item_archive)

    item_actions_row.addStretch(1)

    btn_item_conv = SvgIconButton("converter_rail", icon_size=15, parent=right_panel)
    btn_item_conv.setObjectName("btn_feeds_item_converter")
    btn_item_conv.setProperty("variant", "secondary")
    btn_item_conv.setFixedSize(28, 28)
    btn_item_conv.setToolTip(tr("feeds.btn_item_converter"))
    btn_item_conv.setEnabled(False)
    btn_item_conv.clicked.connect(win.feeds_send_selected_item_to_converter)
    item_actions_row.addWidget(btn_item_conv)

    btn_item_open = SvgIconButton("globe", icon_size=15, parent=right_panel)
    btn_item_open.setObjectName("btn_feeds_item_open")
    btn_item_open.setProperty("variant", "secondary")
    btn_item_open.setFixedSize(28, 28)
    btn_item_open.setToolTip(tr("feeds.btn_item_open"))
    btn_item_open.setEnabled(False)
    btn_item_open.clicked.connect(win.feeds_open_selected_item_in_browser)
    item_actions_row.addWidget(btn_item_open)

    right_lay.addLayout(item_actions_row)

    splitter.addWidget(right_panel)
    splitter.setStretchFactor(0, 0)
    splitter.setStretchFactor(1, 1)
    splitter.setStretchFactor(2, 2)
    splitter.setSizes([220, 340, 520])

    root.addWidget(splitter, 1)

    return FeedsPageRefs(
        feeds_splitter=splitter,
        feeds_left_panel=left_panel,
        feeds_stream_panel=stream_panel,
        feeds_right_panel=right_panel,
        feeds_buckets_list=buckets_list,
        feeds_subscriptions_list=subs_list,
        btn_feeds_add=btn_add,
        btn_feeds_add_url=btn_add_url,
        btn_feeds_refresh=btn_refresh,
        btn_feeds_opml=btn_opml,
        btn_feeds_delete_feed=btn_del_feed,
        btn_feeds_toggle_left=btn_toggle_left,
        feeds_stream_count_badge=stream_count_badge,
        btn_feeds_digests=btn_digests,
        feeds_search_edit=search_edit,
        feeds_state_filter=state_filter,
        feeds_items_list=items_list,
        lbl_feeds_stream_status=lbl_stream_status,
        btn_feeds_focus=btn_focus,
        btn_feeds_prev_item=btn_prev_item,
        btn_feeds_next_item=btn_next_item,
        btn_feeds_font_dec=btn_font_dec,
        btn_feeds_font_reset=btn_font_reset,
        btn_feeds_font_inc=btn_font_inc,
        btn_feeds_fetch_full=btn_fetch_full,
        feeds_reader_host=reader_host,
        feeds_reader_browser=reader_browser,
        btn_feeds_item_queue=btn_item_queue,
        btn_feeds_item_read=btn_item_read,
        btn_feeds_item_archive=btn_item_archive,
        btn_feeds_item_converter=btn_item_conv,
        btn_feeds_item_open=btn_item_open,
    )
