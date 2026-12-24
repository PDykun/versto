"""Точный WYSIWYG-рендер предпросмотра через реальный движок fb2cng -> PDF -> pypdfium2.

Чистый Python-модуль без зависимостей от PyQt6.
Собирает компактный мини-FB2 (обложка, аннотация, титульник и первые 1–2 главы),
запускает fb2cng с актуальными ebook_styles.css и config.yaml (с физическими
параметрами экрана выбранного в превью ридера) и растеризует страницы через pypdfium2.
"""

from __future__ import annotations

import hashlib
import html
import io
import json
import os
import shutil
import tempfile
import time
from dataclasses import dataclass
from typing import Any

from core.comic_pdf import HAS_PYPDFIUM2, PdfComicReader
from core.config import atomic_write_text
from core.css_styles import ensure_kfx_dropcap_css
from core.fb2.common import HAS_PIL, ConversionCancelledError, Image
from core.fb2.converter import (
    _attach_fonts_dir,
    _attach_vignettes_dir,
    _run_cancellable_process,
)
from core.fb2.metadata import apply_updates_to_fb2_root
from core.fb2.xml_io import _parse_fb2_root, serialize_fb2_root
from core.fb2cng_yaml_config import _MINIMAL_FBC_CONFIG_YAML, update_fbc_config_file
from core.i18n import tr
from core.image_optimizer import (
    _parse_hex_rgb,
    _quantize_grayscale_levels,
    _quantize_rgb_bits,
    resolve_image_display_profile,
)
from core.logger import get_logger
from core.style_presets import resolve_active_preview_device

logger = get_logger("fb2cng_preview")

_MAX_PREVIEW_PAGES_DEFAULT = 10
_RENDER_TIMEOUT_SEC = 30


@dataclass(frozen=True)
class Fb2cngPreviewResult:
    """Результат реального рендера предпросмотра через fb2cng -> PDF -> pypdfium2."""

    pages_png: tuple[bytes, ...]
    total_pages: int
    render_ms: int
    device_id: str
    device_label: str
    screen_width: int
    screen_height: int
    screen_dpi: int


def _local_tag(tag: str) -> str:
    if not isinstance(tag, str):
        return ""
    if "}" in tag:
        return tag.rsplit("}", 1)[1].lower()
    return tag.lower()


def _collect_referenced_binary_ids(root: Any) -> set[str]:
    """Собирает все id бинарных ресурсов, на которые ссылаются элементы (href='#id')."""
    refs: set[str] = set()
    for elem in root.iter():
        for k, v in (elem.attrib or {}).items():
            if k.endswith("href") and isinstance(v, str) and v.startswith("#"):
                ref_id = v[1:].strip()
                if ref_id:
                    refs.add(ref_id)
    return refs


def build_preview_mini_fb2(
    xml_bytes: bytes,
    *,
    meta: dict[str, Any] | None = None,
    cover_bytes: bytes | None = None,
    cover_mime: str = "image/jpeg",
    cover_modified: bool = False,
    orig_meta: dict[str, Any] | None = None,
    max_sections: int = 2,
    max_paragraphs: int = 48,
) -> bytes:
    """Создаёт облегчённый FB2 для быстрого превью (обложка, аннотация, титульник и первые 1–2 главы)."""
    root = _parse_fb2_root(xml_bytes)
    if root is None:
        return xml_bytes

    if meta is not None or cover_modified:
        try:
            apply_updates_to_fb2_root(
                root,
                meta or {},
                cover_bytes=cover_bytes,
                cover_mime=cover_mime or "image/jpeg",
                cover_modified=bool(cover_modified),
                orig_meta=orig_meta,
                xml_bytes=xml_bytes,
            )
        except Exception as exc:
            logger.debug("Не удалось применить метаданные к мини-FB2 превью: %s", exc)

    # Обрезаем основной <body> до max_sections секций и max_paragraphs абзацев
    main_body_found = False
    para_budget = max(8, int(max_paragraphs))
    sec_limit = max(1, int(max_sections))

    def _trim_section(sec_elem: Any, remaining_paras: int) -> int:
        kept_children = []
        used = 0
        for child in list(sec_elem):
            lt = _local_tag(child.tag)
            if lt in ("title", "epigraph", "subtitle", "image"):
                kept_children.append(child)
                continue
            if lt == "section":
                if used >= remaining_paras:
                    continue
                sub_used = _trim_section(child, remaining_paras - used)
                kept_children.append(child)
                used += max(1, sub_used)
                continue
            if used < remaining_paras:
                kept_children.append(child)
                if lt in ("p", "poem", "cite"):
                    used += 1
        for child in list(sec_elem):
            if child not in kept_children:
                sec_elem.remove(child)
        return used

    bodies_to_remove = []
    for child in list(root):
        if _local_tag(child.tag) != "body":
            continue
        body_name = str(child.attrib.get("name") or "").strip().lower()
        if body_name in ("notes", "comments"):
            # Оставляем не более 8 сносок, чтобы не тащить сотни примечаний
            note_secs = [c for c in list(child) if _local_tag(c.tag) == "section"]
            for extra_sec in note_secs[8:]:
                child.remove(extra_sec)
            continue
        if main_body_found:
            bodies_to_remove.append(child)
            continue
        main_body_found = True
        sections = [c for c in list(child) if _local_tag(c.tag) == "section"]
        for extra_sec in sections[sec_limit:]:
            child.remove(extra_sec)
        rem = para_budget
        for sec in sections[:sec_limit]:
            if rem <= 0:
                child.remove(sec)
                continue
            used = _trim_section(sec, rem)
            rem -= used

    for b in bodies_to_remove:
        root.remove(b)

    # Удаляем неиспользуемые <binary>, оставляя обложку и картинки из сохранённых глав
    referenced_ids = _collect_referenced_binary_ids(root)
    for child in list(root):
        if _local_tag(child.tag) == "binary":
            bin_id = str(child.attrib.get("id") or "").strip()
            if bin_id and bin_id not in referenced_ids:
                root.remove(child)

    return serialize_fb2_root(root)


def build_sample_fb2_bytes(app_name: str = "Versto") -> bytes:
    """Формирует компактный валидный FB2-образец для реального рендера в режиме «Образец»."""
    author_full = tr("preview.sample_author")
    author_parts = author_full.split()
    first_name = html.escape(author_parts[0] if author_parts else "Versto")
    last_name = html.escape(" ".join(author_parts[1:]) if len(author_parts) > 1 else "Author")
    title = html.escape(tr("preview.sample_title"))
    anno_txt = html.escape(tr("preview.sample_anno_txt"))
    epi_txt = html.escape(tr("preview.sample_epi_txt"))
    epi_auth = html.escape(tr("preview.sample_epi_auth"))
    chap_h2 = html.escape(tr("preview.sample_h2"))
    drop_letter = html.escape(tr("preview.sample_drop_letter"))
    p1 = html.escape(tr("preview.sample_p1"))
    p2 = html.escape(tr("preview.sample_p2", indent="1.5em"))
    p3 = html.escape(tr("preview.sample_p3"))
    scene_sub = html.escape(tr("preview.sample_scene_sub"))
    poem_lines = [html.escape(ln.strip()) for ln in str(tr("preview.sample_poem")).splitlines() if ln.strip()]
    if not poem_lines:
        poem_lines = ["Тихая ночь над книжной страницей,", "Слово ложится ровно и ясно."]
    poem_xml = "\n".join(f"          <v>{ln}</v>" for ln in poem_lines)
    note_hdr = html.escape(tr("preview.sample_note_hdr"))
    note_txt = html.escape(tr("preview.sample_cite"))

    xml_str = f"""<?xml version="1.0" encoding="utf-8"?>
<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0" xmlns:l="http://www.w3.org/1999/xlink">
  <description>
    <title-info>
      <genre>prose_classic</genre>
      <author>
        <first-name>{first_name}</first-name>
        <last-name>{last_name}</last-name>
      </author>
      <book-title>{title}</book-title>
      <annotation>
        <p>{anno_txt}</p>
      </annotation>
      <lang>ru</lang>
    </title-info>
    <document-info>
      <program-used>{html.escape(app_name)}</program-used>
    </document-info>
  </description>
  <body>
    <title>
      <p>{first_name} {last_name}</p>
      <p>{title}</p>
    </title>
    <epigraph>
      <p>{epi_txt}</p>
      <text-author>{epi_auth}</text-author>
    </epigraph>
    <section>
      <title>
        <p>{chap_h2}</p>
      </title>
      <subtitle>{scene_sub}</subtitle>
      <p>{drop_letter}{p1}<a l:href="#n1" type="note">[1]</a></p>
      <p>{p2}</p>
      <p>{p3}</p>
      <poem>
        <stanza>
{poem_xml}
        </stanza>
      </poem>
      <p>{p2}</p>
      <p>{p3}</p>
    </section>
  </body>
  <body name="notes">
    <section id="n1">
      <title><p>{note_hdr}</p></title>
      <p>{note_txt}</p>
    </section>
  </body>
</FictionBook>
"""
    return xml_str.encode("utf-8")


def compute_real_preview_cache_key(
    fb2_bytes: bytes,
    css_content: str,
    app_settings: dict[str, Any],
    device_frame_id: str,
    display_mode: str,
) -> str:
    """Вычисляет детерминированный SHA-256 ключ кэша для реального рендера fb2cng."""
    relevant_keys = (
        "device_profile",
        "screen_width",
        "screen_height",
        "screen_dpi",
        "dropcaps_enable",
        "vignettes_enabled",
        "vignettes_pack",
        "vignettes_slots",
        "annotation_enable",
        "annotation_in_toc",
        "toc_type",
        "toc_page_placement",
        "open_from_cover",
        "cover_generate",
        "cover_resize",
        "no_cover",
        "footnotes_mode",
        "insert_soft_hyphen",
        "text_transform_speech",
        "text_transform_dashes",
        "text_transform_dialogue",
        "grayscale",
        "image_color_profile",
        "image_color_profile_custom",
        "rasterize_svg",
        "fit_to_screen",
    )
    snap = {k: app_settings.get(k) for k in relevant_keys}
    h = hashlib.sha256()
    h.update(fb2_bytes or b"")
    h.update(b"\x00")
    h.update((css_content or "").encode("utf-8"))
    h.update(b"\x00")
    h.update(str(device_frame_id or "custom").encode("utf-8"))
    h.update(b"\x00")
    h.update(str(display_mode or "eink").encode("utf-8"))
    h.update(b"\x00")
    h.update(json.dumps(snap, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8"))
    return h.hexdigest()


def _apply_display_mode_to_pil(
    pil_img: Any,
    display_mode: str,
    *,
    is_cover_page: bool = False,
    image_color_profile: str = "none",
    grayscale: bool = False,
    custom_profile: dict[str, Any] | None = None,
) -> Any:
    """Применяет физическую имитацию экрана (eink с профилем устройства / paper / dark) к странице PDF."""
    if not HAS_PIL or Image is None:
        return pil_img
    mode = str(display_mode or "eink").strip().lower()
    if mode == "paper":
        # Лёгкий оттенок тёплой книжной бумаги на текстовых страницах (обложка без тонировки)
        if is_cover_page:
            return pil_img
        from PIL import ImageChops

        tint = Image.new("RGB", pil_img.size, (253, 251, 247))
        return ImageChops.multiply(pil_img, tint)

    if mode == "eink":
        from PIL import ImageEnhance

        raw_prof = str(image_color_profile or "none").strip().lower()
        eff_id = "eink_bw" if (grayscale or raw_prof in ("", "none")) else raw_prof
        prof = resolve_image_display_profile(eff_id, custom_profile=custom_profile)
        sim = prof.get("simulate") or {}
        lo = max(0, min(200, int(sim.get("black_floor", 30))))
        pr, pg, pb = _parse_hex_rgb(sim.get("paper_bg", "#ECEAE2"))
        hi_r = max(lo + 10, pr)
        hi_g = max(lo + 10, pg)
        hi_b = max(lo + 10, pb)
        lut_r = [int(round(lo + (v / 255.0) * (hi_r - lo))) for v in range(256)]
        lut_g = [int(round(lo + (v / 255.0) * (hi_g - lo))) for v in range(256)]
        lut_b = [int(round(lo + (v / 255.0) * (hi_b - lo))) for v in range(256)]

        is_mono = bool(grayscale or prof.get("mode") == "grayscale" or sim.get("grayscale_levels"))
        if is_mono:
            gray = pil_img.convert("L")
            gray_levels = int(sim.get("grayscale_levels") or 16)
            gray = _quantize_grayscale_levels(gray, gray_levels, dither=True)
            rgb = gray.convert("RGB")
            return rgb.point(lut_r + lut_g + lut_b)

        # Цветной E-Ink (Gallery 3 / Kaleido 3 и др.): сохраняем цвет с реальной палитрой и бумажным фоном
        work = pil_img.convert("RGB")
        sat_scale = float(sim.get("saturation_scale", 0.78))
        if abs(sat_scale - 1.0) >= 1e-3:
            work = ImageEnhance.Color(work).enhance(sat_scale)
        bits = sim.get("color_bits_per_channel")
        if bits:
            work = _quantize_rgb_bits(work, bits)
        return work.point(lut_r + lut_g + lut_b)

    if mode == "dark":
        if is_cover_page:
            return pil_img
        from PIL import ImageOps

        inv = ImageOps.invert(pil_img.convert("RGB"))
        # Смягчаем абсолютный чёрный фон #000000 -> #1B1E24 и белый текст -> #E2E4E9
        lut_r = [int(27 + (v / 255.0) * (226 - 27)) for v in range(256)]
        lut_g = [int(30 + (v / 255.0) * (228 - 30)) for v in range(256)]
        lut_b = [int(36 + (v / 255.0) * (233 - 36)) for v in range(256)]
        return inv.point(lut_r + lut_g + lut_b)

    return pil_img


def render_fb2cng_pdf_preview(
    fbc_cmd: str,
    base_dir: str,
    css_content: str,
    app_settings: dict[str, Any],
    device_frame_id: str | None,
    fb2_bytes: bytes,
    *,
    display_mode: str = "eink",
    max_pages: int = _MAX_PREVIEW_PAGES_DEFAULT,
    render_max_dim: int = 1100,
    cancel_event: Any = None,
) -> Fb2cngPreviewResult:
    """Конвертирует мини-FB2 через fb2cng в PDF и рендерит страницы через pypdfium2."""
    if not fbc_cmd or not os.path.isfile(fbc_cmd):
        raise RuntimeError(tr("preview.err_fbc_missing"))
    if not HAS_PYPDFIUM2:
        raise RuntimeError("pypdfium2 is not installed")
    if cancel_event is not None and cancel_event.is_set():
        raise ConversionCancelledError("Preview cancelled")

    t0 = time.monotonic()
    preview_settings = dict(app_settings or {})
    active_dev = resolve_active_preview_device(preview_settings)
    scr_w = int(active_dev["screen_width"])
    scr_h = int(active_dev["screen_height"])
    scr_dpi = int(active_dev["screen_dpi"])
    img_prof = str(preview_settings.get("image_color_profile") or "none")
    is_gray = str(preview_settings.get("grayscale") or "none").strip().lower() == "luma"
    custom_prof = preview_settings.get("image_color_profile_custom")
    frame_spec = active_dev

    preview_settings["screen_width"] = str(scr_w)
    preview_settings["screen_height"] = str(scr_h)
    preview_settings["screen_dpi"] = str(scr_dpi)
    preview_settings["toc_page_placement"] = "none"  # не засорять превью оглавлением в начале

    with tempfile.TemporaryDirectory(prefix="fbc_real_preview_") as tmp_root:
        tmp_work = os.path.join(tmp_root, "work")
        tmp_out = os.path.join(tmp_root, "out")
        os.makedirs(tmp_work, exist_ok=True)
        os.makedirs(tmp_out, exist_ok=True)

        css_path = os.path.join(tmp_work, "ebook_styles.css")
        atomic_write_text(css_path, ensure_kfx_dropcap_css(css_content or ""))

        cfg_path = os.path.join(tmp_work, "config.yaml")
        bundled_cfg = os.path.join(base_dir, "config.yaml") if base_dir else ""
        if bundled_cfg and os.path.isfile(bundled_cfg):
            shutil.copy2(bundled_cfg, cfg_path)
        else:
            atomic_write_text(cfg_path, _MINIMAL_FBC_CONFIG_YAML)
        update_fbc_config_file(cfg_path, css_path, preview_settings, bundle_dir=base_dir or "")

        linked_fonts = _attach_fonts_dir(base_dir, None, tmp_work)
        _attach_vignettes_dir(base_dir, None, tmp_work)

        fb2_path = os.path.join(tmp_work, "preview_book.fb2")
        with open(fb2_path, "wb") as fh:
            fh.write(fb2_bytes)

        try:
            cmd = [
                fbc_cmd,
                "convert",
                "--overwrite",
                "--to",
                "pdf",
                "--config",
                os.path.abspath(cfg_path),
                os.path.abspath(fb2_path),
                os.path.abspath(tmp_out),
            ]
            _run_cancellable_process(
                cmd,
                cwd=tmp_work,
                cancel_event=cancel_event,
                timeout_sec=_RENDER_TIMEOUT_SEC,
            )
        finally:
            if linked_fonts and os.path.islink(linked_fonts):
                try:
                    os.unlink(linked_fonts)
                except OSError:
                    pass

        if cancel_event is not None and cancel_event.is_set():
            raise ConversionCancelledError("Preview cancelled")

        pdf_path = None
        for rdir, _, files in os.walk(tmp_out):
            for fname in sorted(files):
                if fname.lower().endswith(".pdf"):
                    pdf_path = os.path.join(rdir, fname)
                    break
            if pdf_path:
                break

        if not pdf_path or not os.path.isfile(pdf_path):
            raise RuntimeError("fb2cng did not produce a PDF preview file")

        pages_png: list[bytes] = []
        with PdfComicReader(pdf_path) as reader:
            total_pages = reader.page_count
            count = min(total_pages, max(1, int(max_pages)))
            for page_idx in range(count):
                if cancel_event is not None and cancel_event.is_set():
                    raise ConversionCancelledError("Preview cancelled")
                pil_img = reader.render_page_pil(
                    page_idx,
                    target_dpi=180,
                    max_dim=max(480, int(render_max_dim)),
                )
                try:
                    styled = _apply_display_mode_to_pil(
                        pil_img,
                        display_mode,
                        is_cover_page=(page_idx == 0),
                        image_color_profile=img_prof,
                        grayscale=is_gray,
                        custom_profile=custom_prof,
                    )
                    buf = io.BytesIO()
                    styled.save(buf, format="PNG", optimize=False)
                    pages_png.append(buf.getvalue())
                    if styled is not pil_img:
                        try:
                            styled.close()
                        except (OSError, ValueError):
                            pass
                finally:
                    try:
                        pil_img.close()
                    except (OSError, ValueError):
                        pass

    elapsed_ms = int(round((time.monotonic() - t0) * 1000.0))
    return Fb2cngPreviewResult(
        pages_png=tuple(pages_png),
        total_pages=total_pages,
        render_ms=elapsed_ms,
        device_id=frame_spec["id"],
        device_label=str(frame_spec.get("label") or frame_spec["id"]),
        screen_width=scr_w,
        screen_height=scr_h,
        screen_dpi=scr_dpi,
    )
