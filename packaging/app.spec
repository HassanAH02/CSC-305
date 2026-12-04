# PyInstaller spec for the desktop builds (macOS .app and Linux folder build).
# Build with:  pyinstaller --noconfirm packaging/app.spec
# APP_SRC_DIR must point at the folder holding the `app` package (or, before the
# restructure, Smart_University_Resource_Optimizer.py). prepare_source.sh sets it up.
import os
import sys

from PyInstaller.utils.hooks import collect_submodules

HERE = os.path.abspath(SPECPATH)  # folder containing this spec (packaging/)
SRC_DIR = os.path.abspath(os.environ.get("APP_SRC_DIR", os.path.join(HERE, "..", "build", "src")))
APP_NAME = "Smart University Resource Optimizer"
BUNDLE_ID = "sa.edu.iau.ccsit.resource-optimizer"
VERSION = os.environ.get("APP_VERSION", "1.0.0")

if os.path.isdir(os.path.join(SRC_DIR, "app")):
    sys.path.insert(0, SRC_DIR)
    app_imports = collect_submodules("app")
else:
    app_imports = ["Smart_University_Resource_Optimizer"]

a = Analysis(
    [os.path.join(HERE, "launcher.py")],
    pathex=[SRC_DIR],
    hiddenimports=app_imports + ["tkinter", "tkinter.ttk", "tkinter.messagebox"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="resource-optimizer",
    console=False,
    strip=False,
    upx=False,
    target_arch=os.environ.get("TARGET_ARCH") or None,
)

coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="resource-optimizer")

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name=f"{APP_NAME}.app",
        bundle_identifier=BUNDLE_ID,
        version=VERSION,
        info_plist={
            "CFBundleName": APP_NAME,
            "CFBundleDisplayName": APP_NAME,
            "CFBundleShortVersionString": VERSION,
            "CFBundleVersion": VERSION,
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "11.0",
        },
    )
