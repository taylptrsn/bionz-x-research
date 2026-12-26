# RearLcd60fps (`Rear LCD 60fps`)

Relocatable **`SMOD v2`** RAM-only mod for **Sony `ILCE-6400` (`2.00` captured layout)** and **`ILCE-6400A` (`1.01`)** that unlocks full **`59.94 fps` (`60 fps` NTSC / `50 fps` PAL)** Live-View (`EE`) on the rear LCD monitor while keeping **`Display Quality = High`** active for the electronic viewfinder (`EVF`).

---

## Why This Mod Exists

1. **Rear LCD hardware ceiling:** The 3.0-type `921,600`-dot (`640 × 480` RGB) JDI and Innolux rear TFT-LCD panels on `ILCE-6400` / `ILCE-6400A` scan out over `VPH` mode `0x06` (`27.0 MHz` `858 × 525` NTSC / `864 × 625` PAL) at a fixed hardware maximum of **`59.94 Hz` (`50.00 Hz` PAL)**.
2. **Stock firmware bottleneck in `Display Quality = High`:** When `Menu → Setup → Display Quality` (`BK4 0x01070C8A`) is set to `High` (`0`) so the `1024 × 768` OLED EVF receives its higher-resolution `IMX284` readout (`BK4 0x0107147B = 0x00`, `1996 × 800` @ `29.97 fps`), `viewUnified2.so` also switches the **Rear LCD** (`dev == 1`) to `BK4 0x01071489 = 0x02` (**`29.97 fps` / `30 fps`**), even though the Rear LCD's own display-resolution setting in `High` (`0x0107147D = 0x01`) is **identical** to `Standard` (`0x0107147E = 0x01`, `IMX284` column 3 `1996 × 570`).
3. **What `RearLcd60fps` does:**
   - Hooks `Backup_read(int id, void *buf)` (`libbackup.so + 0x1204`) and overrides **only** `BK4 0x01071489` (`NoAdapter + High Quality + Rear LCD EE FrameRate`) in RAM from `0x02` (`30 fps`) to `0x01` (`60 fps`, matching `0x0107148A`).
   - Automatically covers **all 5** `viewUnified2.so` call paths: EVF ↔ Rear LCD eye-sensor switches (`CmnPanelCommonPattern`), `Display Quality` menu changes (`CustomLCDQuality`), Playback → Shooting transitions (`CmnViewModelWrpCameraEeStatus::setCameraDispResolutionEEFrameRateNoAdapter`), and lens/adapter updates.
   - Leaves **EVF `High` quality** (`0x0107147B = 0x00`, `0x01071487 = 0x02`), **LA-EA mount-adapter** frame rates (`0x01071481..0x01071484`), and persistent `/setting/Backup.bin` **100% untouched**.
   - On live toggle **`ON` / `OFF`** in `MENU → Mods`, checks the mount-adapter state and active panel output (`0x1200600B`) and—whenever no LA-EA adapter (`2`/`3`) is attached and the Rear LCD (`dev == 1`) is active—immediately calls `CmnViewModelWrpCameraEeStatus::setCameraDispResolutionEEFrameRateNoAdapter(1)` so Live-View switches between `59.94 fps` (`ON`) and stock `29.97 fps` (`OFF`) on the spot.

---

## Build & Verify Offline (WSL + Unicorn)

```bash
# Build ILCE-6400 (2.00 captured layout)
wsl.exe --exec bash mods/rear_lcd_60fps/build_v2_wsl.sh artifacts/tests/rlcd60-ilce6400 --target ilce_6400

# Build ILCE-6400A (1.01)
wsl.exe --exec bash mods/rear_lcd_60fps/build_v2_wsl.sh artifacts/tests/rlcd60-ilce6400a --target ilce_6400a

# Build ILCE-7RM4A (1.13, E0829; emulator only, override not yet seen firing)
wsl.exe --exec bash mods/rear_lcd_60fps/build_v2_wsl.sh artifacts/tests/rlcd60-ilce7rm4a --target ilce_7rm4a
```

```powershell
# Run Cortex-A5 Thumb-2 Unicorn test suite (reference + relocated library bases)
.\venv\Scripts\python.exe mods\rear_lcd_60fps\test_mod_v2_unicorn.py artifacts\tests\rlcd60-ilce6400\RearLcd60fps.mod --target ilce_6400
.\venv\Scripts\python.exe mods\rear_lcd_60fps\test_mod_v2_unicorn.py artifacts\tests\rlcd60-ilce6400a\RearLcd60fps.mod --target ilce_6400a
```

---

## FW 2.00 builds (`8.2.5.7` and `8.2.6.0`)

Sony ships `ILCE-6400` firmware `2.00` as two internal builds: `8.2.5.7` (the public updater) and `8.2.6.0` (the captured layout this file targets). [`RearLcd60fps.mod`](RearLcd60fps.mod) is valid on both without a rebuild: Mod Loader v2 moves it by library base only, and every place it touches has the same offset and the same code in both builds. Checked offline on the two firmware images (libraries parsed, nothing run):

| Record | Library + offset | What it is | `8.2.6.0` | `8.2.5.7` |
| :--- | :--- | :--- | :--- | :--- |
| hook | `libbackup.so + 0x1204` (14 B) | `Backup_read` prologue `80b584b002af07f108034ff0ff32` | match | match (whole 48-byte function identical) |
| word `+0x1bc` | `libbackup.so + 0x1213` | resume in `Backup_read` | same function | same function |
| word `+0x1c4` | `viewUnified2.so + 0x2aafe1` | mount-adapter getter | identical bytes | identical bytes; its GOT slot `0x94ca74` is `FeatureManager::TARGET_SETS_val` in both |
| word `+0x1cc` | `viewUnified2.so + 0x403e21` | panel-output getter | identical bytes | identical bytes; the two local functions it calls are identical |
| word `+0x1d4` | `viewUnified2.so + 0x4029a1` | `CmnViewModelWrpCameraEeStatus::setCameraDispResolutionEEFrameRateNoAdapter` | 260 bytes | same instructions; one PC-relative string pointer differs and names the same string; its local callee is identical |

Both libraries also have identical `.plt` and PLT slot bindings, so the calls the three functions make through the PLT reach the same imports. In `viewUnified2.so` of `8.2.5.7`, `.text` has the same address and size; `.rodata` is `0x60` bytes longer, which is why some string pointers move by `+0x20` or `+0x60`.

Reproduce (the firmware libraries are private inputs, not in Git):

```bash
python -m tools.research.check_mod_across_builds mods/rear_lcd_60fps/RearLcd60fps.mod \
  --ref 8.2.6.0 <dir with the 8.2.6.0 libbackup.so and viewUnified2.so> \
  --other 8.2.5.7 <dir with the 8.2.5.7 libbackup.so and viewUnified2.so>
```

Tried once on a real `ILCE-6400` `8.2.5.7` camera (owner's observation, reported 2026-12-04; no log collected, so not "Verified on camera" under [STATUS_LABELS](../../docs/STATUS_LABELS.md)). Not run on an `8.2.6.0` camera yet. If a camera's bytes differed anyway, Mod Loader v2 refuses the hook before patching (`tgl_err 2`, the mod shows ERR).

---

## Install & Use

- **`ILCE-6400` (`2.00`, builds `8.2.5.7` and `8.2.6.0`):** Stage [`RearLcd60fps.mod`](RearLcd60fps.mod) into `mods/` on your SD card or `/tmp_bt/mods/` under Mod Loader v2, or enable **Rear LCD 60fps (High Quality)** in the BIONZ X Mod Manager GUI.
- **`ILCE-6400A` (`1.01`):** Use [`mods/ilce_6400a/RearLcd60fps.mod`](../ilce_6400a/RearLcd60fps.mod).
- **`ILCE-7RM4A` (`1.13`):** Build with `--target ilce_7rm4a` ([`mods/ilce_7rm4a/`](../ilce_7rm4a/README.md)). In QEMU the hook and the live apply work, but no `Backup_read` of `0x01071489` happened, so the override itself is unconfirmed ([E0829](../../docs/evidence/0829-ilce-7rm4a-ilce-6400-mods-port-in-qemu.md)).
- Open `MENU → Mods` (tab 7) and toggle **`Rear LCD 60fps`** **`ON`** or **`OFF`**. Diagnostic state transitions log to `/tmp_bt/mods/rear_lcd_60fps.log`.
- **`ILCE-7C` FW 2.03 (`taylptrsn`, [E2600018](../../docs/evidence/2600018-ilce-7c-203-rear-lcd-60fps-and-mods-ui-hw.md)) — verified on camera (`ILCE-7C` FW 2.03 only):** Fixed the universal `Backup_read` success check from `rc == 0` to `rc >= 0` (Sony returns byte count `1` for 1-byte `BK4 0x01071489`, not `0`) and wired live-apply via `viewUnified2.so`: `CmnViewModelWrpPowerState::isCameraNotBatteryPowered()` (`+0x44a28e`), panel-output getter (`+0x473f70`), and `setCameraDispResolutionEEFrameRateNoAdapter` (`+0x437664`). Live ON/OFF with `Display Quality = High` in Stills `M` mode logged `on=1 ovr=0x00000001 hits=0x00000001 apply=0x00000001 dev=0x00000001 adp=0x00000000 all=0x00000008 orig=0x00000002` and `on=0 ovr=0x0000000d hits=0x0000000e apply=0x00000002 dev=0x00000001 adp=0x00000000 all=0x000096bf orig=0x00000002` (clean stock `0x02` restore, zero crashes/reboots). `ILCE-6400` / other bodies remain untested physically with the `rc >= 0` fix.
