"""Регрессионные тесты для BLK2-04: завершение дерева процессов и декодирование CLI-вывода."""

import os
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from core.fb2.common import ConversionCancelledError
from core.fb2.converter import _run_cancellable_process
from core.flibrary.sevenzip import list_7z_entries
from core.fs_utils import decode_cli_output


class TestBlk204ProcessTreeAndCliEncoding(unittest.TestCase):
    def test_decode_cli_output_handles_utf8_cp866_cp1251_and_broken_bytes(self):
        sample = "Ошибка распаковки архива: файл не найден"
        self.assertEqual(decode_cli_output(sample.encode("utf-8")), sample)
        self.assertEqual(decode_cli_output(sample.encode("cp866")), sample)
        self.assertEqual(decode_cli_output(sample.encode("cp1251")), sample)
        broken = decode_cli_output(b"err: \xff\xfe\x80\x81")
        self.assertIn("err:", broken)
        self.assertEqual(decode_cli_output(b""), "")
        self.assertEqual(decode_cli_output(None), "")

    def test_list_7z_entries_passes_scc_utf8_and_falls_back_if_unsupported(self):
        with tempfile.TemporaryDirectory() as tmp:
            arc = os.path.join(tmp, "books.7z")
            with open(arc, "wb") as fh:
                fh.write(b"7z")

            seen_cmds: list[list[str]] = []

            def _fake_run(cmd, **kwargs):
                seen_cmds.append(list(cmd))
                if "-sccUTF-8" in cmd:
                    return subprocess.CompletedProcess(
                        cmd,
                        0,
                        stdout="Path = Книги/Глава 1.fb2\nFolder = -\n\n".encode(),
                        stderr=b"",
                    )
                return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")

            with (
                patch("core.flibrary.sevenzip.find_7z_executable", return_value="/usr/bin/7z"),
                patch("core.flibrary.sevenzip.subprocess.run", side_effect=_fake_run),
            ):
                entries = list_7z_entries(arc)

            self.assertEqual(entries, ["Книги/Глава 1.fb2"])
            self.assertEqual(len(seen_cmds), 1)
            self.assertIn("-sccUTF-8", seen_cmds[0])

            # Fallback при старом p7zip, не поддерживающем -sccUTF-8
            seen_cmds.clear()

            def _fake_run_old(cmd, **kwargs):
                seen_cmds.append(list(cmd))
                if "-sccUTF-8" in cmd:
                    return subprocess.CompletedProcess(cmd, 7, stdout=b"", stderr=b"Error: Incorrect command line -sccUTF-8")
                return subprocess.CompletedProcess(
                    cmd,
                    0,
                    stdout="Path = Тест/Книга.fb2\nFolder = -\n\n".encode("cp866"),
                    stderr=b"",
                )

            with (
                patch("core.flibrary.sevenzip.find_7z_executable", return_value="/usr/bin/7z"),
                patch("core.flibrary.sevenzip.subprocess.run", side_effect=_fake_run_old),
            ):
                entries2 = list_7z_entries(arc)

            self.assertEqual(entries2, ["Тест/Книга.fb2"])
            self.assertEqual(len(seen_cmds), 2)
            self.assertIn("-sccUTF-8", seen_cmds[0])
            self.assertNotIn("-sccUTF-8", seen_cmds[1])

    @unittest.skipIf(os.name == "nt", "POSIX process group test")
    def test_cancellable_process_kills_entire_process_group_on_cancel(self):
        with tempfile.TemporaryDirectory() as tmp:
            pid_file = os.path.join(tmp, "child.pid")
            cancel_event = threading.Event()

            # Запускаем sh, который порождает фоновый sleep 30 и записывает его PID
            cmd = ["sh", "-c", f"sleep 30 & echo $! > '{pid_file}'; wait"]

            def _trigger_cancel() -> None:
                for _ in range(50):
                    if os.path.isfile(pid_file) and os.path.getsize(pid_file) > 0:
                        break
                    time.sleep(0.05)
                cancel_event.set()

            t = threading.Thread(target=_trigger_cancel, daemon=True)
            t.start()
            with self.assertRaises(ConversionCancelledError):
                _run_cancellable_process(cmd, cwd=tmp, cancel_event=cancel_event, timeout_sec=10)
            t.join(timeout=3.0)

            self.assertTrue(os.path.isfile(pid_file))
            with open(pid_file, encoding="utf-8") as fh:
                child_pid = int(fh.read().strip())
            # Ждём до 1.5 сек, пока дочерний sleep точно завершится после killpg
            alive = True
            for _ in range(30):
                try:
                    os.kill(child_pid, 0)
                    time.sleep(0.05)
                except ProcessLookupError:
                    alive = False
                    break
                except PermissionError:
                    break
            self.assertFalse(alive, f"Дочерний процесс {child_pid} остался живым после отмены")


if __name__ == "__main__":
    unittest.main()
