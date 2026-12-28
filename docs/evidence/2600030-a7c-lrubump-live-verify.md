# E2600030 — `LruBump.mod` (`libra::lru_cmp7` 16/24-Slot LRU Bump) Live Verification (`ILCE-7C` FW 2.03)

- **Date:** 2026-12-28
- **Author / contributor:** `taylptrsn`
- **Target:** Sony `ILCE-7C` FW 2.03 **only** (untested on `ILCE-6400` / other bodies)
- **Mode:** Physical hardware verification on volatile `BUS1 v3` (`pid=162`, `boot_id=980556da-c425-41a8-9fed-a6c8fc351258`, `AUTO_ON=0`, zero `/dev/mem`, zero flash/SD writes)
- **Receipt:** `artifacts/tests/a7c-lrubump/live_verify_receipt.json`

## 1. Implementation & Offline Verification

- Added standalone companion mod `mods/lru_bump/`:
  - `lru_bump.c` (`flags=0x20` `SMNU` only, no `RLC1`, `ALIGN(8)`, zero VFP/div helpers): resolves `libObj.so` base from `/proc/self/maps`, fail-closed verifies `0x0085ed00` == `0x2b07 0xd90b` (`cmp r3, #7; bls #0x85ed1c` inside `libra::cacheRelease`), patches `0x2b0f` (`16` slots) / `0x2b17` (`24` slots) / `0x2b07` (`8` Stock) via `mprotect` + `dsb sy` + `__ARM_NR_cacheflush` + `isb`, restores `0x2b07` verbatim on `OFF`, and logs lifecycle events to `/tmp_bt/mods/lru_bump.log`.
  - Built `mods/lru_bump/LruBump.mod` (`1,236 B`, `code_bytes=1,016`, `bss=32`, `hooks=0`, SHA-256 `e38f45ed2c574fbfc2a739d0f1497fe53b20e4d409feede4c2517a4891b86f39`).
- Offline tests: `mods/lru_bump/test_mod_v2_unicorn.py` (`3/3` incl. signature-mismatch fail-closed) and `tests.test_mod_integrity_ci` (`8/8`) — **11/11 PASS**.

## 2. Physical Hardware Verification (`ILCE-7C` FW 2.03, Volatile `BUS1 v3`)

Single `PtpLinkSession` against `054C:0D2B`:
- Hot-pushed over `PLU0`: `987757503 OK reload_queued (loaded:LRU Bump)`, `idx=9`, `mod_count=20`, `flags=32` (`0x20`), `subs=[0]`, `inv=False`, `stale=False`.
- Live `peek` at `libObj.so + 0x0085ed00` (`0x063bd000 + 0x0085ed00 = 0x06c1bd00`):
  - `BEFORE`: `0xd90b2b07` (`cmp r3, #7; bls`)
  - `ON 16 (Default)`: **`0xd90b2b0f`** (`cmp r3, #15; bls`)
  - `CFG 24`: **`0xd90b2b17`** (`cmp r3, #23; bls`)
  - `CFG 8 (Stock)`: **`0xd90b2b07`** (`cmp r3, #7; bls`)
  - `OFF`: **`0xd90b2b07`** restored verbatim
- Actual `/tmp_bt/mods/lru_bump.log`:
  ```text
  lb_on  base=063bd000 hw=2b072b0f err=00000000
  lb_cfg base=063bd000 hw=2b072b17 err=00000000
  lb_cfg base=063bd000 hw=2b072b07 err=00000000
  lb_cfg base=063bd000 hw=2b072b0f err=00000000
  lb_off base=063bd000 hw=00002b07 err=00000000
  ```
- Health: `pid=162`, monotonic `uptime_ms 4216610 -> 4224560`, `threads 197 -> 199`, `mem_avail_kb 28860 -> 28760` (`-100 KB`), `plu0_errs=0`, `cmd_drops=0`, zero crashes.

## 3. Open / Next

- Long-session `mem_avail_kb` soak across Shooting/Menu/Fn/Playback/Help Guide with `16` vs `24` slots.
- Phase 2 declarative `.uxc` animation scaling (`WidgetLayouter::startAnimationTrigger` at `libObj.so + 0x005f0673`).
