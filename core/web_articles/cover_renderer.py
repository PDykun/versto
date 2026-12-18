"""Генератор обложек-превью для одиночных веб-статей и веб-дайджестов (Pillow, 1200x1800)."""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from core.cover_studio import resolve_font_path
from core.web_articles.models import _WHITESPACE_RE, WebArticle, WebDigest


def _load_pil_font(fonts_dir: Path | str | None, size: int, *, bold: bool = False):
    for name in ("PT Astra Serif", "DejaVu Serif", "Liberation Serif"):
        fp = resolve_font_path(name, bold=bold, fonts_dir=fonts_dir)
        if fp is not None:
            try:
                return ImageFont.truetype(str(fp), size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def _wrap_text_lines(draw: ImageDraw.ImageDraw, text: str, font, max_width: int, max_lines: int) -> list[str]:
    words = _WHITESPACE_RE.sub(" ", text or "").strip().split()
    if not words:
        return []
    lines: list[str] = []
    cur = words[0]
    for w in words[1:]:
        cand = f"{cur} {w}"
        if draw.textlength(cand, font=font) <= max_width:
            cur = cand
        else:
            lines.append(cur)
            cur = w
            if len(lines) >= max_lines - 1:
                break
    remaining_idx = sum(len(ln.split()) for ln in lines)
    tail_words = words[remaining_idx:]
    if tail_words and len(lines) < max_lines:
        last = ""
        truncated = False
        for _idx, w in enumerate(tail_words):
            cand = f"{last} {w}".strip()
            if draw.textlength(cand, font=font) <= max_width:
                last = cand
            else:
                truncated = True
                break
        if truncated or len(tail_words) > len(last.split()):
            while last and draw.textlength(last + "…", font=font) > max_width:
                last = last[:-1].rstrip()
            last = (last or tail_words[0][:12]) + "…"
        if last:
            lines.append(last)
    return lines[:max_lines]


def _render_browser_card_frame(
    size: tuple[int, int],
    *,
    bg_color: tuple[int, int, int],
    bar_bg: tuple[int, int, int],
    border_col: tuple[int, int, int],
    ink_muted: tuple[int, int, int],
    pill_text: str,
    font_url,
    stacked_back_card: bool = False,
) -> tuple[Image.Image, ImageDraw.ImageDraw, int, int, int, int]:
    """Рисует общую рамку карточки-браузера с адресной строкой и возвращает (img, draw, pad_x, pad_y, bar_h, cx0)."""
    w, h = size
    card_bg = (255, 255, 255)
    pad_x = 54
    pad_y = 54
    bar_h = 84

    img = Image.new("RGB", (w, h), bg_color)
    draw = ImageDraw.Draw(img)

    if stacked_back_card:
        draw.rounded_rectangle(
            (pad_x + 14, pad_y - 14, w - pad_x + 14, h - pad_y - 14),
            radius=26,
            fill=(238, 235, 228),
            outline=border_col,
            width=2,
        )

    draw.rounded_rectangle((pad_x, pad_y, w - pad_x, h - pad_y), radius=26, fill=card_bg, outline=border_col, width=3)
    draw.rounded_rectangle((pad_x, pad_y, w - pad_x, pad_y + bar_h), radius=26, fill=bar_bg)
    draw.rectangle((pad_x, pad_y + bar_h - 26, w - pad_x, pad_y + bar_h), fill=bar_bg)
    draw.line((pad_x, pad_y + bar_h, w - pad_x, pad_y + bar_h), fill=border_col, width=2)

    dot_y = pad_y + bar_h // 2
    for i, col in enumerate(((196, 192, 184), (180, 176, 168), (164, 160, 152))):
        cx = pad_x + 38 + i * 26
        draw.ellipse((cx - 7, dot_y - 7, cx + 7, dot_y + 7), fill=col)

    url_pill = (pad_x + 128, pad_y + 18, w - pad_x - 32, pad_y + bar_h - 18)
    draw.rounded_rectangle(url_pill, radius=14, fill=card_bg, outline=border_col, width=2)
    draw.text((url_pill[0] + 20, url_pill[1] + 10), pill_text, fill=ink_muted, font=font_url)

    return img, draw, pad_x, pad_y, bar_h, pad_x + 56


def _apply_bottom_fade(img: Image.Image, pad_x: int, pad_y: int, bar_h: int, fade_h: int, max_alpha: int) -> Image.Image:
    """Накладывает мягкий вертикальный градиент в нижней части карточки превью."""
    w, h = img.size
    fade_top = h - pad_y - fade_h - 10
    if fade_top <= pad_y + bar_h:
        return img
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ov_draw = ImageDraw.Draw(overlay)
    for dy in range(fade_h):
        alpha = int(round(max_alpha * (dy / max(1, fade_h - 1)) ** 1.4))
        ov_draw.line((pad_x + 3, fade_top + dy, w - pad_x - 3, fade_top + dy), fill=(255, 255, 255, alpha))
    return Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")


def _crop_and_resize_cover_tile(raw_bytes: bytes, target_w: int, target_h: int) -> Image.Image | None:
    try:
        with Image.open(io.BytesIO(raw_bytes)) as src:
            rgb = src.convert("RGB")
            src_r = rgb.width / max(1, rgb.height)
            dst_r = target_w / max(1, target_h)
            if src_r > dst_r:
                nw = int(round(rgb.height * dst_r))
                left = max(0, (rgb.width - nw) // 2)
                rgb = rgb.crop((left, 0, left + nw, rgb.height))
            else:
                nh = int(round(rgb.width / dst_r))
                top = max(0, (rgb.height - nh) // 2)
                rgb = rgb.crop((0, top, rgb.width, top + nh))
            return rgb.resize((target_w, target_h), Image.Resampling.LANCZOS)
    except Exception:
        return None


def render_web_article_preview_cover(
    article: WebArticle,
    *,
    fonts_dir: Path | str | None = None,
    size: tuple[int, int] = (1200, 1800),
) -> tuple[bytes, str]:
    """Генерирует обложку в виде аккуратного превью веб-страницы (JPEG)."""
    w, h = size
    border_col = (214, 210, 200)
    ink_dark = (26, 28, 33)
    ink_body = (52, 56, 64)
    ink_muted = (112, 118, 128)
    accent = (58, 102, 178)

    font_url = _load_pil_font(fonts_dir, 26, bold=False)
    font_meta = _load_pil_font(fonts_dir, 28, bold=False)
    font_title = _load_pil_font(fonts_dir, 56, bold=True)
    font_body = _load_pil_font(fonts_dir, 30, bold=False)

    domain_txt = article.domain or article.site_name or "web"
    img, draw, pad_x, pad_y, bar_h, cx0 = _render_browser_card_frame(
        size,
        bg_color=(247, 245, 240),
        bar_bg=(238, 235, 228),
        border_col=border_col,
        ink_muted=ink_muted,
        pill_text=domain_txt[:48],
        font_url=font_url,
        stacked_back_card=False,
    )

    cx1 = w - pad_x - 56
    content_w = cx1 - cx0
    y = pad_y + bar_h + 46

    meta_parts = [p for p in (article.site_name or article.domain, article.published_at, f"~{article.reading_minutes} min") if p]
    draw.text((cx0, y), "  ·  ".join(meta_parts)[:64], fill=accent, font=font_meta)
    y += 48

    title_lines = _wrap_text_lines(draw, article.title or domain_txt, font_title, content_w, max_lines=4)
    for ln in title_lines:
        draw.text((cx0, y), ln, fill=ink_dark, font=font_title)
        y += 68
    y += 10

    if article.author and article.author.lower() != (article.site_name or "").lower():
        draw.text((cx0, y), article.author[:60], fill=ink_muted, font=font_meta)
        y += 44

    draw.line((cx0, y + 6, cx1, y + 6), fill=border_col, width=2)
    y += 30

    if article.lead_image_bytes:
        target_w = content_w
        target_h = min(460, int(round(target_w * 9 / 16)))
        hero_resized = _crop_and_resize_cover_tile(article.lead_image_bytes, target_w, target_h)
        if hero_resized is not None:
            img.paste(hero_resized, (cx0, y))
            draw.rectangle((cx0, y, cx0 + target_w, y + target_h), outline=border_col, width=2)
            y += target_h + 32

    bottom_limit = h - pad_y - 54
    paras = article.excerpt_paragraphs(max_paras=6, max_chars=1400)
    if not paras and article.description:
        paras = [article.description]

    for para in paras:
        if y + 42 > bottom_limit:
            break
        remaining_lines = max(1, (bottom_limit - y) // 42)
        p_lines = _wrap_text_lines(draw, para, font_body, content_w, max_lines=min(6, remaining_lines))
        for ln in p_lines:
            if y + 40 > bottom_limit:
                break
            draw.text((cx0, y), ln, fill=ink_body, font=font_body)
            y += 42
        y += 18

    img = _apply_bottom_fade(img, pad_x, pad_y, bar_h, fade_h=110, max_alpha=235)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=88, optimize=True)
    return buf.getvalue(), "image/jpeg"


def render_web_digest_preview_cover(
    digest: WebDigest,
    *,
    fonts_dir: Path | str | None = None,
    size: tuple[int, int] = (1200, 1800),
) -> tuple[bytes, str]:
    """Генерирует обложку-превью для веб-дайджеста (коллекции статей) в формате JPEG 1200x1800."""
    w, h = size
    border_col = (208, 203, 192)
    ink_dark = (24, 26, 31)
    ink_body = (48, 52, 60)
    ink_muted = (108, 114, 124)
    accent = (58, 102, 178)

    font_url = _load_pil_font(fonts_dir, 26, bold=False)
    font_meta = _load_pil_font(fonts_dir, 28, bold=False)
    font_title = _load_pil_font(fonts_dir, 58, bold=True)
    font_item_title = _load_pil_font(fonts_dir, 32, bold=True)
    font_item_meta = _load_pil_font(fonts_dir, 24, bold=False)

    domains = digest.domains
    pill_txt = ", ".join(domains[:3]) + (f" +{len(domains) - 3}" if len(domains) > 3 else "")
    img, draw, pad_x, pad_y, bar_h, cx0 = _render_browser_card_frame(
        size,
        bg_color=(244, 241, 234),
        bar_bg=(234, 230, 221),
        border_col=border_col,
        ink_muted=ink_muted,
        pill_text=(pill_txt or "web digest")[:50],
        font_url=font_url,
        stacked_back_card=True,
    )

    cx1 = w - pad_x - 56
    content_w = cx1 - cx0
    y = pad_y + bar_h + 44

    n_art = len(digest.articles)
    date_str = (digest.created_at or "")[:10]
    meta_parts = [p for p in (f"{n_art} art.", f"~{digest.total_reading_minutes} min", date_str) if p]
    draw.text((cx0, y), "  ·  ".join(meta_parts), fill=accent, font=font_meta)
    y += 48

    title_lines = _wrap_text_lines(draw, digest.title or "Web Digest", font_title, content_w, max_lines=3)
    for ln in title_lines:
        draw.text((cx0, y), ln, fill=ink_dark, font=font_title)
        y += 70
    y += 6

    if digest.author:
        draw.text((cx0, y), digest.author[:64], fill=ink_muted, font=font_meta)
        y += 44

    draw.line((cx0, y + 6, cx1, y + 6), fill=border_col, width=2)
    y += 28

    hero_blobs = [a.lead_image_bytes for a in digest.articles if a.lead_image_bytes][:3]
    if hero_blobs:
        gap = 14
        cols = len(hero_blobs)
        tile_w = (content_w - gap * (cols - 1)) // cols
        tile_h = 300 if cols == 1 else (240 if cols == 2 else 200)
        drawn_any = False
        for idx_b, blob in enumerate(hero_blobs):
            tile = _crop_and_resize_cover_tile(blob, tile_w, tile_h)
            if tile is None:
                continue
            tx = cx0 + idx_b * (tile_w + gap)
            img.paste(tile, (tx, y))
            draw.rectangle((tx, y, tx + tile_w, y + tile_h), outline=border_col, width=2)
            drawn_any = True
        if drawn_any:
            y += tile_h + 32

    bottom_limit = h - pad_y - 68
    shown = 0
    for idx_a, art in enumerate(digest.articles, start=1):
        if y + 76 > bottom_limit:
            break
        draw.text((cx0, y + 2), f"{idx_a:02d}", fill=accent, font=font_item_title)
        item_x = cx0 + 56
        item_w = content_w - 56
        lines = _wrap_text_lines(draw, art.title or art.domain or art.url, font_item_title, item_w, max_lines=2)
        for ln in lines:
            if y + 38 > bottom_limit:
                break
            draw.text((item_x, y), ln, fill=ink_body, font=font_item_title)
            y += 40
        sub_meta = "  ·  ".join(p for p in (art.site_name or art.domain, f"~{art.reading_minutes} min") if p)
        if y + 30 <= bottom_limit:
            draw.text((item_x, y), sub_meta[:58], fill=ink_muted, font=font_item_meta)
            y += 38
        shown += 1
        if idx_a < len(digest.articles) and y + 18 <= bottom_limit:
            draw.line((item_x, y - 6, cx1, y - 6), fill=(236, 232, 224), width=1)
            y += 10

    remaining = len(digest.articles) - shown
    if remaining > 0 and y + 34 <= h - pad_y - 24:
        draw.text((cx0 + 56, y), f"+ {remaining} more…", fill=ink_muted, font=font_meta)

    img = _apply_bottom_fade(img, pad_x, pad_y, bar_h, fade_h=80, max_alpha=220)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=88, optimize=True)
    return buf.getvalue(), "image/jpeg"
