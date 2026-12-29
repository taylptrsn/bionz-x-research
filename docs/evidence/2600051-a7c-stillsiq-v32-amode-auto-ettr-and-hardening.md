# E2600051 — `StillsIQ.mod` v3.2: Live `A`-Mode `Auto-ETTR` Proof (`+5.98 dB` RAW SNR) & Full Hardening (`ILCE-7C` FW 2.03)

- **Author / contributor:** `taylptrsn`
- **Target:** Sony `ILCE-7C` FW `2.03` only (untested on `ILCE-6400` / other bodies)
- **Date:** `2026-12-29`
- **Status:** `verified-physical`
- **Artifact:** `mods/stills_iq/StillsIQ.mod` (`7,200 B`, `code_bytes=6,424`, `bss=112`, `submenu_items=5`, `flags=0xa0` `SMNU|EXC1`, `excl_group=2`, no `RLC1`, `ALIGN(8)`, `AUTO_ON=0`, SHA-256 `8e1d27d7c01984c0efaafa45ad21df18f6c0dcd30074e8c7dccc3189d131781b`)

## 1. Summary

Completed the physical `A`-mode proof of **`Auto-ETTR`** + **`40-bin PQD_Ydet`** specular guard on `ILCE-7C` FW 2.03 (`Silent Shooting PA 0x044b641c == 1`) and hardened `mods/stills_iq/stills_iq.c` to **v3.2**, closing all remaining code-review findings (#2–#9):

1. **Persistent reused worker stack + `CLONE_CHILD_CLEARTID` (`0x00250f00L`):** Eliminates probabilistic `munmap(worker_stack)` UAF on exit (reuses `16 KiB` anon mapping; kernel zeroes `worker_tid` at `+0x68` after exiting userspace).
2. **`state_lock` serialization:** `siq_start_worker()` now executes under `state_lock` (after waiting for prior worker exit before locking).
3. **Unconditional `/proc/self/maps` rescan & tear-path restore:** `siq_evaluate()` rescans `/dev/stream` mappings whenever HUD is enabled or drawn (eliminating stale-VMA writes on `siq_cfg_changed()`), and restores `orig_eb` even if `/dev/mem` open or OPD read tears while `Auto-ETTR == Off`.
4. **Direction-tracked debounce & manual dial respect:** Tracks `ettr_dir` (`+0x6c`) so `+1, +1, -1` resets debounce instead of stepping immediately; compares live `PA 0x044b6360` to `st->cur_eb` and adopts user EV-dial/PTP overrides cleanly.
5. **Strictly conservative `√2` rounding:** Positive branch rounds `half_step` up (`425/1024 + 1023`), negative branch rounds down (`424/1024`). Exhaustive check over `1..600,000` for all 3 ceilings (`1.8M` inputs): **`0` non-conservative hits**.
6. **Hygiene & barriers:** Emits `dsb sy; isb` after `O_SYNC` `IMX410` writes (documents remote RTOS I-cache boundary); `siq_on()` resets `ettr_ticks`/`ettr_cool`/`ettr_dir` and avoids unconditional stock writes over foreign bytes; refreshed stale header comment.

## 2. Live `A`-Mode Proof (`Auto-ETTR = On (0.2% Sp)`, `DualGain = Stock`)

Verified on `ILCE-7C` FW 2.03 (`A` mode, `f/2.5`, `ISO 6400`, Silent Shooting `PA 0x044b641c == 1`, zero mechanical shutter actuations):

- **Control (`PTP 0x5010`):** `+1` click moved `sc_eb = 0 → +1` and live `OPD w2_max = 38,384 → 46,683` (`-1` restored `sc_eb = 0`, `38,815`).
- **Autonomous convergence (v3.1 `d9308c7fe`):**
  - `OFF`: `sc_eb = +0`, `w2_max = 38,342`, `ydet_clip = 0 / 50,274 (0.00%)`
  - `t=0.8 s`: `sc_eb = +1`, `w2_max = 48,794 (1.27×)`, `ydet_clip = 5 / 50,274 (0.01%)`
  - `t=1.6 s`: `sc_eb = +5`, `w2_max = 116,199 (3.03×)`, `ydet_clip = 0 / 50,274 (0.00%)`
  - `t=2.4 s`: `sc_eb = +5`, `w2_max = 105,944 (2.76×)`, `ydet_clip = 317 / 50,274 (0.63%)` (specular guard fired)
  - `t=3.2 s`: `sc_eb = +4`, `w2_max = 103,684 (2.70×)`, `ydet_clip = 0 / 50,274 (0.00%)`
  - `t=4.0 s`: `sc_eb = +4`, `w2_max = 101,177 (2.64×)`, `ydet_clip = 0 / 50,274 (0.00%)`
  - `OFF`: `sc_eb = +0`, `w2_max = 37,028` (`pid = 162`, `uptime_ms = 4,738,490`, `plu0_errs = 0`, `cmd_drops = 0`)

### Paired 24 MP Silent `.ARW` (`bionz-cli fuse --mode static`)

| Metric | Stock `A`-mode (`DSC07394.ARW`) | `Auto-ETTR = 0.2% Sp` (`DSC07395.ARW`) | Delta |
| :--- | :---: | :---: | :---: |
| Shutter / EXIF EV Bias | `1/320 s` (`+0.00 EV`) | `1/100 s` (`+1.70 EV`, `sc_eb = +5`) | `3.20×` (`+1.68 EV`) |
| `OPD w2_max` | `37,268` | `117,428` | `3.15×` |
| `PQD_Ydet` bin-31 clip | `0 / 50,274` (`0.00%`) | `107 / 50,274` (`0.21%`) | Stopped right at `0.2%` guard |
| 14-bit RAW `mean` | `0.04582` | `0.12839` | `2.80×` |
| **`flat_snr_db`** | **`8.05 dB`** | **`14.04 dB`** | **`+5.98 dB`** |
| **`clip_hi_pct` (`≥ 0.99`)** | **`0.0039%`** | **`0.0137%`** | **`+0.0098%`** |
| `OFF` restore | `sc_eb = +0`, `w2 = 37,268` | `sc_eb = +0`, `w2 = 37,904` | Exact restore |

*(Confirms Sony's live AE consumes `PA 0x044b6360` directly; the earlier static `av-cam.bin` check missed the indirect consumer.)*

## 3. Verification (`StillsIQ.mod` v3.2)

- **Build:** `bash mods/stills_iq/build_v2_macos.sh` — clean (`-Wall -Wextra -Werror`, zero VFP, zero div/memcpy/memset, zero GOT/ABS32 relocs).
- **Unicorn:** `mods/stills_iq/test_mod_v2_unicorn.py` — **`12/12 PASS`** in `0.074 s` (adds `CLONE_CHILD_CLEARTID` flag/`ctid`, direction-reversal debounce reset, manual EV-dial override adoption, and zero-clobber foreign-byte `siq_on()`).
- **Live `ILCE-7C` FW 2.03 (`A` mode, `PLU0 idx = 14`):**
  - Quick `ON → OFF → ON` (`50 ms` gap): `3256673 OK` → `3256675 OK` → `3256677 OK`.
  - `A`-mode `Auto-ETTR = 0.2% Sp`, `DualGain = Stock`: `w2_max = 36,661 → 73,421 (2.00×)`, `eb = +5`.
  - Immediate `Auto-ETTR = Off`: `eb = +0`.
  - `OFF`: `s1=b378`, `s2=b379`, `s3=b279`, `eb=+0`, `w2_max=37,169`, `pid=162`, `uptime_ms=4,974,310`, `plu0_errs=0`, `cmd_drops=0`.
- **Open items (honest boundaries):** Zero full-system QEMU runs exist for `StillsIQ.mod`; Menu / Playback / `S1` half-press gating, live `excl_group = 2` handoff with `Astro.mod`, and non-`ILCE-7C` bodies remain untested.
