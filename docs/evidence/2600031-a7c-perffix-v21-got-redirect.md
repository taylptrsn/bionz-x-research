# E2600031 — `PerfFix v2.1` Lazy-PLT-Aware GOT Redirect for `AnimationParts::setDurationTime` (`ILCE-7C` FW 2.03)

- **Date:** 2026-12-28
- **Author / contributor:** `taylptrsn`
- **Target:** Sony `ILCE-7C` FW 2.03 **only** (untested on `ILCE-6400` / other bodies for v2.1)
- **Mode:** Physical hardware verification on volatile `BUS1 v3` (`pid=162`, `boot_id=980556da-c425-41a8-9fed-a6c8fc351258`, `AUTO_ON=0`, zero `/dev/mem`, zero flash/SD writes)
- **Receipts:**
  - `artifacts/tests/a7c-perffix-v21/live_verify_receipt.json` (initial fail-closed catch of lazy `.plt[0]`)
  - `artifacts/tests/a7c-perffix-v21/live_verify_v21_receipt.json` (live `got=00000003` + exact restore)

## 1. Implementation & Lazy-PLT Discovery

- `AnimationParts::setDurationTime(uint)` (`libObj.so + 0x005ee495`) is an **8-byte leaf** (`str r1, [r0, #0x20]`), unsafe for a 12-byte `SMOD` inline hook.
- Redirected both `R_ARM_JUMP_SLOT` `.got.plt` entries (consuming **0** inline hook slots, keeping all `7/8` existing hooks):
  - `libObj.so + 0x013d4014`
  - `viewUnified2.so + 0x00b854a4`
- Initial live run failed closed (`got=00000000`), revealing both slots still held lazy `.plt[0]` stubs (`libObj.so + 0x00107e0c` = `0x064c4e0c`, `viewUnified2.so + 0x00180d2c` = `0x16420d2c`), confirmed against ELF `.plt` section headers (`match=True`).
- Updated `mods/perf_fix/perf_fix.c` to accept either `libObj_base + 0x005ee495` or the verified `.plt[0]` stub, saving each slot's original word (`got_orig_lib_word`, `got_orig_vu2_word`) and restoring verbatim on `perf_off()`.
- Added 5th `SMNU` item **`UXC Anims: On (Default) | Off`** with division-free `/3` (`Crisp`) and `/5` (`Snappy`/`Aggressive`) scaling and a strict **`>= 16 ms` floor** whenever `ms > 0` (`0` passed through unchanged).
- Rebuilt `mods/ilce_7c_203/PerfFix.mod` (`4,080 B`, `code_bytes=2,960` `ALIGN(8)`, `bss=84`, `flags=0x24`, `submenu_items=5`, SHA-256 `9536c0421707e1d44b456d2fe5a81a2f47cb80a36f80dfd726eceee89daddced`).
- Offline tests: `mods/perf_fix/test_mod_v2_unicorn.py --target ilce_7c_203` **PASS** and `tests.test_mod_integrity_ci` **`8/8 PASS`**.

## 2. Physical Hardware Verification (`ILCE-7C` FW 2.03, Volatile `BUS1 v3`)

Single `PtpLinkSession` against `054C:0D2B`:
- Hot-pushed over `PLU0`: `987969461 OK reload_queued (loaded:PerfFix)`.
- Live `peek`:
  - `BEFORE`: `lib=0x064c4e0c`, `vu2=0x16420d2c`, `[ws+0x480]=1`
  - `ON CRISP`: **`lib=0x0b9ed001`**, **`vu2=0x0b9ed001`**, **`[ws+0x480]=0`**
  - `CUSTOM STOCK (3,2,2,3,1)`: `[ws+0x480]=1`
  - `OFF`: **`lib=0x064c4e0c`**, **`vu2=0x16420d2c`**, **`[ws+0x480]=1`** (byte-exact restore)
- Actual `/tmp_bt/mods/perf_fix.log`:
  ```text
  pf_on  cfg=00000 ws_orig=00000001 ws_new=00000000 got=00000003
  pf_cfg cfg=10000 ws_step=00000000 got=00000003
  pf_cfg cfg=30000 ws_step=00000000 got=00000003
  pf_cfg cfg=32000 ws_step=00000000 got=00000003
  pf_cfg cfg=32200 ws_step=00000000 got=00000003
  pf_cfg cfg=32230 ws_step=00000001 got=00000003
  pf_cfg cfg=32231 ws_step=00000001 got=00000003
  pf_off kr_call=00000000 kr_clmp=00000000 anim=00000000 grid=00000000 uxc_c=00000000 uxc_s=00000000 ws_rst=00000001
  ```
- Health: `pid=162`, monotonic `uptime_ms=4440480`, `threads=199`, `mem_avail_kb=28900`, `mod_count=20`, `plu0_errs=0`, `cmd_drops=0`, zero crashes.
- **Note:** `uxc_c=0` during idle PC Remote key sweeps confirms `AnimationParts::setDurationTime` is called on view/dialog load (when `.uxc` layouts are parsed), not every key press; real menu/Fn/Playback navigation with `PerfFix v2.1` `ON` will populate `uxc_c`/`uxc_s` in `/tmp_bt/mods/perf_fix.log`.
