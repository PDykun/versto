"""Миксин управления шрифтами, виньетками и отложенным сохранением стилей для PreviewController."""

from __future__ import annotations

import collections
import os

from PyQt6.QtCore import QSize, Qt, QTimer, QUrl
from PyQt6.QtGui import QColor, QDesktopServices, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import QFileDialog

from core.css_preview import (
    VALID_FONT_EXTENSIONS,
    install_user_fonts,
    parse_ttf_names,
)
from core.i18n import tr
from core.logger import get_logger
from ui.dialogs import show_themed_message
from ui.theme import load_font_preview_info

logger = get_logger("app")
_MAX_VIGNETTE_ICON_CACHE = 128


def _cssv(host):
    views = getattr(host, "views", None)
    return getattr(views, "css", None) if views is not None else None


class PreviewAssetsMixin:
    """Управление пользовательскими шрифтами, виньетками и debounce-сохранением стилей."""

    def register_all_fonts(self):
        if not os.path.exists(self.fonts_dir):
            return
        for f in os.listdir(self.fonts_dir):
            if f.lower().endswith(('.ttf', '.otf', '.woff', '.woff2')):
                full_path = os.path.join(self.fonts_dir, f)
                preview_info = load_font_preview_info(full_path) or {}
                qt_family = preview_info.get('family') or None
                names = parse_ttf_names(full_path)
                best = qt_family or names.get(1) or names.get(4) or names.get(6) or os.path.splitext(f)[0]
                self.font_map[f] = {
                    'family': qt_family or names.get(1),
                    'full': names.get(4),
                    'ps': names.get(6),
                    'best_name': best,
                    'style_name': preview_info.get('style_name', ''),
                    'weight': preview_info.get('weight', 400),
                    'italic': preview_info.get('italic', False),
                    'supports_latin': preview_info.get('supports_latin', True),
                    'sample': preview_info.get('sample', ''),
                    'path': preview_info.get('path', full_path),
                }

    def resolve_font_family(self, font_filename):
        if not font_filename or font_filename in ("__none__", "Нет", "None"):
            return "Georgia"
        info = self.font_map.get(font_filename)
        return (info.get('family') or info.get('best_name') or "Georgia") if info else "Georgia"

    def resolve_font_preview_info(self, font_filename):
        if not font_filename or font_filename in ("__none__", "Нет", "None"):
            return None
        info = self.font_map.get(font_filename)
        if info is not None:
            return info
        fonts_dir = getattr(self, "fonts_dir", "")
        if fonts_dir:
            full_path = os.path.join(fonts_dir, font_filename)
            if os.path.isfile(full_path):
                loaded = load_font_preview_info(full_path)
                if loaded is not None:
                    self.font_map[font_filename] = loaded
                return loaded
        return None

    def get_available_fonts(self):
        fonts = []
        if os.path.exists(self.fonts_dir):
            for f in sorted(os.listdir(self.fonts_dir)):
                if f.lower().endswith(VALID_FONT_EXTENSIONS):
                    fonts.append(f)
        return fonts or ["PT-Astra-Serif_Regular.ttf", "PomorskyUnicode.otf"]

    def _refresh_font_combos(self):
        available = self.get_available_fonts()
        font_options = [(tr("styles.font_none"), "__none__")] + [(f, f) for f in available]
        css_view = _cssv(self)
        self._loading_css = True
        try:
            if css_view is not None:
                for cb_name in ("font_para_cb", "font_drop_cb", "font_title_cb", "font_author_cb"):
                    cb = getattr(css_view, cb_name, None)
                    if cb is None:
                        continue
                    delegate = cb.itemDelegate()
                    if hasattr(delegate, "clear_cache"):
                        delegate.clear_cache()
                    cur_val = self._get_combo_data(cb, "__none__")
                    self._populate_data_combo(cb, font_options, cur_val)
        finally:
            self._loading_css = False
        lbl_hint = getattr(css_view, "lbl_fonts_drop_hint", None) if css_view is not None else None
        if lbl_hint is not None:
            lbl_hint.setText(tr("styles.drop_fonts_hint", count=len(available)))

    def _install_font_files(self, filepaths):
        installed, errors = install_user_fonts(filepaths, self.fonts_dir)
        if installed:
            self.register_all_fonts()
            self._refresh_font_combos()
            self.refresh_preview()
            logger.info("Установлены пользовательские шрифты: %s", ", ".join(installed))
        if errors:
            err_txt = "\n".join(f"{name}: {msg}" for name, msg in errors)
            show_themed_message(self._qt_parent(), tr("common.warning"), tr("styles.err_fonts_install", e=err_txt), "warning")
        elif installed:
            self._notify_preview_info(
                tr("common.success"),
                tr("styles.msg_fonts_installed", count=len(installed), names=", ".join(installed)),
            )

    def add_user_fonts_clicked(self):
        files, _ = QFileDialog.getOpenFileNames(
            self._qt_parent(), tr("styles.dlg_select_fonts"), "", tr("styles.filter_fonts")
        )
        if files:
            self._install_font_files(files)

    def open_fonts_folder_clicked(self):
        os.makedirs(self.fonts_dir, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.abspath(self.fonts_dir)))

    def _get_vignettes_dir(self):
        base_dir = getattr(self, "base_dir", "") or os.path.dirname(os.path.abspath(self.fonts_dir))
        return os.path.join(base_dir, "vignettes")

    def _build_vignette_icon(self, abs_path):
        if not abs_path or not os.path.isfile(abs_path):
            return QIcon()
        cache = getattr(self, "_vignette_icon_cache", None)
        if not isinstance(cache, collections.OrderedDict):
            cache = collections.OrderedDict()
            self._vignette_icon_cache = cache
        try:
            mtime = os.path.getmtime(abs_path)
        except OSError:
            return QIcon()
        cache_key = (abs_path, mtime)
        if cache_key in cache:
            cache.move_to_end(cache_key)
            return cache[cache_key]
        pm = QPixmap(abs_path)
        if pm.isNull():
            return QIcon()
        w, h = 56, 16
        canvas = QPixmap(w, h)
        canvas.fill(QColor("#FAF7F0"))
        scaled = pm.scaled(w - 4, h - 2, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        painter = QPainter(canvas)
        try:
            x = (w - scaled.width()) // 2
            y = (h - scaled.height()) // 2
            painter.drawPixmap(x, y, scaled)
        finally:
            painter.end()
        icon = QIcon(canvas)
        cache[cache_key] = icon
        while len(cache) > _MAX_VIGNETTE_ICON_CACHE:
            cache.popitem(last=False)
        return icon

    def _build_vignette_slot_options(self):
        from core.vignettes import VIGNETTE_VALUE_BUILTIN, VIGNETTE_VALUE_NONE, list_available_vignettes

        opts = [
            (tr("styles.vignette_opt_none"), VIGNETTE_VALUE_NONE, ""),
            (tr("styles.vignette_opt_builtin"), VIGNETTE_VALUE_BUILTIN, ""),
        ]
        for asset in list_available_vignettes(self._get_vignettes_dir()):
            opts.append((asset.filename, asset.rel_value, asset.abs_path))
        return opts

    def sync_vignettes_ui_from_settings(self):
        css_view = _cssv(self)
        enabled_cb = getattr(css_view, "vignettes_enabled_cb", None) if css_view is not None else None
        if enabled_cb is None:
            return
        from core.vignettes import (
            VIGNETTE_PACK_CLASSIC,
            VIGNETTE_PACK_CUSTOM,
            VIGNETTE_PACK_NONE,
            VIGNETTE_SLOTS,
            detect_pack_from_slots,
            get_pack_slot_mapping,
            normalize_vignettes_map,
        )

        self._loading_vignettes = True
        try:
            enabled = str(self.app_settings.get("vignettes_enabled", "false")).strip().lower() == "true"
            slots = normalize_vignettes_map(self.app_settings.get("vignettes_slots"))
            pack_id = str(self.app_settings.get("vignettes_pack", VIGNETTE_PACK_NONE) or VIGNETTE_PACK_NONE).strip().lower()
            if enabled and not any(slots.values()) and pack_id not in ("", VIGNETTE_PACK_NONE, VIGNETTE_PACK_CUSTOM):
                slots = get_pack_slot_mapping(pack_id)
            if pack_id == VIGNETTE_PACK_CUSTOM:
                combo_pack = VIGNETTE_PACK_CUSTOM
            else:
                detected = detect_pack_from_slots(slots) if any(slots.values()) else pack_id
                combo_pack = detected if detected not in ("", VIGNETTE_PACK_NONE) else VIGNETTE_PACK_CLASSIC

            enabled_cb.setChecked(enabled)
            pack_cb = getattr(css_view, "vignettes_pack_cb", None)
            if pack_cb is not None:
                idx = pack_cb.findData(combo_pack)
                if idx >= 0:
                    pack_cb.setCurrentIndex(idx)
                pack_cb.setEnabled(enabled)

            slot_options = self._build_vignette_slot_options()
            icon_map = {val: self._build_vignette_icon(path) for _, val, path in slot_options if path}
            plain_options = [(label, val) for label, val, _ in slot_options]
            slot_combos = getattr(css_view, "vignette_slot_combos", None) or {}
            for slot in VIGNETTE_SLOTS:
                cb = slot_combos.get(slot)
                if cb is None:
                    continue
                cur_val = slots.get(slot, "")
                opts = list(plain_options)
                if cur_val and all(v != cur_val for _, v in opts):
                    opts.append((os.path.basename(cur_val), cur_val))
                cb.setIconSize(QSize(56, 16))
                self._populate_data_combo(cb, opts, cur_val)
                for i in range(cb.count()):
                    ico = icon_map.get(cb.itemData(i))
                    if ico and not ico.isNull():
                        cb.setItemIcon(i, ico)
                cb.setEnabled(enabled)
        finally:
            self._loading_vignettes = False

    def _schedule_style_commit(self, delay_ms=300):
        if getattr(self, "_closing", False):
            return
        timer = getattr(self, "_style_commit_timer", None)
        if timer is None:
            timer = QTimer(self._qt_parent())
            timer.setSingleShot(True)
            timer.timeout.connect(self._flush_pending_style_saves)
            self._style_commit_timer = timer
        timer.start(int(delay_ms))

    def _flush_pending_style_saves(self):
        """Синхронно сохраняет отложенные правки CSS и виньеток на диск."""
        timer = getattr(self, "_style_commit_timer", None)
        if timer is not None:
            try:
                if timer.isActive():
                    timer.stop()
            except RuntimeError:
                pass
        custom_timer = getattr(self, "_custom_css_save_timer", None)
        custom_was_active = False
        if custom_timer is not None:
            try:
                custom_was_active = bool(custom_timer.isActive())
                if custom_was_active:
                    custom_timer.stop()
            except RuntimeError:
                pass
        dirty_css = bool(getattr(self, "_dirty_css", False)) or custom_was_active
        dirty_vig = bool(getattr(self, "_dirty_vignettes", False))
        self._dirty_css = False
        self._dirty_vignettes = False
        if getattr(self, "_loading_css", False):
            return
        saved_settings = False
        if dirty_css:
            self.save_visual_css(show_alert=False)
            saved_settings = hasattr(self, "_get_css_ui_state")
        if dirty_vig:
            if not saved_settings and hasattr(self, "save_app_settings"):
                self.save_app_settings()
            if hasattr(self, "update_fbc_config_file"):
                self.update_fbc_config_file()

    def _commit_vignettes_settings(self, enabled, pack_id, slots):
        self.app_settings["vignettes_enabled"] = "true" if enabled else "false"
        self.app_settings["vignettes_pack"] = pack_id
        self.app_settings["vignettes_slots"] = dict(slots)
        self._dirty_vignettes = True
        self._schedule_style_commit(300)
        self._schedule_refresh_preview(280)

    def on_vignettes_enabled_changed(self, checked):
        if getattr(self, "_loading_vignettes", False):
            return
        from core.vignettes import (
            VIGNETTE_PACK_CLASSIC,
            VIGNETTE_PACK_CUSTOM,
            VIGNETTE_PACK_NONE,
            detect_pack_from_slots,
            get_pack_slot_mapping,
            normalize_vignettes_map,
        )

        enabled = bool(checked)
        slots = normalize_vignettes_map(self.app_settings.get("vignettes_slots"))
        pack_id = str(self.app_settings.get("vignettes_pack", VIGNETTE_PACK_NONE) or VIGNETTE_PACK_NONE).strip().lower()
        if enabled and not any(slots.values()):
            target_pack = pack_id if pack_id not in ("", VIGNETTE_PACK_NONE, VIGNETTE_PACK_CUSTOM) else VIGNETTE_PACK_CLASSIC
            slots = get_pack_slot_mapping(target_pack)
            pack_id = target_pack
        elif enabled and pack_id != VIGNETTE_PACK_CUSTOM:
            pack_id = detect_pack_from_slots(slots)
        self._commit_vignettes_settings(enabled, pack_id, slots)
        self.sync_vignettes_ui_from_settings()

    def on_vignettes_pack_changed(self, _idx=0):
        css_view = _cssv(self)
        pack_cb = getattr(css_view, "vignettes_pack_cb", None) if css_view is not None else None
        if getattr(self, "_loading_vignettes", False) or pack_cb is None:
            return
        from core.vignettes import VIGNETTE_PACK_CUSTOM, get_pack_slot_mapping, normalize_vignettes_map

        pack_id = str(self._get_combo_data(pack_cb, "") or "").strip().lower()
        if not pack_id:
            return
        enabled_cb = getattr(css_view, "vignettes_enabled_cb", None)
        enabled = bool(enabled_cb.isChecked()) if enabled_cb is not None else True
        if pack_id == VIGNETTE_PACK_CUSTOM:
            slots = normalize_vignettes_map(self.app_settings.get("vignettes_slots"))
        else:
            slots = get_pack_slot_mapping(pack_id)
        self._commit_vignettes_settings(enabled, pack_id, slots)
        self.sync_vignettes_ui_from_settings()
        btn_slots = getattr(css_view, "btn_toggle_vignette_slots", None)
        if pack_id == VIGNETTE_PACK_CUSTOM and btn_slots is not None:
            if not btn_slots.isChecked():
                btn_slots.setChecked(True)

    def on_vignette_slot_changed(self, *_args):
        if getattr(self, "_loading_vignettes", False):
            return
        from core.vignettes import VIGNETTE_SLOTS, detect_pack_from_slots, normalize_vignettes_map

        css_view = _cssv(self)
        raw_slots = {}
        combos = (getattr(css_view, "vignette_slot_combos", None) if css_view is not None else None) or {}
        for slot in VIGNETTE_SLOTS:
            cb = combos.get(slot)
            raw_slots[slot] = self._get_combo_data(cb, "") if cb is not None else ""
        slots = normalize_vignettes_map(raw_slots)
        pack_id = detect_pack_from_slots(slots)
        enabled_cb = getattr(css_view, "vignettes_enabled_cb", None) if css_view is not None else None
        enabled = bool(enabled_cb.isChecked()) if enabled_cb is not None else True
        self._commit_vignettes_settings(enabled, pack_id, slots)
        pack_cb = getattr(css_view, "vignettes_pack_cb", None) if css_view is not None else None
        if pack_cb is not None:
            self._loading_vignettes = True
            try:
                idx = pack_cb.findData(pack_id)
                if idx >= 0:
                    pack_cb.setCurrentIndex(idx)
            finally:
                self._loading_vignettes = False

    def add_user_vignettes_clicked(self):
        from core.vignettes import install_user_vignettes

        files, _ = QFileDialog.getOpenFileNames(
            self._qt_parent(), tr("styles.dlg_select_vignettes"), "", tr("styles.filter_vignettes")
        )
        if not files:
            return
        installed, errors = install_user_vignettes(files, self._get_vignettes_dir())
        if installed:
            cache = getattr(self, "_vignette_icon_cache", None)
            if isinstance(cache, dict):
                cache.clear()
            self.sync_vignettes_ui_from_settings()
            self.refresh_preview()
            logger.info("Импортированы пользовательские виньетки: %s", ", ".join(installed))
        if errors:
            err_txt = "\n".join(f"{name}: {msg}" for name, msg in errors)
            show_themed_message(self._qt_parent(), tr("common.warning"), tr("styles.err_vignettes_install", e=err_txt), "warning")
        elif installed:
            self._notify_preview_info(
                tr("common.success"),
                tr("styles.msg_vignettes_installed", count=len(installed), names=", ".join(installed)),
            )

    def open_vignettes_folder_clicked(self):
        vig_dir = self._get_vignettes_dir()
        os.makedirs(vig_dir, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.abspath(vig_dir)))
