from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QGuiApplication
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
)

from core.i18n import tr
from ui.dialogs.common import apply_themed_dialog_style
from ui.svg_icons import SvgIconLabel


class FbcSetupDialog(QDialog):
    """Тематическое окно проверки и загрузки движка fb2cng (fbc) с GitHub."""

    cancel_requested = pyqtSignal()

    def __init__(self, parent, initial_status="", title=None):
        super().__init__(parent)
        title = title or tr("fbc_setup.title")
        self.setWindowTitle(title)
        apply_themed_dialog_style(self, parent)
        self.setModal(True)
        self.setMinimumWidth(480)
        self._allow_close = False
        self._cancelling = False

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 20, 20, 20)
        root.setSpacing(14)

        card = QFrame()
        card.setObjectName("SectionCard")
        c_layout = QVBoxLayout(card)
        c_layout.setContentsMargins(18, 16, 18, 18)
        c_layout.setSpacing(12)

        hdr_row = QHBoxLayout()
        hdr_row.setSpacing(10)
        icon_lbl = QLabel("⬇")
        icon_lbl.setStyleSheet("font-size: 20px; font-weight: bold;")
        hdr_row.addWidget(icon_lbl)

        t_lbl = QLabel(title)
        t_lbl.setObjectName("RowTitle")
        hdr_row.addWidget(t_lbl, 1)
        c_layout.addLayout(hdr_row)

        self.lbl_status = QLabel(initial_status or tr("fbc_setup.searching"))
        self.lbl_status.setObjectName("RowDesc")
        self.lbl_status.setWordWrap(True)
        c_layout.addWidget(self.lbl_status)

        self.pb_download = QProgressBar()
        self.pb_download.setObjectName("ConversionProgressBar")
        self.pb_download.setRange(0, 0)
        self.pb_download.setFormat("%p%")
        c_layout.addWidget(self.pb_download)

        root.addWidget(card)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self.btn_cancel = QPushButton(tr("common.cancel"))
        self.btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_cancel.clicked.connect(self._on_cancel_clicked)
        btn_row.addWidget(self.btn_cancel)
        root.addLayout(btn_row)

    def _on_cancel_clicked(self):
        if self._cancelling or self._allow_close:
            return
        self._cancelling = True
        self.btn_cancel.setEnabled(False)
        self.lbl_status.setText(tr("fbc_setup.cancelling"))
        self.cancel_requested.emit()

    def set_status_text(self, text, indeterminate=False):
        if self._allow_close:
            return
        if not self._cancelling and text:
            self.lbl_status.setText(text)
        if indeterminate and self.pb_download.maximum() != 0:
            self.pb_download.setRange(0, 0)

    def update_download_progress(self, downloaded, total, asset_name):
        if self._allow_close or self._cancelling:
            return
        if total and total > 0:
            pct = int(min(100, max(0, (downloaded * 100) // total)))
            if self.pb_download.maximum() != 100:
                self.pb_download.setRange(0, 100)
            self.pb_download.setValue(pct)
            dl_mb = downloaded / (1024 * 1024)
            tot_mb = total / (1024 * 1024)
            self.lbl_status.setText(
                tr("fbc_setup.progress", name=asset_name, dl=f"{dl_mb:.1f}", total=f"{tot_mb:.1f}")
            )
        else:
            if self.pb_download.maximum() != 0:
                self.pb_download.setRange(0, 0)
            if asset_name:
                self.lbl_status.setText(tr("fbc_setup.downloading_generic", name=asset_name))

    def finish_and_close(self):
        if self._allow_close:
            return
        self._allow_close = True
        self.accept()

    def reject(self):
        if self._allow_close:
            super().reject()
        else:
            self._on_cancel_clicked()

    def closeEvent(self, event):
        if self._allow_close:
            super().closeEvent(event)
        else:
            self._on_cancel_clicked()
            event.ignore()


class UpdateDownloadDialog(QDialog):
    """Тематическое окно загрузки, SHA-256 проверки и запуска обновления программы."""

    cancel_requested = pyqtSignal()

    def __init__(self, parent, version_str="", initial_status=""):
        super().__init__(parent)
        title = tr("about.update_dl_title")
        self.setWindowTitle(title)
        apply_themed_dialog_style(self, parent)
        self.setModal(True)
        self.setMinimumWidth(480)
        self._allow_close = False
        self._cancelling = False

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 20, 20, 20)
        root.setSpacing(14)

        card = QFrame()
        card.setObjectName("SectionCard")
        c_layout = QVBoxLayout(card)
        c_layout.setContentsMargins(18, 16, 18, 18)
        c_layout.setSpacing(12)

        hdr_row = QHBoxLayout()
        hdr_row.setSpacing(10)
        icon_lbl = QLabel("⬇")
        icon_lbl.setStyleSheet("font-size: 20px; font-weight: bold;")
        hdr_row.addWidget(icon_lbl)

        t_lbl = QLabel(title)
        t_lbl.setObjectName("RowTitle")
        hdr_row.addWidget(t_lbl, 1)
        c_layout.addLayout(hdr_row)

        self.lbl_status = QLabel(
            initial_status or tr("about.update_dl_preparing", ver=version_str)
        )
        self.lbl_status.setObjectName("RowDesc")
        self.lbl_status.setWordWrap(True)
        c_layout.addWidget(self.lbl_status)

        self.pb_download = QProgressBar()
        self.pb_download.setObjectName("ConversionProgressBar")
        self.pb_download.setRange(0, 0)
        self.pb_download.setFormat("%p%")
        c_layout.addWidget(self.pb_download)

        root.addWidget(card)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self.btn_cancel = QPushButton(tr("common.cancel"))
        self.btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_cancel.clicked.connect(self._on_cancel_clicked)
        btn_row.addWidget(self.btn_cancel)
        root.addLayout(btn_row)

    def _on_cancel_clicked(self):
        if self._cancelling or self._allow_close:
            return
        self._cancelling = True
        self.btn_cancel.setEnabled(False)
        self.lbl_status.setText(tr("about.update_dl_cancelling"))
        self.cancel_requested.emit()

    def set_status_text(self, text, indeterminate=False):
        if self._allow_close:
            return
        if not self._cancelling and text:
            self.lbl_status.setText(text)
        if indeterminate:
            self.pb_download.setRange(0, 0)

    def update_download_progress(self, downloaded, total, asset_name):
        if self._allow_close or self._cancelling:
            return
        if total and total > 0:
            pct = int(min(100, max(0, (downloaded * 100) // total)))
            if self.pb_download.maximum() != 100:
                self.pb_download.setRange(0, 100)
            self.pb_download.setValue(pct)
            dl_mb = downloaded / (1024 * 1024)
            tot_mb = total / (1024 * 1024)
            self.lbl_status.setText(
                tr("about.update_dl_progress", name=asset_name, dl=f"{dl_mb:.1f}", total=f"{tot_mb:.1f}")
            )
        else:
            if self.pb_download.maximum() != 0:
                self.pb_download.setRange(0, 0)
            if asset_name:
                self.lbl_status.setText(tr("about.update_dl_downloading", name=asset_name))

    def finish_and_close(self):
        if self._allow_close:
            return
        self._allow_close = True
        self.accept()

    def reject(self):
        if self._allow_close:
            super().reject()
        else:
            self._on_cancel_clicked()

    def closeEvent(self, event):
        if self._allow_close:
            super().closeEvent(event)
        else:
            self._on_cancel_clicked()
            event.ignore()


class RebrandUpdateDialog(QDialog):
    """Безопасный диалог перехода на ребрендинговый релиз без in-place подмены бандла."""

    def __init__(
        self,
        parent,
        *,
        new_name: str,
        former_name: str,
        new_ver: str,
        cur_ver: str,
        cur_build: int,
        notice: str = "",
        changelog: str = "",
        pkg_hint: str = "",
    ):
        super().__init__(parent)
        title = tr("about.update_avail_title")
        self.setWindowTitle(title)
        apply_themed_dialog_style(self, parent)
        self.setModal(True)
        self.setMinimumWidth(520)

        clean_new = str(new_name or "").strip()
        clean_former = str(former_name or "").strip() or "FBC GUI"
        clean_ver = str(new_ver or "").strip()
        clean_notice = str(notice or "").strip() or tr(
            "about.rebrand_notice_fallback",
            former_name=clean_former,
            new_name=clean_new or clean_former,
        )
        clean_changelog = str(changelog or "").strip()
        clean_hint = str(pkg_hint or "").strip()

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 20, 20, 18)
        root.setSpacing(14)

        card = QFrame()
        card.setObjectName("SectionCard")
        c_layout = QVBoxLayout(card)
        c_layout.setContentsMargins(18, 16, 18, 16)
        c_layout.setSpacing(12)

        top_row = QHBoxLayout()
        top_row.setSpacing(14)
        icon_lbl = SvgIconLabel("sparkles", icon_size=24)
        icon_lbl.setProperty("status", "info")
        top_row.addWidget(icon_lbl, 0, Qt.AlignmentFlag.AlignTop)

        hdr_box = QVBoxLayout()
        hdr_box.setSpacing(4)
        if clean_new and clean_new.casefold() != clean_former.casefold():
            heading_text = tr(
                "about.rebrand_heading",
                new_name=clean_new,
                ver=clean_ver,
                former_name=clean_former,
            )
        else:
            heading_text = f"{clean_former} {clean_ver}".strip()
        self.lbl_heading = QLabel(heading_text)
        self.lbl_heading.setObjectName("RowTitle")
        self.lbl_heading.setWordWrap(True)
        hdr_box.addWidget(self.lbl_heading)

        self.lbl_current_ver = QLabel(
            tr(
                "about.rebrand_version_line",
                cur_app=clean_former,
                cur_ver=cur_ver,
                cur_build=cur_build,
            )
        )
        self.lbl_current_ver.setObjectName("RowDesc")
        self.lbl_current_ver.setWordWrap(True)
        hdr_box.addWidget(self.lbl_current_ver)

        top_row.addLayout(hdr_box, 1)
        c_layout.addLayout(top_row)

        notice_frame = QFrame()
        notice_frame.setObjectName("RebrandNoticeCard")
        notice_frame.setFrameShape(QFrame.Shape.StyledPanel)
        n_layout = QVBoxLayout(notice_frame)
        n_layout.setContentsMargins(12, 10, 12, 10)
        n_layout.setSpacing(6)

        self.lbl_notice = QLabel(clean_notice)
        self.lbl_notice.setObjectName("RowDesc")
        self.lbl_notice.setWordWrap(True)
        self.lbl_notice.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        n_layout.addWidget(self.lbl_notice)
        c_layout.addWidget(notice_frame)

        self.lbl_changelog = None
        if clean_changelog:
            self.lbl_changelog = QLabel(clean_changelog)
            self.lbl_changelog.setObjectName("RowDesc")
            self.lbl_changelog.setWordWrap(True)
            self.lbl_changelog.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            c_layout.addWidget(self.lbl_changelog)

        self.hint_edit = None
        self.btn_copy_hint = None
        if clean_hint:
            hint_lbl = QLabel(tr("about.rebrand_pkg_hint_label"))
            hint_lbl.setObjectName("RowDesc")
            c_layout.addWidget(hint_lbl)

            hint_row = QHBoxLayout()
            hint_row.setSpacing(8)
            self.hint_edit = QLineEdit(clean_hint)
            self.hint_edit.setReadOnly(True)
            self.hint_edit.setStyleSheet("font-family: Menlo, Consolas, monospace;")
            hint_row.addWidget(self.hint_edit, 1)

            self.btn_copy_hint = QPushButton(tr("about.rebrand_btn_copy_cmd"))
            self.btn_copy_hint.setCursor(Qt.CursorShape.PointingHandCursor)
            self.btn_copy_hint.clicked.connect(self._copy_pkg_hint)
            hint_row.addWidget(self.btn_copy_hint)
            c_layout.addLayout(hint_row)

        root.addWidget(card)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self.btn_later = QPushButton(tr("about.btn_later"))
        self.btn_later.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_later.clicked.connect(self.reject)
        btn_row.addWidget(self.btn_later)

        dl_label = (
            tr("about.rebrand_btn_download", new_name=clean_new)
            if clean_new
            else tr("about.btn_download_update")
        )
        self.btn_download = QPushButton(dl_label)
        self.btn_download.setObjectName("AccentButton")
        self.btn_download.setProperty("variant", "primary")
        self.btn_download.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_download.setDefault(True)
        self.btn_download.clicked.connect(self.accept)
        btn_row.addWidget(self.btn_download)
        root.addLayout(btn_row)

    def _copy_pkg_hint(self):
        if self.hint_edit is None:
            return
        cb = QGuiApplication.clipboard()
        if cb is not None:
            cb.setText(self.hint_edit.text())
        if self.btn_copy_hint is not None:
            self.btn_copy_hint.setText(tr("about.rebrand_btn_copied"))


def show_rebrand_update_dialog(
    parent,
    *,
    new_name: str,
    former_name: str,
    new_ver: str,
    cur_ver: str,
    cur_build: int,
    notice: str = "",
    changelog: str = "",
    pkg_hint: str = "",
) -> bool:
    """Показывает диалог ребрендингового обновления и возвращает True, если пользователь нажал «Скачать»."""
    dlg = RebrandUpdateDialog(
        parent,
        new_name=new_name,
        former_name=former_name,
        new_ver=new_ver,
        cur_ver=cur_ver,
        cur_build=cur_build,
        notice=notice,
        changelog=changelog,
        pkg_hint=pkg_hint,
    )
    try:
        return dlg.exec() == QDialog.DialogCode.Accepted
    finally:
        dlg.deleteLater()


class FbcVersionMismatchDialog(QDialog):
    """Диалог несоответствия версии найденного движка fb2cng целевой версии Versto."""

    def __init__(
        self,
        parent,
        *,
        detected_ver: str,
        target_ver: str,
        version_status: str = "",
        source_scope: str = "",
        binary_path: str = "",
    ):
        super().__init__(parent)
        title = tr("fbc_setup.mismatch_title")
        self.setWindowTitle(title)
        apply_themed_dialog_style(self, parent)
        self.setModal(True)
        self.setMinimumWidth(520)
        self.choice = "keep"

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 20, 20, 18)
        root.setSpacing(14)

        card = QFrame()
        card.setObjectName("SectionCard")
        c_layout = QVBoxLayout(card)
        c_layout.setContentsMargins(18, 16, 18, 16)
        c_layout.setSpacing(12)

        top_row = QHBoxLayout()
        top_row.setSpacing(14)
        icon_lbl = SvgIconLabel("warning", icon_size=24)
        icon_lbl.setProperty("status", "warning")
        top_row.addWidget(icon_lbl, 0, Qt.AlignmentFlag.AlignTop)

        body_col = QVBoxLayout()
        body_col.setSpacing(6)
        lbl_title = QLabel(title)
        lbl_title.setObjectName("RowTitle")
        lbl_title.setWordWrap(True)
        body_col.addWidget(lbl_title)

        desc_key = (
            "fbc_setup.mismatch_upgrade_desc"
            if version_status == "older_compatible"
            else "fbc_setup.mismatch_downgrade_desc"
        )
        lbl_desc = QLabel(tr(desc_key, detected=detected_ver, target=target_ver))
        lbl_desc.setObjectName("RowDesc")
        lbl_desc.setWordWrap(True)
        body_col.addWidget(lbl_desc)

        if source_scope == "system":
            lbl_sys = QLabel(tr("fbc_setup.mismatch_system_note", target=target_ver))
            lbl_sys.setObjectName("RowDesc")
            lbl_sys.setWordWrap(True)
            body_col.addWidget(lbl_sys)

        if binary_path:
            lbl_path = QLabel(str(binary_path))
            lbl_path.setObjectName("RowDesc")
            lbl_path.setProperty("mono", True)
            lbl_path.setWordWrap(True)
            lbl_path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            body_col.addWidget(lbl_path)

        top_row.addLayout(body_col, 1)
        c_layout.addLayout(top_row)

        self.chk_dont_remind = QCheckBox(tr("fbc_setup.mismatch_dont_remind"))
        self.chk_dont_remind.setCursor(Qt.CursorShape.PointingHandCursor)
        c_layout.addWidget(self.chk_dont_remind)

        root.addWidget(card)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self.btn_keep = QPushButton(tr("fbc_setup.mismatch_btn_keep", detected=detected_ver))
        self.btn_keep.setObjectName("SecondaryButton")
        self.btn_keep.setProperty("variant", "secondary")
        self.btn_keep.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_keep.clicked.connect(self._on_keep)
        btn_row.addWidget(self.btn_keep)

        self.btn_install = QPushButton(tr("fbc_setup.mismatch_btn_install", target=target_ver))
        self.btn_install.setObjectName("AccentButton")
        self.btn_install.setProperty("variant", "primary")
        self.btn_install.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_install.setDefault(True)
        self.btn_install.clicked.connect(self._on_install)
        btn_row.addWidget(self.btn_install)
        root.addLayout(btn_row)

    def _on_install(self):
        self.choice = "install"
        self.accept()

    def _on_keep(self):
        self.choice = "keep"
        self.reject()


def show_fbc_version_mismatch_dialog(
    parent,
    *,
    detected_ver: str,
    target_ver: str,
    version_status: str = "",
    source_scope: str = "",
    binary_path: str = "",
) -> tuple[str, bool]:
    """Показывает диалог несоответствия версии fb2cng и возвращает (action, dont_remind)."""
    dlg = FbcVersionMismatchDialog(
        parent,
        detected_ver=detected_ver,
        target_ver=target_ver,
        version_status=version_status,
        source_scope=source_scope,
        binary_path=binary_path,
    )
    try:
        dlg.exec()
        return dlg.choice, bool(dlg.chk_dont_remind.isChecked())
    finally:
        dlg.deleteLater()


class FbcPinnedMissingDialog(QDialog):
    """Диалог жёсткой остановки при HTTP 404 для закреплённого релиза fb2cng с ручным выбором файла."""

    def __init__(self, parent, *, target_ver: str, error_detail: str = ""):
        super().__init__(parent)
        title = tr("fbc_setup.pinned_missing_title")
        self.setWindowTitle(title)
        apply_themed_dialog_style(self, parent)
        self.setModal(True)
        self.setMinimumWidth(520)
        self.choice = "later"

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 20, 20, 18)
        root.setSpacing(14)

        card = QFrame()
        card.setObjectName("SectionCard")
        c_layout = QVBoxLayout(card)
        c_layout.setContentsMargins(18, 16, 18, 16)
        c_layout.setSpacing(12)

        top_row = QHBoxLayout()
        top_row.setSpacing(14)
        icon_lbl = SvgIconLabel("warning", icon_size=24)
        icon_lbl.setProperty("status", "error")
        top_row.addWidget(icon_lbl, 0, Qt.AlignmentFlag.AlignTop)

        body_col = QVBoxLayout()
        body_col.setSpacing(6)
        lbl_title = QLabel(title)
        lbl_title.setObjectName("RowTitle")
        lbl_title.setWordWrap(True)
        body_col.addWidget(lbl_title)

        lbl_desc = QLabel(tr("fbc_setup.pinned_missing_desc", target=target_ver))
        lbl_desc.setObjectName("RowDesc")
        lbl_desc.setWordWrap(True)
        body_col.addWidget(lbl_desc)

        if error_detail:
            lbl_err = QLabel(str(error_detail))
            lbl_err.setObjectName("RowDesc")
            lbl_err.setProperty("mono", True)
            lbl_err.setWordWrap(True)
            lbl_err.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            body_col.addWidget(lbl_err)

        top_row.addLayout(body_col, 1)
        c_layout.addLayout(top_row)
        root.addWidget(card)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self.btn_later = QPushButton(tr("fbc_setup.btn_skip"))
        self.btn_later.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_later.clicked.connect(self._on_later)
        btn_row.addWidget(self.btn_later)

        self.btn_retry = QPushButton(tr("fbc_setup.btn_retry"))
        self.btn_retry.setObjectName("SecondaryButton")
        self.btn_retry.setProperty("variant", "secondary")
        self.btn_retry.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_retry.clicked.connect(self._on_retry)
        btn_row.addWidget(self.btn_retry)

        self.btn_browse = QPushButton(tr("fbc_setup.btn_choose_file"))
        self.btn_browse.setObjectName("AccentButton")
        self.btn_browse.setProperty("variant", "primary")
        self.btn_browse.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_browse.setDefault(True)
        self.btn_browse.clicked.connect(self._on_browse)
        btn_row.addWidget(self.btn_browse)
        root.addLayout(btn_row)

    def _on_browse(self):
        self.choice = "browse"
        self.accept()

    def _on_retry(self):
        self.choice = "retry"
        self.accept()

    def _on_later(self):
        self.choice = "later"
        self.reject()


def show_fbc_pinned_missing_dialog(parent, *, target_ver: str, error_detail: str = "") -> str:
    """Показывает диалог HTTP 404 для закреплённого релиза fb2cng и возвращает 'browse' | 'retry' | 'later'."""
    dlg = FbcPinnedMissingDialog(parent, target_ver=target_ver, error_detail=error_detail)
    try:
        dlg.exec()
        return dlg.choice
    finally:
        dlg.deleteLater()

