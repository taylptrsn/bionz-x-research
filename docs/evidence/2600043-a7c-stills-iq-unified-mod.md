# E2600043 — Unified `StillsIQ.mod` (`STILLSIQ.MOD`): Single-Page Tier 1/2 Camera-Side Stills IQ Mod (`ILCE-7C` FW 2.03)

- **Date:** `2026-12-28`
- **Author / contributor:** `taylptrsn`
- **Target:** Sony `ILCE-7C` FW 2.03 only (untested on `ILCE-6400` / other bodies)
- **Status:** `verified-physical` (PLU0 single-page patch/restore, `MS_BIND` mount/detach, `stills_iq.log` `err=00000000`)

## 1. Summary

Consolidated the four camera-side Tier 1/2 stills IQ controls into a single fail-closed `SMOD v2` (`SMNU`, no `RLC1`, `ALIGN(8)`, `AUTO_ON=0`, zero embedded table) mod: **`mods/stills_iq/StillsIQ.mod`** (SD filename **`STILLSIQ.MOD`**).

- **Architecture:** Single 4 KiB `/dev/mem` `mmap` of `PA 0x037b1000`, single `dsb sy` barrier, one clean `OFF` restore covering all 4 `IMX410` Thumb-2 sites plus optional `MNT_DETACH` on `/usr/sabin/dcv_psf_table_still.bin`.
- **Kept separate by design:** Look Lab calibration (host-side), `PerfFix`/`LruBump` (UI/cache), and `SilentShutterUnlock` (`ExcMgr` hooks/`RLC1`).
- **Artifact:** `3,396 B` (`code_bytes=2,768`, `bss=40`, `flags=0x20`, `submenu_items=4`, `hooks=0`), SHA-256 **`25e527990607d631cb6af2a57c16ba3a7aa5e1dbb86f279a301afa1be225d2b6`**.
- **Unicorn:** `./venv/bin/python -m unittest mods/stills_iq/test_mod_v2_unicorn.py -v` — **`3/3 PASS`** in `0.011 s`.

### Submenu (`SMNU`, 4 Items)

0. **`DualGain`:** `Auto (OPD)` | `Stock` | `Force HCG` | `Force LCG` (`PA 0x037b12b6`, `0x037b1d60`, `0x037b1e46`)
1. **`ETTR Margin`:** `-0.5 EV` | `-1.0 EV` | `0.0 EV` (`9×11` OPD ring, VD-atomic double-read, `√2 = 1.4140625×`)
2. **`Readout`:** `Auto (Stock)` | `Force 1H2H (14b)` | `Force 1H1H (12b)` (`PA 0x037b1e4e`, defaults to `Auto (Stock)`)
3. **`Still Detail`:** `Stock` | `Natural 75%` | `Soft 50%` | `Subtle 87.5%` (`MS_BIND /usr/sabin/dcv_psf_table_still.bin`, strictly checks `57,848 B`, `FNV == 0x550a9864`, `z=(5,4)`, `k=(11,7)`, `st=1600`)

## 2. Physical `ILCE-7C` FW 2.03 Verification (`PLU0`, `idx=25`)

Hot-push: `1056292299 OK reload_queued (loaded:StillsIQ)`. Byte-exact `phys-peek --go-ahead`:

| State | `0x037b12b4` (8 B) | `0x037b1d60` (4 B) | `0x037b1e44` (12 B: `S3` + `ADnum`) |
| :--- | :--- | :--- | :--- |
| `Force HCG + 1H2H + Nat 75%` | `8ff1 0123 84f81834` | `0123 d4f8` | `f0b1 0122 002362f3 c303 0222` |
| `Force LCG + 1H1H + Soft 50%` | `8ff1 0023 84f81834` | `0023 d4f8` | `f0b1 0022 002362f3 c303 0122` |
| `OFF` (Stock Restored) | `8ff1 b378 84f81834` | `b379 d4f8` | `f0b1 b279 002362f3 c303 b27a` |

### Live `/tmp_bt/mods/stills_iq.log` (`810/810 B`)

```text
siq_on  w2=00006abc ev=00000005 dg=00000000 ad=00007ab2 sd=00000000 err=00000000
siq_cfg w2=00004a04 ev=0000000a dg=00000001 ad=00007ab2 sd=00000000 err=00000000
siq_cfg w2=00018e9e ev=fffffff1 dg=00000001 ad=00002202 sd=00000000 err=00000000
siq_cfg w2=0001a13d ev=fffffff1 dg=00000001 ad=00002202 sd=00000000 err=00000000
siq_cfg w2=000193d4 ev=fffffff1 dg=00000002 ad=00002202 sd=00000000 err=00000000
siq_cfg w2=000054f1 ev=0000000a dg=00000002 ad=00002201 sd=00000000 err=00000000
siq_cfg w2=00005546 ev=0000000a dg=00000002 ad=00002201 sd=00000000 err=00000000
siq_cfg w2=00004ad8 ev=00000005 dg=00000002 ad=00002201 sd=00000000 err=00000000
siq_cfg w2=00004757 ev=00000005 dg=00000002 ad=00002201 sd=00000000 err=00000000
siq_off w2=00004757 ev=00000005 dg=00000000 ad=00007ab2 sd=00000000 err=00000000
```

- Health: `pid=162`, monotonic `uptime_ms=17057970`, `plu0_errs=0`, `cmd_drops=0`, `mem_avail_kb=29144`, `mod_count=26`, zero crashes. Camera left clean in PC Remote (`054C:0D2B`, `StillsIQ OFF`, stock bytes restored).

## 3. Open Physical Proofs (Blocked on PC Remote Shutter Latch)

During this session `0xD2C1`/`0xD2C2` stayed `current=2` and `0xFFFFC001` returned `0x2009` even after explicit `<H`/`<B` `1` (release) writes. After a camera power-cycle, run:
1. Clipped-highlight ARW2 sweep to replace the uncalibrated `SIQ_CEIL_00_EV = 65535` constant and `16384`/`32768` hysteresis thresholds.
2. Silent-shutter `.ARW` `raw % 4` LSB/shadow-noise A/B confirming `ADnum = 2` (`14-bit 1H2H`) vs `1` (`12-bit 1H1H`) on `IMX410` (prune any unverified `Readout` option).
3. Paired SOOC JPEG `lap_var`/overshoot/`flat_y_std` A/B (`Stock` vs `Natural 75%` vs `Soft 50%`).
