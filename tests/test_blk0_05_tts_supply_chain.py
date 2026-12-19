"""Регрессионные тесты безопасности цепочки поставок TTS (BLK0-05 / SEC-001)."""

from __future__ import annotations

import hashlib
import io
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.ai import tts_installer

_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")


def _make_fake_urlopen(onnx_bytes: bytes, cfg_bytes: bytes):
    class _FakeResp:
        def __init__(self, payload: bytes):
            self._buf = io.BytesIO(payload)
            self.headers = {"Content-Length": str(len(payload))}

        def read(self, n: int = -1) -> bytes:
            return self._buf.read(n)

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    def _fake_open(req, **_kwargs):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        if url.endswith(".onnx.json"):
            return _FakeResp(cfg_bytes)
        return _FakeResp(onnx_bytes)

    return _fake_open


class TestBlk005TtsSupplyChain(unittest.TestCase):
    def test_all_catalog_voices_have_valid_sha256_and_config_sha256(self) -> None:
        self.assertGreaterEqual(len(tts_installer.PIPER_VOICE_CATALOG), 6)
        for spec in tts_installer.PIPER_VOICE_CATALOG:
            with self.subTest(voice_id=spec.voice_id):
                self.assertRegex(spec.sha256, _HEX64_RE)
                self.assertRegex(spec.config_sha256, _HEX64_RE)

    def test_tampered_onnx_or_config_rejected_and_leaves_no_files(self) -> None:
        good_onnx = b"valid-onnx-model-payload"
        good_cfg = b'{"sample_rate": 22050}'
        spec = tts_installer.PiperVoiceSpec(
            voice_id="ru_RU-tamper-test",
            name="Tamper Test",
            lang="ru",
            quality="medium",
            size_mb=1,
            onnx_rel_path="ru/ru_RU/tamper/medium/ru_RU-tamper-test.onnx",
            config_rel_path="ru/ru_RU/tamper/medium/ru_RU-tamper-test.onnx.json",
            sha256=hashlib.sha256(good_onnx).hexdigest(),
            config_sha256=hashlib.sha256(good_cfg).hexdigest(),
        )
        # 1-byte tamper in .onnx
        with tempfile.TemporaryDirectory() as tmp:
            tampered_onnx = b"X" + good_onnx[1:]
            with (
                patch.object(tts_installer, "safe_urlopen", side_effect=_make_fake_urlopen(tampered_onnx, good_cfg)),
                self.assertRaises(tts_installer.TtsInstallerError),
            ):
                tts_installer.download_piper_voice(spec, tmp)
            self.assertEqual(list(Path(tmp).iterdir()), [])

        # 1-byte tamper in .onnx.json must also clean up newly downloaded .onnx and .part
        with tempfile.TemporaryDirectory() as tmp:
            tampered_cfg = good_cfg[:-1] + b" "
            with (
                patch.object(tts_installer, "safe_urlopen", side_effect=_make_fake_urlopen(good_onnx, tampered_cfg)),
                self.assertRaises(tts_installer.TtsInstallerError),
            ):
                tts_installer.download_piper_voice(spec, tmp)
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_unverified_custom_model_requires_explicit_allow_unverified(self) -> None:
        custom_spec = tts_installer.PiperVoiceSpec(
            voice_id="custom_unverified",
            name="Custom",
            lang="ru",
            quality="medium",
            size_mb=1,
            onnx_rel_path="ru/custom.onnx",
            config_rel_path="ru/custom.onnx.json",
            sha256="",
            config_sha256="",
        )
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(tts_installer, "safe_urlopen", side_effect=_make_fake_urlopen(b"abc", b"{}")):
                with self.assertRaises(ValueError):
                    tts_installer.download_piper_voice(custom_spec, tmp)
                installed = tts_installer.download_piper_voice(custom_spec, tmp, allow_unverified=True)
            self.assertTrue(installed.onnx_path.is_file())
            self.assertTrue(installed.config_path.is_file())

    def test_server_presets_have_no_latest_docker_tags(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for preset in tts_installer.TTS_SERVER_PRESETS:
                if not preset.compose_yaml.strip():
                    continue
                with self.subTest(preset_id=preset.preset_id):
                    dest = Path(tmp) / preset.preset_id
                    tts_installer.generate_tts_server_bundle(preset.preset_id, dest)
                    compose_text = (dest / "docker-compose.yml").read_text(encoding="utf-8")
                    self.assertNotIn(":latest", compose_text)


if __name__ == "__main__":
    unittest.main()
