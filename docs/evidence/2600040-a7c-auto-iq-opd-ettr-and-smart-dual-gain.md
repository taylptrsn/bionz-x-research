# E2600040 — `AutoIQ.mod`: Linear `9×11` AE OPD `ETTR` Headroom & Smart OPD-Gated `DualGain` (`ILCE-7C` FW 2.03)

- **Date:** `2026-12-28`
- **Author / contributor:** `taylptrsn`
- **Target:** Sony `ILCE-7C` FW 2.03 only (untested on `ILCE-6400` / other bodies)
- **Status:** `verified-physical`

## 1. Summary

Implemented, Unicorn-tested, and physically verified **`mods/auto_iq/AutoIQ.mod`** — a single fail-closed `SMOD v2` (`SMNU`, no `RLC1`, `ALIGN(8)`, `AUTO_ON=0`) mod combining two stills IQ automation features:

1. **Linear `9×11` AE OPD `ETTR` Headroom Metering (#4):**
   - Reads the active slot index at `PA 0x0447cb38` (page `0x0447c000`, flips `0 <-> 1` per VD) and the double-buffered `0x864`-byte OPD tables at `PA 0x04494e04` / `0x04495668` (8 KiB map `0x04494000..0x04495fff`).
   - Scans all 99 cells (row stride `0x84`, 11 cells × `12 B`, linear `uint32_t w2` sum at `+8`) to find `max_w2` / `sec_w2` and computes division-free signed `EV × 10` headroom against the selected target ceiling (`-0.5 EV = 46341`, `-1.0 EV = 32768`, `0.0 EV = 65535`).
2. **Smart OPD-Gated `DualGain` (#5):**
   - Switches the three verified 2-byte Thumb-2 `IMX410` `Mconv` sites in `av-cam.bin` (single 4 KiB physical page `0x037b1000`, `E2600037`) with hysteresis:
     - `max_w2 < 16384` (≥2.0 EV headroom) → `Force HCG`
     - `max_w2 > 32768` (<1.0 EV headroom) → `Force LCG`
     - Exact stock halfwords (`b3 78` / `b3 79` / `b2 79`) restored on `Stock` or `OFF`.

## 2. Artifact & Offline Verification

- **File:** `mods/auto_iq/AutoIQ.mod` (`1,740 B`, `code_bytes=1,384`, `bss=32`, `flags=0x20`, `submenu_items=2`)
- **SHA-256:** `225701fb13ae2f4bf33f349546d096338ada33e6dcedc670f832a00e4ba42587`
- **Build:** `bash mods/auto_iq/build_v2_macos.sh` (exit `0`)
- **Unicorn:** `./venv/bin/python -m unittest mods/auto_iq/test_mod_v2_unicorn.py -v` (`3/3 PASS` in `0.010 s`: `test_format_and_readme_sha256`, `test_ettr_headroom_recorded`, `test_smart_auto_switches_hcg_lcg_and_restores`)

## 3. Physical `ILCE-7C` FW 2.03 Verification (`PLU0`)

Hot-pushed over `PLU0`: `1053614467 OK reload_queued (loaded:Auto IQ (OPD))` (`idx=1`, `inv=false`, `stale=false`, `mod_count=23`).

### Byte-exact `phys-peek` receipts (`--go-ahead`)

| State | `0x037b12b4` (8 B) | `0x037b1d60` (4 B) | `0x037b1e44` (4 B) |
| :--- | :--- | :--- | :--- |
| `OFF_BEFORE` (Stock) | `8ff1 b378 84f81834` | `b379 d4f8` | `f0b1 b279` |
| `ON + Force HCG` (`mod-set 1 0 2`) | `8ff1 0123 84f81834` | `0123 d4f8` | `f0b1 0122` |
| `ON + Force LCG` (`mod-set 1 0 3`) | `8ff1 0023 84f81834` | `0023 d4f8` | `f0b1 0022` |
| `OFF_AFTER` (Restored) | `8ff1 b378 84f81834` | `b379 d4f8` | `f0b1 b279` |

### Live `/tmp_bt/mods/auto_iq.log` receipt (`780/780 B`)

```text
aiq_on  max=000076cb ev10=00000005 dg=00000000 err=00000000
aiq_cfg max=000074b2 ev10=00000005 dg=00000001 err=00000000
aiq_cfg max=00026aef ev10=ffffffec dg=00000002 err=00000000
aiq_cfg max=000071fe ev10=00000005 dg=00000002 err=00000000
aiq_cfg max=0000718d ev10=00000000 dg=00000002 err=00000000
aiq_cfg max=00006b82 ev10=0000000a dg=00000002 err=00000000
aiq_cfg max=00006f66 ev10=00000005 dg=00000002 err=00000000
aiq_off max=00006f66 ev10=00000005 dg=00000000 err=00000000
aiq_on  max=0000713f ev10=00000005 dg=00000000 err=00000000
aiq_cfg max=0000709d ev10=00000005 dg=00000001 err=00000000
aiq_cfg max=00025a76 ev10=ffffffec dg=00000002 err=00000000
aiq_cfg max=000071a9 ev10=00000005 dg=00000002 err=00000000
aiq_off max=000071a9 ev10=00000005 dg=00000000 err=00000000
```

### Physical observations

- **Exact `ETTR` margin tracking:** At `max_w2 ≈ 27,522..29,182`, switching `ETTR Margin` updated `ev10` cleanly: `-0.5 EV` → `+5` (`+0.5 EV`), `-1.0 EV` → `0` (`0.0 EV`), `0.0 EV` → `+10` (`+1.0 EV`).
- **Hysteresis deadband verified:** Returning from `Force LCG` to `Auto (OPD)` at `max_w2 = 0x71fe` (`29,182`) and `0x71a9` (`29,097`) — inside `[16384, 32768]` — kept `dg=2` (`LCG`) without chattering.
- **Reproducible `Force LCG` OPD spike:** On both runs, engaging `Force LCG` caused `max_w2` to jump from `~29k` (`0x74b2` / `0x709d`) to `~154–158k` (`0x26aef` / `0x25a76`, `ev10 = 0xffffffec = -2.0 EV`), settling back to `~29k` on the following command.
- **Health & cleanup:** `err=00000000` on all 13 transitions; `pid=162`, monotonic `uptime_ms 14359600 -> 14372040 -> 14402640`, `plu0_errs=0`, `cmd_drops=0`, `threads=198`, `mem_avail_kb=29272`, zero crashes. Camera left in PC Remote (`054C:0D2B`) with `Auto IQ (OPD)` `OFF` and stock `Mconv` bytes restored.
