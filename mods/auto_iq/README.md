# Auto IQ (`AutoIQ.mod`)

Author / contributor: `taylptrsn`

> **Target:** Sony `ILCE-7C` FW 2.03 only (untested on `ILCE-6400` / other bodies).

Fail-closed `SMOD v2` (`SMNU`, no `RLC1`, `ALIGN(8)`, `AUTO_ON=0`) mod combining two stills IQ automation features in one lightweight module:

1. **Linear `9×11` AE OPD `ETTR` Headroom Metering (`E2600040`):**
   - Reads the active slot index at `PA 0x0447cb38` (page `0x0447c000`, flips `0 <-> 1` per VD) and the double-buffered `0x864`-byte OPD tables at `PA 0x04494e04` / `0x04495668` (8 KiB map `0x04494000..0x04495fff`).
   - Scans all 99 cells (row stride `0x84`, 11 cells × `12 B`, linear `uint32_t w2` sum at `+8`) to find `max_w2` and second-highest `sec_w2`, then computes division-free signed `EV × 10` headroom relative to the selected target ceiling (`-0.5 EV`, `-1.0 EV`, or `0.0 EV`).
2. **Smart OPD-Gated `DualGain` (`IMX410` `Mconv`, `E2600037`):**
   - Switches the three verified 2-byte Thumb-2 sites in `av-cam.bin` (single 4 KiB physical page `0x037b1000`, `PA = VA - 0x60000000`) with hysteresis:
     - `max_w2 < 16384` (≥2.0 EV headroom) → `Force HCG`
     - `max_w2 > 32768` (<1.0 EV headroom) → `Force LCG`
     - Restores exact stock halfwords (`b3 78` / `b3 79` / `b2 79`) on `Stock` or `OFF`.

## Submenu (`SMNU`, 2 Items)

- `DualGain`: `Auto (OPD)` | `Stock` | `Force HCG` | `Force LCG`
- `ETTR Margin`: `-0.5 EV` | `-1.0 EV` | `0.0 EV`

Diagnostics log (written on `ON`, config change, and `OFF` only): `/tmp_bt/mods/auto_iq.log`.

## Artifact

- File: `mods/auto_iq/AutoIQ.mod` (`1,740 B`, `code_bytes=1,384`, `bss=32`, `flags=0x20`)
- SHA-256: `225701fb13ae2f4bf33f349546d096338ada33e6dcedc670f832a00e4ba42587`

## Build & Offline Verification

```bash
bash mods/auto_iq/build_v2_macos.sh
./venv/bin/python -m unittest mods/auto_iq/test_mod_v2_unicorn.py -v
```
