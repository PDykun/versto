"""Сборка страницы «Периодика» (Вариант A: 3 колонки с возможностью скрытия «Потока чтения»)."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from core.i18n import tr
from ui.pages.refs import FeedsPageRefs
from ui.theme import PillSelector


def build_feeds_page(window, container: QWidget) -> FeedsPageRefs:
    """Создаёт 3-колоночный интерфейс вкладки «Периодика» и возвращает FeedsPageRefs."""
    root = QVBoxLayout(container)
    root.setContentsMargins(10, 10, 10, 10)
    root.setSpacing(8)

    splitter = QSplitter(Qt.Orientation.Horizontal, container)
    splitter.setObjectName("feeds_splitter")
    splitter.setChildrenCollapsible(False)
    root.addWidget(splitter, 1)

    # ── 1. Левая колонка: Источники и подписки ───────────────────────────
    left_panel = QFrame(splitter)
    left_panel.setObjectName("feeds_left_panel")
    left_panel.setProperty("card", True)
    left_panel.setMinimumWidth(210)
    left_lay = QVBoxLayout(left_panel)
    left_lay.setContentsMargins(10, 10, 10, 10)
    left_lay.setSpacing(8)

    left_hdr = QLabel(tr("feeds.rail_title"), left_panel)
    left_hdr.setProperty("sectionTitle", True)
    left_lay.addWidget(left_hdr)

    left_actions_row1 = QHBoxLayout()
    left_actions_row1.setSpacing(6)
    btn_add = QPushButton(tr("feeds.btn_add_feed"), left_panel)
    btn_add.setObjectName("btn_feeds_add")
    btn_add.setProperty("accent", True)
    btn_add.clicked.connect(lambda: window.feeds_add_subscription())
    btn_add_url = QPushButton(tr("feeds.btn_add_url"), left_panel)
    btn_add_url.setObjectName("btn_feeds_add_url")
    btn_add_url.clicked.connect(lambda: window.open_web_article_dialog())
    left_actions_row1.addWidget(btn_add, 1)
    left_actions_row1.addWidget(btn_add_url)
    left_lay.addLayout(left_actions_row1)

    left_actions_row2 = QHBoxLayout()
    left_actions_row2.setSpacing(6)
    btn_refresh = QPushButton(tr("feeds.btn_refresh_all"), left_panel)
    btn_refresh.setObjectName("btn_feeds_refresh")
    btn_refresh.clicked.connect(lambda: window.feeds_refresh_all())
    btn_opml = QPushButton(tr("feeds.btn_opml"), left_panel)
    btn_opml.setObjectName("btn_feeds_opml")
    btn_opml.clicked.connect(lambda: window.feeds_open_opml_menu())
    left_actions_row2.addWidget(btn_refresh, 1)
    left_actions_row2.addWidget(btn_opml)
    left_lay.addLayout(left_actions_row2)

    buckets_list = QListWidget(left_panel)
    buckets_list.setObjectName("feeds_buckets_list")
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
    subs_hdr.setProperty("muted", True)
    subs_hdr_row.addWidget(subs_hdr, 1)
    btn_delete_feed = QPushButton(tr("feeds.btn_delete_feed"), left_panel)
    btn_delete_feed.setObjectName("btn_feeds_delete_feed")
    btn_delete_feed.setFlat(True)
    btn_delete_feed.clicked.connect(lambda: window.feeds_delete_selected_subscription())
    subs_hdr_row.addWidget(btn_delete_feed)
    left_lay.addLayout(subs_hdr_row)

    subs_list = QListWidget(left_panel)
    subs_list.setObjectName("feeds_subscriptions_list")
    subs_list.currentRowChanged.connect(lambda _row: window.feeds_on_subscription_selected())
    left_lay.addWidget(subs_list, 1)

    splitter.addWidget(left_panel)

    # ── 2. Центральная колонка: «Поток чтения» (скрываемая) ──────────────
    stream_panel = QFrame(splitter)
    stream_panel.setObjectName("feeds_stream_panel")
    stream_panel.setProperty("card", True)
    stream_panel.setMinimumWidth(280)
    stream_lay = QVBoxLayout(stream_panel)
    stream_lay.setContentsMargins(10, 10, 10, 10)
    stream_lay.setSpacing(8)

    stream_hdr_row = QHBoxLayout()
    stream_hdr_row.setSpacing(6)
    stream_hdr = QLabel(tr("feeds.stream_title"), stream_panel)
    stream_hdr.setProperty("sectionTitle", True)
    stream_hdr_row.addWidget(stream_hdr, 1)
    btn_hide_stream = QPushButton(tr("feeds.btn_hide_stream"), stream_panel)
    btn_hide_stream.setObjectName("btn_feeds_hide_stream")
    btn_hide_stream.setToolTip(tr("feeds.tip_hide_stream"))
    btn_hide_stream.clicked.connect(lambda: window.set_feeds_stream_hidden(True))
    stream_hdr_row.addWidget(btn_hide_stream)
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

    items_list = QListWidget(stream_panel)
    items_list.setObjectName("feeds_items_list")
    items_list.setWordWrap(True)
    items_list.currentRowChanged.connect(lambda _row: window.feeds_update_item_actions())
    items_list.itemDoubleClicked.connect(lambda _it: window.feeds_toggle_selected_item_queued())
    stream_lay.addWidget(items_list, 1)

    lbl_stream_status = QLabel("", stream_panel)
    lbl_stream_status.setObjectName("lbl_feeds_stream_status")
    lbl_stream_status.setProperty("muted", True)
    lbl_stream_status.setWordWrap(True)
    stream_lay.addWidget(lbl_stream_status)

    item_actions_row = QHBoxLayout()
    item_actions_row.setSpacing(6)
    btn_item_queue = QPushButton(tr("feeds.btn_queue_item"), stream_panel)
    btn_item_queue.setObjectName("btn_feeds_item_queue")
    btn_item_queue.setProperty("accent", True)
    btn_item_queue.clicked.connect(lambda: window.feeds_toggle_selected_item_queued())
    btn_item_read = QPushButton(tr("feeds.btn_mark_read"), stream_panel)
    btn_item_read.setObjectName("btn_feeds_item_read")
    btn_item_read.clicked.connect(lambda: window.feeds_mark_selected_item_read())
    btn_item_star = QPushButton(tr("feeds.btn_star"), stream_panel)
    btn_item_star.setObjectName("btn_feeds_item_star")
    btn_item_star.setMaximumWidth(36)
    btn_item_star.clicked.connect(lambda: window.feeds_toggle_selected_item_starred())
    btn_item_archive = QPushButton(tr("feeds.btn_archive"), stream_panel)
    btn_item_archive.setObjectName("btn_feeds_item_archive")
    btn_item_archive.clicked.connect(lambda: window.feeds_archive_selected_item())
    btn_item_conv = QPushButton(tr("feeds.btn_to_converter"), stream_panel)
    btn_item_conv.setObjectName("btn_feeds_item_converter")
    btn_item_conv.clicked.connect(lambda: window.feeds_send_selected_item_to_converter())
    btn_item_open = QPushButton(tr("feeds.btn_open_browser"), stream_panel)
    btn_item_open.setObjectName("btn_feeds_item_open")
    btn_item_open.clicked.connect(lambda: window.feeds_open_selected_item_in_browser())
    for b in (
        btn_item_queue,
        btn_item_read,
        btn_item_star,
        btn_item_archive,
        btn_item_conv,
        btn_item_open,
    ):
        item_actions_row.addWidget(b)
    stream_lay.addLayout(item_actions_row)

    splitter.addWidget(stream_panel)

    # ── 3. Правая колонка: Очередь дайджеста, Авто-дайджесты, История ────
    right_panel = QFrame(splitter)
    right_panel.setObjectName("feeds_right_panel")
    right_panel.setProperty("card", True)
    right_panel.setMinimumWidth(260)
    right_lay = QVBoxLayout(right_panel)
    right_lay.setContentsMargins(10, 10, 10, 10)
    right_lay.setSpacing(8)

    right_hdr_row = QHBoxLayout()
    right_hdr_row.setSpacing(6)
    right_hdr = QLabel(tr("feeds.right_title"), right_panel)
    right_hdr.setProperty("sectionTitle", True)
    right_hdr_row.addWidget(right_hdr, 1)
    btn_show_stream = QPushButton(tr("feeds.btn_show_stream"), right_panel)
    btn_show_stream.setObjectName("btn_feeds_show_stream")
    btn_show_stream.setToolTip(tr("feeds.tip_show_stream"))
    btn_show_stream.setVisible(False)
    btn_show_stream.clicked.connect(lambda: window.set_feeds_stream_hidden(False))
    right_hdr_row.addWidget(btn_show_stream)
    right_lay.addLayout(right_hdr_row)

    sec_queue = QLabel(tr("feeds.sec_queue"), right_panel)
    sec_queue.setProperty("muted", True)
    right_lay.addWidget(sec_queue)

    lbl_queue_summary = QLabel(tr("feeds.queue_summary", count=0, minutes=0), right_panel)
    lbl_queue_summary.setObjectName("lbl_feeds_queue_summary")
    right_lay.addWidget(lbl_queue_summary)

    queue_list = QListWidget(right_panel)
    queue_list.setObjectName("feeds_queue_list")
    queue_list.setWordWrap(True)
    right_lay.addWidget(queue_list, 2)

    queue_actions_row = QHBoxLayout()
    queue_actions_row.setSpacing(6)
    btn_build_digest = QPushButton(tr("feeds.btn_build_digest"), right_panel)
    btn_build_digest.setObjectName("btn_feeds_build_digest")
    btn_build_digest.setProperty("accent", True)
    btn_build_digest.clicked.connect(lambda: window.feeds_build_manual_digest(send_to_reader=False))
    btn_build_send = QPushButton(tr("feeds.btn_build_send"), right_panel)
    btn_build_send.setObjectName("btn_feeds_build_send")
    btn_build_send.clicked.connect(lambda: window.feeds_build_manual_digest(send_to_reader=True))
    btn_clear_queue = QPushButton(tr("feeds.btn_clear_queue"), right_panel)
    btn_clear_queue.setObjectName("btn_feeds_clear_queue")
    btn_clear_queue.clicked.connect(lambda: window.feeds_clear_digest_queue())
    queue_actions_row.addWidget(btn_build_digest, 1)
    queue_actions_row.addWidget(btn_build_send, 1)
    queue_actions_row.addWidget(btn_clear_queue)
    right_lay.addLayout(queue_actions_row)

    recipes_hdr_row = QHBoxLayout()
    recipes_hdr_row.setSpacing(6)
    sec_recipes = QLabel(tr("feeds.sec_recipes"), right_panel)
    sec_recipes.setProperty("muted", True)
    recipes_hdr_row.addWidget(sec_recipes, 1)
    btn_add_recipe = QPushButton(tr("feeds.btn_add_recipe"), right_panel)
    btn_add_recipe.setObjectName("btn_feeds_add_recipe")
    btn_add_recipe.clicked.connect(lambda: window.feeds_add_recipe())
    recipes_hdr_row.addWidget(btn_add_recipe)
    right_lay.addLayout(recipes_hdr_row)

    recipes_list = QListWidget(right_panel)
    recipes_list.setObjectName("feeds_recipes_list")
    recipes_list.setMaximumHeight(120)
    recipes_list.itemDoubleClicked.connect(lambda _it: window.feeds_edit_selected_recipe())
    right_lay.addWidget(recipes_list, 1)

    recipes_btn_row = QHBoxLayout()
    recipes_btn_row.setSpacing(6)
    btn_run_recipe = QPushButton(tr("feeds.btn_run_recipe"), right_panel)
    btn_run_recipe.setObjectName("btn_feeds_run_recipe")
    btn_run_recipe.clicked.connect(lambda: window.feeds_run_selected_recipe())
    btn_edit_recipe = QPushButton(tr("feeds.btn_edit_recipe"), right_panel)
    btn_edit_recipe.setObjectName("btn_feeds_edit_recipe")
    btn_edit_recipe.clicked.connect(lambda: window.feeds_edit_selected_recipe())
    btn_delete_recipe = QPushButton(tr("feeds.btn_delete_recipe"), right_panel)
    btn_delete_recipe.setObjectName("btn_feeds_delete_recipe")
    btn_delete_recipe.clicked.connect(lambda: window.feeds_delete_selected_recipe())
    recipes_btn_row.addWidget(btn_run_recipe, 1)
    recipes_btn_row.addWidget(btn_edit_recipe)
    recipes_btn_row.addWidget(btn_delete_recipe)
    right_lay.addLayout(recipes_btn_row)

    runs_hdr_row = QHBoxLayout()
    runs_hdr_row.setSpacing(6)
    sec_history = QLabel(tr("feeds.sec_history"), right_panel)
    sec_history.setProperty("muted", True)
    runs_hdr_row.addWidget(sec_history, 1)
    btn_open_runs_folder = QPushButton(tr("feeds.btn_open_digest_folder"), right_panel)
    btn_open_runs_folder.setObjectName("btn_feeds_open_runs_folder")
    btn_open_runs_folder.clicked.connect(lambda: window.feeds_open_digests_folder())
    runs_hdr_row.addWidget(btn_open_runs_folder)
    right_lay.addLayout(runs_hdr_row)

    runs_list = QListWidget(right_panel)
    runs_list.setObjectName("feeds_runs_list")
    runs_list.setMaximumHeight(130)
    runs_list.itemDoubleClicked.connect(lambda _it: window.feeds_open_selected_run_in_converter())
    right_lay.addWidget(runs_list, 1)

    splitter.addWidget(right_panel)
    splitter.setStretchFactor(0, 0)
    splitter.setStretchFactor(1, 2)
    splitter.setStretchFactor(2, 1)
    splitter.setSizes([240, 520, 340])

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
        feeds_search_edit=search_edit,
        feeds_state_filter=state_filter,
        btn_feeds_hide_stream=btn_hide_stream,
        btn_feeds_show_stream=btn_show_stream,
        feeds_items_list=items_list,
        lbl_feeds_stream_status=lbl_stream_status,
        btn_feeds_item_queue=btn_item_queue,
        btn_feeds_item_read=btn_item_read,
        btn_feeds_item_star=btn_item_star,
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
