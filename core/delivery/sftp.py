"""Драйвер доставки книг по SFTP через системный OpenSSH (пакетный режим sftp -b -)."""

from __future__ import annotations

import os
import subprocess
import threading
import time

from core.delivery.common import (
    _SAFE_HOST_RE,
    _SAFE_USER_RE,
    _clean_remote_segments,
    _nd_attr,
)
from core.device_sync import EBOOK_SYNC_EXTENSIONS, collect_sync_book_files
from core.fb2_processor import ConversionCancelledError
from core.fs_utils import decode_cli_output, safe_which, subprocess_process_group_kwargs, terminate_process_tree


def _validate_sftp_host(host: str) -> str:
    clean = str(host or "").strip()
    if not clean or clean.startswith("-") or not _SAFE_HOST_RE.fullmatch(clean):
        raise ValueError(f"Некорректный SFTP-хост: {host!r}")
    return clean


def _validate_sftp_user(username: str) -> str:
    clean = str(username or "").strip()
    if not clean:
        return ""
    if clean.startswith("-") or not _SAFE_USER_RE.fullmatch(clean):
        raise ValueError(f"Некорректное имя пользователя SFTP: {username!r}")
    return clean


def _quote_sftp_arg(val: str) -> str:
    s = str(val)
    if any(ch in s for ch in ("\r", "\n", "\x00")):
        raise ValueError("Недопустимые управляющие символы в аргументе SFTP.")
    escaped = s.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _build_sftp_batch_script(local_files: list[str], remote_dir: str) -> str:
    lines: list[str] = []
    raw_remote_str = str(remote_dir or "")
    if any(ch in raw_remote_str for ch in ("\r", "\n", "\x00")):
        raise ValueError("Недопустимые управляющие символы в пути удалённого каталога SFTP.")
    raw_dir = raw_remote_str.replace("\\", "/").strip()
    if raw_dir:
        is_abs = raw_dir.startswith("/")
        segs = _clean_remote_segments(raw_dir)
        cur = ""
        for seg in segs:
            cur = f"{cur}/{seg}" if (cur or is_abs) else seg
            lines.append(f"-mkdir {_quote_sftp_arg(cur)}")
        if cur:
            lines.append(f"cd {_quote_sftp_arg(cur)}")
    for fp in local_files:
        fname = os.path.basename(fp)
        lines.append(f"put {_quote_sftp_arg(os.path.abspath(fp))} {_quote_sftp_arg(fname)}")
    script = "\n".join(lines) + "\n"
    if len(script.splitlines()) != len(lines):
        raise ValueError("Обнаружен непредвиденный перенос строки в пакетном скрипте SFTP.")
    return script


def sync_books_to_sftp(
    source_dir: str,
    host: str,
    *,
    port: int = 22,
    username: str = "",
    password: str = "",
    key_path: str = "",
    remote_dir: str = "",
    dry_run: bool = False,
    explicit_files: list[str] | None = None,
    progress_callback=None,
    cancel_event=None,
    timeout: int = 60,
) -> dict:
    """Отправляет книги на SFTP-сервер через встроенный в ОС OpenSSH ``sftp -b -``."""
    clean_host = _validate_sftp_host(host)
    clean_user = _validate_sftp_user(username)
    port_num = int(port or 22)
    if not (1 <= port_num <= 65535):
        raise ValueError(f"Некорректный порт SFTP: {port}")

    files = collect_sync_book_files(source_dir, explicit_files=explicit_files, extensions=EBOOK_SYNC_EXTENSIONS)
    if not files:
        return {"copied": [], "skipped": [], "dry_run": bool(dry_run), "no_books": True}

    copied: list[str] = []
    skipped: list[str] = []
    total = len(files)

    if dry_run:
        for idx, fp in enumerate(files, start=1):
            fname = os.path.basename(fp)
            copied.append(fname)
            if progress_callback is not None:
                progress_callback(idx, total, fname)
        return {"copied": copied, "skipped": skipped, "dry_run": True, "no_books": False}

    sftp_bin = _nd_attr("safe_which", safe_which)("sftp")
    if not sftp_bin:
        raise RuntimeError("Системный клиент OpenSSH (sftp) не найден в PATH.")

    if cancel_event is not None and cancel_event.is_set():
        raise ConversionCancelledError("Отправка по SFTP отменена.")

    target_spec = f"{clean_user}@{clean_host}" if clean_user else clean_host
    cmd = [
        sftp_bin,
        "-P", str(port_num),
        "-b", "-",
        "-o", f"ConnectTimeout={min(20, max(5, int(timeout)))}",
        "-o", "StrictHostKeyChecking=accept-new",
        "-o", "BatchMode=yes",
    ]
    if key_path and os.path.isfile(key_path):
        cmd.extend(["-i", os.path.abspath(key_path)])
    cmd.append(target_spec)

    batch_script = _build_sftp_batch_script(files, remote_dir)
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        **subprocess_process_group_kwargs(),
    )

    out_chunks: list[bytes] = []
    err_chunks: list[bytes] = []
    start_ts = time.monotonic()
    last_activity = [start_ts]

    def _drain_stream(stream, sink: list[bytes]) -> None:
        if stream is None:
            return
        try:
            while True:
                chunk = stream.read(65536)
                if not chunk:
                    break
                sink.append(chunk)
                last_activity[0] = time.monotonic()
        except Exception:
            pass
        finally:
            try:
                stream.close()
            except Exception:
                pass

    def _feed_stdin(stream, payload: bytes) -> None:
        if stream is None:
            return
        try:
            try:
                stream.write(payload)
            except TypeError:
                stream.write(payload.decode("utf-8"))
            stream.flush()
        except (BrokenPipeError, OSError):
            pass
        finally:
            try:
                stream.close()
            except Exception:
                pass

    def _stop_proc() -> None:
        _nd_attr("terminate_process_tree", terminate_process_tree)(proc, timeout=2.0)

    t_out = threading.Thread(target=_drain_stream, args=(proc.stdout, out_chunks), daemon=True)
    t_err = threading.Thread(target=_drain_stream, args=(proc.stderr, err_chunks), daemon=True)
    t_in = threading.Thread(target=_feed_stdin, args=(proc.stdin, batch_script.encode("utf-8")), daemon=True)
    t_out.start()
    t_err.start()
    t_in.start()

    idle_timeout = max(10, int(timeout))
    hard_deadline = start_ts + max(idle_timeout, 30 * len(files))
    try:
        while proc.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                _stop_proc()
                raise ConversionCancelledError("Отправка по SFTP отменена.")
            now = time.monotonic()
            if (now - last_activity[0]) > idle_timeout or now > hard_deadline:
                _stop_proc()
                raise TimeoutError(f"Превышен таймаут SFTP-подключения ({timeout} с).")
            time.sleep(0.05)
    finally:
        _stop_proc()
        t_in.join(timeout=2.0)
        t_out.join(timeout=2.0)
        t_err.join(timeout=2.0)
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass

    stdout_txt = decode_cli_output(b"".join(out_chunks))
    stderr_txt = decode_cli_output(b"".join(err_chunks))
    if proc.returncode != 0:
        err_msg = (stderr_txt or stdout_txt).strip() or f"sftp exit code {proc.returncode}"
        raise RuntimeError(f"Ошибка SFTP ({target_spec}): {err_msg}")

    for idx, fp in enumerate(files, start=1):
        fname = os.path.basename(fp)
        copied.append(fname)
        if progress_callback is not None:
            progress_callback(idx, total, fname)

    return {"copied": copied, "skipped": skipped, "dry_run": False, "no_books": False}


# =============================================================================
# 3. KOReader Wireless Push (Calibre Wireless Device protocol + HTTP Push)
# =============================================================================

