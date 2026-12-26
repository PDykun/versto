"""Сборка страницы «Периодика» (3-колоночный макет со сворачиваемой панелью «Источники»)."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from core.i18n import tr
from ui.pages.refs import FeedsPageRefs
from ui.svg_icons import SvgIconButton
from ui.theme import BadgeButton, CountBadge, PillSelector


def build_feeds_page(window, container: QWidget) -> FeedsPageRefs:
    """Создаёт 3-колоночный интерфейс вкладки «Периодика» и возвращает FeedsPageRefs."""
    root = QVBoxLayout(container)
    root.setContentsMargins(0, 0, 0, 0)
    root.setSpacing(0)

    splitter = QSplitter(Qt.Orientation.Horizontal, container)
    splitter.setObjectName("feeds_splitter")
    splitter.setChildrenCollapsible(False)
    splitter.setHandleWidth(6)
    root.addWidget(splitter, 1)

    # ── 1. Левая колонка: Источники и подписки ───────────────────────────
    left_panel = QFrame(splitter)
    left_panel.setObjectName("feeds_left_panel")
    left_panel.setMinimumWidth(210)
    left_lay = QVBoxLayout(left_panel)
    left_lay.setContentsMargins(12, 12, 12, 12)
    left_lay.setSpacing(8)

    left_hdr_row = QHBoxLayout()
    left_hdr_row.setSpacing(6)
    left_hdr = QLabel(tr("feeds.rail_title"), left_panel)
    left_hdr.setObjectName("RowTitle")
    left_hdr_row.addWidget(left_hdr, 1)
    btn_toggle_stream = QPushButton(tr("feeds.btn_hide_stream"), left_panel)
    btn_toggle_stream.setObjectName("btn_feeds_toggle_stream")
    btn_toggle_stream.setFlat(True)
    btn_toggle_stream.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_toggle_stream.setToolTip(tr("feeds.tip_hide_stream"))
    btn_toggle_stream.clicked.connect(lambda: window.feeds_toggle_stream_visible())
    left_hdr_row.addWidget(btn_toggle_stream)
    left_lay.addLayout(left_hdr_row)

    left_actions_row1 = QHBoxLayout()
    left_actions_row1.setSpacing(6)
    btn_add = QPushButton(tr("feeds.btn_add_feed"), left_panel)
    btn_add.setObjectName("btn_feeds_add")
    btn_add.setProperty("variant", "primary")
    btn_add.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_add.clicked.connect(lambda: window.feeds_add_subscription())
    btn_add_url = QPushButton(tr("feeds.btn_add_url"), left_panel)
    btn_add_url.setObjectName("btn_feeds_add_url")
    btn_add_url.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_add_url.clicked.connect(lambda: window.open_web_article_dialog())
    left_actions_row1.addWidget(btn_add, 1)
    left_actions_row1.addWidget(btn_add_url)
    left_lay.addLayout(left_actions_row1)

    left_actions_row2 = QHBoxLayout()
    left_actions_row2.setSpacing(6)
    btn_refresh = QPushButton(tr("feeds.btn_refresh_all"), left_panel)
    btn_refresh.setObjectName("btn_feeds_refresh")
    btn_refresh.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_refresh.clicked.connect(lambda: window.feeds_refresh_all())
    btn_opml = QPushButton(tr("feeds.btn_opml"), left_panel)
    btn_opml.setObjectName("btn_feeds_opml")
    btn_opml.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_opml.clicked.connect(lambda: window.feeds_open_opml_menu())
    left_actions_row2.addWidget(btn_refresh, 1)
    left_actions_row2.addWidget(btn_opml)
    left_lay.addLayout(left_actions_row2)

    buckets_list = QListWidget(left_panel)
    buckets_list.setObjectName("feeds_buckets_list")
    buckets_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    buckets_list.setMaximumHeight(165)
    for bucket_id, label_key in (
        ("all", "feeds.bucket_all"),
        ("clipper", "feeds.bucket_clipper"),
        ("digest_queue", "feeds.bucket_queued"),
        ("delivered", "feeds.filter_read"),
        ("archive", "feeds.bucket_archive"),
    ):
        it = QListWidgetItem(tr(label_key))
        it.setData(Qt.ItemDataRole.UserRole, bucket_id)
        buckets_list.addItem(it)
    buckets_list.setCurrentRow(0)
    buckets_list.currentRowChanged.connect(lambda _row: window.feeds_on_bucket_selected())
    left_lay.addWidget(buckets_list)

    subs_hdr_row = QHBoxLayout()
    subs_hdr_row.setSpacing(6)
    subs_hdr = QLabel(tr("feeds.section_subscriptions"), left_panel)
    subs_hdr.setObjectName("SectionHeader")
    subs_hdr_row.addWidget(subs_hdr, 1)
    btn_delete_feed = QPushButton(tr("feeds.btn_delete_feed"), left_panel)
    btn_delete_feed.setObjectName("btn_feeds_delete_feed")
    btn_delete_feed.setFlat(True)
    btn_delete_feed.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_delete_feed.clicked.connect(lambda: window.feeds_delete_selected_subscription())
    subs_hdr_row.addWidget(btn_delete_feed)
    left_lay.addLayout(subs_hdr_row)

    subs_list = QListWidget(left_panel)
    subs_list.setObjectName("feeds_subscriptions_list")
    subs_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    subs_list.currentRowChanged.connect(lambda _row: window.feeds_on_subscription_selected())
    left_lay.addWidget(subs_list, 1)

    splitter.addWidget(left_panel)

    # ── 2. Центральная колонка: «Поток чтения» ───────────────────────────
    stream_panel = QFrame(splitter)
    stream_panel.setObjectName("feeds_stream_panel")
    stream_panel.setMinimumWidth(320)
    stream_lay = QVBoxLayout(stream_panel)
    stream_lay.setContentsMargins(12, 12, 12, 12)
    stream_lay.setSpacing(8)

    stream_hdr_row = QHBoxLayout()
    stream_hdr_row.setSpacing(6)
    btn_toggle_left = SvgIconButton("sidebar_collapse", icon_size=14, parent=stream_panel)
    btn_toggle_left.setObjectName("SourceRailToggleBtn")
    btn_toggle_left.setFixedSize(24, 24)
    btn_toggle_left.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_toggle_left.setToolTip(tr("feeds.tip_collapse_sources"))
    btn_toggle_left.clicked.connect(lambda: window.toggle_active_left_panel())
    stream_hdr_row.addWidget(btn_toggle_left)

    stream_hdr = QLabel(tr("feeds.stream_title"), stream_panel)
    stream_hdr.setObjectName("RowTitle")
    stream_hdr_row.addWidget(stream_hdr)

    stream_count_badge = CountBadge(0, stream_panel)
    stream_count_badge.setObjectName("feeds_stream_count_badge")
    stream_hdr_row.addWidget(stream_count_badge, 0, Qt.AlignmentFlag.AlignVCenter)
    stream_hdr_row.addStretch(1)
    stream_lay.addLayout(stream_hdr_row)

    search_edit = QLineEdit(stream_panel)
    search_edit.setObjectName("feeds_search_edit")
    search_edit.setPlaceholderText(tr("feeds.search_placeholder"))
    search_edit.setClearButtonEnabled(True)
    search_edit.textChanged.connect(lambda _txt: window.refresh_feeds_stream())
    stream_lay.addWidget(search_edit)

    state_filter = PillSelector(
        [
            (tr("feeds.filter_all"), "all"),
            (tr("feeds.filter_inbox"), "inbox"),
            (tr("feeds.filter_queued"), "digest_queue"),
            (tr("feeds.filter_read"), "delivered"),
            (tr("feeds.bucket_archive"), "archived"),
        ],
        default="all",
        callback=lambda _val: window.refresh_feeds_stream(),
        parent=stream_panel,
        segmented=True,
        compact=True,
    )
    state_filter.setObjectName("feeds_state_filter")
    stream_lay.addWidget(state_filter)

    stream_splitter = QSplitter(Qt.Orientation.Vertical, stream_panel)
    stream_splitter.setObjectName("feeds_stream_splitter")
    stream_splitter.setChildrenCollapsible(False)
    stream_splitter.setHandleWidth(6)

    items_list = QListWidget(stream_splitter)
    items_list.setObjectName("feeds_items_list")
    items_list.setWordWrap(True)
    items_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
    items_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    items_list.currentRowChanged.connect(lambda _row: window.feeds_update_item_actions())
    items_list.itemSelectionChanged.connect(lambda: window.feeds_update_item_actions())
    items_list.itemDoubleClicked.connect(lambda _it: window.feeds_toggle_selected_item_queued())
    stream_splitter.addWidget(items_list)

    preview_panel = QFrame(stream_splitter)
    preview_panel.setObjectName("feeds_preview_panel")
    preview_panel.setMinimumHeight(96)
    preview_lay = QVBoxLayout(preview_panel)
    preview_lay.setContentsMargins(10, 8, 10, 8)
    preview_lay.setSpacing(4)

    lbl_preview_title = QLabel(tr("feeds.preview_empty"), preview_panel)
    lbl_preview_title.setObjectName("lbl_feeds_preview_title")
    lbl_preview_title.setWordWrap(True)
    preview_lay.addWidget(lbl_preview_title)

    lbl_preview_meta = QLabel("", preview_panel)
    lbl_preview_meta.setObjectName("lbl_feeds_preview_meta")
    lbl_preview_meta.setProperty("muted", True)
    lbl_preview_meta.setWordWrap(True)
    lbl_preview_meta.setVisible(False)
    preview_lay.addWidget(lbl_preview_meta)

    preview_text = QPlainTextEdit(preview_panel)
    preview_text.setObjectName("feeds_preview_text")
    preview_text.setReadOnly(True)
    preview_text.setFrameShape(QFrame.Shape.NoFrame)
    preview_text.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    preview_lay.addWidget(preview_text, 1)

    stream_splitter.addWidget(preview_panel)
    stream_splitter.setStretchFactor(0, 3)
    stream_splitter.setStretchFactor(1, 1)
    stream_splitter.setSizes([360, 150])
    stream_lay.addWidget(stream_splitter, 1)

    lbl_stream_status = QLabel("", stream_panel)
    lbl_stream_status.setObjectName("lbl_feeds_stream_status")
    lbl_stream_status.setProperty("muted", True)
    lbl_stream_status.setWordWrap(True)
    lbl_stream_status.setVisible(False)
    stream_lay.addWidget(lbl_stream_status)

    item_actions_row = QHBoxLayout()
    item_actions_row.setSpacing(6)
    btn_item_queue = QPushButton(tr("feeds.btn_queue_item"), stream_panel)
    btn_item_queue.setObjectName("btn_feeds_item_queue")
    btn_item_queue.setProperty("variant", "primary")
    btn_item_queue.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_item_queue.clicked.connect(lambda: window.feeds_toggle_selected_item_queued())

    btn_item_read = QPushButton(tr("feeds.btn_mark_read"), stream_panel)
    btn_item_read.setObjectName("btn_feeds_item_read")
    btn_item_read.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_item_read.clicked.connect(lambda: window.feeds_mark_selected_item_read())

    btn_item_archive = QPushButton(tr("feeds.btn_archive"), stream_panel)
    btn_item_archive.setObjectName("btn_feeds_item_archive")
    btn_item_archive.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_item_archive.clicked.connect(lambda: window.feeds_archive_selected_item())

    btn_item_conv = SvgIconButton("converter_rail", icon_size=14, parent=stream_panel)
    btn_item_conv.setObjectName("btn_feeds_item_converter")
    btn_item_conv.setFixedSize(28, 28)
    btn_item_conv.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_item_conv.setToolTip(tr("feeds.tip_to_converter"))
    btn_item_conv.clicked.connect(lambda: window.feeds_send_selected_item_to_converter())

    btn_item_open = SvgIconButton("globe", icon_size=14, parent=stream_panel)
    btn_item_open.setObjectName("btn_feeds_item_open")
    btn_item_open.setFixedSize(28, 28)
    btn_item_open.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_item_open.setToolTip(tr("feeds.tip_open_browser"))
    btn_item_open.clicked.connect(lambda: window.feeds_open_selected_item_in_browser())

    item_actions_row.addWidget(btn_item_queue)
    item_actions_row.addWidget(btn_item_read)
    item_actions_row.addWidget(btn_item_archive)
    item_actions_row.addStretch(1)
    item_actions_row.addWidget(btn_item_conv)
    item_actions_row.addWidget(btn_item_open)
    stream_lay.addLayout(item_actions_row)

    splitter.addWidget(stream_panel)

    # ── 3. Правая колонка: Очередь дайджеста, Авто-дайджесты, История ────
    right_panel = QFrame(splitter)
    right_panel.setObjectName("feeds_right_panel")
    right_panel.setMinimumWidth(260)
    right_lay = QVBoxLayout(right_panel)
    right_lay.setContentsMargins(12, 12, 12, 12)
    right_lay.setSpacing(8)

    right_hdr = QLabel(tr("feeds.right_title"), right_panel)
    right_hdr.setObjectName("RowTitle")
    right_lay.addWidget(right_hdr)

    sec_queue = QLabel(tr("feeds.sec_queue"), right_panel)
    sec_queue.setObjectName("SectionHeader")
    right_lay.addWidget(sec_queue)

    lbl_queue_summary = QLabel(tr("feeds.queue_summary", count=0, minutes=0), right_panel)
    lbl_queue_summary.setObjectName("lbl_feeds_queue_summary")
    lbl_queue_summary.setProperty("muted", True)
    right_lay.addWidget(lbl_queue_summary)

    queue_list = QListWidget(right_panel)
    queue_list.setObjectName("feeds_queue_list")
    queue_list.setWordWrap(True)
    queue_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    right_lay.addWidget(queue_list, 2)

    queue_actions_row1 = QHBoxLayout()
    queue_actions_row1.setSpacing(6)
    btn_build_digest = BadgeButton(tr("feeds.btn_build_digest"), right_panel)
    btn_build_digest.setObjectName("btn_feeds_build_digest")
    btn_build_digest.setProperty("variant", "primary")
    btn_build_digest.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_build_digest.clicked.connect(lambda: window.feeds_build_manual_digest(send_to_reader=False))

    btn_clear_queue = BadgeButton(tr("feeds.btn_clear_queue"), right_panel)
    btn_clear_queue.setObjectName("btn_feeds_clear_queue")
    btn_clear_queue.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_clear_queue.clicked.connect(lambda: window.feeds_clear_digest_queue())

    queue_actions_row1.addWidget(btn_build_digest, 1)
    queue_actions_row1.addWidget(btn_clear_queue)
    right_lay.addLayout(queue_actions_row1)

    btn_build_send = BadgeButton(tr("feeds.btn_build_send"), right_panel)
    btn_build_send.setObjectName("btn_feeds_build_send")
    btn_build_send.setProperty("variant", "secondary")
    btn_build_send.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_build_send.clicked.connect(lambda: window.feeds_build_manual_digest(send_to_reader=True))
    right_lay.addWidget(btn_build_send)

    recipes_hdr_row = QHBoxLayout()
    recipes_hdr_row.setSpacing(6)
    sec_recipes = QLabel(tr("feeds.sec_recipes"), right_panel)
    sec_recipes.setObjectName("SectionHeader")
    recipes_hdr_row.addWidget(sec_recipes, 1)
    btn_add_recipe = QPushButton(tr("feeds.btn_add_recipe"), right_panel)
    btn_add_recipe.setObjectName("btn_feeds_add_recipe")
    btn_add_recipe.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_add_recipe.clicked.connect(lambda: window.feeds_add_recipe())
    recipes_hdr_row.addWidget(btn_add_recipe)
    right_lay.addLayout(recipes_hdr_row)

    recipes_list = QListWidget(right_panel)
    recipes_list.setObjectName("feeds_recipes_list")
    recipes_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    recipes_list.setMaximumHeight(120)
    recipes_list.itemDoubleClicked.connect(lambda _it: window.feeds_edit_selected_recipe())
    right_lay.addWidget(recipes_list, 1)

    recipes_btn_row = QHBoxLayout()
    recipes_btn_row.setSpacing(6)
    btn_run_recipe = QPushButton(tr("feeds.btn_run_recipe"), right_panel)
    btn_run_recipe.setObjectName("btn_feeds_run_recipe")
    btn_run_recipe.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_run_recipe.clicked.connect(lambda: window.feeds_run_selected_recipe())
    btn_edit_recipe = QPushButton(tr("feeds.btn_edit_recipe"), right_panel)
    btn_edit_recipe.setObjectName("btn_feeds_edit_recipe")
    btn_edit_recipe.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_edit_recipe.clicked.connect(lambda: window.feeds_edit_selected_recipe())
    btn_delete_recipe = QPushButton(tr("feeds.btn_delete_recipe"), right_panel)
    btn_delete_recipe.setObjectName("btn_feeds_delete_recipe")
    btn_delete_recipe.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_delete_recipe.clicked.connect(lambda: window.feeds_delete_selected_recipe())
    recipes_btn_row.addWidget(btn_run_recipe, 1)
    recipes_btn_row.addWidget(btn_edit_recipe)
    recipes_btn_row.addWidget(btn_delete_recipe)
    right_lay.addLayout(recipes_btn_row)

    runs_hdr_row = QHBoxLayout()
    runs_hdr_row.setSpacing(6)
    sec_history = QLabel(tr("feeds.sec_history"), right_panel)
    sec_history.setObjectName("SectionHeader")
    runs_hdr_row.addWidget(sec_history, 1)
    btn_open_runs_folder = QPushButton(tr("feeds.btn_open_digest_folder"), right_panel)
    btn_open_runs_folder.setObjectName("btn_feeds_open_runs_folder")
    btn_open_runs_folder.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_open_runs_folder.clicked.connect(lambda: window.feeds_open_digests_folder())
    runs_hdr_row.addWidget(btn_open_runs_folder)
    right_lay.addLayout(runs_hdr_row)

    runs_list = QListWidget(right_panel)
    runs_list.setObjectName("feeds_runs_list")
    runs_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    runs_list.setMaximumHeight(130)
    runs_list.itemDoubleClicked.connect(lambda _it: window.feeds_open_selected_run_in_converter())
    right_lay.addWidget(runs_list, 1)

    splitter.addWidget(right_panel)
    splitter.setStretchFactor(0, 0)
    splitter.setStretchFactor(1, 2)
    splitter.setStretchFactor(2, 1)
    splitter.setSizes([235, 520, 325])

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
        btn_feeds_delete_feed=btn_delete_feed,
        btn_feeds_toggle_stream=btn_toggle_stream,
        btn_feeds_toggle_left=btn_toggle_left,
        feeds_stream_count_badge=stream_count_badge,
        feeds_search_edit=search_edit,
        feeds_state_filter=state_filter,
        feeds_stream_splitter=stream_splitter,
        feeds_items_list=items_list,
        feeds_preview_panel=preview_panel,
        lbl_feeds_preview_title=lbl_preview_title,
        lbl_feeds_preview_meta=lbl_preview_meta,
        feeds_preview_text=preview_text,
        lbl_feeds_stream_status=lbl_stream_status,
        btn_feeds_item_queue=btn_item_queue,
        btn_feeds_item_read=btn_item_read,
        btn_feeds_item_archive=btn_item_archive,
        btn_feeds_item_converter=btn_item_conv,
        btn_feeds_item_open=btn_item_open,
        lbl_feeds_queue_summary=lbl_queue_summary,
        feeds_queue_list=queue_list,
        btn_feeds_build_digest=btn_build_digest,
        btn_feeds_build_send=btn_build_send,
        btn_feeds_clear_queue=btn_clear_queue,
        feeds_recipes_list=recipes_list,
        btn_feeds_add_recipe=btn_add_recipe,
        btn_feeds_edit_recipe=btn_edit_recipe,
        btn_feeds_run_recipe=btn_run_recipe,
        btn_feeds_delete_recipe=btn_delete_recipe,
        feeds_runs_list=runs_list,
        btn_feeds_open_runs_folder=btn_open_runs_folder,
    )
