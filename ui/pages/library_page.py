"""Страница Библиотеки: выбор источника в шапке BannerCard и рабочие экраны (INPX + сетевые/папки)."""

from __future__ import annotations

from dataclasses import dataclass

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
from ui.pages.refs import LibraryPageRefs
from ui.svg_icons import SvgIconButton, SvgTextButton
from ui.theme import BadgeButton, FormatComboBox, PillSelector
from ui.widgets import (
    FormatBadgesStrip,
    create_source_header_card,
)

LIB_SOURCE_VIEW_LOCAL = 0
LIB_SOURCE_VIEW_ONLINE = 1
LIB_SOURCE_VIEW_EMPTY = 2
LIB_SOURCE_VIEW_SMART = 3


class StarRatingWidget(QWidget):
    """Компактный интерактивный виджет оценки 1–5 звёзд (повторный клик снимает оценку)."""

    rating_changed = pyqtSignal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rating: int | None = None
        self._buttons: list[QPushButton] = []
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

    def rating(self) -> int | None:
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
            st = btn.style()
            if st is not None:
                st.unpolish(btn)
                st.polish(btn)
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


@dataclass(slots=True)
class _OnlineLibraryViewParts:
    """Внутренний контейнер ссылок сетевой/папочной вьюхи библиотеки."""

    online_lib_source_combo: FormatComboBox
    online_lib_banner_add_btn: SvgIconButton
    online_lib_banner_io_btn: SvgIconButton
    online_lib_sync_btn: QPushButton
    online_lib_folder_btn: SvgIconButton
    online_lib_lan_opds_btn: SvgIconButton
    online_lib_edit_btn: SvgIconButton
    online_lib_delete_btn: SvgIconButton
    online_lib_status_lbl: QLabel
    online_lib_progress_bar: QProgressBar
    online_lib_cancel_btn: QPushButton
    online_lib_title_lbl: QLabel
    online_lib_search_edit: QLineEdit
    online_lib_status_filter: FormatComboBox
    online_lib_reading_filter: FormatComboBox
    online_lib_shelf_filter: FormatComboBox
    online_lib_download_all_btn: SvgIconButton
    online_lib_select_undownloaded_btn: SvgIconButton
    online_lib_export_html_btn: SvgIconButton
    online_lib_count_lbl: QLabel
    online_lib_action_bar: QFrame
    lbl_online_sel_count: QLabel
    online_lib_send_reader_btn: BadgeButton
    online_lib_add_conv_btn: BadgeButton
    online_lib_download_sel_btn: BadgeButton
    online_lib_delete_books_btn: BadgeButton
    online_lib_clear_checks_btn: BadgeButton
    online_lib_tree: QTreeWidget
    online_lib_tree_style: ItemViewCheckboxProxyStyle
    online_lib_tracker_bar: QWidget
    online_lib_tracker_status_combo: FormatComboBox
    online_lib_tracker_rating: StarRatingWidget
    online_lib_tracker_shelves_btn: BadgeButton
    online_lib_tracker_note_edit: QLineEdit
    online_lib_book_details: QTextBrowser
    online_lib_formats_strip: FormatBadgesStrip
    online_lib_book_cover: QLabel
    online_lib_inspector_panel: LibraryInspectorPanel
    online_lib_details_frame: LibraryInspectorPanel


def _create_banner_source_bar(win) -> tuple[QWidget, FormatComboBox, SvgIconButton, SvgIconButton]:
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
    bar_lay.addWidget(combo)

    add_btn = SvgIconButton("plus", icon_size=14)
    add_btn.setObjectName("MicroIconButton")
    add_btn.setFixedSize(26, 24)
    add_btn.setToolTip(tr("online_lib.btn_add_source"))
    add_btn.clicked.connect(win._add_online_library_source)
    bar_lay.addWidget(add_btn)

    io_btn = SvgIconButton("more_horizontal", icon_size=14)
    io_btn.setObjectName("MicroIconButton")
    io_btn.setFixedSize(26, 24)
    io_btn.setToolTip(tr("online_lib.tip_io_menu"))
    io_btn.clicked.connect(lambda _chk=False, b=io_btn: win._show_library_rail_io_menu(anchor_btn=b))
    bar_lay.addWidget(io_btn)

    bar_lay.addStretch(1)
    return bar, combo, add_btn, io_btn


_ALPHA_ROW_RU = list("АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ")
_ALPHA_ROW_EN = ["*", "#"] + list("ABCDEFGHIJKLMNOPQRSTUVWXYZ")


def _build_online_library_view(win) -> tuple[QWidget, _OnlineLibraryViewParts]:
    online_page = QWidget()
    online_lay = QVBoxLayout(online_page)
    online_lay.setContentsMargins(0, 0, 0, 0)
    online_lay.setSpacing(12)

    # 1. Унифицированная 2-строчная шапка источника в стиле BannerCard Конвертера
    (
        online_source_bar,
        online_lib_source_combo,
        online_lib_banner_add_btn,
        online_lib_banner_io_btn,
    ) = _create_banner_source_bar(win)

    online_lib_sync_btn = QPushButton(tr("online_lib.btn_sync"))
    online_lib_sync_btn.setObjectName("AccentButton")
    online_lib_sync_btn.setProperty("variant", "primary")
    online_lib_sync_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    online_lib_sync_btn.clicked.connect(win._sync_active_online_source)

    online_lib_folder_btn = SvgIconButton("folder", icon_size=14)
    online_lib_folder_btn.setObjectName("MicroIconButton")
    online_lib_folder_btn.setFixedSize(26, 24)
    online_lib_folder_btn.setToolTip(tr("online_lib.btn_open_folder"))
    online_lib_folder_btn.clicked.connect(win._open_active_online_folder)

    online_lib_lan_opds_btn = SvgIconButton("wifi", icon_size=14)
    online_lib_lan_opds_btn.setObjectName("MicroIconButton")
    online_lib_lan_opds_btn.setProperty("icon_only", True)
    online_lib_lan_opds_btn.setFixedSize(26, 24)
    online_lib_lan_opds_btn.setToolTip(tr("library.btn_lan_opds_tip"))
    online_lib_lan_opds_btn.clicked.connect(lambda: win.open_lan_server_dialog(initial_mode="opds"))

    online_lib_edit_btn = SvgIconButton("gear", icon_size=14)
    online_lib_edit_btn.setObjectName("MicroIconButton")
    online_lib_edit_btn.setFixedSize(26, 24)
    online_lib_edit_btn.setToolTip(tr("online_lib.btn_edit"))
    online_lib_edit_btn.clicked.connect(win._edit_active_online_source)

    online_lib_delete_btn = SvgIconButton("trash", icon_size=14)
    online_lib_delete_btn.setObjectName("DangerBtn")
    online_lib_delete_btn.setProperty("icon_only", True)
    online_lib_delete_btn.setFixedSize(26, 24)
    online_lib_delete_btn.setToolTip(tr("online_lib.btn_delete"))
    online_lib_delete_btn.clicked.connect(win._delete_active_online_source)

    online_lib_status_lbl = QLabel(tr("online_lib.status_not_synced"))
    online_lib_status_lbl.setObjectName("RowDesc")
    online_lib_status_lbl.setWordWrap(True)

    online_lib_progress_bar = QProgressBar()
    online_lib_progress_bar.setFixedWidth(180)
    online_lib_progress_bar.setTextVisible(False)
    online_lib_progress_bar.setVisible(False)

    online_lib_cancel_btn = QPushButton(tr("common.cancel"))
    online_lib_cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    online_lib_cancel_btn.setVisible(False)
    online_lib_cancel_btn.clicked.connect(win._cancel_online_library_task)

    hdr_card, _hdr_lay = create_source_header_card(
        online_source_bar,
        online_lib_status_lbl,
        right_widgets=[
            online_lib_sync_btn,
            online_lib_folder_btn,
            online_lib_lan_opds_btn,
            online_lib_edit_btn,
            online_lib_delete_btn,
        ],
        progress_widget=online_lib_progress_bar,
        status_trailing_widgets=[online_lib_cancel_btn],
        margins=(14, 10, 14, 10),
        object_name="BannerCard",
    )
    # Скрытая метка заголовка сохраняется для обратной совместимости с тестами и контроллером
    online_lib_title_lbl = QLabel("", hdr_card)
    online_lib_title_lbl.setObjectName("RowTitle")
    online_lib_title_lbl.setVisible(False)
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

    online_lib_search_edit = QLineEdit()
    online_lib_search_edit.setMinimumWidth(180)
    online_lib_search_edit.setPlaceholderText(tr("online_lib.ph_search"))
    online_lib_search_edit.setClearButtonEnabled(True)
    online_lib_search_edit.textChanged.connect(lambda _t: win._schedule_online_books_search_refresh())
    if isinstance(win, QObject):
        online_lib_search_edit.installEventFilter(win)
    flt_row.addWidget(online_lib_search_edit, 1)

    online_lib_status_filter = FormatComboBox()
    online_lib_status_filter.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
    for label_key, val in (
        ("online_lib.filter_all", "all"),
        ("online_lib.filter_downloaded", "downloaded"),
        ("online_lib.filter_cloud", "cloud"),
        ("online_lib.filter_drm", "drm"),
        ("online_lib.filter_on_reader", "on_reader"),
    ):
        online_lib_status_filter.addItem(tr(label_key), val)
    online_lib_status_filter.currentIndexChanged.connect(lambda _idx: win._refresh_online_books_view())
    flt_row.addWidget(online_lib_status_filter)

    online_lib_reading_filter = FormatComboBox()
    online_lib_reading_filter.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
    for label_key, val in (
        ("library.filter_status_all", "all"),
        ("library.filter_status_unread", "unread"),
        ("library.filter_status_want", "want"),
        ("library.filter_status_reading", "reading"),
        ("library.filter_status_read", "read"),
        ("library.filter_status_dropped", "dropped"),
    ):
        online_lib_reading_filter.addItem(tr(label_key), val)
    online_lib_reading_filter.currentIndexChanged.connect(lambda _idx: win._refresh_online_books_view())
    flt_row.addWidget(online_lib_reading_filter)

    online_lib_shelf_filter = FormatComboBox()
    online_lib_shelf_filter.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
    online_lib_shelf_filter.setMaximumWidth(180)
    online_lib_shelf_filter.addItem(tr("library.filter_shelf_all"), None)
    online_lib_shelf_filter.currentIndexChanged.connect(lambda _idx: win._refresh_online_books_view())
    online_lib_shelf_filter.setVisible(False)
    flt_row.addWidget(online_lib_shelf_filter)

    online_lib_download_all_btn = SvgIconButton("download_all", icon_size=14)
    online_lib_download_all_btn.setObjectName("MicroIconButton")
    online_lib_download_all_btn.setFixedSize(26, 24)
    online_lib_download_all_btn.setToolTip(tr("online_lib.tip_download_all"))
    online_lib_download_all_btn.clicked.connect(win._download_all_online_books)
    flt_row.addWidget(online_lib_download_all_btn)

    online_lib_select_undownloaded_btn = SvgIconButton("select_undownloaded", icon_size=14)
    online_lib_select_undownloaded_btn.setObjectName("MicroIconButton")
    online_lib_select_undownloaded_btn.setFixedSize(26, 24)
    online_lib_select_undownloaded_btn.setToolTip(tr("online_lib.tip_select_undownloaded"))
    online_lib_select_undownloaded_btn.setEnabled(False)
    online_lib_select_undownloaded_btn.clicked.connect(win._select_all_undownloaded_online_books)
    flt_row.addWidget(online_lib_select_undownloaded_btn)

    online_lib_export_html_btn = SvgIconButton("export_html", icon_size=14)
    online_lib_export_html_btn.setObjectName("MicroIconButton")
    online_lib_export_html_btn.setFixedSize(26, 24)
    online_lib_export_html_btn.setToolTip(tr("online_lib.tip_export_html"))
    online_lib_export_html_btn.setEnabled(False)
    online_lib_export_html_btn.clicked.connect(win._export_undownloaded_online_books_html)
    flt_row.addWidget(online_lib_export_html_btn)

    online_lib_count_lbl = QLabel("")
    online_lib_count_lbl.setObjectName("RowDesc")
    online_lib_count_lbl.setProperty("mono", True)
    online_lib_count_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    flt_row.addWidget(online_lib_count_lbl)

    online_main_lay.addLayout(flt_row)

    # 2b. Контекстная панель выделения SelectionBar (показывается только при выборе ≥ 1 книги)
    online_lib_action_bar = QFrame()
    online_lib_action_bar.setObjectName("SelectionBar")
    online_lib_action_bar.setVisible(False)
    online_sel_lay = QHBoxLayout(online_lib_action_bar)
    online_sel_lay.setContentsMargins(12, 6, 12, 6)
    online_sel_lay.setSpacing(8)

    lbl_online_sel_count = QLabel(tr("converter.sel_count", count=0))
    lbl_online_sel_count.setObjectName("RowDesc")
    online_sel_lay.addWidget(lbl_online_sel_count)

    online_lib_send_reader_btn = BadgeButton(tr("library.btn_send_to_reader_empty"))
    online_lib_send_reader_btn.setObjectName("AccentButton")
    online_lib_send_reader_btn.setProperty("variant", "primary")
    online_lib_send_reader_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    online_lib_send_reader_btn.setToolTip(tr("library.btn_send_to_reader_tip"))
    online_lib_send_reader_btn.setEnabled(False)
    online_lib_send_reader_btn.clicked.connect(win._send_online_books_to_reader)
    online_sel_lay.addWidget(online_lib_send_reader_btn)

    online_lib_add_conv_btn = BadgeButton(tr("library.btn_add_to_converter_empty"))
    online_lib_add_conv_btn.setObjectName("SecondaryButton")
    online_lib_add_conv_btn.setProperty("variant", "secondary")
    online_lib_add_conv_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    online_lib_add_conv_btn.setToolTip(tr("library.btn_add_to_converter_tip"))
    online_lib_add_conv_btn.setEnabled(False)
    online_lib_add_conv_btn.clicked.connect(win._add_online_books_to_converter)
    online_sel_lay.addWidget(online_lib_add_conv_btn)

    online_lib_download_sel_btn = BadgeButton(tr("online_lib.btn_download_sel"))
    online_lib_download_sel_btn.setObjectName("SecondaryButton")
    online_lib_download_sel_btn.setProperty("variant", "secondary")
    online_lib_download_sel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    online_lib_download_sel_btn.setToolTip(tr("online_lib.tip_download_sel"))
    online_lib_download_sel_btn.setEnabled(False)
    online_lib_download_sel_btn.clicked.connect(win._download_selected_online_books)
    online_sel_lay.addWidget(online_lib_download_sel_btn)

    online_lib_delete_books_btn = BadgeButton(tr("online_lib.btn_delete_books"))
    online_lib_delete_books_btn.setObjectName("DangerBtn")
    online_lib_delete_books_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    online_lib_delete_books_btn.setToolTip(tr("online_lib.tip_delete_books"))
    online_lib_delete_books_btn.setVisible(False)
    online_lib_delete_books_btn.setEnabled(False)
    online_lib_delete_books_btn.clicked.connect(win._delete_selected_online_local_books)
    online_sel_lay.addWidget(online_lib_delete_books_btn)

    online_sel_lay.addStretch(1)

    online_lib_clear_checks_btn = BadgeButton(tr("library.btn_clear_checks"))
    online_lib_clear_checks_btn.setObjectName("SecondaryButton")
    online_lib_clear_checks_btn.setProperty("variant", "secondary")
    online_lib_clear_checks_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    online_lib_clear_checks_btn.setVisible(False)
    online_lib_clear_checks_btn.clicked.connect(win._clear_online_checked_books)
    online_sel_lay.addWidget(online_lib_clear_checks_btn)

    online_main_lay.addWidget(online_lib_action_bar)

    # 2c. Таблица книг на всю высоту рабочей области
    online_lib_tree = QTreeWidget()
    online_lib_tree_style = ItemViewCheckboxProxyStyle("Fusion")
    online_lib_tree_style.setParent(online_lib_tree)
    online_lib_tree.setStyle(online_lib_tree_style)
    online_lib_tree.setColumnCount(4)
    online_lib_tree.setHeaderLabels(tr("online_lib.tree_columns"))
    online_lib_tree.setRootIsDecorated(False)
    online_lib_tree.setAlternatingRowColors(False)
    online_lib_tree.setUniformRowHeights(True)
    online_lib_tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
    online_lib_tree.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    online_lib_tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    online_lib_tree.customContextMenuRequested.connect(win._show_online_tree_context_menu)
    online_lib_tree.itemChanged.connect(win._on_online_book_item_changed)
    online_lib_tree.currentItemChanged.connect(win._on_online_book_current_changed)
    online_lib_tree.itemSelectionChanged.connect(win._update_online_selection_buttons)

    ohdr = online_lib_tree.header()
    if ohdr is not None:
        ohdr.setStretchLastSection(False)
        ohdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        ohdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        ohdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        ohdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
    online_lib_tree.setColumnWidth(1, 165)
    online_lib_tree.setColumnWidth(2, 155)
    online_main_lay.addWidget(online_lib_tree, 1)

    online_card_lay.addWidget(online_main, 1)

    # 3. Правый инспектор книги: обложка + трекер чтения + аннотация
    online_lib_tracker_bar = QWidget()
    otbar_lay = QVBoxLayout(online_lib_tracker_bar)
    otbar_lay.setContentsMargins(0, 0, 0, 0)
    otbar_lay.setSpacing(6)

    otr_row1 = QHBoxLayout()
    otr_row1.setContentsMargins(0, 0, 0, 0)
    otr_row1.setSpacing(6)
    lbl_otr_st = QLabel(tr("library.lbl_tracker_status"))
    lbl_otr_st.setObjectName("RowDesc")
    otr_row1.addWidget(lbl_otr_st)

    online_lib_tracker_status_combo = FormatComboBox()
    for label_key, val in (
        ("library.status_none", ""),
        ("library.status_want", "want"),
        ("library.status_reading", "reading"),
        ("library.status_read", "read"),
        ("library.status_dropped", "dropped"),
    ):
        online_lib_tracker_status_combo.addItem(tr(label_key), val)
    online_lib_tracker_status_combo.currentIndexChanged.connect(lambda _idx: win._on_online_card_status_changed())
    otr_row1.addWidget(online_lib_tracker_status_combo, 1)
    otbar_lay.addLayout(otr_row1)

    otr_row2 = QHBoxLayout()
    otr_row2.setContentsMargins(0, 0, 0, 0)
    otr_row2.setSpacing(6)
    online_lib_tracker_rating = StarRatingWidget()
    online_lib_tracker_rating.rating_changed.connect(win._on_online_card_rating_changed)
    otr_row2.addWidget(online_lib_tracker_rating)
    otr_row2.addStretch(1)

    online_lib_tracker_shelves_btn = BadgeButton(tr("library.btn_shelves"))
    online_lib_tracker_shelves_btn.setObjectName("SecondaryButton")
    online_lib_tracker_shelves_btn.setProperty("variant", "secondary")
    online_lib_tracker_shelves_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    online_lib_tracker_shelves_btn.clicked.connect(win._on_online_card_shelves_clicked)
    otr_row2.addWidget(online_lib_tracker_shelves_btn)
    otbar_lay.addLayout(otr_row2)

    online_lib_tracker_note_edit = QLineEdit()
    online_lib_tracker_note_edit.setPlaceholderText(tr("library.ph_user_note"))
    online_lib_tracker_note_edit.setClearButtonEnabled(True)
    online_lib_tracker_note_edit.textEdited.connect(win._on_online_card_note_edited)
    online_lib_tracker_note_edit.editingFinished.connect(win._flush_online_card_note_save)
    otbar_lay.addWidget(online_lib_tracker_note_edit)

    online_lib_tracker_bar.setEnabled(False)

    online_lib_book_details = QTextBrowser()
    online_lib_book_details.setOpenLinks(False)
    online_lib_book_details.setReadOnly(True)
    online_lib_book_details.setFrameShape(QFrame.Shape.NoFrame)

    online_lib_formats_strip = FormatBadgesStrip()
    online_lib_book_cover = QLabel(tr("library.cover_placeholder"))

    online_lib_inspector_panel = LibraryInspectorPanel(
        online_lib_book_details,
        tracker_bar=online_lib_tracker_bar,
        cover_widget=online_lib_book_cover,
        formats_widget=online_lib_formats_strip,
    )
    online_lib_details_frame = online_lib_inspector_panel
    online_card_lay.addWidget(online_lib_inspector_panel)

    online_lay.addWidget(online_card, 1)
    parts = _OnlineLibraryViewParts(
        online_lib_source_combo=online_lib_source_combo,
        online_lib_banner_add_btn=online_lib_banner_add_btn,
        online_lib_banner_io_btn=online_lib_banner_io_btn,
        online_lib_sync_btn=online_lib_sync_btn,
        online_lib_folder_btn=online_lib_folder_btn,
        online_lib_lan_opds_btn=online_lib_lan_opds_btn,
        online_lib_edit_btn=online_lib_edit_btn,
        online_lib_delete_btn=online_lib_delete_btn,
        online_lib_status_lbl=online_lib_status_lbl,
        online_lib_progress_bar=online_lib_progress_bar,
        online_lib_cancel_btn=online_lib_cancel_btn,
        online_lib_title_lbl=online_lib_title_lbl,
        online_lib_search_edit=online_lib_search_edit,
        online_lib_status_filter=online_lib_status_filter,
        online_lib_reading_filter=online_lib_reading_filter,
        online_lib_shelf_filter=online_lib_shelf_filter,
        online_lib_download_all_btn=online_lib_download_all_btn,
        online_lib_select_undownloaded_btn=online_lib_select_undownloaded_btn,
        online_lib_export_html_btn=online_lib_export_html_btn,
        online_lib_count_lbl=online_lib_count_lbl,
        online_lib_action_bar=online_lib_action_bar,
        lbl_online_sel_count=lbl_online_sel_count,
        online_lib_send_reader_btn=online_lib_send_reader_btn,
        online_lib_add_conv_btn=online_lib_add_conv_btn,
        online_lib_download_sel_btn=online_lib_download_sel_btn,
        online_lib_delete_books_btn=online_lib_delete_books_btn,
        online_lib_clear_checks_btn=online_lib_clear_checks_btn,
        online_lib_tree=online_lib_tree,
        online_lib_tree_style=online_lib_tree_style,
        online_lib_tracker_bar=online_lib_tracker_bar,
        online_lib_tracker_status_combo=online_lib_tracker_status_combo,
        online_lib_tracker_rating=online_lib_tracker_rating,
        online_lib_tracker_shelves_btn=online_lib_tracker_shelves_btn,
        online_lib_tracker_note_edit=online_lib_tracker_note_edit,
        online_lib_book_details=online_lib_book_details,
        online_lib_formats_strip=online_lib_formats_strip,
        online_lib_book_cover=online_lib_book_cover,
        online_lib_inspector_panel=online_lib_inspector_panel,
        online_lib_details_frame=online_lib_details_frame,
    )
    return online_page, parts


def _build_empty_library_view(win) -> tuple[QWidget, QPushButton, QPushButton]:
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

    lib_empty_add_btn = QPushButton(tr("online_lib.btn_add_source"))
    lib_empty_add_btn.setObjectName("AccentButton")
    lib_empty_add_btn.setProperty("variant", "primary")
    lib_empty_add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    lib_empty_add_btn.clicked.connect(win._add_online_library_source)
    btn_row.addWidget(lib_empty_add_btn)

    lib_empty_import_btn = QPushButton(tr("online_lib.btn_import_config"))
    lib_empty_import_btn.setObjectName("SecondaryButton")
    lib_empty_import_btn.setProperty("variant", "secondary")
    lib_empty_import_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    lib_empty_import_btn.clicked.connect(win._import_libraries_config_clicked)
    btn_row.addWidget(lib_empty_import_btn)

    btn_row.addStretch(1)
    card_lay.addLayout(btn_row)

    center_row = QHBoxLayout()
    center_row.addStretch(1)
    center_row.addWidget(card)
    center_row.addStretch(1)
    outer.addLayout(center_row)
    outer.addStretch(1)
    return empty_page, lib_empty_add_btn, lib_empty_import_btn


@dataclass(slots=True)
class _SmartShelfViewParts:
    smart_shelf_source_combo: FormatComboBox
    smart_shelf_banner_add_btn: SvgIconButton
    smart_shelf_banner_io_btn: SvgIconButton
    smart_shelf_refresh_btn: QPushButton
    smart_shelf_edit_btn: SvgIconButton
    smart_shelf_manage_btn: SvgIconButton
    smart_shelf_status_lbl: QLabel
    smart_shelf_search_edit: QLineEdit
    smart_shelf_count_lbl: QLabel
    smart_shelf_action_bar: QFrame
    lbl_smart_sel_count: QLabel
    smart_shelf_send_reader_btn: BadgeButton
    smart_shelf_add_conv_btn: BadgeButton
    smart_shelf_clear_checks_btn: BadgeButton
    smart_shelf_tree: QTreeWidget
    smart_shelf_tree_style: ItemViewCheckboxProxyStyle


def _build_smart_shelf_view(win) -> tuple[QWidget, _SmartShelfViewParts]:
    """Создаёт представление динамической «Умной полки» (Smart Shelf)."""
    smart_page = QWidget()
    root_lay = QVBoxLayout(smart_page)
    root_lay.setContentsMargins(0, 0, 0, 0)
    root_lay.setSpacing(12)

    source_bar, source_combo, banner_add_btn, banner_io_btn = _create_banner_source_bar(win)

    status_lbl = QLabel("")
    status_lbl.setObjectName("RowDesc")
    status_lbl.setWordWrap(True)

    refresh_btn = QPushButton(tr("smart_shelves.btn_refresh"))
    refresh_btn.setObjectName("SecondaryButton")
    refresh_btn.setProperty("variant", "secondary")
    refresh_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    refresh_btn.setToolTip(tr("smart_shelves.tip_refresh"))
    refresh_btn.clicked.connect(
        lambda _checked=False: (
            win._refresh_smart_shelf_view(preserve_checks=True)
            if hasattr(win, "_refresh_smart_shelf_view")
            else None
        )
    )

    edit_btn = SvgIconButton("sliders", icon_size=15)
    edit_btn.setObjectName("SecondaryButton")
    edit_btn.setProperty("variant", "secondary")
    edit_btn.setFixedSize(32, 30)
    edit_btn.setToolTip(tr("smart_shelves.tip_edit_rules"))
    if hasattr(win, "_edit_active_smart_shelf_clicked"):
        edit_btn.clicked.connect(win._edit_active_smart_shelf_clicked)

    manage_btn = SvgIconButton("sparkles", icon_size=15)
    manage_btn.setObjectName("SecondaryButton")
    manage_btn.setProperty("variant", "secondary")
    manage_btn.setFixedSize(32, 30)
    manage_btn.setToolTip(tr("smart_shelves.tip_manage"))
    if hasattr(win, "open_manage_smart_shelves_dialog"):
        manage_btn.clicked.connect(win.open_manage_smart_shelves_dialog)

    hdr_card, _hdr_lay = create_source_header_card(
        source_bar,
        status_lbl,
        right_widgets=[refresh_btn, edit_btn, manage_btn],
        margins=(14, 10, 14, 10),
        object_name="BannerCard",
    )
    root_lay.addWidget(hdr_card)

    card = QFrame()
    card.setObjectName("SectionCard")
    card_lay = QVBoxLayout(card)
    card_lay.setContentsMargins(12, 12, 12, 12)
    card_lay.setSpacing(10)

    filter_row = QHBoxLayout()
    filter_row.setContentsMargins(0, 0, 0, 0)
    filter_row.setSpacing(8)

    search_edit = QLineEdit()
    search_edit.setPlaceholderText(tr("smart_shelves.ph_search"))
    search_edit.setClearButtonEnabled(True)
    if hasattr(win, "_on_smart_shelf_search_changed"):
        search_edit.textChanged.connect(win._on_smart_shelf_search_changed)
    filter_row.addWidget(search_edit, 1)

    count_lbl = QLabel("0")
    count_lbl.setObjectName("RowDesc")
    filter_row.addWidget(count_lbl)
    card_lay.addLayout(filter_row)

    action_bar = QFrame()
    action_bar.setObjectName("SelectionBar")
    action_bar.setVisible(False)
    ab_lay = QHBoxLayout(action_bar)
    ab_lay.setContentsMargins(10, 6, 10, 6)
    ab_lay.setSpacing(8)

    lbl_sel_count = QLabel(tr("library.selected_count", count=0))
    lbl_sel_count.setObjectName("RowTitle")
    ab_lay.addWidget(lbl_sel_count)
    ab_lay.addStretch(1)

    send_reader_btn = BadgeButton(tr("library.btn_send_to_reader"))
    send_reader_btn.setObjectName("BadgePrimary")
    send_reader_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    if hasattr(win, "_send_smart_shelf_books_to_reader"):
        send_reader_btn.clicked.connect(win._send_smart_shelf_books_to_reader)
    ab_lay.addWidget(send_reader_btn)

    add_conv_btn = BadgeButton(tr("library.btn_add_to_converter"))
    add_conv_btn.setObjectName("BadgePrimary")
    add_conv_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    if hasattr(win, "_add_smart_shelf_books_to_converter"):
        add_conv_btn.clicked.connect(win._add_smart_shelf_books_to_converter)
    ab_lay.addWidget(add_conv_btn)

    clear_checks_btn = BadgeButton(tr("library.btn_clear_checks"))
    clear_checks_btn.setObjectName("BadgeSecondary")
    clear_checks_btn.setCursor(Qt.CursorShape.PointingHandCursor)
    if hasattr(win, "_clear_smart_shelf_checks"):
        clear_checks_btn.clicked.connect(win._clear_smart_shelf_checks)
    ab_lay.addWidget(clear_checks_btn)
    card_lay.addWidget(action_bar)

    tree = QTreeWidget()
    tree.setObjectName("SmartShelfTree")
    tree.setRootIsDecorated(False)
    tree.setAlternatingRowColors(True)
    tree.setUniformRowHeights(True)
    tree.setSortingEnabled(False)
    tree.setColumnCount(5)
    cols = tr("smart_shelves.tree_columns")
    if isinstance(cols, list) and len(cols) == 5:
        tree.setHeaderLabels([str(c) for c in cols])
    tree_style = ItemViewCheckboxProxyStyle("Fusion")
    tree.setStyle(tree_style)
    hdr = tree.header()
    if hdr is not None:
        hdr.setStretchLastSection(False)
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        hdr.resizeSection(1, 180)
        hdr.resizeSection(2, 160)
    if hasattr(win, "_on_smart_shelf_item_changed"):
        tree.itemChanged.connect(win._on_smart_shelf_item_changed)
    card_lay.addWidget(tree, 1)

    root_lay.addWidget(card, 1)

    parts = _SmartShelfViewParts(
        smart_shelf_source_combo=source_combo,
        smart_shelf_banner_add_btn=banner_add_btn,
        smart_shelf_banner_io_btn=banner_io_btn,
        smart_shelf_refresh_btn=refresh_btn,
        smart_shelf_edit_btn=edit_btn,
        smart_shelf_manage_btn=manage_btn,
        smart_shelf_status_lbl=status_lbl,
        smart_shelf_search_edit=search_edit,
        smart_shelf_count_lbl=count_lbl,
        smart_shelf_action_bar=action_bar,
        lbl_smart_sel_count=lbl_sel_count,
        smart_shelf_send_reader_btn=send_reader_btn,
        smart_shelf_add_conv_btn=add_conv_btn,
        smart_shelf_clear_checks_btn=clear_checks_btn,
        smart_shelf_tree=tree,
        smart_shelf_tree_style=tree_style,
    )
    return smart_page, parts


def _build_library_source_rail(
    win,
) -> tuple[QFrame, QLabel, SvgIconButton, QVBoxLayout, SvgTextButton, SvgTextButton]:
    """Создаёт сворачиваемое левое меню источников (INPX / FLibrary 7z / Папки / Сетевые библиотеки)."""
    lib_source_rail = QFrame()
    lib_source_rail.setObjectName("LibrarySourceRail")
    lib_source_rail.setFixedWidth(192)
    rail_lay = QVBoxLayout(lib_source_rail)
    rail_lay.setContentsMargins(6, 8, 6, 8)
    rail_lay.setSpacing(6)

    rail_hdr = QHBoxLayout()
    rail_hdr.setContentsMargins(2, 0, 2, 0)
    rail_hdr.setSpacing(4)

    lib_rail_title_lbl = QLabel(tr("online_lib.rail_header"))
    lib_rail_title_lbl.setObjectName("SectionHeader")
    rail_hdr.addWidget(lib_rail_title_lbl, 1)

    lib_rail_toggle_btn = SvgIconButton("sidebar_collapse", icon_size=15)
    lib_rail_toggle_btn.setObjectName("SourceRailToggleBtn")
    lib_rail_toggle_btn.setToolTip(tr("online_lib.tip_collapse_rail"))
    lib_rail_toggle_btn.clicked.connect(win._toggle_library_source_rail)
    rail_hdr.addWidget(lib_rail_toggle_btn)
    rail_lay.addLayout(rail_hdr)

    lib_rail_sources_layout = QVBoxLayout()
    lib_rail_sources_layout.setContentsMargins(0, 0, 0, 0)
    lib_rail_sources_layout.setSpacing(4)

    rail_lay.addLayout(lib_rail_sources_layout)
    rail_lay.addStretch(1)

    lib_rail_add_btn = SvgTextButton("plus", tr("online_lib.btn_add_source"), icon_size=15)
    lib_rail_add_btn.setObjectName("SourceRailAddBtn")
    lib_rail_add_btn.setToolTip(tr("online_lib.btn_add_source"))
    lib_rail_add_btn.clicked.connect(win._add_online_library_source)
    rail_lay.addWidget(lib_rail_add_btn)

    lib_rail_io_btn = SvgTextButton("gear", tr("online_lib.btn_io_menu"), icon_size=15)
    lib_rail_io_btn.setObjectName("SourceRailAddBtn")
    lib_rail_io_btn.setToolTip(tr("online_lib.tip_io_menu"))
    lib_rail_io_btn.clicked.connect(win._show_library_rail_io_menu)
    rail_lay.addWidget(lib_rail_io_btn)

    # Скрываем боковую колонку источников по умолчанию (Вариант A: выбор перенесён в BannerCard)
    lib_source_rail.setVisible(False)
    return (
        lib_source_rail,
        lib_rail_title_lbl,
        lib_rail_toggle_btn,
        lib_rail_sources_layout,
        lib_rail_add_btn,
        lib_rail_io_btn,
    )


def _build_local_library_banner(
    win,
) -> tuple[
    QFrame,
    FormatComboBox,
    SvgIconButton,
    SvgIconButton,
    QPushButton,
    SvgIconButton,
    SvgIconButton,
    SvgIconButton,
    QLabel,
    QLabel,
    QLineEdit,
]:
    """Создаёт 2-строчную шапку источника INPX в стиле BannerCard Конвертера."""
    (
        local_source_bar,
        lib_source_combo,
        lib_banner_add_btn,
        lib_banner_io_btn,
    ) = _create_banner_source_bar(win)

    btn_lib_reindex = QPushButton(tr("library.btn_reindex"))
    btn_lib_reindex.setObjectName("AccentButton")
    btn_lib_reindex.setProperty("variant", "primary")
    btn_lib_reindex.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_lib_reindex.clicked.connect(win.reindex_library_clicked)

    btn_lib_lan_opds = SvgIconButton("wifi", icon_size=14)
    btn_lib_lan_opds.setObjectName("MicroIconButton")
    btn_lib_lan_opds.setProperty("icon_only", True)
    btn_lib_lan_opds.setFixedSize(26, 24)
    btn_lib_lan_opds.setToolTip(tr("library.btn_lan_opds_tip"))
    btn_lib_lan_opds.clicked.connect(lambda: win.open_lan_server_dialog(initial_mode="opds"))

    btn_lib_edit_inpx = SvgIconButton("gear", icon_size=14)
    btn_lib_edit_inpx.setObjectName("MicroIconButton")
    btn_lib_edit_inpx.setFixedSize(26, 24)
    btn_lib_edit_inpx.setToolTip(tr("online_lib.btn_edit"))
    btn_lib_edit_inpx.clicked.connect(win._edit_active_inpx_source)

    btn_lib_delete_inpx = SvgIconButton("trash", icon_size=14)
    btn_lib_delete_inpx.setObjectName("DangerBtn")
    btn_lib_delete_inpx.setProperty("icon_only", True)
    btn_lib_delete_inpx.setFixedSize(26, 24)
    btn_lib_delete_inpx.setToolTip(tr("online_lib.btn_delete"))
    btn_lib_delete_inpx.clicked.connect(win._delete_active_inpx_source)

    lbl_lib_status = QLabel(tr("library.status_not_configured"))
    lbl_lib_status.setObjectName("RowDesc")
    lbl_lib_status.setWordWrap(True)

    conn_frame, _conn_lay = create_source_header_card(
        local_source_bar,
        lbl_lib_status,
        right_widgets=[
            btn_lib_reindex,
            btn_lib_lan_opds,
            btn_lib_edit_inpx,
            btn_lib_delete_inpx,
        ],
        margins=(14, 10, 14, 10),
        object_name="BannerCard",
    )
    # Скрытые виджеты заголовка и пути сохраняются для обратной совместимости с контроллером и тестами
    lbl_lib_source_title = QLabel(tr("online_lib.source_local"), conn_frame)
    lbl_lib_source_title.setObjectName("RowTitle")
    lbl_lib_source_title.setVisible(False)
    lib_inpx_path_edit = QLineEdit(str(win.app_settings.get("library_inpx_path", "")), conn_frame)
    lib_inpx_path_edit.setReadOnly(True)
    lib_inpx_path_edit.setProperty("mono", True)
    lib_inpx_path_edit.setPlaceholderText(tr("library.ph_inpx_path"))
    lib_inpx_path_edit.setVisible(False)
    return (
        conn_frame,
        lib_source_combo,
        lib_banner_add_btn,
        lib_banner_io_btn,
        btn_lib_reindex,
        btn_lib_lan_opds,
        btn_lib_edit_inpx,
        btn_lib_delete_inpx,
        lbl_lib_status,
        lbl_lib_source_title,
        lib_inpx_path_edit,
    )


def _build_local_library_left_pane(
    win,
) -> tuple[
    QWidget,
    PillSelector,
    QStackedWidget,
    QLineEdit,
    QListWidget,
    QLineEdit,
    QLineEdit,
    QLineEdit,
    QLineEdit,
    QPushButton,
    QPushButton,
    QLabel,
]:
    """Создаёт левую панель каталога INPX: Авторы / Серии / Жанры / Сборники / Поиск."""
    left_panel = QWidget()
    left_panel.setMinimumWidth(242)
    left_lay = QVBoxLayout(left_panel)
    left_lay.setContentsMargins(0, 0, 4, 0)
    left_lay.setSpacing(8)

    lib_mode_selector = PillSelector(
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
    lib_mode_selector.set_option_visible("compilations", False)
    left_lay.addWidget(lib_mode_selector)

    lib_left_stack = QStackedWidget()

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

    lib_left_filter_edit = QLineEdit()
    lib_left_filter_edit.setPlaceholderText(tr("library.ph_filter"))
    lib_left_filter_edit.setClearButtonEnabled(True)
    lib_left_filter_edit.textChanged.connect(win.on_library_left_filter_changed)
    if isinstance(win, QObject):
        lib_left_filter_edit.installEventFilter(win)
    flt_row.addWidget(lib_left_filter_edit, 1)
    browse_lay.addLayout(flt_row)

    lib_entity_list = QListWidget()
    lib_entity_list.setUniformItemSizes(True)
    lib_entity_list.setAlternatingRowColors(False)
    lib_entity_list.currentItemChanged.connect(win.on_library_entity_selected)
    browse_lay.addWidget(lib_entity_list, 1)

    lib_left_stack.addWidget(browse_page)

    # Страница 1: Многополевой поиск (вкладка «Поиск»)
    search_page = QWidget()
    search_lay = QVBoxLayout(search_page)
    search_lay.setContentsMargins(2, 4, 2, 0)
    search_lay.setSpacing(8)

    def _add_search_field(label_key: str, placeholder_key: str) -> QLineEdit:
        lbl = QLabel(tr(label_key))
        lbl.setObjectName("RowDesc")
        search_lay.addWidget(lbl)
        ed = QLineEdit()
        ed.setPlaceholderText(tr(placeholder_key))
        ed.setClearButtonEnabled(True)
        ed.returnPressed.connect(win.run_library_advanced_search)
        search_lay.addWidget(ed)
        return ed

    lib_adv_title_edit = _add_search_field("library.lbl_search_title", "library.ph_search_title")
    lib_adv_author_edit = _add_search_field("library.lbl_search_author", "library.ph_search_author")
    lib_adv_series_edit = _add_search_field("library.lbl_search_series", "library.ph_search_series")
    lib_adv_genre_edit = _add_search_field("library.lbl_search_genre", "library.ph_search_genre")

    btn_search_row = QHBoxLayout()
    btn_search_row.setContentsMargins(0, 4, 0, 0)
    btn_search_row.setSpacing(8)

    btn_lib_adv_search = QPushButton(tr("library.btn_find"))
    btn_lib_adv_search.setObjectName("AccentButton")
    btn_lib_adv_search.setProperty("variant", "primary")
    btn_lib_adv_search.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_lib_adv_search.clicked.connect(win.run_library_advanced_search)
    btn_search_row.addWidget(btn_lib_adv_search, 1)

    btn_lib_adv_clear = QPushButton(tr("library.btn_clear"))
    btn_lib_adv_clear.setObjectName("SecondaryButton")
    btn_lib_adv_clear.setProperty("variant", "secondary")
    btn_lib_adv_clear.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_lib_adv_clear.clicked.connect(win.clear_library_advanced_search)
    btn_search_row.addWidget(btn_lib_adv_clear)
    search_lay.addLayout(btn_search_row)

    lbl_lib_search_hint = QLabel(tr("library.search_hint"))
    lbl_lib_search_hint.setObjectName("RowDesc")
    lbl_lib_search_hint.setWordWrap(True)
    search_lay.addWidget(lbl_lib_search_hint)
    search_lay.addStretch()

    lib_left_stack.addWidget(search_page)
    left_lay.addWidget(lib_left_stack, 1)
    return (
        left_panel,
        lib_mode_selector,
        lib_left_stack,
        lib_left_filter_edit,
        lib_entity_list,
        lib_adv_title_edit,
        lib_adv_author_edit,
        lib_adv_series_edit,
        lib_adv_genre_edit,
        btn_lib_adv_search,
        btn_lib_adv_clear,
        lbl_lib_search_hint,
    )


@dataclass(slots=True)
class _LocalBooksPaneParts:
    right_panel: QWidget
    btn_lib_filters: BadgeButton
    lbl_lib_results_info: QLabel
    lib_filters_popover: QFrame
    btn_lib_filters_reset: QPushButton
    lib_lang_combo: FormatComboBox
    lib_status_filter_combo: FormatComboBox
    lbl_lib_shelf_filter: QLabel
    lib_shelf_filter_combo: FormatComboBox
    chk_lib_hide_deleted: QCheckBox
    lib_action_bar: QFrame
    lbl_lib_sel_count: QLabel
    btn_lib_send_to_reader: BadgeButton
    btn_lib_add_to_converter: BadgeButton
    btn_lib_clear_checks: BadgeButton
    lib_alpha_container: QWidget
    lib_alpha_buttons: dict[str, QPushButton]
    lib_book_tree: QTreeWidget
    lib_book_tree_style: ItemViewCheckboxProxyStyle


def _build_local_library_books_pane(win, parent: QWidget) -> _LocalBooksPaneParts:
    """Создаёт центральную панель локальной библиотеки: фильтры + поповер, SelectionBar, алфавит и дерево книг."""
    right_panel = QWidget()
    right_lay = QVBoxLayout(right_panel)
    right_lay.setContentsMargins(4, 0, 0, 0)
    right_lay.setSpacing(6)

    # 1. Компактная строка фильтров: одна кнопка «Фильтры» с бейджем + поповер + счётчик справа
    filter_row = QHBoxLayout()
    filter_row.setContentsMargins(0, 0, 0, 0)
    filter_row.setSpacing(8)

    btn_lib_filters = BadgeButton(tr("library.btn_filters"))
    btn_lib_filters.setObjectName("SecondaryButton")
    btn_lib_filters.setProperty("variant", "secondary")
    btn_lib_filters.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_lib_filters.setToolTip(tr("library.btn_filters_tip"))
    btn_lib_filters.clicked.connect(win._toggle_library_filters_popover)
    filter_row.addWidget(btn_lib_filters)

    filter_row.addStretch(1)

    lbl_lib_results_info = QLabel("")
    lbl_lib_results_info.setObjectName("RowDesc")
    lbl_lib_results_info.setProperty("mono", True)
    lbl_lib_results_info.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
    lbl_lib_results_info.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    filter_row.addWidget(lbl_lib_results_info)

    right_lay.addLayout(filter_row)

    # Всплывающий поповер всех фильтров каталога INPX (Язык, Статус, Полка, Скрывать удалённые)
    lib_filters_popover = QFrame(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
    lib_filters_popover.setObjectName("LibraryFiltersPopover")
    lib_filters_popover.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    lib_filters_popover.setFixedWidth(260)
    pop_root = QVBoxLayout(lib_filters_popover)
    pop_root.setContentsMargins(0, 0, 0, 0)
    pop_root.setSpacing(0)

    pop_hdr = QFrame(lib_filters_popover)
    pop_hdr.setObjectName("LibraryFiltersHeader")
    pop_hdr_lay = QHBoxLayout(pop_hdr)
    pop_hdr_lay.setContentsMargins(12, 8, 10, 8)
    pop_hdr_lay.setSpacing(8)

    pop_title = QLabel(tr("library.filters_popover_title"), pop_hdr)
    pop_title.setObjectName("LibraryFiltersTitle")
    pop_hdr_lay.addWidget(pop_title, 1)

    btn_lib_filters_reset = QPushButton(tr("library.btn_filters_reset"), pop_hdr)
    btn_lib_filters_reset.setObjectName("SecondaryButton")
    btn_lib_filters_reset.setProperty("variant", "secondary")
    btn_lib_filters_reset.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_lib_filters_reset.setEnabled(False)
    btn_lib_filters_reset.clicked.connect(win._reset_library_filters)
    pop_hdr_lay.addWidget(btn_lib_filters_reset)
    pop_root.addWidget(pop_hdr)

    pop_body = QWidget(lib_filters_popover)
    pop_body_lay = QVBoxLayout(pop_body)
    pop_body_lay.setContentsMargins(12, 10, 12, 12)
    pop_body_lay.setSpacing(8)

    lbl_lang = QLabel(tr("library.lbl_lang"), pop_body)
    lbl_lang.setObjectName("RowDesc")
    pop_body_lay.addWidget(lbl_lang)

    lib_lang_combo = FormatComboBox(pop_body)
    lib_lang_combo.addItem(tr("library.lang_all"), "all")
    lib_lang_combo.currentIndexChanged.connect(lambda _idx: win.on_library_lang_or_del_changed())
    pop_body_lay.addWidget(lib_lang_combo)

    lbl_st_flt = QLabel(tr("library.lbl_status_filter"), pop_body)
    lbl_st_flt.setObjectName("RowDesc")
    pop_body_lay.addWidget(lbl_st_flt)

    lib_status_filter_combo = FormatComboBox(pop_body)
    for label_key, val in (
        ("library.filter_status_all", "all"),
        ("library.filter_status_unread", "unread"),
        ("library.filter_status_want", "want"),
        ("library.filter_status_reading", "reading"),
        ("library.filter_status_read", "read"),
        ("library.filter_status_dropped", "dropped"),
    ):
        lib_status_filter_combo.addItem(tr(label_key), val)
    lib_status_filter_combo.currentIndexChanged.connect(lambda _idx: win.on_library_tracker_filter_changed())
    pop_body_lay.addWidget(lib_status_filter_combo)

    lbl_lib_shelf_filter = QLabel(tr("library.lbl_shelf_filter"), pop_body)
    lbl_lib_shelf_filter.setObjectName("RowDesc")
    pop_body_lay.addWidget(lbl_lib_shelf_filter)

    lib_shelf_filter_combo = FormatComboBox(pop_body)
    lib_shelf_filter_combo.addItem(tr("library.filter_shelf_all"), None)
    lib_shelf_filter_combo.currentIndexChanged.connect(lambda _idx: win.on_library_tracker_filter_changed())
    pop_body_lay.addWidget(lib_shelf_filter_combo)
    lbl_lib_shelf_filter.setVisible(False)
    lib_shelf_filter_combo.setVisible(False)

    chk_lib_hide_deleted = QCheckBox(tr("library.chk_hide_deleted"), pop_body)
    chk_lib_hide_deleted.setChecked(True)
    chk_lib_hide_deleted.setCursor(Qt.CursorShape.PointingHandCursor)
    chk_lib_hide_deleted.toggled.connect(lambda _chk: win.on_library_lang_or_del_changed())
    pop_body_lay.addWidget(chk_lib_hide_deleted)

    pop_root.addWidget(pop_body)

    # 2. Контекстная панель выделения SelectionBar (показывается только при выборе ≥ 1 книги)
    lib_action_bar = QFrame()
    lib_action_bar.setObjectName("SelectionBar")
    lib_action_bar.setVisible(False)
    lib_sel_lay = QHBoxLayout(lib_action_bar)
    lib_sel_lay.setContentsMargins(12, 6, 12, 6)
    lib_sel_lay.setSpacing(8)

    lbl_lib_sel_count = QLabel(tr("converter.sel_count", count=0))
    lbl_lib_sel_count.setObjectName("RowDesc")
    lib_sel_lay.addWidget(lbl_lib_sel_count)

    btn_lib_send_to_reader = BadgeButton(tr("library.btn_send_to_reader_empty"))
    btn_lib_send_to_reader.setObjectName("AccentButton")
    btn_lib_send_to_reader.setProperty("variant", "primary")
    btn_lib_send_to_reader.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
    btn_lib_send_to_reader.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_lib_send_to_reader.setEnabled(False)
    btn_lib_send_to_reader.setToolTip(tr("library.btn_send_to_reader_tip"))
    btn_lib_send_to_reader.clicked.connect(win.send_selected_library_books_to_reader)
    lib_sel_lay.addWidget(btn_lib_send_to_reader)

    btn_lib_add_to_converter = BadgeButton(tr("library.btn_add_to_converter_empty"))
    btn_lib_add_to_converter.setObjectName("SecondaryButton")
    btn_lib_add_to_converter.setProperty("variant", "secondary")
    btn_lib_add_to_converter.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
    btn_lib_add_to_converter.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_lib_add_to_converter.setToolTip(tr("library.btn_add_to_converter_tip"))
    btn_lib_add_to_converter.setEnabled(False)
    btn_lib_add_to_converter.clicked.connect(win.add_selected_library_books_to_converter)
    lib_sel_lay.addWidget(btn_lib_add_to_converter)

    lib_sel_lay.addStretch(1)

    btn_lib_clear_checks = BadgeButton(tr("library.btn_clear_checks"))
    btn_lib_clear_checks.setObjectName("SecondaryButton")
    btn_lib_clear_checks.setProperty("variant", "secondary")
    btn_lib_clear_checks.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
    btn_lib_clear_checks.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_lib_clear_checks.setVisible(False)
    btn_lib_clear_checks.clicked.connect(win.clear_library_checked_books)
    lib_sel_lay.addWidget(btn_lib_clear_checks)

    right_lay.addWidget(lib_action_bar)

    # Алфавитная линейка в 2 ряда (RU + * # EN), как в freeLib
    lib_alpha_container = QWidget()
    alpha_v = QVBoxLayout(lib_alpha_container)
    alpha_v.setContentsMargins(0, 0, 0, 0)
    alpha_v.setSpacing(3)

    lib_alpha_buttons: dict[str, QPushButton] = {}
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
            lib_alpha_buttons[ch] = btn
        if row_letters is _ALPHA_ROW_EN:
            row_lay.addStretch(5)
        alpha_v.addLayout(row_lay)

    right_lay.addWidget(lib_alpha_container)

    # Дерево книг (Автор -> Серия -> Книги) на всю высоту рабочей области
    lib_book_tree = QTreeWidget()
    lib_book_tree.setMinimumWidth(300)
    lib_book_tree_style = ItemViewCheckboxProxyStyle("Fusion")
    lib_book_tree_style.setParent(lib_book_tree)
    lib_book_tree.setStyle(lib_book_tree_style)
    lib_book_tree.setColumnCount(6)
    lib_book_tree.setHeaderLabels(tr("library.tree_columns"))
    lib_book_tree.setAlternatingRowColors(False)
    lib_book_tree.setUniformRowHeights(True)
    lib_book_tree.setIndentation(16)
    lib_book_tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
    lib_book_tree.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    lib_book_tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    lib_book_tree.customContextMenuRequested.connect(win.on_library_tree_context_menu)
    lib_book_tree.itemChanged.connect(win.on_library_tree_item_changed)
    lib_book_tree.currentItemChanged.connect(win.on_library_tree_current_changed)
    lib_book_tree.itemSelectionChanged.connect(win.on_library_selection_changed)
    lib_book_tree.itemDoubleClicked.connect(win.on_library_tree_double_clicked)

    thdr = lib_book_tree.header()
    if thdr is not None:
        thdr.setStretchLastSection(False)
        thdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        thdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        thdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        thdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        thdr.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        thdr.setSectionResizeMode(5, QHeaderView.ResizeMode.Interactive)
    lib_book_tree.setColumnWidth(0, 240)
    lib_book_tree.setColumnWidth(5, 120)

    right_lay.addWidget(lib_book_tree, 1)
    return _LocalBooksPaneParts(
        right_panel=right_panel,
        btn_lib_filters=btn_lib_filters,
        lbl_lib_results_info=lbl_lib_results_info,
        lib_filters_popover=lib_filters_popover,
        btn_lib_filters_reset=btn_lib_filters_reset,
        lib_lang_combo=lib_lang_combo,
        lib_status_filter_combo=lib_status_filter_combo,
        lbl_lib_shelf_filter=lbl_lib_shelf_filter,
        lib_shelf_filter_combo=lib_shelf_filter_combo,
        chk_lib_hide_deleted=chk_lib_hide_deleted,
        lib_action_bar=lib_action_bar,
        lbl_lib_sel_count=lbl_lib_sel_count,
        btn_lib_send_to_reader=btn_lib_send_to_reader,
        btn_lib_add_to_converter=btn_lib_add_to_converter,
        btn_lib_clear_checks=btn_lib_clear_checks,
        lib_alpha_container=lib_alpha_container,
        lib_alpha_buttons=lib_alpha_buttons,
        lib_book_tree=lib_book_tree,
        lib_book_tree_style=lib_book_tree_style,
    )


def _build_local_library_inspector(
    win,
) -> tuple[
    LibraryInspectorPanel,
    QWidget,
    FormatComboBox,
    StarRatingWidget,
    BadgeButton,
    QLineEdit,
    QTextBrowser,
    QLabel,
]:
    """Создаёт правый инспектор книги для локальной библиотеки: обложка + трекер чтения + аннотация."""
    lib_tracker_bar = QWidget()
    tbar_lay = QVBoxLayout(lib_tracker_bar)
    tbar_lay.setContentsMargins(0, 0, 0, 0)
    tbar_lay.setSpacing(6)

    tr_row1 = QHBoxLayout()
    tr_row1.setContentsMargins(0, 0, 0, 0)
    tr_row1.setSpacing(6)
    lbl_tr_st = QLabel(tr("library.lbl_tracker_status"))
    lbl_tr_st.setObjectName("RowDesc")
    tr_row1.addWidget(lbl_tr_st)

    lib_tracker_status_combo = FormatComboBox()
    for label_key, val in (
        ("library.status_none", ""),
        ("library.status_want", "want"),
        ("library.status_reading", "reading"),
        ("library.status_read", "read"),
        ("library.status_dropped", "dropped"),
    ):
        lib_tracker_status_combo.addItem(tr(label_key), val)
    lib_tracker_status_combo.currentIndexChanged.connect(lambda _idx: win.on_library_card_status_changed())
    tr_row1.addWidget(lib_tracker_status_combo, 1)
    tbar_lay.addLayout(tr_row1)

    tr_row2 = QHBoxLayout()
    tr_row2.setContentsMargins(0, 0, 0, 0)
    tr_row2.setSpacing(6)
    lib_tracker_rating = StarRatingWidget()
    lib_tracker_rating.rating_changed.connect(win.on_library_card_rating_changed)
    tr_row2.addWidget(lib_tracker_rating)
    tr_row2.addStretch(1)

    btn_lib_tracker_shelves = BadgeButton(tr("library.btn_shelves"))
    btn_lib_tracker_shelves.setObjectName("SecondaryButton")
    btn_lib_tracker_shelves.setProperty("variant", "secondary")
    btn_lib_tracker_shelves.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_lib_tracker_shelves.clicked.connect(win.on_library_card_shelves_clicked)
    tr_row2.addWidget(btn_lib_tracker_shelves)
    tbar_lay.addLayout(tr_row2)

    lib_tracker_note_edit = QLineEdit()
    lib_tracker_note_edit.setPlaceholderText(tr("library.ph_user_note"))
    lib_tracker_note_edit.setClearButtonEnabled(True)
    lib_tracker_note_edit.textEdited.connect(win.on_library_card_note_edited)
    lib_tracker_note_edit.editingFinished.connect(win.flush_library_card_note_save)
    tbar_lay.addWidget(lib_tracker_note_edit)

    lib_tracker_bar.setEnabled(False)

    lib_book_details = QTextBrowser()
    lib_book_details.setOpenLinks(False)
    lib_book_details.setReadOnly(True)
    lib_book_details.setFrameShape(QFrame.Shape.NoFrame)
    lib_book_details.anchorClicked.connect(win.on_library_detail_link_clicked)

    lib_book_cover = QLabel(tr("library.cover_placeholder"))

    lib_inspector_panel = LibraryInspectorPanel(
        lib_book_details,
        tracker_bar=lib_tracker_bar,
        cover_widget=lib_book_cover,
    )
    return (
        lib_inspector_panel,
        lib_tracker_bar,
        lib_tracker_status_combo,
        lib_tracker_rating,
        btn_lib_tracker_shelves,
        lib_tracker_note_edit,
        lib_book_details,
        lib_book_cover,
    )


def build_library_page(win, parent) -> LibraryPageRefs:
    root_layout = QHBoxLayout(parent)
    root_layout.setContentsMargins(0, 0, 0, 0)
    root_layout.setSpacing(0)

    (
        lib_source_rail,
        lib_rail_title_lbl,
        lib_rail_toggle_btn,
        lib_rail_sources_layout,
        lib_rail_add_btn,
        lib_rail_io_btn,
    ) = _build_library_source_rail(win)
    root_layout.addWidget(lib_source_rail)

    # --- Стек содержимого: 0 = Локальная (INPX/7z), 1 = Сетевая/Папка, 2 = Пусто ---
    lib_source_stack = QStackedWidget()
    root_layout.addWidget(lib_source_stack, 1)

    local_page = QWidget()
    layout = QVBoxLayout(local_page)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(12)

    (
        conn_frame,
        lib_source_combo,
        lib_banner_add_btn,
        lib_banner_io_btn,
        btn_lib_reindex,
        btn_lib_lan_opds,
        btn_lib_edit_inpx,
        btn_lib_delete_inpx,
        lbl_lib_status,
        lbl_lib_source_title,
        lib_inpx_path_edit,
    ) = _build_local_library_banner(win)
    layout.addWidget(conn_frame)

    local_card = QFrame()
    local_card.setObjectName("SectionCard")
    local_card_lay = QHBoxLayout(local_card)
    local_card_lay.setContentsMargins(12, 12, 12, 12)
    local_card_lay.setSpacing(12)

    lib_main_splitter = QSplitter(Qt.Orientation.Horizontal)
    lib_main_splitter.setChildrenCollapsible(False)
    lib_main_splitter.setHandleWidth(6)

    (
        lib_left_panel,
        lib_mode_selector,
        lib_left_stack,
        lib_left_filter_edit,
        lib_entity_list,
        lib_adv_title_edit,
        lib_adv_author_edit,
        lib_adv_series_edit,
        lib_adv_genre_edit,
        btn_lib_adv_search,
        btn_lib_adv_clear,
        lbl_lib_search_hint,
    ) = _build_local_library_left_pane(win)
    lib_main_splitter.addWidget(lib_left_panel)

    books_parts = _build_local_library_books_pane(win, parent)
    lib_main_splitter.addWidget(books_parts.right_panel)
    lib_main_splitter.setSizes([248, 512])
    local_card_lay.addWidget(lib_main_splitter, 1)

    (
        lib_inspector_panel,
        lib_tracker_bar,
        lib_tracker_status_combo,
        lib_tracker_rating,
        btn_lib_tracker_shelves,
        lib_tracker_note_edit,
        lib_book_details,
        lib_book_cover,
    ) = _build_local_library_inspector(win)
    local_card_lay.addWidget(lib_inspector_panel)

    layout.addWidget(local_card, 1)

    online_page, online_parts = _build_online_library_view(win)
    empty_page, lib_empty_add_btn, lib_empty_import_btn = _build_empty_library_view(win)
    smart_page, smart_parts = _build_smart_shelf_view(win)

    lib_source_stack.addWidget(local_page)
    lib_source_stack.addWidget(online_page)
    lib_source_stack.addWidget(empty_page)
    lib_source_stack.addWidget(smart_page)
    lib_source_stack.setCurrentIndex(LIB_SOURCE_VIEW_EMPTY)

    return LibraryPageRefs(
        lib_source_rail=lib_source_rail,
        lib_rail_title_lbl=lib_rail_title_lbl,
        lib_rail_toggle_btn=lib_rail_toggle_btn,
        lib_rail_sources_layout=lib_rail_sources_layout,
        lib_rail_add_btn=lib_rail_add_btn,
        lib_rail_io_btn=lib_rail_io_btn,
        lib_source_stack=lib_source_stack,
        lib_empty_add_btn=lib_empty_add_btn,
        lib_empty_import_btn=lib_empty_import_btn,
        lib_source_combo=lib_source_combo,
        lib_banner_add_btn=lib_banner_add_btn,
        lib_banner_io_btn=lib_banner_io_btn,
        btn_lib_reindex=btn_lib_reindex,
        btn_lib_lan_opds=btn_lib_lan_opds,
        btn_lib_edit_inpx=btn_lib_edit_inpx,
        btn_lib_delete_inpx=btn_lib_delete_inpx,
        lbl_lib_status=lbl_lib_status,
        lbl_lib_source_title=lbl_lib_source_title,
        lib_inpx_path_edit=lib_inpx_path_edit,
        lib_main_splitter=lib_main_splitter,
        lib_left_panel=lib_left_panel,
        lib_mode_selector=lib_mode_selector,
        lib_left_stack=lib_left_stack,
        lib_left_filter_edit=lib_left_filter_edit,
        lib_entity_list=lib_entity_list,
        lib_adv_title_edit=lib_adv_title_edit,
        lib_adv_author_edit=lib_adv_author_edit,
        lib_adv_series_edit=lib_adv_series_edit,
        lib_adv_genre_edit=lib_adv_genre_edit,
        btn_lib_adv_search=btn_lib_adv_search,
        btn_lib_adv_clear=btn_lib_adv_clear,
        lbl_lib_search_hint=lbl_lib_search_hint,
        btn_lib_filters=books_parts.btn_lib_filters,
        lbl_lib_results_info=books_parts.lbl_lib_results_info,
        lib_filters_popover=books_parts.lib_filters_popover,
        btn_lib_filters_reset=books_parts.btn_lib_filters_reset,
        lib_lang_combo=books_parts.lib_lang_combo,
        lib_status_filter_combo=books_parts.lib_status_filter_combo,
        lbl_lib_shelf_filter=books_parts.lbl_lib_shelf_filter,
        lib_shelf_filter_combo=books_parts.lib_shelf_filter_combo,
        chk_lib_hide_deleted=books_parts.chk_lib_hide_deleted,
        lib_action_bar=books_parts.lib_action_bar,
        lbl_lib_sel_count=books_parts.lbl_lib_sel_count,
        btn_lib_send_to_reader=books_parts.btn_lib_send_to_reader,
        btn_lib_add_to_converter=books_parts.btn_lib_add_to_converter,
        btn_lib_clear_checks=books_parts.btn_lib_clear_checks,
        lib_alpha_container=books_parts.lib_alpha_container,
        lib_alpha_buttons=books_parts.lib_alpha_buttons,
        lib_book_tree=books_parts.lib_book_tree,
        lib_book_tree_style=books_parts.lib_book_tree_style,
        lib_tracker_bar=lib_tracker_bar,
        lib_tracker_status_combo=lib_tracker_status_combo,
        lib_tracker_rating=lib_tracker_rating,
        btn_lib_tracker_shelves=btn_lib_tracker_shelves,
        lib_tracker_note_edit=lib_tracker_note_edit,
        lib_book_details=lib_book_details,
        lib_book_cover=lib_book_cover,
        lib_inspector_panel=lib_inspector_panel,
        lib_details_frame=lib_inspector_panel,
        online_lib_source_combo=online_parts.online_lib_source_combo,
        online_lib_banner_add_btn=online_parts.online_lib_banner_add_btn,
        online_lib_banner_io_btn=online_parts.online_lib_banner_io_btn,
        online_lib_sync_btn=online_parts.online_lib_sync_btn,
        online_lib_folder_btn=online_parts.online_lib_folder_btn,
        online_lib_lan_opds_btn=online_parts.online_lib_lan_opds_btn,
        online_lib_edit_btn=online_parts.online_lib_edit_btn,
        online_lib_delete_btn=online_parts.online_lib_delete_btn,
        online_lib_status_lbl=online_parts.online_lib_status_lbl,
        online_lib_progress_bar=online_parts.online_lib_progress_bar,
        online_lib_cancel_btn=online_parts.online_lib_cancel_btn,
        online_lib_title_lbl=online_parts.online_lib_title_lbl,
        online_lib_search_edit=online_parts.online_lib_search_edit,
        online_lib_status_filter=online_parts.online_lib_status_filter,
        online_lib_reading_filter=online_parts.online_lib_reading_filter,
        online_lib_shelf_filter=online_parts.online_lib_shelf_filter,
        online_lib_download_all_btn=online_parts.online_lib_download_all_btn,
        online_lib_select_undownloaded_btn=online_parts.online_lib_select_undownloaded_btn,
        online_lib_export_html_btn=online_parts.online_lib_export_html_btn,
        online_lib_count_lbl=online_parts.online_lib_count_lbl,
        online_lib_action_bar=online_parts.online_lib_action_bar,
        lbl_online_sel_count=online_parts.lbl_online_sel_count,
        online_lib_send_reader_btn=online_parts.online_lib_send_reader_btn,
        online_lib_add_conv_btn=online_parts.online_lib_add_conv_btn,
        online_lib_download_sel_btn=online_parts.online_lib_download_sel_btn,
        online_lib_delete_books_btn=online_parts.online_lib_delete_books_btn,
        online_lib_clear_checks_btn=online_parts.online_lib_clear_checks_btn,
        online_lib_tree=online_parts.online_lib_tree,
        online_lib_tree_style=online_parts.online_lib_tree_style,
        online_lib_tracker_bar=online_parts.online_lib_tracker_bar,
        online_lib_tracker_status_combo=online_parts.online_lib_tracker_status_combo,
        online_lib_tracker_rating=online_parts.online_lib_tracker_rating,
        online_lib_tracker_shelves_btn=online_parts.online_lib_tracker_shelves_btn,
        online_lib_tracker_note_edit=online_parts.online_lib_tracker_note_edit,
        online_lib_book_details=online_parts.online_lib_book_details,
        online_lib_formats_strip=online_parts.online_lib_formats_strip,
        online_lib_book_cover=online_parts.online_lib_book_cover,
        online_lib_inspector_panel=online_parts.online_lib_inspector_panel,
        online_lib_details_frame=online_parts.online_lib_details_frame,
        smart_shelf_source_combo=smart_parts.smart_shelf_source_combo,
        smart_shelf_banner_add_btn=smart_parts.smart_shelf_banner_add_btn,
        smart_shelf_banner_io_btn=smart_parts.smart_shelf_banner_io_btn,
        smart_shelf_refresh_btn=smart_parts.smart_shelf_refresh_btn,
        smart_shelf_edit_btn=smart_parts.smart_shelf_edit_btn,
        smart_shelf_manage_btn=smart_parts.smart_shelf_manage_btn,
        smart_shelf_status_lbl=smart_parts.smart_shelf_status_lbl,
        smart_shelf_search_edit=smart_parts.smart_shelf_search_edit,
        smart_shelf_count_lbl=smart_parts.smart_shelf_count_lbl,
        smart_shelf_action_bar=smart_parts.smart_shelf_action_bar,
        lbl_smart_sel_count=smart_parts.lbl_smart_sel_count,
        smart_shelf_send_reader_btn=smart_parts.smart_shelf_send_reader_btn,
        smart_shelf_add_conv_btn=smart_parts.smart_shelf_add_conv_btn,
        smart_shelf_clear_checks_btn=smart_parts.smart_shelf_clear_checks_btn,
        smart_shelf_tree=smart_parts.smart_shelf_tree,
        smart_shelf_tree_style=smart_parts.smart_shelf_tree_style,
    )
