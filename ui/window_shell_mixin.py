"""Миксин оболочки главного окна: темы, язык, меню, шапка, страницы, тосты и drag-and-drop."""

from __future__ import annotations

import os
import sys
import webbrowser

from PyQt6.QtCore import QEvent, Qt, QTimer
from PyQt6.QtGui import QActionGroup, QDragEnterEvent, QDropEvent, QKeySequence
from PyQt6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core.config import UI_MODE_BASIC, UI_MODE_STUDIO, is_basic_ui_mode, normalize_ui_mode
from core.css_preview import VALID_FONT_EXTENSIONS
from core.fb2.xml_io import SUPPORTED_BOOK_EXTENSIONS
from core.i18n import LOCALE, get_theme_choices, tr
from core.logger import debug_event, get_logger, trace_action
from core.shell_services import (
    TASK_STATUS_DONE,
    BackgroundTaskRegistry,
)
from core.updater import is_safe_http_url
from core.version import __author__, __email__, __url__
from core.web_article import extract_url_from_drop_file
from ui.app_runtime import THIRD_PARTY_NAME, THIRD_PARTY_URL, THIRD_PARTY_VERSION, get_user_guide_url
from ui.dialogs import show_themed_message
from ui.pages import (
    PAGE_ABOUT_INDEX,
    PAGE_CONVERTER_INDEX,
    PAGE_FEEDS_INDEX,
    PAGE_LIBRARY_INDEX,
    PAGE_READER_INDEX,
    PAGE_SETTINGS_INDEX,
    PAGE_STYLES_INDEX,
)
from ui.pages.about_page import build_about_page
from ui.pages.converter_page import build_converter_page
from ui.pages.css_page import build_visual_css_page
from ui.pages.feeds_page import build_feeds_page
from ui.pages.library_page import LIB_SOURCE_VIEW_LOCAL, LIB_SOURCE_VIEW_ONLINE, build_library_page
from ui.pages.reader_page import build_reader_page
from ui.pages.refs import get_settings_view_if_built
from ui.pages.settings import build_settings_page, post_bind_settings_page
from ui.shell import (
    ActivityRail,
    BackgroundTasksPopover,
    CommandPaletteDialog,
    UnifiedTitlebar,
    apply_windows_immersive_dark_mode,
    collect_window_commands,
)
from ui.state_snapshot import capture_ui_state, restore_converter_scroll, restore_ui_state
from ui.theme import (
    LEGACY_THEME_MAP,
    ToastNotification,
    build_qpalette_from_qss,
    build_theme_qss_bundle,
    parse_theme_tokens_from_qss,
    refresh_widget_halos,
    resolve_theme_family_and_mode,
)

logger = get_logger("app")
CONVERTER_INSPECTOR_AUTO_COLLAPSE_WIDTH = 1120
CONVERTER_INSPECTOR_AUTO_EXPAND_WIDTH = 1160


def _resolve_show_themed_message():
    """Возвращает show_themed_message с учётом возможного monkeypatch на модуле versto."""
    facade = sys.modules.get("versto")
    if facade is not None:
        fn = getattr(facade, "show_themed_message", None)
        if callable(fn):
            return fn
    return show_themed_message


class MainWindowShellMixin:
    """Миксин UI-оболочки MainWindow: темы, язык, меню, шапка, страницы, тосты и drag-and-drop."""

    def _on_system_appearance_changed(self, *args):
        if getattr(self, "_closing", False) or getattr(self, "_applying_theme", False):
            return
        self.apply_theme(self.app_settings.get("theme", "Modern"), save=False)

    def changeEvent(self, event):
        super().changeEvent(event)
        if getattr(self, "_closing", False):
            return
        if event.type() in (QEvent.Type.PaletteChange, QEvent.Type.ApplicationPaletteChange):
            if not getattr(self, "_applying_theme", False):
                self.apply_theme(self.app_settings.get("theme", "Modern"), save=False)

    def on_header_day_night_toggled(self, mode):
        """Переключение режима оформления (auto / light / dark) из верхнего переключателя."""
        m = str(mode).lower()
        self.app_settings["theme_mode"] = m if m in ("auto", "light", "dark") else "auto"
        valid_families = {val for _, val in get_theme_choices()}
        family = self.app_settings.get("theme_family", "Modern")
        if family not in valid_families:
            family = "Modern"
        self.app_settings["theme_family"] = family
        self.app_settings["theme"] = family
        self.apply_theme(family, save=True, animate=True)

    def apply_theme(self, theme_choice, save=True, animate=False):
        if getattr(self, "_applying_theme", False):
            return
        self._applying_theme = True
        try:
            with trace_action(logger, "ui.theme", choice=theme_choice, save=bool(save)) as tr_act:
                mapped_choice = LEGACY_THEME_MAP.get(theme_choice, theme_choice)
                if mapped_choice in ("Auto", "Авто"):
                    self.app_settings["theme_mode"] = "auto"
                    mapped_choice = self.app_settings.get("theme_family", "Modern")

                valid_keys = {val for _, val in get_theme_choices()}
                if mapped_choice not in valid_keys:
                    mapped_choice = "Modern"

                self.app_settings["theme"] = mapped_choice
                self.app_settings["theme_family"] = mapped_choice
                family = mapped_choice

                mode_setting = str(self.app_settings.get("theme_mode", "auto")).lower()
                if mode_setting not in ("auto", "light", "dark"):
                    mode_setting = "auto"
                    self.app_settings["theme_mode"] = "auto"

                if save:
                    self.save_app_settings()

                settings_view = get_settings_view_if_built(self)
                theme_sel = getattr(settings_view, "theme_selector", None) if settings_view is not None else None
                if theme_sel is not None and theme_sel.get() != mapped_choice:
                    theme_sel.set(mapped_choice)

                eff_family, eff_mode = resolve_theme_family_and_mode(
                    mapped_choice,
                    family,
                    mode_setting,
                )

                if hasattr(self, "theme_toggle"):
                    self.theme_toggle.set_mode(mode_setting)

                bundle = build_theme_qss_bundle(mapped_choice, eff_family, mode_setting)
                qss = bundle.full_qss
                qss_unchanged = (
                    qss == getattr(self, "_current_qss", None)
                    and eff_mode == getattr(self, "_current_eff_mode", None)
                )
                if not qss_unchanged:
                    pal = build_qpalette_from_qss(qss, eff_mode)

                    was_updates = self.updatesEnabled()
                    if was_updates:
                        self.setUpdatesEnabled(False)
                    try:
                        self._theme_revision = int(getattr(self, "_theme_revision", 0)) + 1
                        self._current_theme_bundle = bundle
                        pages = getattr(self, "pages", None)
                        if pages is not None:
                            for i in range(pages.count()):
                                pw = pages.widget(i)
                                if pw is not None and pw.styleSheet():
                                    pw.setStyleSheet("")
                                    pw._applied_theme_rev = -1
                        app_inst = QApplication.instance()
                        if app_inst:
                            app_inst.setPalette(pal)
                            # Сброс предыдущего QSS перед установкой нового исключает каскадный
                            # реполиш QStyleSheetStyle->QStyleSheetStyle в Qt 6 (~3.5x быстрее).
                            if app_inst.styleSheet():
                                app_inst.setStyleSheet("")
                            app_inst.setStyleSheet(bundle.global_qss)
                            if self.styleSheet():
                                self.setStyleSheet("")
                        else:
                            if self.styleSheet():
                                self.setStyleSheet("")
                            self.setStyleSheet(bundle.global_qss)
                        self.setPalette(pal)
                        self._current_qss = qss
                        self._current_eff_mode = eff_mode
                        self._current_theme_tokens = parse_theme_tokens_from_qss(qss, eff_mode)
                        pages = getattr(self, "pages", None)
                        if pages is not None:
                            self._ensure_page_theme_synced(pages.currentWidget())
                        pop = getattr(self, "_bg_tasks_popover", None)
                        if pop is not None:
                            try:
                                pop_qss = bundle.dialogs_qss if bundle.is_modular else ""
                                if pop.styleSheet() != pop_qss:
                                    pop.setStyleSheet(pop_qss)
                            except RuntimeError:
                                self._bg_tasks_popover = None
                        refresh_widget_halos(self, qss, eff_mode)
                        if sys.platform == "win32":
                            apply_windows_immersive_dark_mode(self, eff_mode == "dark")
                        if hasattr(self, "_refresh_reader_highlights_everywhere"):
                            self._refresh_reader_highlights_everywhere()
                        if hasattr(self, "_refresh_reader_folder_tree_icons"):
                            self._refresh_reader_folder_tree_icons()
                        if hasattr(self, "_sync_library_source_combos"):
                            self._sync_library_source_combos()
                        cur_lib_book = getattr(self, "_lib_current_book", None)
                        if cur_lib_book is not None and hasattr(self, "_render_book_details_html"):
                            self._render_book_details_html(
                                cur_lib_book,
                                details=getattr(self, "_lib_current_book_details", None),
                            )
                        if hasattr(self, "_rerender_feeds_reader"):
                            self._rerender_feeds_reader()
                    finally:
                        if was_updates:
                            self.setUpdatesEnabled(True)
                else:
                    pages = getattr(self, "pages", None)
                    if pages is not None:
                        self._ensure_page_theme_synced(pages.currentWidget())
                tr_act.set(family=eff_family, mode=eff_mode, changed=not qss_unchanged)
        finally:
            self._applying_theme = False

    def _page_qss_key(self, page_widget) -> str | None:
        if page_widget is None:
            return None
        if page_widget is getattr(self, "page_converter", None):
            return "converter"
        if page_widget is getattr(self, "page_css", None):
            return "styles"
        if page_widget is getattr(self, "page_library", None):
            return "library"
        if page_widget is getattr(self, "page_feeds", None):
            return "feeds"
        if page_widget is getattr(self, "page_settings", None):
            return "settings"
        return None

    def _ensure_page_theme_synced(self, page_widget) -> None:
        """Лениво применяет страничный QSS-модуль к виджету страницы при смене темы или вкладки."""
        if page_widget is None:
            return
        bundle = getattr(self, "_current_theme_bundle", None)
        if bundle is None:
            return
        rev = int(getattr(self, "_theme_revision", 0))
        if getattr(page_widget, "_applied_theme_rev", -1) == rev:
            return
        key = self._page_qss_key(page_widget)
        target_qss = bundle.pages.get(key, "") if (bundle.is_modular and key) else ""
        if page_widget.styleSheet() != target_qss:
            if page_widget.styleSheet():
                page_widget.setStyleSheet("")
            page_widget.setStyleSheet(target_qss)
        page_widget._applied_theme_rev = rev

    def _refresh_halos(self):
        refresh_widget_halos(
            self,
            getattr(self, "_current_qss", ""),
            getattr(self, "_current_eff_mode", "dark"),
        )

    def setup_menubar(self):
        menubar = self.menuBar()
        menubar.clear()
        file_menu = menubar.addMenu(tr("menu.file"))
        act_add_files = file_menu.addAction(tr("menu.add_files"))
        act_add_files.setShortcut(QKeySequence.StandardKey.Open)
        act_add_files.triggered.connect(self.load_files)
        act_add_url = file_menu.addAction(tr("menu.add_url"))
        act_add_url.setShortcut(QKeySequence("Ctrl+Shift+U"))
        act_add_url.triggered.connect(lambda: self.open_web_article_dialog())
        file_menu.addSeparator()
        act_clear = file_menu.addAction(tr("menu.clear_queue"))
        act_clear.triggered.connect(self.clear_list)

        edit_menu = menubar.addMenu(tr("menu.edit"))
        if hasattr(self, "undo_stack"):
            act_undo = self.undo_stack.createUndoAction(self, tr("menu.undo"))
            act_undo.setShortcuts(QKeySequence.StandardKey.Undo)
            edit_menu.addAction(act_undo)
            act_redo = self.undo_stack.createRedoAction(self, tr("menu.redo"))
            act_redo.setShortcuts(QKeySequence.StandardKey.Redo)
            edit_menu.addAction(act_redo)

        view_menu = menubar.addMenu(tr("menu.view"))
        mode_group = QActionGroup(self)
        mode_group.setExclusive(True)
        cur_mode = normalize_ui_mode(getattr(self, "app_settings", {}).get("ui_mode", UI_MODE_STUDIO))
        self._act_ui_mode_basic = view_menu.addAction(tr("menu.ui_mode_basic"))
        self._act_ui_mode_basic.setCheckable(True)
        self._act_ui_mode_basic.setChecked(cur_mode == UI_MODE_BASIC)
        self._act_ui_mode_basic.triggered.connect(
            lambda checked=False: self.apply_ui_mode(UI_MODE_BASIC, save=True, notify_watch=True)
        )
        mode_group.addAction(self._act_ui_mode_basic)

        self._act_ui_mode_studio = view_menu.addAction(tr("menu.ui_mode_studio"))
        self._act_ui_mode_studio.setCheckable(True)
        self._act_ui_mode_studio.setChecked(cur_mode == UI_MODE_STUDIO)
        self._act_ui_mode_studio.triggered.connect(
            lambda checked=False: self.apply_ui_mode(UI_MODE_STUDIO, save=True, notify_watch=False)
        )
        mode_group.addAction(self._act_ui_mode_studio)

        help_menu = menubar.addMenu(tr("menu.help"))
        act_docs = help_menu.addAction(tr("menu.user_guide"))
        act_docs.setShortcut(QKeySequence.StandardKey.HelpContents)
        act_docs.triggered.connect(self.open_user_guide)
        act_wizard = help_menu.addAction(tr("menu.setup_wizard"))
        act_wizard.triggered.connect(lambda: self.open_first_run_wizard(is_first_run=False))
        help_menu.addSeparator()
        act_check_updates = help_menu.addAction(tr("menu.check_updates"))
        act_check_updates.triggered.connect(lambda: self.check_for_updates(manual=True))
        help_menu.addSeparator()
        act_about = help_menu.addAction(tr("menu.about", app=self.app_name))
        act_about.triggered.connect(lambda: self.switch_page(PAGE_ABOUT_INDEX))

    def _apply_converter_column_visibility(self):
        conv_view = getattr(getattr(self, "views", None), "converter", None)
        table = conv_view.table if conv_view is not None else None
        if table is None:
            return
        from ui.pages.converter_page import BASIC_CONVERTER_HIDDEN_COLUMNS, CONVERTER_COLUMN_KEYS

        basic = is_basic_ui_mode(getattr(self, "app_settings", None))
        header = table.horizontalHeader()
        if basic:
            hidden_set = set(BASIC_CONVERTER_HIDDEN_COLUMNS)
            for col_idx, col_key in enumerate(CONVERTER_COLUMN_KEYS):
                table.setColumnHidden(col_idx, col_key in hidden_set)
            header.setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)
        else:
            raw_hidden = (getattr(self, "app_settings", None) or {}).get("converter_hidden_columns", [])
            hidden_set = {str(k) for k in raw_hidden} if isinstance(raw_hidden, list) else set()
            if len(hidden_set & set(CONVERTER_COLUMN_KEYS)) >= len(CONVERTER_COLUMN_KEYS):
                hidden_set.clear()
            for col_idx, col_key in enumerate(CONVERTER_COLUMN_KEYS):
                table.setColumnHidden(col_idx, col_key in hidden_set)
            header.setSectionResizeMode(6, QHeaderView.ResizeMode.Interactive)
        table.viewport().update()

    def _on_converter_splitter_moved(self) -> None:
        if getattr(self, "_closing", False):
            return
        conv_view = getattr(getattr(self, "views", None), "converter", None)
        conv_sp = getattr(conv_view, "converter_splitter", None) if conv_view is not None else None
        if conv_sp is None or not isinstance(getattr(self, "app_settings", None), dict):
            return
        try:
            self.app_settings["converter_splitter_state"] = self._encode_qt_state(conv_sp.saveState())
        except Exception:
            return
        if hasattr(self, "_schedule_settings_save"):
            self._schedule_settings_save(update_fbc_config=False)

    def _update_responsive_converter_inspector(self, width: int | None = None) -> None:
        if getattr(self, "_closing", False):
            return
        w = int(self.width() if width is None else width)
        if w <= 0:
            return
        was_auto = bool(getattr(self, "_converter_inspector_auto_collapsed", False))
        if w < CONVERTER_INSPECTOR_AUTO_COLLAPSE_WIDTH:
            if not was_auto:
                self._converter_inspector_auto_collapsed = True
                self._sync_converter_cover_panel_visibility()
        elif w >= CONVERTER_INSPECTOR_AUTO_EXPAND_WIDTH:
            changed = was_auto or bool(getattr(self, "_converter_inspector_manual_open_narrow", False))
            self._converter_inspector_auto_collapsed = False
            self._converter_inspector_manual_open_narrow = False
            if changed:
                self._sync_converter_cover_panel_visibility()

    def _sync_converter_cover_panel_visibility(self):
        conv_view = getattr(getattr(self, "views", None), "converter", None)
        panel = conv_view.converter_cover_panel if conv_view is not None else None
        table = conv_view.table if conv_view is not None else None
        settings = getattr(self, "app_settings", None) or {}
        basic = is_basic_ui_mode(settings)
        user_collapsed = str(settings.get("converter_inspector_collapsed", "false")).lower() == "true"
        auto_collapsed = bool(getattr(self, "_converter_inspector_auto_collapsed", False))
        manual_open_narrow = bool(getattr(self, "_converter_inspector_manual_open_narrow", False))
        effective_collapsed = user_collapsed or (auto_collapsed and not manual_open_narrow)
        if panel is not None:
            has_rows = table.rowCount() > 0 if table is not None else False
            panel.setVisible((not effective_collapsed) and ((not basic) or has_rows))
        if conv_view is not None:
            conv_view.btn_cover_studio.setVisible(not basic)
            if not basic:
                conv_view.btn_reset_cover.setVisible(True)
            conv_view.converter_inspector.sync_batch_settings()
            conv_view.converter_inspector.relayout_cover_buttons()
        self._sync_titlebar_panel_toggles()

    def apply_ui_mode(self, mode, *, save=True, notify_watch=False):
        """Мгновенно и неразрушительно переключает режим интерфейса («Базовый» / «Студия»)."""
        prev_mode = normalize_ui_mode(self.app_settings.get("ui_mode", UI_MODE_STUDIO))
        target_mode = normalize_ui_mode(mode)
        debug_event(logger, "ui.mode", prev=prev_mode, target=target_mode, save=bool(save))
        self.app_settings["ui_mode"] = target_mode
        if save and hasattr(self, "save_app_settings"):
            self.save_app_settings()

        basic = is_basic_ui_mode(self.app_settings)

        settings_view = get_settings_view_if_built(self)
        sel = getattr(settings_view, "ui_mode_selector", None) if settings_view is not None else None
        if sel is not None and sel.get() != target_mode:
            sel.set(target_mode)

        for act, is_target in (
            (getattr(self, "_act_ui_mode_basic", None), target_mode == UI_MODE_BASIC),
            (getattr(self, "_act_ui_mode_studio", None), target_mode == UI_MODE_STUDIO),
        ):
            if act is not None:
                act.blockSignals(True)
                act.setChecked(is_target)
                act.blockSignals(False)

        conv_view = getattr(getattr(self, "views", None), "converter", None)
        if conv_view is not None:
            for w in (
                conv_view.btn_lan_server,
                conv_view.status_filter_combo,
                conv_view.chk_skip_existing,
                conv_view.btn_undo,
                conv_view.btn_redo,
            ):
                w.setVisible(not basic)

        css_view = getattr(getattr(self, "views", None), "css", None)
        if css_view is not None:
            for attr in (
                "css_extra_card",
                "css_images_card",
                "css_vignettes_card",
                "css_code_card",
            ):
                w = getattr(css_view, attr, None)
                if w is not None:
                    w.setVisible(not basic)

            css_hint = getattr(css_view, "css_basic_studio_hint_card", None)
            if css_hint is not None:
                css_hint.setVisible(basic)

            tabs = getattr(css_view, "styles_center_tabs", None)
            if tabs is not None and hasattr(tabs, "set_option_visible"):
                was_on_css = tabs.get() == "css"
                tabs.set_option_visible("css", not basic)
                if basic and was_on_css and hasattr(self, "on_styles_center_tab_changed"):
                    self.on_styles_center_tab_changed("basic")

        self._apply_converter_column_visibility()
        self._sync_converter_cover_panel_visibility()

        if hasattr(self, "_update_selection_action_bar") and hasattr(self, "_get_active_visible_rows"):
            active_rows = self._get_active_visible_rows()
            self._update_selection_action_bar(active_rows)
            if hasattr(self, "_update_cover_preview_for_rows"):
                sel_rows = self._get_selected_visible_rows() if hasattr(self, "_get_selected_visible_rows") else []
                self._update_cover_preview_for_rows(sel_rows or active_rows)

        if hasattr(self, "refresh_settings_visibility"):
            self.refresh_settings_visibility()

        if hasattr(self, "refresh_tray_menu"):
            self.refresh_tray_menu()

        if notify_watch and basic and prev_mode != UI_MODE_BASIC:
            watch_rules = self.app_settings.get("watch_folders") or []
            if any(isinstance(r, dict) and r.get("enabled") for r in watch_rules):
                self.show_toast(tr("settings.toast_basic_watch_active"), kind="info", timeout_ms=7000)

    def open_user_guide(self):
        url = get_user_guide_url(LOCALE.lang_code)
        if is_safe_http_url(url, allow_relative=False, require_https=True):
            webbrowser.open(url)

    @staticmethod
    def _resolve_target_language_code(lang_code: str) -> str:
        """Нормализует код языка аналогично LOCALE.set_language() без переключения локали."""
        available = {code for _, code in LOCALE.discover_locales()}
        if lang_code in available:
            return lang_code
        return LOCALE.detect_system_language()

    def _ensure_pending_language_timer(self) -> QTimer:
        timer = getattr(self, "_pending_language_timer", None)
        if timer is None:
            timer = QTimer(self)  # type: ignore[arg-type]
            timer.setInterval(500)
            timer.timeout.connect(self._try_apply_pending_language)
            self._pending_language_timer = timer
        return timer

    def _stop_pending_language_timer(self) -> None:
        timer = getattr(self, "_pending_language_timer", None)
        if timer is not None:
            try:
                timer.stop()
            except RuntimeError:
                pass

    def cancel_pending_language(self, notify: bool = True) -> None:
        """Отменяет отложенную смену языка и возвращает выбор в настройках к активной локали."""
        pending = getattr(self, "_pending_language", None)
        should_save = bool(getattr(self, "_pending_language_save", True))
        self._pending_language = None
        self._pending_language_save = False
        self._stop_pending_language_timer()
        if not pending:
            return
        if isinstance(getattr(self, "app_settings", None), dict):
            self.app_settings["language"] = LOCALE.lang_code
            if should_save and hasattr(self, "save_app_settings"):
                self.save_app_settings()
        settings_view = get_settings_view_if_built(self)
        lang_sel = getattr(settings_view, "lang_selector", None) if settings_view is not None else None
        if lang_sel is not None:
            try:
                if lang_sel.get() != LOCALE.lang_code:
                    lang_sel.set(LOCALE.lang_code)
            except RuntimeError:
                pass
        if notify and not getattr(self, "_closing", False):
            self.show_toast(tr("settings.toast_language_deferred_cancelled"), kind="info", timeout_ms=4000)

    def _try_apply_pending_language(self) -> None:
        """Применяет отложенный язык, как только завершатся фоновые задачи и закроются модальные окна."""
        if getattr(self, "_closing", False) or getattr(self, "_applying_language", False):
            return
        target = getattr(self, "_pending_language", None)
        if not target:
            self._stop_pending_language_timer()
            return
        if self._has_blocking_workers():
            return
        if QApplication.activeModalWidget() is not None:
            return
        self._pending_language = None
        self._pending_language_save = False
        self._stop_pending_language_timer()
        if target == LOCALE.lang_code:
            return
        self.apply_language(target, save=False, _from_deferred=True)

    def apply_language(self, lang_code, save=True, _from_deferred=False):
        if getattr(self, "_closing", False) or getattr(self, "_applying_language", False):
            return
        target_lang = self._resolve_target_language_code(lang_code)
        if self._has_blocking_workers():
            if target_lang == LOCALE.lang_code:
                if getattr(self, "_pending_language", None):
                    self.cancel_pending_language(notify=True)
                return
            self._pending_language = target_lang
            self._pending_language_save = bool(save)
            self.app_settings["language"] = target_lang
            if save and hasattr(self, "save_app_settings"):
                self.save_app_settings()
            self._ensure_pending_language_timer().start()
            logger.info("Смена языка на '%s' отложена до завершения фоновых задач", target_lang)
            self.show_toast(
                tr("settings.toast_language_deferred"),
                kind="info",
                timeout_ms=6500,
                action_text=tr("common.toast_undo"),
                action_callback=self.cancel_pending_language,
            )
            return
        self._pending_language = None
        self._pending_language_save = False
        self._stop_pending_language_timer()
        self._applying_language = True
        with trace_action(logger, "ui.language", target=target_lang, deferred=bool(_from_deferred)):
            try:
                LOCALE.set_language(target_lang)
                self.app_settings["language"] = LOCALE.lang_code
                if save:
                    self.save_app_settings()

                snap = capture_ui_state(self)
                self._save_ui_layout_state()
                self.setWindowTitle(f"{self.app_name} v{self.app_version}")
                self.setup_menubar()
                self.create_widgets()
                self._update_undo_redo_ui()
                restore_ui_state(self, snap)
                self._repopulate_table_from_files_data(
                    snap.converter_selected_id,
                    checked_ids=snap.converter_checked_ids,
                )
                restore_converter_scroll(self, snap)
                self.load_and_parse_css_to_gui()
                self.apply_theme(self.app_settings.get("theme", "Modern"), save=False)
                self.switch_page(snap.active_page)
                self.refresh_preview()
                if hasattr(self, "refresh_tray_menu"):
                    self.refresh_tray_menu()
                if _from_deferred:
                    self.show_toast(tr("settings.toast_language_applied"), kind="success", timeout_ms=4500)
            finally:
                self._applying_language = False

    def _show_startup_migration_toast(self):
        report = getattr(self, "_startup_migration_report", None)
        if getattr(self, "_closing", False) or report is None or not report.has_user_visible_changes():
            return
        self.show_toast(
            report.format_summary(tr),
            kind="info",
            timeout_ms=9000,
            action_text=tr("migration.btn_details"),
            action_callback=self._show_migration_report_dialog,
        )

    def _show_migration_report_dialog(self):
        report = getattr(self, "_startup_migration_report", None)
        if report is None:
            return
        _resolve_show_themed_message()(
            self, tr("migration.details_title"), report.format_details(tr), "info"
        )

    def show_toast(self, text, kind="success", timeout_ms=4500, action_text=None, action_callback=None):
        """Показывает неблокирующее уведомление в правом нижнем углу окна."""
        if getattr(self, "_closing", False):
            return
        parent = self.centralWidget() or self
        toast = getattr(self, "_toast_widget", None)
        if toast is None or toast.parentWidget() is not parent:
            toast = ToastNotification(parent)
            self._toast_widget = toast
        toast.show_message(
            text,
            kind=kind,
            timeout_ms=timeout_ms,
            action_text=action_text,
            action_callback=action_callback,
        )

    def _build_drop_overlay(self, central):
        overlay = QFrame(central)
        overlay.setObjectName("DropOverlay")
        overlay.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        overlay.setVisible(False)
        ov_lay = QVBoxLayout(overlay)
        ov_lay.setAlignment(Qt.AlignmentFlag.AlignCenter)

        card = QFrame(overlay)
        card.setObjectName("DropOverlayCard")
        card_lay = QVBoxLayout(card)
        card_lay.setContentsMargins(28, 22, 28, 22)
        card_lay.setSpacing(6)
        card_lay.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._drop_overlay_title = QLabel(tr("converter.drop_books_title"), card)
        self._drop_overlay_title.setObjectName("DropOverlayTitle")
        self._drop_overlay_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_lay.addWidget(self._drop_overlay_title)

        self._drop_overlay_desc = QLabel(tr("converter.drop_books_desc"), card)
        self._drop_overlay_desc.setObjectName("DropOverlayDesc")
        self._drop_overlay_desc.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._drop_overlay_desc.setWordWrap(True)
        card_lay.addWidget(self._drop_overlay_desc)

        ov_lay.addWidget(card)
        self._drop_overlay = overlay
        return overlay

    def _show_drop_overlay(self, has_books: bool, has_fonts: bool, has_url: bool = False):
        overlay = getattr(self, "_drop_overlay", None)
        central = self.centralWidget()
        if overlay is None or central is None:
            return
        if has_fonts and has_books:
            title_key, desc_key = "converter.drop_mixed_title", "converter.drop_mixed_desc"
        elif has_fonts:
            title_key, desc_key = "converter.drop_fonts_title", "converter.drop_fonts_desc"
        elif has_url and not has_books and not has_fonts:
            title_key, desc_key = "converter.drop_url_title", "converter.drop_url_desc"
        else:
            title_key, desc_key = "converter.drop_books_title", "converter.drop_books_desc"
        self._drop_overlay_title.setText(tr(title_key))
        self._drop_overlay_desc.setText(tr(desc_key))
        overlay.setGeometry(central.rect())
        overlay.show()
        overlay.raise_()

    def _hide_drop_overlay(self):
        overlay = getattr(self, "_drop_overlay", None)
        if overlay is not None:
            overlay.hide()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        central = self.centralWidget()
        overlay = getattr(self, "_drop_overlay", None)
        if overlay is not None and central is not None:
            overlay.setGeometry(central.rect())
        toast = getattr(self, "_toast_widget", None)
        if toast is not None and toast.isVisible():
            toast.reposition()
        self._update_responsive_converter_inspector(self.width())

    def dragEnterEvent(self, event: QDragEnterEvent):
        if event.mimeData().hasUrls():
            has_books = False
            has_fonts = False
            has_url = False
            for url in event.mimeData().urls():
                p = url.toLocalFile()
                if not p:
                    if url.scheme().lower() in ("http", "https"):
                        has_url = True
                    continue
                low = p.lower()
                if os.path.isfile(p) and low.endswith((".webloc", ".url")):
                    has_url = True
                elif os.path.isfile(p) and low.endswith(VALID_FONT_EXTENSIONS):
                    has_fonts = True
                elif os.path.isdir(p) or low.endswith(SUPPORTED_BOOK_EXTENSIONS):
                    has_books = True
            if has_books or has_fonts or has_url:
                self._show_drop_overlay(has_books, has_fonts, has_url=has_url)
                event.acceptProposedAction()
                return

    def dragLeaveEvent(self, event):
        self._hide_drop_overlay()
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent):
        self._hide_drop_overlay()
        dropped_urls: list[str] = []
        paths = []
        for u in event.mimeData().urls():
            p = u.toLocalFile()
            if not p:
                if u.scheme().lower() in ("http", "https"):
                    s = u.toString().strip()
                    if s and s not in dropped_urls:
                        dropped_urls.append(s)
                continue
            if os.path.isfile(p) and p.lower().endswith((".webloc", ".url")):
                extracted = extract_url_from_drop_file(p)
                if extracted and extracted not in dropped_urls:
                    dropped_urls.append(extracted)
                continue
            paths.append(p)
        font_paths = [p for p in paths if os.path.isfile(p) and p.lower().endswith(VALID_FONT_EXTENSIONS)]
        book_paths = [p for p in paths if p not in font_paths]
        debug_event(logger, "ui.drop", books=len(book_paths), fonts=len(font_paths), urls=len(dropped_urls))
        if font_paths:
            self._install_font_files(font_paths)
        if book_paths:
            self.process_files(book_paths)
        if len(dropped_urls) == 1:
            QTimer.singleShot(0, lambda u=dropped_urls[0]: self.open_web_article_dialog(initial_url=u))
        elif len(dropped_urls) > 1:
            QTimer.singleShot(0, lambda us=list(dropped_urls): self.open_web_article_dialog(initial_urls=us))

    def create_widgets(self):
        self._detach_preview_native_view()
        self._toast_widget = None
        self._drop_overlay = None
        central = QWidget()
        central.setObjectName("MainContainer")
        central.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setCentralWidget(central)
        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        self.unified_titlebar = UnifiedTitlebar(
            app_name=self.app_name,
            icons_dir=getattr(self, "icons_dir", ""),
            on_theme_toggled=self.on_header_day_night_toggled,
            parent=central,
        )
        self.lbl_app_logo = self.unified_titlebar.lbl_app_logo
        self.lbl_app_title = self.unified_titlebar.lbl_app_title
        self.theme_toggle = self.unified_titlebar.theme_toggle
        self.unified_titlebar.command_palette_requested.connect(self.open_command_palette)
        self.unified_titlebar.toggle_left_panel_requested.connect(self.toggle_active_left_panel)
        self.unified_titlebar.toggle_right_panel_requested.connect(self.toggle_active_right_panel)
        root_layout.addWidget(self.unified_titlebar, 0)

        body_layout = QHBoxLayout()
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)

        self.activity_rail = ActivityRail(parent=central)
        self.nav_buttons = self.activity_rail.nav_buttons
        self.btn_about_icon = self.activity_rail.btn_about_icon
        self.btn_bg_tasks = self.activity_rail.btn_bg_tasks
        self.activity_rail.page_requested.connect(self.switch_page)
        self.activity_rail.bg_tasks_requested.connect(self._on_bg_tasks_rail_clicked)
        body_layout.addWidget(self.activity_rail, 0)

        content_host = QWidget(central)
        content_host.setObjectName("ShellContentHost")
        content_host.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        content_layout = QVBoxLayout(content_host)
        content_layout.setContentsMargins(16, 12, 16, 14)
        content_layout.setSpacing(0)

        self.pages = QStackedWidget(content_host)
        self.pages.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        content_layout.addWidget(self.pages, 1)
        body_layout.addWidget(content_host, 1)
        root_layout.addLayout(body_layout, 1)

        self.page_converter = QWidget()
        converter_refs = build_converter_page(self, self.page_converter)
        if hasattr(self, "app_context") and self.app_context is not None:
            self.app_context.views.converter = converter_refs
        elif hasattr(self, "views") and self.views is not None:
            self.views.converter = converter_refs
        self.pages.addWidget(self.page_converter)

        self.page_css = QWidget()
        css_refs = build_visual_css_page(self, self.page_css)
        if hasattr(self, "app_context") and self.app_context is not None:
            self.app_context.views.css = css_refs
        elif hasattr(self, "views") and self.views is not None:
            self.views.css = css_refs
        self.pages.addWidget(self.page_css)

        self.page_settings = QWidget()
        if not getattr(self, "_settings_active_category", None):
            self._settings_active_category = "general"
        self._settings_page_built = False
        self._building_settings_page = False
        views_holder = (
            self.app_context.views
            if (hasattr(self, "app_context") and self.app_context is not None)
            else getattr(self, "views", None)
        )
        if views_holder is not None:
            views_holder.settings = None
            if hasattr(views_holder, "set_settings_factory"):
                views_holder.set_settings_factory(self._ensure_settings_page_built)
        self.pages.addWidget(self.page_settings)

        self.page_about = QWidget()
        about_refs = build_about_page(
            self,
            self.page_about,
            self.app_name,
            self.app_version,
            __author__,
            __email__,
            __url__,
            THIRD_PARTY_NAME,
            getattr(self, "fbc_version", THIRD_PARTY_VERSION) or THIRD_PARTY_VERSION,
            THIRD_PARTY_URL,
            build_number=self.build_number,
        )
        if hasattr(self, "app_context") and self.app_context is not None:
            self.app_context.views.about = about_refs
        elif hasattr(self, "views") and self.views is not None:
            self.views.about = about_refs
        self.pages.addWidget(self.page_about)

        self.page_library = QWidget()
        library_refs = build_library_page(self, self.page_library)
        if hasattr(self, "app_context") and self.app_context is not None:
            self.app_context.views.library = library_refs
        elif hasattr(self, "views") and self.views is not None:
            self.views.library = library_refs
        self.pages.addWidget(self.page_library)

        self.page_reader = QWidget()
        reader_refs = build_reader_page(self, self.page_reader)
        if hasattr(self, "app_context") and self.app_context is not None:
            self.app_context.views.reader = reader_refs
        elif hasattr(self, "views") and self.views is not None:
            self.views.reader = reader_refs
        self.pages.addWidget(self.page_reader)

        self.page_feeds = QWidget()
        feeds_refs = build_feeds_page(self, self.page_feeds)
        if hasattr(self, "app_context") and self.app_context is not None:
            self.app_context.views.feeds = feeds_refs
        elif hasattr(self, "views") and self.views is not None:
            self.views.feeds = feeds_refs
        self.pages.addWidget(self.page_feeds)

        self._build_drop_overlay(central)
        self._update_library_nav_visibility()
        self._update_reader_nav_visibility()
        self.update_convert_button_text()
        self.update_header_status()
        self._restore_widgets_layout_state()
        self.apply_ui_mode(self.app_settings.get("ui_mode", UI_MODE_STUDIO), save=False)
        self._update_responsive_converter_inspector(self.width())
        self._sync_library_inspector_panel_visibility()
        self._sync_titlebar_panel_toggles()
        self._ensure_bg_tasks_registry()
        self._sync_bg_tasks_ui()

    def open_command_palette(self):
        """Открывает модальную палитру команд (Cmd+K / Ctrl+K)."""
        if getattr(self, "_closing", False):
            return
        entries = collect_window_commands(self)
        dlg = CommandPaletteDialog(entries, parent=self)
        bundle = getattr(self, "_current_theme_bundle", None)
        if bundle is not None and bundle.is_modular and bundle.dialogs_qss:
            dlg.setStyleSheet(bundle.dialogs_qss)
        self._active_command_palette = dlg
        try:
            if dlg.exec():
                dlg.execute_selected()
        finally:
            if getattr(self, "_active_command_palette", None) is dlg:
                self._active_command_palette = None
            dlg.deleteLater()

    def _sync_library_inspector_panel_visibility(self):
        settings = getattr(self, "app_settings", None) or {}
        collapsed = str(settings.get("library_inspector_collapsed", "false")).lower() == "true"
        lib_view = getattr(getattr(self, "views", None), "library", None)
        if lib_view is None:
            return
        for attr in ("online_lib_inspector_panel", "lib_inspector_panel"):
            panel = getattr(lib_view, attr, None)
            if panel is not None:
                panel.setVisible(not collapsed)

    def _get_active_library_details_panel(self):
        lib_view = getattr(getattr(self, "views", None), "library", None)
        stack = getattr(lib_view, "lib_source_stack", None) if lib_view is not None else None
        if stack is None:
            return None
        cur = stack.currentIndex()
        if cur == LIB_SOURCE_VIEW_ONLINE:
            return getattr(lib_view, "online_lib_inspector_panel", None) or getattr(
                lib_view, "online_lib_details_frame", None
            )
        if cur == LIB_SOURCE_VIEW_LOCAL:
            return getattr(lib_view, "lib_inspector_panel", None) or getattr(lib_view, "lib_details_frame", None)
        return None

    def _get_active_left_right_panel_state(self) -> tuple[bool, bool, bool, bool]:
        """Возвращает (left_enabled, left_visible, right_enabled, right_visible) для активного раздела."""
        pages = getattr(self, "pages", None)
        idx = pages.currentIndex() if pages is not None else PAGE_CONVERTER_INDEX

        if idx == PAGE_CONVERTER_INDEX:
            conv_view = getattr(getattr(self, "views", None), "converter", None)
            panel = conv_view.converter_cover_panel if conv_view is not None else None
            return (False, False, panel is not None, bool(panel is not None and not panel.isHidden()))

        if idx == PAGE_STYLES_INDEX:
            css_view = getattr(getattr(self, "views", None), "css", None)
            left_pane = getattr(css_view, "styles_left_pane", None) if css_view is not None else None
            left_vis = not bool(getattr(self, "_styles_left_collapsed", False))
            if left_pane is not None and left_pane.isHidden():
                left_vis = False
            right_pane = getattr(css_view, "page_preview", None) if css_view is not None else None
            return (
                left_pane is not None,
                left_vis,
                right_pane is not None,
                bool(right_pane is not None and not right_pane.isHidden()),
            )

        if idx == PAGE_LIBRARY_INDEX:
            lib_view = getattr(getattr(self, "views", None), "library", None)
            stack = getattr(lib_view, "lib_source_stack", None) if lib_view is not None else None
            cur_view = stack.currentIndex() if stack is not None else -1
            left_pane = (
                getattr(lib_view, "lib_left_panel", None)
                if (lib_view is not None and cur_view == LIB_SOURCE_VIEW_LOCAL)
                else None
            )
            right_pane = self._get_active_library_details_panel()
            return (
                left_pane is not None,
                bool(left_pane is not None and not left_pane.isHidden()),
                right_pane is not None,
                bool(right_pane is not None and not right_pane.isHidden()),
            )

        if idx == PAGE_READER_INDEX:
            reader_view = getattr(getattr(self, "views", None), "reader", None)
            splitter = reader_view.reader_splitter if reader_view is not None else None
            left_pane = splitter.widget(0) if splitter is not None and splitter.count() > 1 else None
            return (left_pane is not None, bool(left_pane is not None and not left_pane.isHidden()), False, False)

        if idx == PAGE_FEEDS_INDEX:
            feeds_view = getattr(getattr(self, "views", None), "feeds", None)
            left_pane = getattr(feeds_view, "feeds_left_panel", None) if feeds_view is not None else None
            right_pane = getattr(feeds_view, "feeds_right_panel", None) if feeds_view is not None else None
            return (
                left_pane is not None,
                bool(left_pane is not None and not left_pane.isHidden()),
                right_pane is not None,
                bool(right_pane is not None and not right_pane.isHidden()),
            )

        return (False, False, False, False)

    def _sync_titlebar_panel_toggles(self):
        tb = getattr(self, "unified_titlebar", None)
        if tb is None:
            return
        l_en, l_vis, r_en, r_vis = self._get_active_left_right_panel_state()
        tb.set_panel_toggle_states(
            left_enabled=l_en,
            left_visible=l_vis,
            right_enabled=r_en,
            right_visible=r_vis,
        )

    def toggle_active_left_panel(self):
        r"""Переключает видимость левой панели активного раздела (Ctrl+\ / Cmd+\)."""
        pages = getattr(self, "pages", None)
        idx = pages.currentIndex() if pages is not None else PAGE_CONVERTER_INDEX
        if idx == PAGE_STYLES_INDEX and hasattr(self, "toggle_styles_left_panel"):
            self.toggle_styles_left_panel()
        elif idx == PAGE_LIBRARY_INDEX:
            lib_view = getattr(getattr(self, "views", None), "library", None)
            stack = getattr(lib_view, "lib_source_stack", None) if lib_view is not None else None
            if stack is not None and stack.currentIndex() == LIB_SOURCE_VIEW_LOCAL:
                pane = getattr(lib_view, "lib_left_panel", None)
                if pane is not None:
                    pane.setVisible(pane.isHidden())
        elif idx == PAGE_READER_INDEX:
            reader_view = getattr(getattr(self, "views", None), "reader", None)
            splitter = reader_view.reader_splitter if reader_view is not None else None
            if splitter is not None and splitter.count() > 1:
                pane = splitter.widget(0)
                pane.setVisible(pane.isHidden())
        elif idx == PAGE_FEEDS_INDEX:
            feeds_view = getattr(getattr(self, "views", None), "feeds", None)
            pane = getattr(feeds_view, "feeds_left_panel", None) if feeds_view is not None else None
            if pane is not None:
                now_visible = pane.isHidden()
                pane.setVisible(now_visible)
                if hasattr(self, "app_settings") and isinstance(self.app_settings, dict):
                    self.app_settings["feeds_left_panel_collapsed"] = "false" if now_visible else "true"
                    if hasattr(self, "save_app_settings"):
                        self.save_app_settings()
                if hasattr(self, "_sync_feeds_left_toggle_button"):
                    self._sync_feeds_left_toggle_button()
        self._sync_titlebar_panel_toggles()

    def toggle_active_right_panel(self):
        """Переключает видимость правой панели/инспектора активного раздела (Ctrl+I / Cmd+I)."""
        pages = getattr(self, "pages", None)
        idx = pages.currentIndex() if pages is not None else PAGE_CONVERTER_INDEX
        if idx == PAGE_CONVERTER_INDEX:
            conv_view = getattr(getattr(self, "views", None), "converter", None)
            panel = conv_view.converter_cover_panel if conv_view is not None else None
            if panel is not None:
                now_visible = panel.isHidden()
                if getattr(self, "_converter_inspector_auto_collapsed", False):
                    self._converter_inspector_manual_open_narrow = now_visible
                    if now_visible and isinstance(getattr(self, "app_settings", None), dict):
                        if str(self.app_settings.get("converter_inspector_collapsed", "false")).lower() == "true":
                            self.app_settings["converter_inspector_collapsed"] = "false"
                            if hasattr(self, "save_app_settings"):
                                self.save_app_settings()
                    self._sync_converter_cover_panel_visibility()
                else:
                    panel.setVisible(now_visible)
                    if hasattr(self, "app_settings") and isinstance(self.app_settings, dict):
                        self.app_settings["converter_inspector_collapsed"] = "false" if now_visible else "true"
                        if hasattr(self, "save_app_settings"):
                            self.save_app_settings()
        elif idx == PAGE_STYLES_INDEX:
            css_view = getattr(getattr(self, "views", None), "css", None)
            panel = getattr(css_view, "page_preview", None) if css_view is not None else None
            if panel is not None:
                panel.setVisible(panel.isHidden())
        elif idx == PAGE_LIBRARY_INDEX:
            panel = self._get_active_library_details_panel()
            if panel is not None:
                now_visible = panel.isHidden()
                toggled_any = False
                lib_view = getattr(getattr(self, "views", None), "library", None)
                for attr in ("online_lib_inspector_panel", "lib_inspector_panel"):
                    p = getattr(lib_view, attr, None) if lib_view is not None else None
                    if p is not None:
                        p.setVisible(now_visible)
                        toggled_any = True
                if not toggled_any:
                    panel.setVisible(now_visible)
                if hasattr(self, "app_settings") and isinstance(self.app_settings, dict):
                    self.app_settings["library_inspector_collapsed"] = "false" if now_visible else "true"
                    if hasattr(self, "save_app_settings"):
                        self.save_app_settings()
        elif idx == PAGE_FEEDS_INDEX:
            feeds_view = getattr(getattr(self, "views", None), "feeds", None)
            pane = getattr(feeds_view, "feeds_right_panel", None) if feeds_view is not None else None
            if pane is not None:
                now_visible = pane.isHidden()
                pane.setVisible(now_visible)
                if hasattr(self, "app_settings") and isinstance(self.app_settings, dict):
                    self.app_settings["feeds_right_panel_collapsed"] = "false" if now_visible else "true"
                    if hasattr(self, "save_app_settings"):
                        self.save_app_settings()
        self._sync_titlebar_panel_toggles()

    def _ensure_bg_tasks_registry(self) -> BackgroundTaskRegistry:
        reg = getattr(self, "bg_tasks_registry", None)
        if reg is None:
            reg = BackgroundTaskRegistry()
            reg.subscribe(self._sync_bg_tasks_ui)
            self.bg_tasks_registry = reg
        return reg

    def _collect_active_bg_services(self) -> list[tuple[str, str]]:
        services: list[tuple[str, str]] = []
        if hasattr(self, "is_lan_server_running") and self.is_lan_server_running():
            srv = getattr(self, "_lan_server", None)
            url = str(getattr(srv, "base_url", "") or "")
            services.append((tr("shell.bg_service_lan_running"), url))
        watch_rules = (getattr(self, "app_settings", None) or {}).get("watch_folders") or []
        enabled_watch = [r for r in watch_rules if isinstance(r, dict) and r.get("enabled")]
        if enabled_watch and not getattr(self, "_watch_paused", False):
            names = ", ".join(str(r.get("name") or r.get("folder") or "") for r in enabled_watch[:3])
            services.append((tr("shell.bg_service_watch_running", count=len(enabled_watch)), names))
        clipper_srv = getattr(self, "_clipper_server", None)
        if clipper_srv is not None and getattr(clipper_srv, "is_running", False):
            port = getattr(clipper_srv, "port", "")
            services.append((tr("shell.bg_service_clipper_running", port=port), "127.0.0.1"))
        feed_sched = getattr(self, "_feed_scheduler", None)
        if feed_sched is not None and getattr(feed_sched, "is_running", False):
            services.append((tr("shell.bg_service_feeds_running"), ""))
        return services

    def _sync_bg_tasks_ui(self) -> None:
        if getattr(self, "_closing", False):
            return
        reg = self._ensure_bg_tasks_registry()
        count = reg.active_count
        progress = reg.aggregate_progress()
        lines = list(reg.summary_lines())
        tooltip = "\n".join(lines) if lines else ""
        self.update_bg_tasks_indicator(count, progress=progress, tooltip=tooltip)
        pop = getattr(self, "_bg_tasks_popover", None)
        if pop is not None:
            try:
                if pop.isVisible():
                    pop.refresh()
            except RuntimeError:
                self._bg_tasks_popover = None
        if count == 0 and getattr(self, "_pending_language", None):
            self._try_apply_pending_language()

    def begin_bg_task(
        self,
        task_id: str,
        title: str,
        *,
        detail: str = "",
        progress: float = -1.0,
        cancel_callback=None,
    ):
        """Регистрирует новую активную фоновую задачу и обновляет индикатор в Activity Rail."""
        return self._ensure_bg_tasks_registry().start_task(
            task_id,
            title,
            detail=detail,
            progress=progress,
            cancel_callback=cancel_callback,
        )

    def update_bg_task(
        self,
        task_id: str,
        *,
        title: str | None = None,
        detail: str | None = None,
        progress: float | None = None,
    ):
        """Обновляет прогресс/описание активной фоновой задачи."""
        return self._ensure_bg_tasks_registry().update_task(
            task_id,
            title=title,
            detail=detail,
            progress=progress,
        )

    def finish_bg_task(
        self,
        task_id: str,
        *,
        status: str = TASK_STATUS_DONE,
        detail: str | None = None,
    ):
        """Завершает фоновую задачу и переносит её в историю."""
        return self._ensure_bg_tasks_registry().finish_task(
            task_id,
            status=status,
            detail=detail,
        )

    def _on_bg_tasks_rail_clicked(self):
        btn = getattr(self, "btn_bg_tasks", None)
        if btn is None:
            return
        pop = getattr(self, "_bg_tasks_popover", None)
        if pop is not None:
            try:
                if pop.isVisible():
                    pop.hide()
                    return
            except RuntimeError:
                pop = None
        if pop is None:
            pop = BackgroundTasksPopover(
                self._ensure_bg_tasks_registry(),
                services_provider=self._collect_active_bg_services,
                parent=self,
            )
            self._bg_tasks_popover = pop
        bundle = getattr(self, "_current_theme_bundle", None)
        if bundle is not None:
            pop_qss = bundle.dialogs_qss if bundle.is_modular else ""
            if pop.styleSheet() != pop_qss:
                pop.setStyleSheet(pop_qss)
        pop.show_anchored_to(btn)

    def update_bg_tasks_indicator(self, active_count: int, progress: float = 0.0, tooltip: str = ""):
        """Обновляет индикатор фоновых задач в Activity Rail."""
        btn = getattr(self, "btn_bg_tasks", None)
        if btn is not None and hasattr(btn, "set_tasks_state"):
            btn.set_tasks_state(active_count, progress=progress, tooltip=tooltip)

    def _update_converter_nav_badge(self):
        cnt = len(getattr(self, "files_data", None) or {})
        btn = getattr(self, "nav_buttons", {}).get(PAGE_CONVERTER_INDEX)
        if btn is not None:
            btn.setText(tr("nav.converter"))
            if hasattr(btn, "set_badge_count"):
                btn.set_badge_count(cnt)
        if cnt != getattr(self, "_last_emitted_queue_count", None):
            self._last_emitted_queue_count = cnt
            self.queue_changed.emit(cnt)

    def update_header_status(self):
        self._update_converter_nav_badge()
        if hasattr(self, "update_feeds_nav_badge"):
            self.update_feeds_nav_badge()
        if hasattr(self, "_sync_quick_preset_combos"):
            self._sync_quick_preset_combos(selected_name=self.app_settings.get("active_user_preset", ""))
        if hasattr(self, "_update_device_mismatch_banners"):
            self._update_device_mismatch_banners()
        conv_view = getattr(getattr(self, "views", None), "converter", None)
        if conv_view is not None:
            conv_view.converter_inspector.sync_batch_settings()

    def _ensure_settings_page_built(self):
        """Лениво строит страницу настроек при первом открытии или обращении к views.settings."""
        existing = get_settings_view_if_built(self)
        if getattr(self, "_settings_page_built", False) and existing is not None:
            return existing
        if getattr(self, "_building_settings_page", False):
            return existing
        page = getattr(self, "page_settings", None)
        if page is None:
            return None
        self._building_settings_page = True
        try:
            if not getattr(self, "_settings_active_category", None):
                self._settings_active_category = "general"
            settings_refs = build_settings_page(self, page)
            if hasattr(self, "app_context") and self.app_context is not None:
                self.app_context.views.settings = settings_refs
            elif hasattr(self, "views") and self.views is not None:
                self.views.settings = settings_refs
            self._settings_page_built = True
            post_bind_settings_page(self)
            tokens = getattr(self, "_current_theme_tokens", None)
            watch_delegate = getattr(settings_refs, "watch_table_row_delegate", None)
            if tokens and watch_delegate is not None:
                watch_delegate.set_tokens(tokens)
                watch_tbl = getattr(settings_refs, "watch_table", None)
                if watch_tbl is not None:
                    watch_tbl.viewport().update()
            self._ensure_page_theme_synced(page)
            if getattr(self, "_halos_active", False):
                self._refresh_halos()
            return settings_refs
        finally:
            self._building_settings_page = False

    def switch_page(self, idx):
        debug_event(logger, "ui.page_switch", page_idx=idx)
        rail = getattr(self, "activity_rail", None)
        if rail is not None:
            rail.set_active_page(idx)
        else:
            for i, btn in self.nav_buttons.items():
                is_active = i == idx
                btn.setProperty("active", is_active)
                btn.setObjectName("NavPillActive" if is_active else "NavPill")
                btn.style().unpolish(btn)
                btn.style().polish(btn)
                btn.updateGeometry()
                btn.update()
        if idx == PAGE_SETTINGS_INDEX:
            self._ensure_settings_page_built()
        self._ensure_page_theme_synced(self.pages.widget(idx))
        self.pages.setCurrentIndex(idx)
        if idx == PAGE_STYLES_INDEX:
            if getattr(self, "_preview_dirty", False):
                self.refresh_preview(force=True)
        elif idx == PAGE_LIBRARY_INDEX:
            self.on_library_page_opened()
        elif idx == PAGE_READER_INDEX:
            self.on_reader_page_opened()
        elif idx == PAGE_FEEDS_INDEX:
            if hasattr(self, "on_feeds_page_opened"):
                self.on_feeds_page_opened()
        self._sync_titlebar_panel_toggles()

    def _populate_data_combo(self, cb, options, default_val=None):
        cb.clear()
        for label, val in options:
            cb.addItem(label, val)
        if default_val is not None:
            idx = cb.findData(default_val)
            if idx >= 0:
                cb.setCurrentIndex(idx)

    def _set_combo_by_data(self, cb, val, legacy_map=None):
        if not val:
            return
        s_val = str(val).strip()
        if legacy_map and s_val in legacy_map:
            s_val = legacy_map[s_val]
        idx = cb.findData(s_val)
        if idx >= 0:
            cb.setCurrentIndex(idx)
        else:
            cb.setCurrentText(s_val)

    def _get_combo_data(self, cb, default=""):
        data = cb.currentData()
        return data if data is not None else (cb.currentText() or default)
