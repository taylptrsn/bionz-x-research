# Sony a7 III (`ILCE-7M3`) FW 4.04 — RAM-Only Test Pack

**Target:** Sony **a7 III (`ILCE-7M3`)** on **Firmware 4.04 ONLY** (`MENU -> Setup -> Version`). Do **not** run on any other camera model or firmware version.

## What Is Included
- **Mod Loader v2** (RAM-only, with built-in persistent-state lock)
- **`ModsTabLook`** (auto-ON teal `MODS` tab icon)
- **`MenuTouchFull`** (full touch navigation in `MENU`)
- **`Arrivederci`** (S-Log3 EC gamma only: 96 `u16` of record 31 at PA `0x03E7D90C`, RAM-only, no `Backup.bin` write; the matrix / 3D LUT / sabin layers of the a6400 build are not ported, see [E0868](../../docs/evidence/0868-ilce-7m3-404-cine422-address-audit-and-arrivederci-scope.md))
- **`HelloA7M3`** (safe canary toggle)

## 100% Reversible by Battery Pull
- Nothing is written to `/etc/ld.so.preload`, `/setting`, or `Backup.bin`.
- A built-in persistent-state lock automatically disables all mods and restores the stock 6-tab menu if `/etc/ld.so.preload` or `/setting` changes during launch.
- **Pull the battery at any time to return 100% to stock firmware.**

## Prerequisites
- Python 3 with `pyusb` and `libusb-package` (`pip install pyusb libusb-package`).
- **Windows only (Zadig):** Open [Zadig](https://zadig.akeo.ie/) -> *Options -> List All Devices* -> bind **WinUSB** to **`054C:0C02`** (Mass Storage). On your first run, when the camera switches to service mode (`054C:0336`), bind **WinUSB** to **`054C:0336`** too and re-run Step 4. (After testing, uninstall those WinUSB drivers in Device Manager to restore normal Mass Storage.)
- **macOS / Linux:** No Zadig needed. On macOS, eject the camera's mounted drives first and run with `sudo`.

## 5 Quick Steps
1. Download **`a7m3-fw404-ram-test-pack.zip`** from the [`a7m3-fw404-ram-test-v1`](https://github.com/ivica00/bionz-x-research/releases/tag/a7m3-fw404-ram-test-v1) GitHub Release, extract it, and copy **`MLV2.TAR`** to the **root** of a FAT32/exFAT SD card (insert into **Slot 1**).
2. On the camera: set **`MENU -> Setup -> USB Connection -> Mass Storage`**, then connect USB.
3. From the extracted folder, run the read-only preflight check (makes no changes):
   ```bash
   python run_a7m3_ram_test.py --check
   ```
4. Launch the RAM-only test:
   ```bash
   python run_a7m3_ram_test.py --run
   ```
   Type `YES` when prompted. The script uploads `libJit.so`, deletes it immediately, unmounts, and exits service mode automatically.
5. Unplug USB, press **`MENU`**, and test:
   - Confirm **Tab 7 (`Mods`)** and the teal **`MODS` icon** appear.
   - Toggle **`Hello A7M3`** ON/OFF.
   - Toggle **`Menu Touch Full`** ON -> test tab taps, page swipes, row/popup taps -> toggle OFF.
   - In Movie / PP S-Log3, toggle **`Arrivederci`** ON -> check live-view tone curve -> toggle OFF.
   - **Pull the battery**, reinsert it, power on -> confirm the stock 6-tab menu is back.

## What to Report Back
- Did Tab 7 (`Mods`) and the `MODS` icon appear after exiting service mode?
- Did `Hello A7M3`, `Menu Touch Full`, and `Arrivederci` toggle ON/OFF cleanly?
- Did pulling the battery restore the stock 6-tab menu?
- Attach `mods/ilce_7m3/a7m3_ram_test_log.json` (contains no serial numbers).

## Pack v4, colour mods and phone loader (E0867)
- [`pack_v4/`](pack_v4/README.md): builds v4 from the v3 USB-to-RAM pack:
  - `OFF`/`ON` labels for action mods;
  - colour mods in an exclusive **Color** folder;
  - Cine422, Film Sims 3D and Recipe Lab.
- [`color/`](color/README.md): Film Sims 3D and Recipe Lab sources (GPL-3.0, see `color/NOTICE.md`), with the
  shared banner and the ERR 22 fix.
- [`apps/android/a7m3_ram_loader`](../../apps/android/a7m3_ram_loader/README.md): Android USB-OTG loader. No APK
  is published; build it yourself.
