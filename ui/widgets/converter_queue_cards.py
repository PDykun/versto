"""Группированный карточный вид очереди конвертера (QListView + QAbstractListModel + QStyledItemDelegate)."""

from __future__ import annotations

import os
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from PyQt6.QtCore import (
    QAbstractListModel,
    QEvent,
    QModelIndex,
    QPoint,
    QRect,
    QRectF,
    QSize,
    Qt,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PyQt6.QtWidgets import (
    QFrame,
    QLabel,
    QListView,
    QStyle,
    QStyledItemDelegate,
    QToolTip,
    QVBoxLayout,
)

from core.i18n import LOCALE, tr
from core.queue_services import (
    build_converter_queue_groups,
    format_author_display,
    format_file_size_human,
    format_group_book_count,
    has_book_overrides,
)
from core.workers.import_workers import _is_network_or_external_path
from ui.svg_icons import SvgIconLabel, render_svg_pixmap
from ui.theme import DEFAULT_THEME_TOKENS, parse_qcolor
from ui.widgets.table_delegates import draw_vector_checkbox

ROLE_KIND = Qt.ItemDataRole.UserRole + 101
ROLE_ITEM_ID = Qt.ItemDataRole.UserRole + 102
ROLE_TABLE_ROW = Qt.ItemDataRole.UserRole + 103
ROLE_ROW_DATA = Qt.ItemDataRole.UserRole + 104

_CARD_HEIGHT = 70
_CARD_GAP = 8
_CARD_SLOT_HEIGHT = _CARD_HEIGHT + _CARD_GAP
_GROUP_HEADER_HEIGHT = 44
_GROUP_HEADER_FIRST_HEIGHT = 38
_CARD_RADIUS = 10.0
_COVER_W = 36
_COVER_H = 52
_ACTION_BTN_SIZE = 26
_ACTION_BTN_GAP = 4

_QUICK_ACTIONS: tuple[tuple[str, str, str], ...] = (
    ("edit", "edit_pencil", "converter.card_act_edit"),
    ("preview", "eye", "converter.card_act_preview"),
    ("convert", "download", "converter.card_act_convert"),
    ("more", "more_horizontal", "converter.card_act_more"),
)


def _format_profile_label(profile_key: str) -> str:
    clean = str(profile_key or "custom").strip().lower() or "custom"
    i18n_key = f"settings.opt_profile_{clean}"
    label = tr(i18n_key)
    if label == i18n_key:
        label = tr("settings.opt_profile_custom")
    return label


def _resolve_file_size_bytes(data: Mapping[str, Any]) -> int | None:
    for key in ("file_size", "size", "size_bytes"):
        val = data.get(key)
        if isinstance(val, (int, float)) and val > 0:
            return int(val)
    if data.get("archive_entry"):
        return None
    path = str(data.get("path") or "").strip()
    if path and not _is_network_or_external_path(path):
        try:
            st = os.stat(path)
            if st.st_size > 0:
                return int(st.st_size)
        except OSError:
            return None
    return None


class ConverterQueueModel(QAbstractListModel):
    """Плоская модель с заголовками групп и карточками книг для QListView очереди конвертера."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._entries: list[dict[str, Any]] = []
        self._row_by_item_id: dict[str, int] = {}
        self._size_cache: dict[str, int] = {}
        self._lang: str = str(LOCALE.lang_code or "ru")

    def rowCount(self, parent: QModelIndex | None = None) -> int:
        if parent is not None and parent.isValid():
            return 0
        return len(self._entries)

    def flags(self, index: QModelIndex) -> Qt.ItemFlag:
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        row = index.row()
        if row < 0 or row >= len(self._entries):
            return Qt.ItemFlag.NoItemFlags
        entry = self._entries[row]
        if entry.get("kind") == "group":
            return Qt.ItemFlag.ItemIsEnabled
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid():
            return None
        row = index.row()
        if row < 0 or row >= len(self._entries):
            return None
        entry = self._entries[row]
        if role == ROLE_KIND:
            return entry.get("kind")
        if role == ROLE_ITEM_ID:
            return entry.get("item_id")
        if role == ROLE_TABLE_ROW:
            return entry.get("table_row")
        if role == ROLE_ROW_DATA:
            return entry
        if role == Qt.ItemDataRole.DisplayRole:
            if entry.get("kind") == "group":
                return entry.get("title", "")
            meta = (entry.get("data") or {}).get("meta") or {}
            return str(meta.get("title") or (entry.get("data") or {}).get("display_name") or "")
        return None

    def entry_at(self, row: int) -> dict[str, Any] | None:
        if 0 <= row < len(self._entries):
            return self._entries[row]
        return None

    def row_for_item_id(self, item_id: str) -> int | None:
        return self._row_by_item_id.get(item_id)

    def all_book_item_ids(self) -> list[str]:
        return [e["item_id"] for e in self._entries if e.get("kind") == "book" and e.get("item_id")]

    def rebuild(
        self,
        visible_rows: Sequence[tuple[int, str, Mapping[str, Any], bool]],
        app_settings: Mapping[str, Any],
        *,
        lang: str | None = None,
        on_reader_checker: Callable[[Mapping[str, Any]], bool] | None = None,
    ) -> None:
        """Пересобирает сгруппированный список из видимых строк таблицы очереди."""
        eff_lang = str(lang or LOCALE.lang_code or "ru")
        self._lang = eff_lang
        ordered_pairs: list[tuple[str, Mapping[str, Any]]] = []
        row_meta_map: dict[str, tuple[int, bool]] = {}
        for table_row, item_id, data, checked in visible_rows:
            ordered_pairs.append((item_id, data))
            row_meta_map[item_id] = (table_row, bool(checked))

        groups = build_converter_queue_groups(ordered_pairs, app_settings)
        new_entries: list[dict[str, Any]] = []
        new_row_map: dict[str, int] = {}

        for grp_idx, grp in enumerate(groups):
            prof_label = _format_profile_label(grp["device_profile"])
            fmt_upper = str(grp["output_format"] or "").upper()
            preset_name = str(grp["style_preset"] or "").strip()

            title_parts = [p for p in (prof_label, fmt_upper, preset_name) if p]
            title_text = " • ".join(title_parts)
            count_text = format_group_book_count(grp["count"], lang=eff_lang)
            sub_parts = [p for p in (prof_label, fmt_upper, preset_name, count_text) if p]
            subtitle_text = " • ".join(sub_parts).upper()

            new_entries.append(
                {
                    "kind": "group",
                    "is_first": grp_idx == 0,
                    "device_profile": grp["device_profile"],
                    "output_format": grp["output_format"],
                    "style_preset": preset_name,
                    "title": title_text,
                    "subtitle": subtitle_text,
                    "count": grp["count"],
                }
            )

            for item_id, item_data in grp["items"]:
                table_row, is_checked = row_meta_map.get(item_id, (-1, False))
                cache_key = str(item_id or item_data.get("source_key") or "")
                size_bytes = self._size_cache.get(cache_key) if cache_key else None
                if size_bytes is None:
                    resolved = _resolve_file_size_bytes(item_data)
                    if resolved is not None:
                        size_bytes = resolved
                        if cache_key:
                            self._size_cache[cache_key] = resolved
                size_text = format_file_size_human(size_bytes, lang=eff_lang) if size_bytes else ""
                on_reader = bool(on_reader_checker(item_data)) if on_reader_checker is not None else False
                row_idx = len(new_entries)
                new_entries.append(
                    {
                        "kind": "book",
                        "item_id": item_id,
                        "table_row": table_row,
                        "checked": is_checked,
                        "data": item_data,
                        "eff_profile": grp["device_profile"],
                        "eff_format": fmt_upper,
                        "eff_preset": preset_name,
                        "has_overrides": has_book_overrides(item_data),
                        "on_reader": on_reader,
                        "file_size_text": size_text,
                    }
                )
                new_row_map[item_id] = row_idx

        self.beginResetModel()
        self._entries = new_entries
        self._row_by_item_id = new_row_map
        self.endResetModel()

    def set_item_checked(self, item_id: str, checked: bool) -> bool:
        row = self._row_by_item_id.get(item_id)
        if row is None or not (0 <= row < len(self._entries)):
            return False
        entry = self._entries[row]
        if bool(entry.get("checked")) == bool(checked):
            return False
        entry["checked"] = bool(checked)
        idx = self.index(row, 0)
        self.dataChanged.emit(idx, idx, [ROLE_ROW_DATA])
        return True

    def notify_item_changed(self, item_id: str) -> None:
        row = self._row_by_item_id.get(item_id)
        if row is None or not (0 <= row < len(self._entries)):
            return
        entry = self._entries[row]
        if not entry.get("file_size_text"):
            item_data = entry.get("data") or {}
            resolved = _resolve_file_size_bytes(item_data)
            if resolved is not None:
                cache_key = str(item_id or item_data.get("source_key") or "")
                if cache_key:
                    self._size_cache[cache_key] = resolved
                entry["file_size_text"] = format_file_size_human(resolved, lang=self._lang)
        idx = self.index(row, 0)
        self.dataChanged.emit(idx, idx, [ROLE_ROW_DATA])


class ConverterQueueCardDelegate(QStyledItemDelegate):
    """Отрисовывает заголовки групп и карточки книг очереди конвертера с обложкой, статусом и быстрыми кнопками."""

    def __init__(self, parent=None, tokens: Mapping[str, str] | None = None):
        super().__init__(parent)
        self._tokens: dict[str, str] = dict(DEFAULT_THEME_TOKENS["dark"])
        if tokens:
            self._tokens.update(tokens)
        self._cover_cache: OrderedDict[tuple[int, bytes, bytes, float], QPixmap] = OrderedDict()
        self._cover_cache_max = 256

    def set_tokens(self, tokens: Mapping[str, str] | None) -> None:
        if not tokens:
            return
        self._tokens = dict(DEFAULT_THEME_TOKENS["dark"])
        self._tokens.update(tokens)

    def _tok(self, key: str, fallback: str) -> QColor:
        return parse_qcolor(self._tokens.get(key, fallback), fallback)

    def sizeHint(self, option, index: QModelIndex) -> QSize:
        entry = index.data(ROLE_ROW_DATA)
        width = max(320, option.rect.width()) if option.rect.width() > 0 else 640
        if isinstance(entry, dict) and entry.get("kind") == "group":
            h = _GROUP_HEADER_FIRST_HEIGHT if entry.get("is_first") else _GROUP_HEADER_HEIGHT
            return QSize(width, h)
        return QSize(width, _CARD_SLOT_HEIGHT)

    @staticmethod
    def card_rect(option_rect: QRect) -> QRectF:
        return QRectF(
            float(option_rect.left() + 2),
            float(option_rect.top() + 2),
            max(100.0, float(option_rect.width() - 6)),
            float(_CARD_HEIGHT),
        )

    @staticmethod
    def checkbox_rect(card: QRectF) -> QRectF:
        size = 16.0
        return QRectF(card.left() + 12.0, card.center().y() - size / 2.0, size, size)

    @staticmethod
    def cover_rect(card: QRectF) -> QRectF:
        return QRectF(
            card.left() + 36.0,
            card.center().y() - _COVER_H / 2.0,
            float(_COVER_W),
            float(_COVER_H),
        )

    @staticmethod
    def action_button_rects(card: QRectF) -> list[tuple[str, QRectF]]:
        n = len(_QUICK_ACTIONS)
        total_w = n * _ACTION_BTN_SIZE + (n - 1) * _ACTION_BTN_GAP
        start_x = card.right() - 12.0 - total_w
        y = card.center().y() - _ACTION_BTN_SIZE / 2.0
        result: list[tuple[str, QRectF]] = []
        for idx, (act_id, _icon, _tip) in enumerate(_QUICK_ACTIONS):
            x = start_x + idx * (_ACTION_BTN_SIZE + _ACTION_BTN_GAP)
            result.append((act_id, QRectF(x, y, float(_ACTION_BTN_SIZE), float(_ACTION_BTN_SIZE))))
        return result

    @classmethod
    def hit_test(cls, option_rect: QRect, pos: QPoint, *, show_actions: bool) -> str | None:
        card = cls.card_rect(option_rect)
        pt = pos.toPointF() if hasattr(pos, "toPointF") else pos
        cb_rect = cls.checkbox_rect(card).adjusted(-6.0, -6.0, 6.0, 6.0)
        if cb_rect.contains(pt):
            return "checkbox"
        if show_actions:
            for act_id, rect in cls.action_button_rects(card):
                if rect.adjusted(-2.0, -2.0, 2.0, 2.0).contains(pt):
                    return act_id
        return None

    def _get_cover_pixmap(self, cover_bytes: bytes | None, dpr: float) -> QPixmap | None:
        if not cover_bytes:
            return None
        eff_dpr = max(1.0, round(float(dpr or 1.0), 2))
        key = (len(cover_bytes), cover_bytes[:24], cover_bytes[-16:], eff_dpr)
        cached = self._cover_cache.get(key)
        if cached is not None:
            self._cover_cache.move_to_end(key)
            return cached

        raw = QPixmap()
        if not raw.loadFromData(cover_bytes) or raw.isNull():
            return None

        pw = max(1, int(round(_COVER_W * eff_dpr)))
        ph = max(1, int(round(_COVER_H * eff_dpr)))
        scaled = raw.scaled(
            pw,
            ph,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        # Центрированный кроп под точное соотношение сторон обложки
        if scaled.width() > pw or scaled.height() > ph:
            cx = max(0, (scaled.width() - pw) // 2)
            cy = max(0, (scaled.height() - ph) // 2)
            scaled = scaled.copy(cx, cy, pw, ph)

        rounded = QPixmap(pw, ph)
        rounded.setDevicePixelRatio(eff_dpr)
        rounded.fill(Qt.GlobalColor.transparent)
        p = QPainter(rounded)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(0.0, 0.0, float(_COVER_W), float(_COVER_H)), 4.0, 4.0)
        p.setClipPath(clip)
        p.drawPixmap(QRectF(0.0, 0.0, float(_COVER_W), float(_COVER_H)), scaled, QRectF(scaled.rect()))
        p.end()

        self._cover_cache[key] = rounded
        while len(self._cover_cache) > self._cover_cache_max:
            self._cover_cache.popitem(last=False)
        return rounded

    def _resolve_status_segment(self, entry: Mapping[str, Any]) -> tuple[str, QColor]:
        data = entry.get("data") or {}
        status_code = str(data.get("status") or "").strip().lower()
        warnings = data.get("warnings")
        content_modified = bool(data.get("content_modified", False))
        is_duplicate = bool(data.get("is_duplicate", False))
        on_reader = bool(entry.get("on_reader", False))

        c_muted = self._tok("text_secondary", "#9AA2B1")
        c_accent = self._tok("accent", "#5E9BFF")
        c_ok = self._tok("status_ok", "#4CC38A")
        c_warn = self._tok("status_warn", "#E5B567")
        c_err = self._tok("status_err", "#E56B6F")

        if status_code == "running":
            return tr("converter.status_running"), c_accent
        if status_code == "ok":
            return tr("converter.status_ok"), c_ok
        if status_code == "error":
            return tr("converter.status_error"), c_err
        if status_code == "cancelled":
            return tr("converter.status_cancelled"), c_muted
        if status_code == "skipped":
            return tr("converter.status_skipped"), c_muted
        if warnings:
            return tr("converter.status_warnings", count=len(warnings)), c_warn
        if content_modified:
            return tr("converter.status_cleaned"), c_accent
        if is_duplicate:
            return tr("converter.status_duplicate"), c_warn
        if on_reader:
            return tr("reader.badge_on_reader"), c_ok
        return tr("converter.card_status_ready"), c_muted

    def _paint_group_header(self, painter: QPainter, option, entry: Mapping[str, Any]) -> None:
        rect = option.rect
        top_pad = 4 if entry.get("is_first") else 10
        left = rect.left() + 4
        avail_w = max(80, rect.width() - 8)

        title_font = QFont(option.font)
        title_font.setPixelSize(13)
        title_font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(title_font)
        painter.setPen(self._tok("row_text", "#E6E8EE"))
        title_elided = QFontMetrics(title_font).elidedText(
            str(entry.get("title") or ""), Qt.TextElideMode.ElideRight, avail_w
        )
        painter.drawText(
            QRect(left, rect.top() + top_pad, avail_w, 18),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            title_elided,
        )

        sub_font = QFont(option.font)
        sub_font.setPixelSize(10)
        sub_font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(sub_font)
        painter.setPen(self._tok("text_secondary", "#9AA2B1"))
        sub_elided = QFontMetrics(sub_font).elidedText(
            str(entry.get("subtitle") or ""), Qt.TextElideMode.ElideRight, avail_w
        )
        painter.drawText(
            QRect(left, rect.top() + top_pad + 18, avail_w, 15),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            sub_elided,
        )

    def paint(self, painter: QPainter, option, index: QModelIndex) -> None:
        entry = index.data(ROLE_ROW_DATA)
        if not isinstance(entry, dict):
            return

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        if entry.get("kind") == "group":
            self._paint_group_header(painter, option, entry)
            painter.restore()
            return

        widget = option.widget
        dpr = float(widget.devicePixelRatioF() or 1.0) if widget is not None else 1.0
        hovered_row = getattr(widget, "_hovered_row", -1) if widget is not None else -1
        hovered_part = getattr(widget, "_hovered_part", None) if widget is not None else None

        is_selected = bool(option.state & QStyle.StateFlag.State_Selected)
        is_hovered = hovered_row == index.row()
        is_checked = bool(entry.get("checked", False))
        has_overrides = bool(entry.get("has_overrides", False))
        show_actions = is_selected or is_hovered

        card = self.card_rect(option.rect)
        card_path = QPainterPath()
        card_path.addRoundedRect(card, _CARD_RADIUS, _CARD_RADIUS)

        # 1. Фон и рамка карточки
        if is_selected:
            grad = QLinearGradient(card.topLeft(), card.bottomRight())
            grad.setColorAt(0.0, self._tok("row_sel_start", "#233047"))
            grad.setColorAt(0.5, self._tok("row_sel_mid", "#25344E"))
            grad.setColorAt(1.0, self._tok("row_sel_end", "#212E44"))
            painter.fillPath(card_path, grad)
            border_col = self._tok("row_sel_border", "#5E9BFF")
            painter.setPen(QPen(border_col, 1.5))
            painter.drawPath(card_path)
        else:
            bg_start = self._tok("row_bg_start", "#1E222A")
            bg_end = self._tok("row_bg_end", "#20242C")
            if is_hovered:
                bg_start = bg_start.lighter(108) if bg_start.lightness() < 128 else bg_start.darker(103)
                bg_end = bg_end.lighter(108) if bg_end.lightness() < 128 else bg_end.darker(103)
            grad = QLinearGradient(card.topLeft(), card.bottomLeft())
            grad.setColorAt(0.0, bg_start)
            grad.setColorAt(1.0, bg_end)
            painter.fillPath(card_path, grad)
            border_col = self._tok("row_border", "#2D323E")
            if is_hovered:
                border_col = self._tok("accent", "#5E9BFF")
                border_col.setAlpha(135)
            painter.setPen(QPen(border_col, 1.0))
            painter.drawPath(card_path)

        # 2. Векторный чекбокс слева (видим при checked/selected/hovered; в покое едва заметен)
        cb_rect = self.checkbox_rect(card)
        if is_checked or is_selected or is_hovered:
            draw_vector_checkbox(
                painter,
                cb_rect,
                Qt.CheckState.Checked if is_checked else Qt.CheckState.Unchecked,
                palette=option.palette,
                hovered=(is_hovered and hovered_part == "checkbox"),
            )
        else:
            painter.save()
            painter.setOpacity(0.32)
            draw_vector_checkbox(
                painter,
                cb_rect,
                Qt.CheckState.Unchecked,
                palette=option.palette,
                hovered=False,
            )
            painter.restore()

        # 3. Миниатюра обложки 36x52
        cov_rect = self.cover_rect(card)
        data = entry.get("data") or {}
        cov_pix = self._get_cover_pixmap(data.get("cover_bytes"), dpr)
        if cov_pix is not None:
            painter.drawPixmap(int(round(cov_rect.left())), int(round(cov_rect.top())), cov_pix)
            cov_border = QColor(self._tok("row_border", "#2D323E"))
            cov_border.setAlpha(140)
            painter.setPen(QPen(cov_border, 1.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(cov_rect, 4.0, 4.0)
        elif data.get("lazy_cover_pending"):
            accent_col = self._tok("accent", "#5E9BFF")
            ph_bg = QColor(accent_col)
            ph_bg.setAlpha(28)
            ph_border = QColor(accent_col)
            ph_border.setAlpha(140)
            painter.setPen(QPen(ph_border, 1.0))
            painter.setBrush(ph_bg)
            painter.drawRoundedRect(cov_rect, 4.0, 4.0)
            icon_col = QColor(accent_col)
            icon_col.setAlpha(190)
            ph_icon = render_svg_pixmap("refresh", icon_col, size=16, dpr=dpr)
            if not ph_icon.isNull():
                ix = int(round(cov_rect.center().x() - 8.0))
                iy = int(round(cov_rect.center().y() - 8.0))
                painter.drawPixmap(ix, iy, ph_icon)
            bar_col = QColor(accent_col)
            bar_col.setAlpha(175)
            painter.save()
            cov_clip = QPainterPath()
            cov_clip.addRoundedRect(cov_rect, 4.0, 4.0)
            painter.setClipPath(cov_clip)
            painter.fillRect(QRectF(cov_rect.left(), cov_rect.bottom() - 2.5, cov_rect.width() * 0.65, 2.5), bar_col)
            painter.restore()
        else:
            ph_bg = QColor(self._tok("row_border", "#2D323E"))
            ph_bg.setAlpha(95)
            painter.setPen(QPen(self._tok("row_border", "#2D323E"), 1.0))
            painter.setBrush(ph_bg)
            painter.drawRoundedRect(cov_rect, 4.0, 4.0)
            ph_icon = render_svg_pixmap("book_cover", self._tok("text_secondary", "#9AA2B1"), size=18, dpr=dpr)
            if not ph_icon.isNull():
                ix = int(round(cov_rect.center().x() - 9.0))
                iy = int(round(cov_rect.center().y() - 9.0))
                painter.drawPixmap(ix, iy, ph_icon)

        # 4. Правая область: быстрые кнопки (hover/selected) + капсула «Свой стиль»
        right_edge = card.right() - 12.0
        if show_actions:
            btn_rects = self.action_button_rects(card)
            icon_base = self._tok("row_sel_text" if is_selected else "text_secondary", "#9AA2B1")
            icon_hover = self._tok("accent", "#5E9BFF")
            for (act_id, icon_name, _tip), (_r_id, brect) in zip(_QUICK_ACTIONS, btn_rects, strict=True):
                btn_hov = is_hovered and hovered_part == act_id
                if btn_hov:
                    hb = QColor(icon_hover)
                    hb.setAlpha(38)
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(hb)
                    painter.drawRoundedRect(brect, 6.0, 6.0)
                pix = render_svg_pixmap(icon_name, icon_hover if btn_hov else icon_base, size=15, dpr=dpr)
                if not pix.isNull():
                    ix = int(round(brect.center().x() - 7.5))
                    iy = int(round(brect.center().y() - 7.5))
                    painter.drawPixmap(ix, iy, pix)
            right_edge = btn_rects[0][1].left() - 10.0

        if has_overrides:
            badge_text = tr("converter.card_override_badge")
            badge_font = QFont(option.font)
            badge_font.setPixelSize(11)
            badge_font.setWeight(QFont.Weight.DemiBold)
            fm_b = QFontMetrics(badge_font)
            bw = fm_b.horizontalAdvance(badge_text) + 20.0
            bh = 24.0
            if right_edge - bw > cov_rect.right() + 90.0:
                brect = QRectF(right_edge - bw, card.center().y() - bh / 2.0, bw, bh)
                warn_col = self._tok("status_warn", "#E5B567")
                fill_col = QColor(warn_col)
                fill_col.setAlpha(34)
                border_col = QColor(warn_col)
                border_col.setAlpha(155)
                painter.setPen(QPen(border_col, 1.0))
                painter.setBrush(fill_col)
                painter.drawRoundedRect(brect, bh / 2.0, bh / 2.0)
                painter.setFont(badge_font)
                painter.setPen(warn_col)
                painter.drawText(brect, Qt.AlignmentFlag.AlignCenter, badge_text)
                right_edge = brect.left() - 10.0

        # 5. Центральная текстовая область (строка 1: Название • Автор; строка 2: Серия • Формат • Размер • Статус)
        text_left = cov_rect.right() + 12.0
        text_w = max(40.0, right_edge - text_left)
        meta = data.get("meta") or {}
        title_str = str(meta.get("title") or data.get("display_name") or "").strip()
        author_str = format_author_display(meta)

        title_font = QFont(option.font)
        title_font.setPixelSize(13)
        title_font.setWeight(QFont.Weight.DemiBold)
        fm_title = QFontMetrics(title_font)

        author_font = QFont(option.font)
        author_font.setPixelSize(12)
        author_font.setWeight(QFont.Weight.Normal)
        fm_author = QFontMetrics(author_font)

        line1_y = card.top() + 14.0
        line1_h = 20.0
        title_col = self._tok("row_sel_text" if is_selected else "row_text", "#E6E8EE")
        muted_col = self._tok("text_secondary", "#9AA2B1")

        if author_str:
            sep = "  •  "
            sep_w = fm_author.horizontalAdvance(sep)
            author_w = fm_author.horizontalAdvance(author_str)
            # Гарантируем, что название получает не меньше 55% ширины
            max_title_w = max(int(text_w * 0.55), int(text_w - sep_w - min(author_w, int(text_w * 0.42))))
            elided_title = fm_title.elidedText(title_str, Qt.TextElideMode.ElideRight, max(20, max_title_w))
            actual_title_w = fm_title.horizontalAdvance(elided_title)

            painter.setFont(title_font)
            painter.setPen(title_col)
            painter.drawText(
                QRectF(text_left, line1_y, actual_title_w + 2.0, line1_h),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                elided_title,
            )

            rem_w = int(text_w - actual_title_w)
            if rem_w > sep_w + 16:
                painter.setFont(author_font)
                painter.setPen(muted_col)
                elided_author = fm_author.elidedText(
                    f"{sep}{author_str}", Qt.TextElideMode.ElideRight, rem_w
                )
                painter.drawText(
                    QRectF(text_left + actual_title_w, line1_y, float(rem_w), line1_h),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    elided_author,
                )
        else:
            painter.setFont(title_font)
            painter.setPen(title_col)
            elided_title = fm_title.elidedText(title_str, Qt.TextElideMode.ElideRight, int(text_w))
            painter.drawText(
                QRectF(text_left, line1_y, text_w, line1_h),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                elided_title,
            )

        # Строка 2: Серия #N • Формат • Размер • Статус
        series_name = str(meta.get("series") or "").strip()
        series_num = str(meta.get("num") or "").strip()
        series_str = f"{series_name} #{series_num}" if (series_name and series_num) else series_name
        eff_fmt = str(entry.get("eff_format") or "").strip().upper()
        size_str = str(entry.get("file_size_text") or "").strip()
        status_text, status_col = self._resolve_status_segment(entry)

        prefix_parts = [p for p in (series_str, eff_fmt, size_str) if p]
        prefix_text = " • ".join(prefix_parts)

        meta_font = QFont(option.font)
        meta_font.setPixelSize(11)
        meta_font.setWeight(QFont.Weight.Normal)
        fm_meta = QFontMetrics(meta_font)
        line2_y = card.top() + 37.0
        line2_h = 18.0

        painter.setFont(meta_font)
        cur_x = text_left
        avail_line2 = int(text_w)
        if prefix_text:
            status_reserve = min(int(text_w * 0.45), fm_meta.horizontalAdvance(f" • {status_text}")) if status_text else 0
            max_prefix_w = max(30, avail_line2 - status_reserve)
            elided_prefix = fm_meta.elidedText(prefix_text, Qt.TextElideMode.ElideRight, max_prefix_w)
            painter.setPen(muted_col)
            painter.drawText(
                QRectF(cur_x, line2_y, float(max_prefix_w + 2), line2_h),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                elided_prefix,
            )
            cur_x += fm_meta.horizontalAdvance(elided_prefix)

        if status_text:
            rem2 = int(text_left + text_w - cur_x)
            if prefix_text and rem2 > 20:
                sep_dot = " • "
                painter.setPen(muted_col)
                sep_dot_w = fm_meta.horizontalAdvance(sep_dot)
                painter.drawText(
                    QRectF(cur_x, line2_y, float(sep_dot_w + 2), line2_h),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    sep_dot,
                )
                cur_x += sep_dot_w
                rem2 = int(text_left + text_w - cur_x)
            if rem2 > 14:
                painter.setPen(status_col)
                elided_status = fm_meta.elidedText(status_text, Qt.TextElideMode.ElideRight, rem2)
                painter.drawText(
                    QRectF(cur_x, line2_y, float(rem2), line2_h),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    elided_status,
                )

        # 6. Тонкий прогресс-бар (3 px) по нижней кромке карточки при активной конвертации
        progress = float(data.get("progress", 0.0) or 0.0)
        status_code = str(data.get("status") or "").strip().lower()
        if status_code == "running" or (0.0 < progress < 1.0):
            clamped = max(0.08, min(1.0, progress if progress > 0.0 else 0.35))
            painter.save()
            painter.setClipPath(card_path)
            bar_h = 3.0
            bar_rect = QRectF(card.left(), card.bottom() - bar_h, card.width() * clamped, bar_h)
            painter.fillRect(bar_rect, self._tok("accent", "#5E9BFF"))
            painter.restore()

        painter.restore()


class ConverterQueueCardsView(QListView):
    """Виртуализированный QListView с группированными карточками очереди конвертера."""

    checkbox_toggled = pyqtSignal(str)
    quick_action_triggered = pyqtSignal(str, str, QPoint)
    card_double_clicked = pyqtSignal(str)
    card_context_menu_requested = pyqtSignal(str, QPoint)
    delete_requested = pyqtSignal()
    toggle_check_requested = pyqtSignal()
    reorder_requested = pyqtSignal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ConverterCardsView")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setMouseTracking(True)
        self.setSelectionMode(QListView.SelectionMode.ExtendedSelection)
        self.setSelectionBehavior(QListView.SelectionBehavior.SelectRows)
        self.setVerticalScrollMode(QListView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setUniformItemSizes(False)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setSpacing(0)

        self._hovered_row: int = -1
        self._hovered_part: str | None = None

        self.cards_model = ConverterQueueModel(self)
        self.setModel(self.cards_model)
        self.cards_delegate = ConverterQueueCardDelegate(self)
        self.setItemDelegate(self.cards_delegate)

        # Подсказка пустого состояния поверх viewport (синхронна с table_empty_overlay)
        ov_layout = QVBoxLayout(self.viewport())
        ov_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ov_layout.setContentsMargins(24, 24, 24, 24)
        self.empty_overlay = QFrame(self.viewport())
        self.empty_overlay.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.empty_overlay.setStyleSheet("background: transparent; border: none;")
        ov_box = QVBoxLayout(self.empty_overlay)
        ov_box.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ov_box.setSpacing(6)
        self.empty_icon = SvgIconLabel("bolt", icon_size=28)
        self.empty_icon.setStyleSheet("background: transparent;")
        ov_title = QLabel(tr("converter.banner_title"))
        ov_title.setObjectName("RowTitle")
        ov_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ov_desc = QLabel(tr("converter.banner_desc"))
        ov_desc.setObjectName("RowDesc")
        ov_desc.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ov_desc.setWordWrap(True)
        ov_box.addWidget(self.empty_icon, 0, Qt.AlignmentFlag.AlignHCenter)
        ov_box.addWidget(ov_title)
        ov_box.addWidget(ov_desc)
        ov_layout.addWidget(self.empty_overlay)

    def set_empty_state_visible(self, visible: bool) -> None:
        self.empty_overlay.setVisible(bool(visible))

    def _hit_info(self, pos: QPoint) -> tuple[QModelIndex, dict[str, Any] | None, str | None]:
        index = self.indexAt(pos)
        if not index.isValid():
            return index, None, None
        entry = self.cards_model.entry_at(index.row())
        if not isinstance(entry, dict) or entry.get("kind") != "book":
            return index, entry, None
        rect = self.visualRect(index)
        is_selected = self.selectionModel().isSelected(index) if self.selectionModel() is not None else False
        show_actions = is_selected or (self._hovered_row == index.row())
        part = self.cards_delegate.hit_test(rect, pos, show_actions=show_actions)
        return index, entry, part

    def mouseMoveEvent(self, event) -> None:
        pos = event.position().toPoint() if hasattr(event, "position") else event.pos()
        index = self.indexAt(pos)
        prev_row, prev_part = self._hovered_row, self._hovered_part
        if index.isValid():
            entry = self.cards_model.entry_at(index.row())
            if isinstance(entry, dict) and entry.get("kind") == "book":
                self._hovered_row = index.row()
                rect = self.visualRect(index)
                self._hovered_part = self.cards_delegate.hit_test(rect, pos, show_actions=True)
            else:
                self._hovered_row = -1
                self._hovered_part = None
        else:
            self._hovered_row = -1
            self._hovered_part = None

        if self._hovered_part is not None:
            self.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.viewport().unsetCursor()

        if self._hovered_row != prev_row or self._hovered_part != prev_part:
            self.viewport().update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        if self._hovered_row != -1 or self._hovered_part is not None:
            self._hovered_row = -1
            self._hovered_part = None
            self.viewport().unsetCursor()
            self.viewport().update()
        super().leaveEvent(event)

    def viewportEvent(self, event) -> bool:
        if event.type() == QEvent.Type.ToolTip:
            pos = event.pos()
            index, entry, part = self._hit_info(pos)
            if isinstance(entry, dict) and entry.get("kind") == "book" and part in {"edit", "preview", "convert", "more"}:
                tip_key = next((tk for aid, _ic, tk in _QUICK_ACTIONS if aid == part), "")
                if tip_key:
                    QToolTip.showText(event.globalPos(), tr(tip_key), self)
                    return True
            QToolTip.hideText()
        return super().viewportEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint() if hasattr(event, "position") else event.pos()
            index, entry, part = self._hit_info(pos)
            if isinstance(entry, dict) and entry.get("kind") == "book":
                item_id = str(entry.get("item_id") or "")
                if part == "checkbox" and item_id:
                    self.checkbox_toggled.emit(item_id)
                    event.accept()
                    return
                if part in {"edit", "preview", "convert", "more"} and item_id:
                    gpos = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else self.viewport().mapToGlobal(pos)
                    self.quick_action_triggered.emit(item_id, part, gpos)
                    event.accept()
                    return
            elif isinstance(entry, dict) and entry.get("kind") == "group":
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint() if hasattr(event, "position") else event.pos()
            _index, entry, part = self._hit_info(pos)
            if isinstance(entry, dict) and entry.get("kind") == "book" and part is None:
                item_id = str(entry.get("item_id") or "")
                if item_id:
                    self.card_double_clicked.emit(item_id)
                    event.accept()
                    return
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event) -> None:
        pos = event.pos()
        index = self.indexAt(pos)
        if not index.isValid():
            return
        entry = self.cards_model.entry_at(index.row())
        if not isinstance(entry, dict) or entry.get("kind") != "book":
            return
        item_id = str(entry.get("item_id") or "")
        if item_id:
            self.card_context_menu_requested.emit(item_id, event.globalPos())
            event.accept()

    def keyPressEvent(self, event) -> None:
        key = event.key()
        mods = event.modifiers()
        if key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.delete_requested.emit()
            event.accept()
            return
        if key == Qt.Key.Key_Space and not (mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier)):
            self.toggle_check_requested.emit()
            event.accept()
            return
        if (mods & Qt.KeyboardModifier.AltModifier) and key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            self.reorder_requested.emit(-1 if key == Qt.Key.Key_Up else 1)
            event.accept()
            return
        super().keyPressEvent(event)


__all__ = [
    "ROLE_ITEM_ID",
    "ROLE_KIND",
    "ROLE_ROW_DATA",
    "ROLE_TABLE_ROW",
    "ConverterQueueCardDelegate",
    "ConverterQueueCardsView",
    "ConverterQueueModel",
]
