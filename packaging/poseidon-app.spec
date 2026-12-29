# PyInstaller spec for the double-click app: Poseidon.app on the Mac (wrapped
# in a .dmg by release.yml) and a windowed Poseidon.exe on Windows (wrapped by
# packaging/windows/poseidon.iss). No console window; poseidon/desktop.py runs
# the server and the menu-bar / tray icon. Run from the repo root:
#   pip install . -r packaging/requirements-app.txt
#   pyinstaller packaging/poseidon-app.spec
# The console build for the command line stays in packaging/poseidon.spec.

import re
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

root = Path(SPECPATH).parent
version = re.search(r'__version__\s*=\s*"([^"]+)"', (root / "poseidon" / "__init__.py").read_text()).group(1)
icon = str(root / "poseidon" / "static" / "img" / "icon-512.png")  # converted by Pillow

a = Analysis(
    [str(root / "packaging" / "app_launcher.py")],
    pathex=[str(root)],
    datas=[(str(root / "poseidon" / "static"), "poseidon/static")],
    hiddenimports=[*collect_submodules("uvicorn"), *collect_submodules("pystray"), "poseidon"],
    excludes=["tkinter", "test", "unittest"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Poseidon",
    console=False,
    icon=icon,
    upx=False,
)

coll = COLLECT(exe, a.binaries, a.datas, name="Poseidon")

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="Poseidon.app",
        icon=icon,
        bundle_identifier="ai.bonito.poseidon",
        version=version,
        info_plist={
            "CFBundleDisplayName": "Poseidon",
            "CFBundleShortVersionString": version,
            "LSMinimumSystemVersion": "11.0",
            "NSHighResolutionCapable": True,
        },
    )
