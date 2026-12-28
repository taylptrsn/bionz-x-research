# `CineHUD.mod` (Phase 1)

Author / contributor: `taylptrsn`

Pure `BUS1` v3 (`SMOD v2`, `ALIGN(8)`, `AUTO_ON = 0`) dirty-rect Live View overlay compositor with zero firmware hooks, zero `/dev/mem` writes, and zero full-frame backbuffer.

> **Verification status:** `ILCE-7C` FW 2.03 **physically verified on volatile `BUS1 v3` (`CTX_VERSION 8`) with live OSD pixel proof** (`E2600021`/`E2600023`: `ch_on 0000000a`, `shot --buf` `16:9` `White 2px` **`changed_px=8,771`**, `bbox=[0, 6, 639, 442]`, `OFF -> ON -> OFF` clean, `pid=162`, zero crashes; `ILCE-7C` FW 2.03 only; sibling body validation pending).

## Phase 1 Features
- **`Z0` Red REC Tally:** LCD `3 px` L/R × `4 px` T/B (`PAR 9:8` balanced on `640×480`); EVF `4 px` on active `3:2` (`0, 26, 640, 428`), keeping `y = 454..479` untouched.
- **`Z3` `HudDock` Shelf:** Draws `0 px` when no pill is active; renders inside LCD `(176, 396, 200, 22)` / EVF `(282, 428, 120, 24)` when active.
- **`Z9` `PAR`-Compensated Framelines:** `16:9`, `9:16`, `Dual 16:9+9:16`, `2.39:1`, `4:3+1:1` with `White 1px`, `White 2px`, `Yellow`, `Matte 50%`, and `Matte 75%`. Preserves existing Sony icons via strict `dest_alpha == 0` check.
- **Gating:** Suppressed whenever `S1` is held, `!query_live_view()`, `query_fn_menu()`, or `query_classic_disp()`. `MLV2_KEY_POWER_OFF` is never swallowed.

## Build & Verify
```bash
bash mods/cine_hud/build_macos.sh /tmp/cine-hud-build
python mods/cine_hud/test_cine_hud_unicorn.py
```
