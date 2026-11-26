# -*- mode: python ; coding: utf-8 -*-
# Build: pyinstaller --noconfirm policy-index.spec   (see build.bat / build.sh)
import sys
from PyInstaller.utils.hooks import collect_submodules

hidden = collect_submodules("uvicorn") + ["multipart", "python_multipart", "docx", "fitz"]
try:
    import webview  # noqa: F401
    hidden += collect_submodules("webview")
except ImportError:
    pass  # pywebview optional: launcher falls back to the default browser

a = Analysis(
    ["launcher.py"],
    pathex=["."],
    datas=[("app/static", "app/static")],
    hiddenimports=hidden,
    excludes=["tkinter", "pytest"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="policy-index",
    console=(sys.platform != "win32"),  # windowed on Windows; flip to True to debug
    upx=False,
)
