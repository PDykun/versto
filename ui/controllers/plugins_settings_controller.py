"""Миксин контроллера настроек для управления внешними плагинами."""

from __future__ import annotations

import os

from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QTableWidgetItem,
    QWidget,
)

from core.i18n import tr
from core.logger import get_logger
from core.plugins.manager import (
    PLUGIN_STATUS_DISABLED,
    PLUGIN_STATUS_ERROR,
    PLUGIN_STATUS_INCOMPATIBLE,
    PLUGIN_STATUS_LOADED,
    get_plugin_manager,
)
from ui.app_runtime import ContextAwareController
from ui.dialogs import show_themed_confirm, show_themed_message

logger = get_logger("plugins.ui")


class PluginsSettingsControllerMixin(ContextAwareController):
    """Обработчики секции «Внешние плагины» в Настройках."""

    def _get_plugin_manager_for_ui(self):
        mgr = getattr(self, "plugin_manager", None)
        if mgr is not None:
            return mgr
        return get_plugin_manager()

    def _is_plugins_globally_enabled(self) -> bool:
        raw = self.app_settings.get("plugins_enabled", "false")
        if isinstance(raw, bool):
            return raw
        return str(raw).strip().lower() in ("true", "1", "yes")

    def _setv(self, name: str):
        from ui.pages.refs import get_settings_view_if_built

        srefs = get_settings_view_if_built(self)
        return getattr(srefs, name, None) if srefs is not None else None

    def _selected_plugin_row(self) -> int:
        table = self._setv("plugins_table")
        if table is None:
            return -1
        row = table.currentRow()
        if row >= 0:
            return row
        sel = table.selectionModel()
        if sel is not None:
            rows = sel.selectedRows()
            if rows:
                return rows[0].row()
        return -1

    def _selected_plugin_id(self) -> str:
        table = self._setv("plugins_table")
        if table is None:
            return ""
        row = self._selected_plugin_row()
        if row < 0 or row >= table.rowCount():
            return ""
        it0 = table.item(row, 0)
        if it0 is None:
            return ""
        return str(it0.data(Qt.ItemDataRole.UserRole) or "").strip()

    def on_plugins_selection_changed(self) -> None:
        btn = self._setv("btn_plugin_remove")
        if btn is not None:
            btn.setEnabled(bool(self._selected_plugin_id()))

    def _sync_plugins_disabled_setting(self, plugin_id: str, enabled: bool, *, approve: bool | None = None) -> None:
        norm_id = str(plugin_id or "").strip().lower()
        raw = self.app_settings.get("plugins_disabled")
        disabled = [str(x).strip().lower() for x in raw if str(x).strip()] if isinstance(raw, list) else []
        if enabled:
            disabled = [x for x in disabled if x != norm_id]
        elif norm_id and norm_id not in disabled:
            disabled.append(norm_id)
        self.app_settings["plugins_disabled"] = disabled

        raw_app = self.app_settings.get("plugins_approved")
        approved = [str(x).strip().lower() for x in raw_app if str(x).strip()] if isinstance(raw_app, list) else []
        eff_approve = enabled if approve is None else bool(approve)
        if eff_approve:
            if norm_id and norm_id not in approved:
                approved.append(norm_id)
        elif approve is False:
            approved = [x for x in approved if x != norm_id]
        self.app_settings["plugins_approved"] = approved
        if hasattr(self, "save_app_settings"):
            self.save_app_settings()

    def _notify_plugin_providers_changed(self) -> None:
        if hasattr(self, "_rebuild_library_source_rail"):
            try:
                self._rebuild_library_source_rail()
            except Exception as exc:
                logger.warning("Не удалось обновить панель источников после смены плагинов: %s", exc)
        try:
            from ui.pages.settings.automation import refresh_metadata_provider_checks

            refresh_metadata_provider_checks(self._host_or_self())
        except Exception as exc:
            logger.warning("Не удалось обновить список провайдеров метаданных: %s", exc)

    def refresh_plugins_table(self) -> None:
        table = self._setv("plugins_table")
        if table is None:
            return

        prev_id = self._selected_plugin_id()
        mgr = self._get_plugin_manager_for_ui()
        records = mgr.list_plugins() if mgr is not None else []
        globally_enabled = self._is_plugins_globally_enabled()

        status_labels = {
            PLUGIN_STATUS_LOADED: tr("plugins.status_loaded"),
            PLUGIN_STATUS_DISABLED: tr("plugins.status_disabled"),
            PLUGIN_STATUS_ERROR: tr("plugins.status_error"),
            PLUGIN_STATUS_INCOMPATIBLE: tr("plugins.status_incompatible"),
        }
        cap_labels = {
            "catalog": tr("plugins.cap_catalog"),
            "metadata": tr("plugins.cap_metadata"),
        }

        table.setRowCount(len(records))
        restore_row = -1
        for row, rec in enumerate(records):
            pid = rec.plugin_id
            if prev_id and pid == prev_id:
                restore_row = row

            it_chk = QTableWidgetItem("")
            it_chk.setData(Qt.ItemDataRole.UserRole, pid)
            it_chk.setFlags(it_chk.flags() & ~Qt.ItemFlag.ItemIsEditable)
            table.setItem(row, 0, it_chk)

            chk_wrap = QWidget()
            chk_lay = QHBoxLayout(chk_wrap)
            chk_lay.setContentsMargins(0, 0, 0, 0)
            chk_lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
            chk = QCheckBox()
            chk.setChecked(bool(rec.enabled))
            chk.setEnabled(globally_enabled)
            chk.setCursor(Qt.CursorShape.PointingHandCursor)
            chk.toggled.connect(lambda checked, p_id=pid: self.on_plugin_row_toggled(p_id, checked))
            chk_lay.addWidget(chk)
            table.setCellWidget(row, 0, chk_wrap)

            manifest = rec.manifest
            display_name = manifest.name if manifest is not None else pid
            version = manifest.version if manifest is not None else "—"
            caps = (
                ", ".join(cap_labels.get(c, c) for c in manifest.capabilities)
                if manifest is not None and manifest.capabilities
                else "—"
            )
            status_text = status_labels.get(rec.status, rec.status)

            it_name = QTableWidgetItem(display_name)
            tooltip_parts = [f"ID: {pid}"]
            if manifest is not None:
                if manifest.author:
                    tooltip_parts.append(manifest.author)
                if manifest.description:
                    tooltip_parts.append(manifest.description)
            if rec.plugin_dir:
                tooltip_parts.append(rec.plugin_dir)
            it_name.setToolTip("\n".join(tooltip_parts))

            it_ver = QTableWidgetItem(version)
            it_caps = QTableWidgetItem(caps)
            it_status = QTableWidgetItem(status_text)
            if rec.error:
                it_status.setToolTip(rec.error)

            for col, item in enumerate((it_name, it_ver, it_caps, it_status), start=1):
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                table.setItem(row, col, item)

        if restore_row >= 0:
            table.selectRow(restore_row)
            table.setCurrentCell(restore_row, 1)

        hdr = table.horizontalHeader()
        if hdr is not None:
            hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
            hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
            hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
            hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
            hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)

        lbl_empty = self._setv("lbl_plugins_empty")
        if lbl_empty is not None:
            lbl_empty.setVisible(len(records) == 0)

        self.on_plugins_selection_changed()

    def on_plugins_enabled_changed(self, val) -> None:
        enabled = str(val).strip().lower() in ("true", "1", "yes")
        self.app_settings["plugins_enabled"] = "true" if enabled else "false"
        if hasattr(self, "save_app_settings"):
            self.save_app_settings()
        mgr = self._get_plugin_manager_for_ui()
        if mgr is not None:
            if not enabled:
                mgr.unload_all()
            mgr.discover_and_load()
        self.refresh_plugins_table()
        self._notify_plugin_providers_changed()
        if hasattr(self, "refresh_settings_visibility"):
            self.refresh_settings_visibility()

    def on_plugin_row_toggled(self, plugin_id: str, enabled: bool) -> None:
        self._sync_plugins_disabled_setting(plugin_id, bool(enabled))
        mgr = self._get_plugin_manager_for_ui()
        if mgr is not None:
            mgr.set_plugin_enabled(plugin_id, bool(enabled))
        self.refresh_plugins_table()
        self._notify_plugin_providers_changed()

    def install_plugin_zip_clicked(self) -> None:
        mgr = self._get_plugin_manager_for_ui()
        if mgr is None:
            show_themed_message(self._qt_parent(), tr("common.warning"), tr("plugins.err_manager_unavailable"), "warning")
            return

        zip_path, _ = QFileDialog.getOpenFileName(
            self._qt_parent(),
            tr("plugins.dlg_install_title"),
            "",
            tr("plugins.filter_zip"),
        )
        if not zip_path:
            return

        try:
            manifest = mgr.install_from_zip(zip_path, overwrite=False)
        except FileExistsError:
            if not show_themed_confirm(
                self._qt_parent(),
                tr("plugins.confirm_overwrite_title"),
                tr("plugins.confirm_overwrite_msg"),
                tr("common.yes"),
            ):
                return
            try:
                manifest = mgr.install_from_zip(zip_path, overwrite=True)
            except Exception as exc:
                show_themed_message(self._qt_parent(), tr("common.error"), tr("plugins.err_install", e=exc), "error")
                return
        except Exception as exc:
            show_themed_message(self._qt_parent(), tr("common.error"), tr("plugins.err_install", e=exc), "error")
            return

        self._sync_plugins_disabled_setting(manifest.plugin_id, True, approve=True)
        mgr.discover_and_load()
        rec = mgr.get_plugin(manifest.plugin_id)
        self.refresh_plugins_table()
        self._notify_plugin_providers_changed()
        display_name = manifest.name or manifest.plugin_id
        if rec is not None and rec.status in (PLUGIN_STATUS_ERROR, PLUGIN_STATUS_INCOMPATIBLE) and rec.error:
            show_themed_message(
                self._qt_parent(),
                tr("common.warning"),
                tr("plugins.msg_install_error_status", name=display_name, error=rec.error),
                "warning",
            )
        else:
            show_themed_message(
                self._qt_parent(), tr("common.success"), tr("plugins.msg_install_ok", name=display_name), "info"
            )

    def remove_plugin_clicked(self) -> None:
        mgr = self._get_plugin_manager_for_ui()
        plugin_id = self._selected_plugin_id()
        if mgr is None or not plugin_id:
            return

        rec = mgr.get_plugin(plugin_id)
        display_name = rec.manifest.name if (rec is not None and rec.manifest is not None) else plugin_id
        if not show_themed_confirm(
            self._qt_parent(),
            tr("plugins.confirm_remove_title"),
            tr("plugins.confirm_remove_msg", name=display_name),
            tr("plugins.btn_remove"),
        ):
            return

        try:
            mgr.remove_plugin(plugin_id)
        except Exception as exc:
            show_themed_message(self._qt_parent(), tr("common.error"), tr("plugins.err_remove", e=exc), "error")
            return

        self._sync_plugins_disabled_setting(plugin_id, True, approve=False)
        self.refresh_plugins_table()
        self._notify_plugin_providers_changed()
        show_themed_message(self._qt_parent(), tr("common.info"), tr("plugins.msg_remove_ok", name=display_name), "info")

    def reload_plugins_clicked(self) -> None:
        mgr = self._get_plugin_manager_for_ui()
        if mgr is None:
            show_themed_message(self._qt_parent(), tr("common.warning"), tr("plugins.err_manager_unavailable"), "warning")
            return

        records = mgr.discover_and_load()
        self.refresh_plugins_table()
        self._notify_plugin_providers_changed()
        loaded = sum(1 for r in records if r.status == PLUGIN_STATUS_LOADED)
        msg = tr("plugins.msg_reloaded", loaded=loaded, total=len(records))
        if hasattr(self, "show_toast"):
            self.show_toast(msg)
        else:
            show_themed_message(self._qt_parent(), tr("common.info"), msg, "info")

    def open_plugins_folder_clicked(self) -> None:
        mgr = self._get_plugin_manager_for_ui()
        plugins_dir = mgr.plugins_dir if mgr is not None else os.path.join(getattr(self, "base_dir", ""), "plugins")
        if not plugins_dir:
            return
        os.makedirs(plugins_dir, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.abspath(plugins_dir)))
