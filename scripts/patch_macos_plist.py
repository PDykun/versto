#!/usr/bin/env python3
"""Patch macOS Info.plist inside dist/Versto.app with version and document types."""

from __future__ import annotations

import plistlib
import sys
from pathlib import Path

BUNDLE_IDENTIFIER = "eu.pashka.versto"

DOCUMENT_TYPES: list[dict[str, object]] = [
    {
        "CFBundleTypeName": "FictionBook 2 e-book",
        "CFBundleTypeRole": "Viewer",
        "LSHandlerRank": "Alternate",
        "CFBundleTypeExtensions": ["fb2"],
        "LSItemContentTypes": ["org.fictionbook.fb2"],
    },
    {
        "CFBundleTypeName": "FictionBook 3 e-book",
        "CFBundleTypeRole": "Viewer",
        "LSHandlerRank": "Alternate",
        "CFBundleTypeExtensions": ["fb3"],
    },
    {
        "CFBundleTypeName": "EPUB e-book",
        "CFBundleTypeRole": "Viewer",
        "LSHandlerRank": "Alternate",
        "CFBundleTypeExtensions": ["epub"],
        "LSItemContentTypes": ["org.idpf.epub-container"],
    },
    {
        "CFBundleTypeName": "Kindle / Mobipocket e-book",
        "CFBundleTypeRole": "Viewer",
        "LSHandlerRank": "Alternate",
        "CFBundleTypeExtensions": ["mobi", "azw3"],
    },
    {
        "CFBundleTypeName": "Comic book archive",
        "CFBundleTypeRole": "Viewer",
        "LSHandlerRank": "Alternate",
        "CFBundleTypeExtensions": ["cbz", "cbr"],
    },
    {
        "CFBundleTypeName": "ZIP e-book archive",
        "CFBundleTypeRole": "Viewer",
        "LSHandlerRank": "Alternate",
        "CFBundleTypeExtensions": ["zip"],
        "LSItemContentTypes": ["public.zip-archive"],
    },
    {
        "CFBundleTypeName": "PDF document",
        "CFBundleTypeRole": "Viewer",
        "LSHandlerRank": "Alternate",
        "CFBundleTypeExtensions": ["pdf"],
        "LSItemContentTypes": ["com.adobe.pdf"],
    },
]


def patch_info_plist(plist_path: str | Path, version: str, build: int | str) -> dict[str, object]:
    path = Path(plist_path)
    with path.open("rb") as fh:
        data = plistlib.load(fh)
    data["CFBundleIdentifier"] = BUNDLE_IDENTIFIER
    data["CFBundleShortVersionString"] = str(version)
    data["CFBundleVersion"] = f"{version}.{build}"
    data["CFBundleDocumentTypes"] = DOCUMENT_TYPES
    with path.open("wb") as fh:
        plistlib.dump(data, fh)
    return data


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or len(args) > 3:
        print("Usage: patch_macos_plist.py <Info.plist> [version] [build]", file=sys.stderr)
        return 2
    plist_path = args[0]
    if len(args) >= 3:
        version, build = args[1], args[2]
    else:
        repo_root = Path(__file__).resolve().parent.parent
        if str(repo_root) not in sys.path:
            sys.path.insert(0, str(repo_root))
        from core.version import __build__, __version__

        version = args[1] if len(args) == 2 else __version__
        build = str(__build__)
    patch_info_plist(plist_path, version, build)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
