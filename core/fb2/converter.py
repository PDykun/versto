import html
import os
import re
import shutil
import subprocess
import tempfile
import time
import zipfile

from core.fb2.common import (
    _DEST_MOVE_LOCK,
    _WHITESPACE_RE,
    EPUB_BASED_FORMATS,
    MAX_FB2_XML_BYTES,
    ConversionCancelledError,
    get_facade_attr,
    logger,
)
from core.fb2.metadata import apply_updates_to_fb2_root, update_fb2_xml
from core.fb2.organizer import _sanitize_fs_component
from core.fb2.templates import extract_source_filename_stem
from core.fb2.xml_io import (
    MAX_FB2_ARCHIVE_TOTAL_BYTES,
    _parse_fb2_root,
    _read_zip_entry_limited,
    get_book_xml,
    serialize_fb2_root,
)
from core.fs_utils import (
    WIN_SAFE_PATH_LIMIT,
    atomic_replace,
    decode_cli_output,
    fit_windows_path,
    prepare_windows_io_path,
    subprocess_process_group_kwargs,
    terminate_process_tree,
)
from core.zip_security import ZipReadBudget, validate_zip_entries_count

_BODY_TITLE_HEADER_RE = re.compile(
    r'(<(?P<tag>p|h[1-6])\b[^>]*class=["\'][^"\']*body-title-header[^"\']*["\'][^>]*>)(?P<inner>[\s\S]*?)(</(?P=tag)>)',
    re.IGNORECASE,
)
_HTML_TAG_STRIP_RE = re.compile(r'<[^>]+>')
_HTML_LINE_BREAK_TAG_RE = re.compile(r'<(?:br|/p|/div|/span|p|div|span)\b[^>]*>', re.IGNORECASE)


def patch_html_title_elements(html_text, author_css, title_css, meta=None):
    matches = list(_BODY_TITLE_HEADER_RE.finditer(html_text))
    valid = [m for m in matches if _HTML_TAG_STRIP_RE.sub('', m.group('inner')).strip()]

    if len(valid) >= 2:
        title_m = valid[-1]
        author_ms = valid[:-1]
        t_tag = title_m.group('tag')
        t_repl = f'<{t_tag} class="body-title-header book-title" style="{title_css}">{title_m.group("inner")}</{t_tag}>'
        html_text = html_text[:title_m.start()] + t_repl + html_text[title_m.end():]
        for a_m in reversed(author_ms):
            a_tag = a_m.group('tag')
            a_repl = f'<{a_tag} class="body-title-header book-author" style="{author_css}">{a_m.group("inner")}</{a_tag}>'
            html_text = html_text[:a_m.start()] + a_repl + html_text[a_m.end():]
        return html_text

    elif len(valid) == 1:
        m = valid[0]
        tag, inner = m.group('tag'), m.group('inner')
        lines_raw = _HTML_LINE_BREAK_TAG_RE.sub('\n', inner)
        lines = []
        for line in lines_raw.split('\n'):
            stripped = _HTML_TAG_STRIP_RE.sub('', line).strip()
            if stripped:
                lines.append(stripped)

        if len(lines) >= 2:
            spans = [f'<span class="book-author" style="display: block; {author_css}">{a_line}</span>' for a_line in lines[:-1]]
            spans.append(f'<span class="book-title" style="display: block; {title_css}">{lines[-1]}</span>')
            repl = (
                f'<{tag} class="body-title-header" '
                f'style="font-size: 100% !important; font-weight: normal !important; font-style: normal !important; text-indent: 0; margin: 0; padding: 0;">'
                f'{"".join(spans)}</{tag}>'
            )
            return html_text[:m.start()] + repl + html_text[m.end():]

    return html_text


_SAFE_INLINE_CSS_TOKEN_RE = re.compile(r"^[#a-zA-Z0-9.%_-]+$")


def _sanitize_inline_css_param(style_params, key, fallback):
    from core.css_preview import _sanitize_css_value

    raw = style_params.get(key, fallback) if isinstance(style_params, dict) else fallback
    clean = _sanitize_css_value(raw, "")
    if not clean or not _SAFE_INLINE_CSS_TOKEN_RE.fullmatch(clean):
        clean = fallback
    return html.escape(clean, quote=True)


def patch_epub_title_classes(epub_path, style_params, meta=None):
    if not os.path.exists(epub_path):
        return False

    h1_sz = _sanitize_inline_css_param(style_params, "h1_sz", "150%")
    h1_cl = _sanitize_inline_css_param(style_params, "h1_cl", "black")
    h1_al = _sanitize_inline_css_param(style_params, "h1_al", "center")
    auth_sz = _sanitize_inline_css_param(style_params, "auth_sz", "110%")
    auth_cl = _sanitize_inline_css_param(style_params, "auth_cl", "dimgray")
    auth_al = _sanitize_inline_css_param(style_params, "auth_al", "center")
    auth_style = _sanitize_inline_css_param(style_params, "auth_style", "italic")

    author_css = (
        f"font-family: 'author-font', 'paragraph', serif !important; font-size: {auth_sz} !important; "
        f"color: {auth_cl} !important; font-style: {auth_style} !important; font-weight: bold !important; "
        f"text-align: {auth_al} !important; margin-top: 0.4em !important; margin-bottom: 0.4em !important;"
    )
    title_css = (
        f"font-family: 'title-font', 'paragraph', serif !important; font-size: {h1_sz} !important; "
        f"color: {h1_cl} !important; font-style: normal !important; font-weight: bold !important; "
        f"text-align: {h1_al} !important; margin-top: 0.8em !important; margin-bottom: 0.5em !important;"
    )

    temp_epub = None
    try:
        with zipfile.ZipFile(epub_path, 'r') as zin:
            infos = validate_zip_entries_count(zin)
            scan_budget = ZipReadBudget(
                max_total_bytes=MAX_FB2_ARCHIVE_TOTAL_BYTES,
                max_entry_bytes=MAX_FB2_XML_BYTES,
            )
            patched_entries: dict[str, bytes] = {}
            for item in infos:
                if not item.filename.lower().endswith(('.xhtml', '.html', '.htm')):
                    continue
                content = _read_zip_entry_limited(zin, item, budget=scan_budget)
                try:
                    text = content.decode('utf-8')
                    if 'body-title-header' in text or 'body-title' in text:
                        patched = patch_html_title_elements(text, author_css, title_css, meta)
                        if patched != text:
                            patched_entries[item.filename] = patched.encode('utf-8')
                except Exception as e:
                    logger.debug("Пропущен патч HTML-заголовков для %s: %s", item.filename, e)

            if not patched_entries:
                return True

            epub_dir = os.path.dirname(os.path.abspath(epub_path)) or "."
            fd_tmp, temp_epub = tempfile.mkstemp(prefix=".fbc_epub_", suffix=".tmp", dir=epub_dir)
            os.close(fd_tmp)
            repack_budget = ZipReadBudget(
                max_total_bytes=MAX_FB2_ARCHIVE_TOTAL_BYTES,
                max_entry_bytes=MAX_FB2_XML_BYTES,
            )
            with zipfile.ZipFile(temp_epub, 'w') as zout:
                mimetype_info = next((item for item in infos if item.filename == "mimetype"), None)
                if mimetype_info is not None:
                    zout.writestr(
                        "mimetype",
                        _read_zip_entry_limited(zin, mimetype_info, max_bytes=4096, budget=repack_budget),
                        compress_type=zipfile.ZIP_STORED,
                    )
                for item in infos:
                    if item.filename == "mimetype":
                        continue
                    if item.filename in patched_entries:
                        content = patched_entries[item.filename]
                    else:
                        content = _read_zip_entry_limited(zin, item, budget=repack_budget)
                    zout.writestr(item, content, compress_type=item.compress_type)
        atomic_replace(temp_epub, epub_path)
        return True
    except Exception:
        if temp_epub and os.path.exists(temp_epub):
            try:
                os.remove(temp_epub)
            except OSError:
                pass
        return False


def _run_cancellable_process(cmd, cwd, cancel_event=None, on_output_line=None, timeout_sec=None):
    """Запускает внешний процесс через Popen и немедленно завершает его при отмене или превышении timeout_sec."""
    import threading

    if cancel_event is not None and cancel_event.is_set():
        raise ConversionCancelledError("Conversion cancelled")

    deadline = None
    if timeout_sec is not None:
        timeout_val = float(timeout_sec)
        if timeout_val > 0:
            deadline = time.monotonic() + timeout_val

    popen_kwargs = {
        "cwd": cwd,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
    }
    popen_kwargs.update(subprocess_process_group_kwargs())

    proc = subprocess.Popen(cmd, **popen_kwargs)
    if on_output_line is not None:
        out_chunks: list[bytes] = []
        err_chunks: list[bytes] = []

        def _drain(stream, bucket):
            try:
                for raw_line in iter(stream.readline, b""):
                    bucket.append(raw_line)
                    try:
                        on_output_line(decode_cli_output(raw_line).rstrip("\r\n"))
                    except Exception:
                        pass
            finally:
                try:
                    stream.close()
                except Exception:
                    pass

        t_out = threading.Thread(target=_drain, args=(proc.stdout, out_chunks), daemon=True)
        t_err = threading.Thread(target=_drain, args=(proc.stderr, err_chunks), daemon=True)
        t_out.start()
        t_err.start()
        try:
            while proc.poll() is None:
                if cancel_event is not None and cancel_event.is_set():
                    terminate_process_tree(proc, timeout=1.5)
                    raise ConversionCancelledError("Conversion cancelled")
                if deadline is not None and time.monotonic() >= deadline:
                    terminate_process_tree(proc, timeout=1.5)
                    raise subprocess.TimeoutExpired(
                        cmd,
                        timeout_sec,
                        output=decode_cli_output(b"".join(out_chunks)),
                        stderr=decode_cli_output(b"".join(err_chunks)),
                    )
                try:
                    proc.wait(timeout=0.1)
                except subprocess.TimeoutExpired:
                    continue
        except (ConversionCancelledError, subprocess.TimeoutExpired):
            raise
        except Exception:
            terminate_process_tree(proc, timeout=1.5)
            raise
        finally:
            terminate_process_tree(proc, timeout=1.5)
            for stream in (proc.stdout, proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass
            t_out.join(timeout=1.0)
            t_err.join(timeout=1.0)
        stdout = decode_cli_output(b"".join(out_chunks))
        stderr = decode_cli_output(b"".join(err_chunks))
    else:
        try:
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    terminate_process_tree(proc, timeout=1.5)
                    raise ConversionCancelledError("Conversion cancelled")
                if deadline is not None and time.monotonic() >= deadline:
                    terminate_process_tree(proc, timeout=1.5)
                    out_t = err_t = b""
                    try:
                        out_t, err_t = proc.communicate(timeout=0.5)
                    except Exception:
                        pass
                    raise subprocess.TimeoutExpired(
                        cmd,
                        timeout_sec,
                        output=decode_cli_output(out_t),
                        stderr=decode_cli_output(err_t),
                    )
                try:
                    stdout_b, stderr_b = proc.communicate(timeout=0.1)
                    stdout = decode_cli_output(stdout_b)
                    stderr = decode_cli_output(stderr_b)
                    break
                except subprocess.TimeoutExpired:
                    continue
        except (ConversionCancelledError, subprocess.TimeoutExpired):
            raise
        except Exception:
            terminate_process_tree(proc, timeout=1.5)
            raise
        finally:
            if proc.poll() is None:
                terminate_process_tree(proc, timeout=1.5)

    if cancel_event is not None and cancel_event.is_set():
        raise ConversionCancelledError("Conversion cancelled")

    if proc.returncode != 0:
        raise subprocess.CalledProcessError(proc.returncode, cmd, output=stdout, stderr=stderr)
    return stdout, stderr


def _save_debug_report_if_present(tmp_work_dir, dest_dir, data):
    """Сохраняет сформированный fbc-report.zip рядом с итоговым файлом при запуске с --debug.

    Примечание о приватности: архив fbc-report.zip формируется внешним бинарником fb2cng
    и может содержать немаскированные локальные пути и исходные файлы книги.
    """
    report_src = os.path.join(tmp_work_dir, "fbc-report.zip")
    if not os.path.isfile(report_src):
        return None
    base_label = data.get("display_name") or os.path.basename(data.get("path") or "book")
    raw_stem = os.path.splitext(base_label.replace("/", "_").replace("\\", "_"))[0].strip() or "book"
    stem = _sanitize_fs_component(raw_stem, fallback="book", max_len=80)
    report_dst = os.path.join(dest_dir, f"{stem}_fbc-report.zip")
    try:
        with _DEST_MOVE_LOCK:
            os.makedirs(dest_dir, exist_ok=True)
            if os.path.exists(report_dst):
                os.remove(report_dst)
            shutil.move(report_src, report_dst)
        logger.warning(
            "Сохранён отладочный отчёт fbc: %s (архив может содержать немаскированные локальные пути)",
            report_dst,
        )
        return report_dst
    except Exception as e:
        logger.warning("Не удалось сохранить fbc-report.zip: %s", e)
        return None


def _attach_fonts_dir(base_dir, fbc_config, tmp_work_dir):
    """Делает каталог fonts доступным из рабочей папки fbc (для url("fonts/...") в CSS)."""
    candidates = []
    if base_dir:
        candidates.append(os.path.join(base_dir, "fonts"))
    if fbc_config:
        cfg_fonts = os.path.join(os.path.dirname(os.path.abspath(fbc_config)), "fonts")
        if cfg_fonts not in candidates:
            candidates.append(cfg_fonts)

    src_fonts = next((p for p in candidates if os.path.isdir(p)), None)
    if not src_fonts:
        return None

    dst_fonts = os.path.join(tmp_work_dir, "fonts")
    if os.name == "nt":
        shutil.copytree(src_fonts, dst_fonts)
        return dst_fonts
    try:
        os.symlink(src_fonts, dst_fonts, target_is_directory=True)
    except (OSError, NotImplementedError):
        shutil.copytree(src_fonts, dst_fonts)
    return dst_fonts


def _attach_vignettes_dir(base_dir, fbc_config, tmp_work_dir):
    """Делает каталог vignettes доступным из рабочей папки fbc (для document.vignettes в config.yaml)."""
    from core.vignettes import VIGNETTES_DIR_NAME, copy_vignettes_dir_for_work

    candidates = []
    if fbc_config:
        candidates.append(os.path.join(os.path.dirname(os.path.abspath(fbc_config)), VIGNETTES_DIR_NAME))
    if base_dir:
        base_vig = os.path.join(base_dir, VIGNETTES_DIR_NAME)
        if base_vig not in candidates:
            candidates.append(base_vig)

    src_vignettes = next((p for p in candidates if os.path.isdir(p)), None)
    if not src_vignettes:
        return None

    dst_vignettes = os.path.join(tmp_work_dir, VIGNETTES_DIR_NAME)
    return copy_vignettes_dir_for_work(src_vignettes, dst_vignettes)


def _attach_stylesheet_file(base_dir, fbc_config, tmp_work_dir):
    """Делает ebook_styles.css доступным из рабочей папки fbc при относительном stylesheet_path."""
    candidates = []
    if fbc_config:
        candidates.append(os.path.join(os.path.dirname(os.path.abspath(fbc_config)), "ebook_styles.css"))
    if base_dir:
        base_css = os.path.join(base_dir, "ebook_styles.css")
        if base_css not in candidates:
            candidates.append(base_css)

    src_css = next((p for p in candidates if os.path.isfile(p)), None)
    if not src_css:
        return None

    dst_css = os.path.join(tmp_work_dir, "ebook_styles.css")
    try:
        from core.config import atomic_write_text
        from core.css_preview import ensure_kfx_dropcap_css

        with open(src_css, encoding="utf-8") as fh:
            raw_css = fh.read()
        patched_css = ensure_kfx_dropcap_css(raw_css)
        atomic_write_text(dst_css, patched_css)
    except Exception:
        shutil.copy2(src_css, dst_css)
    return dst_css


class BatchResourceContext:
    """Единый контекст общих ресурсов (шрифты, виньетки, CSS) на весь пакет конвертации."""

    def __init__(self, tmp_root: str, fonts_src_dir: str | None, vignettes_dir: str | None, css_path: str | None):
        self.tmp_root = tmp_root
        self.fonts_src_dir = fonts_src_dir
        self.vignettes_dir = vignettes_dir
        self.css_path = css_path

    def attach_to_work_dir(self, tmp_work_dir: str) -> list[str]:
        """Подключает подготовленные ресурсы в изолированную рабочую папку одной книги."""
        linked_paths: list[str] = []
        if self.fonts_src_dir and os.path.isdir(self.fonts_src_dir):
            dst_fonts = os.path.join(tmp_work_dir, "fonts")
            try:
                os.symlink(self.fonts_src_dir, dst_fonts, target_is_directory=True)
                linked_paths.append(dst_fonts)
            except (OSError, NotImplementedError):
                shutil.copytree(self.fonts_src_dir, dst_fonts)
        if self.vignettes_dir and os.path.isdir(self.vignettes_dir):
            from core.vignettes import VIGNETTES_DIR_NAME

            dst_vig = os.path.join(tmp_work_dir, VIGNETTES_DIR_NAME)
            try:
                os.symlink(self.vignettes_dir, dst_vig, target_is_directory=True)
                linked_paths.append(dst_vig)
            except (OSError, NotImplementedError):
                shutil.copytree(self.vignettes_dir, dst_vig)
        if self.css_path and os.path.isfile(self.css_path):
            dst_css = os.path.join(tmp_work_dir, "ebook_styles.css")
            try:
                os.symlink(self.css_path, dst_css)
                linked_paths.append(dst_css)
            except (OSError, NotImplementedError):
                shutil.copy2(self.css_path, dst_css)
        return linked_paths

    def cleanup(self) -> None:
        if self.tmp_root and os.path.isdir(self.tmp_root):
            shutil.rmtree(self.tmp_root, ignore_errors=True)

    def __enter__(self) -> "BatchResourceContext":
        return self

    def __exit__(self, _exc_type, _exc, _tb) -> None:
        self.cleanup()


def prepare_batch_resources(base_dir: str, fbc_config: str) -> BatchResourceContext:
    """Подготавливает виньетки, CSS и путь к шрифтам один раз на весь пакет конвертации."""
    tmp_root = tempfile.mkdtemp(prefix="fbc_batch_res_")
    try:
        font_candidates = []
        if base_dir:
            font_candidates.append(os.path.join(base_dir, "fonts"))
        if fbc_config:
            cfg_fonts = os.path.join(os.path.dirname(os.path.abspath(fbc_config)), "fonts")
            if cfg_fonts not in font_candidates:
                font_candidates.append(cfg_fonts)
        fonts_src_dir = next((p for p in font_candidates if os.path.isdir(p)), None)
        vignettes_dir = _attach_vignettes_dir(base_dir, fbc_config, tmp_root)
        css_path = _attach_stylesheet_file(base_dir, fbc_config, tmp_root)
        return BatchResourceContext(tmp_root, fonts_src_dir, vignettes_dir, css_path)
    except Exception:
        shutil.rmtree(tmp_root, ignore_errors=True)
        raise


def _split_output_name(filename):
    low = filename.lower()
    if low.endswith(".kepub.epub"):
        return filename[:-len(".kepub.epub")], filename[-len(".kepub.epub"):]
    return os.path.splitext(filename)


def convert_book_file(
    fbc_cmd,
    fbc_config,
    base_dir,
    data,
    dest_dir,
    selected_format,
    title_style_params,
    compression=None,
    cancel_event=None,
    debug=False,
    no_cover=False,
    claimed_outputs=None,
    image_color_profile="none",
    jpeg_quality=95,
    image_color_profile_custom=None,
    batch_resources=None,
):
    """Конвертирует одну книгу через fbc в изолированной временной папке и при необходимости патчит заголовки EPUB."""
    if cancel_event is not None and cancel_event.is_set():
        raise ConversionCancelledError("Conversion cancelled")

    is_epub_format = selected_format in EPUB_BASED_FORMATS
    has_img_opt = bool((image_color_profile and image_color_profile != "none") or image_color_profile_custom)
    src_path = data.get("path") or ""
    orig_meta = data.get("orig_meta")
    meta_or_cover_changed = (
        bool(data.get("cover_modified", False))
        or not isinstance(orig_meta, dict)
        or data.get("meta") != orig_meta
    )
    is_win_long_source = bool(
        os.name == "nt" and src_path and len(os.path.abspath(src_path)) > WIN_SAFE_PATH_LIMIT
    )
    src_io_path = (
        prepare_windows_io_path(src_path, platform_name="win32" if os.name == "nt" else None)
        if src_path
        else ""
    )
    can_use_source_directly = (
        not is_win_long_source
        and not has_img_opt
        and not meta_or_cover_changed
        and not data.get("cleaned_xml_path")
        and not data.get("content_modified")
        and data.get("archive_entry") is None
        and not data.get("xml")
        and bool(src_path)
        and src_path.lower().endswith(".fb2")
        and os.path.isfile(src_io_path)
    )

    created_tmp_fb2_dir = None
    if can_use_source_directly:
        tmp_path = src_path
    else:
        xml_bytes = get_book_xml(data)
        if not xml_bytes:
            src_label = data.get("display_name") or src_path or "unknown"
            raise RuntimeError(f"Не удалось прочитать исходный файл FB2: {src_label}")

        if not meta_or_cover_changed and not has_img_opt:
            new_xml_bytes = xml_bytes
        elif not meta_or_cover_changed and has_img_opt:
            from core.image_optimizer import optimize_fb2_binaries_for_profile

            new_xml_bytes = optimize_fb2_binaries_for_profile(
                xml_bytes,
                profile_id=image_color_profile,
                jpeg_quality=jpeg_quality,
                custom_profile=image_color_profile_custom,
                fast_encode=True,
            )
        elif meta_or_cover_changed and not has_img_opt:
            new_xml_bytes = update_fb2_xml(
                xml_bytes, data['meta'],
                cover_bytes=data.get('cover_bytes'),
                cover_mime=data.get('cover_mime', 'image/jpeg'),
                cover_modified=data.get('cover_modified', False),
                orig_meta=orig_meta,
            )
        else:
            from core.image_optimizer import optimize_fb2_root_binaries

            root = _parse_fb2_root(xml_bytes)
            if root is not None:
                apply_updates_to_fb2_root(
                    root,
                    data['meta'],
                    cover_bytes=data.get('cover_bytes'),
                    cover_mime=data.get('cover_mime', 'image/jpeg'),
                    cover_modified=data.get('cover_modified', False),
                    orig_meta=orig_meta,
                    xml_bytes=xml_bytes,
                )
                optimize_fb2_root_binaries(
                    root,
                    profile_id=image_color_profile,
                    jpeg_quality=jpeg_quality,
                    custom_profile=image_color_profile_custom,
                    fast_encode=True,
                )
                new_xml_bytes = serialize_fb2_root(root)
            else:
                new_xml_bytes = update_fb2_xml(
                    xml_bytes, data['meta'],
                    cover_bytes=data.get('cover_bytes'),
                    cover_mime=data.get('cover_mime', 'image/jpeg'),
                    cover_modified=data.get('cover_modified', False),
                    orig_meta=orig_meta,
                )
        orig_stem = extract_source_filename_stem(
            source_name=data.get("display_name") or src_path,
            archive_entry=data.get("archive_entry"),
        )
        safe_stem = _sanitize_fs_component(orig_stem, fallback="book", max_len=120)
        created_tmp_fb2_dir = tempfile.mkdtemp(prefix="fbc_src_")
        tmp_path = os.path.join(created_tmp_fb2_dir, f"{safe_stem}.fb2")
        with open(tmp_path, "wb") as tmp:
            tmp.write(new_xml_bytes)

    try:
        with tempfile.TemporaryDirectory() as tmp_root:
            tmp_root_real = os.path.realpath(tmp_root)
            tmp_work_dir = os.path.join(tmp_root_real, "work")
            tmp_out_dir = os.path.join(tmp_root_real, "out")
            os.makedirs(tmp_work_dir, exist_ok=True)
            os.makedirs(tmp_out_dir, exist_ok=True)
            if batch_resources is not None:
                linked_paths = batch_resources.attach_to_work_dir(tmp_work_dir)
            else:
                linked_fonts = _attach_fonts_dir(base_dir, fbc_config, tmp_work_dir)
                _attach_vignettes_dir(base_dir, fbc_config, tmp_work_dir)
                linked_css = _attach_stylesheet_file(base_dir, fbc_config, tmp_work_dir)
                linked_paths = [p for p in (linked_fonts, linked_css) if p]

            try:
                cmd = [fbc_cmd]
                if debug:
                    cmd.append("--debug")
                cmd.extend(["convert", "--overwrite", "--to", selected_format])
                if compression and selected_format in ("azw3", "kfx", "azw8"):
                    cmd.extend(["--compression", compression])
                if no_cover and selected_format in ("epub2", "epub3", "kepub", "kepub3", "pdf"):
                    cmd.append("--no-cover")
                abs_fbc_config = os.path.abspath(fbc_config) if fbc_config else fbc_config
                abs_tmp_path = os.path.abspath(tmp_path)
                abs_tmp_out_dir = os.path.abspath(tmp_out_dir)
                cmd.extend(["--config", abs_fbc_config, abs_tmp_path, abs_tmp_out_dir])

                try:
                    run_proc = get_facade_attr("_run_cancellable_process", _run_cancellable_process)
                    if run_proc is _run_cancellable_process:
                        run_proc(cmd, cwd=tmp_work_dir, cancel_event=cancel_event, timeout_sec=600)
                    else:
                        try:
                            run_proc(cmd, cwd=tmp_work_dir, cancel_event=cancel_event, timeout_sec=600)
                        except TypeError:
                            run_proc(cmd, cwd=tmp_work_dir, cancel_event=cancel_event)
                except subprocess.CalledProcessError as e:
                    if debug:
                        _save_debug_report_if_present(tmp_work_dir, dest_dir, data)
                    err_out = (e.stderr or e.stdout or "").strip()
                    if not err_out:
                        fbc_log_path = os.path.join(tmp_work_dir, "fbc.log")
                        if os.path.isfile(fbc_log_path):
                            try:
                                with open(fbc_log_path, encoding="utf-8", errors="replace") as lf:
                                    err_out = lf.read().strip()
                            except Exception as log_err:
                                logger.debug("Не удалось прочитать лог fbc %s: %s", fbc_log_path, log_err)
                    if err_out:
                        err_tail = "\n".join(err_out.splitlines()[-8:])
                        logger.error("Ошибка fbc (код %s) для %s:\n%s", e.returncode, data.get("display_name") or data.get("path"), err_tail)
                        raise RuntimeError(f"fbc exit code {e.returncode}:\n{err_tail}") from e
                    logger.error("Ошибка fbc (код %s) для %s", e.returncode, data.get("display_name") or data.get("path"))
                    raise RuntimeError(f"fbc exit code {e.returncode}") from e

                if debug:
                    _save_debug_report_if_present(tmp_work_dir, dest_dir, data)

                if cancel_event is not None and cancel_event.is_set():
                    raise ConversionCancelledError("Conversion cancelled")

                produced_tmp = []
                for root_dir, _, files in os.walk(tmp_out_dir):
                    for fname in sorted(files):
                        produced_tmp.append(os.path.join(root_dir, fname))

                if is_epub_format:
                    for ep in produced_tmp:
                        if ep.lower().endswith(('.epub', '.kepub.epub')):
                            patch_epub_title_classes(ep, title_style_params, data['meta'])

                if cancel_event is not None and cancel_event.is_set():
                    raise ConversionCancelledError("Conversion cancelled")

                created_final = []
                plat_override = "win32" if os.name == "nt" else None
                abs_dest_dir = os.path.abspath(dest_dir)
                io_dest_dir = prepare_windows_io_path(dest_dir, platform_name=plat_override)
                with _DEST_MOVE_LOCK:
                    os.makedirs(io_dest_dir, exist_ok=True)
                    for src_fp in produced_tmp:
                        base_out = os.path.basename(src_fp)
                        stem, ext = _split_output_name(base_out)
                        _, fitted_stem, _ = fit_windows_path(
                            abs_dest_dir,
                            (),
                            stem,
                            ext,
                            max_path=WIN_SAFE_PATH_LIMIT,
                            platform_name=plat_override,
                        )
                        dst_fp = os.path.join(dest_dir, f"{fitted_stem}{ext}")
                        if claimed_outputs is not None:
                            norm_dst = os.path.normcase(os.path.abspath(dst_fp))
                            suffix_n = 2
                            while norm_dst in claimed_outputs:
                                _, cand_stem, _ = fit_windows_path(
                                    abs_dest_dir,
                                    (),
                                    f"{fitted_stem} ({suffix_n})",
                                    ext,
                                    max_path=WIN_SAFE_PATH_LIMIT,
                                    platform_name=plat_override,
                                )
                                dst_fp = os.path.join(dest_dir, f"{cand_stem}{ext}")
                                norm_dst = os.path.normcase(os.path.abspath(dst_fp))
                                suffix_n += 1
                            claimed_outputs.add(norm_dst)
                        fd_tmp, tmp_dst = tempfile.mkstemp(prefix=".fbc_out_", suffix=".tmp", dir=io_dest_dir)
                        os.close(fd_tmp)
                        io_src_fp = prepare_windows_io_path(src_fp, platform_name=plat_override)
                        io_tmp_dst = prepare_windows_io_path(tmp_dst, platform_name=plat_override)
                        io_dst_fp = prepare_windows_io_path(dst_fp, platform_name=plat_override)
                        try:
                            shutil.copy2(io_src_fp, io_tmp_dst)
                            atomic_replace(io_tmp_dst, io_dst_fp)
                        except Exception:
                            if os.path.exists(io_tmp_dst):
                                try:
                                    os.remove(io_tmp_dst)
                                except OSError:
                                    pass
                            raise
                        try:
                            os.remove(io_src_fp)
                        except OSError:
                            pass
                        created_final.append(dst_fp)

                return created_final
            finally:
                for linked_path in linked_paths:
                    if linked_path and os.path.islink(linked_path):
                        try:
                            os.unlink(linked_path)
                        except OSError:
                            pass
    finally:
        if created_tmp_fb2_dir and os.path.isdir(created_tmp_fb2_dir):
            shutil.rmtree(created_tmp_fb2_dir, ignore_errors=True)


def compute_book_dedup_key(meta):
    """Формирует нормализованный логический ключ книги для выявления дубликатов в очереди."""
    if not isinstance(meta, dict):
        return ""
    title = _WHITESPACE_RE.sub(" ", (meta.get("title") or "").strip().lower())
    if not title:
        return ""
    last = _WHITESPACE_RE.sub(" ", (meta.get("last") or "").strip().lower())
    series = _WHITESPACE_RE.sub(" ", (meta.get("series") or "").strip().lower())
    num_raw = (meta.get("num") or "").strip()
    num = str(int(num_raw)) if num_raw.isdigit() else num_raw.lower()
    return f"{last}|{series}|{num}|{title}"


def find_duplicate_item_ids(files_data):
    """Возвращает множество item_id дубликатов (оставляя первое вхождение каждой книги)."""
    seen_keys = set()
    dup_ids = set()
    for item_id, data in (files_data or {}).items():
        if not isinstance(data, dict):
            continue
        key = compute_book_dedup_key(data.get("meta"))
        if not key:
            continue
        if key in seen_keys:
            dup_ids.add(item_id)
        else:
            seen_keys.add(key)
    return dup_ids


def _scan_dir_files_cached(dest_dir, dir_entries_cache, *, cache_lock=None):
    """Сканирует dest_dir один раз через os.scandir и кэширует (exact_map, sorted_entries)."""
    norm_dir = os.path.normcase(os.path.abspath(dest_dir))

    def _scan_or_get():
        cached = dir_entries_cache.get(norm_dir)
        if cached is not None:
            return cached
        exact_map: dict[str, str] = {}
        entries_list: list[tuple[str, str]] = []
        try:
            with os.scandir(dest_dir) as it:
                for de in it:
                    try:
                        if not de.is_file():
                            continue
                    except OSError:
                        continue
                    exact_map[de.name] = de.path
                    entries_list.append((de.name, de.path))
        except OSError:
            result = ({}, [])
            dir_entries_cache[norm_dir] = result
            return result
        entries_list.sort(key=lambda item: item[0])
        result = (exact_map, entries_list)
        dir_entries_cache[norm_dir] = result
        return result

    if cache_lock is not None:
        with cache_lock:
            exact_map, entries_list = _scan_or_get()
            return dict(exact_map), list(entries_list)
    return _scan_or_get()


def find_existing_conversion_output(
    dest_dir,
    target_filename,
    *,
    transliterate=False,
    dir_entries_cache=None,
    cache_lock=None,
):
    """Ищет существующий сконвертированный файл с учётом опциональной транслитерации имени."""
    if not dest_dir or not target_filename:
        return None
    if dir_entries_cache is not None:
        exact_map, entries_list = _scan_dir_files_cached(dest_dir, dir_entries_cache, cache_lock=cache_lock)
        exact_hit = exact_map.get(target_filename)
        if exact_hit:
            return exact_hit
        if not transliterate or not entries_list:
            return None
        from core.mtp.models import transliterate_cyrillic_variants

        target_stem, target_ext = _split_output_name(target_filename)
        target_ext_low = target_ext.lower()
        stem_variants = set(transliterate_cyrillic_variants(target_stem))
        stem_variants.add(target_stem.lower())
        for entry_name, entry_path in entries_list:
            entry_stem, entry_ext = _split_output_name(entry_name)
            if entry_ext.lower() != target_ext_low:
                continue
            if entry_stem.lower() in stem_variants:
                return entry_path
        return None

    exact_path = os.path.join(dest_dir, target_filename)
    if os.path.isfile(exact_path):
        return exact_path
    if not transliterate or not os.path.isdir(dest_dir):
        return None

    from core.mtp.models import transliterate_cyrillic_variants

    target_stem, target_ext = _split_output_name(target_filename)
    target_ext_low = target_ext.lower()
    stem_variants = set(transliterate_cyrillic_variants(target_stem))
    stem_variants.add(target_stem.lower())
    try:
        entries = sorted(os.listdir(dest_dir))
    except OSError:
        return None
    for entry in entries:
        entry_stem, entry_ext = _split_output_name(entry)
        if entry_ext.lower() != target_ext_low:
            continue
        if entry_stem.lower() in stem_variants:
            cand = os.path.join(dest_dir, entry)
            if os.path.isfile(cand):
                return cand
    return None


def should_skip_existing_conversion(
    data,
    dest_dir,
    target_filename,
    *,
    transliterate=False,
    dir_entries_cache=None,
    cache_lock=None,
):
    """Определяет, можно ли пропустить конвертацию: выходной файл существует, не старше исходника и книга не правилась."""
    if not isinstance(data, dict) or not dest_dir or not target_filename:
        return False
    if data.get("cover_modified") or data.get("content_modified") or data.get("cleaned_xml_path"):
        return False
    baseline_meta = data.get("baseline_meta") if isinstance(data.get("baseline_meta"), dict) else data.get("orig_meta")
    if isinstance(baseline_meta, dict) and data.get("meta") != baseline_meta:
        return False
    src_path = data.get("path")
    if not src_path or not os.path.isfile(src_path):
        return False
    target_path = find_existing_conversion_output(
        dest_dir,
        target_filename,
        transliterate=transliterate,
        dir_entries_cache=dir_entries_cache,
        cache_lock=cache_lock,
    )
    if not target_path:
        return False
    try:
        return os.path.getmtime(target_path) >= os.path.getmtime(src_path)
    except OSError:
        return False

