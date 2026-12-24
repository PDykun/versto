"""Страница динамической вкладки «Ридер» (просмотр, дерево папок, удаление и скачивание книг)."""

from __future__ import annotations

import json
from typing import Any

from PyQt6.QtCore import QByteArray, QMimeData, QObject, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPalette, QPen
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTreeWidget,
    QVBoxLayout,
    QWidget,
)

from core.i18n import tr
from ui.pages.refs import ReaderPageRefs
from ui.svg_icons import SvgIconButton
from ui.theme import BadgeButton, FormatComboBox, RoundedRowDelegate

READER_BOOKS_MIME_TYPE = "application/x-fbc-reader-books"
_ROLE_READER_BOOK = Qt.ItemDataRole.UserRole + 10
_ROLE_FOLDER_KEY = Qt.ItemDataRole.UserRole + 20
_ROLE_FOLDER_NODE = Qt.ItemDataRole.UserRole + 21


class ReaderBookTableWidget(QTableWidget):
    """Таблица книг ридера с поддержкой перетаскивания (Drag) книг на папки дерева."""

    def mimeTypes(self) -> list[str]:
        return [READER_BOOKS_MIME_TYPE]

    def mimeData(self, items) -> QMimeData:
        mime = QMimeData()
        seen_rows: set[int] = set()
        book_ids: list[str] = []
        for it in items or ():
            row = it.row()
            if row in seen_rows or self.isRowHidden(row):
                continue
            seen_rows.add(row)
            name_it = self.item(row, 0)
            bk = name_it.data(_ROLE_READER_BOOK) if name_it is not None else None
            oid = str(getattr(getattr(bk, "entry", None), "object_id", "") or "").strip()
            if oid:
                book_ids.append(oid)
        mime.setData(READER_BOOKS_MIME_TYPE, QByteArray(json.dumps(book_ids).encode("utf-8")))
        return mime


class ReaderFolderTreeWidget(QTreeWidget):
    """Дерево папок ридера с векторным индикатором [+] / [-] и приёмом Drag-and-Drop книг."""

    books_dropped_on_folder = pyqtSignal(list, str)

    def _drop_target_folder_key(self, pos) -> str | None:
        item = self.itemAt(pos)
        if item is None:
            return None
        node = item.data(0, _ROLE_FOLDER_NODE)
        kind = getattr(node, "kind", "")
        if kind not in ("root", "folder"):
            return None
        key = item.data(0, _ROLE_FOLDER_KEY)
        return str(key) if key else None

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasFormat(READER_BOOKS_MIME_TYPE):
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasFormat(READER_BOOKS_MIME_TYPE):
            pos = event.position().toPoint() if hasattr(event, "position") else event.pos()
            if self._drop_target_folder_key(pos) is not None:
                event.acceptProposedAction()
            else:
                event.ignore()
            return
        super().dragMoveEvent(event)

    def dropEvent(self, event) -> None:
        if not event.mimeData().hasFormat(READER_BOOKS_MIME_TYPE):
            super().dropEvent(event)
            return
        pos = event.position().toPoint() if hasattr(event, "position") else event.pos()
        target_key = self._drop_target_folder_key(pos)
        if target_key is None:
            event.ignore()
            return
        try:
            raw = bytes(event.mimeData().data(READER_BOOKS_MIME_TYPE)).decode("utf-8", errors="replace")
            book_ids = json.loads(raw)
        except (ValueError, TypeError):
            book_ids = []
        if isinstance(book_ids, list) and book_ids:
            event.acceptProposedAction()
            self.books_dropped_on_folder.emit([str(x) for x in book_ids if x], target_key)
        else:
            event.ignore()

    def drawBranches(self, painter: QPainter | None, rect, index) -> None:
        super().drawBranches(painter, rect, index)
        if painter is None:
            return
        model = self.model()
        if model is None or not model.hasChildren(index):
            return
        indent = max(14, self.indentation())
        cell_left = rect.right() - indent + 1
        cx = cell_left + indent / 2.0
        cy = rect.top() + rect.height() / 2.0
        box_size = 11.0
        half = box_size / 2.0
        box = QRectF(cx - half, cy - half, box_size, box_size)

        base_color = self.palette().color(QPalette.ColorRole.Text)
        border_color = QColor(base_color)
        border_color.setAlpha(155)
        sign_color = QColor(base_color)
        sign_color.setAlpha(220)

        painter.save()
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(border_color, 1.1))
            painter.drawRoundedRect(box, 2.5, 2.5)

            painter.setPen(QPen(sign_color, 1.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            arm = 2.8
            # Горизонтальная черта (есть и в «+», и в «−»)
            painter.drawLine(int(round(cx - arm)), int(round(cy)), int(round(cx + arm)), int(round(cy)))
            if not self.isExpanded(index):
                # Вертикальная черта для «+» в свёрнутом состоянии
                painter.drawLine(int(round(cx)), int(round(cy - arm)), int(round(cx)), int(round(cy + arm)))
        finally:
            painter.restore()


def build_reader_page(win: Any, parent: QWidget) -> ReaderPageRefs:
    """Создаёт интерфейс вкладки «Ридер» и возвращает типизированные ссылки на виджеты."""
    layout = QVBoxLayout(parent)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(14)

    # --- Верхняя карточка устройства и памяти (в стиле BannerCard Конвертера) ---
    top_card = QFrame()
    top_card.setObjectName("BannerCard")
    top_lay = QHBoxLayout(top_card)
    top_lay.setContentsMargins(18, 14, 18, 14)
    top_lay.setSpacing(14)

    dev_col = QVBoxLayout()
    dev_col.setSpacing(4)

    dev_row = QHBoxLayout()
    dev_row.setSpacing(8)
    lbl_reader_title = QLabel(tr("reader.title_empty"))
    lbl_reader_title.setObjectName("RowTitle")
    dev_row.addWidget(lbl_reader_title)

    reader_device_combo = QComboBox()
    reader_device_combo.setMinimumWidth(200)
    reader_device_combo.setVisible(False)
    reader_device_combo.currentIndexChanged.connect(win.on_reader_device_selected)
    dev_row.addWidget(reader_device_combo)
    dev_row.addStretch()
    dev_col.addLayout(dev_row)

    storage_row = QHBoxLayout()
    storage_row.setSpacing(10)
    lbl_reader_storage = QLabel(tr("reader.storage_unknown"))
    lbl_reader_storage.setObjectName("RowDesc")
    lbl_reader_storage.setProperty("mono", True)
    storage_row.addWidget(lbl_reader_storage)

    reader_storage_bar = QProgressBar()
    reader_storage_bar.setRange(0, 100)
    reader_storage_bar.setValue(0)
    reader_storage_bar.setTextVisible(False)
    reader_storage_bar.setFixedHeight(8)
    reader_storage_bar.setFixedWidth(180)
    reader_storage_bar.setVisible(False)
    storage_row.addWidget(reader_storage_bar)
    storage_row.addStretch()
    dev_col.addLayout(storage_row)

    profile_row = QHBoxLayout()
    profile_row.setSpacing(8)
    lbl_reader_profile_info = QLabel("")
    lbl_reader_profile_info.setObjectName("RowDesc")
    profile_row.addWidget(lbl_reader_profile_info)

    reader_preset_combo = FormatComboBox()
    reader_preset_combo.setToolTip(tr("reader.preset_quick_tooltip"))
    reader_preset_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
    reader_preset_combo.setMinimumWidth(140)
    reader_preset_combo.setMaximumWidth(285)
    reader_preset_combo.activated.connect(
        lambda idx: win.on_quick_preset_selected(reader_preset_combo.itemData(idx))
        if idx >= 0 and hasattr(win, "on_quick_preset_selected")
        else None
    )
    profile_row.addWidget(reader_preset_combo)
    profile_row.addStretch()
    dev_col.addLayout(profile_row)

    top_lay.addLayout(dev_col, 1)

    # Правая часть шапки: выбор папки сканирования (для MTP) + Обновить / Отмена
    lbl_reader_scope = QLabel(tr("reader.lbl_scope"))
    lbl_reader_scope.setObjectName("RowDesc")
    top_lay.addWidget(lbl_reader_scope)

    reader_scope_combo = QComboBox()
    reader_scope_combo.setMinimumWidth(160)
    reader_scope_combo.addItem(tr("reader.scope_target"), "target")
    reader_scope_combo.addItem(tr("reader.scope_all_documents"), "documents")
    reader_scope_combo.currentIndexChanged.connect(win.on_reader_scope_changed)
    top_lay.addWidget(reader_scope_combo)

    btn_reader_refresh = QPushButton(tr("reader.btn_refresh"))
    btn_reader_refresh.setObjectName("AccentButton")
    btn_reader_refresh.setProperty("variant", "primary")
    btn_reader_refresh.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_reader_refresh.clicked.connect(lambda: win.refresh_reader_books(force=True))
    top_lay.addWidget(btn_reader_refresh)

    btn_reader_pull_sync = QPushButton(tr("reader.btn_pull_sync"))
    btn_reader_pull_sync.setObjectName("SecondaryButton")
    btn_reader_pull_sync.setProperty("variant", "secondary")
    btn_reader_pull_sync.setToolTip(tr("reader.tip_pull_sync"))
    btn_reader_pull_sync.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_reader_pull_sync.setVisible(False)
    btn_reader_pull_sync.clicked.connect(
        lambda: win.pull_reader_reading_state() if hasattr(win, "pull_reader_reading_state") else None
    )
    top_lay.addWidget(btn_reader_pull_sync)

    btn_reader_reload_ui = QPushButton(tr("reader.btn_reload_ui"))
    btn_reader_reload_ui.setObjectName("SecondaryButton")
    btn_reader_reload_ui.setProperty("variant", "secondary")
    btn_reader_reload_ui.setToolTip(tr("reader.tip_reload_ui"))
    btn_reader_reload_ui.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_reader_reload_ui.setVisible(False)
    btn_reader_reload_ui.clicked.connect(win.restart_remarkable_ui)
    top_lay.addWidget(btn_reader_reload_ui)

    btn_reader_cancel = QPushButton(tr("common.cancel"))
    btn_reader_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_reader_cancel.setVisible(False)
    btn_reader_cancel.clicked.connect(win.cancel_reader_scan)
    top_lay.addWidget(btn_reader_cancel)

    layout.addWidget(top_card)

    # --- Баннер предупреждения о несоответствии подключённого ридера и активного профиля ---
    reader_mismatch_bar = QFrame()
    reader_mismatch_bar.setObjectName("DeviceMismatchBar")
    reader_mismatch_bar.setVisible(False)
    rm_lay = QHBoxLayout(reader_mismatch_bar)
    rm_lay.setContentsMargins(14, 8, 14, 8)
    rm_lay.setSpacing(10)

    lbl_reader_mismatch = QLabel("")
    lbl_reader_mismatch.setObjectName("DeviceMismatchLabel")
    lbl_reader_mismatch.setWordWrap(True)
    rm_lay.addWidget(lbl_reader_mismatch, 1)

    btn_reader_mismatch_switch = QPushButton("")
    btn_reader_mismatch_switch.setObjectName("DeviceMismatchBtn")
    btn_reader_mismatch_switch.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_reader_mismatch_switch.setVisible(False)
    btn_reader_mismatch_switch.clicked.connect(
        lambda: win.switch_profile_for_connected_device(source="reader")
        if hasattr(win, "switch_profile_for_connected_device")
        else None
    )
    rm_lay.addWidget(btn_reader_mismatch_switch)
    layout.addWidget(reader_mismatch_bar)

    # --- Основная карточка контента (QSplitter: дерево папок слева + таблица книг справа) ---
    table_card = QFrame()
    table_card.setObjectName("SectionCard")
    table_lay = QVBoxLayout(table_card)
    table_lay.setContentsMargins(16, 16, 16, 16)
    table_lay.setSpacing(10)

    reader_splitter = QSplitter(Qt.Orientation.Horizontal)
    reader_splitter.setChildrenCollapsible(False)
    reader_splitter.setHandleWidth(6)

    # Левая панель: дерево папок устройства
    reader_folder_panel = QWidget()
    reader_folder_panel.setMinimumWidth(190)
    folder_lay = QVBoxLayout(reader_folder_panel)
    folder_lay.setContentsMargins(0, 0, 4, 0)
    folder_lay.setSpacing(8)

    folder_hdr_row = QHBoxLayout()
    folder_hdr_row.setContentsMargins(0, 0, 0, 0)
    folder_hdr_row.setSpacing(6)
    lbl_folders = QLabel(tr("reader.folders_header"))
    lbl_folders.setObjectName("SectionHeader")
    folder_hdr_row.addWidget(lbl_folders)
    folder_hdr_row.addStretch()

    btn_reader_new_folder = SvgIconButton("folder_plus", icon_size=14)
    btn_reader_new_folder.setObjectName("MicroIconButton")
    btn_reader_new_folder.setFixedSize(26, 24)
    btn_reader_new_folder.setToolTip(tr("reader.tip_new_folder"))
    btn_reader_new_folder.setVisible(False)
    btn_reader_new_folder.clicked.connect(lambda: win.create_reader_folder())
    folder_hdr_row.addWidget(btn_reader_new_folder)
    folder_lay.addLayout(folder_hdr_row)

    reader_folder_tree = ReaderFolderTreeWidget()
    reader_folder_tree.setColumnCount(2)
    reader_folder_tree.setHeaderHidden(True)
    reader_folder_tree.setIndentation(18)
    reader_folder_tree.setUniformRowHeights(True)
    reader_folder_tree.setAlternatingRowColors(False)
    reader_folder_tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    reader_folder_tree.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    reader_folder_tree.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    reader_folder_tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    reader_folder_tree.setAcceptDrops(True)
    reader_folder_tree.setDropIndicatorShown(True)
    reader_folder_tree.currentItemChanged.connect(win.on_reader_folder_selected)
    reader_folder_tree.customContextMenuRequested.connect(win.on_reader_folder_context_menu)
    if hasattr(win, "on_reader_books_dropped_on_folder"):
        reader_folder_tree.books_dropped_on_folder.connect(win.on_reader_books_dropped_on_folder)

    fhdr = reader_folder_tree.header()
    assert fhdr is not None
    fhdr.setStretchLastSection(False)
    fhdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
    fhdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
    folder_lay.addWidget(reader_folder_tree, 1)

    chk_reader_subfolders = QCheckBox(tr("reader.chk_include_subfolders"))
    chk_reader_subfolders.setChecked(True)
    chk_reader_subfolders.setToolTip(tr("reader.tip_include_subfolders"))
    chk_reader_subfolders.setCursor(Qt.CursorShape.PointingHandCursor)
    chk_reader_subfolders.toggled.connect(win.on_reader_subfolders_toggled)
    folder_lay.addWidget(chk_reader_subfolders)

    reader_splitter.addWidget(reader_folder_panel)

    # Правая панель: панель поиска/действий + таблица книг + статус
    right_panel = QWidget()
    right_lay = QVBoxLayout(right_panel)
    right_lay.setContentsMargins(4, 0, 0, 0)
    right_lay.setSpacing(10)

    tools_row = QHBoxLayout()
    tools_row.setContentsMargins(0, 0, 0, 0)
    tools_row.setSpacing(10)

    reader_search_edit = QLineEdit()
    reader_search_edit.setPlaceholderText(tr("reader.search_placeholder"))
    reader_search_edit.setClearButtonEnabled(True)
    reader_search_edit.setMinimumWidth(180)
    reader_search_edit.textChanged.connect(win.apply_reader_filter)
    if isinstance(win, QObject):
        reader_search_edit.installEventFilter(win)
    tools_row.addWidget(reader_search_edit, 1)

    btn_reader_upload = SvgIconButton("upload", icon_size=14)
    btn_reader_upload.setObjectName("MicroIconButton")
    btn_reader_upload.setFixedSize(26, 24)
    btn_reader_upload.setToolTip(tr("reader.tip_upload"))
    btn_reader_upload.setVisible(False)
    btn_reader_upload.clicked.connect(lambda: win.upload_books_to_reader_folder())
    tools_row.addWidget(btn_reader_upload)

    btn_reader_download = SvgIconButton("download", icon_size=14)
    btn_reader_download.setObjectName("MicroIconButton")
    btn_reader_download.setFixedSize(26, 24)
    btn_reader_download.setToolTip(tr("reader.btn_download"))
    btn_reader_download.setEnabled(False)
    btn_reader_download.clicked.connect(win.download_selected_reader_books)
    tools_row.addWidget(btn_reader_download)

    btn_reader_restore = SvgIconButton("undo", icon_size=14)
    btn_reader_restore.setObjectName("MicroIconButton")
    btn_reader_restore.setFixedSize(26, 24)
    btn_reader_restore.setToolTip(tr("reader.btn_restore"))
    btn_reader_restore.setVisible(False)
    btn_reader_restore.setEnabled(False)
    btn_reader_restore.clicked.connect(win.restore_selected_reader_books)
    tools_row.addWidget(btn_reader_restore)

    btn_reader_delete = BadgeButton(tr("reader.btn_delete_empty"))
    btn_reader_delete.setObjectName("DangerBtn")
    btn_reader_delete.setCursor(Qt.CursorShape.PointingHandCursor)
    btn_reader_delete.setEnabled(False)
    btn_reader_delete.clicked.connect(win.delete_selected_reader_books)
    tools_row.addWidget(btn_reader_delete)

    right_lay.addLayout(tools_row)

    checks_row = QHBoxLayout()
    checks_row.setContentsMargins(0, 0, 0, 0)
    checks_row.setSpacing(16)

    chk_reader_highlight = QCheckBox(tr("reader.chk_highlight_existing"))
    chk_reader_highlight.setChecked(win.is_reader_highlight_enabled())
    chk_reader_highlight.setCursor(Qt.CursorShape.PointingHandCursor)
    chk_reader_highlight.toggled.connect(win.on_reader_highlight_toggled)
    checks_row.addWidget(chk_reader_highlight)

    chk_reader_delete_sidecars = QCheckBox(tr("reader.chk_delete_sidecars"))
    chk_reader_delete_sidecars.setChecked(True)
    chk_reader_delete_sidecars.setCursor(Qt.CursorShape.PointingHandCursor)
    checks_row.addWidget(chk_reader_delete_sidecars)
    checks_row.addStretch(1)

    right_lay.addLayout(checks_row)

    # Таблица книг на ридере в стиле главной таблицы Конвертера (RoundedRowDelegate)
    reader_table = ReaderBookTableWidget()
    reader_table.setDragEnabled(False)
    reader_table.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
    reader_table.setColumnCount(5)
    reader_table.setAlternatingRowColors(False)
    reader_table.setShowGrid(False)
    vhdr = reader_table.verticalHeader()
    if vhdr is not None:
        vhdr.setVisible(False)
        vhdr.setDefaultSectionSize(32)

    cols = tr("reader.columns")
    if isinstance(cols, list) and len(cols) == 5:
        reader_table.setHorizontalHeaderLabels(cols)
    else:
        reader_table.setHorizontalHeaderLabels(["Book", "Folder", "Format", "Size", "Modified"])

    reader_table_row_delegate = RoundedRowDelegate(reader_table)
    reader_table.setItemDelegate(reader_table_row_delegate)

    hdr = reader_table.horizontalHeader()
    assert hdr is not None
    hdr.setMinimumSectionSize(50)
    hdr.setStretchLastSection(False)
    hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
    hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
    hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
    hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
    hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
    reader_table.setColumnWidth(1, 180)

    reader_table.setSortingEnabled(True)
    reader_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    reader_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
    reader_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    reader_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    reader_table.customContextMenuRequested.connect(win.on_reader_context_menu)
    reader_table.itemSelectionChanged.connect(win.on_reader_selection_changed)
    if isinstance(win, QObject):
        reader_table.installEventFilter(win)

    right_lay.addWidget(reader_table, 1)

    lbl_reader_status = QLabel(tr("reader.status_idle"))
    lbl_reader_status.setObjectName("RowDesc")
    lbl_reader_status.setProperty("mono", True)
    right_lay.addWidget(lbl_reader_status)

    reader_splitter.addWidget(right_panel)
    reader_splitter.setStretchFactor(0, 0)
    reader_splitter.setStretchFactor(1, 1)
    reader_splitter.setSizes([240, 760])

    table_lay.addWidget(reader_splitter, 1)

    layout.addWidget(table_card, 1)
    return ReaderPageRefs(
        lbl_reader_title=lbl_reader_title,
        reader_device_combo=reader_device_combo,
        lbl_reader_storage=lbl_reader_storage,
        reader_storage_bar=reader_storage_bar,
        lbl_reader_profile_info=lbl_reader_profile_info,
        reader_preset_combo=reader_preset_combo,
        lbl_reader_scope=lbl_reader_scope,
        reader_scope_combo=reader_scope_combo,
        btn_reader_refresh=btn_reader_refresh,
        btn_reader_pull_sync=btn_reader_pull_sync,
        btn_reader_reload_ui=btn_reader_reload_ui,
        btn_reader_cancel=btn_reader_cancel,
        reader_mismatch_bar=reader_mismatch_bar,
        lbl_reader_mismatch=lbl_reader_mismatch,
        btn_reader_mismatch_switch=btn_reader_mismatch_switch,
        reader_splitter=reader_splitter,
        btn_reader_new_folder=btn_reader_new_folder,
        reader_folder_tree=reader_folder_tree,
        chk_reader_subfolders=chk_reader_subfolders,
        reader_search_edit=reader_search_edit,
        btn_reader_upload=btn_reader_upload,
        btn_reader_download=btn_reader_download,
        btn_reader_restore=btn_reader_restore,
        btn_reader_delete=btn_reader_delete,
        chk_reader_highlight=chk_reader_highlight,
        chk_reader_delete_sidecars=chk_reader_delete_sidecars,
        reader_table=reader_table,
        reader_table_row_delegate=reader_table_row_delegate,
        lbl_reader_status=lbl_reader_status,
    )
