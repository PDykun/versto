"""Command Palette modal overlay (Cmd+K / Ctrl+K) for Versto App Shell."""

from __future__ import annotations

import sys
from typing import Any

from PyQt6.QtCore import QEvent, QSize, Qt
from PyQt6.QtGui import QColor, QKeyEvent
from PyQt6.QtWidgets import (
    QDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.i18n import tr
from core.logger import get_logger
from core.shell_services import CommandEntry, filter_and_rank_commands
from ui.svg_icons import render_svg_icon

logger = get_logger("command_palette")


def _mod_prefix() -> str:
    return "⌘" if sys.platform == "darwin" else "Ctrl+"


def collect_window_commands(win: Any) -> list[CommandEntry]:
    """Collect context-aware Command Palette entries from *win*."""
    from ui.pages import (
        PAGE_ABOUT_INDEX,
        PAGE_CONVERTER_INDEX,
        PAGE_FEEDS_INDEX,
        PAGE_LIBRARY_INDEX,
        PAGE_READER_INDEX,
        PAGE_SETTINGS_INDEX,
        PAGE_STYLES_INDEX,
    )

    entries: list[CommandEntry] = []
    mod = _mod_prefix()
    cat_nav = tr("shell.cmd_cat_nav")
    cat_act = tr("shell.cmd_cat_action")
    cat_view = tr("shell.cmd_cat_view")
    cat_book = tr("shell.cmd_cat_book")
    cat_preset = tr("shell.cmd_cat_preset")
    nav_buttons = getattr(win, "nav_buttons", None) or {}

    # 1. Navigation
    entries.append(
        CommandEntry(
            id="nav:converter",
            title=tr("shell.cmd_nav_converter"),
            category=cat_nav,
            keywords=("converter", "конвертер", "queue", "очередь", "books", "книги"),
            icon="converter_rail",
            priority=90,
            action=lambda: win.switch_page(PAGE_CONVERTER_INDEX),
        )
    )
    entries.append(
        CommandEntry(
            id="nav:styles",
            title=tr("shell.cmd_nav_styles"),
            category=cat_nav,
            keywords=("styles", "стили", "preview", "превью", "eink", "css", "шрифты"),
            icon="palette",
            priority=88,
            action=lambda: win.switch_page(PAGE_STYLES_INDEX),
        )
    )
    btn_lib = nav_buttons.get(PAGE_LIBRARY_INDEX)
    if btn_lib is not None and not btn_lib.isHidden():
        entries.append(
            CommandEntry(
                id="nav:library",
                title=tr("shell.cmd_nav_library"),
                category=cat_nav,
                keywords=("library", "библиотека", "inpx", "opds", "litres", "author.today"),
                icon="books",
                priority=86,
                action=lambda: win.switch_page(PAGE_LIBRARY_INDEX),
            )
        )
    btn_feeds = nav_buttons.get(PAGE_FEEDS_INDEX)
    if btn_feeds is not None and not btn_feeds.isHidden():
        entries.append(
            CommandEntry(
                id="nav:feeds",
                title=tr("shell.cmd_nav_feeds"),
                category=cat_nav,
                keywords=(
                    "feeds",
                    "периодика",
                    "rss",
                    "atom",
                    "substack",
                    "digest",
                    "дайджест",
                    "clipper",
                    "клиппер",
                ),
                icon="rss",
                priority=85,
                action=lambda: win.switch_page(PAGE_FEEDS_INDEX),
            )
        )
    btn_reader = nav_buttons.get(PAGE_READER_INDEX)
    if btn_reader is not None and not btn_reader.isHidden():
        dev = win._get_active_reader() if hasattr(win, "_get_active_reader") else None
        if dev is None:
            readers = getattr(win, "_connected_readers", None) or []
            dev = readers[0] if readers else None
        dev_name = (
            str(getattr(dev, "name", None) or getattr(dev, "device_name", None) or "").strip()
            or tr("nav.reader").strip()
        )
        entries.append(
            CommandEntry(
                id="nav:reader",
                title=tr("shell.cmd_nav_reader", name=dev_name),
                category=cat_nav,
                keywords=("reader", "ридер", "kindle", "kobo", "remarkable", "device", dev_name),
                icon="device_frame",
                priority=85,
                action=lambda: win.switch_page(PAGE_READER_INDEX),
            )
        )
    entries.append(
        CommandEntry(
            id="nav:settings",
            title=tr("shell.cmd_nav_settings"),
            category=cat_nav,
            keywords=("settings", "настройки", "preferences", "конфиг"),
            icon="gear",
            priority=82,
            action=lambda: win.switch_page(PAGE_SETTINGS_INDEX),
        )
    )
    entries.append(
        CommandEntry(
            id="nav:about",
            title=tr("shell.cmd_nav_about"),
            category=cat_nav,
            keywords=("about", "о программе", "version", "версия", "log", "лог"),
            icon="info",
            priority=70,
            action=lambda: win.switch_page(PAGE_ABOUT_INDEX),
        )
    )

    # 2. Actions
    if hasattr(win, "load_files"):
        entries.append(
            CommandEntry(
                id="act:add_files",
                title=tr("shell.cmd_act_add_files"),
                category=cat_act,
                keywords=("add", "добавить", "open", "открыть", "import", "импорт", "fb2", "epub"),
                shortcut=f"{mod}O",
                icon="plus",
                priority=80,
                action=win.load_files,
            )
        )
    if hasattr(win, "open_web_article_dialog"):
        entries.append(
            CommandEntry(
                id="act:add_url",
                title=tr("shell.cmd_act_add_url"),
                category=cat_act,
                keywords=("url", "web", "clipper", "веб", "клиппер", "статья", "article"),
                shortcut=f"{mod}⇧U",
                icon="link_plus",
                priority=76,
                action=win.open_web_article_dialog,
            )
        )
    if hasattr(win, "convert_all"):
        entries.append(
            CommandEntry(
                id="act:convert",
                title=tr("shell.cmd_act_convert"),
                category=cat_act,
                keywords=("convert", "конвертировать", "run", "запустить", "export"),
                icon="bolt",
                priority=78,
                action=win.convert_all,
            )
        )
    if hasattr(win, "send_to_reader_clicked"):
        entries.append(
            CommandEntry(
                id="act:send_reader",
                title=tr("shell.cmd_act_send_reader"),
                category=cat_act,
                keywords=("send", "sync", "отправить", "ридер", "reader", "kindle", "kobo"),
                icon="upload",
                priority=75,
                action=win.send_to_reader_clicked,
            )
        )
    if hasattr(win, "open_lan_server_dialog"):
        entries.append(
            CommandEntry(
                id="act:lan_server",
                title=tr("shell.cmd_act_lan_server"),
                category=cat_act,
                keywords=("wifi", "wi-fi", "qr", "opds", "lan", "server", "сервер"),
                icon="wifi_qr",
                priority=72,
                action=win.open_lan_server_dialog,
            )
        )
    if hasattr(win, "clear_list") and getattr(win, "files_data", None):
        entries.append(
            CommandEntry(
                id="act:clear_queue",
                title=tr("shell.cmd_act_clear_queue"),
                category=cat_act,
                keywords=("clear", "очистить", "queue", "очередь", "reset"),
                icon="list_clear",
                priority=64,
                action=win.clear_list,
            )
        )
    if hasattr(win, "check_for_updates"):
        entries.append(
            CommandEntry(
                id="act:updates",
                title=tr("shell.cmd_act_check_updates"),
                category=cat_act,
                keywords=("update", "обновления", "version", "версия"),
                icon="refresh",
                priority=60,
                action=lambda: win.check_for_updates(manual=True),
            )
        )
    if hasattr(win, "open_user_guide"):
        entries.append(
            CommandEntry(
                id="act:guide",
                title=tr("shell.cmd_act_user_guide"),
                category=cat_act,
                keywords=("guide", "help", "docs", "руководство", "справка"),
                icon="info",
                priority=58,
                action=win.open_user_guide,
            )
        )

    # 3. View & Theme
    if hasattr(win, "on_converter_view_mode_changed"):
        def _set_cards() -> None:
            win.switch_page(PAGE_CONVERTER_INDEX)
            win.on_converter_view_mode_changed("cards")

        def _set_table() -> None:
            win.switch_page(PAGE_CONVERTER_INDEX)
            win.on_converter_view_mode_changed("table")

        entries.append(
            CommandEntry(
                id="view:cards",
                title=tr("shell.cmd_view_cards"),
                category=cat_view,
                keywords=("cards", "карточки", "view", "вид", "queue", "очередь"),
                icon="view_cards",
                priority=66,
                action=_set_cards,
            )
        )
        entries.append(
            CommandEntry(
                id="view:table",
                title=tr("shell.cmd_view_table"),
                category=cat_view,
                keywords=("table", "таблица", "view", "вид", "queue", "очередь"),
                icon="view_table",
                priority=65,
                action=_set_table,
            )
        )

    if hasattr(win, "toggle_active_left_panel"):
        entries.append(
            CommandEntry(
                id="view:toggle_left",
                title=tr("shell.cmd_view_toggle_left"),
                category=cat_view,
                keywords=("left", "левая", "panel", "панель", "sidebar"),
                shortcut=f"{mod}\\",
                icon="panel_left",
                priority=62,
                action=win.toggle_active_left_panel,
            )
        )
    if hasattr(win, "toggle_active_right_panel"):
        entries.append(
            CommandEntry(
                id="view:toggle_right",
                title=tr("shell.cmd_view_toggle_right"),
                category=cat_view,
                keywords=("right", "правая", "inspector", "инспектор", "panel", "панель"),
                shortcut=f"{mod}I",
                icon="panel_right",
                priority=62,
                action=win.toggle_active_right_panel,
            )
        )

    if hasattr(win, "on_header_day_night_toggled"):
        entries.append(
            CommandEntry(
                id="theme:auto",
                title=tr("shell.cmd_theme_auto"),
                category=cat_view,
                keywords=("theme", "тема", "auto", "авто", "system"),
                icon="eink_mode",
                priority=55,
                action=lambda: win.on_header_day_night_toggled("auto"),
            )
        )
        entries.append(
            CommandEntry(
                id="theme:light",
                title=tr("shell.cmd_theme_light"),
                category=cat_view,
                keywords=("theme", "тема", "light", "светлая", "day", "дневная"),
                icon="paper_mode",
                priority=54,
                action=lambda: win.on_header_day_night_toggled("light"),
            )
        )
        entries.append(
            CommandEntry(
                id="theme:dark",
                title=tr("shell.cmd_theme_dark"),
                category=cat_view,
                keywords=("theme", "тема", "dark", "тёмная", "night", "ночная"),
                icon="night_mode",
                priority=53,
                action=lambda: win.on_header_day_night_toggled("dark"),
            )
        )

    if hasattr(win, "apply_ui_mode"):
        entries.append(
            CommandEntry(
                id="mode:basic",
                title=tr("shell.cmd_mode_basic"),
                category=cat_view,
                keywords=("basic", "базовый", "mode", "режим", "ui"),
                icon="sparkles",
                priority=52,
                action=lambda: win.apply_ui_mode("basic", save=True, notify_watch=True),
            )
        )
        entries.append(
            CommandEntry(
                id="mode:studio",
                title=tr("shell.cmd_mode_studio"),
                category=cat_view,
                keywords=("studio", "студия", "mode", "режим", "ui", "pro"),
                icon="sparkles",
                priority=51,
                action=lambda: win.apply_ui_mode("studio", save=True, notify_watch=False),
            )
        )

    # 4. Presets
    presets_dir = getattr(win, "presets_dir", "")
    if presets_dir and hasattr(win, "on_quick_preset_selected"):
        try:
            from core.presets import list_presets

            for p in list_presets(presets_dir):
                name = str(p.get("name", "")).strip()
                if not name:
                    continue
                entries.append(
                    CommandEntry(
                        id=f"preset:{name}",
                        title=tr("shell.cmd_preset_apply", name=name),
                        category=cat_preset,
                        subtitle=tr("shell.cmd_preset_subtitle"),
                        keywords=("preset", "пресет", name),
                        icon="sparkles",
                        priority=48,
                        action=lambda n=name: win.on_quick_preset_selected(n),
                    )
                )
        except (OSError, ValueError, KeyError, RuntimeError, ImportError) as exc:
            logger.debug("Не удалось загрузить пользовательские пресеты для Command Palette: %s", exc)

    # 5. Queued Books
    raw_files = getattr(win, "files_data", None)
    book_pairs: list[tuple[str, dict[str, Any]]] = []
    if isinstance(raw_files, dict):
        book_pairs = list(raw_files.items())[:60]
    elif isinstance(raw_files, list):
        book_pairs = [(str(i), it) for i, it in enumerate(raw_files[:60]) if isinstance(it, dict)]

    for item_id, item in book_pairs:
        if not isinstance(item, dict):
            continue
        meta = item.get("meta") if isinstance(item.get("meta"), dict) else item
        title = str(meta.get("title", "") or item.get("title", "") or item.get("orig_name", "")).strip()
        if not title:
            continue
        author_parts = [
            str(meta.get("last", "") or item.get("last", "")).strip(),
            str(meta.get("first", "") or item.get("first", "")).strip(),
        ]
        author = " ".join(p for p in author_parts if p)
        series = str(meta.get("series", "") or item.get("series", "")).strip()
        info_parts = [p for p in (author, series) if p]
        info = " • ".join(info_parts) if info_parts else str(item.get("orig_name", ""))

        def _jump_to_book(target_id: str = item_id) -> None:
            win.switch_page(PAGE_CONVERTER_INDEX)
            conv_view = getattr(getattr(win, "views", None), "converter", None)
            tbl = conv_view.table if conv_view is not None else None
            if tbl is not None:
                for row in range(tbl.rowCount()):
                    it0 = tbl.item(row, 0)
                    if it0 is not None and it0.data(Qt.ItemDataRole.UserRole) == target_id:
                        tbl.selectRow(row)
                        tbl.scrollToItem(it0)
                        break
            panel = conv_view.converter_cover_panel if conv_view is not None else None
            if panel is not None and panel.isHidden() and hasattr(win, "toggle_active_right_panel"):
                win.toggle_active_right_panel()

        entries.append(
            CommandEntry(
                id=f"book:{item_id}",
                title=title,
                category=cat_book,
                subtitle=tr("shell.cmd_book_subtitle", info=info),
                keywords=(
                    author,
                    series,
                    str(item.get("orig_name", "")),
                    str(item.get("target_name", "")),
                ),
                icon="books",
                priority=40,
                action=_jump_to_book,
            )
        )

    return entries


class _CommandRowWidget(QWidget):
    """Single compact row inside CommandPaletteDialog."""

    def __init__(self, entry: CommandEntry, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 7, 10, 7)
        lay.setSpacing(10)

        icon_lbl = QLabel(self)
        icon_lbl.setFixedSize(20, 20)
        icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if entry.icon:
            color = self.palette().text().color().name()
            icon = render_svg_icon(entry.icon, color, 16)
            icon_lbl.setPixmap(icon.pixmap(16, 16))
        lay.addWidget(icon_lbl, 0)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(1)
        lbl_title = QLabel(entry.title, self)
        lbl_title.setObjectName("RowTitle")
        text_col.addWidget(lbl_title)
        if entry.subtitle:
            lbl_sub = QLabel(entry.subtitle, self)
            lbl_sub.setObjectName("RowDesc")
            text_col.addWidget(lbl_sub)
        lay.addLayout(text_col, 1)

        if entry.category:
            lbl_cat = QLabel(entry.category, self)
            lbl_cat.setObjectName("CommandCategoryBadge")
            lay.addWidget(lbl_cat, 0)

        if entry.shortcut:
            lbl_sc = QLabel(entry.shortcut, self)
            lbl_sc.setObjectName("CommandShortcutPill")
            lay.addWidget(lbl_sc, 0)


class CommandPaletteDialog(QDialog):
    """Centered frameless Command Palette dialog with live fuzzy filtering."""

    def __init__(
        self,
        entries: list[CommandEntry],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("CommandPaletteDialog")
        self.setWindowTitle(tr("shell.cmd_palette_title"))
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(True)

        self._all_entries: list[CommandEntry] = list(entries)
        self._visible_entries: list[CommandEntry] = []
        self._selected_entry: CommandEntry | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 16)
        outer.setSpacing(0)

        self._surface = QFrame(self)
        self._surface.setObjectName("CommandPaletteSurface")
        shadow = QGraphicsDropShadowEffect(self._surface)
        shadow.setBlurRadius(28)
        shadow.setOffset(0, 8)
        shadow.setColor(QColor(0, 0, 0, 95))
        self._surface.setGraphicsEffect(shadow)
        outer.addWidget(self._surface)

        surf_lay = QVBoxLayout(self._surface)
        surf_lay.setContentsMargins(0, 0, 0, 0)
        surf_lay.setSpacing(0)

        # Header with search input
        header = QFrame(self._surface)
        header.setObjectName("CommandPaletteHeader")
        hdr_lay = QHBoxLayout(header)
        hdr_lay.setContentsMargins(14, 10, 14, 10)
        hdr_lay.setSpacing(10)

        self._icon_search = QLabel(header)
        self._icon_search.setFixedSize(18, 18)
        self._icon_search.setAlignment(Qt.AlignmentFlag.AlignCenter)
        search_color = self.palette().text().color().name()
        self._icon_search.setPixmap(render_svg_icon("search", search_color, 16).pixmap(16, 16))
        hdr_lay.addWidget(self._icon_search, 0)

        self.input_search = QLineEdit(header)
        self.input_search.setObjectName("CommandPaletteInput")
        self.input_search.setPlaceholderText(tr("shell.cmd_palette_placeholder"))
        self.input_search.setClearButtonEnabled(True)
        self.input_search.textChanged.connect(self._on_query_changed)
        self.input_search.installEventFilter(self)
        hdr_lay.addWidget(self.input_search, 1)

        esc_pill = QLabel("Esc", header)
        esc_pill.setObjectName("CommandShortcutPill")
        hdr_lay.addWidget(esc_pill, 0)
        surf_lay.addWidget(header)

        # Results list + empty label
        self.list_results = QListWidget(self._surface)
        self.list_results.setObjectName("CommandPaletteList")
        self.list_results.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list_results.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.list_results.itemActivated.connect(self._on_item_activated)
        self.list_results.itemClicked.connect(self._on_item_activated)
        surf_lay.addWidget(self.list_results, 1)

        self.lbl_empty = QLabel("", self._surface)
        self.lbl_empty.setObjectName("CommandPaletteEmpty")
        self.lbl_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_empty.setWordWrap(True)
        self.lbl_empty.setVisible(False)
        surf_lay.addWidget(self.lbl_empty, 1)

        # Footer hints
        footer = QFrame(self._surface)
        footer.setObjectName("CommandPaletteFooter")
        ftr_lay = QHBoxLayout(footer)
        ftr_lay.setContentsMargins(14, 7, 14, 7)
        lbl_hint = QLabel(tr("shell.cmd_palette_hint"), footer)
        lbl_hint.setObjectName("CommandPaletteHint")
        ftr_lay.addWidget(lbl_hint)
        ftr_lay.addStretch(1)
        surf_lay.addWidget(footer)

        self.resize(620, 460)
        self._populate("")

    @property
    def selected_entry(self) -> CommandEntry | None:
        return self._selected_entry

    def center_over_parent(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        geo = parent.frameGeometry()
        x = geo.x() + max(0, (geo.width() - self.width()) // 2)
        y = geo.y() + max(24, int(geo.height() * 0.14))
        self.move(x, y)

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        self.center_over_parent()
        self.input_search.setFocus(Qt.FocusReason.ActiveWindowFocusReason)
        self.input_search.selectAll()

    def _on_query_changed(self, text: str) -> None:
        self._populate(text)

    def _populate(self, query: str) -> None:
        self._visible_entries = filter_and_rank_commands(self._all_entries, query, limit=40)
        self.list_results.clear()
        if not self._visible_entries:
            self.list_results.setVisible(False)
            self.lbl_empty.setText(tr("shell.cmd_palette_empty", query=query.strip()))
            self.lbl_empty.setVisible(True)
            return

        self.lbl_empty.setVisible(False)
        self.list_results.setVisible(True)
        for entry in self._visible_entries:
            item = QListWidgetItem(self.list_results)
            row_h = 46 if entry.subtitle else 36
            item.setSizeHint(QSize(0, row_h))
            row_widget = _CommandRowWidget(entry, self.list_results)
            self.list_results.addItem(item)
            self.list_results.setItemWidget(item, row_widget)
        self.list_results.setCurrentRow(0)

    def _move_selection(self, delta: int) -> None:
        count = self.list_results.count()
        if count <= 0:
            return
        cur = self.list_results.currentRow()
        if cur < 0:
            cur = 0
        nxt = (cur + delta) % count
        self.list_results.setCurrentRow(nxt)

    def _accept_current(self) -> None:
        row = self.list_results.currentRow()
        if 0 <= row < len(self._visible_entries):
            self._selected_entry = self._visible_entries[row]
            self.accept()

    def _on_item_activated(self, item: QListWidgetItem) -> None:
        row = self.list_results.row(item)
        if 0 <= row < len(self._visible_entries):
            self._selected_entry = self._visible_entries[row]
            self.accept()

    def eventFilter(self, obj: Any, event: QEvent) -> bool:
        if obj is self.input_search and event.type() == QEvent.Type.KeyPress:
            ke = event  # type: ignore[assignment]
            if isinstance(ke, QKeyEvent):
                if ke.key() == Qt.Key.Key_Down:
                    self._move_selection(1)
                    return True
                if ke.key() == Qt.Key.Key_Up:
                    self._move_selection(-1)
                    return True
                if ke.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    self._accept_current()
                    return True
                if ke.key() == Qt.Key.Key_Escape:
                    self.reject()
                    return True
        return super().eventFilter(obj, event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.reject()
            return
        if event.key() == Qt.Key.Key_Down:
            self._move_selection(1)
            return
        if event.key() == Qt.Key.Key_Up:
            self._move_selection(-1)
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._accept_current()
            return
        super().keyPressEvent(event)

    def execute_selected(self) -> bool:
        """Run the chosen command's callback if one was accepted."""
        entry = self._selected_entry
        if entry is None or entry.action is None:
            return False
        entry.action()
        return True
