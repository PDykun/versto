"""Background Tasks Center popover anchored to ActivityRail.btn_bg_tasks."""

from __future__ import annotations

from collections.abc import Callable

from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core.i18n import tr
from core.shell_services import (
    TASK_STATUS_CANCELLED,
    TASK_STATUS_DONE,
    TASK_STATUS_ERROR,
    BackgroundTaskRecord,
    BackgroundTaskRegistry,
)


class BackgroundTasksPopover(QFrame):
    """Floating popup card displaying active background tasks, services, and recent history."""

    def __init__(
        self,
        registry: BackgroundTaskRegistry,
        services_provider: Callable[[], list[tuple[str, str]]] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("BgTasksPopover")
        self.setWindowFlags(Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self._registry = registry
        self._services_provider = services_provider

        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(24)
        shadow.setOffset(0, 6)
        shadow.setColor(QColor(0, 0, 0, 85))
        self.setGraphicsEffect(shadow)

        self.setFixedWidth(360)
        self.setMaximumHeight(460)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Header
        header = QFrame(self)
        header.setObjectName("BgTasksHeader")
        hdr_lay = QHBoxLayout(header)
        hdr_lay.setContentsMargins(14, 10, 12, 10)
        hdr_lay.setSpacing(8)

        self._lbl_title = QLabel(tr("shell.bg_tasks_title"), header)
        self._lbl_title.setObjectName("BgTasksTitle")
        hdr_lay.addWidget(self._lbl_title, 1)

        self.btn_clear_history = QPushButton(tr("shell.bg_tasks_clear_history"), header)
        self.btn_clear_history.setObjectName("MicroSecondaryBtn")
        self.btn_clear_history.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_clear_history.clicked.connect(self._on_clear_history)
        hdr_lay.addWidget(self.btn_clear_history, 0)
        root.addWidget(header)

        # Scroll body
        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._body = QWidget(self._scroll)
        self._body_lay = QVBoxLayout(self._body)
        self._body_lay.setContentsMargins(12, 10, 12, 12)
        self._body_lay.setSpacing(8)
        self._scroll.setWidget(self._body)
        root.addWidget(self._scroll, 1)

        self.refresh()

    def _on_clear_history(self) -> None:
        self._registry.clear_history()
        self.refresh()

    def _clear_body(self) -> None:
        while self._body_lay.count():
            item = self._body_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    def _add_section_header(self, text: str) -> None:
        lbl = QLabel(text, self._body)
        lbl.setObjectName("SectionHeader")
        self._body_lay.addWidget(lbl)

    def _build_active_card(self, rec: BackgroundTaskRecord) -> QFrame:
        card = QFrame(self._body)
        card.setObjectName("BgTaskCard")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(5)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(6)
        lbl_title = QLabel(rec.title, card)
        lbl_title.setObjectName("BgTaskTitle")
        lbl_title.setWordWrap(True)
        top.addWidget(lbl_title, 1)

        if rec.cancellable:
            btn_cancel = QPushButton(tr("shell.bg_tasks_cancel"), card)
            btn_cancel.setObjectName("MicroSecondaryBtn")
            btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_cancel.clicked.connect(lambda _=False, tid=rec.task_id: self._registry.cancel_task(tid))
            top.addWidget(btn_cancel, 0)
        lay.addLayout(top)

        if rec.detail:
            lbl_detail = QLabel(rec.detail, card)
            lbl_detail.setObjectName("BgTaskDetail")
            lbl_detail.setWordWrap(True)
            lay.addWidget(lbl_detail)

        bar = QProgressBar(card)
        bar.setTextVisible(rec.clamped_progress >= 0.0)
        if rec.clamped_progress >= 0.0:
            bar.setRange(0, 100)
            bar.setValue(int(round(rec.clamped_progress * 100)))
        else:
            bar.setRange(0, 0)  # indeterminate
        lay.addWidget(bar)
        return card

    def _build_history_card(self, rec: BackgroundTaskRecord) -> QFrame:
        card = QFrame(self._body)
        card.setObjectName("BgTaskCard")
        lay = QHBoxLayout(card)
        lay.setContentsMargins(10, 7, 10, 7)
        lay.setSpacing(8)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(2)
        lbl_title = QLabel(rec.title, card)
        lbl_title.setObjectName("BgTaskTitle")
        lbl_title.setWordWrap(True)
        text_col.addWidget(lbl_title)
        if rec.detail:
            lbl_detail = QLabel(rec.detail, card)
            lbl_detail.setObjectName("BgTaskDetail")
            lbl_detail.setWordWrap(True)
            text_col.addWidget(lbl_detail)
        lay.addLayout(text_col, 1)

        status_text = {
            TASK_STATUS_DONE: tr("shell.bg_tasks_status_done"),
            TASK_STATUS_ERROR: tr("shell.bg_tasks_status_error"),
            TASK_STATUS_CANCELLED: tr("shell.bg_tasks_status_cancelled"),
        }.get(rec.status, tr("shell.bg_tasks_status_done"))
        badge = QLabel(status_text, card)
        badge.setObjectName("BgTaskStatusBadge")
        badge.setProperty("state", rec.status)
        lay.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)
        return card

    def _build_service_card(self, title: str, detail: str) -> QFrame:
        card = QFrame(self._body)
        card.setObjectName("BgTaskCard")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(10, 7, 10, 7)
        lay.setSpacing(2)
        lbl_title = QLabel(title, card)
        lbl_title.setObjectName("BgTaskTitle")
        lay.addWidget(lbl_title)
        if detail:
            lbl_detail = QLabel(detail, card)
            lbl_detail.setObjectName("BgTaskDetail")
            lbl_detail.setWordWrap(True)
            lay.addWidget(lbl_detail)
        return card

    def refresh(self) -> None:
        """Rebuild popover content from the registry and active background services."""
        self._lbl_title.setText(tr("shell.bg_tasks_title"))
        self.btn_clear_history.setText(tr("shell.bg_tasks_clear_history"))
        self._clear_body()

        active = self._registry.active_tasks
        history = self._registry.history_tasks
        services: list[tuple[str, str]] = []
        if self._services_provider is not None:
            try:
                services = list(self._services_provider())
            except Exception:
                services = []

        self.btn_clear_history.setVisible(bool(history))

        if not active and not services and not history:
            empty_box = QWidget(self._body)
            eb_lay = QVBoxLayout(empty_box)
            eb_lay.setContentsMargins(12, 22, 12, 22)
            eb_lay.setSpacing(6)
            lbl_t = QLabel(tr("shell.bg_tasks_empty_title"), empty_box)
            lbl_t.setObjectName("BgTasksEmptyTitle")
            lbl_t.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl_d = QLabel(tr("shell.bg_tasks_empty_desc"), empty_box)
            lbl_d.setObjectName("BgTasksEmptyDesc")
            lbl_d.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl_d.setWordWrap(True)
            eb_lay.addWidget(lbl_t)
            eb_lay.addWidget(lbl_d)
            self._body_lay.addWidget(empty_box)
        else:
            if active:
                self._add_section_header(tr("shell.bg_tasks_active_section", count=len(active)))
                for rec in active:
                    self._body_lay.addWidget(self._build_active_card(rec))

            if services:
                self._add_section_header(tr("shell.bg_tasks_services_section"))
                for title, detail in services:
                    self._body_lay.addWidget(self._build_service_card(title, detail))

            if history:
                self._add_section_header(tr("shell.bg_tasks_history_section"))
                for rec in history:
                    self._body_lay.addWidget(self._build_history_card(rec))

        self._body_lay.addStretch(1)
        self.adjustSize()
        desired_h = min(460, max(160, self._body.sizeHint().height() + 56))
        self.resize(360, desired_h)

    def show_anchored_to(self, anchor_widget: QWidget) -> None:
        """Position the popover to the right of *anchor_widget* (aligned at its bottom)."""
        self.refresh()
        anchor_top_right = anchor_widget.mapToGlobal(QPoint(anchor_widget.width() + 8, 0))
        anchor_bottom = anchor_top_right.y() + anchor_widget.height()
        y = max(24, anchor_bottom - self.height())
        self.move(anchor_top_right.x(), y)
        self.show()
        self.raise_()
