# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for building the standalone Sony BIONZ X Mod Manager (Windows, macOS, Linux)."""
import os
import sys
from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = Path(os.environ.get("BIONZX_REPO_ROOT", os.getcwd())).resolve()
PMCA_DIR = Path(os.environ["BIONZX_PMCA_DIR"]).resolve() if os.environ.get("BIONZX_PMCA_DIR") else None
MLV2_DIR = Path(os.environ["BIONZX_MLV2_DIR"]).resolve() if os.environ.get("BIONZX_MLV2_DIR") else None
ARRIVEDERCI_PATH = (
    Path(os.environ["BIONZX_ARRIVEDERCI_PATH"]).resolve()
    if os.environ.get("BIONZX_ARRIVEDERCI_PATH")
    else ROOT / "mods" / "arri_isp" / "arrivederci" / "Arrivederci.mod"
)
WDI_DIR = Path(os.environ["BIONZX_WDI_DIR"]).resolve() if os.environ.get("BIONZX_WDI_DIR") else None
VERSION_FILE = os.environ.get("BIONZX_VERSION_FILE") or None
INCLUDE_DBG = os.environ.get("BIONZX_INCLUDE_DEBUGGER_BIN", "0") == "1"
WEBVIEW2_DIR = Path(os.environ["BIONZX_WEBVIEW2_DIR"]).resolve() if os.environ.get("BIONZX_WEBVIEW2_DIR") else None
WEBVIEW2_VERSION_FILE = os.environ.get("BIONZX_WEBVIEW2_VERSION_FILE") or None
ONEFILE = os.environ.get("BIONZX_ONEFILE", "0") == "1"
# App icon (installer/icons/make_icons.py): .ico for the Windows exe, .icns for the macOS .app.
ICON_DIR = ROOT / "installer" / "icons"
WIN_ICON = ICON_DIR / "bionzx-mod-manager.ico"
MAC_ICON = ICON_DIR / "bionzx-mod-manager.icns"
# macOS only: "universal2" builds one app for Intel and Apple silicon (scripts/build_mod_manager_exe.sh
# --universal2 sets it); unset means the CPU of the Python that runs PyInstaller.
TARGET_ARCH = (os.environ.get("BIONZX_TARGET_ARCH") or None) if sys.platform == "darwin" else None
APP_VERSION = "0.0.0"
if os.environ.get("BIONZX_APP_VERSION_FILE"):
    APP_VERSION = Path(os.environ["BIONZX_APP_VERSION_FILE"]).read_text(encoding="utf-8").strip() or APP_VERSION

datas = [
    (str(ROOT / "tools" / "mod_manager_ui"), "tools/mod_manager_ui"),
    (str(ROOT / "mods" / "menu_touch_full" / "MenuTouchFull.mod"), "bundled_mods"),
    (str(ARRIVEDERCI_PATH), "bundled_mods"),
]
if os.environ.get("BIONZX_APP_VERSION_FILE"):
    datas.append((os.environ["BIONZX_APP_VERSION_FILE"], "."))
for optional_mod in (
    ROOT / "mods" / "rear_lcd_60fps" / "RearLcd60fps.mod",
    ROOT / "mods" / "open_gate" / "OpenGateSensor.mod",
    ROOT / "mods" / "open_gate" / "OpenGate32.mod",
    # One package for both catalog targets (ilce_6400 and ilce_6400a).
    ROOT / "mods" / "wifisync" / "WiFiSync.mod",
    ROOT / "mods" / "film_sims" / "FilmSimulations.mod",
    ROOT / "mods" / "film_sims" / "film_post_mod" / "FilmPost.mod",
    ROOT / "mods" / "mods_tab_look" / "ModsTabLook.mod",
    ROOT / "mods" / "bitrate_boost" / "BitrateBoost.mod",
    ROOT / "mods" / "slog3_ext" / "SLog3Ext.mod",
    ROOT / "mods" / "movie_nr" / "MovieNR.mod",
    ROOT / "mods" / "cine422" / "Cine422.mod",
    ROOT / "mods" / "dcv_soft" / "DcvSoft.mod",
):
    if optional_mod.is_file():
        datas.append((str(optional_mod), "bundled_mods"))

for _target_sub in ("ilce_6400_8257", "ilce_6400a", "ilce_6100", "ilce_7c_203", "ilce_7m3"):
    _target_mods_dir = ROOT / "mods" / _target_sub
    if _target_mods_dir.is_dir():
        for mod_file in sorted(_target_mods_dir.glob("*.mod")):
            datas.append((str(mod_file), f"bundled_mods/{_target_sub}"))

_cine422_7m3 = ROOT / "mods" / "cine422" / "ilce_7m3" / "Cine422.mod"
if _cine422_7m3.is_file():
    datas.append((str(_cine422_7m3), "bundled_mods/ilce_7m3"))
_ssu_7m3 = ROOT / "mods" / "silent_shutter_unlock" / "ilce_7m3" / "SilentShutterUnlock.mod"
if _ssu_7m3.is_file():
    datas.append((str(_ssu_7m3), "bundled_mods/ilce_7m3"))
binaries = []
hiddenimports = [
    "src.a6400.mod_manager",
    "src.a6400.targets.usb_debugger_compat",
    "src.a6400.winusb_transport",
    "src.a6400.usb_debug_ring",
    "tools.camera_debugger",
    "tools.deploy_native_usb_debugger",
    "tools.setup_usb_debugger",
    "src.a6400.mod_manager.usb_driver",
    "src.a6400.mod_manager.driver_broker",
    "src.a6400.mod_manager.ledger",
    "src.a6400.mod_manager.updates",
    "src.a6400.mod_manager.webview_runtime",
    "multiprocessing.connection",
    "tools.research.reload_mod",
    "tools.research.package_mlv2_sd",
    "tools.research.elf_metadata_identity",
]
if sys.platform == "win32":
    # Browser-hosted UI uses comdlg32/shell32 pickers; Tcl/Tk (~9 MB) is not shipped.
    hiddenimports.append("src.a6400.mod_manager.native_dialogs")
else:
    import importlib.util as _ilus

    hiddenimports.append("src.a6400.mod_manager.native_dialogs")
    if _ilus.find_spec("tkinter") is not None:
        hiddenimports += ["tkinter", "tkinter.filedialog"]


def _not_test_or_gui(name: str) -> bool:
    """Drop self-test suites and unused GUIs that collect_submodules would pull in."""
    parts = name.split(".")
    return not any(p in {"SelfTest", "test", "tests", "ui"} for p in parts[1:])

for pkg in ("webview", "libusb_package", "certifi"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h

for pkg in ("usb", "Cryptodome", "elftools", "yaml", "asn1crypto", "axmlparserpy", "tlslite"):
    hiddenimports += collect_submodules(pkg, filter=_not_test_or_gui)

hiddenimports.append("config")
if sys.platform == "win32":
    hiddenimports += collect_submodules("comtypes", filter=_not_test_or_gui)
    hiddenimports += ["win32file", "win32api", "win32con", "pywintypes"]
elif sys.platform.startswith("linux"):
    # pywebview's Qt backend (pywebview[qt]) imports its binding through qtpy at run time;
    # name the WebEngine modules so PyInstaller's PyQt6 hooks bundle QtWebEngineProcess and
    # its resources even when the static analysis misses the qtpy indirection.
    import importlib.util as _ilu

    if _ilu.find_spec("qtpy") is not None and _ilu.find_spec("PyQt6") is not None:
        hiddenimports += [
            "qtpy",
            "PyQt6.QtCore",
            "PyQt6.QtGui",
            "PyQt6.QtWidgets",
            "PyQt6.QtNetwork",
            "PyQt6.QtWebChannel",
            "PyQt6.QtWebEngineCore",
            "PyQt6.QtWebEngineWidgets",
        ]

pathex = [str(ROOT)]
if PMCA_DIR and (PMCA_DIR / "pmca").is_dir() and (PMCA_DIR / "config.py").is_file():
    pathex.append(str(PMCA_DIR))
    datas.append((str(PMCA_DIR / "config.py"), "."))
    datas.append((str(PMCA_DIR / "pmca"), "pmca"))
    if (PMCA_DIR / "certs").is_dir():
        datas.append((str(PMCA_DIR / "certs"), "certs"))
    hiddenimports += collect_submodules("pmca", filter=_not_test_or_gui)  # pmca.ui is PMCA's own Tk GUI

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from src.a6400.mod_manager.tools_bundle import validate_mlv2_build as _validate_mlv2_build

for _env_key in ("BIONZX_MLV2_DIR", "BIONZX_MLV2_DIR_A6400A", "BIONZX_MLV2_DIR_A6100"):
    _raw_mlv2 = os.environ.get(_env_key)
    if not _raw_mlv2:
        continue
    _mlv2_dir = Path(_raw_mlv2).resolve()
    if not _mlv2_dir.is_dir():
        continue
    _tid = _validate_mlv2_build(_mlv2_dir).get("target_id")
    _dest_sub = (
        "bundled_tools/mlv2_ilce_6400a"
        if _tid == "ilce_6400a"
        else ("bundled_tools/mlv2_ilce_6100" if _tid == "ilce_6100" else "bundled_tools/mlv2")
    )
    for fname in ("core.bin", "mlv2.req", "mlv2_guard_arm", "build.json", "shim.bin"):
        candidate = _mlv2_dir / fname
        if candidate.is_file():
            datas.append((str(candidate), _dest_sub))
    for _sh in ("sd_boot.sh", "sd_boot_ilce6400a.sh"):
        _sh_path = ROOT / "tools" / "native_camera" / "mlv2" / _sh
        if _sh_path.is_file():
            datas.append((str(_sh_path), "tools/native_camera/mlv2"))

if WDI_DIR and (WDI_DIR / "wdi-simple.exe").is_file():
    # libwdi WinUSB helper; the app verifies wdi-simple.exe against manifest.json before use.
    for fname in ("wdi-simple.exe", "manifest.json", "LICENSE-libwdi.txt"):
        candidate = WDI_DIR / fname
        if candidate.is_file():
            datas.append((str(candidate), "bundled_tools/libwdi"))

if INCLUDE_DBG:
    for rel in (
        "devcrashday_a6400/a6400_usb_debugd.elf",
        "devcrashday_a6400/hook/usb_debug_launcher.so",
    ):
        candidate = ROOT / rel
        if not candidate.is_file():
            # The standalone build must never need a runtime download (build script verified hashes).
            raise SystemExit(f"USB debugger payload missing: {candidate}")
        datas.append((str(candidate), str(Path(rel).parent).replace("\\", "/")))

if WEBVIEW2_DIR:
    # Microsoft WebView2 Fixed Version runtime, copied as plain files (never analyzed or
    # rewritten). The app points pywebview at <_MEIPASS>/webview2_runtime.
    if not (WEBVIEW2_DIR / "msedgewebview2.exe").is_file():
        raise SystemExit(f"WebView2 runtime folder has no msedgewebview2.exe: {WEBVIEW2_DIR}")
    datas.append((str(WEBVIEW2_DIR), "webview2_runtime"))
    if WEBVIEW2_VERSION_FILE:
        datas.append((WEBVIEW2_VERSION_FILE, "webview2_runtime"))

EXCLUDES = [
    "pytest", "unicorn", "capstone", "PIL", "numpy",
    "Cryptodome.SelfTest", "comtypes.test", "lib2to3", "pydoc_data", "idlelib",
    # pywin32's MFC/Pythonwin GUI layer; only win32file/win32api/pywintypes are used.
    "win32ui", "win32uiole", "pythonwin", "dde",
]
if sys.platform == "win32":
    EXCLUDES += ["tkinter", "_tkinter"]

a = Analysis(
    [str(ROOT / "tools" / "mod_manager_gui.py")],
    pathex=pathex,
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDES,
    noarchive=False,
)

# IntelliSense XML docs shipped inside the pywebview/pythonnet wheels.
# Keep webview/lib/runtimes/* (win-x64, win-x86, win-arm64) because pywebview
# enumerates/copies the runtime folders at startup.
_DROP_PARTS: tuple[str, ...] = ()


def _keep(dest: str) -> bool:
    d = "/" + dest.replace("\\", "/")
    if any(part in d for part in _DROP_PARTS):
        return False
    if d.endswith(".xml") and ("/webview/" in d or "/pythonnet/" in d):
        return False
    return True


a.binaries = [entry for entry in a.binaries if _keep(entry[0])]
if sys.platform == "darwin":
    # pyinstaller-hooks-contrib's usb hook bundles whichever libusb ctypes finds on the build Mac
    # (on the Intel CI Mac: Homebrew's, x86_64 only, which a universal2 app must not ship). Put
    # libusb_package's own copy under that name instead, so pyusb loads the same pinned libusb first
    # on every Mac (tools_bundle.install_pyusb_libusb_backend falls back to that file anyway).
    import libusb_package as _libusb_package

    _pinned_libusb = Path(_libusb_package.__file__).resolve().parent / "libusb-1.0.dylib"
    if _pinned_libusb.is_file():
        a.binaries = [
            (dest, str(_pinned_libusb), kind) if "/" not in dest and dest.startswith("libusb-1.0") else (dest, src, kind)
            for dest, src, kind in a.binaries
        ]
a.datas = [entry for entry in a.datas if _keep(entry[0])]
pyz = PYZ(a.pure)

EXE_ICON = str(WIN_ICON) if sys.platform == "win32" and WIN_ICON.is_file() else None

if ONEFILE:
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name="BionzX-Mod-Manager",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=False,
        version=VERSION_FILE,
        icon=EXE_ICON,
        target_arch=TARGET_ARCH,
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name="BionzX-Mod-Manager",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=False,
        version=VERSION_FILE,
        icon=EXE_ICON,
        target_arch=TARGET_ARCH,
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=False,
        name="BionzX-Mod-Manager",
    )
    if sys.platform == "darwin":
        # dist/BIONZ X Mod Manager.app next to the plain onedir folder; installer/macos/package_dmg.sh
        # turns it into a DMG. User data stays in ~/Library/Application Support/BionzXModManager
        # (tools_bundle.user_data_dir), never inside the bundle.
        app = BUNDLE(
            coll,
            name="BIONZ X Mod Manager.app",
            icon=str(MAC_ICON) if MAC_ICON.is_file() else None,
            bundle_identifier="io.github.ivica00.bionzx.modmanager",
            version=APP_VERSION,
            info_plist={
                "CFBundleName": "BIONZ X Mod Manager",
                "CFBundleDisplayName": "BIONZ X Mod Manager",
                "CFBundleShortVersionString": APP_VERSION,
                "CFBundleVersion": APP_VERSION,
                "LSApplicationCategoryType": "public.app-category.photography",
                "LSMinimumSystemVersion": "11.0",
                "NSHighResolutionCapable": True,
                "NSRemovableVolumesUsageDescription": (
                    "The Mod Manager reads and writes mods on the camera's SD card."
                ),
            },
        )
