# -*- mode: python ; coding: utf-8 -*-
import os
from PyInstaller.utils.hooks import collect_all

ejs_datas, ejs_binaries, ejs_hidden = collect_all('yt_dlp_ejs')

extra_binaries = list(ejs_binaries)
if os.path.exists('bin/qjs.exe'):
    extra_binaries.append(('bin/qjs.exe', 'bin'))

_DROP_PREFIXES = (
    'PIL/_avif', 'PIL\\_avif',
    'PIL/_webp', 'PIL\\_webp',
    'PIL/_imagingcms', 'PIL\\_imagingcms',
    'PIL/_imagingft', 'PIL\\_imagingft',
    '_tk_data/demos', '_tk_data\\demos',
    '_tk_data/images', '_tk_data\\images',
    '_tk_data/msgs', '_tk_data\\msgs',
    '_tcl_data/msgs', '_tcl_data\\msgs',
    '_tcl_data/tzdata', '_tcl_data\\tzdata',
)


def _keep_entry(toc_tuple):
    name = toc_tuple[0].replace('\\', '/')
    for pref in _DROP_PREFIXES:
        p = pref.replace('\\', '/')
        if name.startswith(p):
            return False
    # Keep only core UTF-8/ASCII/cp1252 Tcl encodings to save space
    if name.startswith('_tcl_data/encoding/'):
        keep_enc = ('ascii.enc', 'utf-8.enc', 'iso8859-1.enc', 'cp1252.enc', 'symbol.enc')
        if not name.endswith(keep_enc):
            return False
    return True


a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=extra_binaries,
    datas=[
        ('browser_extension', 'browser_extension'),
        ('browser_extension_firefox', 'browser_extension_firefox'),
        ('app_icon.ico', '.'),
        ('app_icon.png', '.'),
        ('pollyit_logo.png', '.'),
    ] + ejs_datas,
    hiddenimports=['yt_dlp_ejs'] + ejs_hidden,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'imageio_ffmpeg',
        'setuptools',
        'pkg_resources',
        'wheel',
        'pip',
        'pydoc_data',
        'unittest',
        'doctest',
        'pdb',
        'idlelib',
        'lib2to3',
        'ensurepip',
        'tkinter.test',
        'test',
    ],
    noarchive=False,
    optimize=1,
)

a.binaries = [b for b in a.binaries if _keep_entry(b)]
a.datas = [d for d in a.datas if _keep_entry(d)]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='PollyITDownloadManager',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['app_icon.ico'],
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='PollyITDownloadManager_dir',
)
