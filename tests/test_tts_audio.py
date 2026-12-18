"""Прямые unit-тесты аудио-утилит и FFmpeg/M4B сборки (core/ai/tts_audio.py)."""

from __future__ import annotations

import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from core.ai.tts_audio import (
    _build_atempo_filter,
    _escape_concat_path,
    _escape_ffmetadata_val,
    _merge_chapter_wav,
    _mux_audiobook_m4b,
    _postprocess_chunk_audio,
    _resolve_audiobook_cover,
    build_ffmetadata,
    make_silence_wav,
    measure_audio_duration_ms,
    prune_tts_resume_cache,
)
from core.ai.tts_engines import TtsError
from core.ai.xray import ChapterChunk


class TestTtsAudio(unittest.TestCase):
    def test_make_silence_wav_and_measure_duration(self):
        with tempfile.TemporaryDirectory() as tmp:
            wav_path = Path(tmp) / "silence.wav"
            make_silence_wav(wav_path, duration_ms=450, sample_rate=24000)
            self.assertTrue(wav_path.is_file())
            dur = measure_audio_duration_ms(wav_path)
            self.assertGreaterEqual(dur, 440)
            self.assertLessEqual(dur, 460)

    def test_measure_audio_duration_ffprobe_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            mp3_path = Path(tmp) / "clip.mp3"
            mp3_path.write_bytes(b"fake")
            fake_proc = subprocess.CompletedProcess(["ffprobe"], 0, stdout="3.25\n", stderr="")
            with patch("core.ai.tts_audio.subprocess.run", return_value=fake_proc):
                dur = measure_audio_duration_ms(mp3_path, ffprobe_bin="/usr/bin/ffprobe")
            self.assertEqual(dur, 3250)

            with patch("core.ai.tts_audio._tts_hook", return_value=lambda: ""):
                self.assertEqual(measure_audio_duration_ms(mp3_path), 1000)

    def test_ffmetadata_escaping_and_chapters(self):
        self.assertEqual(_escape_ffmetadata_val("a=b;c#d\ne"), r"a\=b\;c\#d e")
        meta = {
            "title": "Книга = 1",
            "first": "Иван",
            "last": "Иванов",
            "series": "Цикл;А",
            "genres": ["sf", "fantasy"],
        }
        txt = build_ffmetadata(meta, [("Глава #1", 0, 1500), ("Глава 2", 1500, 3200)])
        self.assertTrue(txt.startswith(";FFMETADATA1\n"))
        self.assertIn(r"title=Книга \= 1", txt)
        self.assertIn("artist=Иван Иванов", txt)
        self.assertIn("media_type=2", txt)
        self.assertIn("[CHAPTER]", txt)
        self.assertIn(r"title=Глава \#1", txt)
        self.assertIn("END=3200", txt)

    def test_atempo_and_concat_escape(self):
        self.assertEqual(_build_atempo_filter(1.0), "")
        self.assertEqual(_build_atempo_filter(1.005), "")
        self.assertEqual(_build_atempo_filter(1.25), "atempo=1.250")
        self.assertEqual(_build_atempo_filter(3.5), "atempo=2.000")
        self.assertEqual(_build_atempo_filter(0.1), "atempo=0.500")
        escaped = _escape_concat_path(Path("/tmp/a'b.wav"))
        self.assertIn("'\\''", escaped)

    def test_postprocess_chunk_audio_noop_success_and_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = make_silence_wav(Path(tmp) / "in.wav", duration_ms=300)
            dst = Path(tmp) / "out.wav"
            # No filters -> returns src directly
            self.assertEqual(_postprocess_chunk_audio(src, dst, ffmpeg_bin="ffmpeg"), src)

            captured_cmds = []

            def _fake_ok(cmd, **_kwargs):
                captured_cmds.append(cmd)
                Path(cmd[-1]).write_bytes(b"WAV")
                return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")

            with patch("core.ai.tts_audio._tts_hook", side_effect=lambda name, default: _fake_ok if name == "_run_subprocess_cancellable" else default):
                res = _postprocess_chunk_audio(
                    src, dst, ffmpeg_bin="ffmpeg", atempo_speed=1.2, apply_micro_fade=True
                )
            self.assertEqual(res, dst)
            af_val = captured_cmds[0][captured_cmds[0].index("-af") + 1]
            self.assertIn("atempo=1.200", af_val)
            self.assertIn("afade=t=in", af_val)
            self.assertIn("afade=t=out", af_val)

            def _fake_fail(cmd, **_kwargs):
                return subprocess.CompletedProcess(cmd, 1, stdout=b"", stderr=b"bad filter")

            with (
                patch("core.ai.tts_audio._tts_hook", side_effect=lambda name, default: _fake_fail if name == "_run_subprocess_cancellable" else default),
                self.assertRaises(TtsError),
            ):
                _postprocess_chunk_audio(src, Path(tmp) / "fail.wav", ffmpeg_bin="ffmpeg", atempo_speed=1.5)

    def test_resolve_audiobook_cover_precedence(self):
        cov, used_studio = _resolve_audiobook_cover(
            b"<FictionBook/>", {}, {}, cover_bytes=b"RAWJPG", use_cover_studio_if_missing=True, fonts_dir=None
        )
        self.assertEqual(cov, b"RAWJPG")
        self.assertFalse(used_studio)

        with patch("core.ai.tts_audio.extract_cover_from_fb2", return_value=(b"FB2COV", "image/jpeg")):
            cov2, used2 = _resolve_audiobook_cover(
                b"<FictionBook/>", {}, {}, cover_bytes=None, use_cover_studio_if_missing=True, fonts_dir=None
            )
        self.assertEqual(cov2, b"FB2COV")
        self.assertFalse(used2)

        with (
            patch("core.ai.tts_audio.extract_cover_from_fb2", return_value=(None, "")),
            patch("core.cover_studio.render_cover_bytes", return_value=b"STUDIOJPG"),
        ):
            cov3, used3 = _resolve_audiobook_cover(
                b"<FictionBook/>", {"title": "T"}, {}, cover_bytes=None, use_cover_studio_if_missing=True, fonts_dir=None
            )
        self.assertEqual(cov3, b"STUDIOJPG")
        self.assertTrue(used3)

    def test_prune_tts_resume_cache_age_size_and_exclusions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old_dir = root / "old_job"
            old_dir.mkdir()
            (old_dir / "a.wav").write_bytes(b"x" * 100)
            old_ts = time.time() - 10 * 86400
            os.utime(old_dir, (old_ts, old_ts))

            active_dir = root / "active_job"
            active_dir.mkdir()
            (active_dir / "b.wav").write_bytes(b"y" * 100)
            os.utime(active_dir, (old_ts, old_ts))

            mid_dir = root / "mid_job"
            mid_dir.mkdir()
            (mid_dir / "c.wav").write_bytes(b"z" * 200)
            os.utime(mid_dir, (time.time() - 60, time.time() - 60))

            new_dir = root / "new_job"
            new_dir.mkdir()
            (new_dir / "d.wav").write_bytes(b"w" * 100)

            removed = prune_tts_resume_cache(
                root, max_age_days=7.0, max_total_bytes=150, exclude_dir=active_dir
            )
            self.assertIn(old_dir, removed)
            self.assertIn(mid_dir, removed)
            self.assertTrue(active_dir.is_dir())
            self.assertTrue(new_dir.is_dir())

    def test_merge_chapter_wav_and_mux_m4b_with_loudnorm_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            w1 = make_silence_wav(tmp_dir / "c1.wav", duration_ms=150)
            w2 = make_silence_wav(tmp_dir / "c2.wav", duration_ms=150)
            sil = make_silence_wav(tmp_dir / "sil.wav", duration_ms=50)

            # Single wav shortcut
            merged_single = _merge_chapter_wav(
                [(w1, 100)],
                tmp_dir / "out_single.wav",
                tmp_dir=tmp_dir,
                idx=1,
                ffmpeg_bin="ffmpeg",
                eff_engine="edge_tts",
                eff_mode="standard",
                eff_speed=1.0,
                get_silence_wav=lambda _ms: sil,
                cancel_event=None,
            )
            self.assertEqual(merged_single, w1)

            # Multi-chunk merge
            def _fake_merge(cmd, **_kwargs):
                Path(cmd[-1]).write_bytes(b"MERGED")
                return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")

            with patch("core.ai.tts_audio._tts_hook", return_value=_fake_merge):
                merged = _merge_chapter_wav(
                    [(w1, 100), (w2, 0)],
                    tmp_dir / "out_multi.wav",
                    tmp_dir=tmp_dir,
                    idx=2,
                    ffmpeg_bin="ffmpeg",
                    eff_engine="edge_tts",
                    eff_mode="professional",
                    eff_speed=1.0,
                    get_silence_wav=lambda _ms: sil,
                    cancel_event=None,
                )
            self.assertEqual(merged, tmp_dir / "out_multi.wav")

            # M4B mux: loudnorm fails on attempt 1, succeeds without loudnorm on attempt 2
            attempts = []

            def _fake_mux(cmd, **_kwargs):
                attempts.append(list(cmd))
                if len(attempts) == 1:
                    return subprocess.CompletedProcess(cmd, 1, stdout=b"", stderr=b"loudnorm fail")
                Path(cmd[-1]).write_bytes(b"M4BDATA")
                return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")

            dest = tmp_dir / "book.m4b"
            ch = ChapterChunk(index=1, title="Ch 1", text="Hello", char_offset=0)
            with patch("core.ai.tts_audio._tts_hook", return_value=_fake_mux):
                chapters, total_ms = _mux_audiobook_m4b(
                    [(ch, w1, 150)],
                    {"title": "Book"},
                    dest,
                    tmp_dir=tmp_dir,
                    ffmpeg_bin="ffmpeg",
                    eff_bitrate="64k",
                    eff_loudnorm=True,
                    eff_cover=b"JPG",
                    cancel_event=None,
                )
            self.assertEqual(len(attempts), 2)
            self.assertIn("-af", attempts[0])
            self.assertNotIn("-af", attempts[1])
            self.assertEqual(len(chapters), 1)
            self.assertEqual(total_ms, 150)
            self.assertEqual(dest.read_bytes(), b"M4BDATA")


if __name__ == "__main__":
    unittest.main()
