import collections
import hashlib
import os

from PyQt6 import sip
from PyQt6.QtCore import Qt, QTimer, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import QApplication

from core.config import atomic_write_text
from core.css_preview import (
    build_full_preview_html as render_preview_html,
)
from core.error_messages import format_user_error
from core.fb2_processor import extract_book_preview_data, get_book_xml
from core.i18n import tr
from core.logger import get_logger
from core.workers import BackgroundTaskWorker
from ui.app_runtime import ContextAwareController
from ui.controllers.preview_assets_mixin import (  # noqa: F401
    _MAX_VIGNETTE_ICON_CACHE,
    PreviewAssetsMixin,
)
from ui.controllers.preview_css_state_mixin import PreviewCssStateMixin
from ui.controllers.styles_studio_mixin import StylesStudioMixin
from ui.dialogs import show_themed_message
from ui.pages import PAGE_STYLES_INDEX

logger = get_logger("app")



def _pv(host):
    views = getattr(host, "views", None)
    return getattr(views, "preview", None) if views is not None else None


def _cv(host):
    views = getattr(host, "views", None)
    return getattr(views, "converter", None) if views is not None else None


def _cssv(host):
    views = getattr(host, "views", None)
    return getattr(views, "css", None) if views is not None else None


class PreviewController(PreviewAssetsMixin, PreviewCssStateMixin, StylesStudioMixin, ContextAwareController):
    """Контроллер шрифтов, визуального редактора CSS и предпросмотра книги."""

    _HOST_SYNC_ATTRS = frozenset({
        "_preview_refresh_timer",
        "_real_preview_timer",
        "_preview_resize_timer",
        "_style_commit_timer",
        "_custom_css_save_timer",
        "_book_preview_workers",
        "_real_preview_workers",
        "_loading_css",
        "_preview_fullscreen",
        "_preview_dirty",
        "_style_theme_cards",
        "_real_preview_cancel_event",
        "font_map",
    })

    def _schedule_refresh_preview(self, delay_ms=280):
        if getattr(self, "_closing", False):
            return
        timer = getattr(self, "_preview_refresh_timer", None)
        if timer is None:
            timer = QTimer(self._qt_parent())
            timer.setSingleShot(True)
            timer.timeout.connect(self.refresh_preview)
            self._preview_refresh_timer = timer
        timer.start(int(delay_ms))

    def on_style_param_changed(self, *args):
        if getattr(self, '_loading_css', False) or getattr(self, '_closing', False):
            return
        self._dirty_css = True
        self._schedule_style_commit(300)
        self._schedule_refresh_preview(280)

    def on_custom_css_changed(self, *args):
        if getattr(self, '_loading_css', False) or getattr(self, '_closing', False):
            return
        if hasattr(self, "update_custom_css_validation_badge"):
            self.update_custom_css_validation_badge()
        timer = getattr(self, '_custom_css_save_timer', None)
        if timer is None:
            timer = QTimer(self._qt_parent())
            timer.setSingleShot(True)
            timer.timeout.connect(self._flush_custom_css_change)
            self._custom_css_save_timer = timer
        timer.start(400)

    def _flush_custom_css_change(self):
        if getattr(self, '_loading_css', False) or getattr(self, '_closing', False):
            return
        self.save_visual_css(show_alert=False)
        self._schedule_refresh_preview(100)

    def flush_pending_custom_css_save(self):
        """Синхронно сохраняет отложенные правки Custom CSS, если debounce-таймер активен."""
        timer = getattr(self, '_custom_css_save_timer', None)
        was_active = False
        if timer is not None:
            try:
                was_active = bool(timer.isActive())
                if was_active:
                    timer.stop()
            except RuntimeError:
                pass
        if was_active and not getattr(self, '_loading_css', False):
            self.save_visual_css(show_alert=False)

    def set_preview_fullscreen(self, enabled: bool):
        """Разворачивает правую панель предпросмотра на всю ширину вкладки «Стили» или возвращает Split View."""
        flag = bool(enabled)
        self._preview_fullscreen = flag
        css_view = _cssv(self)
        editor = getattr(css_view, "styles_editor_pane", None) if css_view is not None else None
        if editor is not None:
            editor.setVisible(not flag)
        left_pane = getattr(css_view, "styles_left_pane", None) if css_view is not None else None
        if left_pane is not None:
            if flag:
                left_pane.setVisible(False)
            else:
                collapsed = str(self.app_settings.get("styles_left_panel_collapsed", "false")).lower() == "true"
                left_pane.setVisible(not collapsed)
        btn = ((_pv(self)).btn_preview_fullscreen if (_pv(self)) is not None else None)
        if btn is not None:
            btn.blockSignals(True)
            btn.setChecked(flag)
            btn.setText(tr("preview.btn_exit_fullscreen") if flag else tr("preview.btn_fullscreen"))
            btn.blockSignals(False)
        if flag and getattr(self, "_preview_dirty", False):
            self.refresh_preview(force=True)

    def _notify_preview_info(self, title, text):
        if hasattr(self, "show_toast"):
            self.show_toast(text, kind="success")
        else:
            show_themed_message(self._qt_parent(), title, text, "info")

    def copy_css_to_clipboard(self):
        css_txt = ""
        css_view = _cssv(self)
        preview_text = getattr(css_view, "css_preview_text", None) if css_view is not None else None
        if preview_text is not None:
            css_txt = preview_text.toPlainText()
        if not css_txt and hasattr(self, "generate_css_content"):
            css_txt = self.generate_css_content()
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(css_txt)
        self._notify_preview_info(tr("common.success"), tr("styles.msg_css_copied"))

    def _sync_preview_book_combo(self, mode, selected_data):
        css_view = _cssv(self)
        combo = getattr(css_view, "preview_book_combo", None) if css_view is not None else None
        if combo is None:
            return
        files_data = getattr(self, "files_data", None) or {}
        show_combo = (mode == "book") and (len(files_data) >= 2)
        combo.setVisible(show_combo)
        if not show_combo:
            return

        selected_id = None
        if selected_data is not None:
            for iid, d in files_data.items():
                if d is selected_data:
                    selected_id = iid
                    break

        combo.blockSignals(True)
        try:
            combo.clear()
            target_idx = 0
            for idx, (iid, d) in enumerate(files_data.items()):
                meta = d.get("meta") or {}
                title = str(meta.get("title") or "").strip()
                last = str(meta.get("last") or "").strip()
                if last and title:
                    label = f"{last} — {title}"
                else:
                    label = title or str(d.get("display_name") or os.path.basename(d.get("path", "")))
                combo.addItem(label, iid)
                if iid == selected_id:
                    target_idx = idx
            if combo.count() > 0:
                combo.setCurrentIndex(target_idx)
        finally:
            combo.blockSignals(False)

    def on_preview_book_selected(self, idx):
        css_view = _cssv(self)
        combo = getattr(css_view, "preview_book_combo", None) if css_view is not None else None
        if combo is None or idx < 0:
            return
        item_id = combo.itemData(idx)
        if not item_id:
            return
        conv_view = _cv(self)
        if conv_view is not None and hasattr(self, "_find_table_row_by_item_id"):
            row = self._find_table_row_by_item_id(item_id)
            if row >= 0:
                conv_view.table.selectRow(row)
        self.refresh_preview()

    def on_preview_mode_changed(self, mode):
        self.preview_source_mode = "sample" if mode == "sample" else "book"
        self.refresh_preview()

    def on_preview_simulate_eink_toggled(self, checked):
        self.app_settings["preview_simulate_eink"] = "true" if checked else "false"
        self.save_app_settings()
        self.refresh_preview()

    def _get_selected_book_data(self):
        conv_view = _cv(self)
        if conv_view is None or not self.files_data:
            return None
        table = conv_view.table
        rows = table.selectionModel().selectedRows()
        if rows:
            it0 = table.item(rows[0].row(), 0)
            if it0:
                data = self.files_data.get(it0.data(Qt.ItemDataRole.UserRole))
                if data:
                    return data
        return next(iter(self.files_data.values()), None)

    @staticmethod
    def _compute_book_preview_cache_key(data):
        source_key = data.get("source_key") or data.get("path") or ""
        path = data.get("path") or ""
        file_sig: tuple[int | None, int | None]
        try:
            st = os.stat(path)
            file_sig = (st.st_mtime_ns, st.st_size)
        except OSError:
            file_sig = (None, None)
        meta = data.get("meta") or {}
        meta_sig = tuple(
            sorted(
                (k, tuple(v) if isinstance(v, list) else v)
                for k, v in meta.items()
            )
        )
        cov = data.get("cover_bytes")
        cov_sig = (len(cov), hashlib.sha1(cov).digest()) if cov else None
        cov_mime = data.get("cover_mime") or ""
        return (source_key, file_sig, meta_sig, cov_sig, cov_mime)

    def _start_async_book_preview_load(self, selected_data, cache_key):
        if getattr(self, "_book_preview_inflight_key", None) == cache_key:
            return None
        req_id = getattr(self, "_book_preview_req_id", 0) + 1
        self._book_preview_req_id = req_id
        self._book_preview_inflight_key = cache_key
        workers_set = getattr(self, "_book_preview_workers", None)
        if workers_set is None:
            workers_set = set()
            self._book_preview_workers = workers_set

        snap = {
            "path": selected_data.get("path", ""),
            "archive_entry": selected_data.get("archive_entry"),
            "meta": dict(selected_data.get("meta") or {}),
            "cover_bytes": selected_data.get("cover_bytes"),
            "cover_mime": selected_data.get("cover_mime"),
        }
        if "xml" in selected_data:
            snap["xml"] = selected_data["xml"]

        def _load():
            return extract_book_preview_data(
                get_book_xml(snap),
                meta=snap.get("meta"),
                cover_bytes=snap.get("cover_bytes"),
                cover_mime=snap.get("cover_mime"),
            )

        parent_obj = self._qt_parent()
        worker = BackgroundTaskWorker(_load, parent=parent_obj)
        workers_set.add(worker)

        def _on_done(book_preview, err, w=worker, rid=req_id, key=cache_key):
            workers_set.discard(w)
            parent_q = self._qt_parent()
            if parent_q is not None and sip.isdeleted(parent_q):
                return
            if getattr(self, "_book_preview_inflight_key", None) == key:
                self._book_preview_inflight_key = None
            pending_browser = getattr(self, "_pending_browser_preview_key", None) == key
            if pending_browser:
                self._pending_browser_preview_key = None
            if getattr(self, "_closing", False) or rid != getattr(self, "_book_preview_req_id", 0):
                return
            if err is not None:
                logger.warning("Ошибка асинхронной загрузки превью книги: %s", err)
                if pending_browser:
                    show_themed_message(parent_q, tr("common.error"), tr("preview.err_browser", e=format_user_error(err)), "error")
                return
            self._book_preview_cache = (key, book_preview)
            self.refresh_preview()
            if pending_browser:
                self._write_and_open_browser_preview()

        worker.finished_task.connect(_on_done)
        worker.finished.connect(worker.deleteLater)
        worker.start()
        return worker

    def _get_cached_book_preview(self, selected_data, *, allow_async=False):
        key = self._compute_book_preview_cache_key(selected_data)
        cache = getattr(self, "_book_preview_cache", None)
        if cache is not None and cache[0] == key:
            return cache[1]
        if allow_async:
            self._start_async_book_preview_load(selected_data, key)
            return None
        book_preview = extract_book_preview_data(
            get_book_xml(selected_data),
            meta=selected_data.get("meta"),
            cover_bytes=selected_data.get("cover_bytes"),
            cover_mime=selected_data.get("cover_mime"),
        )
        self._book_preview_cache = (key, book_preview)
        return book_preview

    def _resolve_preview_context(self, selected_data=None, mode=None):
        """Вычисляет эффективные настройки, CSS и устройство для E-Ink превью с учётом per-book overrides.

        Не мутирует self.app_settings и виджеты редактора CSS.
        """
        from core.css_preview import generate_css_content as build_css_content
        from core.queue_models import normalize_book_overrides
        from core.queue_services import build_override_app_settings, has_book_overrides
        from core.style_presets import resolve_active_preview_device

        raw_mode = mode if mode is not None else getattr(self, "preview_source_mode", "book")
        eff_mode = "sample" if str(raw_mode or "book").strip().lower() == "sample" else "book"
        if selected_data is None and eff_mode == "book":
            selected_data = self._get_selected_book_data()

        base_css_state = self._get_css_ui_state()
        if eff_mode == "book" and isinstance(selected_data, dict) and has_book_overrides(selected_data):
            ovr = normalize_book_overrides(selected_data.get("overrides"))
            eff_settings, css_override = build_override_app_settings(
                self.app_settings,
                device_profile=ovr["device_profile"],
                output_format=ovr["output_format"],
                style_preset=ovr["style_preset"],
                presets_dir=str(getattr(self, "presets_dir", "") or ""),
                bundled_presets_dir=str(getattr(self, "bundled_presets_dir", "") or ""),
                fonts_dir=str(getattr(self, "fonts_dir", "") or ""),
            )
            eff_css_state = dict(base_css_state)
            ovr_css_ui = eff_settings.get("css_ui_state")
            if isinstance(ovr_css_ui, dict):
                eff_css_state.update(ovr_css_ui)
            if isinstance(css_override, str) and css_override.strip():
                eff_css_text = css_override
            else:
                eff_css_text = build_css_content(eff_css_state, getattr(self, "fonts_dir", ""))
            is_overridden = True
        else:
            eff_settings = self.app_settings
            eff_css_state = base_css_state
            eff_css_text = self.generate_css_content()
            is_overridden = False

        active_dev = resolve_active_preview_device(eff_settings)
        return {
            "mode": eff_mode,
            "selected_data": selected_data,
            "eff_settings": eff_settings,
            "eff_css_state": eff_css_state,
            "eff_css_text": eff_css_text,
            "active_dev": active_dev,
            "is_overridden": is_overridden,
        }

    def _build_full_preview_html(self, for_browser=False):
        mode = getattr(self, "preview_source_mode", "book")
        book_preview = None
        selected_data = self._get_selected_book_data() if mode == "book" else None
        if selected_data:
            book_preview = self._get_cached_book_preview(selected_data, allow_async=(not for_browser))
        else:
            self._book_preview_req_id = getattr(self, "_book_preview_req_id", 0) + 1
            self._book_preview_inflight_key = None

        ctx = self._resolve_preview_context(selected_data=selected_data, mode=mode)
        st = ctx["eff_css_state"]
        eff_settings = ctx["eff_settings"]
        active_dev = ctx["active_dev"]

        font_families = {
            "para": self.resolve_font_family(st["font_para"]),
            "title": self.resolve_font_family(st["font_title"]),
            "author": self.resolve_font_family(st["font_author"]),
            "drop": self.resolve_font_family(st["font_drop"]),
        }
        svg_mode = tr("preview.svg_raster") if eff_settings.get("rasterize_svg") == "true" else tr("preview.svg_vector")

        self._sync_preview_book_combo(mode, selected_data)
        if (_pv(self) is not None):
            if mode == "book" and book_preview and selected_data is not None:
                disp_title = book_preview.get("title") or selected_data.get("display_name") or ""
                _pv(self).lbl_preview_source.setText(tr("preview.showing_book", title=disp_title))
            elif mode == "book":
                _pv(self).lbl_preview_source.setText(tr("preview.no_book_selected"))
            else:
                _pv(self).lbl_preview_source.setText(tr("preview.info_bar"))

        vig_enabled = str(eff_settings.get("vignettes_enabled", "false")).strip().lower() == "true"
        vig_slots = eff_settings.get("vignettes_slots") if vig_enabled else None
        vig_base = os.path.dirname(os.path.abspath(self._get_vignettes_dir()))
        display_mode = str(self.app_settings.get("preview_display_mode", "eink") or "eink").lower()
        annotation_enable = str(eff_settings.get("annotation_enable", "true")).lower() != "false"
        vp_w, vp_h = (0, 0)
        frame_widget = ((_pv(self)).reader_device_frame if (_pv(self)) is not None else None)
        if frame_widget is not None and hasattr(frame_widget, "screen_size"):
            try:
                vp_w, vp_h = frame_widget.screen_size()
            except Exception:
                vp_w, vp_h = (0, 0)
        try:
            reader_scale = int(self.app_settings.get("preview_font_scale", 100))
        except (TypeError, ValueError):
            reader_scale = 100
        css_view = _cssv(self)
        p_align_txt = css_view.p_align_cb.currentText() if css_view is not None and getattr(css_view, "p_align_cb", None) is not None else ""
        img_align_txt = css_view.img_align_cb.currentText() if css_view is not None and getattr(css_view, "img_align_cb", None) is not None else ""
        return render_preview_html(
            st, font_families, svg_mode, self.fonts_dir,
            self.app_name, self.app_version,
            p_align_txt, img_align_txt,
            for_browser=for_browser,
            grayscale=(eff_settings.get("grayscale", "none") == "luma"),
            book_preview=book_preview,
            dropcaps_enable=(str(eff_settings.get("dropcaps_enable", "true")).lower() == "true"),
            use_web_engine=bool((_pv(self)).preview_is_webengine if (_pv(self)) is not None else False),
            image_color_profile=eff_settings.get("image_color_profile", "none"),
            simulate_eink=(str(self.app_settings.get("preview_simulate_eink", "true")).lower() == "true"),
            image_color_profile_custom=eff_settings.get("image_color_profile_custom"),
            vignettes_enabled=vig_enabled,
            vignettes_slots=vig_slots,
            vignettes_base_dir=vig_base,
            single_page_mode=(not for_browser),
            display_mode=(None if for_browser else display_mode),
            reader_font_scale=(100 if for_browser else reader_scale),
            highlight_margins=(bool(getattr(self, "_preview_highlight_margins", False)) and not for_browser),
            inspect_mode=(bool(getattr(self, "_preview_inspect_mode", False)) and not for_browser),
            device_frame_id=active_dev["id"],
            viewport_width=vp_w,
            viewport_height=vp_h,
            annotation_enable=annotation_enable,
            screen_width=active_dev["screen_width"],
            screen_height=active_dev["screen_height"],
            screen_dpi=active_dev["screen_dpi"],
        )

    def refresh_preview(self, force: bool = False):
        if getattr(self, "_closing", False) or not (_pv(self) is not None):
            return
        if not force and hasattr(self, "pages") and self.pages.currentIndex() != PAGE_STYLES_INDEX:
            self._preview_dirty = True
            return
        self._preview_dirty = False
        if hasattr(self, "sync_preview_stage_from_settings"):
            self.sync_preview_stage_from_settings()
        try:
            html = self._call_host_or_self("_build_full_preview_html", for_browser=False)
            if hasattr(_pv(self).preview_browser, "set_preview_html"):
                _pv(self).preview_browser.set_preview_html(html, self.base_dir)
            else:
                _pv(self).preview_browser.setHtml(html)
        except Exception as e:
            logger.warning("Ошибка превью: %s", e)

        if hasattr(self, "_is_real_preview_active") and self._is_real_preview_active():
            self._schedule_real_preview_render(delay_ms=0 if force else 600, force=force)

    def _cancel_inflight_real_preview(self):
        """Отменяет текущий фоновый рендер fb2cng и останавливает его debounce-таймер."""
        timer = getattr(self, "_real_preview_timer", None)
        if timer is not None:
            try:
                if timer.isActive():
                    timer.stop()
            except RuntimeError:
                pass
        ev = getattr(self, "_real_preview_cancel_event", None)
        if ev is not None:
            ev.set()
            self._real_preview_cancel_event = None
        self._real_preview_req_id = getattr(self, "_real_preview_req_id", 0) + 1

    def _schedule_real_preview_render(self, delay_ms: int = 600, force: bool = False):
        if getattr(self, "_closing", False) or not (_pv(self) is not None):
            return
        if delay_ms <= 0:
            self._start_real_preview_render(force=force)
            return
        self._real_preview_force_next = bool(force)
        timer = getattr(self, "_real_preview_timer", None)
        if timer is None:
            timer = QTimer(self._qt_parent())
            timer.setSingleShot(True)
            timer.timeout.connect(
                lambda: self._start_real_preview_render(
                    force=bool(getattr(self, "_real_preview_force_next", False))
                )
            )
            self._real_preview_timer = timer
        timer.start(int(delay_ms))

    def _start_real_preview_render(self, force: bool = False):
        if getattr(self, "_closing", False) or not (_pv(self) is not None):
            return
        if hasattr(self, "_is_real_preview_active") and not self._is_real_preview_active():
            return

        import threading

        from core.fb2.common import ConversionCancelledError
        from core.fb2cng_preview_renderer import (
            build_preview_mini_fb2,
            build_sample_fb2_bytes,
            compute_real_preview_cache_key,
            render_fb2cng_pdf_preview,
        )

        fbc_cmd = str(getattr(self, "fbc_cmd", "") or "")
        if not fbc_cmd or not os.path.isfile(fbc_cmd):
            _pv(self).real_preview_widget.set_error(tr("preview.err_fbc_missing"))
            return

        ctx = self._resolve_preview_context()
        css_content = ctx["eff_css_text"]
        active_dev = ctx["active_dev"]
        device_frame_id = str(active_dev.get("profile_id") or active_dev.get("id") or "custom")
        display_mode = str(self.app_settings.get("preview_display_mode", "eink") or "eink").lower()
        selected_data = ctx["selected_data"] if ctx["mode"] == "book" else None
        settings_snap = dict(ctx["eff_settings"])
        base_dir = getattr(self, "base_dir", "") or ""
        app_name = getattr(self, "app_name", "Versto")

        book_snap = None
        if selected_data is not None:
            book_snap = {
                "path": selected_data.get("path", ""),
                "archive_entry": selected_data.get("archive_entry"),
                "meta": dict(selected_data.get("meta") or {}),
                "orig_meta": dict(selected_data.get("orig_meta") or {}),
                "cover_bytes": selected_data.get("cover_bytes"),
                "cover_mime": selected_data.get("cover_mime") or "image/jpeg",
                "cover_modified": bool(selected_data.get("cover_modified", False)),
            }
            if "xml" in selected_data:
                book_snap["xml"] = selected_data["xml"]

        prev_ev = getattr(self, "_real_preview_cancel_event", None)
        if prev_ev is not None:
            prev_ev.set()
        cancel_ev = threading.Event()
        self._real_preview_cancel_event = cancel_ev
        req_id = getattr(self, "_real_preview_req_id", 0) + 1
        self._real_preview_req_id = req_id

        cache = getattr(self, "_real_preview_cache", None)
        if not isinstance(cache, collections.OrderedDict):
            cache = collections.OrderedDict()
            self._real_preview_cache = cache

        if book_snap is None and not force:
            sample_fb2 = build_sample_fb2_bytes(app_name=app_name)
            sample_key = compute_real_preview_cache_key(
                sample_fb2, css_content, settings_snap, device_frame_id, display_mode
            )
            if sample_key in cache:
                cache.move_to_end(sample_key)
                cached_res = cache[sample_key]
                _pv(self).real_preview_widget.set_pages(cached_res.pages_png, keep_page=True)
                return

        _pv(self).real_preview_widget.set_loading(True, tr("preview.real_rendering"))

        workers_set = getattr(self, "_real_preview_workers", None)
        if workers_set is None:
            workers_set = set()
            self._real_preview_workers = workers_set

        def _work():
            if cancel_ev.is_set():
                raise ConversionCancelledError("Cancelled")
            if book_snap is not None:
                raw_xml = get_book_xml(book_snap)
                fb2_bytes = build_preview_mini_fb2(
                    raw_xml,
                    meta=book_snap.get("meta"),
                    cover_bytes=book_snap.get("cover_bytes"),
                    cover_mime=book_snap.get("cover_mime") or "image/jpeg",
                    cover_modified=bool(book_snap.get("cover_modified", False)),
                    orig_meta=book_snap.get("orig_meta"),
                )
            else:
                fb2_bytes = build_sample_fb2_bytes(app_name=app_name)

            cache_key = compute_real_preview_cache_key(
                fb2_bytes, css_content, settings_snap, device_frame_id, display_mode
            )
            if not force and cache_key in cache:
                return cache_key, cache[cache_key]

            res = render_fb2cng_pdf_preview(
                fbc_cmd=fbc_cmd,
                base_dir=base_dir,
                css_content=css_content,
                app_settings=settings_snap,
                device_frame_id=device_frame_id,
                fb2_bytes=fb2_bytes,
                display_mode=display_mode,
                cancel_event=cancel_ev,
            )
            return cache_key, res

        parent_obj = self._qt_parent()
        worker = BackgroundTaskWorker(_work, parent=parent_obj)
        workers_set.add(worker)

        def _on_done(payload, err, w=worker, rid=req_id):
            workers_set.discard(w)
            parent_q = self._qt_parent()
            if parent_q is not None and sip.isdeleted(parent_q):
                return
            if getattr(self, "_closing", False) or rid != getattr(self, "_real_preview_req_id", 0):
                return
            if err is not None:
                if isinstance(err, ConversionCancelledError):
                    return
                logger.warning("Ошибка реального рендера превью (fb2cng): %s", err)
                _pv(self).real_preview_widget.set_error(format_user_error(err))
                return
            cache_key, res = payload
            cache[cache_key] = res
            cache.move_to_end(cache_key)
            while len(cache) > 8:
                cache.popitem(last=False)
            _pv(self).real_preview_widget.set_pages(res.pages_png, keep_page=True)

        worker.finished_task.connect(_on_done)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _write_and_open_browser_preview(self):
        preview_html_path = os.path.join(os.path.dirname(self.css_path), "preview.html")
        try:
            html = self._build_full_preview_html(for_browser=True)
            atomic_write_text(preview_html_path, html)
            QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.abspath(preview_html_path)))
        except Exception as e:
            show_themed_message(self._qt_parent(), tr("common.error"), tr("preview.err_browser", e=format_user_error(e)), "error")

    def open_in_browser(self):
        self.save_visual_css(show_alert=False)
        mode = getattr(self, "preview_source_mode", "book")
        selected_data = self._get_selected_book_data() if mode == "book" else None
        if selected_data is not None:
            key = self._compute_book_preview_cache_key(selected_data)
            cache = getattr(self, "_book_preview_cache", None)
            if cache is None or cache[0] != key:
                self._pending_browser_preview_key = key
                self._start_async_book_preview_load(selected_data, key)
                return
        self._write_and_open_browser_preview()
