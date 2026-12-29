# E2600053 — `StillsIQ.mod` v3.6 `BUS1` Gating, Untested Menu Paths & Real 8-Frame Super-Res Burst (`ILCE-7C` FW 2.03)

- **Author / contributor:** `taylptrsn`
- **Target:** Sony `ILCE-7C` FW `2.03` only (untested on `ILCE-6400` / other bodies)
- **Date:** `2026-12-29`
- **Status:** `verified-physical`
- **Artifact:** `mods/stills_iq/StillsIQ.mod` (`8,336 B`, `code_bytes=7,560`, `bss=128`, `submenu_items=5`, `flags=0xa0` `SMNU|EXC1`, `excl_group=2`, no `RLC1`, `ALIGN(8)`, `AUTO_ON=0`, SHA-256 `3aa2cdf072c64e3ca2f8433208a084948def7abea98ff966da1017fbb2b0199c`)

## 1. Task 3 — Real-World 8-Frame Silent `.ARW` Super-Res Burst (`Look Lab`)

Captured 8 consecutive Silent `.ARW` frames (`PA 0x044b641c == 1`, `DSC04557..DSC04564.ARW`, `24.9 MB` each, `ISO 6400`, `1/320 s`, `30 s` total in one `PtpLinkSession`) into `artifacts/tests/superres-real-burst/` and ran `apps/isp-studio/target/release/bionz-cli fuse`:

| Run | Output Shape | Size | `flat_snr_db` | `flat_std_med` | `shadow_std_med` | `clip_hi_pct` | Key Stats |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| `--mode static` (`n=1`) | `6000×4000` | — | `8.22 dB` | `0.001726` | `0.003971` | `0.0%` | Baseline single frame |
| `--mode burst` (`n=8`) | `6000×4000` | — | **`16.70 dB` (+8.48 dB)** | `0.000803` (2.15×) | `0.001789` (2.22×) | `0.0%` | `rejected=8.47%`, `PSR=7.76–10.59`, shifts `[1,0]` on frames 4 & 7 |
| `--mode superres --scale 1` | `6000×4000` | `144,000,140 B` (`sr1x.tif`) | — | — | — | — | `fallback=0.45%`, `rejected=13.42%`, global shift `[+0.542,-1.077]` px (`PSR=6.13`), LK `0.85–2.63 px`, `min=0 max=11133 mean=2745.4` |
| `--mode superres --scale 2` | `12000×8000` | `576,000,140 B` (`sr2x.tif`) | — | — | — | — | `fallback=23.59%` (expected on stationary desk with minimal sub-pixel tremor), `rejected=13.42%`, `min=0 max=11483 mean=3286.1` |

Both exported TIFFs are valid uncompressed 16-bit linear RGB (`magic=b'II'`, `spp=3`).

## 2. Task 4 — `StillsIQ.mod` v3.6 `BUS1` Live-View / Menu / Playback / `S1` Half-Press Gating

Added optional `BUS1` integration to `mods/stills_iq/stills_iq.c` (preserving all existing BSS offsets `+0x00..+0x6c`, growing `--bss` from `112` to `128`):
- Discovers `ShimState` (`tc + 0x2800`) and `MlBusApi` via `/proc/self/maps` (`/libtestcmd.so`); verifies `MLV2_SHIM_MAGIC` / `MLV2_BUS_API_MAGIC`.
- Primes `query_live_view()` on Sony's UI thread inside `siq_on()`, and passively subscribes `siq_ev_cb()` (`priority = -120`, always returns `MLV2_EVT_PASS`) for `S1` half-press (`0x15010022`/`0x15010232`/`0x15010292`) and release (`0x15010021`/`0x15010231`/`0x15010291`) plus `MLV2_KEY_POWER_OFF`.
- Outside Live View (`query_live_view() == 0` or `query_fn_menu() != 0`) or while `S1` is held: pauses `Auto-ETTR` steps, resets `ettr_ticks`/`ettr_dir`, and sets `ui_paused = 1`.
- Clears the top-right HUD pill cleanly whenever outside Live View; restores gracefully to ungated behavior if `BUS1` is absent.
- Unsubscribes cleanly in `siq_off()` and `siq_on()` rollback.

## 3. Task 2 — Unicorn & Live Physical `ILCE-7C` FW 2.03 Verification

- **Build:** `bash mods/stills_iq/build_v2_macos.sh` — clean (`-Wall -Wextra -Werror`, zero VFP, zero div/memcpy/memset, zero GOT/ABS32 relocs).
- **Unicorn:** `mods/stills_iq/test_mod_v2_unicorn.py` — **`23/23 PASS`** in `0.129 s` (adds `test_bus1_menu_playback_gating_pauses_ettr_and_clears_hud` and `test_bus1_s1_half_press_pauses_ettr`).
- **Live `ILCE-7C` FW 2.03 (`A` mode, `PLU0 idx = 14`, single `PtpLinkSession`):**
  - `BEFORE`: `pid=162`, `uptime_ms=7,837,960`, `plu0_errs=0`, `cmd_drops=0`, `imx=('b378','b379','b279')`, `eb=0`.
  - `ON (LV)`: `hud_diff=3,476`, `imx=('0123','0123','0122')` (HCG engaged), `eb=0`.
  - **Untested menu paths exercised:** `ETTR Margin -1.0 EV`, `Still Detail Soft 50%`, `Still Detail Subtle 87.5%`, `Still Detail Stock`, `DualGain Stock`, `Auto-ETTR On (0.5% Sp)` — all `OK mod_set`, all `/tmp_bt/mods/stills_iq.log` lines report `sd=00000000 err=00000000`.
  - `LV Auto-ETTR 0.5% Sp`: `eb=+2` (`ad=1..5`, `w2=0x8d65 -> 0x16519`, `2.54×` real OPD lift), `hud_diff=4,056`.
  - **Live `BUS1` Menu gating (`key menu`):** `MENU OPEN` held `eb1=3, eb2=3` frozen for `1.2 s`, **`hud_diff_vs_base=0`** (pill completely cleared), `hud_diff_vs_lv=4,056`; **`MENU CLOSED`** returned `hud_diff_vs_base=4,056` and resumed `Auto-ETTR` to `eb=+5`.
  - `Immediate Auto-ETTR Off`: `eb=0`.
  - `OFF`: `imx=('b378','b379','b279')` (byte-exact stock), `eb=0`, `hud_diff=0`, `pid=162`, `uptime_ms=7,854,130` (monotonic), `plu0_errs=0`, `cmd_drops=0`.
- **SD card:** Staged bit-exact to `/Volumes/Untitled/MODS/STILLSIQ.MOD` via touchless MSC round-trip.
