# E2600055 — `QuickDrawer.mod` (`Z7` Unified Quick Mod Drawer) Offline / Unicorn Verification (`ILCE-7C` FW 2.03)

- **Author / contributor:** `taylptrsn`
- **Target:** Sony `ILCE-7C` FW `2.03` only (untested on `ILCE-6400` / other bodies)
- **Date:** `2026-12-29`
- **Status:** `verified-offline`
- **Artifact:** `mods/quick_drawer/QuickDrawer.mod` and `mods/ilce_7c_203/QuickDrawer.mod` (`9,508 B`, `code_bytes=8,608`, `bss=1024`, `0` hooks, `6` SMNU rows, `flags=0x120` `SMNU|BUS`, no `RLC1`, `ALIGN(8)`, `AUTO_ON=0`, SHA-256 `0c8b62785cb8043bee0692d9a6d136831250065baf4b45776956124fd8bfce8d`)

## 1. Summary

Added `QuickDrawer.mod` (Wave 2 `PR 2.3`), a pure `BUS1` v3 overlay drawer with zero firmware hooks, zero `/dev/mem`, and zero full-frame backbuffer:

- **Trigger paths:** `Fn` double-tap (`cfg[0]`, default `500 ms`: `Off | 350ms | 500ms | 650ms`; first press passes through to stock `ViewFnMenu`, intervening non-`Fn` cancels); 3-pose bezel swipe via `BUS1` v3 `raw_input_subscribe` (`prio -60`); optional glove `Hold C` (`cfg[2]`, `500 ms`, claims `modal_owner` early and yields `ButtonShift` so a single press never double-fires).
- **Bezel swipe:** pose (a)/(c) visual-right strip `x = 596..639`, pose (b) mirrored `x = 0..43`; requires fresh `PRESS` drag (`|dx| >= 72 px`, `|dx| >= 2*|dy|`, `<= 350 ms`), `>= 500 ms` `EVF -> LCD` holdoff, `query_panel_dev() == 1`, live view, open panel, `!query_fn_menu()`, `!query_classic_disp()`, `MLV2_BUS_CAP_RAW_INPUT` **and** `MLV2_BUS_CAP_BKUP_OVR`. Older/partial cores or non-LCD panel devices fail closed.
- **`Z7` Drawer:** pose (a)/(c) `(320, 76, 280, 344)`; pose (b) `(36, 76, 280, 344)`. Header `[MENU] | Page 1/2 | ×`; 2×4 grid of `130 × 70 px` tiles; renders only while open and gated.
- **Modal contract:** opening requires `modal_try_acquire(self_base)`; while open navigation keys are swallowed and `touch_subscribe` (`prio -60`) consumes all taps including outside-dismiss and `y = 426..479`. Close triggers: `Fn`, `MENU`, `PLAY`, `Top REC`, `S1`, outside tap, swipe back toward the free edge, `12 s` idle, `POWER_OFF`, or loss of `modal_owner` (all release `modal_owner` and pass the trigger through).
- **Tiles:** Page 1 `DISPLAY` (cycles Auto -> LCD/Monitor -> EVF/Finder via `BUS1` v3 `bkup_ovr_set` for `0x01070795`/`0x010708E0`, cleared on `OFF`/`POWER_OFF`), `IBIS MM` (logs, no writes), `ISOMINSS` (optional `UI01`), `CIZ ZOOM` (logs, fail-closed), `EYE-AF`/`APS-C` (hidden until `@M00B` proof), `FRAMELINES` (`CineHUD` row 0 via `UI01`), `SCOPE` (`CineHUD` row 4); Page 2 `PROFILE`, `3-DOMAIN`, `WHEEL` (`ButtonShift` row 6), `180-LOCK` (`EShutterSpeed` row 1 = `2` `180 Auto` / `0` `Off`), `RED TALLY` (`CineHUD` row 2), `CAPTURE` (`FocusBracket`/`CaptureTools` via `UI01`). `Auto-Close` `Actions`/`Always`/`Manual`.
- **3-Domain Split observer (`cfg[3]`):** passive mode-dial (`0x15070050`) tracker marshaled through `ui_drain_register`; frozen while recording, `S1`, or `S2` held; local state only (no automatic parameter mutation).
- **Lifecycle & log:** `qd_on` discovers `BUS1`/`UI01` via `libtestcmd.so` shim, maps existing `/proc/self/maps` `/dev/stream` VMAs, subscribes EV `-60`, render `MLV2_RENDER_BEFORE +60`, raw input `-60`, touch `-60`, `ui_drain`; `qd_off` releases `modal_owner`, clears owned BKUP overrides, unsubscribes all handles. `POWER_OFF` is never swallowed. `/tmp_bt/mods/quick_drawer.log` capped at `8 KiB`.

### SMNU (`6 / 8`)

| Row | Label | Options | Default |
| :---: | :--- | :--- | :---: |
| 0 | `Fn Double-Tap` | `Off \| 350ms \| 500ms \| 650ms` | `500ms` (`2`) |
| 1 | `Bezel Swipe` | `Auto 3-Pose \| Right Only \| Off` | `Auto 3-Pose` (`0`) |
| 2 | `Glove Hold C` | `Off \| 500ms` | `Off` (`0`) |
| 3 | `3-Domain Split` | `Off \| Still/Mv/SQ` | `Off` (`0`) |
| 4 | `Auto-Close` | `Actions \| Always \| Manual` | `Actions` (`0`) |
| 5 | `Default Page` | `Page 1 \| Last Page` | `Page 1` (`0`) |

`cfg[6]`/`cfg[7]` are unused and sanitized on `qd_cfg`; invalid values fall back to `0`.

## 2. Build & Offline Verification

- **Build:** `bash mods/quick_drawer/build_macos.sh /tmp/quick-drawer-build` (LLVM 22 `clang`/`ld.lld`, `-mno-unaligned-access`, zero VFP/NEON, zero `R_ARM_ABS32`/GOT relocations); rebuild is deterministic and matches both installed copies.
- **Unicorn:** `mods/quick_drawer/test_quick_drawer_unicorn.py` — **`9/9 PASS`** in `1.6 s` (SMOD/ALIGN(8)/SMNU contract; dual-base lifecycle/priorities; Fn double-tap and cancellation; modal navigation/close/idle; glove Hold C claim; nose-guard/fail-closed swipe gates and mirrored pose (b); modal touch consumption and BKUP/UI-API tile actions; render geometry and 0 px while closed; 3-Domain `ui_drain` freeze).
- **Integrity:** `tests/test_mod_integrity_ci.py` (`9/9 PASS`) parses the artifact and validates `mods/freshness_manifest.json` hashes.

## 3. PR 2.1 RE Slice Status (Open Physical Proofs)

The Wave 2 `PR 2.1` read-only RE slice remains partially unresolved offline; every unresolved item is fail-closed in the mods rather than guessed:

- **`@M00B` Eye-AF / APS-C RAM-only (`Backup_write == 0`) on A7C:** unproven; `QuickDrawer` keeps both tiles hidden.
- **Bezel swipe max-X (`x > 601` bound):** uses the outer bezel strip `x = 596..639` (pose b `0..43`) with all nose-guard/touch gates; exact A7C deadzone bound still needs live `PrismLink` touch confirmation.
- **`viewUnified2.so +0x00428cc0` 3-pose hinge mask:** QuickDrawer tracks hinge pose events (`0x15070400..30`) and `0x15070420`; live bit semantics remain part of the supervised session.
- **`panel_dev_fn` on `7M3`/`6400 8.2.5.7`:** not probed; swipe fails closed whenever `query_panel_dev() != 1` or core caps are absent.
- **`devices` repository flag update:** follow-up (repo not cloned locally).

## 4. Boundaries / Follow-ups

- Physical `ILCE-7C` FW 2.03 verification (touch, hinge poses, EVF/LCD holdoff, `UI01` handoff) is pending a supervised session with a `BUS1` v3 `core.bin`; the current live camera reports `bus_caps = 0x7f` (BUS1 v2), where the mod loads but swipe/BKUP overrides fail closed.
- `IBIS mm`, `CIZ`, `PROFILE` application and `@M00B` tiles need verified A7C mappings/proof before implementation.
- Evidence label: **`ILCE-7C` FW 2.03 offline / Unicorn-verified only**.
