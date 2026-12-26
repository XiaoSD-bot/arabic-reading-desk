# -*- mode: python ; coding: utf-8 -*-
import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all

camel_source = os.environ.get(
    "CAMELTOOLS_BUILD_DATA",
    os.path.join(os.environ["APPDATA"], "camel_tools"),
)
datas = [
    ("templates", "templates"),
    ("static", "static"),
    (camel_source, "camel_tools_data"),
    ("THIRD_PARTY_NOTICES.md", "."),
    ("README.md", "."),
    ("tools/convert_ppt.ps1", "tools"),
]
tesseract_source = os.environ.get(
    "TESSERACT_BUILD_DATA",
    os.path.join(os.getcwd(), "qa", "tesseract-runtime"),
)
if os.path.isdir(tesseract_source):
    datas.append((tesseract_source, "tesseract"))
binaries = []
hiddenimports = []
# The bundled OCR runtime also contains a libcrypto DLL with the same name as
# the OpenSSL runtime used by Python's _ssl module. Pin the matching pair from
# the Python installation so HTTPS clients (including the update checker) do
# not load an incompatible DLL from the OCR directory.
openssl_bin = (
    Path(os.environ.get("OPENSSL_BUILD_BIN", ""))
    if os.environ.get("OPENSSL_BUILD_BIN")
    else Path(sys.base_prefix) / "Library" / "bin"
)
for openssl_name in ("libcrypto-3-x64.dll", "libssl-3-x64.dll"):
    openssl_path = openssl_bin / openssl_name
    if openssl_path.is_file():
        binaries.append((str(openssl_path), "."))
tmp_ret = collect_all('camel_tools')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('docx')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]


a = Analysis(
    ['app.py'],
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

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='ArabicReadingDesk',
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
    icon=['assets\\nur.ico'],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='ArabicReadingDesk',
)
