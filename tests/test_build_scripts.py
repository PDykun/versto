import plistlib
import tempfile
import unittest
from pathlib import Path

from scripts.gen_win_version_info import generate_version_info, render_version_info
from scripts.patch_macos_plist import BUNDLE_IDENTIFIER, DOCUMENT_TYPES, patch_info_plist

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestBuildScripts(unittest.TestCase):
    def test_patch_macos_plist_sets_version_and_document_types(self):
        with tempfile.TemporaryDirectory() as tmp:
            plist_path = Path(tmp) / "Info.plist"
            with plist_path.open("wb") as fh:
                plistlib.dump({"CFBundleName": "Versto"}, fh)

            updated = patch_info_plist(plist_path, "3.1.0", 42)
            self.assertEqual(updated["CFBundleIdentifier"], BUNDLE_IDENTIFIER)
            self.assertEqual(updated["CFBundleShortVersionString"], "3.1.0")
            self.assertEqual(updated["CFBundleVersion"], "3.1.0.42")
            self.assertEqual(len(updated["CFBundleDocumentTypes"]), len(DOCUMENT_TYPES))

            with plist_path.open("rb") as fh:
                reloaded = plistlib.load(fh)
            self.assertEqual(reloaded["CFBundleVersion"], "3.1.0.42")
            exts = {
                ext
                for item in reloaded["CFBundleDocumentTypes"]
                for ext in item["CFBundleTypeExtensions"]
            }
            self.assertTrue({"fb2", "fb3", "epub", "mobi", "azw3", "cbz", "cbr", "zip", "pdf"}.issubset(exts))

    def test_gen_win_version_info_renders_and_writes_files(self):
        rendered = render_version_info("3.0.1", 99, "Versto", "Pavel Dykun")
        self.assertIn("filevers=(3, 0, 1, 99)", rendered)
        self.assertIn('StringStruct(u"FileVersion", u"3.0.1.99")', rendered)
        self.assertIn('StringStruct(u"ProductVersion", u"3.0.1")', rendered)
        self.assertIn('StringStruct(u"OriginalFilename", u"Versto.exe")', rendered)

        with tempfile.TemporaryDirectory() as tmp:
            out_txt = Path(tmp) / "version_info.txt"
            out_bat = Path(tmp) / "ver_env.bat"
            meta = generate_version_info(out_txt, env_bat_path=out_bat)
            self.assertTrue(out_txt.is_file())
            self.assertTrue(out_bat.is_file())
            self.assertIn("VSVersionInfo(", out_txt.read_text(encoding="utf-8"))
            bat_text = out_bat.read_text(encoding="utf-8")
            self.assertIn(f'APP_VER={meta["version"]}', bat_text)
            self.assertIn(f'APP_BUILD={meta["build"]}', bat_text)

    def test_versto_spec_hardening_invariants(self):
        spec_text = (REPO_ROOT / "Versto.spec").read_text(encoding="utf-8")
        self.assertNotIn("upx=True", spec_text)
        self.assertIn("upx=False", spec_text)
        for mod in ("PyQt6.QtPdf", "PyQt6.QtQml", "PyQt6.QtMultimedia", "tkinter"):
            self.assertIn(f"'{mod}'", spec_text)
        self.assertIn("MACOS_CODESIGN_IDENTITY", spec_text)
        self.assertIn("MACOS_ENTITLEMENTS_FILE", spec_text)
        self.assertIn("_ru.qm", spec_text)
        self.assertIn("_en.qm", spec_text)
        self.assertIn("_BLOCKED_PDF_SUBSTRINGS", spec_text)
        self.assertGreaterEqual(spec_text.count("for blocked in _BLOCKED_PDF_SUBSTRINGS:"), 2)

    @unittest.skipUnless((REPO_ROOT / "build.sh").is_file(), "build.sh is a local-only script (git-ignored)")
    def test_build_sh_auto_detects_local_codesign_identity(self):
        build_sh = (REPO_ROOT / "build.sh").read_text(encoding="utf-8")
        self.assertIn('LOCAL_DEV_SIGN_IDENTITY="Versto Local Sign"', build_sh)
        self.assertIn("security find-identity -v -p codesigning", build_sh)
        self.assertNotIn('export MACOS_CODESIGN_IDENTITY="$SIGN_IDENTITY"', build_sh)
        self.assertIn('codesign --force --deep --timestamp=none --sign "$SIGN_IDENTITY"', build_sh)
        self.assertIn('codesign --force --deep --sign "$SIGN_IDENTITY"', build_sh)
        self.assertIn('codesign --verify --deep --strict "dist/Versto.app"', build_sh)
        self.assertIn("-type l ! -exec test -e {}", build_sh)


if __name__ == "__main__":
    unittest.main()
