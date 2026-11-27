# PyInstaller spec for Bermuda.app. Do not use this file directly: use scripts/build_mac_app.py.
# That script makes the icon, and it sets BERMUDA_VERSION and BERMUDA_ICON.
# ruff: noqa: F821  (PyInstaller gives SPECPATH, Analysis, PYZ, EXE, COLLECT and BUNDLE.)

import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

ROOT = Path(SPECPATH).parents[1]
VERSION = os.environ["BERMUDA_VERSION"]

a = Analysis(
    [str(ROOT / "packaging" / "macos" / "bermuda_app.py")],
    pathex=[str(ROOT / "src")],
    # The page, the zones, the airport table and the font licence.
    datas=collect_data_files("bermuda"),
    # Bermuda imports these modules in functions, only when it needs them.
    hiddenimports=["primp", "bermuda.places"],
    excludes=["tkinter", "mcp", "pytest", "PIL"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Bermuda", console=False, argv_emulation=False)
coll = COLLECT(exe, a.binaries, a.datas, name="Bermuda")
app = BUNDLE(
    coll,
    name="Bermuda.app",
    icon=os.environ["BERMUDA_ICON"],
    bundle_identifier="io.github.siomvas.bermuda",
    version=VERSION,
    info_plist={
        "CFBundleName": "Bermuda",
        "CFBundleDisplayName": "Bermuda",
        "CFBundleShortVersionString": VERSION,
        "CFBundleVersion": VERSION,
        "NSHumanReadableCopyright": "Vasilis Siomos. GPL-3.0-or-later.",
        "LSApplicationCategoryType": "public.app-category.travel",
        "LSMinimumSystemVersion": "11.3",
        "NSHighResolutionCapable": True,
        # The window loads the page from the local server (http://127.0.0.1).
        "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
    },
)
