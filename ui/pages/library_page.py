"""Страница Библиотеки: выбор источника в шапке BannerCard и рабочие экраны (INPX + сетевые/папки)."""

from PyQt6.QtCore import QObject, QSize, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QTextBrowser,
    QTreeWidget,
    QVBoxLayout,
    QWidget,
)

from core.i18n import tr
from ui.dialogs.common import ItemViewCheckboxProxyStyle
from ui.svg_icons import SvgIconButton, SvgTextButton
from ui.theme import BadgeButton, FormatComboBox, PillSelector
from ui.widgets import (
    FormatBadgesStrip,
    create_source_header_card,
)

LIB_SOURCE_VIEW_LOCAL = 0
LIB_SOURCE_VIEW_ONLINE = 1
LIB_SOURCE_VIEW_EMPTY = 2


class StarRatingWidget(QWidget):
    """Компактный интерактивный виджет оценки 1–5 звёзд (повторный клик снимает оценку)."""

    rating_changed = pyqtSignal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rating = None
        self._buttons = []
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(1)
        self.setToolTip(tr("library.rating_tooltip"))
        for idx in range(1, 6):
            btn = QPushButton("☆")
            btn.setObjectName("StarRatingBtn")
            btn.setFlat(True)
            btn.setFixedSize(20, 22)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.clicked.connect(lambda _chk=False, val=idx: self._on_star_clicked(val))
            lay.addWidget(btn)
            self._buttons.append(btn)
        self._refresh_stars()

    def rating(self):
        return self._rating

    def set_rating(self, value, emit=False):
        norm = None
        if value is not None:
            try:
                v = int(value)
                if 1 <= v <= 5:
                    norm = v
            except (TypeError, ValueError):
                norm = None
        self._rating = norm
        self._refresh_stars()
        if emit:
            self.rating_changed.emit(self._rating)

    def _on_star_clicked(self, val):
        new_val = None if self._rating == val else val
        self.set_rating(new_val, emit=True)

    def _refresh_stars(self):
        r = self._rating or 0
        for i, btn in enumerate(self._buttons, start=1):
            active = i <= r
            btn.setText("★" if active else "☆")
            btn.setProperty("active", active)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
            btn.update()


class LibraryInspectorPanel(QFrame):
    """Правая инспектор-панель книги в Библиотеке (единый язык с ConverterInspectorPanel)."""

    def __init__(
        self,
        details_widget: QWidget,
        *,
        tracker_bar: QWidget,
        cover_widget: QLabel,
        formats_widget: QWidget | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self.setObjectName("ConverterInspectorPanel")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedWidth(280)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        header = QFrame(self)
        header.setObjectName("InspectorHeader")
        hdr_lay = QVBoxLayout(header)
        hdr_lay.setContentsMargins(12, 10, 12, 8)
        hdr_lay.setSpacing(2)

        self.lbl_title = QLabel(tr("inspector_panel.single_title"), header)
        self.lbl_title.setObjectName("InspectorTitle")
        hdr_lay.addWidget(self.lbl_title)

        self.lbl_subtitle = QLabel(tr("library.inspector_subtitle"), header)
        self.lbl_subtitle.setObjectName("InspectorSubtitle")
        self.lbl_subtitle.setWordWrap(True)
        hdr_lay.addWidget(self.lbl_subtitle)
        root.addWidget(header)

        scroll = QScrollArea(self)
        scroll.setObjectName("InspectorScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        body = QWidget()
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(12, 10, 12, 12)
        body_lay.setSpacing(8)

        if formats_widget is not None:
            body_lay.addWidget(formats_widget)

        cover_widget.setObjectName("CoverPanel")
        cover_widget.setFixedSize(160, 214)
        cover_widget.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cover_widget.setWordWrap(True)
        cover_row = QHBoxLayout()
        cover_row.setContentsMargins(0, 0, 0, 0)
        cover_row.addStretch(1)
        cover_row.addWidget(cover_widget)
        cover_row.addStretch(1)
        body_lay.addLayout(cover_row)

        body_lay.addWidget(tracker_bar)

        details_widget.setMinimumHeight(180)
        body_lay.addWidget(details_widget, 1)

        scroll.setWidget(body)
        root.addWidget(scroll, 1)


def _create_banner_source_bar(win, *, combo_attr: str, add_btn_attr: str, io_btn_attr: str) -> QWidget:
    """Создаёт компактный переключатель источника библиотеки (выпадающий список + «+» + «...») для BannerCard."""
    bar = QWidget()
    bar_lay = QHBoxLayout(bar)
    bar_lay.setContentsMargins(0, 0, 0, 0)
    bar_lay.setSpacing(6)

    combo = FormatComboBox()
    combo.setObjectName("LibrarySourceCombo")
    combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
    combo.setMinimumWidth(210)
    combo.setMaximumWidth(360)
    combo.setIconSize(QSize(15, 15))
    combo.currentIndexChanged.connect(lambda _idx, cb=combo: win._on_library_source_combo_changed(cb))
    setattr(win, combo_attr, combo)
    bar_lay.addWidget(combo)

    add_btn = SvgIconButton("plus", icon_size=14)
    add_btn.setObjectName("MicroIconButton")
    add_btn.setFixedSize(26, 24)
    add_btn.setToolTip(tr("online_lib.btn_add_source"))
    add_btn.clicked.connect(win._add_online_library_source)
    setattr(win, add_btn_attr, add_btn)
    bar_lay.addWidget(add_btn)

    io_btn = SvgIconButton("more_horizontal", icon_size=14)
    io_btn.setObjectName("MicroIconButton")
    io_btn.setFixedSize(26, 24)
    io_btn.setToolTip(tr("online_lib.tip_io_menu"))
    io_btn.clicked.connect(lambda _chk=False, b=io_btn: win._show_library_rail_io_menu(anchor_btn=b))
    setattr(win, io_btn_attr, io_btn)
    bar_lay.addWidget(io_btn)

    bar_lay.addStretch(1)
    return bar


_ALPHA_ROW_RU = list("АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ")
_ALPHA_ROW_EN = ["*", "#"] + list("ABCDEFGHIJKLMNOPQRSTUVWXYZ")


def _build_online_library_view(win):
    online_page = QWidget()
    online_lay = QVBoxLayout(online_page)
    online_lay.setContentsMargins(0, 0, 0, 0)
    online_lay.setSpacing(12)

    # 1. Унифицированная 2-строчная шапка источника в стиле BannerCard Конвертера
    online_source_bar = _create_banner_source_bar(
        win,
        combo_attr="online_lib_source_combo",
        add_btn_attr="online_lib_banner_add_btn",
        io_btn_attr="online_lib_banner_io_btn",
    )

    win.online_lib_sync_btn = QPushButton(tr("online_lib.btn_sync"))
    win.online_lib_sync_btn.setObjectName("AccentButton")
    win.online_lib_sync_btn.setProperty("variant", "primary")
    win.online_lib_sync_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    win.online_lib_sync_btn.clicked.connect(win._sync_active_online_source)

    win.online_lib_folder_btn = SvgIconButton("folder", icon_size=14)
    win.online_lib_folder_btn.setObjectName("MicroIconButton")
    win.online_lib_folder_btn.setFixedSize(26, 24)
    win.online_lib_folder_btn.setToolTip(tr("online_lib.btn_open_folder"))
    win.online_lib_folder_btn.clicked.connect(win._open_active_online_folder)

    win.online_lib_lan_opds_btn = SvgIconButton("wifi", icon_size=14)
    win.online_lib_lan_opds_btn.setObjectName("MicroIconButton")
    win.online_lib_lan_opds_btn.setProperty("icon_only", True)
    win.online_lib_lan_opds_btn.setFixedSize(26, 24)
    win.online_lib_lan_opds_btn.setToolTip(tr("library.btn_lan_opds_tip"))
    win.online_lib_lan_opds_btn.clicked.connect(lambda: win.open_lan_server_dialog(initial_mode="opds"))

    win.online_lib_edit_btn = SvgIconButton("gear", icon_size=14)
    win.online_lib_edit_btn.setObjectName("MicroIconButton")
    win.online_lib_edit_btn.setFixedSize(26, 24)
    win.online_lib_edit_btn.setToolTip(tr("online_lib.btn_edit"))
    win.online_lib_edit_btn.clicked.connect(win._edit_active_online_source)

    win.online_lib_delete_btn = SvgIconButton("trash", icon_size=14)
    win.online_lib_delete_btn.setObjectName("DangerBtn")
    win.online_lib_delete_btn.setProperty("icon_only", True)
    win.online_lib_delete_btn.setFixedSize(26, 24)
    win.online_lib_delete_btn.setToolTip(tr("online_lib.btn_delete"))
    win.online_lib_delete_btn.clicked.connect(win._delete_active_online_source)

    win.online_lib_status_lbl = QLabel(tr("online_lib.status_not_synced"))
    win.online_lib_status_lbl.setObjectName("RowDesc")
    win.online_lib_status_lbl.setWordWrap(True)

    win.online_lib_progress_bar = QProgressBar()
    win.online_lib_progress_bar.setFixedWidth(180)
    win.online_lib_progress_bar.setTextVisible(False)
    win.online_lib_progress_bar.setVisible(False)

    win.online_lib_cancel_btn = QPushButton(tr("common.cancel"))
    win.online_lib_cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    win.online_lib_cancel_btn.setVisible(False)
    win.online_lib_cancel_btn.clicked.connect(win._cancel_online_library_task)

    hdr_card, _hdr_lay = create_source_header_card(
        online_source_bar,
        win.online_lib_status_lbl,
        right_widgets=[
            win.online_lib_sync_btn,
            win.online_lib_folder_btn,
            win.online_lib_lan_opds_btn,
            win.online_lib_edit_btn,
            win.online_lib_delete_btn,
        ],
        progress_widget=win.online_lib_progress_bar,
        status_trailing_widgets=[win.online_lib_cancel_btn],
        margins=(14, 10, 14, 10),
        object_name="BannerCard",
    )
    # Скрытая метка заголовка сохраняется для обратной совместимости с тестами и контроллером
    win.online_lib_title_lbl = QLabel("", hdr_card)
    win.online_lib_title_lbl.setObjectName("RowTitle")
    win.online_lib_title_lbl.setVisible(False)
    online_lay.addWidget(hdr_card)

    # 2. Единая рабочая карточка SectionCard: слева поиск + таблица, справа Инспектор книги
    online_card = QFrame()
    online_card.setObjectName("SectionCard")
    online_card_lay = QHBoxLayout(online_card)
    online_card_lay.setContentsMargins(12, 12, 12, 12)
    online_card_lay.setSpacing(12)

    online_main = QWidget()
    online_main_lay = QVBoxLayout(online_main)
    online_main_lay.setContentsMargins(0, 0, 0, 0)
    online_main_lay.setSpacing(10)

    # 2a. Поиск, фильтры, утилиты источника и счётчик справа
    flt_row = QHBoxLayout()
    flt_row.setContentsMargins(0, 0, 0, 0)
    flt_row.setSpacing(8)

    win.online_lib_search_edit = QLineEdit()
    win.online_lib_search_edit.setMinimumWidth(180)
    win.online_lib_search_edit.setPlaceholderText(tr("online_lib.ph_search"))
    win.online_lib_search_edit.setClearButtonEnabled(True)
    win.online_lib_search_edit.textChanged.connect(lambda _t: win._schedule_online_books_search_refresh())
    if isinstance(win, QObject):
        win.online_lib_search_edit.installEventFilter(win)
    flt_row.addWidget(win.online_lib_search_edit, 1)

    win.online_lib_status_filter = FormatComboBox()
    win.online_lib_status_filter.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
    for label_key, val in (
        ("online_lib.filter_all", "all"),
        ("online_lib.filter_downloaded", "downloaded"),
        ("online_lib.filter_cloud", "cloud"),
        ("online_lib.filter_drm", "drm"),
        ("online_lib.filter_on_reader", "on_reader"),
    ):
        win.online_lib_status_filter.addItem(tr(label_key), val)
    win.online_lib_status_filter.currentIndexChanged.connect(lambda _idx: win._refresh_online_books_view())
    flt_row.addWidget(win.online_lib_status_filter)

    win.online_lib_reading_filter = FormatComboBox()
    win.online_lib_reading_filter.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
    for label_key, val in (
        ("library.filter_status_all", "all"),
        ("library.filter_status_unread", "unread"),
        ("library.filter_status_want", "want"),
        ("library.filter_status_reading", "reading"),
        ("library.filter_status_read", "read"),
        ("library.filter_status_dropped", "dropped"),
    ):
        win.online_lib_reading_filter.addItem(tr(label_key), val)
    win.online_lib_reading_filter.currentIndexChanged.connect(lambda _idx: win._refresh_online_books_view())
    flt_row.addWidget(win.online_lib_reading_filter)

    win.online_lib_shelf_filter = FormatComboBox()
    win.online_lib_shelf_filter.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
    win.online_lib_shelf_filter.setMaximumWidth(180)
    win.online_lib_shelf_filter.addItem(tr("library.filter_shelf_all"), None)
    win.online_lib_shelf_filter.currentIndexChanged.connect(lambda _idx: win._refresh_online_books_view())
    win.online_lib_shelf_filter.setVisible(False)
    flt_row.addWidget(win.online_lib_shelf_filter)

    win.online_lib_download_all_btn = SvgIconButton("download_all", icon_size=14)
    win.online_lib_download_all_btn.setObjectName("MicroIconButton")
    win.online_lib_download_all_btn.setFixedSize(26, 24)
    win.online_lib_download_all_btn.setToolTip(tr("online_lib.tip_download_all"))
    win.online_lib_download_all_btn.clicked.connect(win._download_all_online_books)
    flt_row.addWidget(win.online_lib_download_all_btn)

    win.online_lib_select_undownloaded_btn = SvgIconButton("select_undownloaded", icon_size=14)
    win.online_lib_select_undownloaded_btn.setObjectName("MicroIconButton")
    win.online_lib_select_undownloaded_btn.setFixedSize(26, 24)
    win.online_lib_select_undownloaded_btn.setToolTip(tr("online_lib.tip_select_undownloaded"))
    win.online_lib_select_undownloaded_btn.setEnabled(False)
    win.online_lib_select_undownloaded_btn.clicked.connect(win._select_all_undownloaded_online_books)
    flt_row.addWidget(win.online_lib_select_undownloaded_btn)

    win.online_lib_export_html_btn = SvgIconButton("export_html", icon_size=14)
    win.online_lib_export_html_btn.setObjectName("MicroIconButton")
    win.online_lib_export_html_btn.setFixedSize(26, 24)
    win.online_lib_export_html_btn.setToolTip(tr("online_lib.tip_export_html"))
    win.online_lib_export_html_btn.setEnabled(False)
    win.online_lib_export_html_btn.clicked.connect(win._export_undownloaded_online_books_html)
    flt_row.addWidget(win.online_lib_export_html_btn)

    win.online_lib_count_lbl = QLabel("")
    win.online_lib_count_lbl.setObjectName("RowDesc")
    win.online_lib_count_lbl.setProperty("mono", True)
    win.online_lib_count_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    flt_row.addWidget(win.online_lib_count_lbl)

    online_main_lay.addLayout(flt_row)

    # 2b. Контекстная панель выделения SelectionBar (показывается только при выборе ≥ 1 книги)
    win.online_lib_action_bar = QFrame()
    win.online_lib_action_bar.setObjectName("SelectionBar")
    win.online_lib_action_bar.setVisible(False)
    online_sel_lay = QHBoxLayout(win.online_lib_action_bar)
    online_sel_lay.setContentsMargins(12, 6, 12, 6)
    online_sel_lay.setSpacing(8)

    win.lbl_online_sel_count = QLabel(tr("converter.sel_count", count=0))
    win.lbl_online_sel_count.setObjectName("RowDesc")
    online_sel_lay.addWidget(win.lbl_online_sel_count)

    win.online_lib_send_reader_btn = BadgeButton(tr("library.btn_send_to_reader_empty"))
    win.online_lib_send_reader_btn.setObjectName("AccentButton")
    win.online_lib_send_reader_btn.setProperty("variant", "primary")
    win.online_lib_send_reader_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    win.online_lib_send_reader_btn.setToolTip(tr("library.btn_send_to_reader_tip"))
    win.online_lib_send_reader_btn.setEnabled(False)
    win.online_lib_send_reader_btn.clicked.connect(win._send_online_books_to_reader)
    online_sel_lay.addWidget(win.online_lib_send_reader_btn)

    win.online_lib_add_conv_btn = BadgeButton(tr("library.btn_add_to_converter_empty"))
    win.online_lib_add_conv_btn.setObjectName("SecondaryButton")
    win.online_lib_add_conv_btn.setProperty("variant", "secondary")
    win.online_lib_add_conv_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    win.online_lib_add_conv_btn.setToolTip(tr("library.btn_add_to_converter_tip"))
    win.online_lib_add_conv_btn.setEnabled(False)
    win.online_lib_add_conv_btn.clicked.connect(win._add_online_books_to_converter)
    online_sel_lay.addWidget(win.online_lib_add_conv_btn)

    win.online_lib_download_sel_btn = BadgeButton(tr("online_lib.btn_download_sel"))
    win.online_lib_download_sel_btn.setObjectName("SecondaryButton")
    win.online_lib_download_sel_btn.setProperty("variant", "secondary")
    win.online_lib_download_sel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    win.online_lib_download_sel_btn.setToolTip(tr("online_lib.tip_download_sel"))
    win.online_lib_download_sel_btn.setEnabled(False)
    win.online_lib_download_sel_btn.clicked.connect(win._download_selected_online_books)
    online_sel_lay.addWidget(win.online_lib_download_sel_btn)

    win.online_lib_delete_books_btn = BadgeButton(tr("online_lib.btn_delete_books"))
    win.online_lib_delete_books_btn.setObjectName("DangerBtn")
    win.online_lib_delete_books_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    win.online_lib_delete_books_btn.setToolTip(tr("online_lib.tip_delete_books"))
    win.online_lib_delete_books_btn.setVisible(False)
    win.online_lib_delete_books_btn.setEnabled(False)
    win.online_lib_delete_books_btn.clicked.connect(win._delete_selected_online_local_books)
    online_sel_lay.addWidget(win.online_lib_delete_books_btn)

    online_sel_lay.addStretch(1)

    win.online_lib_clear_checks_btn = BadgeButton(tr("library.btn_clear_checks"))
    win.online_lib_clear_checks_btn.setObjectName("SecondaryButton")
    win.online_lib_clear_checks_btn.setProperty("variant", "secondary")
    win.online_lib_clear_checks_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    win.online_lib_clear_checks_btn.setVisible(False)
    win.online_lib_clear_checks_btn.clicked.connect(win._clear_online_checked_books)
    online_sel_lay.addWidget(win.online_lib_clear_checks_btn)

    online_main_lay.addWidget(win.online_lib_action_bar)

    # 2c. Таблица книг на всю высоту рабочей области
    win.online_lib_tree = QTreeWidget()
    win.online_lib_tree_style = ItemViewCheckboxProxyStyle("Fusion")
    win.online_lib_tree_style.setParent(win.online_lib_tree)
    win.online_lib_tree.setStyle(win.online_lib_tree_style)
    win.online_lib_tree.setColumnCount(4)
    win.online_lib_tree.setHeaderLabels(tr("online_lib.tree_columns"))
    win.online_lib_tree.setRootIsDecorated(False)
    win.online_lib_tree.setAlternatingRowColors(False)
    win.online_lib_tree.setUniformRowHeights(True)
    win.online_lib_tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
    win.online_lib_tree.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    win.online_lib_tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    win.online_lib_tree.customContextMenuRequested.connect(win._show_online_tree_context_menu)
    win.online_lib_tree.itemChanged.connect(win._on_online_book_item_changed)
    win.online_lib_tree.currentItemChanged.connect(win._on_online_book_current_changed)
    win.online_lib_tree.itemSelectionChanged.connect(win._update_online_selection_buttons)

    ohdr = win.online_lib_tree.header()
    ohdr.setStretchLastSection(False)
    ohdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
    ohdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
    ohdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
    ohdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
    win.online_lib_tree.setColumnWidth(1, 165)
    win.online_lib_tree.setColumnWidth(2, 155)
    online_main_lay.addWidget(win.online_lib_tree, 1)

    online_card_lay.addWidget(online_main, 1)

    # 3. Правый инспектор книги: обложка + трекер чтения + аннотация
    win.online_lib_tracker_bar = QWidget()
    otbar_lay = QVBoxLayout(win.online_lib_tracker_bar)
    otbar_lay.setContentsMargins(0, 0, 0, 0)
    otbar_lay.setSpacing(6)

    otr_row1 = QHBoxLayout()
    otr_row1.setContentsMargins(0, 0, 0, 0)
    otr_row1.setSpacing(6)
    lbl_otr_st = QLabel(tr("library.lbl_tracker_status"))
    lbl_otr_st.setObjectName("RowDesc")
    otr_row1.addWidget(lbl_otr_st)

    win.online_lib_tracker_status_combo = FormatComboBox()
    for label_key, val in (
        ("library.status_none", ""),
        ("library.status_want", "want"),
        ("library.status_reading", "reading"),
        ("library.status_read", "read"),
        ("library.status_dropped", "dropped"),
    ):
        win.online_lib_tracker_status_combo.addItem(tr(label_key), val)
    win.online_lib_tracker_status_combo.currentIndexChanged.connect(
        lambda _idx: win._on_online_card_status_changed()
    )
    otr_row1.addWidget(win.online_lib_tracker_status_combo, 1)
    otbar_lay.addLayout(otr_row1)

    otr_row2 = QHBoxLayout()
    otr_row2.setContentsMargins(0, 0, 0, 0)
    otr_row2.setSpacing(6)
    win.online_lib_tracker_rating = StarRatingWidget()
    win.online_lib_tracker_rating.rating_changed.connect(win._on_online_card_rating_changed)
    otr_row2.addWidget(win.online_lib_tracker_rating)
    otr_row2.addStretch(1)

    win.online_lib_tracker_shelves_btn = BadgeButton(tr("library.btn_shelves"))
    win.online_lib_tracker_shelves_btn.setObjectName("SecondaryButton")
    win.online_lib_tracker_shelves_btn.setProperty("variant", "secondary")
    win.online_lib_tracker_shelves_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    win.online_lib_tracker_shelves_btn.clicked.connect(win._on_online_card_shelves_clicked)
    otr_row2.addWidget(win.online_lib_tracker_shelves_btn)
    otbar_lay.addLayout(otr_row2)

    win.online_lib_tracker_note_edit = QLineEdit()
    win.online_lib_tracker_note_edit.setPlaceholderText(tr("library.ph_user_note"))
    win.online_lib_tracker_note_edit.setClearButtonEnabled(True)
    win.online_lib_tracker_note_edit.textEdited.connect(win._on_online_card_note_edited)
    win.online_lib_tracker_note_edit.editingFinished.connect(win._flush_online_card_note_save)
    otbar_lay.addWidget(win.online_lib_tracker_note_edit)

    win.online_lib_tracker_bar.setEnabled(False)

    win.online_lib_book_details = QTextBrowser()
    win.online_lib_book_details.setOpenLinks(False)
    win.online_lib_book_details.setReadOnly(True)
    win.online_lib_book_details.setFrameShape(QFrame.Shape.NoFrame)

    win.online_lib_formats_strip = FormatBadgesStrip()
    win.online_lib_book_cover = QLabel(tr("library.cover_placeholder"))

    win.online_lib_inspector_panel = LibraryInspectorPanel(
        win.online_lib_book_details,
        tracker_bar=win.online_lib_tracker_bar,
        cover_widget=win.online_lib_book_cover,
        formats_widget=win.online_lib_formats_strip,
    )
    win.online_lib_details_frame = win.online_lib_inspector_panel
    online_card_lay.addWidget(win.online_lib_inspector_panel)

    online_lay.addWidget(online_card, 1)
    return online_page


def _build_empty_library_view(win):
    empty_page = QWidget()
    outer = QVBoxLayout(empty_page)
    outer.setContentsMargins(0, 0, 0, 0)
    outer.addStretch(1)

    card = QFrame()
    card.setObjectName("SectionCard")
    card.setMaximumWidth(520)
    card_lay = QVBoxLayout(card)
    card_lay.setContentsMargins(24, 24, 24, 24)
    card_lay.setSpacing(12)

    title_lbl = QLabel(tr("online_lib.empty_title"))
    title_lbl.setObjectName("RowTitle")
    title_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
    card_lay.addWidget(title_lbl)

    desc_lbl = QLabel(tr("online_lib.empty_desc"))
    desc_lbl.setObjectName("RowDesc")
    desc_lbl.setWordWrap(True)
    desc_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
    card_lay.addWidget(desc_lbl)

    btn_row = QHBoxLayout()
    btn_row.setSpacing(10)
    btn_row.addStretch(1)

    win.lib_empty_add_btn = QPushButton(tr("online_lib.btn_add_source"))
    win.lib_empty_add_btn.setObjectName("AccentButton")
    win.lib_empty_add_btn.setProperty("variant", "primary")
    win.lib_empty_add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    win.lib_empty_add_btn.clicked.connect(win._add_online_library_source)
    btn_row.addWidget(win.lib_empty_add_btn)

    win.lib_empty_import_btn = QPushButton(tr("online_lib.btn_import_config"))
    win.lib_empty_import_btn.setObjectName("SecondaryButton")
    win.lib_empty_import_btn.setProperty("variant", "secondary")
    win.lib_empty_import_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    win.lib_empty_import_btn.clicked.connect(win._import_libraries_config_clicked)
    btn_row.addWidget(win.lib_empty_import_btn)

    btn_row.addStretch(1)
    card_lay.addLayout(btn_row)

    center_row = QHBoxLayout()
    center_row.addStretch(1)
    center_row.addWidget(card)
    center_row.addStretch(1)
    outer.addLayout(center_row)
    outer.addStretch(1)
    return empty_page


def build_library_page(win, parent):
    root_layout = QHBoxLayout(parent)
    root_layout.setContentsMargins(0, 0, 0, 0)
    root_layout.setSpacing(0)

    # --- Сворачиваемое левое меню источников (INPX / FLibrary 7z / Папки / Сетевые библиотеки) ---
    win.lib_source_rail = QFrame()
    win.lib_source_rail.setObjectName("LibrarySourceRail")
    win.lib_source_rail.setFixedWidth(192)
    rail_lay = QVBoxLayout(win.lib_source_rail)
    rail_lay.setContentsMargins(6, 8, 6, 8)
    rail_lay.setSpacing(6)

    rail_hdr = QHBoxLayout()
    rail_hdr.setContentsMargins(2, 0, 2, 0)
    rail_hdr.setSpacing(4)

    win.lib_rail_title_lbl = QLabel(tr("online_lib.rail_header"))
    win.lib_rail_title_lbl.setObjectName("SectionHeader")
    rail_hdr.addWidget(win.lib_rail_title_lbl, 1)

    win.lib_rail_toggle_btn = SvgIconButton("sidebar_collapse", icon_size=15)
    win.lib_rail_toggle_btn.setObjectName("SourceRailToggleBtn")
    win.lib_rail_toggle_btn.setToolTip(tr("online_lib.tip_collapse_rail"))
    win.lib_rail_toggle_btn.clicked.connect(win._toggle_library_source_rail)
    rail_hdr.addWidget(win.lib_rail_toggle_btn)
    rail_lay.addLayout(rail_hdr)

    win.lib_rail_sources_layout = QVBoxLayout()
    win.lib_rail_sources_layout.setContentsMargins(0, 0, 0, 0)
    win.lib_rail_sources_layout.setSpacing(4)

    rail_lay.addLayout(win.lib_rail_sources_layout)
    rail_lay.addStretch(1)

    win.lib_rail_add_btn = SvgTextButton("plus", tr("online_lib.btn_add_source"), icon_size=15)
    win.lib_rail_add_btn.setObjectName("SourceRailAddBtn")
    win.lib_rail_add_btn.setToolTip(tr("online_lib.btn_add_source"))
    win.lib_rail_add_btn.clicked.connect(win._add_online_library_source)
    rail_lay.addWidget(win.lib_rail_add_btn)

    win.lib_rail_io_btn = SvgTextButton("gear", tr("online_lib.btn_io_menu"), icon_size=15)
    win.lib_rail_io_btn.setObjectName("SourceRailAddBtn")
    win.lib_rail_io_btn.setToolTip(tr("online_lib.tip_io_menu"))
    win.lib_rail_io_btn.clicked.connect(win._show_library_rail_io_menu)
    rail_lay.addWidget(win.lib_rail_io_btn)

    # Скрываем боковую колонку источников по умолчанию (Вариант A: выбор перенесён в BannerCard)
    win.lib_source_rail.setVisible(False)
    root_layout.addWidget(win.lib_source_rail)

    # --- Стек содержимого: 0 = Локальная (INPX/7z), 1 = Сетевая/Папка, 2 = Пусто ---
    win.lib_source_stack = QStackedWidget()
    root_layout.addWidget(win.lib_source_stack, 1)

    local_page = QWidget()
    layout = QVBoxLayout(local_page)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(12)

    # 1. Унифицированная 2-строчная шапка источника INPX в стиле BannerCard Конвертера
    local_source_bar = _create_banner_source_bar(
        win,
        combo_attr="lib_source_combo",
        add_btn_attr="lib_banner_add_btn",
        io_btn_attr="lib_banner_io_btn",
    )

    win.btn_lib_reindex = QPushButton(tr("library.btn_reindex"))
    win.btn_lib_reindex.setObjectName("AccentButton")
    win.btn_lib_reindex.setProperty("variant", "primary")
    win.btn_lib_reindex.setCursor(Qt.CursorShape.PointingHandCursor)
    win.btn_lib_reindex.clicked.connect(win.reindex_library_clicked)

    win.btn_lib_lan_opds = SvgIconButton("wifi", icon_size=14)
    win.btn_lib_lan_opds.setObjectName("MicroIconButton")
    win.btn_lib_lan_opds.setProperty("icon_only", True)
    win.btn_lib_lan_opds.setFixedSize(26, 24)
    win.btn_lib_lan_opds.setToolTip(tr("library.btn_lan_opds_tip"))
    win.btn_lib_lan_opds.clicked.connect(lambda: win.open_lan_server_dialog(initial_mode="opds"))

    win.btn_lib_edit_inpx = SvgIconButton("gear", icon_size=14)
    win.btn_lib_edit_inpx.setObjectName("MicroIconButton")
    win.btn_lib_edit_inpx.setFixedSize(26, 24)
    win.btn_lib_edit_inpx.setToolTip(tr("online_lib.btn_edit"))
    win.btn_lib_edit_inpx.clicked.connect(win._edit_active_inpx_source)

    win.btn_lib_delete_inpx = SvgIconButton("trash", icon_size=14)
    win.btn_lib_delete_inpx.setObjectName("DangerBtn")
    win.btn_lib_delete_inpx.setProperty("icon_only", True)
    win.btn_lib_delete_inpx.setFixedSize(26, 24)
    win.btn_lib_delete_inpx.setToolTip(tr("online_lib.btn_delete"))
    win.btn_lib_delete_inpx.clicked.connect(win._delete_active_inpx_source)

    win.lbl_lib_status = QLabel(tr("library.status_not_configured"))
    win.lbl_lib_status.setObjectName("RowDesc")
    win.lbl_lib_status.setWordWrap(True)

    conn_frame, _conn_lay = create_source_header_card(
        local_source_bar,
        win.lbl_lib_status,
        right_widgets=[
            win.btn_lib_reindex,
            win.btn_lib_lan_opds,
            win.btn_lib_edit_inpx,
            win.btn_lib_delete_inpx,
        ],
        margins=(14, 10, 14, 10),
        object_name="BannerCard",
    )
    # Скрытые виджеты заголовка и пути сохраняются для обратной совместимости с контроллером и тестами
    win.lbl_lib_source_title = QLabel(tr("online_lib.source_local"), conn_frame)
    win.lbl_lib_source_title.setObjectName("RowTitle")
    win.lbl_lib_source_title.setVisible(False)
    win.lib_inpx_path_edit = QLineEdit(str(win.app_settings.get("library_inpx_path", "")), conn_frame)
    win.lib_inpx_path_edit.setReadOnly(True)
    win.lib_inpx_path_edit.setProperty("mono", True)
    win.lib_inpx_path_edit.setPlaceholderText(tr("library.ph_inpx_path"))
    win.lib_inpx_path_edit.setVisible(False)
    layout.addWidget(conn_frame)

    # 2. Единая рабочая карточка SectionCard: сплиттер каталога + правый Инспектор книги
    local_card = QFrame()
    local_card.setObjectName("SectionCard")
    local_card_lay = QHBoxLayout(local_card)
    local_card_lay.setContentsMargins(12, 12, 12, 12)
    local_card_lay.setSpacing(12)

    win.lib_main_splitter = QSplitter(Qt.Orientation.Horizontal)
    win.lib_main_splitter.setChildrenCollapsible(False)
    win.lib_main_splitter.setHandleWidth(6)

    # --- ЛЕВАЯ ПАНЕЛЬ: Авторы / Серии / Жанры / Поиск ---
    left_panel = QWidget()
    left_panel.setMinimumWidth(242)
    win.lib_left_panel = left_panel
    left_lay = QVBoxLayout(left_panel)
    left_lay.setContentsMargins(0, 0, 4, 0)
    left_lay.setSpacing(8)

    win.lib_mode_selector = PillSelector(
        [
            (tr("library.tab_authors"), "authors"),
            (tr("library.tab_series"), "series"),
            (tr("library.tab_genres"), "genres"),
            (tr("library.tab_compilations"), "compilations"),
            (tr("library.tab_search"), "search"),
        ],
        default="authors",
        callback=win.on_library_mode_changed,
        segmented=True,
        compact=True,
        expand=True,
    )
    win.lib_mode_selector.set_option_visible("compilations", False)
    left_lay.addWidget(win.lib_mode_selector)

    win.lib_left_stack = QStackedWidget()

    # Страница 0: Фильтр + список сущностей (Авторы / Серии / Жанры)
    browse_page = QWidget()
    browse_lay = QVBoxLayout(browse_page)
    browse_lay.setContentsMargins(0, 0, 0, 0)
    browse_lay.setSpacing(6)

    flt_row = QHBoxLayout()
    flt_row.setContentsMargins(0, 0, 0, 0)
    flt_row.setSpacing(6)
    lbl_flt = QLabel(tr("library.lbl_filter"))
    lbl_flt.setObjectName("RowDesc")
    flt_row.addWidget(lbl_flt)

    win.lib_left_filter_edit = QLineEdit()
    win.lib_left_filter_edit.setPlaceholderText(tr("library.ph_filter"))
    win.lib_left_filter_edit.setClearButtonEnabled(True)
    win.lib_left_filter_edit.textChanged.connect(win.on_library_left_filter_changed)
    if isinstance(win, QObject):
        win.lib_left_filter_edit.installEventFilter(win)
    flt_row.addWidget(win.lib_left_filter_edit, 1)
    browse_lay.addLayout(flt_row)

    win.lib_entity_list = QListWidget()
    win.lib_entity_list.setUniformItemSizes(True)
    win.lib_entity_list.setAlternatingRowColors(False)
    win.lib_entity_list.currentItemChanged.connect(win.on_library_entity_selected)
    browse_lay.addWidget(win.lib_entity_list, 1)

    win.lib_left_stack.addWidget(browse_page)

    # Страница 1: Многополевой поиск (вкладка «Поиск»)
    search_page = QWidget()
    search_lay = QVBoxLayout(search_page)
    search_lay.setContentsMargins(2, 4, 2, 0)
    search_lay.setSpacing(8)

    def _add_search_field(label_key, placeholder_key):
        lbl = QLabel(tr(label_key))
        lbl.setObjectName("RowDesc")
        search_lay.addWidget(lbl)
        ed = QLineEdit()
        ed.setPlaceholderText(tr(placeholder_key))
        ed.setClearButtonEnabled(True)
        ed.returnPressed.connect(win.run_library_advanced_search)
        search_lay.addWidget(ed)
        return ed

    win.lib_adv_title_edit = _add_search_field("library.lbl_search_title", "library.ph_search_title")
    win.lib_adv_author_edit = _add_search_field("library.lbl_search_author", "library.ph_search_author")
    win.lib_adv_series_edit = _add_search_field("library.lbl_search_series", "library.ph_search_series")
    win.lib_adv_genre_edit = _add_search_field("library.lbl_search_genre", "library.ph_search_genre")

    btn_search_row = QHBoxLayout()
    btn_search_row.setContentsMargins(0, 4, 0, 0)
    btn_search_row.setSpacing(8)

    win.btn_lib_adv_search = QPushButton(tr("library.btn_find"))
    win.btn_lib_adv_search.setObjectName("AccentButton")
    win.btn_lib_adv_search.setProperty("variant", "primary")
    win.btn_lib_adv_search.setCursor(Qt.CursorShape.PointingHandCursor)
    win.btn_lib_adv_search.clicked.connect(win.run_library_advanced_search)
    btn_search_row.addWidget(win.btn_lib_adv_search, 1)

    win.btn_lib_adv_clear = QPushButton(tr("library.btn_clear"))
    win.btn_lib_adv_clear.setObjectName("SecondaryButton")
    win.btn_lib_adv_clear.setProperty("variant", "secondary")
    win.btn_lib_adv_clear.setCursor(Qt.CursorShape.PointingHandCursor)
    win.btn_lib_adv_clear.clicked.connect(win.clear_library_advanced_search)
    btn_search_row.addWidget(win.btn_lib_adv_clear)
    search_lay.addLayout(btn_search_row)

    win.lbl_lib_search_hint = QLabel(tr("library.search_hint"))
    win.lbl_lib_search_hint.setObjectName("RowDesc")
    win.lbl_lib_search_hint.setWordWrap(True)
    search_lay.addWidget(win.lbl_lib_search_hint)
    search_lay.addStretch()

    win.lib_left_stack.addWidget(search_page)
    left_lay.addWidget(win.lib_left_stack, 1)

    win.lib_main_splitter.addWidget(left_panel)

    # --- ПРАВАЯ ПАНЕЛЬ: Панель управления + Алфавит + Дерево книг + Карточка/Обложка ---
    right_panel = QWidget()
    right_lay = QVBoxLayout(right_panel)
    right_lay.setContentsMargins(4, 0, 0, 0)
    right_lay.setSpacing(6)

    # 1. Компактная строка фильтров: одна кнопка «Фильтры» с бейджем + поповер + счётчик справа
    filter_row = QHBoxLayout()
    filter_row.setContentsMargins(0, 0, 0, 0)
    filter_row.setSpacing(8)

    win.btn_lib_filters = BadgeButton(tr("library.btn_filters"))
    win.btn_lib_filters.setObjectName("SecondaryButton")
    win.btn_lib_filters.setProperty("variant", "secondary")
    win.btn_lib_filters.setCursor(Qt.CursorShape.PointingHandCursor)
    win.btn_lib_filters.setToolTip(tr("library.btn_filters_tip"))
    win.btn_lib_filters.clicked.connect(win._toggle_library_filters_popover)
    filter_row.addWidget(win.btn_lib_filters)

    filter_row.addStretch(1)

    win.lbl_lib_results_info = QLabel("")
    win.lbl_lib_results_info.setObjectName("RowDesc")
    win.lbl_lib_results_info.setProperty("mono", True)
    win.lbl_lib_results_info.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
    win.lbl_lib_results_info.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    filter_row.addWidget(win.lbl_lib_results_info)

    right_lay.addLayout(filter_row)

    # Всплывающий поповер всех фильтров каталога INPX (Язык, Статус, Полка, Скрывать удалённые)
    win.lib_filters_popover = QFrame(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
    win.lib_filters_popover.setObjectName("LibraryFiltersPopover")
    win.lib_filters_popover.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    win.lib_filters_popover.setFixedWidth(260)
    pop_root = QVBoxLayout(win.lib_filters_popover)
    pop_root.setContentsMargins(0, 0, 0, 0)
    pop_root.setSpacing(0)

    pop_hdr = QFrame(win.lib_filters_popover)
    pop_hdr.setObjectName("LibraryFiltersHeader")
    pop_hdr_lay = QHBoxLayout(pop_hdr)
    pop_hdr_lay.setContentsMargins(12, 8, 10, 8)
    pop_hdr_lay.setSpacing(8)

    pop_title = QLabel(tr("library.filters_popover_title"), pop_hdr)
    pop_title.setObjectName("LibraryFiltersTitle")
    pop_hdr_lay.addWidget(pop_title, 1)

    win.btn_lib_filters_reset = QPushButton(tr("library.btn_filters_reset"), pop_hdr)
    win.btn_lib_filters_reset.setObjectName("SecondaryButton")
    win.btn_lib_filters_reset.setProperty("variant", "secondary")
    win.btn_lib_filters_reset.setCursor(Qt.CursorShape.PointingHandCursor)
    win.btn_lib_filters_reset.setEnabled(False)
    win.btn_lib_filters_reset.clicked.connect(win._reset_library_filters)
    pop_hdr_lay.addWidget(win.btn_lib_filters_reset)
    pop_root.addWidget(pop_hdr)

    pop_body = QWidget(win.lib_filters_popover)
    pop_body_lay = QVBoxLayout(pop_body)
    pop_body_lay.setContentsMargins(12, 10, 12, 12)
    pop_body_lay.setSpacing(8)

    lbl_lang = QLabel(tr("library.lbl_lang"), pop_body)
    lbl_lang.setObjectName("RowDesc")
    pop_body_lay.addWidget(lbl_lang)

    win.lib_lang_combo = FormatComboBox(pop_body)
    win.lib_lang_combo.addItem(tr("library.lang_all"), "all")
    win.lib_lang_combo.currentIndexChanged.connect(lambda _idx: win.on_library_lang_or_del_changed())
    pop_body_lay.addWidget(win.lib_lang_combo)

    lbl_st_flt = QLabel(tr("library.lbl_status_filter"), pop_body)
    lbl_st_flt.setObjectName("RowDesc")
    pop_body_lay.addWidget(lbl_st_flt)

    win.lib_status_filter_combo = FormatComboBox(pop_body)
    for label_key, val in (
        ("library.filter_status_all", "all"),
        ("library.filter_status_unread", "unread"),
        ("library.filter_status_want", "want"),
        ("library.filter_status_reading", "reading"),
        ("library.filter_status_read", "read"),
        ("library.filter_status_dropped", "dropped"),
    ):
        win.lib_status_filter_combo.addItem(tr(label_key), val)
    win.lib_status_filter_combo.currentIndexChanged.connect(lambda _idx: win.on_library_tracker_filter_changed())
    pop_body_lay.addWidget(win.lib_status_filter_combo)

    win.lbl_lib_shelf_filter = QLabel(tr("library.lbl_shelf_filter"), pop_body)
    win.lbl_lib_shelf_filter.setObjectName("RowDesc")
    pop_body_lay.addWidget(win.lbl_lib_shelf_filter)

    win.lib_shelf_filter_combo = FormatComboBox(pop_body)
    win.lib_shelf_filter_combo.addItem(tr("library.filter_shelf_all"), None)
    win.lib_shelf_filter_combo.currentIndexChanged.connect(lambda _idx: win.on_library_tracker_filter_changed())
    pop_body_lay.addWidget(win.lib_shelf_filter_combo)
    win.lbl_lib_shelf_filter.setVisible(False)
    win.lib_shelf_filter_combo.setVisible(False)

    win.chk_lib_hide_deleted = QCheckBox(tr("library.chk_hide_deleted"), pop_body)
    win.chk_lib_hide_deleted.setChecked(True)
    win.chk_lib_hide_deleted.setCursor(Qt.CursorShape.PointingHandCursor)
    win.chk_lib_hide_deleted.toggled.connect(lambda _chk: win.on_library_lang_or_del_changed())
    pop_body_lay.addWidget(win.chk_lib_hide_deleted)

    pop_root.addWidget(pop_body)

    # 2. Контекстная панель выделения SelectionBar (показывается только при выборе ≥ 1 книги)
    win.lib_action_bar = QFrame()
    win.lib_action_bar.setObjectName("SelectionBar")
    win.lib_action_bar.setVisible(False)
    lib_sel_lay = QHBoxLayout(win.lib_action_bar)
    lib_sel_lay.setContentsMargins(12, 6, 12, 6)
    lib_sel_lay.setSpacing(8)

    win.lbl_lib_sel_count = QLabel(tr("converter.sel_count", count=0))
    win.lbl_lib_sel_count.setObjectName("RowDesc")
    lib_sel_lay.addWidget(win.lbl_lib_sel_count)

    win.btn_lib_send_to_reader = BadgeButton(tr("library.btn_send_to_reader_empty"))
    win.btn_lib_send_to_reader.setObjectName("AccentButton")
    win.btn_lib_send_to_reader.setProperty("variant", "primary")
    win.btn_lib_send_to_reader.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
    win.btn_lib_send_to_reader.setCursor(Qt.CursorShape.PointingHandCursor)
    win.btn_lib_send_to_reader.setEnabled(False)
    win.btn_lib_send_to_reader.setToolTip(tr("library.btn_send_to_reader_tip"))
    win.btn_lib_send_to_reader.clicked.connect(win.send_selected_library_books_to_reader)
    lib_sel_lay.addWidget(win.btn_lib_send_to_reader)

    win.btn_lib_add_to_converter = BadgeButton(tr("library.btn_add_to_converter_empty"))
    win.btn_lib_add_to_converter.setObjectName("SecondaryButton")
    win.btn_lib_add_to_converter.setProperty("variant", "secondary")
    win.btn_lib_add_to_converter.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
    win.btn_lib_add_to_converter.setCursor(Qt.CursorShape.PointingHandCursor)
    win.btn_lib_add_to_converter.setToolTip(tr("library.btn_add_to_converter_tip"))
    win.btn_lib_add_to_converter.setEnabled(False)
    win.btn_lib_add_to_converter.clicked.connect(win.add_selected_library_books_to_converter)
    lib_sel_lay.addWidget(win.btn_lib_add_to_converter)

    lib_sel_lay.addStretch(1)

    win.btn_lib_clear_checks = BadgeButton(tr("library.btn_clear_checks"))
    win.btn_lib_clear_checks.setObjectName("SecondaryButton")
    win.btn_lib_clear_checks.setProperty("variant", "secondary")
    win.btn_lib_clear_checks.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
    win.btn_lib_clear_checks.setCursor(Qt.CursorShape.PointingHandCursor)
    win.btn_lib_clear_checks.setVisible(False)
    win.btn_lib_clear_checks.clicked.connect(win.clear_library_checked_books)
    lib_sel_lay.addWidget(win.btn_lib_clear_checks)

    right_lay.addWidget(win.lib_action_bar)

    # Алфавитная линейка в 2 ряда (RU + * # EN), как в freeLib
    win.lib_alpha_container = QWidget()
    alpha_v = QVBoxLayout(win.lib_alpha_container)
    alpha_v.setContentsMargins(0, 0, 0, 0)
    alpha_v.setSpacing(3)

    win.lib_alpha_buttons = {}
    for row_letters in (_ALPHA_ROW_RU, _ALPHA_ROW_EN):
        row_lay = QHBoxLayout()
        row_lay.setContentsMargins(0, 0, 0, 0)
        row_lay.setSpacing(1)
        for ch in row_letters:
            btn = QPushButton(ch)
            btn.setCheckable(True)
            btn.setChecked(ch == "*")
            btn.setFixedHeight(24)
            btn.setMinimumWidth(16)
            btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            btn.setObjectName("AlphaBtn")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _chk=False, letter=ch: win.on_library_alpha_clicked(letter))
            row_lay.addWidget(btn)
            win.lib_alpha_buttons[ch] = btn
        if row_letters is _ALPHA_ROW_EN:
            row_lay.addStretch(5)
        alpha_v.addLayout(row_lay)

    right_lay.addWidget(win.lib_alpha_container)

    # Дерево книг (Автор -> Серия -> Книги) на всю высоту рабочей области
    win.lib_book_tree = QTreeWidget()
    win.lib_book_tree.setMinimumWidth(300)
    win.lib_book_tree_style = ItemViewCheckboxProxyStyle("Fusion")
    win.lib_book_tree_style.setParent(win.lib_book_tree)
    win.lib_book_tree.setStyle(win.lib_book_tree_style)
    win.lib_book_tree.setColumnCount(6)
    win.lib_book_tree.setHeaderLabels(tr("library.tree_columns"))
    win.lib_book_tree.setAlternatingRowColors(False)
    win.lib_book_tree.setUniformRowHeights(True)
    win.lib_book_tree.setIndentation(16)
    win.lib_book_tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
    win.lib_book_tree.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    win.lib_book_tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    win.lib_book_tree.customContextMenuRequested.connect(win.on_library_tree_context_menu)
    win.lib_book_tree.itemChanged.connect(win.on_library_tree_item_changed)
    win.lib_book_tree.currentItemChanged.connect(win.on_library_tree_current_changed)
    win.lib_book_tree.itemSelectionChanged.connect(win.on_library_selection_changed)
    win.lib_book_tree.itemDoubleClicked.connect(win.on_library_tree_double_clicked)

    thdr = win.lib_book_tree.header()
    thdr.setStretchLastSection(False)
    thdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
    thdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
    thdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
    thdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
    thdr.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
    thdr.setSectionResizeMode(5, QHeaderView.ResizeMode.Interactive)
    win.lib_book_tree.setColumnWidth(0, 240)
    win.lib_book_tree.setColumnWidth(5, 120)

    right_lay.addWidget(win.lib_book_tree, 1)

    win.lib_main_splitter.addWidget(right_panel)
    win.lib_main_splitter.setSizes([248, 512])
    local_card_lay.addWidget(win.lib_main_splitter, 1)

    # 3. Правый инспектор книги: обложка + трекер чтения + аннотация
    win.lib_tracker_bar = QWidget()
    tbar_lay = QVBoxLayout(win.lib_tracker_bar)
    tbar_lay.setContentsMargins(0, 0, 0, 0)
    tbar_lay.setSpacing(6)

    tr_row1 = QHBoxLayout()
    tr_row1.setContentsMargins(0, 0, 0, 0)
    tr_row1.setSpacing(6)
    lbl_tr_st = QLabel(tr("library.lbl_tracker_status"))
    lbl_tr_st.setObjectName("RowDesc")
    tr_row1.addWidget(lbl_tr_st)

    win.lib_tracker_status_combo = FormatComboBox()
    for label_key, val in (
        ("library.status_none", ""),
        ("library.status_want", "want"),
        ("library.status_reading", "reading"),
        ("library.status_read", "read"),
        ("library.status_dropped", "dropped"),
    ):
        win.lib_tracker_status_combo.addItem(tr(label_key), val)
    win.lib_tracker_status_combo.currentIndexChanged.connect(lambda _idx: win.on_library_card_status_changed())
    tr_row1.addWidget(win.lib_tracker_status_combo, 1)
    tbar_lay.addLayout(tr_row1)

    tr_row2 = QHBoxLayout()
    tr_row2.setContentsMargins(0, 0, 0, 0)
    tr_row2.setSpacing(6)
    win.lib_tracker_rating = StarRatingWidget()
    win.lib_tracker_rating.rating_changed.connect(win.on_library_card_rating_changed)
    tr_row2.addWidget(win.lib_tracker_rating)
    tr_row2.addStretch(1)

    win.btn_lib_tracker_shelves = BadgeButton(tr("library.btn_shelves"))
    win.btn_lib_tracker_shelves.setObjectName("SecondaryButton")
    win.btn_lib_tracker_shelves.setProperty("variant", "secondary")
    win.btn_lib_tracker_shelves.setCursor(Qt.CursorShape.PointingHandCursor)
    win.btn_lib_tracker_shelves.clicked.connect(win.on_library_card_shelves_clicked)
    tr_row2.addWidget(win.btn_lib_tracker_shelves)
    tbar_lay.addLayout(tr_row2)

    win.lib_tracker_note_edit = QLineEdit()
    win.lib_tracker_note_edit.setPlaceholderText(tr("library.ph_user_note"))
    win.lib_tracker_note_edit.setClearButtonEnabled(True)
    win.lib_tracker_note_edit.textEdited.connect(win.on_library_card_note_edited)
    win.lib_tracker_note_edit.editingFinished.connect(win.flush_library_card_note_save)
    tbar_lay.addWidget(win.lib_tracker_note_edit)

    win.lib_tracker_bar.setEnabled(False)

    win.lib_book_details = QTextBrowser()
    win.lib_book_details.setOpenLinks(False)
    win.lib_book_details.setReadOnly(True)
    win.lib_book_details.setFrameShape(QFrame.Shape.NoFrame)
    win.lib_book_details.anchorClicked.connect(win.on_library_detail_link_clicked)

    win.lib_book_cover = QLabel(tr("library.cover_placeholder"))

    win.lib_inspector_panel = LibraryInspectorPanel(
        win.lib_book_details,
        tracker_bar=win.lib_tracker_bar,
        cover_widget=win.lib_book_cover,
    )
    win.lib_details_frame = win.lib_inspector_panel
    local_card_lay.addWidget(win.lib_inspector_panel)

    layout.addWidget(local_card, 1)

    win.lib_source_stack.addWidget(local_page)
    win.lib_source_stack.addWidget(_build_online_library_view(win))
    win.lib_source_stack.addWidget(_build_empty_library_view(win))
    win.lib_source_stack.setCurrentIndex(LIB_SOURCE_VIEW_EMPTY)
