"""Диалоговые окна вкладки «Периодика»: добавление подписки, рецепты и менеджер дайджестов."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from PyQt6.QtCore import Qt, QTime
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from core.i18n import tr
from core.user_state_feeds import (
    DEFAULT_DIGEST_MAX_ARTICLES,
    MAX_DIGEST_ARTICLES_LIMIT,
    DigestRecipe,
    WebFeed,
)
from core.workers import stop_qthread_safely
from core.workers.feed_workers import FeedDiscoverWorker
from ui.dialogs.common import apply_themed_dialog_style, bind_dialog_submit_shortcut
from ui.theme import BadgeButton, PillSelector

_FEED_KINDS: tuple[tuple[str, str], ...] = (
    ("RSS", "rss"),
    ("Atom", "atom"),
    ("Substack", "substack"),
)

_SCHEDULE_KINDS: tuple[tuple[str, str], ...] = (
    ("feeds.sched_daily", "daily"),
    ("feeds.sched_weekly", "weekly"),
    ("feeds.sched_interval_hours", "interval_hours"),
    ("feeds.sched_on_count", "on_count"),
    ("feeds.sched_manual", "manual"),
)

_WEEKDAY_KEYS: tuple[str, ...] = (
    "feeds.weekday_mon",
    "feeds.weekday_tue",
    "feeds.weekday_wed",
    "feeds.weekday_thu",
    "feeds.weekday_fri",
    "feeds.weekday_sat",
    "feeds.weekday_sun",
)

_DELIVERY_CHANNELS: tuple[tuple[str, str], ...] = (
    ("feeds.delivery_usb_pending", "usb_pending"),
    ("feeds.delivery_none", "none"),
    ("feeds.delivery_email", "email"),
    ("feeds.delivery_webdav", "webdav"),
    ("feeds.delivery_koreader", "koreader"),
    ("feeds.delivery_sftp", "sftp"),
    ("feeds.delivery_remarkable", "remarkable"),
    ("feeds.delivery_opds_only", "opds_only"),
)

_POST_DELIVERY_STATES: tuple[tuple[str, str], ...] = (
    ("feeds.post_state_delivered", "delivered"),
    ("feeds.post_state_archived", "archived"),
    ("feeds.post_state_keep", "keep"),
)

_OUTPUT_FORMATS: tuple[tuple[str, str], ...] = (
    ("feeds.fmt_default", ""),
    ("FB2", "fb2"),
    ("EPUB", "epub"),
    ("KEPUB", "kepub"),
    ("AZW3", "azw3"),
    ("KFX", "kfx"),
    ("PDF", "pdf"),
)


def _normalize_url_input(raw: str) -> str:
    val = str(raw or "").strip()
    if not val:
        return ""
    if "://" not in val:
        return f"https://{val}"
    return val


def _safe_json_dict(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


class AddFeedDialog(QDialog):
    """Диалог добавления RSS / Atom / Substack подписки с асинхронным автообнаружением."""

    def __init__(
        self,
        parent=None,
        *,
        existing_folders: Sequence[str] | None = None,
        fetcher=None,
        initial_url: str = "",
    ) -> None:
        super().__init__(parent)
        self._fetcher = fetcher
        self._discover_worker: FeedDiscoverWorker | None = None
        self._discovered: list[Any] = []
        self._selected_site_url: str = ""

        self.setWindowTitle(tr("feeds.dlg_add_feed_title"))
        self.setModal(True)
        self.setMinimumWidth(520)
        apply_themed_dialog_style(self, parent)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 16)
        root.setSpacing(12)

        card = QFrame(self)
        card.setObjectName("SectionCard")
        c_lay = QVBoxLayout(card)
        c_lay.setContentsMargins(16, 14, 16, 14)
        c_lay.setSpacing(10)

        lbl_intro = QLabel(tr("feeds.dlg_add_feed_prompt"), card)
        lbl_intro.setObjectName("RowDesc")
        lbl_intro.setWordWrap(True)
        c_lay.addWidget(lbl_intro)

        # Строка URL + кнопка «Найти»
        url_row = QHBoxLayout()
        url_row.setSpacing(8)
        self.url_edit = QLineEdit(str(initial_url or "").strip(), card)
        self.url_edit.setObjectName("add_feed_url_edit")
        self.url_edit.setPlaceholderText(tr("feeds.ph_add_feed_url"))
        self.url_edit.returnPressed.connect(self.start_discovery)
        url_row.addWidget(self.url_edit, 1)

        self.btn_discover = QPushButton(tr("feeds.btn_discover_feed"), card)
        self.btn_discover.setObjectName("btn_add_feed_discover")
        self.btn_discover.setProperty("variant", "secondary")
        self.btn_discover.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_discover.clicked.connect(self.start_discovery)
        url_row.addWidget(self.btn_discover)
        c_lay.addLayout(url_row)

        self.lbl_status = QLabel("", card)
        self.lbl_status.setObjectName("RowDesc")
        self.lbl_status.setWordWrap(True)
        c_lay.addWidget(self.lbl_status)

        # Список найденных лент
        self.lbl_found = QLabel(tr("feeds.lbl_discovered_feeds"), card)
        self.lbl_found.setObjectName("RowDesc")
        self.lbl_found.setVisible(False)
        c_lay.addWidget(self.lbl_found)

        self.discovered_list = QListWidget(card)
        self.discovered_list.setObjectName("add_feed_discovered_list")
        self.discovered_list.setMaximumHeight(120)
        self.discovered_list.setVisible(False)
        self.discovered_list.currentRowChanged.connect(self._on_discovered_row_changed)
        c_lay.addWidget(self.discovered_list)

        # Поля редактирования параметров подписки
        form = QFormLayout()
        form.setSpacing(8)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        self.feed_url_edit = QLineEdit(str(initial_url or "").strip(), card)
        self.feed_url_edit.setObjectName("add_feed_direct_url_edit")
        self.feed_url_edit.setPlaceholderText("https://example.com/feed.xml")
        form.addRow(tr("feeds.lbl_feed_url"), self.feed_url_edit)

        self.title_edit = QLineEdit("", card)
        self.title_edit.setObjectName("add_feed_title_edit")
        self.title_edit.setPlaceholderText(tr("feeds.ph_feed_title"))
        form.addRow(tr("feeds.lbl_feed_title"), self.title_edit)

        self.folder_combo = QComboBox(card)
        self.folder_combo.setObjectName("add_feed_folder_combo")
        self.folder_combo.setEditable(True)
        self.folder_combo.addItem("")
        seen_folders: set[str] = set()
        for folder in existing_folders or ():
            clean = str(folder or "").strip()
            if clean and clean not in seen_folders:
                seen_folders.add(clean)
                self.folder_combo.addItem(clean)
        form.addRow(tr("feeds.lbl_feed_folder"), self.folder_combo)

        self.kind_combo = QComboBox(card)
        self.kind_combo.setObjectName("add_feed_kind_combo")
        for label, val in _FEED_KINDS:
            self.kind_combo.addItem(label, val)
        form.addRow(tr("feeds.lbl_feed_kind"), self.kind_combo)

        c_lay.addLayout(form)
        root.addWidget(card)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self.btn_cancel = QPushButton(tr("common.cancel"), self)
        self.btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_cancel.clicked.connect(self.reject)
        btn_row.addWidget(self.btn_cancel)

        self.btn_add = QPushButton(tr("feeds.btn_add_feed_confirm"), self)
        self.btn_add.setObjectName("AccentButton")
        self.btn_add.setProperty("variant", "primary")
        self.btn_add.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_add.setDefault(True)
        self.btn_add.clicked.connect(self._on_accept)
        btn_row.addWidget(self.btn_add)
        root.addLayout(btn_row)

        bind_dialog_submit_shortcut(self, self._on_accept)

    def _stop_worker(self) -> None:
        worker = self._discover_worker
        self._discover_worker = None
        if worker is not None:
            if hasattr(worker, "cancel"):
                worker.cancel()
            stop_qthread_safely(worker, timeout_ms=1500, label="AddFeedDialog.FeedDiscoverWorker")

    def start_discovery(self) -> None:
        raw = _normalize_url_input(self.url_edit.text())
        if not raw:
            self.lbl_status.setProperty("status", "warn")
            self.lbl_status.setText(tr("feeds.err_feed_url_required"))
            return
        self._stop_worker()
        self._discovered = []
        self.discovered_list.clear()
        self.discovered_list.setVisible(False)
        self.lbl_found.setVisible(False)
        self.btn_discover.setEnabled(False)
        self.lbl_status.setProperty("status", "info")
        self.lbl_status.setText(tr("feeds.status_discovering"))

        worker = FeedDiscoverWorker(raw, fetcher=self._fetcher, parent=self)
        self._discover_worker = worker
        worker.finished_discovery.connect(self._on_discovery_finished)
        worker.start()

    def _on_discovery_finished(self, feeds: list, err: str) -> None:
        worker = self._discover_worker
        self._discover_worker = None
        if worker is not None:
            try:
                worker.wait(500)
                worker.deleteLater()
            except RuntimeError:
                pass
        self.btn_discover.setEnabled(True)

        if err:
            self.lbl_status.setProperty("status", "err")
            self.lbl_status.setText(tr("feeds.err_feed_discover", e=err))
            return
        if not feeds:
            self.lbl_status.setProperty("status", "warn")
            self.lbl_status.setText(tr("feeds.status_discover_none"))
            return

        self._discovered = list(feeds)
        self.discovered_list.blockSignals(True)
        try:
            self.discovered_list.clear()
            for f in self._discovered:
                f_url = str(getattr(f, "url", "") or getattr(f, "feed_url", "") or "").strip()
                f_title = str(getattr(f, "title", "") or f_url).strip()
                f_kind = str(getattr(f, "feed_kind", "rss") or "rss").upper()
                item = QListWidgetItem(f"{f_title} [{f_kind}] — {f_url}")
                self.discovered_list.addItem(item)
        finally:
            self.discovered_list.blockSignals(False)

        self.lbl_found.setVisible(True)
        self.discovered_list.setVisible(True)
        self.discovered_list.setCurrentRow(0)
        self._on_discovered_row_changed(0)
        self.lbl_status.setProperty("status", "info")
        self.lbl_status.setText(tr("feeds.status_discover_found", count=len(self._discovered)))

    def _on_discovered_row_changed(self, row: int) -> None:
        if row < 0 or row >= len(self._discovered):
            return
        feed = self._discovered[row]
        f_url = str(getattr(feed, "url", "") or getattr(feed, "feed_url", "") or "").strip()
        f_title = str(getattr(feed, "title", "") or "").strip()
        f_kind = str(getattr(feed, "feed_kind", "rss") or "rss").strip().lower()
        site_url = str(getattr(feed, "site_url", "") or "").strip()
        if not site_url:
            entered = _normalize_url_input(self.url_edit.text())
            if entered and entered != f_url:
                site_url = entered
        self._selected_site_url = site_url
        if f_url:
            self.feed_url_edit.setText(f_url)
        if f_title:
            self.title_edit.setText(f_title)
        idx = self.kind_combo.findData(f_kind)
        if idx >= 0:
            self.kind_combo.setCurrentIndex(idx)

    def _on_accept(self) -> None:
        feed_url = _normalize_url_input(self.feed_url_edit.text() or self.url_edit.text())
        if not feed_url:
            self.lbl_status.setProperty("status", "warn")
            self.lbl_status.setText(tr("feeds.err_feed_url_required"))
            return
        self.feed_url_edit.setText(feed_url)
        self._stop_worker()
        self.accept()

    def result_data(self) -> dict[str, Any]:
        feed_url = _normalize_url_input(self.feed_url_edit.text() or self.url_edit.text())
        title = self.title_edit.text().strip() or feed_url
        site_url = self._selected_site_url
        if not site_url:
            entered = _normalize_url_input(self.url_edit.text())
            if entered and entered != feed_url:
                site_url = entered
        return {
            "url": feed_url,
            "title": title,
            "site_url": site_url,
            "folder": self.folder_combo.currentText().strip(),
            "feed_kind": str(self.kind_combo.currentData() or "rss"),
        }

    def reject(self) -> None:
        self._stop_worker()
        super().reject()

    def closeEvent(self, event) -> None:
        self._stop_worker()
        super().closeEvent(event)


class DigestRecipeDialog(QDialog):
    """Диалог создания и редактирования рецепта автодайджеста (расписание, фильтры, доставка)."""

    def __init__(
        self,
        parent=None,
        *,
        recipe: DigestRecipe | None = None,
        feeds: Sequence[WebFeed] | None = None,
        existing_folders: Sequence[str] | None = None,
    ) -> None:
        super().__init__(parent)
        self._recipe = recipe
        self._feeds = list(feeds or ())

        title_key = "feeds.dlg_recipe_edit_title" if recipe is not None else "feeds.dlg_recipe_title"
        self.setWindowTitle(tr(title_key))
        self.setModal(True)
        self.setMinimumWidth(560)
        self.setMinimumHeight(560)
        apply_themed_dialog_style(self, parent)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 14)
        root.setSpacing(12)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(2, 2, 8, 2)
        body_lay.setSpacing(12)

        # ── 1. Основные настройки ────────────────────────────────────────
        card_main = QFrame(body)
        card_main.setObjectName("SectionCard")
        main_form = QFormLayout(card_main)
        main_form.setContentsMargins(14, 12, 14, 12)
        main_form.setSpacing(8)

        self.name_edit = QLineEdit(recipe.name if recipe is not None else "", card_main)
        self.name_edit.setObjectName("recipe_name_edit")
        self.name_edit.setPlaceholderText(tr("feeds.ph_recipe_name"))
        main_form.addRow(tr("feeds.dlg_recipe_name"), self.name_edit)

        self.chk_enabled = QCheckBox(tr("feeds.lbl_recipe_enabled"), card_main)
        self.chk_enabled.setObjectName("recipe_enabled_chk")
        self.chk_enabled.setChecked(bool(recipe.enabled) if recipe is not None else True)
        main_form.addRow("", self.chk_enabled)
        body_lay.addWidget(card_main)

        # ── 2. Расписание ────────────────────────────────────────────────
        card_sched = QFrame(body)
        card_sched.setObjectName("SectionCard")
        sched_lay = QVBoxLayout(card_sched)
        sched_lay.setContentsMargins(14, 12, 14, 12)
        sched_lay.setSpacing(8)

        lbl_sched_hdr = QLabel(tr("feeds.sec_recipe_schedule"), card_sched)
        lbl_sched_hdr.setObjectName("RowTitle")
        sched_lay.addWidget(lbl_sched_hdr)

        sched_form = QFormLayout()
        sched_form.setSpacing(8)

        self.schedule_kind_combo = QComboBox(card_sched)
        self.schedule_kind_combo.setObjectName("recipe_schedule_kind_combo")
        for i18n_k, val in _SCHEDULE_KINDS:
            self.schedule_kind_combo.addItem(tr(i18n_k), val)
        sched_form.addRow(tr("feeds.lbl_recipe_schedule_kind"), self.schedule_kind_combo)

        self.weekday_combo = QComboBox(card_sched)
        self.weekday_combo.setObjectName("recipe_weekday_combo")
        for idx, wk_key in enumerate(_WEEKDAY_KEYS):
            self.weekday_combo.addItem(tr(wk_key), idx)
        self._lbl_weekday = QLabel(tr("feeds.lbl_recipe_weekday"), card_sched)
        sched_form.addRow(self._lbl_weekday, self.weekday_combo)

        self.time_edit = QTimeEdit(QTime(7, 30), card_sched)
        self.time_edit.setObjectName("recipe_time_edit")
        self.time_edit.setDisplayFormat("HH:mm")
        self._lbl_time = QLabel(tr("feeds.lbl_recipe_time"), card_sched)
        sched_form.addRow(self._lbl_time, self.time_edit)

        self.interval_hours_spin = QSpinBox(card_sched)
        self.interval_hours_spin.setObjectName("recipe_interval_hours_spin")
        self.interval_hours_spin.setRange(1, 168)
        self.interval_hours_spin.setValue(12)
        self.interval_hours_spin.setSuffix(f" {tr('feeds.unit_hours')}")
        self._lbl_interval = QLabel(tr("feeds.lbl_recipe_interval_hours"), card_sched)
        sched_form.addRow(self._lbl_interval, self.interval_hours_spin)

        self.threshold_spin = QSpinBox(card_sched)
        self.threshold_spin.setObjectName("recipe_threshold_spin")
        self.threshold_spin.setRange(1, MAX_DIGEST_ARTICLES_LIMIT)
        self.threshold_spin.setValue(5)
        self._lbl_threshold = QLabel(tr("feeds.lbl_recipe_threshold"), card_sched)
        sched_form.addRow(self._lbl_threshold, self.threshold_spin)

        sched_lay.addLayout(sched_form)
        body_lay.addWidget(card_sched)

        # ── 3. Источники и фильтры ───────────────────────────────────────
        card_src = QFrame(body)
        card_src.setObjectName("SectionCard")
        src_lay = QVBoxLayout(card_src)
        src_lay.setContentsMargins(14, 12, 14, 12)
        src_lay.setSpacing(8)

        lbl_src_hdr = QLabel(tr("feeds.sec_recipe_sources"), card_src)
        lbl_src_hdr.setObjectName("RowTitle")
        src_lay.addWidget(lbl_src_hdr)

        src_form = QFormLayout()
        src_form.setSpacing(8)

        self.states_combo = QComboBox(card_src)
        self.states_combo.setObjectName("recipe_states_combo")
        self.states_combo.addItem(tr("feeds.opt_states_queue_only"), "queue_only")
        self.states_combo.addItem(tr("feeds.opt_states_inbox_and_queue"), "inbox_and_queue")
        src_form.addRow(tr("feeds.lbl_recipe_states"), self.states_combo)

        self.chk_include_clipper = QCheckBox(tr("feeds.lbl_recipe_include_clipper"), card_src)
        self.chk_include_clipper.setObjectName("recipe_include_clipper_chk")
        self.chk_include_clipper.setChecked(True)
        src_form.addRow("", self.chk_include_clipper)

        self.folder_combo = QComboBox(card_src)
        self.folder_combo.setObjectName("recipe_folder_combo")
        self.folder_combo.addItem(tr("feeds.opt_all_folders"), "")
        seen_folders: set[str] = set()
        for folder in existing_folders or ():
            clean = str(folder or "").strip()
            if clean and clean not in seen_folders:
                seen_folders.add(clean)
                self.folder_combo.addItem(clean, clean)
        for feed in self._feeds:
            clean = str(feed.folder or "").strip()
            if clean and clean not in seen_folders:
                seen_folders.add(clean)
                self.folder_combo.addItem(clean, clean)
        src_form.addRow(tr("feeds.lbl_recipe_folder_filter"), self.folder_combo)

        self.min_words_spin = QSpinBox(card_src)
        self.min_words_spin.setObjectName("recipe_min_words_spin")
        self.min_words_spin.setRange(0, 10000)
        self.min_words_spin.setSingleStep(50)
        self.min_words_spin.setSpecialValueText(tr("feeds.opt_no_limit"))
        src_form.addRow(tr("feeds.lbl_recipe_min_words"), self.min_words_spin)

        self.max_age_days_spin = QSpinBox(card_src)
        self.max_age_days_spin.setObjectName("recipe_max_age_days_spin")
        self.max_age_days_spin.setRange(0, 365)
        self.max_age_days_spin.setSpecialValueText(tr("feeds.opt_no_limit"))
        self.max_age_days_spin.setSuffix(f" {tr('feeds.unit_days')}")
        src_form.addRow(tr("feeds.lbl_recipe_max_age_days"), self.max_age_days_spin)

        src_lay.addLayout(src_form)

        lbl_feeds_hint = QLabel(tr("feeds.hint_recipe_feeds"), card_src)
        lbl_feeds_hint.setObjectName("RowDesc")
        lbl_feeds_hint.setWordWrap(True)
        src_lay.addWidget(lbl_feeds_hint)

        self.feeds_list = QListWidget(card_src)
        self.feeds_list.setObjectName("recipe_feeds_list")
        self.feeds_list.setMaximumHeight(110)
        for feed in self._feeds:
            item = QListWidgetItem(feed.title)
            item.setData(Qt.ItemDataRole.UserRole, feed.id)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.feeds_list.addItem(item)
        src_lay.addWidget(self.feeds_list)
        body_lay.addWidget(card_src)

        # ── 4. Форматирование и доставка ─────────────────────────────────
        card_out = QFrame(body)
        card_out.setObjectName("SectionCard")
        out_lay = QVBoxLayout(card_out)
        out_lay.setContentsMargins(14, 12, 14, 12)
        out_lay.setSpacing(8)

        lbl_out_hdr = QLabel(tr("feeds.sec_recipe_output"), card_out)
        lbl_out_hdr.setObjectName("RowTitle")
        out_lay.addWidget(lbl_out_hdr)

        out_form = QFormLayout()
        out_form.setSpacing(8)

        self.max_articles_spin = QSpinBox(card_out)
        self.max_articles_spin.setObjectName("recipe_max_articles_spin")
        self.max_articles_spin.setRange(1, MAX_DIGEST_ARTICLES_LIMIT)
        self.max_articles_spin.setValue(DEFAULT_DIGEST_MAX_ARTICLES)
        out_form.addRow(tr("feeds.lbl_recipe_max_articles"), self.max_articles_spin)

        self.chk_include_images = QCheckBox(tr("feeds.lbl_recipe_include_images"), card_out)
        self.chk_include_images.setObjectName("recipe_include_images_chk")
        self.chk_include_images.setChecked(True)
        out_form.addRow("", self.chk_include_images)

        self.chk_footnotes = QCheckBox(tr("feeds.lbl_recipe_footnotes"), card_out)
        self.chk_footnotes.setObjectName("recipe_footnotes_chk")
        self.chk_footnotes.setChecked(False)
        out_form.addRow("", self.chk_footnotes)

        self.output_format_combo = QComboBox(card_out)
        self.output_format_combo.setObjectName("recipe_output_format_combo")
        for label_or_key, val in _OUTPUT_FORMATS:
            label = tr(label_or_key) if label_or_key.startswith("feeds.") else label_or_key
            self.output_format_combo.addItem(label, val)
        out_form.addRow(tr("feeds.lbl_recipe_output_format"), self.output_format_combo)

        self.delivery_channel_combo = QComboBox(card_out)
        self.delivery_channel_combo.setObjectName("recipe_delivery_channel_combo")
        for i18n_k, val in _DELIVERY_CHANNELS:
            self.delivery_channel_combo.addItem(tr(i18n_k), val)
        out_form.addRow(tr("feeds.lbl_recipe_delivery_channel"), self.delivery_channel_combo)

        self.mark_delivered_combo = QComboBox(card_out)
        self.mark_delivered_combo.setObjectName("recipe_mark_delivered_combo")
        for i18n_k, val in _POST_DELIVERY_STATES:
            self.mark_delivered_combo.addItem(tr(i18n_k), val)
        out_form.addRow(tr("feeds.lbl_recipe_post_state"), self.mark_delivered_combo)

        out_lay.addLayout(out_form)
        body_lay.addWidget(card_out)

        scroll.setWidget(body)
        root.addWidget(scroll, 1)

        self.lbl_error = QLabel("", self)
        self.lbl_error.setObjectName("RowDesc")
        self.lbl_error.setProperty("status", "err")
        self.lbl_error.setVisible(False)
        root.addWidget(self.lbl_error)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self.btn_cancel = QPushButton(tr("common.cancel"), self)
        self.btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_cancel.clicked.connect(self.reject)
        btn_row.addWidget(self.btn_cancel)

        self.btn_save = QPushButton(tr("common.save"), self)
        self.btn_save.setObjectName("AccentButton")
        self.btn_save.setProperty("variant", "primary")
        self.btn_save.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_save.setDefault(True)
        self.btn_save.clicked.connect(self._on_accept)
        btn_row.addWidget(self.btn_save)
        root.addLayout(btn_row)

        self.schedule_kind_combo.currentIndexChanged.connect(self._update_schedule_visibility)
        if recipe is not None:
            self._load_recipe(recipe)
        self._update_schedule_visibility()
        bind_dialog_submit_shortcut(self, self._on_accept)

    def _load_recipe(self, recipe: DigestRecipe) -> None:
        sk_idx = self.schedule_kind_combo.findData(recipe.schedule_kind)
        if sk_idx >= 0:
            self.schedule_kind_combo.setCurrentIndex(sk_idx)

        cfg = _safe_json_dict(recipe.schedule_config_json)
        raw_time = str(cfg.get("time") or "07:30").strip()
        parsed_time = QTime.fromString(raw_time, "HH:mm")
        if parsed_time.isValid():
            self.time_edit.setTime(parsed_time)

        if "weekday" in cfg:
            try:
                wd = int(cfg["weekday"]) % 7
                wd_idx = self.weekday_combo.findData(wd)
                if wd_idx >= 0:
                    self.weekday_combo.setCurrentIndex(wd_idx)
            except (TypeError, ValueError):
                pass
        else:
            # Воскресенье по умолчанию для weekly
            wd_idx = self.weekday_combo.findData(6)
            if wd_idx >= 0:
                self.weekday_combo.setCurrentIndex(wd_idx)

        if "hours" in cfg:
            try:
                self.interval_hours_spin.setValue(max(1, min(168, int(cfg["hours"]))))
            except (TypeError, ValueError):
                pass

        if "threshold" in cfg:
            try:
                self.threshold_spin.setValue(max(1, min(MAX_DIGEST_ARTICLES_LIMIT, int(cfg["threshold"]))))
            except (TypeError, ValueError):
                pass

        flt = _safe_json_dict(recipe.source_filter_json)
        states = flt.get("states") or ["digest_queue"]
        if isinstance(states, list) and "inbox" in states:
            st_idx = self.states_combo.findData("inbox_and_queue")
        else:
            st_idx = self.states_combo.findData("queue_only")
        if st_idx >= 0:
            self.states_combo.setCurrentIndex(st_idx)

        if "include_clipper" in flt:
            self.chk_include_clipper.setChecked(bool(flt["include_clipper"]))

        folders = flt.get("folders") or []
        if isinstance(folders, list) and folders:
            first_folder = str(folders[0] or "").strip()
            f_idx = self.folder_combo.findData(first_folder)
            if f_idx < 0 and first_folder:
                self.folder_combo.addItem(first_folder, first_folder)
                f_idx = self.folder_combo.findData(first_folder)
            if f_idx >= 0:
                self.folder_combo.setCurrentIndex(f_idx)

        try:
            self.min_words_spin.setValue(max(0, int(flt.get("min_words") or 0)))
        except (TypeError, ValueError):
            self.min_words_spin.setValue(0)

        max_age = flt.get("max_age_days")
        if max_age is not None:
            try:
                self.max_age_days_spin.setValue(max(0, int(max_age)))
            except (TypeError, ValueError):
                self.max_age_days_spin.setValue(0)

        selected_feed_ids = {int(x) for x in (flt.get("feed_ids") or []) if str(x).isdigit()}
        for row in range(self.feeds_list.count()):
            item = self.feeds_list.item(row)
            if item is None:
                continue
            fid = item.data(Qt.ItemDataRole.UserRole)
            if fid is not None and int(fid) in selected_feed_ids:
                item.setCheckState(Qt.CheckState.Checked)

        self.max_articles_spin.setValue(
            max(1, min(MAX_DIGEST_ARTICLES_LIMIT, int(recipe.max_articles or DEFAULT_DIGEST_MAX_ARTICLES)))
        )
        self.chk_include_images.setChecked(bool(recipe.include_images))
        self.chk_footnotes.setChecked(bool(recipe.footnotes_for_links))

        fmt_idx = self.output_format_combo.findData(str(recipe.output_format or "").strip().lower())
        if fmt_idx >= 0:
            self.output_format_combo.setCurrentIndex(fmt_idx)

        dc_idx = self.delivery_channel_combo.findData(str(recipe.delivery_channel or "usb_pending"))
        if dc_idx >= 0:
            self.delivery_channel_combo.setCurrentIndex(dc_idx)

        ps_idx = self.mark_delivered_combo.findData(str(recipe.mark_delivered_state or "delivered"))
        if ps_idx >= 0:
            self.mark_delivered_combo.setCurrentIndex(ps_idx)

    def _update_schedule_visibility(self) -> None:
        kind = str(self.schedule_kind_combo.currentData() or "daily")
        show_time = kind in ("daily", "weekly")
        show_weekday = kind == "weekly"
        show_interval = kind == "interval_hours"
        show_threshold = kind == "on_count"

        self._lbl_weekday.setVisible(show_weekday)
        self.weekday_combo.setVisible(show_weekday)
        self._lbl_time.setVisible(show_time)
        self.time_edit.setVisible(show_time)
        self._lbl_interval.setVisible(show_interval)
        self.interval_hours_spin.setVisible(show_interval)
        self._lbl_threshold.setVisible(show_threshold)
        self.threshold_spin.setVisible(show_threshold)

    def _on_accept(self) -> None:
        if not self.name_edit.text().strip():
            self.lbl_error.setText(tr("feeds.err_recipe_name_required"))
            self.lbl_error.setVisible(True)
            self.name_edit.setFocus()
            return
        self.lbl_error.setVisible(False)
        self.accept()

    def result_payload(self) -> dict[str, Any]:
        kind = str(self.schedule_kind_combo.currentData() or "daily")
        time_str = self.time_edit.time().toString("HH:mm")
        if kind == "daily":
            schedule_config: dict[str, Any] = {"time": time_str}
        elif kind == "weekly":
            schedule_config = {
                "weekday": int(self.weekday_combo.currentData() or 0),
                "time": time_str,
            }
        elif kind == "interval_hours":
            schedule_config = {"hours": int(self.interval_hours_spin.value())}
        elif kind == "on_count":
            schedule_config = {"threshold": int(self.threshold_spin.value())}
        else:
            schedule_config = {}

        states_mode = str(self.states_combo.currentData() or "queue_only")
        states = ["digest_queue", "inbox"] if states_mode == "inbox_and_queue" else ["digest_queue"]

        checked_feed_ids: list[int] = []
        for row in range(self.feeds_list.count()):
            item = self.feeds_list.item(row)
            if item is not None and item.checkState() == Qt.CheckState.Checked:
                fid = item.data(Qt.ItemDataRole.UserRole)
                if fid is not None:
                    checked_feed_ids.append(int(fid))

        folder_val = str(self.folder_combo.currentData() or "").strip()
        min_words = int(self.min_words_spin.value())
        max_age_days = int(self.max_age_days_spin.value())

        source_filter: dict[str, Any] = {
            "states": states,
            "include_clipper": bool(self.chk_include_clipper.isChecked()),
        }
        if checked_feed_ids:
            source_filter["feed_ids"] = checked_feed_ids
        if folder_val:
            source_filter["folders"] = [folder_val]
        if min_words > 0:
            source_filter["min_words"] = min_words
        if max_age_days > 0:
            source_filter["max_age_days"] = max_age_days

        return {
            "name": self.name_edit.text().strip(),
            "enabled": bool(self.chk_enabled.isChecked()),
            "schedule_kind": kind,
            "schedule_config": schedule_config,
            "source_filter": source_filter,
            "max_articles": int(self.max_articles_spin.value()),
            "include_images": bool(self.chk_include_images.isChecked()),
            "footnotes_for_links": bool(self.chk_footnotes.isChecked()),
            "output_format": str(self.output_format_combo.currentData() or ""),
            "delivery_channel": str(self.delivery_channel_combo.currentData() or "usb_pending"),
            "mark_delivered_state": str(self.mark_delivered_combo.currentData() or "delivered"),
        }


class DigestManagerDialog(QDialog):
    """Окно управления дайджестами: очередь, авто-дайджесты и история выпусков."""

    _TAB_KEYS: tuple[str, ...] = ("queue", "recipes", "history")

    def __init__(
        self,
        controller: Any,
        parent=None,
        *,
        initial_tab: str = "queue",
    ) -> None:
        super().__init__(parent)
        self._controller = controller

        self.setWindowTitle(tr("feeds.dlg_digests_title"))
        self.setModal(False)
        self.resize(620, 540)
        self.setMinimumSize(520, 440)
        apply_themed_dialog_style(self, parent)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 14)
        root.setSpacing(12)

        self.tabs_selector = PillSelector(
            [
                (tr("feeds.tab_digest_queue"), "queue"),
                (tr("feeds.tab_digest_recipes"), "recipes"),
                (tr("feeds.tab_digest_history"), "history"),
            ],
            default=initial_tab if initial_tab in self._TAB_KEYS else "queue",
            callback=self.select_tab,
            compact=True,
        )
        root.addWidget(self.tabs_selector)

        self.tabs_stack = QStackedWidget(self)
        self.tabs_stack.addWidget(self._build_queue_tab())
        self.tabs_stack.addWidget(self._build_recipes_tab())
        self.tabs_stack.addWidget(self._build_history_tab())
        root.addWidget(self.tabs_stack, 1)

        bottom_row = QHBoxLayout()
        bottom_row.addStretch(1)
        self.btn_close = QPushButton(tr("common.close"), self)
        self.btn_close.setObjectName("SecondaryButton")
        self.btn_close.setProperty("variant", "secondary")
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close.clicked.connect(self.close)
        bottom_row.addWidget(self.btn_close)
        root.addLayout(bottom_row)

        self.select_tab(initial_tab if initial_tab in self._TAB_KEYS else "queue")
        self.refresh()

    def _build_queue_tab(self) -> QWidget:
        page = QFrame(self)
        page.setObjectName("SectionCard")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)

        self.lbl_queue_summary = QLabel(tr("feeds.queue_empty"), page)
        self.lbl_queue_summary.setObjectName("RowDesc")
        lay.addWidget(self.lbl_queue_summary)

        self.queue_list = QListWidget(page)
        self.queue_list.setObjectName("feeds_queue_list")
        lay.addWidget(self.queue_list, 1)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        self.btn_build_digest = BadgeButton(tr("feeds.btn_build_digest"), page)
        self.btn_build_digest.setObjectName("AccentButton")
        self.btn_build_digest.setProperty("variant", "primary")
        self.btn_build_digest.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_build_digest.clicked.connect(lambda: self._controller.feeds_build_manual_digest(send_to_reader=False))
        btn_row.addWidget(self.btn_build_digest)

        self.btn_build_send = BadgeButton(tr("feeds.btn_build_send"), page)
        self.btn_build_send.setObjectName("SecondaryButton")
        self.btn_build_send.setProperty("variant", "secondary")
        self.btn_build_send.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_build_send.clicked.connect(lambda: self._controller.feeds_build_manual_digest(send_to_reader=True))
        btn_row.addWidget(self.btn_build_send)

        btn_row.addStretch(1)

        self.btn_clear_queue = BadgeButton(tr("feeds.btn_clear_queue"), page)
        self.btn_clear_queue.setObjectName("SecondaryButton")
        self.btn_clear_queue.setProperty("variant", "secondary")
        self.btn_clear_queue.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_clear_queue.clicked.connect(self._controller.feeds_clear_digest_queue)
        btn_row.addWidget(self.btn_clear_queue)

        lay.addLayout(btn_row)
        return page

    def _build_recipes_tab(self) -> QWidget:
        page = QFrame(self)
        page.setObjectName("SectionCard")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)

        self.recipes_list = QListWidget(page)
        self.recipes_list.setObjectName("feeds_recipes_list")
        self.recipes_list.currentRowChanged.connect(lambda _row: self._update_recipe_buttons())
        self.recipes_list.itemDoubleClicked.connect(
            lambda _it: self._controller.feeds_edit_selected_recipe(recipe_id=self.selected_recipe_id())
        )
        lay.addWidget(self.recipes_list, 1)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        self.btn_add_recipe = QPushButton(tr("feeds.btn_add_recipe"), page)
        self.btn_add_recipe.setObjectName("SecondaryButton")
        self.btn_add_recipe.setProperty("variant", "secondary")
        self.btn_add_recipe.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_add_recipe.clicked.connect(self._controller.feeds_add_recipe)
        btn_row.addWidget(self.btn_add_recipe)

        self.btn_edit_recipe = QPushButton(tr("feeds.btn_edit_recipe"), page)
        self.btn_edit_recipe.setObjectName("SecondaryButton")
        self.btn_edit_recipe.setProperty("variant", "secondary")
        self.btn_edit_recipe.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_edit_recipe.clicked.connect(
            lambda: self._controller.feeds_edit_selected_recipe(recipe_id=self.selected_recipe_id())
        )
        btn_row.addWidget(self.btn_edit_recipe)

        self.btn_run_recipe = QPushButton(tr("feeds.btn_run_recipe"), page)
        self.btn_run_recipe.setObjectName("AccentButton")
        self.btn_run_recipe.setProperty("variant", "primary")
        self.btn_run_recipe.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_run_recipe.clicked.connect(
            lambda: self._controller.feeds_run_selected_recipe(recipe_id=self.selected_recipe_id())
        )
        btn_row.addWidget(self.btn_run_recipe)

        btn_row.addStretch(1)

        self.btn_delete_recipe = QPushButton(tr("feeds.btn_delete_recipe"), page)
        self.btn_delete_recipe.setObjectName("SecondaryButton")
        self.btn_delete_recipe.setProperty("variant", "secondary")
        self.btn_delete_recipe.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_delete_recipe.clicked.connect(
            lambda: self._controller.feeds_delete_selected_recipe(recipe_id=self.selected_recipe_id())
        )
        btn_row.addWidget(self.btn_delete_recipe)

        lay.addLayout(btn_row)
        return page

    def _build_history_tab(self) -> QWidget:
        page = QFrame(self)
        page.setObjectName("SectionCard")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)

        self.runs_list = QListWidget(page)
        self.runs_list.setObjectName("feeds_runs_list")
        self.runs_list.itemDoubleClicked.connect(
            lambda _it: self._controller.feeds_open_selected_run_in_converter(run_path=self.selected_run_path())
        )
        lay.addWidget(self.runs_list, 1)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.btn_open_runs_folder = QPushButton(tr("feeds.btn_open_runs_folder"), page)
        self.btn_open_runs_folder.setObjectName("SecondaryButton")
        self.btn_open_runs_folder.setProperty("variant", "secondary")
        self.btn_open_runs_folder.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open_runs_folder.clicked.connect(self._controller.feeds_open_digests_folder)
        btn_row.addWidget(self.btn_open_runs_folder)
        lay.addLayout(btn_row)
        return page

    def select_tab(self, tab_key: str) -> None:
        idx = self._TAB_KEYS.index(tab_key) if tab_key in self._TAB_KEYS else 0
        self.tabs_stack.setCurrentIndex(idx)
        if self.tabs_selector.get() != self._TAB_KEYS[idx]:
            self.tabs_selector.set(self._TAB_KEYS[idx])

    def selected_recipe_id(self) -> int | None:
        cur = self.recipes_list.currentItem()
        if cur is None:
            return None
        rid = cur.data(Qt.ItemDataRole.UserRole)
        return int(rid) if rid is not None else None

    def selected_run_path(self) -> str:
        cur = self.runs_list.currentItem()
        if cur is None:
            return ""
        return str(cur.data(Qt.ItemDataRole.UserRole) or "").strip()

    def _update_recipe_buttons(self) -> None:
        has_sel = self.selected_recipe_id() is not None
        self.btn_edit_recipe.setEnabled(has_sel)
        self.btn_run_recipe.setEnabled(has_sel)
        self.btn_delete_recipe.setEnabled(has_sel)

    def refresh(self) -> None:
        """Перезаполняет очередь, рецепты и историю выпусков из хранилища контроллера."""
        getter = getattr(self._controller, "_get_store", None) or getattr(
            self._controller, "_get_user_state_store", None
        )
        store = getter() if callable(getter) else None
        if store is None:
            return

        # 1. Очередь дайджеста
        queued = store.list_web_feed_items(states=("digest_queue",), limit=200)
        self.queue_list.clear()
        total_min = 0
        for item in queued:
            total_min += max(1, int(item.reading_minutes or 3))
            src = f"  ({item.domain})" if item.domain else ""
            lw = QListWidgetItem(f"{item.title}{src}")
            lw.setData(Qt.ItemDataRole.UserRole, item.id)
            self.queue_list.addItem(lw)
        if queued:
            self.lbl_queue_summary.setText(
                tr("feeds.queue_summary", count=len(queued), minutes=total_min)
            )
        else:
            self.lbl_queue_summary.setText(tr("feeds.queue_empty"))
        has_q = bool(queued)
        q_cnt = len(queued)
        self.btn_build_digest.setEnabled(has_q)
        self.btn_build_send.setEnabled(has_q)
        self.btn_clear_queue.setEnabled(has_q)
        self.btn_build_digest.set_badge_count(q_cnt)
        self.btn_build_send.set_badge_count(q_cnt)
        self.btn_clear_queue.set_badge_count(q_cnt)

        # 2. Рецепты
        prev_rid = self.selected_recipe_id()
        recipes = store.list_digest_recipes()
        self.recipes_list.clear()
        restore_row = -1
        for idx, rec in enumerate(recipes):
            state_mark = "●" if rec.enabled else "○"
            lw = QListWidgetItem(f"{state_mark} {rec.name}  [{rec.schedule_kind}]")
            lw.setData(Qt.ItemDataRole.UserRole, rec.id)
            self.recipes_list.addItem(lw)
            if prev_rid is not None and rec.id == prev_rid:
                restore_row = idx
        if restore_row >= 0:
            self.recipes_list.setCurrentRow(restore_row)
        elif recipes:
            self.recipes_list.setCurrentRow(0)
        self._update_recipe_buttons()

        # 3. История выпусков
        status_map = {
            "pending_usb": tr("feeds.run_status_pending_usb"),
            "sent": tr("feeds.run_status_delivered"),
            "created": tr("feeds.run_status_built"),
            "failed": tr("feeds.run_status_failed"),
        }
        runs = store.list_digest_runs(limit=30)
        self.runs_list.clear()
        for run in runs:
            status_txt = status_map.get(run.delivery_status, run.delivery_status)
            fmt = (run.output_format or "fb2").upper()
            out_path = run.converted_path or run.fb2_path
            lw = QListWidgetItem(f"{run.title} · {run.articles_count} · {fmt} [{status_txt}]")
            lw.setData(Qt.ItemDataRole.UserRole, out_path)
            lw.setToolTip(out_path or run.error_text)
            self.runs_list.addItem(lw)
