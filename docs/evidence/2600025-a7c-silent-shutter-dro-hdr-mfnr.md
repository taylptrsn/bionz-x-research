# E2600025 — `SilentShutterUnlock` Live Auto HDR / DRO Verification (`ILCE-7C` FW 2.03)

- **Date:** 2026-12-28
- **Author / contributor:** `taylptrsn`
- **Target:** Sony `ILCE-7C` FW 2.03 **only** (untested on `ILCE-6400` / other bodies)
- **Mode:** Physical hardware verification over PC Remote PTP (`054C:0D2B`, `M` mode, `ISO 800`, `1/160 s`, `f/2.5`, Silent Shooting ON: `PA 0x044B641C == 1`, `pid=162`, `boot_id=980556da-c425-41a8-9fed-a6c8fc351258`; volatile `BUS1 v3`)
- **Receipts:**
  - `artifacts/tests/a7c-silent-dro/silent_dro_hdr_mfnr_receipt.json`
  - `artifacts/tests/a7c-silent-dro/controlled_jpeg_ss_receipt.json`

## 1. Initial Run (`silent_dro_hdr_mfnr_receipt.json`)

Switching `0x5004` (`RAW+JPEG = 19 -> JPEG Fine = 3`) in the same window as enabling `SilentShutterUnlock` (`idx=17`, `on=1 inh=0x00000155 gate=w`) revealed:
- `0xD201` (DRO / Auto HDR) candidate list expanded from `[1, 31, 17, 18, 19, 20, 21]` to `[1, 31, 17, 18, 19, 20, 21, 32, 33, 34, 35, 36, 37, 38]` (all 7 Auto HDR modes `32..38` exposed).
- `0xD21B` (Picture Effect) expanded from `enabled=2, values=[32768]` to `enabled=1, values=[32768, 32769, ..., 32912]` (16 Picture Effects exposed).
- `0xD25F` expanded from `enabled=2, values=[]` to `enabled=1, values=[1, 3, 4]`.
- `silent_shutter_unlock.log`: `on=0 bypass=0x00000007 total=0x00000313 inh=0x00000000 gate=w` (`7` live `ExcMgr` bypasses out of `787` checks, restored cleanly).

Because `0x5004` committed concurrently (`19 -> 3`), a controlled apples-to-apples run was performed next.

## 2. Controlled JPEG Fine Test (`controlled_jpeg_ss_receipt.json`)

In **settled JPEG Fine** (`0x5004 == 3`, `PA 0x044B641C == 1` Silent Shooting ON):

| Step | `SilentShutterUnlock` | Write (`0x9205`) | `rc` | Readback (`0xD201`) | Result |
| :--- | :---: | :--- | :---: | :---: | :--- |
| Baseline | `OFF` | — | — | `31` (DRO Auto) | `vals=[1, 31, 17..21]` (Auto HDR absent) |
| Control | `OFF` | `0xD201 = 32` (Auto HDR Auto) | `0x2001` | `31` | **Rejected / ignored** (stayed at `31`) |
| Unlock | `ON` (`idx=17`) | `0xD201 = 32` (Auto HDR Auto) | `0x2001` | **`32`** | **Accepted & committed** |
| Unlock | `ON` (`idx=17`) | `0xD201 = 21` (DRO Lv5) | `0x2001` | **`21`** | **Accepted & committed** |
| Restore | `OFF` (`idx=17`) | `0xD201 = 31`, `0x5004 = 19` | `0x2001` | `31` | Clean restore (`inh=0x0`, `pid=162`) |

- **`silent_shutter_unlock.log` (controlled run):**
  - `silent_unlock on=1 bypass=0x00000000 total=0x00000000 inh=0x00000155 gate=w` (`341` `DefInh` bits cleared)
  - `silent_unlock on=0 bypass=0x00000007 total=0x0000012a inh=0x00000000 gate=w` (**`7` live `ExcMgr` bypasses out of `298` checks**, exact restore to `inh=0x0`)
- **System health:** `pid=162`, monotonic `uptime_ms=1793450`, `threads=199`, `mod_count=18`, `last_rc=OK`, `boot_id` unchanged.

## 3. Scope / Remaining Open Items

- **Verified:** In settled JPEG Fine (`0x5004=3`) with Silent Shooting ON (`0x044B641C=1`) on `ILCE-7C` FW 2.03, `SilentShutterUnlock` directly unlocks **Auto HDR (`0xD201=32`)** and **DRO Lv5 (`0xD201=21`)** writes that stock firmware silently drops.
- **Not yet tested:** Physical Auto HDR silent multi-frame shutter capture (comparing saved JPEG dynamic range/output against single-frame), and **Multi-Frame NR** (not advertised as a standalone writable PTP property in PC Remote).
- **Note:** In the controlled run, `0xD201`'s advertised `values` list and `0xD21B` (Picture Effect) did not refresh solely from toggling `mod-on` until a file-format change or write triggered `ExcMgr`; the write `0xD201=32` still succeeded and read back as `32`.
