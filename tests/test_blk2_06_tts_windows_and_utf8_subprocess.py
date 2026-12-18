import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import fb2cng_local
from core.ai import tts_audio, tts_engines


class TestWindowsTtsAndUtf8Subprocess(unittest.TestCase):
    def test_fetch_tts_voices_windows_sapi(self):
        fake_res = subprocess.CompletedProcess(
            ["powershell"],
            0,
            stdout="Microsoft Irina Desktop\r\nMicrosoft David Desktop\r\nMicrosoft Irina Desktop\r\n",
            stderr="",
        )
        captured = {}

        def _fake_run(cmd, **kwargs):
            captured["cmd"] = cmd
            captured["kwargs"] = kwargs
            return fake_res

        with (
            patch.object(tts_engines.sys, "platform", "win32"),
            patch.object(tts_engines.os, "name", "nt"),
            patch.object(tts_engines, "_find_binary", return_value="C:\\Windows\\System32\\powershell.exe"),
            patch.object(tts_engines.subprocess, "run", side_effect=_fake_run),
        ):
            voices, note = tts_engines.fetch_tts_voices(engine="system")

        self.assertEqual(voices, ["Microsoft Irina Desktop", "Microsoft David Desktop"])
        self.assertIn("2 Windows SAPI", note)
        self.assertEqual(captured["kwargs"].get("encoding"), "utf-8")
        self.assertEqual(captured["kwargs"].get("errors"), "replace")

    def test_synthesize_text_chunk_windows_cleans_up_txt_on_error(self):
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td)
            fake_res = subprocess.CompletedProcess(["powershell"], 1, b"", b"SAPI error")
            with (
                patch.object(tts_engines.sys, "platform", "win32"),
                patch.object(tts_engines.os, "name", "nt"),
                patch.object(tts_engines, "_find_binary", return_value="powershell.exe"),
                patch.object(tts_engines, "_tts_hook", side_effect=lambda _name, default: default),
                patch.object(tts_engines, "_run_subprocess_cancellable", return_value=fake_res),
            ):
                with self.assertRaises(tts_engines.TtsError):
                    tts_engines.synthesize_text_chunk(
                        "Привет мир",
                        out_dir,
                        "chunk_001",
                        engine="system",
                    )

            self.assertFalse((out_dir / "chunk_001.txt").exists())

    def test_measure_audio_duration_ms_passes_utf8_encoding(self):
        captured = {}

        def _fake_run(cmd, **kwargs):
            captured["kwargs"] = kwargs
            return subprocess.CompletedProcess(cmd, 0, stdout="1.25\n", stderr="")

        with patch.object(tts_audio.subprocess, "run", side_effect=_fake_run):
            dur = tts_audio.measure_audio_duration_ms(Path("/tmp/nonexistent.mp3"), ffprobe_bin="ffprobe")

        self.assertEqual(dur, 1250)
        self.assertEqual(captured["kwargs"].get("encoding"), "utf-8")
        self.assertEqual(captured["kwargs"].get("errors"), "replace")

    def test_inspect_fbc_binary_passes_utf8_encoding(self):
        with tempfile.TemporaryDirectory() as td:
            fake_bin = Path(td) / "fbc"
            fake_bin.write_bytes(b"#!/bin/sh\n")
            captured = {}

            def _fake_run(cmd, **kwargs):
                captured["kwargs"] = kwargs
                return subprocess.CompletedProcess(
                    cmd,
                    0,
                    stdout="fbc version v2.1.1 (go1.22.0): abcdef1",
                    stderr="",
                )

            with patch.object(fb2cng_local.subprocess, "run", side_effect=_fake_run):
                info = fb2cng_local.inspect_fbc_binary(str(fake_bin), require_trusted_hash=False)

            self.assertTrue(info["is_fb2cng"])
            self.assertEqual(captured["kwargs"].get("encoding"), "utf-8")
            self.assertEqual(captured["kwargs"].get("errors"), "replace")


if __name__ == "__main__":
    unittest.main()
