# E2600054 — `Astro.mod` v1.0: Star-Eater Gate, Thermal Log, Red Night HUD & Live `--excl-group 2` Handoff (`ILCE-7C` FW 2.03)

- **Author / contributor:** `taylptrsn`
- **Target:** Sony `ILCE-7C` FW `2.03` only (untested on `ILCE-6400` / other bodies)
- **Date:** `2026-12-29`
- **Status:** `verified-physical`
- **Artifact:** `mods/astro/Astro.mod` (`6,552 B`, `code_bytes=5,776`, `bss=96`, `submenu_items=5`, `flags=0xa0` `SMNU|EXC1`, `excl_group=2`, no `RLC1`, `ALIGN(8)`, `AUTO_ON=0`, SHA-256 `7a39b6a39c1d54342234254a8e7b3c4850df9894e2810ae2f926afa6356d364e`)

## 1. Phase-0 Hardware Contracts (`ILCE-7C` FW 2.03 `av-cam.bin`)

- **Star-Eater (`Stage_ExpRead.cpp` `LongExpDefectCorr` gate):** `PA 0x0390c9ea` (`0x0390c9e8..f8` live-verified `002b10d004db022b02dc2ef112f10ce0`).
  - Context: `00 2b` (`cmp r3, #0`) before, `04 db` (`blt ...`) after.
  - Stock: `10 d0` (`beq #0x6390ca0e`, calls `0x63e3ac1a` `r1=2` on long exposures).
  - Bypass: `10 e0` (`b #0x6390ca0e`, always calls clean short-exp `0x63e3acb6` `r1=1`).
- **Astro Gain (`IMX410 Mconv`) & Bulb 14-bit (`ADnum`):** Single 4 KiB `PA 0x037b1000` (`0x037b12b6`/`0x037b1d60`/`0x037b1e46` + `0x037b1e4e`).
- **Live Imager Temperature (`IMG:Env:Tnow=%d Tenv=%d`):** `PA 0x04651a40` (`Tnow`, `int16_t` `0.01 °C`) and `PA 0x04651a3e` (`Tenv`, `int16_t` `0.01 °C`).
- **9×11 AE OPD sky-fog ring:** `PA 0x0447cb38` + `0x04494e04`/`0x04495668`.
- **Night HUD:** `/dev/stream` `640×480` RGBA4444 (`0x22AB2000`/`0x22B48000`) with dark-red-only palette (`0x200F`/`0x900F`/`0xF00F`), optional `0x3005` transparent-pixel tint (`Dim Red Tint`), and optional `BUS1` `query_live_view()`/`query_fn_menu()` gating.

## 2. Verification

- **Build:** `bash mods/astro/build_v2_macos.sh` — clean (`-Wall -Wextra -Werror`, zero VFP, zero div/memcpy/memset, zero GOT/ABS32 relocs).
- **Unicorn:** `mods/astro/test_mod_v2_unicorn.py` — **`7/7 PASS`** (`0.107 s`): format/SHA-256/`excl_group=2`, default `ON` (`SE Bypass` + `Force HCG` + Red Pill + `Tnow=34C`/`Tenv=23C`) & byte-exact `OFF`, `Bulb 14-bit` + `Dim Red Tint` UI preservation, foreign-byte fail-closed & rollback, `clone` failure rollback + `OFF` lock timeout (`last_err=13`), 30 s thermal log cadence + `32 KiB` `O_TRUNC` cap, and `BUS1` Menu gating.
- **Live `ILCE-7C` FW 2.03 (`PLU0`, single `PtpLinkSession`):**
  - `BEFORE`: `pid=162`, `uptime_ms=128,210`, `plu0_errs=0`, `cmd_drops=0`, `sites={'se':'10d0','s1':'b378','s2':'b379','s3':'b279','ad':'b27a'}`, `temp=(3743, 3777)` (`37.43 °C` / `37.77 °C`).
  - **Live `--excl-group 2` handoff:** `StillsIQ ON` (`slot[15]`) set `s1/s2/s3=0123/0123/0122`; `Astro ON` (`slot[1]`) auto-disabled `StillsIQ` and set `se=10e0`, `s1/s2/s3=0123/0123/0122`, `hud_changed=4,056 px`, **`non_red_px=0`**.
  - `Bulb 14-bit = Force 1H2H`: `ad=0222`.
  - `Night HUD = Red Pill` (`4,056 px`, `non_red_px=0`) / `Off` / `BUS1 Menu gating`: `MENU OPEN` cleared Red Pill (`vs pill=4,056, 0`), `MENU CLOSED` restored Red Pill (`vs base=4,056, 0`).
  - `OFF`: byte-exact restore across all 5 sites (`se=10d0`, `s1=b378`, `s2=b379`, `s3=b279`, `ad=b27a`), `hud_changed=(0, 0)`, `pid=162`, monotonic `uptime_ms=154,890`, `plu0_errs=0`, `cmd_drops=0`.
  - `/tmp_bt/mods/astro.log`: all entries `tn=37C te=37C ... err=00000000`.
- **SD card:** Staged bit-exact (`7a39b6a39c1d54342234254a8e7b3c4850df9894e2810ae2f926afa6356d364e`) to `/Volumes/Untitled/MODS/ASTRO.MOD` and switched touchlessly to PC Remote (`054C:0D2B`).

## 3. Open Phase-1 Follow-Ups

- Paired `≥ 4 s` pinpoint-star / dark-frame `.ARW` A/B (`Stock` vs `Star-Eater Bypass`) to confirm isolated 1-px/2-px star survival on silicon.
- Mechanical/EFCS Bulb `> 30 s` Uncompressed RAW (`0x5004 = 16`) `mod 4` LSB A/B for `Bulb 14-bit` (`Force 1H2H` vs `Stock`).
