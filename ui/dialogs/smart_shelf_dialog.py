"""Модальные диалоги конструктора и управления умными полками (Smart Shelves)."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Sequence
from typing import Any

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.i18n import tr
from core.library_ports import UserStatePort
from core.smart_shelves import (
    SMART_SHELF_PRESETS,
    SmartShelfPreset,
    SmartShelfResult,
    parse_smart_shelf_rules,
    parse_smart_shelf_scope,
)
from core.user_state import (
    DEFAULT_SMART_SHELF_COLOR,
    DEFAULT_SMART_SHELF_MAX_ITEMS,
    DEFAULT_SMART_SHELF_SCOPE,
    DEFAULT_SMART_SHELF_SORT,
    VALID_SMART_SHELF_SORTS,
    SmartShelf,
    normalize_smart_shelf_rules_json,
    normalize_smart_shelf_scope_json,
)
from ui.dialogs.common import (
    apply_themed_dialog_style,
    show_themed_confirm,
    show_themed_message,
)
from ui.dialogs.library_dialogs import make_color_dot_icon

# Описание типов полей для динамической подстройки операторов и виджета значения
_BOOL_FIELDS: frozenset[str] = frozenset(
    {"has_highlights", "has_note", "on_reader", "downloaded", "is_web_article"}
)
_NUMERIC_FIELDS: dict[str, tuple[int, int, int]] = {
    "rating": (1, 5, 4),
    "progress_pct": (0, 100, 50),
    "reading_minutes": (1, 10000, 15),
    "size_kb": (0, 10_000_000, 1024),
}
_ENUM_FIELDS: dict[str, tuple[tuple[str, str], ...]] = {
    "status": (
        ("unread", "smart_shelves.val_status_unread"),
        ("want", "smart_shelves.val_status_want"),
        ("reading", "smart_shelves.val_status_reading"),
        ("read", "smart_shelves.val_status_read"),
        ("dropped", "smart_shelves.val_status_dropped"),
        ("unmarked", "smart_shelves.val_status_unmarked"),
    ),
    "media_type": (
        ("text", "smart_shelves.val_media_text"),
        ("comic", "smart_shelves.val_media_comic"),
        ("audio", "smart_shelves.val_media_audio"),
    ),
    "source_kind": (
        ("inpx", "smart_shelves.val_source_inpx"),
        ("local", "smart_shelves.val_source_local"),
        ("online", "smart_shelves.val_source_online"),
    ),
}

_ORDERED_FIELDS: tuple[str, ...] = (
    "status",
    "series",
    "author",
    "title",
    "genre",
    "media_type",
    "format",
    "lang",
    "on_reader",
    "has_highlights",
    "has_note",
    "rating",
    "progress_pct",
    "is_web_article",
    "reading_minutes",
    "shelf",
    "source_kind",
    "source_id",
    "downloaded",
    "size_kb",
)

_VALUELESS_OPS: frozenset[str] = frozenset({"is_true", "is_false", "is_empty", "not_empty"})


def _ops_for_field(field_name: str) -> tuple[str, ...]:
    if field_name in _BOOL_FIELDS:
        return ("is_true", "is_false")
    if field_name in _ENUM_FIELDS:
        return ("eq", "neq")
    if field_name == "shelf":
        return ("eq", "neq", "is_empty", "not_empty")
    if field_name in _NUMERIC_FIELDS:
        return ("eq", "neq", "gt", "gte", "lt", "lte", "is_empty", "not_empty")
    return ("contains", "not_contains", "eq", "neq", "in", "not_in", "is_empty", "not_empty")


class ConditionRowWidget(QFrame):
    """Одна строка конструктора правила умной полки (поле + оператор + значение + удалить)."""

    remove_requested = pyqtSignal(object)
    changed = pyqtSignal()

    def __init__(
        self,
        manual_shelves: Sequence[tuple[int, str]] = (),
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._manual_shelves = list(manual_shelves)
        self.setObjectName("ConditionRow")

        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 4, 6, 4)
        lay.setSpacing(8)

        self.field_combo = QComboBox()
        self.field_combo.setMinimumWidth(155)
        for fld in _ORDERED_FIELDS:
            self.field_combo.addItem(tr(f"smart_shelves.field_{fld}"), fld)
        lay.addWidget(self.field_combo)

        self.op_combo = QComboBox()
        self.op_combo.setMinimumWidth(130)
        lay.addWidget(self.op_combo)

        # Три взаимоисключающих виджета значения (текст, список/enum, число)
        self.val_edit = QLineEdit()
        self.val_edit.setPlaceholderText(tr("smart_shelves.ph_value"))
        lay.addWidget(self.val_edit, 1)

        self.val_combo = QComboBox()
        self.val_combo.setMinimumWidth(140)
        lay.addWidget(self.val_combo, 1)

        self.val_spin = QSpinBox()
        self.val_spin.setMinimumWidth(90)
        lay.addWidget(self.val_spin, 1)

        self.btn_remove = QPushButton("×")
        self.btn_remove.setFixedSize(28, 28)
        self.btn_remove.setToolTip(tr("smart_shelves.btn_remove_condition_tip"))
        self.btn_remove.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_remove.clicked.connect(lambda: self.remove_requested.emit(self))
        lay.addWidget(self.btn_remove)

        self.field_combo.currentIndexChanged.connect(self._on_field_changed)
        self.op_combo.currentIndexChanged.connect(self._on_op_changed)
        self.val_edit.textChanged.connect(lambda _t: self.changed.emit())
        self.val_combo.currentIndexChanged.connect(lambda _i: self.changed.emit())
        self.val_spin.valueChanged.connect(lambda _v: self.changed.emit())

        self._on_field_changed()

    def _current_field(self) -> str:
        return str(self.field_combo.currentData() or "status")

    def _current_op(self) -> str:
        return str(self.op_combo.currentData() or "eq")

    def _on_field_changed(self) -> None:
        fld = self._current_field()
        prev_op = self._current_op()
        ops = _ops_for_field(fld)

        self.op_combo.blockSignals(True)
        self.op_combo.clear()
        for op in ops:
            self.op_combo.addItem(tr(f"smart_shelves.op_{op}"), op)
        idx = self.op_combo.findData(prev_op)
        self.op_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.op_combo.blockSignals(False)

        if fld in _ENUM_FIELDS:
            self.val_combo.blockSignals(True)
            self.val_combo.clear()
            for code, lbl_key in _ENUM_FIELDS[fld]:
                self.val_combo.addItem(tr(lbl_key), code)
            self.val_combo.blockSignals(False)
        elif fld == "shelf":
            self.val_combo.blockSignals(True)
            self.val_combo.clear()
            for sid, sname in self._manual_shelves:
                self.val_combo.addItem(sname, sid)
            self.val_combo.blockSignals(False)
        elif fld in _NUMERIC_FIELDS:
            lo, hi, default_val = _NUMERIC_FIELDS[fld]
            self.val_spin.blockSignals(True)
            self.val_spin.setRange(lo, hi)
            self.val_spin.setValue(default_val)
            self.val_spin.blockSignals(False)

        self._sync_value_widget()
        self.changed.emit()

    def _on_op_changed(self) -> None:
        self._sync_value_widget()
        self.changed.emit()

    def _sync_value_widget(self) -> None:
        fld = self._current_field()
        op = self._current_op()
        if op in _VALUELESS_OPS:
            self.val_edit.setVisible(False)
            self.val_combo.setVisible(False)
            self.val_spin.setVisible(False)
            return
        if fld in _ENUM_FIELDS:
            self.val_edit.setVisible(False)
            self.val_combo.setVisible(True)
            self.val_spin.setVisible(False)
            return
        if fld == "shelf" and self._manual_shelves:
            self.val_edit.setVisible(False)
            self.val_combo.setVisible(True)
            self.val_spin.setVisible(False)
            return
        if fld in _NUMERIC_FIELDS:
            self.val_edit.setVisible(False)
            self.val_combo.setVisible(False)
            self.val_spin.setVisible(True)
            return
        self.val_edit.setPlaceholderText(
            tr("smart_shelves.ph_list_value") if op in ("in", "not_in") else tr("smart_shelves.ph_value")
        )
        self.val_edit.setVisible(True)
        self.val_combo.setVisible(False)
        self.val_spin.setVisible(False)

    def from_condition(self, cond: dict[str, Any]) -> None:
        """Заполняет виджет из словаря условия ``{"field", "op", "value"}``."""
        fld = str(cond.get("field") or "status").strip().lower()
        op = str(cond.get("op") or "eq").strip().lower()
        val = cond.get("value")

        f_idx = self.field_combo.findData(fld)
        if f_idx >= 0:
            self.field_combo.setCurrentIndex(f_idx)
        self._on_field_changed()

        op_idx = self.op_combo.findData(op)
        if op_idx >= 0:
            self.op_combo.setCurrentIndex(op_idx)
        self._sync_value_widget()

        if op in _VALUELESS_OPS:
            return
        if fld in _ENUM_FIELDS:
            v_idx = self.val_combo.findData(str(val or "").strip().lower())
            if v_idx >= 0:
                self.val_combo.setCurrentIndex(v_idx)
        elif fld == "shelf" and self._manual_shelves:
            matched = -1
            if isinstance(val, int):
                matched = self.val_combo.findData(val)
            else:
                sval = str(val or "").strip()
                if sval.isdigit():
                    matched = self.val_combo.findData(int(sval))
                else:
                    for i in range(self.val_combo.count()):
                        if self.val_combo.itemText(i).lower() == sval.lower():
                            matched = i
                            break
            if matched >= 0:
                self.val_combo.setCurrentIndex(matched)
        elif fld in _NUMERIC_FIELDS:
            try:
                self.val_spin.setValue(int(float(val)))
            except (TypeError, ValueError):
                pass
        else:
            if isinstance(val, (list, tuple)):
                self.val_edit.setText(", ".join(str(x) for x in val))
            else:
                self.val_edit.setText("" if val is None else str(val))

    def to_condition(self) -> dict[str, Any]:
        """Собирает словарь условия для сериализации в ``rules_json``."""
        fld = self._current_field()
        op = self._current_op()
        if op in _VALUELESS_OPS:
            return {"field": fld, "op": op}
        if fld in _ENUM_FIELDS:
            return {"field": fld, "op": op, "value": str(self.val_combo.currentData() or "")}
        if fld == "shelf" and self._manual_shelves:
            return {"field": fld, "op": op, "value": self.val_combo.currentData()}
        if fld in _NUMERIC_FIELDS:
            return {"field": fld, "op": op, "value": int(self.val_spin.value())}
        raw_text = self.val_edit.text().strip()
        if op in ("in", "not_in"):
            items = [x.strip() for x in raw_text.split(",") if x.strip()]
            return {"field": fld, "op": op, "value": items}
        return {"field": fld, "op": op, "value": raw_text}


class SmartShelfEditorDialog(QDialog):
    """Модальный конструктор правил умной полки с пресетами и живым предпросмотром совпадений."""

    def __init__(
        self,
        user_state: UserStatePort,
        parent: QWidget | None = None,
        *,
        shelf: SmartShelf | None = None,
        preview_callback: Callable[[SmartShelf], SmartShelfResult] | None = None,
    ) -> None:
        super().__init__(parent)
        self._store = user_state
        self._editing_shelf = shelf
        self._preview_callback = preview_callback
        self._color_hex = shelf.color_hex if shelf is not None else DEFAULT_SMART_SHELF_COLOR
        self._manual_shelves = [(s.id, s.name) for s in self._store.list_shelves()]
        self._condition_rows: list[ConditionRowWidget] = []
        self.saved_shelf: SmartShelf | None = None

        self.setWindowTitle(
            tr("smart_shelves.dlg_edit_title") if shelf is not None else tr("smart_shelves.dlg_create_title")
        )
        apply_themed_dialog_style(self, parent)
        self.setModal(True)
        self.setMinimumSize(640, 520)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        # --- Панель быстрого выбора шаблона ---
        preset_row = QHBoxLayout()
        preset_row.setSpacing(8)
        preset_row.addWidget(QLabel(tr("smart_shelves.lbl_preset")))
        self.preset_combo = QComboBox()
        self.preset_combo.addItem(tr("smart_shelves.preset_placeholder"), "")
        for p in SMART_SHELF_PRESETS:
            self.preset_combo.addItem(make_color_dot_icon(p.color_hex), tr(p.title_key), p.preset_id)
        preset_row.addWidget(self.preset_combo, 1)

        self.btn_apply_preset = QPushButton(tr("smart_shelves.btn_apply_preset"))
        self.btn_apply_preset.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_apply_preset.clicked.connect(self._on_apply_selected_preset)
        preset_row.addWidget(self.btn_apply_preset)
        root.addLayout(preset_row)

        # --- Основные параметры: название, цвет, область, сортировка, лимит ---
        meta_card = QFrame()
        meta_card.setObjectName("SectionCard")
        m_lay = QVBoxLayout(meta_card)
        m_lay.setContentsMargins(14, 12, 14, 12)
        m_lay.setSpacing(10)

        name_row = QHBoxLayout()
        name_row.setSpacing(8)
        name_row.addWidget(QLabel(tr("smart_shelves.lbl_name")))
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText(tr("smart_shelves.ph_name"))
        name_row.addWidget(self.name_edit, 1)

        self.btn_color = QPushButton(tr("smart_shelves.btn_color"))
        self.btn_color.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_color.clicked.connect(self._on_pick_color)
        self._refresh_color_button()
        name_row.addWidget(self.btn_color)
        m_lay.addLayout(name_row)

        scope_row = QHBoxLayout()
        scope_row.setSpacing(12)
        scope_row.addWidget(QLabel(tr("smart_shelves.lbl_scope")))
        self.chk_scope_inpx = QCheckBox(tr("smart_shelves.scope_inpx"))
        self.chk_scope_local = QCheckBox(tr("smart_shelves.scope_local"))
        self.chk_scope_online = QCheckBox(tr("smart_shelves.scope_online"))
        scope_row.addWidget(self.chk_scope_inpx)
        scope_row.addWidget(self.chk_scope_local)
        scope_row.addWidget(self.chk_scope_online)
        scope_row.addStretch()
        m_lay.addLayout(scope_row)

        opts_row = QHBoxLayout()
        opts_row.setSpacing(10)
        opts_row.addWidget(QLabel(tr("smart_shelves.lbl_match")))
        self.match_combo = QComboBox()
        self.match_combo.addItem(tr("smart_shelves.match_all"), "all")
        self.match_combo.addItem(tr("smart_shelves.match_any"), "any")
        opts_row.addWidget(self.match_combo)

        opts_row.addWidget(QLabel(tr("smart_shelves.lbl_sort")))
        self.sort_combo = QComboBox()
        for sort_key in VALID_SMART_SHELF_SORTS:
            self.sort_combo.addItem(tr(f"smart_shelves.sort_{sort_key}"), sort_key)
        opts_row.addWidget(self.sort_combo, 1)

        opts_row.addWidget(QLabel(tr("smart_shelves.lbl_max_items")))
        self.max_items_spin = QSpinBox()
        self.max_items_spin.setRange(10, 2000)
        self.max_items_spin.setSingleStep(50)
        self.max_items_spin.setValue(DEFAULT_SMART_SHELF_MAX_ITEMS)
        opts_row.addWidget(self.max_items_spin)
        m_lay.addLayout(opts_row)

        root.addWidget(meta_card)

        # --- Список условий ---
        cond_header = QHBoxLayout()
        lbl_cond = QLabel(tr("smart_shelves.lbl_conditions"))
        lbl_cond.setObjectName("SectionTitle")
        cond_header.addWidget(lbl_cond)
        cond_header.addStretch()
        self.btn_add_cond = QPushButton(tr("smart_shelves.btn_add_condition"))
        self.btn_add_cond.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_add_cond.clicked.connect(lambda: self.add_condition_row())
        cond_header.addWidget(self.btn_add_cond)
        root.addLayout(cond_header)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._cond_container = QWidget()
        self._cond_layout = QVBoxLayout(self._cond_container)
        self._cond_layout.setContentsMargins(0, 0, 0, 0)
        self._cond_layout.setSpacing(6)
        self._cond_layout.addStretch()
        scroll.setWidget(self._cond_container)
        root.addWidget(scroll, 1)

        # --- Предпросмотр совпадений ---
        prev_row = QHBoxLayout()
        prev_row.setSpacing(10)
        self.btn_preview = QPushButton(tr("smart_shelves.btn_preview"))
        self.btn_preview.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_preview.clicked.connect(self.run_preview)
        self.btn_preview.setEnabled(self._preview_callback is not None)
        prev_row.addWidget(self.btn_preview)

        self.lbl_preview = QLabel(
            tr("smart_shelves.preview_idle")
            if self._preview_callback is not None
            else tr("smart_shelves.preview_unavailable")
        )
        self.lbl_preview.setObjectName("RowDesc")
        self.lbl_preview.setWordWrap(True)
        prev_row.addWidget(self.lbl_preview, 1)
        root.addLayout(prev_row)

        # --- Кнопки диалога ---
        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self.btn_cancel = QPushButton(tr("common.cancel"))
        self.btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_cancel.clicked.connect(self.reject)
        btn_row.addWidget(self.btn_cancel)

        self.btn_save = QPushButton(tr("common.save"))
        self.btn_save.setObjectName("AccentButton")
        self.btn_save.setProperty("variant", "primary")
        self.btn_save.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_save.setDefault(True)
        self.btn_save.clicked.connect(self._on_save_clicked)
        btn_row.addWidget(self.btn_save)
        root.addLayout(btn_row)

        if shelf is not None:
            self._load_shelf(shelf)
        else:
            self._set_scope(DEFAULT_SMART_SHELF_SCOPE)
            self._set_sort(DEFAULT_SMART_SHELF_SORT)
            self.add_condition_row({"field": "status", "op": "eq", "value": "unread"})

    def _refresh_color_button(self) -> None:
        self.btn_color.setIcon(make_color_dot_icon(self._color_hex))

    def _on_pick_color(self) -> None:
        col = QColorDialog.getColor(QColor(self._color_hex), self, tr("common.choose_color"))
        if col.isValid():
            self._color_hex = col.name()
            self._refresh_color_button()

    def _set_scope(self, scope: Sequence[str]) -> None:
        sset = set(scope)
        self.chk_scope_inpx.setChecked("inpx" in sset)
        self.chk_scope_local.setChecked("local" in sset)
        self.chk_scope_online.setChecked("online" in sset)

    def _get_scope(self) -> list[str]:
        out: list[str] = []
        if self.chk_scope_inpx.isChecked():
            out.append("inpx")
        if self.chk_scope_local.isChecked():
            out.append("local")
        if self.chk_scope_online.isChecked():
            out.append("online")
        return out

    def _set_sort(self, sort_by: str) -> None:
        idx = self.sort_combo.findData(sort_by)
        self.sort_combo.setCurrentIndex(idx if idx >= 0 else 0)

    def _clear_condition_rows(self) -> None:
        for row in list(self._condition_rows):
            self._cond_layout.removeWidget(row)
            row.deleteLater()
        self._condition_rows.clear()

    def add_condition_row(self, cond: dict[str, Any] | None = None) -> ConditionRowWidget:
        """Добавляет новую строку условия в конструктор."""
        row = ConditionRowWidget(manual_shelves=self._manual_shelves, parent=self._cond_container)
        row.remove_requested.connect(self._remove_condition_row)
        if cond is not None:
            row.from_condition(cond)
        # Вставляем перед финальным stretch
        insert_idx = max(0, self._cond_layout.count() - 1)
        self._cond_layout.insertWidget(insert_idx, row)
        self._condition_rows.append(row)
        return row

    def _remove_condition_row(self, row: object) -> None:
        if isinstance(row, ConditionRowWidget) and row in self._condition_rows:
            self._condition_rows.remove(row)
            self._cond_layout.removeWidget(row)
            row.deleteLater()

    def _load_shelf(self, shelf: SmartShelf) -> None:
        self.name_edit.setText(shelf.name)
        self._color_hex = shelf.color_hex or DEFAULT_SMART_SHELF_COLOR
        self._refresh_color_button()
        self._set_scope(parse_smart_shelf_scope(shelf.scope_json))
        self._set_sort(shelf.sort_by)
        self.max_items_spin.setValue(int(shelf.max_items))

        ruleset = parse_smart_shelf_rules(shelf.rules_json)
        m_idx = self.match_combo.findData(ruleset.match)
        self.match_combo.setCurrentIndex(m_idx if m_idx >= 0 else 0)

        self._clear_condition_rows()
        if ruleset.conditions:
            for c in ruleset.conditions:
                self.add_condition_row({"field": c.field, "op": c.op, "value": c.value})
        else:
            self.add_condition_row({"field": "status", "op": "eq", "value": "unread"})

    def apply_preset(self, preset_id: str) -> bool:
        """Заполняет форму конструктора параметрами встроенного пресета."""
        preset: SmartShelfPreset | None = next(
            (p for p in SMART_SHELF_PRESETS if p.preset_id == preset_id),
            None,
        )
        if preset is None:
            return False
        if not self.name_edit.text().strip() or self._editing_shelf is None:
            self.name_edit.setText(tr(preset.title_key))
        self._color_hex = preset.color_hex or DEFAULT_SMART_SHELF_COLOR
        self._refresh_color_button()
        self._set_scope(preset.scope)
        self._set_sort(preset.sort_by)
        self.max_items_spin.setValue(int(preset.max_items))
        m_idx = self.match_combo.findData(str(preset.rules.get("match") or "all"))
        self.match_combo.setCurrentIndex(m_idx if m_idx >= 0 else 0)

        self._clear_condition_rows()
        for c in preset.rules.get("conditions") or ():
            if isinstance(c, dict):
                self.add_condition_row(c)
        return True

    def _on_apply_selected_preset(self) -> None:
        pid = str(self.preset_combo.currentData() or "").strip()
        if pid:
            self.apply_preset(pid)

    def build_payload(self) -> dict[str, Any]:
        """Возвращает текущие параметры умной полки из формы."""
        conditions = [row.to_condition() for row in self._condition_rows]
        rules = {
            "match": str(self.match_combo.currentData() or "all"),
            "conditions": conditions,
        }
        return {
            "name": self.name_edit.text().strip(),
            "color_hex": self._color_hex,
            "rules": rules,
            "scope": self._get_scope(),
            "sort_by": str(self.sort_combo.currentData() or DEFAULT_SMART_SHELF_SORT),
            "max_items": int(self.max_items_spin.value()),
        }

    def validate(self) -> str | None:
        """Проверяет корректность формы; возвращает текст ошибки или ``None``."""
        payload = self.build_payload()
        if not payload["name"]:
            return tr("smart_shelves.err_name_required")
        if not payload["scope"]:
            return tr("smart_shelves.err_scope_required")
        if not payload["rules"]["conditions"]:
            return tr("smart_shelves.err_conditions_required")
        return None

    def run_preview(self) -> SmartShelfResult | None:
        """Выполняет предпросмотр совпадений через ``preview_callback`` и обновляет подпись."""
        if self._preview_callback is None:
            self.lbl_preview.setText(tr("smart_shelves.preview_unavailable"))
            return None
        payload = self.build_payload()
        if not payload["scope"] or not payload["rules"]["conditions"]:
            self.lbl_preview.setText(self.validate() or tr("smart_shelves.preview_unavailable"))
            return None

        temp_shelf = SmartShelf(
            id=self._editing_shelf.id if self._editing_shelf is not None else -1,
            name=payload["name"] or "preview",
            rules_json=normalize_smart_shelf_rules_json(payload["rules"]),
            scope_json=normalize_smart_shelf_scope_json(payload["scope"]),
            color_hex=payload["color_hex"],
            sort_by=payload["sort_by"],
            max_items=payload["max_items"],
        )
        res = self._preview_callback(temp_shelf)
        if res.truncated:
            base = tr(
                "smart_shelves.preview_result_truncated",
                shown=len(res.items),
                total=res.total_matched,
            )
        else:
            base = tr("smart_shelves.preview_result", count=res.total_matched)

        uses_reader = any(c.get("field") == "on_reader" for c in payload["rules"]["conditions"])
        if uses_reader:
            inv_key = f"smart_shelves.preview_inventory_{res.inventory_source}"
            self.lbl_preview.setText(f"{base} ({tr(inv_key)})")
        else:
            self.lbl_preview.setText(base)
        return res

    def save_to_store(self) -> tuple[SmartShelf | None, str | None]:
        """Валидирует и сохраняет умную полку в ``user_state``. Возвращает ``(shelf, error_text)``."""
        err = self.validate()
        if err is not None:
            return None, err
        payload = self.build_payload()
        try:
            if self._editing_shelf is not None:
                updated = self._store.update_smart_shelf(
                    self._editing_shelf.id,
                    name=payload["name"],
                    rules=payload["rules"],
                    scope=payload["scope"],
                    color_hex=payload["color_hex"],
                    sort_by=payload["sort_by"],
                    max_items=payload["max_items"],
                )
                self.saved_shelf = updated
                return updated, None
            created = self._store.create_smart_shelf(
                name=payload["name"],
                rules=payload["rules"],
                scope=payload["scope"],
                color_hex=payload["color_hex"],
                sort_by=payload["sort_by"],
                max_items=payload["max_items"],
            )
            self.saved_shelf = created
            return created, None
        except sqlite3.IntegrityError:
            return None, tr("smart_shelves.err_name_exists", name=payload["name"])

    def _on_save_clicked(self) -> None:
        saved, err = self.save_to_store()
        if err is not None:
            show_themed_message(self, tr("common.warning"), err, "warning")
            return
        if saved is not None:
            self.accept()

    @classmethod
    def edit_or_create(
        cls,
        user_state: UserStatePort,
        parent: QWidget | None = None,
        *,
        shelf: SmartShelf | None = None,
        preview_callback: Callable[[SmartShelf], SmartShelfResult] | None = None,
    ) -> SmartShelf | None:
        """Открывает конструктор модально, освобождает через ``deleteLater()`` и возвращает сохранённую полку."""
        dlg = cls(user_state, parent, shelf=shelf, preview_callback=preview_callback)
        try:
            if dlg.exec() == QDialog.DialogCode.Accepted:
                return dlg.saved_shelf
            return None
        finally:
            dlg.deleteLater()


class ManageSmartShelvesDialog(QDialog):
    """Модальный диалог CRUD-управления умными полками с созданием из шаблонов."""

    def __init__(
        self,
        user_state: UserStatePort,
        parent: QWidget | None = None,
        *,
        preview_callback: Callable[[SmartShelf], SmartShelfResult] | None = None,
        on_smart_shelves_changed: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self._store = user_state
        self._preview_callback = preview_callback
        self._on_changed = on_smart_shelves_changed

        self.setWindowTitle(tr("smart_shelves.dlg_manage_title"))
        apply_themed_dialog_style(self, parent)
        self.setModal(True)
        self.setMinimumSize(520, 380)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        self.shelves_list = QListWidget()
        self.shelves_list.itemDoubleClicked.connect(lambda _it: self._on_edit())
        root.addWidget(self.shelves_list, 1)

        self.lbl_empty = QLabel(tr("smart_shelves.empty_list"))
        self.lbl_empty.setObjectName("RowDesc")
        self.lbl_empty.setWordWrap(True)
        root.addWidget(self.lbl_empty)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        self.btn_new = QPushButton(tr("smart_shelves.btn_new"))
        self.btn_new.setObjectName("AccentButton")
        self.btn_new.setProperty("variant", "primary")
        self.btn_new.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_new.clicked.connect(self._on_new)
        btn_row.addWidget(self.btn_new)

        self.btn_preset = QPushButton(tr("smart_shelves.btn_from_preset"))
        self.btn_preset.setCursor(Qt.CursorShape.PointingHandCursor)
        preset_menu = QMenu(self.btn_preset)
        for p in SMART_SHELF_PRESETS:
            act = preset_menu.addAction(make_color_dot_icon(p.color_hex), tr(p.title_key))
            act.triggered.connect(lambda _checked=False, pid=p.preset_id: self.create_from_preset(pid))
        self.btn_preset.setMenu(preset_menu)
        btn_row.addWidget(self.btn_preset)

        self.btn_edit = QPushButton(tr("smart_shelves.btn_edit"))
        self.btn_edit.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_edit.clicked.connect(self._on_edit)
        btn_row.addWidget(self.btn_edit)

        self.btn_delete = QPushButton(tr("smart_shelves.btn_delete"))
        self.btn_delete.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_delete.clicked.connect(self._on_delete)
        btn_row.addWidget(self.btn_delete)

        btn_row.addStretch()

        self.btn_close = QPushButton(tr("common.ok"))
        self.btn_close.setObjectName("SecondaryButton")
        self.btn_close.setProperty("variant", "secondary")
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close.clicked.connect(self.accept)
        btn_row.addWidget(self.btn_close)
        root.addLayout(btn_row)

        self.shelves_list.currentItemChanged.connect(lambda _c, _p: self._update_buttons())
        self.reload_list()

    def reload_list(self, select_id: int | None = None) -> None:
        self.shelves_list.clear()
        shelves = self._store.list_smart_shelves()
        self.lbl_empty.setVisible(len(shelves) == 0)
        sel_row = 0 if shelves else -1
        for idx, sh in enumerate(shelves):
            ruleset = parse_smart_shelf_rules(sh.rules_json)
            label = f"⚡ {sh.name}  ({len(ruleset.conditions)})"
            it = QListWidgetItem(make_color_dot_icon(sh.color_hex), label)
            it.setData(Qt.ItemDataRole.UserRole, sh.id)
            it.setToolTip(json.dumps(json.loads(sh.rules_json), ensure_ascii=False))
            self.shelves_list.addItem(it)
            if select_id is not None and sh.id == select_id:
                sel_row = idx
        if sel_row >= 0:
            self.shelves_list.setCurrentRow(sel_row)
        self._update_buttons()

    def _current_shelf(self) -> SmartShelf | None:
        it = self.shelves_list.currentItem()
        if it is None:
            return None
        return self._store.get_smart_shelf(int(it.data(Qt.ItemDataRole.UserRole)))

    def _update_buttons(self) -> None:
        has_sel = self._current_shelf() is not None
        self.btn_edit.setEnabled(has_sel)
        self.btn_delete.setEnabled(has_sel)

    def _notify_changed(self) -> None:
        if self._on_changed is not None:
            self._on_changed()

    def _on_new(self) -> None:
        created = SmartShelfEditorDialog.edit_or_create(
            self._store,
            self,
            shelf=None,
            preview_callback=self._preview_callback,
        )
        if created is not None:
            self._notify_changed()
            self.reload_list(select_id=created.id)

    def create_from_preset(self, preset_id: str) -> SmartShelf | None:
        """Создаёт умную полку из пресета (при конфликте имени подбирает свободный суффикс)."""
        preset = next((p for p in SMART_SHELF_PRESETS if p.preset_id == preset_id), None)
        if preset is None:
            return None
        base_name = tr(preset.title_key)
        candidate = base_name
        suffix = 2
        while True:
            try:
                created = self._store.create_smart_shelf(
                    name=candidate,
                    rules=preset.rules,
                    scope=preset.scope,
                    color_hex=preset.color_hex,
                    sort_by=preset.sort_by,
                    max_items=preset.max_items,
                )
                break
            except sqlite3.IntegrityError:
                candidate = f"{base_name} ({suffix})"
                suffix += 1
        self._notify_changed()
        self.reload_list(select_id=created.id)
        return created

    def _on_edit(self) -> None:
        sh = self._current_shelf()
        if sh is None:
            return
        updated = SmartShelfEditorDialog.edit_or_create(
            self._store,
            self,
            shelf=sh,
            preview_callback=self._preview_callback,
        )
        if updated is not None:
            self._notify_changed()
            self.reload_list(select_id=updated.id)

    def _on_delete(self) -> None:
        sh = self._current_shelf()
        if sh is None:
            return
        if not show_themed_confirm(self, tr("common.warning"), tr("smart_shelves.confirm_delete", name=sh.name)):
            return
        self._store.delete_smart_shelf(sh.id)
        self._notify_changed()
        self.reload_list()

    @classmethod
    def open_modal(
        cls,
        user_state: UserStatePort,
        parent: QWidget | None = None,
        *,
        preview_callback: Callable[[SmartShelf], SmartShelfResult] | None = None,
        on_smart_shelves_changed: Callable[[], None] | None = None,
    ) -> None:
        """Открывает менеджер умных полок модально и гарантированно освобождает через ``deleteLater()``."""
        dlg = cls(
            user_state,
            parent,
            preview_callback=preview_callback,
            on_smart_shelves_changed=on_smart_shelves_changed,
        )
        try:
            dlg.exec()
        finally:
            dlg.deleteLater()
