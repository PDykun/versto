"""Регрессионные тесты BLK1-08: атомарная запись TTS-чанков через .part.<pid> и очистка при ошибке/отмене."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.ai import tts_engines
from core.ai.http import AiCancelledError


class TestBlk108TtsAtomicChunkWrite(unittest.TestCase):
    def test_piper_cli_cancelled_leaves_no_partial_or_final_file(self) -> None:
        def _fake_cancelled(cmd, **_kwargs):
            out_idx = cmd.index("--output_file")
            part_path = Path(cmd[out_idx + 1])
            self.assertIn(".part.", part_path.name)
            part_path.write_bytes(b"RIFF_PARTIAL")
            raise AiCancelledError("cancelled mid-write")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            model = tmp_dir / "voice.onnx"
            model.write_bytes(b"onnx")
            with (
                patch.object(tts_engines, "_find_binary", return_value="/usr/bin/piper"),
                patch.object(tts_engines, "_run_subprocess_cancellable", side_effect=_fake_cancelled),
                patch("core.ai.tts._run_subprocess_cancellable", side_effect=_fake_cancelled),
            ):
                with self.assertRaises(AiCancelledError):
                    tts_engines.synthesize_text_chunk(
                        "Привет",
                        tmp_dir,
                        "chunk_001",
                        engine="piper",
                        model=str(model),
                    )
            self.assertFalse((tmp_dir / "chunk_001.wav").exists())
            self.assertEqual([p.name for p in tmp_dir.iterdir()], ["voice.onnx"])

    def test_piper_cli_zero_byte_output_raises_and_cleans_part(self) -> None:
        def _fake_empty(cmd, **_kwargs):
            out_idx = cmd.index("--output_file")
            Path(cmd[out_idx + 1]).write_bytes(b"")
            return subprocess.CompletedProcess(cmd, 0, b"", b"")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            model = tmp_dir / "voice.onnx"
            model.write_bytes(b"onnx")
            with (
                patch.object(tts_engines, "_find_binary", return_value="/usr/bin/piper"),
                patch.object(tts_engines, "_run_subprocess_cancellable", side_effect=_fake_empty),
                patch("core.ai.tts._run_subprocess_cancellable", side_effect=_fake_empty),
            ):
                with self.assertRaises(tts_engines.TtsError):
                    tts_engines.synthesize_text_chunk(
                        "Привет",
                        tmp_dir,
                        "chunk_002",
                        engine="piper",
                        model=str(model),
                    )
            self.assertFalse((tmp_dir / "chunk_002.wav").exists())
            self.assertEqual([p.name for p in tmp_dir.iterdir()], ["voice.onnx"])

    def test_edge_tts_cli_nonzero_exit_cleans_part_and_txt(self) -> None:
        def _fake_fail(cmd, **_kwargs):
            media_idx = cmd.index("--write-media")
            part_path = Path(cmd[media_idx + 1])
            self.assertIn(".part.", part_path.name)
            part_path.write_bytes(b"ID3_CORRUPT")
            return subprocess.CompletedProcess(cmd, 1, b"", b"network error")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            with (
                patch.object(tts_engines, "_find_binary", return_value="/usr/bin/edge-tts"),
                patch.object(tts_engines, "_run_subprocess_cancellable", side_effect=_fake_fail),
                patch("core.ai.tts._run_subprocess_cancellable", side_effect=_fake_fail),
            ):
                with self.assertRaises(tts_engines.TtsError):
                    tts_engines.synthesize_text_chunk(
                        "Привет",
                        tmp_dir,
                        "chunk_003",
                        engine="edge_tts",
                    )
            self.assertEqual(list(tmp_dir.iterdir()), [])

    def test_system_say_writes_via_part_and_atomically_replaces(self) -> None:
        seen_part: list[Path] = []

        def _fake_say(cmd, **_kwargs):
            out_idx = cmd.index("-o")
            part_path = Path(cmd[out_idx + 1])
            self.assertIn(".part.", part_path.name)
            self.assertEqual(part_path.suffix, ".aiff")
            seen_part.append(part_path)
            part_path.write_bytes(b"FORM_AIFF_OK")
            return subprocess.CompletedProcess(cmd, 0, b"", b"")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            with (
                patch.object(tts_engines.sys, "platform", "darwin"),
                patch.object(tts_engines, "_find_binary", return_value="/usr/bin/say"),
                patch.object(tts_engines, "_run_subprocess_cancellable", side_effect=_fake_say),
                patch("core.ai.tts._run_subprocess_cancellable", side_effect=_fake_say),
            ):
                out = tts_engines.synthesize_text_chunk(
                    "Привет",
                    tmp_dir,
                    "chunk_004",
                    engine="system",
                )
            self.assertEqual(out, tmp_dir / "chunk_004.aiff")
            self.assertEqual(out.read_bytes(), b"FORM_AIFF_OK")
            self.assertFalse(seen_part[0].exists())

    def test_http_adapter_writes_atomically_and_rejects_empty_body(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            with patch("core.ai.tts.ai_http_bytes", return_value=(200, {"content-type": "audio/wav"}, b"RIFF_OK")):
                out = tts_engines.synthesize_text_chunk(
                    "Привет",
                    tmp_dir,
                    "chunk_005",
                    engine="kokoro",
                )
            self.assertEqual(out.read_bytes(), b"RIFF_OK")
            self.assertEqual([p.name for p in tmp_dir.iterdir()], ["chunk_005.wav"])

            with patch("core.ai.tts.ai_http_bytes", return_value=(200, {"content-type": "audio/wav"}, b"")):
                with self.assertRaises(tts_engines.TtsError):
                    tts_engines.synthesize_text_chunk(
                        "Привет",
                        tmp_dir,
                        "chunk_006",
                        engine="kokoro",
                    )
            self.assertFalse((tmp_dir / "chunk_006.wav").exists())


if __name__ == "__main__":
    unittest.main()
