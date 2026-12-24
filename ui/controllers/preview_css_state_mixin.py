"""Миксин сериализации, загрузки, сброса и сохранения состояния визуального редактора CSS."""

from __future__ import annotations

import os

from core.config import atomic_write_text
from core.css_preview import (
    generate_css_content as build_css_content,
)
from core.css_preview import (
    get_default_css_ui_state,
    parse_css_file_to_state,
)
from core.error_messages import format_user_error
from core.i18n import (
    LEGACY_ALIGN_MAP,
    LEGACY_NOTE_BG_MAP,
    LEGACY_NOTE_BORDER_MAP,
    LEGACY_STYLE_MAP,
    get_note_bg_options,
    tr,
)
from core.logger import get_logger
from ui.dialogs import show_themed_message

logger = get_logger("app")


def _cssv(host):
    views = getattr(host, "views", None)
    return getattr(views, "css", None) if views is not None else None


class PreviewCssStateMixin:
    """Сериализация и синхронизация параметров CSS-редактора с диском и палитрами ридера."""

    def _get_css_ui_state(self):
        v = _cssv(self)
        if v is None:
            return get_default_css_ui_state()
        lh_slider = getattr(v, "line_height_slider", None)
        if lh_slider is not None:
            lh_val = "default" if lh_slider.value() <= 100 else f"{lh_slider.value() / 100.0:.2f}"
        else:
            lh_val = "default"
        chk_custom_en = getattr(v, "chk_custom_css_enabled", None)
        custom_en = "true" if (chk_custom_en is None or chk_custom_en.isChecked()) else "false"
        return {
            "font_para": self._get_combo_data(v.font_para_cb, "__none__"),
            "font_drop": self._get_combo_data(v.font_drop_cb, "__none__"),
            "font_title": self._get_combo_data(v.font_title_cb, "__none__"),
            "font_author": self._get_combo_data(v.font_author_cb, "__none__"),
            "base_font_size": self._get_combo_data(v.base_font_size_cb, "default"),
            "line_height": lh_val,
            "pdf_frame": self._get_combo_data(v.pdf_frame_cb, "0"),
            "page_margin_top": v.page_margin_top_cb.currentText() if getattr(v, "page_margin_top_cb", None) is not None else "10px",
            "page_margin_bottom": v.page_margin_bottom_cb.currentText() if getattr(v, "page_margin_bottom_cb", None) is not None else "5px",
            "page_margin_left": v.page_margin_left_cb.currentText() if getattr(v, "page_margin_left_cb", None) is not None else "10px",
            "page_margin_right": v.page_margin_right_cb.currentText() if getattr(v, "page_margin_right_cb", None) is not None else "10px",
            "h1_sz": v.h1_sz_cb.currentText(),
            "h1_cl": v.h1_cl_cb.get(),
            "h1_al": self._get_combo_data(v.h1_al_cb, "center"),
            "auth_sz": v.auth_sz_cb.currentText(),
            "auth_cl": v.auth_cl_cb.get(),
            "auth_al": self._get_combo_data(v.auth_al_cb, "center"),
            "auth_style": self._get_combo_data(v.auth_style_cb, "italic"),
            "h2_sz": v.header_vars["h2"]["size"].currentText(),
            "h2_cl": v.header_vars["h2"]["color"].get(),
            "h2_al": self._get_combo_data(v.header_vars["h2"]["align"], "center"),
            "h3_sz": v.header_vars["h3"]["size"].currentText(),
            "h3_cl": v.header_vars["h3"]["color"].get(),
            "h3_al": self._get_combo_data(v.header_vars["h3"]["align"], "center"),
            "h4_sz": v.header_vars["h4"]["size"].currentText(),
            "h4_cl": v.header_vars["h4"]["color"].get(),
            "h4_al": self._get_combo_data(v.header_vars["h4"]["align"], "center"),
            "h5_sz": v.header_vars["h5"]["size"].currentText(),
            "h5_cl": v.header_vars["h5"]["color"].get(),
            "h5_al": self._get_combo_data(v.header_vars["h5"]["align"], "center"),
            "p_align": self._get_combo_data(v.p_align_cb, "justify"),
            "text_indent": v.text_indent_cb.currentText(),
            "sub_align": self._get_combo_data(v.sub_align_cb, "center"),
            "p_margin_top": v.p_margin_top_cb.currentText() if getattr(v, "p_margin_top_cb", None) is not None else "0pt",
            "p_margin_bottom": v.p_margin_bottom_cb.currentText() if getattr(v, "p_margin_bottom_cb", None) is not None else "0pt",
            "p_margin_left": v.p_margin_left_cb.currentText() if getattr(v, "p_margin_left_cb", None) is not None else "0pt",
            "p_margin_right": v.p_margin_right_cb.currentText() if getattr(v, "p_margin_right_cb", None) is not None else "0pt",
            "drop_color": v.drop_color_cb.get(),
            "drop_size": v.drop_size_cb.currentText(),
            "anno_size": v.anno_size_cb.currentText(),
            "anno_color": v.anno_color_cb.get(),
            "anno_align": self._get_combo_data(v.anno_align_cb, "justify"),
            "anno_style": self._get_combo_data(v.anno_style_cb, "normal"),
            "epi_size": v.epi_size_cb.currentText(),
            "epi_color": v.epi_color_cb.get(),
            "epi_align": self._get_combo_data(v.epi_align_cb, "right"),
            "epi_style": self._get_combo_data(v.epi_style_cb, "italic"),
            "poem_size": v.poem_size_cb.currentText(),
            "poem_color": v.poem_color_cb.get(),
            "poem_align": self._get_combo_data(v.poem_align_cb, "left"),
            "poem_style": self._get_combo_data(v.poem_style_cb, "italic"),
            "note_size": v.note_size_cb.currentText(),
            "note_color": v.note_color_cb.get(),
            "note_bg": self._get_combo_data(v.note_bg_cb, "#e6e6fa"),
            "note_border": self._get_combo_data(v.note_border_cb, "1px #505050 solid"),
            "note_style": self._get_combo_data(v.note_style_cb, "italic"),
            "img_align": self._get_combo_data(v.img_align_cb, "center"),
            "img_width": v.img_width_cb.currentText(),
            "img_cap_sz": v.img_cap_sz_cb.currentText(),
            "img_cap_cl": v.img_cap_cl_cb.get(),
            "img_cap_st": self._get_combo_data(v.img_cap_st_cb, "italic"),
            "custom_css": v.custom_css_edit.toPlainText() if getattr(v, "custom_css_edit", None) is not None else "",
            "custom_css_enabled": custom_en,
        }

    def _apply_css_ui_state(self, st):
        v = _cssv(self)
        if not isinstance(st, dict) or v is None:
            return
        none_font_map = {"Нет": "__none__", "None": "__none__"}
        base_fs_legacy = {"По умолчанию (ридер)": "default", "Default (reader)": "default", "По умолчанию": "default"}
        if "base_font_size" in st and st["base_font_size"] and getattr(v, "base_font_size_cb", None) is not None:
            bfs_raw = str(st["base_font_size"]).strip()
            bfs_norm = base_fs_legacy.get(bfs_raw, bfs_raw)
            if bfs_norm and v.base_font_size_cb.findData(bfs_norm) < 0:
                v.base_font_size_cb.addItem(bfs_norm, bfs_norm)
        cb_map = [
            ("font_para", v.font_para_cb, none_font_map), ("font_drop", v.font_drop_cb, none_font_map),
            ("font_title", v.font_title_cb, none_font_map), ("font_author", v.font_author_cb, none_font_map),
            ("base_font_size", v.base_font_size_cb, base_fs_legacy),
            ("pdf_frame", v.pdf_frame_cb, {"0 (Выкл)": "0", "0 (Off)": "0"}),
            ("h1_sz", v.h1_sz_cb, None), ("h1_al", v.h1_al_cb, LEGACY_ALIGN_MAP),
            ("auth_sz", v.auth_sz_cb, None), ("auth_al", v.auth_al_cb, LEGACY_ALIGN_MAP), ("auth_style", v.auth_style_cb, LEGACY_STYLE_MAP),
            ("h2_sz", v.header_vars["h2"]["size"], None), ("h2_al", v.header_vars["h2"]["align"], LEGACY_ALIGN_MAP),
            ("h3_sz", v.header_vars["h3"]["size"], None), ("h3_al", v.header_vars["h3"]["align"], LEGACY_ALIGN_MAP),
            ("h4_sz", v.header_vars["h4"]["size"], None), ("h4_al", v.header_vars["h4"]["align"], LEGACY_ALIGN_MAP),
            ("h5_sz", v.header_vars["h5"]["size"], None), ("h5_al", v.header_vars["h5"]["align"], LEGACY_ALIGN_MAP),
            ("p_align", v.p_align_cb, LEGACY_ALIGN_MAP), ("text_indent", v.text_indent_cb, None), ("sub_align", v.sub_align_cb, LEGACY_ALIGN_MAP),
            ("drop_size", v.drop_size_cb, None),
            ("anno_size", v.anno_size_cb, None), ("anno_align", v.anno_align_cb, LEGACY_ALIGN_MAP), ("anno_style", v.anno_style_cb, LEGACY_STYLE_MAP),
            ("epi_size", v.epi_size_cb, None), ("epi_align", v.epi_align_cb, LEGACY_ALIGN_MAP), ("epi_style", v.epi_style_cb, LEGACY_STYLE_MAP),
            ("poem_size", v.poem_size_cb, None), ("poem_align", v.poem_align_cb, LEGACY_ALIGN_MAP), ("poem_style", v.poem_style_cb, LEGACY_STYLE_MAP),
            ("note_size", v.note_size_cb, None), ("note_bg", v.note_bg_cb, LEGACY_NOTE_BG_MAP),
            ("note_border", v.note_border_cb, LEGACY_NOTE_BORDER_MAP), ("note_style", v.note_style_cb, LEGACY_STYLE_MAP),
            ("img_align", v.img_align_cb, LEGACY_ALIGN_MAP), ("img_width", v.img_width_cb, None),
            ("img_cap_sz", v.img_cap_sz_cb, None), ("img_cap_st", v.img_cap_st_cb, LEGACY_STYLE_MAP),
        ]
        for key, cb, lmap in cb_map:
            if key in st and st[key]:
                self._set_combo_by_data(cb, st[key], lmap)

        cl_map = [
            ("h1_cl", v.h1_cl_cb), ("auth_cl", v.auth_cl_cb),
            ("h2_cl", v.header_vars["h2"]["color"]), ("h3_cl", v.header_vars["h3"]["color"]),
            ("h4_cl", v.header_vars["h4"]["color"]), ("h5_cl", v.header_vars["h5"]["color"]),
            ("drop_color", v.drop_color_cb), ("anno_color", v.anno_color_cb),
            ("epi_color", v.epi_color_cb), ("poem_color", v.poem_color_cb), ("note_color", v.note_color_cb),
            ("img_cap_cl", v.img_cap_cl_cb),
        ]
        for key, picker in cl_map:
            if key in st and st[key]:
                picker.set(str(st[key]))

        margin_edit_map = (
            ("page_margin_top", "page_margin_top_cb"),
            ("page_margin_bottom", "page_margin_bottom_cb"),
            ("page_margin_left", "page_margin_left_cb"),
            ("page_margin_right", "page_margin_right_cb"),
            ("p_margin_top", "p_margin_top_cb"),
            ("p_margin_bottom", "p_margin_bottom_cb"),
            ("p_margin_left", "p_margin_left_cb"),
            ("p_margin_right", "p_margin_right_cb"),
        )
        for key, attr in margin_edit_map:
            cb = getattr(v, attr, None)
            if cb is not None and key in st and st[key] not in (None, ""):
                cb.blockSignals(True)
                try:
                    cb.setCurrentText(str(st[key]))
                finally:
                    cb.blockSignals(False)

        lh_slider = getattr(v, "line_height_slider", None)
        if lh_slider is not None and "line_height" in st:
            lh_raw = str(st.get("line_height") or "default").strip()
            lh_slider.blockSignals(True)
            try:
                if lh_raw == "default":
                    lh_slider.setValue(100)
                else:
                    try:
                        num = float(lh_raw.rstrip("%em"))
                        lh_slider.setValue(max(100, min(200, int(round(num if lh_raw.endswith("%") else num * 100)))))
                    except ValueError:
                        lh_slider.setValue(100)
            finally:
                lh_slider.blockSignals(False)
            if hasattr(self, "on_line_height_slider_changed"):
                self.on_line_height_slider_changed(lh_slider.value())

        chk_custom_en = getattr(v, "chk_custom_css_enabled", None)
        if chk_custom_en is not None and "custom_css_enabled" in st:
            chk_custom_en.blockSignals(True)
            try:
                chk_custom_en.setChecked(str(st.get("custom_css_enabled")).lower() != "false")
            finally:
                chk_custom_en.blockSignals(False)

        custom_edit = getattr(v, "custom_css_edit", None)
        if custom_edit is not None and "custom_css" in st:
            custom_edit.blockSignals(True)
            try:
                custom_edit.setPlainText(str(st.get("custom_css") or ""))
            finally:
                custom_edit.blockSignals(False)

    def _iter_style_color_pickers(self):
        v = _cssv(self)
        if v is None:
            return []
        pickers = []
        for attr in (
            "h1_cl_cb", "auth_cl_cb", "drop_color_cb", "anno_color_cb",
            "epi_color_cb", "poem_color_cb", "note_color_cb", "img_cap_cl_cb",
        ):
            w = getattr(v, attr, None)
            if w is not None:
                pickers.append(w)
        header_vars = getattr(v, "header_vars", None) or {}
        for key in ("h2", "h3", "h4", "h5"):
            hdr = header_vars.get(key)
            if isinstance(hdr, dict) and hdr.get("color") is not None:
                pickers.append(hdr["color"])
        return pickers

    def sync_style_color_palettes(self):
        """Синхронизирует палитры всех селекторов цвета и фона сносок под выбранный экран ридера."""
        from core.image_optimizer import get_display_color_palette

        profile_id = self.app_settings.get("image_color_profile", "none")
        grayscale = (self.app_settings.get("grayscale", "none") == "luma")
        custom_prof = self.app_settings.get("image_color_profile_custom")
        pal = get_display_color_palette(profile_id, grayscale=grayscale, custom_profile=custom_prof)

        for picker in self._iter_style_color_pickers():
            if hasattr(picker, "set_display_profile"):
                picker.set_display_profile(profile_id, grayscale=grayscale, custom_profile=custom_prof)

        v = _cssv(self)
        note_bg_cb = getattr(v, "note_bg_cb", None) if v is not None else None
        if note_bg_cb is not None and hasattr(self, "_populate_data_combo"):
            cur_bg = self._get_combo_data(note_bg_cb, "#e6e6fa")
            opts = get_note_bg_options(monochrome=bool(pal.get("monochrome_note_bg")))
            opt_vals = [val for _, val in opts]
            if cur_bg and cur_bg not in opt_vals:
                all_map = {val: lbl for lbl, val in get_note_bg_options(monochrome=False)}
                opts = [(all_map.get(cur_bg, cur_bg), cur_bg)] + opts
            note_bg_cb.blockSignals(True)
            try:
                self._populate_data_combo(note_bg_cb, opts, cur_bg)
            finally:
                note_bg_cb.blockSignals(False)

    def load_and_parse_css_to_gui(self):
        self._loading_css = True
        try:
            if isinstance(self.app_settings.get("css_ui_state"), dict):
                self._apply_css_ui_state(self.app_settings["css_ui_state"])
            parsed = parse_css_file_to_state(self.css_path)
            if parsed:
                self._apply_css_ui_state(parsed)
                if hasattr(self, '_get_css_ui_state'):
                    self.app_settings["css_ui_state"] = self._get_css_ui_state()
            self.sync_style_color_palettes()
            v = _cssv(self)
            preview_text = getattr(v, "css_preview_text", None) if v is not None else None
            if preview_text is not None:
                preview_text.setPlainText(self.generate_css_content())
        except Exception as e:
            logger.warning("Ошибка при разборе CSS: %s", e)
        finally:
            self._loading_css = False
        if hasattr(self, "sync_styles_studio_controls_from_state"):
            self.sync_styles_studio_controls_from_state()

    def generate_css_content(self):
        return build_css_content(self._get_css_ui_state(), self.fonts_dir)

    def reset_visual_css(self, show_alert=False):
        """Сбрасывает ebook_styles.css к первоначальному виду, перезаписывает на диске и подгружает в интерфейс."""
        try:
            if (
                self.bundled_css_path
                and os.path.abspath(self.bundled_css_path) != os.path.abspath(self.css_path)
                and os.path.isfile(self.bundled_css_path)
            ):
                with open(self.bundled_css_path, encoding='utf-8') as src:
                    default_css = src.read()
            else:
                default_css = build_css_content(get_default_css_ui_state(), self.fonts_dir)

            atomic_write_text(self.css_path, default_css)

            from core.vignettes import VIGNETTE_PACK_NONE, get_pack_slot_mapping

            self.app_settings["css_ui_state"] = get_default_css_ui_state()
            self.app_settings["vignettes_enabled"] = "false"
            self.app_settings["vignettes_pack"] = VIGNETTE_PACK_NONE
            self.app_settings["vignettes_slots"] = get_pack_slot_mapping(VIGNETTE_PACK_NONE)
            self.load_and_parse_css_to_gui()
            self.sync_vignettes_ui_from_settings()
            self.save_app_settings()
            self.update_fbc_config_file()
            self.refresh_preview()
            logger.info("Стили CSS сброшены к первоначальному виду: %s", self.css_path)
            if show_alert:
                self._notify_preview_info(tr("common.success"), tr("styles.msg_reset", path=self.css_path))
            return True
        except Exception as e:
            logger.exception("Ошибка сброса CSS: %s", e)
            show_themed_message(self._qt_parent(), tr("common.error"), tr("styles.err_reset", e=format_user_error(e)), "error")
            return False

    def save_visual_css(self, show_alert=False):
        self._dirty_css = False
        timer = getattr(self, '_custom_css_save_timer', None)
        if timer is not None:
            try:
                if timer.isActive():
                    timer.stop()
            except RuntimeError:
                pass
        commit_timer = getattr(self, '_style_commit_timer', None)
        if commit_timer is not None and not getattr(self, '_dirty_vignettes', False):
            try:
                if commit_timer.isActive():
                    commit_timer.stop()
            except RuntimeError:
                pass
        try:
            css_content = self.generate_css_content()
            atomic_write_text(self.css_path, css_content)
            if hasattr(self, '_get_css_ui_state'):
                self.app_settings["css_ui_state"] = self._get_css_ui_state()
                self.save_app_settings()
            v = _cssv(self)
            preview_text = getattr(v, "css_preview_text", None) if v is not None else None
            if preview_text is not None:
                preview_text.setPlainText(css_content)
            if show_alert:
                self._notify_preview_info(tr("common.success"), tr("styles.msg_saved", path=self.css_path))
            return True
        except Exception as e:
            show_themed_message(self._qt_parent(), tr("common.error"), tr("styles.err_save", e=format_user_error(e)), "error")
            return False

    def _get_title_style_params(self):
        v = _cssv(self)
        if v is None:
            return {}
        return {
            "h1_sz": v.h1_sz_cb.currentText(),
            "h1_cl": v.h1_cl_cb.get(),
            "h1_al": self._get_combo_data(v.h1_al_cb, "center"),
            "auth_sz": v.auth_sz_cb.currentText(),
            "auth_cl": v.auth_cl_cb.get(),
            "auth_al": self._get_combo_data(v.auth_al_cb, "center"),
            "auth_style": self._get_combo_data(v.auth_style_cb, "italic"),
        }
