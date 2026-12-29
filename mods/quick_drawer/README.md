# `QuickDrawer.mod` (`Z7` Unified Quick Mod Drawer)

Author / contributor: `taylptrsn`

Pure `BUS1` v3 overlay drawer for Sony `ILCE-7C` FW 2.03 (`SMOD v2`, `ALIGN(8)`, 6-row `SMNU`, zero firmware hooks, zero `/dev/mem`, zero full-frame backbuffer).

> **Verification status:** `ILCE-7C` FW 2.03 **offline / Unicorn-verified only** (`9/9` tests pass; physical camera test pending; untested on `ILCE-6400` and other bodies).
> Artifact: `QuickDrawer.mod` (`9,508 B`, `code_bytes=8608`, `bss=1024`, `0` hooks, `6` SMNU rows, SHA-256 `0c8b62785cb8043bee0692d9a6d136831250065baf4b45776956124fd8bfce8d`).

## Features

- **`Fn` Double-Tap (`cfg[0]`, default `500 ms`):** the first `Fn` press passes through immediately to stock `ViewFnMenu`; a clean second `Fn` press inside the window opens the drawer. Any intervening non-`Fn` event cancels the pending second tap. `350 ms` / `500 ms` / `650 ms` / `Off` are selectable.
- **3-Pose Bezel Swipe (`cfg[1]`, default `Auto 3-Pose`):** subscribes to `BUS1` v3 `raw_input_subscribe` (`prio -60`) and tracks hinge pose events (`0x15070400..30`). Pose (a)/(c) use the visual-right bezel `x = 596..639`; pose (b) mirrors to `x = 0..43`; closed inward (`0x15070420`) disables touch triggers.
- **Fail-closed gates for bezel swipe:** requires `bus->version >= 3`, `MLV2_BUS_CAP_RAW_INPUT` **and** `MLV2_BUS_CAP_BKUP_OVR`, `query_panel_dev() == 1`, live view, open panel, `!query_fn_menu()`, `!query_classic_disp()`, `>= 500 ms` holdoff after an `EVF -> LCD` transition, and a fresh `PRESS` -> release drag (`|dx| >= 72 px`, `|dx| >= 2*|dy|`, `<= 350 ms`). Older/partial cores leave the swipe off.
- **Glove `Hold C` (`cfg[2]`, default `Off`):** holding `Trash/C` for `500 ms` claims `modal_owner` early and opens the drawer; releasing before `500 ms` releases the claim cleanly. When enabled it takes precedence over `ButtonShift`'s `Hold C (350 ms)`, so a single press never double-fires. On open, the release of `Trash/C` is swallowed so it never leaks into playback or a stock action.
- **`Z7` Drawer geometry:** pose (a)/(c) `(320, 76, 280, 344)`; pose (b) `(36, 76, 280, 344)`. Header has `[MENU]`, `Page 1/2`, and `×`; body is a 2×4 grid of `130 × 70 px` tiles; footer is an accent bar. Renders only while open and gated (live view, closed Fn menu, not classic display, `S1` not held, `modal_owner` still owned).
- **Modal ownership & close contract:** opening requires `modal_try_acquire(self_base)`. While open, navigation keys (`CENTER`, arrows, wheel, dial) are swallowed; close triggers (`Fn`, `MENU`, `PLAY`, `Top REC`, `S1`, outside tap, swipe back toward the free edge, `12 s` idle, `POWER_OFF`, or loss of `modal_owner`) release `modal_owner` and pass the trigger through. `touch_subscribe` (`prio -60`) consumes all taps while open, including outside-dismiss and the `y = 426..479` region.
- **3-Domain Split observer (`cfg[3]`, default `Off`):** passive mode-dial (`0x15070050`) tracker marshaled through `ui_drain_register`; frozen while recording, `S1` held, or `S2` held. Local state only — no automatic parameter mutation.
- **Lifecycle:** `qd_on` discovers `BUS1`/`UI01` from `libtestcmd.so` shim, maps existing `/proc/self/maps` `/dev/stream` VMAs, subscribes to EV (`-60`), render (`MLV2_RENDER_BEFORE`, `+60`), raw input (`-60`), touch (`-60`), and `ui_drain`; `qd_off` releases `modal_owner`, clears owned BKUP overrides, and unsubscribes all handles. `POWER_OFF` is never swallowed.
- **Log:** `/tmp_bt/mods/quick_drawer.log`, capped at `8 KiB` (truncate on overflow).

## SMNU Rows (6 / 8)

| Row | Label | Options | Default |
| :---: | :--- | :--- | :---: |
| 0 | `Fn Double-Tap` | `Off \| 350ms \| 500ms \| 650ms` | `500ms` (`2`) |
| 1 | `Bezel Swipe` | `Auto 3-Pose \| Right Only \| Off` | `Auto 3-Pose` (`0`) |
| 2 | `Glove Hold C` | `Off \| 500ms` | `Off` (`0`) |
| 3 | `3-Domain Split` | `Off \| Still/Mv/SQ` | `Off` (`0`) |
| 4 | `Auto-Close` | `Actions \| Always \| Manual` | `Actions` (`0`) |
| 5 | `Default Page` | `Page 1 \| Last Page` | `Page 1` (`0`) |

`cfg[6]` and `cfg[7]` are unused and sanitized on `qd_cfg`. Invalid config values fall back to index `0`.

## Drawer Tiles

**Page 1 (Everyday shooting):**

1. `DISPLAY` — cycles `Auto -> LCD/Monitor -> EVF/Finder` and writes `BUS1` v3 `bkup_ovr_set` for `0x01070795` and `0x010708E0` (`BLOCK_WRITE`, cleared on `OFF`/`POWER_OFF`). Fails closed without `MLV2_BUS_CAP_BKUP_OVR`.
2. `IBIS MM` — no verified A7C BKID/model mapping yet; logs and performs no writes.
3. `ISOMINSS` — toggles `ISO Min SS` through the optional `UI01` API when available; otherwise flips local state only.
4. `CIZ ZOOM` — no verified A7C command; logs and fails closed.
5. `EYE-AF`, `APS-C` — hidden until RAM-only `@M00B` (`Backup_write == 0`) is proven on A7C.
6. `FRAMELINES` — toggles local state and sets `CineHUD` row `0` via `UI01` when available.
7. `SCOPE` — toggles local state and sets `CineHUD` row `4` via `UI01` when available.

**Page 2 (Workflow & mod controls):**

1. `PROFILE` (Stills / Cinema / Astro) — local selection only; external profile application stays fail-closed.
2. `3-DOMAIN` — toggles the 3-Domain observer.
3. `WHEEL` — toggles local state and sets `ButtonShift` row `6` (`Off` / `Rear Wheel`) via `UI01`.
4. `180-LOCK` — toggles local state and sets `E-Shutter Speed` row `1` (`2` = `180° Auto`, `0` = `Off`) via `UI01`.
5. `RED TALLY` — toggles local state and sets `CineHUD` row `2` via `UI01`.
6. `CAPTURE` — toggles `Focus Bracket` or `Capture Tools` through `UI01`; local state only when neither is present.

`Auto-Close = Actions` closes after one-tap actions but stays open on adjusters; `Always` closes on every tile; `Manual` keeps the drawer open until dismissed.

## Build & Verify

```bash
bash mods/quick_drawer/build_macos.sh /tmp/quick-drawer-build
/Users/taylptrsn/bionz-x-research/venv/bin/python mods/quick_drawer/test_quick_drawer_unicorn.py
```

Build requires LLVM 22 (`clang`, `ld.lld`, `llvm-readelf`, `llvm-objdump`) and emits no `R_ARM_ABS32`/GOT relocations. The Unicorn suite covers the SMOD/ALIGN(8)/SMNU contract, Fn double-tap and cancellation, modal navigation/close/idle, Glove Hold C, nose-guard and fail-closed swipe gates, mirrored pose (b), modal touch consumption, BKUP/UI-API tile actions, render geometry, and the 3-Domain `ui_drain` freeze.

## Known Boundaries / Follow-ups

- Physical A7C hardware verification (touch, hinge poses, EVF/LCD transition holdoff, and UI API handoff) is pending a supervised session and a `BUS1` v3 `core.bin`.
- Live camera `bus_caps = 0x7f` (BUS1 v2) lacks `RAW_INPUT` and `BKUP_OVR`; the mod loads but bezel swipe and display overrides fail closed until v3 is deployed.
- `IBIS mm`, `CIZ`, and profile application need verified A7C command/parameter mappings before implementation.
- `@M00B` (`Eye-AF` / `APS-C`) remains hidden on A7C pending PR 2.1 proof.
