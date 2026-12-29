# E2600049 — `StillsIQ.mod` v2.3 Concurrency, Atomic OSD, Rollback, & Tear-Guard Hardening (`ILCE-7C` FW 2.03)

- **Date:** `2026-12-29`
- **Author / contributor:** `taylptrsn`
- **Target:** Sony `ILCE-7C` FW 2.03 only (untested on `ILCE-6400` / other bodies)
- **Status:** `verified-physical`
- **Artifact:** `mods/stills_iq/StillsIQ.mod` (`6,052 B`, `code_bytes=5,424`, `bss=80`, `submenu_items=4`, `flags=0x20` `SMNU`, no `RLC1`, `ALIGN(8)`, `AUTO_ON=0`, SHA-256 `d79156fca38ec45d35855ad933f279fecde2d3175bf60301563211f582cbaedd`)

## 1. Summary

Hardened `mods/stills_iq/stills_iq.c` to **v2.3** following the v2.2 code review:

1. **Atomic OSD publish (`siq_probe_osd_maps()`):** Parses `/proc/self/maps` into locals `new_a`/`new_b` and publishes `st->osd_a`/`st->osd_b` only once after closing `/proc/self/maps`, eliminating transient `0/0` windows.
2. **Memory barriers + tear-exhaustion handling (`siq_read_opd_mapped()`):** Added `dmb` barriers bracketing the cell scan and changed return to `int` (`0` = clean, `-1` = all 3 attempts tore). `siq_read_opd()` returns error `6` on tear exhaustion; the 5 Hz worker skips updating `last_max_w2`/`last_ev10`/switching on a torn tick.
3. **Serialized state access (`siq_lock()`/`siq_unlock()`):** Added bounded atomic `state_lock` (`__sync_lock_test_and_set` / `__sync_lock_release`, `bss = 80`) serializing UI (`siq_on`/`siq_cfg_changed`/`siq_off`) and `siq_worker_thread` over `cur_dg`, `pend_dg`, `pend_cnt`, `hud_drawn`, `osd_a`/`osd_b`, and `IMX410` writes.
4. **Quick `OFF → ON` re-enable race fix (`siq_start_worker()`):** Waits up to `600 ms` (`SIQ_STOP_MAX_POLLS × 20 ms`) for any exiting prior-generation worker before checking `worker_running` and cloning the new worker, so rapid `OFF → ON` never leaves the mod silently without a watcher.
5. **Partial-failure rollback (`siq_on()`, `siq_sd_apply()`):** On `siq_evaluate() != 0` during `siq_on()`, restores `IMX410` to stock (`siq_restore_imx_stock()`), clears HUD, and detaches any bind mount before returning `-1`. In `siq_sd_apply()`, checks `umount2()` return explicitly instead of ignoring it.
6. **Hygiene:** Updated header comment to 4 submenu items and removed unused `Readout14b` / `SIQ_O_RDONLY_SYNC` defines.

## 2. Offline Verification (`Unicorn 6/6 PASS`)

`./venv/bin/python -m unittest mods/stills_iq/test_mod_v2_unicorn.py -v` (`6/6 PASS` in `0.054 s`):
- `test_format_and_readme_sha256`: PASS (`bss=80`, `submenu_items=4`, `flags=0x20`, `ALIGN(8)`).
- `test_auto_hcg_lcg_calibrated_and_clean_off_restore`: PASS.
- `test_worker_5hz_debounce_and_hysteresis`: PASS.
- `test_ettr_hud_draws_and_clears_on_off`: PASS.
- `test_siq_on_rolls_back_imx_on_sd_failure`: PASS (simulates `-ENOSPC` on `dcv_psf_table_still.bin` during `siq_on()`, verifies `-1` return, no worker spawned, `enabled=0`, `cur_dg=0`, and all 3 `IMX410` sites restored to stock bytes).
- `test_fails_closed_on_foreign_imx_bytes`: PASS.

## 3. Live Physical Verification (`ILCE-7C` FW 2.03)

Hot-pushed `StillsIQ.mod` v2.3 (`idx=14`, `AUTO_ON=0`, `strict_align8=True`) over `PLU0` (`pid=162`, `boot_id=bd4a589c-6d3e-4c7c-b3a6-6974cd44b593`, `plu0_errs=0`, `cmd_drops=0`):

- **HUD draw & clear (`shot --buf`):** `01_off_before: 0 px` → `02_on_hud: 4,056 px (changed_in=4,056)` → `04_hud_off: 0 px` → `05_off_after: 0 px`.
- **Quick `OFF → ON` re-enable soak (`50 ms` gap):**
  - `after mod-on +0.7 s`: **`4,056 px`**
  - `after quick off→on +0.3 s`: `0 px` (exiting prior worker handoff)
  - `after quick off→on +0.5 s`: **`4,056 px`** (new worker alive & drawing)
  - `after quick off→on +0.8 s`: **`4,056 px`**
  - `after final off`: **`0 px`**
- **Byte-exact `IMX410` stock restore:** `s1=8ff1b37884f81834`, `s2=b379d4f88402`, `s3=b279002362f3`, `err=00000000` on every `stills_iq.log` entry.
- **Health:** `pid=162`, monotonic `uptime_ms 457,810 → 469,840`, `mem_avail_kb=53,416`, `mod_count=16`, `plu0_errs=0`, `cmd_drops=0`.
