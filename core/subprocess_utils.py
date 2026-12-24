"""Единый потокобезопасный запуск отменяемых внешних процессов.

Консолидирует логику:
- изоляции группы процессов (``subprocess_process_group_kwargs``) и гарантированного
  завершения всего дерева процессов (``terminate_process_tree``) при отмене/таймауте;
- параллельного слива ``stdout``/``stderr`` и записи ``stdin`` в фоновых потоках
  без риска pipe-deadlock;
- корректного декодирования вывода CLI (UTF-8 / CP866 / CP1251) через ``decode_cli_output``.
"""

from __future__ import annotations

import os
import subprocess
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from core.fs_utils import (
    decode_cli_output,
    subprocess_process_group_kwargs,
    terminate_process_tree,
)
from core.logger import get_logger

logger = get_logger("subprocess_utils")

_DRAIN_CHUNK_BYTES = 65536


def run_cancellable_process(
    cmd: Sequence[str],
    *,
    cwd: str | os.PathLike[str] | None = None,
    stdin_bytes: bytes | None = None,
    env: Mapping[str, str] | None = None,
    cancel_event: threading.Event | None = None,
    cancel_exc: type[BaseException] = RuntimeError,
    cancel_message: str = "Process cancelled",
    timeout: float | None = None,
    idle_timeout: float | None = None,
    on_output_line: Callable[[str], None] | None = None,
    on_poll: Callable[[], None] | None = None,
    poll_interval: float = 0.05,
    decode_output: bool = True,
    terminate_timeout: float = 2.0,
    popen_fn: Callable[..., subprocess.Popen] | None = None,
    terminate_fn: Callable[..., Any] | None = None,
) -> subprocess.CompletedProcess:
    """Запускает внешний процесс через Popen с отменой, таймаутами и защитой от pipe-deadlock."""
    if cancel_event is not None and cancel_event.is_set():
        raise cancel_exc(cancel_message)

    popen = popen_fn or subprocess.Popen
    terminate = terminate_fn or terminate_process_tree

    popen_kwargs: dict[str, Any] = {
        "stdin": subprocess.PIPE if stdin_bytes is not None else subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
    }
    if cwd is not None:
        popen_kwargs["cwd"] = cwd
    if env is not None:
        popen_kwargs["env"] = dict(env)
    popen_kwargs.update(subprocess_process_group_kwargs())

    proc = popen(list(cmd), **popen_kwargs)

    out_chunks: list[bytes] = []
    err_chunks: list[bytes] = []
    start_ts = time.monotonic()
    last_activity = [start_ts]

    def _to_bytes(chunk: bytes | str) -> bytes:
        return chunk.encode("utf-8") if isinstance(chunk, str) else bytes(chunk)

    def _drain(stream: Any, sink: list[bytes]) -> None:
        if stream is None:
            return
        try:
            if on_output_line is not None:
                while True:
                    raw_line = stream.readline()
                    if not raw_line:
                        break
                    raw_b = _to_bytes(raw_line)
                    sink.append(raw_b)
                    last_activity[0] = time.monotonic()
                    try:
                        on_output_line(decode_cli_output(raw_b).rstrip("\r\n"))
                    except Exception as exc:
                        logger.debug("Subprocess on_output_line callback failed: %s", exc)
            else:
                while True:
                    chunk = stream.read(_DRAIN_CHUNK_BYTES)
                    if not chunk:
                        break
                    sink.append(_to_bytes(chunk))
                    last_activity[0] = time.monotonic()
        except (OSError, ValueError) as exc:
            logger.debug("Subprocess pipe drain stopped: %s", exc)
        finally:
            try:
                stream.close()
            except (OSError, ValueError):
                pass

    def _feed_stdin(stream: Any, payload: bytes) -> None:
        if stream is None:
            return
        try:
            try:
                stream.write(payload)
            except TypeError:
                stream.write(payload.decode("utf-8"))
            stream.flush()
        except (BrokenPipeError, OSError, ValueError):
            pass
        finally:
            try:
                stream.close()
            except (OSError, ValueError):
                pass

    proc_stdin = getattr(proc, "stdin", None)
    proc_stdout = getattr(proc, "stdout", None)
    proc_stderr = getattr(proc, "stderr", None)

    t_out = threading.Thread(target=_drain, args=(proc_stdout, out_chunks), daemon=True)
    t_err = threading.Thread(target=_drain, args=(proc_stderr, err_chunks), daemon=True)
    t_in: threading.Thread | None = None
    t_out.start()
    t_err.start()
    if stdin_bytes is not None and proc_stdin is not None:
        t_in = threading.Thread(target=_feed_stdin, args=(proc_stdin, stdin_bytes), daemon=True)
        t_in.start()

    hard_deadline: float | None = None
    if timeout is not None:
        timeout_val = float(timeout)
        if timeout_val > 0:
            hard_deadline = start_ts + timeout_val

    eff_idle: float | None = None
    if idle_timeout is not None:
        idle_val = float(idle_timeout)
        if idle_val > 0:
            eff_idle = idle_val

    step = max(0.01, float(poll_interval))

    def _format_outputs() -> tuple[Any, Any]:
        raw_out = b"".join(out_chunks)
        raw_err = b"".join(err_chunks)
        if decode_output:
            return decode_cli_output(raw_out), decode_cli_output(raw_err)
        return raw_out, raw_err

    try:
        while proc.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                terminate(proc, timeout=terminate_timeout)
                raise cancel_exc(cancel_message)

            if on_poll is not None:
                on_poll()

            now = time.monotonic()
            if eff_idle is not None and (now - last_activity[0]) > eff_idle:
                terminate(proc, timeout=terminate_timeout)
                t_out.join(timeout=1.0)
                t_err.join(timeout=1.0)
                out_val, err_val = _format_outputs()
                raise subprocess.TimeoutExpired(list(cmd), eff_idle, output=out_val, stderr=err_val)

            if hard_deadline is not None and now >= hard_deadline:
                terminate(proc, timeout=terminate_timeout)
                t_out.join(timeout=1.0)
                t_err.join(timeout=1.0)
                out_val, err_val = _format_outputs()
                raise subprocess.TimeoutExpired(list(cmd), timeout or 0, output=out_val, stderr=err_val)

            wait_for = step
            if hard_deadline is not None:
                wait_for = min(wait_for, max(0.005, hard_deadline - now))
            if cancel_event is not None:
                cancel_event.wait(wait_for)
            else:
                time.sleep(wait_for)
    finally:
        terminate(proc, timeout=terminate_timeout)
        if t_in is not None:
            t_in.join(timeout=2.0)
        t_out.join(timeout=2.0)
        t_err.join(timeout=2.0)
        for stream in (
            getattr(proc, "stdin", None),
            getattr(proc, "stdout", None),
            getattr(proc, "stderr", None),
        ):
            if stream is not None:
                try:
                    stream.close()
                except (OSError, ValueError):
                    pass

    if cancel_event is not None and cancel_event.is_set():
        raise cancel_exc(cancel_message)

    out_val, err_val = _format_outputs()
    return subprocess.CompletedProcess(list(cmd), proc.returncode if proc.returncode is not None else 0, out_val, err_val)


__all__ = ["run_cancellable_process"]
