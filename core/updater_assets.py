"""Парсинг версий, манифестов, выбор ассетов и SHA-256 проверки для core/updater.py.

Чистый Python-модуль без зависимостей от PyQt6.
"""

from __future__ import annotations

import hashlib
import os
import platform as py_platform
import re
import sys
import tempfile
import urllib.parse

from packaging.version import InvalidVersion, Version

from core.app_identity import APP_NAME

DEFAULT_ALLOWED_UPDATE_HOSTS = (
    "github.com",
    "api.github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "github-releases.githubusercontent.com",
)

_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_UNSAFE_WIN_BAT_CHARS = frozenset('"\r\n\x00')


def is_safe_http_url(url, allow_relative=False, require_https=False):
    """Проверяет, что URL использует безопасную схему https (или http при require_https=False)."""
    raw = str(url or "").strip()
    if not raw or any(ch in raw for ch in ("\r", "\n", "\x00")):
        return False
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme:
        allowed = ("https",) if require_https else ("http", "https")
        return parsed.scheme.lower() in allowed and bool(parsed.netloc)
    return bool(allow_relative and not raw.startswith("//"))


def is_allowed_update_host(url, allowed_hosts=DEFAULT_ALLOWED_UPDATE_HOSTS):
    """Проверяет, что хост URL обновления принадлежит доверенному списку доменов."""
    if not allowed_hosts:
        return True
    parsed = urllib.parse.urlparse(str(url or "").strip())
    host = (parsed.hostname or "").strip().lower()
    if not host:
        return False
    return any(host == h.lower() or host.endswith("." + h.lower()) for h in allowed_hosts)


def normalize_update_platform_arch(sys_platform=None, machine=None):
    """Возвращает нормализованную пару (os_name, arch), например ('macos', 'arm64') или ('windows', 'x64')."""
    plat = (sys_platform or sys.platform).lower()
    if plat.startswith("darwin") or plat.startswith("mac"):
        os_name = "macos"
    elif plat.startswith("win") or plat in ("nt", "cygwin", "msys"):
        os_name = "windows"
    else:
        os_name = "linux"

    raw_arch = (machine or py_platform.machine() or "").lower().strip()
    if raw_arch in ("arm64", "aarch64"):
        arch = "arm64"
    elif raw_arch in ("x86_64", "amd64", "x64"):
        arch = "x64"
    elif raw_arch in ("i386", "i686", "x86", "386"):
        arch = "x86"
    else:
        arch = raw_arch or "x64"
    return os_name, arch


def parse_version_tuple(ver_str):
    """Преобразует строку версии ('1.0.2') в кортеж целых чисел (1, 0, 2)."""
    parts = []
    for chunk in str(ver_str or "0").strip().lstrip("vV").split("."):
        digits = "".join(ch for ch in chunk if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts) if parts else (0,)


def _parse_semver(ver_str):
    cleaned = str(ver_str or "").strip().lstrip("vV")
    if not cleaned:
        return None
    try:
        return Version(cleaned)
    except InvalidVersion:
        return None


def parse_build_number(build_val):
    """Извлекает целочисленный номер билда из int или строки ('115', '2.11.115', 'build 115')."""
    if isinstance(build_val, bool) or build_val is None:
        return 0
    if isinstance(build_val, int):
        return max(0, build_val)
    raw = str(build_val).strip()
    if not raw:
        return 0
    try:
        return max(0, int(raw))
    except ValueError:
        nums = re.findall(r"\d+", raw)
        return int(nums[-1]) if nums else 0


def is_newer_version(remote_ver, remote_build, local_ver, local_build):
    """Возвращает True, если удалённая версия или номер билда новее локальных (через packaging.version)."""
    r_sem = _parse_semver(remote_ver)
    l_sem = _parse_semver(local_ver)

    if r_sem is not None and l_sem is not None:
        if r_sem != l_sem:
            return r_sem > l_sem
    else:
        r_ver = parse_version_tuple(remote_ver)
        l_ver = parse_version_tuple(local_ver)
        max_len = max(len(r_ver), len(l_ver))
        r_ver_padded = r_ver + (0,) * (max_len - len(r_ver))
        l_ver_padded = l_ver + (0,) * (max_len - len(l_ver))
        if r_ver_padded != l_ver_padded:
            return r_ver_padded > l_ver_padded

    return parse_build_number(remote_build) > parse_build_number(local_build)


def is_version_below(local_ver, threshold_ver):
    """Возвращает True, если local_ver строго ниже threshold_ver (через packaging.version или кортеж)."""
    thresh_raw = str(threshold_ver or "").strip()
    if not thresh_raw:
        return False
    l_sem = _parse_semver(local_ver)
    t_sem = _parse_semver(thresh_raw)
    if l_sem is not None and t_sem is not None:
        return l_sem < t_sem
    l_ver = parse_version_tuple(local_ver)
    t_ver = parse_version_tuple(thresh_raw)
    max_len = max(len(l_ver), len(t_ver))
    return (l_ver + (0,) * (max_len - len(l_ver))) < (t_ver + (0,) * (max_len - len(t_ver)))


def parse_rebrand_info(manifest, local_ver, current_app_name=APP_NAME, lang="ru"):
    """Извлекает метаданные схемы v2 и блока ребрендинга из version.json с безопасным fallback."""
    if not isinstance(manifest, dict):
        manifest = {}

    raw_sv = manifest.get("schema_version")
    if isinstance(raw_sv, int) and not isinstance(raw_sv, bool) and raw_sv >= 1:
        schema_version = raw_sv
    else:
        schema_version = 1

    product = manifest.get("product")
    if not isinstance(product, dict):
        product = {}
    migration = manifest.get("migration")
    if not isinstance(migration, dict):
        migration = {}

    product_name = str(product.get("name") or "").strip()
    former_name = str(product.get("former_name") or "").strip()
    product_slug = str(product.get("slug") or "").strip()
    renamed_in = str(product.get("renamed_in") or "").strip()

    rebrand_flag = migration.get("rebrand") is True
    show_notice_below = str(migration.get("show_notice_below") or "").strip()
    disable_inplace = migration.get("disable_inplace_update") is True
    notice_ru = str(migration.get("notice_ru") or "").strip()
    notice_en = str(migration.get("notice_en") or "").strip()
    homebrew_hint = str(migration.get("homebrew_hint") or "").strip()
    winget_hint = str(migration.get("winget_hint") or "").strip()

    cur_name = str(current_app_name or APP_NAME).strip()
    name_differs = bool(product_name and product_name.casefold() != cur_name.casefold())
    threshold = show_notice_below or renamed_in

    is_rebrand = False
    if rebrand_flag:
        is_rebrand = is_version_below(local_ver, show_notice_below) if show_notice_below else True
    elif name_differs and threshold:
        is_rebrand = is_version_below(local_ver, threshold)

    lang_low = str(lang or "ru").strip().lower()
    if lang_low.startswith("ru"):
        localized_notice = notice_ru or notice_en
    else:
        localized_notice = notice_en or notice_ru

    return {
        "schema_version": schema_version,
        "is_rebrand": is_rebrand,
        "disable_inplace_update": disable_inplace,
        "product_name": product_name,
        "former_name": former_name or (cur_name if is_rebrand else ""),
        "product_slug": product_slug,
        "renamed_in": renamed_in,
        "show_notice_below": show_notice_below,
        "rebrand_notice": localized_notice,
        "rebrand_notice_ru": notice_ru,
        "rebrand_notice_en": notice_en,
        "homebrew_hint": homebrew_hint,
        "winget_hint": winget_hint,
    }


def is_rebrand_release(manifest, local_ver, current_app_name=APP_NAME):
    """Определяет, является ли релиз в version.json ребрендинговым переходом для текущей версии."""
    return bool(parse_rebrand_info(manifest, local_ver, current_app_name=current_app_name)["is_rebrand"])


def compute_file_sha256(filepath):
    """Вычисляет SHA-256 хеш файла в нижнем регистре."""
    digest = hashlib.sha256()
    with open(filepath, "rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest().lower()


def verify_file_sha256(filepath, expected_sha256):
    """Проверяет, что SHA-256 файла совпадает с ожидаемым 64-символьным hex-хешем."""
    expected = str(expected_sha256 or "").strip().lower()
    if not _SHA256_RE.fullmatch(expected):
        return False
    actual = compute_file_sha256(filepath)
    return actual == expected


def _infer_asset_kind(filename, explicit_kind=""):
    kind = str(explicit_kind or "").strip().lower()
    if kind in ("installer", "portable", "dmg", "archive"):
        return kind
    low = str(filename or "").strip().lower()
    if low.endswith(".dmg"):
        return "dmg"
    if low.endswith(".exe"):
        if "setup" in low or "installer" in low:
            return "installer"
        return "portable"
    return "archive"


def _candidate_asset_keys(sys_platform=None, machine=None):
    os_name, arch = normalize_update_platform_arch(sys_platform=sys_platform, machine=machine)
    if os_name == "macos":
        keys = [f"macos-{arch}", f"macos_{arch}", f"darwin-{arch}", f"darwin_{arch}"]
        if arch == "arm64":
            keys.extend([
                "macos-universal",
                "macos_universal",
                "darwin-universal",
                "darwin_universal",
                "macos-x64",
                "macos_x64",
                "darwin-x64",
                "darwin_x64",
            ])
        elif arch == "x64":
            keys.extend(["macos-universal", "macos_universal", "darwin-universal", "darwin_universal"])
        keys.extend(["darwin", "macos", "mac"])
        return keys
    if os_name == "windows":
        keys = [f"windows-{arch}", f"windows_{arch}", f"win-{arch}", f"win_{arch}"]
        if arch == "arm64":
            keys.extend(["windows-x64", "windows_x64", "win-x64", "win_x64"])
        keys.extend(["win32", "windows", "win"])
        return keys
    return [f"linux-{arch}", f"linux_{arch}", "linux", str(sys_platform or sys.platform).lower()]


def _extract_filename_from_url(url):
    parsed = urllib.parse.urlparse(str(url or ""))
    return os.path.basename(urllib.parse.unquote(parsed.path))


def _parse_asset_entry(entry, platform_key, release_base=""):
    """Нормализует запись актива (dict или URL-строку) без привязки к префиксу имени продукта."""
    if isinstance(entry, dict):
        raw_url = str(entry.get("url") or entry.get("browser_download_url") or "").strip()
        filename = str(entry.get("filename") or entry.get("name") or "").strip()
        if not raw_url and filename and release_base:
            raw_url = f"{release_base}/{filename}"
        if raw_url and is_safe_http_url(raw_url, allow_relative=True, require_https=True):
            if not filename:
                filename = _extract_filename_from_url(raw_url)
            sha256 = str(entry.get("sha256") or "").strip().lower()
            return {
                "url": raw_url,
                "filename": filename,
                "sha256": sha256 if _SHA256_RE.fullmatch(sha256) else "",
                "kind": _infer_asset_kind(filename, entry.get("kind", "")),
                "platform_key": str(platform_key or ""),
            }
    elif isinstance(entry, str) and is_safe_http_url(entry, allow_relative=True, require_https=True):
        raw_url = entry.strip()
        filename = _extract_filename_from_url(raw_url)
        return {
            "url": raw_url,
            "filename": filename,
            "sha256": "",
            "kind": _infer_asset_kind(filename),
            "platform_key": str(platform_key or ""),
        }
    return None


def _score_asset_for_platform(filename, os_name, arch):
    """Оценивает соответствие имени файла ассета платформе и архитектуре без проверки префикса бренда."""
    low = str(filename or "").strip().lower()
    if not low:
        return -1
    if os_name == "macos":
        if not (low.endswith(".dmg") or (low.endswith(".zip") and ("mac" in low or "darwin" in low or "osx" in low))):
            return -1
        score = 10 if low.endswith(".dmg") else 5
        if arch == "arm64":
            if "arm64" in low or "aarch64" in low:
                score += 20
            elif "universal" in low:
                score += 15
            elif "x64" in low or "x86_64" in low or "intel" in low:
                score += 5
        elif arch == "x64":
            if "x64" in low or "x86_64" in low or "intel" in low:
                score += 20
            elif "universal" in low:
                score += 15
            elif "arm64" in low or "aarch64" in low:
                return -1
        return score
    if os_name == "windows":
        if not (low.endswith(".exe") or low.endswith(".msi") or (low.endswith(".zip") and ("win" in low or "x64" in low))):
            return -1
        score = 15 if low.endswith(".exe") else (12 if low.endswith(".msi") else 5)
        if "setup" in low or "installer" in low:
            score += 5
        if arch == "arm64":
            if "arm64" in low or "aarch64" in low:
                score += 20
            elif "x64" in low or "amd64" in low or "win64" in low:
                score += 10
        elif arch == "x64":
            if "arm64" in low or "aarch64" in low:
                return -1
            if "x64" in low or "amd64" in low or "win64" in low or "setup" in low:
                score += 15
        return score
    if os_name == "linux":
        if not (low.endswith(".appimage") or low.endswith(".tar.gz") or low.endswith(".deb")):
            return -1
        score = 10
        if arch in low:
            score += 10
        return score
    return -1


def select_update_asset(manifest, sys_platform=None, machine=None, fallback_url=""):
    """Выбирает подходящий актив обновления (URL, имя файла, SHA-256, тип) под текущую ОС и архитектуру."""
    if not isinstance(manifest, dict):
        return {
            "url": fallback_url,
            "filename": _extract_filename_from_url(fallback_url),
            "sha256": "",
            "kind": "",
            "platform_key": "",
        }

    keys = _candidate_asset_keys(sys_platform=sys_platform, machine=machine)
    os_name, arch = normalize_update_platform_arch(sys_platform=sys_platform, machine=machine)
    release_base = str(manifest.get("release_base_url") or "").strip().rstrip("/")

    for container_key in ("assets", "downloads"):
        container = manifest.get(container_key)
        if isinstance(container, dict):
            for key in keys:
                parsed = _parse_asset_entry(container.get(key), key, release_base=release_base)
                if parsed is not None:
                    return parsed
            # Fallback: подбор по суффиксу и расширению (без привязки к префиксу бренда)
            best_asset = None
            best_score = -1
            for raw_key, entry in container.items():
                parsed = _parse_asset_entry(entry, raw_key, release_base=release_base)
                if parsed is None:
                    continue
                score = _score_asset_for_platform(parsed["filename"], os_name, arch)
                if score > best_score:
                    best_score = score
                    best_asset = parsed
            if best_asset is not None:
                return best_asset
        elif isinstance(container, list):
            best_asset = None
            best_score = -1
            for entry in container:
                parsed = _parse_asset_entry(entry, f"{os_name}_{arch}", release_base=release_base)
                if parsed is None:
                    continue
                score = _score_asset_for_platform(parsed["filename"], os_name, arch)
                if score > best_score:
                    best_score = score
                    best_asset = parsed
            if best_asset is not None:
                return best_asset

    top_url = manifest.get("download_url")
    if isinstance(top_url, str) and is_safe_http_url(top_url, allow_relative=True, require_https=True):
        raw_url = top_url.strip()
        filename = _extract_filename_from_url(raw_url)
        return {
            "url": raw_url,
            "filename": filename,
            "sha256": "",
            "kind": _infer_asset_kind(filename),
            "platform_key": "default",
        }

    return {
        "url": fallback_url,
        "filename": _extract_filename_from_url(fallback_url),
        "sha256": "",
        "kind": "",
        "platform_key": "",
    }


def select_download_url(manifest, platform=None, fallback_url="", machine=None):
    """Выбирает безопасный URL скачивания для текущей ОС из манифеста version.json."""
    asset = select_update_asset(
        manifest,
        sys_platform=platform,
        machine=machine,
        fallback_url=fallback_url,
    )
    return asset.get("url") or fallback_url


def create_windows_portable_update_script(current_exe, new_exe, pid, script_dir=None):
    """Создаёт временный .bat-скрипт для безопасной подмены портативного .exe после закрытия приложения."""
    cur_raw = os.path.abspath(current_exe)
    new_raw = os.path.abspath(new_exe)
    for label, pval in (("current_exe", cur_raw), ("new_exe", new_raw)):
        if any(ch in pval for ch in _UNSAFE_WIN_BAT_CHARS):
            raise ValueError(f"Unsafe character in {label} path for Windows batch updater")

    safe_pid = int(pid)
    if safe_pid <= 0:
        raise ValueError(f"Invalid process ID: {pid}")

    out_dir = script_dir or os.path.dirname(new_raw)
    os.makedirs(out_dir, exist_ok=True)
    fd, bat_path = tempfile.mkstemp(prefix="versto_portable_update_", suffix=".bat", dir=out_dir)

    cur_abs = cur_raw.replace("%", "%%")
    new_abs = new_raw.replace("%", "%%")

    script = (
        "@echo off\r\n"
        "setlocal DisableDelayedExpansion\r\n"
        "chcp 65001 >NUL\r\n"
        f"set \"TARGET_PID={safe_pid}\"\r\n"
        f"set \"CURRENT_EXE={cur_abs}\"\r\n"
        f"set \"NEW_EXE={new_abs}\"\r\n"
        "set /a WAIT_TRIES=0\r\n"
        ":wait_loop\r\n"
        "tasklist /FI \"PID eq %TARGET_PID%\" /FO CSV /NH 2>NUL | findstr /C:\",\\\"%TARGET_PID%\\\",\" >NUL\r\n"
        "if not errorlevel 1 (\r\n"
        "    set /a WAIT_TRIES+=1\r\n"
        "    if %WAIT_TRIES% GEQ 60 goto do_replace\r\n"
        "    timeout /t 1 /nobreak >NUL\r\n"
        "    goto wait_loop\r\n"
        ")\r\n"
        ":do_replace\r\n"
        "move /Y \"%NEW_EXE%\" \"%CURRENT_EXE%\" >NUL\r\n"
        "if errorlevel 1 (\r\n"
        "    timeout /t 1 /nobreak >NUL\r\n"
        "    move /Y \"%NEW_EXE%\" \"%CURRENT_EXE%\" >NUL\r\n"
        ")\r\n"
        "start \"\" \"%CURRENT_EXE%\"\r\n"
        "del \"%~f0\"\r\n"
    )
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
        fh.write(script)
    return bat_path
