# E2600020 — Physical `ILCE-7C` FW 2.03 Verification: `IsoMinSS.mod`, `DcvSoft.mod` Universal Fix, `SilentShutterUnlock`, `FilmPost` `Follow FilmSim`, and `CineHUD.mod` Offline

- **Date:** 2026-12-27
- **Author:** [taylptrsn](https://github.com/taylptrsn)
- **Area:** `mods`
- **Status:** `verified-physical`
- **Platform Scope:** **`ILCE-7C` FW 2.03 only** (untested on `ILCE-6400` / other bodies)
- **Base Commit:** `8ebf7fbeb` (`origin/main`)
- **Receipts:**
  - `artifacts/tests/a7c-batch-123/mods_batch_receipt.json` (`pid=162`, `boot_id=9cb9045e-4148-4d77-ac88-6e251f566778`, `uptime_ms=1759220 -> 1777450`, `threads=198 -> 199`, zero crashes)
  - `artifacts/tests/a7c-batch-123/dcv_soft_live_receipt.json` (`pid=162`, `uptime_ms=1935260 -> 1937790`, `threads=198 -> 199`, zero crashes)

## 1. Summary

Automated touchless single-session PC Remote (`054C:0D2B`) verification on physical Sony `ILCE-7C` FW 2.03 covering:

1. **`IsoMinSS.mod` (`1,564 B`) — PASS (`verified-physical`, `ILCE-7C` FW 2.03 only).** Verified AE (`0x044B393C`) and `LiroSeq` (`0x044B6450`) shutter-floor writes across `1/250 s`, `1/8000 s`, and `1/25600 s`, plus exact `OFF` restore to `mode=1, denom=60`.
2. **`DcvSoft.mod` (`2,560 B`, `code_sz=2,400`, `ALIGN(8)`, SHA-256 `162b60de...`) — FIXED & PASS (`verified-physical`, `ILCE-7C` FW 2.03 only).** Initial live test safely failed closed (`DCV_ON g=1/2 mov=x 4k=x bay=x`) because `mods/dcv_soft/dcv_soft.c` hardcoded only APS-C (`ILCE-6400`) FNV-1a constants. Added the verified Full-Frame (`ILCE-7C` FW 2.03 / `ILCE-7M3` 4.04) FNV-1a set from `mods/cine422/cine422.c`; rebuilt universal `DcvSoft.mod`, hot-pushed over `PLU0`, and verified all 3 `/usr/sabin/dcv_psf_table_movie*.bin` bind-mounts on `ON` and clean detach on `OFF`.
3. **`SilentShutterUnlock` (`idx=14`) — PASS (`verified-physical`, `ILCE-7C` FW 2.03 only).** Clean enable/restore (`inh=0x00000155 -> 0x00000000`, `gate=w`) with zero idle PTP property descriptor regressions (`prop_diffs={}`).
4. **`FilmPost.mod` `Follow FilmSim` & PC Remote `0x5004` — Observation.** `/tmp_bt/mods/film_recipe.state` (`92 B`) held the default no-op record (`hal=4, grain=4`), so `FP_FOLLOW_DELTA` returned cleanly with no-op (`elapsed_s=6.8`). `0x5004` (`CompressionSetting`, `values=[16, 20, 19, 18, 4, 3, 2]`) rejected `0x9207 +1` with `rc=0x2019` and remained `19` (`RAW+JPEG`).
5. **`CineHUD.mod` (`4,716 B`) — `verified-offline` (`5/5` Unicorn PASS).** `mods/cine_hud/test_cine_hud_unicorn.py` passed `5/5` (`0.343 s`). Physical live verification is deferred because the currently booted SD `core.bin` is `BUS1 v2` while `CineHUD.mod` requires `BUS1 v3` (`CTX_VERSION 8`).

## 2. Detailed Results

### 2.1 `IsoMinSS.mod` (`idx=6`)

| Step | AE `0x044B393C` | `LiroSeq` `0x044B6450` | Decoded |
| --- | --- | --- | --- |
| Baseline (`OFF`) | `01000000 3c000000` | `01000000 3c000000` | `mode=1, denom=60` |
| Floor 0 (`1/250 s`) | `00000000 fa000000` | `00000000 fa000000` | `mode=0, denom=250` |
| Floor 3 (`1/8000 s`) | `00000000 401f0000` | `00000000 401f0000` | `mode=0, denom=8000` |
| Floor 5 (`1/25600 s`) | `00000000 00640000` | `00000000 00640000` | `mode=0, denom=25600` |
| Restored (`OFF`) | `01000000 3c000000` | `01000000 3c000000` | `mode=1, denom=60` |

Note: trailing byte `+8..+11` on the AE address (`01000018 -> 0100001d -> 0100aa1e`) is unrelated live AE state written by Sony firmware outside the mod's 8-byte `(mode, denom)` floor fields. Log (`/tmp_bt/mods/isominss.log`):

```text
on r=00000001 denom=000000fa m=00000000
on r=00000002 denom=000000fa m=00000000
off r=00000000 restored m=00000001
on r=00000001 denom=00001f40 m=00000000
off r=00000000 restored m=00000001
on r=00000001 denom=00006400 m=00000000
off r=00000000 restored m=00000001
```

### 2.2 `DcvSoft.mod` (`idx=2`) Universal Fix & Live Verification

- **Initial failure (fail-closed):** Original `mods/dcv_soft/DcvSoft.mod` (`899c276c...`) logged `DCV_ON  g=1/2 mov=x 4k=x bay=x` / `DCV_OFF g=1/2 mov=x 4k=x bay=x` with 0 mounts because `dcv_soft.c` only checked the APS-C (`ILCE-6400`) FNV-1a hashes (`0xc895f1e0 / 0xf7a5de6e / 0x3075f916`).
- **Fix (`mods/dcv_soft/dcv_soft.c`, SHA-256 `c03f2bfb...`):** Kept `struct dcv_bss_state` and `targets.json` unchanged; added `stock_fnv_ff()` (`0x05db01e5 / 0x60f4c3ea / 0x4c57e1cf`) and `corr_fnv_ff()` (`0x156f910c / 0x5d72d40e / 0x37046986`) gated on `DCV_UNIVERSAL || (GAIN_NUM == 1 && GAIN_DEN == 2)`, plus `is_stock_fnv()`, `is_corr_fnv()`, and `corr_for_stock()` helpers in `on_one()` / `off_one()`.
- **Rebuild & offline check:** `python -m tools.build_mod dcv_soft --target universal --install` -> `2,560 B`, `code_sz=2,400`, `ALIGN(8)` OK, `targets=6`, SHA-256 `162b60de8f56d962a868f5538b17a9cbd9162b33be00b0e3bcf862ece0d89353`. `tests.test_universal_mods_unicorn` `2/2 PASS`.
- **Live hot-push (`PLU0`):** `951208573 OK reload_queued (loaded:DCV Soft 50%)`.
- **Live `ON`/`OFF` (`dcv_soft_live_receipt.json`):**
  - Before `ON`: `mounts=0`, `pid=162`, `uptime_ms=1935260`, `threads=198`.
  - After `mod-on 2`: `951238017 OK mod_on`, `mounts=3`, log tail `DCV_ON  g=1/2 mov=m 4k=m bay=m`:
    - `none /usr/sabin/dcv_psf_table_movie.bin tmpfs rw,sync,dirsync,noatime,size=1024k 0 0`
    - `none /usr/sabin/dcv_psf_table_movie_4k.bin tmpfs rw,sync,dirsync,noatime,size=1024k 0 0`
    - `none /usr/sabin/dcv_psf_table_movie_bayer.bin tmpfs rw,sync,dirsync,noatime,size=1024k 0 0`
  - After `mod-off 2`: `951238023 OK mod_off`, `mounts=0`, log tail `DCV_OFF g=1/2 mov=u 4k=u bay=u`.
  - After `OFF`: `pid=162`, `uptime_ms=1937790`, `threads=199`.

### 2.3 `SilentShutterUnlock` (`idx=14`)

```text
silent_unlock on=1 bypass=0x00000000 total=0x00000000 inh=0x00000155 gate=w
silent_unlock on=0 bypass=0x00000000 total=0x00000000 inh=0x00000000 gate=w
```

Zero idle PTP property descriptor differences (`prop_diffs={}`).

## 3. Open Follow-Ups

- Upgrade SD `core.bin` to `BUS1 v3` (`CTX_VERSION 8`) before physically testing `CineHUD.mod` live on `ILCE-7C` FW 2.03.
- Paired `FilmPost.mod` `ON` vs `OFF` `6000×4000` JPEG pixel delta requires switching `CompressionSetting` (`0x5004`) from `RAW+JPEG` to `JPEG` via menu or physically (PC Remote rejects `0x9207` with `rc=0x2019`).
