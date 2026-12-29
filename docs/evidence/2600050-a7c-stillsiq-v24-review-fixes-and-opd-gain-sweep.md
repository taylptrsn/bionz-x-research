# E2600050 — `StillsIQ.mod` v2.4 Review Fixes, Live `HCG`/`LCG` OPD Sweep, & SD Staging (`ILCE-7C` FW 2.03)

- **Date:** `2026-12-29`
- **Author / contributor:** `taylptrsn`
- **Target:** Sony `ILCE-7C` FW 2.03 only (untested on `ILCE-6400` / other bodies)
- **Status:** `verified-physical`
- **Artifact:** `mods/stills_iq/StillsIQ.mod` (`6,084 B`, `code_bytes=5,456`, `bss=80`, `submenu_items=4`, `flags=0x20` `SMNU`, no `RLC1`, `ALIGN(8)`, `AUTO_ON=0`, SHA-256 `c2312906459b5d039636cc7b555c0f6919bac88528498e576b1ed0104cae291b`)

## 1. Summary

Closed all code-review findings from v2.3 in **`mods/stills_iq/StillsIQ.mod` v2.4** (keeping `bss = 80` bytes by repurposing `hud_scan_ticks` as `cur_sd`):

1. **`cur_sd` short-circuit (`siq_sd_apply()` / `siq_sd_detach()`):** Skips unmounting, re-hashing, rewriting, and re-bind-mounting `/usr/sabin/dcv_psf_table_still.bin` when `cfg_detail == cur_sd` and `sd_mounted` matches, avoiding redundant tmpfs/mount churn when toggling `ETTR HUD`, `ETTR Margin`, or `DualGain`.
2. **Per-tick `/proc/self/maps` rescan:** Eliminated the `5 s` stale `/dev/stream` VMA window (`SIQ_HUD_RESCAN_TICKS`) by rescanning `/proc/self/maps` on every 5 Hz tick when the HUD is enabled (or needs clearing).
3. **`siq_start_worker()` re-enable guard:** Added `if (!st->enabled) return;` after the exit-wait loop and before `mmap2`/`clone` so a concurrent `siq_off()` never spawns a doomed worker.
4. **Strict `siq_on()` lock check:** Returns `-1` immediately if `siq_lock(st)` times out instead of mutating `enabled`/`osd_a`/`osd_b`/`IMX410` unlocked.
5. **Bounded `/tmp_bt/mods/stills_iq.log` (`32 KiB` cap):** Checks `SYS_LSEEK(SEEK_END)` before writing; reopens with `O_TRUNC` when `>= 32,768 B`.
6. **Documented conservative `siq_headroom_ev10()` rounding:** Floors positive headroom to `0.5 EV` and intentionally jumps to `<= -5` (`CLIP`) on `val_w2 > ceil_w2`.

## 2. Physical Proof A — Live `Stock` / `Force HCG` / `Force LCG` OPD Gain Sweep (`ISO 800`)

Measured live `w1_max`/`w2_max` across `1/250 s → 1/8 s` on `ILCE-7C` FW 2.03 (`M` mode, `ISO 800`, `PA 0x044B641C == 1`):

| Shutter | `Stock` `w2_max` | `Force HCG` `w2_max` | `Force LCG` `w2_max` | `HCG / LCG` |
| :---: | ---: | ---: | ---: | :---: |
| `1/250 s` | `2,683` | `15,862` | `2,683` | `5.91×` |
| `1/125 s` | `5,748` | `32,021` | `5,755` | `5.56×` |
| `1/60 s` | `11,963` | `64,833` | `11,921` | `5.44×` |
| `1/30 s` | `24,641` | `131,193` | `24,761` | `5.30×` |
| `1/15 s` | `49,790` | `262,929` | `49,783` | `5.28×` |
| `1/8 s` | `99,658` | `99,503` (AE/FW override) | `19,563` (AE/FW override) | `5.09×` |

At `ISO 800`, `Stock` matches `Force LCG` within `0.01–0.5%` across `1/250..1/15 s`, while `Force HCG` scales `5.28×–5.91×` higher in the same live OPD counter (fixed hardware ceiling `w1_max = 65,520`, `w2_max = 462,735`).

## 3. Verification & Touchless SD Staging

- **Unicorn:** `mods/stills_iq/test_mod_v2_unicorn.py` — **`8/8 PASS`** in `0.061 s` (adds `test_cur_sd_short_circuit_skips_remount` and `test_log_truncates_at_32k_and_on_respects_lock`).
- **Live `ILCE-7C` FW 2.03 (`idx=14`, `pid=162`, `plu0_errs=0`, `cmd_drops=0`):**
  - `02_on_sd75_hud`: **`4,056 px`** (`Still Detail = Natural 75%` + `ETTR HUD = On`)
  - `03_hud_off`: **`0 px`** (`cur_sd` short-circuit active, `sd=00000000 err=00000000`)
  - `04_hud_on`: **`4,056 px`**
  - `05_off`: **`0 px`**, byte-exact `IMX410` stock restore (`b3 78` / `b3 79` / `b2 79`), `uptime_ms=1,373,010`.
- **Touchless SD staging (`29 s`, zero reboot):** Switched `PC Remote → MSC (054C:0D29)`, wrote `/Volumes/Untitled/MODS/STILLSIQ.MOD` (`6,084 B`, `AUTO_ON=0`, `ALIGN(8)`, zero `._*` files, bit-exact readback SHA-256 `c2312906459b5d039636cc7b555c0f6919bac88528498e576b1ed0104cae291b`), ejected cleanly, and returned to `PC Remote (054C:0D2B)` (`pid=162`, `uptime_ms=1,411,190`, `mod_count=16`).
