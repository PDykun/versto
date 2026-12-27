"""Реестр тем оформления, парсинг QSS-токенов/палитр и эффекты подсветки главного окна."""

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field

from PyQt6.QtCore import QEvent, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPalette
from PyQt6.QtWidgets import (
    QFrame,
    QGraphicsDropShadowEffect,
    QPushButton,
    QSplitter,
    QSplitterHandle,
    QWidget,
)

from core.config import LEGACY_THEME_MAP
from core.i18n import register_theme_families_provider
from core.logger import get_logger

STANDARD_SPLITTER_HANDLE_WIDTH = 6


class _StandardSplitterHandle(QSplitterHandle):
    """Узкая ручка QSplitter: зона захвата 6 px, визуально — тонкая линия 1 px (2 px при наведении)."""

    def __init__(self, orientation: Qt.Orientation, parent: QSplitter) -> None:
        super().__init__(orientation, parent)
        self._hovered = False
        self._pressed = False
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setMouseTracking(True)

    def event(self, ev: QEvent) -> bool:
        et = ev.type()
        if et == QEvent.Type.HoverEnter:
            self._hovered = True
            self.update()
        elif et == QEvent.Type.HoverLeave:
            self._hovered = False
            self.update()
        return super().event(ev)

    def mousePressEvent(self, ev) -> None:
        self._pressed = True
        self.update()
        super().mousePressEvent(ev)

    def mouseReleaseEvent(self, ev) -> None:
        self._pressed = False
        self.update()
        super().mouseReleaseEvent(ev)

    def paintEvent(self, _ev) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = self.width()
        h = self.height()
        if w <= 0 or h <= 0:
            return

        active = self._hovered or self._pressed
        if active:
            color = QColor(self.palette().color(QPalette.ColorRole.Highlight))
            color.setAlpha(220 if self._pressed else 155)
            thickness = 2.0
            inset = 8.0
        else:
            color = QColor(self.palette().color(QPalette.ColorRole.WindowText))
            color.setAlpha(28)
            thickness = 1.0
            inset = 12.0

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        if self.orientation() == Qt.Orientation.Horizontal:
            length = max(0.0, h - inset * 2.0)
            if length > 0.0:
                x = (w - thickness) / 2.0
                painter.drawRoundedRect(QRectF(x, inset, thickness, length), thickness / 2.0, thickness / 2.0)
        else:
            length = max(0.0, w - inset * 2.0)
            if length > 0.0:
                y = (h - thickness) / 2.0
                painter.drawRoundedRect(QRectF(inset, y, length, thickness), thickness / 2.0, thickness / 2.0)


class StandardSplitter(QSplitter):
    """Единый QSplitter приложения с фиксированной узкой ручкой (6 px) без раздутия через QSS."""

    def createHandle(self) -> QSplitterHandle:
        return _StandardSplitterHandle(self.orientation(), self)


def create_splitter(
    orientation: Qt.Orientation = Qt.Orientation.Horizontal,
    parent: QWidget | None = None,
    *,
    object_name: str = "",
    collapsible: bool = False,
) -> QSplitter:
    """Создаёт стандартный узкий QSplitter единого стиля для всего приложения."""
    splitter = StandardSplitter(orientation, parent)
    if object_name:
        splitter.setObjectName(object_name)
    splitter.setChildrenCollapsible(collapsible)
    splitter.setHandleWidth(STANDARD_SPLITTER_HANDLE_WIDTH)
    splitter.setOpaqueResize(True)
    return splitter

COLOR_HEX_MAP = {
    "red": "#ff3b30", "blue": "#007aff", "purple": "#af52de", "green": "#28cd41",
    "magenta": "#ff2d55", "fuchsia": "#ff2d55", "black": "#000000", "navy": "#000080",
    "darkred": "#8b0000", "dimgray": "#696969"
}

DEFAULT_PALETTES = {
    "dark": {
        "window": "#14161A",
        "text": "#E6E8EE",
        "base": "#20242C",
        "alt_base": "#1A1D23",
        "button": "#272C36",
        "highlight": "#5E9BFF",
        "highlight_text": "#0E1726",
    },
    "light": {
        "window": "#F4F3EF",
        "text": "#1C1F26",
        "base": "#FAF9F6",
        "alt_base": "#ECEAE4",
        "button": "#F2F1EC",
        "highlight": "#2B6BE6",
        "highlight_text": "#FAF9F6",
    },
}

DEFAULT_THEME_TOKENS = {
    "dark": {
        "halo_primary": "rgba(0, 0, 0, 0)",
        "halo_secondary": "rgba(0, 0, 0, 0)",
        "halo_nav": "rgba(0, 0, 0, 0)",
        "halo_pill": "rgba(0, 0, 0, 0)",
        "text_secondary": "#9AA2B1",
        "accent": "#5E9BFF",
        "status_ok": "#4CC38A",
        "status_warn": "#E5B567",
        "status_err": "#E56B6F",
        "row_sel_start": "#233047",
        "row_sel_mid": "#25344E",
        "row_sel_end": "#212E44",
        "row_sel_border": "#5E9BFF",
        "row_sel_halo": "rgba(94, 155, 255, 0)",
        "row_sel_text": "#F2F5FA",
        "row_bg_start": "#1E222A",
        "row_bg_end": "#20242C",
        "row_border": "#2D323E",
        "row_text": "#E6E8EE",
        "row_sep": "rgba(255, 255, 255, 22)",
    },
    "light": {
        "halo_primary": "rgba(0, 0, 0, 0)",
        "halo_secondary": "rgba(0, 0, 0, 0)",
        "halo_nav": "rgba(0, 0, 0, 0)",
        "halo_pill": "rgba(0, 0, 0, 0)",
        "text_secondary": "#5B6270",
        "accent": "#2B6BE6",
        "status_ok": "#1F8A56",
        "status_warn": "#B27316",
        "status_err": "#C93B42",
        "row_sel_start": "#E6EFFD",
        "row_sel_mid": "#EBF2FE",
        "row_sel_end": "#E3ECFC",
        "row_sel_border": "#2B6BE6",
        "row_sel_halo": "rgba(43, 107, 230, 0)",
        "row_sel_text": "#1C1F26",
        "row_bg_start": "#FAF9F6",
        "row_bg_end": "#F5F4F0",
        "row_border": "#DEDCD6",
        "row_text": "#1C1F26",
        "row_sep": "rgba(24, 28, 36, 26)",
    },
}


def parse_qcolor(val_str, fallback="#5E9BFF"):
    if not val_str:
        return QColor(fallback)
    s = val_str.strip()
    m = re.match(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)(?:\s*,\s*([0-9.]+))?\s*\)", s, re.I)
    if m:
        r, g, b = int(m.group(1)), int(m.group(2)), int(m.group(3))
        a_raw = m.group(4)
        if a_raw is None:
            a = 255
        else:
            af = float(a_raw)
            a = int(af * 255) if af <= 1.0 else int(af)
        return QColor(max(0, min(255, r)), max(0, min(255, g)), max(0, min(255, b)), max(0, min(255, a)))
    col = QColor(s)
    return col if col.isValid() else QColor(fallback)


_TEMPLATE_VAR_RE = re.compile(r"\{\{([a-zA-Z0-9_]+)\}\}")
_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{3,8}$")
_INDICATOR_SVG_CACHE: dict[tuple[str, str], str] = {}


def _svg_color_and_opacity(
    val_str: str,
    fallback: str,
    *,
    alpha_override: float | None = None,
) -> tuple[str, float]:
    """Преобразует CSS/Qt-цвет в (#rrggbb, opacity 0..1) для совместимости с QtSvg (SVG Tiny 1.2)."""
    col = parse_qcolor(val_str, fallback)
    hex_rgb = f"#{col.red():02x}{col.green():02x}{col.blue():02x}"
    opacity = (col.alpha() / 255.0) if alpha_override is None else max(0.0, min(1.0, float(alpha_override)))
    return hex_rgb, round(opacity, 3)


def _write_cached_indicator_svg(prefix: str, svg_content: str) -> str:
    """Записывает (при необходимости) и кэширует SVG-файл индикатора в temp-каталоге."""
    cache_key = (prefix, svg_content)
    cached = _INDICATOR_SVG_CACHE.get(cache_key)
    if cached and os.path.isfile(cached):
        return cached

    digest = hashlib.sha1(svg_content.encode("utf-8")).hexdigest()[:12]
    icon_dir = os.path.join(tempfile.gettempdir(), "versto_theme_icons")
    os.makedirs(icon_dir, exist_ok=True)
    path = os.path.join(icon_dir, f"{prefix}_{digest}.svg")
    if not os.path.isfile(path):
        with open(path, "w", encoding="utf-8") as f:
            f.write(svg_content)
    norm_path = path.replace("\\", "/")
    _INDICATOR_SVG_CACHE[cache_key] = norm_path
    return norm_path


def _build_checkbox_indicator_svgs(tokens: dict) -> dict[str, str]:
    """Генерирует набор 16×16 векторных SVG-индикаторов QCheckBox (идентичных draw_vector_checkbox)."""
    base_hex, base_op = _svg_color_and_opacity(str(tokens.get("surface_card", "#FAF9F6")), "#FAF9F6")
    text_hex, _ = _svg_color_and_opacity(str(tokens.get("text_primary", "#1C1F26")), "#1C1F26")
    accent_hex, _ = _svg_color_and_opacity(str(tokens.get("accent", "#2B6BE6")), "#2B6BE6")
    accent_hover_hex, _ = _svg_color_and_opacity(str(tokens.get("accent_hover", accent_hex)), accent_hex)
    mark_hex, _ = _svg_color_and_opacity(str(tokens.get("accent_on_primary", "#FFFFFF")), "#FFFFFF")
    mark_hover_hex, _ = _svg_color_and_opacity(str(tokens.get("accent_on_primary_hover", mark_hex)), mark_hex)
    dis_fill_hex, dis_fill_op = _svg_color_and_opacity(
        str(tokens.get("surface_control_disabled", tokens.get("surface_alt", "#ECEAE4"))),
        "#ECEAE4",
    )

    # Точная геометрия draw_vector_checkbox: внешний квадрат 16×16, rect(0.75, 0.75, 14.5, 14.5), rx=3.5, stroke=1.5
    rect_geom = 'x="0.75" y="0.75" width="14.5" height="14.5" rx="3.5" ry="3.5" stroke-width="1.5"'
    check_path = (
        'd="M3.94 8.29 L6.99 11.34 L12.06 4.96" fill="none" '
        'stroke-width="2" stroke-linecap="round" stroke-linejoin="round"'
    )

    def _wrap(body: str) -> str:
        return f'<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 16 16">{body}</svg>'

    unchecked_svg = _wrap(
        f'<rect {rect_geom} fill="{base_hex}" fill-opacity="{base_op}" '
        f'stroke="{text_hex}" stroke-opacity="0.471"/>'
    )
    hover_svg = _wrap(
        f'<rect {rect_geom} fill="{base_hex}" fill-opacity="{base_op}" stroke="{accent_hex}"/>'
    )
    checked_svg = _wrap(
        f'<rect {rect_geom} fill="{accent_hex}" stroke="{accent_hex}"/>'
        f'<path {check_path} stroke="{mark_hex}"/>'
    )
    checked_hover_svg = _wrap(
        f'<rect {rect_geom} fill="{accent_hover_hex}" stroke="{accent_hover_hex}"/>'
        f'<path {check_path} stroke="{mark_hover_hex}"/>'
    )
    indeterminate_svg = _wrap(
        f'<rect {rect_geom} fill="{accent_hex}" stroke="{accent_hex}"/>'
        f'<line x1="4.23" y1="8" x2="11.77" y2="8" stroke="{mark_hex}" '
        'stroke-width="2" stroke-linecap="round"/>'
    )
    disabled_svg = _wrap(
        f'<rect {rect_geom} fill="{dis_fill_hex}" fill-opacity="{dis_fill_op}" '
        f'stroke="{text_hex}" stroke-opacity="0.22"/>'
    )
    checked_disabled_svg = _wrap(
        f'<rect {rect_geom} fill="{accent_hex}" fill-opacity="0.38" '
        f'stroke="{accent_hex}" stroke-opacity="0.38"/>'
        f'<path {check_path} stroke="{mark_hex}" stroke-opacity="0.78"/>'
    )

    return {
        "checkbox_unchecked_icon": _write_cached_indicator_svg("cb_unchecked", unchecked_svg),
        "checkbox_hover_icon": _write_cached_indicator_svg("cb_hover", hover_svg),
        "checkbox_check_icon": _write_cached_indicator_svg("cb_checked", checked_svg),
        "checkbox_checked_hover_icon": _write_cached_indicator_svg("cb_checked_hover", checked_hover_svg),
        "checkbox_indeterminate_icon": _write_cached_indicator_svg("cb_indeterminate", indeterminate_svg),
        "checkbox_disabled_icon": _write_cached_indicator_svg("cb_disabled", disabled_svg),
        "checkbox_checked_disabled_icon": _write_cached_indicator_svg("cb_checked_disabled", checked_disabled_svg),
    }


def _ensure_indicator_svg_paths(color_hex: str) -> tuple[str, str]:
    """Генерирует и кэширует SVG-иконки галочки QCheckBox и точки QRadioButton под цвет акцента."""
    clean = str(color_hex or "").strip()
    if not _HEX_COLOR_RE.match(clean):
        clean = "#FFFFFF"
    slug = clean.lstrip("#").lower()
    icon_dir = os.path.join(tempfile.gettempdir(), "versto_theme_icons")
    os.makedirs(icon_dir, exist_ok=True)

    check_path = os.path.join(icon_dir, f"check_{slug}.svg")
    if not os.path.isfile(check_path):
        check_svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 12 12">'
            f'<path d="M2.2 6.3 L4.9 9.0 L9.8 3.2" fill="none" stroke="{clean}" '
            'stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/></svg>'
        )
        with open(check_path, "w", encoding="utf-8") as f:
            f.write(check_svg)

    radio_path = os.path.join(icon_dir, f"radio_{slug}.svg")
    if not os.path.isfile(radio_path):
        radio_svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 12 12">'
            f'<circle cx="6" cy="6" r="3" fill="{clean}"/></svg>'
        )
        with open(radio_path, "w", encoding="utf-8") as f:
            f.write(radio_svg)

    return check_path.replace("\\", "/"), radio_path.replace("\\", "/")


def _default_mono_font_family() -> str:
    """Возвращает гарантированно существующее моноширинное семейство шрифтов для текущей ОС."""
    if sys.platform == "darwin":
        return '"Menlo", monospace'
    if sys.platform == "win32":
        return '"Consolas", monospace'
    return "monospace"


QSS_MODULE_ORDER: tuple[str, ...] = (
    "shell.qss",
    "converter.qss",
    "styles_studio.qss",
    "library.qss",
    "settings.qss",
    "dialogs.qss",
)


@dataclass(frozen=True)
class ThemeQssBundle:
    """Модульный набор QSS-стилей темы: глобальный shell, страничные модули и диалоги."""

    is_modular: bool
    global_qss: str
    pages: dict[str, str] = field(default_factory=dict)
    dialogs_qss: str = ""
    full_qss: str = ""


def render_qss_template(template_text: str, tokens: dict) -> str:
    """Подставляет цветовые токены {{key}} в собранный базовый QSS-шаблон за один проход."""
    if not template_text or not isinstance(tokens, dict):
        return template_text or ""
    merged = dict(tokens)
    cb_icons = _build_checkbox_indicator_svgs(merged)
    for k, v in cb_icons.items():
        merged.setdefault(k, v)
    if "radio_dot_icon" not in merged:
        _check_icon, radio_icon = _ensure_indicator_svg_paths(str(merged.get("accent_on_primary", "#FFFFFF")))
        merged.setdefault("radio_dot_icon", radio_icon)
    merged.setdefault("mono_font_family", _default_mono_font_family())
    return _TEMPLATE_VAR_RE.sub(lambda m: str(merged.get(m.group(1), m.group(0))), template_text)


class ExternalThemeRegistry:
    """Управляет загрузкой тем из themes/qss/*.qss (или fallback base.qss) + <family>_<mode>.json."""

    def __init__(self, themes_dir="", bundled_dir=""):
        self.themes_dir = themes_dir
        self.bundled_dir = bundled_dir

    def _search_dirs(self):
        dirs = []
        for d in (self.themes_dir, self.bundled_dir):
            if d and os.path.isdir(d) and d not in dirs:
                dirs.append(d)
        fallback_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "themes")
        if os.path.isdir(fallback_dir) and fallback_dir not in dirs:
            dirs.append(fallback_dir)
        return dirs

    def discover_families(self):
        """Находит доступные семейства тем по файлам <family>_{light,dark}.{json,qss}."""
        found = {}
        for d in self._search_dirs():
            try:
                for fname in sorted(os.listdir(d)):
                    if not os.path.isfile(os.path.join(d, fname)):
                        continue
                    low = fname.lower()
                    if low == "base.qss" or not (low.endswith(".json") or low.endswith(".qss")):
                        continue
                    stem = os.path.splitext(low)[0]
                    if stem.endswith("_light"):
                        fam_key = stem[:-6]
                    elif stem.endswith("_dark"):
                        fam_key = stem[:-5]
                    elif stem in ("light", "dark"):
                        fam_key = "modern"
                    else:
                        fam_key = stem
                    if fam_key:
                        found[fam_key] = fam_key.capitalize()
            except Exception as e:
                get_logger("theme").debug("Ошибка сканирования каталога тем %s: %s", d, e)
        ordered = []
        for std in ("golden", "modern"):
            if std in found:
                ordered.append(found.pop(std))
            else:
                ordered.append(std.capitalize())
        for k in sorted(found.keys()):
            ordered.append(found[k])
        return ordered

    def _load_module_templates_from_dir(self, d: str) -> tuple[dict[str, str], str]:
        """Читает модули ``d/qss/*.qss`` по ``QSS_MODULE_ORDER``."""
        qss_dir = os.path.join(d, "qss")
        if os.path.isdir(qss_dir):
            module_paths = [(name, os.path.join(qss_dir, name)) for name in QSS_MODULE_ORDER]
            if all(os.path.isfile(p) for _, p in module_paths):
                modules: dict[str, str] = {}
                for name, p in module_paths:
                    with open(p, encoding="utf-8") as f_mod:
                        modules[name] = f_mod.read().strip("\n")
                return modules, qss_dir
        return {}, ""

    def _load_base_template_from_dir(self, d: str) -> tuple[str, str]:
        """Собирает базовый QSS-шаблон из ``d/qss/*.qss`` (приоритет) или fallback ``d/base.qss``."""
        modules, qss_dir = self._load_module_templates_from_dir(d)
        if modules:
            parts = [modules[name] for name in QSS_MODULE_ORDER]
            return "\n\n".join(parts) + "\n", qss_dir

        base_path = os.path.join(d, "base.qss")
        if os.path.isfile(base_path):
            with open(base_path, encoding="utf-8") as f_base:
                return f_base.read(), base_path
        return "", ""

    @staticmethod
    def _render_bundle_from_modules(modules: dict[str, str], tokens: dict) -> ThemeQssBundle:
        rendered = {name: render_qss_template(modules[name], tokens) for name in QSS_MODULE_ORDER}
        full_qss = "\n\n".join(rendered[name] for name in QSS_MODULE_ORDER) + "\n"
        lib_qss = rendered["library.qss"]
        return ThemeQssBundle(
            is_modular=True,
            global_qss=rendered["shell.qss"] + "\n",
            pages={
                "converter": rendered["converter.qss"] + "\n",
                "styles": rendered["styles_studio.qss"] + "\n",
                "library": lib_qss + "\n",
                "feeds": lib_qss + "\n",
                "settings": rendered["settings.qss"] + "\n",
            },
            dialogs_qss=rendered["dialogs.qss"] + "\n",
            full_qss=full_qss,
        )

    @staticmethod
    def _monolithic_bundle(qss_text: str) -> ThemeQssBundle:
        return ThemeQssBundle(
            is_modular=False,
            global_qss=qss_text,
            pages={},
            dialogs_qss="",
            full_qss=qss_text,
        )

    def load_base_template(self) -> str:
        """Возвращает собранный базовый QSS-шаблон из первого доступного каталога тем."""
        for d in self._search_dirs():
            try:
                template, _src = self._load_base_template_from_dir(d)
                if template:
                    return template
            except OSError as e:
                get_logger("theme").warning("Ошибка чтения базового шаблона темы в %s: %s", d, e)
        return ""

    def resolve_token_json_path(self, family, mode):
        """Возвращает путь к JSON-файлу токенов темы (<family>_<mode>.json)."""
        fam_slug = (family or "Modern").strip().lower()
        mode_slug = "light" if (mode or "").strip().lower() == "light" else "dark"
        candidates = [f"{fam_slug}_{mode_slug}.json", f"{fam_slug}.json"]
        for d in self._search_dirs():
            for cand in candidates:
                p = os.path.join(d, cand)
                if os.path.isfile(p):
                    return p
        return ""

    def load_qss_bundle(self, family, mode) -> ThemeQssBundle:
        """Загружает тему в виде модульного ``ThemeQssBundle`` (или монолитного fallback)."""
        fam_slug = (family or "Modern").strip().lower()
        mode_slug = "light" if (mode or "").strip().lower() == "light" else "dark"
        json_candidates = (f"{fam_slug}_{mode_slug}.json", f"{fam_slug}.json")
        qss_candidates = [f"{fam_slug}_{mode_slug}.qss", f"{fam_slug}.qss"]
        if fam_slug == "modern":
            qss_candidates.append(f"{mode_slug}.qss")

        # В каждом каталоге приоритет у шаблона qss/*.qss (или base.qss) + <family>_<mode>.json,
        # чтобы оставшиеся от старых версий modern_light.qss и т.п. не перекрывали обновлённые темы.
        # Пользовательские кастомные .qss (без соответствующего .json) продолжают работать.
        for d in self._search_dirs():
            for cand in json_candidates:
                json_path = os.path.join(d, cand)
                if os.path.isfile(json_path):
                    try:
                        modules, qss_dir = self._load_module_templates_from_dir(d)
                    except Exception as e:
                        get_logger("theme").warning("Ошибка чтения шаблона темы в %s: %s", d, e)
                        return self._monolithic_bundle("")
                    if modules:
                        try:
                            with open(json_path, encoding="utf-8") as f_tok:
                                tokens = json.load(f_tok)
                            return self._render_bundle_from_modules(modules, tokens)
                        except Exception as e:
                            get_logger("theme").warning("Ошибка сборки темы %s (%s): %s", json_path, qss_dir, e)
                            return self._monolithic_bundle("")
                    try:
                        template, src_label = self._load_base_template_from_dir(d)
                    except Exception as e:
                        get_logger("theme").warning("Ошибка чтения шаблона темы в %s: %s", d, e)
                        return self._monolithic_bundle("")
                    if template:
                        try:
                            with open(json_path, encoding="utf-8") as f_tok:
                                tokens = json.load(f_tok)
                            return self._monolithic_bundle(render_qss_template(template, tokens))
                        except Exception as e:
                            get_logger("theme").warning("Ошибка сборки темы %s (%s): %s", json_path, src_label, e)
                            return self._monolithic_bundle("")
                    break

            for cand in qss_candidates:
                qss_path = os.path.join(d, cand)
                if os.path.isfile(qss_path):
                    try:
                        with open(qss_path, encoding="utf-8") as f:
                            return self._monolithic_bundle(f.read())
                    except Exception as e:
                        get_logger("theme").warning("Ошибка чтения файла темы %s: %s", qss_path, e)
                        return self._monolithic_bundle("")

        # Резервный вариант: .json в одном каталоге (например, пользовательском), шаблон — в другом (bundled)
        json_path = self.resolve_token_json_path(family, mode)
        if json_path:
            for d in self._search_dirs():
                try:
                    modules, qss_dir = self._load_module_templates_from_dir(d)
                except OSError as e:
                    get_logger("theme").warning("Ошибка чтения шаблона темы в %s: %s", d, e)
                    continue
                if modules:
                    try:
                        with open(json_path, encoding="utf-8") as f_tok:
                            tokens = json.load(f_tok)
                        return self._render_bundle_from_modules(modules, tokens)
                    except Exception as e:
                        get_logger("theme").warning("Ошибка сборки темы %s (%s): %s", json_path, qss_dir, e)
                        return self._monolithic_bundle("")
            template = self.load_base_template()
            if template:
                try:
                    with open(json_path, encoding="utf-8") as f_tok:
                        tokens = json.load(f_tok)
                    return self._monolithic_bundle(render_qss_template(template, tokens))
                except Exception as e:
                    get_logger("theme").warning("Ошибка сборки темы %s: %s", json_path, e)
        return self._monolithic_bundle("")

    def load_qss(self, family, mode):
        return self.load_qss_bundle(family, mode).full_qss


THEME_REGISTRY = ExternalThemeRegistry()
register_theme_families_provider(lambda: THEME_REGISTRY.discover_families())


def init_themes(themes_dir, bundled_dir=""):
    THEME_REGISTRY.themes_dir = themes_dir
    THEME_REGISTRY.bundled_dir = bundled_dir


def apply_base_app_font(app):
    """Устанавливает единый системный шрифт (13px, Regular 400) для чёткой читаемости на всех экранах."""
    if app is None:
        return
    try:
        if sys.platform == "darwin":
            font = QFont(".AppleSystemUIFont")
        else:
            font = QFont(app.font())
            if sys.platform == "win32":
                font.setFamily("Segoe UI")
        font.setPixelSize(13)
        font.setWeight(QFont.Weight.Normal)
        app.setFont(font)
    except Exception as e:
        get_logger("theme").debug("Не удалось применить базовый шрифт приложения: %s", e)


def detect_system_dark_mode():
    """Определяет, включена ли в ОС темная тема оформления."""
    try:
        hints = QGuiApplication.styleHints()
        if hints and hasattr(hints, "colorScheme"):
            scheme = hints.colorScheme()
            if scheme == Qt.ColorScheme.Dark:
                return True
            if scheme == Qt.ColorScheme.Light:
                return False
    except Exception as e:
        get_logger("theme").debug("Не удалось определить системную схему Qt: %s", e)
    if sys.platform == "darwin":
        try:
            res = subprocess.run(
                ["defaults", "read", "-g", "AppleInterfaceStyle"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=1,
            )
            return res.returncode == 0 and "dark" in res.stdout.strip().lower()
        except Exception as e:
            get_logger("theme").debug("Не удалось определить AppleInterfaceStyle: %s", e)
    elif sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            ) as key:
                val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
                return int(val) == 0
        except Exception as e:
            get_logger("theme").debug("Не удалось определить AppsUseLightTheme: %s", e)
    return True


def resolve_theme_family_and_mode(theme_setting, theme_family="Modern", theme_mode="auto"):
    """
    Возвращает кортеж (family, effective_mode):
    - family: 'Modern' или 'Golden' (либо пользовательская тема из папки themes)
    - effective_mode: 'dark' или 'light'
    """
    mapped = LEGACY_THEME_MAP.get(theme_setting, theme_setting)
    families = THEME_REGISTRY.discover_families()
    fam_lookup = {f.lower(): f for f in families}

    if mapped and mapped.lower() in fam_lookup:
        family = fam_lookup[mapped.lower()]
    elif theme_family and theme_family.lower() in fam_lookup:
        family = fam_lookup[theme_family.lower()]
    else:
        family = "Modern"

    if mapped == "Auto" or (theme_mode or "auto").lower() == "auto":
        eff_mode = "dark" if detect_system_dark_mode() else "light"
    else:
        eff_mode = "light" if str(theme_mode).lower() == "light" else "dark"

    return family, eff_mode


def parse_palette_from_qss(qss_text, mode="dark"):
    """Извлекает базовые цвета палитры Qt из метаданных внешнего QSS-файла."""
    colors = dict(DEFAULT_PALETTES.get(mode, DEFAULT_PALETTES["dark"]))
    if not qss_text:
        return colors

    meta_map = {
        "palette-window": "window",
        "palette-text": "text",
        "palette-base": "base",
        "palette-alt-base": "alt_base",
        "palette-button": "button",
        "palette-highlight": "highlight",
        "palette-highlight-text": "highlight_text",
    }
    for tag, key in meta_map.items():
        m = re.search(rf"@{re.escape(tag)}\s*:\s*(#[0-9a-fA-F]{{3,8}})", qss_text)
        if m:
            colors[key] = m.group(1)

    return colors


def parse_theme_tokens_from_qss(qss_text, mode="dark"):
    """Извлекает токены гало-подсветки и скруглённых строк таблицы из метаданных QSS."""
    tokens = dict(DEFAULT_THEME_TOKENS.get(mode, DEFAULT_THEME_TOKENS["dark"]))
    if not qss_text:
        return tokens

    tag_map = {
        "halo-primary": "halo_primary",
        "halo-secondary": "halo_secondary",
        "halo-nav": "halo_nav",
        "halo-pill": "halo_pill",
        "text-secondary": "text_secondary",
        "accent": "accent",
        "status-ok": "status_ok",
        "status-warn": "status_warn",
        "status-err": "status_err",
        "row-sel-start": "row_sel_start",
        "row-sel-mid": "row_sel_mid",
        "row-sel-end": "row_sel_end",
        "row-sel-border": "row_sel_border",
        "row-sel-halo": "row_sel_halo",
        "row-sel-text": "row_sel_text",
        "row-bg-start": "row_bg_start",
        "row-bg-end": "row_bg_end",
        "row-border": "row_border",
        "row-text": "row_text",
        "row-sep": "row_sep",
    }
    for tag, key in tag_map.items():
        m = re.search(rf"@{re.escape(tag)}\s*:\s*([^\n\*]+)", qss_text)
        if m:
            tokens[key] = m.group(1).strip()
    return tokens


def build_qpalette_from_qss(qss_text, mode="dark"):
    c = parse_palette_from_qss(qss_text, mode)
    pal = QPalette()
    pal.setColor(QPalette.ColorRole.Window, QColor(c["window"]))
    pal.setColor(QPalette.ColorRole.WindowText, QColor(c["text"]))
    pal.setColor(QPalette.ColorRole.Base, QColor(c["base"]))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor(c["alt_base"]))
    pal.setColor(QPalette.ColorRole.ToolTipBase, QColor(c["alt_base"]))
    pal.setColor(QPalette.ColorRole.ToolTipText, QColor(c["text"]))
    pal.setColor(QPalette.ColorRole.Text, QColor(c["text"]))
    pal.setColor(QPalette.ColorRole.Button, QColor(c["button"]))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor(c["text"]))
    pal.setColor(QPalette.ColorRole.Highlight, QColor(c["highlight"]))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor(c["highlight_text"]))
    return pal


def build_theme_qss_bundle(theme_setting, theme_family="Modern", theme_mode="auto") -> ThemeQssBundle:
    """Загружает модульный набор QSS-стилей темы из папки themes/."""
    family, eff_mode = resolve_theme_family_and_mode(theme_setting, theme_family, theme_mode)
    return THEME_REGISTRY.load_qss_bundle(family, eff_mode)


def build_theme_qss(theme_setting, theme_family="Modern", theme_mode="auto"):
    """Загружает QSS-стили из внешнего файла темы в папке themes/."""
    return build_theme_qss_bundle(theme_setting, theme_family, theme_mode).full_qss


def _apply_halo_effect(widget, qcolor, blur_radius=20):
    if widget is None:
        return
    if qcolor is None or not qcolor.isValid() or qcolor.alpha() == 0:
        widget.setGraphicsEffect(None)
        return
    eff = QGraphicsDropShadowEffect(widget)
    eff.setOffset(0, 0)
    eff.setBlurRadius(blur_radius)
    eff.setColor(qcolor)
    widget.setGraphicsEffect(eff)


def _has_visible_halo(*colors):
    return any(c is not None and c.isValid() and c.alpha() > 0 for c in colors)


def refresh_widget_halos(window, qss_text="", mode="dark", *, force_clear=False):
    """Обновляет гало-подсветку (свечение) вокруг кнопок и переключателей главного окна."""
    if window is None:
        return
    tokens = parse_theme_tokens_from_qss(qss_text, mode)
    c_primary = parse_qcolor(tokens["halo_primary"])
    c_secondary = parse_qcolor(tokens["halo_secondary"])
    c_nav = parse_qcolor(tokens["halo_nav"])
    c_pill = parse_qcolor(tokens["halo_pill"])

    from ui.pages.refs import get_settings_view_if_built

    settings_view = get_settings_view_if_built(window)
    watch_delegate = getattr(settings_view, "watch_table_row_delegate", None) if settings_view is not None else None
    if watch_delegate is not None:
        watch_delegate.set_tokens(tokens)
        watch_tbl = getattr(settings_view, "watch_table", None)
        if watch_tbl is not None:
            watch_tbl.viewport().update()
    conv_view = getattr(getattr(window, "views", None), "converter", None)
    if conv_view is not None:
        conv_view.table_row_delegate.set_tokens(tokens)
        conv_view.table.viewport().update()
        conv_view.converter_cards_delegate.set_tokens(tokens)
        conv_view.converter_cards_view.viewport().update()
    reader_view = getattr(getattr(window, "views", None), "reader", None)
    if reader_view is not None:
        reader_view.reader_table_row_delegate.set_tokens(tokens)
        reader_view.reader_table.viewport().update()

    has_halo = _has_visible_halo(c_primary, c_secondary, c_nav, c_pill)
    was_active = bool(getattr(window, "_halos_active", False))
    if not has_halo and not was_active and not force_clear:
        window._halos_active = False
        return

    for btn in window.findChildren(QPushButton):
        obj_name = btn.objectName()
        variant = btn.property("variant")
        is_nav = bool(btn.property("nav"))
        is_pill = bool(btn.property("pill"))

        if obj_name == "NavPillActive" or (is_nav and bool(btn.property("active"))):
            _apply_halo_effect(btn, c_nav, blur_radius=20)
        elif obj_name == "NavPill" or is_nav:
            btn.setGraphicsEffect(None)
        elif obj_name == "AccentButton" or variant == "primary":
            _apply_halo_effect(btn, c_primary, blur_radius=24)
        elif obj_name == "SecondaryButton" or variant == "secondary":
            _apply_halo_effect(btn, c_secondary, blur_radius=22)
        elif obj_name == "OptionPillActive" or (is_pill and btn.isChecked()):
            _apply_halo_effect(btn, c_pill, blur_radius=16)
        elif obj_name == "OptionPill" or is_pill:
            btn.setGraphicsEffect(None)
        elif obj_name in ("ThemeAutoBtn", "ThemeLightBtn", "ThemeDarkBtn"):
            if bool(btn.property("active")):
                _apply_halo_effect(btn, c_pill, blur_radius=14)
            else:
                btn.setGraphicsEffect(None)

    for frame in window.findChildren(QFrame):
        fname = frame.objectName()
        if fname == "TokenPreviewCard":
            _apply_halo_effect(frame, c_pill, blur_radius=18)
        elif fname == "TokenTagChip":
            _apply_halo_effect(frame, c_pill, blur_radius=10)

    window._halos_active = has_halo


def stop_window_crossfade(window):
    """Останавливает и безопасно освобождает текущую анимацию кроссфейда окна."""
    if window is None:
        return
    anim = getattr(window, "_fade_anim", None)
    if anim is not None:
        window._fade_anim = None
        try:
            anim.stop()
        except RuntimeError:
            pass
        try:
            anim.deleteLater()
        except RuntimeError:
            pass
    overlay = getattr(window, "_fade_overlay", None)
    if overlay is not None:
        window._fade_overlay = None
        try:
            overlay.setGraphicsEffect(None)
        except RuntimeError:
            pass
        try:
            overlay.hide()
            overlay.setParent(None)
            overlay.deleteLater()
        except RuntimeError:
            pass


def start_window_crossfade(window):
    """Оставлено для обратной совместимости: переключение выполняется мгновенно без window.grab()."""
    stop_window_crossfade(window)


# Реэкспорт SVG-иконок и переиспользуемых виджетов для обратной совместимости импортов из ui.theme
from ui.svg_icons import (  # noqa: E402, F401
    EMOJI_TO_ICON_NAME,
    SVG_ICONS,
    SvgIconButton,
    SvgIconLabel,
    render_svg_icon,
    render_svg_pixmap,
    resolve_svg_icon_name,
)

_WIDGET_REEXPORTS = frozenset(
    {
        "AboutIconButton",
        "AdaptiveProfileInfoLabel",
        "BadgeButton",
        "ColorPickerWidget",
        "CountBadge",
        "ElidedPathLabel",
        "FilenameTemplateBuilder",
        "FlowLayout",
        "FontPreviewDelegate",
        "FormatComboBox",
        "NavTabButton",
        "PillSelector",
        "RoundedPopupEventFilter",
        "RoundedRowDelegate",
        "ThemeModeButton",
        "ThemeToggleWidget",
        "ToastNotification",
        "_ActiveTagChip",
        "_DragGripDots",
        "_make_closed_hand_cursor_pixmap",
        "_make_rounded_drag_pixmap",
        "_PaletteTagButton",
        "_PreviewBookFileIcon",
        "_ResetIconButton",
        "_SeparatorChip",
        "_start_chip_drag",
        "_TokenDropArea",
        "add_setting_row",
        "build_preview_qfont",
        "create_section_card",
        "install_rounded_popup_filter",
        "load_font_preview_info",
    }
)


def __getattr__(name: str):
    if name in _WIDGET_REEXPORTS:
        import ui.widgets as _widgets

        val = getattr(_widgets, name)
        globals()[name] = val
        return val
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | _WIDGET_REEXPORTS)
