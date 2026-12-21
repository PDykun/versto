"""HTML и CSS шаблоны двухстраничного и резервного предпросмотра книг.

Чистый Python-модуль без зависимостей от PyQt6.
"""

from __future__ import annotations

import re

from core.i18n import tr

_PREVIEW_RICH_CSS_TEMPLATE = """    __FONT_FACES__
    * {
        box-sizing: border-box;
    }
    body {
        background-color: #E5E1D8;
        color: #1E1E1E;
        font-family: __PARA_STACK__;
        font-weight: normal;
        font-style: normal;
        font-size: 15px;
        margin: 0;
        padding: 24px 20px 32px 20px;
        line-height: 1.48;
    }
    .book-container {
        max-width: 1120px;
        margin: 0 auto;
        display: flex;
        flex-direction: column;
        gap: 28px;
    }
    .book-spread {
        position: relative;
        background-color: #FDFBF7;
        border-radius: 6px;
        box-shadow: 0 8px 28px rgba(0, 0, 0, 0.14), 0 1px 4px rgba(0, 0, 0, 0.08);
        __PAGE_OUTLINE_CSS__
        overflow: hidden;
    }
    .title-spread {
        display: grid;
        grid-template-columns: 1fr 1fr;
        min-height: 600px;
    }
    .book-page {
        position: relative;
        display: flex;
        flex-direction: column;
        min-width: 0;
    }
    .cover-page {
        align-items: stretch;
        justify-content: stretch;
        padding: 0;
        background: #FDFBF7;
        border-right: 1px solid #E5DFD3;
        overflow: hidden;
    }
    .cover-page::after {
        content: "";
        position: absolute;
        top: 0;
        right: 0;
        bottom: 0;
        width: 22px;
        background: linear-gradient(to right, rgba(0, 0, 0, 0) 0%, rgba(0, 0, 0, 0.14) 100%);
        pointer-events: none;
    }
    .book-cover-img {
        display: block;
        width: 100%;
        height: 100%;
        min-height: 600px;
        object-fit: cover;
        object-position: center;
        border-radius: 0;
        box-shadow: none;
    }
    .cover-placeholder {
        width: 100%;
        height: 100%;
        min-height: 600px;
        background: linear-gradient(155deg, #FBF8F1 0%, #EFE8D8 100%);
        border: none;
        border-radius: 0;
        padding: 28px;
        box-shadow: none;
        display: flex;
        align-items: stretch;
        justify-content: center;
    }
    .cover-ph-inner {
        flex: 1;
        border: 2px double #B8AA92;
        padding: 28px 20px;
        display: flex;
        flex-direction: column;
        align-items: center;
        justify-content: center;
        text-align: center;
        gap: 14px;
    }
    .cover-ph-author {
        font-size: 16px;
        color: #4A4338;
        letter-spacing: 0.03em;
    }
    .cover-ph-ornament {
        font-size: 20px;
        color: #9C8B70;
    }
    .cover-ph-title {
        font-size: 24px;
        font-weight: bold;
        color: #2B241B;
        line-height: 1.25;
    }
    .cover-ph-series {
        font-size: 13px;
        color: #6B6254;
        font-style: italic;
        margin-top: 6px;
    }
    .title-page {
        justify-content: space-between;
        padding: 22px 44px 18px 46px;
        background: linear-gradient(to left, #FDFBF7 94%, #F6F2EA 100%);
        box-shadow: inset 18px 0 24px -18px rgba(0, 0, 0, 0.14);
    }
    .running-header, .spread-header {
        text-align: center;
        font-size: 12px;
        font-style: normal;
        font-weight: normal;
        color: #8A857C;
        letter-spacing: 0.01em;
        min-height: 18px;
    }
    .title-page-body {
        margin: auto 0;
        padding: 14px 0;
        font-size: __BASE_FONT_SIZE__;
    }
    .page-num {
        display: block;
        text-align: center;
        font-size: 12px;
        font-style: normal;
        font-weight: normal;
        color: #8A857C;
    }
    .text-spread {
        padding: 22px 44px 18px 44px;
    }
    .text-spread::before {
        content: "";
        position: absolute;
        top: 0;
        bottom: 0;
        left: 50%;
        width: 36px;
        transform: translateX(-50%);
        background: linear-gradient(
            to right,
            rgba(0, 0, 0, 0) 0%,
            rgba(0, 0, 0, 0.055) 48%,
            rgba(0, 0, 0, 0.09) 50%,
            rgba(0, 0, 0, 0.045) 52%,
            rgba(0, 0, 0, 0) 100%
        );
        pointer-events: none;
    }
    .spread-header {
        margin-bottom: 16px;
    }
    .book-columns {
        column-count: 2;
        column-gap: 72px;
        column-fill: balance;
        min-height: 520px;
        font-size: __BASE_FONT_SIZE__;
        hyphens: auto;
        -webkit-hyphens: auto;
    }
    .book-columns p {
        font-style: normal;
        font-weight: normal;
        line-height: 1.45;
        margin: 0;
        orphans: 2;
        widows: 2;
    }
    .chapter-heading {
        break-after: avoid;
        -webkit-column-break-after: avoid;
    }
    .spread-footer {
        display: grid;
        grid-template-columns: 1fr 1fr;
        gap: 72px;
        margin-top: 18px;
    }
    .divider {
        border: none;
        border-top: 1px dashed #d5cfc2;
        margin: 14px 0;
    }
    .book-meta-card {
        background-color: #FDFBF7;
        border-radius: 6px;
        padding: 18px 24px;
        box-shadow: 0 4px 16px rgba(0, 0, 0, 0.10);
    }
    .preview-footer {
        text-align: center;
        font-size: 12px;
        font-style: italic;
        color: #777268;
        margin-top: 2px;
    }
    body.single-page-mode {
        background-color: transparent;
        padding: 0;
    }
    body.single-page-mode .book-container {
        max-width: 100%;
        gap: 14px;
    }
    body.single-page-mode .book-spread {
        border-radius: 0;
        box-shadow: none;
    }
    body.single-page-mode .title-spread {
        grid-template-columns: 1fr;
        min-height: 0;
    }
    body.single-page-mode .cover-page {
        border-right: none;
        border-bottom: none;
        min-height: 0;
        padding: 14px 18px 4px 18px;
        background: transparent;
    }
    body.single-page-mode .cover-page::after,
    body.single-page-mode .text-spread::before {
        display: none;
    }
    body.single-page-mode .book-cover-img {
        min-height: 0;
        max-height: 320px;
        width: auto;
        max-width: 100%;
        object-fit: contain;
        margin: 0 auto;
        border-radius: 3px;
    }
    body.single-page-mode .cover-placeholder {
        min-height: 0;
        height: auto;
        padding: 0;
        background: transparent;
    }
    body.single-page-mode .cover-ph-inner {
        border: 1.5px double rgba(128, 128, 128, 0.36);
        padding: 14px 12px;
        gap: 6px;
        border-radius: 2px;
    }
    body.single-page-mode .cover-ph-author {
        font-size: 13px;
        font-style: italic;
    }
    body.single-page-mode .cover-ph-ornament {
        font-size: 13px;
    }
    body.single-page-mode .cover-ph-title {
        font-size: 18px;
        line-height: 1.22;
    }
    body.single-page-mode .cover-ph-series {
        font-size: 11px;
        margin-top: 2px;
    }
    body.single-page-mode .title-page {
        box-shadow: none;
        padding: 10px 22px 14px 22px;
        background: transparent;
    }
    body.single-page-mode .text-spread {
        padding: 10px 22px 16px 22px;
    }
    body.single-page-mode .book-columns {
        column-count: 1;
        min-height: 0;
    }
    body.single-page-mode .spread-footer {
        grid-template-columns: 1fr;
        gap: 0;
    }
    .reader-pages-stage {
        width: 100%;
        margin: 0 auto;
        display: flex;
        flex-direction: column;
        align-items: center;
        gap: 10px;
        padding: 0 0 12px 0;
    }
    .reader-page {
        position: relative;
        width: __READER_PAGE_W__px;
        min-height: __READER_PAGE_H__px;
        zoom: __READER_ZOOM__;
        background-color: #FDFBF7;
        color: #1E1E1E;
        box-sizing: border-box;
        display: flex;
        flex-direction: column;
        border-bottom: 1px solid #DFD9CC;
        __PAGE_OUTLINE_CSS__
        overflow: hidden;
    }
    .reader-page-cover {
        height: __READER_PAGE_H__px;
        padding: 0;
        align-items: stretch;
        justify-content: center;
    }
    body.single-page-mode .reader-page-cover .book-cover-img,
    .reader-page-cover .book-cover-img {
        display: block;
        width: 100%;
        height: 100%;
        min-height: 0;
        max-height: none;
        max-width: 100%;
        object-fit: contain;
        object-position: center;
        margin: 0;
        border-radius: 0;
    }
    body.single-page-mode .reader-page-cover .cover-placeholder,
    .reader-page-cover .cover-placeholder {
        width: 100%;
        height: 100%;
        min-height: 0;
        padding: 28px;
        background: linear-gradient(155deg, #FBF8F1 0%, #EFE8D8 100%);
    }
    body.single-page-mode .reader-page-cover .cover-ph-inner,
    .reader-page-cover .cover-ph-inner {
        border: 2px double rgba(128, 128, 128, 0.42);
        padding: 28px 22px;
        gap: 14px;
    }
    body.single-page-mode .reader-page-cover .cover-ph-author,
    .reader-page-cover .cover-ph-author {
        font-size: 16px;
    }
    body.single-page-mode .reader-page-cover .cover-ph-title,
    .reader-page-cover .cover-ph-title {
        font-size: 26px;
        line-height: 1.24;
    }
    body.single-page-mode .reader-page-cover .cover-ph-series,
    .reader-page-cover .cover-ph-series {
        font-size: 13px;
        margin-top: 6px;
    }
    .reader-page-inner {
        flex: 1;
        padding: __PAGE_M_TOP__ __PAGE_M_RIGHT__ __PAGE_M_BOTTOM__ __PAGE_M_LEFT__;
        font-size: __BASE_FONT_SIZE__;
        hyphens: auto;
        -webkit-hyphens: auto;
    }
    .reader-page-inner p {
        font-style: normal;
        font-weight: normal;
        line-height: 1.45;
        margin: 0;
    }
    .reader-page-title .reader-page-inner {
        display: flex;
        flex-direction: column;
        justify-content: flex-start;
        padding-top: calc(__PAGE_M_TOP__ + 24px);
    }
    .reader-anno-heading {
        font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
        font-size: 14pt;
        font-weight: 600;
        margin: 0 0 12px 0;
        color: inherit;
    }
    .reader-page-footer {
        text-align: center;
        font-size: 10pt;
        color: #8A857C;
        padding: 4px 12px 8px 12px;
    }
    body.highlight-margins .title-page,
    body.highlight-margins .text-spread,
    body.highlight-margins .reader-page {
        outline: 1.5px dashed #3B82F6;
        outline-offset: -10px;
    }
    body.highlight-margins .title-page-body,
    body.highlight-margins .book-columns,
    body.highlight-margins .reader-page-inner {
        box-shadow: inset 0 0 0 1px rgba(59, 130, 246, 0.45);
        background-color: rgba(59, 130, 246, 0.03);
    }
    a.inspect-link {
        color: inherit;
        text-decoration: none;
        display: block;
        border-radius: 4px;
        transition: outline-color 0.12s ease, background-color 0.12s ease;
    }
    body.inspect-mode a.inspect-link {
        outline: 1.5px dashed transparent;
        outline-offset: 2px;
        cursor: crosshair;
    }
    body.inspect-mode a.inspect-link:hover {
        outline-color: #3B82F6;
        background-color: rgba(59, 130, 246, 0.08);
    }
    @media (max-width: 760px) {
        .title-spread {
            grid-template-columns: 1fr;
        }
        .cover-page {
            border-right: none;
            border-bottom: 1px solid #E5DFD3;
            box-shadow: none;
        }
        .cover-page::after {
            display: none;
        }
        .book-cover-img {
            min-height: 0;
            max-height: 75vh;
        }
        .title-page {
            box-shadow: none;
        }
        .text-spread::before {
            display: none;
        }
        .book-columns {
            column-count: 1;
        }
        .spread-footer {
            grid-template-columns: 1fr;
        }
    }"""


_CLOSE_STYLE_TAG_RE = re.compile(r"<\s*/\s*style", re.IGNORECASE)


def _sanitize_inline_style_block(css_text: str) -> str:
    """Нейтрализует попытки закрыть тег </style> внутри пользовательского CSS (defense-in-depth)."""
    if not css_text:
        return ""
    return _CLOSE_STYLE_TAG_RE.sub(r"<\/style", str(css_text))


def _build_preview_stylesheet(ctx):
    """Формирует CSS-стили предпросмотра (разворот или постраничный ридер) из шаблона и контекста."""
    custom_enabled = ctx.get("custom_css_enabled", "true") != "false"
    custom_css = _sanitize_inline_style_block((ctx.get("custom_css") or "").strip()) if custom_enabled else ""
    custom_block = f"\n    /* === CUSTOM CSS === */\n{custom_css}" if custom_css else ""
    lh_override = ctx.get("preview_line_height_css", "")
    reader_w = str(int(ctx.get("reader_page_w", 404)))
    reader_h = str(int(ctx.get("reader_page_h", 538)))
    reader_zoom = f"{float(ctx.get('reader_zoom', 1.0)):.4f}"
    return (
        _PREVIEW_RICH_CSS_TEMPLATE
        .replace("__FONT_FACES__", ctx["font_faces"])
        .replace("__PARA_STACK__", ctx["para_stack"])
        .replace("__BASE_FONT_SIZE__", ctx["preview_base_font_size"])
        .replace("__PAGE_OUTLINE_CSS__", ctx["page_outline_css"])
        .replace("__READER_PAGE_W__", reader_w)
        .replace("__READER_PAGE_H__", reader_h)
        .replace("__READER_ZOOM__", reader_zoom)
        .replace("__PAGE_M_TOP__", str(ctx.get("page_margin_top", "10px")))
        .replace("__PAGE_M_RIGHT__", str(ctx.get("page_margin_right", "10px")))
        .replace("__PAGE_M_BOTTOM__", str(ctx.get("page_margin_bottom", "5px")))
        .replace("__PAGE_M_LEFT__", str(ctx.get("page_margin_left", "10px")))
        + lh_override
        + ctx.get("eink_override_css", "")
        + custom_block
    )


_FALLBACK_COVER_IMG_RE = re.compile(r"<img\b([^>]*class=\"book-cover-img\"[^>]*)>", re.IGNORECASE)


def _constrain_fallback_cover_img(html_fragment: str, max_width_px: int) -> str:
    """Добавляет явный HTML-атрибут width к обложке для QTextBrowser (игнорирует CSS max-width/object-fit)."""
    if not html_fragment or "book-cover-img" not in html_fragment:
        return html_fragment

    def _add_width(match: re.Match[str]) -> str:
        attrs = match.group(1)
        if re.search(r'\bwidth\s*=', attrs, re.IGNORECASE):
            return match.group(0)
        return f'<img width="{int(max_width_px)}"{attrs}>'

    return _FALLBACK_COVER_IMG_RE.sub(_add_width, html_fragment, count=1)


def _render_preview_fallback_html(
    ctx,
    app_name,
    running_header_esc,
    cover_html,
    right_inner,
    body_parts,
    extra_table_html,
    footer_note,
):
    """Собирает упрощённый HTML-документ для резервного QTextBrowser (одностраничный или разворот)."""
    bg = ctx.get("fallback_bg", "#FDFBF7")
    fg = ctx.get("fallback_fg", "#222222")
    muted = ctx.get("fallback_muted", "#8A857C")
    border = ctx.get("fallback_border", "#E5DFD3")
    lh_val = ctx.get("line_height", "default")
    line_height_css = lh_val if (lh_val and lh_val != "default") else "1.48"
    custom_enabled = ctx.get("custom_css_enabled", "true") != "false"
    custom_css = _sanitize_inline_style_block(ctx.get("custom_css", "")) if custom_enabled else ""
    try:
        vp_w = int(ctx.get("viewport_width") or 0)
    except (TypeError, ValueError):
        vp_w = 0

    if ctx.get("single_page_mode"):
        cover_w = max(160, min(260, vp_w - 48)) if vp_w >= 200 else 220
        reader_pages = ctx.get("reader_pages") or []
        page_blocks = []
        if reader_pages:
            for idx, page in enumerate(reader_pages):
                p_id = page.get("id", "")
                id_attr = f' id="{p_id}"' if p_id else ""
                p_kind = page.get("kind", "body")
                p_html = page.get("html", "")
                if p_kind == "cover":
                    p_html = f'<div style="text-align: center;">{_constrain_fallback_cover_img(p_html, cover_w)}</div>'
                p_num = page.get("page_num")
                num_html = (
                    f'<div style="text-align: center; font-size: 85%; color: {muted}; margin-top: 8px;">{p_num}</div>'
                    if p_num is not None
                    else ""
                )
                sep = '<hr class="divider">' if idx > 0 else ""
                page_blocks.append(
                    f'{sep}<div{id_attr} class="reader-page-fallback">{p_html}{num_html}</div>'
                )
        else:
            scaled_cover = _constrain_fallback_cover_img(cover_html, cover_w)
            page_blocks.append(f'<div id="sec-cover" style="text-align: center;">{scaled_cover}</div>')
            if right_inner:
                page_blocks.append(
                    f'<hr class="divider"><div id="sec-title">'
                    f'<div style="text-align: center; font-size: 85%; color: {muted}; margin-bottom: 10px;">'
                    f'{running_header_esc}</div>{right_inner}</div>'
                )
            if body_parts:
                page_blocks.append(
                    f'<hr class="divider"><div id="sec-chapter">{" ".join(body_parts)}</div>'
                )
        body_markup = "\n".join(page_blocks)
    else:
        cover_w = max(140, min(200, (vp_w // 2) - 48)) if vp_w >= 360 else 180
        scaled_cover = _constrain_fallback_cover_img(cover_html, cover_w)
        fallback_spread2 = ""
        if body_parts:
            weights = [max(len(re.sub(r'<[^>]+>', '', p)), 60) for p in body_parts]
            half = sum(weights) / 2.0
            acc = 0
            split_idx = max(1, len(body_parts) // 2)
            for idx_p, w_p in enumerate(weights):
                acc += w_p
                if acc >= half:
                    split_idx = idx_p + 1
                    break
            left_col_html = "\n".join(body_parts[:split_idx])
            right_col_html = "\n".join(body_parts[split_idx:])
            fallback_spread2 = f"""
<hr class="divider">
<div style="text-align: center; font-size: 85%; color: {muted}; margin-bottom: 10px;">{running_header_esc}</div>
<table width="100%" cellpadding="14" cellspacing="0">
    <tr>
        <td width="50%" valign="top" style="border-right: 1px solid {border}; padding-right: 22px;">{left_col_html}</td>
        <td width="50%" valign="top" style="padding-left: 22px;">{right_col_html}</td>
    </tr>
    <tr>
        <td align="center" style="font-size: 85%; color: {muted}; padding-top: 8px;">3</td>
        <td align="center" style="font-size: 85%; color: {muted}; padding-top: 8px;">4</td>
    </tr>
</table>"""
        body_markup = f"""<table width="100%" cellpadding="14" cellspacing="0">
    <tr>
        <td width="46%" align="center" valign="middle" style="border-right: 1px solid {border}; padding: 0;">{scaled_cover}</td>
        <td width="54%" valign="top" style="padding-left: 22px;">
            <div style="text-align: center; font-size: 85%; color: {muted}; margin-bottom: 10px;">{running_header_esc}</div>
            {right_inner}
        </td>
    </tr>
    <tr>
        <td align="center" style="font-size: 85%; color: {muted};"></td>
        <td align="center" style="font-size: 85%; color: {muted};">2</td>
    </tr>
</table>
{fallback_spread2}
{extra_table_html}"""

    return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<title>{tr("preview.html_title", app=app_name)}</title>
<style>
    body {{
        background-color: {bg};
        color: {fg};
        font-family: {ctx["para_stack"]};
        font-size: {ctx["preview_base_font_size"]};
        font-style: normal;
        font-weight: normal;
        margin: 0;
        padding: 12px;
        line-height: {line_height_css};
    }}
    p {{
        margin: 0;
        font-style: normal;
        font-weight: normal;
    }}
    .divider {{ border: none; border-top: 1px dashed {border}; margin: 14px 0; }}
    .reader-anno-heading {{ font-weight: bold; font-size: 110%; margin: 0 0 8px 0; color: {fg}; }}
    {custom_css}
</style>
</head>
<body>
{body_markup}
<div style="text-align: center; font-size: 85%; font-style: italic; color: {muted}; margin-top: 18px;">{footer_note}</div>
</body>
</html>"""


def _render_preview_rich_html(
    ctx,
    app_name,
    running_header_esc,
    cover_html,
    right_inner,
    body_parts,
    extra_table_html,
    footer_note,
):
    """Собирает полноценный HTML-документ с двухстраничными разворотами для WebView/браузера."""
    body_inner = "\n            ".join(body_parts)
    text_spread_html = ""
    if body_parts:
        text_spread_html = f"""
    <section class="book-spread text-spread">
        <div class="spread-header">{running_header_esc}</div>
        <div class="book-columns">
            {body_inner}
        </div>
        <div class="spread-footer">
            <span class="page-num">3</span>
            <span class="page-num">4</span>
        </div>
    </section>"""

    body_classes = []
    if ctx.get("single_page_mode"):
        body_classes.append("single-page-mode")
    if ctx.get("highlight_margins"):
        body_classes.append("highlight-margins")
    if ctx.get("inspect_mode"):
        body_classes.append("inspect-mode")
    body_cls_attr = f' class="{" ".join(body_classes)}"' if body_classes else ""
    stylesheet = _build_preview_stylesheet(ctx)

    reader_pages = ctx.get("reader_pages") if ctx.get("single_page_mode") else None
    if reader_pages:
        page_sections = []
        for page in reader_pages:
            p_id = page.get("id", "")
            id_attr = f' id="{p_id}"' if p_id else ""
            p_kind = page.get("kind", "body")
            p_html = page.get("html", "")
            p_num = page.get("page_num")
            if p_kind == "cover":
                page_sections.append(
                    f'    <section{id_attr} class="reader-page reader-page-cover">\n'
                    f'        {p_html}\n'
                    f'    </section>'
                )
            else:
                footer_html = (
                    f'        <div class="reader-page-footer">{p_num}</div>\n'
                    if p_num is not None
                    else ""
                )
                page_sections.append(
                    f'    <section{id_attr} class="reader-page reader-page-{p_kind}">\n'
                    f'        <div class="reader-page-inner">\n'
                    f'            {p_html}\n'
                    f'        </div>\n'
                    f'{footer_html}'
                    f'    </section>'
                )
        stage_html = "\n".join(page_sections)
        body_content = f"""<div class="reader-pages-stage">
{stage_html}
    <div class="preview-footer">{footer_note}</div>
</div>"""
    else:
        body_content = f"""<div class="book-container">
    <section class="book-spread title-spread">
        <div id="sec-cover" class="book-page cover-page">
            {cover_html}
        </div>
        <div class="book-page title-page">
            <div class="running-header">{running_header_esc}</div>
            <div class="title-page-body">
                {right_inner}
            </div>
            <div class="page-num">2</div>
        </div>
    </section>
    {text_spread_html}
    {extra_table_html}
    <div class="preview-footer">{footer_note}</div>
</div>"""

    return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; font-src data:;">
<title>{tr("preview.html_title", app=app_name)}</title>
<style>
{stylesheet}
</style>
</head>
<body{body_cls_attr}>
{body_content}
</body>
</html>"""
