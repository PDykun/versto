import inspect
import unittest
from pathlib import Path

import core.updater as updater
import core.web_article as web_article
import core.web_articles as web_articles
from core.ai import tts_adapters, tts_engines

ROOT = Path(__file__).resolve().parent.parent


class TestBlk308ModularArchitecture(unittest.TestCase):
    def test_all_decomposed_modules_under_800_lines(self):
        targets = [
            ROOT / "core" / "web_article.py",
            ROOT / "core" / "web_articles" / "__init__.py",
            ROOT / "core" / "web_articles" / "models.py",
            ROOT / "core" / "web_articles" / "http_fetch.py",
            ROOT / "core" / "web_articles" / "extractor.py",
            ROOT / "core" / "web_articles" / "media_fetcher.py",
            ROOT / "core" / "web_articles" / "cover_renderer.py",
            ROOT / "core" / "web_articles" / "fb2_builder.py",
            ROOT / "core" / "web_articles" / "library_store.py",
            ROOT / "core" / "ai" / "tts_engines.py",
            ROOT / "core" / "ai" / "tts_adapters_base.py",
            ROOT / "core" / "ai" / "tts_adapters.py",
            ROOT / "core" / "ai" / "tts_local_adapters.py",
        ]
        for path in targets:
            self.assertTrue(path.is_file(), f"Missing module: {path}")
            line_count = len(path.read_text(encoding="utf-8").splitlines())
            self.assertLess(line_count, 800, f"{path.name} has {line_count} lines (>= 800)")

    def test_web_article_facade_reexports_and_reuses_updater_ssl_context(self):
        self.assertIs(web_article._build_ssl_context, updater._build_ssl_context)
        for name in web_articles.__all__:
            self.assertTrue(hasattr(web_article, name), f"Facade missing {name}")
            self.assertIs(getattr(web_article, name), getattr(web_articles, name))

    def test_tts_registry_generates_engine_maps_consistently(self):
        self.assertEqual(len(tts_engines.TTS_REGISTRY), 10)
        self.assertEqual(tts_engines.TTS_ENGINES, tuple(tts_engines.TTS_REGISTRY.keys()))
        for eng_id, adapter in tts_engines.TTS_REGISTRY.items():
            self.assertIsInstance(adapter, tts_adapters.TtsEngineAdapter)
            self.assertEqual(adapter.engine_id, eng_id)
            self.assertEqual(tts_engines.DEFAULT_TTS_URLS[eng_id], adapter.default_url)
            self.assertEqual(tts_engines.DEFAULT_TTS_MODELS[eng_id], adapter.default_model)
            self.assertEqual(tts_engines.DEFAULT_TTS_VOICES[eng_id], adapter.default_voice)
            self.assertEqual(tts_engines.DEFAULT_TTS_CHUNK_CHARS[eng_id], adapter.default_chunk_chars)
            self.assertTrue(callable(adapter.fetch_voices))
            self.assertTrue(callable(adapter.test_connection))
            self.assertTrue(callable(adapter.synthesize_chunk))

        expected_compat = tuple(
            k for k, a in tts_engines.TTS_REGISTRY.items() if a.is_openai_compat
        )
        self.assertEqual(tts_engines.OPENAI_COMPAT_TTS_ENGINES, expected_compat)
        self.assertFalse(inspect.isabstract(type(tts_engines.TTS_REGISTRY["kokoro"])))


if __name__ == "__main__":
    unittest.main()
