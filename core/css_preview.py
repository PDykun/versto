"""Генерация HTML-предпросмотра стилей и фасад обратной совместимости для core/css_styles.py.

Чистый Python-модуль без зависимостей от PyQt6.
"""

from __future__ import annotations

import base64
import os
from pathlib import Path

from core.css_styles import (
    _BASE_FONT_SIZE_RE,
    _CSS_COMMENT_RE,
    _CSS_FORBIDDEN_TOKEN_RE,
    _CSS_HEX_ESCAPE_RE,
    _CSS_LINE_CONT_RE,
    _CSS_MARGIN_RE,
    _CSS_SIMPLE_ESCAPE_RE,
    _CSS_UNSAFE_RE,
    _FONT_MAGIC_HEADERS,
    BASE_FONT_SIZE_OPTIONS,
    CUSTOM_CSS_MARKER,
    DEFAULT_CSS_UI_STATE,
    MAX_FONT_FILE_BYTES,
    MONOCHROME_CSS_UI_STATE,
    VALID_FONT_EXTENSIONS,
    _base_font_size_to_px,
    _find_sibling_font_variants,
    _is_bold_font_file,
    _is_italic_font_file,
    _normalize_base_font_size,
    _normalize_css_margin,
    _sanitize_css_font_family_name,
    _sanitize_css_state,
    _sanitize_css_value,
    _sanitize_font_filename,
    ensure_kfx_dropcap_css,
    extract_title_style_params,
    generate_css_content,
    get_default_css_ui_state,
    get_monochrome_css_ui_state,
    install_user_fonts,
    is_valid_font_file,
    normalize_css_obfuscation,
    parse_css_file_to_state,
    parse_ttf_names,
    sanitize_custom_css,
    sanitize_preset_css,
)
from core.i18n import tr
from core.preview_html_parts import (
    _PREVIEW_ALLOWED_INLINE_TAGS,
    _PREVIEW_FOOTNOTE_SUP_STYLE,
    _SAFE_PREVIEW_COVER_DATA_URI_RE,
    _build_book_mode_preview_parts,
    _build_sample_mode_preview_parts,
    _process_preview_data_uri,
    _render_preview_cover_placeholder,
    _sanitize_preview_inline_html,
    _wrap_inspect_block,
)
from core.preview_templates import (
    _PREVIEW_RICH_CSS_TEMPLATE,
    _build_preview_stylesheet,
    _render_preview_fallback_html,
    _render_preview_rich_html,
)

__all__ = [
    "BASE_FONT_SIZE_OPTIONS",
    "_BASE_FONT_SIZE_RE",
    "_CSS_MARGIN_RE",
    "CUSTOM_CSS_MARKER",
    "DEFAULT_CSS_UI_STATE",
    "MONOCHROME_CSS_UI_STATE",
    "get_default_css_ui_state",
    "get_monochrome_css_ui_state",
    "extract_title_style_params",
    "VALID_FONT_EXTENSIONS",
    "_FONT_MAGIC_HEADERS",
    "MAX_FONT_FILE_BYTES",
    "is_valid_font_file",
    "install_user_fonts",
    "parse_ttf_names",
    "parse_css_file_to_state",
    "_CSS_UNSAFE_RE",
    "_CSS_COMMENT_RE",
    "_CSS_HEX_ESCAPE_RE",
    "_CSS_LINE_CONT_RE",
    "_CSS_SIMPLE_ESCAPE_RE",
    "_CSS_FORBIDDEN_TOKEN_RE",
    "normalize_css_obfuscation",
    "sanitize_preset_css",
    "sanitize_custom_css",
    "_sanitize_css_value",
    "_sanitize_css_font_family_name",
    "_sanitize_font_filename",
    "_normalize_base_font_size",
    "_normalize_css_margin",
    "_base_font_size_to_px",
    "_sanitize_css_state",
    "_is_italic_font_file",
    "_is_bold_font_file",
    "_find_sibling_font_variants",
    "generate_css_content",
    "ensure_kfx_dropcap_css",
    "_PREVIEW_RICH_CSS_TEMPLATE",
    "_build_preview_stylesheet",
    "_render_preview_fallback_html",
    "_render_preview_rich_html",
    "_build_preview_font_faces",
    "_render_preview_cover_placeholder",
    "_process_preview_data_uri",
    "_PREVIEW_ALLOWED_INLINE_TAGS",
    "_PREVIEW_FOOTNOTE_SUP_STYLE",
    "_SAFE_PREVIEW_COVER_DATA_URI_RE",
    "_sanitize_preview_inline_html",
    "_prepare_preview_style_context",
    "_build_book_mode_preview_parts",
    "_build_sample_mode_preview_parts",
    "_wrap_inspect_block",
    "build_full_preview_html",
]


def _build_preview_font_faces(fonts_dir, para_file, title_file, author_file, drop_file):
    """
    Генерирует изолированные @font-face для превью (fbc-para, fbc-title, fbc-author, fbc-drop),
    чтобы файлы одного семейства (например Newton15.ttf / Newton15Bo.ttf / Newton15It.ttf)
    не перезаписывали друг друга в WebKit/браузере.
    """
    none_vals = ("__none__", "Нет", "None", "")

    has_para = para_file not in none_vals
    has_title = title_file not in none_vals
    has_author = author_file not in none_vals
    has_drop = drop_file not in none_vals

    ff_lines = []

    _PREVIEW_FONT_MIME = {
        ".ttf": "font/ttf",
        ".otf": "font/otf",
        ".woff": "font/woff",
        ".woff2": "font/woff2",
    }
    _MAX_EMBED_FONT_BYTES = 2 * 1024 * 1024

    def _font_uri(fname):
        fp = os.path.join(fonts_dir, fname)
        if os.path.isfile(fp):
            try:
                if os.path.getsize(fp) <= _MAX_EMBED_FONT_BYTES:
                    with open(fp, "rb") as fh:
                        raw = fh.read(_MAX_EMBED_FONT_BYTES + 1)
                    if raw and len(raw) <= _MAX_EMBED_FONT_BYTES:
                        ext = os.path.splitext(fname)[1].lower()
                        mime = _PREVIEW_FONT_MIME.get(ext, "application/octet-stream")
                        b64 = base64.b64encode(raw).decode("ascii")
                        return f"data:{mime};base64,{b64}"
            except OSError:
                pass
        return Path(fp).resolve().as_uri()

    def _add_face(fam, fname, weight="normal", style="normal"):
        ff_lines.append(
            f'@font-face {{ font-family: "{fam}"; src: url("{_font_uri(fname)}"); '
            f'font-weight: {weight}; font-style: {style}; }}'
        )

    if has_para:
        _add_face("fbc-para", para_file, "normal", "normal")
        for (wt, st_val), sib_file in _find_sibling_font_variants(fonts_dir, para_file).items():
            _add_face("fbc-para", sib_file, wt, st_val)

    if has_title:
        _add_face("fbc-title", title_file, "normal", "normal")
        if _is_bold_font_file(title_file):
            _add_face("fbc-title", title_file, "bold", "normal")
        else:
            sibs = _find_sibling_font_variants(fonts_dir, title_file)
            if ("bold", "normal") in sibs:
                _add_face("fbc-title", sibs[("bold", "normal")], "bold", "normal")

    if has_author:
        if _is_italic_font_file(author_file):
            _add_face("fbc-author", author_file, "normal", "italic")
            _add_face("fbc-author", author_file, "normal", "normal")
            _add_face("fbc-author", author_file, "bold", "italic")
            _add_face("fbc-author", author_file, "bold", "normal")
        else:
            _add_face("fbc-author", author_file, "normal", "normal")
            if _is_bold_font_file(author_file):
                _add_face("fbc-author", author_file, "bold", "normal")
            else:
                sibs = _find_sibling_font_variants(fonts_dir, author_file)
                for (wt, st_val), sib_file in sibs.items():
                    _add_face("fbc-author", sib_file, wt, st_val)

    if has_drop:
        ff_lines.append(
            f'@font-face {{ font-family: "fbc-drop"; src: url("{_font_uri(drop_file)}"); }}'
        )

    para_stack = "'fbc-para', Georgia, serif" if has_para else "Georgia, serif"
    title_stack = (
        f"'fbc-title', {para_stack}" if has_title else para_stack
    )
    author_stack = (
        f"'fbc-author', {para_stack}" if has_author else para_stack
    )
    drop_stack = (
        f"'fbc-drop', {para_stack}" if has_drop else para_stack
    )

    return "\n        ".join(ff_lines), {
        "para": para_stack,
        "title": title_stack,
        "author": author_stack,
        "drop": drop_stack,
    }




_BUILTIN_VIGNETTE_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 220 22" width="160" height="16" '
    'style="display:inline-block; vertical-align:middle;">'
    '<line x1="10" y1="11" x2="86" y2="11" stroke="#333333" stroke-width="1.2"/>'
    '<path d="M96 11 L110 4 L124 11 L110 18 Z" fill="none" stroke="#333333" stroke-width="1.3"/>'
    '<circle cx="110" cy="11" r="2.4" fill="#333333"/>'
    '<line x1="134" y1="11" x2="210" y2="11" stroke="#333333" stroke-width="1.2"/>'
    '</svg>'
)

_VIGNETTE_MIME_MAP = {
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}


def _render_vignette_slot_html(slot_value, base_dir, gray_css=""):
    """Возвращает HTML-блок виньетки для предпросмотра (или '' если слот пуст/недоступен)."""
    from core.vignettes import (
        MAX_VIGNETTE_FILE_BYTES,
        VIGNETTE_VALUE_BUILTIN,
        normalize_vignette_slot_value,
        resolve_vignette_file_path,
    )

    norm = normalize_vignette_slot_value(slot_value)
    if not norm:
        return ""
    if norm == VIGNETTE_VALUE_BUILTIN:
        return (
            f'<div class="book-vignette" style="text-align: center; margin: 6px 0 8px 0; {gray_css}">'
            f'{_BUILTIN_VIGNETTE_SVG}</div>'
        )
    if not base_dir:
        return ""
    resolved = resolve_vignette_file_path(norm, base_dir)
    if not resolved:
        return ""
    ext = os.path.splitext(resolved)[1].lower()
    mime = _VIGNETTE_MIME_MAP.get(ext)
    if not mime:
        return ""
    try:
        if os.path.getsize(resolved) > MAX_VIGNETTE_FILE_BYTES:
            return ""
        with open(resolved, "rb") as fh:
            raw = fh.read(MAX_VIGNETTE_FILE_BYTES + 1)
        if not raw or len(raw) > MAX_VIGNETTE_FILE_BYTES:
            return ""
        b64 = base64.b64encode(raw).decode("ascii")
    except OSError:
        return ""
    return (
        '<div class="book-vignette" style="text-align: center; margin: 6px 0 8px 0;">'
        f'<img src="data:{mime};base64,{b64}" alt="" '
        f'style="max-width: 64%; max-height: 28px; height: auto; display: inline-block; {gray_css}">'
        '</div>'
    )


def _prepare_preview_style_context(
    st,
    font_families,
    fonts_dir,
    rich_html,
    grayscale,
    image_color_profile="none",
    simulate_eink=False,
    image_color_profile_custom=None,
    single_page_mode=False,
    display_mode=None,
    reader_font_scale=100,
    highlight_margins=False,
    inspect_mode=False,
    device_frame_id=None,
    viewport_width=0,
    viewport_height=0,
    annotation_enable=True,
    screen_width=0,
    screen_height=0,
    screen_dpi=0,
):
    """Готовит санитизированный контекст стилей и @font-face для предпросмотра."""
    from core.image_optimizer import get_eink_paper_preview_style, resolve_image_display_profile
    from core.style_presets import get_preview_device_css_dimensions

    st = _sanitize_css_state(st)
    para_file = st.get("font_para") or "PT-Astra-Serif_Regular.ttf"
    title_file = st.get("font_title") or "PT-Astra-Serif_Regular.ttf"
    author_file = st.get("font_author") or "PT-Astra-Serif_Regular.ttf"
    drop_file = st.get("font_drop") or "PomorskyUnicode.otf"

    if rich_html:
        font_faces, stacks = _build_preview_font_faces(
            fonts_dir, para_file, title_file, author_file, drop_file
        )
        para_stack = stacks["para"]
        title_stack = stacks["title"]
        author_stack = stacks["author"]
        drop_stack = stacks["drop"]
    else:
        font_faces = ""
        ff_map = font_families if isinstance(font_families, dict) else {}
        para_fam = _sanitize_css_font_family_name(ff_map.get("para", "Georgia"), "Georgia")
        title_fam = _sanitize_css_font_family_name(ff_map.get("title", "Georgia"), "Georgia")
        author_fam = _sanitize_css_font_family_name(ff_map.get("author", "Georgia"), "Georgia")
        drop_fam = _sanitize_css_font_family_name(ff_map.get("drop", "Georgia"), "Georgia")
        para_stack = f"'{para_fam}', Georgia, serif"
        title_stack = f"'{title_fam}', Georgia, serif"
        author_stack = f"'{author_fam}', Georgia, serif"
        drop_stack = f"'{drop_fam}', Georgia, serif"

    def _disp_font(fname):
        return tr("styles.font_none") if fname in ("__none__", "Нет", "None", "") else fname

    norm_display_mode = str(display_mode or "").strip().lower()
    prof = resolve_image_display_profile(image_color_profile, custom_profile=image_color_profile_custom)
    is_color_eink = (not grayscale) and (prof.get("mode") == "color")
    if norm_display_mode == "eink":
        effective_simulate_eink = True
    elif norm_display_mode in ("paper", "dark"):
        effective_simulate_eink = False
    else:
        effective_simulate_eink = bool(simulate_eink)
    effective_gray = bool(
        grayscale
        or prof.get("mode") == "grayscale"
        or (norm_display_mode == "eink" and not is_color_eink)
    )
    eink_style = get_eink_paper_preview_style(
        image_color_profile,
        simulate_eink=effective_simulate_eink,
        custom_profile=image_color_profile_custom,
    )
    eink_override_css = ""
    if norm_display_mode == "dark":
        eink_override_css = (
            "\n    body { background-color: #14161B; color: #E2E4E9; }"
            "\n    .book-spread, .book-meta-card, .reader-page { background-color: #1B1E24; color: #E2E4E9; border-color: #2C313C; }"
            "\n    .cover-page, .title-page { background: #1B1E24; border-color: #2C313C; }"
            "\n    .running-header, .spread-header, .page-num, .reader-page-footer, .preview-footer { color: #8B93A3; }"
            "\n    .cover-placeholder { background: linear-gradient(155deg, #22262E 0%, #171A20 100%); }"
            "\n    .cover-ph-title { color: #F1F3F7; } .cover-ph-author, .cover-ph-series { color: #A6AEBE; }"
            "\n    .book-meta-card table { color: #D9DDE5 !important; border-color: #353B47 !important; }"
            "\n    .book-meta-card tr:first-child { background-color: #252A34 !important; }"
        )
    elif eink_style:
        bg = _sanitize_css_value(eink_style.get("paper_bg"), "#ECEAE2")
        fg = _sanitize_css_value(eink_style.get("paper_text"), "#242422")
        pfilt = _sanitize_css_value(eink_style.get("page_filter"), "grayscale(100%)")
        eink_override_css = (
            f"\n    .book-spread, .book-meta-card, .reader-page {{ background-color: {bg}; color: {fg}; }}"
            f"\n    .cover-page, .title-page {{ background: {bg}; }}"
            f"\n    .title-page-body, .book-columns, .reader-page-inner, .cover-placeholder {{ filter: {pfilt}; }}"
        )

    base_fs_val = st.get("base_font_size", "default")
    base_fs_px = _base_font_size_to_px(base_fs_val, default_px=15.0)
    try:
        scale_pct = max(75, min(150, int(reader_font_scale))) if reader_font_scale is not None else 100
    except (TypeError, ValueError):
        scale_pct = 100
    if scale_pct != 100:
        scaled_px = max(8.0, min(72.0, base_fs_px * (scale_pct / 100.0)))
        preview_base_fs = f"{scaled_px:.1f}px"
        base_fs_px = scaled_px
    else:
        preview_base_fs = "15px" if base_fs_val == "default" else base_fs_val
    lh_val = st.get("line_height", "default")
    preview_line_height_css = (
        f"\n    body, .book-columns p, .reader-page-inner p {{ line-height: {lh_val}; }}"
        if lh_val and lh_val != "default"
        else ""
    )
    try:
        sw_i = int(screen_width or 0)
        sh_i = int(screen_height or 0)
        sdpi_i = int(screen_dpi or 0)
    except (TypeError, ValueError):
        sw_i = sh_i = sdpi_i = 0
    if sw_i >= 200 and sh_i >= 200 and sdpi_i >= 72:
        reader_page_w = max(240, int(round(sw_i / float(sdpi_i) * 96.0)))
        reader_page_h = max(320, int(round(sh_i / float(sdpi_i) * 96.0)))
    else:
        reader_page_w, reader_page_h = get_preview_device_css_dimensions(device_frame_id)
    try:
        vp_w = int(viewport_width or 0)
        vp_h = int(viewport_height or 0)
    except (TypeError, ValueError):
        vp_w, vp_h = 0, 0
    if vp_w >= 120:
        fit_w = max(120, vp_w - 8)
        reader_zoom = fit_w / float(max(1, reader_page_w))
        if vp_h >= 160:
            reader_zoom = min(reader_zoom, (vp_h - 4) / float(max(1, reader_page_h)))
        reader_zoom = max(0.35, min(1.35, reader_zoom))
    else:
        reader_zoom = 1.0
    base_fs_disp = tr("styles.base_font_default") if base_fs_val == "default" else base_fs_val
    pf_val = st.get("pdf_frame", "0")
    note_bg = st["note_bg"]
    if norm_display_mode == "dark":
        fallback_bg = "#1B1E24"
        fallback_fg = "#E2E4E9"
        fallback_muted = "#8B93A3"
        fallback_border = "#353B47"
        fallback_note_bg = "#252A34"
    elif eink_style:
        fallback_bg = _sanitize_css_value(eink_style.get("paper_bg"), "#ECEAE2")
        fallback_fg = _sanitize_css_value(eink_style.get("paper_text"), "#242422")
        fallback_muted = "#666662"
        fallback_border = "#C5C2B8"
        fallback_note_bg = "#E4E1D7"
    else:
        fallback_bg = "#FDFBF7"
        fallback_fg = "#222222"
        fallback_muted = "#777268"
        fallback_border = "#D5CFC2"
        fallback_note_bg = "#F7F4EC"

    fallback_color_overrides = {}
    if not rich_html:
        # QTextBrowser не поддерживает CSS filter: grayscale(...) и каскад dark-режима
        # поверх inline style="color: ..." — подменяем цвета элементов напрямую.
        if norm_display_mode == "dark":
            fallback_color_overrides = {
                "h1_cl": "#F1F3F7",
                "auth_cl": "#C8CEDB",
                "h2_cl": "#F1F3F7",
                "h3_cl": "#E2E4E9",
                "h4_cl": "#D9DDE5",
                "h5_cl": "#C8CEDB",
                "drop_color": "#F1F3F7",
                "anno_color": "#C8CEDB",
                "epi_color": "#B6BDCC",
                "poem_color": "#D9DDE5",
                "note_color": "#C8CEDB",
                "img_cap_cl": "#A6AEBE",
            }
        elif effective_gray:
            fallback_color_overrides = {
                "h1_cl": "#1A1A1A",
                "auth_cl": "#333333",
                "h2_cl": "#1A1A1A",
                "h3_cl": "#262626",
                "h4_cl": "#333333",
                "h5_cl": "#3F3F3F",
                "drop_color": "#1A1A1A",
                "anno_color": "#3A3A38",
                "epi_color": "#4A4A46",
                "poem_color": "#2C2C2A",
                "note_color": "#3A3A38",
                "img_cap_cl": "#4A4A46",
            }

    note_bg_css = note_bg if note_bg != "transparent" else "#FDFBF7"
    if not rich_html and (norm_display_mode == "dark" or effective_gray):
        note_bg_css = fallback_note_bg

    return {
        **st,
        **fallback_color_overrides,
        "rich_html": bool(rich_html),
        "display_mode": norm_display_mode,
        "effective_gray": effective_gray,
        "fallback_bg": fallback_bg,
        "fallback_fg": fallback_fg,
        "fallback_muted": fallback_muted,
        "fallback_border": fallback_border,
        "viewport_width": vp_w,
        "viewport_height": vp_h,
        "font_faces": font_faces,
        "para_stack": para_stack,
        "title_stack": title_stack,
        "author_stack": author_stack,
        "drop_stack": drop_stack,
        "para_disp": _disp_font(para_file),
        "title_disp": _disp_font(title_file),
        "author_disp": _disp_font(author_file),
        "drop_disp": _disp_font(drop_file),
        "preview_base_font_size": preview_base_fs,
        "base_font_size_px": base_fs_px,
        "base_font_size_disp": base_fs_disp,
        "preview_line_height_css": preview_line_height_css,
        "note_bg_css": note_bg_css,
        "page_outline_css": f"outline: {pf_val} solid #EBE8E0;" if pf_val != "0" else "",
        "gray_css": "filter: grayscale(100%);" if effective_gray else "",
        "image_color_profile": str(image_color_profile or "none"),
        "simulate_eink": effective_simulate_eink,
        "image_color_profile_custom": image_color_profile_custom,
        "eink_override_css": eink_override_css,
        "single_page_mode": bool(single_page_mode),
        "highlight_margins": bool(highlight_margins),
        "inspect_mode": bool(inspect_mode),
        "device_frame_id": str(device_frame_id or ""),
        "reader_page_w": reader_page_w,
        "reader_page_h": reader_page_h,
        "reader_zoom": reader_zoom,
        "annotation_enable": bool(annotation_enable),
    }


def build_full_preview_html(
    st,
    font_families,
    svg_mode,
    fonts_dir,
    app_name,
    app_version,
    p_al_lbl,
    img_al_lbl,
    for_browser=False,
    grayscale=False,
    book_preview=None,
    dropcaps_enable=True,
    use_web_engine=False,
    image_color_profile="none",
    simulate_eink=False,
    image_color_profile_custom=None,
    vignettes_enabled=False,
    vignettes_slots=None,
    vignettes_base_dir=None,
    single_page_mode=False,
    display_mode=None,
    reader_font_scale=100,
    highlight_margins=False,
    inspect_mode=False,
    device_frame_id=None,
    viewport_width=0,
    viewport_height=0,
    annotation_enable=True,
    screen_width=0,
    screen_height=0,
    screen_dpi=0,
):
    """Собирает HTML-страницу для встроенного превью (WKWebView / WebView2 / QWebEngineView / QTextEdit) или браузера."""
    import html as _html

    rich_html = bool(for_browser or use_web_engine)
    ctx = _prepare_preview_style_context(
        st,
        font_families,
        fonts_dir,
        rich_html,
        grayscale,
        image_color_profile=image_color_profile,
        simulate_eink=simulate_eink,
        image_color_profile_custom=image_color_profile_custom,
        single_page_mode=single_page_mode,
        display_mode=display_mode,
        reader_font_scale=reader_font_scale,
        highlight_margins=highlight_margins,
        inspect_mode=inspect_mode,
        device_frame_id=device_frame_id,
        viewport_width=viewport_width,
        viewport_height=viewport_height,
        annotation_enable=annotation_enable,
        screen_width=screen_width,
        screen_height=screen_height,
        screen_dpi=screen_dpi,
    )
    vig_html = {}
    if vignettes_enabled and isinstance(vignettes_slots, dict):
        vig_base = vignettes_base_dir or (os.path.dirname(os.path.abspath(fonts_dir)) if fonts_dir else "")
        for slot_key, slot_val in vignettes_slots.items():
            rendered = _render_vignette_slot_html(slot_val, vig_base, gray_css=ctx.get("gray_css", ""))
            if rendered:
                vig_html[slot_key] = rendered
    ctx["vignette_html"] = vig_html
    is_book_mode = bool(book_preview and (book_preview.get("title") or book_preview.get("blocks")))

    if is_book_mode:
        running_title, cover_html, right_parts, body_parts, extra_table_html = _build_book_mode_preview_parts(
            book_preview, ctx, dropcaps_enable
        )
    else:
        running_title, cover_html, right_parts, body_parts, extra_table_html = _build_sample_mode_preview_parts(
            ctx, svg_mode, p_al_lbl, img_al_lbl
        )

    right_inner = "\n            ".join(right_parts)
    running_header_esc = _html.escape(running_title)
    footer_note = tr("preview.sample_footer", app=app_name, ver=app_version)

    if not rich_html:
        return _render_preview_fallback_html(
            ctx, app_name, running_header_esc, cover_html, right_inner, body_parts, extra_table_html, footer_note
        )
    return _render_preview_rich_html(
        ctx, app_name, running_header_esc, cover_html, right_inner, body_parts, extra_table_html, footer_note
    )
