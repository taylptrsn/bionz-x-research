# E2600021 — Physical `ILCE-7C` FW 2.03: `BUS1 v2 -> v3` (`CTX_VERSION 8`) Live Migration Fixes & `CineHUD.mod` Verification

- **Date:** 2026-12-27
- **Author:** [taylptrsn](https://github.com/taylptrsn)
- **Area:** `mods`
- **Status:** `verified-physical`
- **Platform Scope:** **`ILCE-7C` FW 2.03 only** (untested on `ILCE-6400` / other bodies)
- **Base Commit:** `ae63aa78d` (`origin/main`)
- **Receipts:**
  - `artifacts/tests/a7c-batch-123/busv3_warm_klog.txt` (root-cause capture of `BUS1 v2 -> v3` `ev_entry_stub` -> `pc=0x00000000` fault)
  - `artifacts/tests/a7c-batch-123/cinehud_busv3_live_receipt.json` (`pid=162`, `boot_id=a0b0cf5d-ef05-41fa-bcf3-a0bfcaddef2b`, `uptime_ms=394050 -> 398220`, `threads=197 -> 199`, zero crashes)
  - Rebuilt volatile `core.bin.busv3`: `42,672 B` (`code=42,652 B`, `fnv1a_32=0xdbebb16f`, SHA-256 `db2f24b08aecd02865cef70704cb9f3250392f6da8cecc6d1a11998c245386a9`)

## 1. Summary

Upgraded a live physical Sony `ILCE-7C` FW 2.03 camera volately in `/tmp_bt/mlv2/core.bin` (zero NAND `/setting` or SD card writes) from `CTX_VERSION 7` / `BUS1 v2` (`caps=0x7f`) to `CTX_VERSION 8` / `BUS1 v3` (`caps=0x1ff`), fixing two real live-upgrade defects in `tools/native_camera/mlv2/core.c`, and verified `CineHUD.mod` (`idx=2`, `4,716 B`) live on `BUS1 v3`.

## 2. Two Root Causes Fixed in `tools/native_camera/mlv2/core.c`

1. **Dangling `#else` wiping `V7Ctx -> Ctx v8` migration (`core.c:4165`):**
   - Missing `{ ... }` around the `#else` branch on non-`ILCE-6400` targets caused `c = 0;` to run unconditionally right after `ctx_v7_migrated`, allocating a second blank `160 KiB` `Ctx` and discarding all loaded mods.
   - Wrapped the `#else` block in braces and added a `V7Ctx -> Ctx v8` migration regression check to `tools/native_camera/mlv2/test_mlv2_a7c203_unicorn.py` (`PASS V7Ctx -> Ctx v8 migration preserves mod_count (got ver=8 mc=1)`).

2. **`BUS1 v2 -> v3` live-hook state mismatch (`core.c:2780`, `core.c:3930`):**
   - Warm-boot `/proc/klog` (`busv3_warm_klog.txt`) captured `page translation fault (0x80000007) at 0x00000000` with `lr=0x0e167545` (old `BUS1 v2` `bus_ev_handler`), `r8=0x15010012` (`KEY_POWER_OFF`), and `ip=0x0ba041a0` (zeroed field at the v2 offset inside the newly allocated v3 `MlBusState`).
   - Added frozen `BusV2HookSlot` / `MlBusStateV2` (with `_Static_assert` matching `offsetof(MlBusApi, raw_input_subscribe) == 96`), migrated all 5 hook slots, 20-byte `orig_tramp` stubs, subscriber tables (`ev_subs`, `render_subs`, `ppf_subs`, `touch_subs`, `uxc_subs`, `ui_drain_subs`), `next_seq`, and `next_gen` into the new 8 KiB `BUS1 v3` block, flushed I-cache, published `s->bus_api` with memory barriers, and redirected all 5 `old_v2->*_entry_stub[1]` words to the new v3 handlers.
   - Verified offline in Unicorn (`bus_v2_migrated 000001ff`, live `EventManager::push` hook cleanly invoked migrated subscriber + `ev_orig_tramp`) and `test_mlv2_a7c203_unicorn.py` (`RESULT PASS 0`).

## 3. Live Physical Verification (`ILCE-7C` FW 2.03)

- **Volatile staging (`prism_link stage --core core.bin.busv3`):** `STAGED core=core.bin.busv3 (42672 B) mod=PrismLink.mod (33064 B)` -> `STAGE_AND_HOP_OK pid=0x0d2b`.
- **Live `V7 / BUS1 v2 -> V8 / BUS1 v3` upgrade (single virtual `MENU` pulse):**
  - `2CTX @0x13f64000: magic=0x58544332 version=8 mod_count=13`
  - `BUS1 @0x4026000: magic=0x31535542 version=3 caps=0x1ff`
  - `ev_orig_tramp (+0xcc): 2de9f04184b0044602af0846dff800f0a1e8c50600000000`
  - `ui_dispatch_orig_tramp (+0x12c): f0b5c1b0044600af0d46a164dff800f099fdc50600000000`
  - `mod_loader.log`: `ctx_v7_migrated 0000000d`, `core_init 00000008`, `bus_upgrade 00000002`, `bus_v2_migrated 000001ff`, `bus_init 000001ff`, `core_load dbebb16f`.
- **`CineHUD.mod` hot-push (`PLU0`) & `ON`/`OFF` verification:**
  - `983181047 OK reload_queued (loaded:CineHUD)` (`idx=2`, `on=True`, `mod_fnv 0869976a`, `cine_hud.log`: `ch_on 0000000a`).
  - `ui_dispatch_orig_tramp` stayed byte-identical before, after `+1.0 s`, and after `OFF -> ON -> OFF` (`983205611 OK mod_off | 983205613 OK mod_on | 983205615 OK mod_off`).
  - Constant `pid=162`, monotonic `uptime_ms=394050 -> 398220`, `threads=197 -> 199`, zero crashes.

## 4. Open Follow-Ups

- A prior test calling `shot --buf` while `CineHUD` was `ON` hit `ERR_TIMEOUT` and warm-rebooted with `Illegal Instruction` at `0x0b7e2138` (`ui_dispatch_orig_tramp+12`); the subsequent run without `shot --buf` passed cleanly with byte-identical `ui_dispatch_orig_tramp`. Confirm `shot --buf` / visual OSD pixel diff separately before deploying `BUS1 v3` `core.bin` persistently to SD.
- Persistent SD `core.bin` remains untouched `BUS1 v2` until the user opts to flash `BUS1 v3`.
