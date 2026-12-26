"""Настройки приложения, защищённое хранение секретов и фасад совместимости core.config."""

import json
import os
import re
import subprocess
import sys
import threading
import time

try:
    import keyring

    HAS_KEYRING = True
except ImportError:
    keyring = None
    HAS_KEYRING = False

from core.app_identity import KEYRING_SERVICE as KEYRING_SERVICE
from core.app_identity import LEGACY_KEYRING_SERVICE as LEGACY_KEYRING_SERVICE
from core.config_defaults import (
    DEFAULT_ONLINE_PATH_TEMPLATE as DEFAULT_ONLINE_PATH_TEMPLATE,
)
from core.config_defaults import (
    DEFAULT_OUTPUT_NAME_TEMPLATE as DEFAULT_OUTPUT_NAME_TEMPLATE,
)
from core.config_defaults import (
    DEFAULT_TITLE_META_TEMPLATE as DEFAULT_TITLE_META_TEMPLATE,
)
from core.config_defaults import (
    DEVICE_PROFILES as DEVICE_PROFILES,
)
from core.config_defaults import (
    LEGACY_DEFAULT_ONLINE_PATH_TEMPLATE as LEGACY_DEFAULT_ONLINE_PATH_TEMPLATE,
)
from core.config_defaults import (
    LEGACY_THEME_MAP as LEGACY_THEME_MAP,
)
from core.config_defaults import (
    UI_MODE_BASIC as UI_MODE_BASIC,
)
from core.config_defaults import (
    UI_MODE_STUDIO as UI_MODE_STUDIO,
)
from core.config_defaults import (
    UI_MODES as UI_MODES,
)
from core.config_defaults import (
    get_default_app_settings as get_default_app_settings,
)
from core.config_defaults import (
    get_default_library_output_dir as get_default_library_output_dir,
)
from core.config_defaults import (
    is_basic_ui_mode as is_basic_ui_mode,
)
from core.config_defaults import (
    is_library_book_item as is_library_book_item,
)
from core.config_defaults import (
    normalize_ui_mode as normalize_ui_mode,
)
from core.config_defaults import (
    resolve_book_output_dir as resolve_book_output_dir,
)
from core.fb2_processor import (
    DEFAULT_FILENAME_TOKENS,
    DEFAULT_LIBRARY_METADATA_POLICY,
    LEGACY_DEFAULT_FILENAME_TOKENS,
    LIBRARY_METADATA_POLICIES,
)
from core.fb2_processor import (
    DEFAULT_OUTPUT_FORMAT as DEFAULT_OUTPUT_FORMAT,
)
from core.fb2_processor import (
    DEFAULT_TITLE_TOKENS as DEFAULT_TITLE_TOKENS,
)
from core.fb2_processor import (
    build_fbc_output_name_template as build_fbc_output_name_template,
)
from core.fb2cng_yaml_config import (
    _create_yaml as _create_yaml,
)
from core.fb2cng_yaml_config import (
    _ensure_subblock as _ensure_subblock,
)
from core.fb2cng_yaml_config import (
    _insert_key_after as _insert_key_after,
)
from core.fb2cng_yaml_config import (
    _normalize_stylesheet_path as _normalize_stylesheet_path,
)
from core.fb2cng_yaml_config import (
    _to_bool as _to_bool,
)
from core.fb2cng_yaml_config import (
    _to_int as _to_int,
)
from core.fb2cng_yaml_config import (
    _yaml_val_to_str as _yaml_val_to_str,
)
from core.fb2cng_yaml_config import (
    cleanup_stale_temp_dirs as cleanup_stale_temp_dirs,
)
from core.fb2cng_yaml_config import (
    migrate_fbc_config_192 as migrate_fbc_config_192,
)
from core.fb2cng_yaml_config import (
    migrate_fbc_config_211 as migrate_fbc_config_211,
)
from core.fb2cng_yaml_config import (
    sync_settings_from_fbc_config as sync_settings_from_fbc_config,
)
from core.fb2cng_yaml_config import (
    update_fbc_config_file as update_fbc_config_file,
)
from core.fs_utils import atomic_replace as atomic_replace
from core.fs_utils import atomic_write_text as atomic_write_text
from core.i18n import LOCALE, get_theme_choices
from core.logger import get_logger, trace_action
from core.metadata_lookup import get_default_enabled_providers

KEYRING_SMTP_ACCOUNT = "smtp_password"
KEYRING_GOOGLE_BOOKS_ACCOUNT = "google_books_api_key"
KEYRING_OPDS_ACCOUNT = "opds_password"
KEYRING_COMICVINE_ACCOUNT = "comicvine_api_key"
KEYRING_METRON_ACCOUNT = "metron_password"
KEYRING_REMARKABLE_CLOUD_ACCOUNT = "remarkable_cloud_token"
KEYRING_WEBDAV_ACCOUNT = "webdav_password"
KEYRING_KOREADER_ACCOUNT = "koreader_password"
KEYRING_LAN_SERVER_ACCOUNT = "lan_server_password"
KEYRING_CLIPPER_TOKEN_ACCOUNT = "clipper_token"
KEYRING_AI_LLM_ACCOUNT = "ai_llm_api_key"
KEYRING_AI_IMAGE_ACCOUNT = "ai_image_api_key"
ALL_STATIC_KEYRING_ACCOUNTS = (
    KEYRING_SMTP_ACCOUNT,
    KEYRING_GOOGLE_BOOKS_ACCOUNT,
    KEYRING_OPDS_ACCOUNT,
    KEYRING_COMICVINE_ACCOUNT,
    KEYRING_METRON_ACCOUNT,
    KEYRING_REMARKABLE_CLOUD_ACCOUNT,
    KEYRING_WEBDAV_ACCOUNT,
    KEYRING_KOREADER_ACCOUNT,
    KEYRING_LAN_SERVER_ACCOUNT,
    KEYRING_CLIPPER_TOKEN_ACCOUNT,
    KEYRING_AI_LLM_ACCOUNT,
    KEYRING_AI_IMAGE_ACCOUNT,
)
KEYRING_VAULT_ACCOUNT = "versto_secrets_vault"
_KEYCHAIN_ACCOUNT_RE = re.compile(r"^[a-z0-9_]+$")
_KEYCHAIN_UNSAFE_CHARS = frozenset('"\\\r\n\x00')
_CLEARED_LEGACY_SECRETS: set[str] = set()
_LEGACY_FALLBACK_SUPPRESSED = False
_VAULT_LOCK = threading.RLock()
_VAULT_CACHE: dict[str, str] | None = None
_VAULT_LOADED = False
_VAULT_BACKEND_TOKEN: object = None
_VAULT_CHECKED_INDIVIDUAL: set[str] = set()

logger = get_logger("config")


def _vault_backend_token() -> tuple[bool, int | None, str]:
    """Идентификатор текущего бэкенда keyring для автоинвалидации кэша в тестах."""
    return (bool(HAS_KEYRING), id(keyring) if keyring is not None else None, sys.platform)


def _reset_secret_vault_cache() -> None:
    """Сбрасывает in-memory кэш единого хранилища секретов Keychain."""
    global _VAULT_CACHE, _VAULT_LOADED, _VAULT_BACKEND_TOKEN
    with _VAULT_LOCK:
        _VAULT_CACHE = None
        _VAULT_LOADED = False
        _VAULT_BACKEND_TOKEN = None
        _VAULT_CHECKED_INDIVIDUAL.clear()


def _is_safe_keychain_token(value: object) -> bool:
    return isinstance(value, str) and bool(value) and not any(ch in _KEYCHAIN_UNSAFE_CHARS for ch in value)


def _is_macos_native_keyring_active() -> bool:
    """Возвращает True, если на macOS активен нативный бэкенд keyring.backends.macOS.Keyring."""
    if sys.platform != "darwin" or not HAS_KEYRING or keyring is None:
        return False
    get_kr = getattr(keyring, "get_keyring", None)
    if not callable(get_kr):
        return False
    try:
        kr = get_kr()
    except Exception:
        return False
    kr_cls = type(kr)
    return kr_cls.__module__ == "keyring.backends.macOS" and kr_cls.__name__ == "Keyring"


def _macos_update_generic_password_in_place(service: str, account: str, secret: str) -> bool | None:
    """Обновляет существующую запись macOS Keychain на месте через SecItemUpdate, сохраняя её ACL.

    Возвращает:
    - True: запись обновлена на месте (ACL и partition_id сохранены);
    - False: запись ещё не существует (errSecItemNotFound), требуется первичное создание;
    - None: API недоступен или вернул иную ошибку (следует использовать стандартный путь keyring).
    """
    if not _is_macos_native_keyring_active():
        return None
    try:
        import ctypes

        from keyring.backends.macOS import api as mac_api
    except Exception as e:
        logger.debug("Не удалось загрузить macOS Security API для SecItemUpdate: %s", e)
        return None

    sec_update = getattr(mac_api._sec, "SecItemUpdate", None)
    cf_data_create = getattr(mac_api._found, "CFDataCreate", None)
    cf_release = getattr(mac_api._found, "CFRelease", None)
    if sec_update is None or cf_data_create is None:
        return None

    sec_update.restype = ctypes.c_int32
    sec_update.argtypes = (ctypes.c_void_p, ctypes.c_void_p)
    cf_data_create.restype = ctypes.c_void_p
    cf_data_create.argtypes = (ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long)
    if cf_release is not None:
        cf_release.restype = None
        cf_release.argtypes = (ctypes.c_void_p,)

    raw_bytes = str(secret).encode("utf-8")
    cf_data = cf_data_create(None, raw_bytes, len(raw_bytes))
    if not cf_data:
        return None

    query = None
    attrs = None
    try:
        query = mac_api.create_query(
            kSecClass=mac_api.k_("kSecClassGenericPassword"),
            kSecAttrService=service,
            kSecAttrAccount=account,
        )
        attrs = mac_api.create_query(
            kSecValueData=ctypes.c_void_p(cf_data),
        )
        status = int(sec_update(query, attrs))
    except Exception as e:
        logger.debug("Ошибка вызова SecItemUpdate для %s/%s: %s", service, account, e)
        return None
    finally:
        if cf_release is not None:
            for ref in (attrs, query, cf_data):
                if ref:
                    try:
                        cf_release(ref)
                    except Exception as rel_err:
                        logger.debug("Ошибка освобождения CF-объекта после SecItemUpdate: %s", rel_err)

    if status == 0:
        return True
    if status == mac_api.error.item_not_found:
        return False
    logger.debug("SecItemUpdate для %s/%s вернул OSStatus=%d; переход на стандартный путь keyring", service, account, status)
    return None


def _raw_save_secret_to_service(account: str, secret: str, target_service: str) -> bool:
    """Низкоуровневая запись/удаление одной записи в keyring или системной связке ключей macOS."""
    if not _is_safe_keychain_token(account) or not _is_safe_keychain_token(target_service):
        logger.warning("Отклонена небезопасная пара account/service для Keychain: %r / %r", account, target_service)
        return False
    if HAS_KEYRING and keyring is not None:
        try:
            if secret:
                if _macos_update_generic_password_in_place(target_service, account, secret) is True:
                    return True
                keyring.set_password(target_service, account, secret)
            else:
                try:
                    keyring.delete_password(target_service, account)
                except Exception as e:
                    logger.debug("Не удалось удалить пароль из keyring для %s: %s", account, e)
            return True
        except Exception as e:
            logger.warning("Ошибка сохранения секрета (%s) в keyring: %s", account, e)
            if sys.platform != "darwin":
                return False
    if sys.platform == "darwin":
        try:
            if secret:
                sec_hex = str(secret).encode("utf-8").hex()
                cmd_line = (
                    f'add-generic-password -U -a "{account}" '
                    f'-s "{target_service}" -X {sec_hex}\n'
                )
                res = subprocess.run(
                    ["security", "-i"],
                    input=cmd_line,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    capture_output=True,
                    check=True,
                    timeout=5,
                )
                stderr_txt = (res.stderr or "").strip()
                if stderr_txt and "error" in stderr_txt.lower():
                    logger.warning("security -i вернул ошибку при сохранении секрета (%s): %s", account, stderr_txt)
                    return False
            else:
                subprocess.run(
                    ["security", "delete-generic-password", "-a", account, "-s", target_service],
                    capture_output=True,
                    timeout=5,
                )
            return True
        except subprocess.TimeoutExpired:
            logger.warning("Таймаут сохранения секрета (%s) в Keychain macOS", account)
            return False
        except Exception as e:
            logger.warning("Ошибка сохранения секрета (%s) в Keychain macOS: %s", account, e)
            return False
    return False


def _raw_load_secret_from_service(account: str, service_name: str):
    """Низкоуровневое чтение одной записи из конкретного сервиса keyring / macOS Keychain."""
    if not _is_safe_keychain_token(account) or not _is_safe_keychain_token(service_name):
        return None
    if HAS_KEYRING and keyring is not None:
        try:
            val = keyring.get_password(service_name, account)
            return val or ""
        except Exception as exc:
            logger.debug("Не удалось прочитать секрет %s из keyring: %s", account, exc)
            if sys.platform != "darwin":
                return None
    if sys.platform == "darwin":
        try:
            res = subprocess.run(
                ["security", "find-generic-password", "-a", account, "-s", service_name, "-w"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
            )
            if res.returncode == 0:
                return res.stdout.rstrip("\r\n")
            return ""
        except subprocess.TimeoutExpired:
            logger.warning("Таймаут чтения секрета (%s) из Keychain macOS", account)
        except Exception as e:
            logger.debug("Ошибка чтения секрета из macOS Keychain для %s: %s", account, e)
    return None


def _load_secret_from_service(account, service_name):
    """Читает секрет из конкретного сервиса keyring / macOS Keychain."""
    return _raw_load_secret_from_service(account, service_name)


def _ensure_vault_loaded_unlocked() -> tuple[dict[str, str], bool]:
    """Загружает единый JSON-контейнер секретов из KEYRING_SERVICE (вызывать под _VAULT_LOCK)."""
    global _VAULT_CACHE, _VAULT_LOADED, _VAULT_BACKEND_TOKEN
    token = _vault_backend_token()
    if _VAULT_LOADED and _VAULT_BACKEND_TOKEN == token and _VAULT_CACHE is not None:
        return _VAULT_CACHE, True
    if _VAULT_BACKEND_TOKEN != token:
        _VAULT_CHECKED_INDIVIDUAL.clear()

    raw = _raw_load_secret_from_service(KEYRING_VAULT_ACCOUNT, KEYRING_SERVICE)
    if raw is None:
        return {}, False
    parsed_vault: dict[str, str] = {}
    if raw:
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict):
                for k, v in obj.items():
                    if isinstance(k, str) and _KEYCHAIN_ACCOUNT_RE.fullmatch(k) and isinstance(v, str) and v:
                        parsed_vault[k] = v
            else:
                logger.warning("Некорректный формат контейнера секретов %s (ожидался JSON-объект)", KEYRING_VAULT_ACCOUNT)
        except Exception as e:
            logger.warning("Не удалось разобрать JSON-контейнер секретов %s: %s", KEYRING_VAULT_ACCOUNT, e)
    _VAULT_CACHE = parsed_vault
    _VAULT_LOADED = True
    _VAULT_BACKEND_TOKEN = token
    return _VAULT_CACHE, True


def _persist_secret_vault_unlocked(vault: dict[str, str]) -> bool:
    """Сохраняет единый JSON-контейнер секретов в KEYRING_SERVICE (вызывать под _VAULT_LOCK)."""
    global _VAULT_CACHE, _VAULT_LOADED, _VAULT_BACKEND_TOKEN
    payload = json.dumps(vault, ensure_ascii=False, sort_keys=True, separators=(",", ":")) if vault else ""
    if not _raw_save_secret_to_service(KEYRING_VAULT_ACCOUNT, payload, KEYRING_SERVICE):
        return False
    _VAULT_CACHE = dict(vault)
    _VAULT_LOADED = True
    _VAULT_BACKEND_TOKEN = _vault_backend_token()
    return True


def _save_secret_secure(account, secret, *, service=None):
    """Сохраняет секрет в едином Keychain-контейнере (или напрямую при явном service=)."""
    if not isinstance(account, str) or not _KEYCHAIN_ACCOUNT_RE.fullmatch(account):
        logger.warning("Отклонён некорректный идентификатор аккаунта секрета: %r", account)
        return False
    target_service = str(service or KEYRING_SERVICE)
    if service is None or target_service == KEYRING_SERVICE:
        if secret:
            _CLEARED_LEGACY_SECRETS.discard(account)
        else:
            _CLEARED_LEGACY_SECRETS.add(account)

    if service is not None:
        ok = _raw_save_secret_to_service(account, str(secret or ""), target_service)
        if ok and target_service == KEYRING_SERVICE and account == KEYRING_VAULT_ACCOUNT:
            _reset_secret_vault_cache()
        return ok

    secret_str = str(secret or "")
    with _VAULT_LOCK:
        vault, loaded = _ensure_vault_loaded_unlocked()
        if not loaded:
            return False
        prev_val = vault.get(account, "")
        if secret_str == prev_val:
            return True
        new_vault = dict(vault)
        if secret_str:
            new_vault[account] = secret_str
        else:
            new_vault.pop(account, None)
        if not _persist_secret_vault_unlocked(new_vault):
            return False
        if not secret_str:
            _raw_save_secret_to_service(account, "", KEYRING_SERVICE)
        return True


def _load_secret_secure(account, *, service=None, allow_legacy_fallback=True):
    """Загружает секрет из единого Keychain-контейнера с авто-миграцией отдельных записей и fallback из FBC_GUI."""
    if not isinstance(account, str) or not _KEYCHAIN_ACCOUNT_RE.fullmatch(account):
        return None
    if service is not None:
        return _raw_load_secret_from_service(account, str(service))

    with _VAULT_LOCK:
        vault, loaded = _ensure_vault_loaded_unlocked()
        if not loaded:
            return None
        if account in vault:
            return vault[account]
        if account not in _VAULT_CHECKED_INDIVIDUAL:
            _VAULT_CHECKED_INDIVIDUAL.add(account)
            individual_val = _raw_load_secret_from_service(account, KEYRING_SERVICE)
            if individual_val:
                new_vault = dict(vault)
                new_vault[account] = individual_val
                if _persist_secret_vault_unlocked(new_vault):
                    _raw_save_secret_to_service(account, "", KEYRING_SERVICE)
                return individual_val

    if (
        allow_legacy_fallback
        and not _LEGACY_FALLBACK_SUPPRESSED
        and account not in _CLEARED_LEGACY_SECRETS
        and LEGACY_KEYRING_SERVICE
        and LEGACY_KEYRING_SERVICE != KEYRING_SERVICE
    ):
        legacy_val = _raw_load_secret_from_service(account, LEGACY_KEYRING_SERVICE)
        if legacy_val:
            return legacy_val
    return ""


def _save_smtp_password_secure(password):
    """Сохраняет SMTP-пароль в keyring или системной связке ключей macOS (без передачи пароля в argv)."""
    return _save_secret_secure(KEYRING_SMTP_ACCOUNT, password)


def _load_smtp_password_secure():
    """Загружает SMTP-пароль из keyring или системной связке ключей macOS."""
    return _load_secret_secure(KEYRING_SMTP_ACCOUNT)


def _save_google_books_key_secure(api_key):
    """Сохраняет API-ключ Google Books в keyring или системной связке ключей macOS."""
    return _save_secret_secure(KEYRING_GOOGLE_BOOKS_ACCOUNT, api_key)


def _load_google_books_key_secure():
    """Загружает API-ключ Google Books из keyring или системной связке ключей macOS."""
    return _load_secret_secure(KEYRING_GOOGLE_BOOKS_ACCOUNT)


def _save_opds_password_secure(password):
    """Сохраняет пароль OPDS в keyring или системной связке ключей macOS."""
    return _save_secret_secure(KEYRING_OPDS_ACCOUNT, password)


def _load_opds_password_secure():
    """Загружает пароль OPDS из keyring или системной связке ключей macOS."""
    return _load_secret_secure(KEYRING_OPDS_ACCOUNT)


def is_secure_password_storage_available():
    """Проверяет, доступно ли системное защищённое хранилище для секретов (keyring или Keychain macOS)."""
    if HAS_KEYRING and keyring is not None:
        try:
            kr = keyring.get_keyring()
            kr_name = type(kr).__name__.lower()
            if "fail" not in kr_name and "null" not in kr_name:
                return True
        except Exception as e:
            logger.debug("Проверка доступности keyring завершилась ошибкой: %s", e)
    if sys.platform == "darwin":
        return True
    return False


_LAST_PLAINTEXT_SECRET_FIELDS = ()


def get_last_plaintext_secret_fields():
    """Возвращает кортеж имён секретных полей, которые не удалось сохранить в защищённое хранилище (оставлены только в памяти сессии)."""
    return _LAST_PLAINTEXT_SECRET_FIELDS


def get_ai_secret_value(app_settings, field_name, env_var=""):
    """Возвращает API-ключ AI из настроек (keyring) или переменной окружения (для Headless Linux/Docker)."""
    val = str((app_settings or {}).get(field_name) or "").strip()
    if val:
        return val
    if isinstance(env_var, (tuple, list)):
        for name in env_var:
            if name:
                env_val = str(os.environ.get(name) or "").strip()
                if env_val:
                    return env_val
        return ""
    if env_var:
        return str(os.environ.get(env_var) or "").strip()
    return ""


def save_app_settings(settings_path, app_settings):
    with trace_action(logger, "settings.save", path=settings_path, keys=len(app_settings or {})):
        return _save_app_settings_impl(settings_path, app_settings)


def _save_app_settings_impl(settings_path, app_settings):
    global _LAST_PLAINTEXT_SECRET_FIELDS
    data_to_save = dict(app_settings)
    unsaved_fields = []
    for field_name, saver_fn, label in (
        ("smtp_password", _save_smtp_password_secure, "SMTP-пароль"),
        ("google_books_api_key", _save_google_books_key_secure, "API-ключ Google Books"),
        ("opds_password", _save_opds_password_secure, "пароль OPDS"),
        ("comicvine_api_key", lambda s: _save_secret_secure(KEYRING_COMICVINE_ACCOUNT, s), "API-ключ ComicVine"),
        ("metron_password", lambda s: _save_secret_secure(KEYRING_METRON_ACCOUNT, s), "пароль Metron"),
        ("remarkable_cloud_token", lambda s: _save_secret_secure(KEYRING_REMARKABLE_CLOUD_ACCOUNT, s), "токен reMarkable Cloud"),
        ("webdav_password", lambda s: _save_secret_secure(KEYRING_WEBDAV_ACCOUNT, s), "пароль WebDAV"),
        ("koreader_password", lambda s: _save_secret_secure(KEYRING_KOREADER_ACCOUNT, s), "пароль KOReader"),
        ("lan_server_password", lambda s: _save_secret_secure(KEYRING_LAN_SERVER_ACCOUNT, s), "пароль LAN-сервера"),
        ("clipper_token", lambda s: _save_secret_secure(KEYRING_CLIPPER_TOKEN_ACCOUNT, s), "токен веб-клиппера"),
        ("ai_llm_api_key", lambda s: _save_secret_secure(KEYRING_AI_LLM_ACCOUNT, s), "API-ключ LLM"),
        ("ai_image_api_key", lambda s: _save_secret_secure(KEYRING_AI_IMAGE_ACCOUNT, s), "API-ключ генератора изображений"),
    ):
        secret_val = data_to_save.get(field_name, "")
        saved_secure = saver_fn(secret_val)
        # Никогда не записываем секреты в открытом виде в settings.json
        data_to_save[field_name] = ""
        if not saved_secure and secret_val:
            unsaved_fields.append(field_name)
            logger.warning(
                "Защищённое хранилище секретов (keyring) недоступно; %s оставлен только в памяти сессии и не записан в settings.json",
                label,
            )
    existing_cleared = data_to_save.get("cleared_legacy_secrets")
    merged_cleared = {
        str(a) for a in (existing_cleared if isinstance(existing_cleared, list) else ())
        if isinstance(a, str) and _KEYCHAIN_ACCOUNT_RE.fullmatch(a)
    }
    merged_cleared.update(_CLEARED_LEGACY_SECRETS)
    if merged_cleared:
        data_to_save["cleared_legacy_secrets"] = sorted(merged_cleared)
    elif "cleared_legacy_secrets" in data_to_save:
        data_to_save["cleared_legacy_secrets"] = []
    raw_online = data_to_save.get("online_libraries")
    if isinstance(raw_online, list):
        from core.online_libraries.models import strip_secret_fields

        data_to_save["online_libraries"] = [
            strip_secret_fields(entry) for entry in raw_online if isinstance(entry, dict)
        ]
    raw_plugin_settings = data_to_save.get("plugin_settings")
    if isinstance(raw_plugin_settings, dict):
        from core.online_libraries.models import strip_secret_fields

        cleaned_ps: dict[str, dict] = {}
        for pid, val in raw_plugin_settings.items():
            clean_pid = str(pid or "").strip().lower()
            if clean_pid and isinstance(val, dict):
                cleaned_ps[clean_pid] = strip_secret_fields(val)
        data_to_save["plugin_settings"] = cleaned_ps
    _LAST_PLAINTEXT_SECRET_FIELDS = tuple(unsaved_fields)
    try:
        payload = json.dumps(data_to_save, ensure_ascii=False, indent=2)
        atomic_write_text(settings_path, payload)
        return True
    except Exception as e:
        logger.exception("Ошибка сохранения settings.json (%s): %s", settings_path, e)
        return False


_LEGACY_SECRET_BACKUP_RE = re.compile(
    r'("(?:smtp_password|google_books_api_key|opds_password|comicvine_api_key|metron_password|'
    r'remarkable_cloud_token|webdav_password|koreader_password|lan_server_password|clipper_token|'
    r'ai_llm_api_key|ai_image_api_key|password|api_key|token|access_token|refresh_token)"'
    r'\s*:\s*")([^"\\]*(?:\\.[^"\\]*)*)(")',
    re.IGNORECASE,
)


def _backup_corrupt_settings_file(settings_path: str) -> str:
    """Создаёт .corrupt.<ts>.bak с правами 0o600 (POSIX) и маскированием legacy-секретов."""
    ts = int(time.time())
    backup_path = f"{settings_path}.corrupt.{ts}.bak"
    counter = 1
    while os.path.exists(backup_path):
        backup_path = f"{settings_path}.corrupt.{ts}.{counter}.bak"
        counter += 1
    with open(settings_path, "rb") as src_fh:
        raw_bytes = src_fh.read()
    redacted_text = _LEGACY_SECRET_BACKUP_RE.sub(r"\1[REDACTED]\3", raw_bytes.decode("utf-8", errors="replace"))
    out_bytes = redacted_text.encode("utf-8")
    if os.name != "nt":
        fd = os.open(backup_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "wb") as dst_fh:
                dst_fh.write(out_bytes)
                dst_fh.flush()
                try:
                    os.fsync(dst_fh.fileno())
                except OSError:
                    pass
        except Exception:
            try:
                os.remove(backup_path)
            except OSError:
                pass
            raise
        try:
            os.chmod(backup_path, 0o600)
        except OSError:
            pass
    else:
        with open(backup_path, "wb") as dst_fh:
            dst_fh.write(out_bytes)
            dst_fh.flush()
    return backup_path


def load_app_settings(settings_path, app_settings):
    with trace_action(logger, "settings.load", path=settings_path) as tr:
        res = _load_app_settings_impl(settings_path, app_settings)
        tr.set(keys=len(app_settings or {}))
        return res


def _load_app_settings_impl(settings_path, app_settings):
    if os.path.exists(settings_path):
        try:
            with open(settings_path, encoding="utf-8-sig") as f:
                data = json.load(f)
            if isinstance(data, dict):
                app_settings.update(data)
            else:
                raise ValueError("settings.json root is not a JSON object")
        except Exception as e:
            logger.warning("Повреждённый settings.json (%s): %s; создаётся резервная копия", settings_path, e)
            try:
                _backup_corrupt_settings_file(settings_path)
            except Exception as bak_err:
                logger.warning("Не удалось создать резервную копию %s: %s", settings_path, bak_err)
        raw_cleared = app_settings.get("cleared_legacy_secrets")
        if isinstance(raw_cleared, list):
            for acc in raw_cleared:
                if isinstance(acc, str) and _KEYCHAIN_ACCOUNT_RE.fullmatch(acc):
                    _CLEARED_LEGACY_SECRETS.add(acc)
        keyring_already_migrated = False
        marker_fp = os.path.join(os.path.dirname(os.path.abspath(settings_path)), ".migrated_from_fbc_gui.json")
        if os.path.isfile(marker_fp):
            try:
                with open(marker_fp, encoding="utf-8") as mfh:
                    mdata = json.load(mfh)
                if isinstance(mdata, dict) and bool(mdata.get("keyring_migrated")):
                    keyring_already_migrated = True
            except (OSError, ValueError) as exc:
                logger.debug("Не удалось прочитать маркер миграции %s: %s", marker_fp, exc)
        global _LEGACY_FALLBACK_SUPPRESSED
        prev_suppressed = _LEGACY_FALLBACK_SUPPRESSED
        _LEGACY_FALLBACK_SUPPRESSED = keyring_already_migrated
        changed = False
        try:
            for field_name, saver_fn, loader_fn, label in (
                ("smtp_password", _save_smtp_password_secure, _load_smtp_password_secure, "SMTP-пароль"),
                ("google_books_api_key", _save_google_books_key_secure, _load_google_books_key_secure, "API-ключ Google Books"),
                ("opds_password", _save_opds_password_secure, _load_opds_password_secure, "пароль OPDS"),
                ("comicvine_api_key", lambda s: _save_secret_secure(KEYRING_COMICVINE_ACCOUNT, s), lambda: _load_secret_secure(KEYRING_COMICVINE_ACCOUNT), "API-ключ ComicVine"),
                ("metron_password", lambda s: _save_secret_secure(KEYRING_METRON_ACCOUNT, s), lambda: _load_secret_secure(KEYRING_METRON_ACCOUNT), "пароль Metron"),
                ("remarkable_cloud_token", lambda s: _save_secret_secure(KEYRING_REMARKABLE_CLOUD_ACCOUNT, s), lambda: _load_secret_secure(KEYRING_REMARKABLE_CLOUD_ACCOUNT), "токен reMarkable Cloud"),
                ("webdav_password", lambda s: _save_secret_secure(KEYRING_WEBDAV_ACCOUNT, s), lambda: _load_secret_secure(KEYRING_WEBDAV_ACCOUNT), "пароль WebDAV"),
                ("koreader_password", lambda s: _save_secret_secure(KEYRING_KOREADER_ACCOUNT, s), lambda: _load_secret_secure(KEYRING_KOREADER_ACCOUNT), "пароль KOReader"),
                ("lan_server_password", lambda s: _save_secret_secure(KEYRING_LAN_SERVER_ACCOUNT, s), lambda: _load_secret_secure(KEYRING_LAN_SERVER_ACCOUNT), "пароль LAN-сервера"),
                ("clipper_token", lambda s: _save_secret_secure(KEYRING_CLIPPER_TOKEN_ACCOUNT, s), lambda: _load_secret_secure(KEYRING_CLIPPER_TOKEN_ACCOUNT), "токен веб-клиппера"),
                ("ai_llm_api_key", lambda s: _save_secret_secure(KEYRING_AI_LLM_ACCOUNT, s), lambda: _load_secret_secure(KEYRING_AI_LLM_ACCOUNT), "API-ключ LLM"),
                ("ai_image_api_key", lambda s: _save_secret_secure(KEYRING_AI_IMAGE_ACCOUNT, s), lambda: _load_secret_secure(KEYRING_AI_IMAGE_ACCOUNT), "API-ключ генератора изображений"),
            ):
                legacy_val = app_settings.get(field_name, "")
                if legacy_val:
                    if saver_fn(legacy_val):
                        changed = True
                    else:
                        logger.warning(
                            "Не удалось перенести legacy-секрет (%s) в защищённое хранилище; "
                            "значение удаляется из settings.json и остаётся только в памяти текущей сессии",
                            label,
                        )
                        # Перезаписываем settings.json, чтобы не оставлять plaintext-секрет молча на диске
                        changed = True
                else:
                    sec_val = loader_fn()
                    if sec_val:
                        app_settings[field_name] = sec_val
        finally:
            _LEGACY_FALLBACK_SUPPRESSED = prev_suppressed
        raw_provs = app_settings.get("metadata_providers")
        if not isinstance(raw_provs, list):
            eff_lang = app_settings.get("language") or LOCALE.detect_system_language()
            app_settings["metadata_providers"] = list(get_default_enabled_providers(eff_lang))
            changed = True
        raw_watch = app_settings.get("watch_folders")
        if not isinstance(raw_watch, list):
            app_settings["watch_folders"] = []
            changed = True
        raw_online_libs = app_settings.get("online_libraries")
        if not isinstance(raw_online_libs, list):
            app_settings["online_libraries"] = []
            changed = True
        else:
            from core.online_libraries.models import strip_secret_fields

            cleaned_online = [strip_secret_fields(e) for e in raw_online_libs if isinstance(e, dict)]
            if cleaned_online != raw_online_libs:
                app_settings["online_libraries"] = cleaned_online
                changed = True
        if not isinstance(app_settings.get("online_libraries_dir"), str):
            app_settings["online_libraries_dir"] = ""
            changed = True
        raw_online_tpl = app_settings.get("online_libraries_path_template")
        if (
            not isinstance(raw_online_tpl, str)
            or not raw_online_tpl.strip()
            or raw_online_tpl.strip() == LEGACY_DEFAULT_ONLINE_PATH_TEMPLATE
        ):
            app_settings["online_libraries_path_template"] = DEFAULT_ONLINE_PATH_TEMPLATE
            changed = True
        if str(app_settings.get("online_libraries_sidebar_collapsed", "false")).strip().lower() not in ("true", "false"):
            app_settings["online_libraries_sidebar_collapsed"] = "false"
            changed = True
        raw_active_src = app_settings.get("online_libraries_active_source", "")
        if not isinstance(raw_active_src, str):
            app_settings["online_libraries_active_source"] = ""
            changed = True
        elif raw_active_src != raw_active_src.strip():
            app_settings["online_libraries_active_source"] = raw_active_src.strip()
            changed = True
        raw_plugins_en = str(app_settings.get("plugins_enabled", "false")).strip().lower()
        norm_plugins_en = "true" if raw_plugins_en in ("true", "1", "yes") else "false"
        if app_settings.get("plugins_enabled") != norm_plugins_en:
            app_settings["plugins_enabled"] = norm_plugins_en
            changed = True
        for list_key in ("plugins_disabled", "plugins_approved"):
            raw_list = app_settings.get(list_key)
            if not isinstance(raw_list, list):
                app_settings[list_key] = []
                changed = True
            else:
                cleaned_list: list[str] = []
                seen_items: set[str] = set()
                for item in raw_list:
                    clean_item = str(item or "").strip().lower()
                    if clean_item and clean_item not in seen_items:
                        cleaned_list.append(clean_item)
                        seen_items.add(clean_item)
                if cleaned_list != raw_list:
                    app_settings[list_key] = cleaned_list
                    changed = True
        raw_plugin_settings = app_settings.get("plugin_settings")
        if not isinstance(raw_plugin_settings, dict):
            app_settings["plugin_settings"] = {}
            changed = True
        else:
            from core.online_libraries.models import strip_secret_fields

            cleaned_ps = {}
            for pid, val in raw_plugin_settings.items():
                clean_pid = str(pid or "").strip().lower()
                if clean_pid and isinstance(val, dict):
                    cleaned_ps[clean_pid] = strip_secret_fields(val)
            if cleaned_ps != raw_plugin_settings:
                app_settings["plugin_settings"] = cleaned_ps
                changed = True
        raw_lib_meta_policy = str(app_settings.get("library_metadata_policy", DEFAULT_LIBRARY_METADATA_POLICY)).strip().lower()
        if raw_lib_meta_policy not in LIBRARY_METADATA_POLICIES:
            app_settings["library_metadata_policy"] = DEFAULT_LIBRARY_METADATA_POLICY
            changed = True
        elif raw_lib_meta_policy != app_settings.get("library_metadata_policy"):
            app_settings["library_metadata_policy"] = raw_lib_meta_policy
            changed = True
        raw_hidden_cols = app_settings.get("converter_hidden_columns")
        if not isinstance(raw_hidden_cols, list):
            app_settings["converter_hidden_columns"] = []
            changed = True
        raw_bindings = app_settings.get("device_preset_bindings")
        if not isinstance(raw_bindings, dict):
            app_settings["device_preset_bindings"] = {}
            changed = True
        else:
            cleaned_bindings = {
                str(k).strip(): str(v).strip()
                for k, v in raw_bindings.items()
                if str(k or "").strip() and str(v or "").strip()
            }
            if cleaned_bindings != raw_bindings:
                app_settings["device_preset_bindings"] = cleaned_bindings
                changed = True
        for layout_key in (
            "window_geometry",
            "converter_header_state",
            "converter_splitter_state",
            "library_main_splitter_state",
            "library_right_splitter_state",
            "styles_preview_splitter_state",
            "feeds_splitter_state",
        ):
            if not isinstance(app_settings.get(layout_key), str):
                app_settings[layout_key] = ""
                changed = True
        for feeds_bool_key, default_val in (
            ("feeds_left_panel_collapsed", "false"),
            ("feeds_right_panel_collapsed", "false"),
            ("feeds_stream_visible", "true"),
            ("feeds_auto_refresh_enabled", "true"),
        ):
            raw_fb = str(app_settings.get(feeds_bool_key, default_val)).strip().lower()
            norm_fb = "true" if raw_fb in ("true", "1", "yes") else "false"
            if app_settings.get(feeds_bool_key) != norm_fb:
                app_settings[feeds_bool_key] = norm_fb
                changed = True
        try:
            raw_scale = int(str(app_settings.get("feeds_reader_font_scale", "100")).strip().rstrip("%"))
        except (TypeError, ValueError):
            raw_scale = 100
        clamped_scale = str(max(80, min(160, raw_scale)))
        if str(app_settings.get("feeds_reader_font_scale", "")) != clamped_scale:
            app_settings["feeds_reader_font_scale"] = clamped_scale
            changed = True
        if (
            app_settings.get("filename_mode", "default") == "default"
            and app_settings.get("filename_tokens") == LEGACY_DEFAULT_FILENAME_TOKENS
        ):
            app_settings["filename_tokens"] = [dict(t) for t in DEFAULT_FILENAME_TOKENS]
            changed = True
        if app_settings.get("title_template_mode") not in ("filename", "custom"):
            app_settings["title_template_mode"] = "filename"
            changed = True
        valid_keys = {val for _, val in get_theme_choices()}
        raw_theme = app_settings.get("theme", "Modern")
        if raw_theme in ("Auto", "Авто"):
            if app_settings.get("theme_mode") not in ("auto", "light", "dark"):
                app_settings["theme_mode"] = "auto"
            fam = app_settings.get("theme_family", "Modern")
            app_settings["theme"] = fam if fam in valid_keys else "Modern"
            changed = True
        elif raw_theme in ("Midnight", "macOS Dark", "Tuck Midnight") and "theme_mode" not in app_settings:
            app_settings["theme_mode"] = "dark"
            app_settings["theme_family"] = "Golden"
            changed = True
        elif raw_theme in ("Light", "macOS Light") and "theme_mode" not in app_settings:
            app_settings["theme_mode"] = "light"
            app_settings["theme_family"] = "Golden"
            changed = True
        elif raw_theme == "Nordic Slate":
            app_settings["theme_family"] = "Modern"
            changed = True

        mapped_theme = LEGACY_THEME_MAP.get(app_settings.get("theme", "Modern"), app_settings.get("theme", "Modern"))
        if mapped_theme not in valid_keys:
            mapped_theme = app_settings.get("theme_family") if app_settings.get("theme_family") in valid_keys else "Modern"
        if mapped_theme != app_settings.get("theme"):
            app_settings["theme"] = mapped_theme
            changed = True

        if app_settings.get("theme_family") not in valid_keys:
            app_settings["theme_family"] = mapped_theme if mapped_theme in valid_keys else "Modern"
            changed = True
        if app_settings.get("theme_mode") not in ("auto", "light", "dark"):
            app_settings["theme_mode"] = "auto"
            changed = True

        norm_ui_mode = normalize_ui_mode(app_settings.get("ui_mode"), default=UI_MODE_STUDIO)
        if app_settings.get("ui_mode") != norm_ui_mode:
            app_settings["ui_mode"] = norm_ui_mode
            changed = True
        raw_onboard = str(app_settings.get("onboarding_completed", "false")).strip().lower()
        norm_onboard = "true" if raw_onboard in ("true", "1", "yes") else "false"
        if app_settings.get("onboarding_completed") != norm_onboard:
            app_settings["onboarding_completed"] = norm_onboard
            changed = True
        for fbc_str_key in ("fbc_suppressed_mismatch", "fbc_custom_path"):
            raw_fbc_val = app_settings.get(fbc_str_key, "")
            if not isinstance(raw_fbc_val, str):
                app_settings[fbc_str_key] = ""
                changed = True
            elif raw_fbc_val != raw_fbc_val.strip():
                app_settings[fbc_str_key] = raw_fbc_val.strip()
                changed = True

        available_langs = {code for _, code in LOCALE.discover_locales()}
        lang = app_settings.get("language", "")
        if not lang or lang not in available_langs:
            app_settings["language"] = LOCALE.detect_system_language()
            changed = True

        if changed:
            save_app_settings(settings_path, app_settings)
    else:
        detected_lang = LOCALE.detect_system_language()
        app_settings["language"] = detected_lang
        app_settings["metadata_providers"] = list(get_default_enabled_providers(detected_lang))
        save_app_settings(settings_path, app_settings)
