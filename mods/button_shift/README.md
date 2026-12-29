# `ButtonShift.mod` (`SMOD v2 + 7-Row SMNU`, pure `BUS1` v3)

Author / contributor: `taylptrsn`

Pure `BUS1` v3 opt-in button/dial remapper for Sony `ILCE-7C` FW 2.03 (`SMOD v2`, `ALIGN(8)`, 7-row `SMNU`, zero firmware hooks, zero `/dev/mem`, zero full-frame backbuffer).

> **Verification status:** `ILCE-7C` FW 2.03 **offline / Unicorn-verified only** (`7/7` tests pass; physical camera test pending; untested on `ILCE-6400` and other bodies).
> Artifact: `ButtonShift.mod` (`6,980 B`, `code_bytes=5944`, `bss=1024`, `0` hooks, `7` SMNU rows, SHA-256 `67062837ea4aacef960b06b1f35045b37f4aaac771928887d4a833619407716f`).

## Features

- **Top REC Still (`cfg[0]`, default `Stock REC`):** `Stock REC` | `Pure Shift` | `Shift+TapREC` | `Latch MyDial` | `Tap FilmSim`. `Pure Shift` swallows the `Top REC` press while held and releases cleanly; `Shift+TapREC` (inside `250 ms`) switches it to a short tap; `Latch MyDial` toggles the My Dial latch; `Tap FilmSim` forwards a short tap to `FilmSimulations` (`UI01`) when available. No `Rec` action is fabricated.
- **Trash/C LV (`cfg[1]`, default `Stock`):** `Stock` | `Hold C (350ms)` | `Tap C LV`. Holding `Trash/C` (`0x150100E2`) for `350 ms` enables My Dial; `Tap C LV` toggles it on press/release. When `QuickDrawer` has claimed `Glove Hold C` (`modal_owner` / `qd_hold_c` handshake), `ButtonShift` yields so a single press never double-fires.
- **My Dial (`cfg[2]`, default `ISO`, `cfg[3]` default `3s`):** functional selector `ISO | Aperture | Shutter | Kelvin WB`; hold/timeout selector `3s | 5s | 10s | Latch | 5s+Beep`. While armed, dial/wheel/arrow steps update local step telemetry only (no unverified camera setter is guessed). The amber `Z3` shelf pill `(176,396,200,22)` LCD / `(282,428,120,24)` EVF shows `MY <FUNC> <step>` with a 2 px amber top accent (drawn after the border) and a shrinking 5 s bar.
- **EV Dial M-Fix (`cfg[4]`, default `Stock`):** `Stock | ISO | Aperture | Shutter | Kelvin WB`. When enabled, intercepts `0x15060030` (EV dial) at ev prio `-40`, arms `viewUnified2.so +0x54aeb4` (`getInputEventStatus`) **only inside `ui_drain` on `ui_tid`** via `ui_drain_register`, caches the knob position, and applies the 4-path Soft-Hold (`cfg[5] = 0`) or Warn Only (`cfg[5] = 1`) exposure-bomb guard: paths `1` Mode Dial, `2` M-Fixed/config, `3` MR exit/menu, `4` `sref`/wake. Returns the event to stock when not explicitly remapped.
- **EV Bomb Guard (`cfg[5]`, default `Soft-Hold 0`):** `Soft-Hold 0` | `Warn Only`. Soft-Hold zeroes the pending knob offset at the guarded boundary; Warn Only logs the detection without mutating state.
- **Wheel Lock (`cfg[6]`, default `Off`):** `Off | Rear Wheel | Wheel+L/R` at low ev prio `+40` (bag-bump protection); logs `lock_hits` and never swallows non-wheel events.
- **Beep fail-closed:** `5s+Beep` logs `bs_beep_skip` and never calls the unproven `AppWidgetBase::beepPlay` (`libObj.so +0x14cd1e`, no verified A7C beep ID).
- **Lifecycle:** `bs_on` discovers `BUS1`/`UI01` via the `libtestcmd.so` shim slot, maps existing `/proc/self/maps` `/dev/stream` VMAs, subscribes to EV (`-40`), low-prio EV (`+40`), render (`MLV2_RENDER_BEFORE`, `-20`), and `ui_drain`; `bs_off` unsubscribes all handles and clears state. `POWER_OFF` is never swallowed.
- **Log:** `/tmp_bt/mods/button_shift.log`, capped at `8 KiB` (truncate on overflow).

## SMNU Rows (7 / 8)

| Row | Label | Options | Default |
| :---: | :--- | :--- | :---: |
| 0 | `Top REC Still` | `Stock REC \| Pure Shift \| Shift+TapREC \| Latch MyDial \| Tap FilmSim` | `Stock REC` (`0`) |
| 1 | `Trash/C LV` | `Stock \| Hold C (350ms) \| Tap C LV` | `Stock` (`0`) |
| 2 | `My Dial Func` | `ISO \| Aperture \| Shutter \| Kelvin WB` | `ISO` (`0`) |
| 3 | `My Dial Hold` | `3s \| 5s \| 10s \| Latch \| 5s+Beep` | `3s` (`0`) |
| 4 | `EV Dial M-Fix` | `Stock \| ISO \| Aperture \| Shutter \| Kelvin WB` | `Stock` (`0`) |
| 5 | `EV Bomb Guard` | `Soft-Hold 0 \| Warn Only` | `Soft-Hold 0` (`0`) |
| 6 | `Wheel Lock` | `Off \| Rear Wheel \| Wheel+L/R` | `Off` (`0`) |

`cfg[7]` is unused and sanitized on `bs_cfg`. Invalid config values fall back to index `0`.

## Build & Verify

```bash
bash mods/button_shift/build_macos.sh /tmp/button-shift-build
/Users/taylptrsn/bionz-x-research/venv/bin/python mods/button_shift/test_button_shift_unicorn.py
```

Build requires LLVM 22 (`clang`, `ld.lld`, `llvm-readelf`, `llvm-objdump`) and emits no `R_ARM_ABS32`/GOT relocations. The Unicorn suite covers the SMOD/ALIGN(8)/SMNU contract, Top REC 5-way behavior, Trash/C hold/tap and QuickDrawer precedence, My Dial latch/HUD geometry, `ui_drain`-marshaled `+0x54aeb4` dual-base ownership, 4-path EV bomb Soft-Hold/Warn, Wheel Lock, and event pass-through guarantees.

## Known Boundaries / Follow-ups

- Physical A7C hardware verification is pending a supervised session and a `BUS1` v3 `core.bin`.
- `My Dial` and `EV Dial M-Fix` record local step telemetry only; applying the actual ISO/aperture/shutter/Kelvin change needs a verified camera setter (not guessed).
- `viewUnified2.so +0x54aeb4` return semantics are assumed to be a signed offset and are only exercised against Unicorn stubs; live validation is part of the pending supervised test.
- `AppWidgetBase::beepPlay` is skipped fail-closed until a verified beep ID exists.
- `Tap FilmSim` forwards through `UI01` when present and fails closed otherwise.
