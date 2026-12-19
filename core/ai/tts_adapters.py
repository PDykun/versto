"""HTTP TTS engine adapters and ``TTS_REGISTRY`` for ``core.ai.tts_engines``.

Pure-Python headless module (zero PyQt6 imports).
"""

from __future__ import annotations

import json
import urllib.parse
from pathlib import Path
from typing import Any

from core.ai.client import (
    ENV_LLM_API_KEY,
    fetch_ollama_model_info,
    fetch_ollama_models,
    resolve_ai_secret,
)
from core.ai.http import AiHttpError, ai_http_bytes, allow_local_endpoints
from core.ai.tts_adapters_base import (
    QWEN3_CUSTOMVOICE_SPEAKERS,
    TtsEngineAdapter,
    TtsSynthesisRequest,
    _eng,
    _extract_voice_names_from_json,
    _float_setting,
    _is_loopback_url,
    _is_setting_true,
    _local_url,
    _tts_hook,
)
from core.ai.tts_local_adapters import (
    EdgeTtsAdapter,
    PiperTtsAdapter,
    SystemTtsAdapter,
    _chunk_part_path,
    _unlink_quiet,
)
from core.ai.tts_voices import encode_profile_wav_base64
from core.fs_utils import atomic_replace
from core.logger import get_logger

logger = get_logger("ai_tts")


def _atomic_write_audio_bytes(out_path: Path, body: bytes) -> Path:
    if not body:
        raise _eng().TtsError("TTS server returned empty audio payload")
    part_path = _chunk_part_path(out_path)
    try:
        part_path.write_bytes(body)
        atomic_replace(str(part_path), str(out_path))
        return out_path
    finally:
        _unlink_quiet(part_path)


class OpenAiCompatTtsAdapter(TtsEngineAdapter):
    """Adapter for OpenAI-compatible ``/v1/audio/speech`` TTS servers."""

    is_openai_compat = True

    def __init__(
        self,
        *,
        engine_id: str,
        label: str,
        default_url: str,
        default_model: str,
        default_voice: str,
        default_chunk_chars: int,
        voice_probes: tuple[str, ...],
        health_probes: tuple[str, ...],
        include_model_query: bool = True,
        supports_language: bool = True,
        supports_clone_profile: bool = True,
        fallback_voices: tuple[str, ...] = (),
        fallback_voices_note: str = "",
    ) -> None:
        self.engine_id = engine_id
        self.label = label
        self.default_url = default_url
        self.default_model = default_model
        self.default_voice = default_voice
        self.default_chunk_chars = default_chunk_chars
        self.voice_probes = voice_probes
        self.health_probes = health_probes
        self.include_model_query = include_model_query
        self.supports_language = supports_language
        self.supports_clone_profile = supports_clone_profile
        self.fallback_voices = fallback_voices
        self.fallback_voices_note = fallback_voices_note

    def fetch_voices(self, cfg: dict[str, Any], *, base_url: str = "") -> tuple[list[str], str]:
        url = (base_url or str(cfg.get("ai_tts_base_url") or self.default_url)).strip().rstrip("/")
        if not url:
            return [], "TTS server URL is empty"
        headers: dict[str, str] = {}
        api_key = resolve_ai_secret(cfg, "ai_llm_api_key", ENV_LLM_API_KEY)
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        eff_model = str(cfg.get("ai_tts_model") or self.default_model).strip()
        probes: list[str] = []
        if self.include_model_query and eff_model:
            probes.append(f"/v1/audio/voices?model={urllib.parse.quote(eff_model, safe='')}")
        probes.extend(self.voice_probes)
        http_bytes = _tts_hook("ai_http_bytes", ai_http_bytes)
        for path in probes:
            try:
                _st, _hdrs, raw = http_bytes(
                    f"{url}{path}",
                    method="GET",
                    headers=headers,
                    timeout=8.0,
                    allow_local=allow_local_endpoints(cfg),
                )
                parsed = json.loads(raw.decode("utf-8", errors="replace"))
                voices = _extract_voice_names_from_json(parsed)
                if voices:
                    return voices, f"{len(voices)} voice(s) from {path}"
            except (AiHttpError, ValueError, TypeError):
                continue
        if self.fallback_voices:
            return list(self.fallback_voices), self.fallback_voices_note
        return [], f"No voice list endpoint found at {url}"

    def test_connection(
        self,
        cfg: dict[str, Any],
        *,
        ffmpeg_bin: str,
        ffmpeg_note: str,
    ) -> tuple[bool, str]:
        base_url = str(cfg.get("ai_tts_base_url") or self.default_url).strip().rstrip("/")
        if not base_url:
            return False, f"{self.label} base URL is empty"
        headers: dict[str, str] = {}
        api_key = resolve_ai_secret(cfg, "ai_llm_api_key", ENV_LLM_API_KEY)
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        http_bytes = _tts_hook("ai_http_bytes", ai_http_bytes)
        for probe_path in self.health_probes:
            try:
                status, _hdrs, _raw = http_bytes(
                    f"{base_url}{probe_path}",
                    method="GET",
                    headers=headers,
                    timeout=8.0,
                    allow_local=allow_local_endpoints(cfg),
                )
                return bool(ffmpeg_bin), f"{self.label} OK ({status}) · {ffmpeg_note}"
            except AiHttpError:
                continue
        return False, f"{self.label} server unreachable at {base_url} · {ffmpeg_note}"

    def synthesize_chunk(self, req: TtsSynthesisRequest) -> Path:
        eng_mod = _eng()
        base_url = str(req.cfg.get("ai_tts_base_url") or self.default_url).strip().rstrip("/")
        if not base_url:
            raise eng_mod.TtsError(f"{self.label} base URL is not configured")
        headers: dict[str, str] = {}
        api_key = resolve_ai_secret(req.cfg, "ai_llm_api_key", ENV_LLM_API_KEY)
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        eff_model_str = req.eff_model or self.default_model or "kokoro"
        model_low = eff_model_str.lower()
        is_qwen_customvoice = self.engine_id == "qwen3_tts" and "customvoice" in model_low
        is_qwen_mlx = self.engine_id == "qwen3_tts" and "mlx" in model_low
        use_profile = req.eff_profile if (req.eff_profile is not None and not is_qwen_customvoice) else None
        if req.eff_profile is not None and is_qwen_customvoice:
            logger.debug(
                "Ignoring voice clone profile %r for Qwen3-TTS CustomVoice model %r",
                req.eff_profile.name,
                eff_model_str,
            )
        default_voice_field = req.eff_voice or self.default_voice or "af_heart"
        voice_field = default_voice_field
        if (
            use_profile is not None
            and self.engine_id == "qwen3_tts"
            and not is_qwen_mlx
            and not (req.voice or str(req.cfg.get("ai_tts_voice") or "").strip())
        ):
            voice_field = f"clone:{use_profile.name}"

        payload: dict[str, Any] = {
            "model": eff_model_str,
            "input": req.text,
            "voice": voice_field,
            "speed": req.eff_speed,
            "response_format": "wav",
        }
        if self.supports_language and req.lang:
            payload["language"] = req.lang.split("-")[0].lower()
        if self.engine_id == "qwen3_tts" and req.eff_instruct:
            payload["instruct"] = req.eff_instruct
        if self.engine_id == "chatterbox":
            payload["exaggeration"] = req.eff_exag
            payload["cfg_weight"] = req.eff_cfg_w
        if self.engine_id == "f5_tts":
            payload["ruaccent"] = (
                _is_setting_true(req.cfg, "ai_tts_ruaccent", False)
                if req.use_ruaccent is None
                else bool(req.use_ruaccent)
            )
        sent_ref_as_b64 = False
        if use_profile is not None and self.supports_clone_profile:
            if is_qwen_mlx and _is_loopback_url(base_url) and use_profile.wav_path.is_file():
                payload["ref_audio"] = str(use_profile.wav_path)
            else:
                payload["ref_audio"] = encode_profile_wav_base64(use_profile)
                sent_ref_as_b64 = True
            if use_profile.ref_text:
                payload["ref_text"] = use_profile.ref_text

        headers["Content-Type"] = "application/json; charset=utf-8"
        http_bytes = _tts_hook("ai_http_bytes", ai_http_bytes)
        try:
            _status, resp_hdrs, body = http_bytes(
                f"{base_url}/v1/audio/speech",
                method="POST",
                data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers=headers,
                timeout=180.0,
                allow_local=allow_local_endpoints(req.cfg),
                max_bytes=64 * 1024 * 1024,
                cancel_event=req.cancel_event,
            )
        except AiHttpError as exc:
            if (
                sent_ref_as_b64
                and use_profile is not None
                and self.engine_id == "qwen3_tts"
                and _is_loopback_url(base_url)
                and use_profile.wav_path.is_file()
                and "reference audio file not found" in str(exc).lower()
            ):
                logger.debug(
                    "Retrying Qwen3-TTS request with local ref_audio path %s after HTTP 400",
                    use_profile.wav_path,
                )
                payload["ref_audio"] = str(use_profile.wav_path)
                if str(payload.get("voice") or "").startswith("clone:"):
                    payload["voice"] = default_voice_field
                _status, resp_hdrs, body = http_bytes(
                    f"{base_url}/v1/audio/speech",
                    method="POST",
                    data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                    headers=headers,
                    timeout=180.0,
                    allow_local=allow_local_endpoints(req.cfg),
                    max_bytes=64 * 1024 * 1024,
                    cancel_event=req.cancel_event,
                )
            else:
                raise
        ctype = str(resp_hdrs.get("content-type") or "").lower()
        ext = ".mp3" if "mpeg" in ctype else ".wav"
        out_path = req.out_dir / f"{req.chunk_stem}{ext}"
        return _atomic_write_audio_bytes(out_path, body)


class OllamaTtsAdapter(TtsEngineAdapter):
    engine_id = "ollama_tts"
    label = "Ollama TTS"
    default_url = _local_url(11434)
    default_model = "phonon"
    default_voice = "default"
    default_chunk_chars = 900

    def fetch_voices(self, cfg: dict[str, Any], *, base_url: str = "") -> tuple[list[str], str]:
        url = (base_url or str(cfg.get("ai_tts_base_url") or self.default_url)).strip().rstrip("/")
        if not url:
            return [], "Ollama TTS server URL is empty"
        eff_model = str(cfg.get("ai_tts_model") or self.default_model).strip() or "phonon"
        ollama_info = _tts_hook("fetch_ollama_model_info", fetch_ollama_model_info)
        try:
            info = ollama_info(cfg, eff_model, base_url=url)
        except AiHttpError as e:
            return [], f"Ollama model '{eff_model}' unavailable at {url}: {e}"
        voices = info.get("voices") or []
        if voices:
            return voices, f"{len(voices)} voice(s) for Ollama model '{eff_model}'"
        return ["default"], f"Ollama model '{eff_model}' (using default voice)"

    def test_connection(self, cfg: dict[str, Any], *, ffmpeg_bin: str, ffmpeg_note: str) -> tuple[bool, str]:
        base_url = str(cfg.get("ai_tts_base_url") or self.default_url).strip().rstrip("/")
        if not base_url:
            return False, "Ollama TTS base URL is empty"
        eff_model = str(cfg.get("ai_tts_model") or self.default_model).strip() or "phonon"
        ollama_models = _tts_hook("fetch_ollama_models", fetch_ollama_models)
        ollama_info = _tts_hook("fetch_ollama_model_info", fetch_ollama_model_info)
        try:
            installed, _note = ollama_models(cfg, base_url=base_url, speech_only=False)
        except AiHttpError as e:
            return False, f"Ollama TTS unreachable at {base_url}: {e} · {ffmpeg_note}"
        installed_low = {m.lower() for m in installed}
        eff_low = eff_model.lower()
        if eff_low not in installed_low and f"{eff_low}:latest" not in installed_low:
            return (
                False,
                f"Ollama OK ({len(installed)} model(s)), but speech model '{eff_model}' is not installed "
                f"(run Pull or 'ollama pull {eff_model}') · {ffmpeg_note}",
            )
        voices_count = 0
        has_speech_cap = True
        try:
            info = ollama_info(cfg, eff_model, base_url=base_url)
            voices_count = len(info.get("voices") or [])
            caps = info.get("capabilities") or []
            if caps:
                has_speech_cap = "speech" in caps
        except AiHttpError:
            pass
        if not has_speech_cap:
            return (
                False,
                f"Ollama model '{eff_model}' is installed, but does not report 'speech' capability · {ffmpeg_note}",
            )
        voice_note = f", {voices_count} voice(s)" if voices_count else ""
        return bool(ffmpeg_bin), f"Ollama TTS OK (model '{eff_model}'{voice_note}) · {ffmpeg_note}"

    def synthesize_chunk(self, req: TtsSynthesisRequest) -> Path:
        eng_mod = _eng()
        base_url = str(req.cfg.get("ai_tts_base_url") or self.default_url).strip().rstrip("/")
        if not base_url:
            raise eng_mod.TtsError("Ollama TTS base URL is not configured")
        payload = {
            "model": req.eff_model or self.default_model,
            "input": req.text,
            "voice": req.eff_voice or self.default_voice,
            "response_format": "wav",
        }
        http_bytes = _tts_hook("ai_http_bytes", ai_http_bytes)
        _status, _resp_hdrs, body = http_bytes(
            f"{base_url}/v1/audio/speech",
            method="POST",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json; charset=utf-8"},
            timeout=180.0,
            allow_local=allow_local_endpoints(req.cfg),
            max_bytes=64 * 1024 * 1024,
            cancel_event=req.cancel_event,
        )
        out_path = req.out_dir / f"{req.chunk_stem}.wav"
        return _atomic_write_audio_bytes(out_path, body)


class SileroTtsAdapter(TtsEngineAdapter):
    engine_id = "silero"
    label = ""
    default_url = _local_url(8010)
    default_model = ""
    default_voice = "aidar"
    default_chunk_chars = 750

    def fetch_voices(self, cfg: dict[str, Any], *, base_url: str = "") -> tuple[list[str], str]:
        url = (base_url or str(cfg.get("ai_tts_base_url") or self.default_url)).strip().rstrip("/")
        http_bytes = _tts_hook("ai_http_bytes", ai_http_bytes)
        if url:
            for path in ("/speakers", "/v1/audio/voices"):
                try:
                    _st, _hdrs, raw = http_bytes(
                        f"{url}{path}",
                        method="GET",
                        timeout=8.0,
                        allow_local=allow_local_endpoints(cfg),
                    )
                    parsed = json.loads(raw.decode("utf-8", errors="replace"))
                    voices = _extract_voice_names_from_json(parsed)
                    if voices:
                        return voices, f"{len(voices)} speaker(s) from {path}"
                except (AiHttpError, ValueError, TypeError):
                    continue
        return ["aidar", "baya", "kseniya", "xenia", "eugene"], "Default Silero Russian speakers"

    def test_connection(self, cfg: dict[str, Any], *, ffmpeg_bin: str, ffmpeg_note: str) -> tuple[bool, str]:
        base_url = str(cfg.get("ai_tts_base_url") or self.default_url).strip().rstrip("/")
        if not base_url:
            return False, "Silero TTS base URL is empty"
        http_bytes = _tts_hook("ai_http_bytes", ai_http_bytes)
        for probe_path in ("/health", "/speakers", "/"):
            try:
                status, _hdrs, _raw = http_bytes(
                    f"{base_url}{probe_path}",
                    method="GET",
                    timeout=8.0,
                    allow_local=allow_local_endpoints(cfg),
                )
                return bool(ffmpeg_bin), f"Silero TTS OK ({status}) · {ffmpeg_note}"
            except AiHttpError:
                continue
        return False, f"Silero TTS server unreachable at {base_url} · {ffmpeg_note}"

    def synthesize_chunk(self, req: TtsSynthesisRequest) -> Path:
        eng_mod = _eng()
        base_url = str(req.cfg.get("ai_tts_base_url") or self.default_url).strip().rstrip("/")
        if not base_url:
            raise eng_mod.TtsError("Silero TTS base URL is not configured")
        payload = {
            "text": req.text,
            "speaker": req.eff_voice or "aidar",
            "language": (req.lang or "ru").split("-")[0],
            "sample_rate": 24000,
            "speed": req.eff_speed,
        }
        http_bytes = _tts_hook("ai_http_bytes", ai_http_bytes)
        _status, _resp_hdrs, body = http_bytes(
            f"{base_url}/tts",
            method="POST",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json; charset=utf-8"},
            timeout=120.0,
            allow_local=allow_local_endpoints(req.cfg),
            max_bytes=64 * 1024 * 1024,
            cancel_event=req.cancel_event,
        )
        out_path = req.out_dir / f"{req.chunk_stem}.wav"
        return _atomic_write_audio_bytes(out_path, body)


_STD_VOICE_PROBES = ("/v1/audio/voices", "/v1/voices", "/voices", "/get_predefined_voices", "/v1/models")
_STD_HEALTH_PROBES = ("/v1/audio/voices", "/v1/models", "/health", "/v1/voices")

TTS_REGISTRY: dict[str, TtsEngineAdapter] = {
    "kokoro": OpenAiCompatTtsAdapter(
        engine_id="kokoro",
        label="Kokoro TTS",
        default_url=_local_url(8880),
        default_model="kokoro",
        default_voice="af_heart",
        default_chunk_chars=900,
        voice_probes=_STD_VOICE_PROBES,
        health_probes=_STD_HEALTH_PROBES,
        supports_language=False,
        supports_clone_profile=False,
    ),
    "qwen3_tts": OpenAiCompatTtsAdapter(
        engine_id="qwen3_tts",
        label="Qwen3-TTS",
        default_url=_local_url(8880),
        default_model="qwen3-tts",
        default_voice="Ryan",
        default_chunk_chars=420,
        voice_probes=("/v1/audio/voices", "/v1/voices", "/voices"),
        health_probes=("/v1/models", "/health", "/v1/audio/voices", "/v1/voices"),
        fallback_voices=QWEN3_CUSTOMVOICE_SPEAKERS,
        fallback_voices_note="Built-in Qwen3-TTS CustomVoice speakers",
    ),
    "f5_tts": OpenAiCompatTtsAdapter(
        engine_id="f5_tts",
        label="F5-TTS Russian",
        default_url=_local_url(7860),
        default_model="F5TTS_v1_Base_v2",
        default_voice="default",
        default_chunk_chars=300,
        voice_probes=_STD_VOICE_PROBES,
        health_probes=_STD_HEALTH_PROBES,
    ),
    "chatterbox": OpenAiCompatTtsAdapter(
        engine_id="chatterbox",
        label="Chatterbox TTS",
        default_url=_local_url(8004),
        default_model="chatterbox",
        default_voice="default",
        default_chunk_chars=350,
        voice_probes=("/get_predefined_voices", "/v1/audio/voices", "/v1/voices", "/voices", "/v1/models"),
        health_probes=("/get_predefined_voices", "/v1/audio/voices", "/v1/models", "/health"),
        include_model_query=False,
    ),
    "xtts_v2": OpenAiCompatTtsAdapter(
        engine_id="xtts_v2",
        label="XTTS v2 / OpenedAI-Speech",
        default_url=_local_url(8000),
        default_model="tts-1-hd",
        default_voice="alloy",
        default_chunk_chars=320,
        voice_probes=_STD_VOICE_PROBES,
        health_probes=_STD_HEALTH_PROBES,
    ),
    "ollama_tts": OllamaTtsAdapter(),
    "piper": PiperTtsAdapter(),
    "silero": SileroTtsAdapter(),
    "edge_tts": EdgeTtsAdapter(),
    "system": SystemTtsAdapter(),
}

__all__ = [
    "QWEN3_CUSTOMVOICE_SPEAKERS",
    "TTS_REGISTRY",
    "EdgeTtsAdapter",
    "OllamaTtsAdapter",
    "OpenAiCompatTtsAdapter",
    "PiperTtsAdapter",
    "SileroTtsAdapter",
    "SystemTtsAdapter",
    "TtsEngineAdapter",
    "TtsSynthesisRequest",
    "_extract_voice_names_from_json",
    "_float_setting",
    "_is_loopback_url",
    "_is_setting_true",
]
