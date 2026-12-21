"""Лёгкие пресеты стилей оформления, визуальные мини-пресеты глав/буквиц/виньеток и модели рамок ридеров.

Чистый Python-модуль без зависимостей от PyQt6.
Лёгкие стили оформления затрагивают только типографику, поля, цвета, буквицу и виньетки —
они НЕ изменяют профиль устройства, формат конвертации и настройки доставки.
"""

from __future__ import annotations

import re
from typing import Any

from core.css_styles import (
    _CSS_FORBIDDEN_TOKEN_RE,
    DEFAULT_CSS_UI_STATE,
    _sanitize_css_state,
    normalize_css_obfuscation,
)

# ---------------------------------------------------------------------------
# 1. Встроенные лёгкие стили оформления (левая колонка вкладки «Стили»)
# ---------------------------------------------------------------------------

BUILTIN_STYLE_PRESETS: tuple[dict[str, Any], ...] = (
    {
        "id": "classic",
        "builtin": True,
        "name_key": "styles.preset_classic_name",
        "desc_key": "styles.preset_classic_desc",
        "thumb": {"align": "center", "dropcap": True, "ornament": True, "mono": False, "serif": True, "large": False},
        "dropcaps_enable": "true",
        "vignettes_enabled": "true",
        "vignettes_pack": "classic",
        "css": {
            "font_para": "PT-Astra-Serif_Regular.ttf",
            "font_title": "PT-Astra-Serif_Regular.ttf",
            "font_author": "PT-Astra-Serif_Regular.ttf",
            "font_drop": "PomorskyUnicode.otf",
            "base_font_size": "default",
            "line_height": "135%",
            "p_align": "justify",
            "text_indent": "1.5em",
            "page_margin_top": "10px",
            "page_margin_bottom": "5px",
            "page_margin_left": "10px",
            "page_margin_right": "10px",
            "h1_sz": "150%",
            "h1_cl": "darkred",
            "h1_al": "center",
            "h2_sz": "130%",
            "h2_cl": "black",
            "h2_al": "center",
            "drop_color": "darkred",
            "drop_size": "3.5em",
        },
    },
    {
        "id": "minimal",
        "builtin": True,
        "name_key": "styles.preset_minimal_name",
        "desc_key": "styles.preset_minimal_desc",
        "thumb": {"align": "left", "dropcap": False, "ornament": False, "mono": True, "serif": False, "large": False},
        "dropcaps_enable": "false",
        "vignettes_enabled": "false",
        "vignettes_pack": "minimal",
        "css": {
            "font_para": "PT-Astra-Serif_Regular.ttf",
            "font_title": "PT-Astra-Serif_Regular.ttf",
            "font_author": "PT-Astra-Serif_Regular.ttf",
            "font_drop": "__none__",
            "base_font_size": "11pt",
            "line_height": "140%",
            "p_align": "justify",
            "text_indent": "1em",
            "page_margin_top": "10px",
            "page_margin_bottom": "10px",
            "page_margin_left": "12px",
            "page_margin_right": "12px",
            "h1_sz": "140%",
            "h1_cl": "black",
            "h1_al": "left",
            "auth_cl": "dimgray",
            "auth_al": "left",
            "h2_sz": "125%",
            "h2_cl": "black",
            "h2_al": "left",
            "drop_color": "black",
            "drop_size": "3em",
        },
    },
    {
        "id": "vintage",
        "builtin": True,
        "name_key": "styles.preset_vintage_name",
        "desc_key": "styles.preset_vintage_desc",
        "thumb": {"align": "center", "dropcap": True, "ornament": True, "mono": False, "serif": True, "large": False},
        "dropcaps_enable": "true",
        "vignettes_enabled": "true",
        "vignettes_pack": "vintage",
        "css": {
            "font_para": "PT-Astra-Serif_Regular.ttf",
            "font_title": "PT-Astra-Serif_Regular.ttf",
            "font_author": "PT-Astra-Serif_Regular.ttf",
            "font_drop": "PomorskyUnicode.otf",
            "base_font_size": "default",
            "line_height": "135%",
            "p_align": "justify",
            "text_indent": "1.5em",
            "page_margin_top": "12px",
            "page_margin_bottom": "8px",
            "page_margin_left": "12px",
            "page_margin_right": "12px",
            "h1_sz": "160%",
            "h1_cl": "darkred",
            "h1_al": "center",
            "auth_cl": "dimgray",
            "h2_sz": "135%",
            "h2_cl": "darkred",
            "h2_al": "center",
            "drop_color": "darkred",
            "drop_size": "4em",
            "epi_style": "italic",
            "epi_align": "right",
        },
    },
    {
        "id": "large",
        "builtin": True,
        "name_key": "styles.preset_large_name",
        "desc_key": "styles.preset_large_desc",
        "thumb": {"align": "left", "dropcap": False, "ornament": False, "mono": True, "serif": True, "large": True},
        "dropcaps_enable": "false",
        "vignettes_enabled": "false",
        "vignettes_pack": "minimal",
        "css": {
            "font_para": "PT-Astra-Serif_Regular.ttf",
            "font_title": "PT-Astra-Serif_Regular.ttf",
            "font_author": "PT-Astra-Serif_Regular.ttf",
            "font_drop": "__none__",
            "base_font_size": "14pt",
            "line_height": "150%",
            "p_align": "left",
            "text_indent": "1em",
            "page_margin_top": "8px",
            "page_margin_bottom": "8px",
            "page_margin_left": "8px",
            "page_margin_right": "8px",
            "h1_sz": "140%",
            "h1_cl": "black",
            "h1_al": "center",
            "h2_sz": "125%",
            "h2_cl": "black",
            "h2_al": "left",
            "drop_color": "black",
            "drop_size": "3em",
        },
    },
    {
        "id": "carta",
        "builtin": True,
        "name_key": "styles.preset_carta_name",
        "desc_key": "styles.preset_carta_desc",
        "thumb": {"align": "center", "dropcap": True, "ornament": True, "mono": True, "serif": True, "large": False},
        "dropcaps_enable": "true",
        "vignettes_enabled": "true",
        "vignettes_pack": "geometric",
        "css": {
            "font_para": "PT-Astra-Serif_Regular.ttf",
            "font_title": "PT-Astra-Serif_Regular.ttf",
            "font_author": "PT-Astra-Serif_Regular.ttf",
            "font_drop": "PomorskyUnicode.otf",
            "base_font_size": "default",
            "line_height": "130%",
            "p_align": "justify",
            "text_indent": "1.5em",
            "page_margin_top": "10px",
            "page_margin_bottom": "5px",
            "page_margin_left": "10px",
            "page_margin_right": "10px",
            "h1_sz": "150%",
            "h1_cl": "black",
            "h1_al": "center",
            "auth_cl": "dimgray",
            "h2_sz": "130%",
            "h2_cl": "black",
            "h2_al": "center",
            "h3_cl": "dimgray",
            "h4_cl": "black",
            "h5_cl": "dimgray",
            "drop_color": "black",
            "drop_size": "3.5em",
            "anno_color": "dimgray",
            "epi_color": "dimgray",
            "poem_color": "black",
            "note_color": "black",
            "note_bg": "#f4f4f4",
            "img_cap_cl": "dimgray",
        },
    },
)

BUILTIN_STYLE_PRESETS_BY_ID: dict[str, dict[str, Any]] = {
    p["id"]: p for p in BUILTIN_STYLE_PRESETS
}

# ---------------------------------------------------------------------------
# 2. Визуальные мини-карточки для вкладки «Базовые» и «Элементы»
# ---------------------------------------------------------------------------

CHAPTER_STYLE_PRESETS: tuple[dict[str, Any], ...] = (
    {
        "id": "classic",
        "glyph": "I",
        "label_key": "styles.chap_classic",
        "css": {"h2_al": "center", "h2_sz": "135%", "h2_cl": "black"},
        "vignettes_enabled": "false",
    },
    {
        "id": "modern",
        "glyph": "01",
        "label_key": "styles.chap_modern",
        "css": {"h2_al": "left", "h2_sz": "130%", "h2_cl": "black"},
        "vignettes_enabled": "false",
    },
    {
        "id": "ornamental",
        "glyph": "❦ I ❦",
        "label_key": "styles.chap_ornamental",
        "css": {"h2_al": "center", "h2_sz": "140%", "h2_cl": "darkred"},
        "vignettes_enabled": "true",
        "vignettes_pack": "classic",
    },
    {
        "id": "minimal",
        "glyph": "— 1 —",
        "label_key": "styles.chap_minimal",
        "css": {"h2_al": "center", "h2_sz": "115%", "h2_cl": "dimgray"},
        "vignettes_enabled": "false",
    },
)

DROPCAP_STYLE_PRESETS: tuple[dict[str, Any], ...] = (
    {
        "id": "none",
        "glyph": "Аа",
        "label_key": "styles.drop_none",
        "dropcaps_enable": "false",
        "css": {},
    },
    {
        "id": "classic",
        "glyph": "В",
        "label_key": "styles.drop_classic",
        "dropcaps_enable": "true",
        "css": {"drop_size": "3em", "drop_color": "black"},
    },
    {
        "id": "ornate",
        "glyph": "❦ В",
        "label_key": "styles.drop_ornate",
        "dropcaps_enable": "true",
        "css": {"drop_size": "4em", "drop_color": "darkred"},
    },
    {
        "id": "accent",
        "glyph": "А",
        "label_key": "styles.drop_accent",
        "dropcaps_enable": "true",
        "css": {"drop_size": "3.5em", "drop_color": "navy"},
    },
)

VIGNETTE_CARD_PRESETS: tuple[dict[str, Any], ...] = (
    {"id": "none", "glyph": "—", "label_key": "styles.vignette_opt_none"},
    {"id": "builtin", "glyph": "✦", "label_key": "styles.vignette_pack.builtin"},
    {"id": "classic", "glyph": "❦", "label_key": "styles.vignette_pack.classic"},
    {"id": "minimal", "glyph": "• • •", "label_key": "styles.vignette_pack.minimal"},
    {"id": "vintage", "glyph": "❀", "label_key": "styles.vignette_pack.vintage"},
    {"id": "geometric", "glyph": "◆", "label_key": "styles.vignette_pack.geometric"},
)

# ---------------------------------------------------------------------------
# 3. Модели рамок ридеров для E-Ink сцены (только превью, не меняют device_profile)
# ---------------------------------------------------------------------------

PREVIEW_DEVICE_FRAMES: tuple[dict[str, Any], ...] = (
    {
        "id": "kindle",
        "label": "Kindle Paperwhite",
        "aspect": 0.75,
        "screen_width": 1264,
        "screen_height": 1680,
        "screen_dpi": 300,
        "bezel_color": "#1E1F22",
        "bezel_border": "#3A3D45",
        "screen_radius": 4,
        "outer_radius": 22,
        "chin_px": 34,
        "top_px": 14,
        "side_px": 14,
        "logo": "kindle",
        "side_buttons": False,
        "color_screen": False,
    },
    {
        "id": "scribe",
        "label": "Kindle Scribe",
        "aspect": 0.75,
        "screen_width": 1860,
        "screen_height": 2480,
        "screen_dpi": 300,
        "bezel_color": "#26282C",
        "bezel_border": "#464952",
        "screen_radius": 4,
        "outer_radius": 18,
        "chin_px": 16,
        "top_px": 14,
        "side_px": 14,
        "left_grip_px": 32,
        "logo": "kindle scribe",
        "side_buttons": False,
        "color_screen": False,
    },
    {
        "id": "kobo",
        "label": "Kobo Libra Colour",
        "aspect": 0.75,
        "screen_width": 1264,
        "screen_height": 1680,
        "screen_dpi": 300,
        "bezel_color": "#232428",
        "bezel_border": "#42454D",
        "screen_radius": 4,
        "outer_radius": 18,
        "chin_px": 16,
        "top_px": 14,
        "side_px": 14,
        "right_grip_px": 36,
        "logo": "kobo",
        "side_buttons": True,
        "color_screen": True,
    },
    {
        "id": "pocketbook",
        "label": "PocketBook InkPad 4",
        "aspect": 0.75,
        "screen_width": 1404,
        "screen_height": 1872,
        "screen_dpi": 300,
        "bezel_color": "#202226",
        "bezel_border": "#3E414A",
        "screen_radius": 4,
        "outer_radius": 20,
        "chin_px": 38,
        "top_px": 14,
        "side_px": 14,
        "logo": "PocketBook",
        "bottom_buttons": True,
        "side_buttons": False,
        "color_screen": False,
    },
    {
        "id": "remarkable",
        "label": "reMarkable Paper Pro",
        "aspect": 0.75,
        "screen_width": 1620,
        "screen_height": 2160,
        "screen_dpi": 229,
        "bezel_color": "#D4D2CC",
        "bezel_border": "#ABA8A0",
        "screen_radius": 3,
        "outer_radius": 14,
        "chin_px": 26,
        "top_px": 14,
        "side_px": 14,
        "logo": "reMarkable",
        "light_bezel": True,
        "side_buttons": False,
        "color_screen": True,
    },
    {
        "id": "apple",
        "label": "Apple Books",
        "aspect": 0.74,
        "screen_width": 1640,
        "screen_height": 2220,
        "screen_dpi": 264,
        "bezel_color": "#18191C",
        "bezel_border": "#3E4047",
        "screen_radius": 12,
        "outer_radius": 24,
        "chin_px": 14,
        "top_px": 14,
        "side_px": 14,
        "logo": "",
        "side_buttons": False,
        "color_screen": True,
    },
)

PREVIEW_DEVICE_FRAMES_BY_ID: dict[str, dict[str, Any]] = {
    d["id"]: d for d in PREVIEW_DEVICE_FRAMES
}


def get_preview_device_frame(frame_id: str | None) -> dict[str, Any]:
    """Возвращает спецификацию рамки устройства предпросмотра (по умолчанию kindle)."""
    key = str(frame_id or "kindle").strip().lower()
    return PREVIEW_DEVICE_FRAMES_BY_ID.get(key, PREVIEW_DEVICE_FRAMES[0])


def get_preview_device_screen_spec(frame_id: str | None) -> tuple[int, int, int]:
    """Возвращает физические параметры экрана (width_px, height_px, dpi) выбранного ридера."""
    spec = get_preview_device_frame(frame_id)
    w = max(200, int(spec.get("screen_width", 1264)))
    h = max(200, int(spec.get("screen_height", 1680)))
    dpi = max(72, int(spec.get("screen_dpi", 300)))
    return w, h, dpi


def get_preview_device_css_dimensions(frame_id: str | None) -> tuple[int, int]:
    """Возвращает логические CSS-размеры экрана ридера (96 CSS px = 1 физический дюйм)."""
    w_px, h_px, dpi = get_preview_device_screen_spec(frame_id)
    css_w = max(240, int(round(w_px / float(dpi) * 96.0)))
    css_h = max(320, int(round(h_px / float(dpi) * 96.0)))
    return css_w, css_h


_PROFILE_TO_FRAME_MAP: dict[str, tuple[str, str, str, bool]] = {
    "kindle": ("kindle", "Kindle Paperwhite", "kindle", False),
    "kindle_scribe_2024": ("scribe", "Kindle Scribe (2024)", "kindle scribe", False),
    "kindle_scribe_2025": ("scribe", "Kindle Scribe (2025)", "kindle scribe", False),
    "kindle_scribe_colorsoft": ("scribe", "Kindle Scribe Colorsoft", "kindle scribe", True),
    "kobo": ("kobo", "Kobo Libra Colour", "kobo", True),
    "pocketbook": ("pocketbook", "PocketBook", "PocketBook", False),
    "onyx_boox": ("kindle", "ONYX BOOX", "ONYX BOOX", False),
    "remarkable": ("remarkable", "reMarkable Paper Pro", "reMarkable", True),
    "pdf": ("apple", "PDF", "PDF", True),
}


def resolve_active_preview_device(app_settings: dict[str, Any] | None) -> dict[str, Any]:
    """Вычисляет спецификацию рамки и экрана предпросмотра строго по текущему профилю/пресету.

    Берёт реальные `device_profile`, `screen_width`, `screen_height`, `screen_dpi` и
    `image_color_profile` из `app_settings`.
    """
    st = app_settings if isinstance(app_settings, dict) else {}
    dev_prof = str(st.get("device_profile") or "custom").strip().lower()
    active_preset = str(st.get("active_user_preset") or "").strip()

    frame_id, default_label, default_logo, default_color = _PROFILE_TO_FRAME_MAP.get(
        dev_prof,
        ("kindle", active_preset or "Custom", active_preset or "", False),
    )
    spec = dict(get_preview_device_frame(frame_id))
    spec["profile_id"] = dev_prof
    spec["label"] = default_label
    spec["logo"] = default_logo
    if dev_prof == "onyx_boox":
        spec["chin_px"] = 24
        spec["bottom_buttons"] = False
        spec["side_buttons"] = False

    def _safe_int(val: Any, fallback: int, lo: int) -> int:
        try:
            n = int(str(val).strip())
            return n if n >= lo else fallback
        except (TypeError, ValueError):
            return fallback

    scr_w = _safe_int(st.get("screen_width"), int(spec.get("screen_width", 1264)), 200)
    scr_h = _safe_int(st.get("screen_height"), int(spec.get("screen_height", 1680)), 200)
    scr_dpi = _safe_int(st.get("screen_dpi"), int(spec.get("screen_dpi", 300)), 72)

    spec["screen_width"] = scr_w
    spec["screen_height"] = scr_h
    spec["screen_dpi"] = scr_dpi
    spec["aspect"] = max(0.45, min(1.6, scr_w / float(scr_h)))
    spec["css_w"] = max(240, int(round(scr_w / float(scr_dpi) * 96.0)))
    spec["css_h"] = max(320, int(round(scr_h / float(scr_dpi) * 96.0)))

    img_prof = str(st.get("image_color_profile") or "none").strip().lower()
    is_gray = str(st.get("grayscale") or "none").strip().lower() == "luma"
    if img_prof in ("eink_gallery3", "eink_kaleido3") and not is_gray:
        spec["color_screen"] = True
    elif is_gray or img_prof in ("eink_bw", "eink_bw_16_dither"):
        spec["color_screen"] = False
    else:
        spec["color_screen"] = default_color
    spec["image_color_profile"] = img_prof
    return spec


def normalize_user_style_presets(raw: Any) -> list[dict[str, Any]]:
    """Валидирует список пользовательских лёгких стилей из settings.json."""
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        pid = str(item.get("id") or "").strip()
        name = str(item.get("name") or "").strip()
        if not pid or not name or pid in BUILTIN_STYLE_PRESETS_BY_ID or pid in seen_ids:
            continue
        seen_ids.add(pid)
        css_raw = item.get("css") if isinstance(item.get("css"), dict) else {}
        clean_css = _sanitize_css_state({**DEFAULT_CSS_UI_STATE, **css_raw})
        out.append(
            {
                "id": pid,
                "builtin": False,
                "name": name[:60],
                "desc": str(item.get("desc") or "").strip()[:90],
                "dropcaps_enable": "true" if str(item.get("dropcaps_enable", "true")).lower() == "true" else "false",
                "vignettes_enabled": "true" if str(item.get("vignettes_enabled", "false")).lower() == "true" else "false",
                "vignettes_pack": str(item.get("vignettes_pack") or "classic").strip().lower(),
                "css": clean_css,
            }
        )
    return out


def make_user_style_preset_id(name: str, existing_ids: set[str]) -> str:
    """Генерирует стабильный уникальный ID для пользовательского лёгкого стиля."""
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", (name or "").strip().lower()).strip("_")
    if not slug:
        slug = "style"
    base = f"user_{slug[:24]}"
    cand = base
    idx = 2
    while cand in existing_ids or cand in BUILTIN_STYLE_PRESETS_BY_ID:
        cand = f"{base}_{idx}"
        idx += 1
    return cand


def detect_active_chapter_style(css_state: dict[str, Any], vignettes_enabled: bool) -> str:
    """Определяет, какая из 4 карточек стиля главы ближе к текущему состоянию."""
    h2_al = str(css_state.get("h2_al", "center")).strip().lower()
    h2_sz = str(css_state.get("h2_sz", "130%")).strip().lower()
    h2_cl = str(css_state.get("h2_cl", "black")).strip().lower()
    if vignettes_enabled:
        return "ornamental"
    if h2_al == "left":
        return "modern"
    if h2_cl in ("dimgray", "gray", "#666666") or h2_sz in ("110%", "115%", "120%"):
        return "minimal"
    return "classic"


def detect_active_dropcap_style(css_state: dict[str, Any], dropcaps_enabled: bool) -> str:
    """Определяет активную карточку стиля буквицы."""
    if not dropcaps_enabled:
        return "none"
    cl = str(css_state.get("drop_color", "red")).strip().lower()
    sz = str(css_state.get("drop_size", "3em")).strip().lower()
    if cl in ("navy", "blue", "#2563eb", "#1d4ed8"):
        return "accent"
    if cl in ("darkred", "red", "#8b0000") or sz in ("4em", "3.5em"):
        return "ornate"
    return "classic"


def validate_custom_css_syntax(raw_css: str) -> tuple[bool, str]:
    """Быстрая проверка синтаксиса и безопасности пользовательского CSS для живого индикатора.

    Возвращает (is_ok, code):
      - (True, "empty") — пусто
      - (True, "ok") — скобки сбалансированы, запрещённых директив нет
      - (False, "unbalanced_braces") — непарные фигурные скобки
      - (False, "sanitized_warning") — обнаружены потенциально небезопасные директивы (будут вырезаны)
    """
    text = str(raw_css or "").strip()
    if not text:
        return True, "empty"
    norm = normalize_css_obfuscation(text)
    if _CSS_FORBIDDEN_TOKEN_RE.search(norm) or "<" in norm or ">" in norm:
        return False, "sanitized_warning"
    depth = 0
    for ch in norm:
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth < 0:
                return False, "unbalanced_braces"
    if depth != 0:
        return False, "unbalanced_braces"
    return True, "ok"
