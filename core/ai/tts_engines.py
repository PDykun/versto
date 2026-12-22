"""TTS engine constants, data models, voice discovery, connection probing, and chunk synthesis.

Pure-Python headless module (zero PyQt6 imports) extracted from ``core/ai/tts.py``.
Engine-specific behavior is encapsulated in ``TtsEngineAdapter`` implementations in
``core.ai.tts_adapters`` and registered in ``TTS_REGISTRY``.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.ai.http import AiCancelledError, allow_local_endpoints
from core.ai.tts_adapters import (
    QWEN3_CUSTOMVOICE_SPEAKERS,
    TTS_REGISTRY,
    EdgeTtsAdapter,
    OllamaTtsAdapter,
    OpenAiCompatTtsAdapter,
    PiperTtsAdapter,
    SileroTtsAdapter,
    SystemTtsAdapter,
    TtsEngineAdapter,
    TtsSynthesisRequest,
    _extract_voice_names_from_json,
    _float_setting,
    _is_loopback_url,
    _is_setting_true,
)
from core.ai.tts_voices import VoiceProfile, load_voice_profile
from core.fs_utils import (
    decode_cli_output,
    safe_which,
    subprocess_process_group_kwargs,
    terminate_process_tree,
)
from core.logger import get_logger
from core.subprocess_utils import run_cancellable_process

logger = get_logger("ai_tts")


def _tts_hook(name: str, default: Any) -> Any:
    """Resolve a monkeypatchable symbol via ``core.ai.tts`` when loaded."""
    mod = sys.modules.get("core.ai.tts")
    return getattr(mod, name, default) if mod is not None else default


TTS_ENGINES: tuple[str, ...] = tuple(TTS_REGISTRY.keys())
OPENAI_COMPAT_TTS_ENGINES: tuple[str, ...] = tuple(
    eng_id for eng_id, adapter in TTS_REGISTRY.items() if adapter.is_openai_compat
)
DEFAULT_TTS_URLS: dict[str, str] = {eng_id: adapter.default_url for eng_id, adapter in TTS_REGISTRY.items()}
DEFAULT_TTS_MODELS: dict[str, str] = {eng_id: adapter.default_model for eng_id, adapter in TTS_REGISTRY.items()}
DEFAULT_TTS_VOICES: dict[str, str] = {eng_id: adapter.default_voice for eng_id, adapter in TTS_REGISTRY.items()}
DEFAULT_TTS_CHUNK_CHARS: dict[str, int] = {
    eng_id: adapter.default_chunk_chars for eng_id, adapter in TTS_REGISTRY.items()
}
_ENGINE_LABELS: dict[str, str] = {
    eng_id: adapter.label for eng_id, adapter in TTS_REGISTRY.items() if adapter.label
}

TTS_BITRATES = ("48k", "64k", "96k", "128k")
TTS_MODES = ("standard", "professional")


@dataclass(frozen=True)
class TtsEngineSpec:
    """Declarative capability and UI specification for a registered TTS engine."""

    engine_id: str
    label_key: str
    accent_style: str = "strip"  # "plus" | "combining" | "strip"
    needs_terminal_punct: bool = False
    default_chunk_chars: int = 900
    max_parallel_workers: int = 1
    default_parallel_workers: int = 1
    has_base_url: bool = False
    has_model_field: bool = False
    supports_voice_clone: bool = False
    requires_voice_clone: bool = False
    supports_instruct: bool = False
    supports_chatterbox_prosody: bool = False
    show_ollama_lang_note: bool = False
    uses_atempo_speed: bool = False
    is_local: bool = True


_FALLBACK_TTS_ENGINE_SPEC = TtsEngineSpec(engine_id="unknown", label_key="")

TTS_ENGINE_SPECS: dict[str, TtsEngineSpec] = {
    "kokoro": TtsEngineSpec(
        engine_id="kokoro",
        label_key="settings.opt_ai_tts_kokoro",
        accent_style="strip",
        needs_terminal_punct=False,
        default_chunk_chars=TTS_REGISTRY["kokoro"].default_chunk_chars,
        max_parallel_workers=4,
        default_parallel_workers=2,
        has_base_url=True,
        has_model_field=True,
    ),
    "qwen3_tts": TtsEngineSpec(
        engine_id="qwen3_tts",
        label_key="settings.opt_ai_tts_qwen3",
        accent_style="combining",
        needs_terminal_punct=False,
        default_chunk_chars=TTS_REGISTRY["qwen3_tts"].default_chunk_chars,
        max_parallel_workers=1,
        default_parallel_workers=1,
        has_base_url=True,
        has_model_field=True,
        supports_voice_clone=True,
        supports_instruct=True,
    ),
    "f5_tts": TtsEngineSpec(
        engine_id="f5_tts",
        label_key="settings.opt_ai_tts_f5",
        accent_style="plus",
        needs_terminal_punct=True,
        default_chunk_chars=TTS_REGISTRY["f5_tts"].default_chunk_chars,
        max_parallel_workers=1,
        default_parallel_workers=1,
        has_base_url=True,
        has_model_field=True,
        supports_voice_clone=True,
        requires_voice_clone=True,
    ),
    "chatterbox": TtsEngineSpec(
        engine_id="chatterbox",
        label_key="settings.opt_ai_tts_chatterbox",
        accent_style="strip",
        needs_terminal_punct=False,
        default_chunk_chars=TTS_REGISTRY["chatterbox"].default_chunk_chars,
        max_parallel_workers=1,
        default_parallel_workers=1,
        has_base_url=True,
        has_model_field=True,
        supports_voice_clone=True,
        supports_chatterbox_prosody=True,
    ),
    "xtts_v2": TtsEngineSpec(
        engine_id="xtts_v2",
        label_key="settings.opt_ai_tts_xtts_v2",
        accent_style="combining",
        needs_terminal_punct=True,
        default_chunk_chars=TTS_REGISTRY["xtts_v2"].default_chunk_chars,
        max_parallel_workers=1,
        default_parallel_workers=1,
        has_base_url=True,
        has_model_field=True,
        supports_voice_clone=True,
    ),
    "ollama_tts": TtsEngineSpec(
        engine_id="ollama_tts",
        label_key="settings.opt_ai_tts_ollama",
        accent_style="strip",
        needs_terminal_punct=False,
        default_chunk_chars=TTS_REGISTRY["ollama_tts"].default_chunk_chars,
        max_parallel_workers=1,
        default_parallel_workers=1,
        has_base_url=True,
        has_model_field=True,
        show_ollama_lang_note=True,
        uses_atempo_speed=True,
    ),
    "piper": TtsEngineSpec(
        engine_id="piper",
        label_key="settings.opt_ai_tts_piper",
        accent_style="strip",
        needs_terminal_punct=False,
        default_chunk_chars=TTS_REGISTRY["piper"].default_chunk_chars,
        max_parallel_workers=1,
        default_parallel_workers=1,
        has_base_url=False,
        has_model_field=True,
    ),
    "silero": TtsEngineSpec(
        engine_id="silero",
        label_key="settings.opt_ai_tts_silero",
        accent_style="plus",
        needs_terminal_punct=False,
        default_chunk_chars=TTS_REGISTRY["silero"].default_chunk_chars,
        max_parallel_workers=1,
        default_parallel_workers=1,
        has_base_url=True,
        has_model_field=False,
    ),
    "edge_tts": TtsEngineSpec(
        engine_id="edge_tts",
        label_key="settings.opt_ai_tts_edge",
        accent_style="strip",
        needs_terminal_punct=False,
        default_chunk_chars=TTS_REGISTRY["edge_tts"].default_chunk_chars,
        max_parallel_workers=4,
        default_parallel_workers=2,
        has_base_url=False,
        has_model_field=False,
        is_local=False,
    ),
    "system": TtsEngineSpec(
        engine_id="system",
        label_key="settings.opt_ai_tts_system",
        accent_style="strip",
        needs_terminal_punct=False,
        default_chunk_chars=TTS_REGISTRY["system"].default_chunk_chars,
        max_parallel_workers=1,
        default_parallel_workers=1,
        has_base_url=False,
        has_model_field=False,
    ),
}


def get_tts_engine_spec(engine_id: str) -> TtsEngineSpec:
    """Return the declarative ``TtsEngineSpec`` for ``engine_id`` (or safe defaults)."""
    key = str(engine_id or "").strip().lower()
    return TTS_ENGINE_SPECS.get(key, _FALLBACK_TTS_ENGINE_SPEC)


_EXTRA_BIN_DIRS = (
    "/opt/homebrew/bin",
    "/usr/local/bin",
    "/usr/bin",
)


class TtsError(RuntimeError):
    """Raised when TTS synthesis or M4B assembly fails."""


@dataclass(frozen=True)
class AudiobookChapter:
    """Single synthesized chapter with millisecond boundaries."""

    index: int
    title: str
    start_ms: int
    end_ms: int


@dataclass(frozen=True)
class AudiobookProgress:
    """Detailed progress snapshot for audiobook synthesis and M4B muxing."""

    stage: str  # "synthesizing" | "cached" | "muxing" | "done"
    chapter_index: int
    chapters_total: int
    chapter_title: str
    chunk_index: int
    chapter_chunks: int
    chunks_done: int
    chunks_total: int
    percent: float
    elapsed_sec: float
    eta_sec: float | None = None


@dataclass(frozen=True)
class AudiobookResult:
    """Result summary of an M4B audiobook export."""

    output_path: Path
    engine: str
    chapters: list[AudiobookChapter]
    total_duration_ms: int
    has_cover: bool
    used_cover_studio: bool = False
    resumed_chapters: int = 0


def _find_binary(name: str) -> str:
    found = safe_which(name)
    if found:
        return found
    if os.name != "nt":
        for d in _EXTRA_BIN_DIRS:
            cand = os.path.join(d, name)
            if os.path.isfile(cand) and os.access(cand, os.X_OK):
                return cand
    return ""


def find_ffmpeg_binary() -> str:
    """Locate the ``ffmpeg`` binary on PATH or standard macOS/Linux locations."""
    return _find_binary("ffmpeg")


def find_ffprobe_binary() -> str:
    """Locate the ``ffprobe`` binary on PATH or standard macOS/Linux locations."""
    return _find_binary("ffprobe")


def _allow_local(app_settings: Mapping[str, Any] | None) -> bool:
    return allow_local_endpoints(app_settings)


def fetch_tts_voices(
    app_settings: Mapping[str, Any] | None = None,
    *,
    engine: str = "",
    base_url: str = "",
) -> tuple[list[str], str]:
    """Query available voices from the configured TTS backend."""
    cfg = dict(app_settings or {})
    eng = (engine or str(cfg.get("ai_tts_engine") or "kokoro")).strip().lower()
    adapter = TTS_REGISTRY.get(eng)
    if adapter is None:
        return [], f"Unknown TTS engine: {eng}"
    return adapter.fetch_voices(cfg, base_url=base_url)


def test_tts_connection(app_settings: Mapping[str, Any] | None = None) -> tuple[bool, str]:
    """Verify configured TTS engine and ``ffmpeg`` availability."""
    cfg = dict(app_settings or {})
    engine = str(cfg.get("ai_tts_engine") or "kokoro").strip().lower()
    adapter = TTS_REGISTRY.get(engine)
    if adapter is None:
        return False, f"Unknown TTS engine: {engine}"

    ffmpeg_bin = _tts_hook("find_ffmpeg_binary", find_ffmpeg_binary)()
    ffmpeg_note = f"ffmpeg: {ffmpeg_bin}" if ffmpeg_bin else "ffmpeg: NOT FOUND (install ffmpeg for .m4b export)"
    return adapter.test_connection(cfg, ffmpeg_bin=ffmpeg_bin, ffmpeg_note=ffmpeg_note)


def _run_subprocess_cancellable(
    cmd: list[str],
    *,
    stdin_bytes: bytes | None = None,
    cancel_event: threading.Event | None = None,
    timeout: float = 300.0,
    env: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[bytes]:
    try:
        return run_cancellable_process(
            cmd,
            stdin_bytes=stdin_bytes,
            env=env,
            cancel_event=cancel_event,
            cancel_exc=AiCancelledError,
            cancel_message="TTS operation cancelled",
            timeout=float(timeout),
            poll_interval=0.15,
            decode_output=False,
            terminate_timeout=3.0,
            popen_fn=subprocess.Popen,
            terminate_fn=terminate_process_tree,
        )
    except subprocess.TimeoutExpired as exc:
        raise TtsError(f"Subprocess timed out after {int(timeout)}s: {cmd[0]}") from exc


class PiperSession:
    """Persistent ``piper --json-input`` worker process reused across chunks of a chapter/book."""

    def __init__(
        self,
        model_path: str | Path,
        *,
        speed: float = 1.0,
        piper_bin: str = "",
        timeout: float = 180.0,
    ) -> None:
        self._piper_bin = piper_bin or _find_binary("piper")
        if not self._piper_bin:
            raise TtsError("piper binary not found in PATH")
        raw_model = str(model_path or "").strip()
        if not raw_model or not os.path.isfile(raw_model):
            raise TtsError(f"Piper .onnx model file not found: {raw_model!r}")
        resolved_model = str(Path(raw_model).resolve())
        if resolved_model.startswith("-"):
            raise TtsError(f"Unsafe Piper model path rejected: {resolved_model!r}")
        self._resolved_model = resolved_model
        self._speed = max(0.5, min(2.0, float(speed or 1.0)))
        self._timeout = max(5.0, float(timeout))
        self._proc: subprocess.Popen[bytes] | None = None
        self._stdout_queue: queue.Queue[str | None] = queue.Queue()
        self._stderr_chunks: deque[bytes] = deque(maxlen=64)
        self._out_thread: threading.Thread | None = None
        self._err_thread: threading.Thread | None = None

    @property
    def speed(self) -> float:
        return self._speed

    def _start(self) -> None:
        self.close()
        cmd = [self._piper_bin, "--model", self._resolved_model, "--json-input"]
        if abs(self._speed - 1.0) > 0.02:
            cmd.extend(["--length_scale", f"{1.0 / self._speed:.2f}"])
        self._stdout_queue = queue.Queue()
        self._stderr_chunks = deque(maxlen=64)
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            **subprocess_process_group_kwargs(),
        )
        self._proc = proc

        def _read_stdout() -> None:
            stream = proc.stdout
            if stream is None:
                self._stdout_queue.put(None)
                return
            try:
                for raw_line in iter(stream.readline, b""):
                    self._stdout_queue.put(decode_cli_output(raw_line).strip())
            except OSError:
                pass
            finally:
                self._stdout_queue.put(None)

        def _read_stderr() -> None:
            stream = proc.stderr
            if stream is None:
                return
            try:
                while True:
                    chunk = stream.read(65536)
                    if not chunk:
                        break
                    self._stderr_chunks.append(chunk)
            except OSError:
                pass

        self._out_thread = threading.Thread(target=_read_stdout, daemon=True)
        self._err_thread = threading.Thread(target=_read_stderr, daemon=True)
        self._out_thread.start()
        self._err_thread.start()

    def synthesize(
        self,
        text: str,
        out_path: Path,
        *,
        speed: float | None = None,
        cancel_event: threading.Event | None = None,
    ) -> Path:
        payload: dict[str, Any] = {
            "text": text,
            "output_file": str(out_path),
        }
        if speed is not None:
            eff_speed = max(0.5, min(2.0, float(speed)))
            if abs(eff_speed - self._speed) > 0.02:
                payload["length_scale"] = round(1.0 / eff_speed, 2)
        line_bytes = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")

        last_err: TtsError | None = None
        for attempt in range(2):
            if cancel_event is not None and cancel_event.is_set():
                self.close()
                raise AiCancelledError("TTS operation cancelled")
            if self._proc is None or self._proc.poll() is not None:
                self._start()
            proc = self._proc
            assert proc is not None
            if proc.stdin is None:
                self.close()
                raise TtsError("Piper session stdin is unavailable")

            try:
                proc.stdin.write(line_bytes)
                proc.stdin.flush()
            except (BrokenPipeError, OSError) as exc:
                err_txt = decode_cli_output(b"".join(self._stderr_chunks)).strip()
                self.close()
                last_err = TtsError(f"Piper session write failed: {err_txt or exc}")
                if attempt == 0:
                    logger.warning("Piper session write failed (%s); restarting session once", err_txt or exc)
                    continue
                raise last_err from exc

            deadline = time.monotonic() + self._timeout
            restarted = False
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    self.close()
                    raise AiCancelledError("TTS operation cancelled")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self.close()
                    raise TtsError(f"Piper session timed out after {int(self._timeout)}s")
                try:
                    item = self._stdout_queue.get(timeout=min(0.15, remaining))
                except queue.Empty:
                    if proc.poll() is not None:
                        if out_path.is_file():
                            self.close()
                            return out_path
                        err_txt = decode_cli_output(b"".join(self._stderr_chunks)).strip()
                        rc = proc.returncode
                        self.close()
                        last_err = TtsError(f"Piper session exited unexpectedly (exit {rc}): {err_txt}")
                        if attempt == 0:
                            logger.warning(
                                "Piper session exited unexpectedly (exit %s); restarting session once", rc
                            )
                            restarted = True
                            break
                        raise last_err from None
                    continue
                if item is None:
                    if out_path.is_file():
                        self.close()
                        return out_path
                    err_txt = decode_cli_output(b"".join(self._stderr_chunks)).strip()
                    rc = proc.poll()
                    self.close()
                    last_err = TtsError(f"Piper session closed before producing audio (exit {rc}): {err_txt}")
                    if attempt == 0:
                        logger.warning(
                            "Piper session closed before producing audio (exit %s); restarting session once", rc
                        )
                        restarted = True
                        break
                    raise last_err
                if out_path.is_file():
                    return out_path
            if restarted:
                continue
        raise last_err or TtsError("Piper session failed")

    def close(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        if proc.stdin is not None:
            try:
                proc.stdin.close()
            except OSError:
                pass
        terminate_process_tree(proc, timeout=2.0)
        for th in (self._out_thread, self._err_thread):
            if th is not None:
                th.join(timeout=1.0)
        self._out_thread = None
        self._err_thread = None
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass

    def __enter__(self) -> PiperSession:
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.close()


def _validate_cli_voice_name(voice: str) -> str:
    """Validate a voice name before passing it as a CLI flag argument."""
    clean = str(voice or "").strip()
    if not clean:
        return ""
    if clean.startswith("-") or any(ch in clean for ch in ("\x00", "\r", "\n")):
        raise TtsError(f"Unsafe TTS voice name rejected: {clean!r}")
    return clean


def synthesize_text_chunk(
    text: str,
    out_dir: Path,
    chunk_stem: str,
    *,
    engine: str = "kokoro",
    app_settings: Mapping[str, Any] | None = None,
    voice: str = "",
    model: str = "",
    speed: float = 1.0,
    lang: str = "ru",
    voice_profile: VoiceProfile | None = None,
    voices_dir: str | Path | None = None,
    instruct: str = "",
    exaggeration: float | None = None,
    cfg_weight: float | None = None,
    use_ruaccent: bool | None = None,
    cancel_event: threading.Event | None = None,
    piper_session: PiperSession | None = None,
) -> Path:
    """Synthesize a single text chunk to an audio file (WAV/MP3/AIFF) in ``out_dir``."""
    if cancel_event is not None and cancel_event.is_set():
        raise AiCancelledError("TTS synthesis cancelled")
    cfg = dict(app_settings or {})
    eng = (engine or cfg.get("ai_tts_engine") or "kokoro").strip().lower()
    adapter = TTS_REGISTRY.get(eng)
    if adapter is None:
        raise TtsError(f"Unsupported TTS engine: {eng}")
    eff_voice = (voice or str(cfg.get("ai_tts_voice") or "") or DEFAULT_TTS_VOICES.get(eng, "")).strip()
    eff_model = (model or str(cfg.get("ai_tts_model") or "") or DEFAULT_TTS_MODELS.get(eng, "")).strip()
    eff_speed = max(0.5, min(2.0, float(speed or 1.0)))

    eff_profile = voice_profile
    if eff_profile is None and voices_dir:
        prof_slug = str(cfg.get("ai_tts_voice_profile") or "").strip()
        if prof_slug:
            eff_profile = load_voice_profile(voices_dir, prof_slug)

    eff_instruct = (instruct or str(cfg.get("ai_tts_instruct") or "")).strip()
    eff_exag = (
        max(0.0, min(1.5, float(exaggeration)))
        if exaggeration is not None
        else _float_setting(cfg, "ai_tts_exaggeration", 0.5, 0.0, 1.5)
    )
    eff_cfg_w = (
        max(0.0, min(1.0, float(cfg_weight)))
        if cfg_weight is not None
        else _float_setting(cfg, "ai_tts_cfg_weight", 0.5, 0.0, 1.0)
    )

    req = TtsSynthesisRequest(
        text=text,
        out_dir=out_dir,
        chunk_stem=chunk_stem,
        cfg=cfg,
        voice=voice,
        eff_voice=eff_voice,
        eff_model=eff_model,
        eff_speed=eff_speed,
        lang=lang,
        eff_profile=eff_profile,
        eff_instruct=eff_instruct,
        eff_exag=eff_exag,
        eff_cfg_w=eff_cfg_w,
        use_ruaccent=use_ruaccent,
        cancel_event=cancel_event,
        piper_session=piper_session,
    )
    return adapter.synthesize_chunk(req)


__all__ = [
    "DEFAULT_TTS_CHUNK_CHARS",
    "DEFAULT_TTS_MODELS",
    "DEFAULT_TTS_URLS",
    "DEFAULT_TTS_VOICES",
    "OPENAI_COMPAT_TTS_ENGINES",
    "QWEN3_CUSTOMVOICE_SPEAKERS",
    "TTS_BITRATES",
    "TTS_ENGINES",
    "TTS_ENGINE_SPECS",
    "TTS_MODES",
    "TTS_REGISTRY",
    "AudiobookChapter",
    "AudiobookProgress",
    "AudiobookResult",
    "EdgeTtsAdapter",
    "OllamaTtsAdapter",
    "OpenAiCompatTtsAdapter",
    "PiperSession",
    "PiperTtsAdapter",
    "SileroTtsAdapter",
    "SystemTtsAdapter",
    "TtsEngineAdapter",
    "TtsEngineSpec",
    "TtsError",
    "TtsSynthesisRequest",
    "_ENGINE_LABELS",
    "_allow_local",
    "_extract_voice_names_from_json",
    "_find_binary",
    "_float_setting",
    "_is_loopback_url",
    "_is_setting_true",
    "_run_subprocess_cancellable",
    "_tts_hook",
    "_validate_cli_voice_name",
    "fetch_tts_voices",
    "find_ffmpeg_binary",
    "find_ffprobe_binary",
    "get_tts_engine_spec",
    "synthesize_text_chunk",
    "test_tts_connection",
]
