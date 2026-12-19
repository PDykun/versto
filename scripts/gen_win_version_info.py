#!/usr/bin/env python3
"""Generate PyInstaller Windows VSVersionInfo file from core.version."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def render_version_info(version: str, build: int, app_name: str, author: str) -> str:
    parts = [int(x) for x in str(version).split(".") if x.isdigit()]
    vt = tuple((parts + [0, 0, 0])[:3] + [int(build)])
    return (
        "VSVersionInfo(\n"
        f"  ffi=FixedFileInfo(filevers={vt}, prodvers={vt}, mask=0x3f, flags=0x0, "
        "OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),\n"
        "  kids=[\n"
        '    StringFileInfo([StringTable(u"040904B0", [\n'
        f'      StringStruct(u"CompanyName", u"{author}"),\n'
        f'      StringStruct(u"FileDescription", u"{app_name}"),\n'
        f'      StringStruct(u"FileVersion", u"{version}.{build}"),\n'
        '      StringStruct(u"InternalName", u"Versto"),\n'
        '      StringStruct(u"OriginalFilename", u"Versto.exe"),\n'
        f'      StringStruct(u"ProductName", u"{app_name}"),\n'
        f'      StringStruct(u"ProductVersion", u"{version}")\n'
        "    ])]),\n"
        '    VarFileInfo([VarStruct(u"Translation", [1033, 1200])])\n'
        "  ]\n"
        ")\n"
    )


def generate_version_info(
    output_path: str | Path,
    *,
    env_bat_path: str | Path | None = None,
    version: str | None = None,
    build: int | None = None,
    app_name: str | None = None,
    author: str | None = None,
) -> dict[str, object]:
    if version is None or build is None or app_name is None or author is None:
        repo_root = Path(__file__).resolve().parent.parent
        if str(repo_root) not in sys.path:
            sys.path.insert(0, str(repo_root))
        from core.version import __app_name__, __author__, __build__, __version__

        version = __version__ if version is None else version
        build = int(__build__) if build is None else int(build)
        app_name = __app_name__ if app_name is None else app_name
        author = __author__ if author is None else author

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_version_info(version, int(build), app_name, author), encoding="utf-8")

    if env_bat_path is not None:
        bat = Path(env_bat_path)
        bat.parent.mkdir(parents=True, exist_ok=True)
        bat.write_text(f'set "APP_VER={version}"\nset "APP_BUILD={build}"\n', encoding="utf-8")

    return {"version": version, "build": int(build)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate Windows VSVersionInfo file for PyInstaller.")
    parser.add_argument("output", help="Destination path for version_info.txt")
    parser.add_argument("--env-bat", dest="env_bat", default=None, help="Optional .bat file to write APP_VER/APP_BUILD")
    parser.add_argument("--json", dest="as_json", action="store_true", help="Print JSON metadata to stdout")
    ns = parser.parse_args(argv)

    meta = generate_version_info(ns.output, env_bat_path=ns.env_bat)
    if ns.as_json:
        print(json.dumps(meta))
    else:
        print(f"Embedded version metadata: {meta['version']} (build {meta['build']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
