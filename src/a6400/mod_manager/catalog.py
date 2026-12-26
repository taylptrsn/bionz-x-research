"""Catalog of built-in runtime SMOD mods, custom .mod imports, and permanent PMCA tweaks."""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path

from .smod import SmodError, parse_smod, validate_mod_filename
from .tools_bundle import (
    ARRIVEDERCI_V5_ASSET,
    MLV2_RELEASE_TAG,
    bundle_root,
    find_arrivederci_v5,
    repo_root,
    user_data_dir,
)

MAX_ACTIVE_RUNTIME_MODS = 12

# Filenames of previously bundled built-in mods that were retired or merged into another mod.
# Keeping them in managed_filenames ensures USB and SD sync remove obsolete staged copies
# while leaving unrelated user-placed .mod files untouched.
RETIRED_MANAGED_MOD_FILENAMES: tuple[str, ...] = ("MovieFilmSims.mod",)

# Hard runtime mod filename dependencies enforced across Mod Manager, SD sync, and CLI flashers.
REQUIRED_MOD_FILENAME_DEPS: dict[str, tuple[str, ...]] = {
    "filmsimulations.mod": ("MenuTouchFull.mod",),
}

# WiFiSync is one package for every body it has a camera profile for
# (mods/wifisync/README.md, "Camera profiles"): the same file and texts on each target.
_WIFISYNC_SUMMARY = (
    "Sends your photos to the phone over Wi-Fi: a 5 GHz access point on the camera serves "
    "new .JPG / .ARW files in the background (port 8765)."
)
_WIFISYNC_DETAILS = (
    "One SMOD v2 package for the ILCE-6400 2.00 (builds 8.2.5.7 and 8.2.6.0), ILCE-6400A 1.01, "
    "ILCE-6100 and ILCE-7RM3A: at ON it picks the camera profile that matches the body and its "
    "libraries, and refuses ON on any other. Reads the card read-only; E:\\mods\\wifisync.cfg "
    "sets the network name, password and channel."
)
_WIFISYNC_WARNING = (
    "Turn WiFiSync OFF in camera MENU -> Mods before power-off. Without E:\\mods\\wifisync.cfg "
    "on the card its Wi-Fi uses a published password: anyone nearby can join and fetch your photos."
)
_WIFISYNC_PATHS = ("bundled_mods/WiFiSync.mod", "mods/wifisync/WiFiSync.mod")
_WIFISYNC_BUILD_GLOBS = ("artifacts/tests/wifisync-build/WiFiSync.mod",)


@dataclass(frozen=True)
class BuiltinModSpec:
    id: str
    title: str
    filename: str
    summary: str
    details: str
    status: str
    target_note: str
    candidate_paths: tuple[str, ...]
    artifact_globs: tuple[str, ...] = ()
    exclusive_group: str | None = None
    requires_ack: bool = False
    warning: str | None = None
    unavailable_reason: str | None = None
    default_enabled: bool = False
    flagship: bool = False
    device_tested: bool = False
    author: str | None = None
    requires_mods: tuple[str, ...] = ()


BUILTIN_RUNTIME_MODS: tuple[BuiltinModSpec, ...] = (
    BuiltinModSpec(
        id="menu_touch_full",
        title="Menu Touch Full (MTF2)",
        filename="MenuTouchFull.mod",
        summary="Full touch navigation across Sony's menu tabs, page dots, popups, and swipe paging.",
        details=(
            "Adds tab taps, page-dot taps, horizontal swipe paging, 1st-tap row select / "
            "2nd-tap popup open, popup option taps, vertical swipe scrolling, and outside-tap close. "
            "User-toggled ON / OFF in MENU -> Mods."
        ),
        status="verified",
        target_note="ILCE-6400 (FW 2.00)",
        candidate_paths=(
            "bundled_mods/MenuTouchFull.mod",
            "mods/menu_touch_full/MenuTouchFull.mod",
            "bundled_mods/ilce_6400_8257/MenuTouchFull.mod",
            "mods/ilce_6400_8257/MenuTouchFull.mod",
        ),
        artifact_globs=("artifacts/tests/mtf-v2-build-8257/MenuTouchFull.mod",),
        default_enabled=False,
    ),
    BuiltinModSpec(
        id="arrivederci",
        title="Arrivederci Live (2D Cinema & Aerochrome LUTs)",
        filename="Arrivederci.mod",
        summary="Live-View 60 fps 2D preset selector: Phantom G4 (5 variants), ARRI Classic, S-Cinetone, and Aerochrome.",
        details=(
            "2D category + vertical sub-variant drawer with 60 fps zero-flicker OSD and live 3-stage "
            "ISP commit (EC gamma, B8 3x3 matrix, 5x9x9 YCbCr 3D LUT) for S-Log3 / S-Gamut3.Cine."
        ),
        status="verified",
        target_note="ILCE-6400 (FW 2.00) · Movie PP S-Log3",
        candidate_paths=(
            "mods/arri_isp/arrivederci/ArrivederciLive.mod",
            "bundled_mods/Arrivederci.mod",
            "mods/arri_isp/arrivederci/Arrivederci.mod",
        ),
        artifact_globs=(
            "artifacts/tests/arrivederci-live-build-*/Arrivederci.mod",
            "artifacts/tests/arrivederci-v3-build-*/Arrivederci.mod",
            "artifacts/tests/arrivederci-v2-build-*/Arrivederci.mod",
        ),
        exclusive_group="movie_slog3",
        requires_ack=True,
        warning=(
            "Select 0: STOCK (OFF) in Arrivederci before power-off "
            "(B8 color matrix persists in Backup.bin)."
        ),
    ),
    BuiltinModSpec(
        id="rear_lcd_60fps",
        title="Rear LCD 60fps (High Quality)",
        filename="RearLcd60fps.mod",
        summary="Unlocks 59.94 fps (60 fps) Live-View on the rear LCD while keeping Display Quality = High on EVF.",
        details=(
            "Hooks Backup_read (libbackup.so+0x1204) to override BK4 0x01071489 (NoAdapter High Rear LCD EE "
            "FrameRate) from 30 fps (0x02) to 60 fps (0x01) in RAM without touching Backup.bin, EVF High "
            "Quality (1996x800), or LA-EA mount-adapter paths, and applies live on ON/OFF when Rear LCD is active."
        ),
        status="usable",
        target_note="ILCE-6400 (FW 2.00) · Tried on a real ILCE-6400 (8.2.5.7)",
        candidate_paths=(
            "bundled_mods/RearLcd60fps.mod",
            "mods/rear_lcd_60fps/RearLcd60fps.mod",
        ),
        artifact_globs=("artifacts/tests/rlcd60-ilce6400*/RearLcd60fps.mod",),
    ),
    BuiltinModSpec(
        id="mods_tab_look",
        title="Mods Tab Icon (ModsTabLook)",
        filename="ModsTabLook.mod",
        summary="Renders the custom MODS tab icon artwork instead of reusing the 6th tab star icon.",
        details=(
            "Relocatable SMOD v2 module with AUTO_ON flag. Automatically enables once listed by Mod Loader v2."
        ),
        status="usable",
        target_note="ILCE-6400 (FW 2.00)",
        candidate_paths=(
            "bundled_mods/ModsTabLook.mod",
            "mods/mods_tab_look/ModsTabLook.mod",
            "bundled_mods/ilce_6400_8257/ModsTabLook.mod",
            "mods/ilce_6400_8257/ModsTabLook.mod",
        ),
        artifact_globs=("artifacts/tests/mtl-v2-build-*/ModsTabLook.mod",),
        unavailable_reason=(
            "ModsTabLook.mod is not built on disk yet (build via WSL: "
            "mods/mods_tab_look/build_mtl_v2_wsl.sh)."
        ),
    ),
    BuiltinModSpec(
        id="open_gate_v3",
        title="Open Gate 3:2 (5.1K 4K + 1080p M10)",
        filename="OpenGate.mod",
        summary="Camera-verified Path A 3:2 Open Gate Movie recording (5.1K -> 3840x2160 & 1080p M10) with live 3:2 DAR metadata.",
        details=(
            "Unified SMOD v2 + SMNU submenu + live libmpr.so tkhd 3:2 DAR hook. Keeps encoder canvas "
            "stock (3840x2160 / 1920x1080) for zero stutter or seam; compatible with Arrivederci and Cine422."
        ),
        status="verified",
        target_note="ILCE-6400 (FW 2.00) · Camera Verified",
        candidate_paths=(
            "bundled_mods/OpenGate.mod",
            "mods/opengate_v3/OpenGate.mod",
        ),
        artifact_globs=("artifacts/tests/og-v3-*/OpenGate.mod",),
        exclusive_group="open_gate",
        requires_ack=True,
        warning=(
            "Requires ILCE-6400 FW 2.00 (8.2.6.0). Keeps encoder canvas stock with live 3:2 DAR; "
            "turn OFF before switching to other Open Gate mods."
        ),
    ),
    BuiltinModSpec(
        id="open_gate_sensor",
        title="Open Gate 3:2 (Sensor Stage)",
        filename="OpenGateSensor.mod",
        summary="3-tier 3:2 sensor gate (5.1K True 4K 5064x3376, 6K Reg01 6000x4000, or Full-FOV 1996x1332) into stock 3840x2160 / 1920x1080.",
        details=(
            "SMOD v2 + SMNU submenu sensor stage: defaults to 5.1K True 4K (unbinned Mode 16/17 5064x3376 @ 24p/25p "
            "& Mode 15 4140x2760 @ 30p with FE <= 3445), plus experimental 6K Reg01 Full (reg 0x0001=0x40 + 6000x4000) "
            "and Full-FOV 2K (Mode 10 1996x1332), leaving DMM/VPI/DVENC/libmpr stock."
        ),
        status="experimental",
        target_note="ILCE-6400 (FW 2.00) · QEMU/Unicorn Verified",
        candidate_paths=(
            "bundled_mods/OpenGateSensor.mod",
            "mods/open_gate/OpenGateSensor.mod",
        ),
        exclusive_group="open_gate",
        requires_ack=True,
        warning=(
            "Emulator-verified (Unicorn + live sony-a6400 QEMU). Defaults to 5.1K True 4K (5064x3376 "
            "unbinned 3:2 in stock 16:9 container). Test this stage before Full."
            " HD routing is experimental and off by default; a failing setting reboots the camera."
        ),
    ),
    BuiltinModSpec(
        id="open_gate_32",
        title="Open Gate 3:2 (5.1K / 6K / Full-FOV -> 3240x2160 + Submenu)",
        filename="OpenGate32.mod",
        summary="3-tier 3:2 Open Gate Movie recording (5.1K True 4K 5064x3376, 6K Reg01 6000x4000, Full-FOV 2K) -> 3240x2160 / 1620x1080.",
        details=(
            "SMOD v2 + 4-row SMNU submenu mod: defaults to 5.1K True 4K (17.1 MP 5064x3376 @ 24p/25p & 11.4 MP "
            "4140x2760 @ 30p supersampled into 3240x2160 with stock FE <= 3445), plus 6K Reg01 Full (reg 0x0001=0x40 "
            "+ 6000x4000) and Full-FOV 2K (Mode 10 1996x1332), synchronized across DMM/VPI/DVENC/libmpr."
        ),
        status="experimental",
        target_note="ILCE-6400 (FW 2.00) · QEMU/Unicorn Verified",
        candidate_paths=(
            "bundled_mods/OpenGate32.mod",
            "mods/open_gate/OpenGate32.mod",
        ),
        exclusive_group="open_gate",
        requires_ack=True,
        warning=(
            "Emulator-verified (Unicorn + live sony-a6400 QEMU). Defaults to 5.1K True 4K (5064x3376 -> "
            "3240x2160 3:2). Verify Sensor Stage first."
            " HD routing is experimental and off by default; a failing setting reboots the camera."
        ),
    ),
    BuiltinModSpec(
        id="wifisync",
        title="WiFiSync (Wi-Fi Photo Transfer)",
        filename="WiFiSync.mod",
        summary=_WIFISYNC_SUMMARY,
        details=_WIFISYNC_DETAILS,
        status="usable",
        target_note="ILCE-6400 (FW 2.00) · Tried on a real ILCE-6400 (8.2.5.7)",
        candidate_paths=_WIFISYNC_PATHS,
        artifact_globs=_WIFISYNC_BUILD_GLOBS,
        requires_ack=True,
        warning=_WIFISYNC_WARNING,
    ),
    BuiltinModSpec(
        id="film_simulations",
        title="Fujifilm Film Simulations (Photo & Movie)",
        filename="FilmSimulations.mod",
        summary=(
            "Unified 16:9 HUD-safe Live View ribbon & persistent simulation badge for 13 Fujifilm & film looks "
            "across Stills (PP Off), Movie Standard (PP Off), and Movie S-Log3 (PP8); simple ON/OFF switch in Mods."
        ),
        details=(
            "Universal SMOD v2 Live View ribbon (ILCE-6400 FW 2.00 builds 8.2.5.7 & 8.2.6.0): "
            "user-toggled ON / OFF in MENU -> Mods (starts collapsed as a HUD-safe simulation badge "
            "with zero ISP writes until you pick a look). Automatically detects PP Off (Stills & Movie Standard), PP8 "
            "(Movie S-Log3 / S-Gamut3.Cine with live COLOR_B8 + cc_out double-buffer updates), or "
            "Other PP (clean PP BYPASS), keeps independent Stills vs PP8 look memory, gates "
            "Still-only [Grain]/[Hal] chips in PP8, and restores both pipelines on OFF or KEY_POWER_OFF (H01). "
            "Publishes /tmp_bt/mods/fuji_recipe_state.bin for FilmPost.mod Follow mode."
        ),
        status="verified",
        target_note="ILCE-6400 (FW 2.00, 8.2.5.7) · Device tested (E0822/E0823) · Photo & Movie (PP Off + S-Log3 PP8)",
        candidate_paths=(
            "bundled_mods/FilmSimulations.mod",
            "mods/film_sims/FilmSimulations.mod",
        ),
        requires_ack=True,
        warning=(
            "Starts collapsed as a HUD-safe simulation badge (FS / P8) when toggled ON in MENU -> Mods, "
            "and restores stock Photo + Movie tables when turned OFF or on KEY_POWER_OFF (H01). "
            "Pairs with FilmPost.mod Follow mode."
        ),
        flagship=True,
        device_tested=True,
        author="taylptrsn",
        requires_mods=("menu_touch_full",),
    ),
    BuiltinModSpec(
        id="film_post",
        title="Film Post (Grain, Chrome & Clarity)",
        filename="FilmPost.mod",
        summary=(
            "In-camera JPEG post-processing (film grain, halation, Color Chrome, clarity) "
            "with user-toggled ON / OFF in MENU -> Mods, defaulting to Follow FilmSim mode with zero-cost Stock bypass."
        ),
        details=(
            "Hooks JPEG encode to apply configurable film grain, halation, color chrome, clarity, and toning. "
            "User-toggled ON / OFF in MENU -> Mods; defaults to Follow FilmSim mode reading "
            "/tmp_bt/mods/fuji_recipe_state.bin from FilmSimulations.mod, bypassing cleanly when "
            "FilmSimulations.mod is on STOCK (OFF) or Grain/Halation are Off. Includes an optional "
            "Mods-tab submenu (Follow FilmSim | Manual | Off)."
        ),
        status="verified",
        target_note="ILCE-6400 (FW 2.00, 8.2.5.7) · Device tested (E0822) · Companion to FilmSimulations.mod",
        candidate_paths=(
            "bundled_mods/FilmPost.mod",
            "mods/film_sims/film_post_mod/FilmPost.mod",
        ),
        requires_ack=True,
        warning=(
            "User-toggled ON / OFF in MENU -> Mods; defaults to Follow FilmSim mode (zero-cost bypass "
            "when FilmSimulations.mod is on STOCK/Off). Hardware-verified on ILCE-6400 8.2.5.7 across "
            "Follow-mode single shots, RAW+JPEG bursts, and fp_off detach (E0822)."
        ),
        flagship=True,
        device_tested=True,
        author="taylptrsn",
    ),
    BuiltinModSpec(
        id="mods_ui",
        title="Mods UI (60 FPS Touch Card Menu)",
        filename="ModsUI.mod",
        summary="60 FPS animated dark card UI & touch controls for the Mods tab (preserves Sony top tab bar).",
        details=(
            "SMOD v2 InfraInput::SendAttachEvent hook port for ILCE-6400 2.00 (8.2.5.7, libObj.so + 0x8604b4, "
            "Unicorn-verified): replaces the Tab 7 Mods list below y=66 with a 60 FPS animated card menu "
            "using MlUiApi v1."
        ),
        status="experimental",
        target_note="ILCE-6400 (FW 2.00, 8.2.5.7) · Unicorn-verified",
        candidate_paths=(
            "bundled_mods/ilce_6400_8257/ModsUI.mod",
            "mods/ilce_6400_8257/ModsUI.mod",
        ),
        default_enabled=False,
    ),
    BuiltinModSpec(
        id="cine422",
        title="Cine422 (4K 10-bit / 6K-1080p / DCV / NR)",
        filename="Cine422.mod",
        summary="All-in-one cinema video suite: 4K 10b 4:2:0/4:2:2 All-I, 6K->1080p 10b, up to 240 Mbps, DCV Soft 50%, Movie NR Off.",
        details=(
            "SMOD v2 + 5-row SMNU submenu mod for retail ILCE-6400 2.00 (8.2.5.7, av-cam.bin 90d515cf..., "
            "Unicorn-verified): patches config_start_param_avc, create_ch, SSYC/APL0/IMOLA (6K-1080p), "
            "DCV Soft 50% bind-mounts, and CAMNRMOV with CamShadow Backup-redirect guard."
        ),
        status="experimental",
        target_note="ILCE-6400 (FW 2.00, 8.2.5.7) · Unicorn-verified",
        candidate_paths=(
            "bundled_mods/Cine422.mod",
            "mods/cine422/Cine422.mod",
            "bundled_mods/ilce_6400_8257/Cine422.mod",
            "mods/ilce_6400_8257/Cine422.mod",
        ),
        requires_ack=True,
        warning=(
            "Retail 8.2.5.7 Unicorn-verified (not yet tested on physical hardware). "
            "Turn Cine422 OFF in MENU -> Mods before power-off."
        ),
        default_enabled=False,
    ),
    BuiltinModSpec(
        id="silent_shutter_unlock",
        title="Silent Shutter Unlock (PP / Flash / HDR / MFNR / Auto)",
        filename="SilentShutterUnlock.mod",
        summary=(
            "Unlocks Picture Profile, Picture Effect, Auto HDR/DRO, Multi Frame NR, P/A/S/M, "
            "and Flash/Strobe (up to 1/20 s sync) while Silent Shooting is active."
        ),
        details=(
            "RAM-only SMOD v2 port for retail ILCE-6400 2.00 (8.2.5.7, ExcMgr libObj.so + 0x00c70920, "
            "strobe gate + 0x00abce76, DefInh::sm_refTbl + 0x000208b8, Unicorn-verified): bypasses ExcMgr "
            "exclusion checks, clears 461 DefInh grey-out bits, and opens the libObj.so strobe-OFF gate. "
            "Restores all 461 DefInh bits and the strobe gate on OFF."
        ),
        status="experimental",
        target_note="ILCE-6400 (FW 2.00, 8.2.5.7) · Unicorn-verified",
        candidate_paths=(
            "bundled_mods/ilce_6400_8257/SilentShutterUnlock.mod",
            "mods/ilce_6400_8257/SilentShutterUnlock.mod",
        ),
        requires_ack=True,
        warning=(
            "Retail 8.2.5.7 Unicorn-verified (not yet tested on physical hardware). "
            "Flash sync in Silent Shooting is physically limited to 1/20 s or slower; "
            "do not load together with SilentFlashUnlock."
        ),
        default_enabled=False,
    ),
)

SUPPORTED_CATALOG_TARGETS: tuple[str, ...] = ("ilce_6400", "ilce_6400a", "ilce_6100", "ilce_7c", "ilce_7c_203", "ilce_7m3")

BUILTIN_RUNTIME_MODS_ILCE6400A: tuple[BuiltinModSpec, ...] = (
    BuiltinModSpec(
        id="menu_touch_full",
        title="Menu Touch Full (MTF2)",
        filename="MenuTouchFull.mod",
        summary="Full touch navigation across Sony's menu tabs, page dots, popups, and swipe paging.",
        details=(
            "Relocatable SMOD v2 port for ILCE-6400A (FW 1.01): tab taps, page-dot taps, horizontal swipe "
            "paging, 1st-tap row select / 2nd-tap popup open, popup option taps, vertical swipe scrolling, "
            "and outside-tap close. User-toggled ON / OFF in MENU -> Mods."
        ),
        status="usable",
        target_note="ILCE-6400A (FW 1.01) · QEMU/Unicorn Verified",
        candidate_paths=(
            "bundled_mods/MenuTouchFull.mod",
            "mods/menu_touch_full/MenuTouchFull.mod",
            "bundled_mods/ilce_6400a/MenuTouchFull.mod",
            "mods/ilce_6400a/MenuTouchFull.mod",
        ),
        artifact_globs=("artifacts/tests/mods-ilce6400a-*/mtf/MenuTouchFull.mod",),
        default_enabled=False,
    ),
    BuiltinModSpec(
        id="arrivederci",
        title="Arrivederci v5 (ARRI Classic Look)",
        filename="Arrivederci.mod",
        summary="ARRI LogC3 Classic tone curve, Q10 matrix, SABIN filters, and 3D LUT for ILCE-6400A S-Log3.",
        details=(
            "Port of Arrivederci v5 to ILCE-6400A (FW 1.01): swaps S-Log3 EC gamma (0x03e560c4), B8 "
            "S-Gamut3.Cine matrix (0x0444fdc8), SABIN 4K tap tables, and 3D LUT (0x044b191b / 0x0444ed96)."
        ),
        status="usable",
        target_note="ILCE-6400A (FW 1.01) · Movie PP S-Log3",
        candidate_paths=(
            "bundled_mods/ilce_6400a/Arrivederci.mod",
            "mods/ilce_6400a/Arrivederci.mod",
        ),
        artifact_globs=("artifacts/tests/mods-ilce6400a-*/arrivederci/Arrivederci.mod",),
        requires_ack=True,
        warning=(
            "Turn Arrivederci OFF in camera MENU -> Mods before power-off "
            "(color matrix persists in Backup.bin)."
        ),
    ),
    BuiltinModSpec(
        id="mods_tab_look",
        title="Mods Tab Icon (ModsTabLook)",
        filename="ModsTabLook.mod",
        summary="Renders the custom MODS tab icon artwork instead of reusing the 6th tab star icon.",
        details=(
            "Relocatable SMOD v2 module with AUTO_ON flag targeting ILCE-6400A libObj.so (+0x7e662e). "
            "Automatically enables once listed by Mod Loader v2."
        ),
        status="usable",
        target_note="ILCE-6400A (FW 1.01) · QEMU/Unicorn Verified",
        candidate_paths=(
            "bundled_mods/ModsTabLook.mod",
            "mods/mods_tab_look/ModsTabLook.mod",
            "bundled_mods/ilce_6400a/ModsTabLook.mod",
            "mods/ilce_6400a/ModsTabLook.mod",
        ),
        artifact_globs=("artifacts/tests/mods-ilce6400a-*/mtl/ModsTabLook.mod",),
    ),
    BuiltinModSpec(
        id="rear_lcd_60fps",
        title="Rear LCD 60fps (High Quality)",
        filename="RearLcd60fps.mod",
        summary="Unlocks 59.94 fps (60 fps) Live-View on the rear LCD while keeping Display Quality = High on EVF.",
        details=(
            "Relocatable SMOD v2 port for ILCE-6400A (FW 1.01): hooks Backup_read (libbackup.so+0x1204) to "
            "override BK4 0x01071489 (NoAdapter High Rear LCD EE FrameRate) from 30 fps (0x02) to 60 fps "
            "(0x01) in RAM without touching Backup.bin, EVF High Quality, or LA-EA adapter paths, and applies "
            "live on ON/OFF when Rear LCD is active."
        ),
        status="usable",
        target_note="ILCE-6400A (FW 1.01) · Unicorn Verified",
        candidate_paths=(
            "bundled_mods/RearLcd60fps.mod",
            "mods/rear_lcd_60fps/RearLcd60fps.mod",
            "bundled_mods/ilce_6400a/RearLcd60fps.mod",
            "mods/ilce_6400a/RearLcd60fps.mod",
        ),
        artifact_globs=("artifacts/tests/rlcd60-ilce6400a*/RearLcd60fps.mod",),
    ),
    BuiltinModSpec(
        id="open_gate_v3",
        title="Open Gate 3:2 (5.1K 4K + 1080p M10)",
        filename="OpenGate.mod",
        summary="Camera-verified Path A 3:2 Open Gate Movie recording (5.1K -> 3840x2160 & 1080p M10) with live 3:2 DAR metadata.",
        details=(
            "Unified SMOD v2 + SMNU submenu + live libmpr.so tkhd 3:2 DAR hook. Keeps encoder canvas "
            "stock (3840x2160 / 1920x1080) for zero stutter or seam; compatible with Arrivederci and Cine422."
        ),
        status="verified",
        target_note="ILCE-6400 (FW 2.00) · Camera Verified",
        candidate_paths=(
            "bundled_mods/OpenGate.mod",
            "mods/opengate_v3/OpenGate.mod",
        ),
        artifact_globs=("artifacts/tests/og-v3-*/OpenGate.mod",),
        exclusive_group="open_gate",
        requires_ack=True,
        warning=(
            "Requires ILCE-6400 FW 2.00 (8.2.6.0). Keeps encoder canvas stock with live 3:2 DAR; "
            "turn OFF before switching to other Open Gate mods."
        ),
    ),
    BuiltinModSpec(
        id="open_gate_sensor",
        title="Open Gate 3:2 (Sensor Stage)",
        filename="OpenGateSensor.mod",
        summary="3-tier 3:2 sensor gate (5.1K True 4K 5064x3376, 6K Reg01 6000x4000, or Full-FOV 1996x1332) into stock 3840x2160 / 1920x1080.",
        details=(
            "ILCE-6400A 1.01 SMOD v2 + SMNU sensor stage: defaults to 5.1K True 4K (unbinned Mode 16/17 5064x3376 "
            "@ 24p/25p & Mode 15 4140x2760 @ 30p with FE <= 3445), plus experimental 6K Reg01 Full (reg 0x0001=0x40 "
            "+ 6000x4000) and Full-FOV 2K (Mode 10 1996x1332), leaving DMM/VPI/DVENC/libmpr stock."
        ),
        status="experimental",
        target_note="ILCE-6400A (FW 1.01) · Unicorn Verified",
        candidate_paths=(
            "bundled_mods/ilce_6400a/OpenGateSensor.mod",
            "mods/ilce_6400a/OpenGateSensor.mod",
        ),
        exclusive_group="open_gate",
        requires_ack=True,
        warning=(
            "Emulator-verified. Defaults to 5.1K True 4K (5064x3376 unbinned 3:2 in stock 16:9 container, "
            "avoiding E0728 Lost CAMOUT_V). Test first."
            " HD routing is experimental and off by default; a failing setting reboots the camera."
        ),
    ),
    BuiltinModSpec(
        id="open_gate_32",
        title="Open Gate 3:2 (5.1K / 6K / Full-FOV -> 3240x2160 + Submenu)",
        filename="OpenGate32.mod",
        summary="3-tier 3:2 Open Gate Movie recording (5.1K True 4K 5064x3376, 6K Reg01 6000x4000, Full-FOV 2K) -> 3240x2160 / 1620x1080.",
        details=(
            "Full SMOD v2 + 4-row SMNU submenu port for ILCE-6400A 1.01: defaults to 5.1K True 4K (5064x3376 "
            "@ 24p/25p & 4140x2760 @ 30p -> 3240x2160), plus 6K Reg01 Full (reg 0x0001=0x40 + 6000x4000) "
            "and Full-FOV 2K (Mode 10 1996x1332), synchronized across DMM/VPI/DVENC/libmpr."
        ),
        status="experimental",
        target_note="ILCE-6400A (FW 1.01) · Unicorn Verified",
        candidate_paths=(
            "bundled_mods/ilce_6400a/OpenGate32.mod",
            "mods/ilce_6400a/OpenGate32.mod",
        ),
        exclusive_group="open_gate",
        requires_ack=True,
        warning=(
            "Emulator-verified. Defaults to 5.1K True 4K (5064x3376 -> 3240x2160 3:2) and restores stock on OFF. "
            "Verify Sensor Stage first."
            " HD routing is experimental and off by default; a failing setting reboots the camera."
        ),
    ),
    BuiltinModSpec(
        id="wifisync",
        title="WiFiSync (Wi-Fi Photo Transfer)",
        filename="WiFiSync.mod",
        summary=_WIFISYNC_SUMMARY,
        details=_WIFISYNC_DETAILS,
        status="usable",
        target_note="ILCE-6400A (FW 1.01) · QEMU/Unicorn Verified",
        candidate_paths=_WIFISYNC_PATHS,
        artifact_globs=_WIFISYNC_BUILD_GLOBS,
        requires_ack=True,
        warning=_WIFISYNC_WARNING,
    ),
    BuiltinModSpec(
        id="open_gate_5400_test",
        title="Open Gate 5400 Test (LIRO Only)",
        filename="OpenGate_5400_Test.mod",
        summary="Experimental 5400x3600 sensor + DMM/VPI/VENC LIRO RAM test leaving libmpr.so untouched.",
        details="Applies the 27 u32 + 14 u16 av-cam.bin 1.01 OpenGate swaps in LIRO RAM with m=skip.",
        status="experimental",
        target_note="ILCE-6400A (FW 1.01) · Diagnostic",
        candidate_paths=(
            "bundled_mods/ilce_6400a/OpenGate_5400_Test.mod",
            "mods/ilce_6400a/OpenGate_5400_Test.mod",
        ),
        exclusive_group="open_gate",
        requires_ack=True,
        warning="Diagnostic LIRO-only OpenGate test; mutually exclusive with other OpenGate stages.",
    ),
    BuiltinModSpec(
        id="rcraw_enable_test",
        title="RCRAW Enable Test",
        filename="RCRAW_Enable_Test.mod",
        summary="Guarded >8-bit RCRAW global enable toggle (0x043f2b04) and AIF0 W1/W2 diagnostic logger.",
        details=(
            "Swaps RCRAW_EN (0x043f2b04) 0 <-> 1 on ILCE-6400A 1.01 and logs RDRAW (0x043f2ec0), "
            "D1534 (0x043f2828), AIF0 W1/W2, and 0xF30317C8 to /tmp_bt/mods/rcraw_enable_test.log."
        ),
        status="experimental",
        target_note="ILCE-6400A (FW 1.01) · Diagnostic",
        candidate_paths=(
            "bundled_mods/ilce_6400a/RCRAW_Enable_Test.mod",
            "mods/ilce_6400a/RCRAW_Enable_Test.mod",
        ),
        requires_ack=True,
        warning="Diagnostic >8-bit RCRAW gate probe; logs state transitions under /tmp_bt/mods/.",
    ),
    BuiltinModSpec(
        id="rcraw_w2_probe",
        title="RCRAW W2 Read-Only Probe",
        filename="RCRAW_W2_Probe.mod",
        summary="Strictly read-only AIF0/AIF1 W1/W2 and SET_RAW_EXTERNAL_OUTPUT (0x044295bc) snapshot.",
        details="Opens /dev/mem O_RDONLY and records AIF0/AIF1 DMA channel registers plus RAW_EXT state.",
        status="usable",
        target_note="ILCE-6400A (FW 1.01) · Read-Only Diagnostic",
        candidate_paths=(
            "bundled_mods/ilce_6400a/RCRAW_W2_Probe.mod",
            "mods/ilce_6400a/RCRAW_W2_Probe.mod",
        ),
    ),
    BuiltinModSpec(
        id="photon_bin_6mp",
        title="PhotonBin 6MP (Low-Light RAW Convergence)",
        filename="PhotonBin6MP.mod",
        summary=(
            "Pre-demosaic 4x4->2x2 Bayer / 2x2 Mono RAW photon convergence into 6 MP .ARW "
            "plus IMX284 Mconv HCG and 14-bit 1H2H analog overrides via nested menu."
        ),
        details=(
            "Combines Option 3 IMX284 floating-diffusion conversion gain (Force HCG +9.8 dB / Auto / LCG) "
            "and Bulb/Silent 14-bit 1H2H readout overrides in av-cam.bin with Option 1 pre-demosaic "
            "4-photosite convergence (3008x2008 / 3000x2000 active) into 16-bit Uncompressed, 14-bit "
            "Uncompressed, or 14-bit Sony cRAW .ARW files. Configurable live via a 6-item nested submenu."
        ),
        status="experimental",
        target_note="ILCE-6400A (FW 1.01) · QEMU/Unicorn Verified",
        candidate_paths=(
            "bundled_mods/ilce_6400a/PhotonBin6MP.mod",
            "mods/ilce_6400a/PhotonBin6MP.mod",
        ),
        artifact_globs=("artifacts/mods/ilce_6400a/photon_bin_6mp/PhotonBin6MP.mod",),
    ),
    BuiltinModSpec(
        id="usb_streaming_test",
        title="USB Streaming Test (QEMU Action)",
        filename="UsbStreamingTest.mod",
        summary="QEMU-guarded command-item mod triggering UsbControl configure/start on ILCE-6400A 1.01.",
        details=(
            "Verifies ILCE-6400A 1.01 libUsbControl.so, libMWF.so, and libc-2.11.2.so FNV-1a and prologue "
            "bytes before dispatching UsbControl events. Refuses execution outside QEMU by default."
        ),
        status="experimental",
        target_note="ILCE-6400A (FW 1.01) · QEMU Only",
        candidate_paths=(
            "bundled_mods/ilce_6400a/UsbStreamingTest.mod",
            "mods/ilce_6400a/UsbStreamingTest.mod",
        ),
        requires_ack=True,
        warning="QEMU-only action item; refuses real-camera execution unless explicitly compiled with override.",
    ),
)

BUILTIN_RUNTIME_MODS_ILCE6100: tuple[BuiltinModSpec, ...] = (
    BuiltinModSpec(
        id="photon_bin_6mp",
        title="PhotonBin 6MP (Low-Light RAW Convergence)",
        filename="PhotonBin6MP.mod",
        summary=(
            "Pre-demosaic 4x4->2x2 Bayer / 2x2 Mono RAW photon convergence into 6 MP .ARW "
            "plus IMX284 Mconv HCG and 14-bit 1H2H analog overrides via nested menu."
        ),
        details=(
            "Hardware-verified port for ILCE-6100 (FW 1.00, E9104): combines IMX284 floating-diffusion "
            "conversion gain (Force HCG +9.8 dB / Auto / LCG) and Bulb/Silent 14-bit 1H2H readout "
            "overrides in av-cam.bin with pre-demosaic 4-photosite convergence (3008x2008 / 3000x2000 "
            "active) into 16-bit Uncompressed, 14-bit Uncompressed, or 14-bit Sony cRAW .ARW files."
        ),
        status="verified",
        target_note="ILCE-6100 (FW 1.00) · Hardware Verified (E9104)",
        candidate_paths=(
            "bundled_mods/ilce_6100/PhotonBin6MP.mod",
            "mods/ilce_6100/PhotonBin6MP.mod",
        ),
        artifact_globs=("artifacts/mods/ilce_6100/photon_bin_6mp/PhotonBin6MP.mod",),
        default_enabled=True,
    ),
    BuiltinModSpec(
        id="open_gate_32",
        title="Open Gate 3:2 (5.1K / 6K / Full-FOV -> 3240x2160 + Submenu)",
        filename="OpenGate32.mod",
        summary="3-tier 3:2 Open Gate Movie recording (5.1K True 4K 5064x3376, 6K Reg01 6000x4000, Full-FOV 2K) -> 3240x2160 / 1620x1080.",
        details=(
            "Full SMOD v2 + 4-row SMNU submenu port for ILCE-6100 1.00: defaults to 5.1K True 4K (5064x3376 "
            "@ 24p/25p & 4140x2760 @ 30p -> 3240x2160), plus 6K Reg01 Full (reg 0x0001=0x40 + 6000x4000) "
            "and Full-FOV 2K (Mode 10 1996x1332), synchronized across DMM/VPI/DVENC/libmpr."
        ),
        status="experimental",
        target_note="ILCE-6100 (FW 1.00) · default 4K canvas fails on hardware (E9106)",
        candidate_paths=(
            "bundled_mods/ilce_6100/OpenGate32.mod",
            "mods/ilce_6100/OpenGate32.mod",
        ),
        exclusive_group="open_gate",
        requires_ack=True,
        warning=(
            "Defaults to 5.1K True 4K (5064x3376 -> 3240x2160 3:2) and restores stock on OFF. "
            "On a physical ILCE-6100 this default stops 4K recording within a second and saves no file; "
            "the Anamorphic canvas records."
            " HD routing is experimental and off by default; a failing setting reboots the camera."
        ),
    ),
    BuiltinModSpec(
        id="open_gate_sensor",
        title="Open Gate Sensor Only (Anamorphic 3840x2160 / 1920x1080)",
        filename="OpenGateSensor.mod",
        summary="3-tier 3:2 Open Gate sensor & ExlHelper mod keeping stock 16:9 encoder/MP4 dimensions.",
        details=(
            "SMOD v2 + 3-row SMNU submenu port for ILCE-6100 1.00: keeps DMM/VPI/DVENC/libmpr.so stock "
            "while applying 5.1K True 4K, 6K Reg01 Full, or Full-FOV 2K sensor routing."
        ),
        status="experimental",
        target_note="ILCE-6100 (FW 1.00) · Unicorn only, untested on hardware",
        candidate_paths=(
            "bundled_mods/ilce_6100/OpenGateSensor.mod",
            "mods/ilce_6100/OpenGateSensor.mod",
        ),
        exclusive_group="open_gate",
        requires_ack=True,
        warning=(
            "Emulator-verified sensor-only variant (anamorphic 1.33x squeeze in 3840x2160 / 1920x1080). "
            "Not yet tested on physical ILCE-6100 hardware."
            " HD routing is experimental and off by default; a failing setting reboots the camera."
        ),
    ),
    BuiltinModSpec(
        id="classic_chrome",
        title="Classic Chrome (Film Simulation)",
        filename="ClassicChrome.mod",
        summary="Fujifilm Classic Chrome tone curve and color matrix simulation for ILCE-6100.",
        details=(
            "SMOD v2 lifecycle mod targeting ILCE-6100 (FW 1.00) av-cam.bin EC/FC gamma and color "
            "matrix tables (EC=0x03e553b0, FC=0x03e8f1d4, A0=0x0444a254, A1=0x0444a266)."
        ),
        status="usable",
        target_note="ILCE-6100 (FW 1.00)",
        candidate_paths=(
            "bundled_mods/ilce_6100/ClassicChrome.mod",
            "mods/ilce_6100/ClassicChrome.mod",
        ),
        artifact_globs=(
            "artifacts/a6100-film-sims/*/ClassicChrome.mod",
            "artifacts/a6100-film-sims/ClassicChrome.mod",
        ),
        unavailable_reason=(
            "ClassicChrome.mod is not built on disk yet (build via WSL: "
            "mods/film_sims/classic_chrome/build_wsl.sh <out> a6100)."
        ),
    ),
    BuiltinModSpec(
        id="film_texture",
        title="Film Micro-Texture (SABIN)",
        filename="FilmTexture.mod",
        summary="Custom /usr/sabin/ film micro-texture filter tables for Still + Movie on ILCE-6100.",
        details=(
            "SMOD v2 lifecycle mod swapping SABIN spatial texture tables from /tmp_bt/mods/sabin/."
        ),
        status="experimental",
        target_note="ILCE-6100 (FW 1.00)",
        candidate_paths=(
            "bundled_mods/ilce_6100/FilmTexture.mod",
            "mods/ilce_6100/FilmTexture.mod",
        ),
        artifact_globs=("artifacts/a6100-film-sims/film_texture/FilmTexture.mod",),
        unavailable_reason=(
            "FilmTexture.mod is not built on disk yet (build via WSL: "
            "mods/film_sims/film_texture/build_wsl.sh)."
        ),
    ),
    BuiltinModSpec(
        id="menu_touch_full",
        title="Menu Touch Full (MTF2)",
        filename="MenuTouchFull.mod",
        summary="Full touch navigation across Sony's menu tabs, page dots, popups, and swipe paging.",
        details=(
            "Single-target SMOD v2 build for ILCE-6100 FW 1.00 (mods/ilce_6100/MenuTouchFull.mod). "
            "Hook VAs 0x06309d48/0x06309e54 and original bytes are verified against the captured "
            "ILCE-6100 libObj.so by tests/test_rea_ilce6100_ui.py (runs where artifacts/a6100-dump/ "
            "is present; E9103). The TGT1 universal build does not serve ILCE-6100: its per-target "
            "menu constants differ from ILCE-6400 8.2.6.0 despite the shared ORIL words (E9106)."
        ),
        status="experimental",
        target_note="ILCE-6100 (FW 1.00) · single-target build, hooks dump-verified",
        candidate_paths=(
            "bundled_mods/ilce_6100/MenuTouchFull.mod",
            "mods/ilce_6100/MenuTouchFull.mod",
        ),
    ),
    BuiltinModSpec(
        id="arrivederci",
        title="Arrivederci (ARRI Classic Look)",
        filename="Arrivederci.mod",
        summary="ARRI LogC3 Classic tone curve and fitted Q10 color matrix for S-Log3 / S-Gamut3.Cine.",
        details=(
            "Requires ILCE-6100 (FW 1.00) runtime matrix lookup before it can be loaded (E9103)."
        ),
        status="experimental",
        target_note="ILCE-6100 (FW 1.00) · Port Pending",
        candidate_paths=(
            "bundled_mods/ilce_6100/Arrivederci.mod",
            "mods/ilce_6100/Arrivederci.mod",
        ),
        requires_ack=True,
        warning=(
            "Turn Arrivederci OFF in camera MENU -> Mods before power-off "
            "(color matrix persists in Backup.bin)."
        ),
        unavailable_reason=(
            "Arrivederci.mod for ILCE-6100 (FW 1.00) is not ported/built yet (see E9103)."
        ),
    ),
    BuiltinModSpec(
        id="bitrate_boost",
        title="Bitrate Boost (XAVC S 4K/HD)",
        filename="BitrateBoost.mod",
        summary="Raises XAVC S 4K and HD recording bitrates in RAM on ILCE-6100.",
        details="SMOD v2 + SMNU submenu mod built for ILCE-6100 FW 1.00 (mods/ilce_6100/BitrateBoost.mod).",
        status="experimental",
        target_note="ILCE-6100 (FW 1.00)",
        candidate_paths=("bundled_mods/BitrateBoost.mod", "mods/bitrate_boost/BitrateBoost.mod", "bundled_mods/ilce_6100/BitrateBoost.mod", "mods/ilce_6100/BitrateBoost.mod"),
    ),
    BuiltinModSpec(
        id="cine422",
        title="Cine422 (4K 4:2:2 / HD 4:2:2 / DCV)",
        filename="Cine422.mod",
        summary="Cinema video mod for ILCE-6100 FW 1.00.",
        details="SMOD v2 + SMNU submenu mod built for ILCE-6100 FW 1.00 (mods/ilce_6100/Cine422.mod).",
        status="experimental",
        target_note="ILCE-6100 (FW 1.00)",
        candidate_paths=("bundled_mods/ilce_6100/Cine422.mod", "mods/ilce_6100/Cine422.mod"),
        requires_ack=True,
        warning="Turn Cine422 OFF in MENU -> Mods before power-off.",
    ),
    BuiltinModSpec(
        id="dcv_soft",
        title="DCV Soft",
        filename="DcvSoft.mod",
        summary="Applies DCV Soft look curve in RAM on ILCE-6100.",
        details="SMOD v2 TGT1 universal mod (mods/dcv_soft/DcvSoft.mod; ORIL-gated per body, stock-table FNV checked on camera).",
        status="experimental",
        target_note="ILCE-6100 (FW 1.00)",
        candidate_paths=("bundled_mods/DcvSoft.mod", "mods/dcv_soft/DcvSoft.mod", "bundled_mods/ilce_6100/DcvSoft.mod", "mods/ilce_6100/DcvSoft.mod"),
    ),
    BuiltinModSpec(
        id="mods_tab_look",
        title="Mods Tab Artwork",
        filename="ModsTabLook.mod",
        summary="Renders the custom MODS tab icon artwork on ILCE-6100.",
        details="SMOD v2 + RLC1 auto-ON artwork mod built for ILCE-6100 FW 1.00.",
        status="usable",
        target_note="ILCE-6100 (FW 1.00)",
        candidate_paths=("bundled_mods/ModsTabLook.mod", "mods/mods_tab_look/ModsTabLook.mod", "bundled_mods/ilce_6100/ModsTabLook.mod", "mods/ilce_6100/ModsTabLook.mod"),
        default_enabled=True,
    ),
    BuiltinModSpec(
        id="picture_profile_unlock",
        title="Picture Profile Unlock",
        filename="PictureProfileUnlock.mod",
        summary="Unlocks Picture Profile menu on ILCE-6100.",
        details="SMOD v2 mod built for ILCE-6100 FW 1.00 (mods/ilce_6100/PictureProfileUnlock.mod).",
        status="experimental",
        target_note="ILCE-6100 (FW 1.00)",
        candidate_paths=("bundled_mods/ilce_6100/PictureProfileUnlock.mod", "mods/ilce_6100/PictureProfileUnlock.mod"),
    ),
    BuiltinModSpec(
        id="rear_lcd_60fps",
        title="Rear LCD 60fps",
        filename="RearLcd60fps.mod",
        summary="Unlocks 59.94 fps Live-View on the rear LCD on ILCE-6100.",
        details="SMOD v2 Backup_read hook mod built for ILCE-6100 FW 1.00.",
        status="experimental",
        target_note="ILCE-6100 (FW 1.00)",
        candidate_paths=("bundled_mods/ilce_6100/RearLcd60fps.mod", "mods/ilce_6100/RearLcd60fps.mod"),
    ),
    BuiltinModSpec(
        id="silent_shutter_unlock",
        title="Silent Shutter Unlock",
        filename="SilentShutterUnlock.mod",
        summary="Unlocks Silent Shooting across restricted modes on ILCE-6100.",
        details="SMOD v2 mod built for ILCE-6100 FW 1.00 (mods/ilce_6100/SilentShutterUnlock.mod).",
        status="experimental",
        target_note="ILCE-6100 (FW 1.00)",
        candidate_paths=("bundled_mods/ilce_6100/SilentShutterUnlock.mod", "mods/ilce_6100/SilentShutterUnlock.mod"),
    ),
    BuiltinModSpec(
        id="slog3_ext",
        title="S-Log3 Extended Range",
        filename="SLog3Ext.mod",
        summary="Extends S-Log3 Movie tone curve headroom in RAM on ILCE-6100.",
        details="SMOD v2 mod built for ILCE-6100 FW 1.00 (mods/ilce_6100/SLog3Ext.mod).",
        status="experimental",
        target_note="ILCE-6100 (FW 1.00)",
        candidate_paths=("bundled_mods/SLog3Ext.mod", "mods/slog3_ext/SLog3Ext.mod", "bundled_mods/ilce_6100/SLog3Ext.mod", "mods/ilce_6100/SLog3Ext.mod"),
    ),
)

BUILTIN_RUNTIME_MODS_ILCE7C: tuple[BuiltinModSpec, ...] = (
    BuiltinModSpec(
        id="focus_bracket",
        title="Focus Bracket",
        filename="FocusBracket.mod",
        summary="Automated focus bracketing stacker with step-size and frame-count submenu.",
        details=(
            "SMOD v2 + RLC1 + SMNU mod targeting ILCE-7C (FW 2.00) focus drive and capture pipeline."
        ),
        status="usable",
        target_note="ILCE-7C (FW 2.00)",
        candidate_paths=(
            "bundled_mods/ilce_7c/FocusBracket.mod",
            "mods/focus_bracket_a7c/FocusBracket.mod",
        ),
        unavailable_reason="Missing mods/focus_bracket_a7c/FocusBracket.mod.",
    ),
    BuiltinModSpec(
        id="menu_touch_full",
        title="Menu Touch Full (MTF2)",
        filename="MenuTouchFull.mod",
        summary="Full touch navigation across Sony's menu tabs, page dots, popups, and swipe paging.",
        details=(
            "9 of 29 MenuTouchFull sites on ILCE-7C FW 2.00 remain unverified without local FW 2.00 "
            "libObj.so/viewUnified2.so binaries."
        ),
        status="experimental",
        target_note="ILCE-7C (FW 2.00) · Port Pending",
        candidate_paths=(
            "bundled_mods/ilce_7c/MenuTouchFull.mod",
            "mods/ilce_7c/MenuTouchFull.mod",
        ),
        unavailable_reason=(
            "MenuTouchFull.mod for ILCE-7C (FW 2.00) is pending verification of 9 missing sites."
        ),
    ),
)

BUILTIN_RUNTIME_MODS_ILCE7C_203: tuple[BuiltinModSpec, ...] = (
    BuiltinModSpec(
        id="film_simulations",
        title="Film Simulations (Live Picker)",
        filename="FilmSimulations.mod",
        summary="Switch 13 Fujifilm & Kodak film looks live in Photo & Movie Live View.",
        details=(
            "SMOD v2 + LVT1 Live Picker built for ILCE-7C FW 2.03 (E0833/E0834) with verified "
            "IMX410 matrices and pa_to_va_va = 0x0649F221. Modal controls, cancel-revert, and "
            "1080p60 MP4 color parity verified on physical ILCE-7C FW 2.03 (E0888/E2600015)."
        ),
        status="verified",
        device_tested=True,
        target_note="ILCE-7C (FW 2.03) · Hardware-verified (E0888/E2600015)",
        candidate_paths=(
            "bundled_mods/ilce_7c_203/FilmSimulations.mod",
            "mods/ilce_7c_203/FilmSimulations.mod",
        ),
        flagship=True,
        author="taylptrsn",
        requires_mods=("menu_touch_full",),
    ),
    BuiltinModSpec(
        id="film_post",
        title="Film Post (Grain & Halation)",
        filename="FilmPost.mod",
        summary="Real-time 35mm/16mm halation and Fuji-style film grain on recorded JPEGs.",
        details=(
            "Universal SMOD v2 + TGT1 ALIGN(8) build covering ILCE-7C FW 2.03 (WriteStill+10 "
            "0x60794608, Unicorn-verified, zero NEON). Hot-push, submenu, and SD-save checks passed "
            "on physical ILCE-7C FW 2.03 (E2600015), but the JPEG hook was not entered on that "
            "capture path."
        ),
        status="experimental",
        target_note="ILCE-7C (FW 2.03) · Loader/menu verified (E2600015; JPEG hook not entered)",
        candidate_paths=(
            "bundled_mods/FilmPost.mod",
            "mods/film_sims/film_post_mod/FilmPost.mod",
        ),
        flagship=True,
        author="taylptrsn",
    ),
    BuiltinModSpec(
        id="slog3_ext",
        title="S-Log3 Extended Range (15-stop)",
        filename="SLog3Ext.mod",
        summary="Extends S-Log3 Movie tone curve headroom in LIRO RAM.",
        details=(
            "RAM-only SMOD v2 build for ILCE-7C FW 2.03 (SLOT63_PA = 0x04620B0C, u32[96], zero NEON). "
            "Verified on physical ILCE-7C FW 2.03 (E2600010)."
        ),
        status="verified",
        device_tested=True,
        target_note="ILCE-7C (FW 2.03) · Hardware-verified (E2600010)",
        candidate_paths=(
            "bundled_mods/SLog3Ext.mod",
            "mods/slog3_ext/SLog3Ext.mod",
            "bundled_mods/ilce_7c_203/SLog3Ext.mod",
            "mods/ilce_7c_203/SLog3Ext.mod",
        ),
    ),
    BuiltinModSpec(
        id="bitrate_boost",
        title="Bitrate Boost (XAVC S 4K/HD)",
        filename="BitrateBoost.mod",
        summary="Raises XAVC S 4K (up to 240 Mbps) and HD (100 Mbps) recording bitrates.",
        details=(
            "RAM-only SMOD v2 + SMNU build for ILCE-7C FW 2.03 (BB_ROW_BASE_PA = 0x03EA59A8, zero NEON). "
            "Verified on physical ILCE-7C FW 2.03 (E2600010)."
        ),
        status="verified",
        device_tested=True,
        target_note="ILCE-7C (FW 2.03) · Hardware-verified (E2600010)",
        candidate_paths=(
            "bundled_mods/BitrateBoost.mod",
            "mods/bitrate_boost/BitrateBoost.mod",
            "bundled_mods/ilce_7c_203/BitrateBoost.mod",
            "mods/ilce_7c_203/BitrateBoost.mod",
        ),
    ),
    BuiltinModSpec(
        id="menu_touch_full",
        title="Menu Touch Full (MTF2)",
        filename="MenuTouchFull.mod",
        summary="Full touch navigation across Sony's menu tabs, page dots, popups, and swipe paging.",
        details=(
            "SMOD v2 + RLC1 port for ILCE-7C FW 2.03 (build 8.2.7.6, E0831): all 29 firmware sites "
            "resolved and Unicorn-verified across libObj.so, viewUnified2.so, and CautionConfig.so."
        ),
        status="experimental",
        target_note="ILCE-7C (FW 2.03) · Unicorn-verified",
        candidate_paths=(
            "bundled_mods/MenuTouchFull.mod",
            "mods/menu_touch_full/MenuTouchFull.mod",
            "bundled_mods/ilce_7c_203/MenuTouchFull.mod",
            "mods/ilce_7c_203/MenuTouchFull.mod",
        ),
        unavailable_reason=(
            "MenuTouchFull.mod for ILCE-7C (FW 2.03) is not built yet "
            "(build via mods/menu_touch_full/build_mtf_v2_wsl.sh <out> --target ilce_7c_203)."
        ),
    ),
    BuiltinModSpec(
        id="mods_tab_look",
        title="Mods Tab Artwork",
        filename="ModsTabLook.mod",
        summary="Replaces the recycled tab 7 icon with a dedicated teal MODS icon.",
        details=(
            "SMOD v2 + RLC1 auto-ON artwork mod for ILCE-7C FW 2.03 (libObj.so + 0x85321e). "
            "Cold-boot verified on physical ILCE-7C FW 2.03 (PR #26 / E2600016)."
        ),
        status="verified",
        device_tested=True,
        target_note="ILCE-7C (FW 2.03) · Hardware-verified (PR #26)",
        default_enabled=True,
        candidate_paths=(
            "bundled_mods/ModsTabLook.mod",
            "mods/mods_tab_look/ModsTabLook.mod",
            "bundled_mods/ilce_7c_203/ModsTabLook.mod",
            "mods/ilce_7c_203/ModsTabLook.mod",
        ),
    ),
    BuiltinModSpec(
        id="arrivederci",
        title="Arrivederci (ARRI Classic)",
        filename="Arrivederci.mod",
        summary="Applies ARRI Classic S-Log3 EC tone curve and IMX410 B8/B6 color matrix in LIRO RAM.",
        details=(
            "RAM-only SMOD v2 mod for ILCE-7C FW 2.03 (E2600016): patches S-Log3 u32[96] EC gamma at "
            "0x03EBF190 and the IMX410 ARRI Classic Q10 matrix at B6 (0x044DFC4A) and B8 (0x044DFC6E). "
            "Verified ON (gamma=w color=w) and byte-exact OFF restore on physical ILCE-7C FW 2.03."
        ),
        status="verified",
        device_tested=True,
        target_note="ILCE-7C (FW 2.03) · Hardware-verified (Gamma + B6/B8, E2600016)",
        candidate_paths=(
            "bundled_mods/ilce_7c_203/Arrivederci.mod",
            "mods/ilce_7c_203/Arrivederci.mod",
        ),
        requires_ack=True,
        warning="Turn Arrivederci OFF in MENU -> Mods before power-off (B6/B8 color matrix is saved in /setting/Backup.bin).",
    ),
    BuiltinModSpec(
        id="rear_lcd_60fps",
        title="Rear LCD 60fps",
        filename="RearLcd60fps.mod",
        summary="Selects the 60fps rear LCD refresh backup setting (Backup_read hook).",
        details=(
            "Universal SMOD v2 Backup_read hook + live-apply mod for ILCE-7C FW 2.03 (libbackup.so + 0x1204, "
            "viewUnified2.so +0x44a28e isCameraNotBatteryPowered() / +0x473f70 panel getter / +0x437664 "
            "setCameraDispResolutionEEFrameRateNoAdapter). Fixed the universal Backup_read rc >= 0 contract "
            "(Sony returns byte count 1, not 0). Verified live on physical ILCE-7C FW 2.03 with Display "
            "Quality = High (E2600018: on=1 ovr=1 hits=1 apply=1 dev=1 adp=0 orig=0x02; on=0 ovr=0xd "
            "hits=0xe apply=2 clean stock restore)."
        ),
        status="verified",
        device_tested=True,
        target_note="ILCE-7C (FW 2.03) · Hardware-verified (E2600018)",
        candidate_paths=(
            "bundled_mods/RearLcd60fps.mod",
            "mods/rear_lcd_60fps/RearLcd60fps.mod",
            "bundled_mods/ilce_7c_203/RearLcd60fps.mod",
            "mods/ilce_7c_203/RearLcd60fps.mod",
        ),
    ),
    BuiltinModSpec(
        id="mods_ui",
        title="Mods UI (60 FPS Touch Card Menu)",
        filename="ModsUI.mod",
        summary="60 FPS animated dark card UI & touch controls for the Mods tab (preserves Sony top tab bar).",
        details=(
            "SMOD v2 InfraInput::SendAttachEvent hook port for ILCE-7C FW 2.03 (libObj.so + 0x8c2490, "
            "streaming /proc/self/maps + MlBusApi BUS1 dynamic OSD discovery with static 0x22AB2000/"
            "0x22B48000 fallback). Verified on physical ILCE-7C FW 2.03 Tab 7 (E2600018: maps_ok, "
            "dyn_pa 0x22b48000, enter_tab 14, flush_ok, user-confirmed dark card UI render, clean OFF)."
        ),
        status="verified",
        device_tested=True,
        target_note="ILCE-7C (FW 2.03) · Hardware-verified (E2600018)",
        candidate_paths=(
            "bundled_mods/ilce_7c_203/ModsUI.mod",
            "mods/ilce_7c_203/ModsUI.mod",
        ),
        default_enabled=False,
    ),
    BuiltinModSpec(
        id="movie_nr",
        title="Movie NR Off (+ 2nd NR Block)",
        filename="MovieNR.mod",
        summary="Disables Movie Noise Reduction (CAMNRMOV) and optionally the 2nd NR block via /dev/mem.",
        details=(
            "Hookless SMOD v2 + SMNU submenu mod for ILCE-7C FW 2.03 (E0839/E0840/E2600010, verified "
            "on physical ILCE-7C FW 2.03; zero NEON). Turn OFF in MENU -> Mods before power-off."
        ),
        status="verified",
        device_tested=True,
        target_note="ILCE-7C (FW 2.03) · Hardware-verified (E2600010)",
        candidate_paths=(
            "bundled_mods/MovieNR.mod",
            "mods/movie_nr/MovieNR.mod",
            "bundled_mods/ilce_7c_203/MovieNR.mod",
            "mods/ilce_7c_203/MovieNR.mod",
        ),
        requires_ack=True,
        warning="Turn MovieNR OFF in MENU -> Mods before power-off (modifies live CamShadow/work memory).",
        default_enabled=False,
    ),
    BuiltinModSpec(
        id="cine422",
        title="Cine422 (4K 10-bit / 6K-1080p / DCV / NR)",
        filename="Cine422.mod",
        summary="All-in-one cinema video suite: 4K 10b 4:2:0/4:2:2 All-I (<= 200M), 6K->1080p 10b, up to 240 Mbps, DCV Soft 50%, Movie NR Off.",
        details=(
            "SMOD v2 + 5-row SMNU submenu mod for ILCE-7C FW 2.03 (av-cam.bin 0c77df57..., "
            "E2600010/E2600016/E2600017): patches config_start_param_avc, create_ch, SSYC/APL0/IMOLA "
            "(6K-1080p), DCV Soft 50% bind-mounts, and CAMNRMOV with CamShadow Backup-redirect guard. "
            "Mode 1 (4K 10b 422 I) verified at <= 200M on physical ILCE-7C FW 2.03 (C0040.MP4: 3840x2160 "
            "High 4:2:2 L5.1 10-bit 4:2:2 All-Intra @ 194.43 Mbps, 29.97 fps const=True, E2600017)."
        ),
        status="verified",
        device_tested=True,
        target_note="ILCE-7C (FW 2.03) · Hardware-verified (4K 200M All-I, E2600010/E2600016/E2600017)",
        candidate_paths=(
            "bundled_mods/Cine422.mod",
            "mods/cine422/Cine422.mod",
            "bundled_mods/ilce_7c_203/Cine422.mod",
            "mods/ilce_7c_203/Cine422.mod",
        ),
        requires_ack=True,
        warning=(
            "Turn Cine422 OFF in MENU -> Mods before power-off. Verified on ILCE-7C FW 2.03 "
            "(C0040.MP4 3840x2160 High 4:2:2 L5.1 10-bit 4:2:2 All-Intra @ 194.43 Mbps, const=True)."
        ),
        default_enabled=False,
    ),
    BuiltinModSpec(
        id="silent_shutter_unlock",
        title="Silent Shutter Unlock (PP / Flash / HDR / MFNR / Auto)",
        filename="SilentShutterUnlock.mod",
        summary=(
            "Unlocks Picture Profile, Picture Effect, Auto HDR/DRO, Multi Frame NR, P/A/S/M, "
            "and Flash/Strobe while Silent Shooting is active."
        ),
        details=(
            "RAM-only SMOD v2 port for ILCE-7C FW 2.03 (ExcMgr libObj.so + 0x00c8bd80, "
            "strobe gate + 0x00b4de34, DefInh::sm_refTbl + 0x00021e98): bypasses ExcMgr "
            "exclusion checks, clears 341 DefInh grey-out bits, and opens the libObj.so strobe-OFF gate. "
            "Software unlock and clean restore verified on physical ILCE-7C FW 2.03 (E2600016: "
            "inh=0x155, gate=w, 10 live ExcMgr bypasses out of 1,976 checks)."
        ),
        status="verified",
        device_tested=True,
        target_note="ILCE-7C (FW 2.03) · Software unlock verified (E2600016)",
        candidate_paths=(
            "bundled_mods/ilce_7c_203/SilentShutterUnlock.mod",
            "mods/ilce_7c_203/SilentShutterUnlock.mod",
        ),
        requires_ack=True,
        warning=(
            "Physical hotshoe strobe firing remains hardware-gated / untested on ILCE-7C FW 2.03 "
            "(E2600016/E2600017). Do not load together with SilentFlashUnlock."
        ),
        default_enabled=False,
    ),
    BuiltinModSpec(
        id="eshutter_speed",
        title="E-Shutter Speed (1/8000 – 1/25000 s + Hybrid M+E)",
        filename="EShutterSpeed.mod",
        summary=(
            "Lifts ILCE-7C electronic shutter ceiling to 1/8000, 1/16000, or 1/25000 s (EXIF 1/25600) "
            "with automatic Hybrid Mechanical/EFCS <-> Silent switching."
        ),
        details=(
            "Hardware-verified SMOD v2 + SMNU 1-tap radio mod for ILCE-7C FW 2.03 (E2600001): "
            "uses a lock-free 256 B av-cam.bin code cave (PA 0x035c6600, zero BK4 mutation, zero im.elf hooks) "
            "gated strictly to electronic/Silent shutter, plus a detached Hybrid M+E worker thread over MlBusApi "
            "BUS1. Linear .ARW exposure verified indoors (ISO 8000) and outdoors (ISO 100) up to 1/25600 s; "
            "1/32000 s is intentionally excluded at the ~1/25600 s (~41.6 us) IMX410 physical floor. "
            "Coexists cleanly with SilentShutterUnlock, FilmSimulations, and MenuTouchFull."
        ),
        status="verified",
        device_tested=True,
        target_note="ILCE-7C (FW 2.03) · Hardware-verified (E2600001)",
        candidate_paths=(
            "bundled_mods/ilce_7c_203/EShutterSpeed.mod",
            "mods/ilce_7c_203/EShutterSpeed.mod",
        ),
        requires_ack=True,
        warning=(
            "Physics limitation: shorter electronic exposure does not shorten the ~36 ms IMX410 "
            "rolling-shutter readout, so it does not remove rolling-shutter distortion or LED/PWM banding. "
            "Mechanical/EFCS remains strictly capped at 1/4000 s; 1/32000 s is excluded at the ~1/25600 s "
            "sensor floor."
        ),
        default_enabled=False,
    ),
    BuiltinModSpec(
        id="wifisync",
        title="WiFiSync (Auto 5 GHz Photo Transfer)",
        filename="WiFiSync.mod",
        summary=_WIFISYNC_SUMMARY,
        details=(
            _WIFISYNC_DETAILS
            + " Physical ILCE-7C FW 2.03 (E2600016/E2600017, allow_untested=1, country=US): "
            "5 GHz ch 36/80 AP (ap_health 15, shadow_same 0, pin 7,5), phone OTA verified "
            "(DSC04116.JPG 9.10 MB/s send / 4.00 MB/s e2e; DSC04112.ARW 8.83 MB/s send / "
            "4.03 MB/s e2e, bit-exact SHA-256), clean OFF + bcmdhd unload, and live-verified "
            "usb_wifi_active crash guards."
        ),
        status="experimental",
        device_tested=True,
        target_note="ILCE-7C (FW 2.03) · 5 GHz OTA verified with allow_untested=1 & country=US (E2600016/E2600017)",
        candidate_paths=_WIFISYNC_PATHS,
        artifact_globs=_WIFISYNC_BUILD_GLOBS,
        requires_ack=True,
        warning=(
            _WIFISYNC_WARNING
            + " Set country=<CC> (e.g. country=US) in wifisync.cfg on ILCE-7C FW 2.03 so "
            "wpa_supplicant starts AP mode. Never switch USB to MSC while WiFiSync is ON "
            "(causes CUsbSvc::unregisterGadget warm reboot; guarded in PrismLink E2600016/E2600017)."
        ),
        default_enabled=False,
    ),
    BuiltinModSpec(
        id="open_gate",
        title="Open Gate 3:2 (6K Tier C / 5.1K)",
        filename="OpenGate.mod",
        summary="Records 6K/5.1K Open Gate 3:2 video tagged with exact 3:2 DAR (3840x2560) and 3:2 LCD/EVF framing.",
        details=(
            "RAM-only SMOD v2 + RLC1 + 2-row SMNU build for ILCE-7C FW 2.03 (E1300007/E2600012, "
            "av-cam.bin 0c77df57..., libmpr.so 1ea528de...): 4K 5.1K OpenGate, NTSC 6K 24p "
            "(6000x4000), PAL 6K 25p (6000x3920), 50p/60p HD pass-through endurance, LCD/EVF 3:2 "
            "framing, and live libmpr.so tkhd 3840x2560 DAR hook."
        ),
        status="verified",
        device_tested=True,
        target_note="ILCE-7C (FW 2.03) · Hardware-verified (6K Tier C, E1300007/E2600012)",
        candidate_paths=(
            "bundled_mods/ilce_7c_203/OpenGate.mod",
            "mods/ilce_7c_203/OpenGate.mod",
        ),
        artifact_globs=("artifacts/tests/og-v3-a7c203/OpenGate.mod",),
        exclusive_group="open_gate",
        requires_ack=True,
        warning=(
            "Tier A changes aspect/DAR framing only (0 sensor/FE/VTOTAL bytes). "
            "Turn OpenGate OFF in MENU -> Mods before power-off. HD 3:2 DAR is gated off."
        ),
        default_enabled=False,
    ),
)

BUILTIN_RUNTIME_MODS_ILCE7M3: tuple[BuiltinModSpec, ...] = (
    BuiltinModSpec(
        id="film_simulations",
        title="Film Simulations (Live Picker)",
        filename="FilmSimulations.mod",
        summary="Switch 13 Fujifilm & Kodak film looks live in Photo & Movie Live View.",
        details=(
            "SMOD v2 + LVT1 Live Picker built for ILCE-7M3 FW 4.04 (E0833/E0834) with u16[96] "
            "EC stride and verified IMX410 matrices."
        ),
        status="experimental",
        target_note="ILCE-7M3 (FW 4.04) · u16 EC Unicorn-verified",
        candidate_paths=(
            "bundled_mods/ilce_7m3/FilmSimulations.mod",
            "mods/ilce_7m3/FilmSimulations.mod",
        ),
        flagship=True,
        author="taylptrsn",
        requires_mods=("menu_touch_full",),
    ),
    BuiltinModSpec(
        id="film_post",
        title="Film Post (Grain & Halation)",
        filename="FilmPost.mod",
        summary="Real-time 35mm/16mm halation and Fuji-style film grain on recorded JPEGs.",
        details=(
            "Universal SMOD v2 + TGT1 build covering ILCE-7M3 FW 4.04 (-mfpu=vfpv3-d16, zero NEON, "
            "Unicorn-verified)."
        ),
        status="experimental",
        target_note="ILCE-7M3 (FW 4.04) · Unicorn-verified",
        candidate_paths=(
            "bundled_mods/FilmPost.mod",
            "mods/film_sims/film_post_mod/FilmPost.mod",
        ),
        flagship=True,
        author="taylptrsn",
    ),
    BuiltinModSpec(
        id="slog3_ext",
        title="S-Log3 Extended Range (15-stop)",
        filename="SLog3Ext.mod",
        summary="Extends S-Log3 Movie tone curve headroom in LIRO RAM.",
        details=(
            "RAM-only SMOD v2 build for ILCE-7M3 FW 4.04 (SLOT63_PA = 0x0472949C, u16[96], zero NEON)."
        ),
        status="experimental",
        target_note="ILCE-7M3 (FW 4.04) · Zero-NEON build",
        candidate_paths=(
            "bundled_mods/SLog3Ext.mod",
            "mods/slog3_ext/SLog3Ext.mod",
            "bundled_mods/ilce_7m3/SLog3Ext.mod",
            "mods/ilce_7m3/SLog3Ext.mod",
        ),
    ),
    BuiltinModSpec(
        id="bitrate_boost",
        title="Bitrate Boost (XAVC S 4K/HD)",
        filename="BitrateBoost.mod",
        summary="Raises XAVC S 4K (up to 240 Mbps) and HD (100 Mbps) recording bitrates.",
        details=(
            "RAM-only SMOD v2 + SMNU build for ILCE-7M3 FW 4.04 (BB_ROW_BASE_PA = 0x03E34054, zero NEON)."
        ),
        status="experimental",
        target_note="ILCE-7M3 (FW 4.04) · Zero-NEON build",
        candidate_paths=(
            "bundled_mods/BitrateBoost.mod",
            "mods/bitrate_boost/BitrateBoost.mod",
            "bundled_mods/ilce_7m3/BitrateBoost.mod",
            "mods/ilce_7m3/BitrateBoost.mod",
        ),
    ),
    BuiltinModSpec(
        id="menu_touch_full",
        title="Menu Touch Full (MTF2)",
        filename="MenuTouchFull.mod",
        summary="Full touch navigation across Sony's menu tabs, page dots, popups, and swipe paging.",
        details=(
            "SMOD v2 + RLC1 port for ILCE-7M3 FW 4.04 (-mfpu=vfpv3-d16, zero NEON, E0832): "
            "Unicorn-verified across libObj.so, viewUnified2.so, and CautionConfig.so."
        ),
        status="experimental",
        target_note="ILCE-7M3 (FW 4.04) · Unicorn-verified",
        candidate_paths=(
            "bundled_mods/MenuTouchFull.mod",
            "mods/menu_touch_full/MenuTouchFull.mod",
            "bundled_mods/ilce_7m3/MenuTouchFull.mod",
            "mods/ilce_7m3/MenuTouchFull.mod",
        ),
        unavailable_reason=(
            "MenuTouchFull.mod for ILCE-7M3 (FW 4.04) is not built yet "
            "(build via mods/menu_touch_full/build_mtf_v2_macos.sh <out> --target ilce_7m3)."
        ),
    ),
    BuiltinModSpec(
        id="mods_tab_look",
        title="Mods Tab Artwork",
        filename="ModsTabLook.mod",
        summary="Replaces the recycled tab 7 icon with a dedicated teal MODS icon.",
        details=(
            "SMOD v2 + RLC1 auto-ON artwork mod for ILCE-7M3 FW 4.04 (-mfpu=vfpv3-d16, zero NEON)."
        ),
        status="experimental",
        target_note="ILCE-7M3 (FW 4.04)",
        default_enabled=True,
        candidate_paths=(
            "bundled_mods/ModsTabLook.mod",
            "mods/mods_tab_look/ModsTabLook.mod",
            "bundled_mods/ilce_7m3/ModsTabLook.mod",
            "mods/ilce_7m3/ModsTabLook.mod",
        ),
        unavailable_reason=(
            "ModsTabLook.mod for ILCE-7M3 (FW 4.04) is not built yet "
            "(build via mods/mods_tab_look/build_mtl_v2_macos.sh <out> --target ilce_7m3)."
        ),
    ),
    BuiltinModSpec(
        id="arrivederci",
        title="Arrivederci (ARRI Classic)",
        filename="Arrivederci.mod",
        summary="Applies ARRI Classic S-Log3 u16 EC tone curve in LIRO RAM.",
        details=(
            "RAM-only SMOD v2 mod for ILCE-7M3 FW 4.04 (-mfpu=vfpv3-d16, zero NEON): "
            "patches S-Log3 u16[96] EC gamma in LIRO RAM without touching Backup.bin."
        ),
        status="experimental",
        target_note="ILCE-7M3 (FW 4.04) · Gamma only",
        candidate_paths=(
            "bundled_mods/ilce_7m3/Arrivederci.mod",
            "mods/ilce_7m3/Arrivederci.mod",
        ),
        unavailable_reason=(
            "Arrivederci.mod for ILCE-7M3 (FW 4.04) is not built yet "
            "(build via mods/arri_isp/arrivederci/build_v3_macos.sh <out> --from-v5-mod --target ilce_7m3)."
        ),
    ),
    BuiltinModSpec(
        id="rear_lcd_60fps",
        title="Rear LCD 60fps",
        filename="RearLcd60fps.mod",
        summary="Selects the 60fps rear LCD refresh backup setting (Backup_read hook).",
        details=(
            "SMOD v2 Backup_read hook port for ILCE-7M3 FW 4.04 (-mfpu=vfpv3-d16, zero NEON, E0808)."
        ),
        status="experimental",
        target_note="ILCE-7M3 (FW 4.04)",
        candidate_paths=(
            "bundled_mods/RearLcd60fps.mod",
            "mods/rear_lcd_60fps/RearLcd60fps.mod",
            "bundled_mods/ilce_7m3/RearLcd60fps.mod",
            "mods/ilce_7m3/RearLcd60fps.mod",
        ),
        unavailable_reason=(
            "RearLcd60fps.mod for ILCE-7M3 (FW 4.04) is not built yet "
            "(build via mods/rear_lcd_60fps/build_v2_macos.sh <out> --target ilce_7m3)."
        ),
    ),
    BuiltinModSpec(
        id="hello_a7m3",
        title="Hello A7M3 (Canary)",
        filename="HelloA7M3.mod",
        summary="Hookless RAM-only canary toggle for verifying Mod Loader v2 on ILCE-7M3.",
        details=(
            "Hookless SMOD v2 diagnostic toggle built with -mfpu=vfpv3-d16 (zero NEON, E0807)."
        ),
        status="experimental",
        target_note="ILCE-7M3 (FW 4.04) · Diagnostic",
        candidate_paths=(
            "bundled_mods/ilce_7m3/HelloA7M3.mod",
            "mods/ilce_7m3/HelloA7M3.mod",
        ),
        unavailable_reason=(
            "HelloA7M3.mod for ILCE-7M3 (FW 4.04) is not built yet "
            "(build via tools/native_camera/mlv2/build_macos.sh <out> --target ilce_7m3)."
        ),
    ),
    BuiltinModSpec(
        id="movie_nr",
        title="Movie NR Off (+ 2nd NR Block)",
        filename="MovieNR.mod",
        summary="Disables Movie Noise Reduction (CAMNRMOV) and optionally the 2nd NR block via /dev/mem.",
        details=(
            "Hookless SMOD v2 + SMNU submenu mod for ILCE-7M3 FW 4.04 (E0839/E0840, zero NEON). "
            "Turn OFF in MENU -> Mods before power-off."
        ),
        status="experimental",
        target_note="ILCE-7M3 (FW 4.04) · Unicorn-verified",
        candidate_paths=(
            "bundled_mods/MovieNR.mod",
            "mods/movie_nr/MovieNR.mod",
            "bundled_mods/ilce_7m3/MovieNR.mod",
            "mods/ilce_7m3/MovieNR.mod",
        ),
        requires_ack=True,
        warning="Turn MovieNR OFF in MENU -> Mods before power-off (modifies live CamShadow/work memory).",
        default_enabled=False,
    ),
    BuiltinModSpec(
        id="cine422",
        title="Cine422 (4K 4:2:2 / HD 4:2:2 Uncompressed / DCV)",
        filename="Cine422.mod",
        summary="Cinema video mod for ILCE-7M3 4.04: 4K 4:2:2, HD 1080p uncompressed 4:2:2, 4K bitrate up to 240 Mbps, GOP, and DCV Soft 50%.",
        details=(
            "SMOD v2 + 4-row SMNU submenu mod for ILCE-7M3 FW 4.04 (av-cam.bin e1b0f84e..., E0822/E0824): "
            "patches config_start_param_avc, create_ch, HD comp=0 4:2:2 (SSYC/VFX/AIC/SAIC/IMOLA/APL0), "
            "and DCV Soft 50% bind-mounts (YC sizer is 8-bit hardware; Movie NR omitted)."
        ),
        status="experimental",
        target_note="ILCE-7M3 (FW 4.04) · Unicorn-verified",
        candidate_paths=(
            "bundled_mods/Cine422.mod",
            "mods/cine422/Cine422.mod",
            "bundled_mods/ilce_7m3/Cine422.mod",
            "mods/cine422/ilce_7m3/Cine422.mod",
        ),
        requires_ack=True,
        warning=(
            "ILCE-7M3 FW 4.04 Unicorn-verified (not yet tested on physical hardware). "
            "Turn Cine422 OFF in MENU -> Mods before power-off."
        ),
        default_enabled=False,
    ),
    BuiltinModSpec(
        id="wifisync",
        title="WiFiSync (Auto 5 GHz Photo Transfer)",
        filename="WiFiSync.mod",
        summary=_WIFISYNC_SUMMARY,
        details=_WIFISYNC_DETAILS,
        status="experimental",
        target_note="ILCE-7M3 (FW 4.04) · Profile verified offline",
        candidate_paths=_WIFISYNC_PATHS,
        artifact_globs=_WIFISYNC_BUILD_GLOBS,
        requires_ack=True,
        warning=_WIFISYNC_WARNING,
        default_enabled=False,
    ),
    BuiltinModSpec(
        id="silent_shutter_unlock",
        title="Silent Shutter Unlock",
        filename="SilentShutterUnlock.mod",
        summary="Unlocks Silent Shooting across restricted modes on ILCE-7M3 FW 4.04.",
        details="SMOD v2 mod built for ILCE-7M3 FW 4.04 (mods/silent_shutter_unlock/ilce_7m3/SilentShutterUnlock.mod).",
        status="experimental",
        target_note="ILCE-7M3 (FW 4.04)",
        candidate_paths=(
            "bundled_mods/ilce_7m3/SilentShutterUnlock.mod",
            "mods/silent_shutter_unlock/ilce_7m3/SilentShutterUnlock.mod",
        ),
    ),
)

BUILTIN_MOD_FILENAMES: frozenset[str] = frozenset(
    spec.filename.lower()
    for spec in (
        *BUILTIN_RUNTIME_MODS,
        *BUILTIN_RUNTIME_MODS_ILCE6400A,
        *BUILTIN_RUNTIME_MODS_ILCE6100,
        *BUILTIN_RUNTIME_MODS_ILCE7C,
        *BUILTIN_RUNTIME_MODS_ILCE7C_203,
        *BUILTIN_RUNTIME_MODS_ILCE7M3,
    )
)


@dataclass(frozen=True)
class TweakSpec:
    id: str
    title: str
    summary: str
    details: str
    risk: str = "permanent_flash"


BUILTIN_PMCA_TWEAKS: tuple[TweakSpec, ...] = (
    TweakSpec(
        id="recLimit",
        title="Unlimited Video Recording",
        summary="Removes the 29m50s continuous movie recording cap.",
        details="Updates Sony backup property 0x003c0373..75 via per-property PMCA Senser access and saves to flash.",
    ),
    TweakSpec(
        id="recLimit4k",
        title="Unlimited 4K Recording",
        summary="Extends the 4K movie recording time cap on legacy 5-minute-capped bodies.",
        details="Updates 2-byte Sony backup property 0x003c04b6 via per-property PMCA Senser access on bodies that define it.",
    ),
    TweakSpec(
        id="language",
        title="Unlock All 35 Languages",
        summary="Enables all 35 Sony menu languages on region-locked camera bodies.",
        details="Enables all 35 language flags (0x010d008f..b1) in Sony backup storage via per-property PMCA Senser access.",
    ),
    TweakSpec(
        id="palNtscSelector",
        title="PAL / NTSC Selector",
        summary="Exposes the PAL / NTSC video standard selector in the Sony Setup menu.",
        details="Enables the PAL/NTSC selector backup property (0x01070148) via per-property PMCA Senser access.",
    ),
)


def _specs_for_target(target_id: str) -> tuple[BuiltinModSpec, ...]:
    if target_id == "ilce_6400a":
        return BUILTIN_RUNTIME_MODS_ILCE6400A
    if target_id == "ilce_6100":
        return BUILTIN_RUNTIME_MODS_ILCE6100
    if target_id == "ilce_7c":
        return BUILTIN_RUNTIME_MODS_ILCE7C
    if target_id == "ilce_7c_203":
        return BUILTIN_RUNTIME_MODS_ILCE7C_203
    if target_id == "ilce_7m3":
        return BUILTIN_RUNTIME_MODS_ILCE7M3
    return BUILTIN_RUNTIME_MODS


def _reserved_filenames_for_target(target_id: str) -> frozenset[str]:
    return frozenset(spec.filename.lower() for spec in _specs_for_target(target_id))


def custom_mods_dir(data_dir: Path, *, target_id: str = "ilce_6400") -> Path:
    """Return the writable directory storing user-imported `.mod` files for ``target_id``."""
    base = Path(data_dir) / "custom_mods"
    path = base if target_id == "ilce_6400" else (base / target_id)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _resolve_mod_candidate(
    spec: BuiltinModSpec,
    base_root: Path,
    b_root: Path,
    d_dir: Path | None = None,
    target_id: str = "ilce_6400",
) -> Path | None:
    candidates: list[Path] = []
    if d_dir is not None:
        candidates.append(Path(d_dir) / "builtin_mods" / target_id / spec.filename)
    # Prefer target-scoped bundled_mods/<target_id>/<filename> over flat bundled_mods/<filename>
    # so frozen builds never mask target-specific binaries (e.g. 8.2.5.7 vs 8.2.6.0).
    for search_root in (b_root, base_root):
        tc = search_root / "bundled_mods" / target_id / spec.filename
        if tc not in candidates:
            candidates.append(tc)
    for pattern in spec.artifact_globs:
        matches = sorted(base_root.glob(pattern), key=lambda p: p.stat().st_mtime, reverse=True)
        candidates.extend(matches)
    for rel in spec.candidate_paths:
        for search_root in (b_root, base_root):
            candidate = search_root / rel
            if candidate not in candidates:
                candidates.append(candidate)

    for candidate in candidates:
        if not candidate.is_file():
            continue
        try:
            parse_smod(candidate.read_bytes(), filename=spec.filename)
            return candidate.resolve()
        except SmodError:
            continue
    return None


def import_custom_mod_bytes(
    filename: str,
    data: bytes,
    data_dir: Path,
    *,
    target_id: str = "ilce_6400",
    root: Path | None = None,
    bundle_dir: Path | None = None,
) -> dict[str, object]:
    """Validate and save a custom `.mod` binary into the target-scoped ``custom_mods/``."""
    if target_id not in SUPPORTED_CATALOG_TARGETS:
        raise ValueError(f"Unsupported catalog target_id: {target_id!r}")
    safe_name = validate_mod_filename(filename)
    info = parse_smod(data, filename=safe_name)

    if safe_name.lower() in _reserved_filenames_for_target(target_id):
        matching_spec = next(
            (s for s in _specs_for_target(target_id) if s.filename.lower() == safe_name.lower()),
            None,
        )
        base_root = repo_root(root)
        b_root = Path(bundle_dir).resolve() if bundle_dir is not None else bundle_root()
        existing = (
            _resolve_mod_candidate(matching_spec, base_root, b_root, d_dir=None, target_id=target_id)
            if matching_spec is not None
            else None
        )
        if matching_spec is None or existing is not None:
            raise SmodError(f"Filename {safe_name!r} is reserved by a built-in mod for {target_id}")
        builtin_dest_dir = Path(data_dir) / "builtin_mods" / target_id
        builtin_dest_dir.mkdir(parents=True, exist_ok=True)
        dest = builtin_dest_dir / matching_spec.filename
        tmp = builtin_dest_dir / f".{matching_spec.filename}.tmp"
        tmp.write_bytes(data)
        os.replace(tmp, dest)
        entry = _custom_entry(dest, info)
        entry["id"] = matching_spec.id
        entry["builtin"] = True
        return entry

    dest_dir = custom_mods_dir(data_dir, target_id=target_id)
    dest = dest_dir / safe_name
    tmp = dest_dir / f".{safe_name}.tmp"
    tmp.write_bytes(data)
    os.replace(tmp, dest)
    return _custom_entry(dest, info)


def import_custom_mod(
    source_path: Path,
    data_dir: Path,
    *,
    target_id: str = "ilce_6400",
) -> dict[str, object]:
    """Import a `.mod` file from disk into ``custom_mods/`` after full validation."""
    source = Path(source_path)
    if not source.is_file():
        raise FileNotFoundError(f"Mod file not found: {source}")
    data = source.read_bytes()
    return import_custom_mod_bytes(source.name, data, data_dir, target_id=target_id)


def remove_custom_mod(mod_id: str, data_dir: Path, *, target_id: str = "ilce_6400") -> bool:
    """Delete a user-imported custom `.mod` file by its catalog ID."""
    if not mod_id.startswith("custom:"):
        raise ValueError("Only custom mods can be removed")
    filename = validate_mod_filename(mod_id.split(":", 1)[1])
    target = custom_mods_dir(data_dir, target_id=target_id) / filename
    if not target.is_file():
        return False
    target.unlink()
    return True


def _custom_entry(path: Path, info) -> dict[str, object]:
    return {
        "id": f"custom:{path.name}",
        "category": "runtime_mod",
        "persistence": "ram_only",
        "builtin": False,
        "title": info.name,
        "filename": path.name,
        "summary": f"Custom SMOD v{info.version} binary ({info.hook_count} hook(s), {info.file_size} B).",
        "details": "User-imported .mod binary validated with SMOD header and FNV-1a checksum checks.",
        "status": "custom",
        "target_note": "Custom .mod · Verify target firmware before enabling",
        "exclusive_group": None,
        "requires_ack": False,
        "warning": None,
        "default_enabled": False,
        "flagship": False,
        "device_tested": False,
        "author": None,
        "requires_mods": [],
        "available": True,
        "unavailable_reason": None,
        "path": str(path.resolve()),
        "smod": info.to_dict(),
    }


def build_catalog(
    *,
    root: Path | None = None,
    data_dir: Path | None = None,
    bundle_dir: Path | None = None,
    target_id: str = "ilce_6400",
) -> dict[str, object]:
    """Build the validated runtime mod and PMCA tweak catalog."""
    if target_id not in SUPPORTED_CATALOG_TARGETS:
        raise ValueError(f"Unsupported catalog target_id: {target_id!r}")
    base_root = repo_root(root)
    b_root = Path(bundle_dir).resolve() if bundle_dir is not None else bundle_root()
    d_dir = user_data_dir(data_dir, root=base_root)

    specs = _specs_for_target(target_id)
    reserved_lower = _reserved_filenames_for_target(target_id)
    runtime_mods: list[dict[str, object]] = []
    for spec in specs:
        resolved = None
        if spec.id == "arrivederci" and target_id == "ilce_6400":
            resolved = _resolve_mod_candidate(spec, base_root, base_root, d_dir=d_dir, target_id=target_id)
            if resolved is None:
                resolved = find_arrivederci_v5(root=base_root, data_dir=d_dir, bundle_dir=b_root)
            if resolved is None:
                resolved = _resolve_mod_candidate(spec, base_root, b_root, d_dir=d_dir, target_id=target_id)
        else:
            resolved = _resolve_mod_candidate(spec, base_root, b_root, d_dir=d_dir, target_id=target_id)
        smod_dict = None
        available = resolved is not None
        unavailable_reason = None if available else (
            spec.unavailable_reason or f"Missing {spec.filename}"
        )
        if resolved is not None:
            info = parse_smod(resolved.read_bytes(), filename=spec.filename)
            smod_dict = info.to_dict()

        title = spec.title
        status = spec.status
        summary = spec.summary
        details = spec.details
        release_version = "v5-ilce6400a" if (spec.id == "arrivederci" and target_id == "ilce_6400a" and available) else None
        update_available = None

        if spec.id == "arrivederci" and target_id == "ilce_6400" and smod_dict is not None:
            if smod_dict["sha256"] == ARRIVEDERCI_V5_ASSET["sha256"]:
                release_version = "v5"
                title = "Arrivederci v5 (ARRI Classic Look)"
                status = "verified"
                summary = (
                    "Camera-verified Arrivederci v5 (SMOD v2, E0633): ARRI LogC3 Classic tone "
                    "& color look for S-Log3 / S-Gamut3.Cine."
                )
                details = (
                    f"Official release {ARRIVEDERCI_V5_ASSET['release_tag']} (129,444 B SMOD v2, "
                    f"SHA-256 {ARRIVEDERCI_V5_ASSET['sha256'][:8]}...). "
                    "Runs RAM-only through Mod Loader v2; toggle OFF before power-off."
                )
            elif (int(smod_dict.get("flags", 0)) & 16) != 0 and (
                int(smod_dict.get("hook_count", 0)) >= 2 or (int(smod_dict.get("flags", 0)) & 256) != 0
            ):
                release_version = "live-v3"
                status = "verified"
                update_available = None
            else:
                release_version = "legacy"
                update_available = "v5 (click Download / Prepare Tools in Tools & Setup)"

        runtime_mods.append(
            {
                "id": spec.id,
                "category": "runtime_mod",
                "persistence": "ram_only",
                "builtin": True,
                "title": title,
                "filename": spec.filename,
                "summary": summary,
                "details": details,
                "status": status,
                "target_note": spec.target_note,
                "exclusive_group": spec.exclusive_group,
                "requires_ack": spec.requires_ack,
                "warning": spec.warning,
                "release_version": release_version,
                "update_available": update_available,
                "default_enabled": bool(spec.default_enabled and available),
                "flagship": spec.flagship,
                "device_tested": spec.device_tested,
                "author": spec.author,
                "requires_mods": list(spec.requires_mods),
                "available": available,
                "unavailable_reason": unavailable_reason,
                "path": str(resolved) if resolved else None,
                "smod": smod_dict,
            }
        )

    c_dir = custom_mods_dir(d_dir, target_id=target_id)
    for mod_path in sorted(c_dir.glob("*.mod"), key=lambda p: p.name.lower()):
        if mod_path.name.lower() in reserved_lower:
            continue
        try:
            validate_mod_filename(mod_path.name)
            info = parse_smod(mod_path.read_bytes(), filename=mod_path.name)
        except SmodError:
            continue
        runtime_mods.append(_custom_entry(mod_path, info))

    pmca_supported = target_id == "ilce_6400"
    pmca_tweaks = [
        {
            "id": spec.id,
            "category": "pmca_tweak",
            "persistence": spec.risk,
            "title": spec.title,
            "summary": spec.summary,
            "details": spec.details,
            "requires_ack": True,
            "supported": pmca_supported,
        }
        for spec in BUILTIN_PMCA_TWEAKS
    ]

    target_model = {
        "ilce_6400a": "ILCE-6400A",
        "ilce_6100": "ILCE-6100",
        "ilce_7c": "ILCE-7C",
        "ilce_7c_203": "ILCE-7C",
        "ilce_7m3": "ILCE-7M3",
    }.get(target_id, "ILCE-6400")
    firmware_version = {
        "ilce_6400a": "1.01",
        "ilce_6100": "1.00",
        "ilce_7c": "2.00",
        "ilce_7c_203": "2.03",
        "ilce_7m3": "4.04",
    }.get(target_id, "2.00")
    return {
        "target_id": target_id,
        "target_model": target_model,
        "firmware_version": firmware_version,
        "pmca_supported": pmca_supported,
        "supported_targets": list(SUPPORTED_CATALOG_TARGETS),
        "max_active_runtime_mods": MAX_ACTIVE_RUNTIME_MODS,
        "runtime_mods": runtime_mods,
        "pmca_tweaks": pmca_tweaks,
    }


def _normalize_catalog_target(target_id: str | None) -> str:
    """Normalize target aliases (including sub-build/CLI names) to a catalog target_id."""
    if not target_id:
        return "ilce_6400"
    norm = str(target_id).strip().lower()
    return {
        "a6400": "ilce_6400",
        "ilce_6400_8257": "ilce_6400",
        "a6400a": "ilce_6400a",
        "a6100": "ilce_6100",
        "a7c": "ilce_7c",
        "a7c_203": "ilce_7c_203",
        "a7m3": "ilce_7m3",
        "a7m3_404": "ilce_7m3",
        "a7iii": "ilce_7m3",
    }.get(norm, norm)


def expand_runtime_selection(
    runtime_selection: dict[str, bool],
    catalog: dict[str, object],
) -> dict[str, object]:
    """Expand ``runtime_selection`` to include transitive ``requires_mods`` dependencies.

    Returns ``{"selection": ..., "auto_added": [...], "required_by": {...}, "blocking_errors": [...]}``.
    """
    catalog_mods = {str(m["id"]): m for m in catalog.get("runtime_mods", [])}
    effective: dict[str, bool] = {str(k): bool(v) for k, v in (runtime_selection or {}).items()}
    auto_added: list[str] = []
    required_by: dict[str, list[str]] = {}
    blocking_errors: list[str] = []

    changed = True
    while changed:
        changed = False
        for mod_id, is_on in list(effective.items()):
            if not is_on:
                continue
            mod = catalog_mods.get(mod_id)
            if mod is None or not mod.get("available"):
                continue
            for dep_id in mod.get("requires_mods") or ():
                dep_key = str(dep_id)
                req_list = required_by.setdefault(dep_key, [])
                if mod_id not in req_list:
                    req_list.append(mod_id)
                dep = catalog_mods.get(dep_key)
                if dep is None:
                    err = (
                        f"{mod['title']} requires mod {dep_key!r}, which is not in the "
                        f"{catalog.get('target_id', '')} catalog."
                    )
                    if err not in blocking_errors:
                        blocking_errors.append(err)
                elif not dep.get("available"):
                    err = (
                        f"{mod['title']} requires {dep['title']}, which is unavailable: "
                        f"{dep.get('unavailable_reason') or 'missing binary'}"
                    )
                    if err not in blocking_errors:
                        blocking_errors.append(err)
                elif not effective.get(dep_key):
                    effective[dep_key] = True
                    if dep_key not in auto_added:
                        auto_added.append(dep_key)
                    changed = True

    return {
        "selection": effective,
        "auto_added": auto_added,
        "required_by": required_by,
        "blocking_errors": blocking_errors,
    }


def resolve_required_mod_paths(
    mod_paths: list[Path],
    *,
    target_id: str | None = None,
    root: Path | None = None,
    data_dir: Path | None = None,
    bundle_dir: Path | None = None,
    deps_first: bool = False,
) -> tuple[list[Path], list[tuple[str, Path]]]:
    """Ensure every mod in ``mod_paths`` has its ``REQUIRED_MOD_FILENAME_DEPS`` included.

    Returns ``(ordered_paths, auto_added)`` where ``auto_added`` is a list of
    ``(requiring_filename, resolved_dependency_path)`` pairs.
    """
    paths = [Path(p) for p in mod_paths]
    if not paths:
        return [], []

    base_root = repo_root(root)
    b_root = Path(bundle_dir).resolve() if bundle_dir is not None else bundle_root()
    d_dir = user_data_dir(data_dir, root=base_root) if data_dir is not None else None

    seen_names: set[str] = {p.name.lower() for p in paths}
    added: list[tuple[str, Path]] = []
    queue: list[Path] = list(paths)

    while queue:
        mod_path = queue.pop(0)
        req_names = REQUIRED_MOD_FILENAME_DEPS.get(mod_path.name.lower(), ())
        for req_name in req_names:
            if req_name.lower() in seen_names:
                continue
            resolved_dep: Path | None = None
            sibling = mod_path.parent / req_name
            if sibling.is_file():
                try:
                    parse_smod(sibling.read_bytes(), filename=req_name)
                    resolved_dep = sibling.resolve()
                except SmodError:
                    resolved_dep = None

            norm_target = _normalize_catalog_target(target_id) if target_id else None
            if norm_target is None:
                parent_norm = _normalize_catalog_target(mod_path.parent.name)
                norm_target = parent_norm if parent_norm in SUPPORTED_CATALOG_TARGETS else "ilce_6400"

            if resolved_dep is None and norm_target in SUPPORTED_CATALOG_TARGETS:
                spec = next(
                    (s for s in _specs_for_target(norm_target) if s.filename.lower() == req_name.lower()),
                    None,
                )
                if spec is not None:
                    resolved_dep = _resolve_mod_candidate(
                        spec, base_root, b_root, d_dir=d_dir, target_id=norm_target
                    )

            if resolved_dep is None:
                raise ValueError(
                    f"{mod_path.name} requires {req_name}, which was not provided and could not be "
                    f"resolved for target {target_id or norm_target!r}."
                )

            seen_names.add(req_name.lower())
            added.append((mod_path.name, resolved_dep))
            queue.append(resolved_dep)

    dep_paths = [p for _, p in added]
    ordered = (dep_paths + paths) if deps_first else (paths + dep_paths)
    return ordered, added
