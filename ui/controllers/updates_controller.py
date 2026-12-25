from __future__ import annotations

import os
import sys
import time
import webbrowser
from typing import Any

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication, QDialog, QFileDialog

from core.fb2cng_manager import (  # noqa: F401
    FBC_TARGET_VERSION,
    register_user_selected_fbc,
)
from core.i18n import LOCALE, tr
from core.logger import get_logger
from core.updater import (
    DEFAULT_MANIFEST_URL,
    DEFAULT_RELEASES_URL,
    UPDATE_CHECK_INTERVAL_SEC,
    is_safe_http_url,
)
from core.workers import (
    FbcEnsureWorker,
    UpdateCheckWorker,
    UpdateDownloadWorker,
)
from ui.app_runtime import AppContext, ContextAwareController
from ui.dialogs import (
    FbcSetupDialog,
    FirstRunWizardDialog,
    UpdateDownloadDialog,
    show_fbc_pinned_missing_dialog,
    show_fbc_version_mismatch_dialog,
    show_rebrand_update_dialog,
    show_themed_message,
    show_update_dialog,
)
from ui.pages.refs import AboutPageRefs

logger = get_logger("app")


class UpdatesController(ContextAwareController):
    """Контроллер проверки/установки fb2cng и автообновлений Versto (композиция через AppContext)."""

    _HOST_SYNC_ATTRS = frozenset(
        {
            "_closing",
            "_wizard_open",
            "_pending_first_run_wizard",
            "_fbc_worker",
            "_fbc_setup_dlg",
            "_fbc_ready_callback",
            "_warned_unverified_fbc",
            "_update_worker",
            "_update_dl_worker",
            "_update_dl_dlg",
            "fbc_cmd",
            "fbc_version",
        }
    )

    def __init__(self, ctx: AppContext | None = None, *args, **kwargs):
        super().__init__(ctx, *args, **kwargs)
        if ctx is not None and ctx.host is None:
            self._closing: bool = False
            self._wizard_open: bool = False
            self._pending_first_run_wizard: bool = False
            self._fbc_worker: Any = None
            self._fbc_setup_dlg: Any = None
            self._fbc_ready_callback: Any = None
            self._warned_unverified_fbc: bool = False
            self._update_worker: Any = None
            self._update_dl_worker: Any = None
            self._update_dl_dlg: Any = None
            self.fbc_cmd: str = ctx.runtime.fbc_cmd
            self.fbc_version: str = ctx.runtime.fbc_detected_version or ctx.third_party_version

    def _notify_message(self, title: str, text: str, kind: str = "info"):
        ctx = self.__dict__.get("_ctx")
        if ctx is not None and ctx.dialog_service is not None and hasattr(ctx.dialog_service, "show_message"):
            return ctx.dialog_service.show_message(self._qt_parent(), title, text, kind)
        return show_themed_message(self._qt_parent(), title, text, kind)

    def _ask_update_dialog(self, title: str, msg: str, ok_label: str, cancel_label: str):
        ctx = self.__dict__.get("_ctx")
        if ctx is not None and ctx.dialog_service is not None and hasattr(ctx.dialog_service, "show_update_dialog"):
            return ctx.dialog_service.show_update_dialog(self._qt_parent(), title, msg, ok_label, cancel_label)
        return show_update_dialog(self._qt_parent(), title, msg, ok_label, cancel_label)

    def _ask_rebrand_dialog(self, **kwargs):
        ctx = self.__dict__.get("_ctx")
        if ctx is not None and ctx.dialog_service is not None and hasattr(ctx.dialog_service, "show_rebrand_update_dialog"):
            return ctx.dialog_service.show_rebrand_update_dialog(self._qt_parent(), **kwargs)
        return show_rebrand_update_dialog(self._qt_parent(), **kwargs)

    def _ask_fbc_mismatch_dialog(self, **kwargs):
        ctx = self.__dict__.get("_ctx")
        if ctx is not None and ctx.dialog_service is not None and hasattr(ctx.dialog_service, "show_fbc_version_mismatch_dialog"):
            return ctx.dialog_service.show_fbc_version_mismatch_dialog(self._qt_parent(), **kwargs)
        return show_fbc_version_mismatch_dialog(self._qt_parent(), **kwargs)

    def _ask_fbc_pinned_missing_dialog(self, **kwargs):
        ctx = self.__dict__.get("_ctx")
        if ctx is not None and ctx.dialog_service is not None and hasattr(ctx.dialog_service, "show_fbc_pinned_missing_dialog"):
            return ctx.dialog_service.show_fbc_pinned_missing_dialog(self._qt_parent(), **kwargs)
        return show_fbc_pinned_missing_dialog(self._qt_parent(), **kwargs)

    def _about_view(self) -> AboutPageRefs | None:
        return self.views.about

    def _update_fbc_ui_status(self, *, version: str | None = None, mismatch: bool | None = None, path: str | None = None):
        ver = str(version or getattr(self, "fbc_version", "") or FBC_TARGET_VERSION)
        is_mismatch = bool(mismatch) if mismatch is not None else (ver != FBC_TARGET_VERSION)
        about_view = self._about_view()
        if about_view is None:
            return
        try:
            if is_mismatch:
                text = tr("about.third_party_ver_mismatch", ver=ver, target=FBC_TARGET_VERSION)
            else:
                text = tr("about.third_party_ver", ver=ver)
            about_view.lbl_third_party_ver.setText(f"<b>{text}</b>")
            if path:
                about_view.lbl_third_party_ver.setToolTip(str(path))
        except RuntimeError:
            pass
        try:
            about_view.btn_manage_fbc.setVisible(is_mismatch)
        except RuntimeError:
            pass

    def _should_show_first_run_wizard(self) -> bool:
        raw = self.app_settings.get("onboarding_completed", "false")
        if isinstance(raw, bool):
            return not raw
        return str(raw).strip().lower() != "true"

    def open_first_run_wizard(self, *, is_first_run=False):
        """Открывает 3-шаговый мастер настройки (при первом запуске или вручную из Настроек / Справки)."""
        if getattr(self, "_closing", False) or getattr(self, "_wizard_open", False):
            return False
        self._wizard_open = True
        self._pending_first_run_wizard = False

        update_timer = getattr(self, "_startup_update_timer", None)
        restart_update_timer = False
        if update_timer is not None and update_timer.isActive():
            update_timer.stop()
            restart_update_timer = True

        dlg = FirstRunWizardDialog(
            self._qt_parent(),
            base_dir=self.base_dir,
            presets_dir=self.presets_dir,
            bundled_presets_dir=self.bundled_presets_dir,
            app_settings=self.app_settings,
            connected_readers=getattr(self, "_connected_readers", None),
            initial_fbc_cmd=getattr(self, "fbc_cmd", ""),
            initial_fbc_version=getattr(self, "fbc_version", ""),
            is_first_run=is_first_run,
        )
        accepted = False
        try:
            accepted = dlg.exec() == QDialog.DialogCode.Accepted
            if accepted:
                res = dlg.get_result()
                preset_name = res.get("preset_name") or ""
                profile_key = res.get("device_profile") or ""
                if preset_name and hasattr(self, "apply_preset_by_name"):
                    self.apply_preset_by_name(preset_name, show_alert=False)
                elif profile_key and hasattr(self, "on_device_profile_changed"):
                    self.on_device_profile_changed(profile_key)
                if res.get("ui_mode") and hasattr(self, "apply_ui_mode"):
                    self.apply_ui_mode(res["ui_mode"], save=False, notify_watch=False)
                if res.get("fbc_cmd"):
                    self.fbc_cmd = res["fbc_cmd"]
                if res.get("fbc_version"):
                    self.fbc_version = res["fbc_version"]
                custom_path = str(res.get("fbc_custom_path") or "").strip()
                if custom_path != str(self.app_settings.get("fbc_custom_path") or "").strip():
                    self.app_settings["fbc_custom_path"] = custom_path
                    self.app_settings["fbc_suppressed_mismatch"] = ""
                self._update_fbc_ui_status(
                    version=self.fbc_version,
                    mismatch=res.get("fbc_mismatch"),
                    path=self.fbc_cmd,
                )
                if hasattr(self, "update_header_status"):
                    self.update_header_status()
            if is_first_run or accepted:
                self.app_settings["onboarding_completed"] = "true"
                self.save_app_settings()
        finally:
            dlg.deleteLater()
            self._wizard_open = False
            if restart_update_timer and update_timer is not None and not getattr(self, "_closing", False):
                update_timer.start()
        return accepted

    def install_recommended_fbc(self, on_ready=None):
        """Устанавливает рекомендованную для текущей версии Versto сборку fb2cng."""
        if getattr(self, "_closing", False):
            return
        self.app_settings["fbc_custom_path"] = ""
        self.app_settings["fbc_suppressed_mismatch"] = ""
        self.save_app_settings()
        self._ensure_fbc_on_startup(interactive=True, on_ready=on_ready, force_download=True)

    def choose_custom_fbc_binary(self, on_ready=None) -> bool:
        """Позволяет пользователю вручную выбрать исполняемый файл fb2cng и проверяет его."""
        if getattr(self, "_closing", False):
            return False
        file_filter = "fb2cng (*.exe);;All files (*.*)" if sys.platform.startswith("win") else "All files (*)"
        chosen, _ = QFileDialog.getOpenFileName(
            self._qt_parent(),
            tr("fbc_setup.dlg_choose_binary_title"),
            os.path.dirname(self.fbc_cmd) if self.fbc_cmd else os.path.expanduser("~"),
            file_filter,
        )
        if not chosen:
            return False
        res = register_user_selected_fbc(
            chosen,
            user_data_dir=self.base_dir,
            target_version=FBC_TARGET_VERSION,
        )
        if not res.get("ok"):
            err_text = res.get("error") or res.get("reason") or "unknown error"
            self._notify_message(
                tr("common.error"),
                tr("fbc_setup.err_invalid_binary", e=err_text),
                "error",
            )
            return False
        self.fbc_cmd = res["path"]
        self.fbc_version = res.get("version") or FBC_TARGET_VERSION
        self.app_settings["fbc_custom_path"] = self.fbc_cmd
        self.app_settings["fbc_suppressed_mismatch"] = ""
        self.save_app_settings()
        self._update_fbc_ui_status(
            version=self.fbc_version,
            mismatch=bool(res.get("mismatch")),
            path=self.fbc_cmd,
        )
        if hasattr(self, "update_header_status"):
            try:
                self.update_header_status()
            except RuntimeError:
                pass
        self._notify_message(
            tr("common.done"),
            tr("fbc_setup.msg_custom_binary_ok", ver=self.fbc_version, path=self.fbc_cmd),
            "info",
        )
        if on_ready is not None:
            QTimer.singleShot(0, on_ready)
        return True

    def _ensure_fbc_on_startup(self, interactive=False, on_ready=None, *, force_download: bool = False):
        if getattr(self, "_closing", False):
            return
        if not interactive and not force_download and on_ready is None and self._should_show_first_run_wizard():
            if not self.isVisible():
                self._pending_first_run_wizard = True
                return
            self._call_host_or_self("open_first_run_wizard", is_first_run=True)
            return
        if self._fbc_worker is not None and self._fbc_worker.isRunning():
            if on_ready is not None:
                self._fbc_ready_callback = on_ready
            return

        self._fbc_ready_callback = on_ready
        self._fbc_setup_dlg = None

        if interactive:
            self._open_fbc_setup_dialog(tr("fbc_setup.searching"))

        worker = FbcEnsureWorker(
            user_data_dir=self.base_dir,
            target_version=FBC_TARGET_VERSION,
            allow_download=True,
            custom_fbc_path=str(self.app_settings.get("fbc_custom_path") or ""),
            force_download=force_download,
            parent=self._qt_parent(),
        )
        self._fbc_worker = worker
        worker.status_changed.connect(self._on_fbc_status_changed)
        worker.progress_changed.connect(self._on_fbc_progress_changed)
        worker.finished_check.connect(self._on_fbc_check_finished)
        worker.finished.connect(worker.deleteLater)
        if self._fbc_setup_dlg is not None:
            self._fbc_setup_dlg.cancel_requested.connect(self._cancel_fbc_worker)
        worker.start()

    def _cancel_fbc_worker(self):
        worker = getattr(self, "_fbc_worker", None)
        if worker is not None:
            try:
                worker.cancel()
            except RuntimeError:
                pass

    def _open_fbc_setup_dialog(self, status_text):
        if self._fbc_setup_dlg is None:
            self._fbc_setup_dlg = FbcSetupDialog(self._qt_parent(), initial_status=status_text)
            if self._fbc_worker is not None:
                self._fbc_setup_dlg.cancel_requested.connect(self._cancel_fbc_worker)
            self._fbc_setup_dlg.open()
        else:
            self._fbc_setup_dlg.set_status_text(status_text)

    def _on_fbc_status_changed(self, status_code):
        if getattr(self, "_closing", False) or self._fbc_worker is None:
            return
        if status_code == "searching":
            if self._fbc_setup_dlg is not None:
                self._fbc_setup_dlg.set_status_text(tr("fbc_setup.searching"))
        elif status_code == "verifying":
            if self._fbc_setup_dlg is not None:
                self._fbc_setup_dlg.set_status_text(tr("fbc_setup.verifying"))
        elif status_code.startswith("downloading:"):
            reason = status_code.split(":", 1)[1]
            reason_key = {
                "not_found": "fbc_setup.reason_not_found",
                "incompatible_version": "fbc_setup.reason_incompatible_version",
                "hash_mismatch": "fbc_setup.reason_hash_mismatch",
                "version_switch": "fbc_setup.reason_version_switch",
                "outdated_version": "fbc_setup.reason_outdated_version",
            }.get(reason, "fbc_setup.reason_default")
            self._open_fbc_setup_dialog(tr(reason_key, ver=FBC_TARGET_VERSION))

    def _on_fbc_progress_changed(self, downloaded, total, asset_name):
        if getattr(self, "_closing", False) or self._fbc_worker is None:
            return
        if self._fbc_setup_dlg is None:
            self._open_fbc_setup_dialog(tr("fbc_setup.downloading_generic", name=asset_name))
        self._fbc_setup_dlg.update_download_progress(downloaded, total, asset_name)

    def _on_fbc_check_finished(self, result):
        self._fbc_worker = None
        if getattr(self, "_closing", False):
            return
        dlg = self._fbc_setup_dlg
        self._fbc_setup_dlg = None
        if dlg is not None:
            try:
                dlg.finish_and_close()
                dlg.deleteLater()
            except RuntimeError:
                pass

        cb = self._fbc_ready_callback
        self._fbc_ready_callback = None

        if result.get("ok") and result.get("path"):
            self.fbc_cmd = result["path"]
            if result.get("version"):
                self.fbc_version = result["version"]
            if result.get("downloaded") and str(self.app_settings.get("fbc_custom_path") or "").strip():
                self.app_settings["fbc_custom_path"] = ""
                self.app_settings["fbc_suppressed_mismatch"] = ""
                self.save_app_settings()
            is_mismatch = bool(result.get("mismatch"))
            self._update_fbc_ui_status(
                version=self.fbc_version,
                mismatch=is_mismatch,
                path=self.fbc_cmd,
            )
            if hasattr(self, "update_header_status"):
                try:
                    self.update_header_status()
                except RuntimeError:
                    pass
            if result.get("downloaded") and not cb:
                logger.info("fb2cng v%s успешно установлен в %s", self.fbc_version, self.fbc_cmd)
            if result.get("unverified") and not getattr(self, "_warned_unverified_fbc", False):
                self._warned_unverified_fbc = True
                logger.warning(
                    "Локальный fb2cng используется без проверки SHA-256 (%s): %s",
                    result.get("reason", ""),
                    result["path"],
                )
                self._notify_message(
                    tr("common.warning"),
                    tr("fbc_setup.unverified_warn", path=result["path"]),
                    "warning",
                )
            if result.get("upgrade_deferred"):
                target_ver = str(result.get("target_version") or FBC_TARGET_VERSION)
                logger.warning(
                    "Автообновление fb2cng до v%s отложено (%s); временно используется локальная v%s",
                    target_ver,
                    result.get("upgrade_error") or "offline",
                    self.fbc_version,
                )
                if hasattr(self, "show_toast"):
                    try:
                        self.show_toast(
                            tr("fbc_setup.offline_fallback_toast", detected=self.fbc_version, target=target_ver),
                            kind="warning",
                        )
                    except RuntimeError:
                        pass
            elif is_mismatch:
                target_ver = str(result.get("target_version") or FBC_TARGET_VERSION)
                pair = f"{target_ver}:{self.fbc_version}"
                if str(self.app_settings.get("fbc_suppressed_mismatch") or "").strip() != pair:
                    action, dont_remind = self._ask_fbc_mismatch_dialog(
                        detected_ver=self.fbc_version,
                        target_ver=target_ver,
                        version_status=str(result.get("version_status") or ""),
                        source_scope=str(result.get("source_scope") or ""),
                        binary_path=str(result.get("path") or ""),
                    )
                    if action == "install":
                        self.app_settings["fbc_custom_path"] = ""
                        self.app_settings["fbc_suppressed_mismatch"] = ""
                        self.save_app_settings()
                        QTimer.singleShot(
                            0,
                            lambda c=cb: self._ensure_fbc_on_startup(
                                interactive=True,
                                on_ready=c,
                                force_download=True,
                            ),
                        )
                        return
                    if action == "keep" and dont_remind:
                        self.app_settings["fbc_suppressed_mismatch"] = pair
                        self.save_app_settings()
            if cb is not None:
                QTimer.singleShot(0, cb)
            return

        if result.get("cancelled"):
            return

        if result.get("pinned_release_missing"):
            action = self._ask_fbc_pinned_missing_dialog(
                target_ver=str(result.get("target_version") or FBC_TARGET_VERSION),
                error_detail=str(result.get("error") or ""),
            )
            if action == "browse":
                self.choose_custom_fbc_binary(on_ready=cb)
            elif action == "retry":
                force_dl = bool(result.get("force_download"))
                QTimer.singleShot(
                    0,
                    lambda c=cb, fd=force_dl: self._ensure_fbc_on_startup(
                        interactive=True,
                        on_ready=c,
                        force_download=fd,
                    ),
                )
            return

        err_text = result.get("error") or result.get("reason") or "unknown error"
        retry = self._ask_update_dialog(
            tr("fbc_setup.err_title"),
            tr("fbc_setup.err_msg", e=err_text),
            tr("fbc_setup.btn_retry"),
            tr("fbc_setup.btn_skip"),
        )
        if retry:
            QTimer.singleShot(0, lambda c=cb: self._ensure_fbc_on_startup(interactive=True, on_ready=c))

    def _schedule_startup_update_check(self):
        if getattr(self, "_closing", False):
            return
        last_check = float(self.app_settings.get("last_update_check", 0) or 0)
        if time.time() - last_check >= UPDATE_CHECK_INTERVAL_SEC:
            self._call_host_or_self("check_for_updates", manual=False)

    def check_for_updates(self, manual=False):
        if getattr(self, "_closing", False):
            return
        if self._update_worker is not None and self._update_worker.isRunning():
            return
        if self._update_dl_worker is not None and self._update_dl_worker.isRunning():
            return
        about_view = self._about_view()
        if manual and about_view is not None:
            try:
                about_view.btn_check_updates.setEnabled(False)
                about_view.btn_check_updates.setText(tr("about.updates_checking"))
            except RuntimeError:
                pass

        worker = UpdateCheckWorker(
            self.app_version,
            self.build_number,
            manifest_url=DEFAULT_MANIFEST_URL,
            manual=manual,
            lang=LOCALE.lang_code,
            fallback_url=DEFAULT_RELEASES_URL,
            parent=self._qt_parent(),
        )
        self._update_worker = worker
        worker.checked.connect(self._on_update_check_finished)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _on_update_check_finished(self, result, manual):
        self._update_worker = None
        if getattr(self, "_closing", False):
            return
        about_view = self._about_view()
        if about_view is not None:
            try:
                about_view.btn_check_updates.setEnabled(True)
                about_view.btn_check_updates.setText(tr("about.btn_check_updates"))
            except RuntimeError:
                pass

        if not result.get("error"):
            self.app_settings["last_update_check"] = int(time.time())
            self.save_app_settings()

        if result.get("error"):
            if manual:
                self._notify_message(tr("common.error"), tr("about.updates_err", e=result["error"]), "error")
            return

        if result.get("has_update"):
            changelog = result.get("changelog") or ""
            is_rebrand_handoff = bool(result.get("is_rebrand") or result.get("disable_inplace_update"))
            if is_rebrand_handoff:
                new_name = str(result.get("product_name") or "").strip()
                former_name = str(result.get("former_name") or self.app_name).strip()
                if sys.platform == "darwin":
                    pkg_hint = str(result.get("homebrew_hint") or "").strip()
                elif sys.platform.startswith("win"):
                    pkg_hint = str(result.get("winget_hint") or "").strip()
                else:
                    pkg_hint = ""
                if self._ask_rebrand_dialog(
                    new_name=new_name,
                    former_name=former_name,
                    new_ver=str(result.get("version") or ""),
                    cur_ver=str(self.app_version),
                    cur_build=int(self.build_number),
                    notice=str(result.get("rebrand_notice") or ""),
                    changelog=changelog,
                    pkg_hint=pkg_hint,
                ):
                    dl_url = (
                        result.get("download_url")
                        or result.get("release_page_url")
                        or DEFAULT_RELEASES_URL
                    )
                    if not is_safe_http_url(dl_url, allow_relative=False, require_https=True):
                        logger.warning("Отклонён небезопасный URL обновления: %s", dl_url)
                        dl_url = DEFAULT_RELEASES_URL
                    webbrowser.open(dl_url)
                return

            notes = f"\n\n{changelog}" if changelog else ""
            msg = tr(
                "about.update_avail_msg",
                app=self.app_name,
                ver=result.get("version"),
                build=result.get("build"),
                cur_ver=self.app_version,
                cur_build=self.build_number,
                notes=notes,
            )
            can_in_app = bool(result.get("sha256") and is_safe_http_url(result.get("download_url"), allow_relative=False, require_https=True))
            if can_in_app:
                action_label = tr("about.btn_open_dmg_update") if sys.platform == "darwin" else tr("about.btn_install_update")
            else:
                action_label = tr("about.btn_download_update")

            if self._ask_update_dialog(
                tr("about.update_avail_title"),
                msg,
                action_label,
                tr("about.btn_later"),
            ):
                if can_in_app:
                    self._start_update_download(result)
                else:
                    dl_url = result.get("download_url") or DEFAULT_RELEASES_URL
                    if not is_safe_http_url(dl_url, allow_relative=False, require_https=True):
                        logger.warning("Отклонён небезопасный URL обновления: %s", dl_url)
                        dl_url = DEFAULT_RELEASES_URL
                    webbrowser.open(dl_url)
        elif manual:
            self._notify_message(
                tr("common.info"),
                tr("about.updates_none", ver=self.app_version, build=self.build_number),
                "info",
            )

    def _start_update_download(self, update_info):
        if getattr(self, "_closing", False):
            return
        if self._update_dl_worker is not None and self._update_dl_worker.isRunning():
            return
        ver = update_info.get("version") or ""
        build = int(update_info.get("build") or 0)
        ver_display = f"{ver}.{build}" if (ver == self.app_version and build > 0) else ver
        self._update_dl_dlg = UpdateDownloadDialog(
            self._qt_parent(),
            version_str=ver_display,
            initial_status=tr("about.update_dl_preparing", ver=ver_display),
        )
        worker = UpdateDownloadWorker(
            download_url=update_info["download_url"],
            expected_sha256=update_info["sha256"],
            filename=update_info.get("filename", ""),
            kind=update_info.get("kind", "auto"),
            app_version=self.app_version,
            parent=self._qt_parent(),
        )
        self._update_dl_worker = worker
        self._update_dl_dlg.cancel_requested.connect(self._cancel_update_dl_worker)
        worker.status_changed.connect(self._on_update_dl_status)
        worker.progress_changed.connect(self._on_update_dl_progress)
        worker.finished_download.connect(self._on_update_dl_finished)
        worker.finished.connect(worker.deleteLater)
        self._update_dl_dlg.open()
        worker.start()

    def _cancel_update_dl_worker(self):
        worker = getattr(self, "_update_dl_worker", None)
        if worker is not None:
            try:
                worker.cancel()
            except RuntimeError:
                pass

    def _on_update_dl_status(self, status_code):
        if getattr(self, "_closing", False) or self._update_dl_worker is None:
            return
        dlg = getattr(self, "_update_dl_dlg", None)
        if dlg is None:
            return
        if status_code == "verifying":
            dlg.set_status_text(tr("about.update_dl_verifying"), indeterminate=True)
        elif status_code == "installing":
            dlg.set_status_text(tr("about.update_dl_installing"), indeterminate=True)

    def _on_update_dl_progress(self, downloaded, total, asset_name):
        if getattr(self, "_closing", False) or self._update_dl_worker is None:
            return
        dlg = getattr(self, "_update_dl_dlg", None)
        if dlg is not None:
            dlg.update_download_progress(downloaded, total, asset_name)

    def _on_update_dl_finished(self, result):
        self._update_dl_worker = None
        if getattr(self, "_closing", False):
            return
        dlg = self._update_dl_dlg
        self._update_dl_dlg = None
        if dlg is not None:
            try:
                dlg.finish_and_close()
                dlg.deleteLater()
            except RuntimeError:
                pass

        if result.get("cancelled"):
            return

        if not result.get("ok"):
            err_key = "about.update_sha256_err" if result.get("hash_mismatch") else "about.update_dl_err"
            self._notify_message(tr("common.error"), tr(err_key, e=result.get("error", "")), "error")
            return

        if result.get("should_quit"):
            if hasattr(self, "quit_application"):
                QTimer.singleShot(150, self.quit_application)
            else:
                app_inst = QApplication.instance()
                if app_inst is not None:
                    QTimer.singleShot(150, app_inst.quit)
        elif result.get("action") == "dmg_mounted":
            name = os.path.basename(result.get("path", "")) or f"{self.app_name}.dmg"
            self._notify_message(
                tr("common.done"),
                tr("about.update_dmg_opened", name=name, app=self.app_name),
                "info",
            )
