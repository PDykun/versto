from __future__ import annotations

from typing import Any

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
from ui.pages.refs import ConverterPageRefs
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


def _build_converter_banner(
    win: Any,
) -> tuple[
    QFrame,
    SvgIconButton,
    SvgIconButton,
    AdaptiveProfileInfoLabel,
    QWidget,
    FormatComboBox,
    FormatComboBox,
    BadgeButton,
    BadgeButton,
    SvgIconButton,
]:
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

    btn_add_url = SvgIconButton("link_plus", icon_size=14)
    btn_add_url.setObjectName("SecondaryButton")
    btn_add_url.setProperty("variant", "secondary")
    btn_add_url.setProperty("icon_only", True)
    btn_add_url.setFixedSize(26, 24)
    btn_add_url.setToolTip(tr("converter.btn_add_url_tip"))
    btn_add_url.clicked.connect(lambda: win.open_web_article_dialog())
    b_layout.addWidget(btn_add_url)

    btn_clear = SvgIconButton("list_clear", icon_size=14)
    btn_clear.setObjectName("MicroIconButton")
    btn_clear.setFixedSize(26, 24)
    btn_clear.setToolTip(tr("converter.btn_clear"))
    btn_clear.setEnabled(False)
    btn_clear.clicked.connect(win.clear_list)
    b_layout.addWidget(btn_clear)

    lbl_banner_profile_info = AdaptiveProfileInfoLabel()
    lbl_banner_profile_info.setObjectName("RowDesc")
    lbl_banner_profile_info.setAlignment(Qt.AlignmentFlag.AlignCenter)
    lbl_banner_profile_info.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    b_layout.addWidget(lbl_banner_profile_info, 1)

    banner_basic_spacer = QWidget()
    banner_basic_spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
    banner_basic_spacer.setVisible(False)
    b_layout.addWidget(banner_basic_spacer, 1)

    converter_preset_combo = FormatComboBox()
    converter_preset_combo.setToolTip(tr("converter.preset_quick_tooltip"))
    converter_preset_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
    converter_preset_combo.setMinimumWidth(140)
    converter_preset_combo.setMaximumWidth(285)
    converter_preset_combo.activated.connect(
        lambda idx, cb=converter_preset_combo: win.on_quick_preset_selected(cb.itemData(idx))
        if idx >= 0 and hasattr(win, "on_quick_preset_selected")
        else None
    )
    b_layout.addWidget(converter_preset_combo)

    format_combo = FormatComboBox()
    format_combo.setToolTip(tr("converter.format_tooltip"))
    for k in FORMAT_EXT_MAP.keys():
        format_combo.addItem(k.upper(), k)
    cur_fmt = win.app_settings.get("output_format", DEFAULT_OUTPUT_FORMAT)
    fmt_idx = format_combo.findData(cur_fmt)
    if fmt_idx >= 0:
        format_combo.setCurrentIndex(fmt_idx)
    format_combo.currentIndexChanged.connect(
        lambda idx, cb=format_combo: win.on_format_changed(cb.itemData(idx))
        if idx >= 0 and cb.itemData(idx)
        else None
    )
    b_layout.addWidget(format_combo)

    btn_convert = BadgeButton(tr("converter.btn_convert"))
    btn_convert.setObjectName("AccentButton")
    btn_convert.setProperty("variant", "primary")
    btn_convert.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_convert.clicked.connect(win.on_convert_button_clicked)
    b_layout.addWidget(btn_convert)

    btn_sync_device = BadgeButton(tr("converter.btn_sync_device"))
    btn_sync_device.setObjectName("SecondaryButton")
    btn_sync_device.setProperty("variant", "secondary")
    btn_sync_device.setToolTip(tr("converter.btn_sync_device_tip"))
    btn_sync_device.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_sync_device.clicked.connect(lambda: win.send_to_reader_clicked())
    b_layout.addWidget(btn_sync_device)

    btn_lan_server = SvgIconButton("wifi_qr", icon_size=14)
    btn_lan_server.setObjectName("SecondaryButton")
    btn_lan_server.setProperty("variant", "secondary")
    btn_lan_server.setProperty("icon_only", True)
    btn_lan_server.setFixedSize(26, 24)
    btn_lan_server.setToolTip(tr("converter.btn_lan_server_tip"))
    btn_lan_server.clicked.connect(lambda: win.open_lan_server_dialog())
    b_layout.addWidget(btn_lan_server)

    return (
        banner,
        btn_add_url,
        btn_clear,
        lbl_banner_profile_info,
        banner_basic_spacer,
        converter_preset_combo,
        format_combo,
        btn_convert,
        btn_sync_device,
        btn_lan_server,
    )


def _build_queue_filter_bar(
    win: Any,
) -> tuple[
    QHBoxLayout,
    QLineEdit,
    FormatComboBox,
    QCheckBox,
    BadgeButton,
    QLabel,
    PillSelector,
    SvgIconButton,
    SvgIconButton,
]:
    filter_bar = QHBoxLayout()
    filter_bar.setContentsMargins(0, 0, 0, 0)
    filter_bar.setSpacing(8)

    search_edit = QLineEdit()
    search_edit.setPlaceholderText(tr("converter.search_placeholder"))
    search_edit.setClearButtonEnabled(True)
    search_edit.setMinimumWidth(145)
    search_edit.textChanged.connect(win.on_table_filter_changed)
    search_edit.installEventFilter(win)
    filter_bar.addWidget(search_edit, 1)

    status_filter_combo = FormatComboBox()
    for label, val in (
        (tr("converter.filter_all"), "all"),
        (tr("converter.filter_pending"), "pending"),
        (tr("converter.filter_ok"), "ok"),
        (tr("converter.filter_error"), "error"),
        (tr("converter.filter_warnings"), "warnings"),
    ):
        status_filter_combo.addItem(label, val)
    cur_filter = getattr(win, "_table_status_filter", "all")
    f_idx = status_filter_combo.findData(cur_filter)
    status_filter_combo.setCurrentIndex(f_idx if f_idx >= 0 else 0)
    status_filter_combo.currentIndexChanged.connect(
        lambda idx, cb=status_filter_combo: win.on_status_filter_changed(cb.itemData(idx)) if idx >= 0 else None
    )
    filter_bar.addWidget(status_filter_combo)

    chk_skip_existing = QCheckBox(tr("converter.chk_skip_existing"))
    chk_skip_existing.setToolTip(tr("converter.chk_skip_existing_tip"))
    chk_skip_existing.setChecked(str(win.app_settings.get("skip_existing", "false")).lower() == "true")
    chk_skip_existing.setCursor(Qt.CursorShape.PointingHandCursor)
    chk_skip_existing.toggled.connect(win.on_skip_existing_toggled)
    filter_bar.addWidget(chk_skip_existing)

    btn_remove_duplicates = BadgeButton(tr("converter.btn_remove_duplicates"))
    btn_remove_duplicates.setObjectName("SecondaryButton")
    btn_remove_duplicates.setProperty("variant", "secondary")
    btn_remove_duplicates.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_remove_duplicates.setVisible(False)
    btn_remove_duplicates.clicked.connect(win.remove_duplicate_books)
    filter_bar.addWidget(btn_remove_duplicates)

    lbl_filter_count = QLabel(tr("converter.filter_count", shown=0, total=0))
    lbl_filter_count.setObjectName("RowDesc")
    lbl_filter_count.setProperty("mono", True)
    filter_bar.addWidget(lbl_filter_count)

    cur_view_mode = str(win.app_settings.get("converter_view_mode", "cards") or "cards").strip().lower()
    if cur_view_mode not in ("cards", "table"):
        cur_view_mode = "cards"
    converter_view_switch = PillSelector(
        [
            (tr("converter.view_cards"), "cards"),
            (tr("converter.view_table"), "table"),
        ],
        cur_view_mode,
        callback=lambda val: win.on_converter_view_mode_changed(val)
        if hasattr(win, "on_converter_view_mode_changed")
        else None,
        segmented=True,
        compact=True,
        icon_map={"cards": "view_cards", "table": "view_table"},
        tooltip_map={
            "cards": tr("converter.view_cards_tip"),
            "table": tr("converter.view_table_tip"),
        },
    )
    filter_bar.addWidget(converter_view_switch)

    btn_undo = SvgIconButton("undo", icon_size=14)
    btn_undo.setObjectName("MicroIconButton")
    btn_undo.setFixedSize(26, 24)
    btn_undo.setAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips, True)
    btn_undo.setToolTip(tr("converter.btn_undo"))
    btn_undo.setEnabled(False)
    btn_undo.clicked.connect(win.undo_last_action)
    filter_bar.addWidget(btn_undo)

    btn_redo = SvgIconButton("redo", icon_size=14)
    btn_redo.setObjectName("MicroIconButton")
    btn_redo.setFixedSize(26, 24)
    btn_redo.setAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips, True)
    btn_redo.setToolTip(tr("converter.btn_redo"))
    btn_redo.setEnabled(False)
    btn_redo.clicked.connect(win.redo_last_action)
    filter_bar.addWidget(btn_redo)

    return (
        filter_bar,
        search_edit,
        status_filter_combo,
        chk_skip_existing,
        btn_remove_duplicates,
        lbl_filter_count,
        converter_view_switch,
        btn_undo,
        btn_redo,
    )


def _build_queue_table(
    win: Any,
) -> tuple[QTableWidget, RoundedRowDelegate, CheckableHeaderView, QFrame, SvgIconLabel]:
    table = QTableWidget()
    table.setColumnCount(9)
    table.setAlternatingRowColors(False)
    table.setShowGrid(False)
    vhdr = table.verticalHeader()
    if vhdr is not None:
        vhdr.setVisible(False)
        vhdr.setDefaultSectionSize(32)
    table.setHorizontalHeaderLabels(tr("converter.columns"))

    table_row_delegate = RoundedRowDelegate(table)
    table.setItemDelegate(table_row_delegate)

    header = CheckableHeaderView(table)
    header.set_checkbox_tooltip(tr("converter.chk_select_all_tip"))
    header.check_all_toggled.connect(win.on_select_all_books_toggled)
    table.setHorizontalHeader(header)
    header.setMinimumSectionSize(50)
    header.setStretchLastSection(False)
    header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    header.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
    header.setSectionResizeMode(8, QHeaderView.ResizeMode.ResizeToContents)
    header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    header.customContextMenuRequested.connect(win.on_table_header_context_menu)
    for col, width in [(0, 185), (1, 110), (2, 100), (3, 105), (4, 140), (6, 220), (7, 240)]:
        table.setColumnWidth(col, width)

    raw_hidden = win.app_settings.get("converter_hidden_columns", [])
    hidden_set = {str(k) for k in raw_hidden} if isinstance(raw_hidden, list) else set()
    if len(hidden_set & set(CONVERTER_COLUMN_KEYS)) >= len(CONVERTER_COLUMN_KEYS):
        hidden_set.clear()
    for col_idx, col_key in enumerate(CONVERTER_COLUMN_KEYS):
        table.setColumnHidden(col_idx, col_key in hidden_set)

    table.setSortingEnabled(True)
    header.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
    table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
    table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
    table.setEditTriggers(QTableWidget.EditTrigger.DoubleClicked | QTableWidget.EditTrigger.EditKeyPressed)
    table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    table.customContextMenuRequested.connect(win.on_table_context_menu)
    table.itemDoubleClicked.connect(win.on_table_double_click)
    table.itemChanged.connect(win.on_table_item_changed)
    table.itemSelectionChanged.connect(win.on_table_selection_changed)
    table.installEventFilter(win)

    # Подсказка о перетаскивании по центру пустой таблицы (empty-state)
    viewport = table.viewport()
    overlay_layout = QVBoxLayout(viewport)
    overlay_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
    overlay_layout.setContentsMargins(24, 24, 24, 24)
    table_empty_overlay = QFrame(viewport)
    table_empty_overlay.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
    table_empty_overlay.setStyleSheet("background: transparent; border: none;")
    ov_box = QVBoxLayout(table_empty_overlay)
    ov_box.setAlignment(Qt.AlignmentFlag.AlignCenter)
    ov_box.setSpacing(6)
    ov_icon = SvgIconLabel("bolt", icon_size=28)
    ov_icon.setStyleSheet("background: transparent;")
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
    overlay_layout.addWidget(table_empty_overlay)

    return table, table_row_delegate, header, table_empty_overlay, ov_icon


def _build_queue_cards_view(win: Any) -> ConverterQueueCardsView:
    cards_view = ConverterQueueCardsView()
    sel_model = cards_view.selectionModel()
    if sel_model is not None:
        sel_model.selectionChanged.connect(
            lambda *_a: win.on_cards_selection_changed() if hasattr(win, "on_cards_selection_changed") else None
        )
    cards_view.checkbox_toggled.connect(
        lambda iid: win.on_card_checkbox_toggled(iid) if hasattr(win, "on_card_checkbox_toggled") else None
    )
    cards_view.quick_action_triggered.connect(
        lambda iid, act, gpos: win.on_card_quick_action(iid, act, gpos)
        if hasattr(win, "on_card_quick_action")
        else None
    )
    cards_view.card_double_clicked.connect(
        lambda iid: win.on_card_double_clicked(iid) if hasattr(win, "on_card_double_clicked") else None
    )
    cards_view.card_context_menu_requested.connect(
        lambda iid, gpos: win.on_card_context_menu(iid, gpos) if hasattr(win, "on_card_context_menu") else None
    )
    cards_view.delete_requested.connect(
        lambda: win._on_sel_remove_clicked() if hasattr(win, "_on_sel_remove_clicked") else None
    )
    cards_view.toggle_check_requested.connect(
        lambda: win.toggle_check_state_for_rows(win._get_selected_visible_rows())
        if hasattr(win, "toggle_check_state_for_rows") and hasattr(win, "_get_selected_visible_rows")
        else None
    )
    cards_view.reorder_requested.connect(
        lambda delta: win.move_selected_rows(delta) if hasattr(win, "move_selected_rows") else None
    )
    return cards_view


def _build_cover_sidebar(win: Any) -> ConverterInspectorPanel:
    return ConverterInspectorPanel(win)


def _build_selection_action_bar(
    win: Any,
) -> tuple[
    QFrame,
    QLabel,
    BadgeButton,
    BadgeButton,
    QPushButton,
    BadgeButton,
    SvgIconButton,
    SvgIconButton,
]:
    bar = QFrame()
    bar.setObjectName("SelectionBar")
    bar.setVisible(False)
    lay = QHBoxLayout(bar)
    lay.setContentsMargins(10, 6, 10, 6)
    lay.setSpacing(6)

    lbl_sel_count = QLabel(tr("converter.sel_count", count=0))
    lbl_sel_count.setObjectName("RowDesc")
    lbl_sel_count.setProperty("mono", True)
    lay.addWidget(lbl_sel_count)

    btn_sel_edit = BadgeButton(tr("converter.sel_edit"))
    btn_sel_edit.setObjectName("SecondaryButton")
    btn_sel_edit.setProperty("variant", "secondary")
    btn_sel_edit.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_sel_edit.clicked.connect(win._on_sel_edit_clicked)
    lay.addWidget(btn_sel_edit)

    btn_sel_inspect = BadgeButton(tr("converter.sel_inspect"))
    btn_sel_inspect.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_sel_inspect.clicked.connect(win._on_sel_inspect_clicked)
    lay.addWidget(btn_sel_inspect)

    btn_sel_ai = QPushButton(tr("converter.sel_ai"))
    btn_sel_ai.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_sel_ai.clicked.connect(win._on_sel_ai_menu)
    lay.addWidget(btn_sel_ai)

    btn_sel_omnibus = BadgeButton(tr("converter.sel_omnibus"))
    btn_sel_omnibus.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_sel_omnibus.setVisible(False)
    btn_sel_omnibus.clicked.connect(win._on_sel_omnibus_clicked)
    lay.addWidget(btn_sel_omnibus)

    btn_sel_more = SvgIconButton("more_horizontal", icon_size=14)
    btn_sel_more.setObjectName("MicroIconButton")
    btn_sel_more.setFixedSize(26, 24)
    btn_sel_more.setToolTip(tr("converter.sel_more"))
    btn_sel_more.clicked.connect(win._on_sel_more_menu)
    lay.addWidget(btn_sel_more)

    lay.addStretch(1)

    btn_sel_remove = SvgIconButton("close", icon_size=12)
    btn_sel_remove.setObjectName("DangerBtn")
    btn_sel_remove.setProperty("icon_only", True)
    btn_sel_remove.setFixedSize(26, 24)
    btn_sel_remove.setToolTip(tr("converter.sel_remove_tip"))
    btn_sel_remove.clicked.connect(win._on_sel_remove_clicked)
    lay.addWidget(btn_sel_remove)

    return (
        bar,
        lbl_sel_count,
        btn_sel_edit,
        btn_sel_inspect,
        btn_sel_ai,
        btn_sel_omnibus,
        btn_sel_more,
        btn_sel_remove,
    )


def _build_converter_mismatch_bar(win: Any) -> tuple[QFrame, QLabel, QPushButton]:
    bar = QFrame()
    bar.setObjectName("DeviceMismatchBar")
    bar.setVisible(False)
    lay = QHBoxLayout(bar)
    lay.setContentsMargins(14, 8, 14, 8)
    lay.setSpacing(10)

    lbl_converter_mismatch = QLabel("")
    lbl_converter_mismatch.setObjectName("DeviceMismatchLabel")
    lbl_converter_mismatch.setWordWrap(True)
    lay.addWidget(lbl_converter_mismatch, 1)

    btn_converter_mismatch_switch = QPushButton("")
    btn_converter_mismatch_switch.setObjectName("DeviceMismatchBtn")
    btn_converter_mismatch_switch.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_converter_mismatch_switch.setVisible(False)
    btn_converter_mismatch_switch.clicked.connect(
        lambda: win.switch_profile_for_connected_device(source="converter")
        if hasattr(win, "switch_profile_for_connected_device")
        else None
    )
    lay.addWidget(btn_converter_mismatch_switch)

    return bar, lbl_converter_mismatch, btn_converter_mismatch_switch


def build_converter_page(win: Any, parent: QWidget) -> ConverterPageRefs:
    layout = QVBoxLayout(parent)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(14)

    (
        banner,
        btn_add_url,
        btn_clear,
        lbl_banner_profile_info,
        banner_basic_spacer,
        converter_preset_combo,
        format_combo,
        btn_convert,
        btn_sync_device,
        btn_lan_server,
    ) = _build_converter_banner(win)
    layout.addWidget(banner)

    converter_mismatch_bar, lbl_converter_mismatch, btn_converter_mismatch_switch = _build_converter_mismatch_bar(win)
    layout.addWidget(converter_mismatch_bar)

    content_card = QFrame()
    content_card.setObjectName("SectionCard")
    c_layout = QHBoxLayout(content_card)
    c_layout.setContentsMargins(16, 16, 16, 16)
    c_layout.setSpacing(16)

    table_col = QVBoxLayout()
    table_col.setContentsMargins(0, 0, 0, 0)
    table_col.setSpacing(10)

    (
        filter_bar,
        search_edit,
        status_filter_combo,
        chk_skip_existing,
        btn_remove_duplicates,
        lbl_filter_count,
        converter_view_switch,
        btn_undo,
        btn_redo,
    ) = _build_queue_filter_bar(win)
    table_col.addLayout(filter_bar)

    (
        selection_action_bar,
        lbl_sel_count,
        btn_sel_edit,
        btn_sel_inspect,
        btn_sel_ai,
        btn_sel_omnibus,
        btn_sel_more,
        btn_sel_remove,
    ) = _build_selection_action_bar(win)
    table_col.addWidget(selection_action_bar)

    converter_queue_stack = QStackedWidget()
    converter_cards_view = _build_queue_cards_view(win)
    table, table_row_delegate, table_header, table_empty_overlay, table_empty_icon = _build_queue_table(win)
    converter_queue_stack.addWidget(converter_cards_view)
    converter_queue_stack.addWidget(table)
    cur_view_mode = str(win.app_settings.get("converter_view_mode", "cards") or "cards").strip().lower()
    converter_queue_stack.setCurrentIndex(1 if cur_view_mode == "table" else 0)
    table_col.addWidget(converter_queue_stack, 1)
    c_layout.addLayout(table_col, 1)

    panel = _build_cover_sidebar(win)
    c_layout.addWidget(panel)
    layout.addWidget(content_card, 1)

    return ConverterPageRefs(
        btn_add_url=btn_add_url,
        btn_clear=btn_clear,
        lbl_banner_profile_info=lbl_banner_profile_info,
        banner_basic_spacer=banner_basic_spacer,
        converter_preset_combo=converter_preset_combo,
        format_combo=format_combo,
        btn_convert=btn_convert,
        btn_sync_device=btn_sync_device,
        btn_lan_server=btn_lan_server,
        converter_mismatch_bar=converter_mismatch_bar,
        lbl_converter_mismatch=lbl_converter_mismatch,
        btn_converter_mismatch_switch=btn_converter_mismatch_switch,
        search_edit=search_edit,
        status_filter_combo=status_filter_combo,
        chk_skip_existing=chk_skip_existing,
        btn_remove_duplicates=btn_remove_duplicates,
        lbl_filter_count=lbl_filter_count,
        converter_view_switch=converter_view_switch,
        btn_undo=btn_undo,
        btn_redo=btn_redo,
        selection_action_bar=selection_action_bar,
        lbl_sel_count=lbl_sel_count,
        btn_sel_edit=btn_sel_edit,
        btn_sel_inspect=btn_sel_inspect,
        btn_sel_ai=btn_sel_ai,
        btn_sel_omnibus=btn_sel_omnibus,
        btn_sel_more=btn_sel_more,
        btn_sel_remove=btn_sel_remove,
        converter_queue_stack=converter_queue_stack,
        converter_cards_view=converter_cards_view,
        converter_cards_model=converter_cards_view.cards_model,
        converter_cards_delegate=converter_cards_view.cards_delegate,
        table=table,
        table_row_delegate=table_row_delegate,
        table_header=table_header,
        table_empty_overlay=table_empty_overlay,
        table_empty_icon=table_empty_icon,
        converter_inspector=panel,
        converter_cover_panel=panel,
        cover_preview_lbl=panel.cover_preview_lbl,
        cover_info_label=panel.cover_info_label,
        btn_replace_cover=panel.btn_replace_cover,
        btn_reset_cover=panel.btn_reset_cover,
        btn_lookup_online=panel.btn_lookup_online,
        btn_cover_studio=panel.btn_cover_studio,
    )
