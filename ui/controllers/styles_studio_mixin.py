"""Миксин студии стилей и E-Ink предпросмотра для PreviewController.

Отвечает за:
- Левую колонку лёгких стилей оформления (встроенные + пользовательские, без влияния на профиль ридера);
- Визуальные пресет-карточки глав, буквицы и виньеток;
- Базовые переключатели (интервал, выравнивание, абзац, переносы, подсветка полей);
- Аккордеон вкладки «Элементы» и вкладку «CSS (Pro)» с валидацией;
- Микро-панель E-Ink сцены (модель рамки, режим E-Ink/Бумага/Тёмный, Рамка, Инспектор, меню «Еще», якоря, кегль ридера).
"""

from __future__ import annotations

from PyQt6.QtCore import QPoint
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import QMenu

from core.i18n import tr
from core.style_presets import (
    BUILTIN_STYLE_PRESETS,
    CHAPTER_STYLE_PRESETS,
    DROPCAP_STYLE_PRESETS,
    VIGNETTE_CARD_PRESETS,
    detect_active_chapter_style,
    detect_active_dropcap_style,
    make_user_style_preset_id,
    normalize_user_style_presets,
    resolve_active_preview_device,
    validate_custom_css_syntax,
)
from core.vignettes import VIGNETTE_PACK_NONE, get_pack_slot_mapping
from ui.dialogs.common import ask_themed_text
from ui.widgets.style_preset_cards import StyleThemeCard


def _pv(host):
    views = getattr(host, "views", None)
    return getattr(views, "preview", None) if views is not None else None


def _cssv(host):
    views = getattr(host, "views", None)
    return getattr(views, "css", None) if views is not None else None


class StylesStudioMixin:
    """Миксин интерактивной студии стилей (подключается в PreviewController)."""

    # --- Левая колонка: лёгкие стили оформления ---

    def _get_all_style_presets(self) -> list[dict]:
        """Возвращает объединённый список встроенных и пользовательских лёгких стилей."""
        items = []
        for p in BUILTIN_STYLE_PRESETS:
            items.append({
                **p,
                "title": tr(p["name_key"]),
                "subtitle": tr(p["desc_key"]),
                "removable": False,
            })
        user_list = normalize_user_style_presets(self.app_settings.get("user_style_presets"))
        for up in user_list:
            items.append({
                **up,
                "title": up["name"],
                "subtitle": tr("styles.user_preset_subtitle"),
                "removable": True,
            })
        return items

    def rebuild_style_preset_cards(self):
        """Перестраивает список карточек лёгких стилей в левой колонке."""
        css_view = _cssv(self)
        container_lay = getattr(css_view, "styles_preset_cards_layout", None) if css_view is not None else None
        if container_lay is None:
            return
        while container_lay.count():
            item = container_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        self._style_theme_cards = {}
        active_id = str(self.app_settings.get("styles_active_style_preset", "classic") or "classic")
        for item in self._get_all_style_presets():
            card = StyleThemeCard(
                preset_id=item["id"],
                title=item["title"],
                subtitle=item.get("subtitle", ""),
                thumb_cfg=item.get("thumb"),
                removable=bool(item.get("removable", False)),
            )
            card.set_active(item["id"] == active_id)
            card.clicked.connect(self.apply_lightweight_style_preset)
            if item.get("removable"):
                card.deleteRequested.connect(self.delete_user_style_preset)
            container_lay.addWidget(card)
            self._style_theme_cards[item["id"]] = card
        container_lay.addStretch(1)

    def _set_active_style_card(self, preset_id: str | None):
        cards = getattr(self, "_style_theme_cards", None) or {}
        for pid, card in cards.items():
            card.set_active(bool(preset_id) and pid == preset_id)

    def apply_lightweight_style_preset(self, preset_id: str):
        """Применяет только лёгкий стиль оформления (CSS + буквица + виньетки), не меняя профиль ридера."""
        target = None
        for item in self._get_all_style_presets():
            if item["id"] == preset_id:
                target = item
                break
        if target is None:
            return
        css_patch = dict(target.get("css") or {})
        self._loading_css = True
        try:
            self._apply_css_ui_state(css_patch)
            if "dropcaps_enable" in target:
                d_en = str(target["dropcaps_enable"]).strip().lower() == "true"
                self.app_settings["dropcaps_enable"] = "true" if d_en else "false"
            if "vignettes_enabled" in target:
                v_en = str(target["vignettes_enabled"]).strip().lower() == "true"
                v_pack = str(target.get("vignettes_pack") or (VIGNETTE_PACK_NONE if not v_en else "classic"))
                self.app_settings["vignettes_enabled"] = "true" if v_en else "false"
                self.app_settings["vignettes_pack"] = v_pack
                self.app_settings["vignettes_slots"] = get_pack_slot_mapping(v_pack) if v_en else get_pack_slot_mapping(VIGNETTE_PACK_NONE)
            self.app_settings["styles_active_style_preset"] = preset_id
        finally:
            self._loading_css = False

        self._set_active_style_card(preset_id)
        self.sync_vignettes_ui_from_settings()
        self.sync_styles_studio_controls_from_state()
        self.save_visual_css(show_alert=False)
        if hasattr(self, "update_fbc_config_file"):
            self.update_fbc_config_file()
        self.refresh_preview()

    def save_new_user_style_preset(self):
        """Сохраняет текущее состояние оформления как новый пользовательский лёгкий стиль."""
        name, ok = ask_themed_text(
            self._qt_parent(),
            tr("styles.dlg_new_preset_title"),
            tr("styles.dlg_new_preset_label"),
        )
        clean_name = str(name or "").strip()
        if not ok or not clean_name:
            return
        user_list = normalize_user_style_presets(self.app_settings.get("user_style_presets"))
        existing_ids = {p["id"] for p in BUILTIN_STYLE_PRESETS} | {p["id"] for p in user_list}
        new_id = make_user_style_preset_id(clean_name, existing_ids)
        cur_state = self._get_css_ui_state()
        drop_en_str = "true" if str(self.app_settings.get("dropcaps_enable", "true")).lower() == "true" else "false"
        vig_en_str = "true" if str(self.app_settings.get("vignettes_enabled", "false")).lower() == "true" else "false"
        new_entry = {
            "id": new_id,
            "name": clean_name[:40],
            "css": cur_state,
            "dropcaps_enable": drop_en_str,
            "vignettes_enabled": vig_en_str,
            "vignettes_pack": str(self.app_settings.get("vignettes_pack", VIGNETTE_PACK_NONE) or VIGNETTE_PACK_NONE),
            "thumb": {
                "bg": "#FDFBF7",
                "accent": cur_state.get("h1_cl", "#1E1E1E"),
                "title_align": cur_state.get("h2_al", "center"),
                "dropcap": drop_en_str == "true",
            },
        }
        user_list.append(new_entry)
        self.app_settings["user_style_presets"] = user_list
        self.app_settings["styles_active_style_preset"] = new_id
        self.save_app_settings()
        self.rebuild_style_preset_cards()
        self._notify_preview_info(tr("common.success"), tr("styles.msg_preset_saved", name=clean_name))

    def delete_user_style_preset(self, preset_id: str):
        """Удаляет пользовательский лёгкий стиль из списка."""
        user_list = normalize_user_style_presets(self.app_settings.get("user_style_presets"))
        updated = [p for p in user_list if p["id"] != preset_id]
        if len(updated) == len(user_list):
            return
        self.app_settings["user_style_presets"] = updated
        if self.app_settings.get("styles_active_style_preset") == preset_id:
            self.app_settings["styles_active_style_preset"] = "classic"
        self.save_app_settings()
        self.rebuild_style_preset_cards()

    def toggle_styles_left_panel(self, collapsed: bool | None = None):
        """Сворачивает или разворачивает левую колонку лёгких стилей."""
        css_view = _cssv(self)
        pane = getattr(css_view, "styles_left_pane", None) if css_view is not None else None
        if pane is None:
            return
        if collapsed is None:
            collapsed = pane.isVisible()
        collapsed = bool(collapsed)
        pane.setVisible(not collapsed)
        self.app_settings["styles_left_panel_collapsed"] = "true" if collapsed else "false"
        btn = ((_pv(self)).btn_toggle_styles_left if (_pv(self)) is not None else None)
        if btn is not None:
            btn.blockSignals(True)
            btn.setChecked(not collapsed)
            btn.blockSignals(False)
        self.save_app_settings()

    # --- Центральная колонка: вкладки, визуальные пресеты, базовые тумблеры, аккордеон ---

    def on_styles_center_tab_changed(self, tab_key: str):
        css_view = _cssv(self)
        stack = getattr(css_view, "styles_center_stack", None) if css_view is not None else None
        if stack is None:
            return
        idx_map = {"basic": 0, "elements": 1, "css": 2}
        stack.setCurrentIndex(idx_map.get(str(tab_key), 0))
        if tab_key == "css":
            self.update_custom_css_validation_badge()

    def on_chapter_style_card_selected(self, style_id: str):
        if getattr(self, "_loading_css", False):
            return
        target = next((c for c in CHAPTER_STYLE_PRESETS if c["id"] == style_id), None)
        if target is None:
            return
        self._loading_css = True
        try:
            self._apply_css_ui_state(target.get("css") or {})
            if "vignettes_enabled" in target:
                v_en = str(target["vignettes_enabled"]).strip().lower() == "true"
                v_pack = str(target.get("vignettes_pack") or ("classic" if v_en else VIGNETTE_PACK_NONE))
                self.app_settings["vignettes_enabled"] = "true" if v_en else "false"
                self.app_settings["vignettes_pack"] = v_pack
                self.app_settings["vignettes_slots"] = get_pack_slot_mapping(v_pack) if v_en else get_pack_slot_mapping(VIGNETTE_PACK_NONE)
        finally:
            self._loading_css = False
        self.sync_vignettes_ui_from_settings()
        self.on_style_param_changed()

    def on_dropcap_style_card_selected(self, style_id: str):
        if getattr(self, "_loading_css", False):
            return
        target = next((d for d in DROPCAP_STYLE_PRESETS if d["id"] == style_id), None)
        if target is None:
            return
        self._loading_css = True
        try:
            d_en = str(target.get("dropcaps_enable", "true")).strip().lower() == "true"
            self.app_settings["dropcaps_enable"] = "true" if d_en else "false"
            self._apply_css_ui_state(target.get("css") or {})
        finally:
            self._loading_css = False
        if hasattr(self, "update_fbc_config_file"):
            self.update_fbc_config_file()
        self.on_style_param_changed()

    def on_vignette_card_selected(self, card_id: str):
        if getattr(self, "_loading_vignettes", False):
            return
        target = next((v for v in VIGNETTE_CARD_PRESETS if v["id"] == card_id), None)
        if target is None:
            return
        enabled = card_id != "none"
        pack_id = card_id if enabled else VIGNETTE_PACK_NONE
        slots = get_pack_slot_mapping(pack_id) if enabled else get_pack_slot_mapping(VIGNETTE_PACK_NONE)
        self._commit_vignettes_settings(enabled, pack_id, slots)
        self.sync_vignettes_ui_from_settings()

    def on_line_height_slider_changed(self, slider_val: int):
        css_view = _cssv(self)
        lbl = getattr(css_view, "lbl_line_height_val", None) if css_view is not None else None
        val_str = "default" if int(slider_val) <= 100 else f"{slider_val / 100.0:.2f}"
        if lbl is not None:
            lbl.setText(tr("styles.line_height_auto") if val_str == "default" else val_str)
        if getattr(self, "_loading_css", False):
            return
        self.on_style_param_changed()

    def on_basic_justify_toggled(self, checked: bool):
        if getattr(self, "_loading_css", False):
            return
        css_view = _cssv(self)
        p_align_cb = getattr(css_view, "p_align_cb", None) if css_view is not None else None
        if p_align_cb is not None:
            self._set_combo_by_data(p_align_cb, "justify" if checked else "left")

    def on_basic_indent_toggled(self, checked: bool):
        if getattr(self, "_loading_css", False):
            return
        css_view = _cssv(self)
        text_indent_cb = getattr(css_view, "text_indent_cb", None) if css_view is not None else None
        if text_indent_cb is not None:
            text_indent_cb.setCurrentText("1em" if checked else "0em")

    def on_basic_hyphens_toggled(self, checked: bool):
        if getattr(self, "_loading_css", False):
            return
        self.app_settings["insert_soft_hyphen"] = "true" if checked else "false"
        self.save_app_settings()
        if hasattr(self, "update_fbc_config_file"):
            self.update_fbc_config_file()

    def on_margin_diagram_focus_changed(self, focused: bool):
        self._preview_highlight_margins = bool(focused)
        self._schedule_refresh_preview(80)

    def on_accordion_section_toggled(self, section_id: str, expanded: bool):
        if not expanded:
            return
        css_view = _cssv(self)
        sections = (getattr(css_view, "styles_accordion_sections", None) if css_view is not None else None) or {}
        for sid, sec in sections.items():
            if sid != section_id and sec.is_expanded():
                sec.set_expanded(False, emit_signal=False)

    def on_custom_css_enabled_toggled(self, checked: bool):
        if getattr(self, "_loading_css", False):
            return
        self.app_settings["custom_css_enabled"] = "true" if checked else "false"
        self.update_custom_css_validation_badge()
        self.on_style_param_changed()

    def update_custom_css_validation_badge(self):
        css_view = _cssv(self)
        badge = getattr(css_view, "lbl_css_validation_badge", None) if css_view is not None else None
        edit = getattr(css_view, "custom_css_edit", None) if css_view is not None else None
        if badge is None or edit is None:
            return
        text = edit.toPlainText()
        if not text.strip():
            badge.setText(tr("styles.css_valid_empty"))
            badge.setProperty("state", "neutral")
        else:
            is_valid, msg = validate_custom_css_syntax(text)
            if is_valid:
                badge.setText(tr("styles.css_valid_ok"))
                badge.setProperty("state", "ok")
            else:
                badge.setText(msg)
                badge.setProperty("state", "error")
        badge.style().unpolish(badge)
        badge.style().polish(badge)

    def sync_styles_studio_controls_from_state(self):
        """Синхронизирует компактные контролы вкладки «Базовые», мини-карточки и Pro CSS с текущим состоянием."""
        css_view = _cssv(self)
        st = self._get_css_ui_state()
        drop_en = str(self.app_settings.get("dropcaps_enable", "true")).lower() == "true"
        prev_loading = getattr(self, "_loading_css", False)
        self._loading_css = True
        try:
            # Слайдер межстрочного интервала
            slider = getattr(css_view, "line_height_slider", None) if css_view is not None else None
            if slider is not None:
                lh_raw = str(st.get("line_height", "default") or "default").strip()
                if lh_raw == "default":
                    slider.setValue(100)
                else:
                    try:
                        num = float(lh_raw.rstrip("%em"))
                        val = int(round(num if lh_raw.endswith("%") else num * 100))
                        slider.setValue(max(100, min(200, val)))
                    except ValueError:
                        slider.setValue(100)
                self.on_line_height_slider_changed(slider.value())

            # Базовые тумблеры
            if css_view is not None:
                chk_justify = getattr(css_view, "chk_basic_justify", None)
                if chk_justify is not None:
                    chk_justify.setChecked(st.get("p_align", "justify") == "justify")
                chk_indent = getattr(css_view, "chk_basic_indent", None)
                if chk_indent is not None:
                    chk_indent.setChecked(st.get("text_indent", "1em") not in ("0", "0em", "0pt", "0px"))
                chk_hyphens = getattr(css_view, "chk_basic_hyphens", None)
                if chk_hyphens is not None:
                    chk_hyphens.setChecked(
                        str(self.app_settings.get("insert_soft_hyphen", "true")).lower() == "true"
                    )

                # Визуальные мини-карточки
                v_en = str(self.app_settings.get("vignettes_enabled", "false")).lower() == "true"
                chapter_grid = getattr(css_view, "chapter_style_grid", None)
                if chapter_grid is not None:
                    chapter_grid.set_current(detect_active_chapter_style(st, v_en))
                dropcap_grid = getattr(css_view, "dropcap_style_grid", None)
                if dropcap_grid is not None:
                    dropcap_grid.set_current(detect_active_dropcap_style(st, drop_en))
                vig_grid = getattr(css_view, "vignette_card_grid", None)
                if vig_grid is not None:
                    v_pack = str(self.app_settings.get("vignettes_pack", VIGNETTE_PACK_NONE) or VIGNETTE_PACK_NONE)
                    vig_grid.set_current("none" if not v_en else v_pack)

                # Чекбокс Custom CSS
                chk_custom = getattr(css_view, "chk_custom_css_enabled", None)
                if chk_custom is not None:
                    en = str(self.app_settings.get("custom_css_enabled", "true")).lower() != "false"
                    chk_custom.setChecked(en)
            self.update_custom_css_validation_badge()
        finally:
            self._loading_css = prev_loading

    # --- Правая сцена E-Ink: микро-панель, рамка, инспектор, якоря, кегль ---

    def sync_preview_stage_from_settings(self):
        """Синхронизирует правую сцену с текущим профилем устройства (или per-book override), режимом экрана, рендером и кеглем."""
        is_overridden = False
        if hasattr(self, "_resolve_preview_context"):
            ctx = self._resolve_preview_context()
            active_dev = ctx["active_dev"]
            is_overridden = bool(ctx.get("is_overridden", False))
        else:
            active_dev = resolve_active_preview_device(self.app_settings)
        disp_mode = str(self.app_settings.get("preview_display_mode", "eink") or "eink").lower()
        real_render = str(self.app_settings.get("preview_real_render", "false")).lower() == "true"
        try:
            scale_pct = max(85, min(135, int(self.app_settings.get("preview_font_scale", 100))))
        except (TypeError, ValueError):
            scale_pct = 100

        if (_pv(self) is not None):
            base_label = str(active_dev.get("label") or "")
            if is_overridden:
                badge = tr("converter.card_override_badge")
                lbl_text = f"{base_label} • {badge}" if base_label else badge
            else:
                lbl_text = base_label
            _pv(self).lbl_preview_active_device.setText(lbl_text)
            scr_tip = (
                f"{lbl_text} — {active_dev['screen_width']}×{active_dev['screen_height']} "
                f"• {active_dev['screen_dpi']} DPI"
            )
            img_prof = str(active_dev.get("image_color_profile") or "none")
            if img_prof and img_prof != "none":
                scr_tip += f" • {img_prof}"
            _pv(self).lbl_preview_active_device.setToolTip(scr_tip)

        if (_pv(self) is not None):
            _pv(self).preview_display_mode_selector.set(disp_mode)

        if (_pv(self) is not None):
            _pv(self).btn_preview_real_render.blockSignals(True)
            _pv(self).btn_preview_real_render.setChecked(real_render)
            _pv(self).btn_preview_real_render.blockSignals(False)

        if (_pv(self) is not None):
            _pv(self).reader_device_frame.set_device_spec(active_dev)
            _pv(self).reader_device_frame.set_frame_enabled(True)
            _pv(self).reader_device_frame.set_display_mode(disp_mode)

        if (_pv(self) is not None):
            _pv(self).real_preview_widget.set_display_mode(disp_mode)

        if (_pv(self) is not None):
            _pv(self).preview_font_scale_slider.blockSignals(True)
            _pv(self).preview_font_scale_slider.setValue(scale_pct)
            _pv(self).preview_font_scale_slider.blockSignals(False)
        if (_pv(self) is not None):
            _pv(self).lbl_preview_font_scale_val.setText(f"{scale_pct}%")

        # Левая колонка: восстановить свёрнутость
        collapsed = str(self.app_settings.get("styles_left_panel_collapsed", "false")).lower() == "true"
        css_view = _cssv(self)
        left_pane = getattr(css_view, "styles_left_pane", None) if css_view is not None else None
        if left_pane is not None:
            left_pane.setVisible(not collapsed)
        if (_pv(self) is not None):
            _pv(self).btn_toggle_styles_left.blockSignals(True)
            _pv(self).btn_toggle_styles_left.setChecked(not collapsed)
            _pv(self).btn_toggle_styles_left.blockSignals(False)

        self._sync_preview_layer_visibility()

    def _is_real_preview_active(self) -> bool:
        """Возвращает True, когда должен отображаться точный PDF-слой (включён и не перекрыт Инспектором)."""
        real_on = str(self.app_settings.get("preview_real_render", "false")).lower() == "true"
        inspect_on = bool(getattr(self, "_preview_inspect_mode", False))
        return real_on and not inspect_on

    def _sync_preview_layer_visibility(self):
        """Синхронизирует видимость HTML-слоя, PDF-слоя и нижней панели навигации."""
        show_real = self._is_real_preview_active()
        stack = ((_pv(self)).preview_stage_stack if (_pv(self)) is not None else None)
        if stack is not None:
            stack.setCurrentIndex(1 if show_real else 0)
        anchors_bar = ((_pv(self)).preview_anchors_bar if (_pv(self)) is not None else None)
        if anchors_bar is not None:
            anchors_bar.setVisible(not show_real)
        real_nav = ((_pv(self)).preview_real_nav_bar if (_pv(self)) is not None else None)
        if real_nav is not None:
            real_nav.setVisible(show_real)
        scale_box = ((_pv(self)).preview_scale_box if (_pv(self)) is not None else None)
        if scale_box is not None:
            scale_box.setVisible(not show_real)

    def on_preview_real_render_toggled(self, checked: bool):
        flag = bool(checked)
        self.app_settings["preview_real_render"] = "true" if flag else "false"
        self.save_app_settings()
        if not flag and hasattr(self, "_cancel_inflight_real_preview"):
            self._cancel_inflight_real_preview()
        self._sync_preview_layer_visibility()
        self.refresh_preview(force=flag)

    def on_real_preview_page_changed(self, page_idx: int, total_pages: int):
        lbl = ((_pv(self)).lbl_real_page_counter if (_pv(self)) is not None else None)
        if lbl is not None:
            if total_pages > 0:
                lbl.setText(tr("preview.real_page_counter", cur=page_idx + 1, total=total_pages))
            else:
                lbl.setText("— / —")
        btn_prev = ((_pv(self)).btn_real_prev_page if (_pv(self)) is not None else None)
        if btn_prev is not None:
            btn_prev.setEnabled(total_pages > 0 and page_idx > 0)
        btn_next = ((_pv(self)).btn_real_next_page if (_pv(self)) is not None else None)
        if btn_next is not None:
            btn_next.setEnabled(total_pages > 0 and (page_idx + 1) < total_pages)

    def on_preview_screen_size_changed(self, width: int, height: int):
        if getattr(self, "_closing", False):
            return
        w, h = int(width), int(height)
        prev_w, prev_h = getattr(self, "_last_preview_viewport_size", (0, 0))
        if abs(w - prev_w) < 4 and abs(h - prev_h) < 4:
            return
        self._last_preview_viewport_size = (w, h)
        if self._is_real_preview_active():
            return
        from PyQt6.QtCore import QTimer

        timer = getattr(self, "_preview_resize_timer", None)
        if timer is None:
            timer = QTimer(self._qt_parent())
            timer.setSingleShot(True)
            timer.timeout.connect(self.refresh_preview)
            self._preview_resize_timer = timer
        timer.start(140)

    def on_preview_display_mode_changed(self, mode: str):
        mode = str(mode or "eink").strip().lower()
        self.app_settings["preview_display_mode"] = mode
        self.app_settings["preview_simulate_eink"] = "true" if mode == "eink" else "false"
        if (_pv(self) is not None):
            _pv(self).reader_device_frame.set_display_mode(mode)
        if (_pv(self) is not None):
            _pv(self).real_preview_widget.set_display_mode(mode)
        self.save_app_settings()
        self.refresh_preview()

    def on_preview_inspect_toggled(self, checked: bool):
        self._preview_inspect_mode = bool(checked)
        self._sync_preview_layer_visibility()
        self.refresh_preview()

    def on_preview_inspect_element_clicked(self, section_id: str):
        """Переходит к нужной вкладке и раскрывает соответствующий блок при клике в режиме Инспектора."""
        sec = str(section_id or "").strip().lower()
        css_view = _cssv(self)
        tab_sel = getattr(css_view, "styles_center_tabs", None) if css_view is not None else None
        if sec in ("body", "margins"):
            if tab_sel is not None:
                tab_sel.set("basic")
            self.on_styles_center_tab_changed("basic")
            return
        if sec == "css":
            if tab_sel is not None:
                tab_sel.set("css")
            self.on_styles_center_tab_changed("css")
            return
        if tab_sel is not None:
            tab_sel.set("elements")
        self.on_styles_center_tab_changed("elements")
        sections = (getattr(css_view, "styles_accordion_sections", None) if css_view is not None else None) or {}
        if sec in sections:
            sections[sec].set_expanded(True, emit_signal=True)

    def on_preview_anchor_clicked(self, anchor_id: str):
        browser = ((_pv(self)).preview_browser if (_pv(self)) is not None else None)
        if browser is not None and hasattr(browser, "scroll_to_anchor"):
            browser.scroll_to_anchor(anchor_id)
        anchor_btns = ((_pv(self)).preview_anchor_buttons if (_pv(self)) is not None else None) or {}
        for aid, btn in anchor_btns.items():
            btn.blockSignals(True)
            btn.setChecked(aid == anchor_id)
            btn.blockSignals(False)

    def on_preview_font_scale_changed(self, value: int):
        pct = max(85, min(135, int(value)))
        self.app_settings["preview_font_scale"] = pct
        if (_pv(self) is not None):
            _pv(self).lbl_preview_font_scale_val.setText(f"{pct}%")
        self._schedule_refresh_preview(120)

    def open_preview_more_menu(self):
        """Открывает компактное overflow-меню сцены предпросмотра (с гарантированным deleteLater)."""
        btn = ((_pv(self)).btn_preview_more if (_pv(self)) is not None else None)
        menu = QMenu(self._qt_parent())
        menu.aboutToHide.connect(menu.deleteLater)

        act_refresh = QAction(tr("preview.btn_refresh"), menu)
        act_refresh.triggered.connect(lambda: self.refresh_preview(force=True))
        menu.addAction(act_refresh)

        act_browser = QAction(tr("preview.btn_browser"), menu)
        act_browser.triggered.connect(self.open_in_browser)
        menu.addAction(act_browser)

        is_fs = bool(getattr(self, "_preview_fullscreen", False))
        act_fs = QAction(tr("preview.btn_exit_fullscreen") if is_fs else tr("preview.btn_fullscreen"), menu)
        act_fs.triggered.connect(lambda: self.set_preview_fullscreen(not is_fs))
        menu.addAction(act_fs)

        menu.addSeparator()
        act_copy = QAction(tr("styles.btn_copy_css"), menu)
        act_copy.triggered.connect(self.copy_css_to_clipboard)
        menu.addAction(act_copy)

        if btn is not None:
            pos = btn.mapToGlobal(QPoint(0, btn.height() + 2))
            menu.popup(pos)
        else:
            menu.popup(QPoint(0, 0))
