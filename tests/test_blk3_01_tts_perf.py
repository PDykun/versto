"""Regression tests for BLK3-01 (book-level PiperSession, in-memory PCM micro-fade, HTTP TTS concurrency)."""

from __future__ import annotations

import array
import io
import subprocess
import tempfile
import threading
import time
import unittest
import wave
from pathlib import Path
from unittest import mock

from core.ai import tts, tts_audio, tts_engines
from core.ai.http import AiCancelledError


def _make_fb2_with_chapters(n_chapters: int) -> bytes:
    sections = []
    for i in range(1, n_chapters + 1):
        sections.append(
            f"<section><title><p>Глава {i}</p></title>"
            f"<p>Первое предложение главы {i}.</p>"
            f"<p>Второе предложение главы {i}.</p></section>"
        )
    xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0">'
        "<description><title-info>"
        "<author><first-name>Иван</first-name><last-name>Тестов</last-name></author>"
        "<book-title>Тестовая книга</book-title><lang>ru</lang>"
        "</title-info></description>"
        f"<body>{''.join(sections)}</body>"
        "</FictionBook>"
    )
    return xml.encode("utf-8")


def _write_const_wav(path: Path, *, amplitude: int = 10000, duration_ms: int = 100, sample_rate: int = 24000) -> Path:
    n_frames = int(round(sample_rate * (duration_ms / 1000.0)))
    samples = array.array("h", [amplitude] * n_frames)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(samples.tobytes())
    return path


class TestBlk301TtsPerf(unittest.TestCase):
    def test_piper_session_reused_across_five_chapters(self) -> None:
        xml_bytes = _make_fb2_with_chapters(5)
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            model_file = tmp / "voice.onnx"
            model_file.write_bytes(b"onnx")
            out_m4b = tmp / "book.m4b"

            enter_count = 0
            exit_count = 0
            seen_sessions: list[object] = []

            class FakePiperSession:
                def __init__(self, model_path, *, speed=1.0, piper_bin="", timeout=180.0):
                    self.model_path = model_path
                    self.speed = speed
                    self.piper_bin = piper_bin

                def __enter__(self):
                    nonlocal enter_count
                    enter_count += 1
                    return self

                def __exit__(self, *_exc):
                    nonlocal exit_count
                    exit_count += 1

            def fake_synth(text, out_dir, chunk_stem, **kwargs):
                seen_sessions.append(kwargs.get("piper_session"))
                p = Path(out_dir) / f"{chunk_stem}.wav"
                return _write_const_wav(p, amplitude=5000, duration_ms=100)

            def fake_run_subproc(cmd, **kwargs):
                # Last arg is output path (chapter wav or tmp m4b)
                target = Path(cmd[-1])
                if target.suffix.lower() == ".wav":
                    _write_const_wav(target, amplitude=5000, duration_ms=100)
                else:
                    target.write_bytes(b"M4B_DATA")
                return subprocess.CompletedProcess(cmd, 0, b"", b"")

            with (
                mock.patch.object(tts, "find_ffmpeg_binary", return_value="/usr/bin/ffmpeg"),
                mock.patch.object(tts, "find_ffprobe_binary", return_value=""),
                mock.patch.object(tts, "_find_binary", return_value="/usr/bin/piper"),
                mock.patch.object(tts, "PiperSession", FakePiperSession),
                mock.patch.object(tts, "synthesize_text_chunk", side_effect=fake_synth),
                mock.patch.object(tts, "_run_subprocess_cancellable", side_effect=fake_run_subproc),
            ):
                res = tts.export_book_to_m4b(
                    xml_bytes,
                    out_m4b,
                    engine="piper",
                    model=str(model_file),
                    use_cover_studio_if_missing=False,
                    resume=False,
                )

            self.assertEqual(enter_count, 1)
            self.assertEqual(exit_count, 1)
            self.assertEqual(len(res.chapters), 5)
            self.assertEqual(len(seen_sessions), 5)
            self.assertEqual(len({id(s) for s in seen_sessions}), 1)
            self.assertIsNotNone(seen_sessions[0])

    def test_piper_session_auto_restarts_once_on_broken_pipe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            model_file = tmp / "voice.onnx"
            model_file.write_bytes(b"onnx")
            out_wav = tmp / "chunk.wav"

            sess = tts_engines.PiperSession(model_file, piper_bin="/usr/bin/piper")
            start_calls = 0

            class BrokenStdin:
                def write(self, _data: bytes) -> int:
                    raise BrokenPipeError("pipe broken")

                def flush(self) -> None:
                    pass

                def close(self) -> None:
                    pass

            class WorkingStdin(io.BytesIO):
                def write(self, data: bytes) -> int:
                    _write_const_wav(out_wav, amplitude=3000, duration_ms=80)
                    sess._stdout_queue.put(str(out_wav))
                    return len(data)

            class FakeProc:
                def __init__(self, broken: bool) -> None:
                    self.stdin = BrokenStdin() if broken else WorkingStdin()
                    self.stdout = None
                    self.stderr = None
                    self.returncode = None

                def poll(self):
                    return self.returncode

            def fake_start() -> None:
                nonlocal start_calls
                start_calls += 1
                sess._stdout_queue = tts_engines.queue.Queue()
                sess._stderr_chunks.clear()
                sess._proc = FakeProc(broken=(start_calls == 1))

            with (
                mock.patch.object(sess, "_start", side_effect=fake_start),
                mock.patch.object(tts_engines, "terminate_process_tree"),
            ):
                result = sess.synthesize("Привет", out_wav)
                sess.close()

            self.assertEqual(result, out_wav)
            self.assertEqual(start_calls, 2)
            self.assertTrue(out_wav.is_file())

    def test_in_memory_pcm_micro_fade_ramps_and_skips_ffmpeg(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            src = _write_const_wav(tmp / "raw.wav", amplitude=10000, duration_ms=100, sample_rate=24000)
            dst = tmp / "faded.wav"

            with (
                mock.patch.object(tts_audio, "_run_subprocess_cancellable", side_effect=AssertionError("ffmpeg called")),
                mock.patch.object(subprocess, "Popen", side_effect=AssertionError("Popen called")),
            ):
                out = tts_audio._postprocess_chunk_audio(
                    src,
                    dst,
                    ffmpeg_bin="/usr/bin/ffmpeg",
                    atempo_speed=1.0,
                    apply_micro_fade=True,
                )

            self.assertEqual(out, dst)
            self.assertTrue(dst.is_file())

            with wave.open(str(dst), "rb") as wf:
                self.assertEqual(wf.getnchannels(), 1)
                self.assertEqual(wf.getsampwidth(), 2)
                self.assertEqual(wf.getframerate(), 24000)
                raw = wf.readframes(wf.getnframes())
            samples = array.array("h")
            samples.frombytes(raw)
            self.assertEqual(len(samples), 2400)  # 100 ms @ 24 kHz

            # Fade-in over first 15 ms = 360 frames
            self.assertEqual(samples[0], 0)
            self.assertGreater(samples[180], 4500)
            self.assertLess(samples[180], 5500)
            self.assertEqual(samples[360], 10000)

            # Mid-section untouched
            self.assertEqual(samples[1200], 10000)

            # Fade-out over last 12 ms = 288 frames
            self.assertEqual(samples[-1], 0)
            self.assertGreater(samples[-144], 4500)
            self.assertLess(samples[-144], 5500)
            self.assertEqual(samples[-289], 10000)

    def test_http_tts_concurrency_preserves_segment_order(self) -> None:
        xml_bytes = _make_fb2_with_chapters(1)
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            out_m4b = tmp / "book.m4b"
            merged_stems: list[str] = []

            def fake_synth(text, out_dir, chunk_stem, **kwargs):
                # Make earlier chunk slower so completion order is reversed vs segment order
                if chunk_stem.endswith("0001"):
                    time.sleep(0.05)
                p = Path(out_dir) / f"{chunk_stem}.wav"
                return _write_const_wav(p, amplitude=4000, duration_ms=80)

            def fake_merge(chunk_entries, ch_wav, **kwargs):
                merged_stems.extend(p.stem for p, _pause in chunk_entries)
                return _write_const_wav(ch_wav, amplitude=4000, duration_ms=160)

            def fake_mux(chapter_wavs, meta, dest, **kwargs):
                dest.write_bytes(b"M4B")
                return [tts.AudiobookChapter(index=1, title="Глава 1", start_ms=0, end_ms=160)], 160

            with (
                mock.patch.object(tts, "find_ffmpeg_binary", return_value="/usr/bin/ffmpeg"),
                mock.patch.object(tts, "find_ffprobe_binary", return_value=""),
                mock.patch.object(tts, "split_text_for_tts", return_value=["Часть 1", "Часть 2", "Часть 3"]),
                mock.patch.object(tts, "synthesize_text_chunk", side_effect=fake_synth),
                mock.patch.object(tts, "_merge_chapter_wav", side_effect=fake_merge),
                mock.patch.object(tts, "_mux_audiobook_m4b", side_effect=fake_mux),
            ):
                tts.export_book_to_m4b(
                    xml_bytes,
                    out_m4b,
                    engine="kokoro",
                    tts_workers=2,
                    use_cover_studio_if_missing=False,
                    resume=False,
                )

            self.assertEqual(merged_stems, ["ch0001_part0001", "ch0001_part0002", "ch0001_part0003"])

    def test_http_tts_concurrency_honors_cancel_event(self) -> None:
        xml_bytes = _make_fb2_with_chapters(1)
        cancel_ev = threading.Event()
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            out_m4b = tmp / "book.m4b"

            def fake_synth(text, out_dir, chunk_stem, **kwargs):
                cancel_ev.set()
                p = Path(out_dir) / f"{chunk_stem}.wav"
                return _write_const_wav(p, amplitude=4000, duration_ms=80)

            with (
                mock.patch.object(tts, "find_ffmpeg_binary", return_value="/usr/bin/ffmpeg"),
                mock.patch.object(tts, "find_ffprobe_binary", return_value=""),
                mock.patch.object(tts, "split_text_for_tts", return_value=["A", "B", "C", "D"]),
                mock.patch.object(tts, "synthesize_text_chunk", side_effect=fake_synth),
            ):
                with self.assertRaises(AiCancelledError):
                    tts.export_book_to_m4b(
                        xml_bytes,
                        out_m4b,
                        engine="edge_tts",
                        tts_workers=2,
                        use_cover_studio_if_missing=False,
                        resume=False,
                        cancel_event=cancel_ev,
                    )


if __name__ == "__main__":
    unittest.main()
