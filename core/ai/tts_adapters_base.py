"""Base ABC, request model, and shared helpers for TTS engine adapters."""

from __future__ import annotations

import threading
import urllib.parse
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.ai.tts_voices import VoiceProfile

QWEN3_CUSTOMVOICE_SPEAKERS: tuple[str, ...] = (
    "Ryan",
    "Vivian",
    "Serena",
    "Aiden",
    "Ono_Anna",
    "Sohee",
    "Uncle_Fu",
    "Dylan",
    "Eric",
)


def _local_url(port: int) -> str:
    return "http:" f"//localhost:{port}"


def _eng():
    """Return ``core.ai.tts_engines`` module so monkeypatches on it apply transparently."""
    import core.ai.tts_engines as mod

    return mod


def _tts_hook(name: str, default: Any) -> Any:
    return _eng()._tts_hook(name, default)


def _is_loopback_url(url: str) -> bool:
    try:
        host = (urllib.parse.urlparse(url).hostname or "").strip().lower()
    except ValueError:
        return False
    return host in ("localhost", "127.0.0.1", "::1")


def _is_setting_true(cfg: Mapping[str, Any], key: str, default: bool = False) -> bool:
    raw = cfg.get(key)
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    return str(raw).strip().lower() in ("true", "1", "yes")


def _float_setting(cfg: Mapping[str, Any], key: str, default: float, lo: float, hi: float) -> float:
    try:
        val = float(cfg.get(key, default))
    except (TypeError, ValueError):
        val = default
    return max(lo, min(hi, val))


def _extract_voice_names_from_json(payload: Any) -> list[str]:
    """Extract unique voice identifiers from heterogeneous TTS server JSON payloads."""
    raw_items: list[Any] = []
    if isinstance(payload, list):
        raw_items = payload
    elif isinstance(payload, dict):
        for key in ("voices", "speakers", "data", "models", "predefined_voices"):
            val = payload.get(key)
            if isinstance(val, list):
                raw_items = val
                break
    voices: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        name = ""
        if isinstance(item, str):
            name = item.strip()
        elif isinstance(item, dict):
            for k in ("id", "voice_id", "name", "display_name", "filename", "speaker"):
                v = item.get(k)
                if isinstance(v, str) and v.strip():
                    name = v.strip()
                    break
        if name and name not in seen:
            seen.add(name)
            voices.append(name)
    return voices


@dataclass(frozen=True)
class TtsSynthesisRequest:
    """Normalized per-chunk synthesis parameters passed to a ``TtsEngineAdapter``."""

    text: str
    out_dir: Path
    chunk_stem: str
    cfg: dict[str, Any]
    voice: str
    eff_voice: str
    eff_model: str
    eff_speed: float
    lang: str
    eff_profile: VoiceProfile | None
    eff_instruct: str
    eff_exag: float
    eff_cfg_w: float
    use_ruaccent: bool | None
    cancel_event: threading.Event | None
    piper_session: Any | None


class TtsEngineAdapter(ABC):
    """Abstract adapter encapsulating metadata and runtime operations for a TTS backend."""

    engine_id: str = ""
    label: str = ""
    default_url: str = ""
    default_model: str = ""
    default_voice: str = ""
    default_chunk_chars: int = 900
    is_openai_compat: bool = False

    @abstractmethod
    def fetch_voices(self, cfg: dict[str, Any], *, base_url: str = "") -> tuple[list[str], str]:
        """Return ``(voices, note)`` for this backend."""

    @abstractmethod
    def test_connection(
        self,
        cfg: dict[str, Any],
        *,
        ffmpeg_bin: str,
        ffmpeg_note: str,
    ) -> tuple[bool, str]:
        """Return ``(ok, status_message)`` for this backend."""

    @abstractmethod
    def synthesize_chunk(self, req: TtsSynthesisRequest) -> Path:
        """Synthesize a single chunk to an audio file and return its ``Path``."""
