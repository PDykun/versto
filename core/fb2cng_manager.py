import shutil
import subprocess
import threading
import urllib.request

from core import fb2cng_github as _fb2cng_github
from core import fb2cng_local as _fb2cng_local
from core.fb2cng_github import (
    FBC_GITHUB_REPO,
    FBC_HTTP_USER_AGENT,
    FBC_RELEASES_API,
    MAX_ARCHIVE_BIN_BYTES,
    MAX_HTTP_META_BYTES,
    _copy_stream_limited,
    _extract_fbc_from_archive,
    parse_checksums_text,
    select_release_asset,
)
from core.fb2cng_local import (
    _FBC_VERSION_RE,
    FBC_MAX_MAJOR,
    FBC_MIN_VERSION,
    FBC_TARGET_VERSION,
    FBC_VERIFIED_CACHE_FILE,
    KNOWN_FBC_HASHES,
    FbcDownloadCancelledError,
    FbcPinnedReleaseMissingError,
    _load_verified_cache,
    _match_trusted_binary_hash,
    _matches_verified_cache,
    _save_verified_cache,
    classify_fbc_version,
    compute_file_hashes,
    find_local_fbc_candidates,
    get_fbc_binary_name,
    get_fbc_source_scope,
    is_compatible_fbc_version,
    normalize_platform_arch,
    parse_fbc_version_output,
)
from core.logger import get_logger
from core.updater import DEFAULT_ALLOWED_UPDATE_HOSTS

try:
    from PyQt6.QtCore import QThread, pyqtSignal
    HAS_PYQT = True
except ImportError:
    QThread = object
    pyqtSignal = None
    HAS_PYQT = False

logger = get_logger("fb2cng_manager")


def _http_get_bytes(
    url,
    timeout=10,
    headers=None,
    max_bytes=MAX_HTTP_META_BYTES,
    allowed_hosts=None,
    allow_untrusted_hosts=False,
):
    eff_hosts = allowed_hosts
    if not allow_untrusted_hosts and eff_hosts is None:
        eff_hosts = DEFAULT_ALLOWED_UPDATE_HOSTS
    return _fb2cng_github._http_get_bytes(
        url,
        timeout=timeout,
        headers=headers,
        max_bytes=max_bytes,
        allowed_hosts=eff_hosts,
        allow_untrusted_hosts=allow_untrusted_hosts,
    )


def fetch_github_release(version=FBC_TARGET_VERSION, timeout=10):
    """Загружает метаданные релиза fb2cng из GitHub Releases API."""
    return _fb2cng_github.fetch_github_release(
        version=version,
        timeout=timeout,
        allowed_hosts=DEFAULT_ALLOWED_UPDATE_HOSTS,
    )


def fetch_release_checksums(release_data, timeout=10):
    """Собирает контрольные суммы из поля digest GitHub API и файлов checksums/*.md5/*.sha256 в релизе."""
    return _fb2cng_github.fetch_release_checksums(
        release_data,
        timeout=timeout,
        allowed_hosts=DEFAULT_ALLOWED_UPDATE_HOSTS,
    )


def inspect_fbc_binary(filepath, timeout=5, *, user_data_dir=None, require_trusted_hash=True):
    """Идентифицирует локальный файл fbc: проверяет SHA-256 по доверенным хэшам ДО запуска `--version`."""
    return _fb2cng_local.inspect_fbc_binary(
        filepath,
        timeout=timeout,
        user_data_dir=user_data_dir,
        require_trusted_hash=require_trusted_hash,
        normalize_platform_fn=normalize_platform_arch,
    )


def verify_binary_against_github(info, user_data_dir=None, check_github=True, timeout=8):
    """Проверяет подлинность найденного fbc по эталонным MD5/SHA256, локальному кэшу и GitHub-релизу."""
    return _fb2cng_github.verify_binary_against_github(
        info,
        user_data_dir=user_data_dir,
        check_github=check_github,
        timeout=timeout,
        normalize_platform_fn=normalize_platform_arch,
        fetch_release_fn=fetch_github_release,
        fetch_checksums_fn=fetch_release_checksums,
    )


def download_and_install_fbc(
    user_data_dir,
    target_version=FBC_TARGET_VERSION,
    progress_callback=None,
    cancel_event=None,
    timeout=30,
):
    """Скачивает нужную версию fb2cng с GitHub, проверяет хэши и устанавливает в user_data_dir."""
    return _fb2cng_github.download_and_install_fbc(
        user_data_dir=user_data_dir,
        target_version=target_version,
        progress_callback=progress_callback,
        cancel_event=cancel_event,
        timeout=timeout,
        allowed_hosts=DEFAULT_ALLOWED_UPDATE_HOSTS,
        max_archive_bytes=MAX_ARCHIVE_BIN_BYTES,
        normalize_platform_fn=normalize_platform_arch,
        fetch_release_fn=fetch_github_release,
        fetch_checksums_fn=fetch_release_checksums,
        inspect_binary_fn=inspect_fbc_binary,
    )


def register_user_selected_fbc(filepath, user_data_dir, target_version=FBC_TARGET_VERSION):
    """Проверяет выбранный пользователем файл fbc и сохраняет его хэш в локальный кэш доверенных."""
    info = inspect_fbc_binary(filepath, user_data_dir=user_data_dir, require_trusted_hash=False)
    if not info.get("is_fb2cng"):
        err_code = info.get("error") or "not_fb2cng"
        return {
            "ok": False,
            "path": filepath,
            "version": "",
            "reason": err_code,
            "error": err_code,
        }
    if not info.get("compatible"):
        return {
            "ok": False,
            "path": filepath,
            "version": info.get("version", ""),
            "reason": "incompatible_version",
            "error": "incompatible_version",
        }
    _save_verified_cache(
        user_data_dir,
        {
            "version": info["version"],
            "md5": info["md5"],
            "sha256": info["sha256"],
            "tag": f"v{info['version']}",
            "source": "user_selected",
        },
    )
    ver_status = classify_fbc_version(info["version"], target_version=target_version)
    return {
        "ok": True,
        "path": filepath,
        "version": info["version"],
        "target_version": str(target_version),
        "version_status": ver_status,
        "mismatch": ver_status != "exact_match",
        "source_scope": "custom",
        "md5": info["md5"],
        "sha256": info["sha256"],
        "source": "user_selected",
        "verified": True,
        "unverified": False,
        "downloaded": False,
        "reason": "",
        "error": "",
    }


def resolve_local_fbc(
    user_data_dir=None,
    extra_dirs=None,
    include_system_path=True,
    custom_fbc_path=None,
    target_version=FBC_TARGET_VERSION,
):
    """Быстрый оффлайн-поиск криптографически подтверждённого локального fbc без запуска недоверенных бинарников."""
    fallback_hit = None
    for cand in find_local_fbc_candidates(
        user_data_dir=user_data_dir,
        extra_dirs=extra_dirs,
        include_system_path=include_system_path,
        custom_fbc_path=custom_fbc_path,
    ):
        info = inspect_fbc_binary(cand, user_data_dir=user_data_dir, require_trusted_hash=True)
        if info.get("is_fb2cng") and info.get("compatible"):
            ver_res = verify_binary_against_github(info, user_data_dir=user_data_dir, check_github=False)
            if ver_res.get("verified"):
                ver_status = classify_fbc_version(info["version"], target_version=target_version)
                scope = get_fbc_source_scope(cand, user_data_dir=user_data_dir, custom_fbc_path=custom_fbc_path)
                hit = {
                    "path": cand,
                    "version": info["version"],
                    "target_version": str(target_version),
                    "version_status": ver_status,
                    "mismatch": ver_status != "exact_match",
                    "source_scope": scope,
                    "md5": info["md5"],
                    "sha256": info["sha256"],
                    "source": ver_res.get("source", ""),
                }
                if scope == "custom" or ver_status == "exact_match":
                    return hit
                if fallback_hit is None:
                    fallback_hit = hit
    return fallback_hit


def ensure_fbc_available(
    user_data_dir,
    target_version=FBC_TARGET_VERSION,
    allow_download=True,
    check_github=True,
    include_system_path=True,
    extra_dirs=None,
    progress_callback=None,
    status_callback=None,
    cancel_event=None,
    allow_unverified=False,
    custom_fbc_path=None,
    force_download=False,
):
    """Ищет fbc в системе, проверяет SHA-256 до запуска и сверяет с GitHub, а при отсутствии/несоответствии — скачивает."""
    last_reason = "version_switch" if force_download else "not_found"
    rejected_details = []

    if not force_download:
        if status_callback:
            status_callback("searching")

        candidates = find_local_fbc_candidates(
            user_data_dir=user_data_dir,
            extra_dirs=extra_dirs,
            include_system_path=include_system_path,
            custom_fbc_path=custom_fbc_path,
        )
        best_mismatch = None

        for cand in candidates:
            if cancel_event is not None and cancel_event.is_set():
                raise FbcDownloadCancelledError("Cancelled")
            info = inspect_fbc_binary(
                cand,
                user_data_dir=user_data_dir,
                require_trusted_hash=not allow_unverified,
            )
            if not info.get("is_fb2cng"):
                last_reason = info.get("error") or "not_fb2cng"
                rejected_details.append((cand, last_reason))
                logger.info("Пропущен кандидат %s: %s", cand, last_reason)
                continue
            if not info.get("compatible"):
                last_reason = "incompatible_version"
                rejected_details.append((cand, f"version={info.get('version')}"))
                logger.info(
                    "Несовместимая версия fbc в %s: v%s (нужна >= %s)",
                    cand, info.get("version"), FBC_MIN_VERSION,
                )
                continue

            if status_callback:
                status_callback("verifying")

            ver_res = verify_binary_against_github(info, user_data_dir=user_data_dir, check_github=check_github)
            if ver_res.get("verified") or (allow_unverified and ver_res.get("unverified")):
                is_unverified = bool(ver_res.get("unverified"))
                ver_status = classify_fbc_version(info["version"], target_version=target_version)
                scope = get_fbc_source_scope(cand, user_data_dir=user_data_dir, custom_fbc_path=custom_fbc_path)
                payload = {
                    "ok": True,
                    "path": cand,
                    "version": info["version"],
                    "target_version": str(target_version),
                    "version_status": ver_status,
                    "mismatch": ver_status != "exact_match",
                    "source_scope": scope,
                    "md5": info["md5"],
                    "sha256": info["sha256"],
                    "source": ver_res.get("source", ""),
                    "verified": bool(ver_res.get("verified")),
                    "unverified": is_unverified,
                    "downloaded": False,
                    "reason": ver_res.get("reason", ""),
                    "error": "",
                }
                if scope == "custom" or ver_status == "exact_match":
                    if is_unverified:
                        logger.warning(
                            "Обнаружен fb2cng v%s без криптографического подтверждения (%s): %s",
                            info["version"], ver_res.get("reason") or ver_res.get("source"), cand,
                        )
                    else:
                        logger.info(
                            "Обнаружен и проверен fb2cng v%s: %s (md5=%s, source=%s)",
                            info["version"], cand, info["md5"], ver_res.get("source"),
                        )
                    return payload
                if best_mismatch is None:
                    best_mismatch = payload
                continue

            last_reason = ver_res.get("reason") or "verification_failed"
            rejected_details.append((cand, last_reason))
            logger.warning("Кандидат %s не прошёл проверку (%s)", cand, last_reason)

        if best_mismatch is not None:
            logger.info(
                "Обнаружен fb2cng v%s (%s), отличается от рекомендуемой v%s: %s",
                best_mismatch["version"], best_mismatch["source_scope"], target_version, best_mismatch["path"],
            )
            return best_mismatch

    if not allow_download:
        return {
            "ok": False,
            "path": "",
            "version": "",
            "target_version": str(target_version),
            "md5": "",
            "sha256": "",
            "source": "",
            "downloaded": False,
            "reason": last_reason,
            "error": last_reason,
            "rejected": rejected_details,
        }

    if status_callback:
        status_callback(f"downloading:{last_reason}")

    try:
        res = download_and_install_fbc(
            user_data_dir=user_data_dir,
            target_version=target_version,
            progress_callback=progress_callback,
            cancel_event=cancel_event,
        )
        res["reason"] = last_reason
        return res
    except FbcDownloadCancelledError:
        return {
            "ok": False,
            "path": "",
            "version": "",
            "target_version": str(target_version),
            "md5": "",
            "sha256": "",
            "source": "",
            "downloaded": False,
            "cancelled": True,
            "reason": last_reason,
            "error": "cancelled",
        }
    except FbcPinnedReleaseMissingError as e:
        logger.warning("Закреплённый релиз fb2cng v%s не найден на GitHub (HTTP 404): %s", target_version, e)
        return {
            "ok": False,
            "path": "",
            "version": "",
            "target_version": str(target_version),
            "md5": "",
            "sha256": "",
            "source": "",
            "downloaded": False,
            "pinned_release_missing": True,
            "reason": "pinned_release_missing",
            "error": str(e),
        }
    except Exception as e:
        logger.exception("Не удалось скачать fb2cng с GitHub: %s", e)
        return {
            "ok": False,
            "path": "",
            "version": "",
            "target_version": str(target_version),
            "md5": "",
            "sha256": "",
            "source": "",
            "downloaded": False,
            "reason": last_reason,
            "error": str(e),
        }


if HAS_PYQT:
    class FbcEnsureWorker(QThread):
        """Фоновый поток проверки и (при необходимости) загрузки fb2cng с GitHub."""

        status_changed = pyqtSignal(str)
        progress_changed = pyqtSignal(int, int, str)
        finished_check = pyqtSignal(dict)

        def __init__(
            self,
            user_data_dir,
            target_version=FBC_TARGET_VERSION,
            allow_download=True,
            custom_fbc_path="",
            force_download=False,
            parent=None,
        ):
            super().__init__(parent)
            self.user_data_dir = user_data_dir
            self.target_version = target_version
            self.allow_download = allow_download
            self.custom_fbc_path = str(custom_fbc_path or "").strip()
            self.force_download = bool(force_download)
            self._cancel_event = threading.Event()

        def cancel(self):
            self._cancel_event.set()
            self.requestInterruption()

        def run(self):
            res = ensure_fbc_available(
                user_data_dir=self.user_data_dir,
                target_version=self.target_version,
                allow_download=self.allow_download,
                check_github=True,
                custom_fbc_path=self.custom_fbc_path or None,
                force_download=self.force_download,
                progress_callback=lambda dl, tot, name: self.progress_changed.emit(int(dl), int(tot), str(name)),
                status_callback=lambda st: self.status_changed.emit(str(st)),
                cancel_event=self._cancel_event,
            )
            self.finished_check.emit(res)


__all__ = [
    "DEFAULT_ALLOWED_UPDATE_HOSTS",
    "FBC_GITHUB_REPO",
    "FBC_HTTP_USER_AGENT",
    "FBC_MAX_MAJOR",
    "FBC_MIN_VERSION",
    "FBC_RELEASES_API",
    "FBC_TARGET_VERSION",
    "FBC_VERIFIED_CACHE_FILE",
    "FbcDownloadCancelledError",
    "FbcPinnedReleaseMissingError",
    "HAS_PYQT",
    "KNOWN_FBC_HASHES",
    "MAX_ARCHIVE_BIN_BYTES",
    "MAX_HTTP_META_BYTES",
    "_FBC_VERSION_RE",
    "_copy_stream_limited",
    "_extract_fbc_from_archive",
    "_http_get_bytes",
    "_load_verified_cache",
    "_match_trusted_binary_hash",
    "_matches_verified_cache",
    "_save_verified_cache",
    "classify_fbc_version",
    "compute_file_hashes",
    "download_and_install_fbc",
    "ensure_fbc_available",
    "fetch_github_release",
    "fetch_release_checksums",
    "find_local_fbc_candidates",
    "get_fbc_binary_name",
    "get_fbc_source_scope",
    "inspect_fbc_binary",
    "is_compatible_fbc_version",
    "normalize_platform_arch",
    "parse_checksums_text",
    "parse_fbc_version_output",
    "register_user_selected_fbc",
    "resolve_local_fbc",
    "select_release_asset",
    "shutil",
    "subprocess",
    "urllib",
    "verify_binary_against_github",
]
if HAS_PYQT:
    __all__.append("FbcEnsureWorker")
