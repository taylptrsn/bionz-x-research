# E2600029 — `PerfFix v2` (`SMNU` Presets & Diagnostics Log) + Phase 0 Live Baseline (`ILCE-7C` FW 2.03)

- **Date:** 2026-12-28
- **Author / contributor:** `taylptrsn`
- **Target:** Sony `ILCE-7C` FW 2.03 **only** (untested on `ILCE-6400` / other bodies for v2)
- **Mode:** Physical hardware verification on volatile `BUS1 v3` (`pid=162`, `boot_id=980556da-c425-41a8-9fed-a6c8fc351258`, `AUTO_ON=0`, zero `/dev/mem`, zero flash/SD writes)
- **Receipts:**
  - `artifacts/tests/a7c-perffix-p0/phase0_baseline_receipt.json`
  - `artifacts/tests/a7c-perffix-p0/lru_walk_receipt.json`
  - `artifacts/tests/a7c-perffix-v2/live_verify_receipt.json`

*(Note: `E2600028` was skipped to avoid colliding with a separate uncommitted local branch `fix/arrivederci-live-rlc1`.)*

## 1. Phase 0 Read-Only Live Baseline

- **`WidgetSystem` (`libObj.so` base `0x063bd000`, GOT `0x07814c4c`):** `ws = 0x0008ecc8`.
  - Stock `[ws + 0x480]` = **`1`** (30 fps frame step); `PerfFix ON` flips to **`0`**, `OFF` restores **`1`**.
  - `[ws + 0x510] = 0`, `[ws + 0x514]` = `1245 -> 1249` (`+4` `WidgetBase::setAnimate` calls across sweep).
  - `[ws + 0x20]` (`GestureAnalyzer` config `uint16_t` table): `[800, 300, 800, 800, 200, 32, 200, 2000, 0, …]` (8 active non-zero values).
- **`libra` 8-slot LRU cache (`ResourceManager` `0x000637b0`, `rm + 0x10` → `cache_mgr = 0x00066828`, `+0x4b0 = 8`):**
  - **Active refcounted list (`+0x4a8`, 7 entries, `refcnt=1..2`):** pins `./string_english.uxc`, `./string_english_f.uxc`, **`image_DSC_Only_43.uxc`**, **`image_cmn_43.uxc`**, **`image_EVF.uxc`**, **`image_DSLR_Only_43.uxc`**, and `/`.
  - **Evicted 8-slot LRU (`+0x4a0`, 8 entries, `refcnt=0`):** holds only small per-view/shared archives (`./lang_cmn.uxc`, `./lang.uxb`, `./master_camera.uxc`, `./color_cmn.uxc`, etc.).
  - **Phase 3B verdict:** **GO** (prefer `< 128 KB` size-filter guard; `mem_avail_kb ≈ 29.0–29.5 MB` at baseline).
- **Timed UI sweep (`MENU -> Right×2 -> Down×3 -> Left -> Up×2 -> MENU`):** `OFF` `2.898 s` vs `ON` `2.861 s` (virtual keys in PC Remote idle state).

## 2. `PerfFix v2` Implementation & Offline Verification

- Upgraded `mods/perf_fix/perf_fix.c` (`bss=44`, `flags=0x24` `RELOC|SUBMENU`, `ALIGN(8)`, zero VFP/div helpers — exact constant-multiply shifts for `/3` and `/5`, hard `>= 1`-frame floor):
  - **4-item `SMNU` submenu (`pf_cfg_changed` live-reconfigurable):** `Profile` (`Crisp`/`Snappy`/`Aggressive`/`Custom`), `Key Repeat` (`Fast 60/25`/`Faster 45/18`/`Stock`), `Anim Speed` (`3x 2-4f`/`5x 1-2f`/`Stock`), `Scroll & Step` (`60fps + 0.65`/`0.85`/`1.0`/`Stock`).
  - **Lifecycle diagnostics log (`/tmp_bt/mods/perf_fix.log`, zero hot-path I/O):** logs `pf_on`, `pf_cfg`, and `pf_off` (`kr_call`, `kr_clmp`, `anim`, `grid`, `ws_rst`).
- Rebuilt `mods/ilce_7c_203/PerfFix.mod` (`2,872 B`, `code_sz=1,888`, `bss=44`, `hcnt=7`, SHA-256 `2bfc443d336b16e1ccdba7b57eeb58ddbc31060f51cb2b1928dfec5140c1a290`).
- Offline tests: `mods/perf_fix/test_mod_v2_unicorn.py --target ilce_7c_203` **PASS** (all 4 presets + `>= 1`-frame floor + `svc #0` log verification) and `tests.test_mod_integrity_ci` **`8/8 PASS`**.

## 3. Physical Hardware Verification (`ILCE-7C` FW 2.03, Volatile `BUS1 v3`)

Single `PtpLinkSession` against `054C:0D2B`:
- Hot-pushed over `PLU0`: `987453909 OK reload_queued (loaded:PerfFix)`, `idx=13`, `flags=36` (`0x24`), `subs=[0,0,0,0]`, `inv=False`, `stale=False`.
- Live `[ws + 0x480]` transitions: `BEFORE=1` → `ON CRISP=0` → `CFG SNAPPY=0` → `CFG CUSTOM STOCK (3,2,2,3)=1` → `OFF=1`.
- Actual `/tmp_bt/mods/perf_fix.log`:
  ```text
  pf_on  cfg=0000 ws_orig=00000001 ws_new=00000000
  pf_cfg cfg=1000 ws_step=00000000
  pf_cfg cfg=3000 ws_step=00000000
  pf_cfg cfg=3200 ws_step=00000000
  pf_cfg cfg=3220 ws_step=00000000
  pf_cfg cfg=3223 ws_step=00000001
  pf_off kr_call=00000000 kr_clmp=00000000 anim=00000000 grid=00000000 ws_rst=00000001
  ```
- Health: `pid=162`, monotonic `uptime_ms 3913090 -> 3926760`, `threads 198 -> 199`, `plu0_errs=0`, `cmd_drops=0`, zero crashes.
- **Next engineering implication (Phase 2):** `kr_call=0 anim=0 grid=0` under virtual key sweeps confirms that declarative `.uxc` animations (`AnimationParts::setDurationTime` / `WidgetLayouter::startAnimationTrigger`) are the primary remaining animation lever on `ILCE-7C` FW 2.03 menus.
