from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from core.config import DEFAULT_OUTPUT_FORMAT
from core.fb2_processor import FORMAT_EXT_MAP
from core.i18n import tr
from ui.theme import (
    AdaptiveProfileInfoLabel,
    BadgeButton,
    FormatComboBox,
    PillSelector,
    RoundedRowDelegate,
    SvgIconButton,
    SvgIconLabel,
)
from ui.widgets import CheckableHeaderView, ConverterInspectorPanel, ConverterQueueCardsView

CONVERTER_COLUMN_KEYS = ("file", "last", "first", "mid", "series", "num", "title", "target", "status")
BASIC_CONVERTER_HIDDEN_COLUMNS = frozenset({"first", "mid", "series", "num", "target"})


def _build_converter_banner(win):
    banner = QFrame()
    banner.setObjectName("BannerCard")
    b_layout = QHBoxLayout(banner)
    b_layout.setContentsMargins(14, 10, 14, 10)
    b_layout.setSpacing(8)

    btn_add = QPushButton(tr("converter.btn_add"))
    btn_add.setObjectName("SecondaryButton")
    btn_add.setProperty("variant", "secondary")
    btn_add.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_add.clicked.connect(win.load_files)
    b_layout.addWidget(btn_add)

    win.btn_add_url = SvgIconButton("link_plus", icon_size=14)
    win.btn_add_url.setObjectName("SecondaryButton")
    win.btn_add_url.setProperty("variant", "secondary")
    win.btn_add_url.setProperty("icon_only", True)
    win.btn_add_url.setFixedSize(26, 24)
    win.btn_add_url.setToolTip(tr("converter.btn_add_url_tip"))
    win.btn_add_url.clicked.connect(lambda: win.open_web_article_dialog())
    b_layout.addWidget(win.btn_add_url)

    win.btn_clear = SvgIconButton("list_clear", icon_size=14)
    win.btn_clear.setObjectName("MicroIconButton")
    win.btn_clear.setFixedSize(26, 24)
    win.btn_clear.setToolTip(tr("converter.btn_clear"))
    win.btn_clear.setEnabled(False)
    win.btn_clear.clicked.connect(win.clear_list)
    b_layout.addWidget(win.btn_clear)

    win.lbl_banner_profile_info = AdaptiveProfileInfoLabel()
    win.lbl_banner_profile_info.setObjectName("RowDesc")
    win.lbl_banner_profile_info.setAlignment(Qt.AlignmentFlag.AlignCenter)
    win.lbl_banner_profile_info.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    b_layout.addWidget(win.lbl_banner_profile_info, 1)

    win.banner_basic_spacer = QWidget()
    win.banner_basic_spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
    win.banner_basic_spacer.setVisible(False)
    b_layout.addWidget(win.banner_basic_spacer, 1)

    win.converter_preset_combo = FormatComboBox()
    win.converter_preset_combo.setToolTip(tr("converter.preset_quick_tooltip"))
    win.converter_preset_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
    win.converter_preset_combo.setMinimumWidth(140)
    win.converter_preset_combo.setMaximumWidth(285)
    win.converter_preset_combo.activated.connect(
        lambda idx: win.on_quick_preset_selected(win.converter_preset_combo.itemData(idx))
        if idx >= 0 and hasattr(win, "on_quick_preset_selected") else None
    )
    b_layout.addWidget(win.converter_preset_combo)

    win.format_combo = FormatComboBox()
    win.format_combo.setToolTip(tr("converter.format_tooltip"))
    for k in FORMAT_EXT_MAP.keys():
        win.format_combo.addItem(k.upper(), k)
    cur_fmt = win.app_settings.get("output_format", DEFAULT_OUTPUT_FORMAT)
    fmt_idx = win.format_combo.findData(cur_fmt)
    if fmt_idx >= 0:
        win.format_combo.setCurrentIndex(fmt_idx)
    win.format_combo.currentIndexChanged.connect(
        lambda idx: win.on_format_changed(win.format_combo.itemData(idx))
        if idx >= 0 and win.format_combo.itemData(idx) else None
    )
    b_layout.addWidget(win.format_combo)

    win.btn_convert = BadgeButton(tr("converter.btn_convert"))
    win.btn_convert.setObjectName("AccentButton")
    win.btn_convert.setProperty("variant", "primary")
    win.btn_convert.setCursor(Qt.CursorShape.PointingHandCursor)
    win.btn_convert.clicked.connect(win.on_convert_button_clicked)
    b_layout.addWidget(win.btn_convert)

    win.btn_sync_device = BadgeButton(tr("converter.btn_sync_device"))
    win.btn_sync_device.setObjectName("SecondaryButton")
    win.btn_sync_device.setProperty("variant", "secondary")
    win.btn_sync_device.setToolTip(tr("converter.btn_sync_device_tip"))
    win.btn_sync_device.setCursor(Qt.CursorShape.PointingHandCursor)
    win.btn_sync_device.clicked.connect(lambda: win.send_to_reader_clicked())
    b_layout.addWidget(win.btn_sync_device)

    win.btn_lan_server = SvgIconButton("wifi_qr", icon_size=14)
    win.btn_lan_server.setObjectName("SecondaryButton")
    win.btn_lan_server.setProperty("variant", "secondary")
    win.btn_lan_server.setProperty("icon_only", True)
    win.btn_lan_server.setFixedSize(26, 24)
    win.btn_lan_server.setToolTip(tr("converter.btn_lan_server_tip"))
    win.btn_lan_server.clicked.connect(lambda: win.open_lan_server_dialog())
    b_layout.addWidget(win.btn_lan_server)
    return banner


def _build_queue_filter_bar(win):
    filter_bar = QHBoxLayout()
    filter_bar.setContentsMargins(0, 0, 0, 0)
    filter_bar.setSpacing(8)

    win.search_edit = QLineEdit()
    win.search_edit.setPlaceholderText(tr("converter.search_placeholder"))
    win.search_edit.setClearButtonEnabled(True)
    win.search_edit.setMinimumWidth(145)
    win.search_edit.textChanged.connect(win.on_table_filter_changed)
    win.search_edit.installEventFilter(win)
    filter_bar.addWidget(win.search_edit, 1)

    win.status_filter_combo = FormatComboBox()
    for label, val in (
        (tr("converter.filter_all"), "all"),
        (tr("converter.filter_pending"), "pending"),
        (tr("converter.filter_ok"), "ok"),
        (tr("converter.filter_error"), "error"),
        (tr("converter.filter_warnings"), "warnings"),
    ):
        win.status_filter_combo.addItem(label, val)
    cur_filter = getattr(win, "_table_status_filter", "all")
    f_idx = win.status_filter_combo.findData(cur_filter)
    win.status_filter_combo.setCurrentIndex(f_idx if f_idx >= 0 else 0)
    win.status_filter_combo.currentIndexChanged.connect(
        lambda idx: win.on_status_filter_changed(win.status_filter_combo.itemData(idx))
        if idx >= 0 else None
    )
    filter_bar.addWidget(win.status_filter_combo)

    win.chk_skip_existing = QCheckBox(tr("converter.chk_skip_existing"))
    win.chk_skip_existing.setToolTip(tr("converter.chk_skip_existing_tip"))
    win.chk_skip_existing.setChecked(str(win.app_settings.get("skip_existing", "false")).lower() == "true")
    win.chk_skip_existing.setCursor(Qt.CursorShape.PointingHandCursor)
    win.chk_skip_existing.toggled.connect(win.on_skip_existing_toggled)
    filter_bar.addWidget(win.chk_skip_existing)

    win.btn_remove_duplicates = BadgeButton(tr("converter.btn_remove_duplicates"))
    win.btn_remove_duplicates.setObjectName("SecondaryButton")
    win.btn_remove_duplicates.setProperty("variant", "secondary")
    win.btn_remove_duplicates.setCursor(Qt.CursorShape.PointingHandCursor)
    win.btn_remove_duplicates.setVisible(False)
    win.btn_remove_duplicates.clicked.connect(win.remove_duplicate_books)
    filter_bar.addWidget(win.btn_remove_duplicates)

    win.lbl_filter_count = QLabel(tr("converter.filter_count", shown=0, total=0))
    win.lbl_filter_count.setObjectName("RowDesc")
    win.lbl_filter_count.setProperty("mono", True)
    filter_bar.addWidget(win.lbl_filter_count)

    cur_view_mode = str(win.app_settings.get("converter_view_mode", "cards") or "cards").strip().lower()
    if cur_view_mode not in ("cards", "table"):
        cur_view_mode = "cards"
    win.converter_view_switch = PillSelector(
        [
            (tr("converter.view_cards"), "cards"),
            (tr("converter.view_table"), "table"),
        ],
        cur_view_mode,
        callback=lambda val: win.on_converter_view_mode_changed(val)
        if hasattr(win, "on_converter_view_mode_changed") else None,
        segmented=True,
        compact=True,
        icon_map={"cards": "view_cards", "table": "view_table"},
        tooltip_map={
            "cards": tr("converter.view_cards_tip"),
            "table": tr("converter.view_table_tip"),
        },
    )
    filter_bar.addWidget(win.converter_view_switch)

    win.btn_undo = SvgIconButton("undo", icon_size=14)
    win.btn_undo.setObjectName("MicroIconButton")
    win.btn_undo.setFixedSize(26, 24)
    win.btn_undo.setAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips, True)
    win.btn_undo.setToolTip(tr("converter.btn_undo"))
    win.btn_undo.setEnabled(False)
    win.btn_undo.clicked.connect(win.undo_last_action)
    filter_bar.addWidget(win.btn_undo)

    win.btn_redo = SvgIconButton("redo", icon_size=14)
    win.btn_redo.setObjectName("MicroIconButton")
    win.btn_redo.setFixedSize(26, 24)
    win.btn_redo.setAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips, True)
    win.btn_redo.setToolTip(tr("converter.btn_redo"))
    win.btn_redo.setEnabled(False)
    win.btn_redo.clicked.connect(win.redo_last_action)
    filter_bar.addWidget(win.btn_redo)
    return filter_bar


def _build_queue_table(win):
    win.table = QTableWidget()
    win.table.setColumnCount(9)
    win.table.setAlternatingRowColors(False)
    win.table.setShowGrid(False)
    win.table.verticalHeader().setVisible(False)
    win.table.verticalHeader().setDefaultSectionSize(32)
    win.table.setHorizontalHeaderLabels(tr("converter.columns"))

    win.table_row_delegate = RoundedRowDelegate(win.table)
    win.table.setItemDelegate(win.table_row_delegate)

    header = CheckableHeaderView(win.table)
    header.set_checkbox_tooltip(tr("converter.chk_select_all_tip"))
    header.check_all_toggled.connect(win.on_select_all_books_toggled)
    win.table.setHorizontalHeader(header)
    win.table_header = header
    header.setMinimumSectionSize(50)
    header.setStretchLastSection(False)
    header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    header.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
    header.setSectionResizeMode(8, QHeaderView.ResizeMode.ResizeToContents)
    header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    header.customContextMenuRequested.connect(win.on_table_header_context_menu)
    for col, width in [(0, 185), (1, 110), (2, 100), (3, 105), (4, 140), (6, 220), (7, 240)]:
        win.table.setColumnWidth(col, width)

    raw_hidden = win.app_settings.get("converter_hidden_columns", [])
    hidden_set = {str(k) for k in raw_hidden} if isinstance(raw_hidden, list) else set()
    if len(hidden_set & set(CONVERTER_COLUMN_KEYS)) >= len(CONVERTER_COLUMN_KEYS):
        hidden_set.clear()
    for col_idx, col_key in enumerate(CONVERTER_COLUMN_KEYS):
        win.table.setColumnHidden(col_idx, col_key in hidden_set)

    win.table.setSortingEnabled(True)
    header.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
    win.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
    win.table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
    win.table.setEditTriggers(
        QTableWidget.EditTrigger.DoubleClicked | QTableWidget.EditTrigger.EditKeyPressed
    )
    win.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    win.table.customContextMenuRequested.connect(win.on_table_context_menu)
    win.table.itemDoubleClicked.connect(win.on_table_double_click)
    win.table.itemChanged.connect(win.on_table_item_changed)
    win.table.itemSelectionChanged.connect(win.on_table_selection_changed)
    win.table.installEventFilter(win)

    # Подсказка о перетаскивании по центру пустой таблицы (empty-state)
    overlay_layout = QVBoxLayout(win.table.viewport())
    overlay_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
    overlay_layout.setContentsMargins(24, 24, 24, 24)
    win.table_empty_overlay = QFrame(win.table.viewport())
    win.table_empty_overlay.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
    win.table_empty_overlay.setStyleSheet("background: transparent; border: none;")
    ov_box = QVBoxLayout(win.table_empty_overlay)
    ov_box.setAlignment(Qt.AlignmentFlag.AlignCenter)
    ov_box.setSpacing(6)
    ov_icon = SvgIconLabel("bolt", icon_size=28)
    ov_icon.setStyleSheet("background: transparent;")
    win.table_empty_icon = ov_icon
    ov_title = QLabel(tr("converter.banner_title"))
    ov_title.setObjectName("RowTitle")
    ov_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
    ov_desc = QLabel(tr("converter.banner_desc"))
    ov_desc.setObjectName("RowDesc")
    ov_desc.setAlignment(Qt.AlignmentFlag.AlignCenter)
    ov_desc.setWordWrap(True)
    ov_box.addWidget(ov_icon, 0, Qt.AlignmentFlag.AlignHCenter)
    ov_box.addWidget(ov_title)
    ov_box.addWidget(ov_desc)
    overlay_layout.addWidget(win.table_empty_overlay)

    return win.table


def _build_queue_cards_view(win):
    win.converter_cards_view = ConverterQueueCardsView()
    win.converter_cards_model = win.converter_cards_view.cards_model
    win.converter_cards_delegate = win.converter_cards_view.cards_delegate
    sel_model = win.converter_cards_view.selectionModel()
    if sel_model is not None:
        sel_model.selectionChanged.connect(
            lambda *_a: win.on_cards_selection_changed()
            if hasattr(win, "on_cards_selection_changed") else None
        )
    win.converter_cards_view.checkbox_toggled.connect(
        lambda iid: win.on_card_checkbox_toggled(iid)
        if hasattr(win, "on_card_checkbox_toggled") else None
    )
    win.converter_cards_view.quick_action_triggered.connect(
        lambda iid, act, gpos: win.on_card_quick_action(iid, act, gpos)
        if hasattr(win, "on_card_quick_action") else None
    )
    win.converter_cards_view.card_double_clicked.connect(
        lambda iid: win.on_card_double_clicked(iid)
        if hasattr(win, "on_card_double_clicked") else None
    )
    win.converter_cards_view.card_context_menu_requested.connect(
        lambda iid, gpos: win.on_card_context_menu(iid, gpos)
        if hasattr(win, "on_card_context_menu") else None
    )
    win.converter_cards_view.delete_requested.connect(
        lambda: win._on_sel_remove_clicked() if hasattr(win, "_on_sel_remove_clicked") else None
    )
    win.converter_cards_view.toggle_check_requested.connect(
        lambda: win.toggle_check_state_for_rows(win._get_selected_visible_rows())
        if hasattr(win, "toggle_check_state_for_rows") and hasattr(win, "_get_selected_visible_rows") else None
    )
    win.converter_cards_view.reorder_requested.connect(
        lambda delta: win.move_selected_rows(delta) if hasattr(win, "move_selected_rows") else None
    )
    return win.converter_cards_view


def _build_cover_sidebar(win):
    panel = ConverterInspectorPanel(win)
    win.converter_inspector = panel
    win.converter_cover_panel = panel
    win.cover_preview_lbl = panel.cover_preview_lbl
    win.cover_info_label = panel.cover_info_label
    win.btn_replace_cover = panel.btn_replace_cover
    win.btn_reset_cover = panel.btn_reset_cover
    win.btn_lookup_online = panel.btn_lookup_online
    win.btn_cover_studio = panel.btn_cover_studio
    return panel


def _build_selection_action_bar(win):
    bar = QFrame()
    bar.setObjectName("SelectionBar")
    bar.setVisible(False)
    lay = QHBoxLayout(bar)
    lay.setContentsMargins(10, 6, 10, 6)
    lay.setSpacing(6)

    win.lbl_sel_count = QLabel(tr("converter.sel_count", count=0))
    win.lbl_sel_count.setObjectName("RowDesc")
    win.lbl_sel_count.setProperty("mono", True)
    lay.addWidget(win.lbl_sel_count)

    win.btn_sel_edit = BadgeButton(tr("converter.sel_edit"))
    win.btn_sel_edit.setObjectName("SecondaryButton")
    win.btn_sel_edit.setProperty("variant", "secondary")
    win.btn_sel_edit.setCursor(Qt.CursorShape.PointingHandCursor)
    win.btn_sel_edit.clicked.connect(win._on_sel_edit_clicked)
    lay.addWidget(win.btn_sel_edit)

    win.btn_sel_inspect = BadgeButton(tr("converter.sel_inspect"))
    win.btn_sel_inspect.setCursor(Qt.CursorShape.PointingHandCursor)
    win.btn_sel_inspect.clicked.connect(win._on_sel_inspect_clicked)
    lay.addWidget(win.btn_sel_inspect)

    win.btn_sel_ai = QPushButton(tr("converter.sel_ai"))
    win.btn_sel_ai.setCursor(Qt.CursorShape.PointingHandCursor)
    win.btn_sel_ai.clicked.connect(win._on_sel_ai_menu)
    lay.addWidget(win.btn_sel_ai)

    win.btn_sel_omnibus = BadgeButton(tr("converter.sel_omnibus"))
    win.btn_sel_omnibus.setCursor(Qt.CursorShape.PointingHandCursor)
    win.btn_sel_omnibus.setVisible(False)
    win.btn_sel_omnibus.clicked.connect(win._on_sel_omnibus_clicked)
    lay.addWidget(win.btn_sel_omnibus)

    win.btn_sel_more = SvgIconButton("more_horizontal", icon_size=14)
    win.btn_sel_more.setObjectName("MicroIconButton")
    win.btn_sel_more.setFixedSize(26, 24)
    win.btn_sel_more.setToolTip(tr("converter.sel_more"))
    win.btn_sel_more.clicked.connect(win._on_sel_more_menu)
    lay.addWidget(win.btn_sel_more)

    lay.addStretch(1)

    win.btn_sel_remove = SvgIconButton("close", icon_size=12)
    win.btn_sel_remove.setObjectName("DangerBtn")
    win.btn_sel_remove.setProperty("icon_only", True)
    win.btn_sel_remove.setFixedSize(26, 24)
    win.btn_sel_remove.setToolTip(tr("converter.sel_remove_tip"))
    win.btn_sel_remove.clicked.connect(win._on_sel_remove_clicked)
    lay.addWidget(win.btn_sel_remove)

    win.selection_action_bar = bar
    return bar


def _build_converter_mismatch_bar(win):
    bar = QFrame()
    bar.setObjectName("DeviceMismatchBar")
    bar.setVisible(False)
    lay = QHBoxLayout(bar)
    lay.setContentsMargins(14, 8, 14, 8)
    lay.setSpacing(10)

    win.lbl_converter_mismatch = QLabel("")
    win.lbl_converter_mismatch.setObjectName("DeviceMismatchLabel")
    win.lbl_converter_mismatch.setWordWrap(True)
    lay.addWidget(win.lbl_converter_mismatch, 1)

    win.btn_converter_mismatch_switch = QPushButton("")
    win.btn_converter_mismatch_switch.setObjectName("DeviceMismatchBtn")
    win.btn_converter_mismatch_switch.setCursor(Qt.CursorShape.PointingHandCursor)
    win.btn_converter_mismatch_switch.setVisible(False)
    win.btn_converter_mismatch_switch.clicked.connect(
        lambda: win.switch_profile_for_connected_device(source="converter")
        if hasattr(win, "switch_profile_for_connected_device") else None
    )
    lay.addWidget(win.btn_converter_mismatch_switch)

    win.converter_mismatch_bar = bar
    return bar


def build_converter_page(win, parent):
    layout = QVBoxLayout(parent)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(14)

    layout.addWidget(_build_converter_banner(win))
    layout.addWidget(_build_converter_mismatch_bar(win))

    content_card = QFrame()
    content_card.setObjectName("SectionCard")
    c_layout = QHBoxLayout(content_card)
    c_layout.setContentsMargins(16, 16, 16, 16)
    c_layout.setSpacing(16)

    table_col = QVBoxLayout()
    table_col.setContentsMargins(0, 0, 0, 0)
    table_col.setSpacing(10)
    table_col.addLayout(_build_queue_filter_bar(win))
    table_col.addWidget(_build_selection_action_bar(win))

    win.converter_queue_stack = QStackedWidget()
    win.converter_queue_stack.addWidget(_build_queue_cards_view(win))
    win.converter_queue_stack.addWidget(_build_queue_table(win))
    cur_view_mode = str(win.app_settings.get("converter_view_mode", "cards") or "cards").strip().lower()
    win.converter_queue_stack.setCurrentIndex(1 if cur_view_mode == "table" else 0)
    table_col.addWidget(win.converter_queue_stack, 1)
    c_layout.addLayout(table_col, 1)

    c_layout.addWidget(_build_cover_sidebar(win))
    layout.addWidget(content_card, 1)
