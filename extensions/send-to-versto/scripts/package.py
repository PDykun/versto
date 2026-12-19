#!/usr/bin/env python3
"""Zero-dependency packager for the Send to Versto browser extension (Chrome / Firefox / Safari)."""

from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path

EXT_ROOT = Path(__file__).resolve().parent.parent
DIST_DIR = EXT_ROOT / "dist"
INCLUDE_DIRS = ("icons", "src")


def _read_version() -> str:
    manifest = json.loads((EXT_ROOT / "manifest.json").read_text(encoding="utf-8"))
    return str(manifest.get("version") or "1.0.0")


def _build_zip(target: str, manifest_name: str, out_zip: Path) -> Path:
    manifest_path = EXT_ROOT / manifest_name
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Manifest not found: {manifest_path}")
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.write(manifest_path, "manifest.json")
        for sub in INCLUDE_DIRS:
            base = EXT_ROOT / sub
            if not base.is_dir():
                continue
            for path in sorted(base.rglob("*")):
                if path.is_file() and not path.name.startswith("."):
                    zf.write(path, path.relative_to(EXT_ROOT).as_posix())
    print(f"[{target}] Built {out_zip}")
    return out_zip


def main(argv: list[str] | None = None) -> int:
    _ = argv
    version = _read_version()
    _build_zip("chrome", "manifest.json", DIST_DIR / f"send-to-versto-chrome-v{version}.zip")
    _build_zip("firefox", "manifest.firefox.json", DIST_DIR / f"send-to-versto-firefox-v{version}.zip")
    print(
        "[safari] To generate the macOS/iOS Safari Web Extension Xcode project, run:\n"
        f"  xcrun safari-web-extension-converter {EXT_ROOT} "
        "--app-name 'Send to Versto' --bundle-identifier eu.pashka.versto.clipper --swift --macos-only"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
