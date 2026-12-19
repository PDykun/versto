"""Однопроходный разбор HTML (lxml.html + trafilatura) в модель WebArticle."""

from __future__ import annotations

import html
import json
import re
import urllib.parse
import warnings
import xml.etree.ElementTree as ET
from copy import deepcopy
from datetime import UTC, datetime
from typing import Any

from core.metadata_models import normalize_lang_code
from core.updater import is_safe_http_url
from core.web_articles.models import (
    _AD_NOISE_LINE_RE,
    _DROP_SUBTREE_TAGS,
    _WHITESPACE_RE,
    _WORD_RE,
    LOW_CONTENT_WARNING_CHARS,
    WebArticle,
    WebArticleBlock,
    _facade_attr,
    logger,
)

_HTTP_SCHEMES = ("http:" "//", "https:" "//")


def _parse_html_tree(html_text: str):
    """Разбирает HTML-строку в дерево lxml.html один раз с безопасным парсером."""
    if not html_text or not html_text.strip():
        return None
    try:
        from lxml import html as lxml_html
    except Exception:
        return None
    try:
        parser = lxml_html.HTMLParser(
            recover=True,
            no_network=True,
            huge_tree=False,
            encoding="utf-8",
        )
        return lxml_html.fromstring(html_text.encode("utf-8", errors="replace"), parser=parser)
    except Exception as e:
        logger.debug("lxml.html.fromstring failed: %s", e)
        return None


def _lxml_text(el) -> str:
    return _WHITESPACE_RE.sub(" ", "".join(el.itertext())).strip()


def _extract_json_ld_article(tree) -> dict[str, Any]:
    """Ищет JSON-LD объект типа Article / NewsArticle / BlogPosting в дереве lxml.html."""
    if tree is None:
        return {}
    article_types = {"article", "newsarticle", "blogposting", "techarticle", "report", "scholarlyarticle"}
    scripts = tree.xpath(
        ".//script[contains(translate(@type,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz'),'ld+json')]"
    )
    for el in scripts:
        raw = "".join(el.itertext()).strip()
        if not raw:
            continue
        try:
            payload = json.loads(raw)
        except Exception:
            continue
        candidates: list[dict] = []
        if isinstance(payload, dict):
            if isinstance(payload.get("@graph"), list):
                candidates.extend(x for x in payload["@graph"] if isinstance(x, dict))
            candidates.append(payload)
        elif isinstance(payload, list):
            candidates.extend(x for x in payload if isinstance(x, dict))

        for item in candidates:
            t_raw = item.get("@type")
            types = [t_raw] if isinstance(t_raw, str) else (t_raw if isinstance(t_raw, list) else [])
            if any(str(t).strip().lower() in article_types for t in types):
                return item
    return {}


def _extract_json_ld_author(ld: dict[str, Any]) -> str:
    au = ld.get("author")
    if isinstance(au, str):
        return au.strip()
    if isinstance(au, dict):
        return str(au.get("name") or "").strip()
    if isinstance(au, list):
        names = []
        for entry in au:
            if isinstance(entry, str) and entry.strip():
                names.append(entry.strip())
            elif isinstance(entry, dict) and str(entry.get("name") or "").strip():
                names.append(str(entry["name"]).strip())
        return ", ".join(names)
    return ""


def _extract_json_ld_image(ld: dict[str, Any]) -> str:
    img = ld.get("image")
    if isinstance(img, str):
        return img.strip()
    if isinstance(img, dict):
        return str(img.get("url") or "").strip()
    if isinstance(img, list) and img:
        first = img[0]
        if isinstance(first, str):
            return first.strip()
        if isinstance(first, dict):
            return str(first.get("url") or "").strip()
    return ""


def _clean_title_suffix(title: str, site_name: str, domain: str) -> str:
    t = _WHITESPACE_RE.sub(" ", html.unescape(title or "")).strip()
    if not t:
        return ""
    for sep in (" — ", " – ", " | ", " - ", " :: "):
        if sep in t:
            left, right = t.rsplit(sep, 1)
            r_low = right.strip().lower()
            s_low = (site_name or "").strip().lower()
            d_low = (domain or "").strip().lower()
            if left.strip() and (
                (s_low and (r_low == s_low or s_low in r_low))
                or (d_low and (r_low == d_low or d_low.split(".")[0] == r_low))
            ):
                return left.strip()
    return t


def _collect_lxml_inline_runs(el, base_url: str) -> list[tuple[str, str, str]]:
    """Извлекает inline-фрагменты (text, em, strong, code, link) из элемента lxml.html."""
    runs: list[tuple[str, str, str]] = []

    def _emit(style: str, text: str | None, href: str = "") -> None:
        if not text:
            return
        norm = re.sub(r"[ \t\r\f\v]+", " ", text)
        if not norm:
            return
        if runs and runs[-1][0] == style and runs[-1][2] == href:
            runs[-1] = (style, runs[-1][1] + norm, href)
        else:
            runs.append((style, norm, href))

    def _walk(node, style: str = "text", href: str = "") -> None:
        _emit(style, node.text, href)
        for ch in node:
            if not isinstance(ch.tag, str):
                _emit(style, ch.tail, href)
                continue
            ctag = ch.tag.lower()
            if ctag in _DROP_SUBTREE_TAGS or ctag == "img":
                _emit(style, ch.tail, href)
                continue
            if ctag == "br":
                _emit("text", "\n", "")
            elif ctag in ("em", "i"):
                _walk(ch, "em", href)
            elif ctag in ("strong", "b"):
                _walk(ch, "strong", href)
            elif ctag in ("code", "kbd", "samp"):
                _walk(ch, "code", href)
            elif ctag == "a":
                raw_href = (ch.get("href") or "").strip()
                resolved = ""
                if raw_href and not raw_href.startswith(("#", "javascript:", "mailto:")):
                    resolved = urllib.parse.urljoin(base_url, raw_href)
                    if not is_safe_http_url(resolved, allow_relative=False, require_https=False):
                        resolved = ""
                _walk(ch, "link" if resolved else style, resolved)
            else:
                _walk(ch, style, href)
            _emit(style, ch.tail, href)

    _walk(el)
    if runs:
        k0, t0, h0 = runs[0]
        runs[0] = (k0, t0.lstrip(), h0)
        kl, tl, hl = runs[-1]
        runs[-1] = (kl, tl.rstrip(), hl)
    return [(k, t, h) for k, t, h in runs if t]


def _extract_fallback_blocks_lxml(tree, base_url: str, title_to_skip: str = "") -> list[WebArticleBlock]:
    """Компактный lxml-фолбэк для коротких/нестандартных страниц, если trafilatura вернула мало текста."""
    if tree is None:
        return []
    containers = tree.xpath(".//article") or tree.xpath(".//main") or tree.xpath(".//body") or [tree]
    dc = _facade_attr("deepcopy", deepcopy)
    root = dc(containers[0])
    for bad in list(root.iter()):
        if isinstance(bad.tag, str) and bad.tag.lower() in (_DROP_SUBTREE_TAGS | {"header"}):
            parent = bad.getparent()
            if parent is not None:
                parent.remove(bad)

    blocks: list[WebArticleBlock] = []
    seen_imgs: set[str] = set()
    norm_skip = _WHITESPACE_RE.sub(" ", title_to_skip or "").strip().lower()

    def _add_img(img_el, caption: str = "") -> None:
        raw_src = ""
        for attr_name in ("data-src", "data-original", "data-lazy-src", "src"):
            val = (img_el.get(attr_name) or "").strip()
            if val and not val.lower().startswith("data:"):
                raw_src = val
                break
        if not raw_src:
            return
        img_url = urllib.parse.urljoin(base_url, raw_src)
        if img_url in seen_imgs or not is_safe_http_url(img_url, allow_relative=False, require_https=False):
            return
        for dim_attr in ("width", "height"):
            raw_d = (img_el.get(dim_attr) or "").strip().lower().rstrip("px")
            if raw_d.isdigit() and 0 < int(raw_d) < 40:
                return
        seen_imgs.add(img_url)
        blocks.append(
            WebArticleBlock(
                kind="image",
                image_url=img_url,
                image_alt=(img_el.get("alt") or "").strip(),
                image_caption=caption.strip(),
            )
        )

    def _walk(node) -> None:
        for ch in node:
            if not isinstance(ch.tag, str):
                continue
            tag = ch.tag.lower()
            if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
                txt = _lxml_text(ch)
                if txt and not (tag == "h1" and norm_skip and txt.lower() == norm_skip):
                    blocks.append(WebArticleBlock(kind="heading", text=txt, level=int(tag[1])))
            elif tag == "p":
                for sub_img in ch.xpath(".//img"):
                    _add_img(sub_img)
                runs = _collect_lxml_inline_runs(ch, base_url)
                plain = _WHITESPACE_RE.sub(" ", "".join(r[1] for r in runs)).strip()
                if plain:
                    blocks.append(WebArticleBlock(kind="paragraph", text=plain, runs=runs))
            elif tag == "blockquote":
                runs = _collect_lxml_inline_runs(ch, base_url)
                plain = _WHITESPACE_RE.sub(" ", "".join(r[1] for r in runs)).strip()
                if plain:
                    blocks.append(WebArticleBlock(kind="quote", text=plain, runs=runs))
            elif tag == "pre":
                code_text = "".join(ch.itertext()).replace("\r\n", "\n").strip("\n")
                if code_text:
                    blocks.append(WebArticleBlock(kind="code", text=code_text))
            elif tag in ("ul", "ol"):
                items = [_lxml_text(li) for li in ch.xpath("./li") if _lxml_text(li)]
                if items:
                    blocks.append(WebArticleBlock(kind="list", items=items, ordered=(tag == "ol")))
            elif tag == "figure":
                caps = ch.xpath(".//figcaption")
                cap = _lxml_text(caps[0]) if caps else ""
                imgs = ch.xpath(".//img")
                for idx_i, img_el in enumerate(imgs):
                    _add_img(img_el, caption=cap if idx_i == len(imgs) - 1 else "")
            elif tag == "img":
                _add_img(ch)
            elif tag == "hr":
                blocks.append(WebArticleBlock(kind="hr"))
            elif tag == "table":
                rows_txt = []
                for tr_el in ch.xpath(".//tr"):
                    cells = [_lxml_text(td) for td in tr_el.xpath("./td|./th") if _lxml_text(td)]
                    if cells:
                        rows_txt.append(" | ".join(cells))
                if rows_txt:
                    blocks.append(WebArticleBlock(kind="table", items=rows_txt))
            else:
                _walk(ch)

    _walk(root)
    return blocks


def _parse_trafilatura_inline_runs(el: ET.Element, base_url: str) -> list[tuple[str, str, str]]:
    """Извлекает inline-фрагменты (text, em, strong, code, link) из XML-элемента trafilatura."""
    runs: list[tuple[str, str, str]] = []

    def _emit(style: str, text: str | None, href: str = "") -> None:
        if not text:
            return
        norm = re.sub(r"[ \t\r\f\v]+", " ", text)
        if not norm:
            return
        if runs and runs[-1][0] == style and runs[-1][2] == href:
            runs[-1] = (style, runs[-1][1] + norm, href)
        else:
            runs.append((style, norm, href))

    def _walk(node: ET.Element, style: str = "text", href: str = "") -> None:
        _emit(style, node.text, href)
        for ch in node:
            ctag = (ch.tag or "").lower()
            if ctag == "graphic":
                _emit(style, ch.tail, href)
                continue
            if ctag == "lb":
                _emit("text", "\n", "")
            elif ctag == "hi":
                rend = (ch.attrib.get("rend") or "").lower()
                if "#b" in rend:
                    _walk(ch, "strong", href)
                elif "#i" in rend:
                    _walk(ch, "em", href)
                elif "#t" in rend:
                    _walk(ch, "code", href)
                else:
                    _walk(ch, style, href)
            elif ctag == "code":
                _walk(ch, "code", href)
            elif ctag == "ref":
                raw_href = (ch.attrib.get("target") or "").strip()
                resolved = ""
                if raw_href and not raw_href.startswith(("#", "javascript:", "mailto:")):
                    resolved = urllib.parse.urljoin(base_url, raw_href)
                    if not is_safe_http_url(resolved, allow_relative=False, require_https=False):
                        resolved = ""
                _walk(ch, "link" if resolved else style, resolved)
            else:
                _walk(ch, style, href)
            _emit(style, ch.tail, href)

    _walk(el)
    if runs:
        k0, t0, h0 = runs[0]
        runs[0] = (k0, t0.lstrip(), h0)
        kl, tl, hl = runs[-1]
        runs[-1] = (kl, tl.rstrip(), hl)
    return [(k, t, h) for k, t, h in runs if t]


def _extract_with_trafilatura(
    tree_or_html,
    base_url: str,
    title_to_skip: str = "",
    *,
    favor_recall: bool = False,
    extract_meta: bool = True,
) -> tuple[list[WebArticleBlock], dict[str, str]]:
    """Извлекает очищенные блоки и метаданные статьи через trafilatura (принимает готовое дерево lxml или HTML)."""
    if tree_or_html is None:
        return [], {}
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            import trafilatura
    except Exception:
        return [], {}

    is_str = isinstance(tree_or_html, str)
    dc = _facade_attr("deepcopy", deepcopy)
    meta_out: dict[str, str] = {}
    if extract_meta:
        try:
            # trafilatura.extract_metadata читает DOM без мутации — deepcopy не нужен
            meta = trafilatura.extract_metadata(tree_or_html, default_url=base_url)
            if meta is not None:
                for attr_name in ("title", "author", "sitename", "date", "description", "image", "language"):
                    val = getattr(meta, attr_name, None)
                    if isinstance(val, str) and val.strip():
                        meta_out[attr_name] = val.strip()
        except Exception as e:
            logger.debug("trafilatura.extract_metadata failed: %s", e)

    try:
        extract_input = tree_or_html if is_str else dc(tree_or_html)
        xml_str = trafilatura.extract(
            extract_input,
            url=base_url,
            output_format="xml",
            include_formatting=True,
            include_images=True,
            include_links=True,
            include_tables=True,
            include_comments=False,
            deduplicate=True,
            favor_recall=favor_recall,
        )
    except Exception as e:
        logger.warning("trafilatura.extract failed: %s", e, exc_info=True)
        return [], meta_out

    if not xml_str:
        return [], meta_out

    try:
        doc_root = ET.fromstring(xml_str)
    except ET.ParseError:
        return [], meta_out

    main_el = doc_root.find("main")
    if main_el is None:
        main_el = doc_root

    blocks: list[WebArticleBlock] = []
    seen_img_urls: set[str] = set()
    norm_skip_title = _WHITESPACE_RE.sub(" ", title_to_skip or meta_out.get("title") or "").strip().lower()

    def _add_graphic(g_el: ET.Element) -> None:
        raw_src = (g_el.attrib.get("src") or g_el.attrib.get("url") or "").strip()
        if not raw_src or raw_src.lower().startswith("data:"):
            return
        img_url = urllib.parse.urljoin(base_url, raw_src)
        if img_url in seen_img_urls:
            return
        if not is_safe_http_url(img_url, allow_relative=False, require_https=False):
            return
        seen_img_urls.add(img_url)
        alt = (g_el.attrib.get("alt") or "").strip()
        cap = (g_el.attrib.get("title") or "").strip()
        blocks.append(WebArticleBlock(kind="image", image_url=img_url, image_alt=alt, image_caption=cap))

    for ch in main_el:
        tag = (ch.tag or "").lower()
        if tag == "head":
            txt = _WHITESPACE_RE.sub(" ", "".join(ch.itertext())).strip()
            if not txt:
                continue
            rend = (ch.attrib.get("rend") or "h2").lower()
            lvl = int(rend[1]) if len(rend) == 2 and rend[0] == "h" and rend[1].isdigit() else 2
            if lvl == 1 and norm_skip_title and txt.lower() == norm_skip_title:
                continue
            blocks.append(WebArticleBlock(kind="heading", text=txt, level=lvl))
        elif tag == "p":
            for g in ch.findall(".//graphic"):
                _add_graphic(g)
            runs = _parse_trafilatura_inline_runs(ch, base_url)
            plain = _WHITESPACE_RE.sub(" ", "".join(r[1] for r in runs)).strip()
            if plain:
                blocks.append(WebArticleBlock(kind="paragraph", text=plain, runs=runs))
        elif tag == "quote":
            runs = _parse_trafilatura_inline_runs(ch, base_url)
            plain = _WHITESPACE_RE.sub(" ", "".join(r[1] for r in runs)).strip()
            if plain:
                blocks.append(WebArticleBlock(kind="quote", text=plain, runs=runs))
        elif tag == "code":
            code_text = "".join(ch.itertext()).replace("\r\n", "\n").strip("\n")
            if code_text:
                blocks.append(WebArticleBlock(kind="code", text=code_text))
        elif tag == "list":
            items = []
            for item_el in ch.findall("item"):
                item_txt = _WHITESPACE_RE.sub(" ", "".join(item_el.itertext())).strip()
                if item_txt:
                    items.append(item_txt)
            if items:
                rend = (ch.attrib.get("rend") or "").lower()
                blocks.append(WebArticleBlock(kind="list", items=items, ordered=(rend == "ol")))
        elif tag == "graphic":
            _add_graphic(ch)
        elif tag == "table":
            rows_txt = []
            for row_el in ch.findall("row"):
                cells = [
                    _WHITESPACE_RE.sub(" ", "".join(c.itertext())).strip()
                    for c in row_el.findall("cell")
                ]
                cells = [c for c in cells if c]
                if cells:
                    rows_txt.append(" | ".join(cells))
            if rows_txt:
                blocks.append(WebArticleBlock(kind="table", items=rows_txt))

    return blocks, meta_out


def _postprocess_blocks(blocks: list[WebArticleBlock], title: str = "") -> list[WebArticleBlock]:
    """Удаляет дубликат заголовка, рекламные маркировки (Erid/ИНН) и повторы подряд."""
    norm_title = _WHITESPACE_RE.sub(" ", title or "").strip().lower()
    cleaned: list[WebArticleBlock] = []
    prev_text_norm = ""

    for blk in blocks:
        if blk.kind in ("paragraph", "heading", "quote"):
            txt = _WHITESPACE_RE.sub(" ", blk.text or "").strip()
            if not txt:
                continue
            if _AD_NOISE_LINE_RE.match(txt):
                continue
            low = txt.lower()
            if not cleaned and norm_title and low == norm_title:
                continue
            if low == prev_text_norm:
                continue
            prev_text_norm = low
            cleaned.append(blk)
        else:
            prev_text_norm = ""
            cleaned.append(blk)
    return cleaned


def _blocks_text_length(blocks: list[WebArticleBlock]) -> int:
    total = 0
    for blk in blocks:
        if blk.text:
            total += len(blk.text)
        elif blk.items:
            total += sum(len(x) for x in blk.items)
    return total


def extract_web_article(html_text: str, url: str) -> WebArticle:
    """Извлекает метаданные и очищенную структуру статьи из HTML-строки (однопроходный lxml + trafilatura)."""
    tree = _parse_html_tree(html_text)
    parsed_url = urllib.parse.urlsplit(url)
    domain = (parsed_url.hostname or "").lower()
    if domain.startswith("www."):
        domain = domain[4:]

    meta_by_name: dict[str, str] = {}
    meta_by_prop: dict[str, str] = {}
    canonical_url = url
    doc_title = ""
    html_lang = ""
    first_h1 = ""

    if tree is not None:
        html_lang = (tree.get("lang") or "").strip()
        if not html_lang:
            html_nodes = tree.xpath(".//html[@lang]")
            if html_nodes:
                html_lang = (html_nodes[0].get("lang") or "").strip()
        title_nodes = tree.xpath(".//title")
        if title_nodes:
            doc_title = _lxml_text(title_nodes[0])
        for h1_el in tree.xpath(".//h1"):
            ancestors = {a.tag.lower() for a in h1_el.iterancestors() if isinstance(a.tag, str)}
            if ancestors & _DROP_SUBTREE_TAGS:
                continue
            cand_h1 = _lxml_text(h1_el)
            if cand_h1:
                first_h1 = cand_h1
                break
        for link_el in tree.xpath(".//link[@href]"):
            rel_tokens = (link_el.get("rel") or "").strip().lower().split()
            if "canonical" in rel_tokens:
                href = (link_el.get("href") or "").strip()
                if href:
                    cand = urllib.parse.urljoin(url, href)
                    if is_safe_http_url(cand, allow_relative=False, require_https=False):
                        canonical_url = cand
                        break
        for meta_el in tree.xpath(".//meta[@content]"):
            content = html.unescape((meta_el.get("content") or "").strip())
            if not content:
                continue
            n = (meta_el.get("name") or "").strip().lower()
            p = (meta_el.get("property") or "").strip().lower()
            if n and n not in meta_by_name:
                meta_by_name[n] = content
            if p and p not in meta_by_prop:
                meta_by_prop[p] = content

    ld = _extract_json_ld_article(tree)
    base_url = canonical_url or url
    traf_input = tree if tree is not None else html_text

    extract_traf = _facade_attr("_extract_with_trafilatura", _extract_with_trafilatura)
    traf_blocks, traf_meta = extract_traf(traf_input, base_url)

    site_name = (
        meta_by_prop.get("og:site_name")
        or (ld.get("publisher", {}).get("name") if isinstance(ld.get("publisher"), dict) else "")
        or traf_meta.get("sitename")
        or domain
    ).strip()

    raw_title = (
        str(ld.get("headline") or "").strip()
        or meta_by_prop.get("og:title")
        or meta_by_name.get("twitter:title")
        or traf_meta.get("title")
        or first_h1
        or doc_title
        or domain
        or "Untitled"
    )
    title = _clean_title_suffix(raw_title, site_name, domain) or raw_title

    author = (
        _extract_json_ld_author(ld)
        or meta_by_name.get("author")
        or meta_by_prop.get("article:author")
        or meta_by_name.get("byl")
        or traf_meta.get("author")
        or ""
    ).strip()
    if author.lower().startswith(_HTTP_SCHEMES):
        author = ""
    if not author:
        author = site_name or domain

    published_at = (
        str(ld.get("datePublished") or "").strip()
        or meta_by_prop.get("article:published_time")
        or meta_by_name.get("pubdate")
        or meta_by_name.get("date")
        or traf_meta.get("date")
        or ""
    )[:10]

    description = (
        str(ld.get("description") or "").strip()
        or meta_by_prop.get("og:description")
        or meta_by_name.get("description")
        or meta_by_name.get("twitter:description")
        or traf_meta.get("description")
        or ""
    ).strip()

    lead_img_raw = (
        _extract_json_ld_image(ld)
        or meta_by_prop.get("og:image")
        or meta_by_name.get("twitter:image")
        or traf_meta.get("image")
        or ""
    )
    lead_image_url = ""
    if lead_img_raw:
        resolved_lead = urllib.parse.urljoin(base_url, lead_img_raw)
        if is_safe_http_url(resolved_lead, allow_relative=False, require_https=False):
            lead_image_url = resolved_lead

    lang_raw = (
        html_lang
        or meta_by_prop.get("og:locale")
        or str(ld.get("inLanguage") or "")
        or traf_meta.get("language")
        or ""
    )
    lang = normalize_lang_code(lang_raw)

    blocks = traf_blocks
    if _blocks_text_length(blocks) < 120:
        recall_blocks, _ = extract_traf(
            traf_input,
            base_url,
            title_to_skip=title,
            favor_recall=True,
            extract_meta=False,
        )
        if _blocks_text_length(recall_blocks) > _blocks_text_length(blocks):
            blocks = recall_blocks
    if _blocks_text_length(blocks) < 120 and tree is not None:
        fb_blocks = _extract_fallback_blocks_lxml(tree, base_url, title_to_skip=title)
        if _blocks_text_length(fb_blocks) > _blocks_text_length(blocks):
            blocks = fb_blocks

    blocks = _postprocess_blocks(blocks, title=title)

    all_text_parts = []
    for blk in blocks:
        if blk.text:
            all_text_parts.append(blk.text)
        elif blk.items:
            all_text_parts.extend(blk.items)
    joined_text = " ".join(all_text_parts)
    words = _WORD_RE.findall(joined_text)
    word_count = len(words)
    reading_minutes = max(1, round(word_count / 200)) if word_count else 1

    if not lang:
        cyr = sum(1 for ch in joined_text[:2000] if "а" <= ch.lower() <= "я" or ch.lower() == "ё")
        lat = sum(1 for ch in joined_text[:2000] if "a" <= ch.lower() <= "z")
        lang = "ru" if cyr >= lat else "en"

    fetched_at = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    return WebArticle(
        url=url,
        canonical_url=canonical_url,
        domain=domain,
        site_name=site_name,
        title=title,
        author=author,
        published_at=published_at,
        fetched_at=fetched_at,
        lang=lang or "ru",
        description=description,
        lead_image_url=lead_image_url,
        blocks=blocks,
        word_count=word_count,
        reading_minutes=reading_minutes,
        low_content_warning=len(joined_text.strip()) < LOW_CONTENT_WARNING_CHARS,
        series=site_name or domain,
    )


def extract_web_selection(
    selection_html: str,
    url: str,
    *,
    title: str = "",
    author: str = "",
    site_name: str = "",
    lang: str = "",
) -> WebArticle:
    """Извлекает очищенную статью из выделенного пользователем HTML-фрагмента (без агрессивной обрезки trafilatura)."""
    parsed_url = urllib.parse.urlsplit(url or "")
    domain = (parsed_url.hostname or "").lower()
    if domain.startswith("www."):
        domain = domain[4:]
    base_url = url or ""

    resolved_site = (site_name or domain).strip()
    resolved_title = _clean_title_suffix(title, resolved_site, domain) or (title or "").strip()

    wrapped_html = f"<!doctype html><html><body>{selection_html or ''}</body></html>"
    tree = _parse_html_tree(wrapped_html)

    blocks: list[WebArticleBlock] = []
    if tree is not None:
        blocks = _extract_fallback_blocks_lxml(tree, base_url, title_to_skip=resolved_title)
        if not blocks:
            body_nodes = tree.xpath(".//body")
            body_el = body_nodes[0] if body_nodes else tree
            runs = _collect_lxml_inline_runs(body_el, base_url)
            plain = "".join(r[1] for r in runs).strip()
            if plain:
                if "\n\n" in plain and all(r[0] == "text" for r in runs):
                    for part in plain.split("\n\n"):
                        cleaned_part = _WHITESPACE_RE.sub(" ", part).strip()
                        if cleaned_part:
                            blocks.append(WebArticleBlock(kind="paragraph", text=cleaned_part))
                else:
                    blocks.append(
                        WebArticleBlock(
                            kind="paragraph",
                            text=_WHITESPACE_RE.sub(" ", plain).strip(),
                            runs=runs,
                        )
                    )

    if not resolved_title:
        for blk in blocks:
            if blk.kind == "heading" and blk.text.strip():
                resolved_title = blk.text.strip()
                break
        if not resolved_title:
            resolved_title = resolved_site or "Selection"

    blocks = _postprocess_blocks(blocks, title=resolved_title)

    all_text_parts: list[str] = []
    for blk in blocks:
        if blk.text:
            all_text_parts.append(blk.text)
        elif blk.items:
            all_text_parts.extend(blk.items)
    joined_text = " ".join(all_text_parts)
    words = _WORD_RE.findall(joined_text)
    word_count = len(words)
    reading_minutes = max(1, round(word_count / 200)) if word_count else 1

    resolved_lang = normalize_lang_code(lang)
    if not resolved_lang:
        cyr = sum(1 for ch in joined_text[:2000] if "а" <= ch.lower() <= "я" or ch.lower() == "ё")
        lat = sum(1 for ch in joined_text[:2000] if "a" <= ch.lower() <= "z")
        resolved_lang = "ru" if cyr >= lat else "en"

    resolved_author = (author or "").strip()
    if resolved_author.lower().startswith(_HTTP_SCHEMES):
        resolved_author = ""
    if not resolved_author:
        resolved_author = resolved_site or domain

    fetched_at = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    return WebArticle(
        url=url,
        canonical_url=url,
        domain=domain,
        site_name=resolved_site,
        title=resolved_title,
        author=resolved_author,
        fetched_at=fetched_at,
        lang=resolved_lang or "ru",
        blocks=blocks,
        word_count=word_count,
        reading_minutes=reading_minutes,
        low_content_warning=not bool(joined_text.strip()),
        series=resolved_site or domain,
    )
