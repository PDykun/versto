"""Регрессионные тесты BLK1-09: очистка чанк-WAV после склейки главы и prune_tts_resume_cache."""

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import core.ai.tts as tts
from core.ai.tts_audio import make_silence_wav, prune_tts_resume_cache
from core.ai.tts_engines import AudiobookChapter

_SAMPLE_FB2 = (
    b'<?xml version="1.0" encoding="utf-8"?>'
    b'<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0">'
    b"<description><title-info>"
    b"<book-title>Test Book</book-title><lang>ru</lang>"
    b"</title-info></description>"
    b"<body><section><title><p>Chapter 1</p></title>"
    b"<p>First sentence of the chapter.</p>"
    b"<p>Second sentence of the chapter.</p>"
    b"</section></body></FictionBook>"
)


class TestBlk109TtsDiskCleanup(unittest.TestCase):
    def test_prune_tts_resume_cache_by_age_size_and_exclude(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            now = time.time()

            old_dir = root / "job_old"
            old_dir.mkdir()
            (old_dir / "chapter_0001.wav").write_bytes(b"x" * 100)
            old_ts = now - 10 * 86400
            os.utime(old_dir, (old_ts, old_ts))

            mid_dir = root / "job_mid"
            mid_dir.mkdir()
            (mid_dir / "chapter_0001.wav").write_bytes(b"y" * 500)
            mid_ts = now - 2 * 86400
            os.utime(mid_dir, (mid_ts, mid_ts))

            new_dir = root / "job_new"
            new_dir.mkdir()
            (new_dir / "chapter_0001.wav").write_bytes(b"z" * 500)
            os.utime(new_dir, (now, now))

            active_dir = root / "job_active"
            active_dir.mkdir()
            (active_dir / "chapter_0001.wav").write_bytes(b"a" * 1000)
            very_old_ts = now - 20 * 86400
            os.utime(active_dir, (very_old_ts, very_old_ts))

            removed = prune_tts_resume_cache(
                root,
                max_age_days=7,
                max_total_bytes=600,
                exclude_dir=active_dir,
            )
            removed_names = {p.name for p in removed}

            self.assertEqual(removed_names, {"job_old", "job_mid"})
            self.assertFalse(old_dir.exists())
            self.assertFalse(mid_dir.exists())
            self.assertTrue(new_dir.exists())
            self.assertTrue(active_dir.exists())

    def test_export_book_to_m4b_deletes_chunk_wavs_after_chapter_merge(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_m4b = Path(tmp) / "out.m4b"
            observed_during_mux: list[str] = []

            def _fake_synth(_text, out_dir, stem, **_kwargs):
                wav_path = Path(out_dir) / f"{stem}.wav"
                return make_silence_wav(wav_path, duration_ms=100)

            def _fake_merge(_entries, ch_wav, **_kwargs):
                return make_silence_wav(Path(ch_wav), duration_ms=200)

            def _fake_mux(chapter_wavs, _meta, dest, *, tmp_dir, **_kwargs):
                observed_during_mux.extend(sorted(p.name for p in Path(tmp_dir).iterdir()))
                Path(dest).write_bytes(b"fake-m4b")
                return [AudiobookChapter(index=1, title="Chapter 1", start_ms=0, end_ms=200)], 200

            with (
                patch.object(tts, "find_ffmpeg_binary", return_value="/usr/bin/ffmpeg"),
                patch.object(tts, "find_ffprobe_binary", return_value=""),
                patch.object(tts, "synthesize_text_chunk", side_effect=_fake_synth),
                patch.object(tts, "_merge_chapter_wav", side_effect=_fake_merge),
                patch.object(tts, "_mux_audiobook_m4b", side_effect=_fake_mux),
                patch.object(tts, "split_text_for_tts", return_value=["Chunk 1", "Chunk 2"]),
            ):
                res = tts.export_book_to_m4b(
                    _SAMPLE_FB2,
                    out_m4b,
                    engine="kokoro",
                    use_cover_studio_if_missing=False,
                    resume=False,
                )

            self.assertTrue(res.output_path.is_file())
            self.assertFalse(any(name.startswith("ch0001_part") for name in observed_during_mux))
            self.assertIn("chapter_0001.wav", observed_during_mux)


if __name__ == "__main__":
    unittest.main()
