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
- **`ILCE-7C` FW 2.03 live lifecycle check (`taylptrsn`, [E2600016](../../docs/evidence/2600016-ilce-7c-203-cine422-200m-arrivederci-b8-wifisync-5ghz-and-catalog-hygiene.md), [E2600017](../../docs/evidence/2600017-ilce-7c-203-cine422-4k-200m-wifisync-ota-guards-and-glances.md)):** `ModsUI.mod` (`28,808 B`) hot-pushed cleanly over `PLU0`, auto-enabled, toggled ON/OFF cleanly, and reported `on_mods_tab=1` on physical Tab 7, **but the dark card UI did not render on the rear LCD** (draw hook / OSD target follow-up needed).
