"""Работа с системным CLI 7z/7zz/7za и декодированием JPEG XL (.jxl) для коллекций FLibrary."""

from __future__ import annotations

import io
import os
import re
import subprocess
import sys
import threading
import time

from core.fs_utils import (
    decode_cli_output,
    prepare_windows_io_path,
    safe_which,
    subprocess_process_group_kwargs,
    terminate_process_tree,
)
from core.logger import format_bytes_speed, get_logger, mask_command_for_debug, trace_action

logger = get_logger("flibrary_7z")

DEFAULT_7Z_TIMEOUT_SEC = 45.0
MAX_7Z_ENTRY_BYTES = 100 * 1024 * 1024  # 100 МБ на один .fb2
MAX_JXL_IMAGE_PIXELS = 80_000_000

_JXL_CODESTREAM_MAGIC = b"\xff\x0a"
_JXL_CONTAINER_MAGIC = b"\x00\x00\x00\x0cJXL \x0d\x0a\x87\x0a"
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")


class SevenZipNotFoundError(RuntimeError):
    """В системе не найден исполняемый файл 7zz / 7z / 7za."""


class Flibrary7zError(RuntimeError):
    """Ошибка извлечения или сборки книги из сжатой коллекции FLibrary."""


def _subprocess_creationflags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform.startswith("win") else 0


def _is_executable_file(path: str) -> bool:
    if not path or not os.path.isfile(path):
        return False
    if sys.platform.startswith("win"):
        return True
    return os.access(path, os.X_OK)


def find_7z_executable(custom_path: str = "") -> str | None:
    """Ищет системный CLI 7zz / 7z / 7za (сначала пользовательский путь, затем PATH и стандартные каталоги)."""
    raw_custom = str(custom_path or "").strip()
    if raw_custom:
        expanded = os.path.abspath(os.path.expanduser(raw_custom))
        if _is_executable_file(expanded):
            return expanded
        return None

    for name in ("7zz", "7z", "7za"):
        found = safe_which(name)
        if found and _is_executable_file(found):
            return found

    candidates: list[str] = []
    if sys.platform.startswith("win"):
        for env_key in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
            base = os.environ.get(env_key, "")
            if base:
                candidates.append(os.path.join(base, "7-Zip", "7z.exe"))
        candidates.extend(
            [
                r"C:\Program Files\7-Zip\7z.exe",
                r"C:\Program Files (x86)\7-Zip\7z.exe",
            ]
        )
    elif sys.platform == "darwin":
        candidates.extend(
            [
                "/opt/homebrew/bin/7zz",
                "/usr/local/bin/7zz",
                "/opt/homebrew/bin/7z",
                "/usr/local/bin/7z",
                "/opt/local/bin/7z",
            ]
        )
    else:
        candidates.extend(["/usr/bin/7zz", "/usr/bin/7z", "/usr/local/bin/7zz", "/usr/local/bin/7z"])

    for cand in candidates:
        if _is_executable_file(cand):
            return cand
    return None


def is_jxl_decoder_available() -> bool:
    """Проверяет доступность декодера JPEG XL (pillow-jxl-plugin)."""
    try:
        import pillow_jxl  # noqa: F401

        return True
    except ImportError:
        return False


def detect_image_format(data: bytes) -> tuple[str, str]:
    """Определяет формат и MIME-тип изображения по magic bytes."""
    if not data:
        return ("", "")
    if data.startswith(_JXL_CODESTREAM_MAGIC) or data.startswith(_JXL_CONTAINER_MAGIC):
        return ("jxl", "image/jxl")
    if data.startswith(b"\xff\xd8\xff"):
        return ("jpg", "image/jpeg")
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ("png", "image/png")
    if data.startswith((b"GIF87a", b"GIF89a")):
        return ("gif", "image/gif")
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ("webp", "image/webp")
    if data.startswith(b"BM"):
        return ("bmp", "image/bmp")
    return ("bin", "application/octet-stream")


def decode_jxl_if_needed(data: bytes, *, jpeg_quality: int = 92) -> tuple[bytes, str]:
    """Если данные в формате JXL — декодирует в JPEG/PNG через pillow-jxl-plugin; иначе возвращает как есть."""
    if not data:
        return (b"", "")
    fmt, mime = detect_image_format(data)
    if fmt != "jxl":
        return (data, mime)

    try:
        import pillow_jxl  # noqa: F401
        from PIL import Image
    except ImportError:
        logger.warning("pillow-jxl-plugin не установлен: невозможно декодировать JXL-изображение.")
        return (b"", "")

    try:
        with Image.open(io.BytesIO(data)) as img:
            w, h = img.size
            if w <= 0 or h <= 0 or (w * h) > MAX_JXL_IMAGE_PIXELS:
                logger.warning("JXL-изображение превышает допустимый размер в пикселях: %dx%d", w, h)
                return (b"", "")
            has_alpha = img.mode in ("RGBA", "LA", "PA") or (
                img.mode == "P" and "transparency" in img.info
            )
            out = io.BytesIO()
            if has_alpha:
                img.convert("RGBA").save(out, format="PNG")
                return (out.getvalue(), "image/png")
            conv = img if img.mode in ("RGB", "L") else img.convert("RGB")
            conv.save(out, format="JPEG", quality=max(70, min(98, int(jpeg_quality))))
            return (out.getvalue(), "image/jpeg")
    except Exception as exc:
        logger.debug("Не удалось декодировать JXL-изображение: %s", exc)
        return (b"", "")


def _validate_7z_entry_name(entry_name: str) -> str:
    clean = str(entry_name or "").strip().replace("\\", "/")
    if not clean or "\x00" in clean:
        raise ValueError(f"Некорректное имя записи в 7z-архиве: {entry_name!r}")
    if clean.startswith("/") or _WINDOWS_DRIVE_RE.match(clean):
        raise ValueError(f"Запрещённый абсолютный путь записи 7z: {entry_name!r}")
    parts = [p for p in clean.split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        raise ValueError(f"Обнаружен Path Slip в имени записи 7z: {entry_name!r}")
    norm = "/".join(parts)
    if norm.startswith(("@", "-")):
        raise ValueError(f"Запрещённый префикс имени записи 7z: {entry_name!r}")
    for part in parts:
        if "*" in part or "?" in part or any(ord(ch) < 32 or ord(ch) == 127 for ch in part):
            raise ValueError(f"Недопустимые символы в имени записи 7z: {entry_name!r}")
    return norm


_SCC_SUPPORT_LOCK = threading.Lock()
_SCC_SUPPORT_CACHE: dict[str, bool] = {}


def _get_exe_supports_scc(exe: str) -> bool:
    norm = os.path.normcase(os.path.abspath(exe))
    with _SCC_SUPPORT_LOCK:
        return _SCC_SUPPORT_CACHE.get(norm, True)


def _set_exe_supports_scc(exe: str, supported: bool) -> None:
    norm = os.path.normcase(os.path.abspath(exe))
    with _SCC_SUPPORT_LOCK:
        _SCC_SUPPORT_CACHE[norm] = bool(supported)


def extract_entry_from_7z(
    archive_path: str,
    entry_name: str,
    *,
    seven_zip_path: str = "",
    max_bytes: int = MAX_7Z_ENTRY_BYTES,
    timeout_sec: float = DEFAULT_7Z_TIMEOUT_SEC,
    cancel_event=None,
) -> bytes:
    """Извлекает одну запись из .7z прямо в память через ``7z e -so`` с лимитом размера и таймаутом."""
    if cancel_event is not None and cancel_event.is_set():
        raise Flibrary7zError("Извлечение из .7z отменено.")
    if not archive_path or not os.path.isfile(prepare_windows_io_path(archive_path)):
        raise FileNotFoundError(f"Архив .7z не найден: {archive_path}")

    safe_entry = _validate_7z_entry_name(entry_name)
    exe = find_7z_executable(seven_zip_path)
    if not exe:
        raise SevenZipNotFoundError(
            "Системный архиватор 7z / 7zz не найден. Установите 7-Zip (Windows) или sevenzip (macOS) "
            "либо укажите путь к нему в настройках библиотеки."
        )

    archive_size = 0
    if logger.isEnabledFor(10):
        try:
            archive_size = os.path.getsize(prepare_windows_io_path(archive_path))
        except OSError:
            archive_size = 0

    with trace_action(
        logger,
        "archive.7z.extract_single",
        archive=archive_path,
        format="7z",
        mode="single",
        entry=safe_entry,
        archive_bytes=archive_size,
    ) as tr:
        return _extract_entry_from_7z_impl(
            archive_path,
            safe_entry,
            exe,
            max_bytes=max_bytes,
            timeout_sec=timeout_sec,
            cancel_event=cancel_event,
            tr=tr,
        )


def _extract_entry_from_7z_impl(
    archive_path: str,
    safe_entry: str,
    exe: str,
    *,
    max_bytes: int,
    timeout_sec: float,
    cancel_event,
    tr,
) -> bytes:
    def _run_extract(use_scc: bool) -> tuple[int, bytes, bytes, bool]:
        cmd = [exe, "e", "-so", "-bd", "-y"]
        if use_scc:
            cmd.append("-sccUTF-8")
        cmd.extend(["--", os.path.abspath(archive_path), safe_entry])
        if tr.enabled:
            tr.step("spawn", cmd=mask_command_for_debug(cmd), use_scc=use_scc)
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            **subprocess_process_group_kwargs(),
        )

        out_chunks: list[bytes] = []
        err_chunks: list[bytes] = []
        out_state = {"total": 0, "overflow": False}

        def _drain_stdout() -> None:
            stream = proc.stdout
            if stream is None:
                return
            try:
                while True:
                    chunk = stream.read(65536)
                    if not chunk:
                        break
                    out_state["total"] += len(chunk)
                    if out_state["total"] > max_bytes:
                        out_state["overflow"] = True
                        terminate_process_tree(proc, force=True)
                        try:
                            proc.kill()
                        except OSError:
                            pass
                        break
                    out_chunks.append(chunk)
            except (OSError, ValueError) as exc:
                logger.debug("7z stdout drain stopped: %s", exc)
            finally:
                try:
                    stream.close()
                except (OSError, ValueError):
                    pass

        def _drain_stderr() -> None:
            stream = proc.stderr
            if stream is None:
                return
            try:
                total_err = 0
                while True:
                    chunk = stream.read(16384)
                    if not chunk:
                        break
                    if total_err < 65536:
                        err_chunks.append(chunk)
                        total_err += len(chunk)
            except (OSError, ValueError) as exc:
                logger.debug("7z stderr drain stopped: %s", exc)
            finally:
                try:
                    stream.close()
                except (OSError, ValueError):
                    pass

        t_out = threading.Thread(target=_drain_stdout, daemon=True)
        t_err = threading.Thread(target=_drain_stderr, daemon=True)
        t_out.start()
        t_err.start()

        deadline = time.monotonic() + max(1.0, float(timeout_sec))
        try:
            while proc.poll() is None:
                if cancel_event is not None and cancel_event.is_set():
                    terminate_process_tree(proc, timeout=2.0)
                    raise Flibrary7zError("Извлечение из .7z отменено.")
                if time.monotonic() >= deadline:
                    terminate_process_tree(proc, timeout=2.0)
                    raise TimeoutError(f"Превышен таймаут извлечения из .7z ({timeout_sec:.0f} с).")
                time.sleep(0.02)
        finally:
            terminate_process_tree(proc, timeout=2.0)
            t_out.join(timeout=2.0)
            t_err.join(timeout=2.0)
        return int(proc.returncode or 0), b"".join(out_chunks), b"".join(err_chunks), bool(out_state["overflow"])

    use_scc = _get_exe_supports_scc(exe)
    rc, out_raw, err_raw, overflow = _run_extract(use_scc=use_scc)
    if overflow:
        tr.set(status="error", rc=rc, overflow=True)
        raise Flibrary7zError(f"Файл {safe_entry} превышает допустимый лимит размера ({max_bytes} байт).")
    if rc != 0:
        err_text = decode_cli_output(err_raw).strip()
        if use_scc and ("-scc" in err_text.lower() or "incorrect command line" in err_text.lower()):
            _set_exe_supports_scc(exe, False)
            rc, out_raw, err_raw, overflow = _run_extract(use_scc=False)
            if overflow:
                tr.set(status="error", rc=rc, overflow=True)
                raise Flibrary7zError(f"Файл {safe_entry} превышает допустимый лимит размера ({max_bytes} байт).")
            if rc == 0:
                if tr.enabled:
                    tr.set(rc=rc, bytes=len(out_raw), speed=format_bytes_speed(len(out_raw), tr.elapsed_ms()))
                return out_raw
            err_text = decode_cli_output(err_raw).strip()
        tr.set(status="error", rc=rc)
        raise Flibrary7zError(
            f"Ошибка 7z (код {rc}) при чтении {safe_entry}: {err_text or 'нет подробностей'}"
        )

    if tr.enabled:
        tr.set(rc=rc, bytes=len(out_raw), speed=format_bytes_speed(len(out_raw), tr.elapsed_ms()))
    return out_raw


def extract_entries_from_7z_batch(
    archive_path: str,
    entry_names: list[str],
    *,
    seven_zip_path: str = "",
    max_entry_bytes: int = MAX_7Z_ENTRY_BYTES,
    max_total_bytes: int = 512 * 1024 * 1024,
    timeout_sec: float = DEFAULT_7Z_TIMEOUT_SEC * 3,
    cancel_event=None,
) -> dict[str, bytes]:
    """Пакетно извлекает несколько записей из одного .7z за один вызов CLI (ускоряет solid-архивы)."""
    import tempfile

    if cancel_event is not None and cancel_event.is_set():
        return {}
    if not archive_path or not entry_names or not os.path.isfile(prepare_windows_io_path(archive_path)):
        return {}
    exe = find_7z_executable(seven_zip_path)
    if not exe:
        return {}

    safe_entries: list[str] = []
    seen_safe: set[str] = set()
    for name in entry_names:
        try:
            safe = _validate_7z_entry_name(name)
        except ValueError:
            continue
        if safe not in seen_safe:
            seen_safe.add(safe)
            safe_entries.append(safe)
    if not safe_entries:
        return {}

    archive_size = 0
    if logger.isEnabledFor(10):
        try:
            archive_size = os.path.getsize(prepare_windows_io_path(archive_path))
        except OSError:
            archive_size = 0

    extracted: dict[str, bytes] = {}
    total_read = 0
    chunk_size = 64

    with trace_action(
        logger,
        "archive.7z.extract_batch",
        archive=archive_path,
        format="7z",
        mode="batch",
        requested=len(entry_names),
        valid_entries=len(safe_entries),
        archive_bytes=archive_size,
    ) as tr:
        cancelled = False
        for offset in range(0, len(safe_entries), chunk_size):
            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
                break
            batch = safe_entries[offset : offset + chunk_size]
            chunk_t0 = time.perf_counter()
            with tempfile.TemporaryDirectory(prefix="fbc_fl7z_batch_") as tmp_dir:
                tmp_real = os.path.realpath(tmp_dir)

                def _run_batch(
                    use_scc: bool,
                    _batch: list[str] = batch,
                    _tmp: str = tmp_dir,
                    _offset: int = offset,
                ) -> tuple[int, bytes]:
                    cmd = [exe, "x", "-bd", "-y", f"-o{_tmp}"]
                    if use_scc:
                        cmd.append("-sccUTF-8")
                    cmd.extend(["--", os.path.abspath(archive_path), *_batch])
                    if tr.enabled:
                        tr.step(
                            "spawn",
                            offset=_offset,
                            chunk_count=len(_batch),
                            cmd=mask_command_for_debug(cmd),
                            use_scc=use_scc,
                        )
                    proc = subprocess.Popen(
                        cmd,
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.PIPE,
                        **subprocess_process_group_kwargs(),
                    )
                    err_chunks: list[bytes] = []

                    def _drain_err(_proc=proc, _err_chunks=err_chunks) -> None:
                        stream = _proc.stderr
                        if stream is None:
                            return
                        try:
                            total_e = 0
                            while True:
                                ch = stream.read(16384)
                                if not ch:
                                    break
                                if total_e < 65536:
                                    _err_chunks.append(ch)
                                    total_e += len(ch)
                        except (OSError, ValueError):
                            pass
                        finally:
                            try:
                                stream.close()
                            except (OSError, ValueError):
                                pass

                    t_err = threading.Thread(target=_drain_err, daemon=True)
                    t_err.start()
                    deadline = time.monotonic() + max(5.0, float(timeout_sec))
                    try:
                        while proc.poll() is None:
                            if cancel_event is not None and cancel_event.is_set():
                                terminate_process_tree(proc, timeout=2.0)
                                return -1, b""
                            if time.monotonic() >= deadline:
                                terminate_process_tree(proc, timeout=2.0)
                                return -1, b"timeout"
                            time.sleep(0.02)
                    finally:
                        terminate_process_tree(proc, timeout=2.0)
                        t_err.join(timeout=2.0)
                    return int(proc.returncode or 0), b"".join(err_chunks)

                use_scc = _get_exe_supports_scc(exe)
                rc, err_raw = _run_batch(use_scc=use_scc)
                if cancel_event is not None and cancel_event.is_set():
                    cancelled = True
                    break
                if rc != 0 and use_scc:
                    err_low = decode_cli_output(err_raw).lower()
                    if "-scc" in err_low or "incorrect command line" in err_low:
                        _set_exe_supports_scc(exe, False)
                        rc, err_raw = _run_batch(use_scc=False)
                if rc != 0:
                    tr.step("chunk_error", offset=offset, rc=rc)
                    continue

                chunk_bytes = 0
                chunk_ok = 0
                for entry in batch:
                    cand = os.path.join(tmp_dir, *entry.split("/"))
                    if os.path.islink(cand) or not os.path.isfile(cand):
                        continue
                    try:
                        cand_real = os.path.realpath(cand)
                        if os.path.commonpath([tmp_real, cand_real]) != tmp_real:
                            continue
                        fsize = os.path.getsize(cand_real)
                        if fsize <= 0 or fsize > max_entry_bytes or (total_read + fsize) > max_total_bytes:
                            continue
                        with open(cand_real, "rb") as fh:
                            data = fh.read(max_entry_bytes + 1)
                        if len(data) <= max_entry_bytes:
                            extracted[entry] = data
                            total_read += len(data)
                            chunk_bytes += len(data)
                            chunk_ok += 1
                    except (OSError, ValueError):
                        continue
                if tr.enabled:
                    chunk_ms = (time.perf_counter() - chunk_t0) * 1000.0
                    tr.step(
                        "chunk_done",
                        duration_ms=chunk_ms,
                        offset=offset,
                        rc=rc,
                        extracted=chunk_ok,
                        bytes=chunk_bytes,
                        speed=format_bytes_speed(chunk_bytes, chunk_ms),
                    )
        if tr.enabled:
            tr.set(
                status="cancel" if cancelled else "ok",
                extracted=len(extracted),
                bytes=total_read,
                speed=format_bytes_speed(total_read, tr.elapsed_ms()),
            )

    return extracted


def list_7z_entries(
    archive_path: str,
    *,
    seven_zip_path: str = "",
    timeout_sec: float = DEFAULT_7Z_TIMEOUT_SEC,
    cancel_event=None,
) -> list[str]:
    """Возвращает список безопасных относительных путей файлов внутри .7z архива через ``7z l -slt``."""
    if cancel_event is not None and cancel_event.is_set():
        return []
    if not archive_path or not os.path.isfile(prepare_windows_io_path(archive_path)):
        return []
    exe = find_7z_executable(seven_zip_path)
    if not exe:
        return []

    def _run_list(use_scc: bool) -> tuple[int, bytes, bytes]:
        cmd = [exe, "l", "-slt", "-ba"]
        if use_scc:
            cmd.append("-sccUTF-8")
        cmd.extend(["--", os.path.abspath(archive_path)])
        if cancel_event is None:
            proc = subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=max(1.0, float(timeout_sec)),
                creationflags=_subprocess_creationflags(),
            )
            return int(proc.returncode), proc.stdout, proc.stderr

        p = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            **subprocess_process_group_kwargs(),
        )
        out_chunks: list[bytes] = []
        err_chunks: list[bytes] = []

        def _drain(stream, bucket: list[bytes]) -> None:
            if stream is None:
                return
            try:
                while True:
                    chunk = stream.read(65536)
                    if not chunk:
                        break
                    bucket.append(chunk)
            except (OSError, ValueError):
                pass
            finally:
                try:
                    stream.close()
                except (OSError, ValueError):
                    pass

        t_out = threading.Thread(target=_drain, args=(p.stdout, out_chunks), daemon=True)
        t_err = threading.Thread(target=_drain, args=(p.stderr, err_chunks), daemon=True)
        t_out.start()
        t_err.start()
        deadline = time.monotonic() + max(1.0, float(timeout_sec))
        try:
            while p.poll() is None:
                if cancel_event.is_set() or time.monotonic() >= deadline:
                    terminate_process_tree(p, timeout=2.0)
                    return -1, b"", b""
                time.sleep(0.02)
        finally:
            terminate_process_tree(p, timeout=2.0)
            t_out.join(timeout=2.0)
            t_err.join(timeout=2.0)
        return int(p.returncode or 0), b"".join(out_chunks), b"".join(err_chunks)

    try:
        use_scc = _get_exe_supports_scc(exe)
        rc, out_raw, err_raw = _run_list(use_scc=use_scc)
        if cancel_event is not None and cancel_event.is_set():
            return []
        if rc != 0 and use_scc:
            err_low = decode_cli_output(err_raw).lower()
            if "-scc" in err_low or "incorrect command line" in err_low:
                _set_exe_supports_scc(exe, False)
                rc, out_raw, err_raw = _run_list(use_scc=False)
    except Exception as exc:
        logger.debug("Не удалось получить список файлов .7z (%s): %s", archive_path, exc)
        return []
    if rc != 0:
        return []
    text = decode_cli_output(out_raw)
    entries: list[str] = []
    cur_path = ""
    cur_is_dir = False
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            if cur_path and not cur_is_dir:
                try:
                    entries.append(_validate_7z_entry_name(cur_path))
                except ValueError:
                    pass
            cur_path = ""
            cur_is_dir = False
            continue
        if stripped.startswith("Path = "):
            cur_path = stripped[7:].strip()
        elif stripped.startswith("Attributes = "):
            attrs = stripped[13:].strip()
            cur_is_dir = "D" in attrs.split()[0] if attrs else False
        elif stripped.startswith("Folder = +"):
            cur_is_dir = True
    if cur_path and not cur_is_dir:
        try:
            entries.append(_validate_7z_entry_name(cur_path))
        except ValueError:
            pass
    return entries
