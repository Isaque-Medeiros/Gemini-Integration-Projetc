# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller --onedir spec para gerar climo-engine.exe autocontido (Fase 7).

Uso:
    pyinstaller --noconfirm --clean source/installer/climo_engine.spec
"""

from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent
DIST_UI = ROOT / "control-ui" / "dist"
ASSETS_MSIX = ROOT / "msix" / "Assets"
ICON_FILE = ROOT / "installer" / "Climo.ico"

datas = []
if DIST_UI.is_dir():
    datas.append((str(DIST_UI), "control-ui/dist"))
if ASSETS_MSIX.is_dir():
    datas.append((str(ASSETS_MSIX), "msix/Assets"))
if (ROOT / "installer" / "Climo-logo.png").is_file():
    datas.append((str(ROOT / "installer" / "Climo-logo.png"), "installer"))

hiddenimports = [
    "autoagent",
    "autoagent.config",
    "autoagent.settings_store",
    "autoagent.control_server",
    "autoagent.stream_server",
    "autoagent.voice",
    "control_server",
    "uvicorn.logging",
    "uvicorn.loops.auto",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan.on",
    "keyring.backends.Windows",
    "pystray._win32",
]

a = Analysis(
    [str(ROOT / "desktop_app.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "ruff"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="climo-engine",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,  # Zero janela CMD preta para o usuário final
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ICON_FILE) if ICON_FILE.is_file() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="climo-engine",
)
