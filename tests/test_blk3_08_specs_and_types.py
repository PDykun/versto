"""Regression tests for BLK3-08: declarative TTS/Image specs and QueueBookItem TypedDict."""

from __future__ import annotations

import unittest
from dataclasses import is_dataclass
from typing import get_type_hints

from core.ai.client import DEFAULT_IMAGE_URLS, IMAGE_PROVIDERS
from core.ai.tts_adapters import TTS_REGISTRY
from core.ai.tts_director import (
    DirectedSegment,
    TextBlock,
    prepare_directed_chapter_segments,
    recompute_segment_prosody,
)
from core.ai.tts_engines import (
    DEFAULT_TTS_CHUNK_CHARS,
    OPENAI_COMPAT_TTS_ENGINES,
    TTS_ENGINE_SPECS,
    TTS_ENGINES,
    TtsEngineSpec,
    get_tts_engine_spec,
)
from core.cover_ai.backends import (
    IMAGE_PROVIDER_SPECS,
    ImageProviderSpec,
    get_image_provider_spec,
)
from core.models import QueueBookItem


class TestTtsEngineSpecs(unittest.TestCase):
    def test_registry_completeness_and_order(self) -> None:
        self.assertEqual(tuple(TTS_ENGINE_SPECS.keys()), TTS_ENGINES)
        self.assertEqual(set(TTS_ENGINE_SPECS.keys()), set(TTS_REGISTRY.keys()))

    def test_spec_fields_and_invariants(self) -> None:
        valid_accent_styles = {"plus", "combining", "strip"}
        for eng_id, spec in TTS_ENGINE_SPECS.items():
            self.assertTrue(is_dataclass(spec))
            self.assertIsInstance(spec, TtsEngineSpec)
            self.assertEqual(spec.engine_id, eng_id)
            self.assertTrue(spec.label_key.startswith("settings.opt_ai_tts_"))
            self.assertIn(spec.accent_style, valid_accent_styles)
            self.assertEqual(spec.default_chunk_chars, DEFAULT_TTS_CHUNK_CHARS[eng_id])
            self.assertGreaterEqual(spec.max_parallel_workers, 1)
            self.assertGreaterEqual(spec.default_parallel_workers, 1)
            self.assertLessEqual(spec.default_parallel_workers, spec.max_parallel_workers)
            if eng_id in OPENAI_COMPAT_TTS_ENGINES:
                self.assertTrue(spec.has_base_url)
                self.assertTrue(spec.has_model_field)

    def test_specific_engine_capabilities(self) -> None:
        self.assertEqual(get_tts_engine_spec("silero").accent_style, "plus")
        self.assertEqual(get_tts_engine_spec("f5_tts").accent_style, "plus")
        self.assertTrue(get_tts_engine_spec("f5_tts").needs_terminal_punct)
        self.assertTrue(get_tts_engine_spec("f5_tts").requires_voice_clone)

        self.assertEqual(get_tts_engine_spec("qwen3_tts").accent_style, "combining")
        self.assertTrue(get_tts_engine_spec("qwen3_tts").supports_instruct)
        self.assertTrue(get_tts_engine_spec("qwen3_tts").supports_voice_clone)

        self.assertTrue(get_tts_engine_spec("chatterbox").supports_chatterbox_prosody)
        self.assertEqual(get_tts_engine_spec("xtts_v2").accent_style, "combining")
        self.assertTrue(get_tts_engine_spec("xtts_v2").needs_terminal_punct)

        self.assertTrue(get_tts_engine_spec("ollama_tts").show_ollama_lang_note)
        self.assertTrue(get_tts_engine_spec("ollama_tts").uses_atempo_speed)

        self.assertGreater(get_tts_engine_spec("kokoro").max_parallel_workers, 1)
        self.assertGreater(get_tts_engine_spec("edge_tts").max_parallel_workers, 1)
        self.assertEqual(get_tts_engine_spec("piper").max_parallel_workers, 1)
        self.assertEqual(get_tts_engine_spec("unknown_engine").accent_style, "strip")

    def test_director_uses_tts_engine_specs(self) -> None:
        seg = DirectedSegment(text="Привет мир", emotion="calm", pace="slow")
        qwen = recompute_segment_prosody(seg, engine="qwen3_tts", is_ru=True)
        self.assertTrue(bool(qwen.instruct))
        self.assertIsNone(qwen.exaggeration)

        cb = recompute_segment_prosody(seg, engine="chatterbox", is_ru=True)
        self.assertEqual(cb.instruct, "")
        self.assertIsNotNone(cb.exaggeration)
        self.assertIsNotNone(cb.cfg_weight)

        blocks = [TextBlock(index=0, kind="narration", text="За\u0301мок стоит на холме")]
        f5_segs = prepare_directed_chapter_segments(
            blocks, engine="f5_tts", lang="ru", normalize_ru=False, use_llm=False
        )
        self.assertEqual(len(f5_segs), 1)
        self.assertIn("+а", f5_segs[0].text)
        self.assertTrue(f5_segs[0].text.endswith("."))

        kokoro_segs = prepare_directed_chapter_segments(
            blocks, engine="kokoro", lang="ru", normalize_ru=False, use_llm=False
        )
        self.assertNotIn("\u0301", kokoro_segs[0].text)
        self.assertFalse(kokoro_segs[0].text.endswith("."))


class TestImageProviderSpecs(unittest.TestCase):
    def test_image_provider_specs_completeness(self) -> None:
        self.assertEqual(set(IMAGE_PROVIDER_SPECS.keys()), set(IMAGE_PROVIDERS))
        for prov_id, spec in IMAGE_PROVIDER_SPECS.items():
            self.assertTrue(is_dataclass(spec))
            self.assertIsInstance(spec, ImageProviderSpec)
            self.assertEqual(spec.provider_id, prov_id)
            self.assertEqual(spec.default_url, DEFAULT_IMAGE_URLS[prov_id])
            self.assertIn(spec.backend_kind, {"comfyui", "a1111", "openai"})
            self.assertTrue(spec.label_key.startswith("settings.opt_ai_img_"))

        self.assertTrue(get_image_provider_spec("openai_images").requires_api_key)
        self.assertFalse(get_image_provider_spec("comfyui").requires_api_key)
        self.assertTrue(get_image_provider_spec("comfyui_flux").is_flux)
        self.assertTrue(get_image_provider_spec("forge").is_forge)
        self.assertIsNone(get_image_provider_spec("nonexistent"))


class TestQueueBookItemTypedDict(unittest.TestCase):
    def test_queue_book_item_keys_and_runtime_dict_compat(self) -> None:
        hints = get_type_hints(QueueBookItem)
        required_documented_keys = {
            "item_id",
            "path",
            "archive_entry",
            "source_key",
            "display_name",
            "source_format",
            "meta",
            "orig_meta",
            "baseline_meta",
            "library_meta",
            "cover_bytes",
            "cover_mime",
            "orig_cover_bytes",
            "orig_cover_mime",
            "cover_modified",
            "content_modified",
            "cleaned_xml_path",
            "clean_summary",
            "xml",
            "warnings",
            "status",
            "status_error",
            "converted_outputs",
            "is_duplicate",
            "is_comic",
            "comic_manga",
            "page_count",
        }
        self.assertTrue(required_documented_keys.issubset(set(hints.keys())))
        item: QueueBookItem = {"item_id": "1", "path": "/tmp/book.fb2", "meta": {"title": "Test"}}
        self.assertIsInstance(item, dict)
        self.assertEqual(item["item_id"], "1")


if __name__ == "__main__":
    unittest.main()
