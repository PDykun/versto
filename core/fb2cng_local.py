import hashlib
import hmac
import json
import os
import platform
import re
import subprocess
import sys

from core.fs_utils import atomic_write_text, safe_which
from core.logger import get_logger
from core.updater import parse_version_tuple

logger = get_logger("fb2cng_manager")

FBC_MIN_VERSION = "2.1.1"
FBC_MAX_MAJOR = 2
FBC_TARGET_VERSION = "2.3.0"
FBC_VERIFIED_CACHE_FILE = "fbc_verified.json"

# Эталонные контрольные суммы официальных бинарников fb2cng (для мгновенной оффлайн-проверки)
KNOWN_FBC_HASHES = {
    ("2.3.0", "darwin-arm64"): {
        "md5": "f8720dd3f37ed78b68f174525266271f",
        "sha256": "084d76c13320adfc38fec66f7445c62354c005103a6d52b85f212a258c7a57cf",
    },
    ("2.3.0", "darwin-amd64"): {
        "md5": "81ba2e6fe53a935d7d23fd1a4ff6323d",
        "sha256": "3ee71c7cfa809892ab56625baf093dde14a066164a5147b15396056c85211d8f",
    },
    ("2.3.0", "windows-amd64"): {
        "md5": "15b5cff655bc68c48d436bd748009685",
        "sha256": "5fb2107e16c52c332cf6ea509eef55d1c99b4d933804737149bd26af3234148c",
    },
    ("2.3.0", "windows-arm64"): {
        "md5": "5b31c8ccd0fc1630c6387e1f6b05f3a4",
        "sha256": "d0828022474291281f431ac7728d38e092b9a1c75d1154b82d171bedd56fa135",
    },
    ("2.3.0", "linux-amd64"): {
        "md5": "5f57a175f7c3320f3a96a3e6ebc5c4ca",
        "sha256": "6b5e1366c48cc62ae5e13e7744857e55d041e947e3aba3718bb0dd0822eece8e",
    },
    ("2.3.0", "linux-arm64"): {
        "md5": "16364ad7b78e428f01aaf7d2a5fe3faf",
        "sha256": "1f91ccd3d733c24d4d8295aa510556d102fce63e2cf2380ee1b7de965696cb7b",
    },
    ("2.1.1", "darwin-arm64"): {
        "md5": "7b59c71d33402c3103bf8166c72a7f4a",
        "sha256": "500c73124cc63a827bf0fb908a9a53d3f2bbf72f3000c1ca87c656705eb9187e",
    },
    ("2.1.1", "windows-amd64"): {
        "md5": "af2efed9af0ac5b121613e5b4c03a2ac",
        "sha256": "c3b55c4a477c47208330913d6f0a9ec80ebc9d43563b5de3c134f2059cb4bef8",
    },
}

_FBC_VERSION_RE = re.compile(
    r"fbc\s+version\s+v?(\d+(?:\.\d+)+)\s*\((go[^)]*)\)(?:\s*:\s*([0-9a-fA-F]{7,40}))?",
    re.IGNORECASE,
)


class FbcDownloadCancelledError(Exception):
    """Исключение, выбрасываемое при отмене загрузки fb2cng пользователем."""


class FbcPinnedReleaseMissingError(RuntimeError):
    """Исключение, выбрасываемое при отсутствии закреплённого релиза fb2cng на GitHub (HTTP 404)."""

    def __init__(self, message="", *, target_version=""):
        super().__init__(message or f"Pinned fb2cng release v{target_version} not found (HTTP 404)")
        self.target_version = str(target_version or "")


def get_fbc_binary_name(os_name=None):
    target_os = (os_name or ("windows" if os.name == "nt" else sys.platform)).lower()
    return "fbc.exe" if target_os.startswith("win") else "fbc"


def normalize_platform_arch(sys_platform=None, machine=None):
    """Возвращает нормализованную пару (os_name, arch), например ('darwin', 'arm64') или ('windows', 'amd64')."""
    plat = (sys_platform or sys.platform).lower()
    if plat.startswith("darwin") or plat.startswith("mac"):
        os_name = "darwin"
    elif plat.startswith("win") or plat in ("nt", "cygwin", "msys"):
        os_name = "windows"
    else:
        os_name = "linux"

    raw_arch = (machine or platform.machine() or "").lower().strip()
    if raw_arch in ("arm64", "aarch64"):
        arch = "arm64"
    elif raw_arch in ("x86_64", "amd64", "x64"):
        arch = "amd64"
    elif raw_arch in ("i386", "i686", "x86", "386"):
        arch = "386"
    else:
        arch = raw_arch or "amd64"
    return os_name, arch


def compute_file_hashes(filepath):
    """Вычисляет MD5 и SHA256 файла."""
    h_md5 = hashlib.md5()
    h_sha256 = hashlib.sha256()
    with open(filepath, "rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h_md5.update(chunk)
            h_sha256.update(chunk)
    return {
        "md5": h_md5.hexdigest().lower(),
        "sha256": h_sha256.hexdigest().lower(),
    }


def parse_fbc_version_output(output_text):
    """Разбирает вывод `fbc --version` и проверяет, что это именно fb2cng."""
    if not output_text:
        return None
    m = _FBC_VERSION_RE.search(output_text)
    if not m:
        return None
    return {
        "version": m.group(1).strip(),
        "go_version": m.group(2).strip(),
        "commit": (m.group(3) or "").strip(),
        "raw": output_text.strip(),
    }


def classify_fbc_version(
    ver_str,
    target_version=FBC_TARGET_VERSION,
    min_version=FBC_MIN_VERSION,
    max_major=FBC_MAX_MAJOR,
):
    """Классифицирует версию fb2cng относительно закреплённой target_version.

    Возвращает одно из значений:
    - 'exact_match': точное совпадение с target_version
    - 'newer_untested': версия выше target_version (в пределах совместимой мажорной ветки)
    - 'older_compatible': версия ниже target_version, но не ниже min_version
    - 'older_incompatible': версия ниже min_version или выше max_major
    - 'invalid': пустая или нераспознанная строка версии
    """
    if not ver_str or not str(ver_str).strip():
        return "invalid"
    cur = parse_version_tuple(ver_str)
    if not cur or cur == (0,):
        return "invalid"
    req_min = parse_version_tuple(min_version)
    req_target = parse_version_tuple(target_version)
    max_len = max(len(cur), len(req_min), len(req_target))
    cur_pad = cur + (0,) * (max_len - len(cur))
    min_pad = req_min + (0,) * (max_len - len(req_min))
    target_pad = req_target + (0,) * (max_len - len(req_target))
    if cur_pad < min_pad:
        return "older_incompatible"
    if max_major is not None and cur_pad[0] > int(max_major):
        return "older_incompatible"
    if cur_pad == target_pad:
        return "exact_match"
    if cur_pad > target_pad:
        return "newer_untested"
    return "older_compatible"


def is_compatible_fbc_version(ver_str, min_version=FBC_MIN_VERSION, max_major=FBC_MAX_MAJOR):
    """Проверяет, что версия fb2cng не ниже минимальной и принадлежит совместимой мажорной ветке."""
    status = classify_fbc_version(
        ver_str,
        target_version=FBC_TARGET_VERSION,
        min_version=min_version,
        max_major=max_major,
    )
    return status in ("exact_match", "newer_untested", "older_compatible")


def get_fbc_source_scope(filepath, user_data_dir=None, custom_fbc_path=None):
    """Определяет происхождение бинарника fbc: 'custom', 'managed' или 'system'."""
    if not filepath:
        return "system"
    try:
        real_fp = os.path.realpath(filepath)
    except OSError:
        real_fp = os.path.abspath(filepath)
    if custom_fbc_path:
        try:
            real_custom = os.path.realpath(custom_fbc_path)
        except OSError:
            real_custom = os.path.abspath(custom_fbc_path)
        if os.path.normcase(real_fp) == os.path.normcase(real_custom):
            return "custom"
    if user_data_dir:
        try:
            real_dir = os.path.realpath(user_data_dir)
            fp_dir = os.path.dirname(real_fp)
        except OSError:
            real_dir = os.path.abspath(user_data_dir)
            fp_dir = os.path.dirname(os.path.abspath(filepath))
        if os.path.normcase(fp_dir) == os.path.normcase(real_dir):
            return "managed"
    return "system"


def find_local_fbc_candidates(
    user_data_dir=None,
    extra_dirs=None,
    include_system_path=True,
    custom_fbc_path=None,
):
    """Ищет fbc/fbc.exe с приоритетом: custom_fbc_path -> user_data_dir -> extra_dirs -> PATH/стандартные пути ОС."""
    bin_name = get_fbc_binary_name()
    raw_candidates = []

    if custom_fbc_path:
        raw_candidates.append(str(custom_fbc_path).strip())

    if user_data_dir:
        raw_candidates.append(os.path.join(user_data_dir, bin_name))

    for e_dir in (extra_dirs or ()):
        if e_dir:
            raw_candidates.append(os.path.join(e_dir, bin_name))

    if include_system_path:
        try:
            cwd_real = os.path.realpath(os.getcwd())
        except OSError:
            cwd_real = ""

        which_hit = safe_which(bin_name)
        if which_hit:
            try:
                hit_dir_real = os.path.dirname(os.path.realpath(which_hit))
            except OSError:
                hit_dir_real = ""
            if not cwd_real or hit_dir_real != cwd_real:
                raw_candidates.append(which_hit)

        env_path = os.environ.get("PATH", "")
        for p_dir in env_path.split(os.pathsep):
            p_dir = p_dir.strip().strip('"')
            if not p_dir or not os.path.isabs(p_dir):
                continue
            if os.path.normpath(p_dir) == ".":
                continue
            try:
                if cwd_real and os.path.realpath(p_dir) == cwd_real:
                    continue
            except OSError:
                continue
            raw_candidates.append(os.path.join(p_dir, bin_name))

        # Стандартные пути ОС (на macOS GUI-приложения из Finder часто не получают /opt/homebrew/bin в PATH)
        if sys.platform == "darwin":
            std_dirs = [
                "/opt/homebrew/bin",
                "/usr/local/bin",
                os.path.expanduser("~/.local/bin"),
                os.path.expanduser("~/bin"),
            ]
        elif os.name == "nt":
            std_dirs = [
                os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "fb2cng"),
                os.path.join(os.environ.get("ProgramFiles", ""), "fb2cng"),
                os.path.join(os.environ.get("ProgramFiles(x86)", ""), "fb2cng"),
            ]
        else:
            std_dirs = [
                "/usr/local/bin",
                "/usr/bin",
                os.path.expanduser("~/.local/bin"),
                os.path.expanduser("~/bin"),
            ]
        for s_dir in std_dirs:
            if s_dir:
                raw_candidates.append(os.path.join(s_dir, bin_name))

    found = []
    seen = set()
    for cand in raw_candidates:
        if not cand or not os.path.isfile(cand):
            continue
        try:
            real = os.path.realpath(cand)
        except OSError:
            real = os.path.abspath(cand)
        if real in seen:
            continue
        seen.add(real)
        found.append(cand)
    return found


def _load_verified_cache(user_data_dir):
    if not user_data_dir:
        return {}
    cache_path = os.path.join(user_data_dir, FBC_VERIFIED_CACHE_FILE)
    if not os.path.isfile(cache_path):
        return {}
    try:
        with open(cache_path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_verified_cache(user_data_dir, entry):
    if not user_data_dir:
        return
    cache_path = os.path.join(user_data_dir, FBC_VERIFIED_CACHE_FILE)
    try:
        os.makedirs(user_data_dir, exist_ok=True)
        cache = _load_verified_cache(user_data_dir)
        entries = cache.get("verified")
        if not isinstance(entries, list):
            entries = []
        # Обновляем или добавляем запись по MD5
        entries = [e for e in entries if isinstance(e, dict) and e.get("md5") != entry.get("md5")]
        entries.insert(0, entry)
        cache["verified"] = entries[:16]
        atomic_write_text(cache_path, json.dumps(cache, ensure_ascii=False, indent=2))
    except Exception as e:
        logger.warning("Не удалось сохранить кэш проверки fbc: %s", e)


def _matches_verified_cache(user_data_dir, version, md5_hex, sha256_hex):
    cache = _load_verified_cache(user_data_dir)
    md5_low = str(md5_hex or "").lower()
    sha_low = str(sha256_hex or "").lower()
    for item in cache.get("verified") or []:
        if not isinstance(item, dict):
            continue
        item_md5 = str(item.get("md5") or "").lower()
        item_sha = str(item.get("sha256") or "").lower()
        if (
            item.get("version") == version
            and hmac.compare_digest(item_md5, md5_low)
            and (not sha_low or hmac.compare_digest(item_sha, sha_low))
        ):
            return True
    return False


def _match_trusted_binary_hash(md5_hex, sha256_hex, user_data_dir=None, *, normalize_platform_fn=None):
    """Проверяет SHA-256 (и MD5) бинарника по KNOWN_FBC_HASHES и локальному кэшу fbc_verified.json до запуска."""
    sha_low = str(sha256_hex or "").strip().lower()
    md5_low = str(md5_hex or "").strip().lower()
    if not sha_low:
        return None

    norm_fn = normalize_platform_fn or normalize_platform_arch
    os_name, arch = norm_fn()
    plat_keys = [f"{os_name}-{arch}"]
    if os_name == "windows" and arch == "arm64":
        plat_keys.append("windows-amd64")
    for (ver, pkey), known in KNOWN_FBC_HASHES.items():
        if pkey not in plat_keys:
            continue
        k_sha = str(known.get("sha256") or "").strip().lower()
        k_md5 = str(known.get("md5") or "").strip().lower()
        if k_sha and hmac.compare_digest(k_sha, sha_low) and (not k_md5 or not md5_low or hmac.compare_digest(k_md5, md5_low)):
            return {"version": ver, "source": "known_md5"}

    cache = _load_verified_cache(user_data_dir)
    for item in cache.get("verified") or []:
        if not isinstance(item, dict):
            continue
        c_sha = str(item.get("sha256") or "").strip().lower()
        c_md5 = str(item.get("md5") or "").strip().lower()
        if c_sha and hmac.compare_digest(c_sha, sha_low) and (not c_md5 or not md5_low or hmac.compare_digest(c_md5, md5_low)):
            return {"version": str(item.get("version") or ""), "source": "verified_cache"}

    return None


def inspect_fbc_binary(
    filepath,
    timeout=5,
    *,
    user_data_dir=None,
    require_trusted_hash=True,
    normalize_platform_fn=None,
):
    """Идентифицирует локальный файл fbc: проверяет SHA-256 по доверенным хэшам ДО запуска `--version`."""
    result = {
        "path": filepath,
        "exists": False,
        "is_fb2cng": False,
        "version": "",
        "go_version": "",
        "commit": "",
        "compatible": False,
        "md5": "",
        "sha256": "",
        "hash_trusted": False,
        "trust_source": "",
        "error": "",
    }
    if not filepath or not os.path.isfile(filepath):
        result["error"] = "file_not_found"
        return result

    result["exists"] = True
    try:
        hashes = compute_file_hashes(filepath)
        result["md5"] = hashes["md5"]
        result["sha256"] = hashes["sha256"]
    except Exception as e:
        result["error"] = f"hash_error: {e}"
        return result

    trusted = _match_trusted_binary_hash(
        result["md5"],
        result["sha256"],
        user_data_dir=user_data_dir,
        normalize_platform_fn=normalize_platform_fn,
    )
    if trusted is not None:
        result["hash_trusted"] = True
        result["trust_source"] = trusted["source"]
    elif require_trusted_hash:
        result["error"] = "unverified_binary_hash"
        return result

    if os.name != "nt" and not os.access(filepath, os.X_OK):
        try:
            os.chmod(filepath, 0o755)
        except OSError:
            pass

    run_kwargs = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "stdin": subprocess.DEVNULL,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout,
    }
    if os.name == "nt":
        run_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    try:
        proc = subprocess.run([filepath, "--version"], **run_kwargs)
        combined = f"{proc.stdout or ''}\n{proc.stderr or ''}".strip()
        parsed = parse_fbc_version_output(combined)
        if not parsed:
            result["error"] = "not_fb2cng"
            return result
        result["is_fb2cng"] = True
        result["version"] = parsed["version"]
        result["go_version"] = parsed["go_version"]
        result["commit"] = parsed["commit"]
        result["compatible"] = is_compatible_fbc_version(parsed["version"])
        if not result["compatible"]:
            result["error"] = "incompatible_version"
        return result
    except subprocess.TimeoutExpired:
        result["error"] = "version_timeout"
        return result
    except Exception as e:
        result["error"] = f"exec_error: {e}"
        return result
