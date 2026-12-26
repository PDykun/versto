"""Qt-независимый рендерер и санитайзер HTML для встроенного ридера статей «Периодики»."""

from __future__ import annotations

import html
import re
from collections.abc import Mapping, Sequence
from html.parser import HTMLParser
from typing import Any

from core.updater_assets import is_safe_http_url
from core.user_state_feeds import WebFeedItem
from core.web_articles.models import WebArticle

READER_FONT_SCALE_MIN = 80
READER_FONT_SCALE_MAX = 160
READER_FONT_SCALE_STEP = 10
READER_FONT_SCALE_DEFAULT = 100

_ALLOWED_TAGS = frozenset(
    {
        "p",
        "br",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "blockquote",
        "pre",
        "code",
        "ul",
        "ol",
        "li",
        "strong",
        "b",
        "em",
        "i",
        "u",
        "s",
        "del",
        "a",
        "hr",
        "table",
        "thead",
        "tbody",
        "tr",
        "th",
        "td",
        "sup",
        "sub",
        "div",
        "span",
    }
)
_VOID_TAGS = frozenset({"br", "hr"})
_SKIP_CONTENT_TAGS = frozenset(
    {
        "script",
        "style",
        "iframe",
        "object",
        "embed",
        "svg",
        "noscript",
        "form",
        "input",
        "button",
        "select",
        "textarea",
    }
)


def clamp_reader_font_scale(value: Any) -> int:
    """Нормализует масштаб шрифта ридера в диапазон 80..160%."""
    try:
        parsed = int(str(value).strip().rstrip("%"))
    except (TypeError, ValueError):
        return READER_FONT_SCALE_DEFAULT
    return max(READER_FONT_SCALE_MIN, min(READER_FONT_SCALE_MAX, parsed))


class _SafeFeedHtmlSanitizer(HTMLParser):
    """Строгий allowlist-санитайзер HTML-фрагментов RSS/Atom для QTextBrowser."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._out: list[str] = []
        self._skip_depth = 0
        self._open_tags: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in _SKIP_CONTENT_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        if t not in _ALLOWED_TAGS:
            return
        if t in _VOID_TAGS:
            self._out.append(f"<{t}/>")
            return
        if t == "a":
            href = ""
            for k, v in attrs:
                if k.lower() == "href" and v:
                    candidate = v.strip()
                    if is_safe_http_url(candidate):
                        href = candidate
                    break
            if href:
                self._out.append(f'<a href="{html.escape(href, quote=True)}">')
            else:
                self._out.append("<span>")
                t = "span"
        else:
            self._out.append(f"<{t}>")
        self._open_tags.append(t)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if self._skip_depth > 0:
            return
        if t in _VOID_TAGS:
            self._out.append(f"<{t}/>")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in _SKIP_CONTENT_TAGS:
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if self._skip_depth > 0:
            return
        if t in _VOID_TAGS:
            return
        # Если <a> без безопасного href был заменён на <span>
        if t == "a" and self._open_tags and self._open_tags[-1] == "span":
            t = "span"
        if t in self._open_tags:
            while self._open_tags:
                top = self._open_tags.pop()
                self._out.append(f"</{top}>")
                if top == t:
                    break

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0 or not data:
            return
        self._out.append(html.escape(data, quote=False))

    def get_html(self) -> str:
        while self._open_tags:
            self._out.append(f"</{self._open_tags.pop()}>")
        return "".join(self._out).strip()


def sanitize_feed_html(raw_html: str) -> str:
    """Очищает HTML из RSS/Atom от скриптов, стилей, форм, изображений и небезопасных ссылок."""
    raw = str(raw_html or "").strip()
    if not raw:
        return ""
    parser = _SafeFeedHtmlSanitizer()
    parser.feed(raw)
    parser.close()
    return parser.get_html()


def _render_runs_html(runs: Sequence[tuple[str, str, str]]) -> str:
    parts: list[str] = []
    for kind, text, href in runs:
        if not text:
            continue
        escaped = html.escape(text, quote=False)
        if kind in ("strong", "bold"):
            parts.append(f"<strong>{escaped}</strong>")
        elif kind in ("em", "italic"):
            parts.append(f"<em>{escaped}</em>")
        elif kind == "code":
            parts.append(f"<code>{escaped}</code>")
        elif kind == "link" and href and is_safe_http_url(href):
            parts.append(f'<a href="{html.escape(href, quote=True)}">{escaped}</a>')
        else:
            parts.append(escaped)
    return "".join(parts)


_LEADING_HEADING_RE = re.compile(r"^\s*<h([1-6])>(.*?)</h\1>\s*", re.IGNORECASE | re.DOTALL)
_TAG_STRIP_RE = re.compile(r"<[^>]+>")


def _norm_title_cmp(text: str) -> str:
    plain = html.unescape(_TAG_STRIP_RE.sub("", str(text or "")))
    return " ".join(plain.split()).strip().casefold()


def _strip_leading_duplicate_heading(body_html: str, title: str) -> str:
    """Убирает ведущий <h1>..<h6> из тела статьи, если он дублирует заголовок в шапке."""
    norm_title = _norm_title_cmp(title)
    if not norm_title or not body_html:
        return body_html
    m = _LEADING_HEADING_RE.match(body_html)
    if m and _norm_title_cmp(m.group(2)) == norm_title:
        return body_html[m.end() :].lstrip()
    return body_html


def article_to_reader_html(article: WebArticle, *, skip_title: str = "") -> str:
    """Преобразует извлечённую WebArticle в чистый HTML-фрагмент для ридера."""
    parts: list[str] = []
    title_candidates = {_norm_title_cmp(skip_title), _norm_title_cmp(article.title)} - {""}
    for block in article.blocks:
        kind = block.kind
        if kind == "heading":
            lvl = max(2, min(4, int(block.level or 2)))
            body = _render_runs_html(block.runs) if block.runs else html.escape(block.text or "")
            if body.strip():
                if not parts and _norm_title_cmp(body) in title_candidates:
                    continue
                parts.append(f"<h{lvl}>{body}</h{lvl}>")
        elif kind == "paragraph":
            body = _render_runs_html(block.runs) if block.runs else html.escape(block.text or "")
            if body.strip():
                parts.append(f"<p>{body}</p>")
        elif kind == "quote":
            body = _render_runs_html(block.runs) if block.runs else html.escape(block.text or "")
            if body.strip():
                parts.append(f"<blockquote><p>{body}</p></blockquote>")
        elif kind == "code":
            code_text = html.escape(block.text or "")
            if code_text.strip():
                parts.append(f"<pre><code>{code_text}</code></pre>")
        elif kind == "list":
            tag = "ol" if block.ordered else "ul"
            items_html = [
                f"<li>{html.escape(str(li))}</li>"
                for li in block.items
                if str(li or "").strip()
            ]
            if items_html:
                parts.append(f"<{tag}>{''.join(items_html)}</{tag}>")
        elif kind == "table" and block.items:
            rows_html: list[str] = []
            for r_idx, raw_row in enumerate(block.items):
                cell_tag = "th" if r_idx == 0 else "td"
                row_str = str(raw_row or "")
                cells_list = row_str.split("\t") if "\t" in row_str else row_str.split(" | ")
                cells = "".join(
                    f"<{cell_tag}>{html.escape(c.strip())}</{cell_tag}>" for c in cells_list
                )
                rows_html.append(f"<tr>{cells}</tr>")
            parts.append(f"<table>{''.join(rows_html)}</table>")
        elif kind == "hr":
            parts.append("<hr/>")
    return "\n".join(parts)


def _theme_css(colors: Mapping[str, str], font_scale: int) -> str:
    scale = clamp_reader_font_scale(font_scale)
    base_pt = round(11.0 * scale / 100.0, 2)
    h1_pt = round(base_pt * 1.38, 2)
    h2_pt = round(base_pt * 1.22, 2)
    h3_pt = round(base_pt * 1.10, 2)
    meta_pt = round(max(8.5, base_pt * 0.85), 2)
    code_pt = round(max(8.5, base_pt * 0.90), 2)

    text = colors.get("text", "#E6E8EE")
    muted = colors.get("text_secondary", "#9AA2B1")
    accent = colors.get("accent", "#5E9BFF")
    border = colors.get("border", "#3A404D")
    code_bg = colors.get("code_bg", "#252932")
    banner_bg = colors.get("banner_bg", "#222732")

    return (
        f"body {{ color: {text}; font-size: {base_pt}pt; line-height: 132%; margin: 10px 14px 20px 14px; }}\n"
        f"h1.article-title {{ font-size: {h1_pt}pt; font-weight: 700; line-height: 118%; margin: 0 0 6px 0; color: {text}; }}\n"
        f".article-meta {{ font-size: {meta_pt}pt; line-height: 125%; color: {muted}; margin: 0 0 12px 0; "
        f"padding-bottom: 8px; border-bottom: 1px solid {border}; }}\n"
        f".article-notice {{ font-size: {meta_pt}pt; line-height: 128%; color: {muted}; background-color: {banner_bg}; "
        f"border-left: 3px solid {accent}; padding: 7px 10px; margin: 0 0 12px 0; }}\n"
        f"h2 {{ font-size: {h2_pt}pt; font-weight: 700; line-height: 120%; margin: 14px 0 6px 0; color: {text}; }}\n"
        f"h3, h4 {{ font-size: {h3_pt}pt; font-weight: 600; line-height: 122%; margin: 12px 0 4px 0; color: {text}; }}\n"
        f"p {{ line-height: 132%; margin: 0 0 8px 0; }}\n"
        f"a {{ color: {accent}; text-decoration: none; }}\n"
        f"blockquote {{ line-height: 130%; margin: 10px 0 10px 4px; padding: 5px 10px; border-left: 3px solid {accent}; "
        f"color: {muted}; font-style: italic; }}\n"
        f"pre {{ background-color: {code_bg}; padding: 8px 10px; margin: 10px 0; "
        f"font-family: monospace; font-size: {code_pt}pt; line-height: 125%; white-space: pre-wrap; }}\n"
        f"code {{ background-color: {code_bg}; font-family: monospace; font-size: {code_pt}pt; }}\n"
        f"ul, ol {{ margin: 6px 0 10px 18px; }}\n"
        f"li {{ line-height: 132%; margin: 0 0 4px 0; }}\n"
        f"hr {{ border: none; border-top: 1px solid {border}; margin: 14px 0; }}\n"
        f"table {{ border-collapse: collapse; margin: 10px 0; width: 100%; }}\n"
        f"th, td {{ border: 1px solid {border}; padding: 5px 7px; text-align: left; }}\n"
        f"th {{ background-color: {code_bg}; font-weight: 600; }}\n"
        f".empty-box {{ text-align: center; margin-top: 48px; color: {muted}; }}\n"
        f".empty-title {{ font-size: {h2_pt}pt; font-weight: 600; color: {text}; margin-bottom: 6px; }}\n"
    )


def build_reader_document_html(
    item: WebFeedItem,
    *,
    colors: Mapping[str, str],
    font_scale: int = READER_FONT_SCALE_DEFAULT,
    notice: str = "",
    empty_body_text: str = "",
) -> str:
    """Собирает полный HTML-документ одной статьи для QTextBrowser."""
    css = _theme_css(colors, font_scale)
    title_html = html.escape(item.title or item.url or "")

    meta_parts: list[str] = []
    if item.site_name:
        meta_parts.append(item.site_name)
    elif item.domain:
        meta_parts.append(item.domain)
    if item.author:
        meta_parts.append(item.author)
    if item.published_at:
        meta_parts.append(str(item.published_at)[:10])
    if item.reading_minutes > 0:
        meta_parts.append(f"~{item.reading_minutes} min")
    meta_html = html.escape(" · ".join(meta_parts))

    notice_html = f'<div class="article-notice">{html.escape(notice)}</div>' if notice else ""

    body_html = _strip_leading_duplicate_heading(sanitize_feed_html(item.content_html), item.title)
    if not body_html:
        excerpt = str(item.excerpt or "").strip()
        if excerpt:
            paras = [p.strip() for p in excerpt.splitlines() if p.strip()]
            body_html = "".join(f"<p>{html.escape(p)}</p>" for p in paras)
        elif empty_body_text:
            body_html = f'<p class="article-meta" style="border:none;">{html.escape(empty_body_text)}</p>'

    return (
        "<!DOCTYPE html><html><head><meta charset=\"utf-8\">"
        f"<style>{css}</style></head><body>"
        f'<h1 class="article-title">{title_html}</h1>'
        f'<div class="article-meta">{meta_html}</div>'
        f"{notice_html}"
        f"{body_html}"
        "</body></html>"
    )


def build_multi_selection_html(
    items: Sequence[WebFeedItem],
    *,
    colors: Mapping[str, str],
    font_scale: int = READER_FONT_SCALE_DEFAULT,
    title_text: str,
    meta_text: str,
    hint_text: str = "",
) -> str:
    """Собирает HTML-сводку для мультивыбора статей в потоке чтения."""
    css = _theme_css(colors, font_scale)
    rows: list[str] = []
    for it in items[:25]:
        src = it.site_name or it.domain or ""
        mins = f" (~{it.reading_minutes} min)" if it.reading_minutes > 0 else ""
        src_part = f" — {html.escape(src)}" if src else ""
        rows.append(f"<li><strong>{html.escape(it.title or it.url)}</strong>{src_part}{html.escape(mins)}</li>")
    extra = f"<p>… (+{len(items) - 25})</p>" if len(items) > 25 else ""
    hint_html = f'<div class="article-notice">{html.escape(hint_text)}</div>' if hint_text else ""
    return (
        "<!DOCTYPE html><html><head><meta charset=\"utf-8\">"
        f"<style>{css}</style></head><body>"
        f'<h1 class="article-title">{html.escape(title_text)}</h1>'
        f'<div class="article-meta">{html.escape(meta_text)}</div>'
        f"{hint_html}"
        f"<ul>{''.join(rows)}</ul>{extra}"
        "</body></html>"
    )


def build_empty_reader_html(
    *,
    title: str,
    hint: str = "",
    colors: Mapping[str, str],
    font_scale: int = READER_FONT_SCALE_DEFAULT,
) -> str:
    """Собирает HTML-заглушку ридера, когда статья не выбрана."""
    css = _theme_css(colors, font_scale)
    hint_html = f"<p>{html.escape(hint)}</p>" if hint else ""
    return (
        "<!DOCTYPE html><html><head><meta charset=\"utf-8\">"
        f"<style>{css}</style></head><body>"
        '<div class="empty-box">'
        f'<div class="empty-title">{html.escape(title)}</div>'
        f"{hint_html}"
        "</div></body></html>"
    )


def is_excerpt_only_item(item: WebFeedItem) -> bool:
    """Определяет, содержит ли статья только краткую выдержку или пустой контент."""
    raw = str(item.content_html or "").strip()
    if not raw:
        return True
    if item.word_count and item.word_count < 120:
        return True
    return len(raw) < 400


__all__ = [
    "READER_FONT_SCALE_DEFAULT",
    "READER_FONT_SCALE_MAX",
    "READER_FONT_SCALE_MIN",
    "READER_FONT_SCALE_STEP",
    "article_to_reader_html",
    "build_empty_reader_html",
    "build_multi_selection_html",
    "build_reader_document_html",
    "clamp_reader_font_scale",
    "is_excerpt_only_item",
    "sanitize_feed_html",
]
