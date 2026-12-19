import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from PyQt6.QtWidgets import QApplication

from core.workers.ipc_manager import SingleInstanceManager

PROJECT_ROOT = Path(__file__).resolve().parent.parent
EXPECTED_ASSOCIATED_FORMATS = ("fb2", "fb3", "epub", "mobi", "azw3", "cbz", "cbr", "zip", "pdf")


class TestIpcManagerAndOsAssociations(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication([])

    def test_finalize_ipc_payload_accepts_pdf_and_rejects_disallowed(self):
        with tempfile.TemporaryDirectory() as td:
            pdf_path = os.path.join(td, "book.pdf")
            exe_path = os.path.join(td, "evil.exe")
            with open(pdf_path, "wb") as fh:
                fh.write(b"%PDF-1.4\n")
            with open(exe_path, "wb") as fh:
                fh.write(b"MZ")

            mgr = SingleInstanceManager(server_name="versto_test_ipc_pdf")
            received = []
            mgr.activation_requested.connect(received.append)

            fake_conn = MagicMock()
            payload = json.dumps({"paths": [pdf_path, exe_path]}).encode("utf-8")
            mgr._finalize_ipc_payload(fake_conn, payload)

            self.assertEqual(received, [[pdf_path]])
            self.assertIn(".pdf", SingleInstanceManager._ALLOWED_IPC_EXTENSIONS)

    def test_os_file_associations_include_all_nine_formats(self):
        build_sh_path = PROJECT_ROOT / "build.sh"
        build_sh = build_sh_path.read_text(encoding="utf-8") if build_sh_path.is_file() else None
        release_yml = (PROJECT_ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
        plist_script = (PROJECT_ROOT / "scripts" / "patch_macos_plist.py").read_text(encoding="utf-8")
        installer_iss = (PROJECT_ROOT / "installer.iss").read_text(encoding="utf-8")

        if build_sh is not None:
            self.assertIn("scripts/patch_macos_plist.py", build_sh)
        self.assertIn("scripts/patch_macos_plist.py", release_yml)

        for ext in EXPECTED_ASSOCIATED_FORMATS:
            self.assertIn(f'"{ext}"', plist_script, f"Missing {ext} in scripts/patch_macos_plist.py")
            self.assertIn(
                f"SystemFileAssociations\\.{ext}\\shell\\Versto",
                installer_iss,
                f"Missing .{ext} in installer.iss",
            )


if __name__ == "__main__":
    unittest.main()
