# E2600057 — `EShutterSpeed.mod` Wave 2: `/1.001` `180 Auto`, Bokeh Guard, `capture_owner` & 8-Row SMNU (`ILCE-7C` FW 2.03)

- **Author / contributor:** `taylptrsn`
- **Target:** Sony `ILCE-7C` FW `2.03` only (`a7c_203`, `ORIL` `0x64588400`, size `0x000CA5C4`)
- **Date:** `2026-12-29`
- **Status:** `verified-offline` (Wave 2 additions; prior baseline `E2600001` remains `verified-physical`)
- **Artifact:** `mods/ilce_7c_203/EShutterSpeed.mod` (`19,764 B`, `code_bytes=18,592`, `bss=256`, `8` SMNU rows, `flags=0x20`, `0` hooks, `ALIGN(8)`, `AUTO_ON=0`, SHA-256 `8118c0c1d41c76a0474c879913582072676e1c8eb56be2de7beb26577d998356`)

## 1. Summary

Wave 2 `PR 2.4` extends `EShutterSpeed.mod` while preserving the physically verified v3 baseline (ceiling `1/8000`–`1/25600 s`, Hybrid M+E, Auto Scan `9×11` AE OPD ring, Dial Sync):

- **`180 Auto` (`cfg[1] = 2`, replaces the old separate `1/48` / `1/47.95` presets; `6/6` options):** worker-only `Bkup_Read` of movie FPS byte `0x01071459` (`viewUnified2.so +0x006AD9D0`; `LIBOBJ_BKUP_READ_OFF 0x00168141`) decoded to `/1.001`-aware half-frame periods: `23/24 -> 1/47.952 s`, `25 -> 1/50.000`, `29/30 -> 1/59.940`, `50 -> 1/100.000`, `59/60 -> 1/119.880`, `100 -> 1/200.000`, `119/120 -> 1/239.760`. **Assumption:** the BKID byte is treated as a literal nominal FPS code; unknown bytes or a failed `Bkup_Read` fail closed to stock (`var_us_q8 = 0`, `es_180_fail`). S&Q (`rec_view == 19`) auto-off is documented only (not implemented; avoid `180 Auto` in S&Q).
- **Bokeh Guard (`cfg[7]`, new 8th row):** worker reads Av via `DataService::read(0)` (`valid = u16[+0x0A] != 0`, `F x 100 = u16[+0x00]`, clamped `50..9000`, no `/dev/mem`). With `cfg[7]=1` (`<= f/2.0`) or `2` (`<= f/2.8`), blocks Auto Silent and reverts a hybrid-owned Silent when aperture is at/below threshold and shutter is faster than `1/1000 s` (`us_q8 < 256000` or `ss_num == 1 && ss_den > 1000`). Invalid/unreadable Av fails closed (blocks Auto Silent, reverts hybrid Silent). Never writes a camera setting.
- **`capture_owner` gating:** on `BUS1` v3 (`version >= 3`), `capture_get_owner() != 0` freezes `180 Auto` re-lock, hold timers, dial sync, hybrid Auto Silent stepping, and Auto Scan triggers so an active capture (`FocusBracket`/`CaptureTools`) owns shutter state.
- **Auto Scan + Bokeh Guard row remap (8/8 rows):** `cfg[6]` `Auto Scan` = `Off | Ready 1 Oct | Ready +-10% | Run 1 Oct | Run +-10%` (`0` disables Hold `UP` and worker scan requests; `1/3` full 1-octave, `2/4` fast `±10%`; `3/4` one-shot `Run` edge-triggered from menu); `cfg[7]` repurposed for `Bokeh Guard` (`Off | <=f/2.0 | <=f/2.8`, default `Off`).
- **Build hardening:** `build_wsl.sh` builds with clang + `ld.lld`, `-mllvm -arm-load-store-opt=false` (no `ldrd`/`strd`), rejects VFP/NEON instructions and runtime helpers.
- **Baseline invariants retained:** zero `BK4` RAM mutation, electronic/Silent/Movie gate only, pure canonical `us_q8` state, fail-closed preflight and RTOS I-cache-safe `es_off()`, 8 KiB log cap, `POWER_OFF` restore.

### SMNU (`8 / 8`)

| Row | Label | Options | Default |
| :---: | :--- | :--- | :---: |
| 0 | `Max E-Shutter` | `1/8000 s \| 1/16000 s \| 1/25000 s \| Stock (1/4000)` | `1/8000 s` (`0`) |
| 1 | `Var. Shutter` | `Off \| Live Tune \| 180 Auto \| 1/50 (50Hz) \| 1/100 (50Hz) \| 1/120 (60Hz)` | `Off` (`0`) |
| 2 | `Auto Silent` | `On \| Off (Warn)` | `On` (`0`) |
| 3 | `Fine Step` | `0.1 Fine \| 0.5 Medium \| Exact 1H` | `0.1 Fine` (`0`) |
| 4 | `Live HUD/Key` | `Menu+Dpad \| Menu Only \| HUD Off` | `Menu+Dpad` (`0`) |
| 5 | `Dial Sync` | `On (Harmonic) \| Off` | `On` (`0`) |
| 6 | `Auto Scan` | `Off \| Ready 1 Oct \| Ready +-10% \| Run 1 Oct \| Run +-10%` | `Off` (`0`) |
| 7 | `Bokeh Guard` | `Off \| <=f/2.0 \| <=f/2.8` | `Off` (`0`) |

## 2. Build & Offline Verification

- **Build:** `bash mods/eshutter_speed/build_wsl.sh artifacts/build-eshutter --install` (clang/lld, zero VFP/NEON, no `ldrd`/`strd`, PIE relocations verified, `ALIGN(8)` `SMOD v2` + 8-row `SMNU`).
- **Unicorn:** `tests/test_eshutter_speed_unicorn.py` — **`9/9 PASS`** in `209.9 s` (executes real patched `ILCE-7C` 2.03 `av-cam.bin` code; includes `test_part_i_wave2_180_auto_bokeh_guard_and_capture_owner` covering all `180 Auto` FPS codes and fail-closed unknown byte, Bokeh Guard thresholds and unreadable-Av fail-closed, `capture_owner` freeze, Auto Scan row edge triggers, and `capture_owner`/S&Q gating).
- **Docs:** `mods/eshutter_speed/README.md` updated with Wave 2 status label, 8-row SMNU table, `180 Auto`/Bokeh Guard/`capture_owner` contracts, clang build command, and artifact hash.

## 3. Boundaries / Follow-ups

- Physical `ILCE-7C` FW 2.03 verification of Wave 2 (`180 Auto` FPS readback live, Bokeh Guard `Av` values, `capture_owner`) is pending a supervised session; baseline `E2600001` physical receipts remain unchanged.
- `0x01071459` byte -> nominal FPS literal assumption fails closed on unknown codes.
- S&Q `rec_view == 19` auto-off is not implemented; document-only caveat.
- `DataService::read(0)` Av layout (`u16[+0x00]`, `valid u16[+0x0A]`) is inferred and fails closed on invalid/unreadable values.
- Evidence label: **`ILCE-7C` FW 2.03 offline / Unicorn-verified only** for Wave 2 additions.
