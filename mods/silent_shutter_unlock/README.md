# SilentShutterUnlock (`SMOD v2`)

| | |
| :--- | :--- |
| **Status** | Physical ILCE-6400 tests covered v5. The standalone v12 flash result is reported separately below. Combined v6 passed 24 unlock and 4 stock-preservation cases in Unicorn. |
| **Tested on** | `ILCE-6400` 2.00 |
| **Known issues** | BULB, Long Exposure NR and Flickerless stay stock; the reported `1/20 s` flash limit applies to the standalone test; do not load together with `SilentFlashUnlock` (same hook) |
| **Not tested yet** | `ILCE-6400A` and `ILCE-6100` |
| **How to revert** | Turn it OFF in `MENU → Mods` (restores the 461 `DefInh` bits and `libObj.so +0xabcdf6`), or power off |
| **What to send back** | Which unlocked items worked with Silent Shooting, via a [physical test report](../../.github/ISSUE_TEMPLATE/physical-test-report.yml) |

RAM-only **Mod Loader v2** (`SMOD v2`) module for **Sony ILCE-6400 (`2.00` captured layout)** that lifts software mutual-exclusion locks in `libObj.so` **and** clears the menu grey-out inhibition bits in `libSysDef.so` (`DefInh::sm_refTbl`) when **Silent Shooting** is enabled or when **Auto / Superior Auto / SCN / Panorama** inhibits Silent Shooting:

- **Picture Profile** (`PP1`–`PP10`, Gamma, Color Mode, Knee, Detail, Color Depth/Phase, WB Shift)
- **Picture Effect** (main item + effect sub-modes)
- **Auto HDR / DRO** (main item + DRO/HDR levels)
- **Multi Frame NR** (Multi-Shot NR / ISO MFNR selection)
- **P / A / S / M Exposure Mode Lock** (`ExcMgr` exclusion bypass in `libObj.so` for `0x95c8`, `0x95bd`, `0x963f`, `0x9813`, `0x9b7f`, `0xc00d`, `0xc0f1` + clearing the 80 Auto/SCN/Panorama `FactorId` bits on Silent Shooting `FeatureId 0x0832`)
- **Flash / Strobe** (`ExcMgr` exclusion bypass for user-settable strobe parameters, clearing the 36 Silent Shooting `FactorId` bits across the 9 flash `FeatureId`s `0x0180..0x0182`, `0x0184..0x0187`, `0x0769`, `0x076b`, and patching the non-`ExcMgr` strobe-OFF gate at `libObj.so +0xabcdf6` `0xd003 -> 0xe00a` via `mprotect` + `__ARM_NR_cacheflush`, restored on `OFF`; see the standalone result below)

Checks 5 Silent Shooting `FactorId`s (`0x0a83`, `0x0de2`, `0x114f`, `0x1296`, `0x13bb`) across the 78 verified target `FeatureId`s plus 80 exposure-mode bits (470 candidate bits, 461 set in the reference table and 470 in the all-set synthetic fixture) while keeping BULB, Long Exposure NR, and Flickerless stock (both in `ExcMgr` and in `DefInh::sm_refTbl`). Toggling the mod `OFF` restores all cleared `DefInh::sm_refTbl` bits and `libObj.so +0xabcdf6` back to stock values.

**Verification:**
- **Physical `ILCE-6400` (`2.00` captured layout, RAM-only):** Earlier v5 (`1916` B, SHA-256 `951e7417197bcd609fdd7515e1eb8fb14e23f5d5919c4e974d150be8bc540d0e`) verified Picture Profile (+ sub-items, main menu & C1), Picture Effect, Auto HDR/DRO, Multi Frame NR, and Auto mode.
- **Standalone flash result.** The reported limit for `SilentFlashUnlock` v12 was `1/20 s` full-frame sync
  ([E0871](../../docs/evidence/0871-ilce-7m3-404-video-unlock-mods.md)). The [standalone log](../silent_flash_unlock/README.md)
  ends with verification pending. No separate camera receipt establishes this limit for the combined build.
- **Offline Unicorn (v6):** `SilentShutterUnlock.mod` (`2312` B, SHA-256 `511b154fb7ba558efc8e47fea1a45f3652bdca814fb25f82cd5a3dce416cbc5d`), `24` unlocked pairs / `4` stock-preserved pairs pass, `461` `DefInh::sm_refTbl` bits cleared on `ON` and restored byte-for-byte on `OFF`, `libObj.so +0xabcdf6` gate `w`/`x`/`a`/`p` checks pass.
- **Physical `ILCE-7C` FW 2.03 (`taylptrsn`, [E2600016](../../docs/evidence/2600016-ilce-7c-203-cine422-200m-arrivederci-b8-wifisync-5ghz-and-catalog-hygiene.md), [E2600017](../../docs/evidence/2600017-ilce-7c-203-cine422-4k-200m-wifisync-ota-guards-and-glances.md), [E2600025](../../docs/evidence/2600025-a7c-silent-shutter-dro-hdr-mfnr.md), [E2600027](../../docs/evidence/2600027-a7c-filmpost-and-silent-autohdr-pixel-proof.md)):** Software unlock verified live (`on=1 inh=0x00000155 gate=w` clearing 341 `DefInh` bits, `on=0 bypass=0x0000000a total=0x000007b8 inh=0x00000000 gate=w` with 10 live `ExcMgr` bypasses out of 1,976 checks and clean restore). Controlled JPEG Fine (`0x5004=3`, Silent Shooting ON `PA 0x044B641C=1`) test (`E2600025`) verified **Auto HDR (`0xD201=32`)** and **DRO Lv5 (`0xD201=21`)** unlock and commit live (`OFF`: `0xD201=32` stayed `31`; `ON`: `0xD201=32 -> 32`, `0xD201=21 -> 21`, `bypass=0x7/0x12a`, clean restore). Verified live **Silent Auto HDR +3 EV (`0xD201=35`)** capture pulled over `0xFFFFC001` (`E2600027`: `DSC01722.JPG`, `3,723,082 B`, `dt=3.06 s` vs `0.90–0.95 s` single-frame controls, `bypass=0x1/0xe9`, clean restore). High-contrast highlight-DR scene comparison, Multi-Frame NR, and hotshoe strobe firing remain untested on `ILCE-7C`.

See [docs/plans/silent-shutter-mod-ideas.md](../../docs/plans/silent-shutter-mod-ideas.md) for the full analysis of stock limitations and potential follow-up mods.

---

## Installation & RAM-Only Test

1. **Stage onto SD card:** Copy [`SilentShutterUnlock.mod`](SilentShutterUnlock.mod) into `E:\mods\SilentShutterUnlock.mod` on your SD card (or push to `/tmp_bt/mods/SilentShutterUnlock.mod` via the USB Mass Storage debugger).
2. **Load Mod Loader v2 (RAM-only):** Connect the camera in Mass Storage (MSC) mode after a fresh boot and install `Mod Loader v2` using `tools/research/install_mlv2.py` (never writes to flash; power-cycling restores stock firmware).
3. **Toggle in camera menu:** Open `MENU` → tab 7 (`Mods`) → select **`Silent Unlock`** and press the center button to toggle `ON` / `OFF`.
4. **Diagnostics:** Toggling `ON`/`OFF` appends a line (`silent_unlock on=1|0 bypass=0x... total=0x... inh=0x...`) to `/tmp_bt/mods/silent_shutter_unlock.log`.

---

## Rebuild & Offline Verification

```powershell
wsl.exe --exec bash mods/silent_shutter_unlock/build_v2_wsl.sh artifacts/tests/silent-shutter-unlock-v5 --target ilce_6400
wsl.exe --exec bash mods/silent_shutter_unlock/build_v2_wsl.sh artifacts/tests/silent-shutter-unlock-8257 --target ilce_6400_8257
C:\Python314\python.exe mods/silent_shutter_unlock/test_mod_v2_unicorn.py artifacts/tests/silent-shutter-unlock-v5 artifacts/tests/silent-shutter-unlock-8257
```

On macOS (`llvm@22` + `lld@22`):

```bash
bash mods/silent_shutter_unlock/build_v2_macos.sh artifacts/tests/silent-unlock-8260 --target ilce_6400
bash mods/silent_shutter_unlock/build_v2_macos.sh artifacts/tests/silent-unlock-8257 --target ilce_6400_8257
./venv/bin/python mods/silent_shutter_unlock/test_mod_v2_unicorn.py artifacts/tests/silent-unlock-8260 artifacts/tests/silent-unlock-8257
```

The retail `ILCE-6400` 2.00 (`8.2.5.7`) build is packaged at [`mods/ilce_6400_8257/SilentShutterUnlock.mod`](../ilce_6400_8257/SilentShutterUnlock.mod) (`ExcMgr` `libObj.so + 0x00c70920`, strobe gate `libObj.so + 0x00abce76`, `DefInh::sm_refTbl` `libSysDef.so + 0x000208b8`).

## ILCE-7M3 4.04 build (`TARGET_ILCE7M3_404`, E0871)

[`ilce_7m3/SilentShutterUnlock.mod`](ilce_7m3/SilentShutterUnlock.mod) (1,352 B, SHA-256
`2a78ae03ee10601f7c29b921562e68c9b4e24bbf2914704d279f9397f8731d9f`, Zig 0.17.1) keeps two of the three parts:

| Part | 4.04 location (`libObj.so`, ref base `0x062c0000`) | Status |
| --- | --- | --- |
| ExcMgr bypass hook | `+0xb3f520` (ref VA `0x06dff520`), 12 B `2de9f04104464cf2460000af` (the switch pivot is `0xc046`, not `0xc0b6`); resume `0x06dff52d` | unique match, ported |
| Strobe-OFF gate | `+0xaee45a` (ref VA `0x06dae45a`), `0xd003` -> `0xe00a`, same 20-byte context as the a6400; preceded by a read of `0x9983` | unique match, ported |
| DefInh menu grey-out | `libSysDef.so` `DefInh::sm_refTbl` `+0x20794`, 3270 features x 193 words (6159 factors) | **not ported**: the FeatureId / FactorId numbering differs and is not mapped |

ParamIds were checked against the 4.04 `PARAMID_*` name table (`libObj.so` file `0x1200424`, id = `0x9500` + index):
all a6400 ids match except `PARAMID_EXC_SILENT_SHUTTER_MODE`, which is `0x9f8b` on 4.04 (`0xa013` is
`PARAMID_EXT_FLASH_WL_MODE_SETTING`). The two ids above `0xc000` (`0xc00d`, `0xc0f1`) have no name table on 4.04 and
are left out. Without the DefInh part the menu items may stay greyed while Silent Shooting is ON; set the item first,
then turn Silent Shooting ON. Stills only; no effect on movie recording. Unicorn only, not run on a camera or in QEMU.

```bash
python mods/silent_shutter_unlock/build_v2_ilce7m3.py           # needs `pip install ziglang pyelftools`
python -m unittest tests.test_silent_shutter_unlock_ilce7m3      # needs the private 4.04 libObj.so
```
