# E2600023 — Physical `ILCE-7C` FW 2.03: `BUS1 v3` `tramp_va` Fix, `CineHUD.mod` Live OSD Proof, `PerfFix.mod`, `FocusBracket.mod`, and `CaptureTools.mod`

- **Date:** 2026-12-27
- **Author:** [taylptrsn](https://github.com/taylptrsn)
- **Area:** `mods`
- **Status:** `verified-physical`
- **Platform Scope:** **`ILCE-7C` FW 2.03 only** (untested on `ILCE-6400` / other bodies)
- **Base Commit:** `19d57da3a` (`origin/main`)
- **Receipts:**
  - `artifacts/tests/a7c-123-next/perffix_live_receipt.json`
  - `artifacts/tests/a7c-123-next/cinehud_osd_receipt.json` (`cinehud_off_before.plsh`, `cinehud_on_16x9.plsh`, `cinehud_off_after.plsh`)
  - `artifacts/tests/a7c-123-next/capture_focus_live_receipt.json`
  - Rebuilt volatile `core.bin.busv3`: `42,684 B` (`code=42,664 B`, `fnv1a_32=0x174c1b81`, SHA-256 `0aaddacaa08d9fb2e8e7aae79176bfa9cca88efe525f627e9749b910ea84906e`)

## 1. Summary

1. **Item 2 — `PerfFix.mod` (`6bf53d354`, `1,128 B`) — PASS (`verified-physical`, `ILCE-7C` FW 2.03 only).**
   - Hot-pushed over `PLU0` onto stable `BUS1 v2` (`idx=9`, `mod_fnv 68987eea`, `auto_on 0b9ed000`).
   - Verified `ON -> +1.0 s -> OFF` cleanly (`pid=162`, monotonic `uptime_ms=716690 -> 718500 -> 719530`, `threads=197 -> 198 -> 199`, zero crashes).

2. **Item 1 — `BUS1 v3` `ui_dispatch_orig_tramp+12` `SIGILL` fixed (`tramp_va`) & `CineHUD.mod` visual OSD proof PASS.**
   - **Root cause:** On `ILCE-7C`, `MLV2_FLUSH_CPU_MASK = 0x3u` flushes only CPUs 0–1 (E9209), while `Appframework` (`pid=404`) can execute `b->ui_dispatch_orig_tramp` on `cpu:2`, hitting stale I-cache on a freshly `mmap`d `BUS1 v3` page (`E2600022`).
   - **Fix (`tools/native_camera/mlv2/core.c`):** Added `uint32_t tramp_va;` to `BusHookSlot`. `bus_copy_v2_hook()` preserves `tramp_src` (`old_v2->*_orig_tramp`) for already-installed hooks so migrated `BUS1 v2` hooks keep executing their already-flushed trampoline address; `bus_hook_acquire()` stores `(uint32_t)orig_tramp` for newly acquired hooks. All 7 `bus_*_handler` functions call `tramp_va` (with fallback to `b->*_orig_tramp`).
   - **Offline check:** `test_mlv2_a7c203_unicorn.py` **`RESULT PASS 0`** (including `V7Ctx -> Ctx v8` migration).
   - **Live physical proof:** Volatile `core.bin.busv3` (`42,684 B`, `0aaddaca...`) upgraded cleanly (`2CTX @0x141d4000 v=8 mc=15 | BUS1 @0xba02000 v=3 caps=0x1ff`). Hot-pushed `CineHUD.mod` (`idx=2`, `mod_fnv 0869976a`) and passed **all 3** `capture_shot_buf()` calls (`614,416 B` `PLSH` each, zero crashes):
     - `OFF_BEFORE`: `sha256=b4985475de25c4e08dd64f55dac5701337d8635e639eaf3af0181b819ac31c24`
     - `ON (16:9 + White 2px)`: `sha256=811e9076bdc87d688fd7d9b560089c37e8d7d78e1c8a3a66efc2cf4090b78757`, **`changed_px=8,771`**, **`bbox=[0, 6, 639, 442]`**
     - `OFF_AFTER`: clean restore (`pid=162`, `uptime_ms=850470`, `threads=199`)
     - `cine_hud.log`: `ch_on 0000000a -> ch_off 00000027 -> ch_on 0000000a -> ch_off 00000005`.

3. **Item 3 — `FocusBracket.mod` PASS & `CaptureTools.mod` fail-closed finding (`BUS1 v3`).**
   - **`FocusBracket.mod` (`29a73105c`, `idx=6`, `mod_fnv c5e41f29`):** Hot-pushed over `PLU0` onto live `BUS1 v3` (`mod_count=17`, confirming `MAX_MODS=32` live on camera!), toggled `OFF -> ON -> OFF` cleanly (`pid=162`, `uptime_ms=905490`, `threads=198`, zero crashes).
   - **`CaptureTools.mod` (`8dbcd765d`/`19d57da3a`, `3,880 B`, `flags=0x24` `SMNU|RLC1`):** Safely rejected by `core.c` `parse_mod()` with `scan_bad 444f4d53` (zero crash; needs target/RLC1 header investigation before live run).

## 2. Open Follow-Ups

- Diagnose why `mods/capture_tools/CaptureTools.mod` (`flags=0x24`, `SMNU|RLC1`) fails `core.c` `parse_mod()` (`scan_bad 444f4d53`).
- Persistent SD `core.bin` remains on stable `BUS1 v2` until the user opts to update Path B `card.tar` with `core.bin.busv3` (`42,684 B`, `0aaddaca...`).
