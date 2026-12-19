"""Local/CLI TTS engine adapters (Piper, Edge-TTS, OS System TTS) for ``TTS_REGISTRY``.

Pure-Python headless module (zero PyQt6 imports).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from core.ai.http import AiCancelledError
from core.ai.tts_adapters_base import (
    TtsEngineAdapter,
    TtsSynthesisRequest,
    _eng,
    _float_setting,
    _tts_hook,
)
from core.fs_utils import atomic_replace, decode_cli_output
from core.logger import get_logger

logger = get_logger("ai_tts")


def _chunk_part_path(out_path: Path) -> Path:
    """Return a sibling temporary part path preserving the target audio extension."""
    return out_path.with_name(f".{out_path.stem}.part.{os.getpid()}{out_path.suffix}")


def _unlink_quiet(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def _has_nonempty_file(path: Path) -> bool:
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


class PiperTtsAdapter(TtsEngineAdapter):
    engine_id = "piper"
    label = ""
    default_url = ""
    default_model = ""
    default_voice = ""
    default_chunk_chars = 900

    def fetch_voices(self, cfg: dict[str, Any], *, base_url: str = "") -> tuple[list[str], str]:
        return [], "Voice list is not supported for this engine"

    def test_connection(self, cfg: dict[str, Any], *, ffmpeg_bin: str, ffmpeg_note: str) -> tuple[bool, str]:
        eng_mod = _eng()
        piper_bin = eng_mod._find_binary("piper")
        model_path = str(cfg.get("ai_tts_model") or "").strip()
        if not piper_bin:
            return False, f"piper binary not found in PATH · {ffmpeg_note}"
        if not model_path or not os.path.isfile(model_path):
            return False, f"piper found ({piper_bin}), but .onnx model file is missing · {ffmpeg_note}"
        return bool(ffmpeg_bin), f"Piper OK ({piper_bin}) · {ffmpeg_note}"

    def synthesize_chunk(self, req: TtsSynthesisRequest) -> Path:
        eng_mod = _eng()
        out_path = req.out_dir / f"{req.chunk_stem}.wav"
        part_path = _chunk_part_path(out_path)
        if req.piper_session is not None:
            try:
                req.piper_session.synthesize(
                    req.text, part_path, speed=req.eff_speed, cancel_event=req.cancel_event
                )
                if not _has_nonempty_file(part_path):
                    raise eng_mod.TtsError("Piper session produced an empty audio file")
                atomic_replace(str(part_path), str(out_path))
                return out_path
            finally:
                _unlink_quiet(part_path)
        piper_bin = eng_mod._find_binary("piper")
        if not piper_bin:
            raise eng_mod.TtsError("piper binary not found in PATH")
        if not req.eff_model or not os.path.isfile(req.eff_model):
            raise eng_mod.TtsError(f"Piper .onnx model file not found: {req.eff_model!r}")
        resolved_model = str(Path(req.eff_model).resolve())
        if resolved_model.startswith("-"):
            raise eng_mod.TtsError(f"Unsafe Piper model path rejected: {resolved_model!r}")
        cmd = [piper_bin, "--model", resolved_model, "--output_file", str(part_path)]
        if abs(req.eff_speed - 1.0) > 0.02:
            cmd.extend(["--length_scale", f"{1.0 / req.eff_speed:.2f}"])
        run_subproc = _tts_hook("_run_subprocess_cancellable", eng_mod._run_subprocess_cancellable)
        try:
            res = run_subproc(cmd, stdin_bytes=req.text.encode("utf-8"), cancel_event=req.cancel_event)
            if res.returncode != 0 or not _has_nonempty_file(part_path):
                err_txt = decode_cli_output(res.stderr).strip()
                raise eng_mod.TtsError(f"Piper failed (exit {res.returncode}): {err_txt}")
            atomic_replace(str(part_path), str(out_path))
            return out_path
        finally:
            _unlink_quiet(part_path)


class EdgeTtsAdapter(TtsEngineAdapter):
    engine_id = "edge_tts"
    label = ""
    default_url = ""
    default_model = ""
    default_voice = "ru-RU-DmitryNeural"
    default_chunk_chars = 900

    def fetch_voices(self, cfg: dict[str, Any], *, base_url: str = "") -> tuple[list[str], str]:
        return [
            "ru-RU-DmitryNeural",
            "ru-RU-SvetlanaNeural",
            "en-US-AriaNeural",
            "en-US-GuyNeural",
            "en-GB-SoniaNeural",
            "en-GB-RyanNeural",
        ], "Built-in Edge-TTS Russian & English voices"

    def test_connection(self, cfg: dict[str, Any], *, ffmpeg_bin: str, ffmpeg_note: str) -> tuple[bool, str]:
        eng_mod = _eng()
        edge_bin = eng_mod._find_binary("edge-tts")
        if edge_bin:
            return bool(ffmpeg_bin), f"edge-tts CLI OK ({edge_bin}) · {ffmpeg_note}"
        try:
            import importlib.util

            if importlib.util.find_spec("edge_tts") is not None:
                return bool(ffmpeg_bin), f"edge-tts Python module OK · {ffmpeg_note}"
        except Exception as e:
            logger.debug("edge_tts spec check failed: %s", e)
        return False, f"edge-tts not installed (pip install edge-tts) · {ffmpeg_note}"

    def synthesize_chunk(self, req: TtsSynthesisRequest) -> Path:
        eng_mod = _eng()
        out_path = req.out_dir / f"{req.chunk_stem}.mp3"
        part_path = _chunk_part_path(out_path)
        rate_pct = int(round((req.eff_speed - 1.0) * 100))
        rate_str = f"{rate_pct:+d}%"
        use_voice = eng_mod._validate_cli_voice_name(
            req.eff_voice or ("ru-RU-DmitryNeural" if (req.lang or "ru").startswith("ru") else "en-US-AriaNeural")
        )
        edge_bin = eng_mod._find_binary("edge-tts")
        if edge_bin:
            txt_file = req.out_dir / f"{req.chunk_stem}.txt"
            txt_file.write_text(req.text, encoding="utf-8")
            run_subproc = _tts_hook("_run_subprocess_cancellable", eng_mod._run_subprocess_cancellable)
            try:
                cmd = [
                    edge_bin, "--voice", use_voice, "--rate", rate_str,
                    "--file", str(txt_file), "--write-media", str(part_path),
                ]
                res = run_subproc(cmd, cancel_event=req.cancel_event)
                if res.returncode != 0 or not _has_nonempty_file(part_path):
                    err_txt = decode_cli_output(res.stderr).strip()
                    raise eng_mod.TtsError(f"edge-tts failed (exit {res.returncode}): {err_txt}")
                atomic_replace(str(part_path), str(out_path))
                return out_path
            finally:
                _unlink_quiet(txt_file)
                _unlink_quiet(part_path)
        try:
            import asyncio

            import edge_tts  # type: ignore[import-not-found]
        except ImportError as e:
            raise eng_mod.TtsError("edge-tts is not installed (run: pip install edge-tts)") from e
        comm = edge_tts.Communicate(req.text, voice=use_voice, rate=rate_str)
        edge_timeout = _float_setting(req.cfg, "ai_tts_edge_timeout_sec", 120.0, 5.0, 600.0)

        async def _save_with_cancel() -> None:
            save_task = asyncio.create_task(comm.save(str(part_path)))
            if req.cancel_event is None:
                await asyncio.wait_for(save_task, timeout=edge_timeout)
                return

            async def _watch_cancel() -> None:
                while not save_task.done():
                    if req.cancel_event.is_set():
                        save_task.cancel()
                        return
                    await asyncio.sleep(0.1)

            watcher = asyncio.create_task(_watch_cancel())
            try:
                await asyncio.wait_for(save_task, timeout=edge_timeout)
            finally:
                watcher.cancel()
                try:
                    await watcher
                except asyncio.CancelledError:
                    pass

        try:
            try:
                asyncio.run(_save_with_cancel())
            except asyncio.CancelledError:
                raise AiCancelledError("TTS synthesis cancelled") from None
            except TimeoutError:
                raise eng_mod.TtsError(f"edge-tts timed out after {int(edge_timeout)}s") from None
            if req.cancel_event is not None and req.cancel_event.is_set():
                raise AiCancelledError("TTS synthesis cancelled")
            if not _has_nonempty_file(part_path):
                raise eng_mod.TtsError("edge-tts produced an empty audio file")
            atomic_replace(str(part_path), str(out_path))
            return out_path
        finally:
            _unlink_quiet(part_path)


class SystemTtsAdapter(TtsEngineAdapter):
    engine_id = "system"
    label = ""
    default_url = ""
    default_model = ""
    default_voice = ""
    default_chunk_chars = 900

    def fetch_voices(self, cfg: dict[str, Any], *, base_url: str = "") -> tuple[list[str], str]:
        eng_mod = _eng()
        if eng_mod.sys.platform == "darwin":
            say_bin = eng_mod._find_binary("say")
            if say_bin:
                try:
                    res = eng_mod.subprocess.run(
                        [say_bin, "-v", "?"],
                        capture_output=True, text=True, encoding="utf-8", errors="replace",
                        timeout=5, check=False,
                    )
                    if res.returncode == 0 and res.stdout:
                        names: list[str] = []
                        seen: set[str] = set()
                        for line in res.stdout.splitlines():
                            parts = line.strip().split()
                            if parts and parts[0] not in seen:
                                seen.add(parts[0])
                                names.append(parts[0])
                        if names:
                            return names, f"{len(names)} macOS say voice(s)"
                except Exception as e:
                    logger.debug("Failed to list macOS say voices: %s", e)

        if eng_mod.os.name == "nt":
            ps_bin = eng_mod._find_binary("powershell") or eng_mod._find_binary("pwsh")
            if ps_bin:
                ps_cmd = (
                    "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
                    "Add-Type -AssemblyName System.Speech; "
                    "(New-Object System.Speech.Synthesis.SpeechSynthesizer).GetInstalledVoices() "
                    "| ForEach-Object { $_.VoiceInfo.Name }"
                )
                try:
                    res = eng_mod.subprocess.run(
                        [ps_bin, "-NoProfile", "-NonInteractive", "-Command", ps_cmd],
                        stdin=eng_mod.subprocess.DEVNULL,
                        capture_output=True, text=True, encoding="utf-8", errors="replace",
                        timeout=8, check=False,
                        creationflags=getattr(eng_mod.subprocess, "CREATE_NO_WINDOW", 0),
                    )
                    if res.returncode == 0 and res.stdout:
                        names = []
                        seen = set()
                        for line in res.stdout.splitlines():
                            vname = line.strip()
                            if vname and vname not in seen:
                                seen.add(vname)
                                names.append(vname)
                        if names:
                            return names, f"{len(names)} Windows SAPI voice(s)"
                except Exception as e:
                    logger.debug("Failed to list Windows SAPI voices: %s", e)
        return [], "Voice list is not supported for this engine"

    def test_connection(self, cfg: dict[str, Any], *, ffmpeg_bin: str, ffmpeg_note: str) -> tuple[bool, str]:
        eng_mod = _eng()
        if eng_mod.sys.platform == "darwin":
            say_bin = eng_mod._find_binary("say")
            if say_bin:
                return bool(ffmpeg_bin), f"macOS say OK ({say_bin}) · {ffmpeg_note}"
            return False, f"macOS say not found · {ffmpeg_note}"
        if eng_mod.os.name == "nt":
            ps_bin = eng_mod._find_binary("powershell") or eng_mod._find_binary("pwsh")
            if ps_bin:
                return bool(ffmpeg_bin), f"Windows System.Speech OK · {ffmpeg_note}"
            return False, f"PowerShell not found · {ffmpeg_note}"
        espeak_bin = eng_mod._find_binary("espeak-ng") or eng_mod._find_binary("espeak")
        if espeak_bin:
            return bool(ffmpeg_bin), f"Linux espeak OK ({espeak_bin}) · {ffmpeg_note}"
        return False, f"espeak-ng / espeak not found · {ffmpeg_note}"

    def synthesize_chunk(self, req: TtsSynthesisRequest) -> Path:
        eng_mod = _eng()
        run_subproc = _tts_hook("_run_subprocess_cancellable", eng_mod._run_subprocess_cancellable)
        if eng_mod.sys.platform == "darwin":
            say_bin = eng_mod._find_binary("say")
            if not say_bin:
                raise eng_mod.TtsError("macOS 'say' utility not found")
            out_path = req.out_dir / f"{req.chunk_stem}.aiff"
            part_path = _chunk_part_path(out_path)
            cmd = [say_bin, "-o", str(part_path)]
            if req.eff_voice:
                cmd.extend(["-v", eng_mod._validate_cli_voice_name(req.eff_voice)])
            if abs(req.eff_speed - 1.0) > 0.02:
                cmd.extend(["-r", str(int(round(180 * req.eff_speed)))])
            try:
                res = run_subproc(cmd, stdin_bytes=req.text.encode("utf-8"), cancel_event=req.cancel_event)
                if res.returncode != 0 or not _has_nonempty_file(part_path):
                    err_txt = (res.stderr or b"").decode("utf-8", errors="replace").strip()
                    raise eng_mod.TtsError(f"macOS say failed (exit {res.returncode}): {err_txt}")
                atomic_replace(str(part_path), str(out_path))
                return out_path
            finally:
                _unlink_quiet(part_path)

        if eng_mod.os.name == "nt":
            ps_bin = eng_mod._find_binary("powershell") or eng_mod._find_binary("pwsh")
            if not ps_bin:
                raise eng_mod.TtsError("PowerShell not found for Windows System.Speech TTS")
            out_path = req.out_dir / f"{req.chunk_stem}.wav"
            part_path = _chunk_part_path(out_path)
            txt_file = req.out_dir / f"{req.chunk_stem}.txt"
            txt_file.write_text(req.text, encoding="utf-8")
            rate_val = max(-10, min(10, int(round((req.eff_speed - 1.0) * 6))))
            ps_script = (
                "Add-Type -AssemblyName System.Speech; "
                "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                "$s.Rate = [int]$env:FBC_TTS_RATE; "
                "if ($env:FBC_TTS_VOICE) { $s.SelectVoice($env:FBC_TTS_VOICE); } "
                "$s.SetOutputToWaveFile($env:FBC_TTS_OUT); "
                "$s.Speak([System.IO.File]::ReadAllText($env:FBC_TTS_TXT, [System.Text.Encoding]::UTF8)); "
                "$s.Dispose();"
            )
            ps_env = dict(os.environ)
            ps_env["FBC_TTS_RATE"] = str(rate_val)
            ps_env["FBC_TTS_VOICE"] = req.eff_voice
            ps_env["FBC_TTS_OUT"] = str(part_path)
            ps_env["FBC_TTS_TXT"] = str(txt_file)
            try:
                res = run_subproc(
                    [ps_bin, "-NoProfile", "-NonInteractive", "-Command", ps_script],
                    cancel_event=req.cancel_event,
                    env=ps_env,
                )
                if res.returncode != 0 or not _has_nonempty_file(part_path):
                    err_txt = decode_cli_output(res.stderr).strip()
                    raise eng_mod.TtsError(f"Windows System.Speech failed (exit {res.returncode}): {err_txt}")
                atomic_replace(str(part_path), str(out_path))
                return out_path
            finally:
                _unlink_quiet(txt_file)
                _unlink_quiet(part_path)

        espeak_bin = eng_mod._find_binary("espeak-ng") or eng_mod._find_binary("espeak")
        if not espeak_bin:
            raise eng_mod.TtsError("No system TTS found (install espeak-ng, piper, or configure Kokoro/Silero)")
        out_path = req.out_dir / f"{req.chunk_stem}.wav"
        part_path = _chunk_part_path(out_path)
        cmd = [espeak_bin, "-w", str(part_path)]
        if req.eff_voice:
            cmd.extend(["-v", eng_mod._validate_cli_voice_name(req.eff_voice)])
        if abs(req.eff_speed - 1.0) > 0.02:
            cmd.extend(["-s", str(int(round(165 * req.eff_speed)))])
        try:
            res = run_subproc(cmd, stdin_bytes=req.text.encode("utf-8"), cancel_event=req.cancel_event)
            if res.returncode != 0 or not _has_nonempty_file(part_path):
                err_txt = (res.stderr or b"").decode("utf-8", errors="replace").strip()
                raise eng_mod.TtsError(f"espeak failed (exit {res.returncode}): {err_txt}")
            atomic_replace(str(part_path), str(out_path))
            return out_path
        finally:
            _unlink_quiet(part_path)
