"""Regression tests for BLK1-05 (STAB-005, STAB-009): afplay subprocess cleanup and LanDeliveryServer INPX ownership."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PyQt6.QtWidgets import QApplication

from core.lan_server import LanDeliveryServer
from ui.dialogs.voice_profiles_dialog import VoiceProfilesDialog


def _ensure_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


class TestLanServerInpxOwnership(unittest.TestCase):
    def test_stop_closes_owned_inpx_index_only_once(self) -> None:
        fake_idx = mock.MagicMock()
        srv = LanDeliveryServer(inpx_index=fake_idx, owns_inpx_index=True)
        srv.stop()
        fake_idx.close.assert_called_once()
        # Repeated stop must not double-close.
        srv.stop()
        fake_idx.close.assert_called_once()

    def test_stop_does_not_close_shared_inpx_index(self) -> None:
        fake_idx = mock.MagicMock()
        srv = LanDeliveryServer(inpx_index=fake_idx, owns_inpx_index=False)
        srv.stop()
        fake_idx.close.assert_not_called()


class TestVoiceProfilesPlaybackCleanup(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = _ensure_qapp()

    def test_play_audio_replaces_previous_proc_and_stop_worker_kills_before_tmp_cleanup(self) -> None:
        with tempfile.TemporaryDirectory(prefix="versto_vp_test_") as tmp_dir:
            dlg = VoiceProfilesDialog(None, tmp_dir)
            try:
                wav = Path(tmp_dir) / "sample.wav"
                wav.write_bytes(b"RIFF\x00\x00\x00\x00WAVE")

                events: list[str] = []

                class _FakeProc:
                    def __init__(self, name: str, hang_on_terminate: bool = False) -> None:
                        self.name = name
                        self.hang_on_terminate = hang_on_terminate
                        self._alive = True

                    def poll(self):
                        return None if self._alive else 0

                    def terminate(self):
                        events.append(f"{self.name}.terminate")
                        if not self.hang_on_terminate:
                            self._alive = False

                    def kill(self):
                        events.append(f"{self.name}.kill")
                        self._alive = False

                    def wait(self, timeout=None):
                        events.append(f"{self.name}.wait")
                        if self._alive:
                            raise subprocess.TimeoutExpired(cmd="afplay", timeout=timeout or 1.0)
                        return 0

                p1 = _FakeProc("p1", hang_on_terminate=False)
                p2 = _FakeProc("p2", hang_on_terminate=True)
                procs = iter([p1, p2])

                class _FakeTmpDir:
                    def cleanup(self):
                        events.append("tmp.cleanup")

                dlg._preview_tmp_dir = _FakeTmpDir()  # type: ignore[assignment]

                with (
                    mock.patch("ui.dialogs.voice_profiles_dialog.sys.platform", "darwin"),
                    mock.patch("ui.dialogs.voice_profiles_dialog.subprocess.Popen", side_effect=lambda *_a, **_kw: next(procs)),
                ):
                    dlg._play_audio_file(wav)
                    self.assertIs(dlg._play_proc, p1)

                    # Second play stops p1 first.
                    dlg._play_audio_file(wav)
                    self.assertIs(dlg._play_proc, p2)
                    self.assertIn("p1.terminate", events)

                    # _stop_worker stops p2 (falling back to kill) BEFORE cleaning up tmp dir.
                    dlg._stop_worker()
                    self.assertIsNone(dlg._play_proc)
                    self.assertLess(events.index("p2.kill"), events.index("tmp.cleanup"))
            finally:
                dlg.deleteLater()
                self._app.processEvents()


if __name__ == "__main__":
    unittest.main()
