"""Регрессионные тесты производительности TTS/AI-пайплайна (BLK3-05 / PERF-007)."""

from __future__ import annotations

import base64
import http.client
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.ai import http as ai_http
from core.ai import tts_director, tts_engines
from core.ai.cache import AiCache
from core.ai.tts_director import TextBlock, _analyze_blocks_with_llm
from core.ai.tts_engines import PiperSession
from core.ai.tts_voices import VoiceProfile, encode_profile_wav_base64


def _make_url(scheme: str, netloc: str, path: str) -> str:
    return f"{scheme}://{netloc}{path}"


class _FakeSock:
    def settimeout(self, _timeout: float) -> None:
        return


class _FakeResponse:
    def __init__(self, status: int, body: bytes, headers: list[tuple[str, str]] | None = None, *, will_close: bool = False):
        self.status = status
        self.reason = "OK" if status < 400 else "ERR"
        self._buf = io.BytesIO(body)
        self._headers = list(headers or [("Content-Type", "application/json"), ("Connection", "keep-alive")])
        self.will_close = will_close

    def getheaders(self) -> list[tuple[str, str]]:
        return list(self._headers)

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)


class TestBlk305TtsPerf(unittest.TestCase):
    def setUp(self) -> None:
        encode_profile_wav_base64.cache_clear()
        ai_http.close_ai_http_pool()

    def tearDown(self) -> None:
        ai_http.close_ai_http_pool()

    def test_encode_profile_wav_base64_reads_disk_once_across_100_chunks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wav_path = Path(tmp) / "ref.wav"
            wav_bytes = b"RIFF" + b"\x00" * 64
            wav_path.write_bytes(wav_bytes)
            profile = VoiceProfile(slug="speaker", name="Speaker", wav_path=wav_path)

            read_calls = 0
            orig_read_bytes = Path.read_bytes

            def _counting_read_bytes(p: Path) -> bytes:
                nonlocal read_calls
                read_calls += 1
                return orig_read_bytes(p)

            with patch.object(Path, "read_bytes", _counting_read_bytes):
                expected = base64.b64encode(wav_bytes).decode("ascii")
                for _ in range(100):
                    self.assertEqual(encode_profile_wav_base64(profile), expected)

            self.assertEqual(read_calls, 1)

            # При изменении файла кэш автоматически инвалидируется по (mtime_ns, size)
            new_bytes = b"RIFF" + b"\x01" * 96
            wav_path.write_bytes(new_bytes)
            self.assertEqual(
                encode_profile_wav_base64(profile),
                base64.b64encode(new_bytes).decode("ascii"),
            )

    def test_ai_http_pool_reuses_keep_alive_and_retries_remote_disconnected(self) -> None:
        created_conns = 0
        fail_next_getresponse = False

        class _FakeConn:
            def __init__(self, host, port=None, timeout=None, allow_private=False):
                nonlocal created_conns
                created_conns += 1
                self.host = host
                self.port = port
                self.timeout = timeout
                self.allow_private = allow_private
                self.sock: _FakeSock | None = None
                self._req_count = 0

            def request(self, method, path, body=None, headers=None):
                if self.sock is None:
                    self.sock = _FakeSock()
                self._req_count += 1

            def getresponse(self):
                nonlocal fail_next_getresponse
                if fail_next_getresponse:
                    fail_next_getresponse = False
                    raise http.client.RemoteDisconnected("peer closed idle keep-alive socket")
                return _FakeResponse(200, json.dumps({"ok": True, "n": self._req_count}).encode("utf-8"))

            def close(self):
                self.sock = None

        url = _make_url("http", "127.0.0.1:8880", "/health")
        with patch.object(ai_http, "_PinnedIPHTTPConnection", _FakeConn):
            for _ in range(5):
                status, _hdrs, raw = ai_http.ai_http_bytes(url, allow_local=True, timeout=5.0)
                self.assertEqual(status, 200)
                self.assertTrue(json.loads(raw.decode("utf-8"))["ok"])
            # Все 5 запросов переиспользовали 1 Keep-Alive соединение
            self.assertEqual(created_conns, 1)

            # При обрыве переиспользованного сокета выполняется 1 прозрачный ретрай на новом соединении
            fail_next_getresponse = True
            status, _hdrs, raw = ai_http.ai_http_bytes(url, allow_local=True, timeout=5.0)
            self.assertEqual(status, 200)
            self.assertEqual(created_conns, 2)

    def test_ai_http_pool_blocks_redirect_to_link_local_ssrf(self) -> None:
        link_local_ip = ".".join(("169", "254", "10", "20"))
        redirect_target = _make_url("http", link_local_ip, "/blocked")

        class _RedirectConn:
            def __init__(self, host, port=None, timeout=None, allow_private=False):
                self.sock: _FakeSock | None = _FakeSock()
                self.timeout = timeout

            def request(self, method, path, body=None, headers=None):
                return

            def getresponse(self):
                return _FakeResponse(
                    302,
                    b"",
                    headers=[("Location", redirect_target), ("Connection", "keep-alive")],
                )

            def close(self):
                self.sock = None

        url = _make_url("http", "127.0.0.1:8880", "/start")
        with patch.object(ai_http, "_PinnedIPHTTPConnection", _RedirectConn):
            with self.assertRaises(ai_http.AiHttpError):
                ai_http._ai_http_bytes_pooled(
                    url,
                    method="GET",
                    data=None,
                    req_headers={"User-Agent": "Test"},
                    timeout=5.0,
                    require_https=False,
                    max_redirects=3,
                    allow_local=True,
                    max_bytes=65536,
                )

    def test_piper_session_spawns_once_across_chapter_chunks_and_terminates_on_exit(self) -> None:
        popen_calls = 0
        terminated = []

        class _FakePiperProc:
            def __init__(self) -> None:
                self.returncode: int | None = None
                r_fd, w_fd = os.pipe()
                self._w_fd: int | None = w_fd
                self.stdout = os.fdopen(r_fd, "rb", buffering=0)
                self.stderr = io.BytesIO(b"")
                self.stdin = self

            def write(self, data: bytes) -> int:
                obj = json.loads(data.decode("utf-8"))
                out_p = Path(obj["output_file"])
                out_p.write_bytes(b"RIFF" + obj["text"].encode("utf-8"))
                assert self._w_fd is not None
                os.write(self._w_fd, (str(out_p) + "\n").encode("utf-8"))
                return len(data)

            def flush(self) -> None:
                pass

            def close(self) -> None:
                if self._w_fd is not None:
                    try:
                        os.close(self._w_fd)
                    except OSError:
                        pass
                    self._w_fd = None

            def poll(self):
                return self.returncode

        def _fake_popen(cmd, **_kwargs):
            nonlocal popen_calls
            popen_calls += 1
            self.assertIn("--json-input", cmd)
            return _FakePiperProc()

        def _fake_terminate(proc, timeout=2.0):
            proc.returncode = 0
            terminated.append(proc)

        with tempfile.TemporaryDirectory() as tmp:
            model = Path(tmp) / "voice.onnx"
            model.write_bytes(b"onnx")
            with (
                patch.object(tts_engines.subprocess, "Popen", side_effect=_fake_popen),
                patch.object(tts_engines, "terminate_process_tree", side_effect=_fake_terminate),
            ):
                with PiperSession(model, piper_bin="/usr/bin/piper") as sess:
                    for i in range(5):
                        out_p = tts_engines.synthesize_text_chunk(
                            f"Фраза {i}",
                            Path(tmp),
                            f"chunk_{i}",
                            engine="piper",
                            model=str(model),
                            piper_session=sess,
                        )
                        self.assertTrue(out_p.is_file())

        self.assertEqual(popen_calls, 1)
        self.assertEqual(len(terminated), 1)

    def test_analyze_blocks_with_llm_opens_ai_cache_once_for_multiple_batches(self) -> None:
        blocks = [TextBlock(index=i, kind="narration", text=f"Абзац номер {i}. " + ("текст " * 30)) for i in range(25)]
        open_count = 0

        class _CountingCache:
            make_key = staticmethod(AiCache.make_key)

            def __init__(self, path):
                nonlocal open_count
                open_count += 1
                self._store: dict[str, dict] = {}

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def get_json(self, key: str):
                return self._store.get(key)

            def set(self, key: str, kind: str, payload: dict):
                self._store[key] = payload

        def _fake_chat(_cfg, messages, **_kwargs):
            user_msg = messages[-1]["content"]
            idx_start = user_msg.index("[")
            items = json.loads(user_msg[idx_start:])
            return json.dumps(
                {
                    "blocks": [
                        {"id": it["id"], "role": "narrator", "emotion": "calm", "pace": "normal", "pause_ms": 350}
                        for it in items
                    ]
                }
            )

        with tempfile.TemporaryDirectory() as tmp:
            cache_file = Path(tmp) / "ai_cache.sqlite"
            with (
                patch.object(tts_director, "AiCache", _CountingCache),
                patch.object(tts_director, "chat_completion", side_effect=_fake_chat),
            ):
                res = _analyze_blocks_with_llm(
                    blocks,
                    {"ai_llm_provider": "ollama", "ai_llm_model": "qwen2.5", "ai_llm_num_ctx": "2048"},
                    cache_path=cache_file,
                )

        self.assertEqual(len(res), len(blocks))
        self.assertEqual(open_count, 1)


if __name__ == "__main__":
    unittest.main()
