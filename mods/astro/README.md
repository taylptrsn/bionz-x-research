# Astro (`Astro.mod` / `ASTRO.MOD`)

Author / contributor: `taylptrsn`

> **Target:** Sony `ILCE-7C` FW 2.03 only (untested on `ILCE-6400` / other bodies).
> **Mutual Exclusion:** Shares `--excl-group 2` (`flags=0xa0`, `EXC1` trailer) with `StillsIQ.mod` so Mod Loader v2 auto-disables the active one cleanly before enabling the other.

Fail-closed `SMOD v2` (`SMNU`, no `RLC1`, `ALIGN(8)`, `AUTO_ON=0`) combining five camera-side astrophotography controls with atomic `state_lock`, persistent reused 2 Hz `SYS_clone` worker, `BUS1` Live-View / Menu gating, and clean byte-exact `OFF` restore.

## Submenu (`SMNU`, 5 Items, `--excl-group 2`)

| # | Item | Options | Hardware Contract (`ILCE-7C` FW 2.03) |
| :-: | :--- | :--- | :--- |
| **0** | `Star-Eater` | `Bypass` \| `Stock` | `PA 0x0390c9ea` (`av-cam.bin` `Stage_ExpRead.cpp` `LongExpDefectCorr` gate; ctx `00 2b` / `04 db`, stock `10 d0` `beq` → `0x63e3ac1a` `r1=2`, bypass `10 e0` `b` → clean short-exp `0x63e3acb6` `r1=1`). |
| **1** | `Astro Gain` | `Force HCG` \| `Stock` \| `Force LCG` | Single 4 KiB `/dev/mem` `mmap` of `PA 0x037b1000` (`0x037b12b6`, `0x037b1d60`, `0x037b1e46`; `E2600037`). |
| **2** | `Bulb 14-bit` | `Stock` \| `Force 1H2H` | Same `PA 0x037b1000` page: `0x037b1e4e` (`b2 7a` stock / `02 22` Force 1H2H). |
| **3** | `Night HUD` | `Red Pill` \| `Dim Red Tint` \| `Off` | Dark-red-only top-right badge `(472, 10, 156, 26)` (`0x200F`/`0x900F`/`0xF00F`) on `/dev/stream` `0x22AB2000`/`0x22B48000` showing `SE/HCG/LCG/STK` + live `Tnow` °C; `Dim Red Tint` adds subtle `0x3005` on transparent pixels only. Optional `BUS1` gating clears HUD in Menu/Playback. |
| **4** | `Thermal Log` | `On` \| `Off` | Live `IMG:Env` `Tnow` (`PA 0x04651a40`, `s16 0.01 °C`) & `Tenv` (`PA 0x04651a3e`) + `9×11` AE OPD `max_w2`; logs `ast_on`/`ast_cfg`/`ast_th` (every `30 s`)/`ast_off` to `/tmp_bt/mods/astro.log` (`32 KiB` cap). |

> **Phase-1 follow-up (open):** Paired `≥ 4 s` pinpoint-star / dark-frame `.ARW` A/B for `Star-Eater Bypass` and mechanical/EFCS Bulb `> 30 s` Uncompressed RAW `14-bit` LSB A/B for `Bulb 14-bit`.

## Artifact

- File: `mods/astro/Astro.mod` (`6,552 B`, `code_bytes=5,776`, `bss=96`, `flags=0xa0`, `excl_group=2`)
- SD filename: `ASTRO.MOD`
- SHA-256: `7a39b6a39c1d54342234254a8e7b3c4850df9894e2810ae2f926afa6356d364e`

## Build & Offline Verification

```bash
bash mods/astro/build_v2_macos.sh
./venv/bin/python -m unittest mods/astro/test_mod_v2_unicorn.py -v
```
