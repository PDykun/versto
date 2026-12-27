import copy
import json
import os
import re
import threading

from core.config import DEVICE_PROFILES, atomic_write_text
from core.css_styles import CUSTOM_CSS_MARKER, sanitize_custom_css, sanitize_preset_css
from core.device_sync import DEVICE_SYNC_MODES
from core.fs_utils import WIN_RESERVED_NAMES
from core.logger import get_logger
from core.vignettes import (
    VIGNETTE_PACK_CUSTOM,
    VIGNETTE_PACK_NONE,
    VIGNETTE_PACK_SLOTS,
    normalize_vignettes_map,
)

logger = get_logger("presets")

PRESET_SCHEMA_VERSION = 1
PRESET_FILE_EXT = ".verstopreset.json"
LEGACY_PRESET_FILE_EXT = ".fbcpreset.json"
ALL_PRESET_FILE_EXTS = (PRESET_FILE_EXT, LEGACY_PRESET_FILE_EXT)
MAX_PRESET_FILE_BYTES = 2 * 1024 * 1024  # 2 MB


# Только переносимые настройки конвертации и стилей (без SMTP, паролей, путей и UI-предпочтений)
PRESET_SETTING_KEYS = (
    "device_profile",
    "device_sync_mode",
    "output_format",
    "screen_width",
    "screen_height",
    "screen_dpi",
    "footnotes_mode",
    "insert_soft_hyphen",
    "file_name_transliterate",
    "meta_transliterate",
    "dropcaps_enable",
    "text_transform_speech",
    "text_transform_dashes",
    "text_transform_dialogue",
    "annotation_enable",
    "annotation_in_toc",
    "toc_type",
    "toc_page_placement",
    "toc_include_untitled",
    "page_map_enable",
    "page_map_size",
    "page_map_adobe_de",
    "fix_zip",
    "open_from_cover",
    "cover_generate",
    "no_cover",
    "filename_mode",
    "filename_tokens",
    "title_template_mode",
    "title_template_tokens",
    "azw3_compression",
    "kfx_compression",
    "azw3_apnx",
    "markdown_images",
    "raster_format",
    "rasterize_svg",
    "remove_transparency",
    "image_scale_factor",
    "optimize_images",
    "jpeg_quality_level",
    "baseline_jpeg",
    "fit_to_screen",
    "grayscale",
    "image_color_profile",
    "image_color_profile_custom",
    "cover_resize",
    "css_ui_state",
    "cover_studio_spec",
    "vignettes_enabled",
    "vignettes_pack",
    "vignettes_slots",
)


def slugify_preset_name(name):
    """Преобразует название пресета в безопасное имя файла для Windows и macOS."""
    raw = str(name or "").strip()
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", raw)
    cleaned = re.sub(r"\s+", "_", cleaned).strip("._ ")[:80]
    if cleaned.upper() in WIN_RESERVED_NAMES:
        cleaned = f"{cleaned}_"
    return cleaned or "preset"


def is_preset_filename(filename):
    """Возвращает True, если файл имеет расширение пресета Versto или legacy FBC GUI."""
    low = str(filename or "").lower()
    return any(low.endswith(ext) for ext in ALL_PRESET_FILE_EXTS)


def strip_preset_ext(filename):
    """Удаляет расширение пресета (.verstopreset.json / .fbcpreset.json / .json) из имени файла."""
    raw = str(filename or "")
    low = raw.lower()
    for ext in ALL_PRESET_FILE_EXTS:
        if low.endswith(ext):
            return raw[: -len(ext)]
    if low.endswith(".json"):
        return raw[:-5]
    return raw


def _sanitize_cover_studio_spec(val):
    """Валидирует и нормализует словарь настроек Cover Studio через CoverSpec."""
    if not isinstance(val, dict) or not val:
        return None
    from core.cover_studio import CoverSpec

    return CoverSpec.from_dict(val).to_dict()


def extract_preset_settings(app_settings):
    """Извлекает из app_settings только переносимые ключи пресета (без SMTP, путей и темы)."""
    result = {}
    if not isinstance(app_settings, dict):
        return result
    fn_mode = app_settings.get("filename_mode")
    title_mode = app_settings.get("title_template_mode")
    for key in PRESET_SETTING_KEYS:
        if key not in app_settings:
            continue
        if key == "filename_tokens" and fn_mode != "custom":
            continue
        if key == "title_template_tokens" and title_mode != "custom":
            continue
        val = app_settings[key]
        if key == "device_sync_mode":
            norm_mode = str(val or "").strip().lower()
            if norm_mode not in DEVICE_SYNC_MODES:
                continue
            result[key] = norm_mode
            continue
        if key == "css_ui_state" and not isinstance(val, dict):
            continue
        if key == "image_color_profile_custom":
            if not isinstance(val, dict) or not val:
                continue
        if key == "cover_studio_spec":
            sanitized = _sanitize_cover_studio_spec(val)
            if sanitized is None:
                continue
            result[key] = sanitized
            continue
        if key == "vignettes_enabled":
            is_on = val if isinstance(val, bool) else str(val or "").strip().lower() in ("true", "1", "yes")
            result[key] = "true" if is_on else "false"
            continue
        if key == "vignettes_pack":
            pack = str(val or "").strip().lower()
            valid_packs = set(VIGNETTE_PACK_SLOTS.keys()) | {VIGNETTE_PACK_CUSTOM}
            result[key] = pack if pack in valid_packs else VIGNETTE_PACK_NONE
            continue
        if key == "vignettes_slots":
            if not isinstance(val, dict):
                continue
            result[key] = normalize_vignettes_map(val)
            continue
        if key in ("filename_tokens", "title_template_tokens") and not isinstance(val, list):
            continue
        result[key] = copy.deepcopy(val)
    return result


def build_preset_payload(name, app_settings, css_content=""):
    clean_name = str(name or "").strip() or "Preset"
    return {
        "schema_version": PRESET_SCHEMA_VERSION,
        "name": clean_name,
        "settings": extract_preset_settings(app_settings),
        "css_content": sanitize_preset_css(css_content),
    }


def load_preset_file(filepath):
    """Загружает и валидирует файл пресета (.verstopreset.json или legacy .fbcpreset.json)."""
    if os.path.getsize(filepath) > MAX_PRESET_FILE_BYTES:
        raise ValueError(f"Preset file exceeds maximum allowed size ({MAX_PRESET_FILE_BYTES} bytes)")
    with open(filepath, encoding="utf-8-sig") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError("Preset file must contain a JSON object")
    settings = data.get("settings")
    if settings is not None and not isinstance(settings, dict):
        raise ValueError("Preset 'settings' field must be an object")
    if not settings and not data.get("css_content"):
        raise ValueError("Preset file contains neither settings nor CSS content")

    fallback_name = strip_preset_ext(os.path.basename(filepath))

    clean_settings = extract_preset_settings(settings or {})
    clean_css = sanitize_preset_css(data.get("css_content") or "")
    if clean_css and CUSTOM_CSS_MARKER not in clean_css:
        css_ui_state = clean_settings.get("css_ui_state")
        if isinstance(css_ui_state, dict):
            fallback_custom = sanitize_custom_css(css_ui_state.get("custom_css", ""))
            if fallback_custom:
                clean_css = f"{clean_css.rstrip()}\n\n{CUSTOM_CSS_MARKER}\n{fallback_custom}\n"

    try:
        schema_ver = int(data.get("schema_version") or PRESET_SCHEMA_VERSION)
    except (TypeError, ValueError):
        schema_ver = PRESET_SCHEMA_VERSION
    return {
        "schema_version": schema_ver,
        "name": str(data.get("name") or fallback_name).strip() or "Preset",
        "settings": clean_settings,
        "css_content": clean_css,
    }


_PRESETS_DIR_CACHE_LOCK = threading.RLock()
_PRESETS_DIR_CACHE: dict[str, tuple[tuple[tuple[str, int, int], ...], list[dict]]] = {}


def clear_presets_cache(presets_dir=None):
    """Очищает кэш метаданных пресетов (для конкретной папки или полностью)."""
    with _PRESETS_DIR_CACHE_LOCK:
        if presets_dir:
            _PRESETS_DIR_CACHE.pop(os.path.abspath(presets_dir), None)
        else:
            _PRESETS_DIR_CACHE.clear()


def _get_cached_dir_presets(presets_dir):
    """Возвращает кэшированный список пресетов с payload из presets_dir, валидируемый по mtime_ns и размеру."""
    if not presets_dir or not os.path.isdir(presets_dir):
        return []
    abs_dir = os.path.abspath(presets_dir)
    raw_files = sorted(os.listdir(abs_dir))
    preferred_by_stem = {}
    for fname in raw_files:
        if not is_preset_filename(fname):
            continue
        stem_key = strip_preset_ext(fname).lower()
        is_new = fname.lower().endswith(PRESET_FILE_EXT)
        if stem_key not in preferred_by_stem or is_new:
            preferred_by_stem[stem_key] = fname

    sig_items = []
    selected_files = []
    for fname in sorted(preferred_by_stem.values()):
        fp = os.path.join(abs_dir, fname)
        try:
            st = os.stat(fp)
        except OSError:
            continue
        if not os.path.isfile(fp):
            continue
        sig_items.append((fname, st.st_mtime_ns, st.st_size))
        selected_files.append((fname, fp))
    dir_sig = tuple(sig_items)

    with _PRESETS_DIR_CACHE_LOCK:
        cached = _PRESETS_DIR_CACHE.get(abs_dir)
        if cached is not None and cached[0] == dir_sig:
            return cached[1]

    entries = []
    for fname, fp in selected_files:
        try:
            payload = load_preset_file(fp)
            entries.append({
                "name": payload["name"],
                "path": fp,
                "filename": fname,
                "payload": payload,
            })
        except Exception as e:
            logger.debug("Пропущен некорректный файл пресета %s: %s", fname, e)
            continue
    entries.sort(key=lambda x: x["name"].lower())
    with _PRESETS_DIR_CACHE_LOCK:
        _PRESETS_DIR_CACHE[abs_dir] = (dir_sig, entries)
    return entries


def list_presets(presets_dir):
    """Возвращает отсортированный список доступных пользовательских пресетов."""
    return [
        {"name": e["name"], "path": e["path"], "filename": e["filename"]}
        for e in _get_cached_dir_presets(presets_dir)
    ]


def save_preset(presets_dir, name, app_settings, css_content=""):
    """Атомарно сохраняет пресет в папку presets_dir и возвращает путь к файлу."""
    os.makedirs(presets_dir, exist_ok=True)
    payload = build_preset_payload(name, app_settings, css_content)
    filename = slugify_preset_name(payload["name"]) + PRESET_FILE_EXT
    target_path = os.path.join(presets_dir, filename)
    atomic_write_text(target_path, json.dumps(payload, ensure_ascii=False, indent=2))
    clear_presets_cache(presets_dir)
    return target_path


def delete_preset(filepath):
    if filepath and os.path.isfile(filepath):
        os.remove(filepath)
        clear_presets_cache(os.path.dirname(filepath))
        return True
    return False


def export_preset_to_file(filepath, name, app_settings, css_content=""):
    """Атомарно экспортирует пресет в произвольный файл .verstopreset.json."""
    target = str(filepath)
    if not target.lower().endswith(".json"):
        target += PRESET_FILE_EXT
    parent = os.path.dirname(target)
    if parent:
        os.makedirs(parent, exist_ok=True)
    payload = build_preset_payload(name, app_settings, css_content)
    atomic_write_text(target, json.dumps(payload, ensure_ascii=False, indent=2))
    return target


def import_preset_from_file(src_path, presets_dir):
    """Валидирует внешний файл пресета и сохраняет его копию в presets_dir."""
    payload = load_preset_file(src_path)
    saved_path = save_preset(
        presets_dir,
        payload["name"],
        payload["settings"],
        payload["css_content"],
    )
    return payload["name"], saved_path, payload


def apply_preset_to_settings(app_settings, payload, *, reset_default_tokens=False):
    """Применяет переносимые настройки пресета к app_settings, не затрагивая приватные поля."""
    if not isinstance(app_settings, dict) or not isinstance(payload, dict):
        return
    raw_settings = payload.get("settings") or {}
    clean = extract_preset_settings(raw_settings)
    for key, val in clean.items():
        if key == "title_template_mode" and val not in ("filename", "custom"):
            val = "filename"
        app_settings[key] = copy.deepcopy(val)
    if "device_sync_mode" not in clean and "device_profile" in clean:
        prof_key = str(clean["device_profile"] or "").strip().lower()
        prof_sync_mode = (DEVICE_PROFILES.get(prof_key) or {}).get("device_sync_mode")
        if prof_sync_mode in DEVICE_SYNC_MODES:
            app_settings["device_sync_mode"] = prof_sync_mode
    if reset_default_tokens and isinstance(raw_settings, dict):
        for tok_key in ("filename_tokens", "title_template_tokens"):
            if isinstance(raw_settings.get(tok_key), list):
                app_settings[tok_key] = copy.deepcopy(raw_settings[tok_key])


def find_builtin_preset_path(bundled_dir, name=None, filename=None):
    """Ищет эталонный встроенный пресет по имени файла или названию пресета."""
    if not bundled_dir or not os.path.isdir(bundled_dir):
        return None
    if filename:
        base = os.path.basename(filename)
        candidate = os.path.join(bundled_dir, base)
        if os.path.isfile(candidate):
            return candidate
        if base.lower().endswith(LEGACY_PRESET_FILE_EXT):
            migrated = os.path.join(bundled_dir, strip_preset_ext(base) + PRESET_FILE_EXT)
            if os.path.isfile(migrated):
                return migrated
    if name:
        slug = slugify_preset_name(name)
        for ext in ALL_PRESET_FILE_EXTS:
            slug_candidate = os.path.join(bundled_dir, slug + ext)
            if os.path.isfile(slug_candidate):
                return slug_candidate
        target = str(name).strip().lower()
        for fname in sorted(os.listdir(bundled_dir)):
            if not is_preset_filename(fname):
                continue
            fp = os.path.join(bundled_dir, fname)
            try:
                payload = load_preset_file(fp)
                if payload["name"].strip().lower() == target:
                    return fp
            except Exception as e:
                logger.debug("Пропущен некорректный встроенный пресет %s: %s", fname, e)
                continue
    return None


def restore_builtin_preset(presets_dir, bundled_dir, name=None, filename=None):
    """Восстанавливает встроенный пресет по умолчанию в presets_dir и возвращает (name, saved_path, payload)."""
    builtin_fp = find_builtin_preset_path(bundled_dir, name=name, filename=filename)
    if not builtin_fp:
        raise FileNotFoundError(f"Built-in preset not found: {name or filename}")
    payload = load_preset_file(builtin_fp)
    os.makedirs(presets_dir, exist_ok=True)
    if filename:
        base = os.path.basename(filename)
        if base.lower().endswith(LEGACY_PRESET_FILE_EXT):
            target_name = strip_preset_ext(base) + PRESET_FILE_EXT
        else:
            target_name = base
    else:
        target_name = os.path.basename(builtin_fp)
    target_path = os.path.join(presets_dir, target_name)
    with open(builtin_fp, encoding="utf-8") as sf:
        atomic_write_text(target_path, sf.read())
    clear_presets_cache(presets_dir)
    return payload["name"], target_path, payload


def find_preset_payload_by_name(presets_dir, preset_name, *, bundled_presets_dir=""):
    """Находит и загружает пресет по точному названию (без учёта регистра) с использованием кэша."""
    target_low = str(preset_name or "").strip().lower()
    if not target_low:
        return None
    for directory in (presets_dir, bundled_presets_dir):
        if not directory or not os.path.isdir(directory):
            continue
        for entry in _get_cached_dir_presets(directory):
            if str(entry.get("name") or "").strip().lower() == target_low:
                return copy.deepcopy(entry["payload"])
    return None


def find_preset_for_device_profile(presets_dir, device_profile, *, bundled_presets_dir=""):
    """Находит пресет, соответствующий ``device_profile`` (с приоритетом эталонного файла и кэшем)."""
    target_profile = str(device_profile or "").strip().lower()
    if not target_profile or target_profile == "custom":
        return None

    builtin_stems: set[str] = set()
    if bundled_presets_dir and os.path.isdir(bundled_presets_dir):
        for entry in _get_cached_dir_presets(bundled_presets_dir):
            builtin_stems.add(strip_preset_ext(entry.get("filename") or "").lower())

    def _scan_dir(directory: str):
        if not directory or not os.path.isdir(directory):
            return None
        fallback_payload = None
        for entry in _get_cached_dir_presets(directory):
            payload = entry["payload"]
            prof = str((payload.get("settings") or {}).get("device_profile") or "").strip().lower()
            if prof != target_profile:
                continue
            stem = strip_preset_ext(entry.get("filename") or "").lower()
            if not builtin_stems or stem in builtin_stems:
                return copy.deepcopy(payload)
            if fallback_payload is None:
                fallback_payload = payload
        return copy.deepcopy(fallback_payload) if fallback_payload is not None else None

    found = _scan_dir(presets_dir)
    if found is not None:
        return found
    if bundled_presets_dir and os.path.abspath(bundled_presets_dir) != os.path.abspath(presets_dir or ""):
        return _scan_dir(bundled_presets_dir)
    return None
