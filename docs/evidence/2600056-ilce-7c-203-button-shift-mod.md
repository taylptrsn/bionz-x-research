# E2600056 — `ButtonShift.mod` (`SMOD v2 + 7-Row SMNU`) Offline / Unicorn Verification (`ILCE-7C` FW 2.03)

- **Author / contributor:** `taylptrsn`
- **Target:** Sony `ILCE-7C` FW `2.03` only (untested on `ILCE-6400` / other bodies)
- **Date:** `2026-12-29`
- **Status:** `verified-offline`
- **Artifact:** `mods/button_shift/ButtonShift.mod` and `mods/ilce_7c_203/ButtonShift.mod` (`6,980 B`, `code_bytes=5,944`, `bss=1024`, `0` hooks, `7` SMNU rows, `flags=0x120` `SMNU|BUS`, no `RLC1`, `ALIGN(8)`, `AUTO_ON=0`, SHA-256 `67062837ea4aacef960b06b1f35045b37f4aaac771928887d4a833619407716f`)

## 1. Summary

Added `ButtonShift.mod` (Wave 2 `PR 2.4`), a pure `BUS1` v3 opt-in button/dial remapper with zero firmware hooks, zero `/dev/mem`, and zero full-frame backbuffer; all rows default to stock-equivalent `0`:

- **Top REC Still (`cfg[0]`):** `Stock REC | Pure Shift | Shift+TapREC | Latch MyDial | Tap FilmSim`; `Pure Shift` swallows the held `Top REC` press and releases cleanly; `Shift+TapREC` (`250 ms`) becomes a short tap; `Latch MyDial` toggles the My Dial latch; `Tap FilmSim` forwards to `FilmSimulations` via `UI01` when present. No `Rec` action is fabricated.
- **Trash/C LV (`cfg[1]`):** `Stock | Hold C (350ms) | Tap C LV` on `0x150100E2`; yields when `QuickDrawer` has claimed `Glove Hold C` (`modal_owner` / `qd_hold_c` handshake) so a single press never double-fires.
- **My Dial (`cfg[2]` default `ISO`, `cfg[3]` default `3 s`):** functional selector `ISO | Aperture | Shutter | Kelvin WB`; hold/timeout `3s | 5s | 10s | Latch | 5s+Beep`. While armed, dial/wheel/arrow steps update local step telemetry only (no unverified camera setter guessed). Amber `Z3` shelf pill `(176,396,200,22)` LCD / `(282,428,120,24)` EVF shows `MY <FUNC> <step>`, 2 px amber top accent (drawn after border), shrinking 5 s bar.
- **EV Dial M-Fix (`cfg[4]` default `Stock`) + EV Bomb Guard (`cfg[5]` default `Soft-Hold 0`):** intercepts `0x15060030` at ev prio `-40`, arms `viewUnified2.so +0x54aeb4` (`getInputEventStatus`) **only inside `ui_drain` on `ui_tid`**, caches knob position, and applies Soft-Hold (`cfg[5]=0`, zeroes pending offset at guarded boundary) or Warn Only (`cfg[5]=1`, logs only) across 4 paths: `1` Mode Dial, `2` M-Fixed/config, `3` MR exit/menu, `4` `sref`/wake. Returns event to stock when not explicitly remapped.
- **Wheel Lock (`cfg[6]` default `Off`):** `Off | Rear Wheel | Wheel+L/R` at low ev prio `+40` (bag-bump protection); logs `lock_hits`, never swallows non-wheel events.
- **Beep fail-closed:** `5s+Beep` logs `bs_beep_skip` and never calls the unproven `AppWidgetBase::beepPlay` (`libObj.so +0x14cd1e`).
- **Lifecycle & log:** `bs_on` discovers `BUS1`/`UI01` via the `libtestcmd.so` shim, maps existing `/proc/self/maps` `/dev/stream` VMAs, subscribes EV `-40`, low-prio EV `+40`, render `MLV2_RENDER_BEFORE -20`, and `ui_drain`; `bs_off` unsubscribes all handles and clears state. `POWER_OFF` is never swallowed. `/tmp_bt/mods/button_shift.log` capped at `8 KiB`.

### SMNU (`7 / 8`)

| Row | Label | Options | Default |
| :---: | :--- | :--- | :---: |
| 0 | `Top REC Still` | `Stock REC \| Pure Shift \| Shift+TapREC \| Latch MyDial \| Tap FilmSim` | `Stock REC` (`0`) |
| 1 | `Trash/C LV` | `Stock \| Hold C (350ms) \| Tap C LV` | `Stock` (`0`) |
| 2 | `My Dial Func` | `ISO \| Aperture \| Shutter \| Kelvin WB` | `ISO` (`0`) |
| 3 | `My Dial Hold` | `3s \| 5s \| 10s \| Latch \| 5s+Beep` | `3s` (`0`) |
| 4 | `EV Dial M-Fix` | `Stock \| ISO \| Aperture \| Shutter \| Kelvin WB` | `Stock` (`0`) |
| 5 | `EV Bomb Guard` | `Soft-Hold 0 \| Warn Only` | `Soft-Hold 0` (`0`) |
| 6 | `Wheel Lock` | `Off \| Rear Wheel \| Wheel+L/R` | `Off` (`0`) |

`cfg[7]` is unused and sanitized on `bs_cfg`; invalid values fall back to `0`.

## 2. Build & Offline Verification

- **Build:** `bash mods/button_shift/build_macos.sh /tmp/button-shift-build` (LLVM 22, `-mno-unaligned-access`, zero VFP/NEON, zero `R_ARM_ABS32`/GOT relocations); deterministic rebuild matches both installed copies (README artifact line corrected from stale `7,020 B`/`ca012b29…` to the actual `6,980 B`/`67062837…`).
- **Unicorn:** `mods/button_shift/test_button_shift_unicorn.py` — **`7/7 PASS`** in `0.23 s` (SMOD/ALIGN(8)/SMNU contract; dual-base lifecycle/priorities; Hold C + QuickDrawer precedence; Tap C + My Dial HUD/timeout; Top REC 5-way; `ui_drain`-marshaled `+0x54aeb4` dual-base ownership and 4-path EV bomb Soft-Hold/Warn; Wheel Lock prio `+40` and `S1` dismiss).
- **Integrity:** `tests/test_mod_integrity_ci.py` (`9/9 PASS`) parses the artifact and validates `mods/freshness_manifest.json` hashes.

## 3. PR 2.1 RE Slice Status (Open Physical Proofs)

- **`0x15060030` detent polarity:** not physically confirmed; detent steps are assumed signed offsets from `+0x54aeb4` and only exercised against Unicorn stubs. Soft-Hold `@0` remains the default guard.
- **`Trash/C` key ID (`0x150100e2` vs `0x150102a2`):** mod binds `0x150100E2`; live LV `0x150102a2` distinction still requires a supervised camera session.
- **Top REC / My Dial camera setters and `beepPlay`:** no verified A7C setter or beep ID, so My Dial / EV remap only record local step telemetry and the beep path is skipped fail-closed.

## 4. Boundaries / Follow-ups

- Physical `ILCE-7C` FW 2.03 verification is pending a supervised session with a `BUS1` v3 `core.bin`.
- Evidence label: **`ILCE-7C` FW 2.03 offline / Unicorn-verified only**.
