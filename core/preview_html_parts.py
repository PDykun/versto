"""HTML-блоки предпросмотра для режимов реальной книги и встроенного образца.

Чистый Python-модуль без зависимостей от PyQt6.
"""

from __future__ import annotations

import re

from core.i18n import tr
from core.logger import get_logger


def _render_preview_cover_placeholder(author_text, title_text, ctx, series_text=""):
    """Рендерит типографскую заглушку обложки для предпросмотра."""
    import html as _html

    a_esc = _html.escape(author_text or "")
    t_esc = _html.escape(title_text or "")
    s_esc = _html.escape(series_text or "")
    if not ctx.get("rich_html", True):
        fg = ctx.get("fallback_fg", "#2B241B")
        muted = ctx.get("fallback_muted", "#6B6254")
        border = ctx.get("fallback_border", "#B8AA92")
        s_html = (
            f'<div style="font-size: 90%; color: {muted}; font-style: italic; margin-top: 6px;">{s_esc}</div>'
            if s_esc
            else ""
        )
        return (
            f'<div class="cover-placeholder" style="border: 1px solid {border}; padding: 18px 14px; '
            f'margin: 6px auto 10px auto; text-align: center;">'
            f'  <div style="font-family: {ctx["author_stack"]}; font-style: {ctx["auth_style"]}; '
            f'font-size: 95%; color: {muted}; margin-bottom: 8px;">{a_esc}</div>'
            f'  <div style="font-size: 90%; color: {muted}; margin: 6px 0;">* * *</div>'
            f'  <div style="font-family: {ctx["title_stack"]}; font-size: 135%; font-weight: bold; '
            f'color: {fg}; margin-top: 6px;">{t_esc}</div>'
            f'  {s_html}'
            f'</div>'
        )
    s_html = f'<div class="cover-ph-series">{s_esc}</div>' if s_esc else ""
    return (
        f'<div class="cover-placeholder" style="{ctx["gray_css"]}">'
        f'  <div class="cover-ph-inner">'
        f'    <div class="cover-ph-author" style="font-family: {ctx["author_stack"]}; font-style: {ctx["auth_style"]};">{a_esc}</div>'
        f'    <div class="cover-ph-ornament">&#10086;</div>'
        f'    <div class="cover-ph-title" style="font-family: {ctx["title_stack"]};">{t_esc}</div>'
        f'    {s_html}'
        f'  </div>'
        f'</div>'
    )


def _process_preview_data_uri(data_uri, image_color_profile="none", simulate_eink=False, custom_profile=None):
    """Обрабатывает data:image/... URI обложки через единый пайплайн Pillow (оптимизация + имитация E Ink)."""
    import base64 as _b64

    from core.image_optimizer import optimize_and_preview_image_bytes

    if not data_uri or not str(data_uri).startswith("data:image/"):
        return data_uri, False
    m = re.match(r"^data:(image/[a-zA-Z0-9.+-]+);base64,([A-Za-z0-9+/=\s]+)$", str(data_uri))
    if not m:
        return data_uri, False
    mime, b64_body = m.group(1), m.group(2)
    if "svg" in mime.lower():
        return data_uri, False
    try:
        raw_bytes = _b64.b64decode(b64_body)
        out_bytes, out_mime = optimize_and_preview_image_bytes(
            raw_bytes,
            mime=mime,
            profile_id=image_color_profile,
            simulate_eink=simulate_eink,
            custom_profile=custom_profile,
        )
        if out_bytes:
            encoded = _b64.b64encode(out_bytes).decode("ascii")
            return f"data:{out_mime};base64,{encoded}", True
    except Exception as e:
        get_logger("css_preview").debug("Ошибка оптимизации обложки превью: %s", e)
    return data_uri, False


_PREVIEW_ALLOWED_INLINE_TAGS = frozenset({"i", "b", "sup", "sub", "s", "em", "strong", "br"})
_PREVIEW_FOOTNOTE_SUP_STYLE = "color: #2563eb; font-weight: bold; font-size: 75%;"
_SAFE_PREVIEW_COVER_DATA_URI_RE = re.compile(
    r"^data:image/(?:png|jpeg|jpg|webp|gif);base64,[A-Za-z0-9+/=\s]+$",
    re.IGNORECASE,
)


def _sanitize_preview_inline_html(fragment):
    """Санитизирует HTML-фрагмент превью книги, оставляя только безопасные строчные теги."""
    import html as _html
    from html.parser import HTMLParser

    raw = str(fragment or "")
    if not raw:
        return ""
    if "<" not in raw and ">" not in raw:
        return raw

    class _SafeInlineHTMLSanitizer(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=False)
            self.parts = []
            self.open_stack = []

        def handle_starttag(self, tag, attrs):
            t = tag.lower()
            if t not in _PREVIEW_ALLOWED_INLINE_TAGS:
                return
            if t == "br":
                self.parts.append("<br>")
                return
            if t == "sup":
                attr_map = {str(k).lower(): str(v or "").strip() for k, v in (attrs or [])}
                if attr_map.get("style") == _PREVIEW_FOOTNOTE_SUP_STYLE:
                    self.parts.append(f'<sup style="{_PREVIEW_FOOTNOTE_SUP_STYLE}">')
                else:
                    self.parts.append("<sup>")
            else:
                self.parts.append(f"<{t}>")
            self.open_stack.append(t)

        def handle_startendtag(self, tag, attrs):
            if tag.lower() == "br":
                self.parts.append("<br>")

        def handle_endtag(self, tag):
            t = tag.lower()
            if t not in _PREVIEW_ALLOWED_INLINE_TAGS or t == "br":
                return
            if t in self.open_stack:
                while self.open_stack:
                    top = self.open_stack.pop()
                    self.parts.append(f"</{top}>")
                    if top == t:
                        break

        def handle_data(self, data):
            self.parts.append(_html.escape(data, quote=False))

        def handle_entityref(self, name):
            self.parts.append(f"&{name};")

        def handle_charref(self, name):
            self.parts.append(f"&#{name};")

        def finish(self):
            while self.open_stack:
                self.parts.append(f"</{self.open_stack.pop()}>")
            return "".join(self.parts)

    parser = _SafeInlineHTMLSanitizer()
    try:
        parser.feed(raw)
        parser.close()
        return parser.finish()
    except Exception:
        return _html.escape(raw, quote=False)


def _build_book_mode_preview_parts(book_preview, ctx, dropcaps_enable):
    """Формирует HTML-блоки реальной книги для разворотов предпросмотра."""
    import html as _html

    running_title = book_preview.get("title") or ""
    if book_preview.get("series"):
        running_title = f'{book_preview["series"]} — {running_title}' if running_title else book_preview["series"]

    raw_uri = str(book_preview.get("cover_data_uri") or "").strip()
    if raw_uri and _SAFE_PREVIEW_COVER_DATA_URI_RE.fullmatch(raw_uri):
        img_style = ctx["gray_css"]
        if ctx.get("image_color_profile", "none") != "none" or ctx.get("simulate_eink") or ctx.get("image_color_profile_custom"):
            processed_uri, was_processed = _process_preview_data_uri(
                raw_uri,
                image_color_profile=ctx.get("image_color_profile", "none"),
                simulate_eink=bool(ctx.get("simulate_eink", False)),
                custom_profile=ctx.get("image_color_profile_custom"),
            )
            if _SAFE_PREVIEW_COVER_DATA_URI_RE.fullmatch(str(processed_uri or "").strip()):
                raw_uri = processed_uri
                if was_processed:
                    img_style = ""
        safe_cover_uri = _html.escape(raw_uri, quote=True)
        cover_html = (
            f'<img class="book-cover-img" src="{safe_cover_uri}" '
            f'style="{img_style}">'
        )
    else:
        cover_html = _render_preview_cover_placeholder(
            book_preview.get("author", ""),
            book_preview.get("title", ""),
            ctx,
            book_preview.get("series", ""),
        )

    vig_html = ctx.get("vignette_html") or {}
    title_parts = []
    if book_preview.get("author"):
        title_parts.append(
            _wrap_inspect_block(
                f'<div class="book-author" style="font-family: {ctx["author_stack"]}; font-size: {ctx["auth_sz"]}; color: {ctx["auth_cl"]}; '
                f'text-align: {ctx["auth_al"]}; font-style: {ctx["auth_style"]}; font-weight: bold; margin: 4px 0 6px 0;">'
                f'{_html.escape(book_preview["author"])}</div>',
                "headings",
                ctx,
            )
        )
    if book_preview.get("title"):
        if vig_html.get("book.title_top"):
            title_parts.append(_wrap_inspect_block(vig_html["book.title_top"], "vignettes", ctx))
        title_parts.append(
            _wrap_inspect_block(
                f'<div class="book-title" style="font-family: {ctx["title_stack"]}; font-size: {ctx["h1_sz"]}; color: {ctx["h1_cl"]}; '
                f'text-align: {ctx["h1_al"]}; font-weight: bold; font-style: normal; margin: 4px 0 8px 0;">'
                f'{_html.escape(book_preview["title"])}</div>',
                "headings",
                ctx,
            )
        )
        if vig_html.get("book.title_bottom"):
            title_parts.append(_wrap_inspect_block(vig_html["book.title_bottom"], "vignettes", ctx))
    if book_preview.get("series"):
        title_parts.append(
            f'<div style="font-family: {ctx["para_stack"]}; text-align: {ctx["sub_align"]}; font-style: italic; font-weight: bold; '
            f'color: #555555; margin-bottom: 14px;">{_html.escape(book_preview["series"])}</div>'
        )
    anno_block = ""
    if book_preview.get("annotation"):
        anno_html = "<br>".join(_sanitize_preview_inline_html(p) for p in book_preview["annotation"])
        anno_block = _wrap_inspect_block(
            f'<div style="font-family: {ctx["para_stack"]}; font-size: {ctx["anno_size"]}; color: {ctx["anno_color"]}; text-align: {ctx["anno_align"]}; '
            f'font-style: {ctx["anno_style"]}; font-weight: normal; margin: 10px 6px;">{anno_html}</div>',
            "extra",
            ctx,
        )
    epigraph_parts = []
    if book_preview.get("epigraph_lines"):
        epi_html = "<br>".join(_sanitize_preview_inline_html(ln) for ln in book_preview["epigraph_lines"])
        epigraph_parts.append(
            _wrap_inspect_block(
                f'<div id="sec-epigraph" style="font-family: {ctx["para_stack"]}; font-size: {ctx["epi_size"]}; color: {ctx["epi_color"]}; text-align: {ctx["epi_align"]}; '
                f'font-style: {ctx["epi_style"]}; margin-left: 22%; margin-top: 14px; margin-bottom: 4px;">{epi_html}</div>',
                "extra",
                ctx,
            )
        )
        if book_preview.get("epigraph_author"):
            epi_auth = _sanitize_preview_inline_html(book_preview["epigraph_author"])
            epigraph_parts.append(
                f'<div style="font-family: {ctx["para_stack"]}; font-size: {ctx["epi_size"]}; color: {ctx["epi_color"]}; text-align: {ctx["epi_align"]}; '
                f'font-weight: bold; font-style: normal; margin-left: 22%; margin-bottom: 10px;">'
                f'{epi_auth}</div>'
            )

    body_parts = []
    if book_preview.get("chapter_title"):
        if vig_html.get("chapter.title_top"):
            body_parts.append(_wrap_inspect_block(vig_html["chapter.title_top"], "vignettes", ctx))
        safe_chap_title = _sanitize_preview_inline_html(book_preview["chapter_title"])
        body_parts.append(
            _wrap_inspect_block(
                f'<div id="sec-chapter" class="chapter-heading" style="font-family: {ctx["para_stack"]}; font-size: {ctx["h2_sz"]}; color: {ctx["h2_cl"]}; '
                f'text-align: {ctx["h2_al"]}; font-weight: bold; font-style: normal; margin: 0 0 12px 0;">'
                f'{safe_chap_title}</div>',
                "headings",
                ctx,
            )
        )
        if vig_html.get("chapter.title_bottom"):
            body_parts.append(_wrap_inspect_block(vig_html["chapter.title_bottom"], "vignettes", ctx))

    dropcap_used = False
    for btype, bcontent in book_preview.get("blocks", []):
        safe_bcontent = _sanitize_preview_inline_html(bcontent) if btype != "empty" else ""
        if btype == "p":
            if dropcaps_enable and not dropcap_used:
                m_lead = re.match(
                    r'^((?:&(?:#\d+|#x[0-9A-Fa-f]+|[A-Za-z]+);|[^A-Za-zА-Яа-яЁё<&])*)([A-Za-zА-Яа-яЁё])([\s\S]*)$',
                    safe_bcontent,
                )
                if m_lead:
                    lead_punct, first_ch, rest = m_lead.group(1), m_lead.group(2), m_lead.group(3)
                    dropcap_used = True
                    if ctx.get("rich_html", True):
                        dropcap_span = (
                            f'<span class="dropcap" style="font-family: {ctx["drop_stack"]}; font-size: {ctx["drop_size"]}; '
                            f'color: {ctx["drop_color"]}; font-weight: bold; font-style: normal; float: left; line-height: 0.82; '
                            f'margin: 2px 6px 0 0;">{first_ch}</span>'
                        )
                    else:
                        dropcap_span = (
                            f'<span class="dropcap" style="font-family: {ctx["drop_stack"]}; font-size: 200%; '
                            f'color: {ctx["drop_color"]}; font-weight: bold; font-style: normal;">{first_ch}</span>'
                        )
                    body_parts.append(
                        _wrap_inspect_block(
                            f'<p class="has-dropcap" style="font-family: {ctx["para_stack"]}; font-weight: normal; font-style: normal; '
                            f'text-indent: 0; text-align: {ctx["p_align"]}; margin: 0;">'
                            f'{lead_punct}{dropcap_span}{rest}</p>',
                            "dropcap",
                            ctx,
                        )
                    )
                    continue
            body_parts.append(
                _wrap_inspect_block(
                    f'<p style="font-family: {ctx["para_stack"]}; font-weight: normal; font-style: normal; '
                    f'text-indent: {ctx["text_indent"]}; text-align: {ctx["p_align"]}; '
                    f'margin: {ctx["p_margin_top"]} {ctx["p_margin_right"]} {ctx["p_margin_bottom"]} {ctx["p_margin_left"]};">{safe_bcontent}</p>',
                    "body",
                    ctx,
                )
            )
        elif btype == "subtitle":
            body_parts.append(
                f'<div style="font-family: {ctx["para_stack"]}; text-align: {ctx["sub_align"]}; font-style: italic; font-weight: bold; '
                f'color: #555555; margin: 10px 0; break-after: avoid;">{safe_bcontent}</div>'
            )
        elif btype == "empty":
            body_parts.append('<div style="height: 0.8em;"></div>')
        elif btype == "poem":
            body_parts.append(
                _wrap_inspect_block(
                    f'<div id="sec-poem" style="font-family: {ctx["para_stack"]}; font-size: {ctx["poem_size"]}; color: {ctx["poem_color"]}; text-align: {ctx["poem_align"]}; '
                    f'font-style: {ctx["poem_style"]}; margin: 10px 1.8em; break-inside: avoid;">{safe_bcontent}</div>',
                    "extra",
                    ctx,
                )
            )
        elif btype == "cite":
            body_parts.append(
                _wrap_inspect_block(
                    f'<div style="font-family: {ctx["para_stack"]}; font-size: {ctx["epi_size"]}; color: {ctx["epi_color"]}; font-style: italic; '
                    f'margin: 10px 1.2em; padding-left: 10px; border-left: 2px solid #cbd5e1; break-inside: avoid;">{safe_bcontent}</div>',
                    "extra",
                    ctx,
                )
            )

    if book_preview.get("footnote_paras"):
        fn_title = _sanitize_preview_inline_html(book_preview.get("footnote_title", ""))
        fn_hdr = (
            f'<div style="font-weight: bold; margin-bottom: 4px;">[{fn_title}]</div>'
            if fn_title
            else ""
        )
        fn_body = "<br>".join(_sanitize_preview_inline_html(p) for p in book_preview["footnote_paras"])
        body_parts.append(
            _wrap_inspect_block(
                f'<div id="sec-footnote" style="font-family: {ctx["para_stack"]}; font-size: {ctx["note_size"]}; color: {ctx["note_color"]}; '
                f'background-color: {ctx["note_bg_css"]}; border: {ctx["note_border"]}; font-style: {ctx["note_style"]}; '
                f'padding: 8px 12px; border-radius: 4px; margin: 12px 0; break-inside: avoid;">'
                f'{fn_hdr}{fn_body}</div>',
                "extra",
                ctx,
            )
        )
    if vig_html.get("chapter.end"):
        body_parts.append(vig_html["chapter.end"])

    # В постраничном режиме ридера строго воспроизводим порядок страниц fb2cng:
    # Стр. 1: Обложка -> Стр. 2: Аннотация -> Стр. 3: Титульный лист -> Стр. 4+: Начало главы
    if ctx.get("single_page_mode"):
        reader_pages = [
            {"id": "sec-cover", "kind": "cover", "html": cover_html, "page_num": None},
        ]
        page_idx = 2
        if anno_block and ctx.get("annotation_enable", True):
            anno_title = _html.escape(tr("preview.sample_anno_lbl").rstrip(":").strip())
            anno_page_html = f'<div class="reader-anno-heading">{anno_title}</div>\n{anno_block}'
            reader_pages.append(
                {"id": "sec-annotation", "kind": "annotation", "html": anno_page_html, "page_num": page_idx}
            )
            page_idx += 1
        title_page_blocks = [*title_parts, *epigraph_parts]
        if title_page_blocks:
            reader_pages.append(
                {"id": "sec-title", "kind": "title", "html": "\n".join(title_page_blocks), "page_num": page_idx}
            )
            page_idx += 1
        if body_parts:
            chap_sec_id = "" if book_preview.get("chapter_title") else "sec-chapter"
            reader_pages.append(
                {"id": chap_sec_id, "kind": "body", "html": "\n".join(body_parts), "page_num": page_idx}
            )
        ctx["reader_pages"] = reader_pages
        return running_title, cover_html, title_page_blocks, body_parts, ""

    right_parts = [*title_parts]
    if anno_block:
        right_parts.append(anno_block)
    right_parts.extend(epigraph_parts)

    # Заполняем правую страницу первого разворота (стр. 2) началом главы
    def _plain_len(html_chunk):
        return len(re.sub(r'<[^>]+>', '', html_chunk or '').strip())

    front_chars = sum(_plain_len(p) for p in right_parts)
    font_scale = max(0.5, float(ctx.get("base_font_size_px", 15.0)) / 15.0)
    target_right_chars = max(350, int(round(1650.0 / (font_scale * font_scale))))
    if body_parts:
        right_parts.append('<hr class="divider">')
        taken = 0
        acc_chars = front_chars
        if font_scale > 1.3:
            min_take = 2
        else:
            min_take = 4 if front_chars < 900 else 3
        while taken < len(body_parts):
            chunk = body_parts[taken]
            chunk_len = _plain_len(chunk)
            if taken == 0 and 'class="chapter-heading"' in chunk:
                right_parts.append(chunk)
                acc_chars += chunk_len + 120
                taken += 1
                continue
            if taken >= min_take and acc_chars + chunk_len > target_right_chars:
                break
            right_parts.append(chunk)
            acc_chars += max(chunk_len, 80)
            taken += 1
            if acc_chars >= target_right_chars and taken >= min_take:
                break
        body_parts = body_parts[taken:]

    return running_title, cover_html, right_parts, body_parts, ""


def _build_sample_mode_preview_parts(ctx, svg_mode, p_al_lbl, img_al_lbl):
    """Формирует HTML-блоки встроенного образца для предпросмотра стилей."""
    running_title = tr("preview.sample_title")
    cover_html = _render_preview_cover_placeholder(
        tr("preview.sample_author"),
        tr("preview.sample_title"),
        ctx,
    )
    vig_html = ctx.get("vignette_html") or {}
    right_parts = [
        _wrap_inspect_block(
            f'<div class="book-author" style="font-family: {ctx["author_stack"]}; font-size: {ctx["auth_sz"]}; color: {ctx["auth_cl"]}; '
            f'text-align: {ctx["auth_al"]}; font-style: {ctx["auth_style"]}; font-weight: bold; margin: 4px 0 6px 0;">'
            f'{tr("preview.sample_author")}</div>',
            "headings",
            ctx,
        ),
        _wrap_inspect_block(vig_html.get("book.title_top", ""), "vignettes", ctx),
        _wrap_inspect_block(
            f'<div class="book-title" style="font-family: {ctx["title_stack"]}; font-size: {ctx["h1_sz"]}; color: {ctx["h1_cl"]}; '
            f'text-align: {ctx["h1_al"]}; font-weight: bold; font-style: normal; margin: 4px 0 10px 0;">'
            f'{tr("preview.sample_title")}</div>',
            "headings",
            ctx,
        ),
        _wrap_inspect_block(vig_html.get("book.title_bottom", ""), "vignettes", ctx),
        f'<div style="font-family: {ctx["para_stack"]}; text-align: {ctx["sub_align"]}; font-style: italic; font-weight: bold; '
        f'color: #555555; margin-bottom: 14px;">{tr("preview.sample_subtitle")}</div>',
        _wrap_inspect_block(
            f'<div style="font-family: {ctx["para_stack"]}; font-size: {ctx["anno_size"]}; color: {ctx["anno_color"]}; text-align: {ctx["anno_align"]}; '
            f'font-style: {ctx["anno_style"]}; font-weight: normal; margin: 14px 12px;">'
            f'<b>{tr("preview.sample_anno_lbl")}</b> {tr("preview.sample_anno_txt")}</div>',
            "extra",
            ctx,
        ),
        _wrap_inspect_block(
            f'<div id="sec-epigraph" style="font-family: {ctx["para_stack"]}; font-size: {ctx["epi_size"]}; color: {ctx["epi_color"]}; text-align: {ctx["epi_align"]}; '
            f'font-style: {ctx["epi_style"]}; margin-left: 22%; margin-top: 14px; margin-bottom: 4px;">'
            f'{tr("preview.sample_epi_txt")}</div>',
            "extra",
            ctx,
        ),
        f'<div style="font-family: {ctx["para_stack"]}; font-size: {ctx["epi_size"]}; color: {ctx["epi_color"]}; text-align: {ctx["epi_align"]}; '
        f'font-weight: bold; font-style: normal; margin-left: 22%; margin-bottom: 10px;">'
        f'{tr("preview.sample_epi_auth")}</div>',
        '<hr class="divider">',
        _wrap_inspect_block(vig_html.get("chapter.title_top", ""), "vignettes", ctx),
        _wrap_inspect_block(
            f'<div id="sec-chapter" class="chapter-heading" style="font-family: {ctx["para_stack"]}; font-size: {ctx["h2_sz"]}; color: {ctx["h2_cl"]}; '
            f'text-align: {ctx["h2_al"]}; font-weight: bold; font-style: normal; margin: 0 0 10px 0;">'
            f'{tr("preview.sample_h2")}</div>',
            "headings",
            ctx,
        ),
        _wrap_inspect_block(vig_html.get("chapter.title_bottom", ""), "vignettes", ctx),
        _wrap_inspect_block(
            f'<p class="has-dropcap" style="font-family: {ctx["para_stack"]}; font-weight: normal; font-style: normal; '
            f'text-indent: 0; text-align: {ctx["p_align"]}; margin: 0;">'
            + (
                f'<span class="dropcap" style="font-family: {ctx["drop_stack"]}; font-size: {ctx["drop_size"]}; color: {ctx["drop_color"]}; '
                f'font-weight: bold; font-style: normal; float: left; line-height: 0.82; margin: 2px 6px 0 0;">'
                if ctx.get("rich_html", True)
                else f'<span class="dropcap" style="font-family: {ctx["drop_stack"]}; font-size: 200%; color: {ctx["drop_color"]}; '
                f'font-weight: bold; font-style: normal;">'
            )
            + f'{tr("preview.sample_drop_letter")}</span>{tr("preview.sample_p1")}</p>',
            "dropcap",
            ctx,
        ),
        _wrap_inspect_block(
            f'<p style="font-family: {ctx["para_stack"]}; font-weight: normal; font-style: normal; '
            f'text-indent: {ctx["text_indent"]}; text-align: {ctx["p_align"]}; '
            f'margin: {ctx["p_margin_top"]} {ctx["p_margin_right"]} {ctx["p_margin_bottom"]} {ctx["p_margin_left"]};">'
            f'{tr("preview.sample_p2", indent=ctx["text_indent"])}</p>',
            "body",
            ctx,
        ),
    ]
    body_parts = [
        _wrap_inspect_block(
            f'<div style="text-align: {ctx["img_align"]}; margin: 12px 0; break-inside: avoid;">'
            f'  <div style="display: inline-block; width: {ctx["img_width"]}; max-width: 100%; box-sizing: border-box; border: 1px solid #d5cfc2; '
            f'border-radius: 6px; padding: 8px 10px; background-color: #FAF7F0;">'
            f'    <svg width="160" height="32" viewBox="0 0 180 36" xmlns="http://www.w3.org/2000/svg" style="{ctx["gray_css"]}">'
            f'      <line x1="10" y1="18" x2="68" y2="18" stroke="{ctx["h2_cl"]}" stroke-width="1.5"/>'
            f'      <polygon points="90,6 98,18 90,30 82,18" fill="{ctx["h1_cl"]}"/>'
            f'      <line x1="112" y1="18" x2="170" y2="18" stroke="{ctx["h2_cl"]}" stroke-width="1.5"/>'
            f'    </svg>'
            f'    <div style="font-family: {ctx["para_stack"]}; font-size: {ctx["img_cap_sz"]}; color: {ctx["img_cap_cl"]}; '
            f'font-style: {ctx["img_cap_st"]}; margin-top: 4px;">'
            f'{tr("preview.sample_img_cap", w=ctx["img_width"], svg_mode=svg_mode)}</div>'
            f'  </div>'
            f'</div>',
            "images",
            ctx,
        ),
        f'<div style="font-family: {ctx["para_stack"]}; text-align: {ctx["sub_align"]}; font-style: italic; font-weight: bold; '
        f'color: #555555; margin: 10px 0; break-after: avoid;">{tr("preview.sample_scene_sub")}</div>',
        _wrap_inspect_block(vig_html.get("section.title_top", ""), "vignettes", ctx),
        _wrap_inspect_block(
            f'<div style="font-family: {ctx["para_stack"]}; font-size: {ctx["h3_sz"]}; color: {ctx["h3_cl"]}; text-align: {ctx["h3_al"]}; '
            f'font-weight: bold; font-style: normal; margin: 12px 0 6px 0; break-after: avoid;">{tr("preview.sample_h3")}</div>',
            "headings",
            ctx,
        ),
        _wrap_inspect_block(vig_html.get("section.title_bottom", ""), "vignettes", ctx),
        _wrap_inspect_block(
            f'<p style="font-family: {ctx["para_stack"]}; font-weight: normal; font-style: normal; '
            f'text-indent: {ctx["text_indent"]}; text-align: {ctx["p_align"]}; '
            f'margin: {ctx["p_margin_top"]} {ctx["p_margin_right"]} {ctx["p_margin_bottom"]} {ctx["p_margin_left"]};">{tr("preview.sample_p3")}</p>',
            "body",
            ctx,
        ),
        _wrap_inspect_block(vig_html.get("section.end", ""), "vignettes", ctx),
        _wrap_inspect_block(
            f'<div id="sec-poem" style="font-family: {ctx["para_stack"]}; font-size: {ctx["poem_size"]}; color: {ctx["poem_color"]}; text-align: {ctx["poem_align"]}; '
            f'font-style: {ctx["poem_style"]}; margin: 10px 1.8em; break-inside: avoid;">{tr("preview.sample_poem")}</div>',
            "extra",
            ctx,
        ),
        _wrap_inspect_block(
            f'<div class="sample-cite" style="font-family: {ctx["para_stack"]}; font-size: {ctx["epi_size"]}; color: {ctx["epi_color"]}; '
            f'font-style: italic; margin: 10px 1.2em; padding-left: 10px; border-left: 2px solid #cbd5e1; break-inside: avoid;">'
            f'{tr("preview.sample_cite")}</div>',
            "extra",
            ctx,
        ),
        f'<div style="font-family: {ctx["para_stack"]}; font-size: {ctx["h4_sz"]}; color: {ctx["h4_cl"]}; text-align: {ctx["h4_al"]}; '
        f'font-weight: bold; font-style: normal; margin: 12px 0 6px 0; break-after: avoid;">{tr("preview.sample_h4")}</div>',
        _wrap_inspect_block(
            f'<div id="sec-footnote" style="font-family: {ctx["para_stack"]}; font-size: {ctx["note_size"]}; color: {ctx["note_color"]}; '
            f'background-color: {ctx["note_bg_css"]}; border: {ctx["note_border"]}; font-style: {ctx["note_style"]}; '
            f'padding: 8px 12px; border-radius: 4px; margin: 10px 0; break-inside: avoid;">'
            f'<div style="font-weight: bold; margin-bottom: 4px;">{tr("preview.sample_note_hdr")}</div>'
            f'{tr("preview.sample_note_txt", sz=ctx["note_size"], cl=ctx["note_color"], bg=ctx["note_bg"], brd=ctx["note_border"])}</div>',
            "extra",
            ctx,
        ),
        f'<div style="font-family: {ctx["para_stack"]}; font-size: {ctx["h5_sz"]}; color: {ctx["h5_cl"]}; text-align: {ctx["h5_al"]}; '
        f'font-weight: bold; font-style: normal; margin: 12px 0 6px 0; break-after: avoid;">{tr("preview.sample_h5")}</div>',
        vig_html.get("chapter.end", ""),
    ]
    right_parts = [p for p in right_parts if p]
    body_parts = [p for p in body_parts if p]
    if ctx.get("single_page_mode"):
        import html as _html

        # Разделяем образец на строгие страницы fb2cng: Обложка -> Аннотация -> Титул -> Глава
        divider_idx = right_parts.index('<hr class="divider">') if '<hr class="divider">' in right_parts else len(right_parts)
        front_items = right_parts[:divider_idx]
        chapter_head_items = right_parts[divider_idx + 1:]
        anno_items = [p for p in front_items if tr("preview.sample_anno_txt") in p]
        title_items = [p for p in front_items if p not in anno_items]
        reader_pages = [
            {"id": "sec-cover", "kind": "cover", "html": cover_html, "page_num": None},
        ]
        page_idx = 2
        if anno_items and ctx.get("annotation_enable", True):
            anno_title = _html.escape(tr("preview.sample_anno_lbl").rstrip(":").strip())
            reader_pages.append(
                {
                    "id": "sec-annotation",
                    "kind": "annotation",
                    "html": f'<div class="reader-anno-heading">{anno_title}</div>\n' + "\n".join(anno_items),
                    "page_num": page_idx,
                }
            )
            page_idx += 1
        if title_items:
            reader_pages.append(
                {"id": "sec-title", "kind": "title", "html": "\n".join(title_items), "page_num": page_idx}
            )
            page_idx += 1
        chapter_all = [*chapter_head_items, *body_parts]
        if chapter_all:
            reader_pages.append(
                {"id": "", "kind": "body", "html": "\n".join(chapter_all), "page_num": page_idx}
            )
        ctx["reader_pages"] = reader_pages
    extra_table_html = f"""
    <div class="book-meta-card">
        <table style="width: 100%; border-collapse: collapse; font-family: {ctx["para_stack"]}; font-size: 90%; color: #222222;" border="1" bordercolor="#ccc5b8" cellpadding="6" cellspacing="0">
            <tr style="background-color: #EAE6DC; font-weight: bold;">
                <th align="left">{tr("preview.tbl_col_elem")}</th>
                <th align="left">{tr("preview.tbl_col_font")}</th>
                <th align="left">{tr("preview.tbl_col_style")}</th>
            </tr>
            <tr>
                <td>{tr("preview.tbl_row_author")}</td>
                <td>{ctx["author_disp"]}</td>
                <td>{ctx["auth_cl"]}, {ctx["auth_sz"]}, {ctx["auth_style"]}</td>
            </tr>
            <tr>
                <td>{tr("preview.tbl_row_title")}</td>
                <td>{ctx["title_disp"]}</td>
                <td>{ctx["h1_cl"]}, {ctx["h1_sz"]}</td>
            </tr>
            <tr>
                <td>{tr("preview.tbl_row_body")}</td>
                <td>{ctx["para_disp"]}</td>
                <td>{tr("preview.tbl_row_body_val", size=ctx["base_font_size_disp"], indent=ctx["text_indent"], align=p_al_lbl)}</td>
            </tr>
            <tr>
                <td>{tr("preview.tbl_row_drop")}</td>
                <td>{ctx["drop_disp"]}</td>
                <td>{ctx["drop_color"]}, {ctx["drop_size"]}</td>
            </tr>
            <tr>
                <td>{tr("preview.tbl_row_img")}</td>
                <td>{svg_mode}</td>
                <td>{tr("preview.tbl_row_img_val", w=ctx["img_width"], align=img_al_lbl)}</td>
            </tr>
        </table>
    </div>"""
    return running_title, cover_html, right_parts, body_parts, extra_table_html


def _wrap_inspect_block(html_chunk, section_id, ctx):
    """Оборачивает блок превью в JS-free ссылку versto-inspect://<section> при включённом инспекторе."""
    if not html_chunk or not ctx.get("inspect_mode"):
        return html_chunk
    return f'<a class="inspect-link" href="versto-inspect://{section_id}">{html_chunk}</a>'
