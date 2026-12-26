# ModsUI — Modern 60 FPS Animated & Touch-Enabled Mods Menu (`SMOD v2`)

`ModsUI` replaces the interior of Sony's 7th `Mods` tab (`y = 66..479`) with a modern 60 FPS animated dark card UI matching Custom OS (`custom_os/hybrid/hybrid_gui.c`), while keeping Sony's stock top tab bar (`y = 0..65`) intact.

## Features
- **Stock top tab bar preserved (`y = 0..65`):** Only scanlines `y = 66..479` are written via dirty-scanline RGBA4444 updates into Sony's OSD A/B buffers.
- **60 FPS Q8.8 fixed-point animations:** Smooth entrance slide, gliding focus glow, inertia scrolling with scrollbar, horizontal slide transitions for folders and `SMNU` submenus, animated emerald/slate toggle pills, and toast notifications.
- **Full touch + hardware controls:**
  - Tap cards to toggle mods, open folders/`SMNU` submenus, or cycle submenu options; vertical drag to scroll; swipe right or tap `< Back` to return.
  - Taps on the stock top tab bar (`y < 66`) pass straight through to Sony / `MenuTouchFull`.
  - D-pad `Up`/`Down`, `Control Wheel`, `Top Dial`, `Center`, `Left`/`Right` (passes through at top level to switch stock tabs), and `MENU` (yields immediately to close the menu).
  - Turning `Mods UI` OFF inside the menu restores the classic Sony Mods tab rows immediately.

## Build (WSL & macOS)
```bash
bash tools/native_camera/mlv2/build_wsl.sh artifacts/tests/mlv2-ui-build-1
bash mods/mods_ui/build_v2_wsl.sh artifacts/tests/modsui-build-4 [--target ilce_6400|ilce_6400_8257|ilce_7c_203]
# macOS (LLVM 22):
bash mods/mods_ui/build_v2_macos.sh artifacts/tests/modsui-build-4 [--target ilce_6400|ilce_6400_8257|ilce_7c_203]
```

## Verification
- **Unicorn (all 3 targets):** `./venv/bin/python mods/mods_ui/test_mod_v2_unicorn.py` (verifies `RLC1` relocation, prologue replay, touch/key forwarding & swallowing, and `KEY_MENU` yield at two `libObj.so` load bases).
- Verified in full-system `sony-a6400` QEMU (`11.1.3`) with `mlv2` (`MlUiApi` v1), `ModsTabLook`, `OpenGate32` (`SMNU` submenu), `MenuTouchFull`, `RearLcd60fps`, and `SilentShutterUnlock`:
- `bash mods/mods_ui/test_qemu.sh artifacts/tests/modsui-build-4`
- Zero absolute/GOT relocations, zero libgcc runtime helpers, zero VFP/NEON instructions (`26,024 B`, single `libObj.so` trampoline relocation).
- Not yet tested on physical camera hardware (RAM-only verification pending user go-ahead).
- **`ILCE-7C` FW 2.03 (`taylptrsn`, [E2600018](../../docs/evidence/2600018-ilce-7c-203-rear-lcd-60fps-and-mods-ui-hw.md)) — verified on camera (`ILCE-7C` FW 2.03 only):** Replaced the static `/dev/stream` gate in `discover_maps()` with a streaming 512 B `/proc/self/maps` reader, decoupled `shim_slot_addr` discovery, and subscribed to `MlBusApi` (`BUS1`) `MLV2_RENDER_BEFORE` for dynamic `640×480` RGBA4444 OSD discovery (with static `0x22AB2000`/`0x22B48000` fallback). Live Tab 7 verification in Stills `M` mode logged `shim_ok 0400e800`, `bus_ok 00000601`, `maps_ok 0ea75000`, `dyn_pa 22b48000`, `enter_tab 0000000e`, `flush_ok 15754000`, `OFF 00000001`, with user-confirmed dark card UI rendering on physical Tab 7.
- **Author:** [taylptrsn](https://github.com/taylptrsn) (`ILCE-7C` FW 2.03 dynamic OSD fix & hardware verification)
