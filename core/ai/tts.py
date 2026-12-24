"""Local TTS -> M4B audiobook exporter for Versto (Module 10).

Pure-Python headless facade & audiobook orchestrator (zero PyQt6 imports)
delegating to focused submodules:

- ``core.ai.tts_text`` — Russian text normalization, RUAccent helpers, sentence chunking, chapter selection.
- ``core.ai.tts_engines`` — engine constants, data models, voice discovery, connection probing, chunk synthesis.
- ``core.ai.tts_audio`` — silence WAVs, duration probing, FFMETADATA1, ffmpeg post-processing, cover & resume cache, M4B muxing.
"""

from __future__ import annotations

import concurrent.futures
import contextlib
import dataclasses
import functools
import shutil
import tempfile
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from core.ai.client import fetch_ollama_model_info, fetch_ollama_models  # noqa: F401
from core.ai.http import AiCancelledError, ai_http_bytes  # noqa: F401
from core.ai.tts_audio import (
    _build_atempo_filter,  # noqa: F401
    _escape_concat_path,  # noqa: F401
    _escape_ffmetadata_val,  # noqa: F401
    _merge_chapter_wav,
    _mux_audiobook_m4b,
    _postprocess_chunk_audio,
    _prepare_audiobook_scripts_and_cache,
    _resolve_audiobook_cover,
    build_ffmetadata,
    make_silence_wav,
    measure_audio_duration_ms,
    prune_tts_resume_cache,
)
from core.ai.tts_engines import (
    _ENGINE_LABELS,  # noqa: F401
    DEFAULT_TTS_CHUNK_CHARS,
    DEFAULT_TTS_MODELS,
    DEFAULT_TTS_URLS,
    DEFAULT_TTS_VOICES,
    OPENAI_COMPAT_TTS_ENGINES,
    QWEN3_CUSTOMVOICE_SPEAKERS,  # noqa: F401
    TTS_BITRATES,
    TTS_ENGINE_SPECS,
    TTS_ENGINES,
    TTS_MODES,
    AudiobookChapter,
    AudiobookProgress,
    AudiobookResult,
    PiperSession,
    TtsEngineSpec,
    TtsError,
    _allow_local,  # noqa: F401
    _extract_voice_names_from_json,  # noqa: F401
    _find_binary,  # noqa: F401
    _float_setting,  # noqa: F401
    _is_loopback_url,  # noqa: F401
    _is_setting_true,
    _run_subprocess_cancellable,  # noqa: F401
    fetch_tts_voices,
    find_ffmpeg_binary,
    find_ffprobe_binary,
    get_tts_engine_spec,
    synthesize_text_chunk,
    test_tts_connection,
)
from core.ai.tts_text import (
    _get_ruaccent_instance,
    convert_plus_accents_to_combining,
    normalize_russian_text_for_tts,
    parse_chapter_selection,
    release_ruaccent_instance,
    schedule_ruaccent_release,
    split_text_for_tts,
)
from core.ai.tts_voices import VoiceProfile, load_voice_profile
from core.ai.xray import ChapterChunk, extract_fb2_chapters
from core.fb2_processor import parse_metadata
from core.fs_utils import atomic_replace
from core.logger import get_logger

logger = get_logger("ai_tts")

__all__ = [
    "AudiobookChapter",
    "AudiobookProgress",
    "AudiobookResult",
    "DEFAULT_TTS_CHUNK_CHARS",
    "DEFAULT_TTS_MODELS",
    "DEFAULT_TTS_URLS",
    "DEFAULT_TTS_VOICES",
    "OPENAI_COMPAT_TTS_ENGINES",
    "TTS_BITRATES",
    "TTS_ENGINES",
    "TTS_ENGINE_SPECS",
    "TTS_MODES",
    "TtsEngineSpec",
    "TtsError",
    "build_ffmetadata",
    "convert_plus_accents_to_combining",
    "export_book_to_m4b",
    "fetch_tts_voices",
    "find_ffmpeg_binary",
    "find_ffprobe_binary",
    "get_tts_engine_spec",
    "make_silence_wav",
    "measure_audio_duration_ms",
    "normalize_russian_text_for_tts",
    "parse_chapter_selection",
    "prune_tts_resume_cache",
    "release_ruaccent_instance",
    "schedule_ruaccent_release",
    "split_text_for_tts",
    "synthesize_text_chunk",
    "test_tts_connection",
]


def _with_ruaccent_idle_release(fn: Callable[..., AudiobookResult]) -> Callable[..., AudiobookResult]:
    @functools.wraps(fn)
    def _wrapped(*args: Any, **kwargs: Any) -> AudiobookResult:
        try:
            return fn(*args, **kwargs)
        finally:
            schedule_ruaccent_release(120.0)

    return _wrapped


@dataclasses.dataclass
class _TtsExportConfig:
    ffmpeg_bin: str
    ffprobe_bin: str | None
    cfg: dict[str, Any]
    eff_engine: str
    eff_mode: str
    eff_bitrate: str
    eff_speed: float
    eff_norm_ru: bool
    eff_ruaccent: bool
    eff_loudnorm: bool
    eff_resume: bool
    eng_spec: TtsEngineSpec
    eff_max_chars: int
    eff_profile: VoiceProfile | None
    eff_workers: int
    voice: str
    model: str
    voices_dir: str | Path | None
    instruct: str
    base_instruct: str
    exaggeration: float | None
    cfg_weight: float | None
    paragraph_pause_ms: int
    eff_role_voices: dict[str, str]
    eff_role_profiles: dict[str, str]
    cache_path: str | Path | None


class _TtsProgressTracker:
    """Tracks chunk-level synthesis progress and ETA for AudiobookProgress callbacks."""

    def __init__(
        self,
        *,
        total_ch: int,
        eff_mode: str,
        callback: Callable[[AudiobookProgress], None] | None,
    ) -> None:
        self.total_ch = total_ch
        self.eff_mode = eff_mode
        self.callback = callback
        self.started_at = time.monotonic()
        self.done_chunks = 0
        self.done_synth_chars = 0
        self.synth_time_sec = 0.0
        self.total_chunks = 0
        self.total_synth_chars = 0

    def set_workload(self, *, total_chunks: int, total_synth_chars: int) -> None:
        self.total_chunks = total_chunks
        self.total_synth_chars = total_synth_chars

    def record_chunk(self, *, elapsed_s: float, orig_len: int) -> None:
        self.synth_time_sec += elapsed_s
        self.done_chunks += 1
        self.done_synth_chars += orig_len

    def emit(self, stage: str, ch_idx: int, ch_title: str, chunk_idx: int, ch_chunks: int) -> None:
        if self.callback is None:
            return
        elapsed = max(0.0, time.monotonic() - self.started_at)
        if stage == "analyzing":
            pct = min(15.0, max(1.0, (ch_idx / max(1, self.total_ch)) * 15.0))
            eta: float | None = None
        elif stage == "muxing":
            pct = 97.0
            eta = None
        elif stage == "done":
            pct = 100.0
            eta = 0.0
        else:
            base_pct = 15.0 if self.eff_mode == "professional" else 0.0
            span_pct = 96.0 - base_pct
            ratio = (self.done_chunks / self.total_chunks) if self.total_chunks > 0 else (ch_idx / max(1, self.total_ch))
            pct = min(96.0, max(base_pct, base_pct + ratio * span_pct))
            if self.done_synth_chars > 0 and self.synth_time_sec > 0.05 and self.total_synth_chars > self.done_synth_chars:
                eta = (self.total_synth_chars - self.done_synth_chars) * (self.synth_time_sec / self.done_synth_chars)
            elif self.total_synth_chars > 0 and self.done_synth_chars >= self.total_synth_chars:
                eta = 0.0
            else:
                eta = None
        self.callback(
            AudiobookProgress(
                stage=stage,
                chapter_index=ch_idx,
                chapters_total=self.total_ch,
                chapter_title=ch_title,
                chunk_index=chunk_idx,
                chapter_chunks=ch_chunks,
                chunks_done=self.done_chunks,
                chunks_total=self.total_chunks,
                percent=pct,
                elapsed_sec=elapsed,
                eta_sec=eta,
            )
        )


def _resolve_tts_export_config(
    app_settings: Mapping[str, Any] | None,
    *,
    engine: str,
    voice: str,
    model: str,
    speed: float | None,
    bitrate: str,
    normalize_ru: bool | None,
    use_ruaccent: bool | None,
    loudnorm: bool | None,
    paragraph_pause_ms: int,
    voice_profile: VoiceProfile | None,
    voices_dir: str | Path | None,
    instruct: str,
    exaggeration: float | None,
    cfg_weight: float | None,
    mode: str,
    role_voices: Mapping[str, str] | None,
    role_profiles: Mapping[str, str] | None,
    cache_path: str | Path | None,
    resume: bool | None,
    tts_workers: int | None,
) -> _TtsExportConfig:
    ffmpeg_bin = find_ffmpeg_binary()
    if not ffmpeg_bin:
        raise TtsError(
            "ffmpeg not found in PATH. Install ffmpeg (e.g. 'brew install ffmpeg' or 'winget install Gyan.FFmpeg')."
        )
    ffprobe_bin = find_ffprobe_binary()

    cfg = dict(app_settings or {})
    eff_engine = (engine or str(cfg.get("ai_tts_engine") or "kokoro")).strip().lower()
    if eff_engine not in TTS_ENGINES:
        raise TtsError(f"Unsupported TTS engine: {eff_engine}")
    eff_mode = (mode or str(cfg.get("ai_tts_mode") or "standard")).strip().lower()
    if eff_mode not in TTS_MODES:
        eff_mode = "standard"
    eff_bitrate = (bitrate or str(cfg.get("ai_tts_bitrate") or "64k")).strip()
    if eff_bitrate not in TTS_BITRATES:
        eff_bitrate = "64k"
    if speed is None:
        try:
            eff_speed = float(cfg.get("ai_tts_speed") or 1.0)
        except (TypeError, ValueError):
            eff_speed = 1.0
    else:
        eff_speed = float(speed)

    eff_norm_ru = _is_setting_true(cfg, "ai_tts_normalize_ru", True) if normalize_ru is None else bool(normalize_ru)
    eff_ruaccent = _is_setting_true(cfg, "ai_tts_ruaccent", False) if use_ruaccent is None else bool(use_ruaccent)
    eff_loudnorm = _is_setting_true(cfg, "ai_tts_loudnorm", True) if loudnorm is None else bool(loudnorm)
    eff_resume = _is_setting_true(cfg, "ai_tts_resume_enabled", True) if resume is None else bool(resume)
    eng_spec = get_tts_engine_spec(eff_engine)

    eff_profile = voice_profile
    if eff_profile is None and voices_dir:
        prof_slug = str(cfg.get("ai_tts_voice_profile") or "").strip()
        if prof_slug:
            eff_profile = load_voice_profile(voices_dir, prof_slug)

    if eng_spec.max_parallel_workers > 1:
        raw_workers = (
            tts_workers if tts_workers is not None else cfg.get("ai_tts_workers", eng_spec.default_parallel_workers)
        )
        try:
            eff_workers = max(1, min(eng_spec.max_parallel_workers, int(raw_workers)))
        except (TypeError, ValueError):
            eff_workers = eng_spec.default_parallel_workers
    else:
        eff_workers = 1

    return _TtsExportConfig(
        ffmpeg_bin=ffmpeg_bin,
        ffprobe_bin=ffprobe_bin,
        cfg=cfg,
        eff_engine=eff_engine,
        eff_mode=eff_mode,
        eff_bitrate=eff_bitrate,
        eff_speed=eff_speed,
        eff_norm_ru=eff_norm_ru,
        eff_ruaccent=eff_ruaccent,
        eff_loudnorm=eff_loudnorm,
        eff_resume=eff_resume,
        eng_spec=eng_spec,
        eff_max_chars=eng_spec.default_chunk_chars,
        eff_profile=eff_profile,
        eff_workers=eff_workers,
        voice=voice,
        model=model,
        voices_dir=voices_dir,
        instruct=instruct,
        base_instruct=(instruct or str(cfg.get("ai_tts_instruct") or "")).strip(),
        exaggeration=exaggeration,
        cfg_weight=cfg_weight,
        paragraph_pause_ms=paragraph_pause_ms,
        eff_role_voices={
            "male": str((role_voices or {}).get("male") or cfg.get("ai_tts_role_male_voice") or "").strip(),
            "female": str((role_voices or {}).get("female") or cfg.get("ai_tts_role_female_voice") or "").strip(),
        },
        eff_role_profiles={
            "male": str((role_profiles or {}).get("male") or cfg.get("ai_tts_role_male_profile") or "").strip(),
            "female": str((role_profiles or {}).get("female") or cfg.get("ai_tts_role_female_profile") or "").strip(),
        },
        cache_path=cache_path,
    )


def _plan_book_chapters(
    xml_bytes: bytes,
    selected: list[ChapterChunk],
    *,
    meta: Mapping[str, Any],
    book_title_fallback: str,
    book_lang: str,
    is_ru: bool,
    exp_cfg: _TtsExportConfig,
    edited_scripts_map: Mapping[int, list[Any]],
    cache_job_dir: Path | None,
    tracker: _TtsProgressTracker,
    cancel_event: threading.Event | None,
) -> list[tuple[ChapterChunk, Path | None, list[Any], bool]]:
    from core.ai.tts_director import (
        DirectedSegment,
        extract_fb2_chapter_blocks,
        extract_text_blocks_from_chapter,
        load_cached_xray_characters,
        prepare_directed_chapter_segments,
        recompute_segment_prosody,
    )

    fb2_blocks_map = extract_fb2_chapter_blocks(xml_bytes) if exp_cfg.eff_mode == "professional" else {}
    known_characters = (
        load_cached_xray_characters(
            exp_cfg.cache_path,
            xml_bytes=xml_bytes,
            book_title=str(meta.get("title") or book_title_fallback),
        )
        if exp_cfg.eff_mode == "professional"
        else []
    )

    planned: list[tuple[ChapterChunk, Path | None, list[Any], bool]] = []
    for ch_pos, ch in enumerate(selected, start=1):
        if cancel_event is not None and cancel_event.is_set():
            raise AiCancelledError("Audiobook export cancelled")
        cached_ch_wav = (cache_job_dir / f"chapter_{ch.index:04d}.wav") if cache_job_dir is not None else None
        if cached_ch_wav is not None and cached_ch_wav.is_file() and cached_ch_wav.stat().st_size > 44:
            planned.append((ch, cached_ch_wav, [], True))
            continue
        if exp_cfg.eff_mode == "professional":
            if ch.index in edited_scripts_map and edited_scripts_map[ch.index]:
                ch_segments = [
                    recompute_segment_prosody(
                        s,
                        engine=exp_cfg.eff_engine,
                        is_ru=is_ru,
                        base_instruct=exp_cfg.base_instruct,
                        role_voices=exp_cfg.eff_role_voices,
                        role_profiles=exp_cfg.eff_role_profiles,
                    )
                    for s in edited_scripts_map[ch.index]
                    if isinstance(s, DirectedSegment) and s.text.strip()
                ]
            else:
                tracker.emit("analyzing", ch_pos, ch.title, 0, 0)
                blocks = fb2_blocks_map.get(ch.index) or extract_text_blocks_from_chapter(ch.title, ch.text)
                ch_segments = prepare_directed_chapter_segments(
                    blocks,
                    engine=exp_cfg.eff_engine,
                    app_settings=exp_cfg.cfg,
                    lang=book_lang or "ru",
                    normalize_ru=exp_cfg.eff_norm_ru,
                    use_ruaccent=exp_cfg.eff_ruaccent,
                    use_llm=True,
                    base_instruct=exp_cfg.base_instruct,
                    role_voices=exp_cfg.eff_role_voices,
                    role_profiles=exp_cfg.eff_role_profiles,
                    known_characters=known_characters,
                    cache_path=exp_cfg.cache_path,
                    cancel_event=cancel_event,
                )
            planned.append((ch, cached_ch_wav, ch_segments, False))
        else:
            narration_text = f"{ch.title}.\n{ch.text}" if ch.title else ch.text
            if is_ru and exp_cfg.eff_norm_ru:
                narration_text = normalize_russian_text_for_tts(narration_text, apply_ruaccent=False)
            ch_chunks = split_text_for_tts(narration_text, max_chars=exp_cfg.eff_max_chars)
            ch_segments = [
                DirectedSegment(text=c, pause_after_ms=max(0, int(exp_cfg.paragraph_pause_ms))) for c in ch_chunks
            ]
            planned.append((ch, cached_ch_wav, ch_segments, False))

    tracker.set_workload(
        total_chunks=sum(len(segs) for _, _, segs, is_cached in planned if not is_cached),
        total_synth_chars=sum(sum(len(s.text) for s in segs) for _, _, segs, is_cached in planned if not is_cached),
    )
    return planned


def _prepare_chapter_synth_tasks(
    segments: list[Any],
    *,
    exp_cfg: _TtsExportConfig,
    book_lang: str,
    is_ru: bool,
    piper_sess: PiperSession | None,
    resolve_seg_profile: Callable[[str], VoiceProfile | None],
    cancel_event: threading.Event | None,
) -> list[tuple[int, str, dict[str, Any], float, int, int]]:
    prepared_tasks: list[tuple[int, str, dict[str, Any], float, int, int]] = []
    for c_idx, seg in enumerate(segments, start=1):
        if cancel_event is not None and cancel_event.is_set():
            raise AiCancelledError("Audiobook export cancelled")
        chunk_txt = seg.text
        if exp_cfg.eff_mode != "professional" and is_ru and exp_cfg.eff_norm_ru and exp_cfg.eff_ruaccent:
            acc = _get_ruaccent_instance()
            if acc is not None:
                try:
                    chunk_txt = str(acc.process_all(chunk_txt) or chunk_txt)
                except Exception as e:
                    logger.debug("RUAccent chunk processing failed: %s", e)
                if exp_cfg.eng_spec.accent_style == "combining":
                    chunk_txt = convert_plus_accents_to_combining(chunk_txt)
        seg_speed = max(0.5, min(2.0, exp_cfg.eff_speed * float(seg.speed_factor or 1.0)))
        is_pro = exp_cfg.eff_mode == "professional"
        seg_instruct = seg.instruct if (is_pro and seg.instruct) else exp_cfg.instruct
        seg_exag = seg.exaggeration if (is_pro and seg.exaggeration is not None) else exp_cfg.exaggeration
        seg_cfg_w = seg.cfg_weight if (is_pro and seg.cfg_weight is not None) else exp_cfg.cfg_weight
        seg_voice = seg.voice_override if (is_pro and seg.voice_override) else exp_cfg.voice
        seg_profile = resolve_seg_profile(seg.profile_slug) if (is_pro and seg.profile_slug) else exp_cfg.eff_profile
        synth_kwargs: dict[str, Any] = {
            "engine": exp_cfg.eff_engine,
            "app_settings": exp_cfg.cfg,
            "voice": seg_voice,
            "model": exp_cfg.model,
            "speed": seg_speed,
            "lang": book_lang or "ru",
            "voice_profile": seg_profile,
            "voices_dir": exp_cfg.voices_dir,
            "instruct": seg_instruct,
            "exaggeration": seg_exag,
            "cfg_weight": seg_cfg_w,
            "use_ruaccent": exp_cfg.eff_ruaccent,
            "cancel_event": cancel_event,
        }
        if piper_sess is not None:
            synth_kwargs["piper_session"] = piper_sess
        prepared_tasks.append((c_idx, chunk_txt, synth_kwargs, seg_speed, seg.pause_after_ms, len(seg.text)))
    return prepared_tasks


def _synthesize_single_chunk(
    *,
    ch_num: int,
    c_idx: int,
    chunk_txt: str,
    synth_kwargs: dict[str, Any],
    seg_speed: float,
    pause_after_ms: int,
    orig_text_len: int,
    tmp_dir: Path,
    exp_cfg: _TtsExportConfig,
    cancel_event: threading.Event | None,
) -> tuple[int, Path, Path, float, int, int]:
    if cancel_event is not None and cancel_event.is_set():
        raise AiCancelledError("Audiobook export cancelled")
    t0 = time.monotonic()
    local_kwargs = dict(synth_kwargs)
    try:
        cf_raw = synthesize_text_chunk(
            chunk_txt,
            tmp_dir,
            f"ch{ch_num:04d}_part{c_idx:04d}",
            **local_kwargs,
        )
    except TypeError:
        if "piper_session" not in local_kwargs:
            raise
        local_kwargs.pop("piper_session", None)
        cf_raw = synthesize_text_chunk(
            chunk_txt,
            tmp_dir,
            f"ch{ch_num:04d}_part{c_idx:04d}",
            **local_kwargs,
        )
    elapsed_s = max(0.0, time.monotonic() - t0)
    cf = cf_raw
    if exp_cfg.eff_mode == "professional":
        chunk_atempo = seg_speed if (exp_cfg.eng_spec.uses_atempo_speed and abs(seg_speed - 1.0) > 0.01) else 1.0
        cf = _postprocess_chunk_audio(
            cf_raw,
            tmp_dir / f"ch{ch_num:04d}_part{c_idx:04d}_pp.wav",
            ffmpeg_bin=exp_cfg.ffmpeg_bin,
            ffprobe_bin=exp_cfg.ffprobe_bin,
            atempo_speed=chunk_atempo,
            apply_micro_fade=True,
            cancel_event=cancel_event,
        )
    return c_idx, cf_raw, cf, elapsed_s, pause_after_ms, orig_text_len


def _synthesize_and_merge_chapter(
    *,
    idx: int,
    ch: ChapterChunk,
    segments: list[Any],
    cached_ch_wav: Path | None,
    tmp_dir: Path,
    exp_cfg: _TtsExportConfig,
    book_lang: str,
    is_ru: bool,
    piper_sess: PiperSession | None,
    resolve_seg_profile: Callable[[str], VoiceProfile | None],
    get_silence_wav: Callable[[int], Path | None],
    tracker: _TtsProgressTracker,
    cancel_event: threading.Event | None,
) -> Path:
    tracker.emit("synthesizing", idx, ch.title, 0, len(segments))
    prepared_tasks = _prepare_chapter_synth_tasks(
        segments,
        exp_cfg=exp_cfg,
        book_lang=book_lang,
        is_ru=is_ru,
        piper_sess=piper_sess,
        resolve_seg_profile=resolve_seg_profile,
        cancel_event=cancel_event,
    )

    chunk_entries: list[tuple[Path, int]] = []
    chapter_chunk_files: list[Path] = []
    if exp_cfg.eff_workers > 1 and len(prepared_tasks) > 1:
        ordered_results: dict[int, tuple[Path, Path, int]] = {}
        completed_count = 0
        executor = concurrent.futures.ThreadPoolExecutor(max_workers=exp_cfg.eff_workers)
        try:
            futures = [
                executor.submit(
                    _synthesize_single_chunk,
                    ch_num=idx,
                    c_idx=c_idx,
                    chunk_txt=chunk_txt,
                    synth_kwargs=synth_kwargs,
                    seg_speed=seg_speed,
                    pause_after_ms=pause_ms,
                    orig_text_len=orig_len,
                    tmp_dir=tmp_dir,
                    exp_cfg=exp_cfg,
                    cancel_event=cancel_event,
                )
                for c_idx, chunk_txt, synth_kwargs, seg_speed, pause_ms, orig_len in prepared_tasks
            ]
            for fut in concurrent.futures.as_completed(futures):
                if cancel_event is not None and cancel_event.is_set():
                    raise AiCancelledError("Audiobook export cancelled")
                c_idx, cf_raw, cf, elapsed_s, pause_ms, orig_len = fut.result()
                ordered_results[c_idx] = (cf_raw, cf, pause_ms)
                tracker.record_chunk(elapsed_s=elapsed_s, orig_len=orig_len)
                completed_count += 1
                tracker.emit("synthesizing", idx, ch.title, completed_count, len(segments))
        except Exception:
            executor.shutdown(wait=True, cancel_futures=True)
            raise
        else:
            executor.shutdown(wait=True)
        for c_idx in range(1, len(prepared_tasks) + 1):
            cf_raw, cf, pause_ms = ordered_results[c_idx]
            chapter_chunk_files.append(cf_raw)
            if cf != cf_raw:
                chapter_chunk_files.append(cf)
            chunk_entries.append((cf, pause_ms))
    else:
        for c_idx, chunk_txt, synth_kwargs, seg_speed, pause_ms, orig_len in prepared_tasks:
            _, cf_raw, cf, elapsed_s, p_ms, o_len = _synthesize_single_chunk(
                ch_num=idx,
                c_idx=c_idx,
                chunk_txt=chunk_txt,
                synth_kwargs=synth_kwargs,
                seg_speed=seg_speed,
                pause_after_ms=pause_ms,
                orig_text_len=orig_len,
                tmp_dir=tmp_dir,
                exp_cfg=exp_cfg,
                cancel_event=cancel_event,
            )
            chapter_chunk_files.append(cf_raw)
            if cf != cf_raw:
                chapter_chunk_files.append(cf)
            chunk_entries.append((cf, p_ms))
            tracker.record_chunk(elapsed_s=elapsed_s, orig_len=o_len)
            tracker.emit("synthesizing", idx, ch.title, c_idx, len(segments))

    target_ch_wav = tmp_dir / f"chapter_{idx:04d}.wav"
    ch_wav = _merge_chapter_wav(
        chunk_entries,
        target_ch_wav,
        tmp_dir=tmp_dir,
        idx=idx,
        ffmpeg_bin=exp_cfg.ffmpeg_bin,
        eff_engine=exp_cfg.eff_engine,
        eff_mode=exp_cfg.eff_mode,
        eff_speed=exp_cfg.eff_speed,
        get_silence_wav=get_silence_wav,
        cancel_event=cancel_event,
    )
    if ch_wav.resolve() != target_ch_wav.resolve():
        atomic_replace(ch_wav, target_ch_wav)
        ch_wav = target_ch_wav

    keep_resolved = ch_wav.resolve()
    for tmp_part in (
        *chapter_chunk_files,
        *tmp_dir.glob(f"ch{idx:04d}_part*"),
        tmp_dir / f"chapter_{idx:04d}_concat.txt",
    ):
        try:
            if tmp_part.exists() and tmp_part.resolve() != keep_resolved:
                tmp_part.unlink()
        except OSError:
            pass

    if cached_ch_wav is not None:
        tmp_cache = cached_ch_wav.with_suffix(".tmp.wav")
        shutil.copy2(ch_wav, tmp_cache)
        atomic_replace(tmp_cache, cached_ch_wav)
        try:
            if ch_wav.exists() and ch_wav.resolve() != cached_ch_wav.resolve():
                ch_wav.unlink()
        except OSError:
            pass
        ch_wav = cached_ch_wav

    return ch_wav


@_with_ruaccent_idle_release
def export_book_to_m4b(
    xml_bytes: bytes,
    output_path: str | Path,
    app_settings: Mapping[str, Any] | None = None,
    *,
    engine: str = "",
    voice: str = "",
    model: str = "",
    speed: float | None = None,
    bitrate: str = "",
    chapter_indices: list[int] | None = None,
    cover_bytes: bytes | None = None,
    use_cover_studio_if_missing: bool = True,
    fonts_dir: str | None = None,
    normalize_ru: bool | None = None,
    use_ruaccent: bool | None = None,
    loudnorm: bool | None = None,
    paragraph_pause_ms: int = 300,
    voice_profile: VoiceProfile | None = None,
    voices_dir: str | Path | None = None,
    instruct: str = "",
    exaggeration: float | None = None,
    cfg_weight: float | None = None,
    mode: str = "",
    role_voices: Mapping[str, str] | None = None,
    role_profiles: Mapping[str, str] | None = None,
    directed_scripts: Mapping[int, list[Any]] | None = None,
    cache_path: str | Path | None = None,
    resume_dir: str | Path | None = None,
    resume: bool | None = None,
    tts_workers: int | None = None,
    progress_callback: Callable[[int, int, str], None] | None = None,
    detail_progress_callback: Callable[[AudiobookProgress], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> AudiobookResult:
    """Convert an FB2 book into a chaptered ``.m4b`` audiobook with cover art."""
    exp_cfg = _resolve_tts_export_config(
        app_settings,
        engine=engine,
        voice=voice,
        model=model,
        speed=speed,
        bitrate=bitrate,
        normalize_ru=normalize_ru,
        use_ruaccent=use_ruaccent,
        loudnorm=loudnorm,
        paragraph_pause_ms=paragraph_pause_ms,
        voice_profile=voice_profile,
        voices_dir=voices_dir,
        instruct=instruct,
        exaggeration=exaggeration,
        cfg_weight=cfg_weight,
        mode=mode,
        role_voices=role_voices,
        role_profiles=role_profiles,
        cache_path=cache_path,
        resume=resume,
        tts_workers=tts_workers,
    )

    meta = parse_metadata(xml_bytes)
    _title, book_lang, all_chapters = extract_fb2_chapters(xml_bytes)
    if not all_chapters:
        raise TtsError("Book contains no readable chapters")

    if chapter_indices:
        wanted = set(chapter_indices)
        selected: list[ChapterChunk] = [c for c in all_chapters if c.index in wanted]
    else:
        selected = list(all_chapters)
    if not selected:
        raise TtsError("No chapters selected for narration")

    eff_cover, used_cover_studio = _resolve_audiobook_cover(
        xml_bytes,
        meta,
        exp_cfg.cfg,
        cover_bytes=cover_bytes,
        use_cover_studio_if_missing=use_cover_studio_if_missing,
        fonts_dir=fonts_dir,
    )

    dest = Path(output_path)
    if dest.suffix.lower() != ".m4b":
        dest = dest.with_suffix(".m4b")
    dest.parent.mkdir(parents=True, exist_ok=True)

    edited_scripts_map, cache_job_dir = _prepare_audiobook_scripts_and_cache(
        xml_bytes,
        selected,
        eff_engine=exp_cfg.eff_engine,
        eff_mode=exp_cfg.eff_mode,
        eff_speed=exp_cfg.eff_speed,
        eff_norm_ru=exp_cfg.eff_norm_ru,
        eff_ruaccent=exp_cfg.eff_ruaccent,
        eff_resume=exp_cfg.eff_resume,
        eff_profile=exp_cfg.eff_profile,
        voice=voice,
        model=model,
        instruct=instruct,
        exaggeration=exaggeration,
        cfg_weight=cfg_weight,
        role_voices=role_voices,
        role_profiles=role_profiles,
        directed_scripts=directed_scripts,
        resume_dir=resume_dir,
        cfg=exp_cfg.cfg,
    )

    is_ru = (book_lang or "ru").lower().startswith("ru")
    total_ch = len(selected)
    resumed_chapters = 0
    tracker = _TtsProgressTracker(total_ch=total_ch, eff_mode=exp_cfg.eff_mode, callback=detail_progress_callback)

    planned = _plan_book_chapters(
        xml_bytes,
        selected,
        meta=meta,
        book_title_fallback=_title,
        book_lang=book_lang,
        is_ru=is_ru,
        exp_cfg=exp_cfg,
        edited_scripts_map=edited_scripts_map,
        cache_job_dir=cache_job_dir,
        tracker=tracker,
        cancel_event=cancel_event,
    )

    with tempfile.TemporaryDirectory(prefix="fbc_tts_") as tmp_str:
        tmp_dir = Path(tmp_str)
        silence_cache: dict[int, Path] = {}
        loaded_profiles_cache: dict[str, VoiceProfile | None] = {}

        def _get_silence_wav(dur_ms: int) -> Path | None:
            ms = int(dur_ms)
            if ms <= 0:
                return None
            if ms not in silence_cache:
                silence_cache[ms] = make_silence_wav(tmp_dir / f"pause_{ms}.wav", duration_ms=ms, sample_rate=24000)
            return silence_cache[ms]

        def _resolve_seg_profile(slug: str) -> VoiceProfile | None:
            clean_slug = str(slug or "").strip()
            if not clean_slug or not exp_cfg.voices_dir:
                return exp_cfg.eff_profile
            if clean_slug not in loaded_profiles_cache:
                loaded_profiles_cache[clean_slug] = load_voice_profile(exp_cfg.voices_dir, clean_slug)
            return loaded_profiles_cache[clean_slug] or exp_cfg.eff_profile

        chapter_wavs: list[tuple[ChapterChunk, Path, int]] = []
        with contextlib.ExitStack() as book_stack:
            piper_sessions: dict[tuple[str, float], PiperSession] = {}

            def _get_book_piper_session() -> PiperSession | None:
                if exp_cfg.eff_engine != "piper":
                    return None
                eff_piper_model = (exp_cfg.model or str(exp_cfg.cfg.get("ai_tts_model") or "")).strip()
                if not eff_piper_model or not Path(eff_piper_model).is_file():
                    return None
                key = (str(Path(eff_piper_model).resolve()), round(exp_cfg.eff_speed, 2))
                sess = piper_sessions.get(key)
                if sess is not None:
                    return sess
                piper_bin = _find_binary("piper")
                if not piper_bin:
                    return None
                sess = book_stack.enter_context(
                    PiperSession(eff_piper_model, speed=exp_cfg.eff_speed, piper_bin=piper_bin)
                )
                piper_sessions[key] = sess
                return sess

            for idx, (ch, cached_ch_wav, segments, is_cached) in enumerate(planned, start=1):
                if cancel_event is not None and cancel_event.is_set():
                    raise AiCancelledError("Audiobook export cancelled")
                if progress_callback is not None:
                    progress_callback(idx, total_ch, ch.title)

                if is_cached and cached_ch_wav is not None:
                    dur_ms = measure_audio_duration_ms(cached_ch_wav, ffprobe_bin=exp_cfg.ffprobe_bin)
                    chapter_wavs.append((ch, cached_ch_wav, dur_ms))
                    resumed_chapters += 1
                    tracker.emit("cached", idx, ch.title, 0, 0)
                    continue

                if not segments:
                    continue

                ch_wav = _synthesize_and_merge_chapter(
                    idx=idx,
                    ch=ch,
                    segments=segments,
                    cached_ch_wav=cached_ch_wav,
                    tmp_dir=tmp_dir,
                    exp_cfg=exp_cfg,
                    book_lang=book_lang,
                    is_ru=is_ru,
                    piper_sess=_get_book_piper_session(),
                    resolve_seg_profile=_resolve_seg_profile,
                    get_silence_wav=_get_silence_wav,
                    tracker=tracker,
                    cancel_event=cancel_event,
                )
                dur_ms = measure_audio_duration_ms(ch_wav, ffprobe_bin=exp_cfg.ffprobe_bin)
                chapter_wavs.append((ch, ch_wav, dur_ms))

        if not chapter_wavs:
            raise TtsError("No audio segments were produced")

        tracker.emit("muxing", total_ch, selected[-1].title, 0, 0)
        ab_chapters, cursor_ms = _mux_audiobook_m4b(
            chapter_wavs,
            meta,
            dest,
            tmp_dir=tmp_dir,
            ffmpeg_bin=exp_cfg.ffmpeg_bin,
            eff_bitrate=exp_cfg.eff_bitrate,
            eff_loudnorm=exp_cfg.eff_loudnorm,
            eff_cover=eff_cover,
            cancel_event=cancel_event,
        )

    if cache_job_dir is not None and cache_job_dir.exists():
        shutil.rmtree(cache_job_dir, ignore_errors=True)

    tracker.emit("done", total_ch, selected[-1].title, 0, 0)

    return AudiobookResult(
        output_path=dest,
        engine=exp_cfg.eff_engine,
        chapters=ab_chapters,
        total_duration_ms=cursor_ms,
        has_cover=bool(eff_cover),
        used_cover_studio=used_cover_studio,
        resumed_chapters=resumed_chapters,
    )
