import http.client
import ipaddress
import json
import os
import plistlib
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request

try:
    from PyQt6.QtCore import QThread, pyqtSignal
    HAS_PYQT = True
except ImportError:
    QThread = object
    pyqtSignal = None
    HAS_PYQT = False

from core.app_identity import (
    APP_NAME,
    GITHUB_REPO,
    RELEASES_URL,
    UPDATE_URL,
    USER_AGENT_PRODUCT,
)
from core.logger import get_logger
from core.updater_assets import (
    _SHA256_RE,
    _UNSAFE_WIN_BAT_CHARS,
    DEFAULT_ALLOWED_UPDATE_HOSTS,
    _candidate_asset_keys,
    _extract_filename_from_url,
    _infer_asset_kind,
    _parse_asset_entry,
    _parse_semver,
    _score_asset_for_platform,
    compute_file_sha256,
    create_windows_portable_update_script,
    is_allowed_update_host,
    is_newer_version,
    is_rebrand_release,
    is_safe_http_url,
    is_version_below,
    normalize_update_platform_arch,
    parse_build_number,
    parse_rebrand_info,
    parse_version_tuple,
    select_download_url,
    select_update_asset,
    verify_file_sha256,
)

__all__ = [
    "DEFAULT_ALLOWED_UPDATE_HOSTS", "_SHA256_RE", "_UNSAFE_WIN_BAT_CHARS",
    "_candidate_asset_keys", "_extract_filename_from_url", "_infer_asset_kind",
    "_parse_asset_entry", "_parse_semver", "_score_asset_for_platform",
    "compute_file_sha256", "create_windows_portable_update_script",
    "is_allowed_update_host", "is_newer_version", "is_rebrand_release",
    "is_safe_http_url", "is_version_below", "normalize_update_platform_arch",
    "parse_build_number", "parse_rebrand_info", "parse_version_tuple",
    "select_download_url", "select_update_asset", "verify_file_sha256",
]

logger = get_logger("updater")

UPDATE_CHECK_INTERVAL_SEC = 86400
MAX_MANIFEST_BYTES = 256 * 1024
MAX_UPDATE_FILE_BYTES = 512 * 1024 * 1024

DEFAULT_GITHUB_REPO = GITHUB_REPO
DEFAULT_MANIFEST_URL = UPDATE_URL
DEFAULT_RELEASES_URL = RELEASES_URL


class UpdateCancelledError(Exception):
    """Исключение при отмене загрузки обновления пользователем."""


class UpdateHashMismatchError(RuntimeError):
    """Исключение при несовпадении контрольной суммы SHA-256 скачанного обновления."""


def _unwrap_ip_address(ip_obj):
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        return ip_obj.ipv4_mapped
    return ip_obj


def _is_disallowed_ip_address(ip_obj, *, allow_private=False):
    ip = _unwrap_ip_address(ip_obj)
    # Link-local (169.254.0.0/16, fe80::/10), multicast и unspecified (0.0.0.0, ::) блокируем всегда
    if ip.is_link_local or ip.is_multicast or ip.is_unspecified:
        return True
    if not allow_private:
        if not ip.is_global:
            return True
    return False


def is_allowed_network_target(url, *, allow_private=False, resolve_dns=True):
    """Проверяет, что хост/IP назначения не относится к запрещённым диапазонам (SSRF-защита)."""
    parsed = urllib.parse.urlparse(str(url or "").strip())
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        return False
    host_no_zone = host.split("%", 1)[0]
    try:
        ip_obj = ipaddress.ip_address(host_no_zone)
        return not _is_disallowed_ip_address(ip_obj, allow_private=allow_private)
    except ValueError:
        pass
    if not allow_private and (host == "localhost" or host.endswith(".localhost")):
        return False
    if resolve_dns:
        try:
            infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
        except OSError:
            return False
        for info in infos:
            addr_str = str(info[4][0]).split("%", 1)[0]
            try:
                resolved_ip = ipaddress.ip_address(addr_str)
            except ValueError:
                continue
            if _is_disallowed_ip_address(resolved_ip, allow_private=allow_private):
                return False
    return True






MAX_HTTP_REDIRECTS = 5
_SENSITIVE_REDIRECT_HEADERS = frozenset({
    "authorization",
    "proxy-authorization",
    "cookie",
    "session-id",
    "x-api-key",
    "x-goog-api-key",
})
_ORIG_URLOPEN = urllib.request.urlopen


def _build_ssl_context():
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Контролирует HTTP-редиректы: проверяет схему URL, SSRF-диапазоны IP, доверенные хосты, лимит переходов и снимает секретные заголовки на чужой origin."""

    def __init__(
        self,
        require_https=True,
        max_redirects=MAX_HTTP_REDIRECTS,
        allowed_hosts=None,
        allow_private_ips=False,
        preserve_auth_on_allowed_hosts=False,
    ):
        super().__init__()
        self._require_https = bool(require_https)
        self._max_redirects = max(0, int(max_redirects))
        self._allowed_hosts = tuple(allowed_hosts) if allowed_hosts is not None else None
        self._allow_private_ips = bool(allow_private_ips)
        self._preserve_auth_on_allowed_hosts = bool(preserve_auth_on_allowed_hosts)

    # Явно поддерживаем HTTP 308 Permanent Redirect наряду с 301/302/303/307
    http_error_308 = urllib.request.HTTPRedirectHandler.http_error_302

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        count = int(getattr(req, "_fbc_redirect_count", 0))
        if count >= self._max_redirects:
            raise urllib.error.HTTPError(
                newurl, code, f"Too many redirects (>{self._max_redirects})", headers, fp
            )
        resolved = urllib.parse.urljoin(req.full_url, str(newurl or "").strip())
        if not is_safe_http_url(resolved, allow_relative=False, require_https=self._require_https):
            raise ValueError(f"Blocked unsafe redirect URL: {resolved}")
        if self._allowed_hosts is not None and not is_allowed_update_host(resolved, self._allowed_hosts):
            raise ValueError(f"Blocked redirect to untrusted host: {resolved}")
        old_p = urllib.parse.urlsplit(req.full_url)
        new_p = urllib.parse.urlsplit(resolved)
        same_origin = (old_p.scheme.lower(), old_p.netloc.lower()) == (new_p.scheme.lower(), new_p.netloc.lower())
        cur_allow_private = bool(getattr(req, "_fbc_allow_private", self._allow_private_ips))
        next_allow_private = bool(cur_allow_private and same_origin)
        if not is_allowed_network_target(resolved, allow_private=next_allow_private):
            raise ValueError(f"Blocked redirect to disallowed network address: {resolved}")
        new_req = super().redirect_request(req, fp, code, msg, headers, resolved)
        if new_req is None:
            return None
        new_req._fbc_redirect_count = count + 1
        new_req._fbc_allow_private = next_allow_private
        preserve_auth = bool(
            self._preserve_auth_on_allowed_hosts
            and self._allowed_hosts
            and new_p.scheme.lower() == "https"
            and is_allowed_update_host(resolved, self._allowed_hosts)
        )
        if not same_origin and not preserve_auth:
            for hdr_dict in (new_req.headers, new_req.unredirected_hdrs):
                for k in list(hdr_dict.keys()):
                    if k.lower() in _SENSITIVE_REDIRECT_HEADERS:
                        del hdr_dict[k]
        return new_req


def _resolve_and_validate_ip(host, port, *, allow_private=False):
    """Резолвит host и возвращает первый разрешённый IP для подключения без DNS rebinding TOCTOU."""
    clean_host = str(host or "").strip().lower().rstrip(".")
    if not clean_host:
        raise ValueError("Blocked disallowed network address: empty host")
    host_no_zone = clean_host.split("%", 1)[0]
    try:
        ip_obj = ipaddress.ip_address(host_no_zone)
    except ValueError:
        ip_obj = None
    if ip_obj is not None:
        if _is_disallowed_ip_address(ip_obj, allow_private=allow_private):
            raise ValueError(f"Blocked disallowed network address: {host}")
        return host_no_zone

    if not allow_private and (clean_host == "localhost" or clean_host.endswith(".localhost")):
        raise ValueError(f"Blocked disallowed network address: {host}")

    try:
        infos = socket.getaddrinfo(clean_host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ValueError(f"Blocked disallowed network address (DNS error): {host}") from exc
    if not infos:
        raise ValueError(f"Blocked disallowed network address (empty DNS): {host}")

    first_valid_ip = None
    for info in infos:
        addr_str = str(info[4][0]).split("%", 1)[0]
        try:
            resolved_ip = ipaddress.ip_address(addr_str)
        except ValueError:
            continue
        if _is_disallowed_ip_address(resolved_ip, allow_private=allow_private):
            raise ValueError(f"Blocked disallowed network address: {host} -> {addr_str}")
        if first_valid_ip is None:
            first_valid_ip = addr_str
    if first_valid_ip is None:
        raise ValueError(f"Blocked disallowed network address: {host}")
    return first_valid_ip


class _PinnedIPHTTPConnection(http.client.HTTPConnection):
    """HTTPConnection с валидацией DNS в момент connect() и подключением по проверенному IP."""

    def __init__(
        self,
        host,
        port=None,
        timeout=socket._GLOBAL_DEFAULT_TIMEOUT,
        source_address=None,
        blocksize=8192,
        *,
        allow_private=False,
    ):
        super().__init__(host, port=port, timeout=timeout, source_address=source_address, blocksize=blocksize)
        self._allow_private = bool(allow_private)

    def connect(self):
        pinned_ip = _resolve_and_validate_ip(self.host, self.port, allow_private=self._allow_private)
        self.sock = self._create_connection((pinned_ip, self.port), self.timeout, self.source_address)
        if self._tunnel_host:
            self._tunnel()


class _PinnedIPHTTPSConnection(http.client.HTTPSConnection):
    """HTTPSConnection с подключением по проверенному IP и сохранением исходного hostname для TLS SNI."""

    def __init__(
        self,
        host,
        port=None,
        *,
        timeout=socket._GLOBAL_DEFAULT_TIMEOUT,
        source_address=None,
        context=None,
        blocksize=8192,
        allow_private=False,
    ):
        super().__init__(
            host,
            port=port,
            timeout=timeout,
            source_address=source_address,
            context=context,
            blocksize=blocksize,
        )
        self._allow_private = bool(allow_private)

    def connect(self):
        pinned_ip = _resolve_and_validate_ip(self.host, self.port, allow_private=self._allow_private)
        sock = self._create_connection((pinned_ip, self.port), self.timeout, self.source_address)
        if self._tunnel_host:
            server_hostname = self._tunnel_host
            self.sock = sock
            self._tunnel()
        else:
            server_hostname = self.host
        self.sock = self._context.wrap_socket(sock, server_hostname=server_hostname)


class _PinnedIPHTTPHandler(urllib.request.HTTPHandler):
    """HTTPHandler, использующий _PinnedIPHTTPConnection для защиты от DNS rebinding."""

    def __init__(self, *, allow_private=False):
        super().__init__()
        self._allow_private = bool(allow_private)

    def http_open(self, req):
        allow_priv = bool(getattr(req, "_fbc_allow_private", self._allow_private))
        return self.do_open(_PinnedIPHTTPConnection, req, allow_private=allow_priv)


class _PinnedIPHTTPSHandler(urllib.request.HTTPSHandler):
    """HTTPSHandler, использующий _PinnedIPHTTPSConnection с сохранением _context и TLS SNI."""

    def __init__(self, *, context=None, allow_private=False):
        super().__init__(context=context)
        self._allow_private = bool(allow_private)

    def https_open(self, req):
        allow_priv = bool(getattr(req, "_fbc_allow_private", self._allow_private))
        return self.do_open(
            _PinnedIPHTTPSConnection,
            req,
            context=self._context,
            allow_private=allow_priv,
        )


def safe_urlopen(
    req,
    timeout=15,
    context=None,
    require_https=True,
    max_redirects=MAX_HTTP_REDIRECTS,
    allowed_hosts=None,
    allow_private_ips=False,
    preserve_auth_on_allowed_hosts=False,
):
    """Безопасная обёртка над urllib.request с проверкой URL, SSRF-диапазонов IP, DNS rebinding, редиректов, доверенных хостов и TLS-контекста."""
    url = req.full_url if isinstance(req, urllib.request.Request) else str(req)
    if not is_safe_http_url(url, allow_relative=False, require_https=require_https):
        raise ValueError(f"Unsupported URL scheme: {url}")
    if allowed_hosts is not None and not is_allowed_update_host(url, allowed_hosts):
        raise ValueError(f"Untrusted URL host: {url}")
    if not is_allowed_network_target(url, allow_private=allow_private_ips):
        raise ValueError(f"Blocked disallowed network address: {url}")
    if urllib.request.urlopen is not _ORIG_URLOPEN:
        return urllib.request.urlopen(req, timeout=timeout, context=context)
    handlers = [
        _SafeRedirectHandler(
            require_https=require_https,
            max_redirects=max_redirects,
            allowed_hosts=allowed_hosts,
            allow_private_ips=allow_private_ips,
            preserve_auth_on_allowed_hosts=preserve_auth_on_allowed_hosts,
        ),
        _PinnedIPHTTPHandler(allow_private=allow_private_ips),
        _PinnedIPHTTPSHandler(context=context or _build_ssl_context(), allow_private=allow_private_ips),
    ]
    opener = urllib.request.build_opener(*handlers)
    return opener.open(req, timeout=timeout)


def fetch_update_info(
    local_ver,
    local_build,
    manifest_url=DEFAULT_MANIFEST_URL,
    timeout=8,
    lang="ru",
    fallback_url=DEFAULT_RELEASES_URL,
    sys_platform=None,
    machine=None,
    allowed_hosts=None,
    allow_untrusted_hosts=False,
):
    """Загружает version.json (через GitHub Releases latest/download) и проверяет наличие новой версии."""
    local_build_num = parse_build_number(local_build)
    result = {
        "has_update": False,
        "version": str(local_ver),
        "build": local_build_num,
        "download_url": fallback_url,
        "release_page_url": fallback_url,
        "filename": "",
        "sha256": "",
        "kind": "",
        "platform_key": "",
        "changelog": "",
        "schema_version": 1,
        "is_rebrand": False,
        "disable_inplace_update": False,
        "product_name": "",
        "former_name": "",
        "product_slug": "",
        "rebrand_notice": "",
        "rebrand_notice_ru": "",
        "rebrand_notice_en": "",
        "homebrew_hint": "",
        "winget_hint": "",
        "error": None,
    }
    try:
        if not is_safe_http_url(manifest_url, allow_relative=False, require_https=True):
            raise ValueError(f"Unsupported manifest URL scheme: {manifest_url}")
        if allow_untrusted_hosts:
            eff_hosts = allowed_hosts
        else:
            eff_hosts = DEFAULT_ALLOWED_UPDATE_HOSTS if allowed_hosts is None else allowed_hosts
        if eff_hosts is not None and not is_allowed_update_host(manifest_url, eff_hosts):
            raise ValueError(f"Untrusted update manifest host: {manifest_url}")
        req = urllib.request.Request(
            manifest_url,
            headers={
                "User-Agent": f"{USER_AGENT_PRODUCT}/{local_ver}",
                "Accept": "application/json",
                "Cache-Control": "no-cache",
                "Pragma": "no-cache",
            },
        )
        ctx = _build_ssl_context()
        with safe_urlopen(
            req,
            timeout=timeout,
            context=ctx,
            require_https=True,
            allowed_hosts=eff_hosts,
        ) as resp:
            raw_bytes = resp.read(MAX_MANIFEST_BYTES + 1)
        if len(raw_bytes) > MAX_MANIFEST_BYTES:
            raise ValueError("Update manifest exceeds size limit")
        manifest = json.loads(raw_bytes.decode("utf-8"))
        if not isinstance(manifest, dict):
            raise ValueError("Invalid manifest format")

        remote_ver = str(manifest.get("version", local_ver)).strip()
        remote_build = parse_build_number(manifest.get("build", 0))
        changelog_raw = manifest.get("changelog", "")
        if isinstance(changelog_raw, dict):
            changelog = str(
                changelog_raw.get(lang)
                or changelog_raw.get("en")
                or changelog_raw.get("ru")
                or ""
            ).strip()
        else:
            changelog = str(changelog_raw or "").strip()

        result["version"] = remote_ver
        result["build"] = remote_build

        top_dl = manifest.get("download_url")
        if isinstance(top_dl, str) and is_safe_http_url(top_dl, allow_relative=False, require_https=True):
            result["release_page_url"] = top_dl.strip()

        asset = select_update_asset(
            manifest,
            sys_platform=sys_platform,
            machine=machine,
            fallback_url=fallback_url,
        )
        selected_url = asset.get("url") or fallback_url
        if selected_url and not is_safe_http_url(selected_url, allow_relative=False, require_https=True):
            if fallback_url and is_safe_http_url(fallback_url, allow_relative=False, require_https=True):
                selected_url = urllib.parse.urljoin(fallback_url.rstrip("/") + "/", selected_url)
            else:
                selected_url = fallback_url

        rebrand = parse_rebrand_info(manifest, local_ver, current_app_name=APP_NAME, lang=lang)

        result["download_url"] = selected_url
        result["filename"] = asset.get("filename") or _extract_filename_from_url(selected_url)
        result["sha256"] = asset.get("sha256") or ""
        result["kind"] = asset.get("kind") or ""
        result["platform_key"] = asset.get("platform_key") or ""
        result["changelog"] = changelog
        result["schema_version"] = rebrand["schema_version"]
        result["is_rebrand"] = rebrand["is_rebrand"]
        result["disable_inplace_update"] = rebrand["disable_inplace_update"]
        result["product_name"] = rebrand["product_name"]
        result["former_name"] = rebrand["former_name"]
        result["product_slug"] = rebrand["product_slug"]
        result["rebrand_notice"] = rebrand["rebrand_notice"]
        result["rebrand_notice_ru"] = rebrand["rebrand_notice_ru"]
        result["rebrand_notice_en"] = rebrand["rebrand_notice_en"]
        result["homebrew_hint"] = rebrand["homebrew_hint"]
        result["winget_hint"] = rebrand["winget_hint"]
        result["has_update"] = is_newer_version(remote_ver, remote_build, local_ver, local_build)
    except Exception as e:
        result["error"] = str(e)
    return result


def download_and_verify_update(
    download_url,
    expected_sha256,
    filename="",
    dest_dir=None,
    progress_callback=None,
    status_callback=None,
    cancel_event=None,
    timeout=30,
    user_agent=USER_AGENT_PRODUCT,
    allowed_hosts=None,
    allow_untrusted_hosts=False,
):
    """Скачивает файл обновления во временную папку и проверяет его SHA-256 перед установкой."""
    if cancel_event is not None and cancel_event.is_set():
        raise UpdateCancelledError("Update download cancelled")

    if not is_safe_http_url(download_url, allow_relative=False, require_https=True):
        raise ValueError(f"Unsupported download URL scheme: {download_url}")
    if allow_untrusted_hosts:
        eff_hosts = allowed_hosts
    else:
        eff_hosts = DEFAULT_ALLOWED_UPDATE_HOSTS if allowed_hosts is None else allowed_hosts
    if eff_hosts is not None and not is_allowed_update_host(download_url, eff_hosts):
        raise ValueError(f"Untrusted update download host: {download_url}")

    expected_clean = str(expected_sha256 or "").strip().lower()
    if not _SHA256_RE.fullmatch(expected_clean):
        raise ValueError("Missing or invalid SHA-256 checksum in update manifest")

    safe_name = os.path.basename(str(filename or _extract_filename_from_url(download_url) or "update.bin"))
    if not safe_name or safe_name in (".", ".."):
        safe_name = "update.bin"

    created_temp_dir = dest_dir is None
    target_dir = dest_dir or tempfile.mkdtemp(prefix="versto_update_")
    os.makedirs(target_dir, exist_ok=True)
    target_path = os.path.join(target_dir, safe_name)

    if status_callback:
        status_callback("downloading")

    req = urllib.request.Request(download_url, headers={"User-Agent": user_agent})
    ctx = _build_ssl_context()
    downloaded = 0

    try:
        with safe_urlopen(req, timeout=timeout, context=ctx, require_https=True, allowed_hosts=eff_hosts) as resp, open(target_path, "wb") as out_fh:
            try:
                total = max(0, int(resp.headers.get("Content-Length") or 0))
            except (TypeError, ValueError):
                total = 0
            if total > MAX_UPDATE_FILE_BYTES:
                raise ValueError(f"Update file exceeds size limit ({MAX_UPDATE_FILE_BYTES} bytes)")
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise UpdateCancelledError("Update download cancelled")
                chunk = resp.read(65536)
                if not chunk:
                    break
                downloaded += len(chunk)
                if downloaded > MAX_UPDATE_FILE_BYTES:
                    raise ValueError(f"Update file exceeds size limit ({MAX_UPDATE_FILE_BYTES} bytes)")
                out_fh.write(chunk)
                if progress_callback:
                    progress_callback(downloaded, total, safe_name)

        if status_callback:
            status_callback("verifying")

        actual_sha256 = compute_file_sha256(target_path)
        if actual_sha256 != expected_clean:
            raise UpdateHashMismatchError(
                f"SHA-256 mismatch for {safe_name}: expected {expected_clean}, got {actual_sha256}"
            )
    except Exception:
        try:
            if os.path.exists(target_path):
                os.remove(target_path)
            if created_temp_dir and os.path.isdir(target_dir):
                shutil.rmtree(target_dir, ignore_errors=True)
        except OSError:
            pass
        raise

    logger.info("Обновление загружено и проверено (SHA-256 OK): %s", target_path)
    return target_path



def _mount_and_open_macos_dmg(dmg_path):
    """Монтирует .dmg через hdiutil и открывает смонтированный том в Finder (fallback: open <dmg>)."""
    mount_point = ""
    try:
        proc = subprocess.run(
            ["hdiutil", "attach", "-plist", dmg_path],
            capture_output=True,
            timeout=30,
        )
        if proc.returncode == 0 and proc.stdout:
            plist_data = plistlib.loads(proc.stdout)
            for ent in plist_data.get("system-entities", []):
                mp = ent.get("mount-point")
                if mp and os.path.isdir(mp):
                    mount_point = mp
                    break
    except Exception as e:
        logger.warning("Не удалось смонтировать DMG через hdiutil -plist: %s", e)

    popen_kw = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "start_new_session": True,
    }
    if mount_point:
        subprocess.Popen(["open", mount_point], **popen_kw)
        return mount_point

    subprocess.Popen(["open", dmg_path], **popen_kw)
    return ""


def apply_downloaded_update(
    file_path,
    kind="auto",
    sys_platform=None,
    current_exe=None,
    current_pid=None,
    silent_flag="/SILENT",
):
    """Применяет проверенный файл обновления с учётом ОС (Windows installer/portable, macOS DMG)."""
    plat = (sys_platform or sys.platform).lower()
    resolved_kind = _infer_asset_kind(file_path, "" if kind == "auto" else kind)

    if plat.startswith("win"):
        creationflags = (
            getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        )
        if resolved_kind == "portable":
            target_exe = current_exe or sys.executable
            pid = current_pid if current_pid is not None else os.getpid()
            bat_path = create_windows_portable_update_script(target_exe, file_path, pid)
            portable_flags = (
                getattr(subprocess, "CREATE_NO_WINDOW", 0)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            )
            subprocess.Popen(
                ["cmd.exe", "/c", bat_path],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=portable_flags,
                close_fds=True,
            )
            logger.info("Запущен скрипт обновления портативной версии: %s", bat_path)
            return {"action": "portable_script_launched", "should_quit": True, "path": bat_path}

        cmd = [file_path, silent_flag, "/CLOSEAPPLICATIONS", "/AUTORESTART=1"]
        subprocess.Popen(cmd, creationflags=creationflags, close_fds=True)
        logger.info("Запущен тихий установщик обновления Windows: %s", cmd)
        return {"action": "installer_launched", "should_quit": True, "path": file_path}

    if plat.startswith("darwin"):
        mount_point = _mount_and_open_macos_dmg(file_path)
        logger.info("Открыт образ обновления macOS DMG: %s (mount=%s)", file_path, mount_point or "open")
        return {
            "action": "dmg_mounted",
            "should_quit": False,
            "path": file_path,
            "mount_point": mount_point,
        }

    subprocess.Popen(
        ["xdg-open", os.path.dirname(os.path.abspath(file_path))],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    return {"action": "folder_opened", "should_quit": False, "path": file_path}


if HAS_PYQT:
    class UpdateCheckWorker(QThread):
        """Фоновый поток для проверки обновлений без блокировки GUI."""
        checked = pyqtSignal(dict, bool)

        def __init__(
            self,
            local_ver,
            local_build,
            manifest_url=DEFAULT_MANIFEST_URL,
            manual=False,
            lang="ru",
            fallback_url=DEFAULT_RELEASES_URL,
            parent=None,
        ):
            super().__init__(parent)
            self.local_ver = local_ver
            self.local_build = local_build
            self.manifest_url = manifest_url
            self.manual = manual
            self.lang = lang
            self.fallback_url = fallback_url

        def run(self):
            if self.isInterruptionRequested():
                return
            info = fetch_update_info(
                self.local_ver,
                self.local_build,
                self.manifest_url,
                lang=self.lang,
                fallback_url=self.fallback_url,
            )
            if not self.isInterruptionRequested():
                self.checked.emit(info, self.manual)


    class UpdateDownloadWorker(QThread):
        """Фоновый поток скачивания, SHA-256 верификации и запуска обновления."""
        status_changed = pyqtSignal(str)
        progress_changed = pyqtSignal(int, int, str)
        finished_download = pyqtSignal(dict)

        def __init__(
            self,
            download_url,
            expected_sha256,
            filename="",
            kind="auto",
            app_version="",
            parent=None,
        ):
            super().__init__(parent)
            self.download_url = download_url
            self.expected_sha256 = expected_sha256
            self.filename = filename
            self.kind = kind
            self.app_version = app_version
            self._cancel_event = threading.Event()

        def cancel(self):
            self._cancel_event.set()
            self.requestInterruption()

        def run(self):
            try:
                path = download_and_verify_update(
                    download_url=self.download_url,
                    expected_sha256=self.expected_sha256,
                    filename=self.filename,
                    progress_callback=lambda dl, tot, name: self.progress_changed.emit(int(dl), int(tot), str(name)),
                    status_callback=lambda st: self.status_changed.emit(str(st)),
                    cancel_event=self._cancel_event,
                    user_agent=f"{USER_AGENT_PRODUCT}/{self.app_version or 'update'}",
                    allowed_hosts=DEFAULT_ALLOWED_UPDATE_HOSTS,
                )
                self.status_changed.emit("installing")
                apply_res = apply_downloaded_update(path, kind=self.kind)
                self.finished_download.emit({
                    "ok": True,
                    "cancelled": False,
                    "error": "",
                    **apply_res,
                })
            except UpdateCancelledError:
                self.finished_download.emit({
                    "ok": False,
                    "cancelled": True,
                    "error": "cancelled",
                })
            except UpdateHashMismatchError as e:
                logger.error("Ошибка проверки SHA-256 обновления: %s", e)
                self.finished_download.emit({
                    "ok": False,
                    "cancelled": False,
                    "hash_mismatch": True,
                    "error": str(e),
                })
            except Exception as e:
                logger.exception("Ошибка загрузки/установки обновления: %s", e)
                self.finished_download.emit({
                    "ok": False,
                    "cancelled": False,
                    "error": str(e),
                })
