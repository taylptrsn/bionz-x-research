# `CineHUD.mod` (Phase 1 + Phase 2 + Phase 3)

Author / contributor: `taylptrsn`

Pure `BUS1` v3 (`SMOD v2`, `ALIGN(8)`, `AUTO_ON = 0`, `8/8` `SMNU` rows) dirty-rect Live View overlay compositor with zero firmware hooks, zero `/dev/mem` writes, and zero full-frame backbuffer.

> **Verification status:**
> - **Phase 1** (`Z0` Tally, `Z3` HudDock shelf, `Z9` PAR framelines): `ILCE-7C` FW 2.03 **physically verified on volatile `BUS1 v3` (`CTX_VERSION 8`) with live OSD pixel proof** (`E2600021`/`E2600023`: `ch_on 0000000a`, `shot --buf` `16:9` `White 2px` **`changed_px=8,771`**, `bbox=[0, 6, 639, 442]`, `OFF -> ON -> OFF` clean, `pid=162`, zero crashes; `ILCE-7C` FW 2.03 only; sibling body validation pending).
> - **Phase 2** (`Z4` Exposure Scope, `Z5` Wake-Up Card, `Z8` Portrait Strip, `Z3` FLK badge, OSD themes): `ILCE-7C` FW 2.03 **offline / Unicorn-verified only** (`11/11` tests pass; physical camera test pending).
> - **Phase 3** (`Telemetry Z3` verified thermal pill): `ILCE-7C` FW 2.03 **offline / Unicorn-verified only** (physical camera test pending; battery voltage and card-minute sources remain unresolved and fail-closed/omitted).
> - **Artifact:** `CineHUD.mod` (`10,796 B`, `code_bytes=9624`, `bss=1024`, `0` hooks, `8` SMNU rows, `flags=0x20`, SHA-256 `bd336dc4a011882ce00ae1353aae0d65235339f9fe81107e00c8a4d638320cba`).

## Features

### Phase 1 (physically verified)
- **`Z0` Red REC Tally:** LCD `3 px` L/R × `4 px` T/B (`PAR 9:8` balanced on `640×480`); EVF `4 px` on active `3:2` (`0, 26, 640, 428`), keeping `y = 454..479` untouched.
- **`Z3` `HudDock` Shelf:** Draws `0 px` when no pill is active (`Auto`); renders inside LCD `(176, 396, 200, 22)` / EVF `(282, 428, 120, 24)` when active.
- **`Z9` `PAR`-Compensated Framelines:** `16:9`, `9:16`, `Dual 16:9+9:16`, `2.39:1`, `4:3+1:1` with `White 1px`, `White 2px`, `Yellow`, `Matte 50%`, and `Matte 75%`. Preserves existing Sony icons via strict `dest_alpha == 0` check.

### Phase 2 (offline / Unicorn-verified only, all default OFF)
- **`Z4` Exposure Scope (`cfg[4]`, `(436, 304, 128, 72)`):** reads the verified `9×11` linear AE OPD ring (`idx PA 0x0447CB38`, pointer table `PA 0x0447AAA4`, two slot PAs = VA − `0x60000000`, row stride `0x84`, cell stride `12`, `w2` at `+8`) using only `O_RDONLY | O_SYNC` 4 KiB RO pages (`idx` + 1–2 slot pages + transient pointer page, same layout as `EShutterSpeed`). All modes fail closed (0 px) if `/dev/mem` is unavailable, the slot VAs are invalid/overlapping, the ring tears 3 times, or the snapshot is all zero:
  - `11-Col WFM`: 11 column-peak bars across the 9 rows; clipped columns (`>=90%`) draw red.
  - `Mini 9x11 FC`: 9×11 false-color grid mapped to the physically calibrated `w2 = 462,735` hard-clip ceiling (`E2600047`, dark → blue → cyan → green → yellow → orange → red).
  - `Sparse FC`: sparse 12-px sample grid over the active video region (LCD `0,0,640,480`; EVF `0,26,640,428`), strict `dest_alpha == 0` preserve, hard-capped at 20,000 2-byte writes (`<= 40 KiB`).
  - `ETTR`: headroom bar from the brightest cell in 0.5-EV steps against the 462,735 ceiling (green >= +1 EV, yellow >= +0.5 EV, red below) plus a red clipped-cell pip strip (>= 90% luma).
  - `Spot IRE`: horizontal IRE bar from the center zone `(row 4, col 5)` luma (0–100 IRE) with false-color bands.
- **`Z5` Wake-Up Card (`cfg[5]=1/3`, `(160, 124, 320, 48)`):** shows for `1.5 s` after a suspend wake detected by a `> 50 ms` `CLOCK_BOOTTIME (7) − CLOCK_MONOTONIC (1)` delta, or a `MLV2_KEY_POWER_OFF` edge; `S1` press dismisses it instantly; 2-px theme border, dark panel, `CINEHUD` glyph wordmark, and a shrinking 1.5 s progress bar. Strict `dest_alpha == 0` preserve (Sony icons survive).
- **`Z8` Portrait Strip (`cfg[5]=2/3`, `(4, 64, 40, 360)` / `(596, 64, 40, 360)`):** polls the MMA8452Q through `/dev/uipc` (`open` `O_RDWR`, connect ioctl `0x80000010` with 4×u32 geometry expecting pool `0x100000`, `mmap` 1 MiB `MAP_SHARED|PROT_READ|PROT_WRITE`, message ioctl `0x80000006` queue `0x00a30281` op `5`, 16-byte result `valid +0`, signed X/Y/Z at `+8/+10/+12`). Polls at most once per 15 rendered frames. **Fail-closed:** the mode only runs/draws when state `no_disp_info != 0`; the on-device *No Disp. Info* DISP-mode source is unresolved, so the strip never draws on camera until a proven source sets that flag. The axis/sign mapping (`|X| >= 400 mg` selects left vs right) is an offline assumption pending physical confirmation.
- **`Z3` FLK Badge (`cfg[3]=2/3`):** passive temporal score on the `9×11` OPD snapshot (mean absolute luma change vs previous frame; asserts after 2 high frames, decays after 3 low frames). `Auto+FLK` adds the dock badge when FLK is active even with `dock_pill_mask == 0`; `Full+FLK` always draws the shelf and adds the amber top accent, `FLK` glyph, and `UP` (`Hold UP` Auto Scan) prompt when FLK is active. Invalid/absent OPD ring simply leaves FLK inactive.
- **`OSD Theme` (`cfg[6]`):** `Stock` (Phase 1 RGB444 values unchanged) | `High-Con` (opaque black, white border/text, bright amber accent) | `Astro Red` (monochrome deep-red night-vision palette). Applies to CineHUD's own overlays; quiet/empty pixels are still never overwritten.
- **`Telemetry Z3` (`cfg[7]`):** see Phase 3 below; Phase 2 baseline was fail-closed.
- **Render tiers:** logical `-60` Framelines/Tally → `-40` Z4/Z8 → `-20` Z3/FLK → `+80` Z5 execute in that draw order inside the single `MLV2_RENDER_BEFORE` subscription at prio `-60` (preserves the Phase 1 single-handle contract; Z5 draws last / on top).
- **Gating:** all overlays are suppressed whenever `S1` is held, `!query_live_view()`, `query_fn_menu()`, or `query_classic_disp()`. `MLV2_KEY_POWER_OFF` is never swallowed.

### Phase 3 (offline / Unicorn-verified only, default OFF)
- **`Telemetry Z3` (`cfg[7]` = `Off | Batt+Temp | Card-Min | All`, default `Off`):** read-only telemetry pill inside the `Z3` HudDock shelf (requires `HudDock Z3` not `Off`; in `Auto`/`Auto+FLK` the pill counts as an active pill and draws even when `dock_pill_mask == 0`).
  - **Verified source only:** maps the `ILCE-7C` FW 2.03 `IMG:Env` thermal page `PA 0x04651000` with `open("/dev/mem", O_RDONLY|O_SYNC)` + one 4 KiB `mmap2` (`PROT_READ | MAP_SHARED`), reading `Tnow` (`PA 0x04651a40`, `int16_t` `0.01 °C`) and `Tenv` (`PA 0x04651a3e`, `int16_t` `0.01 °C`), the same source live-verified for `Astro.mod` (`E2600054`). Zero `/dev/mem` writes.
  - **`Batt+Temp` (`1`) / `All` (`3`):** draw only the verified thermal pill `T<now>/<env>C` (whole `°C` truncated toward zero, theme accent glyph with owned-background overwrite, falls back to `T<now>C` when narrow e.g. EVF with FLK badge). Unresolved battery voltage and card-minute fields are omitted (no placeholder/fabricated values) and logged once via `ch_tel_skip` (`1` battery, `2` card, `3` battery+card). No battery voltage is shown yet.
  - **`Card-Min` (`2`):** remains fail-closed (`0 px`, logs `ch_tel_skip 2` once) because no verified card-minute RAM source exists.
  - **Fail-closed / cleanup:** `/dev/mem` open or mmap failure draws `0 px` and logs `ch_tel_open 1/2` once; a live SMNU edit resets the retry. The 4 KiB RO thermal page is unmapped on `ch_off` and in `ch_cfg` whenever row 7 no longer needs temperature (`Off`/`Card-Min`). Gating (`S1`, menu, classic DISP, non-LV) suppresses the pill and all drawing.
  - **Known unresolved Phase 3 fields:** battery voltage/percent, `ImCheckThermal`/`movie Ta` battery telemetry, and mod-adjusted card-minutes have no verified simple RAM source yet and are not guessed.

## SMNU Rows (`8 / 8`)

| Row | `cfg` | Label | Options | Default |
| :---: | :---: | :--- | :--- | :---: |
| 0 | `0` | `Framelines` | `Off \| 16:9 \| 9:16 \| Dual 16:9+9:16 \| 2.39:1 \| 4:3+1:1` | `Off` (`0`) |
| 1 | `1` | `Guide Style` | `White 1px \| White 2px \| Yellow \| Matte 50% \| Matte 75%` | `White 1px` (`0`) |
| 2 | `2` | `REC Tally` | `Off \| Red Frame \| Red+Blink` | `Red Frame` (`1`) |
| 3 | `3` | `HudDock Z3` | `Off \| Auto \| Auto+FLK \| Full+FLK` | `Auto` (`1`) |
| 4 | `4` | `Exposure Z4` | `Off \| 11-Col WFM \| Mini 9x11 FC \| Sparse FC \| ETTR \| Spot IRE` | `Off` (`0`) |
| 5 | `5` | `Wake & Port.` | `Off \| Wake Card \| Portrait \| Wake+Portrait` | `Off` (`0`) |
| 6 | `6` | `OSD Theme` | `Stock \| High-Con \| Astro Red` | `Stock` (`0`) |
| 7 | `7` | `Telemetry Z3` | `Off \| Batt+Temp \| Card-Min \| All` | `Off` (`0`) |

Invalid config bytes are sanitized to `0` on `ch_on` and on live SMNU edits (`ch_cfg`).

## Build & Verify

```bash
bash mods/cine_hud/build_macos.sh /tmp/cine-hud-build
/Users/taylptrsn/bionz-x-research/venv/bin/python mods/cine_hud/test_cine_hud_unicorn.py
```

Build requires LLVM 22 (`clang`, `ld.lld`, `llvm-readelf`, `llvm-objdump`); it compiles with `-mllvm -arm-load-store-opt=false`, rejects `R_ARM_ABS32`/GOT relocations, runtime helpers, and any VFP/NEON instruction, and packs `--bss 1024`. Unicorn `11/11` covers the Phase 1 contract/tally/dock/framelines plus Z4 all five modes + fail-closed paths, Z3 FLK badge/decay/Full shelf, Z5 wake timing/POWER_OFF/S1 dismiss, Z8 UIPC protocol/poll throttle/orientation/fail-closed, OSD themes, and Phase 3 verified thermal pill mapping/formatting/palette/gating/refresh/fail-closed + cleanup. Harness stubs OPD pages (`0x0447C000/0x0447A000/0x04494000/0x04495000`), the thermal page (`0x04651000`), `/dev/uipc` (`0x00a30281`), and `clock_gettime`.

## Known Boundaries / Follow-ups

- Physical `ILCE-7C` FW 2.03 verification of all Phase 2/3 sub-features is pending a supervised session on `BUS1 v3`; Phase 1 remains the verified baseline.
- `Z8` on-camera DISP mode detection (*No Disp. Info*) is unresolved and therefore `no_disp_info` stays `0` (fail-closed); the code path is exercised only in offline Unicorn tests until a verified source exists. Axis/sign (`X` dominant) is likewise unverified on silicon.
- Wake detection uses the `BOOTTIME − MONOTONIC` delta and `POWER_OFF` edge; the `sref` event code is unresolved and not guessed.
- `Telemetry Z3` battery voltage/percent and mod-adjusted card-minutes have no verified RAM source yet: `Batt+Temp`/`All` draw only the verified `IMG:Env` thermal `Tnow`/`Tenv` pill (`T<now>/<env>C`) and log `ch_tel_skip` once for omitted fields; `Card-Min` stays `0 px` fail-closed. `Tnow`/`Tenv` is imager thermal, not battery box temperature.
- `Sparse FC` samples a fixed 12-px grid (not a full-frame copy) to stay well below the 40 KiB dirty-write cap.
- OPD ring is mapped only while active (3–4 RO 4 KiB pages, closed/unmapped on `ch_off`); `ch_off` also closes `/dev/uipc`, unmaps its 1 MiB pool when the portrait path was opened, and unmaps the 4 KiB RO thermal page.
