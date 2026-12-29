# E2600058 — `CineHUD.mod` Phase 2: `Z4` Exposure Scope, `Z5` Wake Card, `Z8` Portrait Strip, `FLK`, OSD Themes & 8-Row SMNU (`ILCE-7C` FW 2.03)

- **Author / contributor:** `taylptrsn`
- **Target:** Sony `ILCE-7C` FW `2.03` only (untested on `ILCE-6400` / other bodies)
- **Date:** `2026-12-29`
- **Status:** `verified-offline` (Phase 2 additions; Phase 1 remains `verified-physical` per `E2600021`/`E2600023`)
- **Artifact:** `mods/cine_hud/CineHUD.mod` and `mods/ilce_7c_203/CineHUD.mod` (`9,700 B`, `code_bytes=8,528`, `bss=1024`, `0` hooks, `8` SMNU rows, `flags=0x20`, `ALIGN(8)`, `AUTO_ON=0`, SHA-256 `4afd0306042fff5277c0d7f842740f371bb2c1fdb228912449cf45d45f310e5d`)

## 1. Summary

Phase 2 `PR 2.4` grows `CineHUD.mod` to `8/8` SMNU rows while keeping the Phase 1 single `MLV2_RENDER_BEFORE` subscription at prio `-60` (logical tiers `-60/-40/-20/+80` execute in draw order inside it; `Z5` drawn last/on top). All new sub-features default OFF (`[0,0,1,1,0,0,0,0]`); invalid config bytes are sanitized to `0` on `ch_on`/`ch_cfg`. `bss` grew `512 -> 1024` with `sizeof(CineHudState) <= 1024` static assert and `_Static_assert` offsets.

- **`Z4` Exposure Scope (`cfg[4]`, `(436, 304, 128, 72)`):** reads the verified `9×11` linear AE OPD ring (`idx PA 0x0447CB38`, pointer table `PA 0x0447AAA4`, two slot PAs = VA − `0x60000000`, row stride `0x84`, cell stride `12`, `w2` at `+8`) using only `O_RDONLY | O_SYNC` 4 KiB RO pages. All modes fail closed (`0 px`) if `/dev/mem` is unavailable, slot VAs are invalid/overlapping, the ring tears 3 times, or the snapshot is all zero:
  - `11-Col WFM`: 11 column-peak bars; clipped columns (`>= 90%`) draw red.
  - `Mini 9x11 FC`: 9×11 false-color grid against the physically calibrated `w2 = 462,735` hard-clip ceiling (`E2600047`).
  - `Sparse FC`: sparse 12-px sample grid over the active video region (LCD `0,0,640,480`; EVF `0,26,640,428`), strict `dest_alpha == 0` preserve, hard-capped at 20,000 2-byte writes (`<= 40 KiB`).
  - `ETTR`: headroom bar in 0.5-EV steps vs the 462,735 ceiling plus a red clipped-cell pip strip (`>= 90%` luma).
  - `Spot IRE`: horizontal IRE bar from center zone (row 4, col 5).
- **`Z5` Wake-Up Card (`cfg[5] = 1/3`, `(160, 124, 320, 48)`):** shows `1.5 s` after suspend wake detected by `> 50 ms` `CLOCK_BOOTTIME (7) − CLOCK_MONOTONIC (1)` delta or `MLV2_KEY_POWER_OFF` edge; `S1` press dismisses instantly; 2-px theme border, dark panel, `CINEHUD` glyph wordmark (3×5 font), shrinking 1.5 s progress bar; strict `dest_alpha == 0` preserve via `ch_put_px_owned`.
- **`Z8` Portrait Strip (`cfg[5] = 2/3`, `(4, 64, 40, 360)` / `(596, 64, 40, 360)`):** polls the MMA8452Q via `/dev/uipc` (`open` `O_RDWR`, connect ioctl `0x80000010` with 4×u32 geometry expecting pool `0x100000`, `mmap` 1 MiB `MAP_SHARED|PROT_READ|PROT_WRITE`, message ioctl `0x80000006` queue `0x00a30281` op `5`, 16-byte result `valid +0`, signed X/Y/Z at `+8/+10/+12`), at most once per 15 rendered frames. **Fail-closed:** only runs/draws when state `no_disp_info != 0`; the on-device *No Disp. Info* DISP-mode source is unresolved, so the strip never draws on camera until a proven source sets that flag. Axis/sign mapping (`|X| >= 400 mg` selects left vs right) is an offline assumption.
- **`Z3` FLK Badge / Shelf (`cfg[3] = 2/3`):** passive temporal score on the `9×11` OPD snapshot (mean absolute luma change vs previous frame; asserts after 2 high frames, decays after 3 low frames). `Auto+FLK` adds the dock badge when FLK is active even with `dock_pill_mask == 0`; `Full+FLK` always draws the shelf and adds the amber top accent, `FLK` glyph, and `UP` (`Hold UP` Auto Scan) prompt when FLK is active. Absent/invalid ring leaves FLK inactive.
- **`OSD Theme` (`cfg[6]`):** `Stock` (Phase 1 RGB444 values unchanged) | `High-Con` (opaque black, white border/text, bright amber accent) | `Astro Red` (monochrome deep-red night-vision palette). Applies only to CineHUD overlays; quiet pixels still never overwritten.
- **`Telemetry Z3` (`cfg[7]`):** accepted/sanitized but **fail-closed** (`0 px`, logs `ch_tel_skip` once) because Phase 3 battery/temperature/card-minute sources are unresolved; no placeholder numbers fabricated.
- **Cleanup:** `ch_off` closes `/dev/uipc`, unmaps its 1 MiB pool and OPD pages; `ch_cfg` resets `opd_tried` when Z4/HudDock re-enabled and closes `/dev/uipc`/unmaps pool when `Wake & Port.` no longer selects portrait.
- **Gating:** overlays suppressed when `S1` held, `!query_live_view()`, `query_fn_menu()`, or `query_classic_disp()`; `MLV2_KEY_POWER_OFF` never swallowed.

### SMNU (`8 / 8`)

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

## 2. Build & Offline Verification

- **Build:** `bash mods/cine_hud/build_macos.sh /tmp/cine-hud-build` (LLVM 22; `-mno-unaligned-access`, `-fno-slp-vectorize`, `-mllvm -arm-load-store-opt=false`; rejects VFP/NEON/`ldrd`/`strd`, `R_ARM_ABS32`/GOT and helpers; packs `--bss 1024`). Artifact disassembly has zero VFP/NEON and zero helpers.
- **Unicorn:** `mods/cine_hud/test_cine_hud_unicorn.py` — **`10/10 PASS`** in `7.9 s`: the 5 Phase 1 tests unchanged (SMOD/ALIGN(8) contract, dual-base lifecycle/priorities, Z9 framelines + `dest_alpha` preserve, Z0 tally LCD/EVF, Z3 dock/gating) plus 5 Phase 2 tests (`test_z4_exposure_scope_modes_and_fail_closed` covering all five modes + `/dev/mem` `O_SYNC` flag capture + tear/invalid/all-zero fail-closed; `test_z3_flk_badge_and_full_shelf`; `test_z5_wake_card_timing_and_s1_dismiss`; `test_z8_portrait_strip_uipc_and_fail_closed` covering UIPC ioctl/mmap protocol, poll throttle, orientation and `no_disp_info` gate; `test_osd_theme_palettes_and_telemetry_fail_closed`). Harness stubs OPD pages (`0x0447C000/0x0447A000/0x04494000/0x04495000`), `/dev/uipc` (`0x00a30281`), and `clock_gettime` (`mono_ms`/`boot_offset_ms`).
- **Docs & manifest:** `mods/cine_hud/README.md` rewritten for Phase 1 + 2 with honest status labels; `mods/freshness_manifest.json` synced; `tests/test_mod_integrity_ci.py` `9/9 PASS`.

## 3. PR 2.1 RE Slice Status (Open Physical Proofs)

- **`MMA8452Q` gravity sign/axis:** UIPC message layout (`queue 0x00a30281` op `5`, 16-byte result) is implemented from prior RE, but axis/sign (`|X| >= 400 mg` selects left/right strip) is an offline assumption pending live `PrismLink` confirmation.
- **No Disp. Info / DISP mode source:** unresolved; `no_disp_info` stays `0` fail-closed so `Z8` never draws on camera until a proven source exists.
- **Wake event `sref`:** unresolved event code not guessed; wake detection uses `BOOTTIME − MONOTONIC` delta and `POWER_OFF` edge.
- **Telemetry sources:** Phase 3 (`ImCheckThermal` / movie Ta / battery / card-minutes) still open; row 7 draws `0 px`.

## 4. Boundaries / Follow-ups

- Physical `ILCE-7C` FW 2.03 verification of all Phase 2 sub-features is pending a supervised session on `BUS1 v3`; Phase 1 physical baseline (`E2600021`/`E2600023`: `Z0`/`Z3`/`Z9`, `changed_px=8,771`, clean `OFF -> ON -> OFF`, zero crashes) is unchanged.
- `Sparse FC` samples a fixed 12-px grid (not full-frame copy) to stay well below the 40 KiB dirty-write cap.
- Evidence label: **`ILCE-7C` FW 2.03 offline / Unicorn-verified only** for Phase 2.
