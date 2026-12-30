# `FocusZoom.mod` (EVF Lever 4 — 1-Tap Focus Magnifier Punch-In)

Author / contributor: `taylptrsn`

> **Verification status:** `ILCE-7C FW 2.03 only` — **offline / Unicorn-verified only** (`AUTO_ON = 0`; physical camera test pending).

Pure `BUS1` v3 mod with **zero inline hooks**, **zero `/dev/mem` access**, **zero `RLC1` relocations**, `ALIGN(8)`, `-mno-unaligned-access`, `-fno-tree-vectorize`, `-mno-movt`, and an `8 KiB`-capped log (`/tmp_bt/mods/focus_zoom.log`).

## What It Does
Skips Sony's 2-press Focus Magnifier dance ("orange box first, then zoom") by injecting `KEY_REMOTE_FOCUS_MAGNIFIER` (`0x15080192` / `0x15080191`, local code `0x1a000020`) pairs on `ui_tid` via `BUS1` v3 `ui_drain_register()` + `push_event(MLV2_UI_DRAIN_EVENT)`. Optionally auto-cancels back to `1×` on `S2` or `S1` release (never swallowing `S1`/`S2`).

## `SMNU` Options (`5/8` Rows, `AUTO_ON = 0`)

| Row | Label | Options (Default First) |
| :-: | :--- | :--- |
| `0` | `Trigger` | `Trash/C Tap` · `Top REC (Still)` · `AF-ON Dbl-Tap` · `Off` |
| `1` | `Zoom Mode` | `5.9x->11.7x->1x` · **`5.9x <-> 1x` (default)** · `11.7x <-> 1x` |
| `2` | `Auto-Cancel` | `On S2 Release` · `On S1 Release` · `Off` |
| `3` | `Display Gate` | `LCD + EVF` · `EVF Only` |
| `4` | `Reset on MENU` | `On` · `Off` |

## Safety & Arbitration
- `BUS1` v3 `ev_subscribe` priority `-35` (yields to `modal_owner`, `capture_owner`, `query_fn_menu()`, and `query_classic_disp()`).
- Playback/Menu passthrough: when `query_live_view() == 0 && zoom_stage == 0`, triggers pass through untouched.
- `MLV2_KEY_POWER_OFF` (`0x15010012`) resets pending state and always passes through.
- `S1`/`S2` events are strictly passive (never swallowed).
- `AF-ON` double-tap (`<= 400 ms` `CLOCK_MONOTONIC`) passes the first tap through immediately for zero AF lag.

## Build & Verify
```bash
bash mods/focus_zoom/build_macos.sh /tmp/focus-zoom-build
python mods/focus_zoom/test_focus_zoom_unicorn.py /tmp/focus-zoom-build
```
