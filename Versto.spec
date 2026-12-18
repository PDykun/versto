# -*- mode: python ; coding: utf-8 -*-
import os
import sys

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

is_windows = sys.platform.startswith('win')
is_macos = sys.platform == 'darwin'

datas = [
    ('LICENSE', '.'),
    ('config.yaml', '.'),
    ('ebook_styles.css', '.'),
    ('fonts/PT-Astra-Serif_Regular.ttf', 'fonts'),
    ('fonts/PT-Astra-Serif_Italic.ttf', 'fonts'),
    ('fonts/PT-Astra-Serif_Bold.ttf', 'fonts'),
    ('fonts/PT-Astra-Serif_Bold-Italic.ttf', 'fonts'),
    ('fonts/PomorskyUnicode.otf', 'fonts'),
    ('fonts/OFL-1.1.txt', 'fonts'),
    ('locales', 'locales'),
    ('themes', 'themes'),
    ('presets_defaults', 'presets_defaults'),
    ('cleaner_rules_defaults', 'cleaner_rules_defaults'),
    ('icons', 'icons'),
    ('vignettes', 'vignettes'),
]
if is_windows and os.path.isfile('icon.ico'):
    datas.append(('icon.ico', '.'))

binaries = []

certifi_datas = collect_data_files('certifi')
if not certifi_datas:
    raise RuntimeError("collect_data_files('certifi') returned no files")
datas += certifi_datas

trafilatura_datas = collect_data_files('trafilatura')
if not any(
    os.path.basename(src).lower() == 'settings.cfg'
    for src, _dst in trafilatura_datas
):
    raise RuntimeError(
        "collect_data_files('trafilatura') did not include settings.cfg"
    )
datas += trafilatura_datas

pdfium_binaries = []
for _pkg in ('pypdfium2', 'pypdfium2_raw'):
    datas += collect_data_files(_pkg)
    _pkg_bins = collect_dynamic_libs(_pkg)
    binaries += _pkg_bins
    pdfium_binaries += _pkg_bins
if not pdfium_binaries:
    raise RuntimeError(
        "collect_dynamic_libs('pypdfium2'/'pypdfium2_raw') returned no native PDFium library"
    )

hiddenimports = ['keyring.backends.Windows'] if is_windows else []

a = Analysis(
    ['versto.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

if is_windows:
    _win_version_file = os.environ.get('VERSTO_WIN_VERSION_FILE') or None
    if _win_version_file and not os.path.isfile(_win_version_file):
        raise RuntimeError(
            f"VERSTO_WIN_VERSION_FILE does not exist: {_win_version_file}"
        )
    _win_icon = (
        'icon.ico'
        if os.path.isfile('icon.ico')
        else ('icon.icns' if os.path.isfile('icon.icns') else None)
    )
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name='Versto',
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=True,
        upx_exclude=[],
        runtime_tmpdir=None,
        console=False,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
        version=_win_version_file,
        icon=_win_icon,
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name='Versto',
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=True,
        console=False,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
        icon=['icon.icns'] if is_macos else None,
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=True,
        upx_exclude=[],
        name='Versto',
    )
    if is_macos:
        app = BUNDLE(
            coll,
            name='Versto.app',
            icon='icon.icns',
            bundle_identifier='eu.pashka.versto',
        )
