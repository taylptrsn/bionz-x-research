# E2600052 — `StillsIQ.mod` v3.4: Closure of v3.3 Review Findings & Live `Force LCG` + `Stock` `Auto-ETTR` Run (`ILCE-7C` FW 2.03)

- **Author / contributor:** `taylptrsn`
- **Target:** Sony `ILCE-7C` FW `2.03` only (untested on `ILCE-6400` / other bodies)
- **Date:** `2026-12-29`
- **Status:** `verified-physical`
- **Artifact:** `mods/stills_iq/StillsIQ.mod` (`7,584 B`, `code_bytes=6,808`, `bss=112`, `submenu_items=5`, `flags=0xa0` `SMNU|EXC1`, `excl_group=2`, no `RLC1`, `ALIGN(8)`, `AUTO_ON=0`, SHA-256 `e5685b46f26cade911276f79c4e2e480ac2e32414533cc3472542c01abacaf1b`)

## 1. Summary

Closed the consolidated v3.3 review findings (2 HIGH, 6 MED, 3 LOW) in **`mods/stills_iq/stills_iq.c` v3.4**:

- **HIGH #1 (worker ETTR-off restore bypassed `sw == 1`):** Unified into `siq_restore_eb_mapped(st, p_eb)` checking `sw == 1u`, keeping `eb_saved = 1` and setting `last_err = 14` on refusal.
- **HIGH #2 (`prev_dg` rollback skipped on `werr == 5`):** `siq_cfg_changed()` now rolls back whenever `rc != 0 && imx_touched` and propagates any rollback error into `last_err`.
- **MED #3 (`Ydet` read failure allowed upward EC):** Tracks `ydet_ok`; logs `siq_yd` (`err = 7`) and suppresses upward `ev10` steps when `Ydet` read fails in `0.2%`/`0.5% Sp` modes.
- **MED #4 (`uint32_t` bin sum wrap):** `siq_read_ydet_mapped()` now accumulates into `uint64_t total64`, rejecting `total64 > 1,000,000` or `clip > total64` before narrowing (closes the `{0xffffffff, 1, [31]=100}` wrap attack).
- **MED #6 (menu-driven `DualGain` cooldown):** `siq_evaluate()` now sets `ettr_cool = SIQ_ETTR_COOLDOWN` whenever `want_dg != prev_dg`.
- **MED #7 (`SYS_clone`/stack failure silent no-worker enable):** `siq_start_worker()` returns `-1` (`last_err = 15`), causing `siq_on()` to roll back and return `-1`.
- **MED #8 (`nanosleep` short sleep / `EINTR`):** `siq_sleep_ms()` resumes remaining `rem` timespec (bounded 4 retries).
- **LOW #9–#11 & hygiene:** HUD renders whenever `werr == 0` (not gated on `sd_rc == 0`); exact `' '/'\0'`-bounded `/dev/stream` + `rw-s` check in `siq_probe_osd_maps()`; `E+!`/`E-!` saturation cue beyond `±9`; top header bumped to `v3.4`.

*(Note: full-system QEMU does not emulate `ILCE-7C` FW 2.03.)*

## 3. v3.5 Follow-up Closure (`REVIEW_v3_3.md` Final Items)

Closed the last 3 remaining items from `REVIEW_v3_3.md` in **`mods/stills_iq/stills_iq.c` v3.5** (`7,656 B`, `code_bytes=6,880`, `bss=112`, `flags=0xa0`, `excl_group=2`, `AUTO_ON=0`, SHA-256 `8dd0b735fd0206102212d10b645ebb19bf4fbc19ec1d4bc2d6a106695c890b3a`, Unicorn `21/21 PASS`):

- **MED #5 (stale `MS_BIND` on hot-reload):** Extracted `siq_sd_verify_stock()`; on `-22` (size or FNV mismatch), `siq_sd_apply()` attempts one `umount2(SIQ_SD_DST_PATH, MNT_DETACH)` and re-verifies stock FNV before failing closed with `-22`.
- **LOW #10 (literal `rw-s` maps permission check):** Tightened `siq_probe_osd_maps()` to require exact `line[p..p+4] == "rw-s "` alongside `' '/'\0'`-bounded `/dev/stream`.
- **Hygiene (`mods/freshness_manifest.json`):** Added `mods/stills_iq/StillsIQ.mod` entry (`test_mod_integrity_ci.py` `9/9 PASS`).

## 2. Verification

- **Build:** `bash mods/stills_iq/build_v2_macos.sh` — clean (`-Wall -Wextra -Werror`, zero VFP, zero div/memcpy/memset, zero GOT/ABS32 relocs).
- **Unicorn:** `mods/stills_iq/test_mod_v2_unicorn.py` — **`19/19 PASS`** in `0.106 s` (adds `Ydet` `0xffffffff+1` wrap guard suppressing upward EC, worker `sw == 0` guarded restore refusal, and `clone` failure rolling back `siq_on()` to `-1`).
- **Live `ILCE-7C` FW 2.03 (`A` mode, `PLU0 idx = 14`):**
  - `BEFORE`: `w2_max = 34,931`, `eb = 0`, `pid = 162`, `uptime_ms = 6,075,290`, `plu0_errs = 0`, `cmd_drops = 0`.
  - `Force LCG + Auto-ETTR (0.2% Sp, 1.8 s)`: `w2_max = 34,415`, **`eb = +0`** (no false upward EC in `Force LCG`).
  - `Stock + Auto-ETTR (0.2% Sp, 2.4 s)`: `w2_max = 60,688` (`1.74×`), `eb = +2` (log shows clean `dg=00000000`, `ad=00000001..00000004`, `err=00000000`).
  - `Immediate Off`: `eb = +0`.
  - `OFF`: `s1=b378`, `s2=b379`, `s3=b279`, `eb=+0`, `pid=162`, `uptime_ms=6,087,490`, `plu0_errs=0`, `cmd_drops=0`.
- **SD card:** Staged bit-exact to `/Volumes/Untitled/MODS/STILLSIQ.MOD` via touchless MSC round-trip.
